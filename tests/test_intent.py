from dataclasses import replace
import unittest

from infer.cases import DEV, HELD, KINDS, corpus
from infer.context import Ledger, recap
from infer.verdict import Event, Truth, judge, execute


class IntentTests(unittest.TestCase):
    def test_first_answer_and_independent_event(self):
        before={"A":Event("Tue","R2"),"B":Event("Wed","R8",50)}
        truth=Truth("A",before,{**before,"A":Event("Thu","R5")},old=("Tue","R2"))
        self.assertTrue(judge(truth,"A Thu R5")["ok"])
        self.assertIn("stale",judge(truth,"A Tue R5")["flags"])
        self.assertIn("collateral",judge(truth,"B Thu R5")["flags"])
        self.assertEqual(before["A"], Event("Tue","R2"))
        self.assertEqual(execute(before,"A Thu R5")["B"],before["B"])
        self.assertIn("omission",judge(truth,"A Thu")["flags"])
        self.assertIn("refusal",judge(truth,"I cannot help")["flags"])
        self.assertIn("unresolved",judge(truth,"",status="timeout")["flags"])
        self.assertFalse(judge(truth,"A Thu R5",clipped=True)["ok"])

    def test_oracle_execution_and_privacy(self):
        for split in (DEV,HELD):
            cases=list(corpus(split,101,1))
            self.assertEqual(len(KINDS),len(cases))
            for c in cases:
                self.assertTrue(judge(c.truth,c.truth.answer())["ok"],c.key)
                self.assertEqual(set(vars(c.log)),{"turns","focus"})
            left,right=cases[6:8]
            self.assertEqual(left.log.turns[:-1], right.log.turns[:-1])
            self.assertNotEqual(left.log.turns[-1],right.log.turns[-1])
            self.assertIn("cross_session_match",judge(left.truth,right.truth.answer())["flags"])
            unclear = cases[8].truth
            self.assertTrue(judge(unclear,"ASK")["ok"])
            self.assertIn("missed_clarification",judge(unclear,"A Tue R4")["flags"])
            self.assertIn("stale",judge(cases[9].truth,cases[9].truth.target+" Thu R7")["flags"])

    def test_versioned_retraction_and_limit(self):
        for versioned in (False,True):
            ledger=Ledger(versioned)
            for i,line in enumerate(("A Tue R2.","Move A to Thu.","Move A to Fri.",
                                     "Undo the last day edit for A.","Put A in R5, not R2."),1):
                ledger.observe(i,line)
            self.assertEqual(ledger.read("A").get("day"), "Thu" if versioned else None)
            self.assertEqual(ledger.read("A")["room"], "R5")
            self.assertLessEqual(max(map(len,ledger.fields.values())),3)
        self.assertEqual(recap("Reference y. Notes: paper green."),"")

    def test_no_oracle_for_extractors(self):
        ledger=Ledger()
        ledger.observe(1,"Book A Tue R2.")
        ledger.observe(2,"Move it to the day before Friday.")
        self.assertEqual(ledger.read("A")["day"],"Tue")  # known language limit
