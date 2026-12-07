#!/usr/bin/env python3
"""Anamnesis egress gateway (build design section 12).

Every outbound call from the browser (and later the sandbox and connectors) passes here.

1. Forward proxy (HTTP CONNECT and absolute-URI HTTP). Private, loopback and link-local
   destinations are refused; an optional per-client allowlist narrows the rest. Clients
   name themselves with Proxy-Authorization (user part), e.g. http://browser@127.0.0.1:18793.
2. Credential injection at /svc/<service>/<path>. Callers hold only a surrogate token
   (cred:<uuid>) scoped to one service; the gateway swaps it for the real credential from
   the vault (agents/.platform/vault.json, mode 600) and forwards to that service's base URL.
   A surrogate presented for another service is refused.

Every request is logged to agents/.platform/audit.db (egress table) without secrets.
If HTTPS_PROXY is set (an outer proxy, as in some dev sandboxes), connections chain
through it.

Usage: egress.py --port 18793 --audit PATH --vault PATH [--allow client=host,host ...]
"""
import argparse
import base64
import datetime as dt
import ipaddress
import json
import os
import select
import socket
import sqlite3
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()
ARGS = None


def audit(**row):
    with LOCK:
        db = sqlite3.connect(ARGS.audit, timeout=10)
        db.execute("""CREATE TABLE IF NOT EXISTS egress (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, client TEXT,
                      method TEXT, host TEXT, port INTEGER, path TEXT, status TEXT, bytes_up INTEGER, bytes_down INTEGER, service TEXT)""")
        db.execute("INSERT INTO egress (at, client, method, host, port, path, status, bytes_up, bytes_down, service) VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), row.get("client"), row.get("method"),
                    row.get("host"), row.get("port"), row.get("path"), str(row.get("status")), row.get("up", 0), row.get("down", 0), row.get("service")))
        db.commit()
        db.close()


def public_host(host):
    """True if every address the host resolves to is public."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return True  # can't resolve here (e.g. behind an outer proxy); the outer side decides
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False
    return True


def allowed(client, host):
    if host in ("localhost",) or host.endswith(".localhost") or host.endswith(".internal"):
        return False, "private destination"
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            return False, "private destination"
    except ValueError:
        if not public_host(host):
            return False, "resolves to a private address"
    rules = ARGS.allowlists.get(client)
    if rules is not None and not any(host == r or host.endswith("." + r) for r in rules):
        return False, f"not on {client}'s allowlist"
    return True, ""


def upstream_proxy():
    u = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    return urllib.parse.urlparse(u) if u else None


def open_tunnel(host, port):
    up = upstream_proxy()
    if not up:
        return socket.create_connection((host, port), timeout=30)
    s = socket.create_connection((up.hostname, up.port or 3128), timeout=30)
    auth = ""
    if up.username:
        cred = base64.b64encode(f"{urllib.parse.unquote(up.username)}:{urllib.parse.unquote(up.password or '')}".encode()).decode()
        auth = f"Proxy-Authorization: Basic {cred}\r\n"
    s.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n{auth}\r\n".encode())
    resp = b""
    while b"\r\n\r\n" not in resp:
        chunk = s.recv(4096)
        if not chunk:
            break
        resp += chunk
    if b" 200" not in resp.split(b"\r\n", 1)[0]:
        s.close()
        first = resp.split(b"\r\n", 1)[0].decode(errors="replace")
        raise OSError(f"upstream proxy refused: {first}")
    return s


def load_vault():
    try:
        return json.load(open(ARGS.vault)).get("services", {})
    except (OSError, ValueError):
        return {}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def client(self):
        h = self.headers.get("Proxy-Authorization", "")
        if h.lower().startswith("basic "):
            try:
                return base64.b64decode(h[6:]).decode().split(":", 1)[0] or "anonymous"
            except Exception:
                pass
        return "anonymous"

    def refuse(self, code, msg, **log):
        audit(status=f"refused: {msg}", **log)
        body = msg.encode()
        self.send_response(code)
        self.send_header("content-type", "text/plain")
        self.send_header("content-length", str(len(body)))
        self.send_header("connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_CONNECT(self):
        host, _, port = self.path.rpartition(":")
        port = int(port or 443)
        client = self.client()
        ok, why = allowed(client, host)
        if not ok:
            return self.refuse(403, why, client=client, method="CONNECT", host=host, port=port)
        try:
            remote = open_tunnel(host, port)
        except OSError as e:
            return self.refuse(502, f"connect failed: {e}", client=client, method="CONNECT", host=host, port=port)
        self.send_response(200, "Connection established")
        self.end_headers()
        up = down = 0
        conns = [self.connection, remote]
        try:
            while True:
                r, _, x = select.select(conns, [], conns, 120)
                if x or not r:
                    break
                for s in r:
                    data = s.recv(65536)
                    if not data:
                        raise EOFError
                    (remote if s is self.connection else self.connection).sendall(data)
                    if s is self.connection:
                        up += len(data)
                    else:
                        down += len(data)
        except (EOFError, OSError):
            pass
        finally:
            remote.close()
            audit(client=client, method="CONNECT", host=host, port=port, status="ok", up=up, down=down)
        self.close_connection = True

    def forward_plain(self):
        u = urllib.parse.urlparse(self.path)
        client = self.client()
        ok, why = allowed(client, u.hostname or "")
        if not ok:
            return self.refuse(403, why, client=client, method=self.command, host=u.hostname, port=u.port or 80, path=u.path)
        self.relay(self.path, {k: v for k, v in self.headers.items() if k.lower() not in ("proxy-authorization", "proxy-connection", "host")},
                   client=client, host=u.hostname, port=u.port or 80, path=u.path)

    def relay(self, url, headers, service=None, **log):
        n = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(n) if n else None
        req = urllib.request.Request(url, data=body, method=self.command, headers=headers)
        try:
            resp = urllib.request.urlopen(req, timeout=120)
            code, data, rh = resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            code, data, rh = e.code, e.read(), e.headers
        except (urllib.error.URLError, OSError) as e:
            return self.refuse(502, f"upstream failed: {e}", method=self.command, service=service, **log)
        self.send_response(code)
        for k, v in rh.items():
            if k.lower() not in ("transfer-encoding", "connection", "content-length", "content-encoding"):
                self.send_header(k, v)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        audit(method=self.command, status=code, up=len(body or b""), down=len(data), service=service, **log)

    def service_call(self):
        _, _, name, *rest = self.path.split("/", 3)
        path = "/" + (rest[0] if rest else "")
        svc = load_vault().get(name)
        if not svc:
            return self.refuse(404, f"no service {name}", client="svc", method=self.command, path=path, service=name)
        presented = self.headers.get("x-anamnesis-cred") or self.headers.get("Authorization", "").replace("Bearer ", "")
        if presented != svc["surrogate"]:
            return self.refuse(403, "surrogate not valid for this service", client="svc", method=self.command,
                               host=urllib.parse.urlparse(svc["base"]).hostname, path=path, service=name)
        target = svc["base"].rstrip("/") + path
        host = urllib.parse.urlparse(target).hostname
        if svc.get("hosts") and host not in svc["hosts"]:
            return self.refuse(403, "host not allowed for this service", client="svc", method=self.command, host=host, path=path, service=name)
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in ("host", "authorization", "x-anamnesis-cred", "connection", "content-length")}
        headers[svc.get("header", "Authorization")] = svc["value"]
        self.relay(target, headers, service=name, client="svc", host=host, port=443, path=urllib.parse.urlparse(target).path)

    def dispatch(self):
        if self.path.startswith("/svc/"):
            return self.service_call()
        if self.path.startswith("http://") or self.path.startswith("https://"):
            return self.forward_plain()
        if self.path == "/health":
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        self.refuse(400, "use me as a proxy or call /svc/<service>/...")

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = dispatch


def main():
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18793)
    ap.add_argument("--audit", required=True)
    ap.add_argument("--vault", required=True)
    ap.add_argument("--allow", action="append", default=[], help="client=host,host (repeatable)")
    ARGS = ap.parse_args()
    ARGS.allowlists = {}
    for rule in ARGS.allow:
        c, _, hosts = rule.partition("=")
        ARGS.allowlists[c] = [h.strip() for h in hosts.split(",") if h.strip()]
    ThreadingHTTPServer(("127.0.0.1", ARGS.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
