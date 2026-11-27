import json
import sys
from pathlib import Path
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "proof"))
from collateral_card.desk import DEMO_BOOK, DEMO_LIMITS, after_reopen, all_weekends, weekend_as_of

WEEKENDS = ("2026-09-25", "2026-10-02", "2026-10-09", "2026-10-16",
            "2026-10-23", "2026-10-30", "2026-11-06", "2026-11-13")


class AfterReopenTest(TestCase):
    def test_after_reopen_uses_the_weekend_it_is_given(self):
        # An older weekend must not be decided at the 9 November timestamp.
        out = after_reopen(DEMO_BOOK, DEMO_LIMITS, "2026-10-23", "40.00",
                           as_of_utc=weekend_as_of(DEMO_BOOK, "2026-10-23"))
        self.assertEqual(out["requested_usd"], "40.00")

    def test_after_reopen_reads_older_pool_weekends(self):
        out = after_reopen(DEMO_BOOK, DEMO_LIMITS, "2026-09-25", "40.00",
                           as_of_utc=weekend_as_of(DEMO_BOOK, "2026-09-25"))
        self.assertIn("health", out["without_desk"])

    def test_saved_weekend_result_is_unchanged(self):
        out = after_reopen(DEMO_BOOK, DEMO_LIMITS, "2026-11-06", "40.00")
        self.assertEqual(out["without_desk"]["health"], "1.287")
        self.assertEqual(out["with_desk"]["health"], "1.334")


class AllWeekendsTest(TestCase):
    def setUp(self):
        self.replay = all_weekends(DEMO_BOOK, DEMO_LIMITS, "40.00")

    def test_every_recorded_weekend_is_decided(self):
        self.assertEqual(tuple(w["weekend_friday"] for w in self.replay["weekends"]), WEEKENDS)

    def test_as_of_is_after_the_candle_and_before_reopen(self):
        for w in self.replay["weekends"]:
            self.assertLess(w["as_of_utc"], w["reopen_at_utc"], w["weekend_friday"])

    def test_outcome_counts_add_up(self):
        c = self.replay["counts"]
        self.assertEqual(c["save"] + c["false_alarm"] + c["miss"] + c["quiet"], len(WEEKENDS))

    def test_saved_weekend_is_a_save(self):
        nov6 = next(w for w in self.replay["weekends"] if w["weekend_friday"] == "2026-11-06")
        self.assertEqual(nov6["decision"]["action"], "CUT")
        self.assertEqual(nov6["outcome"], "save")

    def test_result_is_labelled_in_sample(self):
        self.assertIn("in-sample", " ".join(self.replay["labels"]))

    def test_receipt_matches_the_code(self):
        saved = json.loads((ROOT / "demo" / "desk-weekends.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, json.loads(json.dumps(self.replay)))
