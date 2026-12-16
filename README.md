# Hearth — a Reddit-like forum engine

A from-scratch discussion platform: in-memory engine, multi-process simulator, REST API, browser client, and optional post signatures.

This started as a distributed operating systems project and is kept here as a portfolio piece. The interesting parts are the process split, the comment tree, karma invariants, Zipf load generation, and measuring service time separately from queueing delay.

**Live demo locally:** `python3 rest_server.py --demo` then open [http://127.0.0.1:8080](http://127.0.0.1:8080)  
Demo logins: `alice` / `bob` / `carol`, password `demo`.

Demo videos: [REST API walkthrough](https://youtu.be/QOYl9DuWlLU) · [signed posts](https://youtu.be/WjzeThmBcpc)

## What it does

- Register and log in; session tokens over the REST API
- Create, join, and leave communities
- Text posts, nested comments, upvotes/downvotes, link and comment karma
- Personalized feed (`new` / `top` / `hot`) and search
- Direct messages and threaded replies
- Online/offline presence: posts fan out only to members who are connected
- Multi-process simulator that models thousands of users with Zipf community sizes
- Browser UI on top of the same REST API
- Bonus: ECDSA P-256 signatures on posts, public-key lookup, verify-on-read

## Architecture

```
Browser UI  ──┐
REST client ──┼── HTTP/JSON ── rest_server.py ── engine.py
Simulator   ──┘                                      ▲
                                                     │ NDJSON/TCP
                                              server.py (engine process)
                                                     ▲
                                      simulator.py × N  (sharded users)
```

Part I keeps clients and the engine in **separate processes**. The engine is single-threaded, so karma updates and the comment tree do not need locks. Under a saturated simulator, most of the latency a client sees is queueing, not the dictionary updates — the report measures those two times separately.

Karma is kept consistent with two invariants:

```
sum(link karma)    = sum(post scores)
sum(comment karma) = sum(comment scores)
```

## Quick start

Python 3.9+. The core engine and REST API use only the standard library. Signed posts need `cryptography`.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python -m unittest discover -s tests -v
python rest_server.py --demo --port 8080
```

Then open `http://127.0.0.1:8080`.

Other entry points:

```bash
python run.py demo                  # scripted engine scenario
python rest_demo.py                 # multi-client REST demo with live logs
python rest_demo.py --bonus         # signature + tamper check
python run.py perf --users 1000     # one simulator run
python run.py scale                 # 250 → 4000 users
```

## REST API

Auth is `Authorization: Bearer <token>`. A few routes:

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/v1/register` | Create an account (`public_key` optional) |
| POST | `/api/v1/login` | Get a token |
| GET | `/api/v1/feed` | Home feed |
| POST | `/api/v1/r/{name}/posts` | Create a post |
| POST | `/api/v1/posts/{id}/comments` | Comment or reply (`parent_id`) |
| POST | `/api/v1/vote` | Vote on a post or comment |
| GET/POST | `/api/v1/messages` | Inbox / send a DM |
| GET | `/api/v1/search?q=` | Search posts and communities |
| GET | `/api/v1/users/{name}/public_key` | Fetch a public key |

The server prints one log line per request, which is what the demo videos show.

## Simulator

`run.py` starts one engine process and several simulator processes. Each simulator owns a shard of accounts, joins communities from a Zipf plan, and cycles users through exponential online/offline periods. Large communities get more posts and more reposts. Results land in `results/` and include throughput, end-to-end latency, engine service time, fan-out, and the karma check.

On a laptop this saturates around several thousand ops/s; adding users past that mostly increases wait time. That is the expected bottleneck of a single engine thread plus JSON framing.

## Layout

| Path | Role |
| --- | --- |
| `engine.py` | Accounts, communities, posts, comments, votes, DMs, fan-out |
| `server.py` | Engine process (newline-delimited JSON over TCP) |
| `simulator.py` / `run.py` | Load generator and orchestrator |
| `rest_server.py` / `rest_client.py` | HTTP API and Python client |
| `web/` | Browser UI |
| `crypto_sig.py` | ECDSA P-256 sign / verify |
| `tests/` | Engine, protocol, REST, and signature tests |

## Resume blurb

Built a Reddit-style forum with a separate engine process, a Zipf multi-client simulator, a REST API, and a browser UI. Measured throughput and latency from 250 to 4,000 simulated users, and added ECDSA signatures so clients can verify posts on download.

## Author

Umesh Chandra Lavu
