"""Use development requests only, and directly observed tool times."""
from __future__ import annotations
from pathlib import Path
from statistics import median
import sys
from infer.evidence import read, rows, sha, write, utc
from infer.core import digest


def fit(dev, probe):
    values = []
    for row in rows(dev/"contexts.jsonl"):
        if not row["case"]["key"].startswith("dev-"):
            raise ValueError("no holdout labels")
        for el in (row["prior"], row["final"]):
            if el:
                values.append((el["res"]["timings"]["prompt_n"], (el["first"]-el["dispatch"])/1e6))
    slopes = [(y2-y)/(x2-x) for x,y in values for x2,y2 in values if x2-x>=32]
    slope = median(slopes)
    intercept = max(1,median(y - slope*x for x,y in values))
    fast = read(probe/"ram24/timing.json")
    slow = read(probe/"ram0/timing.json")
    delta = fast["back"] - fast["resident"]
    saved = slow["back"] - fast["back"]
    return {"intercept":round(intercept,6), "slope":round(slope,6), "n":len(values),
            "fit":"median pair slopes, dx >=32. Median residual intercept",
            "mae_ms":round(sum(abs(y-slope*x-intercept) for x,y in values)/len(values), 3),
            "restored":delta<=5 and saved>=20, "restore_delta_ms":delta, "saved_ms":saved,
            "data_sha":sha(dev/"contexts.jsonl"),"probe_sha":sha(probe/"ram24/probe.jsonl"),
            "utc":utc()}


if __name__ == "__main__":
    result = fit(Path(sys.argv[1]),Path(sys.argv[2]))
    write(sys.argv[3],result)
    print(result)
