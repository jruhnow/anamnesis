#!/usr/bin/env python3
"""Anamnesis model proxy.

Sits between OpenClaw and the model provider (OpenAI-compatible chat completions).

1. Holds the provider key. OpenClaw is configured with a placeholder key; the proxy
   replaces the Authorization header with the real one from the environment.
2. Gives background events the developer role. OpenClaw stores events inside
   user-role messages, either as the whole turn (runner events) or prepended to the
   owner's next message (file-change notices). Each event is a signed block:

       [anamnesis-event v1 sig=<hex HMAC-SHA256 of body>]
       <body>
       [/anamnesis-event]

   Every valid block is lifted out into its own {"role": "developer"} message placed
   before what remains of the user message; a user message left with only OpenClaw's
   time tag is dropped. The signature uses a per-agent secret shared only with the
   plugins, so text the owner types cannot pose as an event; a block with a bad
   signature stays in the user message untouched. POC 6b: Spark Open relayed handoffs
   5/5 as developer messages, 2/5 as user-role carriers.
3. Logs usage (prompt, cached and reasoning tokens) per call as JSON lines.

Usage:
  proxy.py --port 18790 --upstream https://api.together.xyz/v1 \
           --key-env TOGETHER_API_KEY --secret-env ANAMNESIS_EVENT_SECRET --log usage.jsonl
"""
import argparse, hashlib, hmac, json, os, re, sys, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EVENT_RE = re.compile(r"\[anamnesis-event v1 sig=([0-9a-f]{64})\]\n(.*?)\n\[/anamnesis-event\]\n?", re.S)
TIME_TAG_ONLY = re.compile(r"^\s*(\[[^\]\n]{1,80}\])?\s*$")
HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "proxy-connection",
       "upgrade", "te", "trailer", "accept-encoding", "authorization"}
LOCK = threading.Lock()


def sign(secret: bytes, body: str) -> str:
    return hmac.new(secret, body.encode("utf-8"), hashlib.sha256).hexdigest()


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") in (None, "text"))
    return ""


def promote_events(body: dict, secret: bytes) -> tuple[int, int]:
    """Lift signed event blocks out of user messages into developer messages, in place.
    Returns (promoted, rejected)."""
    promoted = rejected = 0
    out = []
    for m in body.get("messages") or []:
        text = text_of(m.get("content")) if m.get("role") == "user" else ""
        if not text or "[anamnesis-event v1 " not in text:
            out.append(m)
            continue
        events, keep, pos = [], [], 0
        for match in EVENT_RE.finditer(text):
            sig, event = match.group(1), match.group(2)
            if secret and hmac.compare_digest(sig, sign(secret, event)):
                keep.append(text[pos:match.start()])
                events.append({"role": "developer", "content": event})
                pos = match.end()
                promoted += 1
            else:
                rejected += 1  # left in place: an unsigned or forged block stays untrusted user text
        if not events:
            out.append(m)
            continue
        keep.append(text[pos:])
        rest = "".join(keep).strip()
        out.extend(events)
        if not TIME_TAG_ONLY.match(rest):
            out.append({**m, "content": rest})
    body["messages"] = out
    return promoted, rejected


class Handler(BaseHTTPRequestHandler):
    upstream = ""
    key = ""
    secret = b""
    log_path = ""

    def log_message(self, *a):
        pass

    def _forward(self, method, raw=None):
        path = self.path[len("/v1"):] if self.path.startswith("/v1") else self.path
        promoted = rejected = 0
        req_body = None
        if raw:
            try:
                req_body = json.loads(raw)
                if path.endswith("/chat/completions"):
                    promoted, rejected = promote_events(req_body, self.secret)
                raw = json.dumps(req_body).encode()
            except ValueError:
                pass
        req = urllib.request.Request(self.upstream.rstrip("/") + path, data=raw, method=method)
        for h, v in self.headers.items():
            if h.lower() not in HOP:
                req.add_header(h, v)
        if self.key:
            req.add_header("Authorization", "Bearer " + self.key)
        t0 = time.time()
        try:
            resp = urllib.request.urlopen(req, timeout=900)
            status, headers = resp.status, resp.headers
        except urllib.error.HTTPError as e:
            resp, status, headers = e, e.code, e.headers
        except urllib.error.URLError as e:
            msg = json.dumps({"error": {"message": f"anamnesis proxy: upstream unreachable: {e.reason}"}}).encode()
            self.send_response(502); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg))); self.end_headers(); self.wfile.write(msg)
            return
        self.send_response(status)
        self.send_header("Content-Type", headers.get("Content-Type", "application/json"))
        self.end_headers()
        tail = b""
        while True:
            c = resp.read(8192)
            if not c:
                break
            self.wfile.write(c)
            self.wfile.flush()
            tail = (tail + c)[-65536:]
        if self.log_path and req_body is not None:
            usage = None
            for line in reversed(tail.decode("utf-8", "replace").splitlines()):
                line = line[6:] if line.startswith("data: ") else line
                if '"usage"' in line:
                    try:
                        usage = json.loads(line).get("usage")
                        if usage:
                            break
                    except ValueError:
                        pass
            entry = {"t": round(t0, 3), "secs": round(time.time() - t0, 2), "status": status, "path": path,
                     "model": req_body.get("model"), "messages": len(req_body.get("messages") or []),
                     "events_promoted": promoted, "events_rejected": rejected, "usage": usage}
            if status >= 400:
                entry["error"] = tail.decode("utf-8", "replace")[:500]
            with LOCK, open(self.log_path, "a") as f:
                f.write(json.dumps(entry) + "\n")

    def do_GET(self):
        self._forward("GET")

    def do_POST(self):
        self._forward("POST", self.rfile.read(int(self.headers.get("content-length", 0))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--upstream", required=True)
    ap.add_argument("--key-env", default="TOGETHER_API_KEY")
    ap.add_argument("--secret-env", default="ANAMNESIS_EVENT_SECRET")
    ap.add_argument("--log", default="")
    a = ap.parse_args()
    Handler.upstream = a.upstream
    Handler.key = os.environ.get(a.key_env, "")
    Handler.secret = os.environ.get(a.secret_env, "").encode()
    Handler.log_path = a.log
    if not Handler.secret:
        print("warning: no event secret; events will stay user-role", file=sys.stderr)
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
