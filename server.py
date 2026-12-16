"""Engine process: NDJSON over TCP on localhost."""

import argparse
import asyncio
import json
import os
import resource
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback

from engine import META_OPS, Engine, EngineError
from protocol import dumps, loads

SKIP_METRICS = set(META_OPS) | {"shutdown"}


def enable_nodelay(writer):
    sock = writer.get_extra_info("socket")
    if sock is not None:
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass


class RedditServer:
    def __init__(self, engine, out_path=None):
        self.engine = engine
        self.out_path = out_path
        self.tcp_accepted = 0
        self.shutdown = asyncio.Event()
        self.writers = set()
        self._server = None

    async def start(self, host, port):
        self._server = await asyncio.start_server(
            self.handle, host, port, backlog=1024, limit=2 ** 20
        )
        return self._server.sockets[0].getsockname()[1]

    async def serve_until_shutdown(self):
        await self.shutdown.wait()
        if self._server is not None:
            self._server.close()
        for writer in list(self.writers):
            try:
                writer.close()
            except Exception:
                pass
        if self._server is not None:
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=3)
            except asyncio.TimeoutError:
                pass
        self.dump()

    def dump(self):
        if not self.out_path:
            return
        usage = resource.getrusage(resource.RUSAGE_SELF)
        rss = usage.ru_maxrss
        if sys.platform != "darwin":
            rss *= 1024
        payload = {
            "tcp_accepted": self.tcp_accepted,
            "rusage": {
                "rss_bytes": rss,
                "user_time_sec": usage.ru_utime,
                "system_time_sec": usage.ru_stime,
            },
            "stats": self.engine.metrics(),
            "overview": self.engine.overview(),
            "invariant": self.engine.karma_invariant(),
        }
        directory = os.path.dirname(self.out_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(self.out_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)

    async def handle(self, reader, writer):
        self.tcp_accepted += 1
        self.writers.add(writer)
        enable_nodelay(writer)
        try:
            while not self.shutdown.is_set():
                try:
                    line = await reader.readline()
                except (asyncio.LimitOverrunError, ConnectionResetError, BrokenPipeError, OSError):
                    break
                if not line:
                    break
                if not line.strip():
                    continue
                try:
                    req = loads(line)
                except json.JSONDecodeError:
                    writer.write(dumps({"ok": False, "error": "bad json"}))
                    await writer.drain()
                    continue
                if not isinstance(req, dict):
                    writer.write(dumps({"ok": False, "error": "request must be an object"}))
                    await writer.drain()
                    continue
                op = req.get("op")
                if op == "shutdown":
                    writer.write(dumps({"id": req.get("id"), "ok": True, "data": {"bye": True}}))
                    await writer.drain()
                    self.shutdown.set()
                    break
                started = time.perf_counter()
                try:
                    data = self.engine.handle(req)
                    ok = True
                    error = None
                except EngineError as exc:
                    data = None
                    ok = False
                    error = str(exc)
                    self.engine.record_error(op if isinstance(op, str) else "?")
                except Exception:
                    traceback.print_exc()
                    data = None
                    ok = False
                    error = "internal error"
                    self.engine.record_error(op if isinstance(op, str) else "?")
                elapsed = time.perf_counter() - started
                if ok and isinstance(op, str) and op not in SKIP_METRICS:
                    self.engine.observe(op, elapsed)
                response = {
                    "id": req.get("id"),
                    "ok": ok,
                    "engine_us": round(elapsed * 1e6, 1),
                }
                if ok:
                    response["data"] = data
                else:
                    response["error"] = error
                try:
                    writer.write(dumps(response))
                    await writer.drain()
                except (ConnectionResetError, BrokenPipeError, OSError):
                    break
        finally:
            self.writers.discard(writer)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass


def admin_rpc(port, payload, timeout=5, host="127.0.0.1"):
    """One request from the orchestrator (stats reset, shutdown, health)."""
    raw = dumps(payload)
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(raw)
        buf = b""
        while b"\n" not in buf:
            chunk = sock.recv(1 << 20)
            if not chunk:
                break
            buf += chunk
    if not buf:
        raise ConnectionError("engine closed the connection")
    return loads(buf.split(b"\n", 1)[0])


def _drain(proc):
    try:
        if proc.stdout is None:
            return
        for _line in proc.stdout:
            pass
    except Exception:
        pass


def start_engine_process(out_path=None, host="127.0.0.1", port=0):
    """Launch this file as the engine process and return ``(proc, port)``."""
    cmd = [
        sys.executable,
        os.path.abspath(__file__),
        "--host",
        host,
        "--port",
        str(port),
    ]
    if out_path:
        cmd.extend(["--out", out_path])
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=None,
        text=True,
        env=env,
        cwd=os.path.dirname(os.path.abspath(__file__)),
    )
    line = proc.stdout.readline() if proc.stdout is not None else ""
    if not line:
        code = proc.poll()
        raise RuntimeError("engine exited before it was ready (code {0})".format(code))
    if not line.startswith("READY"):
        raise RuntimeError("engine did not report ready: {0!r}".format(line.strip()))
    ready_port = int(line.split()[1])
    threading.Thread(target=_drain, args=(proc,), daemon=True).start()
    return proc, ready_port


def stop_engine_process(proc, port, host="127.0.0.1"):
    try:
        admin_rpc(port, {"op": "shutdown", "id": 1}, timeout=5, host=host)
    except Exception:
        if proc.poll() is None:
            proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


async def _serve(host, port, out_path):
    engine = Engine()
    server = RedditServer(engine, out_path=out_path)
    actual = await server.start(host, port)
    loop = asyncio.get_running_loop()

    def _stop():
        server.shutdown.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _stop)
        except (NotImplementedError, RuntimeError):
            pass
    print("READY {0}".format(actual), flush=True)
    print(
        "reddit engine listening on {0}:{1}".format(host, actual),
        file=sys.stderr,
        flush=True,
    )
    await server.serve_until_shutdown()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Reddit engine process")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7701)
    parser.add_argument("--out", default="", help="write engine.json here on shutdown")
    args = parser.parse_args(argv)
    try:
        asyncio.run(_serve(args.host, args.port, args.out or None))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
