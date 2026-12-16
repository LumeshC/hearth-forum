"""Orchestrator: start engine + simulators (demo / perf / scale)."""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from collections import Counter

from metrics import pooled_summary
from server import admin_rpc, start_engine_process, stop_engine_process
from zipf import membership_plan

ROOT = os.path.dirname(os.path.abspath(__file__))

SCALE = [
    {"label": "250 users", "users": 250, "clients": 2, "subs": 12, "duration": 8, "pool": 8},
    {"label": "500 users", "users": 500, "clients": 2, "subs": 16, "duration": 8, "pool": 12},
    {"label": "1000 users", "users": 1000, "clients": 4, "subs": 24, "duration": 10, "pool": 16},
    {"label": "2000 users", "users": 2000, "clients": 4, "subs": 32, "duration": 10, "pool": 16},
    {"label": "4000 users", "users": 4000, "clients": 4, "subs": 40, "duration": 10, "pool": 16},
]


def _env():
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _spawn(args):
    return subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "simulator.py")] + args,
        cwd=ROOT,
        env=_env(),
    )


def _wait_all(procs, timeout, label):
    deadline = time.time() + timeout
    pending = list(procs)
    while pending:
        if time.time() > deadline:
            for proc in pending:
                if proc.poll() is None:
                    proc.kill()
            raise RuntimeError("{0} timed out after {1:.0f}s".format(label, timeout))
        still = []
        for proc in pending:
            code = proc.poll()
            if code is None:
                still.append(proc)
            elif code != 0:
                raise RuntimeError("{0} exited with status {1}".format(label, code))
        pending = still
        if pending:
            time.sleep(0.1)


def _wait_files(paths, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if all(os.path.exists(path) for path in paths):
            return
        time.sleep(0.05)
    missing = [path for path in paths if not os.path.exists(path)]
    raise RuntimeError("timed out waiting for {0}".format(", ".join(missing)))


def _sim_args(config, phase, client_id, port, out_dir):
    return [
        "--host", config["host"],
        "--port", str(port),
        "--client-id", str(client_id),
        "--clients", str(config["clients"]),
        "--users", str(config["users"]),
        "--subs", str(config["subs"]),
        "--avg-memberships", str(config["avg_memberships"]),
        "--zipf", str(config["zipf_s"]),
        "--seed", str(config["seed"]),
        "--phase", phase,
        "--duration", str(config["duration"]),
        "--think", str(config["think"]),
        "--pool", str(config["pool"]),
        "--online-mean", str(config["online_mean"]),
        "--offline-mean", str(config["offline_mean"]),
        "--stagger", str(config["stagger"]),
        "--out-dir", out_dir,
    ]


def _load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _pool_latency(clients, key):
    names = set()
    for client in clients:
        names.update((client.get(key) or {}).keys())
    pooled = {}
    for name in sorted(names):
        blocks = []
        for client in clients:
            block = (client.get(key) or {}).get(name)
            if block:
                blocks.append(block)
        pooled[name] = pooled_summary(blocks)
    return pooled


def _overall(clients, key):
    blocks = []
    for client in clients:
        for block in (client.get(key) or {}).values():
            if block:
                blocks.append(block)
    return pooled_summary(blocks)


def _merge(config, out_dir, setup_wall, run_wall, plan):
    clients = []
    setups = []
    for client_id in range(config["clients"]):
        clients.append(_load_json(os.path.join(out_dir, "run_{0}.json".format(client_id))))
        setups.append(_load_json(os.path.join(out_dir, "setup_{0}.json".format(client_id))))
    engine = _load_json(os.path.join(out_dir, "engine.json"))
    ops = Counter()
    errors = Counter()
    skipped = Counter()
    note_kinds = Counter()
    for client in clients:
        ops.update(client.get("ops") or {})
        errors.update(client.get("errors") or {})
        skipped.update(client.get("skipped") or {})
        note_kinds.update(client.get("notification_kinds") or {})
    measured = max(client["measured_sec"] for client in clients) if clients else 0
    successful = sum(ops.values())
    per_second = []
    for client in clients:
        for index, value in enumerate(client.get("per_second") or []):
            while len(per_second) <= index:
                per_second.append(0)
            per_second[index] += value
    online_time = sum(client["online_time_sec"] for client in clients)
    possible = config["users"] * measured if measured else 0
    e2e = _pool_latency(clients, "e2e_ms")
    engine_ms = _pool_latency(clients, "engine_ms")
    # Drop raw samples from the published summary. Percentiles are already computed.
    def slim(table):
        out = {}
        for name, block in table.items():
            item = dict(block)
            item.pop("samples", None)
            out[name] = item
        return out

    summary = {
        "config": config,
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "rss_bytes": engine.get("rusage", {}).get("rss_bytes"),
            "user_time_sec": engine.get("rusage", {}).get("user_time_sec"),
            "system_time_sec": engine.get("rusage", {}).get("system_time_sec"),
        },
        "setup_wall_sec": setup_wall,
        "run_wall_sec": run_wall,
        "targets": plan["targets"],
        "expected_memberships": sum(len(subs) for subs in plan["user_subs"].values()),
        "setup": {
            "wall_sec": setup_wall,
            "registered": sum(item["registered"] for item in setups),
            "joined": sum(item["joined"] for item in setups),
            "created_subs": sum(item["created_subs"] for item in setups),
            "client_seconds": [item["seconds"] for item in setups],
        },
        "clients": {
            "ops": dict(ops),
            "errors": dict(errors),
            "skipped": dict(skipped),
            "e2e_ms": slim(e2e),
            "engine_ms": slim(engine_ms),
            "e2e_overall_ms": slim({"all": _overall(clients, "e2e_ms")})["all"],
            "engine_overall_ms": slim({"all": _overall(clients, "engine_ms")})["all"],
            "connects": sum(client["connects"] for client in clients),
            "disconnects": sum(client["disconnects"] for client in clients),
            "notifications": sum(client["notifications"] for client in clients),
            "notification_kinds": dict(note_kinds),
            "online_time_sec": online_time,
            "online_fraction": (online_time / possible) if possible else 0,
            "successful_ops": successful,
            "measured_sec": measured,
            "throughput_ops_per_sec": (successful / measured) if measured else 0,
            "per_second": per_second,
            "crashes": sum(client["crashes"] for client in clients),
            "login_sec": max(client["login_sec"] for client in clients),
        },
        "engine": engine.get("stats", {}),
        "overview": engine.get("overview", {}),
        "invariant": engine.get("invariant", {}),
        "tcp_accepted": engine.get("tcp_accepted"),
    }
    path = os.path.join(out_dir, "summary.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(summary, handle)
    return summary


def _fmt_ms(value):
    if value is None:
        return "n/a"
    return "{0:.2f}".format(value)


def print_summary(summary):
    clients = summary["clients"]
    config = summary["config"]
    print("")
    print("=== {0} users, {1} client processes, {2:.0f}s ===".format(
        config["users"], config["clients"], config["duration"]
    ))
    print("setup {0:.2f}s   login {1:.2f}s   throughput {2:.0f} ops/s   online {3:.0%}".format(
        summary["setup_wall_sec"],
        clients["login_sec"],
        clients["throughput_ops_per_sec"],
        clients["online_fraction"],
    ))
    overall = clients["e2e_overall_ms"]
    service = clients["engine_overall_ms"]
    print("end-to-end ms   mean {0}   p50 {1}   p95 {2}   p99 {3}".format(
        _fmt_ms(overall.get("mean")),
        _fmt_ms(overall.get("p50")),
        _fmt_ms(overall.get("p95")),
        _fmt_ms(overall.get("p99")),
    ))
    print("engine ms       mean {0}   p50 {1}   p95 {2}   p99 {3}".format(
        _fmt_ms(service.get("mean")),
        _fmt_ms(service.get("p50")),
        _fmt_ms(service.get("p95")),
        _fmt_ms(service.get("p99")),
    ))
    ops = clients["ops"]
    interesting = ("post", "repost", "comment", "vote", "get_feed", "send_dm", "reply_dm", "connect", "disconnect", "poll")
    print("ops: " + "  ".join("{0}={1}".format(name, ops.get(name, 0)) for name in interesting if ops.get(name, 0)))
    invariant = summary.get("invariant") or {}
    print("karma invariant: {0}".format("holds" if invariant.get("ok") else "FAILED"))
    overview = summary.get("overview") or {}
    print("posts {0}  reposts {1}  comments {2}  messages {3}  notifications {4}".format(
        overview.get("posts", 0),
        overview.get("reposts", 0),
        overview.get("comments", 0),
        overview.get("messages", 0),
        clients["notifications"],
    ))
    subs = (overview.get("subreddits") or [])[:5]
    if subs:
        print("largest subreddits:")
        for sub in subs:
            print("  r/{0:<22} members={1:<5} posts={2:<5} reposts={3}".format(
                sub["name"], sub["members"], sub["posts"], sub["reposts"]
            ))
    errors = sum((clients.get("errors") or {}).values())
    if errors or clients["crashes"]:
        print("errors {0}   user crashes {1}".format(errors, clients["crashes"]))


def run_once(config, out_dir):
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    plan = membership_plan(
        config["users"],
        config["subs"],
        config["avg_memberships"],
        config["zipf_s"],
        config["seed"],
    )
    expected = sum(len(subs) for subs in plan["user_subs"].values())
    engine_path = os.path.join(out_dir, "engine.json")
    proc, port = start_engine_process(out_path=engine_path, host=config["host"], port=0)
    simulators = []
    try:
        print("engine ready on {0}:{1}".format(config["host"], port), flush=True)
        setup_started = time.perf_counter()
        for client_id in range(config["clients"]):
            simulators.append(_spawn(_sim_args(config, "setup", client_id, port, out_dir)))
        _wait_all(simulators, timeout=300, label="setup")
        setup_wall = time.perf_counter() - setup_started
        health = admin_rpc(port, {"op": "health", "id": 1}, host=config["host"])
        if not health.get("ok"):
            raise RuntimeError("health check failed: {0}".format(health))
        data = health["data"]
        if data["users"] != config["users"] or data["subreddits"] != config["subs"]:
            raise RuntimeError("setup counts were {0}".format(data))
        if data["memberships"] != expected:
            raise RuntimeError(
                "memberships {0} did not match the Zipf plan {1}".format(data["memberships"], expected)
            )
        if data["online"] != 0:
            raise RuntimeError("{0} users were still online after setup".format(data["online"]))
        print("setup ok in {0:.2f}s ({1} memberships)".format(setup_wall, expected), flush=True)

        simulators = []
        for client_id in range(config["clients"]):
            simulators.append(_spawn(_sim_args(config, "run", client_id, port, out_dir)))
        ready = [os.path.join(out_dir, "ready_{0}".format(i)) for i in range(config["clients"])]
        _wait_files(ready, timeout=180)
        reset = admin_rpc(port, {"op": "stats_reset", "id": 1}, host=config["host"])
        if not reset.get("ok"):
            raise RuntimeError("could not reset engine metrics")
        run_started = time.perf_counter()
        with open(os.path.join(out_dir, "GO"), "w", encoding="utf-8") as handle:
            handle.write("go\n")
        _wait_all(simulators, timeout=config["duration"] + 180, label="run")
        run_wall = time.perf_counter() - run_started
        simulators = []
    finally:
        for sim in simulators:
            if sim.poll() is None:
                sim.terminate()
        if proc.poll() is None:
            stop_engine_process(proc, port, host=config["host"])
    summary = _merge(config, out_dir, setup_wall, run_wall, plan)
    print_summary(summary)
    if not summary["invariant"].get("ok"):
        raise RuntimeError("karma invariant failed after the run")
    return summary


def _config_from_args(args, label):
    if args.users < args.clients:
        raise SystemExit("users must be at least the number of client processes")
    if args.subs < 1 or args.pool < 1 or args.duration <= 0 or args.zipf <= 0:
        raise SystemExit("subs, pool, duration, and zipf must be positive")
    return {
        "label": label,
        "users": args.users,
        "clients": args.clients,
        "subs": args.subs,
        "avg_memberships": args.avg_memberships,
        "zipf_s": args.zipf,
        "seed": args.seed,
        "duration": args.duration,
        "think": args.think,
        "pool": args.pool,
        "online_mean": args.online_mean,
        "offline_mean": args.offline_mean,
        "stagger": args.stagger,
        "host": args.host,
    }


def cmd_demo():
    from demo import run_scenario
    import asyncio

    proc, port = start_engine_process(host="127.0.0.1", port=0)
    try:
        asyncio.run(run_scenario("127.0.0.1", port))
    finally:
        if proc.poll() is None:
            stop_engine_process(proc, port)
    return 0


def cmd_perf(args):
    config = _config_from_args(args, "{0} users".format(args.users))
    out_dir = os.path.abspath(args.out)
    run_once(config, out_dir)
    print("wrote {0}".format(os.path.join(out_dir, "summary.json")))
    return 0


def cmd_scale(args):
    index = []
    root = os.path.abspath(args.out)
    os.makedirs(root, exist_ok=True)
    for spec in SCALE:
        print("\n-------- {0} --------".format(spec["label"]), flush=True)
        config = {
            "label": spec["label"],
            "users": spec["users"],
            "clients": spec["clients"],
            "subs": spec["subs"],
            "avg_memberships": args.avg_memberships,
            "zipf_s": args.zipf,
            "seed": args.seed,
            "duration": spec["duration"],
            "think": args.think,
            "pool": spec["pool"],
            "online_mean": args.online_mean,
            "offline_mean": args.offline_mean,
            "stagger": args.stagger,
            "host": args.host,
        }
        out_dir = os.path.join(root, "u{0}".format(spec["users"]))
        run_once(config, out_dir)
        index.append({"label": spec["label"], "dir": out_dir, "users": spec["users"]})
        with open(os.path.join(root, "scale_index.json"), "w", encoding="utf-8") as handle:
            json.dump({"runs": index}, handle, indent=2)
    print("\nwrote {0}".format(os.path.join(root, "scale_index.json")))
    return 0


def _add_workload_flags(parser, include_size):
    if include_size:
        parser.add_argument("--users", type=int, default=1000)
        parser.add_argument("--clients", type=int, default=4)
        parser.add_argument("--subs", type=int, default=24)
        parser.add_argument("--duration", type=float, default=10.0)
        parser.add_argument("--pool", type=int, default=16)
        parser.add_argument("--out", default=os.path.join("results", "perf"))
    parser.add_argument("--avg-memberships", type=float, default=4.0)
    parser.add_argument("--zipf", type=float, default=1.1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--think", type=float, default=0.0)
    parser.add_argument("--online-mean", type=float, default=3.0)
    parser.add_argument("--offline-mean", type=float, default=1.5)
    parser.add_argument("--stagger", type=float, default=1.0)
    parser.add_argument("--host", default="127.0.0.1")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the Reddit engine and simulators")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("demo", help="scripted functional demo against a live engine")
    perf = sub.add_parser("perf", help="one measured simulation")
    _add_workload_flags(perf, include_size=True)
    scale = sub.add_parser("scale", help="several population sizes, for the report")
    _add_workload_flags(scale, include_size=False)
    scale.add_argument("--out", default=os.path.join("results", "scale"))
    args = parser.parse_args(argv)
    try:
        if args.cmd == "demo":
            return cmd_demo()
        if args.cmd == "perf":
            return cmd_perf(args)
        if args.cmd == "scale":
            return cmd_scale(args)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    return 1


if __name__ == "__main__":
    sys.exit(main())
