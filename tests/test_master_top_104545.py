import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import master_top_104545 as w


class TestWeightedScore(unittest.TestCase):
    def test_original_blue_line(self):
        for policy, hl, ratio, expected in [
            (100, 36.28594123164808, .97342091, 47.40749255424166),
            (100, 100, .99905484, 99.14935600000004),
            (100, 100, 1, 100),
            (20.6155, 75.6058, .920407, 36.08416),
            (0, 0, .975, 22.5),
            (0, 0, .92, 0),
        ]:
            row = w.score_factors(policy, hl, ratio)
            self.assertAlmostEqual(row["weighted_score"], expected, places=10)
            self.assertEqual(row["alert"], expected >= 55)
            self.assertAlmostEqual(sum(row["contributions"].values()), expected)

    def test_no_multiplicative_gates_and_inclusive_reference(self):
        self.assertEqual(w.score_factors(100, 100, .90)["weighted_score"], 55)
        self.assertTrue(w.score_factors(100, 100, .90)["alert"])
        self.assertTrue(w.score_factors(100, 0, 1)["alert"])
        self.assertTrue(w.score_factors(0, 100, 1)["alert"])
        self.assertFalse(w.score_factors(99.999, 100, .93)["alert"])

    def test_no_missing_value_as_zero(self):
        for args in [(math.nan, 1, .98), (0, math.nan, .9), (0, 1, math.nan),
                     (0, 0, 0), (1, 101, .9), (math.inf, 100, .99)]:
            with self.assertRaises(ValueError):
                w.score_factors(*args)

    def test_observation_and_replay_are_separate(self):
        path = Path(__file__).resolve().parents[1]/"docs"/"data"/"master_top_104545_research.json"
        research = json.loads(path.read_text())
        self.assertEqual(research["record_type"], "research_only_not_forward")
        self.assertEqual(len(research["replay"]), 43)
        for r in research["anchors"] + research["replay"]:
            self.assertAlmostEqual(sum(w.WEIGHTS[k] * x for k,x in r["factors"].items()),
                                   r["weighted_score"], places=5)

    def test_first_value_wins_even_when_delayed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/w.FILENAME
            status = {"status":"aligned","lag_sessions":0}
            row = dict(asof="2026-12-17", **w.score_factors(0,100,.91),
                       input_audit={"eligible_stocks":1,"total_stocks":3,"mode":"cross_source_warmup"},
                       recorded_at_utc="2026-12-19T00:00:00Z",lag_sessions_at_recording=0)
            w.record(path,row,status)
            saved = path.read_bytes()
            w.record(path,row,status)
            self.assertEqual(path.read_bytes(),saved)
            changed = dict(row, **w.score_factors(100,100,1))
            w.record(path,changed,{"status":"waiting_for_stock_daily","lag_sessions":1})
            d=json.loads(path.read_text())
            self.assertEqual(d["latest"]["weighted_score"],45)
            self.assertEqual(len(d["history"]),1)
            self.assertEqual(d["feed_status"]["lag_sessions"],1)
            with self.assertRaises(ValueError):
                w.record(path,dict(row,asof="2026-12-16"),status)
