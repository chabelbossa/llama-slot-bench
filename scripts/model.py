"""Fetch only the public model at the recorded revision. No credentials."""
import hashlib
from pathlib import Path
import subprocess

SHA = "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db"
REV = "9217f5db79a29953eb74d5343926648285ec7e67"
MODEL = Path("models/qwen2.5-0.5b-instruct-q4_k_m.gguf")
URL = f"https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/{REV}/{MODEL.name}"
SIZE = 491400032


def verify(path=MODEL):
    if path.stat().st_size != SIZE:
        raise RuntimeError("model size differs")
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != SHA:
            raise RuntimeError("model hash differs")


def fetch():
    MODEL.parent.mkdir(exist_ok=True)
    if not MODEL.exists():
        part = MODEL.with_suffix(".part")
        if part.exists() and part.stat().st_size == SIZE:
            verify(part)
            part.rename(MODEL)
            print(SHA, MODEL)
            return
        subprocess.run(["curl", "-qfsSL", "--proto", "=https", "--max-filesize", str(SIZE),
                        "--max-time", "6000", "--retry", "2", "-C", "-", "-o", str(part), URL], check=True)
        verify(part)
        part.rename(MODEL)
    verify()
    print(SHA, MODEL)


if __name__ == "__main__":
    fetch()
