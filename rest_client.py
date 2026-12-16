"""REST API client for the Reddit engine (Project 4.2 + Bonus).

Uses Python's standard urllib.request. Supports every REST endpoint plus
ECDSA P-256 post signing and automatic signature verification on download.
"""

import json
import urllib.error
import urllib.parse
import urllib.request


class RestClientError(Exception):
    def __init__(self, status, message):
        super().__init__("HTTP {0}: {1}".format(status, message))
        self.status = status
        self.message = message


class RedditRestClient:
    def __init__(self, base_url, verbose=False):
        self.base_url = base_url.rstrip("/")
        self.token = None
        self.username = None
        self.private_key_pem = None
        self.public_key_pem = None
        self._pubkey_cache = {}
        self.verbose = verbose

    def _request(self, method, path, body=None, params=None):
        url = self.base_url + path
        if params:
            query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
            if query:
                url = url + "?" + query
        data = None
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw)
                if self.verbose:
                    print("[CLIENT {0}] {1} {2} -> {3}".format(
                        self.username or "anon", method, path, resp.status
                    ), flush=True)
                return parsed.get("data")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                err = json.loads(raw).get("error") or raw
            except Exception:
                err = raw
            if self.verbose:
                print("[CLIENT {0}] {1} {2} -> {3} ({4})".format(
                    self.username or "anon", method, path, exc.code, err
                ), flush=True)
            raise RestClientError(exc.code, err)

    # -- Bonus: digital signatures ----------------------------------------

    def generate_keys(self):
        from crypto_sig import generate_keypair
        self.private_key_pem, self.public_key_pem = generate_keypair()
        return self.public_key_pem

    def get_public_key(self, username, use_cache=True):
        key = username.strip().lower()
        if use_cache and key in self._pubkey_cache:
            return self._pubkey_cache[key]
        data = self._request("GET", "/api/v1/users/{0}/public_key".format(urllib.parse.quote(key)))
        pubkey = data.get("public_key")
        if pubkey:
            self._pubkey_cache[key] = pubkey
        return pubkey

    def verify_post(self, post):
        """Verify a downloaded post's digital signature using the author's public key."""
        sig = post.get("signature")
        if not sig:
            post["signature_valid"] = None
            return None
        from crypto_sig import verify_post as _verify
        author = post["author"]["username"]
        pubkey = self.get_public_key(author)
        valid = _verify(
            pubkey,
            sig,
            post["subreddit"],
            post["title"],
            post["body"],
            repost_of=post.get("repost_of"),
        )
        post["signature_valid"] = valid
        return valid

    def _verify_posts(self, posts, verify):
        if not verify:
            return posts
        for post in posts:
            self.verify_post(post)
        return posts

    # -- Endpoints --------------------------------------------------------

    def health(self):
        return self._request("GET", "/api/v1/health")

    def register(self, username, password, sign_posts=False):
        payload = {"username": username, "password": password}
        if sign_posts:
            if not self.public_key_pem:
                self.generate_keys()
            payload["public_key"] = self.public_key_pem
        data = self._request("POST", "/api/v1/register", body=payload)
        self.token = data["token"]
        self.username = data["user"]["username"]
        return data

    def login(self, username, password):
        data = self._request("POST", "/api/v1/login", body={"username": username, "password": password})
        self.token = data["token"]
        self.username = data["user"]["username"]
        return data

    def connect(self):
        return self._request("POST", "/api/v1/connect")

    def disconnect(self):
        return self._request("POST", "/api/v1/disconnect")

    def me(self):
        return self._request("GET", "/api/v1/me")

    def profile(self, username):
        return self._request("GET", "/api/v1/users/{0}".format(urllib.parse.quote(username)))

    def list_subreddits(self):
        return self._request("GET", "/api/v1/subreddits")

    def create_subreddit(self, name, description=""):
        return self._request("POST", "/api/v1/subreddits", body={"name": name, "description": description})

    def join(self, subreddit):
        return self._request("POST", "/api/v1/r/{0}/subscribe".format(urllib.parse.quote(subreddit)))

    def leave(self, subreddit):
        return self._request("DELETE", "/api/v1/r/{0}/subscribe".format(urllib.parse.quote(subreddit)))

    def post(self, subreddit, title, body, signature=None):
        payload = {"title": title, "body": body}
        if signature is not None:
            payload["signature"] = signature
        elif self.private_key_pem:
            from crypto_sig import sign_post
            payload["signature"] = sign_post(self.private_key_pem, subreddit, title, body, repost_of=None)
        return self._request("POST", "/api/v1/r/{0}/posts".format(urllib.parse.quote(subreddit)), body=payload)

    def repost(self, subreddit, post_id, original_post=None, signature=None):
        payload = {"post_id": post_id}
        if signature is not None:
            payload["signature"] = signature
        elif self.private_key_pem and original_post is not None:
            from crypto_sig import sign_post
            payload["signature"] = sign_post(
                self.private_key_pem,
                subreddit,
                original_post["title"],
                original_post["body"],
                repost_of=post_id,
            )
        return self._request("POST", "/api/v1/r/{0}/repost".format(urllib.parse.quote(subreddit)), body=payload)

    def get_subreddit_posts(self, subreddit, sort="new", limit=25, verify=True):
        data = self._request(
            "GET",
            "/api/v1/r/{0}/posts".format(urllib.parse.quote(subreddit)),
            params={"sort": sort, "limit": limit},
        )
        self._verify_posts(data["posts"], verify)
        return data

    def get_feed(self, sort="new", limit=25, verify=True):
        data = self._request("GET", "/api/v1/feed", params={"sort": sort, "limit": limit})
        self._verify_posts(data["posts"], verify)
        return data

    def get_post(self, post_id, verify=True):
        post = self._request("GET", "/api/v1/posts/{0}".format(post_id))
        if verify:
            self.verify_post(post)
        return post

    def comment(self, post_id, body, parent_id=None):
        payload = {"body": body}
        if parent_id is not None:
            payload["parent_id"] = parent_id
        return self._request("POST", "/api/v1/posts/{0}/comments".format(post_id), body=payload)

    def get_comments(self, post_id, limit=40, max_depth=6):
        return self._request(
            "GET",
            "/api/v1/posts/{0}/comments".format(post_id),
            params={"limit": limit, "max_depth": max_depth},
        )

    def vote(self, target, target_id, direction):
        return self._request(
            "POST",
            "/api/v1/vote",
            body={"target": target, "target_id": target_id, "direction": direction},
        )

    def send_dm(self, to, body):
        return self._request("POST", "/api/v1/messages", body={"to": to, "body": body})

    def list_dms(self, limit=50):
        return self._request("GET", "/api/v1/messages", params={"limit": limit})

    def reply_dm(self, message_id, body):
        return self._request("POST", "/api/v1/messages/{0}/reply".format(message_id), body={"body": body})

    def search(self, q, limit=25, verify=True):
        data = self._request("GET", "/api/v1/search", params={"q": q, "limit": limit})
        self._verify_posts(data["posts"], verify)
        return data

    def poll(self, limit=50):
        return self._request("GET", "/api/v1/notifications", params={"limit": limit})
