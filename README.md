# Anamnesis

Self-hosted homes for Muse-style agents. Anamnesis creates new agents and migrates
existing Muse agents off Meta's harness onto an OpenClaw gateway running Muse Spark Open,
keeping their personality, knowledge and behavior.

Design: *Anamnesis: Build Design* (Claude doc). Proofs of concept and test harness:
[jruhnow/anamnesis-experiments](https://github.com/jruhnow/anamnesis-experiments).

## What works today

- `anamnesis new` creates an agent from our template; it introduces itself on first start.
- `anamnesis import` migrates a Muse export (home folder plus optional database tables);
  the agent wakes with a briefing about the move and where it left off.
- One always-on OpenClaw gateway serves every agent, with a small model proxy and
  OpenClaw's web chat, so agents never wait for a cold start. The system prompt follows
  Muse's call order and stays frozen per session, so prompt caching works; edits to the
  agent's files reach it as change notices.
- Tools: each agent can read and write its own home folder, including `files/`, the
  folder you share with it; fetch and search the web; and drive a headless browser.
- Background events (briefings, handoffs, file changes) reach the model with the
  developer role, signed so the owner's own text can't pose as one.

- Memory: recall tools (`memory_search`, `memory_get`, `memory_explain`,
  `memory_forget_person`); an hourly upkeep pass that records verified claims in the day's
  note and keeps MEMORY.md current; people pages; and nightly dreaming that rewrites the
  alignment synthesis the agent reads every turn.

- Scheduled jobs: the agent schedules its own background jobs (`cron_add` and friends);
  each run is a fresh worker that ends silently unless there's news, which reaches the
  agent as a handoff it can pass on or drop. A 30-minute heartbeat runs HEARTBEAT.md.
- Proactivity: prepared items arrive as editions; the agent decides send or skip for
  each, with quiet hours and a daily cap from PROACTIVE_PREFERENCES.md.

- Hardening: with Docker running, commands run in a sandbox container per agent (no
  network, no secrets); browser actions with outside effects ask you first; the browser's
  and web fetch's traffic goes through an egress gateway that logs it; credentials live
  only in the egress vault; `anamnesis backup` and `restore` move everything.

Not yet: hooks, connectors, messaging channels, scheduled backups. See
docs/architecture.md.

## Quick start (your own machine)

Needs git, Node 24.16+, Python 3.11+ with PyYAML, and a Together AI or Fireworks key
(`TOGETHER_API_KEY` or `FIREWORKS_API_KEY`; `ANAMNESIS_PROVIDER` picks one if both are set). Docker is
optional: with it running, agents get a sandboxed shell; without it, they have none.
Chrome or Chromium is used for the browser tool (installed if missing).

```bash
git clone https://github.com/jruhnow/anamnesis && cd anamnesis
git checkout m5-hardening                  # until the PRs are merged
python3 -m venv .venv && . .venv/bin/activate && pip install pyyaml
bash cli/install-openclaw.sh
export PATH="$PWD/cli:$PATH"
read -s TOGETHER_API_KEY && export TOGETHER_API_KEY
anamnesis new scout --person "Jeff"
anamnesis up
```

Open http://127.0.0.1:18789/, paste the gateway token `up` printed, and pair the browser
with `anamnesis openclaw pair <CODE>`. `anamnesis down` stops everything.

## Quick start (Codespaces)

1. Open the repo in a codespace. The devcontainer installs Node 24, the Docker CLI (it
   uses the Codespace's own Docker, for the sandbox) and the pinned OpenClaw
   (`2026.12.3`), and puts `anamnesis` on the PATH. A codespace made before Dec 6 needs
   **Codespaces: Rebuild Container** to pick this up.
2. Add `TOGETHER_API_KEY` as a Codespaces secret for this repo and restart the codespace,
   or in a terminal: `read -s TOGETHER_API_KEY && export TOGETHER_API_KEY`.
3. Create and start an agent:
   ```bash
   anamnesis new scout --person "Jeff"
   anamnesis up
   ```
   `up` starts the platform, prints the agent's first message, the web chat port and the
   gateway token. Agents created while it runs join without a restart.
4. Open the forwarded port 18789 from the Ports tab. Paste the gateway token, choose
   **Pair this browser**, and run the command the page shows: `anamnesis openclaw pair <CODE>`.
   Pick the agent under **Agents**.
5. Put files for the agent in `agents/scout/home/files/`.
6. `anamnesis down` stops the platform and commits every agent's home folder.

To migrate a Muse agent instead, see docs/export-from-muse.md, then:

```bash
anamnesis import echo --home ~/exports/home.zip --db ~/exports/muse-db-export/
anamnesis up
```

## Commands

| Command | Does |
|---|---|
| `anamnesis new NAME [--person P] [--display-name D]` | Create from `templates/default` |
| `anamnesis import NAME --home PATH [--db PATH]` | Migrate a Muse export (folder, .zip or .tar.gz) |
| `anamnesis up` / `down` | Start the platform (and deliver pending briefings) / stop it and commit every home |
| `anamnesis status` | Platform processes, agents, pending briefings |
| `anamnesis event NAME TEXT [--reply required]` | Send a background event to one agent |
| `anamnesis logs [gateway\|proxy\|runner\|usage\|context\|events]` | Recent logs; `usage` shows tokens and cache hits |
| `anamnesis openclaw ARGS...` | Any OpenClaw command against the platform |
| `anamnesis tick [NAME]` / `run NAME OBJECTIVE` | Run due background work now / one objective (`memory_upkeep`, `relationships`, `dreaming`) |
| `anamnesis clock [+2h \| --set ISO \| --reset]` | Move the platform clock (for trying a night in seconds) |
| `anamnesis propose NAME TITLE [--detail D] [--until ISO]` | Queue a proactivity candidate (for trying the pipeline) |
| `anamnesis secret add NAME --base URL [--header H]` / `list` / `remove` | Credentials held only by the egress gateway; prints the surrogate |
| `anamnesis backup [--out DIR]` / `restore FILE` | Full backup (set `ANAMNESIS_BACKUP_KEY` to encrypt); restore into an empty folder |

Agents live in `agents/NAME/` (gitignored): `home/` (the agent's files, its own git
repo, with `files/` shared with you), `archive/` (import originals), `pending/`. The
gateway's config, state, logs and `secrets.env` are in `agents/.platform/`.

## Tests

```bash
bash cli/install-openclaw.sh
tests/e2e.sh             # about two minutes; uses the stub model, no API key
tests/scenarios_m3.sh    # memory scenarios S2, S3, S4, S9 on the test clock
tests/scenarios_m4.sh    # jobs, heartbeat, proactivity, quiet hours, restart (S5, S6, S12)
tests/scenarios_m5.sh    # sandbox, approvals, injection, egress, secrets, restore (S10, S11, S13)
tests/codespace_sim.sh   # all of the above inside a Codespace-like container (needs Docker)
```
