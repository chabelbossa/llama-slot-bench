"""Receipt metrics and paired cluster inference. One bootstrap draw resamples runs."""
from __future__ import annotations

from collections import Counter
from math import ceil
from pathlib import Path
from random import Random
from statistics import mean, stdev

from .evidence import read, rows

DEADLINE_MS = 1500
BOOTSTRAP_SEED = 261211419
DRAWS = 10000


def pct(values, p):
    """Nearest rank (inverse empirical CDF). None never means zero."""
    ordered = sorted(x for x in values if x is not None)
    return ordered[max(0, ceil(len(ordered)*p)-1)] if ordered else None


def distribution(values):
    valid = [x for x in values if x is not None]
    return {"n":len(valid), "missing":len(values)-len(valid),
            **{f"p{p}":pct(valid,p/100) for p in (50,95,99)}}


def delta(a,b):
    return (a-b)/1e6 if a is not None and b is not None else None


def metrics(row):
    end = row["end"]
    queued = end.get("enqueue_ns")
    dispatch = end.get("dispatch_ns")
    timing = end.get("backend",{}).get("timings",{})
    first = row["first_ns"]
    scheduled = row["scheduled_ns"]
    return {"scheduled":delta(first,scheduled), "sent":delta(first,row.get("send_ns")),
            "visible":delta(row.get("first_text_ns"),scheduled),
            "reasoning":delta(row.get("first_reasoning_ns"),scheduled),
            "lag":delta(row.get("send_ns"),scheduled), "queue":delta(dispatch,queued),
            "e2e":delta(row["finish_ns"],scheduled), "busy":delta(end.get("server_finish_ns"),dispatch),
            "assign":end.get("assignment_ns",0) / 1e6 if dispatch else None,
            "prompt_n":timing.get("prompt_n"), "cache_n":timing.get("cache_n"),
            "decode_n":timing.get("predicted_n")}


def summarize(root: Path, deadline_ms=DEADLINE_MS):
    info = read(root/"complete.json")
    a = rows(root/"arrivals.jsonl")
    if len(a) != info["n"] or len(set(x["rid"] for x in a)) != info["n"]:
        raise ValueError("unmatched demand")
    n=len(a)
    samples = [metrics(x) for x in a]
    dist = {name:distribution([s[name] for s in samples]) for name in samples[0]}
    for group, flag in (("cold",True),("warm",False)):
        dist[group] = distribution([s["scheduled"] for s,x in zip(samples,a) if x["cold"] == flag])
    dist["long"] = distribution([s["scheduled"] for s,x in zip(samples,a) if x["input_n"]>=240])
    statuses = Counter(x["status"] for x in a)
    successes = sum(x["verdict"]["ok"] for x in a)
    cold_completions = sum(bool(x["cold"] and x["status"]=="ok" and x["first_ns"] is not None) for x in a)
    # Keep all arrivals in the exposure and in the deadline denominator.
    exposure = max(info["horizon_ns"],info["first_to_finish_ns"])/1e9
    misses = [x["rid"] for x,s in zip(a,samples)
              if x["status"] != "ok" or s["scheduled"] is None or s["scheduled"] > deadline_ms]
    rejected = sum(statuses[v] for v in ("overload","duplicate","malformed"))
    timed_out = sum(statuses[v] for v in ("timeout","client_timeout","queue_timeout"))
    failed = n-statuses["ok"]
    model_tokens = sum((s["prompt_n"] or 0) + (s["decode_n"] or 0) for s in samples)
    incomplete = sum(s["prompt_n"] is None or s["decode_n"] is None for s in samples)
    busy_s = sum((s["busy"] or 0) for s in samples)/1e3
    assigned = sum((s["assign"] or 0) for s in samples)
    total_work = busy_s + assigned/1e3
    host = rows(root/"host.jsonl")
    reasons = Counter(t for x in a for t in x["verdict"]["flags"])
    opportunity = changed = joint = aged = 0
    for x in a:
        end = x["end"]
        options = end.get("alternatives", [])
        if options and len(options)>1:
            cheap = min(options,key=lambda u:(u[1],u[0]))
            opportunity += int(cheap[2]>0)
            changed += int(end["slot_request"]!=cheap[0])
        joint += bool(end.get("joint_totals"))
        aged += bool(end.get("aged"))
    cold_n = sum(r["cold"] for r in a)
    return {"n":n,"mode":info["cfg"]["mode"], "seed":info["seed"], "shape":info["shape"],
            "trace_sha":info["trace_sha"],"dist":dist, "correct":successes, "exposure_s":exposure,
            "cold_n":cold_n, "cold_completions":cold_completions,
            "goodput":successes/exposure,"offered":n*1e9/info["horizon_ns"],
            "completed_s":statuses["ok"]/exposure,"statuses":dict(statuses),
            "errors":n-successes, "flags":dict(reasons),"misses":len(misses),
            "miss_rate":len(misses)/n, "deadline_ms":deadline_ms,"failed":failed,
            "timeouts":timed_out, "rejected":rejected, "rejection_rate":rejected/n,
            "failed_rate":failed/n, "cancelled":sum(int(x["cancelled"]) for x in a),
            "assignment_ms":assigned, "service_s":total_work, "known_model_tokens":model_tokens,
            "unknown_counters":incomplete, "tokens_per_correct":model_tokens/successes if successes and not incomplete else None,
            "seconds_per_correct":total_work/successes if successes and not incomplete else None,
            "max_queue_ms":max((s["queue"] or 0) for s in samples),
            "starvation":statuses["queue_timeout"]+sum((s["queue"] or 0)>info["cfg"]["wait_ms"] for s in samples),
            "aged":aged, "opportunities":opportunity,"changed":changed,"joint_pairs":joint//2,
            "foreign_engines_max":max(x.get("other_engines",0) for x in host),
            "thermal":any(r.get("throttled",False) for r in host),
            "swap_delta_mib":info["swap_max_mib"]-info["swap_start_mib"], "rss_mib":info["rss_peak_mib"],
            "lease_balance":info["acquired"]-info["released"], "stress":info.get("stress"),
            "elapsed_s":info["seconds"]}


def paired(base: Path, proposed: Path):
    a,b = summarize(base), summarize(proposed)
    if a["trace_sha"] != b["trace_sha"]:
        raise ValueError("demand differs")
    left = {x["rid"]:x for x in rows(base/"arrivals.jsonl")}
    right = {x["rid"]:x for x in rows(proposed/"arrivals.jsonl")}
    if left.keys()!=right.keys() or any(left[k]["hash"] != right[k]["hash"] for k in left):
        raise ValueError("wire input mismatch")
    new_bad = [k for k in left if left[k]["verdict"]["ok"] and not right[k]["verdict"]["ok"]]
    new_stale = [k for k in left if "stale" not in left[k]["verdict"]["flags"] and "stale" in right[k]["verdict"]["flags"]]
    def rest(x,y):
        return 1-y/x if x and y is not None else None
    x,y=a["dist"]["scheduled"]["p95"],b["dist"]["scheduled"]["p95"]
    ca, cb = a["dist"]["cold"]["p95"], b["dist"]["cold"]["p95"]
    return {"seed":a["seed"], "shape":a["shape"], "baseline":a["mode"],
            "A":x, "B":y, "reduction":rest(x,y), "cold_A":ca, "cold_B":cb,
            "cold_regression":cb/ca-1 if ca and cb else None, "goodput_loss":rest(a["goodput"],b["goodput"]),
            "cold_n_A":a["cold_completions"],"cold_n_B":b["cold_completions"],
            "correct_A":a["correct"], "correct_B":b["correct"], "p50_A":a["dist"]["scheduled"]["p50"],
            "p50_B":b["dist"]["scheduled"]["p50"],"new_errors":new_bad,"new_stale":new_stale,
            "miss_delta": b["miss_rate"]-a["miss_rate"], "unobserved":a["dist"]["scheduled"]["missing"]+b["dist"]["scheduled"]["missing"],
            "bad_runs":sum(int(bool(v["failed"] or v["stress"] or v["starvation"] or v["lease_balance"] or
                                  v["unknown_counters"] or v["thermal"] or v["rss_mib"]>1024)) for v in (a,b)),
            "changed":b["changed"],"opportunities":b["opportunities"]}


def interval(values, seed=BOOTSTRAP_SEED, draws=DRAWS):
    if not values or any(x is None for x in values):
        return {"mean":None,"lo":None,"hi":None,"half":None}
    n = len(values)
    rng = Random(seed)
    boot = [sum(rng.choices(values, k=n))/n for _ in range(draws)]
    lo,hi = pct(boot,.025),pct(boot,.975)
    return {"mean":mean(values),"lo":lo,"hi":hi,"half":(hi-lo)/2}


def zero_bound(n):
    return 1-0.05**(1/n) if n else None
