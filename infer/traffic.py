"""Precompile immutable token arrays and arrivals. Only req crosses the policy boundary."""
from __future__ import annotations

from dataclasses import asdict, replace
import random
from pathlib import Path
from statistics import mean, median

from .cases import DEV, HELD, make_case, note
from .context import compose, SYSTEM
from .core import Request, prefix, digest, CTX
from .evidence import read, write, sha
from .visible import TurnLog

SHAPES = ("light", "burst", "sustained", "cold", "disjoint")
WORDS = ("apple bear boat book cake camera car cat clock cloud coat coffee coin color dog door earth "
         "eye face field fire fish floor flower foot forest fruit game garden gift glass gold grass green "
         "hair hand hat heart hill horse house ice key lake light line lion map milk moon mouse music night "
         "ocean orange paper park pen phone plant rain red river road rock room school seat shirt shoe sky "
         "snow song star stone sun table tea tree water white wind window wood world year yellow").split()


def pattern(shape, n, seed, rate, spacing):
    """All offsets computed before connecting. Equal times are real micro-bursts."""
    rng = random.Random(seed ^ 788)
    if n < 4 or n % 4 or rate <= 0 or spacing <= 0:
        raise ValueError("invalid schedule")
    factors = None
    if shape in ("burst", "disjoint"):
        intervals = [0.0008 if i % 2 == 0 else spacing - 0.0008 for i in range(n)]
    elif shape == "flood":
        intervals = [0] * (n - 1) + [0.001]
    elif shape in ("light", "sustained", "cold"):
        raw = read("fixtures/gaps.json")["gaps_ms"]
        scale = median(raw)
        offset = rng.randrange(len(raw))
        factors = [min(1.9, max(0.40, raw[(offset+k) % len(raw)] / scale)) for k in range(n)]
        if shape == "light":
            factors = [max(0.9, v) for v in factors]
        target = {"light": 0.33, "sustained": 0.94, "cold": 0.69}[shape] * rate
        intervals = [v / (mean(factors) * target) for v in factors]
    else:
        raise ValueError("unknown shape")
    t = 0.0
    times = []
    for interval in intervals:
        times.append(round(t * 1e9))
        t += interval
    return times, round(t * 1e9), factors


def tags_for(seed, n):
    tags = WORDS.copy()
    random.Random(seed * 991).shuffle(tags)
    if n > len(tags):
        raise ValueError("use separate independent trace blocks")
    return tags[:n]


def traffic_cases(shape, split, seed, n):
    """A first copy, an unrelated booking, a competing branch, then a sibling.

    Some pairs are independent private users. Others represent a returning
    session. No hidden values are passed into the context renderer.
    """
    rng = random.Random(seed)
    tags = tags_for(seed, n)
    for i in range(n//4):
        key = 50000 + seed * 100 + i * 4
        main, extra, outsider, fourth = tags[4*i:4*i+4]
        stem = rng.choice((9, 13, 16))
        tail = rng.choice((12, 17, 21))
        pad = stem + tail
        same = shape not in ("disjoint", "cold") or (shape == "cold" and i % 4 == 0)
        # Each case is self-contained. No generated output from an earlier request is required.
        left = make_case(key, "confirm", split, tag=main, padding=pad, private_variant=1)
        kind = ("move", "negate", "long", "unclear", "distract", "cancel", "reverse", "undo")[i % 8]
        if shape != "cold" and kind == "long":
            kind = "room"
        other = make_case(key+1, kind, split, tag=extra, padding=pad + rng.randrange(5))
        near = make_case(key+2, "confirm" if i % 2 == 0 else "reverse", split,
                         tag=main if same else outsider, padding=stem)
        b = make_case(key if same else key+3, "confirm", split, tag=main if same else fourth,
                      padding=pad, private_variant=rng.choice((4, 5, 7, 8)))
        if same:
            left = replace(left, truth=replace(left.truth, peer=b.truth.answer()))
            b = replace(b, truth=replace(b.truth, peer=left.truth.answer()))
        for pos, case in enumerate((left, other, near, b)):
            session = f"u{seed}.{4*i+pos}"
            if same and pos == 3 and i % 2 == 0:
                session = f"u{seed}.{4*i}"
                case = replace(case, truth=replace(case.truth, peer=""))
            if same and pos == 0 and i % 2 == 0:
                case = replace(case, truth=replace(case.truth, peer=""))
            yield case, session, ("origin","independent","branch","sibling")[pos], same


async def trace(server, shape, split, seed, n, rate, spacing):
    offsets, horizon, factors = pattern(shape,n,seed,rate,spacing)
    items = []
    earlier = []
    for i, (case, session, role, same) in enumerate(traffic_cases(shape,split,seed,n)):
        compiled = await compose(server, case.log, "full")
        req = Request(f"r{seed}.{i}", session, compiled.ids)
        assert len(req.ids) + req.limit <= CTX
        max_prefix = max((prefix(req.ids, other) for other in earlier), default=0)
        earlier.append(req.ids)
        # Input classes are fixed here, even if the server subsequently evicts or restores.
        cold = not same or role in ("origin", "independent")
        items.append({"req": req.wire(), "at_ns": offsets[i], "hash": digest(req.wire()),
                      "n": len(req.ids), "cold": cold, "role": role if same else "unique",
                      "input_max_lcp": max_prefix, "prompt": compiled.prompt, "case": asdict(case)})
    warm = await compose(server, TurnLog(("Workshop A: book Tue in R2.", "Move A to Thu.",
                                        "Change only A's room to R5."), "A"), "full")
    payload = {"schema": 1, "seed":seed,"shape":shape,"split":split,"horizon_ns":horizon,
               "source_sha":sha("fixtures/gaps.json"), "factors":factors, "system":SYSTEM,
               "warm":Request("warm","warm",warm.ids).wire(),"items":items}
    payload["trace_sha"] = digest(payload)
    validate(payload)
    return payload


def validate(data):
    if data["trace_sha"] != digest({k:v for k,v in data.items() if k!="trace_sha"}):
        raise ValueError("trace mutated")
    seen = set()
    last = -1
    for x in data["items"]:
        req = Request.parse(x["req"])
        if req.rid in seen or digest(req.wire()) != x["hash"] or x["n"] != len(req.ids):
            raise ValueError("input mismatch")
        if x["at_ns"] < last or x["at_ns"] >= data["horizon_ns"]:
            raise ValueError("order mismatch")
        seen.add(req.rid)
        last = x["at_ns"]
    if not seen:
        raise ValueError("empty schedule")
