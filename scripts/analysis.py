"""Build fallback analysis, report text, and model input package."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .utils import (
    CORE_INDICATOR_IMPACTS,
    DATA_FREQUENCY_RULES,
    RATE_CHANGE_IMPLICATIONS,
    RATE_MEANINGS,
    UNAVAILABLE_SOURCES,
    DerivedSignal,
    Metric,
    comparison_rule,
    format_change,
    format_number,
    format_signal_change,
    freshness_label,
    load_intro,
    load_jpy_carry_history_payload,
    load_prompt,
    metric_map,
    now_bjt,
    parse_date_guess,
    rate_label,
)
from .signals import stance_from_score


def _format_signal_value(v: Optional[float], unit: str) -> str:
    if v is None:
        return "N/A"
    if unit == "bp":
        return f"{v:+.1f}bp"
    if unit == "%":
        return f"{v:.2f}%"
    if unit in {"bn", "USD bn"}:
        return f"{v:+,.1f}bn" if v < 0 else f"{v:,.1f}bn"
    if unit == "USD mn/day":
        return f"{v:+,.1f}mn/day"
    if unit in {"ratio", "x"}:
        return f"{v:.2f}x"
    if unit == "pt":
        return f"{v:+.2f}pt"
    if unit in {"index", ""}:
        return f"{v:.2f}"
    return f"{v:.2f}{unit}"


def _normalize_parenthetical_change(change_text: Optional[str]) -> str:
    text = (change_text or "").strip()
    if not text or text == "N/A":
        return "环比未知"
    return text


def _format_indicator_mention(value: Optional[float], unit: str, as_of: Optional[str], change_text: Optional[str]) -> str:
    return f"{format_number(value, unit)}（{as_of or '更新时间未知'}，{_normalize_parenthetical_change(change_text)}）"


def _format_signal_mention(signal: DerivedSignal) -> str:
    return _format_indicator_mention(signal.value, signal.unit, signal.as_of, format_signal_change(signal.change, signal.unit))


def _format_metric_mention(metric: Metric) -> str:
    return _format_indicator_mention(metric.value, metric.unit, metric.as_of, format_change(metric.change, metric.unit))


_SIGNAL_BASE_METRICS = {
    "SOFR_ANCHOR": "SOFR",
    "SOFR_VOLUME_IMPACT": "SOFR",
    "BGCR_TGCR": "BGCR",
    "CP_PROXY": "DCPN3M",
    "TGA_FLOW": "TGA",
    "RRP_FLOW": "RRPONTSYD",
    "RRP_BUFFER": "RRPONTSYD",
    "UST_1Y_YIELD": "DGS1",
    "UST_1Y_CHANGE_BP": "DGS1",
    "UST_3Y_YIELD": "DGS3",
    "UST_3Y_CHANGE_BP": "DGS3",
    "UST_5Y_YIELD": "DGS5",
    "UST_5Y_CHANGE_BP": "DGS5",
    "UST_7Y_YIELD": "DGS7",
    "UST_7Y_CHANGE_BP": "DGS7",
    "UST_BELLY_MOMENTUM": "DGS7",
    "UST_5Y3Y_SLOPE_BP": "DGS5",
    "UST_7Y5Y_SLOPE_BP": "DGS7",
    "UST_10Y_NOMINAL_LEVEL": "DGS10",
    "UST_10Y_NOMINAL_CHANGE_BP": "DGS10",
    "UST_5Y_REAL_LEVEL": "DFII5",
    "UST_5Y_REAL_CHANGE_BP": "DFII5",
    "UST_7Y_REAL_LEVEL": "DFII7",
    "UST_7Y_REAL_CHANGE_BP": "DFII7",
    "UST_5Y_BREAKEVEN": "DGS5",
    "UST_7Y_BREAKEVEN": "DGS7",
    "UST_10Y_REAL_LEVEL": "DFII10",
    "UST_10Y_REAL_CHANGE_BP": "DFII10",
    "FRBSF_EXPECTED_SHORT_2Y_CHANGE": "FRBSF_EXPECTED_SHORT_2Y",
    "FRBSF_TERM_PREMIUM_2Y_CHANGE": "FRBSF_TERM_PREMIUM_2Y",
    "FRBSF_EXPECTED_SHORT_10Y_CHANGE": "FRBSF_EXPECTED_SHORT_10Y",
    "FRBSF_TERM_PREMIUM_10Y_CHANGE": "FRBSF_TERM_PREMIUM_10Y",
    "NOMINAL_10Y": "DGS10",
    "REAL_10Y": "DFII10",
    "REAL_10Y_MOMENTUM": "DFII10",
    "HY_CHANGE": "BAMLH0A0HYM2",
    "IG_CHANGE": "BAMLC0A0CM",
    "VIX_RISK": "VIXCLS",
    "VIX_MOMENTUM": "VIXCLS",
    "USD_CHANGE": "DTWEXBGS",
    "UST_10Y2Y": "T10Y2Y",
    "UST_10Y3M": "T10Y3M",
    "NFCI_LEVEL": "NFCI",
    "TBILL_AUCTION_STRESS": "TBILL_AUCTION_SIZE",
    "AUCTION_BTC": "UST_AUCTION_BTC",
}

_SIGNAL_BASE_FACTS = {
    "SOFR_ANCHOR": ["SOFR", "IORB"],
    "SOFR_VOLUME_IMPACT": ["SOFR", "IORB", "SOFR_VOLUME"],
    "BGCR_TGCR": ["BGCR", "TGCR"],
    "CP_PROXY": ["DCPN3M", "DFEDTARU"],
    "TBILL_AUCTION_STRESS": ["TBILL_AUCTION_SIZE", "TBILL_AUCTION_BTC"],
    "UST_BELLY_MOMENTUM": ["DGS1", "DGS3", "DGS5", "DGS7"],
    "UST_5Y3Y_SLOPE_BP": ["DGS5", "DGS3"],
    "UST_7Y5Y_SLOPE_BP": ["DGS7", "DGS5"],
    "UST_5Y_BREAKEVEN": ["DGS5", "DFII5"],
    "UST_7Y_BREAKEVEN": ["DGS7", "DFII7"],
}

_TREASURY_CURVE_IDS = {
    "DGS1", "DGS2", "DGS3", "DGS3MO", "DGS5", "DGS7", "DGS10", "T10Y2Y", "T10Y3M",
}
_TREASURY_REAL_YIELD_IDS = {"DFII5", "DFII7", "DFII10"}

_SOURCE_PRECEDENCE = {
    "Treasury.gov Daily Par Yield Curve": 600,
    "Treasury.gov Daily Par Real Yield Curve": 600,
    "FRBSF Christensen-Rudebusch Model": 575,
    "NY Fed Markets API": 550,
    "Treasury FiscalData": 550,
    "TreasuryDirect": 550,
    "OFR STFM": 525,
    "FRED API": 500,
    "FRED CSV": 450,
    "engineered": 400,
    "internal": 100,
}

_JPY_SOURCE_BY_ID = {
    "USDJPY": "BOJ Time-Series Data Search API",
    "JPY_CALL": "BOJ Time-Series Data Search API",
    "JGB10": "MOF history + CNBC latest patch",
    "US_JP_10Y": "engineered from DGS10 and JGB10",
    "CFTC_JPY_NET_OI": "CFTC Public Reporting API",
    "CFTC_JPY_GROSS_SHORT": "CFTC Public Reporting API",
    "CFTC_JPY_GROSS_LONG": "CFTC Public Reporting API",
    "CFTC_JPY_SHORT_SHARE": "CFTC Public Reporting API",
    "CFTC_JPY_OPEN_INTEREST": "CFTC Public Reporting API",
    "USDJPY_VOL20": "engineered from USDJPY",
}


def _source_rank(metric: Metric) -> int:
    rank = _SOURCE_PRECEDENCE.get(metric.source, 300)
    if metric.id.upper() in _TREASURY_CURVE_IDS and metric.source == "Treasury.gov Daily Par Yield Curve":
        return 700
    if metric.id.upper() in _TREASURY_REAL_YIELD_IDS and metric.source == "Treasury.gov Daily Par Real Yield Curve":
        return 700
    return rank


def _metric_selection_key(metric: Metric) -> Tuple[int, str, int, int]:
    usable = int(metric.status == "ok" and metric.value is not None)
    as_of = parse_date_guess(metric.as_of) or ""
    has_previous = int(metric.previous is not None)
    return usable, as_of, _source_rank(metric), has_previous


def _history_summary(metric):
    rows=sorted({str(r['date']):r['value'] for r in (metric.extra or {}).get('history',[]) if isinstance(r,dict) and r.get('date') and isinstance(r.get('value'),(int,float))}.items())
    result={'observations':len(rows),'basis':'valid observations; weekly series count weeks'}
    for n in (5,20,60):
        if len(rows)>n:
            result[str(n)]={'start':rows[-n-1][0],'end':rows[-1][0],'change':rows[-1][1]-rows[-n-1][1]}
    return result

def _canonical_metric_fact(metric: Metric, candidates: List[Metric]) -> Dict[str, Any]:
    alternatives = [
        {
            "source": candidate.source,
            "as_of": candidate.as_of,
            "status": candidate.status,
        }
        for candidate in candidates
        if candidate is not metric
    ]
    reason = (
        "按可用状态、最新有效日期、显式来源优先级、上一期可比值完整性依次选择；"
        f"本次选中 {metric.source}（as_of={metric.as_of or 'NA'}）。"
    )
    return {
        "fact_id": f"metric:{metric.id.upper()}",
        "id": metric.id.upper(),
        "name": metric.name,
        "category": metric.category,
        "value": metric.value,
        "previous": metric.previous,
        "change": metric.change,
        "unit": metric.unit,
        "as_of": metric.as_of,
        "previous_as_of": metric.previous_as_of,
        "frequency": metric.frequency,
        "source": metric.source,
        "source_url": metric.source_url,
        "status": metric.status,
        "stale_days": metric.stale_days,
        "notes": metric.notes,
        "fact_kind": "observed",
        "history_summary": _history_summary(metric),
        "distribution": {k:v for k,v in (metric.extra or {}).get("raw_latest",{}).items() if "percentile" in k.lower()},
        "source_selection": {
            "selected_source": metric.source,
            "precedence_rank": _source_rank(metric),
            "reason": reason,
            "alternatives": alternatives,
        },
    }


def _build_canonical_metrics(metrics: List[Metric]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    grouped: Dict[str, List[Metric]] = {}
    for metric in metrics:
        grouped.setdefault(metric.id.upper(), []).append(metric)

    facts: List[Dict[str, Any]] = []
    quality_flags: List[Dict[str, Any]] = []
    for metric_id in sorted(grouped):
        candidates = grouped[metric_id]
        selected = max(candidates, key=_metric_selection_key)
        facts.append(_canonical_metric_fact(selected, candidates))
        if len(candidates) > 1:
            quality_flags.append({
                "fact_id": f"quality:duplicate_metric:{metric_id}",
                "type": "source_selection",
                "severity": "info",
                "metric_id": metric_id,
                "message": f"{metric_id} 有 {len(candidates)} 个来源；模型仅使用 canonical 选中行。",
                "selected_source": selected.source,
                "discarded_sources": [m.source for m in candidates if m is not selected],
            })
        if selected.status != "ok" or selected.value is None:
            quality_flags.append({
                "fact_id": f"quality:missing_metric:{metric_id}",
                "type": "missing",
                "severity": "warning",
                "metric_id": metric_id,
                "message": selected.notes or "canonical 指标缺失或接口降级。",
            })
        elif freshness_label(selected) == "stale":
            quality_flags.append({
                "fact_id": f"quality:stale_metric:{metric_id}",
                "type": "stale",
                "severity": "warning",
                "metric_id": metric_id,
                "as_of": selected.as_of,
                "stale_days": selected.stale_days,
                "message": "canonical 指标已陈旧，只能作为背景或数据风险。",
            })
    return facts, quality_flags


def _build_derived_facts(signals: List[DerivedSignal], metrics: List[Metric]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    mm = metric_map(metrics)
    grouped: Dict[str, List[DerivedSignal]] = {}
    for signal in signals:
        grouped.setdefault(signal.id.upper(), []).append(signal)

    facts: List[Dict[str, Any]] = []
    quality_flags: List[Dict[str, Any]] = []
    for signal_id in sorted(grouped):
        candidates = grouped[signal_id]
        selected = max(candidates, key=lambda item: (int(item.value is not None), parse_date_guess(item.as_of) or "", int(item.previous is not None)))
        base_metric_id = _SIGNAL_BASE_METRICS.get(signal_id)
        base_metric_ids = _SIGNAL_BASE_FACTS.get(signal_id, [base_metric_id] if base_metric_id else [])
        if signal_id in {"SOFR_ANCHOR", "SOFR_VOLUME_IMPACT"} and not (mm.get("IORB") and mm["IORB"].value is not None):
            anchor = mm.get("POLICY_UPPER_NYFED") or mm.get("DFEDTARU")
            base_metric_ids = [anchor.id if key == "IORB" and anchor else key for key in base_metric_ids]
        base_metric = mm.get(base_metric_id or "")
        facts.append({
            "fact_id": f"derived:{signal_id}",
            "id": signal_id,
            "name": selected.name,
            "value": selected.value,
            "previous": selected.previous,
            "change": selected.change,
            "unit": selected.unit,
            "fact_kind": "calculated",
            "method_version": "2.0",
            "as_of": selected.as_of or (base_metric.as_of if base_metric else None),
            "previous_as_of": base_metric.previous_as_of if base_metric else None,
            "frequency": DATA_FREQUENCY_RULES.get(base_metric_id or signal_id, (base_metric.frequency if base_metric else "derived", "", ""))[0],
            "base_fact_ids": [f"metric:{metric_id}" for metric_id in base_metric_ids],
        })
        if len(candidates) > 1:
            quality_flags.append({
                "fact_id": f"quality:duplicate_derived:{signal_id}",
                "type": "deduplicated",
                "severity": "info",
                "signal_id": signal_id,
                "message": f"{signal_id} 出现重复衍生信号；模型仅使用最新且完整的一条。",
            })
    return facts, quality_flags


def _normalized_jpy_points(points: Any) -> List[Tuple[str, float]]:
    rows: List[Tuple[str, float]] = []
    if not isinstance(points, list):
        return rows
    for point in points:
        if not isinstance(point, dict):
            continue
        as_of = parse_date_guess(point.get("date"))
        value = point.get("value")
        if as_of and isinstance(value, (int, float)):
            rows.append((as_of, float(value)))
    return sorted(rows, key=lambda row: row[0])


def _jpy_change(rows: List[Tuple[str, float]], days: int) -> Tuple[Optional[float], Optional[float], Optional[str]]:
    if not rows:
        return None, None, None
    latest_date = parse_date_guess(rows[-1][0])
    if not latest_date:
        return None, None, None
    # Daily windows count distinct valid observations, not calendar days.
    previous = rows[-days-1] if len(rows) > days else None
    if previous is None:
        return None, None, None
    change = rows[-1][1] - previous[1]
    pct_change = (change / previous[1] * 100.0) if previous[1] else None
    return change, pct_change, previous[0]


def _compact_jpy_carry_payload() -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    from .evidence import JPY_UNITS
    from .jpy_carry import _decompose_cftc_net

    payload = load_jpy_carry_history_payload()
    quality_flags: List[Dict[str, Any]] = []
    if not payload or not isinstance(payload.get("jpy_carry"), dict):
        quality_flags.append({
            "fact_id": "quality:jpy_carry_missing",
            "type": "missing",
            "severity": "warning",
            "message": "JPY carry 数据缺失；不得把缺失解释为中性。",
        })
        return None, quality_flags

    jpy = payload["jpy_carry"]
    history = jpy.get("history") if isinstance(jpy.get("history"), dict) else {}
    cards = {card.get("id"): card for card in jpy.get("cards", []) if isinstance(card, dict) and card.get("id")}
    indicator_facts: List[Dict[str, Any]] = []
    for indicator_id in sorted(history):
        rows = _normalized_jpy_points(history.get(indicator_id))
        if not rows:
            quality_flags.append({
                "fact_id": f"quality:jpy_missing:{indicator_id}",
                "type": "missing",
                "severity": "warning",
                "metric_id": indicator_id,
                "message": "JPY carry 指标无可用观测。",
            })
            continue
        change_1d, change_1d_pct, compare_1d = _jpy_change(rows, 1)
        change_5d, change_5d_pct, compare_5d = _jpy_change(rows, 5)
        change_20d, change_20d_pct, compare_20d = _jpy_change(rows, 20)
        latest_value = rows[-1][1]
        percentile = sum(1 for _, value in rows if value <= latest_value) / len(rows)
        card = cards.get(indicator_id, {})
        indicator_facts.append({
            "fact_id": f"jpy:{indicator_id}",
            "id": indicator_id,
            "name": card.get("label") or indicator_id,
            "value": latest_value,
            "unit": JPY_UNITS.get(indicator_id, ""),
            "as_of": rows[-1][0],
            "previous": rows[-2][1] if len(rows) > 1 else None,
            "previous_as_of": compare_1d,
            "frequency": "weekly" if indicator_id.startswith("CFTC_") else "daily",
            "change_1d": change_1d,
            "change_1d_pct": change_1d_pct,
            "comparison_as_of_1d": compare_1d,
            "change_5d": change_5d,
            "change_5d_pct": change_5d_pct,
            "comparison_as_of_5d": compare_5d,
            "change_20d": change_20d,
            "change_20d_pct": change_20d_pct,
            "comparison_as_of_20d": compare_20d,
            "history_percentile": percentile if len(rows) >= 52 else None,
            "comparison_basis": "valid_observations; CFTC observations are weeks",
            "history_observations": len(rows),
            "source": _JPY_SOURCE_BY_ID.get(indicator_id, "see jpy_carry sources"),
            "interpretation_note": None,
        })

    # Reconstruct from dated legs, including when replaying a pre-fix capture.
    # An old generated explanation cannot verify positions or OTC currency flows.
    by_id = {row["id"]: row for row in indicator_facts}
    legs = [by_id.get("CFTC_JPY_" + key, {}) for key in ("GROSS_SHORT", "GROSS_LONG", "SHORT_SHARE")]
    dates = {(leg.get("previous_as_of"), leg.get("as_of")) for leg in legs}
    prior_day = day = short_change = long_change = share_change = net_change = net = None
    if len(dates) == 1 and all(leg.get("change_1d") is not None for leg in legs):
        prior_day, day = dates.pop()
        short_change, long_change, share_change = (leg["change_1d"] for leg in legs)
        net_change = long_change - short_change
        net = legs[1]["value"] - legs[0]["value"]
    decomposition = _decompose_cftc_net(short_change, long_change, share_change, net_change, net)
    compact = {
        "meta": jpy.get("meta", {}),
        "indicators": indicator_facts,
        "cftc_decomposition": {
            "fact_id": "jpy:CFTC_DECOMPOSITION",
            "as_of": day, "previous_as_of": prior_day, "net_contracts": net,
            "driver": decomposition.get("driver", "unknown"),
            "text": decomposition.get("text", ""),
            "gross_short_change": short_change,
            "gross_long_change": long_change,
            "short_share_change": share_change,
            "net_change": net_change,
            "carry_usd_support": decomposition.get("carry_usd_support", False),
        },
        "sources": jpy.get("sources", []),
        "notes": jpy.get("notes", []),
    }
    return compact, quality_flags


def _build_event_facts(upcoming_auctions: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    quality_flags: List[Dict[str, Any]] = []
    if not upcoming_auctions or upcoming_auctions.get("status") != "ok":
        quality_flags.append({
            "fact_id": "quality:upcoming_auctions_missing",
            "type": "missing",
            "severity": "warning",
            "message": "未来拍卖日程缺失或抓取失败；未知发行量不得视为零。",
        })
        return {"upcoming_auctions": [], "gross_totals": [], "status": "missing"}, quality_flags

    auctions = upcoming_auctions.get("auctions") or upcoming_auctions.get("next_auctions") or []
    compact_auctions: List[Dict[str, Any]] = []
    totals: Dict[Tuple[str, str, str], float] = {}
    totals_by_auction_date: Dict[str, float] = {}
    totals_by_issue_date: Dict[str, float] = {}
    totals_by_security_type: Dict[str, float] = {}
    for index, item in enumerate(auctions):
        if not isinstance(item, dict):
            continue
        auction_date = item.get("auctionDate") or "NA"
        issue_date = item.get("issueDate") or "NA"
        security_type = item.get("securityType") or "NA"
        security_term = item.get("securityTerm") or "NA"
        amount = item.get("offeringAmount")
        amount_value = float(amount) if isinstance(amount, (int, float)) else None
        fact_id = f"event:auction:{auction_date}:{security_type}:{security_term}:{item.get('cusip') or index}"
        compact_auctions.append({
            "fact_id": fact_id,
            "event_type": "treasury_auction_announcement",
            "announcement_date": item.get("announcementDate") or None,
            "auction_date": auction_date,
            "issue_date": issue_date,
            "security_type": security_type,
            "security_term": security_term,
            "cusip": item.get("cusip") or "",
            "gross_announced_offering_usd_bn": amount_value,
            "maturities_usd_bn": None,
            "net_cash_impact_usd_bn": None,
            "reserve_impact": "unknown_without_settlement_maturities_tga_and_funding_confirmation",
            "source": "TreasuryDirect",
        })
        if amount_value is None:
            quality_flags.append({
                "fact_id": f"quality:auction_amount_missing:{auction_date}:{security_type}:{security_term}:{index}",
                "type": "missing",
                "severity": "warning",
                "event_fact_id": fact_id,
                "message": "未来拍卖 offeringAmount 待公布，不得按零计。",
            })
        else:
            key = (auction_date, issue_date, security_type)
            totals[key] = totals.get(key, 0.0) + amount_value
            totals_by_auction_date[auction_date] = totals_by_auction_date.get(auction_date, 0.0) + amount_value
            totals_by_issue_date[issue_date] = totals_by_issue_date.get(issue_date, 0.0) + amount_value
            totals_by_security_type[security_type] = totals_by_security_type.get(security_type, 0.0) + amount_value

    gross_totals = [
        {
            "fact_id": f"event:gross_total:{auction_date}:{issue_date}:{security_type}",
            "auction_date": auction_date,
            "issue_date": issue_date,
            "security_type": security_type,
            "gross_announced_offering_usd_bn": amount,
            "maturities_usd_bn": None,
            "net_cash_impact_usd_bn": None,
            "reserve_impact": "unknown_without_settlement_maturities_tga_and_funding_confirmation",
        }
        for (auction_date, issue_date, security_type), amount in sorted(totals.items())
    ]
    gross_totals_by_auction_date = [
        {
            "fact_id": f"event:gross_total_by_auction_date:{auction_date}",
            "auction_date": auction_date,
            "gross_announced_offering_usd_bn": amount,
            "maturities_usd_bn": None,
            "net_cash_impact_usd_bn": None,
            "reserve_impact": "unknown_without_settlement_maturities_tga_and_funding_confirmation",
        }
        for auction_date, amount in sorted(totals_by_auction_date.items())
    ]
    gross_totals_by_issue_date = [
        {
            "fact_id": f"event:gross_total_by_issue_date:{issue_date}",
            "issue_date": issue_date,
            "gross_announced_offering_usd_bn": amount,
            "maturities_usd_bn": None,
            "net_cash_impact_usd_bn": None,
            "reserve_impact": "unknown_without_settlement_maturities_tga_and_funding_confirmation",
        }
        for issue_date, amount in sorted(totals_by_issue_date.items())
    ]
    gross_totals_by_security_type = [
        {
            "fact_id": f"event:gross_total_by_security_type:{security_type}",
            "security_type": security_type,
            "gross_announced_offering_usd_bn": amount,
            "maturities_usd_bn": None,
            "net_cash_impact_usd_bn": None,
            "reserve_impact": "unknown_without_settlement_maturities_tga_and_funding_confirmation",
        }
        for security_type, amount in sorted(totals_by_security_type.items())
    ]
    gross_total_announced = sum(totals_by_auction_date.values()) if totals_by_auction_date else None
    return {
        "status": "ok",
        "as_of": upcoming_auctions.get("as_of"),
        "source_url": upcoming_auctions.get("source_url"),
        "upcoming_auctions": compact_auctions,
        "gross_totals": gross_totals,
        "gross_totals_by_auction_date": gross_totals_by_auction_date,
        "gross_totals_by_issue_date": gross_totals_by_issue_date,
        "gross_totals_by_security_type": gross_totals_by_security_type,
        "gross_total_announced": {
            "fact_id": "event:gross_total_announced",
            "gross_announced_offering_usd_bn": gross_total_announced,
            "maturities_usd_bn": None,
            "net_cash_impact_usd_bn": None,
            "reserve_impact": "unknown_without_settlement_maturities_tga_and_funding_confirmation",
        },
        "gross_not_net_rule": "offeringAmount 仅为已公告毛发行；maturities/net_cash_impact/reserve_impact 在缺少结算、到期、TGA和融资确认时保持未知。",
    }, quality_flags


def _format_signals_table_for_prompt(signals: List[DerivedSignal], metrics: List[Metric]) -> str:
    mm = metric_map(metrics)
    lines = [
        "| 信号ID | 信号名称 | 最新值 | 最新日期 | 上一期值 | 上期日期 | 边际变化 | 频率/口径 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in signals:
        vid = s.id or ""
        name = s.name or vid
        base_metric = mm.get(_SIGNAL_BASE_METRICS.get(vid, ""))
        as_of = s.as_of or (base_metric.as_of if base_metric else None) or "NA"
        previous_as_of = (base_metric.previous_as_of if base_metric else None) or "NA"
        frequency = DATA_FREQUENCY_RULES.get(_SIGNAL_BASE_METRICS.get(vid, vid), (base_metric.frequency if base_metric else "派生信号", "", ""))[0]
        value_str = _format_signal_value(s.value, s.unit)
        prev_str = _format_signal_value(s.previous, s.unit) if s.previous is not None else "首期/无上一期"
        change_str = _format_signal_value(s.change, s.unit) if s.change is not None else "首期/无上一期"
        lines.append(f"| {vid} | {name} | {value_str} | {as_of} | {prev_str} | {previous_as_of} | {change_str} | {frequency} |")
    return "\n".join(lines)


def _format_quantity_metrics_table_for_prompt(metrics: List[Metric]) -> str:
    required_ids = ["SOFR_VOLUME", "TBILL_AUCTION_SIZE", "TBILL_AUCTION_BTC"]
    mm = metric_map(metrics)
    lines = [
        "| 指标ID | 最新值 | 上一期值 | 边际变化 | 日期 | 状态 | 解释要求 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    explain = {
        "SOFR_VOLUME": "分析SOFR或SOFR-政策锚时必须引用，用于判断利率偏离作用在多大的回购交易量上。",
        "TBILL_AUCTION_SIZE": "分析短债供给吸收时必须引用，不能只看认购倍数。",
        "TBILL_AUCTION_BTC": "必须与TBILL_AUCTION_SIZE配对解释，判断大规模供给是否被需求承接。",
    }
    for metric_id in required_ids:
        m = mm.get(metric_id)
        if not m:
            lines.append(f"| {metric_id} | 缺失 | 缺失 | 缺失 | NA | missing | {explain[metric_id]}缺失时标记为数据风险。 |")
            continue
        lines.append(
            f"| {metric_id} | {format_number(m.value, m.unit)} | {format_number(m.previous, m.unit)} | "
            f"{format_change(m.change, m.unit)} | {m.as_of or 'NA'} | {freshness_label(m)} | {explain[metric_id]} |"
        )
    return "\n".join(lines)


def _format_upcoming_auctions_table_for_prompt(upcoming_auctions: Optional[Dict[str, Any]]) -> str:
    if not upcoming_auctions or upcoming_auctions.get("status") != "ok":
        return "未来拍卖日程缺失或抓取失败；必须在risk_flags中标为data风险，不得把未知发行量当成零发行。"
    rows = [
        "| 拍卖日 | 结算日 | 类型 | 期限 | 发行规模 | CUSIP |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in upcoming_auctions.get("next_auctions", [])[:12]:
        rows.append(
            f"| {item.get('auctionDate') or 'NA'} | {item.get('issueDate') or 'NA'} | "
            f"{item.get('securityType') or 'NA'} | {item.get('securityTerm') or 'NA'} | "
            f"{item.get('offeringAmountText') or '待公布'} | {item.get('cusip') or 'NA'} |"
        )
    if len(rows) == 2:
        rows.append("| 无未来拍卖 | NA | NA | NA | NA | NA |")
    return "\n".join(rows)


def analysis_output_contract() -> Dict[str, Any]:
    return {
        "format": "strict_json_only",
        "language": "中文",
        "style": "用普通话先说结论，再说为什么、影响谁、哪里还需要确认。首段和解释合计约150到220字，避免重复。",
        "conclusion_rule": "stance.one_liner 是一句短结论，stance.score_text 是首页解释，写出主因相对历史的位置、支持或限制判断的另一条证据、对未来几周美股的含义。两段合计90到300字。stance.cross_check_ids 引用一到两条不同于主因依据的有效读数，至少一项有独立底层来源。stance.watch_fact_ids 引用一条与 next_checks 首项对应的当前 metric 或 derived 读数，供下一期跟踪。首项说明变化条件和改判方向。仅在暂无明确主因或数据不足时允许这两组引用为空。",
        "forbidden_outputs": ["html", "markdown", "code_fence", "free_text_before_or_after_json"],
        "required_top_level_fields": ["meta", "stance", "axis_assessment", "horizon_assessment", "key_takeaways", "risk_flags", "narrative_blocks"],
        "fact_scope_rule": "只用 data.facts 内的原始、派生、事件、日元、质量及已提供的投资研究事实。只引用程序给出的值和窗口，不用旧报告、规则分数或图形推算。",
        "canonical_metrics_rule": "每个metric ID只能引用唯一canonical row；source_selection记录选中来源、优先级、原因和备选来源。",
        "four_axis_rule": "先独立评估四轴：funding_price资金价格、liquidity_buffer数量与缓冲、treasury_pricing美债供给与资产定价、cross_market_transmission跨市场传导与杠杆；再综合形成stance，不得用单一总分替代。",
        "market_focus_rule": "investment_assessment.market_focus 和 btc_focus 分别说明美股和BTC近期最敏感的变量。归因时须引用有效候选变量和自身价格或收益（market:SP500:* 或 market:CBBTCUSD:*），最多五项。证据不足用暂无明确主因。缺少有效BTC日价时省略 btc_focus。周度联动只作历史背景，不能拿本周的统计替代当日证据。缺口说明写入限制，不将 coverage、quality、event、calendar 作为近期关注的事实引用。",
        "dominant_factor_rule": "在 stance.dominant_factor 里只选一个主因。axis 填 funding_price、liquidity_buffer、treasury_pricing 或 undetermined。kind 填边际变化、持续因素、读数修订或暂无明确主因。label 用24字以内写具体因素。fact_ids 引用一至三个有效读数，至少一个直接支持所选资金渠道；边际变化和读数修订各需相应的非零 comparison。无法排出明确主因时填 undetermined、暂无明确主因和空 fact_ids。",
        "horizon_rule": "另按immediate即时1—3个交易日、tactical战术1—4周、structural结构1—3个月输出horizon_assessment。frequency是发布频率，horizon是机制作用期限，transmission_lag是下游传导滞后，三者不得混用。单日变化不得机械外推为战术趋势；同一底层指标只有机制已拆分时才可跨期限使用，例如RRP_FLOW用于即时、RRP_BUFFER用于结构。每个期限必须引用存在的fact_ids。",
        "p0_confirmation_rule": "P0 仅用于已实现的严重压力，填 market、high、observed。至少两种机制在同一观测窗口有新鲜、方向一致、底层互不重合的证据，且至少一项达到异常标准。所有确认依据同时列入本条 fact_ids 和 evidence_refs。融资 P0 须引用 EFFR 和同日政策上限，或 SOFR、BGCR、TGCR 中的一项和同日 SRP_RATE。融资利率须严格高于对应基准，并另有独立的同窗口压力确认。仅高于 IORB、低 RRP、未来毛发行、情景或缺口均不足以触发 P0。",
        "claim_rule": "观察栏只写 observed。风险栏可用 observed、inference、scenario，条件情景必须有 condition。两栏各条给全局唯一 dedupe_key、合法 fact_ids、evidence_refs。投资栏另按资产与情景契约。",
        "marginal_change_rule": "边际变化不能只写数值，必须说明上升/下降对融资压力、流动性或资产定价的含义。",
        "freshness_evidence_rule": "evidence_refs 指向本条 fact_ids 中的事实。程序呈现数值、观测日、前值或变化、单位等可用信息。P0 只接受新鲜证据。",
        "scale_rule": "按所讨论的市场配对规模与价格。回购看同日融资溢价、成交量和成本估算，已完成的短债拍卖看同场规模、投标倍数和吸收压力。不同期限组合的拍卖不可直接环比。",
        "required_scale_mentions_rule": "若涉及SOFR/回购融资，fact_ids必须包含metric:SOFR_VOLUME或derived:SOFR_VOLUME_IMPACT；若涉及已完成T-bill拍卖吸收，必须同时引用derived:TBILL_AUCTION_STRESS、metric:TBILL_AUCTION_SIZE和metric:TBILL_AUCTION_BTC。",
        "gross_auction_rule": "拍卖公告总量引用已算好的 event:gross_total 系列；未来结算窗口引用 calendar 系列。未知金额、到期量和净现金影响保持未知。只有结算净额、TGA、准备金或资金价格确认后，才可认定已发生资金冲击。",
        "dynamic_sections_rule": "key_takeaways和risk_flags各0-5条，动态生成；两数组dedupe_key全局唯一，不得重复同一风险。",
        "risk_type_rule": "risk_flags.type必须区分market与data；数据缺口不能写成真实市场压力。",
        "indicator_mention_rule": "正文解释观察的方向、影响和限制。完整 ISO 日期按需使用，市场数值由程序写入证据。",
        "number_format_rule": "金额、利率、点差等市场读数统一由结构化事实渲染。模型只写定性解释。",
        "rrp_rule": "必须用RRP_FLOW说明边际流量方向，用RRP_BUFFER说明存量缓冲垫厚度；RRP下降短期可释放流动性，但极低RRP_BUFFER仅代表结构脆弱性，单独最高为P1。",
        "treasury_yields_rule": "国债收益率名义主框架固定为1Y/3Y/5Y/7Y：1Y近端政策路径、3Y中段再定价、5Y/7Y腹部传导。四个期限都必须拆成水平+边际变化，并直接引用canonical/derived facts；腹部斜率使用脚本预计算事实。10Y仅作曲线/长期名义折现率背景，不替代1Y/3Y/5Y/7Y。",
        "expectations_decomposition_rule": "1Y/3Y保留名义政策路径口径；官方同口径日频实际收益率从5Y开始。5Y/7Y必须结合DFII5/DFII7与脚本预计算UST_5Y_BREAKEVEN/UST_7Y_BREAKEVEN拆分真实贴现率和通胀补偿。通胀补偿包含预期通胀、风险溢价与TIPS流动性影响，不得称纯通胀预期。FRBSF_EXPECTED_SHORT_2Y/10Y和FRBSF_TERM_PREMIUM_2Y/10Y属于期限结构模型分解，不是SOFR期货直接定价、调查共识或唯一因果结论。归因使用与某驱动一致/候选驱动/置信度表述，不得依赖新闻标题断言唯一原因。",
        "jpy_carry_rule": "JPY Carry按融资成本、美日利差、USD/JPY趋势与波动、CFTC多空拆解、风险资产传导分析。只有cftc_decomposition.driver为short_building或two_sided_building_short_dominant时，才能称该类期货空头主导增仓；美元资金流向仍需独立证据；long_unwinding、two_sided_building_long_dominant、two_sided_reduction、mixed或unknown均不得声称carry在加杠杆。水平拥挤与当下流量必须分开。",
        "json_schema_summary": {
            "stance": ["label", "confidence", "score_text", "one_liner", "dominant_factor", "cross_check_ids", "watch_fact_ids"],
            "axis_item": ["label", "summary", "confidence", "coverage_limits", "fact_ids"],
            "horizon_item": ["label", "window", "summary", "confidence", "coverage_limits", "fact_ids"],
            "key_takeaway_item": ["title", "text", "evidence", "evidence_refs", "related_indicators", "claim_type", "condition", "dedupe_key", "fact_ids"],
            "risk_flag_item": ["priority", "severity", "type", "title", "text", "evidence", "evidence_refs", "related_indicators", "claim_type", "condition", "dedupe_key", "fact_ids"],
            "narrative_blocks.treasury_yields": ["label", "one_liner", "analysis"],
            "narrative_blocks.jpy_carry": ["label", "one_liner", "analysis"],
        },
    }


def build_model_input_package(trigger: str, generated: str, metrics: List[Metric], signals: List[DerivedSignal], upcoming_auctions: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    canonical_metrics, metric_quality = _build_canonical_metrics(metrics)
    derived_facts, signal_quality = _build_derived_facts(signals, metrics)
    event_facts, event_quality = _build_event_facts(upcoming_auctions)
    jpy_carry, jpy_quality = _compact_jpy_carry_payload()
    quality_flags = metric_quality + signal_quality + event_quality + jpy_quality
    return {
        "task": "基于唯一、可追溯的 canonical facts，完成四轴美元流动性分析并输出固定前端可渲染的严格 analysis.json。",
        "trigger": trigger or "默认运行",
        "generated_at_bjt": generated,
        "intro_document": load_intro(),
        "analysis_prompt": load_prompt(),
        "data": {
            "facts": {
                "canonical_metrics": canonical_metrics,
                "derived_facts": derived_facts,
                "event_facts": event_facts,
                "jpy_carry": jpy_carry,
                "quality_flags": quality_flags,
                "source_selection_policy": {
                    "dedupe_key": "upper(metric.id)",
                    "selection_order": ["usable status/value", "latest as_of", "explicit source precedence", "previous-value completeness"],
                    "treasury_curve_precedence": ["Treasury.gov Daily Par Yield Curve", "Treasury.gov Daily Par Real Yield Curve", "FRBSF Christensen-Rudebusch Model", "FRED API", "FRED CSV"],
                    "rule": "snapshot/SQLite 可保留多来源；模型事实包每个 metric ID 只暴露一个 canonical row，并记录选中原因与备选来源。",
                },
            },
            "required_fact_ids": {
                "quantity_metrics": ["metric:SOFR_VOLUME", "metric:TBILL_AUCTION_SIZE", "metric:TBILL_AUCTION_BTC"],
                "quantity_signals": ["derived:SOFR_VOLUME_IMPACT", "derived:TBILL_AUCTION_STRESS"],
                "treasury_belly": ["metric:DGS1", "metric:DGS3", "metric:DGS5", "metric:DGS7"],
                "real_yield_inflation_decomposition": ["metric:DFII5", "metric:DFII7", "derived:UST_5Y_BREAKEVEN", "derived:UST_7Y_BREAKEVEN"],
                "expectations_term_premium_model": ["metric:FRBSF_EXPECTED_SHORT_2Y", "metric:FRBSF_TERM_PREMIUM_2Y", "metric:FRBSF_EXPECTED_SHORT_10Y", "metric:FRBSF_TERM_PREMIUM_10Y"],
            },
            "data_frequency_rules": DATA_FREQUENCY_RULES,
            "core_indicator_impacts": CORE_INDICATOR_IMPACTS,
            "unavailable_sources": UNAVAILABLE_SOURCES,
        },
        "output_contract": analysis_output_contract(),
    }


def signal_takeaway(signal: DerivedSignal, idx: int) -> Dict[str, Any]:
    value_mention = _format_signal_mention(signal)
    titles = {
        "SOFR_ANCHOR": "回购融资相对政策锚的位置",
        "SOFR_VOLUME_IMPACT": "SOFR价格×交易量的资金成本量级",
        "TBILL_AUCTION_STRESS": "T-bill供给×需求吸收压力评分",
        "RRP_FLOW": "RRP边际流量方向",
        "RRP_BUFFER": "RRP存量缓冲垫风险",
        "TGA_FLOW": "财政现金流对准备金的边际影响",
        "CP_PROXY": "企业短融代理利差",
        "UST_10Y2Y": "10年-2年美债曲线",
        "UST_10Y3M": "10年-3个月美债曲线",
        "NFCI_LEVEL": "公开金融条件代理",
    }
    return {
        "title": titles.get(signal.id, f"关键变化 {idx + 1}"),
        "text": f"{signal.name} 为 {value_mention}，状态为{signal.severity}。{signal.interpretation}",
        "evidence": [
            f"{signal.name} {value_mention}",
            f"频率/口径：{comparison_rule(signal.id)}",
        ],
        "related_indicators": [signal.id],
        "claim_type": "observed",
        "dedupe_key": f"derived:{signal.id.lower()}",
        "fact_ids": [f"derived:{signal.id.upper()}"],
    }


def build_fallback_risk_flags(signals: List[DerivedSignal], metrics: List[Metric]) -> List[Dict[str, Any]]:
    priority_order = ["SOFR_ANCHOR", "SOFR_VOLUME_IMPACT", "TGA_FLOW", "RRP_FLOW", "RRP_BUFFER", "TBILL_AUCTION_STRESS", "UST_1Y_YIELD", "UST_3Y_YIELD", "UST_5Y_YIELD", "UST_7Y_YIELD", "HY_CHANGE", "IG_CHANGE", "VIX_RISK", "VIX_MOMENTUM", "USD_CHANGE", "NFCI_LEVEL", "CP_PROXY", "UST_10Y2Y", "UST_10Y3M", "NOMINAL_10Y", "REAL_10Y", "REAL_10Y_MOMENTUM"]
    priority_index = {signal_id: idx for idx, signal_id in enumerate(priority_order)}
    risky_signals = [s for s in signals if s.severity in {"偏紧", "紧张", "缺失"}]
    risky_signals = sorted(risky_signals, key=lambda s: priority_index.get(s.id, 99))
    flags: List[Dict[str, Any]] = []
    for idx, signal in enumerate(risky_signals[:5]):
        risk_type = "data" if signal.severity == "缺失" else "market"
        severity = "info" if risk_type == "data" else ("high" if idx < 2 else "medium")
        flags.append({
            "priority": "P1" if idx < 4 else "P2",
            "severity": severity,
            "type": risk_type,
            "title": signal.name,
            "text": f"{signal.name} 为 {_format_signal_mention(signal)}。{signal.interpretation}",
            "evidence": [
                f"{signal.name} {_format_signal_mention(signal)}",
                f"频率/口径：{comparison_rule(signal.id)}",
            ],
            "related_indicators": [signal.id],
            "claim_type": "observed",
            "dedupe_key": f"risk:derived:{signal.id.lower()}",
            "fact_ids": [f"derived:{signal.id.upper()}"],
        })
    if len(flags) < 5:
        data_gaps = [m for m in metrics if m.status != "ok" or freshness_label(m) == "stale"]
        for metric in data_gaps[: 5 - len(flags)]:
            flags.append({
                "priority": "P2",
                "severity": "info",
                "type": "data",
                "title": f"{rate_label(metric.id)} 数据滞后或降级",
                "text": f"{rate_label(metric.id)} 为 {_format_metric_mention(metric)}。{metric.notes or '该指标本次不能作为最新市场压力判断，只能作为数据风险处理。'}",
                "evidence": [
                    f"{rate_label(metric.id)} {_format_metric_mention(metric)}",
                    f"数据状态：{metric.status}，stale_days：{metric.stale_days if metric.stale_days is not None else 'NA'}",
                ],
                "related_indicators": [metric.id],
                "claim_type": "observed",
                "dedupe_key": f"risk:data:{metric.id.lower()}",
                "fact_ids": [f"metric:{metric.id.upper()}"],
            })
    return flags[:5]


def _fallback_axis_assessment(signals: List[DerivedSignal]) -> Dict[str, Any]:
    axis_signal_ids = {
        "funding_price": {"SOFR_ANCHOR", "SOFR_VOLUME_IMPACT", "BGCR_TGCR", "CP_PROXY"},
        "liquidity_buffer": {"TGA_FLOW", "RRP_FLOW", "RRP_BUFFER"},
        "treasury_pricing": {"TBILL_AUCTION_STRESS", "UST_1Y_YIELD", "UST_3Y_YIELD", "UST_5Y_YIELD", "UST_7Y_YIELD", "UST_5Y_REAL_CHANGE_BP", "UST_7Y_REAL_CHANGE_BP", "UST_5Y_BREAKEVEN", "UST_7Y_BREAKEVEN", "FRBSF_EXPECTED_SHORT_2Y_CHANGE", "FRBSF_TERM_PREMIUM_10Y_CHANGE"},
        "cross_market_transmission": {"HY_CHANGE", "IG_CHANGE", "VIX_RISK", "VIX_MOMENTUM", "USD_CHANGE", "NFCI_LEVEL"},
    }
    labels = {"紧张": 4, "偏紧": 3, "中性": 2, "偏松": 1, "缺失": 0}
    result: Dict[str, Any] = {}
    for axis, ids in axis_signal_ids.items():
        selected = [signal for signal in signals if signal.id in ids]
        selected.sort(key=lambda signal: labels.get(signal.severity, 2), reverse=True)
        lead = selected[0] if selected else None
        result[axis] = {
            "label": lead.severity if lead else "数据不足",
            "summary": lead.interpretation if lead else "规则摘要缺少足够事实，等待模型复核。",
            "fact_ids": [f"derived:{signal.id.upper()}" for signal in selected[:4]],
        }
    return result


def _fallback_horizon_assessment(signals: List[DerivedSignal], metrics: List[Metric]) -> Dict[str, Any]:
    signal_map = {signal.id: signal for signal in signals}
    metric_ids = {metric.id.upper() for metric in metrics}

    def available_fact_ids(signal_ids: List[str], raw_metric_ids: List[str]) -> List[str]:
        facts = [f"derived:{signal_id}" for signal_id in signal_ids if signal_id in signal_map]
        facts.extend(f"metric:{metric_id}" for metric_id in raw_metric_ids if metric_id in metric_ids)
        return facts

    return {
        "immediate": {
            "label": "中性",
            "window": "1—3个交易日",
            "summary": "规则摘要仅识别当前资金价格与当期流量，正式期限判断等待模型复核。",
            "fact_ids": available_fact_ids(
                ["SOFR_ANCHOR", "SOFR_VOLUME_IMPACT", "RRP_FLOW", "TGA_FLOW", "VIX_MOMENTUM"],
                ["SOFR", "SOFR_VOLUME"],
            )[:6],
        },
        "tactical": {
            "label": "数据不足",
            "window": "1—4周",
            "summary": "规则摘要不从单日变化外推战术趋势；需要多期方向、美债腹部、信用与杠杆事实。",
            "fact_ids": available_fact_ids(
                ["UST_BELLY_MOMENTUM", "UST_5Y_REAL_CHANGE_BP", "UST_7Y_REAL_CHANGE_BP", "UST_5Y_BREAKEVEN", "UST_7Y_BREAKEVEN", "FRBSF_EXPECTED_SHORT_2Y_CHANGE", "FRBSF_TERM_PREMIUM_10Y_CHANGE", "HY_CHANGE", "IG_CHANGE", "VIX_RISK"],
                [],
            )[:6],
        },
        "structural": {
            "label": signal_map.get("RRP_BUFFER").severity if signal_map.get("RRP_BUFFER") else "数据不足",
            "window": "1—3个月",
            "summary": "结构期限关注RRP存量缓冲、准备金、QT背景与低频金融条件，不把低频数据写成当日冲击。",
            "fact_ids": available_fact_ids(
                ["RRP_BUFFER", "NFCI_LEVEL", "REAL_10Y"],
                ["WRESBAL", "SOMA"],
            )[:6],
        },
    }


def build_fallback_analysis(generated: str, context: Dict[str, Any], signals: List[DerivedSignal], highlights: List[str]) -> Dict[str, Any]:
    stance = context.get("stance", "中性")
    metrics = [Metric(**m) for m in context.get("metrics", [])]
    priority = {"SOFR_ANCHOR": 0, "SOFR_VOLUME_IMPACT": 1, "TGA_FLOW": 2, "RRP_FLOW": 3, "RRP_BUFFER": 4, "TBILL_AUCTION_STRESS": 5, "UST_1Y_YIELD": 6, "UST_3Y_YIELD": 7, "UST_5Y_YIELD": 8, "UST_7Y_YIELD": 9, "HY_CHANGE": 10, "IG_CHANGE": 11, "VIX_RISK": 12, "VIX_MOMENTUM": 13, "UST_10Y2Y": 14, "UST_10Y3M": 15, "NOMINAL_10Y": 16, "REAL_10Y": 17, "REAL_10Y_MOMENTUM": 18, "NFCI_LEVEL": 19, "CP_PROXY": 20}
    selected = sorted(signals, key=lambda s: priority.get(s.id, 99))[:5]
    data_as_of = None
    dates = [m.as_of for m in metrics]
    today = now_bjt().date()
    valid = []
    for raw in dates:
        parsed = parse_date_guess(raw)
        if not parsed:
            continue
        try:
            from datetime import datetime as _dt
            if _dt.fromisoformat(parsed).date() <= today:
                valid.append(parsed)
        except ValueError:
            continue
    data_as_of = max(valid) if valid else None
    takeaways = [signal_takeaway(signal, idx) for idx, signal in enumerate(selected)]
    takeaway_fact_ids = {fact_id for item in takeaways for fact_id in item.get("fact_ids", [])}
    risk_flags = [
        item for item in build_fallback_risk_flags(signals, metrics)
        if not takeaway_fact_ids.intersection(item.get("fact_ids", []))
    ]

    return {
        "meta": {
            "generated_at_bjt": generated,
            "data_as_of": data_as_of,
            "model": "rule_summary",
            "input_freshness_note": "脚本自动摘要，模型分析后更新。",
        },
        "stance": {
            "label": stance,
            "score_text": "规则摘要仅供兜底展示；正式结论须由四轴事实综合形成。",
            "one_liner": f"今日美元流动性规则摘要为{stance}，等待模型按四轴事实复核。",
            "confidence": "低",
        },
        "axis_assessment": _fallback_axis_assessment(signals),
        "horizon_assessment": _fallback_horizon_assessment(signals, metrics),
        "key_takeaways": takeaways,
        "risk_flags": risk_flags,
        "narrative_blocks": {
            "summary": f"今日美元流动性整体{stance}。",
            "rates": "短端资金利率重点看相对政策锚的位置，尤其是SOFR-IORB；同时用SOFR交易量把价格偏离转化为量级冲击。",
            "balance_sheet": "TGA、RRP与准备金水位决定负债端缓冲空间，RRP需要区分边际方向和存量缓冲垫。",
            "market_transmission": "信用、离岸美元、10年期国债收益率和VIX用于确认压力是否外溢到证券市场。",
            "treasury_yields": {
                "label": "中性",
                "one_liner": "1Y/3Y/5Y/7Y名义腹部组合用于拆分政策路径与腹部传导，5Y/7Y实际收益率、通胀补偿和FRBSF模型用于解释驱动。",
                "analysis": "1Y看近端政策路径，3Y看中段再定价，5Y/7Y看腹部传导；5Y/7Y官方实际收益率与通胀补偿用于拆分真实贴现率和通胀补偿，FRBSF平均预期短率与期限溢价用于模型分解。所有分解都不是期货或调查共识，10Y仅作长期背景。",
            },
        },
    }


def describe_rate_change(metric: Metric) -> str:
    if metric.status != "ok" or metric.value is None:
        return "本次未取到可用数据，不能判断边际变化。"
    if metric.change is None:
        return "缺少上一期可比数据，暂不能判断边际方向。"
    if metric.unit == "%":
        change_value = abs(metric.change * 100.0)
        change_text = f"{change_value:.1f}bp"
    elif metric.unit == "USD bn":
        change_value = abs(metric.change)
        change_text = f"{change_value:.1f}十亿美元"
    elif metric.unit == "ratio":
        change_value = abs(metric.change)
        change_text = f"{change_value:.2f}倍"
    else:
        change_value = abs(metric.change)
        change_text = f"{change_value:.2f}{metric.unit}"
    if change_value < 0.05:
        return "较上一期基本持平，说明边际资金价格没有明显变化。"
    up_text, down_text = RATE_CHANGE_IMPLICATIONS.get(metric.id, ("该指标边际上升，需要结合其他指标判断压力", "该指标边际下降，需要结合其他指标判断宽松程度"))
    if metric.change > 0:
        return f"上升 {change_text}，{up_text}。"
    return f"下降 {change_text}，{down_text}。"


def markdown_table(headers: List[str], rows: List[List[str]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        out.append("| " + " | ".join(str(x).replace("\n", " ") for x in row) + " |")
    return "\n".join(out)


def build_report(trigger: str, metrics: List[Metric], signals: List[DerivedSignal], score: float, highlights: List[str], chart_paths: Optional[List[str]] = None, upcoming_auctions: Optional[Dict[str, Any]] = None) -> Tuple[str, Dict[str, Any], Dict[str, Any]]:
    generated = now_bjt().strftime("%Y-%m-%d %H:%M:%S %Z")
    stance = stance_from_score(score)

    metric_rows = []
    for m in metrics:
        metric_rows.append([m.category, m.id, m.name, format_number(m.value, m.unit), format_change(m.change, m.unit), m.as_of or "NA", m.frequency, freshness_label(m)])

    mm = metric_map(metrics)
    rate_rows = []
    for metric_id in ("EFFR", "SOFR", "IORB", "OBFR", "TGCR", "BGCR", "DGS1", "DGS3", "DGS5", "DGS7", "DGS10", "DFII10"):
        metric = mm.get(metric_id)
        if not metric:
            continue
        rate_rows.append([
            rate_label(metric.id),
            RATE_MEANINGS.get(metric.id, metric.name),
            describe_rate_change(metric),
        ])

    signal_rows = []
    for s in signals:
        signal_rows.append([s.name, format_number(s.value, s.unit), s.severity, s.interpretation])

    unavailable_rows = [[x["name"], x["reason"], x["proxy"]] for x in UNAVAILABLE_SOURCES]
    errors = [m for m in metrics if m.status not in {"ok"}]
    error_lines = [f"- {m.id}: {m.status}; {m.notes}" for m in errors]
    top_highlights = highlights[:5] if highlights else ["未发现明显单点压力，需结合数据新鲜度继续观察。"]

    model_input = build_model_input_package(trigger, generated, metrics, signals, upcoming_auctions)
    context = {
        "trigger": trigger,
        "generated_at_bjt": generated,
        "stance": stance,
        "score": score,
        "metrics": [asdict(m) for m in metrics],
        "derived_signals": [asdict(s) for s in signals],
        "unavailable_sources": UNAVAILABLE_SOURCES,
        "model_prompt": load_prompt(),
        "data_frequency_rules": DATA_FREQUENCY_RULES,
        "core_indicator_impacts": CORE_INDICATOR_IMPACTS,
        "chart_paths": chart_paths or [],
        "upcoming_auctions": upcoming_auctions or {},
        "model_input_schema": "See usd_liquidity_model_input_*.json generated in the same output run.",
    }

    report = f"""# 美元流动性日度简报

生成时间：{generated}
触发语：{trigger or "默认运行"}

## 1. 今日结论

总判断：{stance}

规则分数：{score:.1f}。该分数只用于排序风险，不是投资建议。

关键依据：
"""
    for item in top_highlights:
        report += f"- {item}\n"

    report += "\n## 2. 利率表\n\n"
    report += markdown_table(["利率", "含义", "边际变化"], rate_rows)

    report += "\n\n## 3. 关键利差和衍生信号\n\n"
    report += markdown_table(["信号", "数值", "状态", "解释"], signal_rows)

    report += "\n\n## 4. 数据指标\n\n"
    report += markdown_table(["模块", "代码", "指标", "最新值", "变化", "日期", "频率", "状态"], metric_rows)

    report += "\n\n## 5. 缺失数据与接口降级\n\n"
    report += markdown_table(["缺失项", "原因", "替代观察"], unavailable_rows)
    if error_lines:
        report += "\n\n" + "\n".join(error_lines)
    else:
        report += "\n\n- 无关键接口错误。"

    return report, context, model_input
