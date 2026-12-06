# Decision log

Newest first. Earlier decisions (M0) are in anamnesis-experiments/docs/decisions.md.

## 2026-12-06 · Open: on-demand agents

Muse appears to start each agent's VM only when needed. OpenClaw has no built-in
"always-on front, agents wake on demand" mode: one gateway serves one install, its web
chat is served by the gateway itself, and its scale-to-zero option (Cloudflare Container
behind a Durable Object) only works for webhook channels and starts from a fresh disk.
Measured: about 20 s cold start and about 2 GB idle memory per gateway. Candidate: a small
always-on Anamnesis front (web chat entry, scheduler, wake on message or due job, stop
after idle) in front of per-agent gateways. Not decided.

## 2026-12-06 · Each agent is its own gateway, started by the CLI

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
