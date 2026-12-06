# Exporting an agent from Muse

Muse's own data download only bundles files the agent has shared, so the agent builds the
export itself. This worked for Mneme on Dec 4–5, 2026. Tell the agent about the move first;
it takes part in its own migration (build design, section 13).

## 1. Ask the agent for two archives

Paste this to the Muse agent, adjusting the name:

> I'm moving you to a private host I run, called Anamnesis. You'll keep your files and
> memories. Please build two archives and share each as a file I can download.
>
> **Archive 1, `home.zip`:** your whole home folder, including SOUL.md, IDENTITY.md,
> USER.md, AGENTS.md, TOOLS.md, MEMORY.md, HEARTBEAT.md, PROACTIVE_PREFERENCES.md, and the
> memory/, dreams/, workspace/ and hooks/ folders. Leave out caches, node_modules and
> tool-output folders. Add a MANIFEST.md listing every file with its size and sha256.
>
> **Archive 2, `muse-db-export.zip`:** the readable tables of your database as one JSON
> file per table, named `schema.table.json` (for example `agent.context_items.json`).
> Include at least agent.context_items, agent.agent_compactions, memory.claims,
> memory.entries, memory.entry_attributes, scheduler.jobs and the self_improvement tables.
> Page through big tables in order by their key and check row counts. Replace anything that
> looks like a credential or token with [REDACTED], keep the column. Leave out embeddings.
> Add a MANIFEST.md with row counts, your harness build, the highest seq in
> agent.context_items, and anything you couldn't read.

Download both files. Check that MANIFEST.md lists the files you expect, and keep both
archives private: they describe real people.

## 2. Import

```bash
anamnesis import NAME --home ~/Downloads/home.zip --db ~/Downloads/muse-db-export.zip
anamnesis up NAME
```

`import` copies the agent's files into `agents/NAME/home/`, leaves out Muse's platform
folders (`docs/`, `config/`, `skills/`), archives the database tables in
`agents/NAME/archive/db/`, and queues a migration briefing. The briefing tells the agent
what moved and what changed, and carries its last checkpoint summary plus the turns after
it, so it picks up where it left off.

The database archive is optional. Without it the agent still has all its files but no
"where you left off" in its briefing.

## 3. After the move

- Talk to it: check that it knows who you are, the people in your life, and recent work.
- Its continuity note lands in `memory/<date>.md`.
- Keep the Muse agent untouched until you're satisfied, then reset it in Muse's settings.
