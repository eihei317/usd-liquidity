"""Create the reader's daily view from one frozen analysis and its own facts."""
from scripts.evidence import format_fact_evidence, format_historical_context
from scripts.investment_review import BJT, _timestamp


def _valid_comparison_dates(row, capture):
    try:
        previous = _timestamp(row.get("previous_package_generated_at_bjt"))
    except ValueError:
        return False
    start, end = row.get("previous_as_of"), row.get("as_of")
    return bool(capture and previous < capture and start and end and start <= end
                and start <= previous.astimezone(BJT).date().isoformat()
                and end <= capture.astimezone(BJT).date().isoformat())


def _first_changed_comparison(references, catalog, usable, seen):
    # Prefer explicitly cited changes over comparisons for supporting indicators.
    direct = [key for key in references if key.startswith("comparison:")]
    for key in direct + references:
        fact = catalog.get(key, {})
        for ref in [key, *fact.get("base_fact_ids", [])]:
            family, _, tail = ref.partition(":")
            if family not in ("metric", "comparison", "trend", "market"):
                continue
            indicator = tail.partition(":")[0]
            row = usable.get(indicator)
            if row and indicator not in seen and row["change"] != 0:
                return row
    return None


def _brief_evidence(analysis, research, catalog, usable):
    if "change_fact_ids" in research:
        by_id = {row["fact_id"]: row for row in usable.values()}
        rows = [by_id[fid] for fid in dict.fromkeys(research["change_fact_ids"]) if fid in by_id][:4]
    else:
        # Older analyses linked observations but did not link their change summary.
        rows = []
        seen = set()
        for claim in analysis.get("key_takeaways", []):
            row = _first_changed_comparison(claim.get("fact_ids", []), catalog, usable, seen)
            if row:
                rows.append(row)
                seen.add(row["id"])
            if len(rows) == 4:
                break
    return [{"fact_id": row["fact_id"], "text": format_fact_evidence(row)} for row in rows]


def _supporting_evidence(keys, catalog, shown):
    rows = []
    for key in keys:
        if key in shown or key not in catalog:
            continue
        fact = catalog[key]
        context = format_historical_context(fact)
        rows.append({"fact_id": key, "text": format_fact_evidence(fact), "context": context})
        shown.add(key)
    return rows


def build_daily_brief(analysis, investment):
    research = analysis.get("investment_assessment") or {}
    stance = analysis.get("stance") or {}
    catalog = investment.get("catalog", {})
    comparisons = investment.get("comparison_facts", [])
    generated = analysis.get("meta", {}).get("generated_at_bjt", "")
    try:
        capture = _timestamp(generated)
    except ValueError:
        capture = None
    usable = {
        row["id"]: row for row in comparisons
        if row.get("status") == "ok" and row.get("source_status", "ok") == "ok"
        and row.get("previous_source_status", "ok") == "ok" and row.get("previous") is not None
        and row.get("value") is not None and row.get("change") is not None
        and _valid_comparison_dates(row, capture)
    }
    unchanged = bool(usable) and all(row.get("comparison_kind") == "unchanged" for row in usable.values())
    comparison = research.get("change_summary", "")
    if unchanged and "change_fact_ids" not in research:
        comparison = "与上次快照可直接比较的有效指标，观测日期和数值均未变化。"
    elif not usable:
        comparison = "本期没有可直接比较的上次快照数据。"

    assets = []
    for key, name in (("equities", "美股"), ("bitcoin", "BTC")):
        asset = research.get(key)
        if asset:
            assets.append({"name": name, "bias": asset.get("liquidity_bias", ""), "horizon": asset.get("horizon", ""),
                           "confidence": asset.get("confidence", ""), "summary": asset.get("summary", ""),
                           "invalidation": asset.get("invalidation", "")})
    driver = stance.get("dominant_factor") or {}
    shown = set()
    lead = None
    if driver:
        lead = {"label": driver.get("label"), "kind": driver.get("kind"),
                "evidence": _supporting_evidence(driver.get("fact_ids", []), catalog, shown)}
    checks = _supporting_evidence(stance.get("cross_check_ids", []), catalog, shown)
    comparison_evidence = _brief_evidence(analysis, research, catalog, usable)
    evidence = [item for item in comparison_evidence if item["fact_id"] not in shown]
    shown.update(item["fact_id"] for item in evidence)
    watch_evidence = _supporting_evidence(stance.get("watch_fact_ids", []), catalog, shown)
    return {
        "date": generated,
        "stance": stance.get("label", ""), "confidence": stance.get("confidence", ""),
        "headline": stance.get("one_liner") or stance.get("summary", ""),
        "explanation": stance.get("score_text", ""),
        "cross_checks": checks, "watch_evidence": watch_evidence,
        "dominant_factor": lead,
        "comparison": comparison, "evidence": evidence, "assets": assets,
        "watch": next(iter(research.get("next_checks") or []), ""),
        "alerts": [row["text"] + (" 触发条件：" + row["condition"] if row.get("condition") else "")
                   for row in analysis.get("risk_flags", []) if row.get("priority") == "P0" and row.get("text")],
    }


def brief_markdown(brief):
    heading = "美元流动性日报" + (" · " + brief["stance"] if brief["stance"] else "")
    date = " · ".join(filter(None, [brief["date"], "置信度" + brief["confidence"] if brief["confidence"] else ""]))
    lines = ["# " + heading, "", date]
    lead = brief.get("dominant_factor")
    if lead and lead.get("label"):
        label = lead["kind"] if lead["kind"] == "暂无明确主因" else lead["label"] + " · " + lead["kind"]
        lines += ["", "**当前主因** " + label]
    lines += ["", brief["headline"]]
    if brief.get("explanation") and brief["explanation"] != brief["headline"]:
        lines += ["", brief["explanation"]]
    if brief["alerts"]:
        lines += ["", "## 当前风险", "", *("- " + alert for alert in brief["alerts"])]
    lines += ["", "## 比上次有什么变化", "", brief["comparison"]]
    if brief["watch"]:
        lines += ["", "## 接下来观察", "", brief["watch"]]
    for title, rows in (("主因依据", (lead or {}).get("evidence")), ("交叉核对", brief.get("cross_checks")),
                        ("较上期的读数", brief["evidence"]), ("下次核对的起点", brief.get("watch_evidence"))):
        if rows:
            lines += ["", f"<details><summary>{title}</summary>", ""]
            lines += ["- " + row["text"] + row.get("context", "") for row in rows]
            lines += ["", "</details>"]
    if brief["assets"]:
        lines += ["", "## 对美股和 BTC 的影响", ""]
        for asset in brief["assets"]:
            context = "，".join(filter(None, [asset["horizon"], asset["bias"], "置信度" + asset["confidence"] if asset["confidence"] else ""]))
            lines.append(f"- **{asset['name']}**{'（' + context + '）' if context else ''}{asset['summary']}")
            if asset.get("invalidation"):
                lines.append(f"  改判条件：{asset['invalidation']}")
    lines += ["", "[查看完整看板、趋势、判断失效条件与历史覆盖](dashboard.html)"]
    return "\n".join(lines) + "\n"
