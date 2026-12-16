"""Tests for the Bonus public-key digital signature scheme on posts."""

import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

try:
    import cryptography  # noqa: F401
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False

from rest_client import RedditRestClient, RestClientError
from rest_server import make_rest_server


@unittest.skipUnless(HAS_CRYPTO, "cryptography library not installed")
class CryptoBonusTests(unittest.TestCase):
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

    def test_register_pubkey_sign_and_verify_on_download(self):
        alice = RedditRestClient(self.base_url)
        bob = RedditRestClient(self.base_url)

        alice.register("alice", "secret", sign_posts=True)
        alice.connect()
        bob.register("bob", "secret", sign_posts=True)
        bob.connect()

        # Any user can fetch another user's public key
        fetched = bob.get_public_key("alice", use_cache=False)
        self.assertEqual(fetched.strip(), alice.public_key_pem.strip())

        alice.create_subreddit("sec", "Security")
        alice.join("sec")
        bob.join("sec")

        # Post is automatically signed with alice's private key
        post = alice.post("sec", "Signed title", "Signed body text")
        self.assertTrue(post["signature"])

        # Downloading verifies signature automatically
        single = bob.get_post(post["id"], verify=True)
        self.assertTrue(single["signature_valid"])

        feed = bob.get_feed(verify=True)
        self.assertTrue(feed["posts"][0]["signature_valid"])

        # Forged signature fails verification
        forged = alice.post("sec", "Forged", "Bad sig", signature="Zm9yZ2Vk")
        checked = bob.get_post(forged["id"], verify=True)
        self.assertFalse(checked["signature_valid"])

    def test_invalid_public_key_rejected(self):
        client = RedditRestClient(self.base_url)
        client.public_key_pem = "not a real pem key"
        with self.assertRaises(RestClientError) as ctx:
            client.register("mallory", "secret", sign_posts=True)
        self.assertEqual(ctx.exception.status, 400)


if __name__ == "__main__":
    unittest.main()
