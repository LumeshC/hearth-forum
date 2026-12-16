"""Integration tests for the REST API server and client (Project 4.2)."""

import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from rest_client import RedditRestClient, RestClientError
from rest_server import make_rest_server


class RestApiTests(unittest.TestCase):
    def setUp(self):
        self.server = make_rest_server(host="127.0.0.1", port=0, verbose=False)
        self.port = self.server.server_address[1]
        self.base_url = "http://127.0.0.1:{0}".format(self.port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def test_full_rest_workflow(self):
        alice = RedditRestClient(self.base_url)
        bob = RedditRestClient(self.base_url)

        health = alice.health()
        self.assertEqual(health["users"], 0)

        import urllib.request
        with urllib.request.urlopen(self.base_url + "/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
        self.assertIn("Hearth", html)
        with urllib.request.urlopen(self.base_url + "/static/app.js", timeout=5) as resp:
            self.assertIn("refreshFeed", resp.read().decode("utf-8"))

        alice.register("alice", "secret")
        alice.connect()
        bob.register("bob", "secret")
        bob.connect()

        sub = alice.create_subreddit("news", "Daily updates")
        self.assertTrue(sub["created"])
        alice.join("news")
        bob.join("news")

        post = alice.post("news", "Hello REST", "First post over HTTP")
        self.assertEqual(post["subreddit"], "news")

        vote = bob.vote("post", post["id"], 1)
        self.assertEqual(vote["score"], 1)
        self.assertEqual(vote["link_karma"], 1)

        c1 = bob.comment(post["id"], "Top-level comment")
        c2 = alice.comment(post["id"], "Nested reply", parent_id=c1["id"])
        self.assertEqual(c2["depth"], 1)

        tree = bob.get_comments(post["id"])
        self.assertEqual(tree["comments"][0]["replies"][0]["id"], c2["id"])

        feed = bob.get_feed(sort="new", verify=False)
        self.assertEqual(feed["posts"][0]["id"], post["id"])

        search = bob.search("Hello", verify=False)
        self.assertEqual(search["posts"][0]["id"], post["id"])

        dm = alice.send_dm("bob", "Hi via REST")
        inbox = bob.list_dms()["messages"]
        self.assertEqual(inbox[0]["id"], dm["id"])
        reply = bob.reply_dm(dm["id"], "Got it!")
        self.assertEqual(reply["reply_to"], dm["id"])

        bob.leave("news")
        bob.disconnect()
        with self.assertRaises(RestClientError) as ctx:
            bob.get_feed(verify=False)
        self.assertEqual(ctx.exception.status, 403)


if __name__ == "__main__":
    unittest.main()
