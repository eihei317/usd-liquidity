"""USD single-name senior CDS. Freeze SEC dissemination records, not quotes or coupons."""
from __future__ import annotations

import csv
import hashlib
import io
import re
import sqlite3
import statistics
import threading
import time
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta, timezone
from decimal import Decimal, InvalidOperation

import requests

from .investment_review import _timestamp

SOURCE = "DTCC SEC 公共成交披露"
URL = "https://pddata.dtcc.com/ppd/api/report/cumulative/sec/SEC_CUMULATIVE_CREDITS_{}.zip"
START = date(2024, 9, 1)  # current public UPI daily archive, earlier files unverified
DAY = timedelta(days=1)
VERSION = 1
NAMES = {"ORCL": "Oracle", "CRWV": "CoreWeave", "META": "Meta", "AMZN": "Amazon",
         "GOOGL": "Alphabet", "MSFT": "Microsoft", "EQIX": "Equinix", "DLR": "Digital Realty"}
# Match the legal reference entity only. Subsidiaries and project loans are not interchangeable.
ENTITIES = {
    "ORACLECORPORATION": "ORCL", "ORACLECORP": "ORCL", "COREWEAVEINC": "CRWV",
    "METAPLATFORMSINC": "META", "AMAZONCOMINC": "AMZN", "ALPHABETINC": "GOOGL",
    "MICROSOFTCORPORATION": "MSFT", "MICROSOFTCORP": "MSFT", "EQUINIXINC": "EQIX",
    "DIGITALREALTYTRUSTLP": "DLR",
}
FIELDS = {"Dissemination Identifier", "Original Dissemination Identifier", "Action type", "Event type",
          "Execution Timestamp", "Expiration Date", "Notional currency-Leg 1", "UPI FISN",
          "Underlying Asset Name", "Package indicator", "Non-standardized term indicator",
          "Spread-Leg 1", "Spread notation-Leg 1", "Other payment type"}


def maturity(day):
    """Standard 5Y CDS2015 tenor rolls on 20 March and 20 September."""
    if day < date(day.year, 3, 20):
        return date(day.year + 4, 12, 20)
    return date(day.year + 5, 6 if day < date(day.year, 9, 20) else 12, 20)


def _trade(row, report_day, counts):
    ticker = ENTITIES.get(re.sub("[^A-Z0-9]", "", row["Underlying Asset Name"].upper()))
    if not ticker or row["UPI FISN"] != "NA/CDS Corp SN Sr":
        return
    if (row["Notional currency-Leg 1"] != "USD" or row["Package indicator"].upper() != "FALSE"
            or row["Non-standardized term indicator"].upper() != "FALSE"
            or row.get("Custom basket indicator", "").upper() == "TRUE"):
        return
    try:
        stamp = row["Execution Timestamp"]
        if not stamp.endswith("Z"):
            raise ValueError
        day = _timestamp(stamp).date()
        expiry = date.fromisoformat(row["Expiration Date"])
    except ValueError:
        counts["invalid_date"] += 1
        return
    if day > report_day or day.weekday() >= 5 or expiry != maturity(day):
        return
    if (not row["Spread-Leg 1"] or row["Spread notation-Leg 1"] != "3"
            or row["Other payment type"] or row.get("Spread-Leg 2")
            or row.get("Post-priced swap indicator", "").lower() == "true"):
        counts["no_unambiguous_spread"] += 1
        return
    # Some records marked decimal contain whole numbers such as 60.56. Never guess units.
    raw = row["Spread-Leg 1"]
    try:
        rate = Decimal(raw)
        if not rate.is_finite() or not Decimal(0) < rate < Decimal("0.5"):
            raise InvalidOperation
    except InvalidOperation:
        counts["invalid_spread"] += 1
        return
    return {"ticker": ticker, "execution": stamp, "maturity": expiry.isoformat(),
            "spread": raw, "notation": "3", "bp": float(rate * 10000),
            "upi": row.get("Unique Product Identifier", "")}


def parse_report(content, day):
    counts = Counter()
    trades, withdrawn = [], set()
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        filename = "SEC_CUMULATIVE_CREDITS_" + day.strftime("%Y_%m_%d") + ".csv"
        if filename not in z.namelist() or z.getinfo(filename).file_size > 128 * 1024 * 1024:
            raise ValueError("unexpected report")
        with io.TextIOWrapper(z.open(filename), encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            headers = next(reader, [])
            if not FIELDS.issubset(headers):
                raise ValueError("unknown disclosure schema")
            pos = {key: headers.index(key) for key in FIELDS}
            for fields in reader:
                if not fields:
                    continue
                if len(fields) != len(headers):
                    raise ValueError("truncated disclosure")
                action = fields[pos["Action type"]]
                original = fields[pos["Original Dissemination Identifier"]]
                if action in ("EROR", "CORR") and original:
                    # Retire the original even when the correction changes its issuer or removes the spread.
                    withdrawn.add(original)
                if action != "NEWT" or fields[pos["Event type"]] != "TRAD":
                    continue
                if fields[pos["UPI FISN"]] != "NA/CDS Corp SN Sr":
                    continue
                row = dict(zip(headers, fields))
                trade = _trade(row, day, counts)
                if trade and row["Dissemination Identifier"]:
                    trades.append({"id": row["Dissemination Identifier"], **trade})
    return {"status": "ok", "sha256": hashlib.sha256(content).hexdigest(),
            "trades": trades, "withdrawn": sorted(withdrawn), "excluded": dict(counts)}


def _download(day, session):
    url = URL.format(day.strftime("%Y_%m_%d"))
    for attempt in range(3):
        try:
            response = session.get(url, timeout=(6, 15))
            if response.status_code == 404:
                return {"status": "not_published"}
            if response.status_code in (403, 429):
                return {"status": "http_" + str(response.status_code)}
            response.raise_for_status()
            return parse_report(response.content, day)
        except (requests.RequestException, zipfile.BadZipFile, ValueError, csv.Error, EOFError) as exc:
            if attempt == 2:
                return {"status": type(exc).__name__}
            time.sleep(1 + attempt)


def capture_reports(stamp, existing, *, fetch, full=False):
    """Re-read recent files for late reports, retaining the original digest for older days."""
    existing = existing or {}
    if existing.get("version") != VERSION:
        existing = {}
    if not fetch:
        return (existing if existing.get("generated_at_bjt") == stamp else {}), None
    end = _timestamp(stamp).astimezone(timezone.utc).date() - DAY
    previous = existing.get("reports", {})
    days = [end - i * DAY for i in range((end - START).days + 1)]
    wanted = [d for d in days if full or (end - d).days < 7 or
              previous.get(d.isoformat(), {}).get("status") not in {"ok", "not_published"}]
    started = time.monotonic()
    guard, local = threading.Lock(), threading.local()
    sessions = []
    active = high = failures = 0
    paused = False

    def job(day):
        nonlocal active, high, failures, paused
        with guard:
            if paused:
                return {"status": "deferred"}, 0
            if not hasattr(local, "session"):
                local.session = requests.Session()
                sessions.append(local.session)
            active += 1
            high = max(high, active)
        begin = time.monotonic()
        result = _download(day, local.session)
        with guard:
            active -= 1
            failures = 0 if result["status"] in ("ok", "not_published") else failures + 1
            if failures >= 10 or result["status"] in ("http_403", "http_429"):
                paused = True
        return result, round(time.monotonic() - begin, 3)

    reports = {d.isoformat(): previous[d.isoformat()] for d in days if d.isoformat() in previous}
    timings = []
    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for i, (day, (entry, seconds)) in enumerate(zip(wanted, pool.map(job, wanted))):
                key = day.isoformat()
                if entry["status"] != "ok" and reports.get(key, {}).get("sha256"):
                    entry = {**reports[key], **entry}  # historical only, unavailable for current analysis
                reports[key] = entry
                timings.append({"name": key, "seconds": seconds, "status": entry["status"]})
                if i % 50 == 0 or i + 1 == len(wanted):
                    print(f"[cds] {i+1}/{len(wanted)} {key} {entry['status']}", flush=True)
    finally:
        for session in sessions:
            session.close()
    return ({"version": VERSION, "generated_at_bjt": stamp, "reports": dict(sorted(reports.items()))},
            {"observed_concurrency": high, "seconds": round(time.monotonic() - started, 3), "jobs": timings})


def histories(reports):
    """Replay corrections across files before grouping trades by execution date (UTC)."""
    removed, trades = set(), {}
    for report_day, report in reports.items():
        removed.update(report.get("withdrawn", []))
        for trade in report.get("trades", []):
            # Late batch reports can repeat old transactions under new IDs. Their raw rows
            # stay in the capture, outside the series of trades disclosed on execution day.
            if trade["execution"][:10] != report_day:
                continue
            key = trade["id"]
            if key in trades and trades[key] != trade:
                removed.add(key)
            trades[key] = trade
    daily = defaultdict(list)
    for key, trade in trades.items():
        if key not in removed:
            daily[trade["ticker"], trade["execution"][:10], trade["maturity"]].append(trade["bp"])
    series = {ticker: [] for ticker in NAMES}
    for (ticker, day, expiry), values in sorted(daily.items()):
        series[ticker].append({"date": day, "maturity": expiry, "value": round(statistics.median(values), 6),
                               "count": len(values)})
    return series, len(removed.intersection(trades))


def _persist(db, series):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS cds_history (
            ticker TEXT NOT NULL, as_of TEXT NOT NULL, maturity TEXT NOT NULL,
            median_bp REAL NOT NULL, trade_count INTEGER NOT NULL, PRIMARY KEY(ticker, as_of))""")
        conn.execute("DELETE FROM cds_history")
        conn.executemany("INSERT INTO cds_history VALUES (?,?,?,?,?)",
                         ((ticker, p["date"], p["maturity"], p["value"], p["count"])
                          for ticker, points in series.items() for p in points))


def _comparable(current, previous):
    return (current["maturity"] == previous["maturity"] and min(current["count"], previous["count"]) >= 2
            and 0 < (date.fromisoformat(current["date"]) - date.fromisoformat(previous["date"])).days <= 7)


def _fact(ticker, points):
    latest = points[-1]
    previous = points[-2] if len(points) > 1 and _comparable(latest, points[-2]) else None
    return {"fact_id": f"cds:{ticker}:5Y", "id": ticker, "name": NAMES[ticker] + " 五年期美元 CDS 成交利差",
            "measurement": "senior_usd_5y_trade_median", "role": "market_confirmation",
            "value": latest["value"], "unit": "bp", "as_of": latest["date"], "maturity": latest["maturity"],
            "trade_count": latest["count"], "frequency": "sparse trades", "source": SOURCE,
            "source_url": URL.format(latest["date"].replace("-", "_")), "source_status": "ok", "status": "ok",
            "previous": previous["value"] if previous else None,
            "previous_as_of": previous["date"] if previous else None,
            "change": round(latest["value"] - previous["value"], 6) if previous else None}


def _comparison(fact, previous_package, stamp):
    from .investment_facts import _comparison_fact
    previous_package = previous_package or {}
    old = previous_package.get("data", {}).get("facts", {}).get("investment", {}).get("cds", {}).get(fact["id"])
    if not old or fact["previous_as_of"] is None or fact["previous_as_of"] != old.get("as_of"):
        return
    if (any(old.get(k) != fact[k] for k in ("fact_id", "measurement", "unit", "maturity", "source"))
            or old.get("trade_count", 0) < 2 or old.get("value") != fact["previous"]):
        return
    prior = previous_package["generated_at_bjt"]
    if _timestamp(prior) < _timestamp(stamp):
        row = _comparison_fact("cds:" + fact["id"], fact, old, stamp[:10], prior[:10], prior)
        if row and row["status"] == "ok":
            return row


def attach_cds(package, capture, db, previous_package=None):
    stamp = package["generated_at_bjt"]
    investment = package["data"]["facts"]["investment"]
    investment.pop("cds", None)
    if not capture or capture.get("generated_at_bjt") != stamp or capture.get("version") != VERSION:
        return [], {}, [], {}
    cutoff = _timestamp(stamp).astimezone(timezone.utc).date() - DAY
    session = cutoff
    while session.weekday() >= 5:
        session -= DAY
    reports = {d: report for d, report in capture["reports"].items() if d <= cutoff.isoformat()}
    series, retired = histories(reports)
    failures = {d: row["status"] for d, row in reports.items() if row["status"] != "ok"}
    counts = Counter()
    for report in reports.values():
        counts.update(report.get("excluded", {}))
    details = {"start": START.isoformat(), "through": cutoff.isoformat(), "target": session.isoformat(),
               "files_ok": len(reports) - len(failures), "file_gaps": failures,
               "excluded": dict(counts), "retired": retired, "no_observation": {}}
    details["late_disclosures"] = [{"ticker": t["ticker"], "executed": t["execution"][:10], "reported": d}
                                   for d, report in reports.items() for t in report.get("trades", [])
                                   if t["execution"][:10] != d]
    days = sorted(k for k in reports if date.fromisoformat(k).weekday() < 5 and k not in failures)
    audit, readings, usable, charts = [], {}, {}, []
    for ticker, points in series.items():
        fid = f"cds:{ticker}:5Y"
        name = NAMES[ticker] + " 五年期美元 CDS"
        observed = {point["date"] for point in points}
        details["no_observation"][ticker] = [k for k in days if k not in observed]
        audit.append({"id": fid, "kind": "cds", "name": name, "source": SOURCE, "optional": True,
                      "observations": len(points), "first": points[0]["date"] if points else None,
                      "last": points[-1]["date"] if points else None,
                      "status": "history_available" if len(points) >= 2 else "missing_history"})
        if not points:
            continue
        # An unavailable file cannot establish either endpoint or continuity between them.
        compare = len(points) > 1 and not any(points[-2]["date"] <= d <= points[-1]["date"]
                                              and date.fromisoformat(d).weekday() < 5 for d in failures)
        fact = _fact(ticker, points if compare else points[-1:])
        # A sparse print is not a standing quote. Only the last completed weekday is current.
        if fact["as_of"] == session.isoformat() and fact["as_of"] in days:
            usable[ticker] = fact
            comparison = _comparison(fact, previous_package, stamp)
            if comparison:
                investment["comparison_facts"].append(comparison)
        readings[ticker] = {**fact, "status": "ok" if ticker in usable else "historical"}
    if usable:
        investment["cds"] = usable
    _persist(db, series)
    for ticker, points in series.items():
        if not points:
            continue
        fact = readings[ticker]
        charts.append({"id": "cds_" + ticker, "title": NAMES[ticker], "chart_type": "scatter", "unit": "bp",
                       "series": [{"id": fact["fact_id"], "label": "成交利差中位数",
                                   "points": points, "y_axis": "y"}]})
    return audit, details, charts, readings
