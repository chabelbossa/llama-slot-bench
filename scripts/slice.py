"""Optional provenance path. Keep only a small series of relative time gaps."""
from pathlib import Path
import hashlib
import json
import subprocess
import tempfile

REV = "f65ece8f88f53e3d4e86766b565b8bc3f79344b1"
SOURCE = "https://huggingface.co/datasets/harvardMadsys/freeinference_agentic_trace"
FILE = "release/2026-06-07_2026-06-13/processed/requests.parquet"
SHA = "81c8642eed8141a6911d9321be96454d1620acf4d4e36faa50a80c8c59ca80c5"


def download(part):
    subprocess.run(["curl", "-qfsSL", "--proto", "=https", "--max-filesize", "7885194",
                    "--max-time", "600", "-o", str(part), f"{SOURCE}/resolve/{REV}/{FILE}"], check=True)
    if hashlib.sha256(part.read_bytes()).hexdigest() != SHA:
        raise RuntimeError("Unverified file")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=".cache") as temp:
        part = Path(temp, "times.parquet")
        download(part)
        import duckdb
        db = duckdb.connect(config={"threads": 1, "memory_limit": "96MB",
                                     "autoinstall_known_extensions": False, "autoload_known_extensions": False})
        print(db.read_parquet(str(part)).columns, flush=True)
        ts = [r[0] for r in db.execute("SELECT start_ms FROM read_parquet(?) WHERE start_ms IS NOT NULL ORDER BY start_ms LIMIT 129", [str(part)]).fetchall()]
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        assert len(gaps) == 128 and min(gaps) >= 0
        obj = {"credit": "Nixon, Tian, Zheng, Gunawi and Yang (2026), FreeInference Agentic Trace, arXiv:2612.11778",
               "license": "https://creativecommons.org/licenses/by/4.0/", "source": SOURCE, "rev": REV,
               "file": FILE, "sha256": SHA, "change": "Sorted first 129 non-null starts, kept 128 gaps only.",
               "gaps_ms": gaps}
        Path("fixtures/gaps.json").write_text(json.dumps(obj, indent=2) + "\n")
        print(len(gaps), min(gaps), max(gaps))
