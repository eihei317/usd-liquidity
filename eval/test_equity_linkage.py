"""Historical co-movement is observation-matched and distinct from the market narrative."""
from datetime import date, timedelta
from pathlib import Path
import random
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.equity_linkage import _matched_changes, _movement, _rolling, _single_factors, attach_linkage, fit
from scripts.investment_contract import validate_investment


class Linkage(unittest.TestCase):
    def test_btc_uses_us_session_endpoints_and_both_reports_are_frozen_together(self):
        rng = random.Random(14)
        dates = [date(2026, 7, 1) + timedelta(days=i) for i in range(202)]
        trading = [d.isoformat() for d in dates if d.weekday() < 5]
        x, y = {}, {}
        stock, coin = [], []
        for day in dates:
            key = day.isoformat()
            if key in trading:
                x[key] = rng.uniform(-1, 1)
                y[key] = rng.uniform(-1, 1)
                stock.append({"date": key, "value": 1000 + x[key]})
                coin.append({"date": key, "value": 1000 + y[key]})
            else:
                coin.append({"date": key, "value": 20000})
        market = {"price_history": {"SP500": stock, "CBBTCUSD": coin},
                  "series": {sid: {"status": "ok"} for sid in ("SP500", "CBBTCUSD")}}
        monday = dates[-1].isoformat()
        self.assertEqual(dates[-1].weekday(), 0)
        stamp = monday + " 21:05:00 UTC+08:00"
        package = {"generated_at_bjt": stamp, "data": {"facts": {"investment": {}}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.db"
            with patch("scripts.equity_linkage._inputs", return_value=({"TGA": x, "repo": y}, [], [])):
                result = attach_linkage(package, {}, market, path)
            self.assertEqual(result["SP500"]["summary"]["leader"], "现金流")
            self.assertEqual(result["CBBTCUSD"]["summary"]["leader"], "短期融资")
            self.assertEqual(result["CBBTCUSD"]["audit"]["matched_changes"], len(trading)-1)
            self.assertGreater(result["CBBTCUSD"]["summary"]["recent"]["adjusted_r2_pct"], 99)
            with patch("scripts.equity_linkage._calculate", side_effect=AssertionError("unexpected rerun")):
                for hours in (2, 24, 167):
                    from scripts.investment_review import _timestamp
                    package["generated_at_bjt"] = (_timestamp(stamp) + timedelta(hours=hours)).isoformat()
                    saved = attach_linkage(package, {}, market, path)
                    self.assertEqual(saved, result)
            with patch("scripts.equity_linkage._inputs", return_value=({}, [], [])):
                package["generated_at_bjt"] = (_timestamp(stamp) + timedelta(days=8)).isoformat()
                new = attach_linkage(package, {}, market, path)
                self.assertEqual(new["CBBTCUSD"]["row"]["status"], "missing_history")
                self.assertNotIn("btc_linkage", package["data"]["facts"]["investment"])

    def test_bitcoin_cannot_borrow_stock_evidence(self):
        facts = {"metric:DFII5": {"value": 2, "as_of": "2026-12-30"},
                 "market:SP500:level": {"value": 7000, "as_of": "2026-12-30"},
                 "market:CBBTCUSD:level": {"fact_id": "market:CBBTCUSD:level", "value": 50000,
                                          "as_of": "2026-12-30", "status": "ok"},
                 "diagnostic:SP500:linkage": {"status": "ok", "recent": {"count": 60}}}
        package = {"research_version": "3.8", "generated_at_bjt": "2026-12-31",
                   "data": {"facts": {"investment": {"market_facts": [facts["market:CBBTCUSD:level"]]}}}}
        def btc_errors(*keys):
            focus = {"scope": "一组因素", "reason": "利率", "recheck": "核对", "fact_ids": ["metric:DFII5", *keys]}
            result = validate_investment({"investment_assessment": {"btc_focus": focus}}, package, facts)
            return [error for error in result if "btc_focus" in error]
        self.assertFalse(btc_errors("market:CBBTCUSD:level"))
        self.assertTrue(btc_errors("market:SP500:level"))
        self.assertTrue(btc_errors("market:CBBTCUSD:level", "diagnostic:SP500:linkage"))

    def test_known_switch_of_factor_distinguishes_lookbacks(self):
        blocks = {"融资": {"repo": "回购利差"}, "定价": {"real": "实际利率"}}
        samples = []
        rng = random.Random(82)
        for i in range(180):
            x, y = rng.gauss(0, 1), rng.gauss(0, 1)
            move = 3*x if i < 120 else -y
            samples.append({"date": str(i), "repo": x, "real": y, "return": move})
        result = _rolling(samples, blocks)
        self.assertEqual(result[-61]["leader"], "融资")
        self.assertEqual(result[-1]["recent"]["leader"], "定价")
        self.assertIsNone(result[-1]["leader"])
        self.assertEqual(result[-61]["recent"], fit(samples[60:120], blocks))
        self.assertFalse(_single_factors(samples[-60:], ("repo", "real"))["real"]["positive"])

    def test_redundant_proxies_do_not_create_a_second_vote(self):
        sample = [{"date": str(i), "a": i, "b": i * 10, "z": (-1)**i, "flat": 1, "return": i}
                  for i in range(60)]
        result = fit(sample, {"定价": ["a", "b"], "资金": ["z"], "不变": ["flat"]})
        self.assertEqual(result["leader"], "定价")
        self.assertEqual(result["adjusted_r2_pct"], 100)
        self.assertNotIn("不变", result["loss_pp"])
        self.assertNotIn("b", _single_factors(sample, ("a", "b", "z")))
        self.assertIsNone(fit([{**r, "return": 0} for r in sample], {"定价": ["a"], "资金": ["z"]}))

    def test_no_price_or_factor_bridges_a_missing_session(self):
        days = [f"2026-09-{i:02}" for i in range(14, 19)]
        prices = {day: 100 + i for i, day in enumerate(days)}
        series = {"a": dict(prices), "b": dict(prices)}
        del series["a"][days[2]]
        valid, gaps = _matched_changes(series, prices, days)
        self.assertEqual([r["date"] for r in valid], [days[1], days[4]])
        self.assertEqual(gaps, days[2:4])
        self.assertAlmostEqual(valid[-1]["return"], 100 / 103)

    def test_weekly_reference_excludes_current_change_and_counts_ties(self):
        rows = [((date(2025, 1, 1) + timedelta(weeks=i)).isoformat(), i % 2) for i in range(54)]
        self.assertIsNone(_movement(rows[:-1], True))
        self.assertEqual(_movement(rows, True)["smaller_pct"], 0)
        self.assertIsNone(_movement(rows, False))

    def test_market_focus_needs_both_price_and_fresh_explanatory_fact(self):
        package = {"research_version": "3.7", "generated_at_bjt": "2026-11-20"}
        facts = {"metric:DFII7": {"as_of": "2026-11-20", "value": 2.45, "frequency": "daily"},
                 "market:SP500:level": {"as_of": "2026-11-20", "value": 6300.5, "frequency": "daily"}}
        def focus_errors(refs):
            focus = {"scope": "单一变量", "reason": "实际利率走高。", "recheck": "利率回落时再核对。", "fact_ids": refs}
            return [err for err in validate_investment({"investment_assessment": {"market_focus": focus}}, package, facts)
                    if "market_focus" in err]
        self.assertFalse(focus_errors(list(facts)))
        self.assertTrue(focus_errors(["market:SP500:level"]))
        facts["metric:DFII7"]["as_of"] = "2026-11-03"
        self.assertTrue(focus_errors(list(facts)))
