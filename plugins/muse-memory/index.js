// Anamnesis memory plugin (build design section 8).
//
// Tools: memory_search (BM25 over each line of memory/YYYY-MM-DD.md and MEMORY.md, top 8),
// memory_get (lines of a memory file), memory_explain (a claim's quote, speaker, sources
// and history), memory_forget_person (removes a person's page, claims and index lines).
// Transcript mirror: after every run, new messages are appended to the agent's store
// (agents/NAME/anamnesis.db) so the runner's memory loops can read them.
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";
import { Type } from "typebox";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SCHEMA = fs.readFileSync(path.join(HERE, "schema.sql"), "utf8");  // also read by services/runner
const EVENT_RE = /\[anamnesis-event v1 sig=[0-9a-f]{64}\]\n([\s\S]*?)\n\[\/anamnesis-event\]\n?/g;
const dbs = new Map();

export function openStore(workspaceDir) {
  const file = path.join(path.dirname(workspaceDir), "anamnesis.db");
  if (!dbs.has(file)) {
    const db = new DatabaseSync(file);
    db.exec("PRAGMA busy_timeout = 5000;");
    db.exec(SCHEMA);
    dbs.set(file, db);
  }
  return dbs.get(file);
}

const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const nowIso = () => new Date().toISOString();

function textOf(content) {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content.map((c) => {
    if (!c || typeof c !== "object") return "";
    if (c.type === "text") return c.text || "";
    if (c.type === "toolCall" || c.type === "tool_use") return `[tool call ${c.name || ""} ${JSON.stringify(c.arguments || c.input || {})}]`;
    return "";
  }).filter(Boolean).join("\n");
}

// Mirror a run's messages. Signed event blocks become developer rows; the rest of a user
// message stays a user row. Hashes make repeated agent_end deliveries idempotent.
export function mirror(db, sessionKey, messages) {
  const insert = db.prepare("INSERT OR IGNORE INTO transcript (session_key, role, message_source, text, msg_hash, created_at) VALUES (?, ?, ?, ?, ?, ?)");
  let added = 0;
  for (const m of messages || []) {
    if (!m || typeof m !== "object") continue;
    const role = m.role === "toolResult" ? "tool" : m.role;
    if (!["user", "assistant", "tool"].includes(role)) continue;
    const at = m.timestamp ? new Date(m.timestamp).toISOString() : nowIso();
    let text = textOf(m.content);
    // A message is the same message across runs if its role, text and time match; the
    // surrounding object can differ between deliveries.
    const base = sha(`${sessionKey}|${role}|${m.timestamp || ""}|${text}`);
    if (role === "user") {
      let i = 0;
      text = text.replace(EVENT_RE, (_all, body) => {
        const src = (body.match(/message_source:\s*(\S+)/) || [])[1] || "runtime";
        added += insert.run(sessionKey, "developer", src, body, `${base}:e${i++}`, at).changes;
        return "";
      });
      text = text.replace(/^\s*\[[^\]\n]*(?:UTC|GMT|[+-]\d\d:?\d\d)[^\]\n]*\]\s*$/gm, "").trim();  // time tags
    }
    if (!text.trim()) continue;
    added += insert.run(sessionKey, role, null, text.trim(), base, at).changes;
  }
  return added;
}

const INDEXED = (ws) => {
  const out = [];
  if (fs.existsSync(path.join(ws, "MEMORY.md"))) out.push("MEMORY.md");
  const dir = path.join(ws, "memory");
  if (fs.existsSync(dir)) for (const f of fs.readdirSync(dir).sort()) if (/^\d{4}-\d{2}-\d{2}\.md$/.test(f)) out.push(`memory/${f}`);
  return out;
};

// Reindex any indexed file whose content changed. Each non-empty line is one entry; a line
// that carries a claim id (c_xxxxxxxx) links to that claim.
export function reindex(db, ws) {
  const files = INDEXED(ws);
  const known = new Map(db.prepare("SELECT path, sha FROM index_files").all().map((r) => [r.path, r.sha]));
  let changed = 0;
  for (const rel of files) {
    const text = fs.readFileSync(path.join(ws, rel), "utf8");
    const h = sha(text);
    if (known.get(rel) === h) { known.delete(rel); continue; }
    known.delete(rel);
    db.prepare("DELETE FROM index_lines WHERE path = ?").run(rel);
    const ins = db.prepare("INSERT INTO index_lines (text, path, line, claim_id) VALUES (?, ?, ?, ?)");
    text.split("\n").forEach((line, i) => {
      if (!line.trim() || /^#+\s*$/.test(line)) return;
      const cid = (line.match(/\bc_[0-9a-f]{8}\b/) || [])[0] || null;
      ins.run(line.trim(), rel, i + 1, cid);
    });
    db.prepare("INSERT OR REPLACE INTO index_files (path, sha) VALUES (?, ?)").run(rel, h);
    changed++;
  }
  for (const gone of known.keys()) {
    db.prepare("DELETE FROM index_lines WHERE path = ?").run(gone);
    db.prepare("DELETE FROM index_files WHERE path = ?").run(gone);
  }
  return changed;
}

export function search(db, ws, query, k = 8) {
  reindex(db, ws);
  const terms = String(query).toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
  if (!terms.length) return [];
  const match = terms.map((t) => `"${t}"`).join(" OR ");
  const rows = db.prepare("SELECT text, path, line, claim_id, bm25(index_lines) AS score FROM index_lines WHERE index_lines MATCH ? ORDER BY score LIMIT 50").all(match);
  const claim = db.prepare("SELECT kind, salience, confidence, first_seen, reinforced_at, status FROM claims WHERE id = ?");
  return rows.slice(0, k).map((r) => ({ path: r.path, line: Number(r.line), text: r.text,
    ...(r.claim_id ? { claim_id: r.claim_id, claim: claim.get(r.claim_id) || null } : {}) }));
}

const slug = (s) => String(s).toLowerCase().normalize("NFKD").replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "");

export function forgetPerson(db, ws, name) {
  const s = slug(name);
  const removed = { page: false, claims: 0, index_lines: 0, files_edited: [] };
  for (const kind of ["people", "groups"]) {
    const page = path.join(ws, "memory", kind, `${s}.md`);
    if (fs.existsSync(page)) { fs.rmSync(page); removed.page = true; }
    const idx = path.join(ws, "memory", kind, "INDEX.md");
    if (fs.existsSync(idx)) {
      const before = fs.readFileSync(idx, "utf8");
      const after = before.split("\n").filter((l) => !l.includes(`${s}.md`) && !l.toLowerCase().includes(String(name).toLowerCase())).join("\n");
      if (after !== before) { fs.writeFileSync(idx, after); removed.files_edited.push(`memory/${kind}/INDEX.md`); }
    }
  }
  const ids = db.prepare("SELECT id FROM claims WHERE status != 'forgotten' AND (lower(about) = lower(?) OR lower(text) LIKE '%' || lower(?) || '%')").all(name, name).map((r) => r.id);
  for (const id of ids) db.prepare("UPDATE claims SET status = 'forgotten', text = '[forgotten]', quote = '[forgotten]' WHERE id = ?").run(id);
  removed.claims = ids.length;
  // Lines that name the person or cite a forgotten claim leave the daily notes and MEMORY.md.
  for (const rel of INDEXED(ws)) {
    const p = path.join(ws, rel);
    const before = fs.readFileSync(p, "utf8");
    const lines = before.split("\n");
    const kept = lines.filter((l) => !(l.toLowerCase().includes(String(name).toLowerCase()) || ids.some((id) => l.includes(id))));
    if (kept.length !== lines.length) {
      fs.writeFileSync(p, kept.join("\n"));
      removed.index_lines += lines.length - kept.length;
      removed.files_edited.push(rel);
    }
  }
  reindex(db, ws);
  return removed;
}

const ok = (obj) => ({ content: [{ type: "text", text: typeof obj === "string" ? obj : JSON.stringify(obj, null, 2) }] });

export default definePluginEntry({
  id: "muse-memory",
  name: "Anamnesis memory",
  description: "Memory recall tools and the transcript mirror",
  register(api) {
    const wsOf = (ctx) => (ctx && ctx.workspaceDir) || api.runtime.agent.resolveAgentWorkspaceDir(api.runtime.config.current(), (ctx && ctx.agentId) || "main");

    api.on("agent_end", (event, hctx) => {
      try {
        if (String((hctx && hctx.agentId) || "").endsWith("-worker")) return;  // workers' sessions aren't conversation
        const ws = wsOf(hctx);
        if (!ws || !fs.existsSync(path.join(path.dirname(ws), "agent.json"))) return;
        mirror(openStore(ws), (hctx && hctx.sessionKey) || "unknown", event.messages);
      } catch (e) { api.logger && api.logger.warn && api.logger.warn(`muse-memory mirror failed: ${e}`); }
    });

    const tool = (name, description, parameters, fn) => api.registerTool((ctx) => ({
      name, description, parameters, catalogMode: "direct-only",
      async execute(_id, params) {
        try { return ok(fn(openStore(wsOf(ctx)), wsOf(ctx), params)); }
        catch (e) { return ok({ error: String(e && e.message || e) }); }
      },
    }));

    tool("memory_search",
      "Search your memory (MEMORY.md and your daily notes) before answering anything personal or historical. Returns up to 8 matching lines with file and line number, and claim details where a line records a verified claim.",
      Type.Object({ query: Type.String({ description: "What you're trying to remember, in a few words" }) }),
      (db, ws, p) => { const hits = search(db, ws, p.query); return hits.length ? { results: hits } : { results: [], note: "Nothing in memory matches." }; });

    tool("memory_get",
      "Read lines from one of your memory files (a path from memory_search, such as memory/2026-12-06.md).",
      Type.Object({ path: Type.String(), from: Type.Optional(Type.Number()), to: Type.Optional(Type.Number()) }),
      (_db, ws, p) => {
        const full = path.resolve(ws, p.path);
        if (!full.startsWith(path.resolve(ws) + path.sep)) return { error: "path must be inside your home folder" };
        const lines = fs.readFileSync(full, "utf8").split("\n");
        const from = Math.max(1, p.from || 1), to = Math.min(lines.length, p.to || from + 60);
        return { path: p.path, from, to, lines: lines.slice(from - 1, to).map((t, i) => `${from + i}: ${t}`).join("\n") };
      });

    tool("memory_explain",
      "Explain where a memory came from: a claim's exact quote, who said it, the source messages, and whether it was later superseded. Pass a claim id (c_...).",
      Type.Object({ claim_id: Type.String() }),
      (db, _ws, p) => {
        const c = db.prepare("SELECT * FROM claims WHERE id = ?").get(p.claim_id);
        if (!c) return { error: `no claim ${p.claim_id}` };
        const seqs = JSON.parse(c.source_seqs || "[]");
        const sources = seqs.length ? db.prepare(`SELECT seq, role, substr(text, 1, 400) AS text, created_at FROM transcript WHERE seq IN (${seqs.map(() => "?").join(",")})`).all(...seqs) : [];
        const later = db.prepare("SELECT id, text, first_seen FROM claims WHERE supersedes = ?").all(p.claim_id);
        const earlier = c.supersedes ? db.prepare("SELECT id, text, first_seen FROM claims WHERE id = ?").get(c.supersedes) : null;
        return { claim: c, sources, superseded_by: later, supersedes: earlier };
      });

    tool("memory_forget_person",
      "Forget a person when your person asks you to: removes their people page and index line, their claims, and the lines about them in your daily notes and MEMORY.md. Confirm with your person first.",
      Type.Object({ name: Type.String() }),
      (db, ws, p) => forgetPerson(db, ws, p.name));
  },
});
