from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ethernet-max-optimizer" / "scripts"))
import assess


def paths():
    return {path: dict(status="complete", timed_replies=120, loss_pct=0, p95_increase_ms=1)
            for path in assess.PATHS}


def window():
    return dict(stable_at_boundaries=True, paths=paths(), counters={"status": "ok"})


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.reading = {"schema": "ethernet-max/1", "link": {"duplex": "full"}, "status": "complete",
                        "windows": [window()], "load": {name: dict(status="complete", mbps=500,
                        interface_verified=True, observed=window()) for name in assess.DIRECTIONS}}
        self.goals = {"download": 450, "upload": 450}

    def test_unconfigured_rates_have_no_pass(self):
        self.assertEqual(assess.evaluate(self.reading, {})["download"]["capacity"], "measured_without_target")
        self.assertEqual(assess.evaluate(self.reading, self.goals)["status"], "meets_measured_budgets")

    def test_speed_cannot_cancel_loss(self):
        self.reading["load"]["upload"]["observed"]["paths"]["google"]["loss_pct"] = 3.5
        report = assess.evaluate(self.reading, self.goals)
        self.assertEqual(report["status"], "review")
        self.assertEqual(report["upload"]["flags"], ["google_missing_echo"])

    def test_incomplete_observation(self):
        del self.reading["load"]["download"]["observed"]["paths"]["gateway"]
        self.assertEqual(assess.evaluate(self.reading, self.goals)["download"]["response"], "inconclusive")
        self.reading["load"] = {}
        self.assertEqual(assess.evaluate(self.reading, self.goals)["upload"]["capacity"], "unmeasured")

    def test_rate_and_tail_are_independent(self):
        self.reading["load"]["upload"]["observed"]["paths"]["gateway"]["p95_increase_ms"] = 32
        self.goals["download"] = 700
        report = assess.evaluate(self.reading, self.goals)
        self.assertEqual(report["download"]["capacity"], "below_minimum")
        self.assertEqual(report["upload"]["flags"], ["gateway_excess_p95"])
