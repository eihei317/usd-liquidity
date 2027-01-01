"""Market diagnostics from frozen observations. Never used to score funding stress."""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from contextlib import closing
from datetime import date, timedelta

from .investment_facts import _frequency_label, _freshness, _metric_rows, _points
from .investment_review import BJT, _timestamp
from .option_volatility import _CONFIRMED_REFERENCE_CLOSURES
from .utils import RATE_LABELS

ASSETS = {
    "SP500": ("标普500", "equity_linkage", "market_checks", "sp500_linkage"),
    "CBBTCUSD": ("BTC", "btc_linkage", "btc_checks", "btc_linkage"),
}
WINDOW = 60
# Use a small, explicit basis per channel. Do not also enter the same curve's
# nominal belly, its component real yields and their derived spreads.
BLOCKS = {
    "现金流": {"TGA": "财政部现金余额", "RRPONTSYD": "隔夜逆回购余额"},
    "短期融资": {"repo": "SOFR−IORB", "bank": "EFFR−IORB", "SRP_ACCEPTED": "常备回购用量"},
    "美债定价": {"front": "一、三年名义利率均值", "real": "五、七年实际利率均值",
                 "inflation": "五、七年通胀补偿均值", "curve": "十年减两年利差"},
    "汇率": {"DTWEXBGS": "广义美元指数", "USDJPY": "美元兑日元"},
}
BASIS = {
    "repo": {"SOFR": 100, "IORB": -100}, "bank": {"EFFR": 100, "IORB": -100},
    "front": {"DGS1": 50, "DGS3": 50}, "real": {"DFII5": 50, "DFII7": 50},
    "inflation": {"DGS5": 50, "DGS7": 50, "DFII5": -50, "DFII7": -50},
    "curve": {"DGS10": 100, "DGS2": -100},
}
# Different lags and market reactions are useful cross-checks, not independent
# measures of cash supply. Never forward-fill these into a daily return model.
CROSS_CHECKS = {
    "BAMLH0A0HYM2": "高收益债利差", "BAMLC0A0CM": "投资级债利差", "VIXCLS": "VIX",
    "SOFR_VOLUME": "回购成交量", "DCPN3M": "商业票据利率", "REPO_FAILS_UST": "美债交割失败",
    "WRESBAL": "银行准备金", "SOMA": "联储证券持仓", "NFCI": "金融条件指数",
    "FRBSF_TERM_PREMIUM_10Y": "十年期风险溢价估计", "FRBSF_EXPECTED_SHORT_2Y": "两年期预期短率估计",
    "CFTC_JPY_NET_OI": "日元期货净持仓占比", "JPY_CALL": "日元隔夜融资利率",
    "US_JP_10Y": "美日十年利差", "dealer_option_delta": "股指期货期权交易商方向敞口",
    "option_oi_share": "股指期货市场期权占比", "iv_minus_rv21": "标普隐含与实际波动率之差",
}


def _dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b))


def _independent(column, basis):
    # Modified Gram-Schmidt. Drop constant and redundant columns without
    # inventing observations or reporting an arbitrary coefficient.
    for direction in basis:
        weight = _dot(column, direction)
        column = [x - weight * y for x, y in zip(column, direction)]
    norm = math.sqrt(_dot(column, column))
    if norm <= 1e-8:
        return None
    return [x / norm for x in column]


def _standardize(values):
    mean = math.fsum(values) / len(values)
    return _independent([v - mean for v in values], [])


def _orthogonalize(columns):
    basis = []
    for vector in columns:
        direction = _independent(vector, basis)
        if direction is not None:
            basis.append(direction)
    return basis


def _fit(y, columns):
    basis = _orthogonalize(columns)
    explained = min(1.0, math.fsum(_dot(y, direction) ** 2 for direction in basis))
    return 100 * (1 - (1 - explained) * (len(y) - 1) / (len(y) - len(basis) - 1)), len(basis)


def fit(sample, blocks):
    """Contribution = loss in adjusted R² after dropping one whole block."""
    y = _standardize([row["return"] for row in sample])
    if y is None:
        return None
    columns = {}
    for group, labels in blocks.items():
        columns[group] = []
        for key in labels:
            vector = _standardize([row[key] for row in sample])
            if vector is not None:
                columns[group].append(vector)
    full, rank = _fit(y, [column for group in columns.values() for column in group])
    contributions = {}
    for group in columns:
        reduced, other_rank = _fit(y, [col for name, group_cols in columns.items()
                                       if name != group for col in group_cols])
        if other_rank < rank:
            contributions[group] = round(full - reduced, 2)
    if len(contributions) < 2:
        return None
    ordered = sorted(contributions, key=contributions.get, reverse=True)
    leader = ordered[0] if full > 0 and contributions[ordered[0]] > max(0, contributions[ordered[1]]) else None
    return {"start": sample[0]["date"], "end": sample[-1]["date"], "count": len(sample),
            "adjusted_r2_pct": round(full, 2), "loss_pp": contributions, "leader": leader}


def _single_factors(sample, keys):
    """Partial relationships after controlling for the other daily factors."""
    y = _standardize([row["return"] for row in sample])
    columns = {key: _standardize([row[key] for row in sample]) for key in keys}
    active = {key: col for key, col in columns.items() if col is not None}
    if y is None:
        return {}
    full, rank = _fit(y, active.values())
    result = {}
    for key, col in active.items():
        others = [vec for name, vec in active.items() if name != key]
        reduced, other_rank = _fit(y, others)
        if other_rank == rank:
            continue
        basis = _orthogonalize(others)
        unique = _independent(col, basis)
        if unique is None:
            continue
        # When peers explain over 90% of a factor, its individual sign is fragile.
        result[key] = {"loss_pp": round(full - reduced, 2), "positive": _dot(unique, y) > 0,
                       "overlap": _dot(unique, col) ** 2 < 0.10}
    return result


def _matched_changes(series, prices, sessions):
    common = set(prices).intersection(*series.values())
    if not common:
        return [], []
    first = min(common)
    dates = sorted(day for day in sessions if day >= first)
    changes, gaps = [], []
    for start, end in zip(dates, dates[1:]):
        if (start not in common or end not in common
                or (date.fromisoformat(end) - date.fromisoformat(start)).days > 4):
            gaps.append(end)
            continue
        row = {key: round(values[end] - values[start], 8) for key, values in series.items()}
        row.update(date=end, start=start, **{"return": 100 * (prices[end] / prices[start] - 1)})
        changes.append(row)
    return changes, gaps


def _rolling(changes, blocks):
    points = []
    for stop in range(WINDOW, len(changes) + 1):
        recent = fit(changes[stop-WINDOW:stop], blocks)
        longer = fit(changes[stop-2*WINDOW:stop], blocks) if stop >= 2*WINDOW else None
        leader = recent and recent["leader"]
        points.append({"date": changes[stop-1]["date"], "recent": recent, "longer": longer,
                       "leader": leader if longer and longer["leader"] == leader else None})
    return points


def _movement(points, weekly):
    """Rank the absolute size of a move only against earlier moves of that series."""
    size = 52 if weekly else 252
    if len(points) < size + 2:
        return None
    tail = points[-size-2:]
    deltas = [round(right[1] - left[1], 8) for left, right in zip(tail, tail[1:])]
    return {"start": tail[-2][0], "end": tail[-1][0], "frequency": "周频" if weekly else "日频",
            "change": deltas[-1], "count": size,
            "smaller_pct": round(100 * sum(abs(v) < abs(deltas[-1]) for v in deltas[:-1]) / size, 1)}


def _paired_correlation(points, prices, sessions, weekly):
    """Uncontrolled co-movement for checks, with genuine weekly observation intervals."""
    dates = sorted(sessions)
    previous = dict(zip(dates[1:], dates))
    pairs = []
    for (a, x), (b, y) in zip(points, points[1:]):
        if a not in prices or b not in prices:
            continue
        days = (date.fromisoformat(b) - date.fromisoformat(a)).days
        if (weekly and not 4 <= days <= 10) or (not weekly and (previous.get(b) != a or days > 4)):
            continue
        pairs.append((b, y - x, prices[b] / prices[a] - 1))
    size = 52 if weekly else WINDOW
    if len(pairs) < size:
        return None
    sample = pairs[-size:]
    x = _standardize([v for _, v, _ in sample])
    y = _standardize([v for _, _, v in sample])
    if x is None or y is None:
        return None
    return {"start": sample[0][0], "end": sample[-1][0], "count": size, "r": round(_dot(x, y), 3)}


def _supplementary(db, data, cutoff):
    if not db:
        return {}
    result = {}
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "jpy_carry_series_ts" in names:
        for row in (data.get("jpy_carry") or {}).get("indicators", []):
            key = row.get("id")
            if key not in {"USDJPY", "CFTC_JPY_NET_OI", "JPY_CALL", "US_JP_10Y"}:
                continue
            history = db.execute("SELECT as_of,value FROM jpy_carry_series_ts WHERE series_id=? "
                                 "AND unit=? AND as_of<=? AND value IS NOT NULL ORDER BY as_of",
                                 (key, row["unit"], cutoff)).fetchall()
            result[key] = row, history
    if "option_indicator_history" in names:
        for row in data["investment"].get("options", {}).values():
            key = row.get("id")
            if key not in {"dealer_option_delta", "option_oi_share", "iv_minus_rv21"}:
                continue
            history = db.execute("SELECT as_of,value FROM option_indicator_history WHERE series_id=? "
                                 "AND as_of<=? AND contract_multiplier IS ? ORDER BY as_of",
                                 (row["fact_id"], cutoff, row.get("contract_multiplier"))).fetchall()
            result[key] = row, history
    return result


def _inputs(data, snapshot, db, cutoff, prices, sessions):
    raw, unavailable, metrics = {}, [], {}
    for row in data.get("canonical_metrics", []):
        if _frequency_label(row.get("frequency")) in {"日频", "周频"}:
            metrics[row["id"]] = row, _metric_rows(row, snapshot, cutoff)[0]
    metrics.update(_supplementary(db, data, cutoff))
    for key, (row, points) in metrics.items():
        if (not points or points[-1][0] != row.get("as_of") or row.get("value") is None
                or not math.isclose(points[-1][1], row["value"], abs_tol=1e-8)
                or _freshness({"status": "ok", **row}, cutoff)[0] != "ok"
                or row.get("source_status", "ok") != "ok"):
            unavailable.append(key)
            continue
        raw[key] = dict(points)
    factors = {}
    for group in BLOCKS.values():
        for key in group:
            weights = BASIS.get(key, {key: 1})
            if not all(mid in raw for mid in weights):
                continue
            days = set.intersection(*(set(raw[mid]) for mid in weights))
            factors[key] = {day: round(math.fsum(raw[mid][day] * weight for mid, weight in weights.items()), 8)
                            for day in days}
    checks = []
    for key, (row, points) in metrics.items():
        if key not in raw or key in factors:
            continue
        weekly = _frequency_label(row.get("frequency")) == "周频"
        movement = _movement(points, weekly)
        if not movement:
            continue
        name = CROSS_CHECKS.get(key) or RATE_LABELS.get(key) or row.get("name", key)
        checks.append({**movement, "name": name, "unit": row["unit"], "input_id": row["fact_id"],
                       "paired": _paired_correlation(points, prices, sessions, weekly) if prices else None})
    return factors, sorted(checks, key=lambda x: -x["smaller_pct"]), unavailable


def _summary(changes, points, blocks, factors, latest, symbol):
    name = ASSETS[symbol][0]
    current = points[-1]
    details = []
    recent = _single_factors(changes[-WINDOW:], factors)
    longer = _single_factors(changes[-2*WINDOW:], factors) if len(changes) >= 2*WINDOW else {}
    for group, labels in blocks.items():
        for key, label in labels.items():
            movement = _movement(sorted(factors[key].items()), False)
            unit = "bp" if key in BASIS else {"DTWEXBGS": "指数点", "USDJPY": "日元/美元"}.get(key, "USD bn")
            details.append({"group": group, "key": key, "name": label, "unit": unit,
                            "recent": recent.get(key), "longer": longer.get(key), "movement": movement})
    return {"fact_id": f"diagnostic:{symbol}:linkage", "name": name + "与资金变量的历史联动", "role": "market_confirmation",
            "as_of": current["date"], "latest_price": latest, "status": "ok",
            "prior_60": points[-WINDOW-1]["recent"] if len(points) > WINDOW else None,
            "factors": details, **current,
            "method": f"按相同美国交易日区间，用{name}区间收益对各组变化做含截距回归。recent与longer用最近60、120个有效区间。"
                      "loss_pp是去掉该组或变量后调整R²下降的百分点，可为负，不能相加。leader仅表示两窗首位一致。"
                      "positive是控制其他变量后的同向关系。overlap表示其余变量能解释该项超过九成的变动。"
                      "movement按各自日期比较最新变动，smaller_pct表示以往绝对变动较小的占比。仅回看，数据可迟报及修订。"}


def _calculate(symbol, data, snapshot, market, db, cutoff):
    name, _, _, table = ASSETS[symbol]
    market_history = market.get("price_history", {})
    prices = {day: value for day, value in _points(market_history.get(symbol), cutoff) if value > 0}
    latest = max(prices, default=None)
    # The explanatory variables follow US business days. A Friday-to-Monday
    # interval uses Friday and Monday BTC prices, never synthetic weekend rates.
    sessions = {d for sid in ("SP500", "NASDAQCOM") for d, v in _points(market_history.get(sid), cutoff)
                if v > 0 and d not in _CONFIRMED_REFERENCE_CLOSURES}
    if (market.get("series", {}).get(symbol, {}).get("status") != "ok" or not latest
            or (date.fromisoformat(cutoff) - date.fromisoformat(latest)).days > (2 if symbol == "CBBTCUSD" else 5)):
        prices = {}
    factors, checks, unavailable = _inputs(data, snapshot, db, cutoff, prices, sessions)
    blocks = {group: {key: label for key, label in labels.items() if key in factors}
              for group, labels in BLOCKS.items() if any(key in factors for key in labels)}
    changes, gaps, points = [], [], []
    if len(blocks) >= 2 and prices:
        changes, gaps = _matched_changes(factors, prices, sessions)
        points = _rolling(changes, blocks)
    db.execute(f"CREATE TABLE IF NOT EXISTS {table} (as_of TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    db.execute(f"DELETE FROM {table}")
    db.executemany(f"INSERT INTO {table} VALUES (?, ?)",
                   ((r["date"], json.dumps(r, allow_nan=False, separators=(",", ":"))) for r in points))
    observed = [r["date"] for r in points if r["recent"]]
    missing = [r["date"] for r in points if not r["recent"]]
    row = {"kind": "linkage", "id": f"diagnostic:{symbol}:linkage", "source": name + "收益与同区间资金、利率及汇率变化",
           "observations": len(observed), "first": observed[0] if observed else None,
           "last": observed[-1] if observed else None, "optional": True,
           "status": "history_available" if len(observed) > 1 else "missing_history"}
    audit = {"blocks": blocks, "unavailable": unavailable, "latest_price": latest,
             "skipped_dates": gaps, "unusable_windows": missing, "matched_changes": len(changes)}
    summary = None
    if points and points[-1]["recent"] and (date.fromisoformat(cutoff) - date.fromisoformat(points[-1]["date"])).days <= 5:
        summary = _summary(changes, points, blocks, factors, latest, symbol)
    return {"row": row, "audit": audit, "summary": summary, "checks": checks if prices else [], "history": points}


def _week(stamp):
    # The existing main update runs at 21:00 Beijing time. A later successful
    # capture in the same period also covers a missed Monday run.
    day = (_timestamp(stamp).astimezone(BJT) - timedelta(hours=21)).date()
    return (day - timedelta(days=day.weekday())).isoformat()


def _digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _saved_week(db, stamp):
    saved = db.execute("SELECT stamp, payload, digest FROM linkage_week WHERE id=1").fetchone()
    if not saved:
        return None
    previous, payload, digest = saved
    try:
        if _week(previous) != _week(stamp) or _timestamp(previous) > _timestamp(stamp):
            return None
        result = json.loads(payload)
        for symbol, (_, _, _, table) in ASSETS.items():
            result[symbol]["history"] = [json.loads(row[0]) for row in db.execute(
                f"SELECT payload FROM {table} ORDER BY as_of")]
        if _digest([previous, result]) == digest:
            return previous, result
    except (KeyError, TypeError, ValueError, sqlite3.OperationalError):
        pass
    return None


def attach_linkage(package, snapshot, market, db_path, *, full=False):
    """Carry both diagnostics together inside the run's frozen SQLite backup."""
    data = package["data"]["facts"]
    stamp = package["generated_at_bjt"]
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS linkage_week "
                   "(id INTEGER PRIMARY KEY, stamp TEXT, payload TEXT, digest TEXT)")
        saved = None if full else _saved_week(db, stamp)
        if saved:
            captured, result = saved
        else:
            captured = stamp
            result = {symbol: _calculate(symbol, data, snapshot, market, db, stamp[:10]) for symbol in ASSETS}
            compact = {symbol: {k: v for k, v in item.items() if k != "history"} for symbol, item in result.items()}
            db.execute("INSERT OR REPLACE INTO linkage_week VALUES (1, ?, ?, ?)",
                       (stamp, json.dumps(compact, ensure_ascii=False, allow_nan=False), _digest([stamp, result])))
    investment = data["investment"]
    for symbol, (_, key, checks_key, _) in ASSETS.items():
        item = result[symbol]
        item["audit"]["captured_at_bjt"] = captured
        investment.pop(key, None)
        investment.pop(checks_key, None)
        if item["summary"]:
            investment[key] = {**item["summary"], "captured_at_bjt": captured}
        # A later daily report must not describe the earlier weekly movement
        # or its cross-checks as fresh changes in today's input series.
        if captured != stamp and key in investment:
            investment[key]["factors"] = [{k: v for k, v in factor.items() if k != "movement"}
                                           for factor in investment[key]["factors"]]
        if captured == stamp and item["checks"]:
            investment[checks_key] = item["checks"]
    return result
