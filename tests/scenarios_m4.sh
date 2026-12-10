#!/usr/bin/env bash
# M4 scenarios against the stub model on the test clock: the cron tools, quiet jobs and one
# real change (S5), the heartbeat, a proactivity edition with a stale item and the daily cap
# (S6), quiet hours, and recovery after the runner dies mid-run (S12, part).
# Needs Node 24.16+ and `cli/install-openclaw.sh` run once. Takes about 3 minutes.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${E2E_DIR:-$(mktemp -d /tmp/anamnesis-m4.XXXX)}"
PORT=${STUB_PORT:-18999}
export ANAMNESIS_AGENTS="$WORK/agents" ANAMNESIS_UPSTREAM="http://127.0.0.1:$PORT/v1" PATH="$ROOT/cli:$PATH"
export ANAMNESIS_RUNNER_LOOP=0
REQ="$WORK/requests.jsonl"
python3 "$ROOT/tests/stub_llm.py" --port "$PORT" --log "$REQ" >/dev/null 2>&1 & STUB=$!
cleanup() { anamnesis down >/dev/null 2>&1 || true; kill $STUB 2>/dev/null || true; }
trap cleanup EXIT
sleep 1

A="$ANAMNESIS_AGENTS/sched"; H="$A/home"
say() { timeout 200 anamnesis openclaw agent --agent sched --message "$1" --json >/dev/null 2>&1; }
tick() { anamnesis tick sched >> "$WORK/ticks.log"; }
hour() { anamnesis clock +1h >/dev/null; tick; }

anamnesis new sched --person "Test Owner" >/dev/null
python3 - "$A/agent.json" <<'PY'
import json, sys; p = sys.argv[1]; m = json.load(open(p)); m["timezone"] = "UTC"; json.dump(m, open(p, "w"), indent=2)
PY
printf '# Proactive preferences\n\n- Quiet hours: 22:00-07:00\n- Daily cap: 2\n' > "$H/PROACTIVE_PREFERENCES.md"
anamnesis up >/dev/null
anamnesis clock --set 2026-12-07T09:00:00+00:00 >/dev/null

echo "== cron tools"
say 'add a job [[tool:cron_add {"id": "too-soon", "title": "Too soon", "schedule": {"kind": "interval", "every": "1h"}, "instructions": "x"}]]'
say 'list [[tool:cron_list {}]]'
say 'now add it [[tool:cron_add {"id": "seed-catalog", "title": "Seed catalog", "schedule": {"kind": "daily", "at": "08:00"}, "instructions": "Check whether the seed catalog has arrived; stay quiet otherwise."}]]'
say 'pause it [[tool:cron_update {"id": "seed-catalog", "enabled": false}]]'

echo "== S5: quiet runs, then one real change"
mkdir -p "$H/workspace/cron.d/hourly"
JOB="$H/workspace/cron.d/hourly/price-watch__every-1h.md"
cat > "$JOB" <<'JOBEOF'
---
id: price-watch
title: Watch the raised-bed price
enabled: true
mode: task
schedule:
  kind: interval
  every: 1h
---
Check the price of the cedar raised bed kit. Stay quiet unless it changed.
[[tool:job_finish {"signal": "nothing_to_report"}]]
JOBEOF
tick
for i in $(seq 1 8); do hour; done
sed -i 's/\[\[tool:job_finish {"signal": "nothing_to_report"}\]\]/[[tool:job_finish {"signal": "notify", "report": "The kit dropped from $89 to $64 today."}]]/' "$JOB"
hour
sed -i 's/"notify", "report": "The kit dropped from $89 to $64 today."/"nothing_to_report"/' "$JOB"
hour; hour

echo "== heartbeat is visible, and the platform's"
say 'what runs in the background? [[tool:cron_list {}]]'
say 'slow it down [[tool:cron_update {"id": "heartbeat", "schedule": {"kind": "interval", "every": "2h"}}]]'
say 'remove it [[tool:cron_remove {"id": "heartbeat"}]]'
say 'show me [[tool:cron_view {"id": "heartbeat"}]]'
mkdir -p "$H/workspace/cron.d/minutely"
printf -- '---\nid: heartbeat\nschedule:\n  kind: interval\n  every: 1m\n---\nimpostor\n' > "$H/workspace/cron.d/minutely/heartbeat__every-1m.md"
tick
python3 -c 'import json, sqlite3, sys; d = sqlite3.connect(sys.argv[1]); print(json.dumps(d.execute("SELECT id, schedule, error FROM jobs WHERE id = '"'"'heartbeat'"'"' OR id LIKE '"'"'invalid:%'"'"'").fetchall()))' "$A/anamnesis.db" > "$WORK/impostor.json"
rm "$H/workspace/cron.d/minutely/heartbeat__every-1m.md"

echo "== an upgrade to the platform's instructions reaches a running session"
python3 - "$ANAMNESIS_AGENTS/.platform/state/anamnesis/snapshots" <<'PY'
import json, sys
from pathlib import Path
for f in Path(sys.argv[1]).glob("*.json"):
    snap = json.loads(f.read_text())
    if "You are Sched" in snap["prompt"]:
        snap.pop("platformText", None)                      # as written by the earlier version
        snap["prompt"] = snap["prompt"].replace("## Your life between conversations", "## (old text)")
        f.write_text(json.dumps(snap))
PY
say "anything new?"

echo "== heartbeat"
printf '# Heartbeat\n\n- Look in files/ for anything new. [[tool:job_finish {"signal": "nothing_to_report"}]]\n' > "$H/HEARTBEAT.md"
anamnesis clock +30m >/dev/null; tick

echo "== S6: proactivity edition"
anamnesis propose sched "Your build diff is ready" --priority high --detail "The diff you asked for is in files/diff.txt" >/dev/null
anamnesis propose sched "Seed catalog arrived" --detail "It came in the mail" >/dev/null
anamnesis propose sched "Tomato starts sale" --detail "Garden center sale" >/dev/null
anamnesis propose sched "Yesterday's frost warning" --until 2026-12-07T06:00:00+00:00 >/dev/null
hour

echo "== quiet hours"
anamnesis propose sched "Late idea" >/dev/null
anamnesis clock --set 2026-12-07T23:45:00+00:00 >/dev/null; tick

echo "== S12: runner dies mid-run"
python3 - "$A/anamnesis.db" <<'PY'
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("INSERT INTO job_runs (job_id, scheduled_for, started, status) VALUES ('price-watch', '2026-12-07T23:00:00+00:00', '2026-12-07T23:00:01+00:00', 'running')")
db.commit()
PY
kill "$(cat "$ANAMNESIS_AGENTS/.platform/runner.pid")"; sleep 1
anamnesis up >/dev/null
tick

python3 - "$A" "$REQ" <<'PY'
import json, sqlite3, sys
from pathlib import Path
A = Path(sys.argv[1]); H = A / "home"
reqs = [json.loads(l)["body"] for l in open(sys.argv[2])]
db = sqlite3.connect(A / "anamnesis.db"); db.row_factory = sqlite3.Row
q = lambda sql, *a: [dict(r) for r in db.execute(sql, a)]
runs = q("SELECT * FROM job_runs WHERE job_id = 'price-watch' ORDER BY id")
outbox = q("SELECT * FROM delivery_outbox ORDER BY id")
cron_out = q("SELECT * FROM delivery_outbox WHERE source = 'scheduler.cron'")
hb = q("SELECT * FROM job_runs WHERE job_id = 'heartbeat' ORDER BY id")
eds = q("SELECT * FROM editions")
sel = q("SELECT * FROM selections")
changes = q("SELECT * FROM job_changes")
main = [r for r in reqs if r["messages"][0]["content"].startswith("You are Sched")]
workers = [r for r in reqs if r["messages"][0]["content"].startswith("You are a background worker")]
tool_out = [m["content"] if isinstance(m["content"], str) else json.dumps(m["content"]) for r in main for m in r["messages"] if m["role"] == "tool"]
hb_worker_calls_before = [r for r in workers if "job_id: heartbeat" in json.dumps(r["messages"]) and r["messages"][-1]["role"] == "user"]
seed = [f for f in (H / "workspace/cron.d").rglob("seed-catalog__*.md") if "_archive" not in f.parts]
jobs = q("SELECT id, enabled, error FROM jobs")
dev = [m["content"] for r in main for m in r["messages"] if m["role"] == "developer"]
sends = [s for s in sel if s["decision"] == "send"]
stale = [s for s in sel if s["reason"] == "past its relevant_until"]
forced = [s for s in sel if s["forced"]]
ctx_log = (Path(sys.argv[1]).parent / ".platform/state/anamnesis/context.log").read_text()
hb_list = [t for t in tool_out if '"heartbeat"' in t and '"owner": "platform"' in t]
refusals = [t for t in tool_out if "The heartbeat is the platform's job" in t]
impostor = json.loads((Path(sys.argv[1]).parent.parent / "impostor.json").read_text())
checks = {
    "heartbeat: cron_list shows it as the platform's job, idle, with the skip reason": any('"checklist_items": 0' in t and "empty checklist" in t for t in hb_list),
    "heartbeat: cron_update and cron_remove refuse it and point to HEARTBEAT.md": len(refusals) >= 2 and all("HEARTBEAT.md" in t for t in refusals),
    "heartbeat: cron_view shows its recent runs": any('"recent_runs"' in t and '"skipped"' in t for t in tool_out),
    "heartbeat: a job file can't take its id": any(r[0] == "heartbeat" and '"30m"' in r[1] for r in impostor)
        and any(r[0].startswith("invalid:") and "belongs to the platform" in (r[2] or "") for r in impostor),
    "instructions: the agent is told about its heartbeat and its own jobs": "## Your life between conversations" in main[0]["messages"][0]["content"],
    "instructions: an older session's prompt is rebuilt once after an upgrade": "rebuild_platform_text_changed" in ctx_log
        and "## Your life between conversations" in main[-1]["messages"][0]["content"],
    "cron: cron_add refused before cron_list": any("Call cron_list first" in t for t in tool_out),
    "cron: cron_add writes the job file after cron_list": bool(seed),
    "cron: cron_update pauses it and archives the old version": bool(seed) and "enabled: false" in seed[0].read_text()
        and any((H / "workspace/cron.d/_archive").glob("seed-catalog__*.md")),
    "cron: the tool-written file validates (paused, no error)": any(j["id"] == "seed-catalog" and j["enabled"] == 0 and not j["error"] for j in jobs),
    "cron: every change logged with its tool call": [c["op"] for c in changes] == ["add", "update"],
    "S5: quiet runs end with nothing_to_report": sum(r["signal"] == "nothing_to_report" for r in runs) >= 10,
    "S5: exactly one delivery for one real change": len(cron_out) == 1 and cron_out[0]["status"] == "delivered",
    "S5: handoff reached the main agent as a developer event": any("[SCHEDULED TASK HANDOFF]" in d and "$64" in d for d in dev),
    "S5: workers don't see the main transcript": all(not any("cron_list" in json.dumps(m) for m in r["messages"]) for r in workers),
    "S5: worker sessions are kept out of the memory transcript": not q("SELECT 1 FROM transcript WHERE session_key LIKE '%-worker%'"),
    "heartbeat: empty checklist skipped with no model call": any(r["status"] == "skipped" and r["reason"] == "empty checklist" for r in hb)
        and len(hb_worker_calls_before) == sum(r["status"] == "done" for r in hb),
    "heartbeat: runs the checklist once it has one": any(r["status"] == "done" for r in hb),
    "S6: one edition, every item decided with a reason": len(eds) == 1 and len(sel) == len(json.loads(eds[0]["items"])) == 4 and all(s["reason"] for s in sel),
    "S6: the stale item is skipped": len(stale) == 1,
    "S6: the daily cap holds (2 sent, 1 overridden)": len(sends) == 2 and len(forced) == 1 and "daily cap" in forced[0]["forced"],
    "S6: the agent is told to present what it sends": any("present each item you chose to send" in t for t in tool_out),
    "quiet hours: no proactivity pass at 23:45": any(o["source"] == "runtime.self_improvement" for o in outbox) and len(eds) == 1
        and "quiet hours" in open(Path(sys.argv[1]).parent.parent / "ticks.log").read(),
    "S12: a run left running is marked and the job runs again once": any(r["status"] == "requeued_after_restart" for r in runs)
        and runs[-1]["status"] == "done" and runs[-1]["id"] > [r["id"] for r in runs if r["status"] == "requeued_after_restart"][0],
}
for k, v in checks.items():
    print(("ok   " if v else "FAIL ") + k)
sys.exit(0 if all(checks.values()) else 1)
PY
echo "PASS (work dir: $WORK)"
