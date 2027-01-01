"use strict";

// Offline rendering regression checks. No browser, network, or production writes.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

class TestNode {
  constructor(tag = "div") {
    this.tagName = tag;
    this.children = [];
    this._text = "";
    this.className = "";
    this.style = {};
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(node => node.textContent).join(" "); }
  appendChild(node) { this.children.push(node); return node; }
  append(...nodes) { nodes.forEach(node => this.appendChild(node)); }
  replaceChildren(...nodes) { this.children = []; this._text = ""; this.append(...nodes); }
  addEventListener() {}
  getContext() { return {}; }
}

function allNodes(node) { return [node, ...node.children.flatMap(allNodes)]; }

function makeContext() {
  const ids = ["investment-assessment", "investment-facts", "research-review", "daily-brief", "key-signals",
    "options-panel", "options-charts", "charts-core", "charts-background", "data-quality",
    "cds-panel", "cds-section", "cds-charts"];
  const roots = Object.fromEntries(ids.map(id => [id, new TestNode()]));
  const document = {
    body: new TestNode("body"),
    createElement: tag => new TestNode(tag),
    createTextNode: value => { const node = new TestNode("#text"); node.textContent = value; return node; },
    getElementById: id => roots[id] || null
  };
  const context = {
    document, window: {}, location: {protocol: "file:"}, Map, Set, console,
    fetch: () => { throw new Error("Test must not make network requests"); }
  };
  vm.createContext(context);
  const file = path.join(__dirname, "../frontend/usd-liquidity-monitor/app.js");
  const source = fs.readFileSync(file, "utf8");
  assert.match(source, /init\(\);\s*$/);
  vm.runInContext(source.replace(/init\(\);\s*$/, ""), context, {filename: file});
  return {context, roots};
}

async function main() {
  const {context, roots} = makeContext();
  // The overview chart cannot bridge missing readings or invent a daily GEX series.
  const shortHistory = [{date:"2026-12-28",value:3}, {date:"2026-12-29",value:null},
                        {date:"2026-12-30",value:5}];
  const snapshot = {charts:[{id:"anchor_spreads_30d", series:[{id:"SOFR_ANCHOR",points:shortHistory}]}]};
  const overview = context.overviewMetrics(snapshot);
  assert.equal(overview.length, 1);
  assert.equal(overview[0].value, 5);
  assert.equal(overview[0].change, null);
  assert.equal(overview[0].points[1].value, null);
  assert.doesNotMatch(overview[0].caption, /IORB/);
  snapshot.charts.push({id:"options_squeezemetrics_daily_gex",series:[{
    id:"option:SP500:squeezemetrics_daily_gex",points:[{date:"2026-12-30",value:0}]}]});
  const gex = context.overviewMetrics({...snapshot, option_readings:{daily_gex:{status:"stale"}}})[1];
  assert.equal(gex.value,0);
  assert.equal(gex.unit,"亿美元");
  assert.equal(gex.stale,true);
  assert.equal(gex.change,null);
  // Treasury yield radar colors use the observed direction, independent of the level signal.
  const yieldCard = {id: "UST_1Y_YIELD", severity: "偏紧", value_text: "4.750%", previous_text: "4.770%", change_text: "-0.02%", why: "短债近端政策路径"};
  const falling = context.renderRadarItem(yieldCard);
  assert.match(falling.className, /\bloose\b/);
  assert.match(falling.textContent, /边际下行.*4\.750%.*变化 -0\.02%/);
  assert.match(falling.title, /原研究判断：偏紧/);
  assert.match(context.renderRadarItem({...yieldCard, id: "UST_5Y_YIELD", severity: "偏松", change_text: "+0.01%"}).className, /\btight\b/);
  assert.match(context.renderRadarItem({...yieldCard, id: "UST_3Y_YIELD", change_text: "0.00%"}).className, /\bneutral\b/);
  assert.match(context.renderRadarItem({...yieldCard, change_text: "NA"}).className, /\bdata-gap\b/);
  assert.match(context.renderRadarMiniItem({...yieldCard, id: "UST_10Y_REAL_LEVEL", change_text: "-0.01%"}).className, /\bloose\b/);
  assert.match(context.renderRadarMiniItem({...yieldCard, id: "UST_5Y_REAL_CHANGE_BP", value_text: "-1.0bp", change_text: "NA"}).className, /\bloose\b/);
  assert.match(context.renderRadarItem({...yieldCard, id: "SOFR_ANCHOR"}).className, /\btight\b/);
  context.renderCDS();
  assert(roots["cds-section"].hidden);
  context.renderCDS({
    AMZN: {name: "Amazon 五年期美元 CDS", value: 84.5, status: "historical", as_of: "2026-12-02", trade_count: 3},
    ORCL: {name: "Oracle 五年期美元 CDS", value: 102, status: "ok", as_of: "2026-12-14", trade_count: 1}
  }, {target: "2026-12-14"});
  assert(!roots["cds-section"].hidden);
  assert.match(roots["cds-panel"].textContent, /Oracle.*102 bp.*单笔参考.*Amazon.*84.5 bp.*仅历史/);
  assert.doesNotMatch(roots["cds-panel"].textContent, /undefined|NaN/);
  context.renderInvestmentAssessment({});
  assert.match(roots["investment-assessment"].textContent, /本版尚无投资研究结论/);
  assert.doesNotMatch(roots["investment-assessment"].textContent, /中性/);

  const malicious = "<img src=x onerror=alert(1)>";
  context.renderOptions();
  assert.equal(roots["options-panel"].textContent, "");
  const optionFacts = [
    {fact_id: "option:SPX:gross_gamma_1pct", status: "ok", value: 250000000},
    {fact_id: "option:SPX:gamma_share_7d", status: "ok", value: 0}
  ];
  const options = {
    model: {status: "ok", value: 5.12, as_of: "2026-11-20", source: malicious, source_url: "javascript:evil()"},
    positioning: {status: "ok", value: -380, as_of: "2026-11-17", source: "CFTC", source_url: "https://www.cftc.gov"},
    chain: {status: "ok", as_of: "2026-11-20", observed_at: "2026-11-20T15:00:00-05:00", open_interest_as_of: "2026-11-19",
      facts: optionFacts, strike_distribution: [{strike: 6550, share_pct: 31.3}]}
  };
  context.renderOptions(options);
  const panel = roots["options-panel"];
  assert.doesNotMatch(panel.textContent, /近期限|期权未平仓量占比|过去21个交易日/);
  assert.match(panel.textContent, /5.12 个百分点.*净空 380 手股指期货.*2.5 亿美元.*7日内到期占比 0%.*6,550 点／31.3%/);
  assert.doesNotMatch(panel.textContent, /当日到期占比/);
  assert.match(panel.textContent, /行情时刻 2026-11-20.*未平仓量日期 2026-11-19/);
  const audit = roots["data-quality"];
  context.appendOptionsCoverage(audit, {model: {missing_sp500_dates: ["2025-11-20", "2026-11-19"]}}, options);
  assert.match(audit.textContent, /美股期权数据范围与逐日缺口.*2025-11-20，2026-11-19/);
  assert.deepEqual(allNodes(panel).filter(node => node.tagName === "a").map(node => node.href), ["https://www.cftc.gov"]);
  for (const status of ["not_configured", "partial", "invalid", "redistribution_unconfirmed", "unavailable_at_cutoff"]) {
    context.renderOptions({...options, chain: {...options.chain, status}});
    assert.doesNotMatch(panel.textContent, /2.5 亿美元|6,550 点|SPX 与 SPXW · 真实期权链/);
    assert.doesNotMatch(panel.textContent, /美股期权数据范围与逐日缺口/);
  }
  context.renderOptions({...options, model: {...options.model, status: "partial_latest"},
    chain: {...options.chain, status: "stale", input_status: ["invalid"]}});
  assert.match(panel.textContent, /最近可比读数.*5.12 个百分点.*行情已滞后.*2.5 亿美元/);
  assert.doesNotMatch(panel.textContent, /未配对|未通过校验/);
  const pendingVix = {...options.model, status: "partial_latest", as_of: "2026-11-27", pairing_message: "等待同日 VIX。"};
  const pairingAudit = {latest_sp500_as_of: "2026-11-30", latest_vix_as_of: "2026-11-27",
    missing_vix_dates: ["2026-11-30"]};
  context.renderOptions({...options, model: pendingVix});
  assert.match(panel.textContent, /最近可比读数.*观测日 2026-11-27/);
  assert.doesNotMatch(panel.textContent, /等待同日 VIX/);
  context.appendOptionsCoverage(audit, {model: pairingAudit}, {model: pendingVix});
  assert.match(audit.textContent, /缺少 VIX 的日期.*2026-11-30.*等待同日 VIX/);
  context.renderOptions({...options, model: {...pendingVix, status: "ok", as_of: "2026-11-30"}});
  assert.doesNotMatch(panel.textContent, /等待同日|最近可比读数/);
  const renderedCharts = [];
  context.Chart = class { constructor(_canvas, config) { renderedCharts.push(config); } destroy() {} };
  const points = [{date: "2025-11-21", value: 1}, {date: "2026-11-20", value: 2}];
  const sourceChart = {id: "options_model", title: "期权趋势", series: [{label: "模型", points}]};
  context.renderCharts([sourceChart], [{default_open: true, chart_ids: ["options_model"]},
    {default_open: false, chart_ids: ["options_model"]}], {});
  assert.deepEqual(Array.from(renderedCharts[0].data.labels), ["2025-11-21", "2026-11-20"]);
  assert.match(roots["options-charts"].textContent, /期权趋势/);
  assert.doesNotMatch(roots["charts-core"].textContent + roots["charts-background"].textContent, /期权趋势/);
  const weekly = {id: "options_option_oi_share", unit: "%", title: "期权持仓占比", series: [{label: "占比",
    points: [{date: "2026-11-03", value: 21}, {date: "2026-11-17", value: 25, change: null}]}]};
  assert(!allNodes(context.renderChartStats(weekly)).some(node => node.tagName === "small"));
  weekly.series[0].points[1].change = 1.5;
  assert.match(context.renderChartStats(weekly).textContent, /\+1.50个百分点/);
  const archived = {stance: {one_liner: "银行拆借稳定"}, investment_assessment: {next_checks: ["明天看融资利差"]}};
  context.renderDailyBrief(archived);
  assert.match(roots["daily-brief"].textContent, /银行拆借稳定.*明天看融资利差/);
  context.renderKeySignals({
    key_takeaways: [{title: "今日融资", text: "已观察到溢价", related_indicators: ["SOFR"]}],
    risk_flags: [{title: "下期风险", text: "可能传导", condition: "利差继续扩大", priority: "P1", related_indicators: ["SOFR"]}]
  });
  assert.match(roots["key-signals"].textContent, /下期风险.*触发条件：利差继续扩大.*今日融资/);
  const facts = {
    trend_facts: [
      {fact_id: "trend:SOFR:20obs", name: "SOFR", value: 3.94, change: -0.4, unit: "%", change_unit: "percentage points", as_of: "2026-10-30", previous_as_of: "2026-09-30", window_observations: 20, frequency: "daily", status: "ok"},
      {fact_id: "trend:WRESBAL:5obs", name: "准备金", change: 0, unit: "USD bn", as_of: "2026-10-28", previous_as_of: "2026-09-23", window_observations: 5, frequency: "weekly", status: "stale"}
    ],
    comparison_facts: [{fact_id: "comparison:IORB", name: "准备金利率", value: 3.9, change: -0.25, unit: "%", as_of: "2026-10-30", previous_as_of: "2026-10-23", status: "ok"}],
    calendar_facts: [{fact_id: "calendar:7d", window_days: 7, window_start: "2026-10-30", window_end: "2026-11-06", gross_announced_offering_usd_bn: 0, maturities_usd_bn: null, net_cash_impact_usd_bn: null, status: "partial_announced", coverage_note: "仅覆盖已捕获公告；已知金额小计不是完整未来发行预测。"}],
    market_facts: [{fact_id: "market:SP500:20obs", name: "标普500窗口收益", value: 2.5, unit: "%", as_of: "2026-10-29", status: "stale", source_status: "cached_after_fetch_failure"}],
    coverage_facts: [],
    catalog: {
      "trend:SOFR:20obs": {name: "选定来源SOFR", value: 3.94, change: -0.4, unit: "%", change_unit: "percentage points", as_of: "2026-10-30", previous_as_of: "2026-09-30", status: "ok"},
      "metric:IORB": {name: "准备金余额利率", value: 3.9, change: -0.25, unit: "%", as_of: "2026-10-30", previous_as_of: "2026-10-23", status: "ok"}
    }
  };
  context.window.INVESTMENT_FACTS = facts;
  const map = context.investmentFactMap();
  assert.equal(map.get("trend:SOFR:20obs").name, "选定来源SOFR", "Catalog must take precedence over compact facts");
  assert(map.has("comparison:IORB"), "Comparison references must be resolvable");
  const reference = context.investmentFactText(map.get("metric:IORB"));
  assert.match(reference, /准备金余额利率.*2026-10-23 至 2026-10-30.*观测值 3.90 %.*变化 -0.25 个百分点/);
  assert.match(context.investmentFactText(map.get("comparison:IORB")), /-0.25 个百分点/);

  const asset = {liquidity_bias: "支持", confidence: "低", horizon: "2—4周", summary: malicious, transmission: "融资压力缓和", confirmation: "信用未扩大", invalidation: "实际利率转升", coverage_limits: "盈利与杠杆未覆盖", fact_ids: ["trend:SOFR:20obs", "metric:IORB"]};
  context.renderInvestmentAssessment({investment_assessment: {summary: "边际改善", change_summary: "可比观察有限", equities: asset, bitcoin: {}, expectations: {status: "数据不足", summary: "暂无可靠预期基准", fact_ids: []}, scenarios: {base: {path: "维持", trigger: "利差稳定", invalidation: "融资压力放大", fact_ids: ["metric:IORB"]}}, next_checks: ["信用利差"]}});
  const researchText = roots["investment-assessment"].textContent;
  assert(researchText.includes(malicious), "Untrusted source text must remain literal");
  assert(!allNodes(roots["investment-assessment"]).some(node => node.tagName === "img"));
  assert.match(researchText, /BTC/);
  assert.match(researchText, /选定来源SOFR.*准备金余额利率/);
  assert.match(researchText, /变化 -0.25 个百分点/);

  context.renderInvestmentFacts();
  const factText = roots["investment-facts"].textContent;
  assert.match(factText, /20个有效日频观测间隔/);
  assert.match(factText, /5个有效周频观测间隔/);
  assert.match(factText, /-0.40 个百分点/);
  assert.doesNotMatch(factText, /-0.40 %/);
  assert.match(factText, /0.00 十亿美元/);
  assert.match(factText, /未知/);
  assert.match(factText, /已知金额小计不是完整未来发行预测/);
  assert.match(factText, /2.50 %/);
  assert.match(factText, /观测滞后；来源：本次抓取失败，使用缓存/);
  assert.equal(context.investmentStatus("cached_offline"), "离线缓存");

  context.renderResearchReview({records: [{asset: "equities", liquidity_bias: "分化", horizon: "20日", status: "pending", return_pct: null}, {asset: "bitcoin", liquidity_bias: "压制", horizon: "28日", status: "missing_price", return_pct: null}]});
  const pendingText = roots["research-review"].textContent;
  assert.match(pendingText, /样本积累中/);
  assert.match(pendingText, /原始流动性判断/);
  assert.match(pendingText, /缺少价格/);
  assert.match(pendingText, /同一资产、同一观察窗口的持有价格变化，不是策略超额收益/);
  assert.doesNotMatch(pendingText, /胜率/);
  context.renderResearchReview({records: [{asset: "equities", liquidity_bias: "压制", horizon: "20日", status: "available", return_pct: -5, max_drawdown_pct: -10, max_adverse_excursion_pct: -7, benchmark_return_pct: -5}]});
  const matureText = roots["research-review"].textContent;
  assert.match(matureText, /已有1项完成观察/);
  assert.match(matureText, /最大不利变动/);
  assert.match(matureText, /-7.00 %/);
  assert.match(matureText, /压制/);

  // Calendar limitations remain visible even when an older bundle omitted the note.
  context.renderInvestmentFacts({calendar_facts: [{window_days: 84, gross_announced_offering_usd_bn: 277, status: "partial_announced"}]});
  assert.match(roots["investment-facts"].textContent, /不是完整未来发行预测/);

  context.location.protocol = "http:";
  const digest = {stance: "中性", headline: malicious, comparison: "比上次平稳", evidence: [{text: "利差从1基点升至3基点"}], assets: [{name: "BTC", bias: "压制", summary: "美元融资成本上升"}], watch: "看下次回购利率", alerts: ["拍卖延期"]};
  facts.options = {...options, volatility_spread: {status: "ok", as_of: "2026-11-20", value: -2,
    vix_pct: 18, realized_vol_pct: 20, change: -1.25, previous_as_of: "2026-11-19",
    reference: {window: 252, count: 252, at_or_below: 189, percentile: 75, high: 9.6, start: "2025-11-19", end: "2026-11-19"}},
    open_interest_share: {status: "ok", as_of: "2026-11-17", value: 25, combined_oi: 100000, futures_only_oi: 75000,
      change: 2, previous_as_of: "2026-11-10", reference: {window: 52, count: 51, percentile: 90, high: 123456.78}}};
  const bundle = {dashboard: {meta: {}}, analysis: {}, investment_facts: facts, research_review: {status: "collecting", records: []}, daily_brief: digest};
  context.fetch = async () => ({ok: true, json: async () => bundle});
  const loaded = await context.loadJson("/output/latest/dashboard_data.json");
  assert.equal(loaded, bundle.dashboard);
  context.window.DASHBOARD_RUN_ID = "another-run";
  await assert.rejects(context.loadJson("/output/latest/dashboard_data.json"), /发布版本已切换/);
  delete context.window.DASHBOARD_RUN_ID;
  assert.equal(context.window.INVESTMENT_FACTS, facts);
  assert.equal(context.window.RESEARCH_REVIEW, bundle.research_review);
  context.renderOptions();
  assert.match(panel.textContent, /-2 个波动率点.*下降 1.25 个波动率点.*VIX 为 18%.*20%.*此前 252 期.*不含本期.*75%.*9.6个波动率点/);
  assert.match(panel.textContent, /未平仓量占比.*25%.*上升 2 个百分点.*100,000 手期货等值.*75,000 手.*51 期.*尚未满 52/);
  assert.doesNotMatch(panel.textContent, /123,456.78/);
  const share = facts.options.open_interest_share;
  share.reference = {window: 52, count: 52, percentile: 0, high: 32.1, start: "2025-11-12", end: "2026-11-10"};
  context.renderOptions();
  assert.match(panel.textContent, /此前 52 期.*0% 的读数不高于本期.*最高为 32.1%/);
  share.reference.end = share.as_of;
  context.renderOptions();
  assert.doesNotMatch(panel.textContent, /32.1%/);
  context.renderDailyBrief(archived);
  assert.match(roots["daily-brief"].textContent, /拍卖延期.*比上次平稳.*利差从1基点升至3基点.*BTC.*美元融资成本上升.*看下次回购利率/);
  assert(!allNodes(roots["daily-brief"]).some(node => node.tagName === "img"));
  assert(roots["daily-brief"].textContent.includes(malicious));
  context.window.__publishedBundle = undefined;
  context.window.DASHBOARD_DATA = {source: "embedded"};
  context.fetch = async () => ({ok: false, status: 503});
  await assert.rejects(context.loadJson("/output/latest/dashboard_data.json"), /503/);
  context.window.STANDALONE_REPORT = true;
  assert.equal(await context.loadJson("/output/latest/dashboard_data.json"), context.window.DASHBOARD_DATA);
  console.log("PASS: research UI legacy compatibility, source-text safety, catalog/comparison references, rate units, calendar coverage, cached/stale status, review context and bundle loading");
}

main().catch(error => { console.error(error); process.exitCode = 1; });
