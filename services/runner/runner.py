#!/usr/bin/env python3
"""Anamnesis runner: everything that happens outside a user turn (build design sections 7-10).

One process serves every agent on the platform. Each minute it checks each agent's
objectives (memory upkeep, relationships, dreaming) and runs the ones that are due. Time
comes from a test clock, so scenario tests can move a day forward in seconds.

Admin API on 127.0.0.1 (header x-anamnesis-token = ANAMNESIS_RUNNER_TOKEN):
  GET  /health
  GET  /clock                          -> {"now": iso, "offset_s": n}
  POST /clock    {"advance_s": n} | {"set": iso} | {"reset": true}
  POST /tick     {"agent": name?}      run whatever is due now, synchronously
  POST /run      {"agent", "objective", "force": bool}
  POST /proactivity/candidate {"agent", "title", "detail", "priority", "relevant_until", "template", "source"}

Usage: runner.py --port 18791   (environment from `anamnesis up`)
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import objectives  # noqa: E402
import scheduler  # noqa: E402
from store import Store  # noqa: E402

AGENTS = Path(os.environ.get("ANAMNESIS_AGENTS", HERE.parent.parent / "agents"))
STATE = Path(os.environ.get("ANAMNESIS_STATE", AGENTS / ".platform" / "state" / "anamnesis"))
TOKEN = os.environ.get("ANAMNESIS_RUNNER_TOKEN", "")
LOCK = threading.Lock()


# ---------------------------------------------------------------- clock

class Clock:
    """Wall time plus an offset kept on disk, so tests can advance time (design section 14)."""

    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def offset(self):
        try:
            return float(json.loads(self.path.read_text())["offset_s"])
        except (OSError, ValueError, KeyError):
            return 0.0

    def now(self):
        return dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=self.offset())

    def advance(self, seconds):
        self.path.write_text(json.dumps({"offset_s": self.offset() + float(seconds)}))

    def set(self, iso):
        target = dt.datetime.fromisoformat(iso)
        if target.tzinfo is None:
            target = target.replace(tzinfo=dt.timezone.utc)
        self.path.write_text(json.dumps({"offset_s": (target - dt.datetime.now(dt.timezone.utc)).total_seconds()}))

    def reset(self):
        self.path.write_text(json.dumps({"offset_s": 0}))


CLOCK = Clock(STATE / "clock.json")


def log(**o):
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "runner-objectives.log", "a") as f:
        f.write(json.dumps({"t": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **o}) + "\n")


# ---------------------------------------------------------------- agents

def agent_names():
    if not AGENTS.exists():
        return []
    return sorted(p.name for p in AGENTS.iterdir() if (p / "agent.json").exists())


class Agent:
    def __init__(self, name):
        self.name = name
        self.dir = AGENTS / name
        self.home = self.dir / "home"
        self.meta = json.loads((self.dir / "agent.json").read_text())
        self.store = Store(self.dir / "anamnesis.db")

    @property
    def tz(self):
        from zoneinfo import ZoneInfo
        try:
            return ZoneInfo(self.meta.get("timezone") or "UTC")
        except Exception:
            return dt.timezone.utc

    def local(self, when):
        return when.astimezone(self.tz)

    def commit(self, author, message):
        git = ["git", "-C", str(self.home)]
        subprocess.run(git + ["add", "-A"], capture_output=True)
        if subprocess.run(git + ["status", "--porcelain"], capture_output=True, text=True).stdout.strip():
            subprocess.run(git + ["-c", f"user.name={author}", "-c", "user.email=anamnesis@localhost",
                                  "commit", "-q", "-m", message], capture_output=True)
            return True
        return False


# ---------------------------------------------------------------- scheduling

def run_due(only=None, force_objective=None, force=False):
    """Run each due objective for each agent. Returns a summary list."""
    out = []
    with LOCK:
        now = CLOCK.now()
        for name in agent_names():
            if only and name != only:
                continue
            agent = Agent(name)
            for obj in objectives.ALL:
                if force_objective and obj.id != force_objective:
                    continue
                if not force and not obj.is_due(agent, now):
                    continue
                if not agent.store.take_lease(obj.id, now, minutes=30):
                    out.append({"agent": name, "objective": obj.id, "status": "leased"})
                    continue
                try:
                    result = objectives.execute(obj, agent, now)
                except Exception as e:  # one failure must not stop the others
                    result = {"status": "failed", "error": str(e)}
                    log(agent=name, objective=obj.id, error=traceback.format_exc()[-2000:])
                finally:
                    agent.store.release_lease(obj.id)
                if result.get("status") == "ok":
                    agent.commit(f"objective:{obj.id}", f"objective:{obj.id} at {now.isoformat(timespec='minutes')}")
                out.append({"agent": name, "objective": obj.id, **result})
                log(agent=name, objective=obj.id, status=result.get("status"), changed=result.get("changed_steps"))
            if force_objective:
                continue
            # Scheduled jobs, the proactivity pass and the outbox (sections 7 and 10).
            for step, fn in (("jobs", scheduler.run_due_jobs), ("proactivity", scheduler.run_proactivity), ("outbox", scheduler.deliver_outbox)):
                try:
                    r = fn(agent, now)
                except Exception as e:
                    r = {"status": "failed", "error": str(e)}
                    log(agent=name, step=step, error=traceback.format_exc()[-2000:])
                if r:
                    out.append({"agent": name, step: r})
                    log(agent=name, step=step, result=r)
    return out


def reconcile():
    now = CLOCK.now()
    for name in agent_names():
        scheduler.reconcile_after_restart(Agent(name), now)


def loop(interval):
    while True:
        try:
            run_due()
        except Exception:
            log(error=traceback.format_exc()[-2000:])
        time.sleep(interval)


# ---------------------------------------------------------------- admin API

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, obj):
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authed(self):
        if not TOKEN or self.headers.get("x-anamnesis-token") != TOKEN:
            self.reply(401, {"error": "unauthorized"})
            return False
        return True

    def body(self):
        n = int(self.headers.get("content-length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, {"ok": True, "agents": agent_names()})
        if not self.authed():
            return
        if self.path == "/clock":
            return self.reply(200, {"now": CLOCK.now().isoformat(), "offset_s": CLOCK.offset()})
        self.reply(404, {"error": "not found"})

    def do_POST(self):
        if not self.authed():
            return
        b = self.body()
        if self.path == "/clock":
            if b.get("reset"):
                CLOCK.reset()
            elif "set" in b:
                CLOCK.set(b["set"])
            else:
                CLOCK.advance(b.get("advance_s", 0))
            return self.reply(200, {"now": CLOCK.now().isoformat(), "offset_s": CLOCK.offset()})
        if self.path == "/tick":
            return self.reply(200, {"now": CLOCK.now().isoformat(), "ran": run_due(only=b.get("agent"))})
        if self.path == "/proactivity/candidate":
            if b.get("agent") not in agent_names() or not b.get("title"):
                return self.reply(400, {"error": "agent and title required"})
            return self.reply(200, {"id": scheduler.add_candidate(Agent(b["agent"]), CLOCK.now(), b)})
        if self.path == "/run":
            return self.reply(200, {"now": CLOCK.now().isoformat(),
                                    "ran": run_due(only=b.get("agent"), force_objective=b.get("objective"), force=bool(b.get("force")))})
        self.reply(404, {"error": "not found"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18791)
    ap.add_argument("--interval", type=float, default=float(os.environ.get("ANAMNESIS_RUNNER_INTERVAL", "60")))
    ap.add_argument("--no-loop", action="store_true", help="only run on /tick (tests)")
    a = ap.parse_args()
    reconcile()
    if not a.no_loop and os.environ.get("ANAMNESIS_RUNNER_LOOP", "1") != "0":
        threading.Thread(target=loop, args=(a.interval,), daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
