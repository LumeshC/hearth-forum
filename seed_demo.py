"""Seed a few communities so the web UI has something to show on first load."""


DEMO_PASSWORD = "demo"


def seed_engine(engine):
    """Create demo users and content. Safe to call once on a fresh engine."""
    if engine.users:
        return

    def register(name):
        data = engine.handle({
            "op": "register",
            "username": name,
            "password": DEMO_PASSWORD,
        })
        engine.handle({"op": "connect", "token": data["token"]})
        return data["token"]

    alice = register("alice")
    bob = register("bob")
    carol = register("carol")

    for name, desc, token in (
        ("systems", "Distributed systems, OS, and networking", alice),
        ("python", "Python language and tooling", bob),
        ("campus", "Campus life and announcements", carol),
    ):
        engine.handle({
            "op": "create_subreddit",
            "token": token,
            "name": name,
            "description": desc,
        })

    for token, subs in (
        (alice, ("systems", "python", "campus")),
        (bob, ("systems", "python")),
        (carol, ("campus", "systems")),
    ):
        for sub in subs:
            engine.handle({"op": "join", "token": token, "subreddit": sub})

    p1 = engine.handle({
        "op": "post",
        "token": alice,
        "subreddit": "systems",
        "title": "Why the engine is a separate process",
        "body": "Clients own sessions. The engine owns state. Fan-out only reaches users who are online.",
    })
    p2 = engine.handle({
        "op": "post",
        "token": bob,
        "subreddit": "python",
        "title": "Stdlib HTTP is enough for a demo API",
        "body": "ThreadingHTTPServer keeps the REST layer small and easy to run.",
    })
    engine.handle({
        "op": "post",
        "token": carol,
        "subreddit": "campus",
        "title": "Study group tonight in the lab",
        "body": "We will walk through feeds, votes, and nested comments.",
    })
    engine.handle({
        "op": "repost",
        "token": bob,
        "subreddit": "systems",
        "post_id": p2["id"],
    })

    c1 = engine.handle({
        "op": "comment",
        "token": bob,
        "post_id": p1["id"],
        "body": "The TCP split is the part I would keep even if the API changes.",
    })
    c2 = engine.handle({
        "op": "comment",
        "token": carol,
        "post_id": p1["id"],
        "parent_id": c1["id"],
        "body": "Agreed. Offline users should catch up from the feed, not a queue.",
    })
    engine.handle({
        "op": "comment",
        "token": alice,
        "post_id": p1["id"],
        "parent_id": c2["id"],
        "body": "That is how this demo is wired.",
    })

    engine.handle({
        "op": "vote", "token": bob, "target": "post", "target_id": p1["id"], "direction": 1,
    })
    engine.handle({
        "op": "vote", "token": carol, "target": "post", "target_id": p1["id"], "direction": 1,
    })
    engine.handle({
        "op": "vote", "token": alice, "target": "comment", "target_id": c1["id"], "direction": 1,
    })
    engine.handle({
        "op": "send_dm", "token": alice, "to": "bob", "body": "Can you review the REST demo before lab?",
    })
