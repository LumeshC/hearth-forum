"""Engine unit tests."""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from engine import Engine, EngineError


def account(engine, name, password="secret"):
    registered = engine.handle({"op": "register", "username": name, "password": password})
    engine.handle({"op": "connect", "token": registered["token"]})
    return registered


class EngineTests(unittest.TestCase):
    def test_register_login_and_reject_duplicates(self):
        engine = Engine()
        alice = account(engine, "alice")
        self.assertEqual(alice["user"]["username"], "alice")
        with self.assertRaises(EngineError):
            engine.handle({"op": "register", "username": "Alice", "password": "secret"})
        with self.assertRaises(EngineError):
            engine.handle({"op": "login", "username": "alice", "password": "wrong"})
        logged = engine.handle({"op": "login", "username": "alice", "password": "secret"})
        self.assertNotEqual(logged["token"], alice["token"])
        profile = engine.handle({"op": "get_profile", "token": logged["token"]})
        self.assertEqual(profile["username"], "alice")

    def test_membership_feed_and_leave(self):
        engine = Engine()
        alice = account(engine, "alice")
        bob = account(engine, "bob")
        engine.handle({
            "op": "create_subreddit", "token": alice["token"], "name": "news", "description": "n",
        })
        engine.handle({
            "op": "create_subreddit", "token": bob["token"], "name": "funny", "description": "f",
        })
        again = engine.handle({
            "op": "create_subreddit", "token": bob["token"], "name": "NEWS", "description": "dup",
        })
        self.assertFalse(again["created"])
        engine.handle({"op": "join", "token": alice["token"], "subreddit": "news"})
        engine.handle({"op": "join", "token": bob["token"], "subreddit": "funny"})
        post = engine.handle({
            "op": "post", "token": alice["token"], "subreddit": "news",
            "title": "Hello", "body": "World news today",
        })
        funny = engine.handle({
            "op": "post", "token": bob["token"], "subreddit": "funny",
            "title": "Joke", "body": "A short joke",
        })
        alice_feed = engine.handle({"op": "get_feed", "token": alice["token"], "sort": "new"})
        self.assertEqual([item["id"] for item in alice_feed["posts"]], [post["id"]])
        engine.handle({"op": "join", "token": alice["token"], "subreddit": "funny"})
        joined = engine.handle({"op": "join", "token": alice["token"], "subreddit": "funny"})
        self.assertTrue(joined["already_member"])
        both = engine.handle({"op": "get_feed", "token": alice["token"], "sort": "new", "limit": 10})
        self.assertEqual(sorted(item["id"] for item in both["posts"]), sorted([post["id"], funny["id"]]))
        engine.handle({"op": "leave", "token": alice["token"], "subreddit": "funny"})
        with self.assertRaises(EngineError):
            engine.handle({"op": "leave", "token": alice["token"], "subreddit": "funny"})
        left = engine.handle({"op": "get_feed", "token": alice["token"], "sort": "new"})
        self.assertEqual([item["id"] for item in left["posts"]], [post["id"]])
        with self.assertRaises(EngineError):
            engine.handle({
                "op": "post", "token": alice["token"], "subreddit": "funny",
                "title": "Nope", "body": "Not a member",
            })

    def test_comments_are_a_tree(self):
        engine = Engine()
        alice = account(engine, "alice")
        bob = account(engine, "bob")
        engine.handle({"op": "create_subreddit", "token": alice["token"], "name": "news", "description": ""})
        for token in (alice["token"], bob["token"]):
            engine.handle({"op": "join", "token": token, "subreddit": "news"})
        post = engine.handle({
            "op": "post", "token": alice["token"], "subreddit": "news",
            "title": "Thread", "body": "Start here",
        })
        parent_id = None
        ids = []
        for depth in range(9):
            token = alice["token"] if depth % 2 == 0 else bob["token"]
            payload = {
                "op": "comment", "token": token, "post_id": post["id"], "body": "level {0}".format(depth),
            }
            if parent_id is not None:
                payload["parent_id"] = parent_id
            comment = engine.handle(payload)
            self.assertEqual(comment["depth"], depth)
            ids.append(comment["id"])
            parent_id = comment["id"]
        with self.assertRaises(EngineError):
            engine.handle({
                "op": "comment", "token": alice["token"], "post_id": post["id"],
                "parent_id": parent_id, "body": "too deep",
            })
        other = engine.handle({
            "op": "post", "token": bob["token"], "subreddit": "news",
            "title": "Other", "body": "Different post",
        })
        with self.assertRaises(EngineError):
            engine.handle({
                "op": "comment", "token": alice["token"], "post_id": other["id"],
                "parent_id": ids[0], "body": "wrong post",
            })
        tree = engine.handle({
            "op": "get_comments", "token": bob["token"], "post_id": post["id"],
            "max_depth": 8, "limit": 20,
        })
        node = tree["comments"][0]
        seen = []
        while node is not None:
            seen.append(node["id"])
            replies = node["replies"]
            node = replies[0] if replies else None
        self.assertEqual(seen, ids)

    def test_votes_and_karma_math(self):
        engine = Engine()
        alice = account(engine, "alice")
        bob = account(engine, "bob")
        carol = account(engine, "carol")
        engine.handle({"op": "create_subreddit", "token": alice["token"], "name": "news", "description": ""})
        for token in (alice["token"], bob["token"], carol["token"]):
            engine.handle({"op": "join", "token": token, "subreddit": "news"})
        post = engine.handle({
            "op": "post", "token": alice["token"], "subreddit": "news",
            "title": "Karma", "body": "Vote on this",
        })
        up = engine.handle({
            "op": "vote", "token": bob["token"], "target": "post",
            "target_id": post["id"], "direction": 1,
        })
        self.assertEqual((up["score"], up["karma_delta"], up["link_karma"]), (1, 1, 1))
        again = engine.handle({
            "op": "vote", "token": bob["token"], "target": "post",
            "target_id": post["id"], "direction": 1,
        })
        self.assertEqual(again["karma_delta"], 0)
        switched = engine.handle({
            "op": "vote", "token": bob["token"], "target": "post",
            "target_id": post["id"], "direction": -1,
        })
        self.assertEqual((switched["score"], switched["karma_delta"]), (-1, -2))
        cleared = engine.handle({
            "op": "vote", "token": bob["token"], "target": "post",
            "target_id": post["id"], "direction": 0,
        })
        self.assertEqual((cleared["score"], cleared["link_karma"]), (0, 0))
        with self.assertRaises(EngineError):
            engine.handle({
                "op": "vote", "token": alice["token"], "target": "post",
                "target_id": post["id"], "direction": 1,
            })
        comment = engine.handle({
            "op": "comment", "token": bob["token"], "post_id": post["id"], "body": "A reply",
        })
        engine.handle({
            "op": "vote", "token": carol["token"], "target": "post",
            "target_id": post["id"], "direction": 1,
        })
        engine.handle({
            "op": "vote", "token": alice["token"], "target": "comment",
            "target_id": comment["id"], "direction": -1,
        })
        self.assertTrue(engine.karma_invariant()["ok"])
        self.assertEqual(engine.users[alice["user"]["id"]].link_karma, 1)
        self.assertEqual(engine.users[bob["user"]["id"]].comment_karma, -1)
        self.assertEqual(engine.posts[post["id"]].score, sum(engine.posts[post["id"]].votes.values()))

    def test_fanout_only_reaches_online_members(self):
        engine = Engine()
        alice = account(engine, "alice")
        bob = account(engine, "bob")
        carol = account(engine, "carol")
        engine.handle({"op": "create_subreddit", "token": alice["token"], "name": "news", "description": ""})
        for token in (alice["token"], bob["token"], carol["token"]):
            engine.handle({"op": "join", "token": token, "subreddit": "news"})
        engine.handle({"op": "disconnect", "token": bob["token"]})
        post = engine.handle({
            "op": "post", "token": alice["token"], "subreddit": "news",
            "title": "Live", "body": "Only online members get this push",
        })
        self.assertEqual(post["fanout"], 1)
        carol_notes = engine.handle({"op": "poll", "token": carol["token"]})
        self.assertEqual([note["post_id"] for note in carol_notes["notifications"]], [post["id"]])
        self.assertEqual(carol_notes["notifications"][0]["body"], post["body"])
        engine.handle({"op": "connect", "token": bob["token"]})
        bob_notes = engine.handle({"op": "poll", "token": bob["token"]})
        self.assertEqual(bob_notes["notifications"], [])
        bob_feed = engine.handle({"op": "get_feed", "token": bob["token"], "sort": "new"})
        self.assertEqual(bob_feed["posts"][0]["id"], post["id"])
        engine.handle({"op": "disconnect", "token": alice["token"]})
        with self.assertRaises(EngineError):
            engine.handle({"op": "get_feed", "token": alice["token"]})

    def test_repost_is_a_new_post(self):
        engine = Engine()
        alice = account(engine, "alice")
        bob = account(engine, "bob")
        engine.handle({"op": "create_subreddit", "token": alice["token"], "name": "news", "description": ""})
        engine.handle({"op": "create_subreddit", "token": alice["token"], "name": "funny", "description": ""})
        for name in ("news", "funny"):
            engine.handle({"op": "join", "token": alice["token"], "subreddit": name})
            engine.handle({"op": "join", "token": bob["token"], "subreddit": name})
        original = engine.handle({
            "op": "post", "token": alice["token"], "subreddit": "news",
            "title": "Source", "body": "Original text",
        })
        engine.handle({
            "op": "vote", "token": bob["token"], "target": "post",
            "target_id": original["id"], "direction": 1,
        })
        repost = engine.handle({
            "op": "repost", "token": bob["token"], "subreddit": "funny", "post_id": original["id"],
        })
        self.assertTrue(repost["is_repost"])
        self.assertEqual(repost["repost_of"], original["id"])
        self.assertEqual(repost["score"], 0)
        self.assertEqual(repost["title"], "Source")
        self.assertEqual(engine.posts[original["id"]].repost_count, 1)
        self.assertEqual(engine.posts[original["id"]].score, 1)
        engine.handle({
            "op": "vote", "token": alice["token"], "target": "post",
            "target_id": repost["id"], "direction": 1,
        })
        self.assertEqual(engine.users[bob["user"]["id"]].link_karma, 1)
        self.assertEqual(engine.users[alice["user"]["id"]].link_karma, 1)
        self.assertTrue(engine.karma_invariant()["ok"])

    def test_direct_messages_and_replies(self):
        engine = Engine()
        alice = account(engine, "alice")
        bob = account(engine, "bob")
        carol = account(engine, "carol")
        with self.assertRaises(EngineError):
            engine.handle({"op": "send_dm", "token": alice["token"], "to": "alice", "body": "me"})
        sent = engine.handle({
            "op": "send_dm", "token": alice["token"], "to": "bob", "body": "Hello Bob",
        })
        inbox = engine.handle({"op": "list_dms", "token": bob["token"]})
        self.assertEqual(inbox["messages"][0]["body"], "Hello Bob")
        self.assertTrue(inbox["messages"][0]["read"])
        reply = engine.handle({
            "op": "reply_dm", "token": bob["token"], "message_id": sent["id"], "body": "Hi Alice",
        })
        self.assertEqual(reply["reply_to"], sent["id"])
        self.assertEqual(reply["thread_root"], sent["thread_root"])
        alice_box = engine.handle({"op": "list_dms", "token": alice["token"]})
        self.assertEqual(alice_box["messages"][0]["id"], reply["id"])
        with self.assertRaises(EngineError):
            engine.handle({
                "op": "reply_dm", "token": carol["token"], "message_id": sent["id"], "body": "nope",
            })
        notes = engine.handle({"op": "poll", "token": alice["token"]})
        self.assertEqual(notes["notifications"][0]["kind"], "dm")

    def test_offline_user_cannot_post(self):
        engine = Engine()
        alice = account(engine, "alice")
        engine.handle({"op": "disconnect", "token": alice["token"]})
        with self.assertRaises(EngineError):
            engine.handle({
                "op": "create_subreddit", "token": alice["token"], "name": "news", "description": "",
            })

    def test_fuzz_keeps_the_karma_invariant(self):
        rng = random.Random(7)
        engine = Engine()
        users = []
        for index in range(6):
            registered = account(engine, "user{0}".format(index))
            users.append(registered)
        subs = ["alpha", "beta", "gamma"]
        for name in subs:
            engine.handle({
                "op": "create_subreddit", "token": users[0]["token"],
                "name": name, "description": name,
            })
        for user in users:
            for name in subs:
                engine.handle({"op": "join", "token": user["token"], "subreddit": name})
        posts = []
        comments = []
        messages = []
        for _ in range(400):
            actor = rng.randrange(len(users))
            token = users[actor]["token"]
            roll = rng.random()
            try:
                if not posts or roll < 0.18:
                    created = engine.handle({
                        "op": "post", "token": token, "subreddit": rng.choice(subs),
                        "title": "title {0}".format(rng.randrange(100000)),
                        "body": "some text",
                    })
                    posts.append((created["id"], actor))
                elif roll < 0.4:
                    post_id, _author = rng.choice(posts)
                    payload = {
                        "op": "comment", "token": token, "post_id": post_id, "body": "comment",
                    }
                    pool = [item for item in comments if item[1] == post_id and item[2] < 8]
                    if pool and rng.random() < 0.6:
                        payload["parent_id"] = rng.choice(pool)[0]
                    created = engine.handle(payload)
                    comments.append((created["id"], post_id, created["depth"], actor))
                elif roll < 0.62 and posts:
                    post_id, author = rng.choice(posts)
                    if author != actor:
                        engine.handle({
                            "op": "vote", "token": token, "target": "post",
                            "target_id": post_id, "direction": rng.choice([1, 1, 1, -1, 0]),
                        })
                elif roll < 0.78 and comments:
                    comment_id, _post_id, _depth, author = rng.choice(comments)
                    if author != actor:
                        engine.handle({
                            "op": "vote", "token": token, "target": "comment",
                            "target_id": comment_id, "direction": rng.choice([1, 1, -1, 0]),
                        })
                elif roll < 0.9 and posts:
                    post_id, _author = rng.choice(posts)
                    created = engine.handle({
                        "op": "repost", "token": token,
                        "subreddit": rng.choice(subs), "post_id": post_id,
                    })
                    self.assertGreaterEqual(engine.posts[post_id].repost_count, 1)
                    posts.append((created["id"], actor))
                else:
                    other = rng.randrange(len(users))
                    if other == actor:
                        continue
                    if messages and rng.random() < 0.4:
                        engine.handle({
                            "op": "reply_dm", "token": token,
                            "message_id": rng.choice(messages), "body": "reply",
                        })
                    else:
                        sent = engine.handle({
                            "op": "send_dm", "token": token,
                            "to": users[other]["user"]["username"], "body": "ping",
                        })
                        messages.append(sent["id"])
            except EngineError:
                continue
        for post in engine.posts.values():
            self.assertEqual(post.score, sum(post.votes.values()))
        for comment in engine.comments.values():
            self.assertEqual(comment.score, sum(comment.votes.values()))
            if comment.parent_id is None:
                self.assertIn(comment.id, engine.posts[comment.post_id].comment_ids)
            else:
                parent = engine.comments[comment.parent_id]
                self.assertEqual(parent.post_id, comment.post_id)
                self.assertIn(comment.id, parent.child_ids)
        self.assertTrue(engine.karma_invariant()["ok"])
        self.assertGreater(len(engine.posts), 0)
        self.assertGreater(len(engine.comments), 0)
        self.assertGreater(len(engine.messages), 0)


if __name__ == "__main__":
    unittest.main()
