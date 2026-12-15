"""All fetch_* data-fetching functions (NY Fed, FRED, Treasury, OFR, CFTC)."""

from __future__ import annotations

import concurrent.futures
import csv
import io
import json
import math
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from .utils import (
    BJT,
    UTC,
    USER_AGENT,
    Metric,
    append_tga_history,
    error_metric,
    fiscal_amount_to_bn,
    get_fred_api_key,
    http_get_bytes,
    http_get_json,
    http_get_text,
    make_metric,
    metric_map,
    normalize_fred_value,
    parse_date_guess,
    read_tga_history,
    redact_url_secret,
    safe_float,
    walk_dicts,
)


def extract_nyfed_observations(payload: Any) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    for d in walk_dicts(payload):
        keys = set(d.keys())
        has_date = bool(keys & {"effectiveDate", "date", "businessDate", "referenceDate"})
        has_rate = bool(keys & {"percentRate", "rate", "averageRate", "ratePercent"})
        if has_date and has_rate:
            candidates.append(d)
    return candidates


def fetch_nyfed_rate(metric_id: str, name: str, secured: bool) -> Metric:
    market = "secured" if secured else "unsecured"
    url = f"https://markets.newyorkfed.org/api/rates/{market}/{metric_id}/search.json?startDate=2000-01-01&endDate={datetime.now(UTC).date().isoformat()}"
    try:
        payload = http_get_json(url)
        records = extract_nyfed_observations(payload)
        parsed: List[Tuple[str, float, Dict[str, Any]]] = []
        for rec in records:
            date = parse_date_guess(rec.get("effectiveDate") or rec.get("date") or rec.get("businessDate") or rec.get("referenceDate"))
            value = safe_float(rec.get("percentRate") or rec.get("rate") or rec.get("averageRate") or rec.get("ratePercent"))
            if date and value is not None:
                parsed.append((date, value, rec))
        parsed = sorted(parsed, key=lambda x: x[0])
        latest = (parsed[-1][0], parsed[-1][1]) if parsed else None
        previous = (parsed[-2][0], parsed[-2][1]) if len(parsed) >= 2 else None
        extra = {"raw_latest": parsed[-1][2], "history": [{"date":d,"value":v} for d,v,_ in parsed], "policy_history": [{"date":d,"value":rec["targetRateTo"]} for d,v,rec in parsed if rec.get("targetRateTo") is not None]} if parsed else {}
        return make_metric(metric_id.upper(), name, "银行间/回购融资", latest, previous, "%", "daily T+1", "NY Fed Markets API", url, extra=extra)
    except Exception as exc:
        return error_metric(metric_id.upper(), name, "银行间/回购融资", "%", "daily T+1", "NY Fed Markets API", url, exc)


def fetch_nyfed_sofr_volume() -> Metric:
    """Fetch SOFR transaction volume from the NY Fed reference-rate record."""
    url = f"https://markets.newyorkfed.org/api/rates/secured/sofr/search.json?startDate=2000-01-01&endDate={datetime.now(UTC).date().isoformat()}"
    try:
        payload = http_get_json(url)
        records = extract_nyfed_observations(payload)
        parsed: List[Tuple[str, float, Dict[str, Any]]] = []
        for rec in records:
            date = parse_date_guess(rec.get("effectiveDate") or rec.get("date") or rec.get("businessDate") or rec.get("referenceDate"))
            value = safe_float(rec.get("volumeInBillions"))
            if date and value is not None:
                parsed.append((date, value, rec))
        parsed = sorted(parsed, key=lambda x: x[0])
        latest = (parsed[-1][0], parsed[-1][1]) if parsed else None
        previous = (parsed[-2][0], parsed[-2][1]) if len(parsed) >= 2 else None
        extra = {"raw_latest": parsed[-1][2], "history": [{"date": d, "value": v} for d, v, _ in parsed]} if parsed else {}
        notes = "SOFR transaction volume reported by NY Fed in billions of dollars; use with SOFR-Policy spread to estimate price × size impact."
        return make_metric("SOFR_VOLUME", "SOFR transaction volume", "回购融资/市场深度", latest, previous, "USD bn", "daily T+1", "NY Fed Markets API", url, notes=notes, extra=extra)
    except Exception as exc:
        return error_metric("SOFR_VOLUME", "SOFR transaction volume", "回购融资/市场深度", "USD bn", "daily T+1", "NY Fed Markets API", url, exc)


def fetch_fred_series(series_id: str, name: str, category: str, unit: str, frequency: str) -> Metric:
    from .history_cache import prepare, finish
    plan = prepare("fred:"+series_id, "FRED API" if get_fred_api_key() else "FRED CSV", unit)
    start_date = plan["start"]
    source_page_url = f"https://fred.stlouisfed.org/series/{series_id}"
    api_key = get_fred_api_key()
    if api_key:
        # limit 必须远大于 2：最新交易日紧跟市场假期时，FRED 仍会给假期日期发一条
        # value="." 的 observation 占位；limit=2 会把真实上一交易日顶出窗口，导致 previous=None。
        # 拉足够多的近期 observation，过滤 "." 后取最后两条有效行即可得到正确的 previous。
        params = urllib.parse.urlencode({"series_id": series_id, "api_key": api_key, "file_type": "json", "sort_order": "desc", "limit": 100000, "observation_start": start_date})
        url = f"https://api.stlouisfed.org/fred/series/observations?{params}"
        source = "FRED API"
    else:
        params = urllib.parse.urlencode({"id": series_id, "cosd": start_date})
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?{params}"
        source = "FRED CSV"
    try:
        rows: List[Tuple[str, float]] = []
        if api_key:
            payload = http_get_json(url, timeout=12, retries=2)
            observations = payload.get("observations", []) if isinstance(payload, dict) else []
            for row in observations:
                date = parse_date_guess(row.get("date"))
                value = safe_float(row.get("value"))
                if date and value is not None:
                    rows.append((date, normalize_fred_value(series_id, value, unit)))
        else:
            text = http_get_text(url, timeout=15, retries=1)
            reader = csv.DictReader(io.StringIO(text))
            for row in reader:
                date = parse_date_guess(row.get("observation_date") or row.get("DATE") or row.get("date"))
                value = safe_float(row.get(series_id) or row.get("VALUE") or row.get("value"))
                if date and value is not None:
                    rows.append((date, normalize_fred_value(series_id, value, unit)))
        rows, history_meta = finish(plan, rows)
        latest = rows[-1] if rows else None
        previous = rows[-2] if len(rows) >= 2 else None
        return make_metric(series_id, name, category, latest, previous, unit, frequency, source, source_page_url, extra={"fetch_url": redact_url_secret(url), **history_meta, "history": [{"date": d, "value": v} for d,v in rows]})
    except Exception as exc:
        safe_exc = RuntimeError(str(exc).replace(api_key, "REDACTED")) if api_key else exc
        metric = error_metric(series_id, name, category, unit, frequency, source, source_page_url, safe_exc)
        metric.extra = {"fetch_url": redact_url_secret(url)}
        return metric


def fetch_treasury_par_yield_curve(year=None) -> Dict[str, Any]:
    """Fetch SAME-DAY Treasury par yield curve from Treasury.gov (released ~4pm ET same day).

    Faster than FRED daily constant-maturity series (which are T+1). Returns a dict of
    Metric objects keyed by the same ids used downstream (DGS1/DGS2/DGS3/DGS5/DGS7/DGS10/DGS3MO
    plus computed T10Y2Y/T10Y3M), so signals/prompt/frontend are unaffected. FRED remains the
    fallback for these ids in fetch_all_metrics. Returns {} on any failure.
    """
    year = year or datetime.now(UTC).year
    url = (
        f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
        f"daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
        f"&field_tdr_date_value={year}&page&_format=csv"
    )
    try:
        text = http_get_text(url, timeout=15, retries=2)
        rows = [r for r in csv.reader(io.StringIO(text)) if r and any(c.strip() for c in r)]
        if len(rows) < 3:
            return {}
        header = [h.strip().strip('"') for h in rows[0]]
        col_map = {"1 Yr": "DGS1", "2 Yr": "DGS2", "3 Yr": "DGS3",
                   "5 Yr": "DGS5", "7 Yr": "DGS7",
                   "10 Yr": "DGS10", "3 Mo": "DGS3MO"}
        col_to_mid = {name: col_map[name] for name in col_map if name in header}
        col_index = {name: header.index(name) for name in col_to_mid}
        if not col_to_mid:
            return {}
        name_map = {"DGS1": "1年期国债收益率", "DGS2": "2年期国债收益率",
                    "DGS3": "3年期国债收益率", "DGS5": "5年期国债收益率",
                    "DGS7": "7年期国债收益率", "DGS10": "10年期国债收益率",
                    "DGS3MO": "3个月期国债收益率"}

        def parse_row(row):
            out: Dict[str, Tuple[str, float]] = {}
            d = parse_date_guess(row[0])
            if not d:
                return out
            for name in col_to_mid:
                i = col_index[name]
                if i < len(row):
                    v = safe_float(row[i])
                    if v is not None:
                        out[col_to_mid[name]] = (d, v)
            return out

        latest = parse_row(rows[1])          # most recent (CSV is date-descending)
        previous = parse_row(rows[2]) if len(rows) > 2 else {}
        history_by_mid: Dict[str, List[Tuple[str, float]]] = {metric_id: [] for metric_id in col_map.values()}
        for raw_row in rows[1:]:
            parsed_row = parse_row(raw_row)
            for metric_id, point in parsed_row.items():
                history_by_mid.setdefault(metric_id, []).append(point)
        result: Dict[str, Any] = {}
        for name in col_to_mid:
            mid = col_to_mid[name]
            if mid in latest:
                result[mid] = make_metric(
                    mid, name_map.get(mid, mid), "国债收益率/曲线",
                    latest[mid], previous.get(mid), "%",
                    "daily / same-day (Treasury 4pm ET)",
                    "Treasury.gov Daily Par Yield Curve", url,
                    notes="同日源：Treasury.gov 每日国债收益率曲线，约美东16:00发布，比FRED T+1快一天；FRED为兜底",
                    extra={
                        "history": [
                            {"date": date, "value": value}
                            for date, value in sorted(history_by_mid.get(mid, []), key=lambda item: item[0])
                        ]
                    },
                )
        # curve spreads computed from same-day levels
        d10, d2, d3m = result.get("DGS10"), result.get("DGS2"), result.get("DGS3MO")
        if d10 and d2 and d10.value is not None and d2.value is not None:
            sp = d10.value - d2.value
            psp = (d10.previous - d2.previous) if (d10.previous is not None and d2.previous is not None) else None
            result["T10Y2Y"] = make_metric(
                "T10Y2Y", "10Y-2Y Treasury spread", "国债收益率/曲线",
                (d10.as_of, sp),
                (d10.previous_as_of, psp) if psp is not None else None, "%",
                "daily / same-day (Treasury 4pm ET)",
                "Treasury.gov Daily Par Yield Curve", url,
                notes="由同日 DGS10-DGS2 计算",
            )
        if d10 and d3m and d10.value is not None and d3m.value is not None:
            sp = d10.value - d3m.value
            psp = (d10.previous - d3m.previous) if (d10.previous is not None and d3m.previous is not None) else None
            result["T10Y3M"] = make_metric(
                "T10Y3M", "10Y-3M Treasury spread", "国债收益率/曲线",
                (d10.as_of, sp),
                (d10.previous_as_of, psp) if psp is not None else None, "%",
                "daily / same-day (Treasury 4pm ET)",
                "Treasury.gov Daily Par Yield Curve", url,
                notes="由同日 DGS10-DGS3MO 计算",
            )
        return result
    except Exception:
        return {}


def fetch_treasury_par_real_yield_curve(year=None) -> Dict[str, Metric]:
    """Fetch same-day Treasury par real yields for the official 5Y/7Y/10Y tenors."""
    year = year or datetime.now(UTC).year
    url = (
        f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
        f"daily-treasury-rates.csv/{year}/all?type=daily_treasury_real_yield_curve"
        f"&field_tdr_date_value={year}&page&_format=csv"
    )
    try:
        text = http_get_text(url, timeout=15, retries=2)
        reader = csv.DictReader(io.StringIO(text))
        parsed: Dict[str, List[Tuple[str, float]]] = {"DFII5": [], "DFII7": [], "DFII10": []}
        column_map = {"DFII5": "5 YR", "DFII7": "7 YR", "DFII10": "10 YR"}
        for row in reader:
            date = parse_date_guess(row.get("Date") or row.get("DATE"))
            if not date:
                continue
            for metric_id, column in column_map.items():
                value = safe_float(row.get(column))
                if value is not None:
                    parsed[metric_id].append((date, value))
        names = {
            "DFII5": "5-year Treasury inflation-indexed security real yield",
            "DFII7": "7-year Treasury inflation-indexed security real yield",
            "DFII10": "10-year Treasury inflation-indexed security real yield",
        }
        result: Dict[str, Metric] = {}
        for metric_id, rows in parsed.items():
            rows = sorted(rows, key=lambda item: item[0])
            if not rows:
                continue
            result[metric_id] = make_metric(
                metric_id,
                names[metric_id],
                "国债实际收益率/通胀补偿",
                rows[-1],
                rows[-2] if len(rows) >= 2 else None,
                "%",
                "daily / same-day (Treasury 4pm ET)",
                "Treasury.gov Daily Par Real Yield Curve",
                url,
                notes=(
                    "Treasury official par real constant-maturity yield. Official daily real tenors start at 5Y; "
                    "there are no same-method official 1Y/3Y real constant-maturity rates."
                ),
                extra={"history": [{"date": date, "value": value} for date, value in rows]},
            )
        return result
    except Exception:
        return {}


def _xlsx_sheet_rows(content: bytes, sheet_name: str) -> List[List[str]]:
    """Read primitive cell values from one XLSX sheet using only the standard library."""
    spreadsheet_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    relationship_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    ns = {"m": spreadsheet_ns}
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for item in root.findall("m:si", ns):
                shared_strings.append("".join(node.text or "" for node in item.iter(f"{{{spreadsheet_ns}}}t")))
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {item.attrib["Id"]: item.attrib["Target"] for item in relationships}
        target = None
        sheets = workbook.find("m:sheets", ns)
        if sheets is not None:
            for sheet in sheets:
                if sheet.attrib.get("name") == sheet_name:
                    rel_id = sheet.attrib.get(f"{{{relationship_ns}}}id")
                    target = targets.get(rel_id or "")
                    break
        if not target:
            raise ValueError(f"XLSX sheet missing: {sheet_name}")
        sheet_path = target.lstrip("/")
        if not sheet_path.startswith("xl/"):
            sheet_path = f"xl/{sheet_path}"
        sheet_root = ET.fromstring(archive.read(sheet_path))
        output: List[List[str]] = []
        for row in sheet_root.findall(".//m:sheetData/m:row", ns):
            values: Dict[int, str] = {}
            for cell in row.findall("m:c", ns):
                reference = cell.attrib.get("r", "A1")
                match = re.match(r"([A-Z]+)", reference)
                if not match:
                    continue
                column = 0
                for letter in match.group(1):
                    column = column * 26 + (ord(letter) - 64)
                value_node = cell.find("m:v", ns)
                value = value_node.text if value_node is not None and value_node.text is not None else ""
                if cell.attrib.get("t") == "s" and value:
                    value = shared_strings[int(value)]
                elif cell.attrib.get("t") == "inlineStr":
                    value = "".join(node.text or "" for node in cell.iter(f"{{{spreadsheet_ns}}}t"))
                values[column - 1] = value
            if values:
                output.append([values.get(index, "") for index in range(max(values) + 1)])
        return output


def _excel_serial_date(value: Any) -> Optional[str]:
    serial = safe_float(value)
    if serial is None:
        return parse_date_guess(value)
    try:
        return (datetime(1899, 12, 30) + timedelta(days=serial)).date().isoformat()
    except (OverflowError, ValueError):
        return None


def fetch_frbsf_term_premium_metrics() -> List[Metric]:
    """Fetch FRBSF CR-model expected short-rate and term-premium decompositions."""
    source_page = "https://www.frbsf.org/research-and-insights/data-and-indicators/treasury-yield-premiums/"
    fetch_url = "https://www.frbsf.org/wp-content/uploads/FRBSF_Term_Web_Chart_Data.xlsx"
    specs = [
        ("Two_year_decomposition", "FRBSF_EXPECTED_SHORT_2Y", "FRBSF average expected overnight rate over next 2 years", 2),
        ("Two_year_decomposition", "FRBSF_TERM_PREMIUM_2Y", "FRBSF 2-year Treasury term premium", 3),
        ("Ten_year_decomposition", "FRBSF_EXPECTED_SHORT_10Y", "FRBSF average expected overnight rate over next 10 years", 2),
        ("Ten_year_decomposition", "FRBSF_TERM_PREMIUM_10Y", "FRBSF 10-year Treasury term premium", 3),
    ]
    try:
        content = http_get_bytes(fetch_url, timeout=30, retries=2)
        rows_by_sheet = {
            sheet_name: _xlsx_sheet_rows(content, sheet_name)
            for sheet_name in {spec[0] for spec in specs}
        }
        metrics: List[Metric] = []
        for sheet_name, metric_id, name, column_index in specs:
            parsed: List[Tuple[str, float]] = []
            for row in rows_by_sheet.get(sheet_name, [])[1:]:
                if len(row) <= column_index:
                    continue
                date = _excel_serial_date(row[0])
                value = safe_float(row[column_index])
                if date and value is not None:
                    parsed.append((date, value))
            parsed = sorted(parsed, key=lambda item: item[0])
            latest = parsed[-1] if parsed else None
            previous = parsed[-2] if len(parsed) >= 2 else None
            notes = (
                "FRBSF Christensen-Rudebusch affine term-structure model estimate. "
                "This is a model-implied risk-neutral decomposition, not a survey consensus or directly traded futures price."
            )
            metrics.append(
                make_metric(
                    metric_id,
                    name,
                    "市场预期/期限溢价",
                    latest,
                    previous,
                    "%",
                    "daily / model estimate",
                    "FRBSF Christensen-Rudebusch Model",
                    source_page,
                    status="ok" if latest else "unavailable",
                    notes=notes,
                    extra={
                        "fetch_url": fetch_url,
                        "sheet": sheet_name,
                        "history": [{"date": date, "value": value} for date, value in parsed],
                    },
                )
            )
        return metrics
    except Exception as exc:
        return [
            error_metric(
                metric_id,
                name,
                "市场预期/期限溢价",
                "%",
                "daily / model estimate",
                "FRBSF Christensen-Rudebusch Model",
                source_page,
                exc,
            )
            for _, metric_id, name, _ in specs
        ]


def fetch_tga() -> Metric:
    url = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/dts/operating_cash_balance?sort=-record_date&page[size]=10000&filter=account_type:eq:Treasury%20General%20Account%20(TGA)%20Closing%20Balance"
    try:
        payload = http_get_json(url, timeout=30, retries=2)
        records = payload.get("data", []) if isinstance(payload, dict) else []
        pages=int(payload.get('meta',{}).get('total-pages',1))
        for page in range(2,pages+1):
            extra_page=http_get_json(url+'&page[number]='+str(page),timeout=30,retries=2)
            if not extra_page.get('data'):raise ValueError('Empty history page before reported end')
            records.extend(extra_page['data'])
        parsed: List[Tuple[str, float]] = []
        for rec in records:
            account_type = str(rec.get("account_type", ""))
            if "Closing Balance" not in account_type:
                continue
            date = parse_date_guess(rec.get("record_date"))
            raw_value = safe_float(rec.get("open_today_bal"))
            if raw_value is None:
                raw_value = safe_float(rec.get("close_today_bal"))
            value = fiscal_amount_to_bn(raw_value)
            if date and value is not None:
                parsed.append((date, value))
        parsed = sorted(set(parsed), key=lambda x: x[0])
        if not parsed:
            return error_metric("TGA", "Treasury General Account / operating cash balance", "Fed负债端", "USD bn", "daily T+1", "Treasury FiscalData", url, Exception("no data"))
        for d, v in parsed:
            append_tga_history(d, v)
        latest_date, latest_value = parsed[-1]
        # Current comparisons and windows use this response only.  The legacy
        # cache remains an archive, never an alternative source of prior values.
        previous = parsed[-2] if len(parsed) >= 2 else None
        raw_latest = next((rec for rec in records if parse_date_guess(rec.get("record_date")) == latest_date
                           and "Closing Balance" in str(rec.get("account_type", ""))), {})
        extra = {"raw_latest": raw_latest, "history": [{"date": d, "value": v} for d, v in parsed]}
        metric = make_metric("TGA", "Treasury General Account closing balance", "Fed负债端",
                            (latest_date, latest_value), previous,
                            "USD bn", "daily T+1", "Treasury FiscalData", url, extra=extra)
        return metric
    except Exception as exc:
        return error_metric("TGA", "Treasury General Account / operating cash balance", "Fed负债端", "USD bn", "daily T+1", "Treasury FiscalData", url, exc)


def fetch_nyfed_rrp(lookback_days: int = 120) -> Metric:
    end = datetime.now(UTC).date()
    start = end - timedelta(days=lookback_days)
    params = urllib.parse.urlencode({"startDate": start.isoformat(), "endDate": end.isoformat()})
    url = f"https://markets.newyorkfed.org/api/rp/reverserepo/propositions/search.json?{params}"
    try:
        payload = http_get_json(url)
        operations = []
        if isinstance(payload, dict):
            operations = payload.get("repo", {}).get("operations", [])
        parsed: List[Tuple[str, float, Dict[str, Any]]] = []
        for rec in operations:
            date = parse_date_guess(rec.get("operationDate"))
            value = safe_float(rec.get("totalAmtAccepted"))
            if date and value is not None:
                parsed.append((date, value / 1_000_000_000.0, rec))
        parsed = sorted(parsed, key=lambda x: x[0])
        latest = (parsed[-1][0], parsed[-1][1]) if parsed else None
        previous = (parsed[-2][0], parsed[-2][1]) if len(parsed) >= 2 else None
        extra = {"raw_latest": parsed[-1][2], "lookback_days": lookback_days,
                 "history": [{"date": d, "value": v} for d, v, _ in parsed]} if parsed else {"lookback_days": lookback_days}
        status = "ok" if latest else "unavailable"
        notes = "NY Fed reverse repo accepted amount; replaces FRED RRPONTSYD when FRED is slow or unavailable"
        return make_metric("RRPONTSYD", "Overnight Reverse Repo accepted amount", "Fed负债端", latest, previous, "USD bn", "daily T+1", "NY Fed Markets API", url, status=status, notes=notes, extra=extra)
    except Exception as exc:
        return error_metric("RRPONTSYD", "Overnight Reverse Repo accepted amount", "Fed负债端", "USD bn", "daily T+1", "NY Fed Markets API", url, exc)


def fetch_soma_summary() -> Metric:
    url = "https://markets.newyorkfed.org/api/soma/summary.json"
    try:
        payload = http_get_json(url)
        records = list(walk_dicts(payload))
        parsed: List[Tuple[str, float, Dict[str, Any]]] = []
        for rec in records:
            date = parse_date_guess(rec.get("asOfDate") or rec.get("as_of_date") or rec.get("effectiveDate") or rec.get("date"))
            value = None
            for key in ("totalParValue", "parValue", "total", "value", "amount"):
                value = safe_float(rec.get(key))
                if value is not None:
                    break
            if date and value is not None:
                if abs(value) > 1_000_000_000:
                    value = value / 1_000_000_000.0
                elif abs(value) > 10_000:
                    value = value / 1_000.0
                parsed.append((date, value, rec))
        parsed = sorted(parsed, key=lambda x: x[0])
        latest = (parsed[-1][0], parsed[-1][1]) if parsed else None
        previous = (parsed[-2][0], parsed[-2][1]) if len(parsed) >= 2 else None
        extra = {"raw_latest": parsed[-1][2], "history": [{"date": d, "value": v} for d, v, _ in parsed]} if parsed else {}
        status = "ok" if latest else "unavailable"
        notes = "SOMA endpoint schema may change; use as weekly QT background" if latest else "Could not extract numeric SOMA summary from endpoint"
        return make_metric("SOMA", "SOMA holdings / QT background", "Fed负债端", latest, previous, "USD bn", "weekly", "NY Fed Markets API", url, status=status, notes=notes, extra=extra)
    except Exception as exc:
        return error_metric("SOMA", "SOMA holdings / QT background", "Fed负债端", "USD bn", "weekly", "NY Fed Markets API", url, exc)


def fetch_treasury_auctions(lookback_days: int) -> Metric:
    end = datetime.now(UTC).date()
    start = end - timedelta(days=lookback_days)
    params = urllib.parse.urlencode({"format": "json", "startDate": start.isoformat(), "endDate": end.isoformat()})
    url = "https://www.treasurydirect.gov/TA_WS/securities/search?format=json"
    try:
        payload = http_get_json(url, timeout=30, retries=2)
        if not isinstance(payload, list) and not (isinstance(payload, dict) and isinstance(payload.get("data"), list)):
            raise ValueError("Unrecognized auction response schema")
        records = payload if isinstance(payload, list) else payload["data"]
        parsed: List[Tuple[str, float, Dict[str, Any]]] = []
        for rec in records:
            if not isinstance(rec, dict):
                continue
            date = parse_date_guess(rec.get("auctionDate") or rec.get("competitiveAuctionCloseDate") or rec.get("auction_date"))
            value = safe_float(rec.get("bidToCoverRatio") or rec.get("bid_to_cover_ratio"))
            if date and start.isoformat() <= date <= end.isoformat() and value is not None:
                parsed.append((date, value, rec))
        parsed = sorted(parsed, key=lambda x: x[0])
        if parsed:
            event=parsed[-1][2]
            parsed=[r for r in parsed if (r[2].get("securityType"),r[2].get("securityTerm")) == (event.get("securityType"),event.get("securityTerm"))]
        latest = (parsed[-1][0], parsed[-1][1]) if parsed else None
        previous = (parsed[-2][0], parsed[-2][1]) if len(parsed) >= 2 else None
        extra = {"latest_auction": parsed[-1][2], "lookback_days": lookback_days, "history":[{"date":d,"value":v} for d,v,_ in parsed]} if parsed else {"lookback_days": lookback_days}
        notes = "Uses bid-to-cover as free auction demand proxy; auction tail requires WI yield not available here"
        status = "ok" if latest else "unavailable"
        return make_metric("UST_AUCTION_BTC", "Treasury auction bid-to-cover", "国债/抵押品", latest, previous, "ratio", "event-based", "TreasuryDirect", url, status=status, notes=notes, extra=extra)
    except Exception as exc:
        return error_metric("UST_AUCTION_BTC", "Treasury auction bid-to-cover", "国债/抵押品", "ratio", "event-based", "TreasuryDirect", url, exc)


def fetch_tbill_auction_metrics(lookback_days: int) -> List[Metric]:
    """Fetch T-bill auction size and demand as date-level aggregates."""
    end = datetime.now(UTC).date()
    start = end - timedelta(days=lookback_days)
    params = urllib.parse.urlencode({"format": "json", "startDate": start.isoformat(), "endDate": end.isoformat()})
    url = "https://www.treasurydirect.gov/TA_WS/securities/search?format=json"
    category = "国债/抵押品"
    try:
        payload = http_get_json(url, timeout=30, retries=2)
        if not isinstance(payload, list) and not (isinstance(payload, dict) and isinstance(payload.get("data"), list)):
            raise ValueError("Unrecognized auction response schema")
        records = payload if isinstance(payload, list) else payload["data"]
        grouped: Dict[str, Dict[str, Any]] = {}
        for rec in records:
            if not isinstance(rec, dict):
                continue
            if str(rec.get("securityType", "")).lower() != "bill":
                continue
            date = parse_date_guess(rec.get("auctionDate") or rec.get("competitiveAuctionCloseDate") or rec.get("auction_date"))
            amount = fiscal_amount_to_bn(safe_float(rec.get("offeringAmount") or rec.get("offering_amount")))
            btc = safe_float(rec.get("bidToCoverRatio") or rec.get("bid_to_cover_ratio"))
            if not date or date > end.isoformat() or amount is None or btc is None:
                continue
            bucket = grouped.setdefault(date, {"size": 0.0, "btc_weighted_sum": 0.0, "btc_weight": 0.0, "records": [], "terms": []})
            bucket["size"] += amount
            if btc is not None:
                bucket["btc_weighted_sum"] += btc * amount
                bucket["btc_weight"] += amount
            bucket["records"].append(rec)
            term = str(rec.get("securityTerm") or "").strip()
            if term:
                bucket["terms"].append(term)
        parsed: List[Tuple[str, float, Optional[float], Dict[str, Any]]] = []
        for date, bucket in grouped.items():
            btc_value = bucket["btc_weighted_sum"] / bucket["btc_weight"] if bucket["btc_weight"] else None
            parsed.append((date, bucket["size"], btc_value, bucket))
        parsed = sorted(parsed, key=lambda x: x[0])
        if not parsed:
            return [
                error_metric("TBILL_AUCTION_SIZE", "T-bill auction offering amount", category, "USD bn", "event-based", "TreasuryDirect", url, Exception("no T-bill auction data")),
                error_metric("TBILL_AUCTION_BTC", "T-bill auction bid-to-cover", category, "ratio", "event-based", "TreasuryDirect", url, Exception("no T-bill auction data")),
            ]
        latest = parsed[-1]
        previous = parsed[-2] if len(parsed) >= 2 else None
        latest_date, latest_size, latest_btc, latest_bucket = latest
        previous_size = (previous[0], previous[1]) if previous else None
        previous_btc = (previous[0], previous[2]) if previous and previous[2] is not None else None
        terms = ", ".join(sorted(set(latest_bucket.get("terms", []))))
        shared_extra = {"latest_auctions": latest_bucket.get("records", []), "terms": terms, "lookback_days": lookback_days}
        notes = f"Aggregates all Treasury Bill auctions on the latest auction date; bid-to-cover is offering-amount weighted. Latest terms: {terms or 'NA'}."
        size_metric = make_metric(
            "TBILL_AUCTION_SIZE",
            "T-bill auction offering amount",
            category,
            (latest_date, latest_size),
            previous_size,
            "USD bn",
            "event-based",
            "TreasuryDirect",
            url,
            notes=notes,
            extra={**shared_extra, "history":[{"date":d,"value":v} for d,v,b,_ in parsed]},
        )
        btc_metric = make_metric(
            "TBILL_AUCTION_BTC",
            "T-bill auction bid-to-cover",
            category,
            (latest_date, latest_btc) if latest_btc is not None else None,
            previous_btc,
            "ratio",
            "event-based",
            "TreasuryDirect",
            url,
            status="ok" if latest_btc is not None else "unavailable",
            notes=notes,
            extra={**shared_extra, "history":[{"date":d,"value":b} for d,v,b,_ in parsed if b is not None]},
        )
        return [size_metric, btc_metric]
    except Exception as exc:
        return [
            error_metric("TBILL_AUCTION_SIZE", "T-bill auction offering amount", category, "USD bn", "event-based", "TreasuryDirect", url, exc),
            error_metric("TBILL_AUCTION_BTC", "T-bill auction bid-to-cover", category, "ratio", "event-based", "TreasuryDirect", url, exc),
        ]


def fetch_upcoming_auctions(lookforward_days: int = 60) -> Dict[str, Any]:
    """Fetch upcoming Treasury auction calendar and offering amounts from TreasuryDirect."""
    today = datetime.now(UTC).date()
    end = today + timedelta(days=lookforward_days)
    params = urllib.parse.urlencode({"format": "json", "startDate": today.isoformat(), "endDate": end.isoformat()})
    url = "https://www.treasurydirect.gov/TA_WS/securities/announced?format=json"
    try:
        payload = http_get_json(url, timeout=30, retries=2)
        if not isinstance(payload, list) and not (isinstance(payload, dict) and isinstance(payload.get("data"), list)):
            raise ValueError("Unrecognized auction response schema")
        records = payload if isinstance(payload, list) else payload["data"]
        auctions: List[Dict[str, Any]] = []
        for rec in records:
            if not isinstance(rec, dict):
                continue
            auction_date = parse_date_guess(rec.get("auctionDate") or rec.get("competitiveAuctionCloseDate") or rec.get("auction_date"))
            if not auction_date or not (today.isoformat() <= auction_date <= end.isoformat()):
                continue
            security_type = str(rec.get("securityType") or rec.get("type") or "").strip()
            security_term = str(rec.get("securityTerm") or rec.get("term") or "").strip()
            raw_amount = rec.get("offeringAmount") or rec.get("offering_amount")
            amount_bn = fiscal_amount_to_bn(safe_float(raw_amount))
            is_bill = security_type.lower() == "bill"
            is_note_or_bond = security_type.lower() in {"note", "bond", "tips", "frn"}
            amount_text = f"${amount_bn:.0f}bn" if amount_bn is not None else "待公布"
            auctions.append({
                "auctionDate": auction_date,
                "issueDate": parse_date_guess(rec.get("issueDate") or rec.get("issue_date")) or "",
                "announcementDate": parse_date_guess(rec.get("announcementDate") or rec.get("announcement_date")) or "",
                "securityType": security_type,
                "securityTerm": security_term,
                "offeringAmount": amount_bn,
                "offeringAmountText": amount_text,
                "cusip": rec.get("cusip") or rec.get("CUSIP") or "",
                "is_bill": is_bill,
                "is_note_or_bond": is_note_or_bond,
            })
        auctions.sort(key=lambda item: (item.get("auctionDate") or "", item.get("securityType") or "", item.get("securityTerm") or ""))
        bill_auctions = [a for a in auctions if a.get("is_bill")]
        large_auctions = [a for a in auctions if (a.get("offeringAmount") or 0) >= 75]
        by_date: Dict[str, Dict[str, Any]] = {}
        for a in bill_auctions:
            date = a.get("auctionDate") or "NA"
            bucket = by_date.setdefault(date, {"auctionDate": date, "totalBillOffering": 0.0, "items": []})
            if a.get("offeringAmount") is not None:
                bucket["totalBillOffering"] += float(a["offeringAmount"])
            bucket["items"].append(a)
        bill_schedule = []
        for date in sorted(by_date):
            bucket = by_date[date]
            bucket["totalBillOfferingText"] = f"${bucket['totalBillOffering']:.0f}bn" if bucket["totalBillOffering"] else "待公布"
            bill_schedule.append(bucket)
        return {
            "status": "ok" if auctions else "unknown",
            "as_of": today.isoformat(),
            "lookforward_days": lookforward_days,
            "source_url": url,
            "auctions": auctions,
            "bill_schedule": bill_schedule,
            "next_auctions": auctions[:10],
            "large_auctions": large_auctions[:10],
            "notes": "TreasuryDirect future auction calendar. offeringAmount may be absent before official announcement; treat missing amounts as data risk, not zero issuance.",
        }
    except Exception as exc:
        return {
            "status": "error",
            "as_of": today.isoformat(),
            "lookforward_days": lookforward_days,
            "source_url": url,
            "auctions": [],
            "bill_schedule": [],
            "next_auctions": [],
            "large_auctions": [],
            "notes": str(exc),
        }


def fetch_ofr_series(mnemonic: str, metric_id: str, name: str) -> Metric:
    params = urllib.parse.urlencode({"mnemonic": mnemonic})
    url = f"https://data.financialresearch.gov/v1/series/timeseries?{params}"
    try:
        payload = http_get_json(url)
        parsed: List[Tuple[str, float]] = []
        if isinstance(payload, list):
            for row in payload:
                if isinstance(row, list) and len(row) >= 2:
                    date = parse_date_guess(row[0])
                    value = fiscal_amount_to_bn(safe_float(row[1]))
                    if date and value is not None:
                        parsed.append((date, value))
        else:
            records = list(walk_dicts(payload))
            for rec in records:
                date = parse_date_guess(rec.get("date") or rec.get("observation_date") or rec.get("time_period"))
                value = None
                for key in ("value", "obs_value", "amount"):
                    value = safe_float(rec.get(key))
                    if value is not None:
                        break
                value = fiscal_amount_to_bn(value)
                if date and value is not None:
                    parsed.append((date, value))
        parsed = sorted(set(parsed), key=lambda x: x[0])
        latest = parsed[-1] if parsed else None
        previous = parsed[-2] if len(parsed) >= 2 else None
        status = "ok" if latest else "unavailable"
        notes = "Optional OFR STFM series; if unavailable, do not block the main briefing"
        return make_metric(metric_id, name, "国债/抵押品", latest, previous, "USD bn", "weekly", "OFR STFM", url, status=status, notes=notes, extra={"history":[{"date":d,"value":v} for d,v in parsed]})
    except Exception as exc:
        metric = error_metric(metric_id, name, "国债/抵押品", "USD bn", "weekly", "OFR STFM", url, exc)
        metric.notes = f"Optional source failed: {metric.notes}"
        return metric


def add_synthetic_policy_anchor(metrics: List[Metric]) -> None:
    mm = metric_map(metrics)
    effr = mm.get("EFFR")
    if not effr or not effr.extra:
        return
    raw = effr.extra.get("raw_latest", {})
    prev_raw = {}
    anchor = safe_float(raw.get("targetRateTo"))
    if anchor is None:
        return
    metric = Metric(
        id="POLICY_UPPER_NYFED",
        name="Fed target upper bound from NY Fed EFFR record",
        category="政策锚",
        value=anchor,
        previous=anchor,
        change=0.0,
        unit="%",
        as_of=effr.as_of,
        previous_as_of=effr.previous_as_of,
        frequency="daily / policy step",
        source="NY Fed Markets API",
        source_url=effr.source_url,
        status="ok",
        notes="Fallback policy anchor when IORB/FRED is unavailable; not identical to IORB",
        stale_days=effr.stale_days,
        extra={"raw_latest": raw, "raw_previous": prev_raw, "history": effr.extra.get("policy_history",[])},
    )
    metrics.append(metric)


def fetch_standing_repo_metrics():
    url="https://markets.newyorkfed.org/api/rp/results/search.json?operationTypes=Repo&term=overnight&startDate=2021-07-29&endDate="+datetime.now(UTC).date().isoformat()
    try:
        operations=http_get_json(url).get('repo',{}).get('operations',[])
        daily={};rates={};seen=set()
        for op in operations:
            if op.get('operationId') in seen or op.get('operationType')!='Repo' or op.get('term')!='Overnight' or op.get('auctionStatus')!='Results':continue
            seen.add(op.get('operationId'));d=parse_date_guess(op.get('operationDate'));v=safe_float(op.get('totalAmtAccepted'))
            if d and v is not None:
                daily[d]=daily.get(d,0)+v/1e9
                rr={safe_float(x.get('percentOfferingRate')) for x in op.get('details',[]) if safe_float(x.get('percentOfferingRate')) is not None}
                if len(rr)==1:rates[d]=next(iter(rr))
        rows=sorted(daily.items());rate_rows=sorted(rates.items())
        if not rows:raise ValueError('No overnight repo operation results')
        return [make_metric('SRP_ACCEPTED','Standing overnight repo accepted amount','回购融资',rows[-1],rows[-2] if len(rows)>1 else None,'USD bn','daily T+1','NY Fed Markets API',url,extra={'history':[{'date':d,'value':v} for d,v in rows]}),make_metric('SRP_RATE','Standing repo operation offering rate','政策锚',rate_rows[-1] if rate_rows else None,rate_rows[-2] if len(rate_rows)>1 else None,'%','policy step','NY Fed Markets API',url,extra={'history':[{'date':d,'value':v} for d,v in rate_rows]})]
    except Exception as exc:
        return [error_metric('SRP_ACCEPTED','Standing overnight repo accepted amount','回购融资','USD bn','daily T+1','NY Fed Markets API',url,exc)]

def fetch_all_metrics(auction_lookback_days: int) -> List[Metric]:
    api_jobs = [
        lambda: fetch_nyfed_rate("sofr", "Secured Overnight Financing Rate", True),
        fetch_nyfed_sofr_volume,
        lambda: fetch_nyfed_rate("tgcr", "Tri-party General Collateral Rate", True),
        lambda: fetch_nyfed_rate("bgcr", "Broad General Collateral Rate", True),
        lambda: fetch_nyfed_rate("effr", "Effective Federal Funds Rate", False),
        lambda: fetch_nyfed_rate("obfr", "Overnight Bank Funding Rate", False),
        fetch_tga,
        lambda: fetch_nyfed_rrp(10000),
        lambda: fetch_treasury_auctions(auction_lookback_days),
        fetch_soma_summary,
        lambda: fetch_ofr_series("NYPD-PD_AFtD_T-A", "REPO_FAILS_UST", "Primary dealer Treasury repo fails"),
    ]
    fred_jobs = [
        lambda: fetch_fred_series("IORB", "Interest on Reserve Balances", "政策锚", "%", "daily / policy step"),
        lambda: fetch_fred_series("WRESBAL", "Reserve balances with Federal Reserve Banks", "Fed负债端", "USD bn", "weekly"),
        lambda: fetch_fred_series("DTWEXBGS", "Trade-weighted broad dollar index", "离岸美元", "index", "daily T+1"),
        lambda: fetch_fred_series("DCPN3M", "90-day AA nonfinancial commercial paper", "信用传导", "%", "daily T+1"),
        lambda: fetch_fred_series("DFEDTARU", "Federal funds target range upper limit", "政策锚", "%", "daily / policy step"),
        lambda: fetch_fred_series("BAMLH0A0HYM2", "ICE BofA US High Yield OAS", "信用传导", "%", "daily T+1"),
        lambda: fetch_fred_series("BAMLC0A0CM", "ICE BofA US Corporate OAS", "信用传导", "%", "daily T+1"),
        lambda: fetch_fred_series("DTB3", "3-month Treasury bill secondary market rate", "国债收益率/曲线", "%", "daily T+1"),
        lambda: fetch_fred_series("DGS3MO", "3-month Treasury constant maturity yield", "国债收益率/曲线", "%", "daily T+1"),
        lambda: fetch_fred_series("DGS1", "1-year Treasury constant maturity yield", "国债收益率/曲线", "%", "daily T+1"),
        lambda: fetch_fred_series("DGS2", "2-year Treasury constant maturity yield", "国债收益率/曲线", "%", "daily T+1"),
        lambda: fetch_fred_series("DGS3", "3-year Treasury constant maturity yield", "国债收益率/曲线", "%", "daily T+1"),
        lambda: fetch_fred_series("DGS5", "5-year Treasury constant maturity yield", "国债收益率/曲线", "%", "daily T+1"),
        lambda: fetch_fred_series("DGS7", "7-year Treasury constant maturity yield", "国债收益率/曲线", "%", "daily T+1"),
        lambda: fetch_fred_series("DGS10", "10-year Treasury constant maturity yield", "国债收益率/曲线", "%", "daily T+1"),
        lambda: fetch_fred_series("DFII5", "5-year Treasury inflation-indexed security real yield", "国债实际收益率/通胀补偿", "%", "daily T+1"),
        lambda: fetch_fred_series("DFII7", "7-year Treasury inflation-indexed security real yield", "国债实际收益率/通胀补偿", "%", "daily T+1"),
        lambda: fetch_fred_series("DFII10", "10-year Treasury inflation-indexed security real yield", "国债实际收益率/通胀补偿", "%", "daily T+1"),
        lambda: fetch_fred_series("T10Y2Y", "10-year minus 2-year Treasury spread", "国债收益率/曲线", "%", "daily T+1"),
        lambda: fetch_fred_series("T10Y3M", "10-year minus 3-month Treasury spread", "国债收益率/曲线", "%", "daily T+1"),
        lambda: fetch_fred_series("VIXCLS", "CBOE Volatility Index: VIX", "证券市场风险偏好", "index", "daily T+1"),
        lambda: fetch_fred_series("NFCI", "Chicago Fed National Financial Conditions Index", "金融条件", "index", "weekly"),
    ]
    from .fetch_runtime import run_jobs
    # Preserve declared order, not completion order: Treasury same-day overrides FRED.
    api_names = ['SOFR','SOFR_VOLUME','TGCR','BGCR','EFFR','OBFR','TGA','RRP',
                 'Treasury_auctions','SOMA','OFR_repo_fails']
    fred_names = ['IORB','WRESBAL','DTWEXBGS','DCPN3M','DFEDTARU','HY_OAS','IG_OAS',
                  'DTB3','DGS3MO','DGS1','DGS2','DGS3','DGS5','DGS7','DGS10',
                  'DFII5','DFII7','DFII10','T10Y2Y','T10Y3M','VIX','NFCI']
    jobs = list(zip(api_names, api_jobs))
    jobs += [('Tbill_auctions',lambda:fetch_tbill_auction_metrics(auction_lookback_days)),
             ('FRBSF_term_premium',fetch_frbsf_term_premium_metrics)]
    jobs += list(zip(('FRED_'+n for n in fred_names), fred_jobs))
    jobs += [('Treasury_nominal',fetch_treasury_par_yield_curve),
             ('Treasury_real',fetch_treasury_par_real_yield_curve),
             ('Standing_repo',fetch_standing_repo_metrics)]
    values = run_jobs(jobs)
    metrics: List[Metric] = []
    for value in values:
        if isinstance(value, dict): metrics.extend(value.values())
        elif isinstance(value, list): metrics.extend(value)
        else: metrics.append(value)
    add_synthetic_policy_anchor(metrics)
    metrics.sort(key=lambda m: (m.category, m.id))
    return metrics


def fetch_cftc_jpy_position() -> Dict[str, Any]:
    params = urllib.parse.urlencode({
        "cftc_contract_market_code": "097741",
        "$limit": 2,
        "$order": "report_date_as_yyyy_mm_dd DESC",
    })
    url = f"https://publicreporting.cftc.gov/resource/6dca-aqww.json?{params}"
    try:
        payload = http_get_json(url, timeout=12, retries=1)
        records = payload if isinstance(payload, list) else []
        latest = records[0] if records else {}
        previous = records[1] if len(records) > 1 else {}
        long_pos = safe_float(latest.get("noncomm_positions_long_all"))
        short_pos = safe_float(latest.get("noncomm_positions_short_all"))
        open_interest = safe_float(latest.get("open_interest_all"))
        prev_long = safe_float(previous.get("noncomm_positions_long_all"))
        prev_short = safe_float(previous.get("noncomm_positions_short_all"))
        net = (long_pos - short_pos) if long_pos is not None and short_pos is not None else None
        prev_net = (prev_long - prev_short) if prev_long is not None and prev_short is not None else None
        crowded_ratio = (net / open_interest) if net is not None and open_interest else None
        return {
            "status": "ok" if net is not None else "unavailable",
            "as_of": parse_date_guess(latest.get("report_date_as_yyyy_mm_dd")),
            "value": net,
            "previous": prev_net,
            "change": (net - prev_net) if net is not None and prev_net is not None else None,
            "crowded_ratio": crowded_ratio,
            "source_url": url,
            "notes": "CFTC non-commercial JPY futures positioning; negative net means speculative JPY shorts crowded.",
        }
    except Exception as exc:
        return {
            "status": "error",
            "as_of": None,
            "value": None,
            "previous": None,
            "change": None,
            "crowded_ratio": None,
            "source_url": url,
            "notes": str(exc),
        }
