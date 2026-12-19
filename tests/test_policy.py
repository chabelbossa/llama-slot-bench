from dataclasses import replace
import unittest

from infer.core import Request, prefix
from infer.policy import Config, Ready, affinity, choose, loss_for, reusable


def job(rid, ids, t=0):
    return Ready(Request(rid, "s" + rid, tuple(ids)), t)


class PrefixTests(unittest.TestCase):
    def test_prefix_is_not_subsequence(self):
        self.assertEqual(prefix([8, 3, 6, 7], [8, 3, 9, 7]), 2)
        self.assertEqual(prefix([], [5]), 0)
        self.assertEqual(prefix([1, 2], [1]), 1)
        self.assertEqual(prefix([9], [9]), 1)
        self.assertEqual(reusable((9,), (9,)), 0)

    def test_no_clipped_decode(self):
        Request("a", "b", (5,) * 1012)
        for ids in ((), (1,) * 1013, (True,), (-1,), (151936,)):
            with self.assertRaises(ValueError):
                Request("a", "b", ids)


class PlacementTests(unittest.TestCase):
    def setUp(self):
        self.q = job("now", (1,)*11 + (2,)*14)
        self.w = job("later", (1,)*91 + (3,), 1)
        self.idle = {0: (1,)*91, 1: ()}
        self.cfg = Config("protect", slope=1, intercept=0)

    def decision(self, cfg=None, idle=None, jobs=None, t=50):
        return choose(cfg or self.cfg, jobs or [self.q, self.w], idle or self.idle, t)[0]

    def test_hand_threshold_and_tie(self):
        d = self.decision()
        self.assertEqual(d.alternatives, ((0, 14, 80, "later", 30), (1, 25, 0, "", 25)))
        self.assertEqual(d.slot, 1)
        for w in (0, 0.1, 11/80):
            self.assertEqual(self.decision(replace(self.cfg, weight=w)).slot, 0)
        self.assertEqual(self.decision(replace(self.cfg, weight=11/80 + 1e-6)).slot, 1)
        self.assertEqual(self.decision(replace(self.cfg, mode="zero")).slot, 0)

    def test_duplicate_survivor_and_cancelled(self):
        twice = {0: (1,)*91, 1: (1,)*91}
        self.assertEqual(self.decision(idle=twice).loss, 0)
        self.assertEqual(self.decision(idle=twice).slot, 0)
        self.assertEqual(self.decision(jobs=[self.q]).slot, 0)
        self.assertEqual(self.decision(jobs=[self.q]).loss, 0)
        # The new request itself preserves the sibling's prefix.
        self.assertEqual(loss_for(self.cfg, self.q, 0, self.idle, [job("a", (1,)*11 + (3,))])[0], 0)

    def test_discount_only_when_measured_and_applicable(self):
        self.assertEqual(self.decision(replace(self.cfg, ram=24)).slot, 1)
        self.assertEqual(self.decision(replace(self.cfg, ram=24, restored=True)).slot, 0)
        q = job("q", (1,)*60 + (2,))
        penalty, _ = loss_for(replace(self.cfg, ram=24, restored=True), q, 0, self.idle, [self.w])
        self.assertEqual(penalty, 31)

    def test_earliest_not_sum(self):
        skip = job("x", [3, 5])
        first = job("one", (1,)*18+(9,), 1)
        far = job("two", (1,)*72+(9,), 2)
        self.assertEqual(loss_for(self.cfg, self.q, 0, self.idle, [far, first, skip]), (7, "one"))

    def test_joint_enumerates_both(self):
        ds = choose(replace(self.cfg, mode="joint"), [self.q, self.w], self.idle, 4)
        self.assertEqual([d.slot for d in ds], [1, 0])
        self.assertEqual(ds[0].joint_totals, (106, 26))

    def test_hard_age_before_wait_limit(self):
        cold = job("cold", (9,)*120, 0)
        warm = job("warm", (1,)*82, 5_970_000_000)
        for mode in ("short", "fair", "joint", "protect", "native", "zero"):
            cfg = replace(self.cfg, mode=mode, aging=0)
            d = self.decision(cfg, jobs=[warm, cold], t=5_990_000_000)
            self.assertEqual(d.job.request.rid, "cold")
            self.assertTrue(d.aged)
        self.assertEqual(self.decision(replace(self.cfg, mode="short", aging=0),
                                       jobs=[warm, replace(cold, arrived_ns=5_960_000_000)],
                                       t=5_990_000_000).job, warm)

    def test_sticky_affinity_and_no_hidden_lookahead(self):
        cfg = replace(self.cfg, mode="affinity")
        target = affinity(self.q.request.session)
        self.assertEqual(choose(cfg, [self.q], {1-target: ()}, 200), [])
        self.assertEqual(self.decision(cfg, jobs=[self.q]).slot, target)
        self.assertEqual(self.decision(jobs=[self.q]).sibling, "")
