import json
import unittest
from datetime import date
from unittest import mock

from core import claude_query
from core.config import build
from discovery import ai_search
from telegram_bot.notify import format_digest

AI = build({})["ai"]


def reply(cost, models, result="[]"):
    out = {"total_cost_usd": cost, "result": result, "is_error": False,
           "modelUsage": {m: {"costUSD": c} for m, c in models.items()}}
    return mock.Mock(stdout=json.dumps(out))


class RunBudget(unittest.TestCase):
    def tearDown(self):
        claude_query.start_run()

    def test_aliases_effort_and_real_model(self):
        self.assertEqual((AI["model"], AI["fallback_model"], AI["effort"]), ("haiku", "sonnet", "medium"))
        claude_query.start_run()
        with mock.patch("subprocess.run", return_value=reply(0.04, {"claude-haiku-5-5": 0.03, "claude-sonnet-5-6": 0.01})) as run:
            claude_query.ask("p", AI, 0.30, label="Acme")
        cmd = run.call_args[0][0]
        self.assertIn("--effort", cmd)
        self.assertEqual(claude_query.run_usage()["models"], ["claude-haiku-5-5", "claude-sonnet-5-6"])

    def test_cap_reports_remaining_calls(self):
        claude_query.start_run(0.10)
        with mock.patch("subprocess.run", return_value=reply(0.08, {"claude-haiku-5-5": 0.08})) as run:
            claude_query.ask("p", AI, 0.30, label="A")
            budget = run.call_args[0][0][run.call_args[0][0].index("--max-budget-usd") + 1]
            self.assertEqual(budget, "0.10")                 # appel borné par le reste du run
            res = claude_query.ask_json("p", AI, 0.30, label="B")
        self.assertEqual(run.call_count, 1)                  # B reporté : 0,02 $ restants < 0,03 $
        self.assertIn("plafond", res[2])
        usage = claude_query.run_usage()
        self.assertEqual((round(usage["spent"], 2), usage["skipped"]), (0.08, ["B"]))
        msg = format_digest([], 3, [], usage)
        self.assertIn("claude-haiku-5-5", msg)
        self.assertIn("reporté à la prochaine nuit : B", msg)


class Discovery(unittest.TestCase):
    def test_angle_rotates_daily(self):
        a, b = ai_search.pick_angle(None, date(2026, 1, 1)), ai_search.pick_angle(None, date(2026, 1, 2))
        self.assertNotEqual(a, b)
        self.assertEqual(ai_search.pick_angle(["seul"], date(2026, 1, 2)), "seul")

    def test_variants_dropped_and_reason_kept(self):
        cfg = build({"profile": {"keywords": ["software"]}, "location": {"countries": ["Canada"]}})
        found = claude_query.QueryResult(None, None, [
            {"name": "Ontario Power Generation Inc.", "careers_url": None},
            {"name": "Kinectrics", "careers_url": "https://careers.kinectrics.com/", "reason": "essais nucléaires"},
        ], 0.05, False, False)
        with mock.patch("discovery.ai_search.ask", return_value=found):
            out, cost, err = ai_search.discover_companies(cfg, {"Ontario Power Generation"})
        self.assertEqual([(d["name"], d["reason"]) for d in out], [("Kinectrics", "essais nucléaires")])


if __name__ == "__main__":
    unittest.main()
