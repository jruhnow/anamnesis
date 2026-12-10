# Decision log

Newest first. Earlier decisions (M0) are in anamnesis-experiments/docs/decisions.md.

## 2026-12-10 · The heartbeat is the platform's job, and the agent knows it has one

A new agent told to own its curiosity did nothing all day, then said it had no
continuous loop. The heartbeat was running, but as a hidden job skipping an empty
checklist, and nothing told the agent it existed or that it could schedule its own jobs.
Mneme reports that on Muse the heartbeat is a system job it can see in `cron_list` but
not change or remove, with an empty checklist on a fresh agent (its own account; the tool
refusals weren't shown).

- **Explained in the standing instructions**, not the starter files, so every agent,
  including ones already running and migrated ones, gets it after a restart: the 30-minute
  heartbeat runs HEARTBEAT.md and costs nothing while it's empty; the agent owns the
  checklist; other rhythms are its own `cron_*` jobs at whatever rate fits; when the
  person asks it to take initiative, that is when to set these up.
- **Visible, not changeable.** `cron_list` and `cron_view` show the heartbeat as the
  platform's job with its checklist size, next run, recent runs and skip reasons;
  `cron_add`, `cron_update` and `cron_remove` refuse it, and a job file can't take its id.
- **HEARTBEAT.md stays empty by default**, with a comment explaining it; comments don't
  count as items. A pre-filled checklist would cost every agent about 48 model calls a day
  whether or not anyone asked for initiative.
- **Platform upgrades reach running sessions.** A session's frozen prompt records which
  version of the platform's own text it was built from, and is rebuilt once when that
  changes (one prompt-cache miss), instead of keeping the old rules until compaction.

## 2026-12-06 · Scheduler and proactivity (M4): first-version choices

- **Workers are a second OpenClaw agent per agent** (`NAME-worker`), sharing the home
  folder, with a smaller tool set (files, web, browser, memory recall, `job_finish`) and a
  fresh session per run (POC 4). Its context is the worker preamble plus the agent's
  standing files; it never sees the main transcript, and its sessions are kept out of the
  memory loops.
- **Tool names use underscores** (`cron_list`, `job_finish`, `proactivity_select`):
  OpenClaw tool names can't contain Muse's dots.
- **Catch-up:** a job missed while the platform was down runs once, not once per missed
  slot; a run left `running` by a crash is marked `requeued_after_restart` and its job
  runs again on the next tick. Editing a job's instructions keeps its next slot; changing
  its schedule recomputes it.
- **Proactivity candidates** come in through the runner's API (`anamnesis propose` for
  now). Objectives, goals and job results will feed it as they gain handoffs. A research
  worker checks each candidate and reports an edition; the platform drops what it says is
  no longer true, marks stale items, and holds editions during quiet hours.
- **The daily cap is enforced in `proactivity_select`**: a send past the cap is recorded
  as a skip with the override reason, so the agent sees it and the record shows why.
- **Hooks (polling scripts) wait for the sandbox (M5).** They're agent-written code; until
  `exec` runs in a sandbox, they'd run on the host.
- **Owner-session check** (Muse skips heartbeats when it can't confirm the owner's session)
  is not built: the web chat has no such state yet. Revisit with messaging channels.

## 2026-12-06 · Memory loops (M3): how the first version differs from the design

- **Store: SQLite per agent, not Postgres.** `agents/NAME/anamnesis.db` (schema in
  `plugins/muse-memory/schema.sql`, tables shaped after section 4). One file per agent
  keeps an agent portable as one folder and needs no database server in a Codespace.
  Postgres comes back if we need cross-agent queries or the compose stack wants it.
- **Transcript mirror via `agent_end`.** The memory loops read our own copy of the
  transcript, written by the muse-memory plugin after each run, instead of OpenClaw's
  internal session store (documented plugin APIs only). Messages are keyed by session,
  role, time and text, because OpenClaw redelivers the whole session each run.
- **Search: BM25 (SQLite FTS5) over the same lines Muse indexes**, top 8. The design's
  all-MiniLM embeddings and jina reranker are not in yet; they need model downloads and an
  embed service. Search reindexes changed files lazily when called.
- **Relationships without a model call.** People and group pages list the active claims
  about them, each citing its daily-note line; Muse's pages are likely richer prose.
- **Dreaming runs between 03:00 and 08:00 the owner's local time.** A night missed
  entirely (platform down until after 08:00) is skipped, not caught up.
- **Forgetting a person** removes their page, index line, claims (marked forgotten, text
  blanked) and the lines naming them in MEMORY.md and the daily notes. Their mentions in
  the mirrored transcript stay, as the transcript is the record of what was said.
- **Test clock.** The runner reads time from a clock file the scenario tests can move
  (`anamnesis clock +1h`), so a night runs in seconds (design section 14).

## 2026-12-06 · First tools: a shared folder, the web and a browser (M2)

Every agent gets OpenClaw's file tools confined to its home folder
(`tools.fs.workspaceOnly`), with `files/` as the folder it shares with its person
(not versioned in the home's git), plus `web_fetch`, `web_search` (DuckDuckGo, no key) and
the `browser` tool (headless Chromium, agent-only profile). No shell yet: `exec` waits for
the sandbox in M5, because without it commands run on the host. An explicit
`browser.ssrfPolicy` blocks private addresses, so the browser can't reach the gateway or
the model proxy on loopback. Tool Search is off while the set is this small.

## 2026-12-06 · One shared gateway for all agents (replaces one gateway per agent)

OpenClaw runs many isolated agents in one gateway process, each with its own workspace,
transcripts and auth. Measured with the stub model: boot about 12 s warm (about 22 s on
the very first run); idle memory 1.9 GB for 1 agent, 2.0 GB for 10, 2.1 GB for 25, so
about 6 MB per extra agent. The gateway stays up, so an agent never waits on a cold start;
the 12 s only happens on a gateway restart (upgrade, crash), where the chat shows the
agent as busy. This closes the "on-demand agents" question below. Trade-off: agents share
one process, so a crash or a bad plugin affects all of them; the context plugin now reads
each agent's name from `agents/NAME/agent.json`; per-agent sandboxes come with M5. Agents
created while the platform runs are hot-applied (`agents.ownership: "explicit"`).

## 2026-12-06 · Superseded: on-demand agents

Muse appears to start each agent's VM only when needed. OpenClaw has no built-in
"always-on front, agents wake on demand" mode: one gateway serves one install, its web
chat is served by the gateway itself, and its scale-to-zero option (Cloudflare Container
behind a Durable Object) only works for webhook channels and starts from a fresh disk.
Measured: about 20 s cold start and about 2 GB idle memory per gateway. Candidate: a small
always-on Anamnesis front (web chat entry, scheduler, wake on message or due job, stop
after idle) in front of per-agent gateways. Not decided.

## 2026-12-06 · Superseded: each agent is its own gateway, started by the CLI

One OpenClaw gateway and one model proxy per agent, as local processes. Keeps agents
isolated (files, transcripts, secrets) and matches Muse's one-VM-per-agent shape. Docker
Compose comes with the sandbox work.

## 2026-12-06 · Signed events and a model proxy for the developer role

OpenClaw sends injected turns as user-role messages. Events are signed with a per-agent
secret; the proxy lifts valid ones into developer messages. Avoids patching OpenClaw and
keeps the provider key out of the gateway.

## 2026-12-06 · File-change notices ride on the next turn

OpenClaw stores context prepended by `before_prompt_build` in the transcript, so a notice
added to the owner's next turn stays in place for caching and later replay, as Muse's do.
No extra model call is spent on a notice by itself.
