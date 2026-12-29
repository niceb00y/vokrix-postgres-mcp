#!/usr/bin/env python3
"""MCP over HTTP for this account's own Postgres: execute_sql and search_objects."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import signal
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import tools as ptools

SERVER_NAME = "vokrix-postgres-mcp"
SERVER_VERSION = "1.0.0"
HOST = os.environ.get("POSTGRES_HTTP_HOST", "0.0.0.0")
HTTP_PORT = int(os.environ.get("POSTGRES_HTTP_PORT", "7342"))
MAX_BODY = 1024 * 1024


def log(*a):
    print(f"[{SERVER_NAME}]", *a, file=sys.stderr, flush=True)


def db_ok():
    try:
        conn = ptools.connect()
        cur = conn.cursor()
        cur.execute("select 1")
        cur.fetchall()
        cur.close()
        conn.close()
        return True
    except Exception:
        return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    token = ""
    account_token = ""

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _same(supplied, expected):
        if not expected:
            return False
        return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))

    def _authorized(self):
        auth = self.headers.get("Authorization", "")
        bearer = auth[7:].strip() if auth.startswith("Bearer ") else ""
        if bearer and (self._same(bearer, self.token) or self._same(bearer, self.account_token)):
            return True
        path = urlparse(self.path).path
        first = next((p for p in path.split("/") if p), "")
        if not first:
            return False
        return self._same(first, self.token) or self._same(first, self.account_token)

    def do_HEAD(self):
        self.send_response(405)
        self.send_header("Allow", "GET, POST")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/health"):
            self._send(200, {"ok": True, "server": SERVER_NAME,
                             "tools": list(ptools.tool_names()), "db": db_ok()})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._authorized():
            self._send(401, {"error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY:
            self._send(413, {"error": "Body too large"})
            return
        body = self.rfile.read(length).decode("utf-8", "replace") if length else ""
        try:
            payload = json.loads(body) if body else None
        except ValueError:
            self._send(400, {"error": "invalid json"})
            return
        items = payload if isinstance(payload, list) else [payload]
        out = []
        for m in items:
            if isinstance(m, dict):
                r = handle_message(m)
                if r is not None:
                    out.append(r)
        if not out:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._send(200, out if isinstance(payload, list) else out[0])


def handle_message(msg):
    mid = msg.get("id")
    if mid is None:
        return None
    method = str(msg.get("method") or "")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    def reply(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def error(code, message):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}

    if method == "initialize":
        pv = params.get("protocolVersion") if isinstance(params.get("protocolVersion"), str) else "2025-03-26"
        return reply({
            "protocolVersion": pv,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": ("This is the customer's own Postgres database. Call search_objects "
                             "before writing SQL so the table and column names are the real ones, "
                             "then execute_sql with one statement at a time."),
        })
    if method == "ping":
        return reply({})
    if method == "tools/list":
        return reply({"tools": ptools.tool_schemas()})
    if method == "tools/call":
        name = str(params.get("name") or "")
        if name not in ptools.tool_names():
            return error(-32602, f"Unknown tool: {name}")
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            return reply(ptools.call_tool(name, args))
        except Exception as e:
            return reply({"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True})
    return error(-32601, f"Method not found: {method}")


def _shutdown(signum, frame):
    log("stopping postgres")
    try:
        subprocess.run(["su-exec", "postgres", "pg_ctl", "-D",
                        os.environ.get("PGDATA", "/data/pgdata"), "-m", "fast", "stop"],
                       timeout=25, check=False)
    except Exception as e:
        log("pg_ctl stop failed:", e)
    os._exit(0)


def main():
    token = (os.environ.get("POSTGRES_TOKEN") or "").strip() or secrets.token_urlsafe(24)
    Handler.token = token
    Handler.account_token = (os.environ.get("VOKRIX_ACCOUNT_TOKEN") or "").strip()
    signal.signal(signal.SIGTERM, _shutdown)
    srv = ThreadingHTTPServer((HOST, HTTP_PORT), Handler)
    log(f"MCP over HTTP at http://{HOST}:{HTTP_PORT}/<token>/mcp  db={os.environ.get('POSTGRES_DB', 'vokrix')}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
