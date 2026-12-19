"""Independent calculation from normalized wire events. Standard library only."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from math import ceil, fsum, isclose
from pathlib import Path
from random import Random

ARMS = ("native", "protect")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(x):
    body = json.dumps(
        x, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return sha256(body.encode()).hexdigest()


def percentile(xs, p):
    return sorted(xs)[ceil(len(xs) * p) - 1]


def paired_interval(gains, criteria):
    rng = Random(criteria["seed"])
    n = len(gains)
    mean = fsum(gains) / n
    samples = sorted(
        fsum(gains[int(rng.random() * n)] for _ in range(n)) / n
        for _ in range(criteria["bootstrap"])
    )
    return dict(mean=mean, lo=percentile(samples, 0.025), hi=percentile(samples, 0.975))


def index(rows, key):
    out = {}
    for row in rows:
        k = key(row)
        require(k not in out, f"duplicate {k}")
        out[k] = row
    return out


def target(truth):
    event = truth["target"]
    state = truth["after"][event]
    if truth["clarify"]:
        return "ASK"
    if not state["active"]:
        return "DROP " + event
    return f"{event} {state['day']} {state['room']}"


def measure(item, row):
    rid = item["req"]["rid"]
    require(
        row["rid"] == rid and digest(item["req"]) == row["request_sha"] == item["hash"],
        f"{rid} input mismatch",
    )
    require(
        row["status"] == "ok"
        and not row["cancelled"]
        and not row["truncated"]
        and row["stop_type"] == "eos",
        f"{rid} incomplete",
    )
    require(row["scheduled_ns"] == item["at_ns"], f"{rid} schedule mismatch")
    require(
        row["prompt_n"] > 0
        and row["cache_n"] >= 0
        and row["prompt_n"] + row["cache_n"] == len(item["req"]["ids"]) == item["n"],
        f"{rid} invalid token counts",
    )
    require(
        row["slot"] in (0, 1)
        and row["slot_request"] == (-1 if row["arm"] == "native" else row["slot"]),
        f"{rid} slot mismatch",
    )
    events = row["events"]
    times = [row[k] for k in ("scheduled_ns", "send_ns", "enqueue_ns", "dispatch_ns")]
    times.extend(e["recv_ns"] for e in events)
    times.append(row["finish_ns"])
    require(times == sorted(times), f"{rid} clock order")
    first = next(
        (
            f["recv_ns"]
            for f in events
            if f["text"] and f["ids"] and f["kind"] in ("visible", "reasoning")
        ),
        None,
    )
    require(first is not None, f"{rid} missing token")
    text = "".join(e["text"] for e in events if e["kind"] == "visible").strip()
    return first - item["at_ns"], text


def stale(text, truth):
    key = truth["target"]
    state = truth["after"][key]
    if not text.startswith(key + " ") or text == target(truth):
        return False
    if not state["active"]:
        return True
    return any(
        v in truth["old"] and v not in (state["day"], state["room"])
        for v in text.split()[1:]
    )


def verify(study, results, show=None):
    raw = (study / "manifest.json").read_bytes()
    require(
        sha256(raw).hexdigest() == (study / "manifest.sha256").read_text().strip(),
        "manifest changed",
    )
    plan = json.loads(raw)
    criteria = plan["note"]["criteria"]
    blocks = [b for b in plan["plans"] if b.get("primary")]
    require(
        plan["note"]["baseline"] == "native" and len(blocks) == criteria["pairs"] == 14,
        "unexpected comparison",
    )
    compare = index(read(results / "primary-pairs.json"), lambda r: r["seed"])
    with (results / "primary-pairs.csv").open(encoding="utf-8", newline="") as f:
        published = index(csv.DictReader(f), lambda r: int(r["seed"]))
    require(
        len(compare) == len(blocks) and published.keys() == compare.keys(), "pair count"
    )
    with (study / "receipts.jsonl").open(encoding="utf-8") as f:
        receipts = index(map(json.loads, f), lambda r: (r["seed"], r["arm"], r["rid"]))
    with (results / "tail-ranks.csv").open(encoding="utf-8") as f:
        ranks = index(csv.DictReader(f), lambda r: (int(r["seed"]), r["arm"]))
    require(len(ranks) == 2 * len(blocks), "wrong number of rank observations")
    gains, prefill, correct = [], Counter(), Counter()
    changed = cold = regressions = stale_count = recoveries = different = 0
    found = False
    for block in blocks:
        seed = block["seed"]
        trace = read(study / "traces" / f"{seed}.json")
        expected = trace.pop("trace_sha")
        require(
            digest(trace) == expected and trace["seed"] == seed,
            f"{seed} trace mismatch",
        )
        items = index(trace["items"], lambda x: x["req"]["rid"])
        require(len(items) == block["n"] == 20, f"{seed} incomplete demand")
        pair = compare.pop(seed)
        p95, answers = {}, {}
        for arm, letter in zip(ARMS, "AB"):
            latencies = []
            answers[arm] = {}
            for rid, item in items.items():
                row = receipts.pop((seed, arm, rid))
                ns, text = measure(item, row)
                latencies.append((ns, rid))
                answers[arm][rid] = text
                prefill[arm] += row["prompt_n"]
                options = row["alternatives"]
                if arm == "protect" and len(options) > 1:
                    cheapest = min(options, key=lambda v: (v[1], v[0]))
                    changed += int(row["slot_request"] != cheapest[0])
                if rid == show:
                    found = True
                    print(
                        arm,
                        rid,
                        item["role"],
                        f"{ns / 1e6:.3f} ms",
                        "cache",
                        row["cache_n"],
                        "prefill",
                        row["prompt_n"],
                        "expected",
                        target(item["case"]["truth"]),
                        "got",
                        text,
                    )
            ns, rid = percentile(latencies, 0.95)
            rank = ranks[seed, arm]
            require(
                rid == rank["rid"]
                and ns / 1e6 == pair[letter] == float(rank["scheduled_ms"])
                and ns / 1e6 == float(published[seed][letter])
                and str(items[rid]["cold"]) == rank["cold"],
                f"{seed} {arm} p95 mismatch",
            )
            cold += int(items[rid]["cold"])
            p95[arm] = ns
            n = sum(
                answers[arm][k] == target(d["case"]["truth"]) for k, d in items.items()
            )
            require(n == pair["correct_" + letter], f"{seed} {arm} answer mismatch")
            correct[arm] += n
        errors, newly_stale = [], []
        for rid, item in items.items():
            a, b = (answers[k][rid] for k in ARMS)
            goal = target(item["case"]["truth"])
            different += int(a != b)
            if a == goal and b != goal:
                errors.append(rid)
            truth = item["case"]["truth"]
            if stale(b, truth) and not stale(a, truth):
                newly_stale.append(rid)
            recoveries += int(a != goal and b == goal)
        require(sorted(errors) == sorted(pair["new_errors"]), f"{seed} regressions")
        require(
            sorted(newly_stale) == sorted(pair["new_stale"]), f"{seed} stale actions"
        )
        stale_count += len(newly_stale)
        regressions += len(errors)
        gain = 1 - p95["protect"] / p95["native"]
        for record in (pair, published[seed]):
            require(
                isclose(gain, float(record["reduction"]), rel_tol=0, abs_tol=1e-12),
                f"{seed} reduction mismatch",
            )
        gains.append(gain)
    require(not receipts and not compare, "unexpected observations")
    require(show is None or found, "unknown primary request")
    stats = paired_interval(gains, criteria)
    summary = read(results / "summary.json")
    info = read(results / "mechanism.json")
    for name, value in stats.items():
        require(
            isclose(value, summary["ci"]["reduction"][name], rel_tol=0, abs_tol=1e-12),
            f"interval mismatch at {name}",
        )
    require(
        (cold, different, changed, regressions)
        == (
            info["cold_rank"],
            info["different"],
            summary["primary"]["protect"]["changed"],
            summary["new_errors"],
        ),
        "mechanism or regression mismatch",
    )
    require(stale_count == summary["new_stale"], "stale count")
    if (
        regressions > criteria["new_error_max"]
        or stale_count > criteria["new_stale_max"]
    ):
        require(summary["result"] == "FAIL", "decision contradicts action veto")
    for arm in ARMS:
        require(
            prefill[arm] == info["arms"][arm]["prompt_n"]
            and correct[arm] == summary["primary"][arm]["correct"],
            f"{arm} totals",
        )
    print(
        f"{len(gains)} burst pairs | {sum(b['n'] for b in blocks) * 2} receipts | "
        f"{cold}/{len(ranks)} cold at p95 | {changed} diversions"
    )
    print(
        f"Prefill {prefill['native']:,} -> {prefill['protect']:,} | "
        f"correct {correct['native']} -> {correct['protect']} | "
        f"{different} outputs changed, correct to wrong {regressions}, wrong to correct {recoveries}, newly stale {stale_count}"
    )
    print(
        f"Paired p95 reduction {stats['mean']:+.2%} | 95% interval "
        f"[{stats['lo']:+.2%}, {stats['hi']:+.2%}]"
    )
    print("Audit passed. Recorded engineering decision:", summary["result"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show", help="compare both outputs, e.g. r40104.14")
    args = parser.parse_args()
    verify(Path("study"), Path("results"), args.show)
