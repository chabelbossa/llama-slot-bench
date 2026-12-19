"""Own one short-lived CPU llama-server. The monitor never terminates a foreign PID."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
import shutil
import socket
import subprocess

from .core import CTX, HOST, SLOTS, compact, now
from .evidence import write
from .host import snapshot, stop_reason
from .llama import EngineError, Llama
from scripts.model import MODEL, verify

REVISION = "171527522610996f5f0acf12334e185156ca8f44"


class Pressure(RuntimeError):
    pass


def free_port():
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


@lru_cache(maxsize=1)
def check_engine():
    verify()
    binary = shutil.which("llama-server")
    if not binary:
        raise FileNotFoundError("llama-server required for this live command")
    proc = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True)
    if REVISION[:9] not in proc.stderr + proc.stdout:
        raise EngineError("wrong version, expected llama-server at " + REVISION)
    return binary


@dataclass(frozen=True)
class Settings:
    ram: int = 0
    similarity: float = 0.1
    cache: bool = True
    threads: int = 4
    verbose: int = 2

    def command(self, port):
        if self.ram not in (0, 24) or self.threads not in (2, 4):
            raise ValueError("outside measured envelope")
        return ["llama-server", "-m", str(MODEL), "--host", HOST, "--port", str(port),
                "--offline", "--no-webui", "--cors-origins", "localhost", "--device", "none", "-ngl", "0",
                "--no-repack", "--no-kv-offload", "--no-op-offload", "--fit", "off", "--no-context-shift",
                "-c", str(CTX * SLOTS), "-np", str(SLOTS), "-cb", "--no-kv-unified",
                "-b", "256", "-ub", "128", "-fa", "on", "-ctk", "f16", "-ctv", "f16",
                "-t", str(self.threads), "-tb", str(self.threads), "--threads-http", "4",
                "--poll", "0", "--poll-batch", "0", "--cache-ram", str(self.ram),
                "--no-cache-idle-slots", "--cache-reuse", "0", "-sps", str(self.similarity),
                "--cache-prompt" if self.cache else "--no-cache-prompt",
                "--slots", "--metrics", "--perf", "--verbosity", str(self.verbose)]


class Watch:
    def __init__(self, base, path):
        self.base = base
        self.path = path
        self.records = []
        self.reason = None
        self.state = path.with_name("guard-state.json")
        self.failed = False

    def fail(self, exc):
        # A broken counter or evidence sink is not evidence of a healthy host.
        # Stop at the last durable sample. Never substitute a zero reading.
        if self.failed:
            return
        self.failed = True
        self.reason = self.reason or "monitor_" + type(exc).__name__
        cut = self.records[-1]["t_ns"] if self.records else 0
        with suppress(OSError):
            write(self.state, {"stress": self.reason, "cut_ns": cut, "failed_ns": now()})

    def sample(self, pid=None, heat=True):
        if self.failed:
            self.check()
        try:
            row = snapshot(pid, heat)
            self.reason = self.reason or stop_reason(row, self.base)
            with self.path.open("ab") as stream:
                stream.write(compact({**row, "stress": self.reason}) + b"\n")
            self.records.append(row)
            return row
        except Exception as exc:
            self.fail(exc)
            raise Pressure("monitoring failed: " + self.reason) from exc

    async def guard(self, proc):
        try:
            while proc.poll() is None:
                self.sample(proc.pid, False)
                if self.reason:
                    break
                await asyncio.sleep(0.2)
            else:
                return
        except Exception as exc:
            self.fail(exc)
        # Only signal the Popen object created by this engine context.
        with suppress(ProcessLookupError):
            proc.terminate()

    def check(self):
        if self.reason:
            raise Pressure("stopped safely: " + self.reason)

    def stats(self, start=0):
        rows = self.records[start:]
        return {"rss_peak_mib": max(r["rss_mib"] for r in rows),
                "engine_peak_mib": max(r["engine_mib"] for r in rows),
                "swap_start_mib": rows[0]["swap_mib"], "swap_max_mib": max(r["swap_mib"] for r in rows),
                "swap_end_mib": rows[-1]["swap_mib"], "stress": self.reason, "samples": len(rows)}


@asynccontextmanager
async def engine(directory: Path, settings=Settings(), *, base_swap=None):
    directory.mkdir(parents=True, exist_ok=True)
    binary = check_engine()
    port = free_port()
    slot_dir = directory / "slots"
    slot_dir.mkdir(exist_ok=True, mode=0o700)
    cmd = [*settings.command(port), "--slot-save-path", str(slot_dir)]
    (directory / "command.json").write_bytes(compact(cmd) + b"\n")
    watch = Watch(snapshot()["swap_mib"] if base_swap is None else base_swap, directory / "host.jsonl")
    watch.sample()
    watch.check()
    local = Llama(port, settings.cache)
    # Without a clean close, resumption must not trust work after the last
    # good sample. Write this before creating the child, even on a full disk.
    write(watch.state, {"active": True})
    with (directory / "server.log").open("wb") as log:
        # No user-supplied LLAMA_ARG_* or remote credentials are inherited.
        proc = subprocess.Popen([binary, *cmd[1:]], stdout=log, stderr=subprocess.STDOUT,
                                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C",
                                     "HOME": str(directory.resolve()), "NO_COLOR": "1"})
        guard = asyncio.create_task(watch.guard(proc))
        try:
            deadline = now() + 40_000_000_000
            while now() < deadline and proc.poll() is None:
                try:
                    if (await local.api("/health")).get("status") == "ok":
                        break
                except (OSError, EngineError):
                    pass
                await asyncio.sleep(0.05)
            else:
                watch.check()
                raise EngineError(f"unhealthy engine, see {directory}/server.log")
            slots = await local.api("/slots")
            if len(slots) != SLOTS or any(s["n_ctx"] != CTX for s in slots):
                raise EngineError("wrong per-slot context")
            watch.sample(proc.pid)
            watch.check()
            yield local, watch, proc
        finally:
            guard.cancel()
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        await asyncio.to_thread(proc.wait, 5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
            finally:
                with suppress(asyncio.CancelledError):
                    await guard
                if not watch.failed:
                    with suppress(Pressure):
                        watch.sample()
                try:
                    write(directory / "resource.json", watch.stats())
                    if not watch.failed:
                        watch.state.unlink()
                finally:
                    watch.check()
