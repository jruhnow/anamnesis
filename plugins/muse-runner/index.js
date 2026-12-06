// Anamnesis runner plugin (POCs 3-4, core slice).
//
// POST /anamnesis/event  {"agent": "NAME", "text": "...", "source": "runtime.migration", "reply": "optional"|"required"}
//   Header x-anamnesis-token must equal ANAMNESIS_RUNNER_TOKEN.
// The text is signed and run as a turn in that agent's main session. With reply "optional" the
// agent may end silently (POC 3). The model proxy gives the event the developer role.
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { Type } from "typebox";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";

const mainKey = (agentId) => `agent:${agentId}:main`;

function signEvent(body, secret = process.env.ANAMNESIS_EVENT_SECRET || "") {
  const sig = crypto.createHmac("sha256", secret).update(body, "utf8").digest("hex");
  return `[anamnesis-event v1 sig=${sig}]\n${body}\n[/anamnesis-event]`;
}

async function readJson(req) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  return JSON.parse(Buffer.concat(chunks).toString() || "{}");
}

export default definePluginEntry({
  id: "muse-runner",
  name: "Anamnesis runner",
  description: "Background events into the main session",
  register(api) {
    const stateDir = process.env.ANAMNESIS_STATE || path.join(process.env.OPENCLAW_STATE_DIR || ".", "anamnesis");
    fs.mkdirSync(stateDir, { recursive: true });
    const log = (o) => fs.appendFileSync(path.join(stateDir, "runner.log"), JSON.stringify({ t: Date.now(), ...o }) + "\n");

    api.registerTool({
      name: "nothing_to_do",
      catalogMode: "direct-only",
      description: "Call when a background message needs no reply to your person; then end your turn with no text.",
      parameters: Type.Object({ reason: Type.Optional(Type.String()) }),
      async execute(_id, params) {
        log({ op: "nothing_to_do", reason: params.reason || "" });
        return { content: [{ type: "text", text: "Noted. End your turn now with no text." }] };
      },
    });

    // POST /anamnesis/worker {"agent", "job_id", "run_id", "prompt", "timeoutMs"}
    // Runs one background job in a fresh session of the agent's worker (NAME-worker), which
    // has its own small tool set and must end with job_finish (design section 7).
    api.registerHttpRoute({
      path: "/anamnesis/worker",
      auth: "plugin",
      handler: async (req, res) => {
        const token = process.env.ANAMNESIS_RUNNER_TOKEN || "";
        if (!token || req.headers["x-anamnesis-token"] !== token) { res.statusCode = 401; res.end("unauthorized"); return true; }
        let body;
        try { body = await readJson(req); } catch { res.statusCode = 400; res.end("bad json"); return true; }
        const agent = body.agent, workerId = `${agent}-worker`;
        const cfg = api.runtime.config.current();
        if (!((cfg.agents && cfg.agents.entries) || {})[workerId]) { res.statusCode = 404; res.end(`no worker for ${agent}`); return true; }
        const workspaceDir = api.runtime.agent.resolveAgentWorkspaceDir(cfg, workerId);
        const sessionKey = `agent:${workerId}:job:${body.job_id}:${body.run_id}`;
        const started = Date.now();
        try {
          const result = await api.runtime.agent.runEmbeddedAgent({
            agentId: workerId, sessionKey, sessionId: crypto.randomUUID(), runId: crypto.randomUUID(), workspaceDir,
            prompt: body.prompt, timeoutMs: body.timeoutMs || 600000, terminalReplyExpectation: "optional",
          });
          const payloads = (result && (result.payloads || (result.result && result.result.payloads))) || [];
          const reply = payloads.map((p) => p.text || "").join("\n").trim();
          log({ op: "worker", agent, job: body.job_id, run: body.run_id, ms: Date.now() - started });
          res.setHeader("content-type", "application/json");
          res.end(JSON.stringify({ ok: true, reply, ms: Date.now() - started }));
        } catch (e) {
          log({ op: "worker_error", agent, job: body.job_id, error: String(e && e.stack || e) });
          res.statusCode = 500;
          res.end(JSON.stringify({ error: String(e) }));
        }
        return true;
      },
    });

    api.registerHttpRoute({
      path: "/anamnesis/event",
      auth: "plugin",
      handler: async (req, res) => {
        const token = process.env.ANAMNESIS_RUNNER_TOKEN || "";
        if (!token || req.headers["x-anamnesis-token"] !== token) { res.statusCode = 401; res.end("unauthorized"); return true; }
        let body;
        try { body = await readJson(req); } catch { res.statusCode = 400; res.end("bad json"); return true; }
        if (!body.text) { res.statusCode = 400; res.end("text required"); return true; }
        const agentId = body.agent || "main";
        const cfg = api.runtime.config.current();
        const known = (cfg.agents && cfg.agents.entries) || {};
        if (Object.keys(known).length && !known[agentId]) { res.statusCode = 404; res.end(`no agent ${agentId}`); return true; }
        const workspaceDir = api.runtime.agent.resolveAgentWorkspaceDir(cfg, agentId);
        let sessionId;
        try {
          const entry = await api.runtime.agent.session.getSessionEntryAsync({ agentId, sessionKey: mainKey(agentId) });
          sessionId = entry && (entry.sessionId || (entry.entry && entry.entry.sessionId));
        } catch (e) { log({ op: "session_lookup_failed", error: String(e) }); }
        sessionId = sessionId || crypto.randomUUID();
        const source = body.source || "runtime";
        const text = signEvent(`message_source: ${source}\n${body.text}`);
        const started = Date.now();
        try {
          const result = await api.runtime.agent.runEmbeddedAgent({
            agentId, sessionKey: mainKey(agentId), sessionId, runId: crypto.randomUUID(), workspaceDir,
            prompt: text, timeoutMs: body.timeoutMs || 300000,
            terminalReplyExpectation: body.reply === "required" ? "result-required" : "optional",
          });
          const payloads = (result && (result.payloads || (result.result && result.result.payloads))) || [];
          const reply = payloads.map((p) => p.text || "").join("\n").trim();
          log({ op: "event", agent: agentId, source, sessionId, ms: Date.now() - started, replied: Boolean(reply) });
          res.setHeader("content-type", "application/json");
          res.end(JSON.stringify({ agent: agentId, sessionId, source, reply, silent: !reply, ms: Date.now() - started }));
        } catch (e) {
          log({ op: "event_error", agent: agentId, source, error: String(e && e.stack || e) });
          res.statusCode = 500;
          res.end(JSON.stringify({ error: String(e) }));
        }
        return true;
      },
    });
  },
});
