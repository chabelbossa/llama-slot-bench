"""Exercise recovery on temporary records only. No engine or host under test."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from shutil import copytree
import tempfile
import unittest
from unittest.mock import patch

from infer.evidence import read, record, rows, write
from infer.measure import evaluate
from scripts import trial
from scripts.full import calibration_inputs
from scripts.analyse import guard, primary_stops


class TrialResumeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec = read("study/manifest.json")
        self.block = self.spec["plans"][0]
        self.cfg = self.spec["note"]["arms"]["native"]
        self.demand = read("study/traces/40101.json")
        self.folder = trial.output_dir(self.root, self.block, "native")
        self.attempt = self.folder / "attempt-1"
        # Reconstruct inputs to acceptance from the included relative clocks.
        data = self.demand
        plan = {k: data[k] for k in ("seed", "shape", "trace_sha", "horizon_ns")}
        plan.update(cfg=self.cfg, start_utc="fixture", n=len(data["items"]))
        write(self.attempt / "plan.json", plan)
        metadata = dict(
            plan,
            target_ns=0,
            seconds=8,
            first_to_finish_ns=data["horizon_ns"],
            stress=None,
            rss_peak_mib=1,
            swap_start_mib=0,
            swap_max_mib=0,
            acquired=20,
            released=20,
        )
        write(self.attempt / "complete.json", metadata)
        record(self.attempt / "host.jsonl", {"stress": None})
        replies = []
        for row in rows("study/receipts.jsonl"):
            if row["seed"] != 40101 or row["arm"] != "native":
                continue
            ts = row["events"][0]["recv_ns"]
            timings = {
                "cache_n": row["cache_n"],
                "prompt_n": row["prompt_n"],
                "predicted_n": len(row["events"]),
            }
            reply = dict(
                rid=row["rid"],
                status=row["status"],
                cancelled=False,
                events=row["events"],
                text="".join(e["text"] for e in row["events"]),
                scheduled_ns=row["scheduled_ns"],
                first_ns=ts,
                first_text_ns=ts,
                first_reasoning_ns=None,
                send_ns=row["send_ns"],
                finish_ns=row["finish_ns"],
                end={
                    "enqueue_ns": row["enqueue_ns"],
                    "dispatch_ns": row["dispatch_ns"],
                    "server_finish_ns": row["finish_ns"],
                    "backend": {"timings": timings},
                },
            )
            record(self.attempt / "received.jsonl", reply)
            replies.append(reply)
        received = {r["rid"]: r for r in replies}
        for entry in evaluate(
            data["items"], [received[x["req"]["rid"]] for x in data["items"]]
        ):
            record(self.attempt / "arrivals.jsonl", entry)

    async def test_real_resume_loop_keeps_completed_trial(self):
        plan = {**self.spec, "plans": [{**self.block, "order": [["native", self.cfg]]}]}
        write(self.root / "traces/40101.json", self.demand)
        with (
            patch("scripts.trial.check", return_value=plan),
            patch("scripts.trial.snapshot", return_value={"swap_mib": 0}),
            patch(
                "scripts.trial.one_run",
                side_effect=AssertionError("replaced completed run"),
            ) as live,
            redirect_stdout(StringIO()),
        ):
            await trial.run(self.root)
            live.assert_not_called()
        self.assertEqual(trial.done(self.folder), self.attempt)
        self.assertEqual(
            read(self.attempt / "metrics.json")["dist"]["scheduled"]["p95"], 547.16375
        )
        self.assertFalse((self.folder / "attempt-2").exists())

    def test_refuse_conflicts_and_missing_receipts(self):
        with self.assertRaisesRegex(RuntimeError, "plan or guard"):
            trial.recover_completed(self.folder, self.demand, {**self.cfg, "ram": 24})
        record(
            self.attempt / "received.jsonl", rows(self.attempt / "received.jsonl")[0]
        )
        with self.assertRaisesRegex(RuntimeError, "duplicate receipts"):
            trial.recover_completed(self.folder, self.demand, self.cfg)
        copytree(self.attempt, self.folder / "attempt-2")
        with self.assertRaisesRegex(RuntimeError, "conflicting completed"):
            trial.recover_completed(self.folder, self.demand, self.cfg)
        self.assertFalse((self.folder / "accepted.json").exists())

    def test_pressure_in_primary_attempt_vetoes_otherwise_successful_comparison(self):
        # Artificial all-good pairs change only the decision inputs in memory.
        pairs = [
            dict(
                reduction=0.15,
                cold_regression=0.0,
                goodput_loss=0.0,
                miss_delta=0.0,
                new_errors=[],
                new_stale=[],
                bad_runs=0,
                unobserved=0,
            )
            for _ in range(14)
        ]
        criteria = {**self.spec["note"]["criteria"]}
        # A preflight or a secondary policy cannot overturn a primary result.
        record(self.root / "journal.jsonl", {"issue": "swap"})
        other = trial.output_dir(self.root, self.block, "fair") / "attempt-1"
        write(other / "resource.json", {"stress": "swap"})
        self.assertEqual(primary_stops(self.root, self.spec), [])
        self.assertEqual(guard(pairs, criteria)["result"], "PASS")
        failed = self.folder / "attempt-0"
        write(failed / "resource.json", {"stress": "swap"})
        stops = primary_stops(self.root, self.spec)
        self.assertEqual(stops, [str(failed)])
        decision = guard(pairs, criteria, stops)
        self.assertFalse(decision["checks"]["complete_healthy"])
        self.assertEqual(decision["result"], "FAIL")

    def test_retune_uses_complete_development_blocks(self):
        dev = self.root / "dev-part-001"
        write(dev / "complete.json", {"cases": 1, "rows": 8})
        for i in range(8):
            record(dev / "contexts.jsonl", {"order": i})
        merged = self.root / "dev-merged"
        merged.mkdir()
        partial = merged / "contexts.partial"
        partial.write_bytes(b'{"partial"')
        self.assertEqual(calibration_inputs(self.root, dev), merged)
        self.assertFalse(partial.exists())
        target = merged / "contexts.jsonl"
        self.assertEqual(target.read_bytes(), (dev / "contexts.jsonl").read_bytes())
        self.assertEqual(calibration_inputs(self.root, dev), merged)
        target.write_text('{"order": 0}\n')
        with self.assertRaisesRegex(ValueError, "calibration inputs differ"):
            calibration_inputs(self.root, dev)

    def test_reject_changed_driver(self):
        with patch(
            "scripts.trial.signature",
            return_value={**trial.signature(), "scripts/trial.py": "changed"},
        ):
            with self.assertRaisesRegex(ValueError, "live code changed"):
                trial.check(Path("study"))
