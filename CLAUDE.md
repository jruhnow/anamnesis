# Rules for agents working in this repo

This repo is the Anamnesis platform: it creates agents and migrates Muse agents onto a
self-hosted OpenClaw gateway. Design: *Anamnesis: Build Design*; experiments and POCs:
jruhnow/anamnesis-experiments.

- Never commit agent instances (`agents/`), Muse exports, transcripts, memory files or
  anything naming real people. Tests use invented fixtures in `tests/fixtures/`.
- Never commit Meta's prompt or skill text. Templates and instructions here are our own
  wording.
- Never commit credentials. Keys come from the environment or an instance's `secrets.env`,
  which is gitignored.
- OpenClaw is pinned (see README). Plugins use only documented plugin APIs; if a change
  needs OpenClaw internals, record it in docs/decisions.md first.
- `tests/e2e.sh` and the `tests/scenarios_*.sh` suites must pass against the stub model before pushing,
  both directly and inside `tests/codespace_sim.sh` (both Docker modes), which reproduces how a
  Codespace runs them. A change that only passes on a plain host isn't done.
