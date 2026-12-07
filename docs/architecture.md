# Architecture

How the build design maps to this repo today. Section numbers refer to *Anamnesis: Build
Design*.

```
 owner (web chat) ──▶ OpenClaw gateway (one, always on) ──▶ llm-proxy ──▶ Together AI
                        │  agents: scout, echo, ...           │ developer-role events,
                        │  muse-context, muse-runner,         │ key, usage log
                        │  muse-memory                        ▲
                        │                  runner (objectives) ┘ (background model calls)
                        │  muse-scheduler, muse-guard
                        │  browser (headless Chromium), web_fetch ──▶ egress ──▶ internet (audited)
                        │  exec ──▶ sandbox container per agent (no network)
                        │                  ◀── anamnesis CLI (briefings, events)
                        ▼
      agents/NAME/home (git; files/ shared)      agents/.platform (config, state, logs)
```

| Piece | File | Design section | Notes |
|---|---|---|---|
| Frozen Muse-order prefix | `plugins/muse-context` | 5 | `before_prompt_build` returns the whole system prompt: identity line, standing instructions, standing-context block (injected files in Muse's order), runtime line. Frozen per session; dropped after compaction (POC 1, 5) |
| File-change notices | `plugins/muse-context` | 5, 6 | On each turn, injected files are compared with what the agent was last told; changes go out as a signed block with a unified diff, prepended to the turn (stored in the transcript) |
| Events | `plugins/muse-runner` | 6 | `POST /anamnesis/event` runs a signed event in the main session; optional replies may end silently (POC 3). `nothing_to_do` tool |
| Developer role | `services/llm-proxy` | 6, 12 | Lifts signed blocks out of user messages into developer messages (POC 6b); forged blocks stay user text. Holds the provider key |
| New and import | `cli/anamnesis`, `templates/` | 13 | Briefings are queued in `pending/` and delivered on `up` |
| Home history | `cli/anamnesis` | 4 | Each agent's `home/` is a git repo; commits on create, import and `down` |
| Shared gateway | `cli/anamnesis` (`write_config`) | 3 | One gateway, `agents.entries` per agent; new agents hot-apply; the event route takes `agent` |
| Memory tools and transcript mirror | `plugins/muse-memory` | 8 | `memory_search` (BM25 over MEMORY.md and daily notes, top 8, with claim details), `memory_get`, `memory_explain`, `memory_forget_person`; `agent_end` mirrors the transcript into `agents/NAME/anamnesis.db` |
| Runner and objectives | `services/runner` | 8, 9 | One process for all agents; test clock; objectives with an evidence gate, hashed steps, CURRENT.md and a measurement card; commits as `objective:<id>`. Admin API on port 18791 |
| Memory upkeep | `services/runner/objectives.py` | 8 | Hourly: extract claims, keep only verbatim-quoted ones, daily-note section, claim rows (reinforce, supersede), staged and pinned MEMORY.md reconciliation; edits to lines without a claim id are held |
| Relationships | same | 8 | Hourly: people and group pages and INDEX.md from claims |
| Dreaming | same | 9 | 03:00–08:00 local: raw reflection, light derived (logged background read), synthesis with every bullet cited, capped at 1,500 words |
| Jobs and workers | `plugins/muse-scheduler`, `services/runner/scheduler.py`, `/anamnesis/worker` | 7 | Job files in `workspace/cron.d/<bucket>/` (and goals' `crons/`); `cron_*` tools (list before add; changes archived and logged); each due run is a fresh `NAME-worker` session that must call `job_finish`; built-in 30-minute heartbeat skipped without a model call when HEARTBEAT.md is empty |
| Outbox and handoffs | `services/runner/scheduler.py` | 6, 7 | `notify` becomes a section 6 envelope stored as a developer event in the main session; retries with backoff; the main agent replies or calls `nothing_to_do` |
| Proactivity | same, plus `proactivity_read` / `proactivity_select` | 10 | Candidates → research worker → edition with notes → handoff; every item needs send or skip with a reason; stale items flagged; quiet hours and the daily cap from PROACTIVE_PREFERENCES.md |
| Sandbox | `cli/anamnesis` (`write_config`), `services/sandbox` | 12 | OpenClaw Docker backend, one container per agent: no network, read-only root, no capabilities, 6 GiB / 1.5 CPUs, home mounted read-write; `exec` only when it's on |
| Approvals | `plugins/muse-guard` | 12 | OpenClaw approval prompts for browser actions and tainted requests; workers refused; decisions recorded |
| Egress and credentials | `services/egress`, `anamnesis secret` | 12 | Forward proxy with private-address refusal, allowlists and an audit log; `/svc/<name>/` swaps surrogates for real credentials |
| Backup and restore | `anamnesis backup` / `restore` | 4 | One archive with a hash manifest; optional openssl encryption; restore into an empty folder |
| First tools | `cli/anamnesis` (`CORE_TOOLS`) | 11 | File tools confined to the home folder, `web_fetch`, `web_search` (DuckDuckGo), `browser`; no `exec` until the sandbox |

## Not built yet

Hooks (11), connectors (11), egress-only network for the sandbox (12), scheduled and
offsite backups (4), goals bookkeeping and the later objectives (9), embeddings and
reranking (8), Postgres (4), fidelity probes (14).

## Measured (stub model, Dec 6)

- Gateway boot: about 12 s warm until it accepts events (about 22 s the first time), plus
  about 5 s for plugins. Only on a gateway restart; agents themselves don't cold-start.
- Idle memory: 1.9 GB with 1 agent, 2.0 GB with 10, 2.1 GB with 25 (about 6 MB per agent).
