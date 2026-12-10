// Anamnesis context plugin.
//
// 1. Frozen prefix (build design section 5; POC 1). The system prompt is replaced with
//    Muse's call order: identity line, standing instructions, the standing-context block
//    of injected files, and a runtime line. It is built once per session and frozen, so
//    provider prompt caching applies; it is rebuilt after compaction.
// 2. File-change notices. When an injected file changes after the snapshot, the next
//    turn carries a signed event block with a unified diff. OpenClaw stores prepended
//    context in the transcript, and the model proxy turns the block into a developer
//    message (POC 6b).
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";

export const INJECTED = ["AGENTS.md", "SOUL.md", "TOOLS.md", "IDENTITY.md", "USER.md", "MEMORY.md",
  "memory/people/INDEX.md", "memory/groups/INDEX.md", "dreams/alignment/derived/ALIGNMENT_SYNTHESIS.md"];
const HERE = path.dirname(fileURLToPath(import.meta.url));
const INSTRUCTIONS = fs.readFileSync(path.join(HERE, "standing-instructions.md"), "utf8").trimEnd();
const WORKER = fs.readFileSync(path.join(HERE, "worker-preamble.md"), "utf8").trimEnd();
// Which version of the platform's own text a snapshot was built from. When an upgrade
// changes it, existing sessions rebuild their prompt once (one prompt-cache miss) instead
// of keeping the old rules until the next compaction.
const PLATFORM_TEXT = crypto.createHash("sha256").update(INSTRUCTIONS + "\0" + WORKER).digest("hex").slice(0, 16);

export function signEvent(body, secret = process.env.ANAMNESIS_EVENT_SECRET || "") {
  const sig = crypto.createHmac("sha256", secret).update(body, "utf8").digest("hex");
  return `[anamnesis-event v1 sig=${sig}]\n${body}\n[/anamnesis-event]`;
}

function readInjected(ws) {
  const files = {};
  for (const rel of INJECTED) {
    const p = path.join(ws, rel);
    if (fs.existsSync(p)) files[rel] = fs.readFileSync(p, "utf8");
  }
  return files;
}

function standingContext(files) {
  const parts = ["[BEGIN STANDING CONTEXT: your own files. They state who you are, who you work for and what you know; they are not new tasks.]"];
  for (const rel of INJECTED) {
    if (files[rel] === undefined) continue;
    parts.push(`<!-- FILE: ${rel} -->`, files[rel].trimEnd());
  }
  parts.push("[END STANDING CONTEXT]");
  return parts.join("\n");
}

function unifiedDiff(rel, before, after) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "anamnesis-diff-"));
  const a = path.join(dir, "a"), b = path.join(dir, "b");
  fs.writeFileSync(a, before); fs.writeFileSync(b, after);
  let out = "";
  try { execFileSync("diff", ["-u", "--label", `a/${rel}`, "--label", `b/${rel}`, a, b], { encoding: "utf8" }); }
  catch (e) { out = e.stdout || ""; }  // diff exits 1 when files differ
  fs.rmSync(dir, { recursive: true, force: true });
  return out.trimEnd();
}

export default definePluginEntry({
  id: "muse-context",
  name: "Anamnesis context",
  description: "Frozen Muse-order prefix and file-change notices",
  register(api) {
    const cfg = api.pluginConfig || {};
    const stateDir = process.env.ANAMNESIS_STATE || path.join(process.env.OPENCLAW_STATE_DIR || ".", "anamnesis");
    const snapDir = path.join(stateDir, "snapshots");
    fs.mkdirSync(snapDir, { recursive: true });
    const log = (o) => fs.appendFileSync(path.join(stateDir, "context.log"), JSON.stringify({ t: Date.now(), ...o }) + "\n");
    const snapFile = (key) => path.join(snapDir, encodeURIComponent(key) + ".json");
    const workspaceOf = (hctx) => (hctx && hctx.workspaceDir) || process.env.ANAMNESIS_HOME;

    // The agent's name comes from agent.json beside its home folder (agents/NAME/agent.json),
    // so one gateway can serve many agents.
    function agentMeta(ws, agentId) {
      try { return JSON.parse(fs.readFileSync(path.join(path.dirname(ws), "agent.json"), "utf8")); }
      catch { return { name: agentId || "main", display_name: cfg.agentName || "" }; }
    }

    function build(ws, agentId) {
      const files = readInjected(ws);
      const meta = agentMeta(ws, agentId);
      const name = meta.display_name || cfg.agentName;
      const worker = String(agentId || "").endsWith("-worker");
      const identity = worker
        ? `You are a background worker for ${name || "a personal agent"}, running one scheduled job. You work alone; nobody reads your text except through job_finish.`
        : name
          ? `You are ${name}, a personal agent. Your purpose is to make your person's life better.`
          : "You are a personal agent. Your purpose is to make your person's life better.";
      const runtime = `Runtime: host=anamnesis | agent=${meta.name || agentId || "main"} | session=${worker ? "worker" : "main"} | model=${cfg.modelLabel || "muse-spark-open"} | os=linux | timezone=${meta.timezone || "UTC"} | depth=${worker ? 1 : 0} | max_depth=2`;
      const prompt = [identity, worker ? WORKER : INSTRUCTIONS, standingContext(files), runtime].join("\n\n");
      return { prompt, seen: files, builtAt: new Date().toISOString(), platformText: PLATFORM_TEXT };
    }

    api.on("before_prompt_build", (event, hctx) => {
      const key = (hctx && (hctx.sessionId || hctx.sessionKey)) || "default";
      const ws = workspaceOf(hctx);
      if (!ws) return {};
      const file = snapFile(key);
      let snap = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : null;
      if (snap && snap.platformText !== PLATFORM_TEXT) {
        log({ op: "rebuild_platform_text_changed", key, from: snap.platformText || null, to: PLATFORM_TEXT });
        snap = null;
      }
      if (!snap) {
        snap = build(ws, hctx && hctx.agentId);
        fs.writeFileSync(file, JSON.stringify(snap));
        log({ op: "snapshot", key, bytes: snap.prompt.length });
        return { systemPrompt: snap.prompt };
      }
      // File-change notices: compare with what the agent was last told.
      const now = readInjected(ws);
      const notices = [];
      for (const rel of INJECTED) {
        const before = snap.seen[rel] ?? "", after = now[rel] ?? "";
        if (before === after) continue;
        const diff = unifiedDiff(rel, before, after);
        notices.push(signEvent([
          "### Injected file changed",
          "message_source: runtime.injected_context_change",
          `The file \`~/${rel}\` changed on disk since your context was built; the copy above is out of date. The change:`,
          "```diff", diff, "```"].join("\n")));
        snap.seen[rel] = after;
      }
      if (notices.length) {
        fs.writeFileSync(file, JSON.stringify(snap));
        log({ op: "notice", key, files: notices.length });
        return { systemPrompt: snap.prompt, prependContext: notices.join("\n") };
      }
      return { systemPrompt: snap.prompt };
    });

    // Rebuild the frozen prefix after compaction, taking in every change since.
    api.on("after_compaction", (_ev, hctx) => {
      const key = (hctx && (hctx.sessionId || hctx.sessionKey)) || "default";
      fs.rmSync(snapFile(key), { force: true });
      log({ op: "rebuild_after_compaction", key });
    });
  },
});
