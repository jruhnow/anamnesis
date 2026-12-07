-- Anamnesis per-agent store: agents/NAME/anamnesis.db (SQLite, WAL). Read by this plugin
-- and by services/runner/store.py.
-- Shaped after the design's Postgres schemas (section 4); see docs/decisions.md for why
-- SQLite for now. Created by whichever of the runner or a plugin opens it first.
PRAGMA journal_mode = WAL;

-- agent: the transcript as the platform saw it (mirrored from OpenClaw's agent_end).
CREATE TABLE IF NOT EXISTS transcript (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  session_key TEXT NOT NULL,
  role TEXT NOT NULL,            -- user | assistant | tool | developer
  message_source TEXT,           -- for developer events, e.g. runtime.migration
  text TEXT NOT NULL,
  msg_hash TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL
);

-- memory: verified claims (section 8).
CREATE TABLE IF NOT EXISTS claims (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,            -- fact | event | preference | person | plan | opinion
  salience TEXT NOT NULL,        -- high | medium | low
  text TEXT NOT NULL,
  quote TEXT NOT NULL,
  speaker TEXT NOT NULL,
  about TEXT,                    -- a person or group the claim is about, if any
  source_seqs TEXT NOT NULL,     -- JSON array of transcript seqs
  supersedes TEXT,
  status TEXT NOT NULL DEFAULT 'active',   -- active | superseded | forgotten
  confidence REAL NOT NULL DEFAULT 0.8,
  first_seen TEXT NOT NULL,
  reinforced_at TEXT,
  valid_until TEXT,
  source_path TEXT,
  source_line INTEGER
);

-- memory: line index over memory/YYYY-MM-DD.md and MEMORY.md (BM25 for now).
CREATE TABLE IF NOT EXISTS index_files (path TEXT PRIMARY KEY, sha TEXT NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS index_lines USING fts5(text, path UNINDEXED, line UNINDEXED, claim_id UNINDEXED);

-- objectives (section 9).
CREATE TABLE IF NOT EXISTS objective_state (
  objective TEXT PRIMARY KEY,
  watermark TEXT,                -- last transcript seq or time consumed
  last_run TEXT,
  next_due TEXT,
  lease_until TEXT
);
CREATE TABLE IF NOT EXISTS objective_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  objective TEXT NOT NULL,
  started TEXT NOT NULL,
  finished TEXT,
  status TEXT NOT NULL,          -- skipped | ok | failed
  evidence TEXT,                 -- JSON: window and counts
  changed_steps TEXT,            -- JSON array
  measure TEXT,                  -- JSON measurement card
  error TEXT
);
CREATE TABLE IF NOT EXISTS step_outputs (
  run_id INTEGER NOT NULL,
  step TEXT NOT NULL,
  input_hash TEXT NOT NULL,
  output_hash TEXT NOT NULL,
  output TEXT NOT NULL,
  PRIMARY KEY (run_id, step)
);

-- audit (section 12): background reads of the owner's data.
CREATE TABLE IF NOT EXISTS background_reads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  objective TEXT NOT NULL,
  what TEXT NOT NULL,
  purpose TEXT NOT NULL
);
