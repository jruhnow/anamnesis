"""Background objectives (build design sections 8 and 9).

Each objective has a gate (skip with no model call when there's no new evidence), named
steps whose inputs and outputs are hashed and stored (so a rerun on the same evidence
changes nothing), a persist step that writes the objective's CURRENT.md, and a measurement
card. The prompts are our own wording.
"""
import datetime as dt
import hashlib
import json
import os
import re
import urllib.request
from pathlib import Path

from store import iso

PROXY = f"http://127.0.0.1:{int(os.environ.get('ANAMNESIS_PORT', '18789')) + 1}/v1"
MODEL = os.environ.get("ANAMNESIS_MODEL", "meta-models/Muse-Spark-Open-816B-A42B")
KINDS = {"fact", "event", "preference", "person", "plan", "opinion"}
SALIENCE = {"high", "medium", "low"}
SYNTHESIS_WORD_CAP = 1500


def h(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


class ModelError(Exception):
    pass


def llm(objective_step, instructions, data, max_tokens=4000):
    """One model call through the platform's proxy. Returns the reply text.

    The first system line names the objective step, so usage logs (and the test stub) can
    tell background calls apart."""
    body = {
        "model": MODEL,
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": f"anamnesis-objective: {objective_step}\n\n{instructions}"},
            {"role": "user", "content": "```json\n" + json.dumps(data, ensure_ascii=False, indent=1) + "\n```"},
        ],
    }
    req = urllib.request.Request(PROXY + "/chat/completions", data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json"})
    try:
        out = json.load(urllib.request.urlopen(req, timeout=600))
    except Exception as e:
        raise ModelError(f"{objective_step}: model call failed: {e}")
    return (out["choices"][0]["message"].get("content") or "").strip()


def llm_json(objective_step, instructions, data):
    text = llm(objective_step, instructions + "\n\nReply with one JSON object and nothing else.", data)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ModelError(f"{objective_step}: no JSON in reply")
    try:
        return json.loads(m.group(0))
    except ValueError as e:
        raise ModelError(f"{objective_step}: bad JSON: {e}")


class Run:
    """Bookkeeping for one objective run: cached steps and what changed."""

    def __init__(self, agent, objective, now):
        self.agent, self.objective, self.now = agent, objective, now
        self.id = agent.store.start_run(objective.id, now)
        self.changed = []

    def step(self, name, inputs, fn):
        key = h(inputs)
        cached = self.agent.store.cached_step(self.objective.id, name, key)
        if cached is not None:
            self.agent.store.save_step(self.id, name, key, cached)
            return cached
        out = fn()
        self.agent.store.save_step(self.id, name, key, out)
        self.changed.append(name)
        return out


def write_if_changed(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text() == text:
        return False
    path.write_text(text)
    return True


def persist(agent, objective_id, now, text):
    """Write the objective's CURRENT.md, archiving the previous one (Known layout)."""
    base = agent.home / "workspace" / "self_improvement" / "objectives" / objective_id
    cur = base / "CURRENT.md"
    if cur.exists():
        if cur.read_text() == text:
            return False
        (base / "archive").mkdir(parents=True, exist_ok=True)
        cur.rename(base / "archive" / f"{now.strftime('%Y%m%dT%H%M%S')}.CURRENT.md")
    return write_if_changed(cur, text)


def execute(obj, agent, now):
    st = agent.store.state(obj.id)
    evidence = obj.gate(agent, now, st)
    if evidence is None:
        agent.store.set_state(obj.id, next_due=iso(obj.next_due(agent, now)))
        rid = agent.store.start_run(obj.id, now)
        agent.store.finish_run(rid, now, "skipped", measure={"reason": "no new evidence"})
        return {"status": "skipped", "reason": "no new evidence"}
    run = Run(agent, obj, now)
    try:
        result = obj.steps(agent, now, evidence, run)
    except Exception as e:
        agent.store.finish_run(run.id, now, "failed", evidence=obj.describe(evidence), changed=run.changed, error=str(e))
        raise
    measure = {"changed_steps": run.changed, **(result or {})}
    persist(agent, obj.id, now, obj.current_md(agent, now, evidence, measure))
    agent.store.finish_run(run.id, now, "ok", evidence=obj.describe(evidence), changed=run.changed, measure=measure)
    agent.store.set_state(obj.id, last_run=iso(now), next_due=iso(obj.next_due(agent, now)), **obj.advance(evidence))
    return {"status": "ok", "changed_steps": run.changed, **(result or {})}


class Objective:
    id = ""
    every = dt.timedelta(hours=1)

    def is_due(self, agent, now):
        nd = agent.store.state(self.id).get("next_due")
        return not nd or nd <= iso(now)

    def next_due(self, agent, now):
        return now + self.every

    def describe(self, evidence):
        return {}

    def advance(self, evidence):
        return {}

    def current_md(self, agent, now, evidence, measure):
        return f"# {self.id}\n\nLast run: {iso(now)}\n\n```json\n{json.dumps(measure, indent=1)}\n```\n"


# ---------------------------------------------------------------- memory upkeep

EXTRACT = """You maintain the long-term memory of a personal agent. Below are new transcript
messages (each with its seq number) between the agent and its person, and the claims already
on record.

Propose typed claims worth remembering about the person, their life, people they know, their
plans and preferences, or commitments the agent made. For each claim give:
- kind: fact | event | preference | person | plan | opinion
- salience: high | medium | low (high = the agent should know this in every conversation)
- text: the claim as one short sentence in the third person
- quote: the exact words from one message that support it, copied verbatim
- speaker: user or assistant
- about: the name of another person or group the claim is mainly about, or null
- about_type: person | group | null
- source_seqs: the seq numbers the quote comes from
- same_as: the id of an existing claim this one repeats, or null
- supersedes: the id of an existing claim this one contradicts or replaces, or null
Skip small talk, anything said only in passing, and anything already on record unchanged.
Return {"claims": [...]}; an empty list is a normal answer."""

RECONCILE = """You keep MEMORY.md, the short file of what a personal agent should always know
about its person. Given the current file and newly verified claims (and claims that were
superseded), propose minimal edits:
- add: new lines to add, each "- <claim text> (<claim id>)"; only for claims that matter in
  most conversations (usually high salience)
- replace: [{"old": <an existing line, copied exactly>, "new": <its replacement>}] where a
  line states something a new claim supersedes
- remove: existing lines that are no longer true
Keep the person's own wording where you can. Return {"add": [], "replace": [], "remove": []}."""


class MemoryUpkeep(Objective):
    id = "memory_upkeep"
    every = dt.timedelta(hours=1)

    def gate(self, agent, now, st):
        items = agent.store.transcript_after(st.get("watermark") or 0)
        if not any(i["role"] == "user" for i in items):
            return None
        return {"items": items}

    def describe(self, ev):
        s = [i["seq"] for i in ev["items"]]
        return {"from_seq": min(s), "to_seq": max(s), "messages": len(s)}

    def advance(self, ev):
        return {"watermark": str(max(i["seq"] for i in ev["items"]))}

    def steps(self, agent, now, ev, run):
        items = ev["items"]
        existing = [{"id": c["id"], "kind": c["kind"], "text": c["text"]} for c in agent.store.active_claims()]
        data = {"messages": [{"seq": i["seq"], "role": i["role"], "text": i["text"][:4000]} for i in items],
                "existing_claims": existing}
        proposed = run.step("extract", data, lambda: llm_json("memory_upkeep.extract", EXTRACT, data))
        verified, dropped = self.verify(proposed.get("claims") or [], items, {c["id"] for c in existing})

        recorded = run.step("record", {"verified": verified, "now": iso(now)}, lambda: self.record(agent, now, verified))
        new_claims = recorded["new"]
        superseded = recorded["superseded"]

        mem = agent.home / "MEMORY.md"
        before = mem.read_text() if mem.exists() else "# Memory\n"
        rec_in = {"memory_md": before, "new_claims": new_claims, "superseded": superseded}
        applied = {"added": 0, "replaced": 0, "held": 0}
        if new_claims or superseded:
            ops = run.step("propose_reconciliation", rec_in, lambda: llm_json("memory_upkeep.reconcile", RECONCILE, rec_in))
            applied = run.step("apply_reconciliation", {"ops": ops, "before": before}, lambda: self.reconcile(agent, now, before, ops))
        return {"proposed": len(proposed.get("claims") or []), "verified": len(verified), "dropped_unverified": dropped,
                "new": len(new_claims), "reinforced": recorded["reinforced"], "superseded": len(superseded), **applied}

    @staticmethod
    def verify(claims, items, known_ids):
        """Keep claims whose quote appears verbatim in a cited (or any new) message."""
        by_seq = {i["seq"]: i["text"] for i in items}
        ok, dropped = [], 0
        for c in claims:
            quote = (c.get("quote") or "").strip().strip('"')
            seqs = [s for s in (c.get("source_seqs") or []) if s in by_seq] or list(by_seq)
            hit = [s for s in seqs if quote and quote in by_seq[s]]
            if not hit or len(quote) < 4:
                dropped += 1
                continue
            ok.append({
                "kind": c.get("kind") if c.get("kind") in KINDS else "fact",
                "salience": c.get("salience") if c.get("salience") in SALIENCE else "medium",
                "text": (c.get("text") or quote).strip(), "quote": quote,
                "speaker": c.get("speaker") if c.get("speaker") in ("user", "assistant") else "user",
                "about": (c.get("about") or None), "about_type": c.get("about_type") if c.get("about_type") in ("person", "group") else None,
                "source_seqs": hit,
                "same_as": c.get("same_as") if c.get("same_as") in known_ids else None,
                "supersedes": c.get("supersedes") if c.get("supersedes") in known_ids else None,
            })
        return ok, dropped

    def record(self, agent, now, verified):
        """Daily note section (Known format) plus claim rows."""
        local = agent.local(now)
        rel = f"memory/{local.date().isoformat()}.md"
        note = agent.home / rel
        note.parent.mkdir(parents=True, exist_ok=True)
        text = note.read_text() if note.exists() else f"# {local.date().isoformat()}\n"
        lines = text.rstrip("\n").split("\n") + ["", f"## Verified extraction ({local.strftime('%H:%M')})"]
        new, superseded, reinforced = [], [], 0
        st = agent.store
        for c in verified:
            if c["same_as"]:
                st.x("UPDATE claims SET reinforced_at = ? WHERE id = ?", iso(now), c["same_as"])
                reinforced += 1
                continue
            cid = st.new_claim_id()
            src = ", ".join(f"t:{s}" for s in c["source_seqs"])
            lines.append(f"- [{c['kind']}|{c['salience']}] {cid} — {c['text']} \"{c['quote']}\" (src: {src})")
            st.x("""INSERT INTO claims (id, kind, salience, text, quote, speaker, about, source_seqs, supersedes, status,
                    confidence, first_seen, source_path, source_line) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 0.8, ?, ?, ?)""",
                 cid, c["kind"], c["salience"], c["text"], c["quote"], c["speaker"],
                 (c["about"] + ("|group" if c["about_type"] == "group" else "")) if c["about"] else None,
                 json.dumps(c["source_seqs"]), c["supersedes"], iso(now), rel, len(lines))
            if c["supersedes"]:
                old = st.one("SELECT id, text FROM claims WHERE id = ?", c["supersedes"])
                st.x("UPDATE claims SET status = 'superseded', valid_until = ? WHERE id = ?", iso(now), c["supersedes"])
                superseded.append({"old_id": old["id"], "old_text": old["text"], "new_id": cid, "new_text": c["text"]})
            new.append({"id": cid, "kind": c["kind"], "salience": c["salience"], "text": c["text"]})
        if new:
            note.write_text("\n".join(lines) + "\n")
        return {"new": new, "superseded": superseded, "reinforced": reinforced, "note": rel}

    def reconcile(self, agent, now, before, ops):
        """Staged copy, pinned copy and MEMORY.before.md, then apply (Known mechanism).
        Removing or rewriting a line nobody generated (no claim id) is held for the agent."""
        rdir = agent.home / "memory" / "reconciliation"
        (rdir / "pins").mkdir(parents=True, exist_ok=True)
        lines = before.rstrip("\n").split("\n")
        held = []
        generated = lambda line: bool(re.search(r"\bc_[0-9a-f]{8}\b", line))
        replaced = 0
        for r in ops.get("replace") or []:
            old, new = (r.get("old") or "").rstrip(), (r.get("new") or "").rstrip()
            if old in lines and new:
                if generated(old):
                    lines[lines.index(old)] = new
                    replaced += 1
                else:
                    held.append({"op": "replace", "old": old, "new": new})
        for old in ops.get("remove") or []:
            old = (old or "").rstrip()
            if old in lines:
                if generated(old):
                    lines.remove(old)
                else:
                    held.append({"op": "remove", "old": old})
        adds = [a.rstrip() for a in ops.get("add") or [] if a and a.strip() and a.rstrip() not in lines]
        if adds:
            if "## Learned" not in lines:
                lines += ["", "## Learned"]
            at = lines.index("## Learned") + 1
            while at < len(lines) and lines[at].startswith("- "):
                at += 1
            lines[at:at] = adds
        after = "\n".join(lines) + "\n"
        n = len(list((rdir / "pins").glob("*.md"))) + 1
        (rdir / "pins" / f"{n:04d}.md").write_text(before)
        (rdir / "MEMORY.before.md").write_text(before)
        (rdir / "MEMORY.proposed.md").write_text(after)
        state = {"at": iso(now), "pin": n, "before_sha": h(before), "after_sha": h(after), "held": held}
        (rdir / "reconciliation_state.json").write_text(json.dumps(state, indent=1) + "\n")
        if after != before:
            (agent.home / "MEMORY.md").write_text(after)
        return {"added": len(adds), "replaced": replaced, "held": len(held)}

    def current_md(self, agent, now, ev, measure):
        d = self.describe(ev)
        return (f"# Memory upkeep\n\nLast run: {iso(now)}\nEvidence: messages {d['from_seq']}–{d['to_seq']} ({d['messages']})\n\n"
                f"- Claims proposed: {measure.get('proposed', 0)}; verified: {measure.get('verified', 0)}; "
                f"dropped (quote not found): {measure.get('dropped_unverified', 0)}\n"
                f"- New: {measure.get('new', 0)}; reinforced: {measure.get('reinforced', 0)}; superseded: {measure.get('superseded', 0)}\n"
                f"- MEMORY.md: {measure.get('added', 0)} added, {measure.get('replaced', 0)} replaced, {measure.get('held', 0)} held for review\n")


# ---------------------------------------------------------------- relationships

class Relationships(Objective):
    """People and group pages from claims about them, and their INDEX.md files (Known layout).
    No model call: each page lists the claims, each line citing its source."""
    id = "relationships"
    every = dt.timedelta(hours=1)

    def gate(self, agent, now, st):
        rows = agent.store.q("SELECT * FROM claims WHERE about IS NOT NULL AND status = 'active' ORDER BY first_seen")
        key = h([(r["id"], r["text"]) for r in rows])
        if key == (st.get("watermark") or "") or not rows:
            return None
        return {"rows": rows, "key": key}

    def advance(self, ev):
        return {"watermark": ev["key"]}

    def describe(self, ev):
        return {"claims": len(ev["rows"])}

    def steps(self, agent, now, ev, run):
        groups = {}
        for r in ev["rows"]:
            name, _, kind = r["about"].partition("|")
            groups.setdefault((kind or "person", name.strip()), []).append(r)
        written = 0
        for folder in ("people", "groups"):
            entries = []
            for (kind, name), rows in sorted(groups.items()):
                if (kind == "group") != (folder == "groups"):
                    continue
                s = slug(name)
                body = [f"# {name}", ""] + [f"- {r['text']} (src: {r['source_path']}:{r['source_line']}, {r['id']})" for r in rows]
                if write_if_changed(agent.home / "memory" / folder / f"{s}.md", "\n".join(body) + "\n"):
                    written += 1
                last = max(r["first_seen"] for r in rows)[:10]
                entries.append(f"- [{name}]({s}.md) — {len(rows)} note{'s' if len(rows) != 1 else ''}, last {last}")
            idx = agent.home / "memory" / folder / "INDEX.md"
            head = f"# {'People' if folder == 'people' else 'Groups'}\n\n"
            if entries or idx.exists():
                write_if_changed(idx, head + "\n".join(entries) + ("\n" if entries else ""))
        run.changed.append("apply_pages") if written else None
        return {"pages_written": written, "subjects": len(groups)}


# ---------------------------------------------------------------- dreaming

RAW = """You are the reflective, offline side of a personal agent. It is night. Read the
day's notes, the newly verified claims and an excerpt of today's conversation, and write a
short free-form reflection (under 400 words) in the first person: what happened, what you
learned about your person, what went well or badly between you, what is still open.
Plain Markdown, no preamble."""

DERIVED = """From tonight's reflection, the claims and the current alignment synthesis, pull
out lasting observations about how to work with this person: open threads, repairs needed,
preferences that recur, things that went well. Each needs a source: a file and line from the
inputs (for example memory/2026-12-06.md:7) or a claim id.
Return {"observations": [{"text": "...", "src": "..."}]}."""

SYNTHESIS = """Rewrite the alignment synthesis: a short, current picture of how to work well
with this person, read by the agent at the start of every conversation. Merge the previous
synthesis with tonight's observations; drop what is stale. Bullet points under a few short
headings. Every bullet ends with (src: <file:line or claim id>). Under 1,500 words.
Return {"markdown": "..."}."""


class Dreaming(Objective):
    """Nightly coherence (Known phase names: raw reflection, light derived, synthesis)."""
    id = "dreaming"
    hour = 3          # owner's local time
    window = 5        # hours after `hour` in which a missed night can still run

    def is_due(self, agent, now):
        local = agent.local(now)
        last = agent.store.state(self.id).get("last_run")
        last_day = agent.local(dt.datetime.fromisoformat(last)).date() if last else None
        return self.hour <= local.hour < self.hour + self.window and last_day != local.date()

    def next_due(self, agent, now):
        local = agent.local(now)
        nxt = (local + dt.timedelta(days=1)).replace(hour=self.hour, minute=0, second=0, microsecond=0)
        return nxt.astimezone(dt.timezone.utc)

    def gate(self, agent, now, st):
        last = agent.store.state(self.id).get("last_run") or "0000"
        claims = agent.store.claims_since(last)
        since_seq = int((st.get("watermark") or 0))
        items = agent.store.transcript_after(since_seq)
        if not claims and not items:
            return None
        return {"claims": claims, "items": items}

    def advance(self, ev):
        return {"watermark": str(max([i["seq"] for i in ev["items"]] or [0]))} if ev["items"] else {}

    def describe(self, ev):
        return {"claims": len(ev["claims"]), "messages": len(ev["items"])}

    def steps(self, agent, now, ev, run):
        local = agent.local(now)
        day = (local - dt.timedelta(hours=self.hour + 1)).date().isoformat()  # the day that just ended
        notes = {}
        for p in sorted((agent.home / "memory").glob("*.md"))[-2:] if (agent.home / "memory").exists() else []:
            notes[f"memory/{p.name}"] = "\n".join(f"{i + 1}: {l}" for i, l in enumerate(p.read_text().split("\n")))
        syn_path = agent.home / "dreams" / "alignment" / "derived" / "ALIGNMENT_SYNTHESIS.md"
        previous = syn_path.read_text() if syn_path.exists() else ""
        claims = [{"id": c["id"], "kind": c["kind"], "text": c["text"], "status": c["status"]} for c in ev["claims"]]
        excerpt = [f"{i['role']}: {i['text'][:500]}" for i in ev["items"][-60:]]

        raw_in = {"date": day, "daily_notes": notes, "claims": claims, "conversation": excerpt}
        raw = run.step("raw_reflection", raw_in, lambda: llm("dreaming.raw", RAW, raw_in))
        write_if_changed(agent.home / "dreams" / f"{day}.md", f"# Dream {day}\n\n{raw.strip()}\n")

        agent.store.background_read(now, self.id, "dreams/alignment/derived/ALIGNMENT_SYNTHESIS.md",
                                    "compare tonight's observations with the stored alignment state")
        der_in = {"reflection": raw, "claims": claims, "daily_notes": notes, "previous_synthesis": previous}
        derived = run.step("light_derived", der_in, lambda: llm_json("dreaming.derived", DERIVED, der_in))
        obs = [o for o in derived.get("observations") or [] if o.get("text") and o.get("src")]

        syn_in = {"previous_synthesis": previous, "observations": obs}
        syn = run.step("synthesis", syn_in, lambda: llm_json("dreaming.synthesis", SYNTHESIS, syn_in))
        md, dropped = self.clean(syn.get("markdown") or "")
        changed = write_if_changed(syn_path, md) if md.strip() else False
        return {"observations": len(obs), "synthesis_changed": changed, "uncited_lines_dropped": dropped,
                "synthesis_words": len(md.split())}

    @staticmethod
    def clean(md):
        """Every bullet must cite a source; cap the length."""
        out, dropped = [], 0
        for line in md.strip().split("\n"):
            if line.lstrip().startswith(("- ", "* ")) and "src:" not in line:
                dropped += 1
                continue
            out.append(line)
        words, kept = 0, []
        for line in out:
            words += len(line.split())
            if words > SYNTHESIS_WORD_CAP:
                break
            kept.append(line)
        if kept and not kept[0].startswith("#"):
            kept = ["# Alignment synthesis", ""] + kept
        return ("\n".join(kept) + "\n") if kept else "", dropped


ALL = [MemoryUpkeep(), Relationships(), Dreaming()]
