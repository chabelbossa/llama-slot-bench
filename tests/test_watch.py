"""Resource-monitor failures must be visible before a run can be accepted."""
from __future__ import annotations

import asyncio
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from infer.cases import DEV, corpus
from infer.engine import Pressure, Watch, engine
from infer.evidence import read, record, write
from scripts.analyse import primary_stops
from scripts.contexts import completed
from scripts.independent import audit
from scripts.trial import check, output_dir


class LocalChild:
    pid = 123

    def __init__(self):
        self.terminated = asyncio.Event()

    def poll(self):
        return 0 if self.terminated.is_set() else None

    def terminate(self):
        self.terminated.set()

    def wait(self, timeout):
        return 0


class LocalServer:
    def __init__(self, *args):
        pass

    async def api(self, path):
        if path == "/health":
            return {"status": "ok"}
        if path == "/slots":
            return [{"n_ctx": 1024}] * 2
        raise AssertionError(path)


def good(t=10):
    return dict(t_ns=t, rss_mib=42, engine_mib=20, swap_mib=15, pressure=1)


class MonitorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.child = LocalChild()

    def backend(self):
        self.enterContext(patch("infer.engine.check_engine", return_value="mock"))
        self.enterContext(patch("infer.engine.free_port", return_value=12345))
        self.enterContext(patch("infer.engine.Llama", LocalServer))
        self.enterContext(patch("infer.engine.subprocess.Popen", return_value=self.child))

    async def test_monitor_fails_closed_and_resume_cuts_at_last_sample(self):
        self.backend()

        def sensor(pid=None, heat=True):
            if not heat:
                raise OSError("lost swap counter")
            return good()

        with (
            patch("infer.engine.snapshot", side_effect=sensor),
            self.assertRaisesRegex(Pressure, "monitor_OSError"),
        ):
            async with engine(self.root) as (_, watch, child):
                # Block until the guard itself acts, before normal teardown.
                await asyncio.wait_for(child.terminated.wait(), timeout=1)
                self.assertTrue(watch.failed)
                with self.assertRaises(Pressure):
                    watch.check()
        marker = read(self.root / "guard-state.json")
        self.assertEqual(marker["cut_ns"], 10)
        self.assertEqual(read(self.root / "resource.json")["stress"], "monitor_OSError")
        plan = {"methods": ["a", "b"]}
        write(self.root / "plan.json", plan)
        batch = list(corpus(DEV, 201, 1))
        Random(201).shuffle(batch)
        for case, finish in zip(batch, [9, 10, 11]):
            for method in plan["methods"]:
                record(self.root / "contexts.jsonl", {
                    "case": {"key": case.key}, "method": method, "final": {"finish": finish}
                })
        # A late healthy sample cannot extend the failed monitoring interval.
        record(self.root / "host.jsonl", {**good(20), "stress": None})
        kept, counts = completed([self.root], plan, batch)
        self.assertEqual([g[0]["case"]["key"] for g in kept], [batch[0].key])
        self.assertEqual(counts[0]["excluded_rows"], 4)

    async def test_sink_failure_preserves_unsealed_marker_and_veto(self):
        plan = check(Path("study"))
        folder = output_dir(self.root, plan["plans"][0], "native") / "attempt-1"
        marker = folder / "guard-state.json"
        write(marker, {"active": True})
        watch = Watch(15, folder / "host.jsonl")
        with patch("infer.engine.snapshot", return_value=good()):
            watch.sample()
            with patch.object(Path, "open", side_effect=OSError("storage unavailable")):
                await watch.guard(self.child)
            self.assertTrue(self.child.terminated.is_set())
            with self.assertRaises(Pressure):
                watch.check()
        self.assertEqual(read(marker), {"active": True})
        self.assertEqual(primary_stops(self.root, plan), [str(folder)])

    async def test_clean_close_and_lost_final_counter(self):
        self.backend()
        with patch("infer.engine.snapshot", return_value=good()):
            async with engine(self.root / "good"):
                pass
        self.assertFalse((self.root / "good/guard-state.json").exists())
        self.assertIsNone(read(self.root / "good/resource.json")["stress"])
        self.child = LocalChild()
        self.backend()
        with (
            patch("infer.engine.snapshot", return_value=good()) as sensor,
            self.assertRaisesRegex(Pressure, "monitor_OSError"),
        ):
            async with engine(self.root / "bad"):
                sensor.side_effect = OSError("counter lost during shutdown")
        self.assertTrue(self.child.terminated.is_set())
        self.assertEqual(read(self.root / "bad/guard-state.json")["cut_ns"], 10)

    def test_audit_reports_failed_request(self):
        seed = 40101
        trace = read("study/traces/40101.json")
        plan = read("study/manifest.json")
        for name in ("manifest.json", "manifest.sha256"):
            (self.root / name).write_bytes((Path("study") / name).read_bytes())
        write(self.root / "traces/40101.json", trace)
        folder = output_dir(self.root, plan["plans"][0], "native")
        write(folder / "accepted.json", {"attempt": "attempt-1"})
        (folder / "attempt-1").mkdir()
        for item in trace["items"]:
            record(folder / "attempt-1/received.jsonl",
                   {"rid": item["req"]["rid"], "status": "timeout"})
        with self.assertRaisesRegex(ValueError, rf"native r{seed}\.0: timeout.*summary.json"):
            audit(self.root, self.root / "results")
