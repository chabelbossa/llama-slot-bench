"""Immutable manifests and safe block resumption for the live comparison."""
from __future__ import annotations

import asyncio
from dataclasses import asdict, replace
from pathlib import Path
import random
import sys

from infer.cases import DEV, HELD
from infer.core import digest, now
from infer.engine import engine, Pressure
from infer.evidence import read, write, sha, utc, versions, record, rows
from infer.host import snapshot, stop_reason
from infer.measure import evaluate, one_run
from infer.policy import Config, MODES
from infer.stats import summarize
from infer.traffic import trace, validate

BASES = ("native", "affinity", "short", "fair", "zero", "joint")
CORE = ["context","core","cases","engine","host","llama","policy","service","transport","traffic","measure","verdict","stats"]


def signature():
    return {p:sha(p) for p in [*(f"infer/{x}.py" for x in CORE),"fixtures/gaps.json","scripts/trial.py"]}


def configs(fit, ram):
    common = Config(intercept=fit["intercept"], slope=fit["slope"], ram=ram, restored=fit["restored"],
                    gather_ms=3, wait_ms=6000, hard_ms=800, stream_ms=6000, weight=1.0)
    return {m: asdict(replace(common,mode=m,ram=0 if m=="off" else ram)) for m in MODES}


def tune_plan(fit):
    # Two cache budgets per arm. Lambda is chosen by the dev matching exercise.
    plans = []
    for i, shape in enumerate(("burst","sustained")):
        entries = []
        for ram in (0,24):
            for name,cfg in configs(fit,ram).items():
                if name!="off":
                    entries.append([f"{name}-{ram}",cfg])
        random.Random(501+i).shuffle(entries)
        plans.append({"seed":1400+i,"n":12,"shape":shape,"split":DEV, "order":entries})
    return plans


def output_dir(root, block, name):
    return root / f'{block["shape"]}-{block["seed"]}' / name


def manifest(root, plans, size, note):
    root.mkdir(parents=True, exist_ok=True)
    if (root/"manifest.json").exists():
        raise FileExistsError("resume instead of replacing a manifest")
    x={"plans":plans,"size":size,"note":note,"signature":signature(),"versions":versions()}
    write(root/"manifest.json",x)
    (root/"manifest.sha256").write_text(sha(root/"manifest.json")+"\n")


def check(root):
    data = read(root/"manifest.json")
    if sha(root/"manifest.json")!=(root/"manifest.sha256").read_text().strip():
        raise ValueError("manifest hash changed")
    # The bundled manifest records the driver used for measurement. Check
    # the public resume driver separately, leaving every other hash intact.
    expected = dict(data["signature"])
    lock = read("study/release-lock.json")
    if sha(root/"manifest.json") == lock["measured_manifest"]:
        expected["scripts/trial.py"] = lock["release_driver"]
        expected["infer/engine.py"] = lock["release_engine"]
    if expected != signature():
        raise ValueError("live code changed, create a versioned experiment")
    return data


def done(root):
    if not root.exists():
        return None
    path = root/"accepted.json"
    if not path.exists():
        return None
    info = read(path)
    trial = root/info["attempt"]
    if list(root.glob("attempt-*/complete.json")) != [trial/"complete.json"]:
        raise RuntimeError("accepted attempt missing or conflicting completed attempts")
    if (trial / "guard-state.json").exists():
        raise RuntimeError("unsealed resource monitor")
    if sha(trial/"arrivals.jsonl") != info["sha"]:
        raise RuntimeError("attempt changed")
    return trial


def recover_completed(folder, demand, cfg):
    """An interrupted commit of the acceptance marker must never repeat a run."""
    completed = list(folder.glob("attempt-*/complete.json"))
    if not completed:
        return None
    if len(completed) != 1:
        raise RuntimeError("conflicting completed attempts")
    trial = completed[0].parent
    if (trial / "guard-state.json").exists():
        raise RuntimeError("unsealed resource monitor")
    info = read(completed[0])
    plan = read(trial / "plan.json")
    expected = {k: demand[k] for k in ("seed", "shape", "trace_sha", "horizon_ns")}
    expected.update(cfg=cfg, n=len(demand["items"]))
    if (any(info[k] != val or plan[k] != val for k, val in expected.items())
            or info["start_utc"] != plan["start_utc"] or info["stress"]):
        raise RuntimeError("completed attempt disagrees with plan or guard")
    packets = rows(trial / "received.jsonl")
    by_id = {row["rid"]: row for row in packets}
    if len(by_id) != len(packets) or len(packets) != info["n"]:
        raise RuntimeError("incomplete or duplicate receipts")
    ordered = [by_id[item["req"]["rid"]] for item in demand["items"]]
    if any(row["scheduled_ns"] != info["target_ns"] + item["at_ns"]
           for item, row in zip(demand["items"], ordered)):
        raise RuntimeError("completed attempt schedule changed")
    if rows(trial / "arrivals.jsonl") != evaluate(demand["items"], ordered):
        raise RuntimeError("completed attempt receipts disagree")
    host = rows(trial / "host.jsonl")
    if not host or any(r.get("stress") for r in host):
        raise RuntimeError("missing or unhealthy guard samples")
    summary = summarize(trial)
    existing = trial / "metrics.json"
    if existing.exists() and read(existing) != summary:
        raise RuntimeError("completed attempt metrics changed")
    if not existing.exists():
        write(existing, summary)
    write(folder / "accepted.json", {"attempt": trial.name, "sha": sha(trial / "arrivals.jsonl")})
    return trial


async def compile_inputs(root, data):
    todo = [b for b in data["plans"] if not (root/"traces"/f'{b["seed"]}.json').exists()]
    if not todo:
        return
    version = 1+len(list(root.glob("compile-*")))
    async with engine(root/f"compile-{version}") as (server,watch,proc):
        for b in todo:
            demand = await trace(server,b["shape"],b["split"],b["seed"],b["n"],
                                 data["size"]["capacity"],data["size"]["spacing"])
            write(root/"traces"/f'{b["seed"]}.json',demand)
            watch.check()


async def run(root, max_trials=None):
    data = check(root)
    if (root/"complete.json").exists():
        print("Complete", root, flush=True)
        return
    await compile_inputs(root, data)
    log=root/"journal.jsonl"
    base=snapshot()["swap_mib"]
    count=0
    for b in data["plans"]:
        demand = read(root/"traces"/f'{b["seed"]}.json')
        validate(demand)
        for name, raw in b["order"]:
            folder = output_dir(root,b,name)
            if done(folder):
                continue
            recovered = recover_completed(folder, demand, raw)
            if recovered:
                record(log, {"utc":utc(), "accepted":str(recovered), "recovered":True})
                continue
            health = snapshot()
            issue = stop_reason(health,base)
            if issue:
                record(log,{"utc":utc(),"issue":issue,"host":health})
                raise Pressure("preflight "+issue)
            cfg = Config(**raw)
            trial = folder/f"attempt-{1+len(list(folder.glob('attempt-*')))}"
            record(log,{"utc":utc(),"begin":str(trial),"host":health})
            print(utc(), "BEGIN", trial,flush=True)
            try:
                await one_run(trial,demand,cfg,base_swap=base)
            except BaseException as exc:
                record(log,{"utc":utc(),"interrupted":str(trial),"reason":type(exc).__name__})
                raise
            summary=summarize(trial)
            write(trial/"metrics.json",summary)
            write(folder/"accepted.json",{"attempt":trial.name,"sha":sha(trial/"arrivals.jsonl")})
            record(log,{"utc":utc(),"accepted":str(trial),"seconds":summary["elapsed_s"]})
            print("p95",summary["dist"]["scheduled"]["p95"],"ok",summary["correct"],
                  "fail",summary["failed"],"divert",summary["changed"],"joint",summary["joint_pairs"],
                  "rss",summary["rss_mib"],flush=True)
            count+=1
            if max_trials and count>=max_trials:
                return
    write(root/"complete.json",{"utc":utc(), "trials":sum(len(b["order"]) for b in data["plans"])})


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("phase",choices=["tune","resume"])
    p.add_argument("root",type=Path)
    p.add_argument("--limit",type=int)
    a=p.parse_args()
    if a.phase=="tune":
        manifest(a.root, tune_plan(read(a.root.parent/"calibration.json")),read(a.root.parent/"size/size.json"),
                 "Choose fastest arithmetic mean p95 among arms with complete counters, no service failure, no starvation or stress and >=90% of native correct count. Lowest p95 per arm across cache profiles. Keep zero at proposed RAM in addition if necessary. Lambda 1 from the 2x2 development cost exercise. Cold and goodput thresholds are acceptance guards.")
    asyncio.run(run(a.root,a.limit))
