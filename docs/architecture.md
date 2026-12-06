# Architecture

How the build design maps to this repo today. Section numbers refer to *Anamnesis: Build
Design*.

```
 owner (web chat) ──▶ OpenClaw gateway (one, always on) ──▶ llm-proxy ──▶ Together AI
                        │  agents: scout, echo, ...           │ developer-role events,
                        │  muse-context, muse-runner          │ key, usage log
                        │  browser (headless Chromium), web_fetch, web_search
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
| First tools | `cli/anamnesis` (`CORE_TOOLS`) | 11 | File tools confined to the home folder, `web_fetch`, `web_search` (DuckDuckGo), `browser`; no `exec` until the sandbox |

## Not built yet

Scheduler and workers (7), memory upkeep, claims and index (8), objectives and dreaming
(9), proactivity (10), connectors (11), sandbox and egress (12), Postgres (4), fidelity
probes (14).

## Measured (stub model, Dec 6)

- Gateway boot: about 12 s warm until it accepts events (about 22 s the first time), plus
  about 5 s for plugins. Only on a gateway restart; agents themselves don't cold-start.
- Idle memory: 1.9 GB with 1 agent, 2.0 GB with 10, 2.1 GB with 25 (about 6 MB per agent).
