"""Private local evidence writer. Raw records are append-only within an attempt."""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import platform
import sys
from .core import compact


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def sha(p):
    with Path(p).open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def rows(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n")
    tmp.replace(path)


def record(path, obj):
    with Path(path).open("ab") as stream:
        stream.write(compact(obj) + b"\n")


def command():
    return ["python", "-m", ".".join(Path(sys.argv[0]).with_suffix("").parts[-2:]), *sys.argv[1:]]


def versions():
    return {"utc": utc(), "command": command(), "python": platform.python_version(),
            "files": {str(p): sha(p) for name in ("infer", "scripts")
                      for p in sorted(Path(name).glob("*.py"))}}


def fresh(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "started.json").open("x") as f:
        json.dump(versions(), f, indent=2, sort_keys=True)
        f.write("\n")
    return directory
