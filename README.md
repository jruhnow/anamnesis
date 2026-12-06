# Anamnesis

Self-hosted homes for Muse-style agents. Anamnesis creates new agents and migrates
existing Muse agents off Meta's harness onto an OpenClaw gateway running Muse Spark Open,
keeping their personality, knowledge and behavior.

Design: *Anamnesis: Build Design* (Claude doc). Proofs of concept and test harness:
[jruhnow/anamnesis-experiments](https://github.com/jruhnow/anamnesis-experiments).

## What works today (core slice)

- `anamnesis new` creates an agent from our template; it introduces itself on first start.
- `anamnesis import` migrates a Muse export (home folder plus optional database tables);
  the agent wakes with a briefing about the move and where it left off.
- Each agent runs as its own OpenClaw gateway plus a small model proxy, with OpenClaw's
  web chat. The system prompt follows Muse's call order and stays frozen per session, so
  prompt caching works; edits to the agent's files reach it as change notices.
- Background events (briefings, handoffs, file changes) reach the model with the
  developer role, signed so the owner's own text can't pose as one.

Not yet: scheduled jobs, memory upkeep and dreaming, proactivity, connectors, sandboxing,
Postgres. See docs/architecture.md.

## Quick start (Codespaces)

1. Open the repo in a codespace. The devcontainer installs Node 24 and the pinned
   OpenClaw (`2026.12.3`) and puts `anamnesis` on the PATH.
2. Add `TOGETHER_API_KEY` as a Codespaces secret for this repo and restart the codespace,
   or in a terminal: `read -s TOGETHER_API_KEY && export TOGETHER_API_KEY`.
3. Create and start an agent:
   ```bash
   anamnesis new scout --person "Jeff"
   anamnesis up scout
   ```
   `up` prints the agent's first message, the web chat port and its gateway token.
4. Open the forwarded port (18789 for the first agent) from the Ports tab. Paste the
   gateway token, choose **Pair this browser**, and run the command the page shows:
   `anamnesis openclaw scout pair <CODE>`.
5. `anamnesis down scout` stops it and commits its home folder.

To migrate a Muse agent instead, see docs/export-from-muse.md, then:

```bash
anamnesis import echo --home ~/exports/home.zip --db ~/exports/muse-db-export/
anamnesis up echo
```

## Commands

| Command | Does |
|---|---|
| `anamnesis new NAME [--person P] [--display-name D]` | Create from `templates/default` |
| `anamnesis import NAME --home PATH [--db PATH]` | Migrate a Muse export (folder, .zip or .tar.gz) |
| `anamnesis up NAME` / `down NAME` | Start (and deliver pending briefings) / stop and commit |
| `anamnesis status [NAME]` | Running agents, ports, pending briefings |
| `anamnesis event NAME TEXT [--reply required]` | Send a background event |
| `anamnesis logs NAME [gateway\|proxy\|usage\|context\|runner]` | Recent logs; `usage` shows tokens and cache hits |
| `anamnesis openclaw NAME ARGS...` | Any OpenClaw command against that agent |

Agents live in `agents/NAME/` (gitignored): `home/` (the agent's files, its own git
repo), `state/` (OpenClaw), `archive/` (import originals), `secrets.env`.

## Tests

```bash
bash cli/install-openclaw.sh
tests/e2e.sh        # about a minute; uses the stub model, no API key
```
