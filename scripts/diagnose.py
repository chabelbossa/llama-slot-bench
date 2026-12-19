"""Post-hoc localization of new stale answers. Does not enter the primary statistic."""
from __future__ import annotations

import asyncio
from collections import Counter
from pathlib import Path
from random import Random
import sys

from infer.core import Request, prefix, digest, now
from infer.engine import engine
from infer.evidence import read, rows, record, write, fresh
from scripts.trial import check, done, output_dir


async def diagnose(root, out):
    fresh(out)
    plan=check(root)
    base=plan["note"]["baseline"]
    cases=[]
    for b in plan["plans"]:
        if not b.get("primary"):
            continue
        demand=read(root/"traces"/f'{b["seed"]}.json')
        left,right=[rows(done(output_dir(root,b,name))/"arrivals.jsonl") for name in (base,"protect")]
        for i,(a,p) in enumerate(zip(left,right)):
            if a["verdict"]["ok"] and "stale" in p["verdict"]["flags"]:
                choices={}
                start=i//4*4
                for j,item in enumerate(demand["items"][start:i],start):
                    n=prefix(item["req"]["ids"],demand["items"][i]["req"]["ids"])
                    choices.setdefault(n,j)
                seen=sorted({x["end"]["backend"]["timings"]["cache_n"] for x in (a,p)})
                cases.append({"req":demand["items"][i]["req"],"before":a["text"],"after":p["text"],
                              "donors":[demand["items"][choices[k]]["req"] for k in seen if k in choices],
                              "observed_hits":seen})
    write(out/"targets.json",cases)
    if not cases:
        write(out/"complete.json",{"reason":"no new stale actions"})
        return
    results=[]
    async with engine(out) as (server,watch,proc):
        async def collect(req):
            frames=[]
            async def emit(frame):
                frames.append(frame)
            start=now()
            res=await server.stream(Request.parse(req),0,emit)
            return {"rid":req["rid"],"start":start,"frames":frames,"response":res,
                    "text":"".join(x["text"] for x in frames),"sha":digest(req)}

        trials=[(v, donor, repetition) for v in cases for donor in [None,*v["donors"]] for repetition in range(2)]
        Random(792).shuffle(trials)
        for target,donor,k in trials:
            await server.erase()
            seed=await collect(donor) if donor else None
            actual=await collect(target["req"])
            n=prefix(donor["ids"],target["req"]["ids"]) if donor else 0
            hit=actual["response"]["timings"]["cache_n"]
            obj={"rep":k,"wanted_lcp":n,"actual_cache_n":hit,"donor":seed,"test":actual}
            record(out/"observations.jsonl",obj)
            assert n==hit
            print(actual["rid"],hit,actual["text"],flush=True)
            results.append({"rid":actual["rid"],"hit":hit,"text":actual["text"]})
    write(out/"complete.json",{"results":results,"observational_only":True})


if __name__=="__main__":
    asyncio.run(diagnose(Path(sys.argv[1]),Path(sys.argv[2])))
