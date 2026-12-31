"""SqueezeMetrics public daily GEX. The full series is retained and displayed locally."""

import csv
import io
import json
import math
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from email.utils import parsedate_to_datetime

import requests

from .investment_review import _timestamp
from .option_gamma_model import _observations
from .option_volatility import _CONFIRMED_REFERENCE_CLOSURES
from .utils import USER_AGENT


SOURCE = "SqueezeMetrics"
URL = "https://squeezemetrics.com/monitor/static/DIX.csv"
SERIES_ID = "option:SP500:squeezemetrics_daily_gex"
TITLE = "标普500日频 GEX（模型估计）"
DB_NAME = "squeeze_gex_local.db"


def parse_csv(text):
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if reader.fieldnames != ["date", "price", "dix", "gex"]:
        raise ValueError("unexpected GEX CSV header")
    values = {}
    for row in reader:
        day = date.fromisoformat(row["date"]).isoformat()
        raw = row["gex"]
        value = float(raw) if raw and raw.strip() else None
        if day != row["date"] or day in values or (value is not None and not math.isfinite(value)):
            raise ValueError("invalid or duplicate GEX observation")
        values[day] = value
    if sum(value is not None for value in values.values()) < 2:
        raise ValueError("incomplete GEX CSV")
    return values


def _read_cache(path):
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
        return cache, parse_csv(cache["csv"]) if "csv" in cache else {}
    except (OSError, KeyError, TypeError, ValueError):
        return {}, {}


def _refresh(cache, values, now, target):
    if target and values.get(target) is not None:
        return cache.get("source_status", "ok"), values
    if cache.get("next_check") and now < _timestamp(cache["next_check"]):
        return cache.get("source_status", "pending"), values
    headers = {"User-Agent": USER_AGENT, "Accept": "text/csv"}
    for key in ("ETag", "Last-Modified"):
        if values and cache.get(key):
            headers["If-None-Match" if key == "ETag" else "If-Modified-Since"] = cache[key]
    next_check = now + timedelta(hours=1)
    try:
        with requests.get(URL, headers=headers, timeout=12) as response:
            if response.status_code in (429, 503):
                wait = response.headers.get("Retry-After", "")
                try:
                    retry = now + timedelta(seconds=int(wait)) if wait.isdigit() else parsedate_to_datetime(wait)
                    next_check = max(next_check, retry)
                except (OverflowError, TypeError, ValueError):
                    pass
            if response.status_code != 304:
                response.raise_for_status()
                new_values = parse_csv(response.text)
                if values and (min(new_values) > min(values) or max(new_values) < max(values)):
                    raise ValueError("GEX CSV lost previously available coverage")
                values = new_values
                cache.update(csv=response.text, ETag=response.headers.get("ETag"),
                             **{"Last-Modified": response.headers.get("Last-Modified")})
            elif not values:
                raise ValueError("unexpected 304 without a local copy")
        status = "ok"
    except (requests.RequestException, ValueError, TypeError):
        status = "source_error"
    cache.update(source_status=status, next_check=next_check.isoformat())
    return status, values


def _read_snapshot(path):
    if not path.is_file():
        return {}, []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        metadata = dict(db.execute("SELECT key, value FROM metadata"))
        history = list(db.execute("SELECT session, value FROM daily_gex ORDER BY session"))
    return metadata, history


def capture(cache_path, snapshot_path, stamp, context, *, fetch, write_json):
    """Freeze a locally displayed series and return only coverage metadata for export."""
    if fetch:
        now = _timestamp(stamp)
        prices = context.get("price_history", {})
        spot, _ = _observations(prices.get("SP500"), now.date().isoformat())
        nasdaq, _ = _observations(prices.get("NASDAQCOM"), now.date().isoformat())
        dates = spot.keys() | (nasdaq.keys() - _CONFIRMED_REFERENCE_CLOSURES.keys())
        target = max(dates, default="")
        cache, values = _read_cache(cache_path)
        original_check = cache.get("next_check")
        status, values = _refresh(cache, values, now, target)
        if cache.get("next_check") != original_check:
            write_json(cache_path, cache)
        rows = {d: v for d, v in values.items() if d <= (target or now.date().isoformat())}
        if rows:
            first = min(rows)
            rows.update({d: None for d in dates - rows.keys() if d >= first})
        metadata = {"target": target, "source_status": status}
        history = sorted(rows.items())
        with closing(sqlite3.connect(snapshot_path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS daily_gex (session TEXT PRIMARY KEY, value REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("DELETE FROM daily_gex")
            db.execute("DELETE FROM metadata")
            db.executemany("INSERT INTO daily_gex VALUES (?, ?)", history)
            db.executemany("INSERT INTO metadata VALUES (?, ?)", metadata.items())
    else:
        metadata, history = _read_snapshot(snapshot_path)
    observed = [d for d, value in history if value is not None]
    return {"id": SERIES_ID, "kind": "options", "name": TITLE, "source": SOURCE, "source_url": URL,
            "optional": True, "observations": len(observed), "first": observed[0] if observed else None,
            "last": observed[-1] if observed else None, "status": "history_available" if len(observed) > 1 else "missing_history",
            "missing_dates": [d for d, value in history if value is None], **metadata}


def add_to_local_dashboard(dashboard, path):
    metadata, history = _read_snapshot(path)
    observed = [(day, value) for day, value in history if value is not None]
    if not observed:
        return
    last, value = observed[-1]
    reference = observed[-253:-1]
    percentile = 100 * sum(prior <= value for _, prior in reference) / 252 if len(reference) == 252 else None
    dashboard.setdefault("option_readings", {})["daily_gex"] = {
        "value": value, "as_of": last, "percentile": percentile, "source": SOURCE, "source_url": URL,
        "status": "ok" if last == metadata.get("target") and metadata.get("source_status") == "ok" else "stale",
    }
    dashboard.setdefault("charts", []).insert(0, {
        "id": "options_squeezemetrics_daily_gex", "title": TITLE, "chart_type": "line", "unit": "亿美金",
        "series": [{"id": SERIES_ID, "label": SOURCE, "y_axis": "y", "points": [
            {"date": day, "value": value / 1e8 if value is not None else None} for day, value in history]}],
    })
