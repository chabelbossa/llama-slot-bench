"""Pure scheduling decisions. All times are milliseconds except monotonic timestamps."""
from __future__ import annotations

import math
from dataclasses import dataclass
from hashlib import sha256

from .core import IDs, Request, prefix

MODES = ("native", "affinity", "short", "fair", "zero", "joint", "protect", "off")


@dataclass(frozen=True)
class Ready:
    request: Request
    arrived_ns: int

    @property
    def key(self):
        return (self.arrived_ns, self.request.rid)


@dataclass(frozen=True)
class Config:
    mode: str = "native"
    intercept: float = 20.0
    slope: float = 2.0
    weight: float = 0.2
    hard_ms: float = 1000
    wait_ms: float = 6000
    stream_ms: float = 6000
    aging: float = 0.3
    ratio: float = 2.0
    ram: int = 0
    restored: bool = False
    similarity: float = 0.1
    capacity: int = 48
    gather_ms: float = 1.0

    def __post_init__(self):
        values = (self.slope, self.intercept, self.weight, self.hard_ms, self.wait_ms,
                  self.stream_ms, self.aging, self.ratio, self.similarity, self.gather_ms)
        if self.mode not in MODES or not all(math.isfinite(x) and x >= 0 for x in values):
            raise ValueError("invalid scheduler")
        if self.slope <= 0 or self.hard_ms >= self.wait_ms or self.capacity < 1 or self.stream_ms <= 0:
            raise ValueError("invalid service limits")
        if self.ram not in (0, 24) or self.mode == "off" and self.ram:
            raise ValueError("invalid RAM capacity")


@dataclass(frozen=True)
class Choice:
    job: Ready
    permit: int
    slot: int
    cost: float
    loss: float = 0.0
    sibling: str = ""
    alternatives: tuple = ()
    joint_totals: tuple = ()
    aged: bool = False


def affinity(session: str) -> int:
    return sha256(session.encode()).digest()[0] % 2


def reusable(a: IDs, b: IDs) -> int:
    # This build always evaluates at least one input token to obtain logits.
    return min(prefix(a, b), len(b) - 1)


def cost(cfg: Config, ids: IDs, previous: IDs) -> float:
    return cfg.intercept + cfg.slope * (len(ids) - reusable(previous, ids))


def cheap_restore(cfg: Config, victim: IDs, incoming: IDs, sibling: IDs) -> bool:
    """Conservative proxy for save/load, limited to the calibrated CPU regime.

    The server saves on low keep fraction. A load needs a sufficiently
    similar replacement. Require substantial overlap and a small entry.
    RAM is a hint, never a source of tokens for the application.
    """
    if not (cfg.ram == 24 and cfg.restored and cfg.similarity > 0 and 0 < len(victim) <= 300):
        return False
    keep = prefix(victim, incoming) / len(victim)
    hit = prefix(victim, sibling)
    old_ratio = hit / (len(victim) + 12)
    new_ratio = prefix(incoming, sibling) / len(incoming)
    return keep < 0.5 and hit >= 64 and old_ratio >= 0.25 and old_ratio > new_ratio


def loss_for(cfg: Config, q: Ready, slot: int, idle: dict[int, IDs],
             waiting: list[Ready]) -> tuple[float, str]:
    """Charge at most one waiting request, in arrival order, no future demand."""
    victim = idle[slot]
    incoming = q.request.ids
    for other in sorted(waiting, key=lambda w: w.key):
        if other.request.rid == q.request.rid:
            continue
        ids = other.request.ids
        old = reusable(victim, ids)
        survives = max([reusable(incoming, ids),
                        *(reusable(v, ids) for s, v in idle.items() if s != slot)])
        if old <= survives:
            continue
        # This is the earliest sibling whose only useful copy would be lost.
        if cheap_restore(cfg, victim, incoming, ids):
            return 0.0, other.request.rid
        return cfg.slope * (old - survives), other.request.rid
    return 0.0, ""


def choose(cfg: Config, ready: list[Ready], idle: dict[int, IDs], time_ns: int) -> list[Choice]:
    """Make one work-conserving placement, or a two-job constrained matching."""
    if not idle or not ready:
        return []
    candidates = sorted(ready, key=lambda item: item.key)
    if cfg.mode == "affinity":
        candidates = [job for job in candidates if affinity(job.request.session) in idle]
    if not candidates:
        return []

    def age(job):
        return (time_ns - job.arrived_ns) / 1e6

    def best(job):
        return min(cost(cfg, job.request.ids, p) for p in idle.values())

    def hit(job):
        return max(reusable(p, job.request.ids) for p in idle.values())

    q = candidates[0]
    urgent = age(q) >= cfg.hard_ms
    if not urgent and cfg.mode == "short":
        q = min(candidates, key=lambda j: (best(j) - age(j) * cfg.aging, j.key))
    elif not urgent and cfg.mode == "fair":
        # A two-lane heuristic inspired by Fairway, not its full algorithm.
        slow = [j for j in candidates if age(j) >= cfg.ratio * best(j)]
        if slow:
            q = min(slow, key=lambda j: (-age(j) / best(j), j.key))
        else:
            q = min(candidates, key=lambda j: (-hit(j), best(j), j.key))
    if cfg.mode in ("native", "off"):
        # A permit caps concurrency, never prescribes the engine's actual slot.
        return [Choice(q, min(idle), -1, 0.0, aged=urgent)]
    if cfg.mode == "affinity":
        slot = affinity(q.request.session)
        return [Choice(q, slot, slot, cost(cfg, q.request.ids, idle[slot]), aged=urgent)]
    if cfg.mode == "joint" and len(idle) == 2 and len(candidates) >= 2:
        jobs = candidates[:2]
        pair = tuple(sorted(idle))
        pairs = [pair, pair[::-1]]
        totals = tuple(sum(cost(cfg, j.request.ids, idle[s]) for j, s in zip(jobs, pairing))
                       for pairing in pairs)
        assignment = pairs[min(range(2), key=lambda i: (totals[i], i))]
        return [Choice(j, s, s, cost(cfg, j.request.ids, idle[s]), joint_totals=totals,
                       aged=age(j) >= cfg.hard_ms) for j, s in zip(jobs, assignment)]
    # The ablation computes the same alternatives, including the cost of checking siblings.
    weight = cfg.weight if cfg.mode == "protect" else 0.0
    values = []
    for s in sorted(idle):
        base = cost(cfg, q.request.ids, idle[s])
        loss, who = loss_for(cfg, q, s, idle, candidates) if cfg.mode in ("protect", "zero") else (0.0, "")
        values.append((s, base, loss, who, base + weight * loss))
    s, base, penalty, who, _ = min(values, key=lambda x: (x[4], x[0]))
    return [Choice(q, s, s, base, penalty, who, tuple(values), aged=urgent)]
