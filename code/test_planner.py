"""Regression and negative controls. Run python -B code/test_planner.py."""

import json
import unittest
from copy import deepcopy

from evaluation.audit import AuditError, audit
from evidence import DATA, Archive, compact, rows
from main import plan


class PlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = Archive()
        cls.requests = {r["case_id"]: r for r in rows(DATA / "marketing_requests.csv")}

    def output(self, n):
        req = self.requests[f"case_{n}"]
        out, trace = plan(self.db, req)
        return req, out, json.loads(compact(trace))

    def winners(self, n):
        return {r["ad_variant_id"]: r["allocation_usd"] for r in self.output(n)[1]["allocations_json"]}

    def test_as_of_revision_and_dashboard(self):
        self.assertEqual(self.winners(164), {"ad_01": 120})
        self.assertEqual(self.winners(323), {"ad_05": 120})

    def test_pending_is_not_zero(self):
        for num, expected in [(55, 0), (260, None)]:
            out = self.output(num)[1]
            m = next(x for x in out["decision_metrics_json"] if x["ad_variant_id"] == "ad_46")
            self.assertEqual(m["qualifying_outcomes"], expected)
            self.assertIsNone(m["primary"]["value"])
            self.assertEqual(m["primary"]["status"], "pending" if expected is None else "unavailable")
            self.assertEqual(bool(out["comparisons_json"]), expected == 0)

    def test_shared_cap(self):
        self.assertEqual(self.winners(82), {"ad_135": 72, "ad_136": 38})
        self.assertEqual(self.winners(165), {"ad_135": 72, "ad_136": 53})

    def test_whole_blocks_and_negative_profit(self):
        self.assertEqual(self.winners(197), {"ad_76": 142})
        self.assertEqual(self.winners(470), {})

    def test_same_master_different_cut(self):
        self.assertEqual(self.winners(249), {"ad_192": 130})
        self.assertEqual(self.winners(394), {"ad_193": 130})
        views = [s["observations"] for s in self.output(249)[2]["candidates"]]
        self.assertEqual(views[0]["hashes"], views[1]["hashes"])
        self.assertEqual(sum("selector" in v["tags"] for v in views), 1)

    def test_placement_and_quality_must_both_pass(self):
        self.assertEqual(self.winners(513), {})
        self.assertEqual(self.winners(638), {"ad_188": 150})
        self.assertEqual(self.winners(639), {})

    def test_bounds(self):
        self.assertEqual(self.winners(642), {"ad_191": 140})
        self.assertEqual(self.winners(643), {"ad_107": 140})
        for n, maximum in [(642, 2), (643, 3)]:
            s = self.output(n)[1]["decision_metrics_json"][1]["secondary"]
            self.assertEqual(s["worst_case_pct"], maximum)
            self.assertIsNone(s["value"])

    def test_pooled_rate_and_market_cap(self):
        self.assertEqual(self.winners(293), {"ad_13": 60, "ad_12": 60})
        self.assertEqual(self.winners(442), {"ad_13": 42, "ad_12": 58})

    def test_reconciled_arms_and_refill(self):
        self.assertEqual(self.winners(219), {"ad_13": 130})
        self.assertEqual(self.winners(412), {"ad_146": 130})
        m = self.output(161)[1]["decision_metrics_json"][1]
        self.assertEqual(
            (m["qualifying_outcomes"], m["secondary"]["numerator"], m["secondary"]["denominator"]),
            (113, 57, 545),
        )
        self.assertFalse(m["secondary"]["meets_limit"])

    def test_price_date_and_sample_are_separate(self):
        for n, budget, deadline, enrollment in [
            (50, True, True, True),
            (88, False, True, True),
            (138, True, True, True),
            (426, True, False, True),
            (433, True, True, True),
            (459, True, True, False),
        ]:
            p = self.output(n)[1]["comparisons_json"][-1]
            self.assertEqual(
                (p["fits_budget"], p["fits_deadline"], p["fits_sample"]), (budget, deadline, enrollment)
            )
        self.assertNotIn("fits_deadline", self.output(91)[1]["comparisons_json"][0])

    def test_reject_leaked_report(self):
        q, p, t = self.output(164)
        t["retrieved"][0]["outcomes"].append("outcome-report_future")
        with self.assertRaisesRegex(AuditError, "late outcomes"):
            audit(self.db, q, p, t)

    def test_reject_inclusive_limit_mistake(self):
        q, p, t = self.output(38)
        p["decision_metrics_json"][0]["secondary"]["meets_limit"] = False
        t["candidates"][0]["metric"] = deepcopy(p["decision_metrics_json"][0])
        with self.assertRaisesRegex(AuditError, "boundary"):
            audit(self.db, q, p, t)

    def test_reject_balanced_but_inferior_plan(self):
        q, p, t = self.output(38)
        p["allocations_json"][0]["ad_variant_id"] = "ad_68"
        t["allocations"] = deepcopy(p["allocations_json"])
        t["candidates"][0]["allocated_usd"] = 0
        t["candidates"][1]["allocated_usd"] = 145
        with self.assertRaisesRegex(AuditError, "better feasible booking"):
            audit(self.db, q, p, t)

    def test_reject_unserved_creative_cue(self):
        q, p, t = self.output(249)
        p["creative_recommendations_json"][0]["reference"] = "00:05.500 pickup-time selector"
        t["recommendations"] = deepcopy(p["creative_recommendations_json"])
        with self.assertRaisesRegex(AuditError, "delivered asset"):
            audit(self.db, q, p, t)

    def test_reject_incorrect_experiment_cost(self):
        q, p, t = self.output(88)
        p["comparisons_json"][0]["estimated_cost_usd"] = 44
        t["comparisons"] = deepcopy(p["comparisons_json"])
        with self.assertRaisesRegex(AuditError, "test price"):
            audit(self.db, q, p, t)


if __name__ == "__main__":
    unittest.main(verbosity=2)
