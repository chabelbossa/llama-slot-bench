"""Recover a stopped context comparison without selecting individual outcomes."""

from pathlib import Path
from random import Random
import tempfile
import unittest
from unittest.mock import patch

from infer.cases import DEV, corpus
from infer.context_report import context_rows
from infer.engine import Pressure
from infer.evidence import read, record, write
from scripts.contexts import compare, completed


class ResumeTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.empty = self.root / "startup"
        self.measured = self.root / "measured"
        self.resumed = self.root / "resumed"
        self.seed = 201
        # Exercise the real planning and ordering without loading a model.
        with patch("scripts.contexts.engine", side_effect=Pressure("startup guard")):
            with self.assertRaises(Pressure):
                await compare(self.empty, DEV, self.seed, 1)
        record(self.empty / "host.jsonl", {"t_ns": 0, "stress": "swap"})
        self.plan = read(self.empty / "plan.json")
        self.batch = list(corpus(DEV, self.seed, 1))
        rng = Random(self.seed)
        rng.shuffle(self.batch)
        self.measured.mkdir()
        write(self.measured / "plan.json", self.plan)
        methods = self.plan["methods"]
        self.rows = [
            {"case": {"key": c.key}, "method": m, "final": {"finish": 10 + k}}
            for k, c in enumerate(self.batch)
            for m in rng.sample(methods, len(methods))
        ]
        for row in self.rows:
            record(self.measured / "contexts.jsonl", row)

    async def test_empty_start_and_guard_on_teardown(self):
        record(self.measured / "host.jsonl", {"stress": "swap", "t_ns": 100})
        # A previous interrupted retry has a plan but no rows or host file.
        retry = self.root / "retry"
        write(retry / "plan.json", self.plan)
        with patch("scripts.contexts.engine") as engine:
            await compare(
                self.resumed, DEV, self.seed, 1, [self.empty, self.measured, retry]
            )
            engine.assert_not_called()
        self.assertEqual(context_rows(self.resumed), self.rows)
        self.assertFalse((self.empty / "contexts.jsonl").exists())
        # Missing or modified nonempty evidence must still fail.
        path = self.measured / "contexts.jsonl"
        record(path, self.rows[0])
        with self.assertRaisesRegex(RuntimeError, "source changed"):
            context_rows(self.resumed)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            context_rows(self.resumed)

    async def test_guard_at_last_finish_excludes_whole_case(self):
        record(
            self.measured / "host.jsonl",
            {"stress": "swap", "t_ns": self.rows[-1]["final"]["finish"]},
        )
        kept, counts = completed([self.empty, self.measured], self.plan, self.batch)
        self.assertEqual(len(kept), len(self.batch) - 1)
        self.assertEqual(counts[1]["excluded_rows"], len(self.plan["methods"]))
        self.assertEqual([r for group in kept for r in group], self.rows[:-8])

    async def test_cannot_seal_wrong_order_or_missing_host_samples(self):
        (self.measured / "host.jsonl").touch()
        with self.assertRaisesRegex(ValueError, "missing guard"):
            completed([self.measured], self.plan, self.batch)
        record(self.measured / "host.jsonl", {"stress": None, "t_ns": 1})
        words = self.measured / "contexts.jsonl"
        entries = words.read_text().splitlines()
        entries[-2:] = reversed(entries[-2:])
        words.write_text("\n".join(entries) + "\n")
        with self.assertRaisesRegex(ValueError, "method order differs"):
            await compare(self.resumed, DEV, self.seed, 1, [self.measured])
        self.assertFalse((self.resumed / "complete.json").exists())
