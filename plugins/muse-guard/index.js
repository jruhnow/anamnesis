// Anamnesis guard (build design section 12: approvals and untrusted content).
//
// Actions with outside effects ask the owner first, through OpenClaw's own approval prompt
// (web chat, or `openclaw approvals resolve`), never through text the model could fake:
//  - browser act: click, type, fill, press, select, drag, upload (anything but wait/hover/scroll)
//  - taint rule: once a run has read external content (web pages, search results, the
//    browser, shared files), a web_fetch or browser navigation to a URL that carries a query
//    string needs approval too, since it could send data to a new recipient.
// Every decision is recorded in the agent's store (approvals table).
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";

const SCHEMA = `CREATE TABLE IF NOT EXISTS approvals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, session_key TEXT, run_id TEXT,
  tool TEXT NOT NULL, summary TEXT NOT NULL, reason TEXT NOT NULL, decision TEXT, decided_at TEXT);`;
const READS_EXTERNAL = new Set(["web_fetch", "web_search", "browser"]);
const SAFE_ACT = new Set(["wait", "hover", "scroll", "scrollIntoView"]);
const dbs = new Map();
function store(ws) {
  const file = path.join(path.dirname(ws), "anamnesis.db");
  if (!fs.existsSync(path.join(path.dirname(ws), "agent.json"))) return null;
  if (!dbs.has(file)) { const db = new DatabaseSync(file); db.exec("PRAGMA busy_timeout = 5000;"); db.exec(SCHEMA); dbs.set(file, db); }
  return dbs.get(file);
}

export function classify(toolName, params, tainted) {
  const p = params || {};
  if (toolName === "browser") {
    if (p.action === "act") {
      const kinds = [p.kind, ...(Array.isArray(p.actions) ? p.actions.map((a) => a && a.kind) : [])].filter(Boolean);
      const risky = kinds.filter((k) => !SAFE_ACT.has(k));
      if (risky.length || !kinds.length) return `browser ${risky.join(", ") || "action"} on a page (could submit, post or buy)`;
    }
    if (tainted && ["open", "navigate"].includes(p.action) && /\?.+/.test(String(p.url || p.targetUrl || ""))) {
      return `browser ${p.action} to a URL with a query string after reading external content`;
    }
  }
  if (toolName === "web_fetch" && tainted && /\?.+/.test(String(p.url || ""))) {
    return "web fetch to a URL with a query string after reading external content";
  }
  return null;
}

export default definePluginEntry({
  id: "muse-guard",
  name: "Anamnesis guard",
  description: "Owner approval for outside effects",
  register(api) {
    const tainted = new Set();   // runs that have read external content
    const wsOf = (ctx) => (ctx && ctx.workspaceDir) || api.runtime.agent.resolveAgentWorkspaceDir(api.runtime.config.current(), (ctx && ctx.agentId) || "main");
    const runKey = (ev, ctx) => (ev && ev.runId) || (ctx && (ctx.runId || ctx.sessionKey)) || "?";

    api.on("before_tool_call", (event, ctx) => {
      const key = runKey(event, ctx);
      const reason = classify(event.toolName, event.params, tainted.has(key));
      if (READS_EXTERNAL.has(event.toolName) || (event.toolName === "read" && /(^|\/)files\//.test(String((event.params || {}).path || "")))) tainted.add(key);
      if (!reason) return undefined;
      const summary = JSON.stringify(event.params || {}).slice(0, 400);
      // Workers run with nobody watching: no prompt, just a refusal they can report.
      if (String((ctx && ctx.agentId) || "").endsWith("-worker")) {
        try {
          const db = store(wsOf(ctx));
          if (db) db.prepare("INSERT INTO approvals (at, session_key, run_id, tool, summary, reason, decision, decided_at) VALUES (?, ?, ?, ?, ?, ?, 'blocked-worker', ?)")
            .run(new Date().toISOString(), (ctx && ctx.sessionKey) || null, key, event.toolName, summary, reason, new Date().toISOString());
        } catch {}
        return { block: true, blockReason: `Background workers can't take actions with outside effects (${reason}). Report it with job_finish notify instead; the main agent will ask your person.` };
      }
      let db = null, id = null;
      try {
        db = store(wsOf(ctx));
        if (db) id = db.prepare("INSERT INTO approvals (at, session_key, run_id, tool, summary, reason) VALUES (?, ?, ?, ?, ?, ?)")
          .run(new Date().toISOString(), (ctx && ctx.sessionKey) || null, key, event.toolName, summary, reason).lastInsertRowid;
      } catch {}
      return {
        requireApproval: {
          title: `Allow ${event.toolName}?`,
          description: `${reason}.\n${summary}`,
          severity: "warning",
          timeoutMs: Number(process.env.ANAMNESIS_APPROVAL_TIMEOUT_MS || 10 * 60 * 1000),
          allowedDecisions: ["allow-once", "deny"],
          onResolution: (decision) => {
            try { if (db && id) db.prepare("UPDATE approvals SET decision = ?, decided_at = ? WHERE id = ?").run(decision, new Date().toISOString(), id); } catch {}
          },
        },
      };
    }, { priority: 100 });

    api.on("agent_end", (event, ctx) => { tainted.delete(runKey(event, ctx)); });
  },
});
