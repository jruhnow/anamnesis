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


def decide(messages, n):
    last = messages[-1] if messages else {}
    # Directives can sit in any message after the last assistant turn, because
    # OpenClaw appends a runtime-context carrier after the user's own text.
    tail = []
    for m in reversed(messages):
        if m.get("role") == "assistant":
            break
        tail.append(text_of(m.get("content")))
    txt = "\n".join(reversed(tail))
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
