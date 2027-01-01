"""Reader-facing evidence always belongs to the selected frozen run."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.daily_brief import build_daily_brief, brief_markdown, watch_reference
from scripts.analysis_validator import _validate_conclusion, _validate_dominant_factor, _unfresh_fact_ids

CAPTURE_META = {"generated_at_bjt": "2026-11-24 14:43:15 UTC+08:00"}


def comparison(mid, **changes):
    return {
        "id": mid, "fact_id": "comparison:" + mid, "unit": "%", "status": "ok",
        "previous": 3.52, "value": 3.76, "change": 0.24, "as_of": "2026-11-20",
        "previous_as_of": "2026-11-19", "previous_package_generated_at_bjt": "2026-11-22",
        "comparison_kind": "new_observation", **changes,
    }


class DailyBrief(unittest.TestCase):
    def test_previous_watch_follows_only_the_matching_published_capture_and_basis(self):
        key = "derived:SOFR_ANCHOR"
        then = {"fact_id": key, "id": "SOFR_ANCHOR", "name": "SOFR-IORB", "value": 3, "unit": "bp",
                "as_of": "2026-11-20", "base_fact_ids": ["metric:SOFR", "metric:IORB"], "frequency": "daily"}
        parents = {fid: {"source": "official", "unit": "%", "status": "ok", "as_of": "2026-11-20"}
                   for fid in then["base_fact_ids"]}
        old = {"source_generated_at_bjt": "2026-11-22", "published_at_bjt": "2026-11-22T09:00:00+08:00",
               "watch_reference": watch_reference(key, {**parents, key: then})}
        catalog = {**parents, key: dict(then)}
        investment = {"catalog": catalog, "comparison_facts": [comparison("SOFR")]}
        def follow(records):
            return build_daily_brief({"meta": CAPTURE_META}, investment, records=records)["follow_up"]
        self.assertEqual(follow([old])["kind"], "unchanged")
        catalog[key]["value"] = 5
        self.assertEqual(follow([old])["kind"], "revision_same_observation_date")
        catalog[key]["as_of"] = "2026-11-23"
        self.assertIn("增加2基点", follow([old])["text"])
        self.assertIsNone(follow([dict(old, source_generated_at_bjt=CAPTURE_META["generated_at_bjt"])]))
        catalog["metric:IORB"]["source"] = "other"
        self.assertIsNone(follow([old]))

    def test_conclusion_requires_distinct_current_checks_and_a_revisitable_reading(self):
        package = {**CAPTURE_META, "output_contract": {"conclusion_rule": "required"}}
        facts = {"metric:SOFR": {"as_of": "2026-11-23", "value": 4.0},
                 "trend:SOFR:5obs": {"as_of": "2026-11-23", "value": 4.0, "base_fact_ids": ["metric:SOFR"]},
                 "metric:EFFR": {"as_of": "2026-11-23", "value": 3.9},
                 "metric:OLD": {"as_of": "2026-07-01", "value": 4.1},
                 "metric:FUTURE": {"as_of": "2026-11-25", "value": 4.1}}
        stance = {"label": "中性偏紧", "one_liner": "国债抵押融资仍偏贵，银行间的借款成本比较稳定。",
                  "score_text": "最近几期回购融资的压力主要出现在有抵押借款。银行之间直接拆借的成本还没有同步上升，暂时看不到压力扩散到整个银行体系的证据。对美股而言，接下来几周要留意依赖短期借款的企业。",
                  "dominant_factor": {"axis": "funding_price", "fact_ids": ["metric:SOFR"]},
                  "cross_check_ids": ["metric:EFFR"], "watch_fact_ids": ["metric:SOFR"]}
        for changes in ({}, {"cross_check_ids": ["trend:SOFR:5obs"]}, {"watch_fact_ids": []},
                        {"watch_fact_ids": ["metric:OLD"]}, {"watch_fact_ids": ["metric:FUTURE"]},
                        {"score_text": stance["one_liner"]}, {"score_text": "继续观察。"}):
            errors = []
            _validate_conclusion({**stance, **changes}, package, facts, _unfresh_fact_ids(facts), errors)
            self.assertEqual(bool(changes), bool(errors), (changes, errors))
        brief = build_daily_brief({"stance": stance}, {"catalog": facts})
        self.assertIn(stance["score_text"], brief_markdown(brief))
        self.assertEqual(brief["watch_evidence"], [])
        self.assertEqual(brief["cross_checks"][0]["fact_id"], "metric:EFFR")

    def test_primary_driver_requires_a_current_upstream_change(self):
        key = "comparison:SOFR"
        row = comparison("SOFR")
        driver = {"axis": "funding_price", "kind": "边际变化", "label": "隔夜回购成本上升", "fact_ids": [key]}
        candidate = {"stance": {"dominant_factor": driver, "one_liner": "用国债抵押借钱变贵了。"}}
        package = {"output_contract": {"dominant_factor_rule": "required"}}
        for changes, valid in (({}, True), ({"id": "VIXCLS"}, False), ({"status": "stale"}, False),
                               ({"comparison_kind": "unchanged"}, False), ({"change": 0}, False)):
            with self.subTest(changes=changes):
                facts = {key: {**row, **changes}}
                errors = []
                _validate_dominant_factor(candidate, package, facts, _unfresh_fact_ids(facts), errors)
                self.assertEqual(valid, not errors)
        candidate["stance"]["dominant_factor"] = {"axis": "undetermined", "kind": "暂无明确主因", "label": "方向未明", "fact_ids": []}
        errors = []
        _validate_dominant_factor(candidate, package, {}, set(), errors)
        self.assertEqual(errors, [])

    def test_primary_driver_evidence_appears_once_on_the_brief(self):
        row = comparison("SOFR")
        key = row["fact_id"]
        stance = {"dominant_factor": {"axis": "funding_price", "kind": "边际变化", "label": "隔夜回购成本上升", "fact_ids": [key]}}
        analysis = {"meta": CAPTURE_META, "stance": stance, "investment_assessment": {"change_fact_ids": [key]}}
        brief = build_daily_brief(analysis, {"catalog": {key: row}, "comparison_facts": [row]})
        self.assertEqual([], brief["evidence"])
        self.assertEqual(key, brief["dominant_factor"]["evidence"][0]["fact_id"])
        self.assertIn("当前主因", brief_markdown(brief))

    def test_changed_evidence_prefers_explicit_comparisons_and_shows_its_dates(self):
        analysis = {"meta": CAPTURE_META, "key_takeaways": [
            {"fact_ids": ["derived:SOFR_ANCHOR", "comparison:BAMLH0A0HYM2"]},
            {"fact_ids": ["derived:SOFR_ANCHOR"]},
        ]}
        facts = {
            "comparison_facts": [comparison("BAMLH0A0HYM2"), comparison("SOFR")],
            "catalog": {"derived:SOFR_ANCHOR": {"base_fact_ids": ["metric:SOFR"]}},
        }
        brief = build_daily_brief(analysis, facts)
        self.assertEqual([item["fact_id"] for item in brief["evidence"]],
                         ["comparison:BAMLH0A0HYM2", "comparison:SOFR"])
        text = brief["evidence"][0]["text"]
        for expected in ("2026-11-19", "2026-11-20", "2026-11-22", "3.52%", "3.76%", "24基点"):
            self.assertIn(expected, text)

    def test_missing_stale_cached_and_future_baselines_never_become_changes(self):
        for changes in ({"status": "stale"}, {"previous_source_status": "cached_after_fetch_failure"},
                        {"previous_package_generated_at_bjt": "2026-11-16"}, {"previous": None}):
            with self.subTest(changes=changes):
                brief = build_daily_brief({"meta": CAPTURE_META, "key_takeaways": [{"fact_ids": ["metric:SOFR"]}],
                                          "investment_assessment": {"change_summary": "有新增观测"}},
                                         {"comparison_facts": [comparison("SOFR", **changes)]})
                self.assertEqual([], brief["evidence"])
                self.assertIn("没有可直接比较", brief["comparison"])

    def test_new_reports_show_only_change_summary_references_in_the_chosen_order(self):
        refs = ["comparison:IORB", "comparison:SOFR"]
        fixed = comparison("IORB", previous=3.76, change=0, previous_as_of="2026-11-20", comparison_kind="unchanged")
        revised = comparison("SOFR", previous_as_of="2026-11-20", comparison_kind="revision_same_observation_date")
        facts = {"comparison_facts": [revised, fixed, comparison("EFFR")]}
        research = {"change_fact_ids": refs, "change_summary": "昨天的融资利率有修订。"}
        analysis = {"meta": CAPTURE_META, "investment_assessment": research,
                    "key_takeaways": [{"fact_ids": ["comparison:EFFR"]}]}
        brief = build_daily_brief(analysis, facts)
        self.assertEqual(refs, [item["fact_id"] for item in brief["evidence"]])
        self.assertEqual(research["change_summary"], brief["comparison"])
        self.assertIn("相同", brief["evidence"][0]["text"])
        self.assertIn("24基点", brief["evidence"][1]["text"])
        research["change_fact_ids"] = []
        self.assertEqual([], build_daily_brief(analysis, facts)["evidence"])

    def test_only_same_dates_and_unchanged_values_replace_older_model_comment(self):
        analysis = {"meta": CAPTURE_META, "investment_assessment": {"change_summary": "已公布新一期数据"}}
        same = comparison("SOFR", previous=3.76, change=0,
                          previous_as_of="2026-11-20", comparison_kind="unchanged")
        self.assertIn("均未变化", build_daily_brief(analysis, {"comparison_facts": [same]})["comparison"])
        new_date = dict(same, previous_as_of="2026-11-19", comparison_kind="new_observation")
        self.assertEqual("已公布新一期数据", build_daily_brief(analysis, {"comparison_facts": [new_date]})["comparison"])

    def test_baseline_must_be_a_distinct_earlier_capture(self):
        analysis = {"meta": CAPTURE_META, "key_takeaways": [{"fact_ids": ["metric:SOFR"]}]}
        for stamp in ("2026-11-24T06:43:15Z", "2026-11-24 14:43:16 UTC+08:00", None, "invalid"):
            with self.subTest(stamp=stamp):
                row = comparison("SOFR", previous_package_generated_at_bjt=stamp)
                brief = build_daily_brief(analysis, {"comparison_facts": [row]})
                self.assertEqual([], brief["evidence"])
                self.assertIn("没有可直接比较", brief["comparison"])
        earlier = comparison("SOFR", previous_package_generated_at_bjt="2026-11-24T06:43:14Z")
        self.assertEqual(1, len(build_daily_brief(analysis, {"comparison_facts": [earlier]})["evidence"]))

    def test_legacy_partials_and_conditional_alert_do_not_drop_the_condition(self):
        analysis = {"investment_assessment": {"equities": {"summary": "融资成本回落"}},
                    "risk_flags": [{"priority": "P0", "text": "融资可能收紧", "condition": "利差继续扩大"}]}
        text = brief_markdown(build_daily_brief(analysis, {}))
        for expected in ("利差继续扩大", "美股", "融资成本回落", "(dashboard.html)"):
            self.assertIn(expected, text)
