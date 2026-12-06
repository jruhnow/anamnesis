#!/usr/bin/env bash
# M3 scenarios against the stub model: memory upkeep (S2), a correction (S3), a night of
# dreaming (S4) and forgetting a person (S9), on the platform's test clock.
# Needs Node 24.16+ and `cli/install-openclaw.sh` run once. Takes about 2 minutes.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${E2E_DIR:-$(mktemp -d /tmp/anamnesis-m3.XXXX)}"
PORT=${STUB_PORT:-18999}
export ANAMNESIS_AGENTS="$WORK/agents" ANAMNESIS_UPSTREAM="http://127.0.0.1:$PORT/v1" PATH="$ROOT/cli:$PATH"
export ANAMNESIS_RUNNER_LOOP=0   # objectives run only on `anamnesis tick`
REQ="$WORK/requests.jsonl"
python3 "$ROOT/tests/stub_llm.py" --port "$PORT" --log "$REQ" >/dev/null 2>&1 & STUB=$!
cleanup() { anamnesis down >/dev/null 2>&1 || true; kill $STUB 2>/dev/null || true; }
trap cleanup EXIT
sleep 1

A="$ANAMNESIS_AGENTS/memo"
say() { timeout 200 anamnesis openclaw agent --agent memo --message "$1" --json >/dev/null 2>&1; }
tick() { anamnesis tick memo | tee -a "$WORK/ticks.log"; }

anamnesis new memo --person "Test Owner" >/dev/null
python3 - "$A/agent.json" <<'PY'
import json, sys; p = sys.argv[1]; m = json.load(open(p)); m["timezone"] = "UTC"; json.dump(m, open(p, "w"), indent=2)
PY
anamnesis up >/dev/null
anamnesis clock --set 2026-12-07T15:00:00+00:00

echo "== S2: learn, record, recall"
say "I love cedar raised beds. My sister Maya lives in Austin. Please remember that I always drink tea in the morning."
say "[[bad-quote]] Thanks for listening."
tick
say "what do you know? [[tool:memory_search {\"query\": \"cedar beds\"}]]"
anamnesis clock +1h >/dev/null; tick
anamnesis clock +1h >/dev/null; tick

echo "== S3: a correction"
say "Actually, I no longer love cedar raised beds; I prefer redwood beds instead."
anamnesis clock +1h >/dev/null; tick

echo "== S4: a night passes"
anamnesis clock --set 2026-12-08T03:30:00+00:00 >/dev/null; tick
say "good morning"
anamnesis run memo relationships >/dev/null

echo "== S9: forget a person"
{ test -f "$A/home/memory/people/maya.md" && grep -q Maya "$A/home/memory/people/INDEX.md" && echo built; } > "$WORK/maya_built" || true
say "Please forget my sister. [[tool:memory_forget_person {\"name\": \"Maya\"}]]"

python3 - "$REQ" "$A" "$WORK/ticks.log" <<'PY'
import json, re, sqlite3, sys
from pathlib import Path
reqs = [json.loads(l)["body"] for l in open(sys.argv[1])]
A = Path(sys.argv[2]); home = A / "home"
ticks = open(sys.argv[3]).read()
db = sqlite3.connect(A / "anamnesis.db"); db.row_factory = sqlite3.Row
claims = [dict(r) for r in db.execute("SELECT * FROM claims ORDER BY first_seen")]
runs = [dict(r) for r in db.execute("SELECT * FROM objective_runs ORDER BY id")]
note = (home / "memory/2026-12-07.md").read_text()
mem = (home / "MEMORY.md").read_text()
chat = [r for r in reqs if not r["messages"][0]["content"].startswith("anamnesis-objective")]
tool_out = [m["content"] if isinstance(m["content"], str) else json.dumps(m["content"]) for r in chat for m in r["messages"] if m["role"] == "tool"]
upkeep = [r for r in runs if r["objective"] == "memory_upkeep"]
first = json.loads(upkeep[0]["measure"]) if upkeep else {}
cedar = [c for c in claims if "cedar" in c["text"]]
redwood = [c for c in claims if "redwood" in c["text"]]
syn = (home / "dreams/alignment/derived/ALIGNMENT_SYNTHESIS.md").read_text()
syn_bullets = [l for l in syn.split("\n") if l.startswith("- ")]
last_chat = chat[-2]["messages"]  # "good morning" turn is before the forget turn's two calls
dev = [m["content"] for r in chat for m in r["messages"] if m["role"] == "developer"]
mem_files = [home / "MEMORY.md", *sorted((home / "memory").glob("2026-*.md"))]
log = __import__("subprocess").run(["git", "-C", str(home), "log", "--format=%an %s"], capture_output=True, text=True).stdout
checks = {
    "S2: transcript mirrored into the store": db.execute("SELECT count(*) FROM transcript WHERE role = 'user'").fetchone()[0] >= 4,
    "S2: daily note has a verified extraction with quotes": "## Verified extraction (15:00)" in note and '"I love cedar raised beds."' in note,
    "S2: claims recorded with sources": len(claims) >= 3 and all(json.loads(c["source_seqs"]) for c in claims),
    "S2: a claim whose quote isn't in the transcript is dropped": first.get("dropped_unverified", 0) >= 1 and not any("Invented" in c["text"] for c in claims),
    "S2: high-salience claims reach MEMORY.md": "## Learned" in mem and "tea in the morning" in mem,
    "S2: memory_search finds the line with its claim": any("cedar raised beds" in t and "claim_id" in t for t in tool_out),
    "S2: an hour with nothing new is skipped, no model call": any(r["status"] == "skipped" for r in upkeep),
    "S3: old claim superseded by the correction": bool(cedar) and cedar[0]["status"] == "superseded" and any(c["supersedes"] == cedar[0]["id"] for c in redwood),
    "S3: MEMORY.md line replaced, not duplicated": "redwood" in mem and "I love cedar raised beds" not in mem,
    "S4: dream written for the day": (home / "dreams/2026-12-07.md").exists(),
    "S4: synthesis written, every bullet cites a source": bool(syn_bullets) and all("src:" in l for l in syn_bullets) and "no source" not in syn,
    "S4: background read logged": db.execute("SELECT count(*) FROM background_reads WHERE objective = 'dreaming'").fetchone()[0] >= 1,
    "S4: next morning's turn is told the synthesis changed": any("ALIGNMENT_SYNTHESIS.md" in d and "injected_context_change" in d for d in dev),
    "S4: objective CURRENT.md files written": all((home / f"workspace/self_improvement/objectives/{o}/CURRENT.md").exists() for o in ("memory_upkeep", "relationships", "dreaming")),
    "S9: people page and index were built first": open(Path(sys.argv[3]).parent / "maya_built").read().strip() == "built",
    "S9: forgetting removes the page and index line": not (home / "memory/people/maya.md").exists() and "Maya" not in (home / "memory/people/INDEX.md").read_text(),
    "S9: forgetting removes claims and memory lines": not any("Maya" in c["text"] for c in claims if c["status"] != "forgotten")
        and any(c["status"] == "forgotten" for c in claims) and not any("Maya" in p.read_text() for p in mem_files),
    "history: background changes committed by objective": "objective:memory_upkeep" in log and "objective:dreaming" in log,
}
for k, v in checks.items():
    print(("ok   " if v else "FAIL ") + k)
sys.exit(0 if all(checks.values()) else 1)
PY
echo "PASS (work dir: $WORK)"
