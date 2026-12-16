"""Shared NDJSON framing for engine <-> simulator messages."""

import json

VERSION = "1.0"


def dumps(payload):
    return json.dumps(payload, separators=(",", ":")).encode("utf-8") + b"\n"


def loads(line):
    if isinstance(line, bytes):
        line = line.decode("utf-8")
    return json.loads(line)
