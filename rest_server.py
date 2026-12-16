"""REST API server for the Reddit engine (Project 4.2).

Uses Python's standard ThreadingHTTPServer so there are no extra framework
dependencies. Can talk to an existing TCP engine process (--engine-port)
or run an embedded Engine in-process (default).
"""

import argparse
import json
import os
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from engine import Engine, EngineError
from protocol import dumps, loads


class EngineBridge:
    """Forwards operations to either an in-process Engine or a TCP engine."""

    def __init__(self, engine=None, engine_host="127.0.0.1", engine_port=0):
        self.engine = engine
        self.engine_host = engine_host
        self.engine_port = engine_port
        self._lock = threading.Lock()
        self._seq = 1

    def call(self, payload):
        if self.engine is not None:
            with self._lock:
                return self.engine.handle(payload)
        req = dict(payload)
        with self._lock:
            req["id"] = self._seq
            self._seq += 1
        raw = dumps(req)
        with socket.create_connection((self.engine_host, self.engine_port), timeout=10) as sock:
            sock.settimeout(10)
            sock.sendall(raw)
            buf = b""
            while b"\n" not in buf:
                chunk = sock.recv(1 << 20)
                if not chunk:
                    break
                buf += chunk
        if not buf:
            raise EngineError("engine closed the connection")
        resp = loads(buf.split(b"\n", 1)[0])
        if not resp.get("ok"):
            raise EngineError(resp.get("error") or "request failed")
        return resp.get("data")


def _status_for_error(message):
    msg = (message or "").lower()
    if "authentication" in msg or "credentials" in msg:
        return 401
    if "offline" in msg or "join the subreddit" in msg or "participant" in msg or "own content" in msg:
        return 403
    if "not found" in msg or "no such" in msg:
        return 404
    if "taken" in msg:
        return 409
    return 400


# URL patterns
RE_USER_PUBKEY = re.compile(r"^/api/v1/users/([^/]+)/public_key$")
RE_USER_PROFILE = re.compile(r"^/api/v1/users/([^/]+)$")
RE_SUB_SUBSCRIBE = re.compile(r"^/api/v1/r/([^/]+)/subscribe$")
RE_SUB_POSTS = re.compile(r"^/api/v1/r/([^/]+)/posts$")
RE_SUB_REPOST = re.compile(r"^/api/v1/r/([^/]+)/repost$")
RE_POST_COMMENTS = re.compile(r"^/api/v1/posts/(\d+)/comments$")
RE_POST_ITEM = re.compile(r"^/api/v1/posts/(\d+)$")
RE_MSG_REPLY = re.compile(r"^/api/v1/messages/(\d+)/reply$")

WEB_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


class RedditRestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Suppress default BaseHTTPRequestHandler stderr spam; we emit our own structured log.
        return

    def _log(self, method, path, status, ms, note=""):
        if not self.server.verbose:
            return
        ts = time.strftime("%H:%M:%S")
        extra = " ({0})".format(note) if note else ""
        print(
            "[REST {0}] {1:<6} {2:<38} -> {3}  {4:.2f}ms{5}".format(
                ts, method, path, status, ms, extra
            ),
            flush=True,
        )

    def _token(self):
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return self.headers.get("X-Auth-Token")

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise EngineError("invalid JSON body")
        if not isinstance(data, dict):
            raise EngineError("JSON body must be an object")
        return data

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _dispatch(self, method):
        started = time.perf_counter()
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)
        token = self._token()
        status = 200
        note = ""
        try:
            body = self._read_json() if method in ("POST", "PUT", "PATCH") else {}
            status, data, note = self._route(method, path, qs, body, token)
            self._send_json(status, {"ok": True, "data": data})
        except EngineError as exc:
            status = _status_for_error(str(exc))
            note = str(exc)
            self._send_json(status, {"ok": False, "error": str(exc)})
        except Exception as exc:
            status = 500
            note = str(exc)
            self._send_json(status, {"ok": False, "error": "internal server error"})
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        self._log(method, self.path, status, elapsed_ms, note)

    def _first(self, qs, key, default=None):
        vals = qs.get(key)
        return vals[0] if vals else default

    def _int_param(self, qs, key, default=None):
        val = self._first(qs, key)
        if val is None:
            return default
        try:
            return int(val)
        except ValueError:
            raise EngineError("{0} must be an integer".format(key))

    def _route(self, method, path, qs, body, token):
        bridge = self.server.bridge

        # Health
        if method == "GET" and path == "/api/v1/health":
            return 200, bridge.call({"op": "health"}), "health"

        # Accounts
        if method == "POST" and path == "/api/v1/register":
            req = {
                "op": "register",
                "username": body.get("username"),
                "password": body.get("password"),
            }
            if body.get("public_key") is not None:
                req["public_key"] = body.get("public_key")
            data = bridge.call(req)
            return 201, data, "user={0}".format(data["user"]["username"])

        if method == "POST" and path == "/api/v1/login":
            data = bridge.call({
                "op": "login",
                "username": body.get("username"),
                "password": body.get("password"),
            })
            return 200, data, "user={0}".format(data["user"]["username"])

        if method == "POST" and path == "/api/v1/connect":
            data = bridge.call({"op": "connect", "token": token})
            return 200, data, "online"

        if method == "POST" and path == "/api/v1/disconnect":
            data = bridge.call({"op": "disconnect", "token": token})
            return 200, data, "offline"

        if method == "GET" and path == "/api/v1/me":
            data = bridge.call({"op": "get_profile", "token": token})
            return 200, data, "user={0}".format(data["username"])

        m = RE_USER_PUBKEY.match(path)
        if method == "GET" and m:
            uname = unquote(m.group(1))
            data = bridge.call({"op": "get_public_key", "username": uname})
            return 200, data, "pubkey={0}".format(uname)

        m = RE_USER_PROFILE.match(path)
        if method == "GET" and m:
            uname = unquote(m.group(1))
            data = bridge.call({"op": "get_profile", "token": token, "username": uname})
            return 200, data, "profile={0}".format(uname)

        # Subreddits
        if method == "GET" and path == "/api/v1/subreddits":
            data = bridge.call({"op": "list_subreddits", "token": token})
            return 200, data, "count={0}".format(len(data["subreddits"]))

        if method == "POST" and path == "/api/v1/subreddits":
            data = bridge.call({
                "op": "create_subreddit",
                "token": token,
                "name": body.get("name"),
                "description": body.get("description", ""),
            })
            code = 201 if data.get("created") else 200
            return code, data, "r/{0}".format(data["name"])

        m = RE_SUB_SUBSCRIBE.match(path)
        if m:
            sub = unquote(m.group(1))
            if method == "POST":
                data = bridge.call({"op": "join", "token": token, "subreddit": sub})
                return 200, data, "join r/{0}".format(sub)
            if method == "DELETE":
                data = bridge.call({"op": "leave", "token": token, "subreddit": sub})
                return 200, data, "leave r/{0}".format(sub)

        # Posts in a subreddit
        m = RE_SUB_POSTS.match(path)
        if m:
            sub = unquote(m.group(1))
            if method == "GET":
                req = {
                    "op": "get_subreddit_posts",
                    "token": token,
                    "subreddit": sub,
                    "sort": self._first(qs, "sort", "new"),
                }
                lim = self._int_param(qs, "limit")
                if lim is not None:
                    req["limit"] = lim
                data = bridge.call(req)
                return 200, data, "r/{0} posts={1}".format(sub, len(data["posts"]))
            if method == "POST":
                req = {
                    "op": "post",
                    "token": token,
                    "subreddit": sub,
                    "title": body.get("title"),
                    "body": body.get("body"),
                }
                if body.get("signature") is not None:
                    req["signature"] = body.get("signature")
                data = bridge.call(req)
                signed = " signed" if data.get("signature") else ""
                return 201, data, "post #{0} in r/{1}{2}".format(data["id"], sub, signed)

        m = RE_SUB_REPOST.match(path)
        if method == "POST" and m:
            sub = unquote(m.group(1))
            req = {
                "op": "repost",
                "token": token,
                "subreddit": sub,
                "post_id": body.get("post_id"),
            }
            if body.get("signature") is not None:
                req["signature"] = body.get("signature")
            data = bridge.call(req)
            return 201, data, "repost #{0} -> r/{1}".format(data["id"], sub)

        # Feed
        if method == "GET" and path == "/api/v1/feed":
            req = {
                "op": "get_feed",
                "token": token,
                "sort": self._first(qs, "sort", "new"),
            }
            lim = self._int_param(qs, "limit")
            if lim is not None:
                req["limit"] = lim
            data = bridge.call(req)
            return 200, data, "posts={0}".format(len(data["posts"]))

        # Single post & comments
        m = RE_POST_COMMENTS.match(path)
        if m:
            post_id = int(m.group(1))
            if method == "GET":
                req = {"op": "get_comments", "token": token, "post_id": post_id}
                lim = self._int_param(qs, "limit")
                depth = self._int_param(qs, "max_depth")
                if lim is not None:
                    req["limit"] = lim
                if depth is not None:
                    req["max_depth"] = depth
                data = bridge.call(req)
                return 200, data, "post #{0} roots={1}".format(post_id, len(data["comments"]))
            if method == "POST":
                req = {
                    "op": "comment",
                    "token": token,
                    "post_id": post_id,
                    "body": body.get("body"),
                }
                if body.get("parent_id") is not None:
                    req["parent_id"] = body.get("parent_id")
                data = bridge.call(req)
                return 201, data, "comment #{0} depth={1}".format(data["id"], data["depth"])

        m = RE_POST_ITEM.match(path)
        if method == "GET" and m:
            post_id = int(m.group(1))
            data = bridge.call({"op": "get_post", "token": token, "post_id": post_id})
            return 200, data, "post #{0}".format(post_id)

        # Vote
        if method == "POST" and path == "/api/v1/vote":
            data = bridge.call({
                "op": "vote",
                "token": token,
                "target": body.get("target"),
                "target_id": body.get("target_id"),
                "direction": body.get("direction"),
            })
            return 200, data, "{0} #{1} score={2}".format(
                data["target"], data["target_id"], data["score"]
            )

        # Direct messages
        if path == "/api/v1/messages":
            if method == "GET":
                req = {"op": "list_dms", "token": token}
                lim = self._int_param(qs, "limit")
                if lim is not None:
                    req["limit"] = lim
                data = bridge.call(req)
                return 200, data, "dms={0}".format(len(data["messages"]))
            if method == "POST":
                data = bridge.call({
                    "op": "send_dm",
                    "token": token,
                    "to": body.get("to"),
                    "body": body.get("body"),
                })
                return 201, data, "dm #{0} -> {1}".format(data["id"], data["to"])

        m = RE_MSG_REPLY.match(path)
        if method == "POST" and m:
            msg_id = int(m.group(1))
            data = bridge.call({
                "op": "reply_dm",
                "token": token,
                "message_id": msg_id,
                "body": body.get("body"),
            })
            return 201, data, "reply #{0} to #{1}".format(data["id"], msg_id)

        # Search
        if method == "GET" and path == "/api/v1/search":
            req = {"op": "search", "token": token, "q": self._first(qs, "q", "")}
            lim = self._int_param(qs, "limit")
            if lim is not None:
                req["limit"] = lim
            data = bridge.call(req)
            return 200, data, "q={0!r} subs={1} posts={2}".format(
                data["q"], len(data["subreddits"]), len(data["posts"])
            )

        # Notifications
        if method == "GET" and path == "/api/v1/notifications":
            req = {"op": "poll", "token": token}
            lim = self._int_param(qs, "limit")
            if lim is not None:
                req["limit"] = lim
            data = bridge.call(req)
            return 200, data, "notes={0}".format(len(data["notifications"]))

        raise EngineError("not found: {0} {1}".format(method, path))

    def _serve_static(self, path):
        if path in ("/", "/index.html"):
            rel = "index.html"
        elif path.startswith("/static/"):
            rel = path[len("/static/"):]
        else:
            return False
        if not rel or ".." in rel or rel.startswith("/"):
            self._send_json(404, {"ok": False, "error": "not found"})
            return True
        full = os.path.normpath(os.path.join(WEB_ROOT, rel))
        if not full.startswith(WEB_ROOT) or not os.path.isfile(full):
            self._send_json(404, {"ok": False, "error": "not found"})
            return True
        ext = os.path.splitext(full)[1].lower()
        with open(full, "rb") as handle:
            body = handle.read()
        self.send_response(200)
        self.send_header("Content-Type", STATIC_TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        return True

    def do_GET(self):
        parsed = urlparse(self.path)
        if self._serve_static(parsed.path):
            return
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")


class RedditRestServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, server_address, bridge, verbose=True):
        self.bridge = bridge
        self.verbose = verbose
        super().__init__(server_address, RedditRestHandler)


def make_rest_server(host="127.0.0.1", port=8080, engine_host="127.0.0.1", engine_port=0, verbose=True):
    if engine_port and engine_port > 0:
        bridge = EngineBridge(engine=None, engine_host=engine_host, engine_port=engine_port)
    else:
        bridge = EngineBridge(engine=Engine())
    return RedditRestServer((host, port), bridge, verbose=verbose)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Reddit REST API server (Project 4.2)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--engine-host", default="127.0.0.1")
    parser.add_argument(
        "--engine-port",
        type=int,
        default=0,
        help="TCP port of a running server.py engine (0 = embedded in-process engine)",
    )
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="seed sample communities, posts, and demo accounts (embedded engine only)",
    )
    args = parser.parse_args(argv)
    srv = make_rest_server(
        host=args.host,
        port=args.port,
        engine_host=args.engine_host,
        engine_port=args.engine_port,
        verbose=not args.quiet,
    )
    if args.demo:
        if args.engine_port:
            print("--demo requires the embedded engine (omit --engine-port)", file=sys.stderr)
            return 2
        from seed_demo import seed_engine
        seed_engine(srv.bridge.engine)
    actual_port = srv.server_address[1]
    mode = (
        "TCP engine at {0}:{1}".format(args.engine_host, args.engine_port)
        if args.engine_port
        else "embedded engine"
    )
    print(
        "REST API listening on http://{0}:{1} ({2})".format(args.host, actual_port, mode),
        flush=True,
    )
    if args.demo:
        print("Demo UI: http://{0}:{1}/  (login alice / password demo)".format(args.host, actual_port), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
