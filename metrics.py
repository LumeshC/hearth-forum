"""Latency samples + percentile helpers for the simulator and engine."""

import random


def percentiles(samples, points):
    if not samples:
        return {p: None for p in points}
    ordered = sorted(samples)
    last = len(ordered) - 1
    out = {}
    for p in points:
        if last == 0:
            out[p] = ordered[0]
            continue
        rank = (p / 100.0) * last
        lo = int(rank)
        hi = min(lo + 1, last)
        frac = rank - lo
        out[p] = ordered[lo] * (1.0 - frac) + ordered[hi] * frac
    return out


class Histogram:
    def __init__(self, cap=100000, seed=1):
        self.cap = cap
        self.samples = []
        self.count = 0
        self.total = 0.0
        self.maximum = 0.0
        self._rng = random.Random(seed)

    def add(self, value):
        self.count += 1
        self.total += value
        if value > self.maximum:
            self.maximum = value
        if len(self.samples) < self.cap:
            self.samples.append(value)
            return
        slot = self._rng.randint(0, self.count - 1)
        if slot < self.cap:
            self.samples[slot] = value

    @property
    def approximate(self):
        return self.count > len(self.samples)

    def summary(self, scale=1.0):
        pct = percentiles(self.samples, (50, 90, 95, 99))
        if self.count == 0:
            mean = None
            maximum = None
        else:
            mean = (self.total / self.count) * scale
            maximum = self.maximum * scale
        return {
            "count": self.count,
            "mean": mean,
            "p50": None if pct[50] is None else pct[50] * scale,
            "p90": None if pct[90] is None else pct[90] * scale,
            "p95": None if pct[95] is None else pct[95] * scale,
            "p99": None if pct[99] is None else pct[99] * scale,
            "max": maximum,
            "approximate": self.approximate,
            "samples": [round(v * scale, 4) for v in self.samples],
        }


def pooled_summary(blocks):
    samples = []
    count = 0
    total = 0.0
    maximum = 0.0
    approximate = False
    for block in blocks:
        if not block or not block.get("count"):
            continue
        count += block["count"]
        if block.get("mean") is not None:
            total += block["mean"] * block["count"]
        if block.get("max"):
            maximum = max(maximum, block["max"])
        samples.extend(block.get("samples") or [])
        stored = block.get("samples") or []
        if block.get("approximate") or block["count"] > len(stored):
            approximate = True
    pct = percentiles(samples, (50, 90, 95, 99))
    return {
        "count": count,
        "mean": (total / count) if count else None,
        "p50": pct[50],
        "p90": pct[90],
        "p95": pct[95],
        "p99": pct[99],
        "max": maximum if count else None,
        "approximate": approximate or (count > len(samples) and count > 0),
    }
