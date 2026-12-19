"""Reduce raw matched trials. All summary files are rebuildable without a model."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from infer.context_report import context_summary
from infer.core import digest
from infer.evidence import read, rows, write, sha
from infer.stats import interval, metrics, paired, summarize, zero_bound
from infer.traffic import validate
from scripts.trial import output_dir, done, check


def table(path, records):
    if not records:
        raise ValueError(f"No rows for {path}")
    keys = list(dict.fromkeys(k for r in records for k in r))
    with path.open("w", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=keys)
        w.writeheader()
        for r in records:
            w.writerow(
                {
                    k: json.dumps(x, separators=(",", ":"))
                    if isinstance(x, (list, dict))
                    else x
                    for k, x in r.items()
                }
            )


def flatten(name, order, summary):
    values = {
        "arm": name,
        "order": order,
        **{k: v for k, v in summary.items() if k != "dist"},
    }
    for channel, dist in summary["dist"].items():
        for m, v in dist.items():
            values[channel + "_" + m] = v
    return values


def assert_alignment(root, data, b, cfg):
    raw = rows(root / "arrivals.jsonl")
    received = {x["rid"]: x for x in rows(root / "received.jsonl")}
    meta = read(root / "complete.json")
    assert meta["trace_sha"] == data["trace_sha"] and meta["cfg"] == cfg
    assert meta["n"] == len(raw) == len(received) == len(data["items"]) == b["n"]
    for demand, x in zip(data["items"], raw):
        packet = received[x["rid"]]
        assert all(v == x[k] for k, v in packet.items())
        assert x["hash"] == digest(demand["req"]) and x["cold"] == demand["cold"]
        assert x["scheduled_ns"] == meta["target_ns"] + demand["at_ns"]
        if x["status"] == "ok":
            e = x["end"]
            times = [
                x["scheduled_ns"],
                x["connect_ns"],
                x["send_ns"],
                e["enqueue_ns"],
                e["dispatch_ns"],
                x["first_ns"],
                x["finish_ns"],
            ]
            assert all(t is not None for t in times) and times == sorted(times)
            m = e["backend"]
            assert m["timings"]["prompt_n"] + m["timings"]["cache_n"] == demand["n"]
            assert e["slot_request"] in (-1, m["slot"])
            assert (
                not m["truncated"] and m["tokens_predicted"] <= demand["req"]["limit"]
            )
            first = next(
                (
                    f
                    for f in x["events"]
                    if f["text"] and f["ids"] and f["kind"] == "visible"
                ),
                None,
            )
            assert first and first["recv_ns"] == x["first_ns"] == x["first_text_ns"]
            assert x["first_reasoning_ns"] is None
            assert all(f["rid"] == x["rid"] for f in x["events"])
            assert x["text"] == "".join(
                f["text"] for f in x["events"] if f["kind"] == "visible"
            )
        else:
            assert not x["verdict"]["ok"]


def primary_stops(root, spec):
    """Count only guard stops inside an attempt of one of the two primary arms."""
    journal = root / "journal.jsonl"
    aborted = {Path(r["interrupted"]).parts[-3:] for r in rows(journal)
               if "interrupted" in r and r.get("reason") == "Pressure"} if journal.exists() else set()
    stopped = []
    for block in spec["plans"]:
        if not block.get("primary"):
            continue
        for arm in (spec["note"]["baseline"], "protect"):
            for path in sorted(output_dir(root, block, arm).glob("attempt-*")):
                if (path / "complete.json").exists():
                    continue
                resource, samples = path / "resource.json", path / "host.jsonl"
                if ((path / "guard-state.json").exists() or path.parts[-3:] in aborted or
                        (resource.exists() and read(resource).get("stress")) or
                        (samples.exists() and any(r.get("stress") for r in rows(samples)))):
                    stopped.append(str(path))
    return stopped


def guard(pairs, criteria, stopped=()):
    ci = {
        k: interval([p[k] for p in pairs])
        for k in ("reduction", "cold_regression", "goodput_loss", "miss_delta")
    }
    new_errors = sum(len(p["new_errors"]) for p in pairs)
    new_stale = sum(len(p["new_stale"]) for p in pairs)
    bad = sum(p["bad_runs"] for p in pairs)
    missing = sum(p["unobserved"] for p in pairs)
    ceiling = zero_bound(len(pairs))
    diagnosis = {
        "point": ci["reduction"]["mean"] is not None
        and ci["reduction"]["mean"] >= criteria["gain_min"],
        "lower": ci["reduction"]["lo"] is not None and ci["reduction"]["lo"] > 0,
        "precision": ci["reduction"]["half"] is not None
        and ci["reduction"]["half"] <= criteria["half_width"],
        "no_new_errors": not new_errors,
        "no_new_stale": not new_stale,
        "complete_healthy": bad == missing == 0 and not stopped,
        "risk": ceiling < criteria["max_bad_block_upper"],
    }
    for key, limit in [
        ("cold_regression", 0.05),
        ("goodput_loss", 0.02),
        ("miss_delta", 0),
    ]:
        diagnosis[key] = (
            ci[key]["hi"] is not None and max(ci[key]["hi"], ci[key]["mean"]) <= limit
        )
    failures = [k for k, v in diagnosis.items() if not v]
    return {
        "ci": ci,
        "zero_harm_block_bound": ceiling,
        "new_errors": new_errors,
        "new_stale": new_stale,
        "bad_runs": bad,
        "missing": missing,
        "checks": diagnosis,
        "failed": failures,
        "result": "PASS"
        if not failures
        else "FAIL"
        if new_errors or new_stale or bad or missing or stopped
        else "NOT ESTABLISHED",
    }


def aggregate(group):
    def average(k):
        v = [x[k] for x in group if x[k] is not None]
        return mean(v) if v else None

    g = {"shape": group[0]["shape"], "arm": group[0]["arm"], "runs": len(group)}
    for k in (
        "n",
        "cold_n",
        "cold_completions",
        "correct",
        "misses",
        "failed",
        "timeouts",
        "rejected",
        "cancelled",
        "starvation",
        "opportunities",
        "changed",
        "aged",
        "joint_pairs",
        "known_model_tokens",
        "unknown_counters",
        "service_s",
        "assignment_ms",
        "errors",
        "scheduled_missing",
    ):
        g[k] = sum(x[k] for x in group)
    for k in (
        "offered",
        "goodput",
        "miss_rate",
        "failed_rate",
        "rejection_rate",
        "completed_s",
        "scheduled_p50",
        "scheduled_p95",
        "scheduled_p99",
        "cold_p95",
        "long_p95",
        "sent_p95",
        "lag_p95",
        "queue_p95",
        "e2e_p95",
        "assign_p95",
        "visible_p95",
    ):
        g[k] = average(k)
    for k in ("rss_mib", "swap_delta_mib", "max_queue_ms", "foreign_engines_max"):
        g[k] = max(x[k] for x in group)
    g["stale"] = sum(x["flags"].get("stale", 0) for x in group)
    if g["correct"] and not g["unknown_counters"]:
        g["seconds_per_correct"] = g["service_s"] / g["correct"]
        g["tokens_per_correct"] = g["known_model_tokens"] / g["correct"]
    return g


def analyse(root: Path, contexts: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    spec = check(root)
    assert (root / "complete.json").exists()
    lock = spec["note"]
    base = lock["baseline"]
    raw, records, comparisons, primary, positions = [], [], [], [], []
    matched = defaultdict(list)
    primaries = defaultdict(list)
    order_summary = Counter()
    for b in spec["plans"]:
        data = read(root / "traces" / f"{b['seed']}.json")
        validate(data)
        by_name = {}
        for order, (arm, cfg) in enumerate(b["order"]):
            trial = done(output_dir(root, b, arm))
            assert trial
            assert_alignment(trial, data, b, cfg)
            item = flatten(arm, order, summarize(trial))
            item["directory"] = str(trial)
            item["trial_hash"] = sha(trial / "arrivals.jsonl")
            raw.append(item)
            if len(b["order"]) > 2:
                matched[b["shape"], arm].append(item)
            if b.get("primary") and arm in (base, "protect"):
                primaries[arm].append(item)
            by_name[arm] = trial
            for x in rows(trial / "arrivals.jsonl"):
                e = x["end"]
                backend = e.get("backend", {})
                records.append(
                    {
                        "shape": b["shape"],
                        "seed": b["seed"],
                        "arm": arm,
                        "rid": x["rid"],
                        "input_n": x["input_n"],
                        "cold": x["cold"],
                        "status": x["status"],
                        "correct": x["verdict"]["ok"],
                        "flags": x["verdict"]["flags"],
                        "requested": e.get("slot_request"),
                        "actual": backend.get("slot"),
                        **metrics(x),
                    }
                )
                if arm == "protect" and e.get("alternatives"):
                    opt = e["alternatives"]
                    cheapest = min(opt, key=lambda u: (u[1], u[0]))
                    positions.append(
                        {
                            "shape": b["shape"],
                            "seed": b["seed"],
                            "rid": x["rid"],
                            "slots": len(opt),
                            "ready": e["n_ready"],
                            "alternatives": opt,
                            "actual": e["slot_request"],
                            "diverted": cheapest[0] != e["slot_request"],
                            "positive_loss": cheapest[2] > 0,
                        }
                    )
        for arm, p in by_name.items():
            if arm == "protect":
                continue
            pair = paired(p, by_name["protect"])
            pair["arm"] = arm
            pair["order"] = (
                "AB"
                if list(by_name).index(arm) < list(by_name).index("protect")
                else "BA"
            )
            comparisons.append(pair)
            if b.get("primary") and arm == base:
                assert pair["order"] == b["pair_order"]
                primary.append(pair)
                order_summary[pair["order"]] += 1
    assert (
        len(primary)
        == lock["criteria"]["pairs"]
        == len(set(p["seed"] for p in primary))
    )
    assert order_summary["AB"] == order_summary["BA"]
    assert len(records) == sum(b["n"] * len(b["order"]) for b in spec["plans"])
    table(out / "per-run.csv", raw)
    table(out / "requests.csv", records)
    table(out / "opportunities.csv", positions)
    table(out / "all-pairs.csv", comparisons)
    table(out / "primary-pairs.csv", primary)
    write(out / "primary-pairs.json", primary)
    summary = [aggregate(v) for v in matched.values()]
    table(out / "matched-loads.csv", summary)
    stopped = primary_stops(root, spec)
    estimates = guard(primary, lock["criteria"], stopped)
    if stopped:
        estimates["primary_guard_stops"] = stopped
    estimates.update(
        baseline=base,
        counts=dict(order_summary),
        pairs=len(primary),
        total_attempts=len(records),
        trials=len(raw),
        criteria=lock["criteria"],
        primary={k: aggregate(v) for k, v in primaries.items()},
        matched=summary,
        interruptions=[
            str(p)
            for p in root.glob("*/*/attempt-*")
            if not (p / "complete.json").exists()
        ],
        peak=max(x["rss_mib"] for x in raw),
        max_swap=max(x["swap_delta_mib"] for x in raw),
        missing_total=sum(x["scheduled_missing"] for x in raw),
        errors_total=sum(x["failed"] for x in raw),
        foreign_count=sum(x["foreign_engines_max"] > 0 for x in raw),
        total_seconds=sum(x["elapsed_s"] for x in raw),
        timeouts=sum(x["timeouts"] for x in raw),
        rejected=sum(x["rejected"] for x in raw),
        deadline_misses=sum(x["misses"] for x in raw),
    )
    write(out / "summary.json", estimates)
    write(out / "contexts.json", context_summary(contexts))
    print(estimates["result"], estimates["failed"], estimates["ci"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("root", "contexts", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    analyse(args.root, args.contexts, args.out)
