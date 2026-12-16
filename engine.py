"""In-memory Reddit engine (accounts, subs, posts, comments, votes, DMs).

Single-threaded: one request finishes before the next starts.
Post votes -> link karma, comment votes -> comment karma.
sum(link karma) == sum(post scores), same idea for comments.
New posts are pushed only to online members of that subreddit.
"""

import hashlib
import hmac
import re
import secrets
import time
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field

from metrics import Histogram
from protocol import VERSION

NAME_RE = re.compile(r"^[a-z0-9_]{3,30}$")
USER_RE = re.compile(r"^[a-z0-9_]{3,20}$")
MAX_COMMENT_DEPTH = 8
MAX_NOTIFY = 200
FEED_WINDOW = 200
META_OPS = frozenset({"ping", "health", "stats", "stats_reset", "overview"})


class EngineError(Exception):
    """A rejected operation. The server turns this into ``ok: false``."""


def _as_int(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EngineError("{0} must be an integer".format(name))
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise EngineError("{0} must be an integer".format(name))
    if isinstance(value, float) and not value.is_integer():
        raise EngineError("{0} must be an integer".format(name))
    return number


def _text(value, label, max_len, allow_empty):
    if not isinstance(value, str):
        raise EngineError("{0} must be a string".format(label))
    text = value.strip()
    if not text and not allow_empty:
        raise EngineError("{0} is required".format(label))
    if len(text) > max_len:
        raise EngineError("{0} is too long".format(label))
    return text


def _hash_password(salt, password):
    return hashlib.sha256("{0}:{1}".format(salt, password).encode("utf-8")).hexdigest()


@dataclass
class User:
    id: int
    username: str
    salt: str
    password_hash: str
    link_karma: int = 0
    comment_karma: int = 0
    post_count: int = 0
    comment_count: int = 0
    subscriptions: set = field(default_factory=set)
    created_at: float = 0.0
    public_key: str = None


@dataclass
class Subreddit:
    id: int
    name: str
    description: str
    creator_id: int
    created_at: float
    members: set = field(default_factory=set)
    post_ids: list = field(default_factory=list)


@dataclass
class Post:
    id: int
    subreddit_id: int
    author_id: int
    title: str
    body: str
    created_at: float
    score: int = 0
    comment_count: int = 0
    repost_of: int = None
    repost_count: int = 0
    comment_ids: list = field(default_factory=list)
    votes: dict = field(default_factory=dict)
    signature: str = None


@dataclass
class Comment:
    id: int
    post_id: int
    parent_id: int
    author_id: int
    body: str
    created_at: float
    depth: int
    score: int = 0
    child_ids: list = field(default_factory=list)
    votes: dict = field(default_factory=dict)


@dataclass
class DirectMessage:
    id: int
    sender_id: int
    recipient_id: int
    body: str
    reply_to: int
    thread_root: int
    created_at: float
    read: bool = False


class Engine:
    """The whole Reddit data model and the operations on it."""

    def __init__(self):
        self.users = {}
        self.by_name = {}
        self.subreddits = {}
        self.sub_by_name = {}
        self.posts = {}
        self.comments = {}
        self.messages = {}
        self.sessions = {}
        self.online = set()
        self.inbox = defaultdict(list)
        self.notifications = defaultdict(deque)
        self.created_at = time.time()
        self._seq = Counter()
        self.reset_metrics()
        self._ops = {
            "ping": self.op_ping,
            "health": self.op_health,
            "stats": self.op_stats,
            "stats_reset": self.op_stats_reset,
            "overview": self.op_overview,
            "register": self.op_register,
            "login": self.op_login,
            "connect": self.op_connect,
            "disconnect": self.op_disconnect,
            "create_subreddit": self.op_create_subreddit,
            "join": self.op_join,
            "leave": self.op_leave,
            "list_subreddits": self.op_list_subreddits,
            "post": self.op_post,
            "repost": self.op_repost,
            "comment": self.op_comment,
            "vote": self.op_vote,
            "get_feed": self.op_get_feed,
            "get_post": self.op_get_post,
            "get_comments": self.op_get_comments,
            "send_dm": self.op_send_dm,
            "reply_dm": self.op_reply_dm,
            "list_dms": self.op_list_dms,
            "poll": self.op_poll,
            "get_profile": self.op_get_profile,
            "get_public_key": self.op_get_public_key,
            "search": self.op_search,
            "get_subreddit_posts": self.op_get_subreddit_posts,
        }

    # -- metrics ----------------------------------------------------------

    def reset_metrics(self):
        self.op_counts = Counter()
        self.error_counts = Counter()
        self.op_latency = {}
        self.fanout_recipients = 0
        self.fanout_posts = 0
        self.max_fanout = 0
        self.notes_dropped = 0
        self.connects = 0
        self.disconnects = 0
        self.vote_events = 0
        self.metrics_started = time.time()
        return {"reset": True}

    def observe(self, op, seconds):
        self.op_counts[op] += 1
        hist = self.op_latency.get(op)
        if hist is None:
            hist = Histogram(cap=20000, seed=(self._seq["hist"] + 1))
            self._seq["hist"] += 1
            self.op_latency[op] = hist
        hist.add(seconds)

    def record_error(self, op):
        self.error_counts[op or "?"] += 1

    def _nid(self, kind):
        self._seq[kind] += 1
        return self._seq[kind]

    # -- lookups ----------------------------------------------------------

    def handle(self, req):
        if not isinstance(req, dict):
            raise EngineError("request must be an object")
        op = req.get("op")
        fn = self._ops.get(op)
        if fn is None:
            raise EngineError("unknown op '{0}'".format(op))
        return fn(req)

    def _auth(self, req):
        token = req.get("token")
        if not isinstance(token, str):
            raise EngineError("authentication required")
        uid = self.sessions.get(token)
        if uid is None or uid not in self.users:
            raise EngineError("authentication required")
        return self.users[uid]

    def _online_user(self, req):
        user = self._auth(req)
        if user.id not in self.online:
            raise EngineError("user is offline; connect first")
        return user

    def _sub(self, name):
        if not isinstance(name, str):
            raise EngineError("subreddit must be a name")
        key = name.strip().lower()
        sub = self.sub_by_name.get(key)
        if sub is None:
            raise EngineError("no such subreddit '{0}'".format(key))
        return sub

    def _require_member(self, user, sub):
        if sub.id not in user.subscriptions:
            raise EngineError("join the subreddit before doing that")
        return sub

    def _post(self, req, label="post_id"):
        pid = _as_int(req.get(label) if label in req else req.get("post_id"), label)
        post = self.posts.get(pid)
        if post is None:
            raise EngineError("post not found")
        return post

    def _limit(self, req, default, maximum):
        if req.get("limit") is None:
            return default
        value = _as_int(req.get("limit"), "limit")
        if value < 1:
            raise EngineError("limit must be positive")
        return min(value, maximum)

    def _password(self, req):
        password = req.get("password")
        if not isinstance(password, str) or not password or len(password) > 128:
            raise EngineError("invalid password")
        return password

    def _username(self, value):
        if not isinstance(value, str):
            raise EngineError("invalid username")
        name = value.strip().lower()
        if not USER_RE.match(name):
            raise EngineError("invalid username")
        return name

    # -- views ------------------------------------------------------------

    def _author(self, uid):
        user = self.users[uid]
        return {
            "id": user.id,
            "username": user.username,
            "link_karma": user.link_karma,
            "comment_karma": user.comment_karma,
        }

    def _public_user(self, user):
        subs = [self.subreddits[sid].name for sid in sorted(user.subscriptions)]
        return {
            "id": user.id,
            "username": user.username,
            "link_karma": user.link_karma,
            "comment_karma": user.comment_karma,
            "karma": user.link_karma + user.comment_karma,
            "post_count": user.post_count,
            "comment_count": user.comment_count,
            "subscriptions": subs,
            "online": user.id in self.online,
            "has_public_key": bool(user.public_key),
        }

    def _post_view(self, post, viewer_id):
        sub = self.subreddits[post.subreddit_id]
        return {
            "id": post.id,
            "subreddit": sub.name,
            "subreddit_id": sub.id,
            "subreddit_members": len(sub.members),
            "author": self._author(post.author_id),
            "title": post.title,
            "body": post.body,
            "score": post.score,
            "comment_count": post.comment_count,
            "created_at": post.created_at,
            "repost_of": post.repost_of,
            "repost_count": post.repost_count,
            "is_repost": post.repost_of is not None,
            "my_vote": post.votes.get(viewer_id, 0),
            "signature": post.signature,
        }

    def _comment_view(self, comment, viewer_id):
        return {
            "id": comment.id,
            "post_id": comment.post_id,
            "parent_id": comment.parent_id,
            "author": self._author(comment.author_id),
            "body": comment.body,
            "score": comment.score,
            "depth": comment.depth,
            "created_at": comment.created_at,
            "reply_count": len(comment.child_ids),
            "my_vote": comment.votes.get(viewer_id, 0),
        }

    def _msg_view(self, msg):
        return {
            "id": msg.id,
            "from": self.users[msg.sender_id].username,
            "to": self.users[msg.recipient_id].username,
            "body": msg.body,
            "reply_to": msg.reply_to,
            "thread_root": msg.thread_root,
            "created_at": msg.created_at,
            "read": msg.read,
        }

    def _issue_token(self, user):
        token = secrets.token_hex(16)
        self.sessions[token] = user.id
        return token

    # -- admin ------------------------------------------------------------

    def op_ping(self, req):
        return {"pong": True, "version": VERSION}

    def op_health(self, req):
        memberships = 0
        for sub in self.subreddits.values():
            memberships += len(sub.members)
        return {
            "version": VERSION,
            "users": len(self.users),
            "subreddits": len(self.subreddits),
            "posts": len(self.posts),
            "comments": len(self.comments),
            "messages": len(self.messages),
            "online": len(self.online),
            "memberships": memberships,
        }

    def op_stats(self, req):
        return self.metrics()

    def op_stats_reset(self, req):
        return self.reset_metrics()

    def op_overview(self, req):
        return self.overview()

    def metrics(self):
        latency = {}
        for op, hist in self.op_latency.items():
            summary = hist.summary(scale=1000.0)
            summary.pop("samples", None)
            latency[op] = summary
        return {
            "version": VERSION,
            "uptime_sec": time.time() - self.created_at,
            "measured_sec": time.time() - self.metrics_started,
            "ops": dict(self.op_counts),
            "errors": dict(self.error_counts),
            "latency_ms": latency,
            "fanout_recipients": self.fanout_recipients,
            "fanout_posts": self.fanout_posts,
            "max_fanout": self.max_fanout,
            "notifications_dropped": self.notes_dropped,
            "connects": self.connects,
            "disconnects": self.disconnects,
            "vote_events": self.vote_events,
            "users": len(self.users),
            "online": len(self.online),
            "posts": len(self.posts),
            "comments": len(self.comments),
            "messages": len(self.messages),
        }

    def karma_invariant(self):
        link = 0
        comment_karma = 0
        for user in self.users.values():
            link += user.link_karma
            comment_karma += user.comment_karma
        post_score = 0
        for post in self.posts.values():
            post_score += post.score
        comment_score = 0
        for comment in self.comments.values():
            comment_score += comment.score
        return {
            "link_karma_sum": link,
            "post_score_sum": post_score,
            "comment_karma_sum": comment_karma,
            "comment_score_sum": comment_score,
            "ok": link == post_score and comment_karma == comment_score,
        }

    def overview(self):
        reposts_by_sub = Counter()
        repost_total = 0
        for post in self.posts.values():
            if post.repost_of is not None:
                reposts_by_sub[post.subreddit_id] += 1
                repost_total += 1
        subs = []
        for sub in self.subreddits.values():
            subs.append({
                "id": sub.id,
                "name": sub.name,
                "description": sub.description,
                "creator": self.users[sub.creator_id].username,
                "members": len(sub.members),
                "posts": len(sub.post_ids),
                "reposts": reposts_by_sub[sub.id],
            })
        subs.sort(key=lambda item: (-item["members"], item["name"]))
        ranked = sorted(
            self.users.values(),
            key=lambda user: user.link_karma + user.comment_karma,
            reverse=True,
        )[:8]
        memberships = 0
        for sub in self.subreddits.values():
            memberships += len(sub.members)
        return {
            "users": len(self.users),
            "online": len(self.online),
            "memberships": memberships,
            "subreddits": subs,
            "posts": len(self.posts),
            "reposts": repost_total,
            "comments": len(self.comments),
            "messages": len(self.messages),
            "top_users": [self._public_user(user) for user in ranked],
            "invariant": self.karma_invariant(),
        }

    # -- accounts ---------------------------------------------------------

    def op_register(self, req):
        username = self._username(req.get("username"))
        password = self._password(req)
        if username in self.by_name:
            raise EngineError("username taken")
        public_key = req.get("public_key")
        if public_key is not None:
            if not isinstance(public_key, str) or not public_key.strip():
                raise EngineError("invalid public_key")
            public_key = public_key.strip()
            try:
                from crypto_sig import validate_public_key_pem
                validate_public_key_pem(public_key)
            except ImportError:
                if "BEGIN PUBLIC KEY" not in public_key:
                    raise EngineError("invalid public_key")
            except ValueError as exc:
                raise EngineError(str(exc))
        salt = secrets.token_hex(8)
        user = User(
            id=self._nid("user"),
            username=username,
            salt=salt,
            password_hash=_hash_password(salt, password),
            created_at=time.time(),
            public_key=public_key,
        )
        self.users[user.id] = user
        self.by_name[username] = user
        return {"token": self._issue_token(user), "user": self._public_user(user)}

    def op_get_public_key(self, req):
        name = self._username(req.get("username"))
        user = self.by_name.get(name)
        if user is None:
            raise EngineError("user not found")
        return {"username": user.username, "public_key": user.public_key}

    def op_login(self, req):
        try:
            username = self._username(req.get("username"))
        except EngineError:
            raise EngineError("invalid credentials")
        password = req.get("password")
        user = self.by_name.get(username)
        if user is None or not isinstance(password, str):
            raise EngineError("invalid credentials")
        digest = _hash_password(user.salt, password)
        if not hmac.compare_digest(digest, user.password_hash):
            raise EngineError("invalid credentials")
        return {"token": self._issue_token(user), "user": self._public_user(user)}

    def op_connect(self, req):
        user = self._auth(req)
        already = user.id in self.online
        self.online.add(user.id)
        if not already:
            self.connects += 1
        return {"online": True, "user_id": user.id, "already": already}

    def op_disconnect(self, req):
        user = self._auth(req)
        already = user.id not in self.online
        if user.id in self.online:
            self.online.discard(user.id)
            self.disconnects += 1
        return {"online": False, "user_id": user.id, "already": already}

    def op_get_profile(self, req):
        user = self._online_user(req)
        if req.get("username"):
            name = self._username(req.get("username"))
            other = self.by_name.get(name)
            if other is None:
                raise EngineError("user not found")
            user = other
        return self._public_user(user)

    # -- subreddits -------------------------------------------------------

    def op_create_subreddit(self, req):
        user = self._online_user(req)
        raw = req.get("name")
        if not isinstance(raw, str):
            raise EngineError("invalid subreddit name")
        name = raw.strip().lower()
        if not NAME_RE.match(name):
            raise EngineError("invalid subreddit name")
        existing = self.sub_by_name.get(name)
        if existing is not None:
            return {
                "id": existing.id,
                "name": existing.name,
                "created": False,
                "members": len(existing.members),
            }
        description = ""
        if req.get("description") is not None:
            description = _text(req.get("description"), "description", 500, allow_empty=True)
        sub = Subreddit(
            id=self._nid("sub"),
            name=name,
            description=description,
            creator_id=user.id,
            created_at=time.time(),
        )
        self.subreddits[sub.id] = sub
        self.sub_by_name[name] = sub
        return {"id": sub.id, "name": sub.name, "created": True, "members": 0}

    def op_join(self, req):
        user = self._online_user(req)
        sub = self._sub(req.get("subreddit"))
        already = sub.id in user.subscriptions
        if not already:
            user.subscriptions.add(sub.id)
            sub.members.add(user.id)
        return {
            "subreddit": sub.name,
            "members": len(sub.members),
            "already_member": already,
        }

    def op_leave(self, req):
        user = self._online_user(req)
        sub = self._sub(req.get("subreddit"))
        if sub.id not in user.subscriptions:
            raise EngineError("not a member of this subreddit")
        user.subscriptions.discard(sub.id)
        sub.members.discard(user.id)
        return {"subreddit": sub.name, "members": len(sub.members)}

    def op_list_subreddits(self, req):
        user = self._online_user(req)
        rows = []
        for sub in self.subreddits.values():
            rows.append({
                "id": sub.id,
                "name": sub.name,
                "description": sub.description,
                "members": len(sub.members),
                "posts": len(sub.post_ids),
                "joined": sub.id in user.subscriptions,
            })
        rows.sort(key=lambda item: (-item["members"], item["name"]))
        return {"subreddits": rows}

    # -- posts, comments, votes ------------------------------------------

    def _fanout_post(self, sub, post, author_id):
        author_name = self.users[author_id].username
        note = {
            "kind": "post",
            "post_id": post.id,
            "subreddit": sub.name,
            "title": post.title,
            "body": post.body,
            "author": author_name,
            "repost_of": post.repost_of,
            "is_repost": post.repost_of is not None,
        }
        delivered = 0
        for uid in sub.members:
            if uid == author_id or uid not in self.online:
                continue
            self._push_note(uid, note)
            delivered += 1
        self.fanout_posts += 1
        self.fanout_recipients += delivered
        if delivered > self.max_fanout:
            self.max_fanout = delivered
        return delivered

    def _push_note(self, uid, note):
        if uid not in self.online:
            return
        queue = self.notifications[uid]
        queue.append(dict(note))
        if len(queue) > MAX_NOTIFY:
            queue.popleft()
            self.notes_dropped += 1

    def _create_post(self, user, sub, title, body, repost_of, signature=None):
        self._require_member(user, sub)
        if repost_of is not None:
            original = self.posts.get(repost_of)
            if original is None:
                raise EngineError("original post not found")
            if original.subreddit_id not in user.subscriptions:
                raise EngineError("join the subreddit to repost from it")
            original.repost_count += 1
        if signature is not None:
            if not isinstance(signature, str) or not signature.strip() or len(signature) > 2048:
                raise EngineError("invalid signature")
            signature = signature.strip()
        post = Post(
            id=self._nid("post"),
            subreddit_id=sub.id,
            author_id=user.id,
            title=title,
            body=body,
            created_at=time.time(),
            repost_of=repost_of,
            signature=signature,
        )
        self.posts[post.id] = post
        sub.post_ids.append(post.id)
        user.post_count += 1
        delivered = self._fanout_post(sub, post, user.id)
        view = self._post_view(post, user.id)
        view["fanout"] = delivered
        return view

    def op_post(self, req):
        user = self._online_user(req)
        sub = self._sub(req.get("subreddit"))
        title = _text(req.get("title") if isinstance(req.get("title"), str) else "", "title", 300, False)
        body = _text(req.get("body") if isinstance(req.get("body"), str) else "", "body", 5000, False)
        return self._create_post(user, sub, title, body, None, signature=req.get("signature"))

    def op_repost(self, req):
        user = self._online_user(req)
        sub = self._sub(req.get("subreddit"))
        original = self._post(req, "post_id")
        if original.subreddit_id not in user.subscriptions:
            raise EngineError("join the subreddit to repost from it")
        return self._create_post(user, sub, original.title, original.body, original.id, signature=req.get("signature"))

    def op_get_subreddit_posts(self, req):
        user = self._online_user(req)
        sub = self._sub(req.get("subreddit"))
        limit = self._limit(req, 25, 100)
        sort = req.get("sort") or "new"
        if sort not in ("new", "top", "hot"):
            raise EngineError("sort must be new, top, or hot")
        candidates = [self.posts[pid] for pid in sub.post_ids[-FEED_WINDOW:]]
        if sort == "top":
            candidates.sort(key=lambda post: (post.score, post.created_at), reverse=True)
        elif sort == "hot":
            now = time.time()
            candidates.sort(key=lambda post: (self._hot(post, now), post.created_at), reverse=True)
        else:
            candidates.sort(key=lambda post: post.created_at, reverse=True)
        return {
            "subreddit": sub.name,
            "sort": sort,
            "posts": [self._post_view(post, user.id) for post in candidates[:limit]],
        }

    def op_search(self, req):
        user = self._online_user(req)
        q = _text(req.get("q") if isinstance(req.get("q"), str) else "", "q", 200, False).lower()
        limit = self._limit(req, 25, 100)
        matched_subs = []
        for sub in self.subreddits.values():
            if q in sub.name.lower() or q in sub.description.lower():
                matched_subs.append({
                    "id": sub.id,
                    "name": sub.name,
                    "description": sub.description,
                    "members": len(sub.members),
                    "posts": len(sub.post_ids),
                    "joined": sub.id in user.subscriptions,
                })
        matched_subs.sort(key=lambda item: (-item["members"], item["name"]))
        matched_posts = []
        for post in sorted(self.posts.values(), key=lambda p: p.created_at, reverse=True):
            if q in post.title.lower() or q in post.body.lower():
                matched_posts.append(self._post_view(post, user.id))
                if len(matched_posts) >= limit:
                    break
        return {
            "q": q,
            "subreddits": matched_subs[:limit],
            "posts": matched_posts,
        }

    def op_comment(self, req):
        user = self._online_user(req)
        post = self._post(req, "post_id")
        sub = self.subreddits[post.subreddit_id]
        self._require_member(user, sub)
        body = _text(req.get("body") if req.get("body") is not None else "", "body", 2000, False)
        parent = None
        depth = 0
        if req.get("parent_id") is not None:
            parent_id = _as_int(req.get("parent_id"), "parent_id")
            parent = self.comments.get(parent_id)
            if parent is None or parent.post_id != post.id:
                raise EngineError("parent comment not found on this post")
            if parent.depth + 1 > MAX_COMMENT_DEPTH:
                raise EngineError("comment depth exceeded")
            depth = parent.depth + 1
        comment = Comment(
            id=self._nid("comment"),
            post_id=post.id,
            parent_id=None if parent is None else parent.id,
            author_id=user.id,
            body=body,
            created_at=time.time(),
            depth=depth,
        )
        self.comments[comment.id] = comment
        if parent is None:
            post.comment_ids.append(comment.id)
        else:
            parent.child_ids.append(comment.id)
        post.comment_count += 1
        user.comment_count += 1
        targets = {post.author_id}
        if parent is not None:
            targets.add(parent.author_id)
        targets.discard(user.id)
        note = {
            "kind": "reply",
            "post_id": post.id,
            "comment_id": comment.id,
            "subreddit": sub.name,
            "from": user.username,
            "body": comment.body[:180],
        }
        for uid in targets:
            self._push_note(uid, note)
        return self._comment_view(comment, user.id)

    def _apply_vote(self, voter, author_id, votes, score_obj, direction, karma_attr):
        if direction not in (-1, 0, 1):
            raise EngineError("direction must be -1, 0, or 1")
        if voter.id == author_id:
            raise EngineError("cannot vote on your own content")
        previous = votes.get(voter.id, 0)
        if previous == direction:
            author = self.users[author_id]
            return {
                "score": score_obj.score,
                "direction": direction,
                "karma_delta": 0,
                "link_karma": author.link_karma,
                "comment_karma": author.comment_karma,
            }
        delta = direction - previous
        score_obj.score += delta
        author = self.users[author_id]
        setattr(author, karma_attr, getattr(author, karma_attr) + delta)
        if direction == 0:
            votes.pop(voter.id, None)
        else:
            votes[voter.id] = direction
        self.vote_events += 1
        return {
            "score": score_obj.score,
            "direction": direction,
            "karma_delta": delta,
            "link_karma": author.link_karma,
            "comment_karma": author.comment_karma,
        }

    def op_vote(self, req):
        user = self._online_user(req)
        target = req.get("target")
        direction = _as_int(req.get("direction"), "direction")
        if target == "post":
            post = self._post(req, "target_id")
            sub = self.subreddits[post.subreddit_id]
            self._require_member(user, sub)
            result = self._apply_vote(user, post.author_id, post.votes, post, direction, "link_karma")
            result["target"] = "post"
            result["target_id"] = post.id
            return result
        if target == "comment":
            cid = _as_int(req.get("target_id"), "target_id")
            comment = self.comments.get(cid)
            if comment is None:
                raise EngineError("comment not found")
            post = self.posts[comment.post_id]
            sub = self.subreddits[post.subreddit_id]
            self._require_member(user, sub)
            result = self._apply_vote(
                user, comment.author_id, comment.votes, comment, direction, "comment_karma"
            )
            result["target"] = "comment"
            result["target_id"] = comment.id
            return result
        raise EngineError("target must be post or comment")

    def _hot(self, post, now):
        age_hours = max(0.0, (now - post.created_at) / 3600.0)
        return post.score / ((age_hours + 2.0) ** 1.2)

    def op_get_feed(self, req):
        user = self._online_user(req)
        limit = self._limit(req, 25, 100)
        sort = req.get("sort") or "new"
        if sort not in ("new", "top", "hot"):
            raise EngineError("sort must be new, top, or hot")
        candidates = []
        for sid in user.subscriptions:
            sub = self.subreddits[sid]
            for pid in sub.post_ids[-FEED_WINDOW:]:
                candidates.append(self.posts[pid])
        if sort == "top":
            candidates.sort(key=lambda post: (post.score, post.created_at), reverse=True)
        elif sort == "hot":
            now = time.time()
            candidates.sort(key=lambda post: (self._hot(post, now), post.created_at), reverse=True)
        else:
            candidates.sort(key=lambda post: post.created_at, reverse=True)
        return {
            "sort": sort,
            "posts": [self._post_view(post, user.id) for post in candidates[:limit]],
        }

    def op_get_post(self, req):
        user = self._online_user(req)
        post = self._post(req, "post_id")
        sub = self.subreddits[post.subreddit_id]
        self._require_member(user, sub)
        return self._post_view(post, user.id)

    def _comment_node(self, cid, viewer_id, max_depth, budget):
        if budget[0] <= 0:
            return None
        budget[0] -= 1
        comment = self.comments[cid]
        node = self._comment_view(comment, viewer_id)
        node["replies"] = []
        if comment.depth >= max_depth:
            node["hidden_replies"] = len(comment.child_ids)
            return node
        hidden = 0
        for child_id in comment.child_ids:
            child = self._comment_node(child_id, viewer_id, max_depth, budget)
            if child is None:
                hidden += 1
                continue
            node["replies"].append(child)
        if hidden:
            node["hidden_replies"] = hidden
        return node

    def op_get_comments(self, req):
        user = self._online_user(req)
        post = self._post(req, "post_id")
        sub = self.subreddits[post.subreddit_id]
        self._require_member(user, sub)
        if req.get("max_depth") is None:
            max_depth = 6
        else:
            max_depth = _as_int(req.get("max_depth"), "max_depth")
            if max_depth < 0:
                raise EngineError("max_depth must be >= 0")
            max_depth = min(max_depth, MAX_COMMENT_DEPTH)
        limit = self._limit(req, 40, 200)
        budget = [limit]
        roots = []
        hidden = 0
        for cid in post.comment_ids:
            node = self._comment_node(cid, user.id, max_depth, budget)
            if node is None:
                hidden += 1
                continue
            roots.append(node)
        return {
            "post_id": post.id,
            "comments": roots,
            "hidden_roots": hidden,
        }

    # -- direct messages --------------------------------------------------

    def _deliver(self, sender, recipient, body, reply_to, thread_root):
        mid = self._nid("message")
        if thread_root is None:
            thread_root = mid
        msg = DirectMessage(
            id=mid,
            sender_id=sender.id,
            recipient_id=recipient.id,
            body=body,
            reply_to=reply_to,
            thread_root=thread_root,
            created_at=time.time(),
        )
        self.messages[mid] = msg
        box = self.inbox[recipient.id]
        box.append(mid)
        if len(box) > 1000:
            del box[:-1000]
        self._push_note(recipient.id, {
            "kind": "dm",
            "message_id": mid,
            "from": sender.username,
            "body": body[:180],
        })
        return self._msg_view(msg)

    def op_send_dm(self, req):
        user = self._online_user(req)
        if not isinstance(req.get("to"), str):
            raise EngineError("recipient not found")
        recipient = self.by_name.get(req.get("to").strip().lower())
        if recipient is None:
            raise EngineError("recipient not found")
        if recipient.id == user.id:
            raise EngineError("cannot message yourself")
        body = _text(req.get("body") if req.get("body") is not None else "", "body", 2000, False)
        return self._deliver(user, recipient, body, None, None)

    def op_reply_dm(self, req):
        user = self._online_user(req)
        mid = _as_int(req.get("message_id"), "message_id")
        parent = self.messages.get(mid)
        if parent is None:
            raise EngineError("message not found")
        if user.id not in (parent.sender_id, parent.recipient_id):
            raise EngineError("not a participant in this thread")
        other_id = parent.sender_id if user.id == parent.recipient_id else parent.recipient_id
        body = _text(req.get("body") if req.get("body") is not None else "", "body", 2000, False)
        return self._deliver(user, self.users[other_id], body, parent.id, parent.thread_root)

    def op_list_dms(self, req):
        user = self._online_user(req)
        limit = self._limit(req, 50, 100)
        ids = self.inbox.get(user.id, [])[-limit:]
        views = []
        for mid in reversed(ids):
            msg = self.messages.get(mid)
            if msg is None:
                continue
            msg.read = True
            views.append(self._msg_view(msg))
        return {"messages": views}

    def op_poll(self, req):
        user = self._online_user(req)
        limit = self._limit(req, 50, 100)
        queue = self.notifications.get(user.id)
        if not queue:
            return {"notifications": []}
        count = min(limit, len(queue))
        items = []
        for _ in range(count):
            items.append(queue.popleft())
        return {"notifications": items}

