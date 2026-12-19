"""Choose competitors on development, lock targets before evaluating held-out seeds."""
from __future__ import annotations

from math import ceil
from pathlib import Path
from random import Random
from statistics import mean, stdev
import argparse

from infer.evidence import read, write, sha, utc
from infer.stats import summarize, paired, DEADLINE_MS, DRAWS, BOOTSTRAP_SEED
from scripts.trial import BASES, check, output_dir, done, manifest

PILOT_SEEDS = (1511,1512,1513,1514)
PRIMARY_FIRST = 40101
RANDOM_SEED = 821709


def chosen(tune):
    data = check(tune)
    if not (tune/"complete.json").exists():
        raise ValueError("finish tuning first")
    candidate = {}
    for b in data["plans"]:
        for name,cfg in b["order"]:
            s = summarize(done(output_dir(tune,b,name)))
            c = candidate.setdefault(name, {"cfg":cfg, "p95":[],"correct":0,"healthy":True})
            c["p95"].append(s["dist"]["scheduled"]["p95"])
            c["correct"] += s["correct"]
            c["healthy"] &= not (s["failed"] or s["unknown_counters"] or s["starvation"] or s["stress"])
    native_success = max(v["correct"] for k,v in candidate.items() if k.startswith("native-"))
    for c in candidate.values():
        c["p95_mean"] = mean(c["p95"])
        c["eligible"] = c["healthy"] and c["correct"] >= native_success*.9
    def rank(k):
        v=candidate[k]
        return (not v["eligible"],v["p95_mean"],-v["correct"],k)
    winners = {m:min([k for k in candidate if k.startswith(m+"-")],key=rank)
               for m in [*BASES, "protect"]}
    strongest = min([winners[m] for m in BASES],key=rank)
    if not candidate[strongest]["eligible"]:
        raise ValueError("no eligible control")
    arms = {m:candidate[k]["cfg"] for m,k in winners.items()}
    # The causal ablation keeps the proposed cache profile and code path.
    if arms["zero"]["ram"]!=arms["protect"]["ram"]:
        arms["zero_tuned"] = arms["zero"]
    arms["zero"] = {**arms["protect"], "mode":"zero"}
    baseline = strongest.split("-")[0]
    if baseline=="zero" and "zero_tuned" in arms:
        baseline = "zero_tuned"
    arms["off"] = {**arms["native"],"mode":"off","ram":0}
    return {"candidate":candidate,"winners":winners,"baseline":baseline,"arms":arms,
            "rationale":data["note"],"design_sha":sha("scripts/design.py")}


def pair_order(seeds, baseline, arms, rng):
    order = [True,False]*(len(seeds)//2)
    rng.shuffle(order)
    for seed, orient in zip(seeds,order):
        names = [baseline,"protect"]
        if not orient:
            names.reverse()
        yield {"seed":seed,"n":20,"shape":"burst","order":[[k,arms[k]] for k in names],
               "pair_order":"AB" if orient else "BA"}


def pilot(parent):
    root = parent/"pilot"
    selection = chosen(parent/"tune")
    design = list(pair_order(PILOT_SEEDS,selection["baseline"],selection["arms"],Random(RANDOM_SEED)))
    for b in design:
        b["split"]="dev"
    selection["target_half_width"]=0.08
    selection["min_pairs"]=14
    selection["max_pairs"]=24
    selection["primary_shape"]="burst"
    selection["primary_reason"]="Paired arrivals with two idle slots can change the chosen slot. Sustained backlog often leaves one."
    manifest(root,design,read(parent/"size/size.json"),selection)
    print("Baseline",selection["baseline"],"arms",selection["winners"])


def freeze(parent):
    root = parent/"pilot"
    if not (root/"complete.json").exists():
        raise ValueError("missing pilot")
    m = check(root)
    spec = m["note"]
    if spec["design_sha"]!=sha("scripts/design.py"):
        raise ValueError("sizing plan drift")
    arms = spec["arms"]
    base=spec["baseline"]
    pilot_pairs = [paired(done(output_dir(root,b,base)),done(output_dir(root,b,"protect"))) for b in m["plans"]]
    s=stdev(p["reduction"] for p in pilot_pairs)
    required=ceil((1.96*s/spec["target_half_width"])**2)
    pairs=min(spec["max_pairs"],max(spec["min_pairs"],2*ceil(required/2)))
    rng=Random(RANDOM_SEED+1)
    primary=list(pair_order(list(range(PRIMARY_FIRST,PRIMARY_FIRST+pairs)),base,arms,rng))
    # Counterbalance the two profiles of the strongest baseline and the candidate.
    for i,b in enumerate(primary):
        b.update(split="held",primary=True)
        if i<2:
            others=[k for k in arms if k not in ("protect",base)]
            rng.shuffle(others)
            b["order"] += [[k,arms[k]] for k in others]
    support=[]
    for j,shape in enumerate(("sustained","cold","disjoint","light")):
        names = [k for k in arms if k!="off"]
        rng.shuffle(names)
        for i in range(2):
            order = names if i==0 else names[::-1]
            support.append({"seed":52000+10*j+i,"n":20 if shape in ("sustained","cold") else 12,
                            "split":"held","shape":shape,"primary":False,
                            "order":[[name,arms[name]] for name in order]})
    criteria = {"gain_min":.10,"gain_lo_exclusive":0,"half_width":spec["target_half_width"],
                "goodput_loss_hi":.02,"cold_regression_hi":.05,"miss_delta_hi":0,
                "new_error_max":0,"new_stale_max":0,"starvation_max":0,"memory_mib":1024,
                "max_swap_growth_mib":64,"max_bad_block_upper":.20,"queue_limit_ms":6000,
                "deadline_ms":DEADLINE_MS,"pairs":pairs,"bootstrap":DRAWS,"seed":BOOTSTRAP_SEED,
                "ci":"nearest-rank 2.5% and 97.5% percentiles of means of resampled seed pairs",
                "latency":"nearest rank scheduled to first received nonempty token with token ID. Missing is a miss and veto.",
                "guard":"One-sided 95% binomial upper per independent primary block for any observed zero harm. Relative guardrails use two-sided upper CI and point. Missing or zero denominators inconclusive.",
                "stop":"No stopping for efficacy. Abort on stress, preserve incomplete attempts and restart only interrupted trials. No replacement for failures or missing arrivals in completed runs.",
                "primary":"mean of 1 - protect.p95/control.p95 over precommitted independent burst seeds",
                "support":"other loads exploratory. 12 arrivals means nearest-rank p95=p99=max. Compare arms only within a matched trace."}
    note={**spec,"pilot_pairs":pilot_pairs,"sizing_sd":s,"approx_required":required,
          "criteria":criteria,"stamp":utc(),"pilot_sha":sha(root/"manifest.json")}
    manifest(parent/"held",primary+support,m["size"],note)
    print("Locked",note["stamp"],"baseline",base,"pairs",pairs,"pilot_sd",s,flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("phase", choices=["pilot","freeze"])
    p.add_argument("parent", type=Path)
    args=p.parse_args()
    (pilot if args.phase=="pilot" else freeze)(args.parent)
