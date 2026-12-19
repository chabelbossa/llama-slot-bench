"""Evaluate the frozen context builders, including their failed attempts."""
from collections import Counter, defaultdict
from statistics import mean
from pathlib import Path

from .context import METHODS
from .core import digest, prefix
from .evidence import read, rows, sha, write
from .verdict import Truth, Event, judge


def restore_truth(raw):
    return Truth(raw["target"], {k: Event(**v) for k,v in raw["before"].items()},
                 {k: Event(**v) for k,v in raw["after"].items()}, raw["clarify"], tuple(raw["old"]), raw["peer"])


def context_rows(root):
    root = Path(root)
    manifest = read(root / "complete.json")
    values = []
    sources = manifest.get("sources") or [{"directory": str(root), "kept_cases": manifest["cases"]}]
    for data in sources:
        path = Path(data["directory"]) / "contexts.jsonl"
        # A startup guard can stop a segment before its first row is written.
        if (data["kept_cases"] == 0 and data.get("excluded_rows") == 0
                and "sha" in data and data["sha"] is None and not path.exists()):
            continue
        if data.get("sha") and sha(path) != data["sha"]:
            raise RuntimeError("source changed")
        values.extend(rows(path)[:data["kept_cases"]*8])
    assert len(values) == manifest["rows"]
    return values


def context_summary(root):
    matched = defaultdict(dict)
    for row in context_rows(root):
        key = row["case"]["key"]
        name = row["method"]
        out = row["final"]
        target = restore_truth(row["case"]["truth"])
        assert judge(target, out["answer"], clipped=out["res"]["truncated"])["ok"] == row["verdict"]["ok"]
        assert digest(out["req"]["ids"]) == out["build"]["sha"]
        assert not row["prior"] or row["lcp"] == prefix(row["prior"]["req"]["ids"], out["req"]["ids"])
        assert row["reused"] == row["lcp"]
        assert name not in matched[key]
        matched[key][name] = row
    methods = [*METHODS, "cold1", "cold2", "cold3"]
    assert all(set(m) == set(methods) for m in matched.values())
    assert all(len({m[k]["final"]["build"]["sha"] for k in ("full", "cold1","cold2","cold3")}) == 1 for m in matched.values())
    report = {}
    for name in methods:
        a = [m[name] for m in matched.values()]
        wins = sum(int(x["verdict"]["ok"]) for x in a)
        seconds = sum(x["seconds"] for x in a)
        pp = sum(x["prefill"] for x in a)
        decode = sum(x["decode"] for x in a)
        lost = [x["case"]["key"] for x in a if not x["verdict"]["ok"] and matched[x["case"]["key"]]["full"]["verdict"]["ok"]]
        recovered = [x["case"]["key"] for x in a if x["verdict"]["ok"] and not matched[x["case"]["key"]]["full"]["verdict"]["ok"]]
        groups = defaultdict(list)
        for row in a:
            groups[row["case"]["kind"]].append(row)
        report[name] = {
            "n": len(a), "correct": wins, "accuracy": wins/len(a), "qualifies": wins == len(a),
            "flags": dict(Counter(f for x in a for f in x["verdict"]["flags"])),
            "by_kind": {k: {"correct": sum(x["verdict"]["ok"] for x in items),"n": len(items)}
                        for k, items in groups.items()},
            "lost": lost, "recovered": recovered, "prefill": pp, "decode": decode,
            "model_tokens_per_correct": (pp+decode)/wins if wins else None,
            "service_seconds": seconds, "seconds_per_correct": seconds/wins if wins else None,
            "build_seconds": sum(x["build_seconds"] for x in a),
            "final_ttft_mean_ms": mean(x["final"]["ttft_ms"] for x in a),
            "final_n_mean": mean(x["final"]["build"]["n"] for x in a),
            "final_n_max": max(x["final"]["build"]["n"] for x in a),
            "readback": dict(Counter(v for x in a for v in (x["prior_fields"] or {}).values())),
            "record_overflows": sum(bool(x["final"]["build"].get("record_overflow")) for x in a),
            "reuse_mean": mean(x["reused"] for x in a), "prior_lost_mean": mean(x["lost_prior"] for x in a)}
    return {"methods": report, "cold_disagreements": [k for k,m in matched.items()
              if len({m[x]["final"]["answer"] for x in ("cold1","cold2","cold3")}) > 1],
            "warm_cold_differences": [k for k,m in matched.items()
              if m["full"]["final"]["answer"] != m["cold1"]["final"]["answer"]]}


if __name__ == "__main__":
    import sys
    root = Path(sys.argv[1])
    result = context_summary(root)
    write(root / "summary.json", result)
    for name, data in result["methods"].items():
        print(name, data["correct"], len(data["lost"]),len(data["recovered"]),
              round(data["service_seconds"],2), data["prefill"],data["decode"], data["flags"],data["readback"])
    print(result["cold_disagreements"], result["warm_cold_differences"])
