"""Size development traffic from an open-loop flood. No held-out data."""
from pathlib import Path
from statistics import median
import asyncio
import sys

from infer.cases import DEV
from infer.engine import engine
from infer.evidence import fresh, read, rows, write
from infer.measure import one_run
from infer.policy import Config
from infer.traffic import trace


async def size(out, calibration):
    fresh(out)
    fit = read(calibration)
    cfg = Config("native", slope=fit["slope"], intercept=fit["intercept"], ram=24, restored=fit["restored"])
    values = []
    async with engine(out/"compiler") as (server, watch, proc):
        for seed in (1301,1302):
            data = await trace(server, "flood", DEV, seed, 12, 1, 1)
            write(out/f"trace-{seed}.json",data)
            print(seed, [(r["role"], r["n"], r["input_max_lcp"]) for r in data["items"]],flush=True)
    for seed in (1301,1302):
        root = out/str(seed)
        data = read(out/f"trace-{seed}.json")
        info = await one_run(root,data,cfg)
        a = rows(root/"arrivals.jsonl")
        if any(r["status"]!="ok" for r in a):
            raise ValueError("capacity control did not drain")
        values.append(12e9/info["first_to_finish_ns"])
        print(seed, values[-1],sum(r["verdict"]["ok"] for r in a), [r["end"]["backend"]["timings"]["prompt_n"] for r in a],flush=True)
    rate = median(values)
    # Give each scheduled pair enough time to drain except during long stalls.
    spacing = round(2.6/rate,4)
    write(out/"size.json",{"sample_rates":values,"capacity":rate,"spacing":spacing})


if __name__=="__main__":
    asyncio.run(size(Path(sys.argv[1]),sys.argv[2]))
