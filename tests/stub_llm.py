#!/usr/bin/env python3
"""Scriptable OpenAI-compatible model server for plumbing tests.

Records every request (the exact JSON OpenClaw sends) to a JSONL file, so POCs
can inspect the assembled context byte for byte. Replies are decided by
directives in the most recent user or tool message:

  [[tool:NAME {json args}]]   reply with one tool call
  [[tools:NAME {..} || NAME {..}]]  reply with parallel tool calls
  [[say:TEXT]]                reply with TEXT
  [[silent]]                  reply NO_REPLY
  [[sleep:SECONDS]]           delay before replying (simulates a slow model)

With no directive the reply is "ack <request number>". After a tool result
with no directive, the reply is "done".

Background calls from the runner (first system line "anamnesis-objective: NAME") get a
deterministic answer from a small heuristic in objective(), so the memory loops and
dreaming can be tested end to end without a real model.

Usage: stub_llm.py --port 18999 --log requests.jsonl
"""
import argparse
import json
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()
COUNTER = {"n": 0}


def text_of(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for c in content:
        if isinstance(c, dict):
            parts.append(c.get("text") or "")
    return "\n".join(parts)


RELATIONS = r"(?:sister|brother|wife|husband|partner|friend|colleague|boss|daughter|son|mother|father|mom|dad|neighbor)"


def words(t):
    return {w for w in re.findall(r"[a-z]{4,}", t.lower())}


def objective(name, data):
    """Stand-in for the model on background steps. Returns reply text."""
    if name == "memory_upkeep.extract":
        claims = []
        existing = data.get("existing_claims", [])
        for m in data.get("messages", []):
            if m["role"] != "user":
                continue
            for sent in re.split(r"(?<=[.!])\s+", m["text"]):
                sent = sent.strip()
                if not sent or sent.endswith("?") or "[[" in sent or not re.search(r"\b(I|I'm|I've|my|My)\b", sent):
                    continue
                about = re.search(r"\b[Mm]y " + RELATIONS + r",? ([A-Z][a-z]+)", sent)
                kind = "preference" if re.search(r"\b(like|love|prefer|hate|enjoy)\b", sent) else ("person" if about else "fact")
                c = {"kind": kind, "salience": "high" if re.search(r"remember|important|always|prefer|love", sent) else "medium",
                     "text": "The person said: " + sent.rstrip("."), "quote": sent, "speaker": "user",
                     "about": about.group(1) if about else None, "about_type": "person" if about else None,
                     "source_seqs": [m["seq"]], "same_as": None, "supersedes": None}
                same = [e for e in existing if e["text"].lower() == c["text"].lower()]
                if same:
                    c["same_as"] = same[0]["id"]
                elif re.search(r"\b(actually|no longer|anymore|instead)\b", sent, re.I) and existing:
                    best = max(existing, key=lambda e: len(words(e["text"]) & words(sent)))
                    if words(best["text"]) & words(sent):
                        c["supersedes"] = best["id"]
                claims.append(c)
        if data.get("messages") and "[[bad-quote]]" in json.dumps(data["messages"]):
            claims.append({"kind": "fact", "salience": "high", "text": "Invented", "quote": "words nobody said", "speaker": "user", "source_seqs": [1]})
        return json.dumps({"claims": claims})
    if name == "memory_upkeep.reconcile":
        lines = data.get("memory_md", "").split("\n")
        ops = {"add": [], "replace": [], "remove": []}
        replaced_new = set()
        for s in data.get("superseded", []):
            old = [l for l in lines if s["old_id"] in l]
            if old:
                ops["replace"].append({"old": old[0], "new": f"- {s['new_text']} ({s['new_id']})"})
                replaced_new.add(s["new_id"])
        for c in data.get("new_claims", []):
            if c["salience"] == "high" and c["id"] not in replaced_new:
                ops["add"].append(f"- {c['text']} ({c['id']})")
        return json.dumps(ops)
    if name == "dreaming.raw":
        texts = [c["text"] for c in data.get("claims", [])][:5]
        return "Today I learned: " + "; ".join(texts) if texts else "A quiet day."
    if name == "dreaming.derived":
        obs = []
        for path, body in data.get("daily_notes", {}).items():
            for line in body.split("\n"):
                m = re.match(r"(\d+): - \[(\w+)\|(\w+)\] (c_[0-9a-f]{8}) — (.+?) \"", line)
                if m:
                    obs.append({"text": m.group(5), "src": f"{path}:{m.group(1)}"})
        return json.dumps({"observations": obs})
    if name == "dreaming.synthesis":
        prev = [l for l in data.get("previous_synthesis", "").split("\n") if l.startswith("- ")]
        new = [f"- {o['text']} (src: {o['src']})" for o in data.get("observations", [])]
        uncited = ["- A line with no source"]
        body = "\n".join(dict.fromkeys(prev + new + uncited))
        return json.dumps({"markdown": "# Alignment synthesis\n\n## What I know about working with my person\n\n" + body})
    return json.dumps({})


def decide(messages, n):
    last = messages[-1] if messages else {}
    first = text_of(messages[0].get("content")) if messages else ""
    m = re.match(r"anamnesis-objective: (\S+)", first)
    if m:
        user = text_of(messages[-1].get("content"))
        blob = re.search(r"```json\n(.*)\n```", user, re.S)
        return {"text": objective(m.group(1), json.loads(blob.group(1)) if blob else {})}, 0.0
    # Directives can sit in any message after the last assistant turn, because
    # OpenClaw appends a runtime-context carrier after the user's own text.
    tail = []
    for m in reversed(messages):
        if m.get("role") == "assistant":
            break
        tail.append(text_of(m.get("content")))
    txt = "\n".join(reversed(tail))
    # In a handoff, the job's own text is context for the main agent, not a directive to it.
    if "[BACKGROUND MESSAGE HANDOFF]" in txt:
        txt = re.sub(r"<task_context>.*?</task_context>", "", txt, flags=re.S)
    # A well-behaved model on the two proactivity steps (tests check the platform's side).
    if last.get("role") != "tool" and "mode: proactivity" in txt and "[SCHEDULED JOB]" in txt and "[[" not in txt:
        ids = re.findall(r'"id": "(p_[0-9a-f]{8})"', txt)
        report = json.dumps({"items": [{"id": i, "still_true": True, "why": "checked"} for i in ids], "changes": ["drafted a reply"]})
        return {"tool_calls": [{"id": "call_" + uuid.uuid4().hex[:12], "type": "function",
                                "function": {"name": "job_finish", "arguments": json.dumps({"signal": "notify", "report": report})}}]}, 0.0
    if last.get("role") != "tool" and "[PROACTIVITY HANDOFF]" in txt:
        eid = re.search(r"edition_id: (e_[0-9a-f]{8})", txt).group(1)
        calls = []
        for m in re.finditer(r"^- (p_[0-9a-f]{8}) \[\w+\] .*$", txt, re.M):
            stale = "STALE" in m.group(0)
            calls.append({"id": "call_" + uuid.uuid4().hex[:12], "type": "function", "function": {"name": "proactivity_select", "arguments": json.dumps(
                {"edition_id": eid, "item_id": m.group(1), "decision": "skip" if stale else "send",
                 "reason": "past its relevant_until" if stale else "still useful today"})}})
        return {"tool_calls": calls}, 0.0
    sleep = re.search(r"\[\[sleep:([0-9.]+)\]\]", txt)
    delay = float(sleep.group(1)) if sleep else 0.0
    m = re.search(r"\[\[tools?:(.+?)\]\]", txt, re.S)
    if m and last.get("role") != "tool":
        calls = []
        for chunk in m.group(1).split("||"):
            name, _, args = chunk.strip().partition(" ")
            calls.append({"id": "call_" + uuid.uuid4().hex[:12], "type": "function",
                          "function": {"name": name, "arguments": args.strip() or "{}"}})
        return {"tool_calls": calls}, delay
    if "[[silent]]" in txt:
        return {"text": "NO_REPLY"}, delay
    m = re.search(r"\[\[say:(.+?)\]\]", txt, re.S)
    if m:
        return {"text": m.group(1)}, delay
    if last.get("role") == "tool":
        return {"text": "done"}, delay
    return {"text": f"ack {n}"}, delay


class Handler(BaseHTTPRequestHandler):
    log_path = "requests.jsonl"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._json(200, {"object": "list", "data": [{"id": "stub", "object": "model"}]})
        self._json(404, {})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length", 0)))
        req = json.loads(raw or b"{}")
        with LOCK:
            COUNTER["n"] += 1
            n = COUNTER["n"]
            with open(self.log_path, "a") as f:
                f.write(json.dumps({"n": n, "t": time.time(), "path": self.path, "body": req}) + "\n")
        out, delay = decide(req.get("messages", []), n)
        if delay:
            time.sleep(delay)
        rid = "chatcmpl-" + uuid.uuid4().hex[:12]
        usage = {"prompt_tokens": len(raw) // 4, "completion_tokens": 5, "total_tokens": len(raw) // 4 + 5}
        if not req.get("stream"):
            msg = {"role": "assistant", "content": out.get("text")}
            if "tool_calls" in out:
                msg["tool_calls"] = out["tool_calls"]
            return self._json(200, {"id": rid, "object": "chat.completion", "model": req.get("model"),
                                    "choices": [{"index": 0, "message": msg,
                                                 "finish_reason": "tool_calls" if "tool_calls" in out else "stop"}],
                                    "usage": usage})
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()

        def send(obj):
            self.wfile.write(b"data: " + json.dumps(obj).encode() + b"\n\n")
            self.wfile.flush()

        base = {"id": rid, "object": "chat.completion.chunk", "model": req.get("model")}
        if "tool_calls" in out:
            for i, c in enumerate(out["tool_calls"]):
                send({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [{"index": i, **c}]}}]})
            send({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
        else:
            send({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": out["text"]}}]})
            send({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        send({**base, "choices": [], "usage": usage})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18999)
    ap.add_argument("--log", default="requests.jsonl")
    a = ap.parse_args()
    Handler.log_path = a.log
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
