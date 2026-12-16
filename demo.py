"""Functional demo against a live engine (run.py demo, or --port)."""

import argparse
import asyncio
import sys

from protocol import dumps, loads


def check(label, cond, detail=""):
    if cond:
        print("  PASS  {0}".format(label))
        return
    extra = " ({0})".format(detail) if detail else ""
    print("  FAIL  {0}{1}".format(label, extra))
    raise SystemExit(1)


def show_tree(nodes, indent=0):
    for node in nodes:
        print("{0}- {1} (depth {2}, score {3}): {4}".format(
            "    " * indent,
            node["author"]["username"],
            node["depth"],
            node["score"],
            node["body"],
        ))
        show_tree(node.get("replies") or [], indent + 1)


class Client:
    def __init__(self, host, port):
        self.host = host
        self.port = port
        self.reader = None
        self.writer = None
        self.next_id = 1

    async def open(self):
        self.reader, self.writer = await asyncio.open_connection(self.host, self.port, limit=2 ** 20)

    async def close(self):
        if self.writer is not None:
            self.writer.close()
            await self.writer.wait_closed()

    async def call(self, payload):
        body = dict(payload)
        body["id"] = self.next_id
        self.next_id += 1
        self.writer.write(dumps(body))
        await self.writer.drain()
        line = await self.reader.readline()
        if not line:
            raise RuntimeError("engine closed the connection during {0}".format(body.get("op")))
        response = loads(line)
        if not response.get("ok"):
            raise RuntimeError("{0} failed: {1}".format(body.get("op"), response.get("error")))
        return response["data"]

    async def fails(self, payload):
        body = dict(payload)
        body["id"] = self.next_id
        self.next_id += 1
        self.writer.write(dumps(body))
        await self.writer.drain()
        line = await self.reader.readline()
        response = loads(line)
        if response.get("ok"):
            raise RuntimeError("{0} succeeded and should have failed".format(body.get("op")))
        return response.get("error")


async def run_scenario(host, port):
    print("Reddit engine demo")
    print("Engine at {0}:{1}".format(host, port))
    client = Client(host, port)
    await client.open()
    try:
        await _scenario(client)
    finally:
        await client.close()
    print("Demo passed.")


async def _scenario(client):
    passwords = {"alice": "secret", "bob": "secret", "carol": "secret", "dave": "secret"}
    tokens = {}
    print("\nAccounts")
    for name in ("alice", "bob", "carol", "dave"):
        data = await client.call({"op": "register", "username": name, "password": passwords[name]})
        tokens[name] = data["token"]
        await client.call({"op": "connect", "token": tokens[name]})
        print("  registered {0} (id {1})".format(name, data["user"]["id"]))
    taken = await client.fails({"op": "register", "username": "Alice", "password": "secret"})
    check("duplicate registration is rejected", "taken" in taken, taken)
    bad = await client.fails({"op": "login", "username": "alice", "password": "nope"})
    check("wrong password is rejected", "credentials" in bad, bad)

    print("\nSubreddits")
    news = await client.call({
        "op": "create_subreddit",
        "token": tokens["alice"],
        "name": "news",
        "description": "What is happening",
    })
    funny = await client.call({
        "op": "create_subreddit",
        "token": tokens["bob"],
        "name": "funny",
        "description": "Text jokes",
    })
    again = await client.call({
        "op": "create_subreddit",
        "token": tokens["carol"],
        "name": "News",
        "description": "duplicate",
    })
    check("creating r/news is new", news["created"] is True)
    check("creating the same subreddit returns the original id", again["created"] is False and again["id"] == news["id"])

    for name, subs in (
        ("alice", ["news"]),
        ("bob", ["news", "funny"]),
        ("carol", ["news", "funny"]),
        ("dave", ["funny"]),
    ):
        for sub in subs:
            await client.call({"op": "join", "token": tokens[name], "subreddit": sub})
    second = await client.call({"op": "join", "token": tokens["alice"], "subreddit": "news"})
    check("joining twice is idempotent", second["already_member"] is True)

    print("\nPost, hierarchical comments, votes, karma")
    post = await client.call({
        "op": "post",
        "token": tokens["alice"],
        "subreddit": "news",
        "title": "City council votes on the transit plan",
        "body": "The vote is Thursday. What should we be paying attention to?",
    })
    print("  alice posted #{0} in r/news".format(post["id"]))
    up = await client.call({
        "op": "vote",
        "token": tokens["bob"],
        "target": "post",
        "target_id": post["id"],
        "direction": 1,
    })
    check("bob's upvote sets score to 1", up["score"] == 1 and up["link_karma"] == 1, str(up))
    repeat = await client.call({
        "op": "vote",
        "token": tokens["bob"],
        "target": "post",
        "target_id": post["id"],
        "direction": 1,
    })
    check("repeating the same vote does not change karma", repeat["karma_delta"] == 0 and repeat["score"] == 1)
    down = await client.call({
        "op": "vote",
        "token": tokens["bob"],
        "target": "post",
        "target_id": post["id"],
        "direction": -1,
    })
    check("switching to a downvote moves score by two", down["score"] == -1 and down["karma_delta"] == -2, str(down))
    clear = await client.call({
        "op": "vote",
        "token": tokens["bob"],
        "target": "post",
        "target_id": post["id"],
        "direction": 0,
    })
    check("clearing the vote returns karma to zero", clear["score"] == 0 and clear["link_karma"] == 0, str(clear))
    carol = await client.call({
        "op": "vote",
        "token": tokens["carol"],
        "target": "post",
        "target_id": post["id"],
        "direction": 1,
    })
    check("a second voter gives alice one link karma", carol["score"] == 1 and carol["link_karma"] == 1)
    selfish = await client.fails({
        "op": "vote",
        "token": tokens["alice"],
        "target": "post",
        "target_id": post["id"],
        "direction": 1,
    })
    check("self-votes are rejected", "own content" in selfish, selfish)

    bob_comment = await client.call({
        "op": "comment",
        "token": tokens["bob"],
        "post_id": post["id"],
        "body": "I ride that route every day.",
    })
    carol_comment = await client.call({
        "op": "comment",
        "token": tokens["carol"],
        "post_id": post["id"],
        "parent_id": bob_comment["id"],
        "body": "Same here, the evening bus is the crowded one.",
    })
    alice_comment = await client.call({
        "op": "comment",
        "token": tokens["alice"],
        "post_id": post["id"],
        "parent_id": carol_comment["id"],
        "body": "Thanks, I will mention the evening capacity.",
    })
    check(
        "replies nest under their parent",
        bob_comment["depth"] == 0 and carol_comment["depth"] == 1 and alice_comment["depth"] == 2,
    )
    voted = await client.call({
        "op": "vote",
        "token": tokens["alice"],
        "target": "comment",
        "target_id": bob_comment["id"],
        "direction": 1,
    })
    check("comment votes change comment karma, not link karma", voted["comment_karma"] == 1 and voted["link_karma"] == 0)
    alice_profile = await client.call({"op": "get_profile", "token": tokens["alice"], "username": "alice"})
    check("alice still has the post karma", alice_profile["link_karma"] == 1 and alice_profile["comment_karma"] == 0)
    tree = await client.call({"op": "get_comments", "token": tokens["bob"], "post_id": post["id"]})
    print("  comment tree:")
    show_tree(tree["comments"], indent=1)
    root = tree["comments"][0]
    check(
        "the tree preserves three levels",
        root["id"] == bob_comment["id"]
        and root["replies"][0]["id"] == carol_comment["id"]
        and root["replies"][0]["replies"][0]["id"] == alice_comment["id"],
    )

    print("\nFeeds follow membership")
    dave_feed = await client.call({"op": "get_feed", "token": tokens["dave"], "sort": "new", "limit": 20})
    dave_ids = [item["id"] for item in dave_feed["posts"]]
    check("dave, who is only in r/funny, does not see the news post", post["id"] not in dave_ids)
    await client.call({"op": "join", "token": tokens["dave"], "subreddit": "news"})
    dave_feed = await client.call({"op": "get_feed", "token": tokens["dave"], "sort": "new", "limit": 20})
    dave_ids = [item["id"] for item in dave_feed["posts"]]
    check("after joining r/news, dave sees the post", post["id"] in dave_ids)
    await client.call({"op": "leave", "token": tokens["dave"], "subreddit": "news"})
    dave_feed = await client.call({"op": "get_feed", "token": tokens["dave"], "sort": "new", "limit": 20})
    dave_ids = [item["id"] for item in dave_feed["posts"]]
    check("after leaving r/news, the post leaves dave's feed", post["id"] not in dave_ids)
    rejected = await client.fails({
        "op": "post",
        "token": tokens["dave"],
        "subreddit": "news",
        "title": "I left",
        "body": "This should not land.",
    })
    check("posting in a subreddit you left is rejected", "join" in rejected, rejected)

    print("\nLive connections and post distribution")
    await client.call({"op": "disconnect", "token": tokens["bob"]})
    second = await client.call({
        "op": "post",
        "token": tokens["alice"],
        "subreddit": "news",
        "title": "Update from the hearing",
        "body": "They moved the vote to Friday.",
    })
    print("  alice posted #{0} while bob was offline (fanout {1})".format(second["id"], second["fanout"]))
    carol_notes = await client.call({"op": "poll", "token": tokens["carol"], "limit": 50})
    carol_ids = [note.get("post_id") for note in carol_notes["notifications"]]
    check("carol was online in r/news and received the post", second["id"] in carol_ids, str(carol_ids))
    dave_notes = await client.call({"op": "poll", "token": tokens["dave"], "limit": 50})
    dave_note_ids = [note.get("post_id") for note in dave_notes["notifications"]]
    check("dave is not a member, so the post was not pushed to him", second["id"] not in dave_note_ids)
    await client.call({"op": "connect", "token": tokens["bob"]})
    bob_notes = await client.call({"op": "poll", "token": tokens["bob"], "limit": 50})
    bob_note_ids = [note.get("post_id") for note in bob_notes["notifications"]]
    check("bob was offline, so the push skipped him", second["id"] not in bob_note_ids, str(bob_note_ids))
    bob_feed = await client.call({"op": "get_feed", "token": tokens["bob"], "sort": "new", "limit": 20})
    bob_ids = [item["id"] for item in bob_feed["posts"]]
    check("bob still catches up from the feed after reconnecting", second["id"] in bob_ids)

    print("\nReposts")
    bob_before = await client.call({"op": "get_profile", "token": tokens["bob"], "username": "bob"})
    alice_before = await client.call({"op": "get_profile", "token": tokens["alice"], "username": "alice"})
    repost = await client.call({
        "op": "repost",
        "token": tokens["bob"],
        "subreddit": "funny",
        "post_id": post["id"],
    })
    check("the repost points at the original and starts at score 0", repost["is_repost"] and repost["repost_of"] == post["id"] and repost["score"] == 0)
    original = await client.call({"op": "get_post", "token": tokens["bob"], "post_id": post["id"]})
    check("the original records one repost and keeps its score", original["repost_count"] == 1 and original["score"] == 1)
    dave_feed = await client.call({"op": "get_feed", "token": tokens["dave"], "sort": "new", "limit": 20})
    dave_ids = [item["id"] for item in dave_feed["posts"]]
    check("dave sees the repost in r/funny", repost["id"] in dave_ids)
    await client.call({
        "op": "vote",
        "token": tokens["dave"],
        "target": "post",
        "target_id": repost["id"],
        "direction": 1,
    })
    bob_after = await client.call({"op": "get_profile", "token": tokens["bob"], "username": "bob"})
    alice_after = await client.call({"op": "get_profile", "token": tokens["alice"], "username": "alice"})
    check(
        "a vote on the repost changes the reposter's link karma",
        bob_after["link_karma"] == bob_before["link_karma"] + 1,
        "before {0} after {1}".format(bob_before["link_karma"], bob_after["link_karma"]),
    )
    check(
        "that vote does not change the original author's link karma",
        alice_after["link_karma"] == alice_before["link_karma"],
    )

    print("\nDirect messages")
    sent = await client.call({
        "op": "send_dm",
        "token": tokens["alice"],
        "to": "bob",
        "body": "Did you see the transit post?",
    })
    inbox = await client.call({"op": "list_dms", "token": tokens["bob"], "limit": 20})
    check("bob's inbox has alice's message", len(inbox["messages"]) >= 1 and inbox["messages"][0]["id"] == sent["id"])
    check("listing the inbox marks the message read", inbox["messages"][0]["read"] is True)
    reply = await client.call({
        "op": "reply_dm",
        "token": tokens["bob"],
        "message_id": sent["id"],
        "body": "Yes. I also reposted it to r/funny.",
    })
    check("the reply stays on the same thread", reply["reply_to"] == sent["id"] and reply["thread_root"] == sent["id"])
    alice_inbox = await client.call({"op": "list_dms", "token": tokens["alice"], "limit": 20})
    check("alice receives the reply", alice_inbox["messages"][0]["id"] == reply["id"])
    stranger = await client.fails({
        "op": "reply_dm",
        "token": tokens["dave"],
        "message_id": sent["id"],
        "body": "I was not on this thread.",
    })
    check("a non-participant cannot reply", "participant" in stranger, stranger)
    offline = await client.call({"op": "disconnect", "token": tokens["dave"]})
    blocked = await client.fails({"op": "get_feed", "token": tokens["dave"], "limit": 5})
    check("a disconnected user cannot read a feed", "offline" in blocked, blocked)
    check("disconnect reports the user offline", offline["online"] is False)

    print("\nInvariant")
    overview = await client.call({"op": "overview"})
    invariant = overview["invariant"]
    print("  link karma {0} == post scores {1}".format(invariant["link_karma_sum"], invariant["post_score_sum"]))
    print("  comment karma {0} == comment scores {1}".format(
        invariant["comment_karma_sum"], invariant["comment_score_sum"]
    ))
    check("karma matches scores after the whole scenario", invariant["ok"] is True, str(invariant))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Scripted Reddit engine demo")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args(argv)
    try:
        asyncio.run(run_scenario(args.host, args.port))
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
