"""Offline checks for the model invocation, repair path and research contract."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import codex_analysis as runner, pipeline
from scripts.analysis import analysis_output_contract
from scripts.analysis_validator import ANALYSIS_JSON_SCHEMA
from scripts.investment_contract import focus_assets, validate_investment


class AstraAnalysis(unittest.TestCase):
    def test_uncertain_attribution_cannot_mask_a_promise(self):
        def check(text):
            value = {"investment_assessment": {"market_focus": {"reason": text}}}
            errors = validate_investment(value, {"research_version": pipeline.RESEARCH_VERSION}, {})
            return [error for error in errors if "收益承诺" in error]

        uncertain = "尚不能确定下跌由哪项因素引起"
        self.assertFalse(check(uncertain))
        self.assertFalse(check("现有数据无法确定上涨的原因。"))
        for claim in ("明天确定上涨", "确定下跌", "必涨", "必跌", "稳赚", "保证收益"):
            with self.subTest(claim=claim):
                self.assertTrue(check(claim))
                self.assertTrue(check(uncertain + "，但后市" + claim))

    def test_focus_and_schema_summary(self):
        package = {"research_version": pipeline.RESEARCH_VERSION, "data": {"facts": {
            "investment": {"market_facts": [{"fact_id": "market:CBBTCUSD:level", "status": "ok", "value": 1}]}}}}
        self.assertEqual(set(focus_assets(package)), {"market_focus", "btc_focus"})
        package["research_version"] = "3.7"
        self.assertEqual(set(focus_assets(package)), {"market_focus"})
        fields = ANALYSIS_JSON_SCHEMA["properties"]
        summary = analysis_output_contract()["json_schema_summary"]
        for name, schema in (
            ("axis_item", fields["axis_assessment"]["properties"]["funding_price"]),
            ("horizon_item", fields["horizon_assessment"]["properties"]["tactical"]),
            ("key_takeaway_item", fields["key_takeaways"]["items"]),
            ("risk_flag_item", fields["risk_flags"]["items"]),
        ):
            self.assertEqual(set(summary[name]), set(schema["properties"]))

    def test_high_effort_preserved_when_evidence_needs_repair(self):
        package = {"generated_at_bjt": "2026-12-31 10:00:00 UTC+08:00",
                   "data": {"facts": {}}, "output_contract": {}}
        prompts = []

        def launch(command, **kwargs):
            self.assertEqual(command[command.index("--model") + 1], "gpt-6.3-astra")
            self.assertEqual(command[command.index("--effort") + 1], "high")
            schema = pipeline.read(Path(command[command.index("--output-schema") + 1]))
            self.assertEqual(schema["properties"]["meta"]["properties"]["model"]["enum"], ["gpt-6.3-astra"])
            candidate = {"meta": {"model": "gpt-6.3-astra"}}
            if not prompts:
                candidate["key_takeaways"] = [{"fact_ids": [], "evidence_refs": [{"fact_id": "metric:BAD"}]}]
            pipeline.atomic(Path(command[command.index("--output-last-message") + 1]), candidate)
            return Mock(returncode=0, communicate=lambda text, timeout: prompts.append(text))

        with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
            root = Path(folder)
            stack.enter_context(patch.object(runner, "ROOT", root))
            stack.enter_context(patch.object(runner.shutil, "which", return_value="codex"))
            stack.enter_context(patch.object(runner.subprocess, "run", return_value=Mock(
                returncode=0, stdout="Logged in using ChatGPT", stderr="")))
            stack.enter_context(patch.object(runner.subprocess, "Popen", side_effect=launch))
            stack.enter_context(patch.object(runner, "validate_analysis", return_value=[]))
            publish = stack.enter_context(patch.object(runner, "publish_analysis_candidate", return_value=[]))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            pipeline.atomic(root / "input.json", package)
            self.assertEqual(runner.analyze(root / "input.json", root / "result.json"), 0)
            publish.assert_called_once()
            self.assertEqual(len(prompts), 2)
            self.assertIn("metric:BAD", prompts[1])
            for text in prompts:
                self.assertIn("gpt-6.3-astra", text)
                self.assertEqual(json.loads(text.split("<fact_package>")[1].split("</fact_package>")[0]), package)
            report = pipeline.read(next(root.rglob("report.json")))
            self.assertEqual((report["model"], report["reasoning_effort"]), ("gpt-6.3-astra", "high"))
            self.assertTrue(report["attempts"][0]["validation_errors"])
            self.assertEqual(report["attempts"][1]["validation_errors"], [])
