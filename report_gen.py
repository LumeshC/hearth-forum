"""Build REPORT.md / report.html / REPORT.pdf from results/scale."""

import html
import json
import math
import os
import shutil
import subprocess
import sys
from urllib.request import pathname2url

from zipf import subreddit_name

ROOT = os.path.dirname(os.path.abspath(__file__))

# Put your real UFID here before submitting.
AUTHOR_NAME = "Umesh Chandra Lavu"
AUTHOR_UFID = "9470-3920"


def load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def fmt_int(value):
    if value is None:
        return "n/a"
    return "{0:,}".format(int(round(value)))


def fmt_ms(value):
    if value is None:
        return "n/a"
    if abs(value) < 0.1:
        return "{0:.3f}".format(value)
    return "{0:.2f}".format(value)


def fmt_num(value, digits=2):
    if value is None:
        return "n/a"
    return ("{0:." + str(digits) + "f}").format(value)


def fmt_pct(value):
    if value is None:
        return "n/a"
    return "{0:.1f}%".format(value * 100.0)


def esc(value):
    return html.escape(str(value), quote=True)


def _ranks(values):
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    cursor = 0
    while cursor < len(values):
        end = cursor
        while end + 1 < len(values) and values[order[end + 1]] == values[order[cursor]]:
            end += 1
        average = (cursor + end) / 2.0 + 1.0
        for position in range(cursor, end + 1):
            ranks[order[position]] = average
        cursor = end + 1
    return ranks


def pearson(xs, ys):
    count = len(xs)
    if count < 3 or count != len(ys):
        return None
    mean_x = sum(xs) / count
    mean_y = sum(ys) / count
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    spread_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    spread_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    if spread_x == 0 or spread_y == 0:
        return None
    return numerator / (spread_x * spread_y)


def spearman(xs, ys):
    return pearson(_ranks(xs), _ranks(ys))


def loglog_slope(ranks, values):
    pairs = [(rank, value) for rank, value in zip(ranks, values) if rank > 0 and value > 0]
    if len(pairs) < 3:
        return None
    xs = [math.log(rank) for rank, _value in pairs]
    ys = [math.log(value) for _rank, value in pairs]
    return _slope(xs, ys)


def _slope(xs, ys):
    count = len(xs)
    mean_x = sum(xs) / count
    mean_y = sum(ys) / count
    denominator = sum((x - mean_x) ** 2 for x in xs)
    if denominator == 0:
        return None
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    return numerator / denominator


class Doc(object):
    def __init__(self):
        self.blocks = []

    def h1(self, text):
        self.blocks.append(("h1", text))

    def h2(self, text):
        self.blocks.append(("h2", text))

    def h3(self, text):
        self.blocks.append(("h3", text))

    def p(self, text):
        self.blocks.append(("p", text))

    def ul(self, items):
        self.blocks.append(("ul", list(items)))

    def table(self, headers, rows, caption=None):
        self.blocks.append(("table", headers, rows, caption))

    def pre(self, text):
        self.blocks.append(("pre", text))

    def figure(self, svg, caption):
        self.blocks.append(("figure", svg, caption))

    def note(self, text):
        self.blocks.append(("note", text))


def render_markdown(doc):
    lines = []
    for block in doc.blocks:
        kind = block[0]
        if kind in ("h1", "h2", "h3"):
            level = {"h1": "#", "h2": "##", "h3": "###"}[kind]
            lines.extend(["", "{0} {1}".format(level, block[1]), ""])
        elif kind == "p":
            lines.extend([block[1], ""])
        elif kind == "note":
            lines.extend(["> {0}".format(block[1]), ""])
        elif kind == "ul":
            for item in block[1]:
                lines.append("- {0}".format(item))
            lines.append("")
        elif kind == "pre":
            lines.extend(["```", block[1].rstrip(), "```", ""])
        elif kind == "table":
            headers, rows, caption = block[1], block[2], block[3]
            lines.append("| " + " | ".join(headers) + " |")
            lines.append("| " + " | ".join("---" for _ in headers) + " |")
            for row in rows:
                lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
            lines.append("")
            if caption:
                lines.extend(["*{0}*".format(caption), ""])
        elif kind == "figure":
            lines.extend(["[chart omitted in Markdown; see report.html]", ""])
            if block[2]:
                lines.extend(["*{0}*".format(block[2]), ""])
    return "\n".join(lines).strip() + "\n"


def render_html(doc, title):
    parts = [
        "<!DOCTYPE html>",
        "<html lang=\"en\"><head><meta charset=\"utf-8\">",
        "<title>{0}</title>".format(esc(title)),
        "<style>",
        "body{font-family:Georgia,'Times New Roman',serif;color:#1c1c1c;line-height:1.45;",
        "max-width:800px;margin:2rem auto;padding:0 1.2rem;}",
        "h1{font-size:1.7rem;margin-bottom:0.2rem;} h2{font-size:1.2rem;margin-top:1.6rem;",
        "border-bottom:1px solid #ddd;padding-bottom:0.15rem;} h3{font-size:1.05rem;margin-top:1.2rem;}",
        "p{margin:0.55rem 0;} ul{margin:0.4rem 0 0.8rem;} li{margin:0.15rem 0;}",
        "table{border-collapse:collapse;width:100%;margin:0.6rem 0 0.3rem;font-size:0.92rem;}",
        "th,td{border:1px solid #cfcfcf;padding:0.28rem 0.45rem;text-align:left;vertical-align:top;}",
        "th{background:#f4f4f4;} caption,.caption{caption-side:bottom;text-align:left;",
        "font-size:0.9rem;color:#333;margin:0.15rem 0 0.8rem;}",
        "pre{background:#f6f6f6;padding:0.7rem 0.8rem;overflow:auto;font-size:0.82rem;",
        "font-family:Menlo,Consolas,monospace;line-height:1.35;} code{font-family:Menlo,Consolas,monospace;",
        "font-size:0.9em;} .note{background:#fff8e8;border:1px solid #ead7a2;padding:0.7rem 0.85rem;}",
        "svg{max-width:100%;height:auto;} figure{margin:0.6rem 0 1rem;}",
        "</style></head><body>",
    ]
    for block in doc.blocks:
        kind = block[0]
        if kind in ("h1", "h2", "h3"):
            parts.append("<{0}>{1}</{0}>".format(kind, esc(block[1])))
        elif kind == "p":
            parts.append("<p>{0}</p>".format(esc(block[1])))
        elif kind == "note":
            parts.append("<p class=\"note\">{0}</p>".format(esc(block[1])))
        elif kind == "ul":
            parts.append("<ul>")
            for item in block[1]:
                parts.append("<li>{0}</li>".format(esc(item)))
            parts.append("</ul>")
        elif kind == "pre":
            parts.append("<pre>{0}</pre>".format(esc(block[1])))
        elif kind == "table":
            headers, rows, caption = block[1], block[2], block[3]
            parts.append("<table><thead><tr>")
            for header in headers:
                parts.append("<th>{0}</th>".format(esc(header)))
            parts.append("</tr></thead><tbody>")
            for row in rows:
                parts.append("<tr>")
                for cell in row:
                    parts.append("<td>{0}</td>".format(esc(cell)))
                parts.append("</tr>")
            parts.append("</tbody>")
            if caption:
                parts.append("<caption>{0}</caption>".format(esc(caption)))
            parts.append("</table>")
        elif kind == "figure":
            parts.append("<figure>{0}".format(block[1]))
            if block[2]:
                parts.append("<figcaption class=\"caption\">{0}</figcaption>".format(esc(block[2])))
            parts.append("</figure>")
    parts.append("</body></html>")
    return "\n".join(parts)


def _series_max(series):
    peak = 0
    for _name, values, _color in series:
        for value in values:
            if value > peak:
                peak = value
    return peak or 1


def svg_grouped_bars(series, width=720, height=300):
    """series is (name, values, color). Every series has the same length."""
    if not series or not series[0][1]:
        return ""
    count = len(series[0][1])
    groups = len(series)
    peak = _series_max(series)
    left, right, top, bottom = 48, 12, 16, 36
    plot_w = width - left - right
    plot_h = height - top - bottom
    slot = plot_w / max(count, 1)
    bar_w = max(2.0, (slot * 0.8) / groups)
    parts = [
        "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 {0} {1}\" width=\"{0}\" height=\"{1}\">".format(width, height),
        "<rect width=\"100%\" height=\"100%\" fill=\"#fff\"/>",
    ]
    for tick in range(5):
        fraction = tick / 4.0
        y = top + plot_h - fraction * plot_h
        label = int(round(peak * fraction))
        parts.append("<line x1=\"{0}\" y1=\"{1:.1f}\" x2=\"{2}\" y2=\"{1:.1f}\" stroke=\"#eee\"/>".format(left, y, width - right))
        parts.append("<text x=\"{0}\" y=\"{1:.1f}\" font-size=\"10\" fill=\"#555\" text-anchor=\"end\">{2}</text>".format(left - 6, y + 3, label))
    for index in range(count):
        for group, (_name, values, color) in enumerate(series):
            value = values[index]
            bar_h = 0 if peak == 0 else (value / peak) * plot_h
            x = left + index * slot + (slot - groups * bar_w) / 2 + group * bar_w
            y = top + plot_h - bar_h
            parts.append("<rect x=\"{0:.1f}\" y=\"{1:.1f}\" width=\"{2:.1f}\" height=\"{3:.1f}\" fill=\"{4}\"/>".format(
                x, y, bar_w, bar_h, color
            ))
        if count <= 40 and (index % max(1, count // 12) == 0 or index == count - 1):
            parts.append("<text x=\"{0:.1f}\" y=\"{1}\" font-size=\"10\" fill=\"#555\" text-anchor=\"middle\">{2}</text>".format(
                left + index * slot + slot / 2, height - 16, index + 1
            ))
    legend_x = left
    for name, _values, color in series:
        parts.append("<rect x=\"{0}\" y=\"4\" width=\"10\" height=\"10\" fill=\"{1}\"/>".format(legend_x, color))
        parts.append("<text x=\"{0}\" y=\"13\" font-size=\"11\" fill=\"#222\">{1}</text>".format(legend_x + 14, esc(name)))
        legend_x += 14 + 7 * len(name) + 18
    parts.append("</svg>")
    return "\n".join(parts)


def svg_lines(lines, width=720, height=260, x_label="second"):
    """lines is (name, values, color)."""
    if not lines or not lines[0][1]:
        return ""
    peak = 1
    length = 0
    for _name, values, _color in lines:
        length = max(length, len(values))
        for value in values:
            if value > peak:
                peak = value
    left, right, top, bottom = 52, 12, 16, 32
    plot_w = width - left - right
    plot_h = height - top - bottom
    parts = [
        "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 {0} {1}\" width=\"{0}\" height=\"{1}\">".format(width, height),
        "<rect width=\"100%\" height=\"100%\" fill=\"#fff\"/>",
    ]
    for tick in range(5):
        fraction = tick / 4.0
        y = top + plot_h - fraction * plot_h
        parts.append("<line x1=\"{0}\" y1=\"{1:.1f}\" x2=\"{2}\" y2=\"{1:.1f}\" stroke=\"#eee\"/>".format(left, y, width - right))
        parts.append("<text x=\"{0}\" y=\"{1:.1f}\" font-size=\"10\" fill=\"#555\" text-anchor=\"end\">{2}</text>".format(
            left - 6, y + 3, int(round(peak * fraction))
        ))
    span = max(length - 1, 1)
    for name, values, color in lines:
        coords = []
        for index, value in enumerate(values):
            x = left + (index / span) * plot_w
            y = top + plot_h - (value / peak) * plot_h
            coords.append("{0:.1f},{1:.1f}".format(x, y))
        if coords:
            parts.append("<polyline fill=\"none\" stroke=\"{0}\" stroke-width=\"2\" points=\"{1}\"/>".format(color, " ".join(coords)))
    parts.append("<text x=\"{0}\" y=\"{1}\" font-size=\"10\" fill=\"#555\">{2}</text>".format(left, height - 6, esc(x_label)))
    legend_x = left
    for name, _values, color in lines:
        parts.append("<rect x=\"{0}\" y=\"4\" width=\"10\" height=\"10\" fill=\"{1}\"/>".format(legend_x, color))
        parts.append("<text x=\"{0}\" y=\"13\" font-size=\"11\" fill=\"#222\">{1}</text>".format(legend_x + 14, esc(name)))
        legend_x += 14 + 7 * len(name) + 18
    parts.append("</svg>")
    return "\n".join(parts)


def community_rows(summary):
    config = summary["config"]
    names = [subreddit_name(index) for index in range(config["subs"])]
    by_name = {sub["name"]: sub for sub in summary["overview"].get("subreddits", [])}
    members, posts, reposts = [], [], []
    for name in names:
        sub = by_name.get(name) or {"members": 0, "posts": 0, "reposts": 0}
        members.append(sub["members"])
        posts.append(sub["posts"])
        reposts.append(sub["reposts"])
    return names, members, posts, reposts


def build(runs, paced):
    doc = Doc()
    largest = max(runs, key=lambda item: item["config"]["users"])
    env = largest["environment"]
    doc.h1("DOSP Project 4.1 - Reddit Engine and Simulator (Part I)")
    doc.p("Author: {0} (UFID: {1})".format(AUTHOR_NAME, AUTHOR_UFID))
    doc.p(
        "Part I implements the Reddit engine and a client simulator. "
        "REST/WebSockets and web clients are for Part II. "
        "Posts are plain text. State is in memory only."
    )

    doc.h2("What was built")
    doc.p("Coverage of the Part I requirements:")
    doc.table(
        ["Requirement", "Implementation"],
        [
            ["Register an account", "register and login, password stored as a salted SHA-256 hash"],
            ["Create, join, and leave a subreddit", "create_subreddit, join, leave. Creating an existing name returns the original community"],
            ["Text posts", "post. Title and body are plain strings, with no images or markdown"],
            ["Hierarchical comments", "comment takes an optional parent_id. The tree is returned by get_comments, depth limit 8"],
            ["Upvote, downvote, karma", "vote on a post or a comment. Direction is +1, -1, or 0 to clear"],
            ["Feed", "get_feed over the caller's subscriptions, sorted new, top, or hot"],
            ["Direct messages and replies", "send_dm, list_dms, reply_dm. Replies keep reply_to and thread_root"],
            ["Many users, in separate processes", "One engine process. N simulator processes, each owning a shard of accounts"],
            ["Online and offline periods", "connect and disconnect. Each account draws exponential session lengths"],
            ["Zipf membership", "zipf.py builds the subscription plan. Rank 1 is the largest community"],
            ["More posts where there are more subscribers", "A user picks a destination with probability proportional to size^1.4"],
            ["Some posts are reposts", "repost copies an existing post into a community the user belongs to"],
            ["Performance numbers", "Client-side end-to-end latency and the engine's own service time"],
        ],
    )

    doc.h2("Architecture")
    doc.p(
        "Engine and clients are separate processes. Clients talk NDJSON over TCP. "
        "Each client process owns a shard of users and reuses a small socket pool. "
        "Online/offline is explicit (connect/disconnect), not the same as closing a socket."
    )
    doc.pre(
        "\n".join([
            "simulator 0          simulator 1          simulator N",
            "users [0, k)         users [k, 2k)        remaining users",
            "     |  TCP, NDJSON       |                    |",
            "     +--------------------+--------------------+",
            "                          |",
            "                    engine process",
        ])
    )
    doc.p(
        "The engine is single-threaded so karma and comment trees stay consistent. "
        "Under load that means requests queue. Service time and end-to-end time are measured separately. "
        "Posts are pushed to online members only; offline users catch up with get_feed. "
        "Notification queues are capped at 200."
    )

    doc.h2("Karma")
    doc.p(
        "Post votes change link karma; comment votes change comment karma. "
        "Switching up->down moves score by 2. Same vote again is a no-op. No self-votes. "
        "A repost is a new post owned by the reposter."
    )
    doc.p("Checked after every run:")
    doc.pre("sum(link karma) = sum(post scores)\nsum(comment karma) = sum(comment scores)")
    doc.p(
        "All scale runs in this report kept the invariant."
        if all((item.get("invariant") or {}).get("ok") for item in runs)
        else "A scale run failed the karma invariant."
    )

    doc.h2("Simulator")
    doc.p(
        "Client 0 creates the subreddits. Other clients wait, then all join from the same Zipf plan "
        "(same seed/params => same memberships). Setup must leave 0 users online and match the planned membership count."
    )
    doc.p(
        "The timed run starts after login + engine stats reset. "
        "Users alternate exponential online/offline periods (staggered start). "
        "Action mix: feed 28, poll 12, vote 22, comment 16, publish 14, DM 6. "
        "Leave/join is rare (~0.15%). "
        "Repost chance grows with community size (about 6% to 35%). "
        "Post target weight is members^1.4. Main runs use think time 0 (saturation)."
    )

    doc.h2("How to run")
    doc.p("Python 3.9+, stdlib only:")
    doc.pre(
        "\n".join([
            "python3 -m unittest discover -s tests -v",
            "python3 run.py demo",
            "python3 run.py scale",
            "python3 report_gen.py",
            "bash package.sh",
        ])
    )
    doc.p(
        "demo = functional check. scale = numbers in this report. "
        "perf = one size (see --help). Engine binds 127.0.0.1. Sim password: reddit."
    )

    doc.h2("Measurement")
    doc.p(
        "E2E latency = client send to response (includes queueing). "
        "Engine latency = time inside the op (engine_us on the reply). "
        "Throughput = successful ops / timed window. "
        "Online fraction = total session time / (users * window)."
    )
    doc.p("Machine: Python {0}, {1}, {2} CPUs.".format(
        env.get("python", "?"), env.get("platform", "?"), env.get("cpu_count", "?")
    ))

    doc.h2("Scaling results")
    headers = ["Users", "Clients", "Subs", "Setup s", "Ops/s", "E2E p50 ms", "E2E p99 ms", "Engine p50 ms", "Online", "Posts", "RSS MB"]
    rows = []
    throughputs = []
    populations = []
    e2e_p50 = []
    e2e_p99 = []
    for summary in runs:
        config = summary["config"]
        clients = summary["clients"]
        overview = summary["overview"]
        rss = summary["environment"].get("rss_bytes") or 0
        populations.append(config["users"])
        throughputs.append(clients["throughput_ops_per_sec"])
        e2e_p50.append(clients["e2e_overall_ms"].get("p50") or 0)
        e2e_p99.append(clients["e2e_overall_ms"].get("p99") or 0)
        rows.append([
            fmt_int(config["users"]),
            str(config["clients"]),
            str(config["subs"]),
            fmt_num(summary["setup_wall_sec"]),
            fmt_int(clients["throughput_ops_per_sec"]),
            fmt_ms(clients["e2e_overall_ms"].get("p50")),
            fmt_ms(clients["e2e_overall_ms"].get("p99")),
            fmt_ms(clients["engine_overall_ms"].get("p50")),
            fmt_pct(clients["online_fraction"]),
            fmt_int(overview.get("posts")),
            fmt_num(rss / (1024.0 * 1024.0), 1),
        ])
    doc.table(headers, rows, "Each row is one engine process and the listed number of simulator processes. Think time is 0. Zipf exponent is 1.1. Average subscriptions per account is 4.")
    doc.figure(
        svg_lines([("operations/s", throughputs, "#1f4e79")], x_label="run index (increasing users)"),
        "Throughput for the runs in the table, in the same order.",
    )
    doc.figure(
        svg_lines([
            ("end-to-end p50 ms", e2e_p50, "#1f4e79"),
            ("end-to-end p99 ms", e2e_p99, "#b85c38"),
        ], x_label="run index (increasing users)"),
        "End-to-end latency as the population grows.",
    )

    peak = max(throughputs) if throughputs else 0
    floor = min(throughputs) if throughputs else 0
    if peak and floor >= peak * 0.7:
        doc.p(
            "Throughput stays between {0} and {1} operations per second while the population grows from {2} to {3}. "
            "The engine is already saturated at the small sizes. Additional accounts increase the number of tasks waiting on the connection pool and the single engine thread; they do not raise the completion rate by the same factor. "
            "Engine service time stays well below end-to-end time, which is the signature of queueing rather than of expensive updates.".format(
                fmt_int(floor), fmt_int(peak), fmt_int(populations[0]), fmt_int(populations[-1])
            )
        )
    else:
        doc.p(
            "Throughput moves from {0} to {1} operations per second between {2} and {3} users. "
            "End-to-end latency and engine service time are reported separately so a slowdown can be traced to queueing or to the operation itself.".format(
                fmt_int(throughputs[0]), fmt_int(throughputs[-1]), fmt_int(populations[0]), fmt_int(populations[-1])
            )
        )

    doc.h2("Largest run in detail")
    config = largest["config"]
    clients = largest["clients"]
    overview = largest["overview"]
    invariant = largest.get("invariant") or {}
    engine = largest.get("engine") or {}
    doc.p(
        "The rest of this section is the {0}-user run: {1} simulator processes, {2} subreddits, {3:.0f} seconds, Zipf exponent {4}, seed {5}, "
        "online mean {6}s, offline mean {7}s, {8} pooled connections per simulator.".format(
            fmt_int(config["users"]), config["clients"], config["subs"], config["duration"],
            config["zipf_s"], config["seed"], config["online_mean"], config["offline_mean"], config["pool"],
        )
    )
    doc.p(
        "The run completed {0} operations in {1:.2f}s ({2} ops/s). "
        "Setup took {3:.2f}s and covered {4} registrations and {5} joins. "
        "Login, which is outside the timed window, took {6:.2f}s. "
        "Accounts were online for {7} of the window and performed {8} connects and {9} disconnects. "
        "Publishing appended {10} notifications into online members' queues ({11} per post on average, max {12}). "
        "Each queue holds 200 items, so {13} older notifications were discarded when a hot community outran its readers. "
        "Simulators pulled {14} notifications before they aged out; everyone else catches up by reading the feed. "
        "Errors: {15}. User-task crashes: {16}. "
        "Karma invariant: {17} (link karma {18} = post scores {19}; comment karma {20} = comment scores {21}).".format(
            fmt_int(clients["successful_ops"]),
            clients["measured_sec"],
            fmt_int(clients["throughput_ops_per_sec"]),
            largest["setup_wall_sec"],
            fmt_int(largest["setup"]["registered"]),
            fmt_int(largest["setup"]["joined"]),
            clients["login_sec"],
            fmt_pct(clients["online_fraction"]),
            fmt_int(clients["connects"]),
            fmt_int(clients["disconnects"]),
            fmt_int(engine.get("fanout_recipients")),
            fmt_num((engine.get("fanout_recipients") or 0) / engine["fanout_posts"], 1) if engine.get("fanout_posts") else "0",
            fmt_int(engine.get("max_fanout")),
            fmt_int(engine.get("notifications_dropped")),
            fmt_int(clients["notifications"]),
            fmt_int(sum((clients.get("errors") or {}).values())),
            fmt_int(clients.get("crashes") or 0),
            "holds" if invariant.get("ok") else "FAILED",
            fmt_int(invariant.get("link_karma_sum")),
            fmt_int(invariant.get("post_score_sum")),
            fmt_int(invariant.get("comment_karma_sum")),
            fmt_int(invariant.get("comment_score_sum")),
        )
    )
    posts = overview.get("posts") or 0
    reposts = overview.get("reposts") or 0
    doc.p(
        "Content at the end of the run: {0} posts, of which {1} are reposts ({2}), {3} comments, {4} direct messages. "
        "Engine RSS peaked at {5} MB. The process spent {6:.2f}s in user time and {7:.2f}s in system time, and accepted {8} TCP connections.".format(
            fmt_int(posts),
            fmt_int(reposts),
            fmt_pct(reposts / posts) if posts else "n/a",
            fmt_int(overview.get("comments")),
            fmt_int(overview.get("messages")),
            fmt_num((largest["environment"].get("rss_bytes") or 0) / (1024.0 * 1024.0), 1),
            largest["environment"].get("user_time_sec") or 0,
            largest["environment"].get("system_time_sec") or 0,
            fmt_int(largest.get("tcp_accepted")),
        )
    )

    names, members, post_counts, repost_counts = community_rows(largest)
    targets = largest.get("targets") or []
    ranks = list(range(1, len(names) + 1))
    member_posts = spearman(members, post_counts)
    target_members = spearman(targets, members) if len(targets) == len(members) else None
    member_slope = loglog_slope(ranks, members)
    target_slope = loglog_slope(ranks, targets) if len(targets) == len(ranks) else None
    capped = bool(targets) and targets[0] >= config["users"]
    doc.p(
        "Spearman correlation between final membership and post count is {0}. "
        "Correlation between the planned Zipf sizes and the final sizes is {1}. "
        "A log-log fit of final membership against rank has slope {2}; the planned sizes have slope {3}. "
        "The configured exponent is {4}, and a pure Zipf sample would sit near -{4}. {5}".format(
            fmt_num(member_posts, 3),
            fmt_num(target_members, 3),
            fmt_num(member_slope, 2),
            fmt_num(target_slope, 2),
            config["zipf_s"],
            "Rank 1 is capped at the number of accounts, because a community cannot have more members than there are users, and the leftover seats are given to the next ranks. That cap flattens the very top of the curve."
            if capped else
            "Rank 1 did not hit the population cap on this run.",
        )
    )
    planned = targets if len(targets) == len(members) else members
    doc.figure(
        svg_grouped_bars([
            ("planned members", planned, "#8aa8c4"),
            ("final members", members, "#1f4e79"),
        ]),
        "Planned Zipf membership and membership at the end of the {0}-user run, by rank. Rank 1 is the largest planned community.".format(fmt_int(config["users"])),
    )
    doc.figure(
        svg_grouped_bars([
            ("posts", post_counts, "#b85c38"),
            ("reposts", repost_counts, "#e2b39a"),
        ]),
        "Posts and reposts for the same ranks. The post total includes reposts.",
    )
    preview = []
    for index, name in enumerate(names[:12]):
        planned = targets[index] if index < len(targets) else ""
        preview.append([
            str(index + 1),
            "r/" + name,
            fmt_int(planned) if planned != "" else "n/a",
            fmt_int(members[index]),
            fmt_int(post_counts[index]),
            fmt_int(repost_counts[index]),
        ])
    doc.table(
        ["Rank", "Subreddit", "Planned members", "Final members", "Posts", "Reposts"],
        preview,
        "First 12 ranks. Reposts are included in the post count.",
    )
    if clients.get("per_second"):
        doc.figure(
            svg_lines([("operations/s", clients["per_second"], "#1f4e79")], x_label="second of the timed window"),
            "Completed operations per second during the {0}-user run.".format(fmt_int(config["users"])),
        )

    doc.h3("Latency by operation")
    e2e = clients.get("e2e_ms") or {}
    service = clients.get("engine_ms") or {}
    op_rows = []
    for name, block in sorted(e2e.items(), key=lambda item: item[1].get("count") or 0, reverse=True):
        other = service.get(name) or {}
        op_rows.append([
            name,
            fmt_int(block.get("count")),
            fmt_ms(block.get("mean")),
            fmt_ms(block.get("p50")),
            fmt_ms(block.get("p95")),
            fmt_ms(block.get("p99")),
            fmt_ms(other.get("mean")),
            fmt_ms(other.get("p99")),
        ])
    doc.table(
        ["Operation", "Count", "E2E mean", "E2E p50", "E2E p95", "E2E p99", "Engine mean", "Engine p99"],
        op_rows,
        "Times are milliseconds. Engine columns are service time inside the engine. E2E columns include queueing.",
    )
    overall = clients["e2e_overall_ms"]
    service_all = clients["engine_overall_ms"]
    ratio = None
    if overall.get("mean") and service_all.get("mean"):
        ratio = overall["mean"] / service_all["mean"] if service_all["mean"] else None
    doc.p(
        "Across every operation, end-to-end mean latency is {0} ms (p50 {1}, p99 {2}) and engine service mean is {3} ms (p99 {4}). {5}".format(
            fmt_ms(overall.get("mean")),
            fmt_ms(overall.get("p50")),
            fmt_ms(overall.get("p99")),
            fmt_ms(service_all.get("mean")),
            fmt_ms(service_all.get("p99")),
            "End-to-end latency is about {0:.0f}× the service time. The dictionary update is cheap. What dominates is waiting: simulated users share a small connection pool, and the engine still runs one operation at a time once a request is on the wire.".format(ratio)
            if ratio else "",
        )
    )
    doc.p(
        "Post and repost are the operations that walk every online member of the destination community. "
        "Their engine time is the place to look for the Zipf fan-out cost. Feed, vote, and comment do work proportional to a small window of recent posts, not to the full membership."
    )

    if paced:
        pclients = paced["clients"]
        doc.h2("Paced comparison")
        same_size = None
        for item in runs:
            if item["config"]["users"] == paced["config"]["users"] and item["config"].get("think", 0) == 0:
                same_size = item
                break
        extra = ""
        if same_size is not None:
            extra = (
                " The saturated run of the same size, with no pause between actions, reached {0} ops/s "
                "at an end-to-end p50 of {1} ms. The pause removes that queue."
            ).format(
                fmt_int(same_size["clients"]["throughput_ops_per_sec"]),
                fmt_ms(same_size["clients"]["e2e_overall_ms"].get("p50")),
            )
        doc.p(
            "The same action mix with a think time of {0} ms between actions, {1} users, {2} client processes, and a window of {3:.0f}s. "
            "Throughput was {4} ops/s. End-to-end p50 was {5} ms and p99 was {6} ms, against an engine p50 of {7} ms.{8}".format(
                fmt_num(paced["config"]["think"] * 1000.0, 0),
                fmt_int(paced["config"]["users"]),
                paced["config"]["clients"],
                paced["config"]["duration"],
                fmt_int(pclients["throughput_ops_per_sec"]),
                fmt_ms(pclients["e2e_overall_ms"].get("p50")),
                fmt_ms(pclients["e2e_overall_ms"].get("p99")),
                fmt_ms(pclients["engine_overall_ms"].get("p50")),
                extra,
            )
        )

    doc.h2("Discussion")
    doc.p(
        "Most E2E latency under saturation is waiting (connection pool + single engine thread), not the actual dict updates. "
        "Engine service time stays low; E2E grows with user count. "
        "Zipf makes fan-out uneven: hot subs notify many online members, small ones few. "
        "Queue drops are expected with the 200 cap; get_feed is the catch-up path. "
        "Reposts are more common in large communities and keep their own karma."
    )
    doc.p(
        "Past saturation, adding users mostly adds state and wait time, not more completed ops/s. "
        "The limiter here is the single engine thread / NDJSON path."
    )

    doc.h2("Limitations")
    doc.ul([
        "No REST/WebSocket/UI (Part II).",
        "Text posts only.",
        "In-memory state only.",
        "Engine admin ops are open on localhost.",
        "Hot sort is a simple decay, not Reddit's real ranking.",
    ])

    doc.h2("Files")
    doc.table(
        ["File", "Role"],
        [
            ["engine.py", "Core Reddit state and ops"],
            ["server.py", "Engine TCP process"],
            ["simulator.py", "Client process (Zipf joins, sessions, workload)"],
            ["zipf.py", "Zipf membership plan"],
            ["run.py", "Starts engine + clients, writes summary.json"],
            ["demo.py", "Functional walkthrough"],
            ["tests/", "Unit tests"],
            ["report_gen.py", "Builds this report from scale results"],
        ],
    )
    return doc


def write_pdf(html_path, pdf_path):
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
        shutil.which("chromium-browser") or "",
    ]
    browser = next((path for path in candidates if path and os.path.exists(path)), None)
    if not browser:
        return False
    url = "file://" + pathname2url(os.path.abspath(html_path))
    result = subprocess.run(
        [browser, "--headless", "--disable-gpu", "--no-pdf-header-footer", "--print-to-pdf=" + os.path.abspath(pdf_path), url],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
    )
    if result.returncode != 0 or not os.path.exists(pdf_path):
        err = (result.stderr or b"").decode("utf-8", "replace")[-500:]
        print("PDF print failed ({0}): {1}".format(result.returncode, err), file=sys.stderr)
        return False
    return True


def main():
    index_path = os.path.join(ROOT, "results", "scale", "scale_index.json")
    if not os.path.exists(index_path):
        print("No scaling results at {0}.".format(index_path), file=sys.stderr)
        print("Run python3 run.py scale first.", file=sys.stderr)
        return 1
    index = load_json(index_path)
    runs = []
    for item in index["runs"]:
        summary_path = os.path.join(item["dir"], "summary.json")
        runs.append(load_json(summary_path))
    if not runs:
        print("The scale index has no runs.", file=sys.stderr)
        return 1
    paced_path = os.path.join(ROOT, "results", "paced", "summary.json")
    paced = load_json(paced_path) if os.path.exists(paced_path) else None
    doc = build(runs, paced)
    title = "DOSP Project 4.1 - Reddit Engine and Simulator"
    md_path = os.path.join(ROOT, "REPORT.md")
    html_path = os.path.join(ROOT, "report.html")
    pdf_path = os.path.join(ROOT, "REPORT.pdf")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(render_markdown(doc))
    with open(html_path, "w", encoding="utf-8") as handle:
        handle.write(render_html(doc, title))
    print("wrote {0}".format(md_path))
    print("wrote {0}".format(html_path))
    if write_pdf(html_path, pdf_path):
        print("wrote {0}".format(pdf_path))
    else:
        print("Could not print REPORT.pdf automatically. Open report.html and print to PDF.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
