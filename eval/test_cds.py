import csv
from datetime import date
import io
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import cds
from scripts.analysis_validator import _collect_facts, _validate_cds_claims
from scripts.evidence import format_fact_evidence
from scripts.pipeline import require_history_complete


def trade(key="1", day="2026-12-14", spread="0.00905"):
    return {"Dissemination Identifier": key, "Action type": "NEWT", "Event type": "TRAD",
            "Underlying Asset Name": "Amazon.com;Inc.", "UPI FISN": "NA/CDS Corp SN Sr",
            "Execution Timestamp": day + "T15:42:00Z", "Expiration Date": "2031-12-20",
            "Package indicator": "FALSE", "Non-standardized term indicator": "FALSE",
            "Notional currency-Leg 1": "USD", "Spread notation-Leg 1": "3", "Spread-Leg 1": spread}


def report(*rows, day="2026-12-14"):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=sorted(cds.FIELDS))
    writer.writeheader()
    writer.writerows(rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("SEC_CUMULATIVE_CREDITS_" + day.replace("-", "_") + ".csv", stream.getvalue())
    return cds.parse_report(buf.getvalue(), date.fromisoformat(day))


def package(stamp="2026-12-15T21:00:00+08:00"):
    return {"generated_at_bjt": stamp, "data": {"facts": {"investment": {"comparison_facts": []}}}}


def attach(p, reports, db=":memory:", prior=None):
    return cds.attach_cds(p, {"version": cds.VERSION, "generated_at_bjt": p["generated_at_bjt"],
                             "reports": reports}, db, prior)


class TestCDS(unittest.TestCase):
    def test_direct_only_and_roll(self):
        invalid = [{"Spread-Leg 1": v} for v in ("", "60.56", "NaN", "0", "-1", "Infinity")]
        invalid += [{"Event type": "NOVA"}, {"Action type": "MODI"}, {"Package indicator": "TRUE"},
                    {"Spread notation-Leg 1": "1"}, {"Notional currency-Leg 1": "EUR"},
                    {"Underlying Asset Name": "Amazon Web Services Inc."}, {"Other payment type": "UFRO"},
                    {"Expiration Date": "2031-06-20"}, {"Execution Timestamp": "2026-12-15T01:00:00Z"}]
        r = report(trade(), *[dict(trade(str(i + 2)), **bad) for i, bad in enumerate(invalid)])
        self.assertEqual([a["bp"] for a in r["trades"]], [90.5])
        self.assertEqual(cds.maturity(date(2026, 3, 19)), date(2030, 12, 20))
        self.assertEqual(cds.maturity(date(2026, 3, 20)), date(2031, 6, 20))
        self.assertEqual(cds.maturity(date(2026, 9, 20)), date(2031, 12, 20))

    def test_replay_withdrawals_duplicates_and_execution_date(self):
        r = report(trade("a", "2026-12-11"), trade("b"), trade("b"), trade("c"))
        for action in ("EROR", "CORR"):
            amendment = {"Action type": action, "Original Dissemination Identifier": "c"}
            series, retired = cds.histories({"2026-12-14": r, "2026-12-15": report(amendment)})
            self.assertEqual(retired, 1)
            self.assertEqual([(p["date"], p["count"]) for p in series["AMZN"]],
                             [("2026-12-14", 1)])
            _, details, _, _ = attach(package(), {"2026-12-14": r})
            self.assertEqual(details["late_disclosures"][0]["executed"], "2026-12-11")

    def test_single_is_level_only_and_failed_reports_are_display_only(self):
        r = report(trade())
        p = package()
        rows, details, charts, readings = attach(p, {"2026-12-14": r})
        self.assertEqual(len(rows), len(cds.NAMES))
        self.assertEqual(len(charts), 1)
        self.assertEqual(readings["AMZN"]["status"], "ok")
        facts, duplicates = _collect_facts(p)
        self.assertFalse(duplicates)
        self.assertEqual(list(facts), ["cds:AMZN:5Y"])
        self.assertIn("仅一笔", format_fact_evidence(facts["cds:AMZN:5Y"]))
        for text, fail in [("Amazon 的 CDS 有一笔成交", False), ("Amazon CDS 走阔", True),
                           ("Oracle CDS 有成交", True), ("Amazon CDS 收盘价", True)]:
            errors = []
            _validate_cds_claims({"text": text, "fact_ids": list(facts)}, facts, errors)
            self.assertEqual(bool(errors), fail)
        _, audit, _, displayed = attach(p, {"2026-12-14": {**r, "status": "Timeout"}})
        self.assertIn("2026-12-14", audit["file_gaps"])
        self.assertEqual(displayed["AMZN"]["status"], "historical")
        self.assertFalse(_collect_facts(p)[0])
        stale = package("2026-12-16T21:00:00+08:00")
        attach(stale, {"2026-12-14": r})
        self.assertNotIn("cds", stale["data"]["facts"]["investment"])
        require_history_complete({"series": rows, "missing": [r["id"] for r in rows]})
        with self.assertRaises(RuntimeError):
            require_history_complete({"series": rows, "missing": ["SOFR"]})

    def test_median_history_and_comparable_dates(self):
        a = "2026-12-11"
        old = report(trade("1", a, "0.007"), trade("2", a, "0.009"), day=a)
        latest = report(trade("3"), trade("4", spread="0.00915"))
        previous = package("2026-12-12T21:00:00+08:00")
        attach(previous, {a: old})
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/"output") as temp:
            db = str(Path(temp)/"test.db")
            p = package()
            reports = {a: old, "2026-12-14": latest}
            _, _, _, readings = attach(p, reports, db, previous)
            self.assertEqual(readings["AMZN"]["change"], 11)
            self.assertEqual(_collect_facts(p)[0]["comparison:cds:AMZN"]["change"], 11)
            conn = sqlite3.connect(db)
            try:
                self.assertEqual(conn.execute("SELECT median_bp FROM cds_history ORDER BY as_of").fetchall(),
                                 [(80.0,), (91.0,)])
            finally:
                conn.close()
            for t in old["trades"]:
                t["maturity"] = "2031-06-20"
            self.assertIsNone(attach(package(), reports)[-1]["AMZN"]["change"])

    def test_network_free_frozen_capture_and_incremental(self):
        stamp = package()["generated_at_bjt"]
        with patch.object(cds, "START", date(2026, 12, 7)), patch.object(cds, "_download", return_value=report()) as get:
            frozen, _ = cds.capture_reports(stamp, None, fetch=True)
            self.assertEqual(get.call_count, 8)
            get.reset_mock()
            self.assertEqual(cds.capture_reports(stamp, frozen, fetch=False)[0], frozen)
            self.assertEqual(cds.capture_reports("different", frozen, fetch=False)[0], {})
            get.assert_not_called()
            cds.capture_reports(stamp, frozen, fetch=True)
            self.assertEqual(get.call_count, 7)
