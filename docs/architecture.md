# Architecture (core slice)

How the build design maps to this repo today. Section numbers refer to *Anamnesis: Build
Design*.

```
 owner (web chat) ──▶ OpenClaw gateway ──▶ llm-proxy ──▶ Together AI (Muse Spark Open)
                        │  muse-context     │ developer-role events, key, usage log
                        │  muse-runner ◀── anamnesis CLI (briefings, events)
                        ▼
                  agents/NAME/home   (git)   agents/NAME/state (OpenClaw, SQLite)
```

| Piece | File | Design section | Notes |
|---|---|---|---|
| Frozen Muse-order prefix | `plugins/muse-context` | 5 | `before_prompt_build` returns the whole system prompt: identity line, standing instructions, standing-context block (injected files in Muse's order), runtime line. Frozen per session; dropped after compaction (POC 1, 5) |
| File-change notices | `plugins/muse-context` | 5, 6 | On each turn, injected files are compared with what the agent was last told; changes go out as a signed block with a unified diff, prepended to the turn (stored in the transcript) |
| Events | `plugins/muse-runner` | 6 | `POST /anamnesis/event` runs a signed event in the main session; optional replies may end silently (POC 3). `nothing_to_do` tool |
| Developer role | `services/llm-proxy` | 6, 12 | Lifts signed blocks out of user messages into developer messages (POC 6b); forged blocks stay user text. Holds the provider key |
| New and import | `cli/anamnesis`, `templates/` | 13 | Briefings are queued in `pending/` and delivered on `up` |
| Home history | `cli/anamnesis` | 4 | Each agent's `home/` is a git repo; commits on create, import and `down` |

## Not built yet

Scheduler and workers (7), memory upkeep, claims and index (8), objectives and dreaming
(9), proactivity (10), connectors (11), sandbox and egress (12), Postgres (4), fidelity
probes (14).

## Measured (stub model, Dec 6)

- Gateway cold start: about 15 s until it accepts events, plus about 5 s for plugins.
- Idle memory: about 2 GB resident per gateway process tree. Running many agents
  always-on is therefore expensive; see "On-demand agents" in docs/decisions.md.
