// Anamnesis scheduler and proactivity plugin (build design sections 7 and 10).
//
// Main agent: cron_list, cron_view, cron_add, cron_update, cron_remove write job files in
// workspace/cron.d/<bucket>/<id>__<schedule>.md (the runner picks them up); cron_add needs a
// cron_list earlier in the session, to avoid duplicates. proactivity_read and
// proactivity_select: every item in an edition gets send or skip, with a reason, before any
// visible output.
// The heartbeat is the platform's job: cron_list and cron_view show it (checklist size,
// last runs, why a run was skipped); cron_add, cron_update and cron_remove refuse it.
// Worker sessions: job_finish records the run's signal (nothing_to_report | notify | failed).
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";
import YAML from "yaml";
import { Type } from "typebox";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SCHEMA = fs.readFileSync(path.join(HERE, "schema.sql"), "utf8");
const dbs = new Map();
function store(ws) {
  const file = path.join(path.dirname(ws), "anamnesis.db");
  if (!dbs.has(file)) {
    const db = new DatabaseSync(file);
    db.exec("PRAGMA busy_timeout = 5000;");
    db.exec(SCHEMA);
    dbs.set(file, db);
  }
  return dbs.get(file);
}
const nowIso = () => new Date().toISOString();
const ok = (obj) => ({ content: [{ type: "text", text: typeof obj === "string" ? obj : JSON.stringify(obj, null, 2) }] });

// ---------------------------------------------------------------- job files

const ID_RE = /^[a-z0-9][a-z0-9-]{1,60}$/;

export function jobFiles(ws) {
  const roots = [path.join(ws, "workspace", "cron.d")];
  const goals = path.join(ws, "workspace", "goals");
  if (fs.existsSync(goals)) for (const g of fs.readdirSync(goals)) roots.push(path.join(goals, g, "crons"));
  const out = [];
  for (const root of roots) {
    if (!fs.existsSync(root)) continue;
    for (const bucket of fs.readdirSync(root)) {
      const dir = path.join(root, bucket);
      if (bucket === "_archive" || !fs.statSync(dir).isDirectory()) continue;
      for (const f of fs.readdirSync(dir)) if (f.endsWith(".md")) out.push(path.join(dir, f));
    }
  }
  return out.sort();
}

export function parseJob(text) {
  const m = text.match(/^---\n([\s\S]*?)\n---\n?([\s\S]*)$/);
  if (!m) throw new Error("no front matter");
  const meta = YAML.parse(m[1]) || {};
  return { ...meta, instructions: m[2].trim() };
}

function scheduleLabel(s) {
  if (s.kind === "interval") return `every-${s.every}`;
  if (s.kind === "daily") return `daily-${String(s.at || "09:00").replace(":", "")}`;
  if (s.kind === "cron") return `cron-${String(s.cron).replace(/[^0-9a-z*]+/gi, "_")}`;
  return "once";
}
function bucketOf(s) {
  if (s.kind === "interval") {
    const m = String(s.every).match(/^(\d+)([smhd])$/);
    const sec = m ? Number(m[1]) * { s: 1, m: 60, h: 3600, d: 86400 }[m[2]] : 3600;
    return sec < 3600 ? "minutely" : sec < 86400 ? "hourly" : "daily";
  }
  return s.kind === "once" ? "once" : "daily";
}
function validSchedule(s) {
  if (!s || typeof s !== "object") return "schedule is required";
  if (s.kind === "interval" && !/^\d+[smhd]$/.test(String(s.every || ""))) return "interval schedules need every: like 15m, 2h or 1d";
  if (s.kind === "daily" && !/^\d{1,2}:\d{2}$/.test(String(s.at || ""))) return "daily schedules need at: HH:MM";
  if (s.kind === "cron" && String(s.cron || "").trim().split(/\s+/).length !== 5) return "cron schedules need a 5-field cron:";
  if (s.kind === "once" && Number.isNaN(Date.parse(s.at))) return "once schedules need at: an ISO time";
  if (!["interval", "daily", "cron", "once"].includes(s.kind)) return "kind must be interval, daily, cron or once";
  return null;
}
function renderJob(j) {
  const meta = { id: j.id, title: j.title || j.id, enabled: j.enabled !== false, mode: j.mode || "task",
    schedule: j.schedule, ...(j.owner ? { owner: j.owner } : {}), delivery: [{ chat_id: "main" }] };
  return `---\n${YAML.stringify(meta).trimEnd()}\n---\n${String(j.instructions || "").trim()}\n`;
}
function findJob(ws, id) {
  for (const f of jobFiles(ws)) {
    try { const j = parseJob(fs.readFileSync(f, "utf8")); if (j.id === id) return { file: f, job: j }; } catch {}
  }
  return null;
}
function archive(ws, file) {
  const dir = path.join(path.dirname(path.dirname(file)), "_archive");
  fs.mkdirSync(dir, { recursive: true });
  const dest = path.join(dir, path.basename(file, ".md") + `.${nowIso().replace(/[:.]/g, "")}.md`);
  fs.renameSync(file, dest);
  return path.relative(ws, dest);
}

// ---------------------------------------------------------------- the heartbeat
// A platform job, as on Muse: listed and viewable, but the agent can't change its schedule
// or remove it. What it does is the checklist in HEARTBEAT.md, which the agent owns.

const HEARTBEAT = "heartbeat";
const HEARTBEAT_REFUSAL = "The heartbeat is the platform's job: it runs every 30 minutes and can't be changed or removed. " +
  "To change what it does, edit the checklist in HEARTBEAT.md. For another rhythm, add your own job with cron_add.";

export function checklistItems(ws) {
  const p = path.join(ws, "HEARTBEAT.md");
  if (!fs.existsSync(p)) return [];
  return fs.readFileSync(p, "utf8").replace(/<!--[\s\S]*?-->/g, "").split("\n")
    .map((l) => l.trim()).filter((l) => l && !l.startsWith("#"));
}

function heartbeatStatus(ws, db, limit) {
  const items = checklistItems(ws);
  const row = db.prepare("SELECT next_run FROM jobs WHERE id = ?").get(HEARTBEAT);
  const runs = db.prepare("SELECT scheduled_for, status, signal, reason FROM job_runs WHERE job_id = ? ORDER BY id DESC LIMIT ?").all(HEARTBEAT, limit);
  const summary = db.prepare("SELECT count(*) AS n, sum(status = 'skipped') AS skipped FROM job_runs WHERE job_id = ?").get(HEARTBEAT);
  return {
    id: HEARTBEAT, title: "Heartbeat", owner: "platform", can_change: false, enabled: true, mode: "heartbeat",
    schedule: { kind: "interval", every: "30m" }, path: "HEARTBEAT.md",
    checklist_items: items.length,
    state: items.length ? "active: runs the checklist each time" : "idle: the checklist is empty, so each run is skipped at no cost",
    next_run: row ? row.next_run : null, runs: summary.n, skipped: summary.skipped || 0,
    recent_runs: runs,
  };
}

// ---------------------------------------------------------------- proactivity

function prefs(ws) {
  const text = fs.existsSync(path.join(ws, "PROACTIVE_PREFERENCES.md")) ? fs.readFileSync(path.join(ws, "PROACTIVE_PREFERENCES.md"), "utf8") : "";
  const cap = Number((text.match(/daily cap:\s*(\d+)/i) || [])[1] ?? 3);
  const q = text.match(/quiet hours:\s*(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})/i);
  return { cap, quiet: q ? [Number(q[1]) * 60 + Number(q[2]), Number(q[3]) * 60 + Number(q[4])] : [22 * 60, 7 * 60] };
}
function localDay(ws) {
  let tz = "UTC";
  try { tz = JSON.parse(fs.readFileSync(path.join(path.dirname(ws), "agent.json"), "utf8")).timezone || "UTC"; } catch {}
  return new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
}

export default definePluginEntry({
  id: "muse-scheduler",
  name: "Anamnesis scheduler and proactivity",
  description: "Job files, job_finish and proactivity selection",
  register(api) {
    const listed = new Set();   // sessions that have called cron_list
    const wsOf = (ctx) => (ctx && ctx.workspaceDir) || api.runtime.agent.resolveAgentWorkspaceDir(api.runtime.config.current(), (ctx && ctx.agentId) || "main");
    const tool = (name, description, parameters, fn) => api.registerTool((ctx) => ({
      name, description, parameters, catalogMode: "direct-only",
      async execute(id, params) {
        try { return ok(fn(wsOf(ctx), params, ctx || {}, id)); }
        catch (e) { return ok({ error: String(e && e.message || e) }); }
      },
    }));
    const logChange = (ws, jobId, op, ctx, params) =>
      store(ws).prepare("INSERT INTO job_changes (at, job_id, op, session_key, tool_call) VALUES (?, ?, ?, ?, ?)")
        .run(nowIso(), jobId, op, ctx.sessionKey || null, JSON.stringify({ tool: `cron_${op}`, params }));

    const scheduleSchema = Type.Object({
      kind: Type.String({ description: "interval | daily | cron | once" }),
      every: Type.Optional(Type.String({ description: "for interval: 15m, 2h, 1d" })),
      at: Type.Optional(Type.String({ description: "for daily: HH:MM; for once: ISO time" })),
      cron: Type.Optional(Type.String({ description: "for cron: 5 fields" })),
      timezone: Type.Optional(Type.String()),
    });

    tool("cron_list", "List your background schedule: the platform's heartbeat (its checklist, last run and why it was skipped) and your own jobs. Call this before cron_add, so you don't create a duplicate.",
      Type.Object({}), (ws, _p, ctx) => {
        listed.add(ctx.sessionKey || "?");
        const jobs = jobFiles(ws).map((f) => {
          try { const j = parseJob(fs.readFileSync(f, "utf8")); return { id: j.id, title: j.title, enabled: j.enabled !== false, mode: j.mode || "task", schedule: j.schedule, path: path.relative(ws, f) }; }
          catch (e) { return { path: path.relative(ws, f), error: String(e.message) }; }
        });
        const db = store(ws);
        const runs = db.prepare("SELECT job_id, max(finished) AS last, count(*) AS n FROM job_runs GROUP BY job_id").all();
        const by = Object.fromEntries(runs.map((r) => [r.job_id, r]));
        const last = db.prepare("SELECT status, signal, reason FROM job_runs WHERE job_id = ? ORDER BY id DESC LIMIT 1");
        const hb = heartbeatStatus(ws, db, 1);
        const { recent_runs, ...heartbeat } = hb;
        return {
          heartbeat: { ...heartbeat, last_run: recent_runs[0] || null },
          jobs: jobs.map((j) => ({ ...j, last_run: by[j.id] && by[j.id].last, runs: by[j.id] ? by[j.id].n : 0, last_result: (j.id && last.get(j.id)) || null })),
        };
      });

    tool("cron_view", "Show one job's file and its recent runs, including why a run was skipped. Use id \"heartbeat\" for the heartbeat.", Type.Object({ id: Type.String() }), (ws, p) => {
      if (p.id === HEARTBEAT) {
        const hb = heartbeatStatus(ws, store(ws), 10);
        const file = path.join(ws, "HEARTBEAT.md");
        return { ...hb, file: fs.existsSync(file) ? fs.readFileSync(file, "utf8") : "" };
      }
      const found = findJob(ws, p.id);
      if (!found) return { error: `no job ${p.id}` };
      const runs = store(ws).prepare("SELECT scheduled_for, status, signal, substr(report, 1, 300) AS report, reason FROM job_runs WHERE job_id = ? ORDER BY id DESC LIMIT 5").all(p.id);
      return { path: path.relative(ws, found.file), file: fs.readFileSync(found.file, "utf8"), recent_runs: runs };
    });

    tool("cron_add",
      "Schedule a background job. A fresh worker runs your instructions on the schedule and reports back only when there's something worth telling. Write the instructions in plain language and say when to stay quiet. Call cron_list first.",
      Type.Object({ id: Type.String({ description: "short-kebab-id" }), title: Type.String(), schedule: scheduleSchema,
        instructions: Type.String(), enabled: Type.Optional(Type.Boolean()) }),
      (ws, p, ctx) => {
        if (!listed.has(ctx.sessionKey || "?")) return { error: "Call cron_list first, then add the job if it isn't there already." };
        if (!ID_RE.test(p.id)) return { error: "id must be lowercase letters, digits and hyphens" };
        if (p.id === HEARTBEAT) return { error: HEARTBEAT_REFUSAL };
        if (findJob(ws, p.id)) return { error: `a job ${p.id} already exists; use cron_update` };
        const bad = validSchedule(p.schedule);
        if (bad) return { error: bad };
        const file = path.join(ws, "workspace", "cron.d", bucketOf(p.schedule), `${p.id}__${scheduleLabel(p.schedule)}.md`);
        fs.mkdirSync(path.dirname(file), { recursive: true });
        fs.writeFileSync(file, renderJob({ ...p, mode: "task" }));
        logChange(ws, p.id, "add", ctx, p);
        return { added: p.id, path: path.relative(ws, file) };
      });

    tool("cron_update", "Change a job: its title, schedule, instructions, or enabled (false pauses it). The old version moves to _archive/.",
      Type.Object({ id: Type.String(), title: Type.Optional(Type.String()), schedule: Type.Optional(scheduleSchema),
        instructions: Type.Optional(Type.String()), enabled: Type.Optional(Type.Boolean()) }),
      (ws, p, ctx) => {
        if (p.id === HEARTBEAT) return { error: HEARTBEAT_REFUSAL };
        const found = findJob(ws, p.id);
        if (!found) return { error: `no job ${p.id}` };
        const job = { ...found.job, ...Object.fromEntries(Object.entries(p).filter(([, v]) => v !== undefined)) };
        const bad = validSchedule(job.schedule);
        if (bad) return { error: bad };
        const archived = archive(ws, found.file);
        const file = path.join(ws, "workspace", "cron.d", bucketOf(job.schedule), `${job.id}__${scheduleLabel(job.schedule)}.md`);
        fs.mkdirSync(path.dirname(file), { recursive: true });
        fs.writeFileSync(file, renderJob(job));
        logChange(ws, p.id, "update", ctx, p);
        return { updated: p.id, path: path.relative(ws, file), previous: archived };
      });

    tool("cron_remove", "Remove a job. Its file moves to _archive/.", Type.Object({ id: Type.String() }), (ws, p, ctx) => {
      if (p.id === HEARTBEAT) return { error: HEARTBEAT_REFUSAL };
      const found = findJob(ws, p.id);
      if (!found) return { error: `no job ${p.id}` };
      const archived = archive(ws, found.file);
      logChange(ws, p.id, "remove", ctx, p);
      return { removed: p.id, archived };
    });

    tool("job_finish",
      "End this background run. signal: nothing_to_report (the usual case: nothing new or nothing your person needs), notify (with a report for the main agent), or failed (with a reason). Then end your turn.",
      Type.Object({ signal: Type.String({ description: "nothing_to_report | notify | failed" }), report: Type.Optional(Type.String()), reason: Type.Optional(Type.String()) }),
      (ws, p, ctx) => {
        const m = String(ctx.sessionKey || "").match(/:job:([^:]+):(\d+)$/);
        if (!m) return { error: "job_finish only works in a background job run" };
        if (!["nothing_to_report", "notify", "failed"].includes(p.signal)) return { error: "signal must be nothing_to_report, notify or failed" };
        if (p.signal === "notify" && !p.report) return { error: "notify needs a report" };
        store(ws).prepare("UPDATE job_runs SET signal = ?, report = ?, reason = ? WHERE id = ? AND job_id = ? AND signal IS NULL")
          .run(p.signal, p.report || null, p.reason || null, Number(m[2]), m[1]);
        return "Recorded. End your turn now with no further text.";
      });

    tool("proactivity_read", "Read a proactivity edition: its items (with why each matters) and the background changes already made.",
      Type.Object({ edition_id: Type.Optional(Type.String()) }), (ws, p) => {
        const db = store(ws);
        const ed = p.edition_id ? db.prepare("SELECT * FROM editions WHERE id = ?").get(p.edition_id) : db.prepare("SELECT * FROM editions ORDER BY created DESC LIMIT 1").get();
        if (!ed) return { error: "no edition" };
        const sel = db.prepare("SELECT item_id, decision, reason FROM selections WHERE edition_id = ?").all(ed.id);
        return { edition_id: ed.id, items: JSON.parse(ed.items), changes: JSON.parse(ed.changes || "[]"), selections: sel };
      });

    tool("proactivity_select",
      "Decide one item of a proactivity edition: send (you will present it) or skip, with a short reason. Every item needs a decision before you say anything. Skipping is normal; a stale or already-handled item should be skipped.",
      Type.Object({ edition_id: Type.String(), item_id: Type.String(), decision: Type.String({ description: "send | skip" }), reason: Type.String() }),
      (ws, p) => {
        const db = store(ws);
        const ed = db.prepare("SELECT * FROM editions WHERE id = ?").get(p.edition_id);
        if (!ed) return { error: `no edition ${p.edition_id}` };
        const items = JSON.parse(ed.items);
        const item = items.find((i) => i.id === p.item_id);
        if (!item) return { error: `no item ${p.item_id} in ${p.edition_id}` };
        if (!["send", "skip"].includes(p.decision)) return { error: "decision must be send or skip" };
        if (!String(p.reason || "").trim()) return { error: "a reason is required" };
        let decision = p.decision, forced = null;
        if (decision === "send") {
          const { cap } = prefs(ws);
          const today = localDay(ws);
          const sent = db.prepare("SELECT count(*) AS n FROM selections WHERE decision = 'send' AND substr(at, 1, 10) = ?").get(today).n;
          if (sent >= cap) { decision = "skip"; forced = `daily cap of ${cap} unsolicited messages reached`; }
        }
        db.prepare("INSERT OR REPLACE INTO selections (edition_id, item_id, decision, reason, at, forced) VALUES (?, ?, ?, ?, ?, ?)")
          .run(p.edition_id, p.item_id, decision, p.reason, `${localDay(ws)}T${new Date().toISOString().slice(11)}`, forced);
        const done = db.prepare("SELECT item_id, decision FROM selections WHERE edition_id = ?").all(p.edition_id);
        const left = items.filter((i) => !done.some((d) => d.item_id === i.id)).map((i) => i.id);
        const out = { recorded: { item_id: p.item_id, decision, ...(forced ? { overridden: forced } : {}) }, undecided: left };
        if (!left.length) {
          const send = done.filter((d) => d.decision === "send").map((d) => d.item_id);
          db.prepare("UPDATE editions SET status = 'delivered' WHERE id = ?").run(p.edition_id);
          out.next = send.length
            ? `All items decided. Now present each item you chose to send (${send.join(", ")}) in its own message, in your own voice, following its presentation template. Then mention the background changes listed in the edition, if any.`
            : "All items decided and none to send. End your turn with no text (call nothing_to_do).";
        }
        return out;
      });
  },
});
