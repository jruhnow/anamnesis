-- Scheduler and proactivity tables in agents/NAME/anamnesis.db (design sections 7 and 10).
-- Read by this plugin and by services/runner/store.py.
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  path TEXT NOT NULL,            -- relative to the home folder
  sha TEXT NOT NULL,
  title TEXT,
  enabled INTEGER NOT NULL DEFAULT 1,
  mode TEXT NOT NULL DEFAULT 'task',          -- task | heartbeat | proactivity
  schedule TEXT NOT NULL,        -- JSON
  owner TEXT,
  next_run TEXT,
  last_run TEXT,
  error TEXT                     -- why the file didn't validate, if it didn't
);
CREATE TABLE IF NOT EXISTS job_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT NOT NULL,
  scheduled_for TEXT NOT NULL,
  started TEXT,
  finished TEXT,
  status TEXT NOT NULL,          -- queued | running | done | failed | skipped | requeued_after_restart
  signal TEXT,                   -- nothing_to_report | notify | failed
  report TEXT,
  reason TEXT
);
CREATE TABLE IF NOT EXISTS job_changes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  job_id TEXT NOT NULL,
  op TEXT NOT NULL,              -- add | update | remove
  session_key TEXT,
  tool_call TEXT                 -- JSON of the call that made the change
);
CREATE TABLE IF NOT EXISTS delivery_outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created TEXT NOT NULL,
  source TEXT NOT NULL,          -- scheduler.cron | runtime.self_improvement | ...
  ref TEXT,                      -- job run id or edition id
  text TEXT NOT NULL,            -- the envelope
  status TEXT NOT NULL DEFAULT 'pending',     -- pending | delivered | held
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt TEXT,
  delivered_at TEXT,
  reply TEXT,
  error TEXT
);

-- proactivity
CREATE TABLE IF NOT EXISTS proactive_candidates (
  id TEXT PRIMARY KEY,
  created TEXT NOT NULL,
  source TEXT NOT NULL,
  title TEXT NOT NULL,
  detail TEXT,
  priority TEXT NOT NULL DEFAULT 'regular',  -- high | regular
  relevant_until TEXT,
  template TEXT,
  status TEXT NOT NULL DEFAULT 'open'        -- open | in_edition | expired
);
CREATE TABLE IF NOT EXISTS editions (
  id TEXT PRIMARY KEY,
  created TEXT NOT NULL,
  items TEXT NOT NULL,           -- JSON
  changes TEXT,                  -- JSON ledger of background changes already made
  status TEXT NOT NULL DEFAULT 'pending'     -- pending | delivered | held
);
CREATE TABLE IF NOT EXISTS selections (
  edition_id TEXT NOT NULL,
  item_id TEXT NOT NULL,
  decision TEXT NOT NULL,        -- send | skip
  reason TEXT NOT NULL,
  at TEXT NOT NULL,
  forced TEXT,                   -- why the platform overrode the agent (cap, quiet hours)
  PRIMARY KEY (edition_id, item_id)
);
