"""Full local reproduction. Resume by path. Existing complete stages are immutable."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

from infer.context_report import context_rows
from infer.core import compact
from infer.engine import check_engine
from infer.evidence import read, record, sha, utc, write
from infer.traffic import validate
from infer.host import snapshot, stop_reason
from scripts.trial import check


def launch(root, *args, exe=sys.executable):
    command = [exe, "-B", "-m", *map(str, args)]
    print("RUN", " ".join(["python", "-B", "-m", *map(str, args)]), flush=True)
    record(
        root / "commands.jsonl",
        {"started": utc(), "args": command[1:], "python": Path(exe).parent.parent.name},
    )
    subprocess.run(command, check=True)
    record(root / "commands.jsonl", {"ended": utc(), "module": args[0]})


def claim(root, retune):
    root = root.resolve()
    if Path("runs").is_symlink():
        raise ValueError("runs cannot be a symlink")
    base = Path("runs").resolve()
    if root.parent != base or not root.name.startswith("repro-") or not root.name[6:]:
        raise ValueError(
            "Choose a private new directory directly under runs named repro-<name>"
        )
    options = {
        "mode": "retune" if retune else "frozen",
        "original": sha("study/manifest.json"),
        "driver_lock": sha("study/release-lock.json"),
    }
    marker = root / "reproduction.json"
    if not marker.exists():
        root.mkdir(parents=True, exist_ok=False)
        write(marker, options)
    elif read(marker) != options:
        raise ValueError("reproduction mode or source changed")
    return root.relative_to(Path.cwd())


def segment(root, name, *args):
    folders = sorted(root.glob(name + "-part-*"))
    if folders and (folders[-1] / "complete.json").exists():
        return folders[-1]
    folder = root / f"{name}-part-{len(folders) + 1:03}"
    resume = ["--resume", *folders] if folders else []
    launch(root, "scripts.contexts", folder, *args, *resume)
    return folder


def calibration_inputs(root, dev):
    """Expose only a complete set of retained blocks to development calibration."""
    merged = root / "dev-merged"
    merged.mkdir(exist_ok=True)
    target = merged / "contexts.jsonl"
    contents = b"".join(compact(row) + b"\n" for row in context_rows(dev))
    if not contents:
        raise ValueError("empty calibration data")
    if target.exists():
        if target.read_bytes() != contents:
            raise ValueError("calibration inputs differ from retained blocks")
    else:
        tmp = target.with_suffix(".partial")
        tmp.write_bytes(contents)
        tmp.replace(target)
    return merged


def verify_inputs(plan):
    lock = read("docs/context-lock.json")
    for path, expected in lock["sha256"].items():
        if sha(path) != expected:
            raise RuntimeError("context source changed: " + path)
    if read("study/release-lock.json")["measured_manifest"] != sha("study/manifest.json"):
        raise RuntimeError("measured manifest changed")
    if plan["note"]["design_sha"] != sha("scripts/design.py"):
        raise RuntimeError("design source changed")
    if plan["note"]["arms"] != read("fixtures/profiles.json"):
        raise RuntimeError("CLI profiles and measured configurations disagree")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--retune", action="store_true")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--no-pdf", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if sys.version_info[:3] != (3, 14, 7):
        raise ValueError("measured live environment was Python 3.14.7")
    check_engine()
    if not args.no_pdf and not Path(".aux/bin/python").exists():
        raise ValueError("missing optional report environment. Use ./setup or --no-pdf")
    health = snapshot()
    print("Live preflight", health, flush=True)
    problem = stop_reason(health, health["swap_mib"])
    if problem:
        raise RuntimeError("preflight " + problem)
    frozen_source = Path("study")
    plan = check(frozen_source)
    for block in plan["plans"]:
        trace = read(frozen_source / "traces" / f"{block['seed']}.json")
        validate(trace)
        if (trace["seed"], trace["shape"], len(trace["items"])) != (
            block["seed"],
            block["shape"],
            block["n"],
        ):
            raise RuntimeError("trace and experiment plan disagree")
    verify_inputs(plan)
    if args.check_only:
        print("Ready. No server started.")
        return
    root = claim(args.directory, args.retune)
    if (root / "complete.json").exists():
        print("Already complete", root)
        return
    # Keep failed controls rather than appending to a previous JSON Lines file.
    probes = sorted(root.glob("probe-*"))
    if (
        not probes
        or not (probes[-1] / "ram24/timing.json").exists()
        or not (probes[-1] / "ram24/resource.json").exists()
        or read(probes[-1] / "ram24/resource.json").get("stress")
    ):
        probe = root / f"probe-{len(probes) + 1:03}"
        launch(root, "scripts.probe", probe)
    else:
        probe = probes[-1]
    if args.retune:
        dev = segment(root, "dev", "--split", "dev", "--base", "201", "--groups", "1")
        merged = calibration_inputs(root, dev)
        if not (root / "calibration.json").exists():
            launch(root, "scripts.calibrate", merged, probe, root / "calibration.json")
    held = segment(
        root, "context", "--split", "held", "--base", "7310", "--groups", "4"
    )
    if args.retune:
        if not (root / "size/size.json").exists():
            if (root / "size").exists():
                (root / "size").rename(
                    root / f"size-aborted-{len(list(root.glob('size-aborted-*'))) + 1}"
                )
            launch(root, "scripts.size", root / "size", root / "calibration.json")
        for stage in ("tune", "pilot", "held"):
            folder = root / stage
            if (folder / "complete.json").exists():
                continue
            if not (folder / "manifest.json").exists():
                if stage == "tune":
                    launch(root, "scripts.trial", "tune", folder)
                    continue
                launch(
                    root,
                    "scripts.design",
                    "pilot" if stage == "pilot" else "freeze",
                    root,
                )
            launch(root, "scripts.trial", "resume", folder)
    else:
        frozen = root / "held"
        frozen.mkdir(exist_ok=True)
        for f in ("manifest.json", "manifest.sha256"):
            src = Path("study", f)
            if (frozen / f).exists() and sha(src) != sha(frozen / f):
                raise RuntimeError("target manifest differs")
            if not (frozen / f).exists():
                shutil.copyfile(src, frozen / f)
        for src in Path("study/traces").glob("*.json"):
            target = frozen / "traces" / src.name
            target.parent.mkdir(exist_ok=True)
            if target.exists() and sha(src) != sha(target):
                raise RuntimeError("target trace differs")
            if not target.exists():
                shutil.copyfile(src, target)
        launch(root, "scripts.trial", "resume", frozen)
    out = root / "results"
    launch(root, "scripts.analyse", root / "held", held, out)
    launch(
        root,
        "scripts.independent",
        root / "held",
        "--report",
        out,
        "--output",
        out / "independent.json",
    )
    launch(root, "scripts.mechanism", root / "held", out)
    launch(root, "scripts.robustness", root / "held", held, out)
    launch(root, "scripts.figures", out)
    if not args.no_pdf:
        launch(root, "scripts.report", out, root / "held", probe, exe=".aux/bin/python")
    write(
        root / "complete.json",
        {
            "utc": utc(),
            "contexts": str(held),
            "result": read(out / "summary.json")["result"],
        },
    )


if __name__ == "__main__":
    main()
