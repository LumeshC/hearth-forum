"""Build REPORT_4_2.md, report_4_2.html, and REPORT_4_2.pdf for Project 4.2."""

import os
import sys

from report_gen import Doc, render_html, render_markdown, write_pdf

ROOT = os.path.dirname(os.path.abspath(__file__))

AUTHOR_NAME = "Umesh Chandra Lavu"
AUTHOR_UFID = "9470-3920"

# Replace these with your uploaded YouTube links before submitting.
YOUTUBE_DEMO_URL = "https://youtu.be/QOYl9DuWlLU"
YOUTUBE_BONUS_URL = "https://youtu.be/WjzeThmBcpc"


def build_report():
    doc = Doc()
    doc.h1("DOSP Project 4.2 - Reddit REST API, Client, and Digital Signatures (Part II)")
    doc.p("Author: {0} (UFID: {1})".format(AUTHOR_NAME, AUTHOR_UFID))
    doc.p("Demo video (Core REST API): {0}".format(YOUTUBE_DEMO_URL))
    doc.p("Demo video (Bonus Digital Signatures): {0}".format(YOUTUBE_BONUS_URL))

    doc.h2("Overview")
    doc.p(
        "Part II adds a Reddit-style HTTP REST API (rest_server.py) and a REST client "
        "(rest_client.py) on top of the Part I Reddit engine (engine.py). "
        "The Bonus implements public-key digital signatures for posts using ECDSA P-256 "
        "(SECP256R1) with SHA-256 via the standard Python cryptography library."
    )

    doc.h2("Architecture")
    doc.p(
        "Multiple independent REST clients communicate with rest_server.py over HTTP/1.1 JSON. "
        "rest_server.py uses ThreadingHTTPServer and forwards operations to the Reddit engine "
        "(either in-process with a lock or over TCP to server.py via --engine-port). "
        "Authentication uses Bearer tokens returned by /api/v1/register or /api/v1/login."
    )
    doc.pre(
        "\n".join([
            "REST client 1        REST client 2        REST client N",
            "  (alice)              (bob)                (carol)",
            "     |  HTTP/1.1 JSON   |                    |",
            "     +------------------+--------------------+",
            "                        |",
            "                 rest_server.py",
            "             (ThreadingHTTPServer)",
            "                        |",
            "              engine.py / server.py",
        ])
    )

    doc.h2("REST API Endpoints")
    doc.table(
        ["Method", "Endpoint", "Description"],
        [
            ["GET", "/api/v1/health", "Engine health and entity counts"],
            ["POST", "/api/v1/register", "Register account (username, password, optional public_key)"],
            ["POST", "/api/v1/login", "Login and receive Bearer token"],
            ["POST", "/api/v1/connect", "Mark user online"],
            ["POST", "/api/v1/disconnect", "Mark user offline"],
            ["GET", "/api/v1/me", "Authenticated user's profile and karma"],
            ["GET", "/api/v1/users/{username}", "Look up another user's profile and karma"],
            ["GET", "/api/v1/users/{username}/public_key", "Bonus: retrieve user's PEM public key"],
            ["GET", "/api/v1/subreddits", "List all subreddits"],
            ["POST", "/api/v1/subreddits", "Create a subreddit"],
            ["POST", "/api/v1/r/{name}/subscribe", "Join a subreddit"],
            ["DELETE", "/api/v1/r/{name}/subscribe", "Leave a subreddit"],
            ["GET", "/api/v1/r/{name}/posts", "List posts in a subreddit (sort=new|top|hot)"],
            ["POST", "/api/v1/r/{name}/posts", "Create a text post (optional signature)"],
            ["POST", "/api/v1/r/{name}/repost", "Repost an existing post (optional signature)"],
            ["GET", "/api/v1/feed", "Get user's subscribed feed (sort=new|top|hot)"],
            ["GET", "/api/v1/posts/{id}", "Get a single post"],
            ["POST", "/api/v1/posts/{id}/comments", "Comment on a post or reply (optional parent_id)"],
            ["GET", "/api/v1/posts/{id}/comments", "Get hierarchical comment tree"],
            ["POST", "/api/v1/vote", "Upvote (+1), downvote (-1), or clear (0) on post/comment"],
            ["GET", "/api/v1/messages", "List direct messages in inbox"],
            ["POST", "/api/v1/messages", "Send a direct message"],
            ["POST", "/api/v1/messages/{id}/reply", "Reply to a direct message"],
            ["GET", "/api/v1/search?q=...", "Search posts and subreddits"],
            ["GET", "/api/v1/notifications", "Poll live notifications"],
        ],
    )

    doc.h2("Bonus: Public-Key Digital Signatures on Posts")
    doc.ul([
        "Key generation: Each client generates an ECDSA P-256 (SECP256R1) keypair using the cryptography library (RSA-2048+ keys are also accepted).",
        "Registration: The client sends its PEM-encoded public key in POST /api/v1/register. The server validates and stores it.",
        "Public key lookup: Any user can retrieve another user's public key via GET /api/v1/users/{username}/public_key.",
        "Signing on post: Before calling POST /api/v1/r/{sub}/posts, the client serializes (subreddit, title, body, repost_of) into a canonical JSON byte string and computes an ECDSA-SHA256 signature, base64-encoded in the signature field.",
        "Verification on download: Whenever a client downloads posts via get_post, get_feed, get_subreddit_posts, or search, it fetches the author's public key from the server (cached locally) and verifies the signature, setting signature_valid to True or False.",
    ])

    doc.h2("How to Run")
    doc.p("1. Install the cryptography library (needed for the Bonus):")
    doc.pre("python3 -m venv .venv\n.venv/bin/pip install -r requirements.txt")
    doc.p("2. Run all unit and integration tests (Part I + REST API + Bonus):")
    doc.pre(".venv/bin/python -m unittest discover -s tests -v")
    doc.p("3. Start the REST API server in Terminal 1 (shows live HTTP logs):")
    doc.pre(".venv/bin/python rest_server.py --host 127.0.0.1 --port 8080")
    doc.p("4. Run the multi-client REST demo in Terminal 2:")
    doc.pre(".venv/bin/python rest_demo.py --url http://127.0.0.1:8080")
    doc.p("5. Run the Bonus digital signature demo in Terminal 2:")
    doc.pre(".venv/bin/python rest_demo.py --url http://127.0.0.1:8080 --bonus")

    doc.h2("Files")
    doc.table(
        ["File", "Role"],
        [
            ["rest_server.py", "Reddit-style HTTP/1.1 REST API server with live request logging"],
            ["rest_client.py", "REST client supporting all endpoints + automatic post signing/verification"],
            ["rest_demo.py", "Multi-client demo script (core + --bonus mode)"],
            ["crypto_sig.py", "Bonus: ECDSA P-256 / RSA-2048 keygen, signing, and verification"],
            ["engine.py", "Core Reddit engine (extended with public keys, signatures, search)"],
            ["tests/test_rest_api.py", "End-to-end REST API tests"],
            ["tests/test_crypto_bonus.py", "End-to-end Bonus digital signature tests"],
        ],
    )
    return doc


def main():
    doc = build_report()
    title = "DOSP Project 4.2 - Reddit REST API and Digital Signatures"
    md_path = os.path.join(ROOT, "REPORT_4_2.md")
    html_path = os.path.join(ROOT, "report_4_2.html")
    pdf_path = os.path.join(ROOT, "REPORT_4_2.pdf")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(render_markdown(doc))
    with open(html_path, "w", encoding="utf-8") as handle:
        handle.write(render_html(doc, title))
    print("wrote {0}".format(md_path))
    print("wrote {0}".format(html_path))
    if write_pdf(html_path, pdf_path):
        print("wrote {0}".format(pdf_path))
    else:
        print("Could not print REPORT_4_2.pdf automatically. Open report_4_2.html and print to PDF.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
