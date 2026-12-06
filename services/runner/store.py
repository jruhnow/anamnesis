"""The per-agent store (agents/NAME/anamnesis.db). Schema in schema.sql, shared with the plugins."""
import datetime as dt
import hashlib
import json
import secrets
import sqlite3
from pathlib import Path

PLUGINS = Path(__file__).resolve().parents[2] / "plugins"
SCHEMA = (PLUGINS / "muse-memory" / "schema.sql").read_text() + "\n" + (PLUGINS / "muse-scheduler" / "schema.sql").read_text()


def iso(t):
    return t.isoformat(timespec="seconds")


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(str(path), timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA busy_timeout = 10000")
        self.db.executescript(SCHEMA)

    def q(self, sql, *args):
        return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def one(self, sql, *args):
        r = self.db.execute(sql, args).fetchone()
        return dict(r) if r else None

    def x(self, sql, *args):
        return self.db.execute(sql, args)

    # -- objective state and leases
    def state(self, objective):
        return self.one("SELECT * FROM objective_state WHERE objective = ?", objective) or {"objective": objective}

    def set_state(self, objective, **kv):
        cur = self.state(objective)
        cur.update(kv)
        self.x("INSERT OR REPLACE INTO objective_state (objective, watermark, last_run, next_due, lease_until) VALUES (?, ?, ?, ?, ?)",
               objective, cur.get("watermark"), cur.get("last_run"), cur.get("next_due"), cur.get("lease_until"))

    def take_lease(self, objective, now, minutes=30):
        cur = self.state(objective)
        if cur.get("lease_until") and cur["lease_until"] > iso(dt.datetime.now(dt.timezone.utc)):
            return False
        self.set_state(objective, lease_until=iso(dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=minutes)))
        return True

    def release_lease(self, objective):
        self.set_state(objective, lease_until=None)

    # -- runs and step outputs (a rerun on the same evidence changes nothing)
    def start_run(self, objective, now):
        return self.x("INSERT INTO objective_runs (objective, started, status) VALUES (?, ?, 'running')", objective, iso(now)).lastrowid

    def finish_run(self, run_id, now, status, evidence=None, changed=None, measure=None, error=None):
        self.x("UPDATE objective_runs SET finished = ?, status = ?, evidence = ?, changed_steps = ?, measure = ?, error = ? WHERE id = ?",
               iso(now), status, json.dumps(evidence) if evidence is not None else None,
               json.dumps(changed) if changed is not None else None, json.dumps(measure) if measure is not None else None, error, run_id)

    def cached_step(self, objective, step, input_hash):
        r = self.one("""SELECT s.output FROM step_outputs s JOIN objective_runs r ON r.id = s.run_id
                        WHERE r.objective = ? AND s.step = ? AND s.input_hash = ? ORDER BY s.run_id DESC LIMIT 1""",
                     objective, step, input_hash)
        return json.loads(r["output"]) if r else None

    def save_step(self, run_id, step, input_hash, output):
        text = json.dumps(output, sort_keys=True)
        self.x("INSERT OR REPLACE INTO step_outputs (run_id, step, input_hash, output_hash, output) VALUES (?, ?, ?, ?, ?)",
               run_id, step, input_hash, hashlib.sha256(text.encode()).hexdigest(), text)

    # -- transcript
    def transcript_after(self, seq, roles=("user", "assistant")):
        marks = ",".join("?" * len(roles))
        return self.q(f"SELECT * FROM transcript WHERE seq > ? AND role IN ({marks}) ORDER BY seq", int(seq or 0), *roles)

    def max_seq(self):
        r = self.one("SELECT max(seq) AS m FROM transcript")
        return (r and r["m"]) or 0

    # -- claims
    def active_claims(self):
        return self.q("SELECT * FROM claims WHERE status = 'active' ORDER BY first_seen")

    def claims_since(self, when):
        return self.q("SELECT * FROM claims WHERE first_seen >= ? OR reinforced_at >= ? ORDER BY first_seen", when, when)

    def new_claim_id(self):
        while True:
            cid = "c_" + secrets.token_hex(4)
            if not self.one("SELECT 1 FROM claims WHERE id = ?", cid):
                return cid

    def background_read(self, now, objective, what, purpose):
        self.x("INSERT INTO background_reads (at, objective, what, purpose) VALUES (?, ?, ?, ?)", iso(now), objective, what, purpose)
