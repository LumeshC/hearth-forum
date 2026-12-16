"""Multi-client REST API demo (Project 4.2 + Bonus).

Runs either against a live REST server (--url http://127.0.0.1:8080) or
starts a local REST server automatically.

Examples:
    python3 rest_demo.py                 # core REST API demo (multiple clients)
    .venv/bin/python rest_demo.py --bonus  # bonus digital signature demo
"""

import argparse
import sys
import threading

from rest_client import RedditRestClient, RestClientError
from rest_server import make_rest_server


def _section(title):
    print("\n=== {0} ===".format(title), flush=True)


def run_core_demo(base_url):
    alice = RedditRestClient(base_url, verbose=True)
    bob = RedditRestClient(base_url, verbose=True)
    carol = RedditRestClient(base_url, verbose=True)

    _section("1. Register & connect multiple clients")
    alice.register("alice", "pass123")
    alice.connect()
    bob.register("bob", "pass123")
    bob.connect()
    carol.register("carol", "pass123")
    carol.connect()

    _section("2. Create, list, join, and leave subreddits")
    alice.create_subreddit("gators", "University of Florida discussions")
    bob.create_subreddit("python", "Python programming")
    for client in (alice, bob, carol):
        client.join("gators")
    alice.join("python")
    bob.join("python")
    subs = alice.list_subreddits()["subreddits"]
    print("  subreddits:", [(s["name"], s["members"]) for s in subs])

    _section("3. Post, repost, and hierarchical comments")
    p1 = alice.post("gators", "DOSP Project 4.2", "REST API is live and talking to the engine.")
    p2 = bob.post("python", "Standard library HTTP", "ThreadingHTTPServer works cleanly for demos.")
    rp = bob.repost("python", p1["id"])
    print("  posted #{0}, #{1}, repost #{2} (of #{3})".format(p1["id"], p2["id"], rp["id"], rp["repost_of"]))

    c1 = bob.comment(p1["id"], "Looks great! Testing nested replies.")
    c2 = carol.comment(p1["id"], "Replying to Bob's comment.", parent_id=c1["id"])
    c3 = alice.comment(p1["id"], "Replying to Carol at depth 2.", parent_id=c2["id"])
    tree = alice.get_comments(p1["id"])
    print("  comment tree root=#{0} -> child=#{1} -> grandchild=#{2}".format(
        tree["comments"][0]["id"],
        tree["comments"][0]["replies"][0]["id"],
        tree["comments"][0]["replies"][0]["replies"][0]["id"],
    ))

    _section("4. Upvote, downvote, and karma")
    v1 = bob.vote("post", p1["id"], 1)
    v2 = carol.vote("post", p1["id"], 1)
    v3 = alice.vote("comment", c1["id"], 1)
    print("  post #{0} score={1} (alice link_karma={2})".format(p1["id"], v2["score"], v2["link_karma"]))
    print("  comment #{0} score={1} (bob comment_karma={2})".format(c1["id"], v3["score"], v3["comment_karma"]))

    _section("5. Feeds & search")
    feed = carol.get_feed(sort="top", limit=10, verify=False)
    print("  carol's feed posts:", [(p["id"], p["title"], p["score"]) for p in feed["posts"]])
    results = alice.search("REST", verify=False)
    print("  search 'REST' matched posts:", [p["id"] for p in results["posts"]])

    _section("6. Direct messages & replies")
    dm = alice.send_dm("bob", "Hey Bob, did you see the REST logs?")
    inbox = bob.list_dms()["messages"]
    print("  bob inbox:", [(m["id"], m["from"], m["body"]) for m in inbox])
    reply = bob.reply_dm(dm["id"], "Yes! Every request shows up cleanly.")
    alice_inbox = alice.list_dms()["messages"]
    print("  alice inbox:", [(m["id"], m["from"], m["body"]) for m in alice_inbox])

    _section("7. Leave subreddit & disconnect")
    carol.leave("gators")
    carol.disconnect()
    try:
        carol.get_feed(verify=False)
    except RestClientError as exc:
        print("  disconnected client properly blocked:", exc)

    print("\nCore REST API demo completed successfully.", flush=True)


def run_bonus_demo(base_url):
    alice = RedditRestClient(base_url, verbose=True)
    bob = RedditRestClient(base_url, verbose=True)

    _section("BONUS 1. Register with ECDSA P-256 public keys")
    alice.register("alice_sig", "pass123", sign_posts=True)
    alice.connect()
    bob.register("bob_sig", "pass123", sign_posts=True)
    bob.connect()
    print("  alice_sig registered with ECDSA P-256 public key")

    _section("BONUS 2. Fetch another user's public key from the server")
    alice_pub = bob.get_public_key("alice_sig", use_cache=False)
    print("  bob fetched alice_sig's public key ({0} bytes PEM)".format(len(alice_pub)))

    _section("BONUS 3. Create signed post and verify on download")
    alice.create_subreddit("crypto", "Signed posts")
    alice.join("crypto")
    bob.join("crypto")
    signed_post = alice.post("crypto", "Signed announcement", "This post is signed with ECDSA P-256.")
    print("  alice_sig published post #{0} with signature ({1} chars)".format(
        signed_post["id"], len(signed_post["signature"])
    ))

    downloaded = bob.get_post(signed_post["id"], verify=True)
    print("  bob downloaded post #{0} -> signature_valid={1}".format(
        downloaded["id"], downloaded["signature_valid"]
    ))
    assert downloaded["signature_valid"] is True

    feed = bob.get_feed(verify=True)
    for item in feed["posts"]:
        print("  feed post #{0} by {1} -> signature_valid={2}".format(
            item["id"], item["author"]["username"], item["signature_valid"]
        ))
        assert item["signature_valid"] is True

    _section("BONUS 4. Tamper detection (forged signature fails verification)")
    forged = alice.post(
        "crypto",
        "Tampered post",
        "Body does not match signature",
        signature="AAAA_NOT_A_REAL_SIGNATURE_AAAA",
    )
    checked = bob.get_post(forged["id"], verify=True)
    print("  bob downloaded forged post #{0} -> signature_valid={1}".format(
        checked["id"], checked["signature_valid"]
    ))
    assert checked["signature_valid"] is False

    print("\nBonus digital signature demo completed successfully.", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Multi-client REST API demo")
    parser.add_argument("--url", default="", help="Base URL of an already running rest_server.py")
    parser.add_argument("--bonus", action="store_true", help="Run the Bonus digital signature demo")
    args = parser.parse_args(argv)

    server = None
    thread = None
    base_url = args.url
    if not base_url:
        server = make_rest_server(host="127.0.0.1", port=0, verbose=True)
        port = server.server_address[1]
        base_url = "http://127.0.0.1:{0}".format(port)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        print("Started local REST server at {0}".format(base_url), flush=True)

    try:
        if args.bonus:
            run_bonus_demo(base_url)
        else:
            run_core_demo(base_url)
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
