"""One client simulator process (owns a shard of users).

setup: register, create/join subreddits from the Zipf plan.
run: login, wait for GO, then online/offline sessions + workload.
"""

import argparse
import asyncio
import json
import os
import random
import sys
import time
import traceback
from collections import Counter

from metrics import Histogram
from protocol import dumps, loads
from zipf import membership_plan, subreddit_name, username, username_width, weighted_index

PASSWORD = "reddit"

# Workload mix while online. "publish" may be a post or a repost.
ACTION_WEIGHTS = (
    ("feed", 28),
    ("poll", 12),
    ("vote", 22),
    ("comment", 16),
    ("publish", 14),
    ("dm", 6),
)
# Rare leave/join so Zipf membership stays visible.
CHURN_PROBABILITY = 0.0015
_WEIGHT_TOTAL = sum(weight for _name, weight in ACTION_WEIGHTS)

TOPICS = (
    "transit", "coffee", "exams", "linux", "movies", "weekend plans",
    "open source", "city council", "meal prep", "keyboards", "hiking",
    "rent", "group projects", "python", "sleep schedules", "libraries",
)

TITLES = (
    "What is your take on {topic}?",
    "Unpopular opinion: {topic} is overrated",
    "Beginner question about {topic}",
    "I tried {topic} for a week",
    "How do you deal with {topic}?",
    "Can we talk about {topic}?",
    "{topic} changed how I see r/{sub}",
    "Lessons learned from {topic}",
)

BODIES = (
    "Curious what other people here actually do.",
    "I have been thinking about this all week.",
    "Posting as text only, no links.",
    "Would love a sanity check before I commit to it.",
    "This is probably obvious and I still want to ask.",
    "Sharing notes in case it saves someone else time.",
    "Not an expert, just comparing experiences.",
    "Happy to hear the counterargument.",
)

COMMENTS = (
    "I mostly agree with this.",
    "The opposite has been true for me.",
    "Adding a small data point from this week.",
    "This is the part I keep coming back to.",
    "Could you say a bit more about that?",
    "Same situation, different outcome.",
    "Thanks, that framing helps.",
    "I would try the simpler version first.",
)

DMS = (
    "Did you see the thread about {topic}?",
    "Quick note on {topic} when you are back online.",
    "That post about {topic} is worth a look.",
    "Replying later is fine. Wanted to flag {topic}.",
)

REPLIES = (
    "Saw it, thanks for the ping.",
    "I will read it when I am online again.",
    "Good catch. I left a comment.",
    "Thanks. I had missed that one.",
)


class RpcError(Exception):
    def __init__(self, message, op=None):
        super().__init__(message)
        self.op = op


def enable_nodelay(writer):
    sock = writer.get_extra_info("socket")
    if sock is None:
        return
    try:
        import socket
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass


class Connection:
    def __init__(self, host, port):
        self.host = host
        self.port = port
        self.reader = None
        self.writer = None
        self.lock = asyncio.Lock()

    async def open(self):
        self.reader, self.writer = await asyncio.open_connection(
            self.host, self.port, limit=2 ** 20
        )
        enable_nodelay(self.writer)

    async def close(self):
        writer = self.writer
        self.writer = None
        self.reader = None
        if writer is None:
            return
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass

    async def rpc(self, payload):
        line = dumps(payload)
        async with self.lock:
            try:
                if self.writer is None:
                    await self.open()
                self.writer.write(line)
                await self.writer.drain()
                resp = await asyncio.wait_for(self.reader.readline(), timeout=60)
                if not resp:
                    raise ConnectionError("connection closed")
                return loads(resp)
            except Exception:
                await self.close()
                raise


class EngineClient:
    def __init__(self, host, port, pool, client_id):
        self.host = host
        self.port = port
        self.pool = pool
        self.client_id = client_id
        self.conns = []
        self.rr = 0
        self.next_id = 1
        self.recording = False
        self.t0 = 0.0
        self.ops = Counter()
        self.errors = Counter()
        self.e2e = {}
        self.engine_lat = {}
        self.per_second = Counter()

    async def start(self):
        for _ in range(self.pool):
            conn = Connection(self.host, self.port)
            await conn.open()
            self.conns.append(conn)

    async def close(self):
        for conn in self.conns:
            await conn.close()
        self.conns = []

    def _next(self):
        conn = self.conns[self.rr]
        self.rr = (self.rr + 1) % len(self.conns)
        return conn

    def _hist(self, bucket, op):
        hist = bucket.get(op)
        if hist is None:
            hist = Histogram(cap=100000, seed=self.client_id + len(bucket) + 1)
            bucket[op] = hist
        return hist

    async def _send(self, payload):
        last = None
        for _attempt in range(3):
            conn = self._next()
            try:
                return await conn.rpc(payload)
            except Exception as exc:
                last = exc
                await asyncio.sleep(0.01)
        raise ConnectionError(str(last))

    async def call(self, payload):
        body = dict(payload)
        body["id"] = self.next_id
        self.next_id += 1
        op = body.get("op", "?")
        started = time.perf_counter()
        try:
            response = await self._send(body)
        except Exception as exc:
            if self.recording:
                self.errors[op] += 1
            raise RpcError(str(exc), op=op)
        elapsed = time.perf_counter() - started
        if self.recording:
            if response.get("ok"):
                self.ops[op] += 1
                self._hist(self.e2e, op).add(elapsed)
                engine_us = response.get("engine_us")
                if isinstance(engine_us, (int, float)):
                    self._hist(self.engine_lat, op).add(float(engine_us) / 1e6)
                if self.t0:
                    second = int(time.monotonic() - self.t0)
                    if second >= 0:
                        self.per_second[second] += 1
            else:
                self.errors[op] += 1
        if not response.get("ok"):
            raise RpcError(response.get("error") or "request failed", op=op)
        return response.get("data")


class SimUser:
    def __init__(self, index, name, rng, subs):
        self.index = index
        self.name = name
        self.rng = rng
        self.subs = list(subs)
        self.sub_set = set(subs)
        self.feed = []
        self.feed_age = 99
        self.token = None
        self.user_id = None


def choose_action(rng):
    pick = rng.randrange(_WEIGHT_TOTAL)
    upto = 0
    for name, weight in ACTION_WEIGHTS:
        upto += weight
        if pick < upto:
            return name
    return "feed"


def make_title(rng, sub):
    return rng.choice(TITLES).format(topic=rng.choice(TOPICS), sub=sub)


def make_body(rng):
    return " ".join(rng.choice(BODIES) for _ in range(rng.randint(1, 3)))


def make_comment(rng):
    return rng.choice(COMMENTS)


def make_dm(rng):
    return rng.choice(DMS).format(topic=rng.choice(TOPICS))


def make_reply(rng):
    return rng.choice(REPLIES)


def flatten_comments(nodes, found):
    for node in nodes:
        found.append(node)
        flatten_comments(node.get("replies") or [], found)


def shard_indexes(n_users, n_clients, client_id):
    counts = [n_users // n_clients] * n_clients
    for i in range(n_users % n_clients):
        counts[i] += 1
    start = sum(counts[:client_id])
    return list(range(start, start + counts[client_id]))


class Simulator:
    def __init__(self, args):
        self.args = args
        self.client_id = args.client_id
        self.n_users = args.users
        self.n_subs = args.subs
        self.duration = args.duration
        self.think = args.think
        self.online_mean = args.online_mean
        self.offline_mean = args.offline_mean
        self.stagger = args.stagger
        self.out_dir = args.out_dir
        self.width = username_width(args.users)
        plan = membership_plan(
            args.users, args.subs, args.avg_memberships, args.zipf, args.seed
        )
        self.targets = plan["targets"]
        self.size_of = {}
        self.all_names = []
        for index, target in enumerate(plan["targets"]):
            name = subreddit_name(index)
            self.all_names.append(name)
            self.size_of[name] = max(1, target)
        self.top_size = max(self.size_of.values()) if self.size_of else 1
        self.local_users = []
        for index in shard_indexes(args.users, args.clients, args.client_id):
            subs = [subreddit_name(i) for i in plan["user_subs"][index]]
            rng = random.Random(args.seed + (index + 1) * 997)
            self.local_users.append(SimUser(index, username(index, self.width), rng, subs))
        self.rpc = EngineClient(args.host, args.port, args.pool, args.client_id)
        self.joined = 0
        self.connects = 0
        self.disconnects = 0
        self.notifications = 0
        self.note_kinds = Counter()
        self.skipped = Counter()
        self.online_time = 0.0
        self.crashes = 0
        self.login_sec = 0.0
        self.measured_sec = 0.0

    def _log(self, text):
        print("[client {0}] {1}".format(self.client_id, text), file=sys.stderr, flush=True)

    async def _wait_subs(self):
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            health = await self.rpc.call({"op": "health"})
            if health["subreddits"] >= self.n_subs:
                return
            await asyncio.sleep(0.05)
        raise RuntimeError("timed out waiting for subreddits to be created")

    async def _register(self, user):
        data = await self.rpc.call({
            "op": "register",
            "username": user.name,
            "password": PASSWORD,
        })
        user.token = data["token"]
        user.user_id = data["user"]["id"]

    async def _login(self, user):
        data = await self.rpc.call({
            "op": "login",
            "username": user.name,
            "password": PASSWORD,
        })
        user.token = data["token"]
        user.user_id = data["user"]["id"]

    async def setup(self):
        started = time.perf_counter()
        await self.rpc.start()
        if not self.local_users:
            raise RuntimeError("this client owns no users")
        await asyncio.gather(*(self._register(user) for user in self.local_users))
        self._log("registered {0} accounts".format(len(self.local_users)))
        created = 0
        if self.client_id == 0:
            token = self.local_users[0].token
            await self.rpc.call({"op": "connect", "token": token})
            for name in self.all_names:
                result = await self.rpc.call({
                    "op": "create_subreddit",
                    "token": token,
                    "name": name,
                    "description": "Community for {0}".format(name),
                })
                if result.get("created"):
                    created += 1
            await self.rpc.call({"op": "disconnect", "token": token})
            self._log("created {0} subreddits".format(created))
        else:
            await self._wait_subs()
        done = 0

        async def join_one(user):
            nonlocal done
            await self.rpc.call({"op": "connect", "token": user.token})
            try:
                for name in user.subs:
                    await self.rpc.call({
                        "op": "join",
                        "token": user.token,
                        "subreddit": name,
                    })
                    self.joined += 1
            finally:
                await self.rpc.call({"op": "disconnect", "token": user.token})
            done += 1
            if done % 100 == 0 or done == len(self.local_users):
                self._log("joined {0}/{1} accounts".format(done, len(self.local_users)))

        await asyncio.gather(*(join_one(user) for user in self.local_users))
        payload = {
            "client_id": self.client_id,
            "phase": "setup",
            "registered": len(self.local_users),
            "joined": self.joined,
            "created_subs": created,
            "seconds": time.perf_counter() - started,
        }
        self._write_json("setup_{0}.json".format(self.client_id), payload)
        await self.rpc.close()
        self._log("setup done in {0:.2f}s".format(payload["seconds"]))

    async def run(self):
        await self.rpc.start()
        started = time.perf_counter()
        await asyncio.gather(*(self._login(user) for user in self.local_users))
        self.login_sec = time.perf_counter() - started
        ready_path = os.path.join(self.out_dir, "ready_{0}".format(self.client_id))
        with open(ready_path, "w", encoding="utf-8") as handle:
            handle.write("ok\n")
        self._log("logged in {0} accounts, waiting for GO".format(len(self.local_users)))
        go_path = os.path.join(self.out_dir, "GO")
        deadline_wait = time.monotonic() + 180
        while not os.path.exists(go_path):
            if time.monotonic() > deadline_wait:
                raise RuntimeError("timed out waiting for GO")
            await asyncio.sleep(0.05)
        self.rpc.recording = True
        self.rpc.t0 = time.monotonic()
        end = self.rpc.t0 + self.duration
        progress = asyncio.create_task(self._progress(end))
        try:
            await asyncio.gather(*(self._run_user(user, end) for user in self.local_users))
        finally:
            progress.cancel()
            try:
                await progress
            except asyncio.CancelledError:
                pass
        self.measured_sec = time.monotonic() - self.rpc.t0
        self._write_json("run_{0}.json".format(self.client_id), self._run_payload())
        await self.rpc.close()
        self._log(
            "run done ops={0} errors={1} in {2:.2f}s".format(
                sum(self.rpc.ops.values()),
                sum(self.rpc.errors.values()),
                self.measured_sec,
            )
        )

    async def _progress(self, end):
        previous = 0
        while time.monotonic() < end:
            await asyncio.sleep(2.0)
            total = sum(self.rpc.ops.values())
            self._log(
                "ops={0} rate={1:.0f}/s errors={2} notes={3}".format(
                    total,
                    (total - previous) / 2.0,
                    sum(self.rpc.errors.values()),
                    self.notifications,
                )
            )
            previous = total

    async def _sleep(self, delay, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        await asyncio.sleep(min(delay, remaining))
        return time.monotonic() < deadline

    def _span(self, rng, mean, low, high):
        draw = rng.expovariate(1.0 / mean)
        if draw < low:
            return low
        if draw > high:
            return high
        return draw

    async def _run_user(self, user, deadline):
        try:
            if not await self._sleep(user.rng.random() * self.stagger, deadline):
                return
            duty = self.online_mean / (self.online_mean + self.offline_mean)
            start_online = user.rng.random() < duty
            first = True
            while time.monotonic() < deadline:
                if not (first and start_online):
                    offline = self._span(user.rng, self.offline_mean, 0.05, 6.0)
                    if not await self._sleep(offline, deadline):
                        return
                first = False
                if time.monotonic() >= deadline:
                    return
                await self._session(user, deadline)
        except Exception:
            self.crashes += 1
            traceback.print_exc()

    async def _session(self, user, deadline):
        try:
            await self.rpc.call({"op": "connect", "token": user.token})
        except RpcError:
            return
        self.connects += 1
        started = time.monotonic()
        session_end = started + self._span(user.rng, self.online_mean, 0.25, 8.0)
        try:
            while time.monotonic() < session_end and time.monotonic() < deadline:
                await self._action(user)
                if self.think > 0 and not await self._sleep(self.think, min(session_end, deadline)):
                    break
        finally:
            self.online_time += time.monotonic() - started
            try:
                await self.rpc.call({"op": "disconnect", "token": user.token})
                self.disconnects += 1
            except RpcError:
                pass

    async def _action(self, user):
        try:
            if user.rng.random() < CHURN_PROBABILITY:
                await self._churn(user)
                return
            kind = choose_action(user.rng)
            if kind == "feed":
                await self._feed(user, force=True)
            elif kind == "poll":
                await self._poll(user)
            elif kind == "vote":
                await self._vote(user)
            elif kind == "comment":
                await self._comment(user)
            elif kind == "publish":
                await self._publish(user)
            elif kind == "dm":
                await self._dm(user)
        except RpcError:
            return

    async def _feed(self, user, force=False):
        if not force and user.feed and user.feed_age < 4:
            user.feed_age += 1
            return user.feed
        sort = user.rng.choice(("new", "new", "top", "hot"))
        data = await self.rpc.call({
            "op": "get_feed",
            "token": user.token,
            "limit": 20,
            "sort": sort,
        })
        user.feed = [post for post in data["posts"] if post["subreddit"] in user.sub_set]
        user.feed_age = 0
        return user.feed

    def _pick_sub(self, user):
        weights = [self.size_of[name] ** 1.4 for name in user.subs]
        return user.subs[weighted_index(user.rng, weights)]

    def _visible_posts(self, user):
        return [
            post for post in user.feed
            if post["subreddit"] in user.sub_set and post["author"]["id"] != user.user_id
        ]

    async def _vote(self, user):
        await self._feed(user)
        choices = self._visible_posts(user)
        if not choices:
            self.skipped["vote"] += 1
            return
        post = user.rng.choice(choices[:15])
        direction = 1 if user.rng.random() < 0.85 else -1
        if user.rng.random() < 0.72:
            await self.rpc.call({
                "op": "vote",
                "token": user.token,
                "target": "post",
                "target_id": post["id"],
                "direction": direction,
            })
            return
        tree = await self.rpc.call({
            "op": "get_comments",
            "token": user.token,
            "post_id": post["id"],
            "limit": 20,
        })
        flat = []
        flatten_comments(tree["comments"], flat)
        comments = [node for node in flat if node["author"]["id"] != user.user_id]
        if not comments:
            await self.rpc.call({
                "op": "vote",
                "token": user.token,
                "target": "post",
                "target_id": post["id"],
                "direction": direction,
            })
            return
        comment = user.rng.choice(comments)
        await self.rpc.call({
            "op": "vote",
            "token": user.token,
            "target": "comment",
            "target_id": comment["id"],
            "direction": direction,
        })

    async def _comment(self, user):
        await self._feed(user)
        choices = [post for post in user.feed if post["subreddit"] in user.sub_set]
        if not choices:
            self.skipped["comment"] += 1
            return
        post = user.rng.choice(choices[:15])
        parent_id = None
        if user.rng.random() < 0.55:
            tree = await self.rpc.call({
                "op": "get_comments",
                "token": user.token,
                "post_id": post["id"],
                "limit": 20,
            })
            flat = []
            flatten_comments(tree["comments"], flat)
            parents = [node for node in flat if node.get("depth", 0) < 8]
            if parents:
                parent_id = user.rng.choice(parents)["id"]
        payload = {
            "op": "comment",
            "token": user.token,
            "post_id": post["id"],
            "body": make_comment(user.rng),
        }
        if parent_id is not None:
            payload["parent_id"] = parent_id
        await self.rpc.call(payload)

    async def _publish(self, user):
        if not user.subs:
            self.skipped["publish"] += 1
            return
        biggest = max(self.size_of[name] for name in user.subs)
        # Bigger communities -> higher chance of repost.
        repost_p = 0.06 + 0.24 * (biggest / float(self.top_size))
        if repost_p > 0.35:
            repost_p = 0.35
        await self._feed(user)
        visible = [post for post in user.feed if post["subreddit"] in user.sub_set]
        destination = self._pick_sub(user)
        if visible and user.rng.random() < repost_p:
            original = user.rng.choice(visible[:12])
            await self.rpc.call({
                "op": "repost",
                "token": user.token,
                "subreddit": destination,
                "post_id": original["id"],
            })
            return
        await self.rpc.call({
            "op": "post",
            "token": user.token,
            "subreddit": destination,
            "title": make_title(user.rng, destination),
            "body": make_body(user.rng),
        })

    async def _dm(self, user):
        inbox = await self.rpc.call({"op": "list_dms", "token": user.token, "limit": 10})
        messages = inbox["messages"]
        if messages and user.rng.random() < 0.7:
            msg = user.rng.choice(messages[:5])
            await self.rpc.call({
                "op": "reply_dm",
                "token": user.token,
                "message_id": msg["id"],
                "body": make_reply(user.rng),
            })
            return
        other = user.rng.randrange(self.n_users)
        if other == user.index:
            other = (other + 1) % self.n_users
        await self.rpc.call({
            "op": "send_dm",
            "token": user.token,
            "to": username(other, self.width),
            "body": make_dm(user.rng),
        })

    async def _churn(self, user):
        if len(user.subs) >= 2 and user.rng.random() < 0.5:
            name = user.rng.choice(user.subs)
            await self.rpc.call({"op": "leave", "token": user.token, "subreddit": name})
            user.subs.remove(name)
            user.sub_set.discard(name)
            user.feed = [post for post in user.feed if post["subreddit"] != name]
            return
        candidates = [name for name in self.all_names if name not in user.sub_set]
        if not candidates:
            self.skipped["churn"] += 1
            return
        weights = [self.size_of[name] for name in candidates]
        name = candidates[weighted_index(user.rng, weights)]
        await self.rpc.call({"op": "join", "token": user.token, "subreddit": name})
        user.subs.append(name)
        user.sub_set.add(name)

    async def _poll(self, user):
        data = await self.rpc.call({"op": "poll", "token": user.token, "limit": 50})
        for note in data["notifications"]:
            self.notifications += 1
            self.note_kinds[note.get("kind", "?")] += 1

    def _export_hists(self, bucket):
        exported = {}
        for op, hist in bucket.items():
            exported[op] = hist.summary(scale=1000.0)
        return exported

    def _run_payload(self):
        if self.rpc.per_second:
            last = max(self.rpc.per_second)
            series = [self.rpc.per_second.get(i, 0) for i in range(last + 1)]
        else:
            series = []
        return {
            "client_id": self.client_id,
            "phase": "run",
            "users": len(self.local_users),
            "login_sec": self.login_sec,
            "measured_sec": self.measured_sec,
            "ops": dict(self.rpc.ops),
            "errors": dict(self.rpc.errors),
            "skipped": dict(self.skipped),
            "e2e_ms": self._export_hists(self.rpc.e2e),
            "engine_ms": self._export_hists(self.rpc.engine_lat),
            "connects": self.connects,
            "disconnects": self.disconnects,
            "notifications": self.notifications,
            "notification_kinds": dict(self.note_kinds),
            "online_time_sec": self.online_time,
            "per_second": series,
            "crashes": self.crashes,
        }

    def _write_json(self, name, payload):
        path = os.path.join(self.out_dir, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Reddit client simulator process")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--client-id", type=int, required=True)
    parser.add_argument("--clients", type=int, required=True)
    parser.add_argument("--users", type=int, required=True)
    parser.add_argument("--subs", type=int, required=True)
    parser.add_argument("--avg-memberships", type=float, default=4.0)
    parser.add_argument("--zipf", type=float, default=1.1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--phase", choices=("setup", "run"), required=True)
    parser.add_argument("--duration", type=float, default=10.0)
    parser.add_argument("--think", type=float, default=0.0)
    parser.add_argument("--pool", type=int, default=16)
    parser.add_argument("--online-mean", type=float, default=3.0)
    parser.add_argument("--offline-mean", type=float, default=1.5)
    parser.add_argument("--stagger", type=float, default=1.0)
    parser.add_argument("--out-dir", required=True)
    return parser.parse_args(argv)


async def async_main(args):
    os.makedirs(args.out_dir, exist_ok=True)
    sim = Simulator(args)
    if args.phase == "setup":
        await sim.setup()
    else:
        await sim.run()


def main(argv=None):
    args = parse_args(argv)
    try:
        asyncio.run(async_main(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print("simulator failed: {0}".format(exc), file=sys.stderr, flush=True)
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
