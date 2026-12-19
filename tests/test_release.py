"""The public calculation must fail closed even when the reported mean looks plausible."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from shutil import copytree
import tempfile
import unittest

from infer.traffic import validate
from scripts.trial import check
from scripts.full import verify_inputs
from scripts.verify import index, measure, percentile, read, verify


class ReleaseTest(unittest.TestCase):
    def test_all_frozen_inputs(self):
        plan = check(Path("study"))
        verify_inputs(plan)
        self.assertEqual(len(plan["plans"]), 22)
        for block in plan["plans"]:
            data = read(f"study/traces/{block['seed']}.json")
            validate(data)
            self.assertEqual(
                (data["seed"], data["shape"], len(data["items"])),
                (block["seed"], block["shape"], block["n"]),
            )

    def test_partial_and_duplicate_records(self):
        first = self.receipt()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            index([first, first], lambda r: (r["arm"], r["rid"]))
        with tempfile.TemporaryDirectory() as base:
            copy = Path(base)
            for part in ("manifest.json", "manifest.sha256", "traces"):
                (copy / part).symlink_to(Path("study", part).resolve())
            data = Path("study/receipts.jsonl").read_text().splitlines()
            (copy / "receipts.jsonl").write_text("\n".join(data[1:]))
            with self.assertRaises(KeyError):
                verify(copy, Path("results"))

    @staticmethod
    def receipt():
        with Path("study/receipts.jsonl").open() as f:
            return json.loads(next(f))

    def test_first_token_and_negative_controls(self):
        row = self.receipt()
        case = read("study/traces/40101.json")["items"][0]
        self.assertEqual(measure(case, row), (547_163_750, "B Tue R4"))
        # A header with text and a generated ID without text are both ineligible.
        row["events"][:0] = [
            dict(recv_ns=row["dispatch_ns"], text="header", ids=[], kind="metadata"),
            dict(recv_ns=row["dispatch_ns"], text="", ids=[2], kind="empty"),
        ]
        self.assertEqual(measure(case, row)[0], 547_163_750)
        for patch, expected in [
            ({"events": row["events"][:2]}, "missing token"),
            ({"request_sha": "0" * 64}, "input mismatch"),
            ({"prompt_n": 0}, "token counts"),
            ({"scheduled_ns": 100}, "schedule mismatch"),
            ({"cancelled": True}, "incomplete"),
            ({"finish_ns": 12}, "clock order"),
        ]:
            with (
                self.subTest(patch=patch),
                self.assertRaisesRegex(ValueError, expected),
            ):
                measure(case, {**row, **patch})

    def test_altered_headline_is_rejected(self):
        with tempfile.TemporaryDirectory() as base:
            results = copytree("results", Path(base) / "results")
            table = results / "primary-pairs.json"
            pairs = read(table)
            actual = pairs[0]["reduction"]
            pairs[0]["reduction"] = 0.99
            table.write_text(json.dumps(pairs))
            with self.assertRaisesRegex(ValueError, "40101 reduction mismatch"):
                verify(Path("study"), results)
            pairs[0]["reduction"] = actual
            table.write_text(json.dumps(pairs))
            report = results / "summary.json"
            report.write_text(json.dumps({**read(report), "result": "PASS"}))
            with self.assertRaisesRegex(ValueError, "decision contradicts action veto"):
                verify(Path("study"), results)

    def test_paired_estimate(self):
        self.assertEqual(percentile(range(1, 21), 0.95), 19)
        with redirect_stdout(io.StringIO()) as output:
            verify(Path("study"), Path("results"), "r40104.14")
        for text in (
            "B Fri R8 got B Fri R4",
            "560 receipts",
            "newly stale 3",
            "-2.31%",
            "[-6.35%, +1.46%]",
            "decision: FAIL",
        ):
            self.assertIn(text, output.getvalue())
