"""Zipf subreddit membership plan for the simulator."""

import random
import re

# Subreddit name catalog (engine stores lowercase).
SUBREDDIT_NAMES = [
    "announcements", "news", "worldnews", "funny", "askreddit", "gaming", "pics",
    "todayilearned", "aww", "movies", "science", "technology", "music", "books",
    "sports", "space", "history", "food", "art", "photography", "programming",
    "python", "gadgets", "dataisbeautiful", "explainlikeimfive", "lifeprotips",
    "personalfinance", "fitness", "travel", "cooking", "philosophy", "economics",
    "environment", "futurology", "documentaries", "television", "anime", "soccer",
    "nba", "nfl", "cars", "architecture", "design", "writing", "language",
    "math", "physics", "biology", "chemistry", "engineering", "linux", "hardware",
    "software", "startups", "entrepreneur", "productivity", "college", "university",
    "careerguidance", "relationships", "parenting", "pets", "gardening", "diy",
    "homeimprovement", "frugal", "minimalism", "psychology", "neuroscience",
    "machinelearning", "cryptocurrency", "blockchain", "privacy", "cybersecurity",
    "opensource", "webdev", "javascript", "rust", "golang", "cpp", "java", "android",
    "apple", "buildapc", "ios",
]

_NAME_RE = re.compile(r"^[a-z0-9_]{3,30}$")


def subreddit_name(index):
    """Stable subreddit name for a zero-based rank index."""
    if index < len(SUBREDDIT_NAMES):
        return SUBREDDIT_NAMES[index]
    base = SUBREDDIT_NAMES[index % len(SUBREDDIT_NAMES)]
    return "{0}{1}".format(base, index // len(SUBREDDIT_NAMES))


def username(index, width):
    return "user{0}".format(str(index).zfill(width))


def username_width(n_users):
    if n_users <= 0:
        return 5
    return max(5, len(str(n_users - 1)))


def zipf_weights(n, s):
    """Normalized Zipf weights for ranks 1..n. ``s`` is the exponent."""
    if n <= 0:
        return []
    if s <= 0:
        raise ValueError("zipf exponent must be positive")
    raw = [1.0 / (rank ** s) for rank in range(1, n + 1)]
    total = sum(raw)
    return [w / total for w in raw]


def weighted_index(rng, weights):
    """Draw an index with probability proportional to ``weights``."""
    total = 0.0
    for w in weights:
        total += w
    if total <= 0 or not weights:
        return 0
    pick = rng.random() * total
    upto = 0.0
    for i, w in enumerate(weights):
        upto += w
        if upto >= pick:
            return i
    return len(weights) - 1


def _allocate(weights, total, cap):
    """Apportion seats by weight; each share capped at ``cap``."""
    n = len(weights)
    if n == 0 or total <= 0:
        return [0] * n
    raw = [w * total for w in weights]
    floors = [min(cap, int(x)) for x in raw]
    remainder = total - sum(floors)
    order = sorted(
        range(n),
        key=lambda i: (
            raw[i] - int(raw[i]) if floors[i] < cap else -1.0,
            weights[i],
        ),
        reverse=True,
    )
    cursor = 0
    guard = 0
    while remainder > 0 and guard < (total + 1) * (n + 1):
        i = order[cursor % n]
        if floors[i] < cap:
            floors[i] += 1
            remainder -= 1
        cursor += 1
        guard += 1
        if all(floors[j] >= cap for j in range(n)):
            break
    return floors


def membership_plan(n_users, n_subs, avg_memberships, s, seed):
    """Build a deterministic Zipf subscription plan.

    Returns a dict with:
    - ``targets``: member count per subreddit, index 0 is rank 1
    - ``user_subs``: map of user index -> list of subreddit indexes
    """
    if n_users <= 0 or n_subs <= 0:
        raise ValueError("n_users and n_subs must be positive")
    avg = max(1.0, float(avg_memberships))
    total_slots = int(round(avg * n_users))
    weights = zipf_weights(n_subs, s)
    targets = _allocate(weights, total_slots, n_users)

    # Prefer at least one member per sub when slots allow it.
    if total_slots >= n_subs:
        for i in range(n_subs):
            if targets[i] == 0:
                donor = max(range(n_subs), key=lambda j: targets[j])
                if targets[donor] > 1:
                    targets[donor] -= 1
                    targets[i] += 1

    rng = random.Random(seed)
    user_subs = {u: [] for u in range(n_users)}
    users = list(range(n_users))
    targets = [min(n_users, max(0, count)) for count in targets]
    for sub_i, count in enumerate(targets):
        if count <= 0:
            continue
        for uid in rng.sample(users, count):
            user_subs[uid].append(sub_i)

    homeless = [u for u, subs in user_subs.items() if not subs]
    for uid in homeless:
        choices = [i for i in range(n_subs) if targets[i] < n_users]
        if not choices:
            choices = list(range(n_subs))
        choice_weights = [weights[i] for i in choices]
        sub_i = choices[weighted_index(rng, choice_weights)]
        user_subs[uid].append(sub_i)
        targets[sub_i] += 1

    return {"targets": targets, "user_subs": user_subs, "weights": weights}


def names_are_valid():
    """True when the built-in catalog is unique and engine-legal."""
    return (
        len(SUBREDDIT_NAMES) == len(set(SUBREDDIT_NAMES))
        and all(_NAME_RE.match(name) for name in SUBREDDIT_NAMES)
    )
