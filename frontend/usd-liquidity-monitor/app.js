const DATA_URLS = {
  dashboard: "/output/latest/dashboard_data.json",
  analysis: "/output/latest/analysis.json"
};

const chartColors = ["#57554e", "#637b94", "#667c49", "#a34b3a", "#77618a", "#52737d"];
let chartInstances = [];

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function loadJson(url) {
  if (location.protocol === "file:" || window.STANDALONE_REPORT) {
    const snapshot = url === DATA_URLS.dashboard ? window.DASHBOARD_DATA : window.ANALYSIS_DATA;
    if (!snapshot) throw new Error("离线文件缺少发布数据");
    return snapshot;
  }
  if (!window.__publishedBundle) {
    window.__publishedBundle = fetch("/output/current_bundle.json", {cache: "no-store"}).then(response => {
      if (!response.ok) throw new Error("无法读取本地已发布的报告（HTTP " + response.status + "）");
      return response.json();
    });
  }
  const bundle = await window.__publishedBundle;
  if (window.DASHBOARD_RUN_ID && bundle.run_id !== window.DASHBOARD_RUN_ID) {
    throw new Error("加载期间发布版本已切换，请刷新看板。");
  }
  window.__attemptStatus = bundle.latest_attempt;
  window.INVESTMENT_FACTS = bundle.investment_facts || {};
  window.RESEARCH_REVIEW = bundle.research_review || {};
  window.DAILY_BRIEF = bundle.daily_brief;
  return url === DATA_URLS.dashboard ? bundle.dashboard : bundle.analysis;
}

const PAGE_NAMES = {
  overview: "流动性日报", radar: "交易雷达", assets: "资产研究",
  options: "期权与信用", charts: "历史图表", archive: "复盘与数据"
};

function glyph(name) {
  const icons = {
    pulse: "M2 12h5l3-8 4 16 3-8h5",
    arrow: "M4 12h15m-6-6 6 6-6 6",
    calendar: "M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM8 3v4m8-4v4M3 10h18",
    change: "M4 8h16l-4-4M20 16H4l4 4",
    watch: "M4 12a8 8 0 1 0 16 0 8 8 0 1 0-16 0ZM12 2v4m0 12v4M2 12h4m12 0h4M10 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0Z",
    stock: "M3 4v16h18M6 15l5-6 4 3 6-8M16 4h5v5",
    trend: "M4 18v-5m5 5V6m5 12V9m5 9V3",
    bitcoin: "M7 6h7a3 3 0 1 1 0 6H9m1 0h5a3 3 0 1 1 0 6H7m2-12v12m2-15v3m3-3v3m-3 12v3m3-3v3"
  };
  const span = el("span", "glyph");
  if (!document.createElementNS) return span;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", icons[name]);
  svg.append(path);
  span.append(svg);
  return span;
}

function renderMeta(dashboard) {
  const stamp = dashboard.meta?.generated_at_bjt || "";
  const time = stamp.match(/^(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d)/);
  const gen = document.getElementById("generated-at");
  gen.textContent = "采集于 " + (time ? time[1] + " " + time[2] + " 北京时间" : stamp || "—");
  gen.title = stamp;
  document.getElementById("data-as-of").replaceChildren(glyph("calendar"), "数据截至 " + (dashboard.meta?.data_as_of || "—"));
  const audit = dashboard.history_coverage;
  const link = document.getElementById("coverage-jump");
  if (Array.isArray(audit?.missing)) {
    link.hidden = false;
    link.textContent = audit.missing.length ? audit.missing.length + " 项历史缺口" : "历史覆盖";
    link.classList.toggle("with-gap", audit.missing.length > 0);
    link.title = "查看数据质量与全部历史序列";
  }
  const mode = document.getElementById("report-mode");
  mode.hidden = !window.DAILY_BRIEF?.reanalyzed;
  mode.textContent = "快照重分析";
  mode.title = "使用已采集数据重新分析，变化与上一个采集时点比较";
  const status = window.__attemptStatus?.status;
  const note = document.getElementById("attempt-message");
  if (status === "failed" || status === "running") {
    note.hidden = false;
    note.textContent = (status === "failed" ? "最近更新失败" : "最新一批数据正在处理") + "，当前展示上次完整发布的研究结果。";
  }
}

function setupPages() {
  const nav = document.getElementById("main-nav");
  const panels = [...document.querySelectorAll("[data-page]")];
  const opened = new Set();
  function show() {
    const hash = location.hash.slice(1);
    const quality = hash === "quality";
    const page = quality ? "archive" : Object.hasOwn(PAGE_NAMES, hash) ? hash : "overview";
    const name = PAGE_NAMES[page];
    document.getElementById("page-heading").textContent = name;
    document.title = name + " · 美元流动性监测";
    for (const link of nav.children) {
      if (link.hash === "#" + page) {
        link.setAttribute("aria-current", "page");
        nav.scrollLeft = link.offsetLeft - (nav.clientWidth - link.offsetWidth) / 2;
      } else link.removeAttribute("aria-current");
    }
    for (const panel of panels) panel.hidden = panel.dataset.page !== page;
    const active = panels.find(panel => !panel.hidden);
    const fold = quality ? document.getElementById("quality-section") : active.querySelector(".report-fold:not([hidden])");
    if (fold && (quality || (page !== "overview" && !opened.has(page)))) fold.open = true;
    if (!quality) opened.add(page);
    window.scrollTo(0, 0);
    if (quality) fold.scrollIntoView({block: "start"});
    requestAnimationFrame(() => {
      for (const chart of chartInstances) if (chart.canvas?.offsetWidth) chart.resize();
      if (overviewChart?.canvas?.offsetWidth) overviewChart.resize();
    });
  }
  window.addEventListener("hashchange", show);
  document.querySelectorAll('a[href^="#"]').forEach(link => link.addEventListener("click", () => {
    if (link.hash === location.hash) show();
  }));
  show();
}

// Export only text from the published brief, never local-only indicators or raw objects.
function setupDownload(brief) {
  const button = document.getElementById("download");
  if (!button || !brief.headline) return;
  button.disabled = false;
  button.onclick = () => {
    const lines = ["美元流动性日报 · " + (brief.stance || "数据不足"), brief.date,
      brief.reanalyzed && "使用已采集数据重新分析，变化与上一个采集时点比较。",
      brief.confidence && "置信度 " + brief.confidence, brief.headline, brief.explanation,
      brief.dominant_factor?.label, ...(brief.alerts || []), "与上期相比", brief.comparison, brief.follow_up?.text];
    const appendEvidence = rows => (rows || []).forEach(row => lines.push(row.text, row.context));
    appendEvidence(brief.dominant_factor?.evidence);
    appendEvidence(brief.cross_checks);
    appendEvidence(brief.evidence);
    for (const asset of brief.assets || []) {
      lines.push([asset.name, asset.bias, asset.horizon, asset.confidence && "置信度 " + asset.confidence].filter(Boolean).join(" · "),
        asset.summary, asset.invalidation);
    }
    for (const focus of [brief.market_focus, brief.btc_focus]) {
      if (focus) { lines.push(focus.label, focus.scope, focus.reason, focus.recheck); appendEvidence(focus.evidence); }
    }
    lines.push("下次看什么", brief.watch);
    appendEvidence(brief.watch_evidence);
    lines.push("研究资料仅供参考，历史补录不代表当时可见版本。");
    const url = URL.createObjectURL(new Blob(["\uFEFF" + lines.filter(Boolean).join("\r\n\r\n")], {type:"text/plain;charset=utf-8"}));
    const a = el("a");
    a.href = url;
    a.download = "美元流动性日报-" + (brief.date || "当前快照").slice(0,10) + ".txt";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
}

function readerLink(root, label, title, content) {
  const button = el("button", "read-more", label);
  button.type = "button";
  button.appendChild(glyph("arrow"));
  content.hidden = true;
  button.addEventListener("click", () => {
    const dialog = document.getElementById("reader");
    const body = document.getElementById("reader-body");
    document.getElementById("reader-title").textContent = title;
    const copy = content.cloneNode(true);
    copy.hidden = false;
    copy.querySelectorAll(".brief-sources").forEach(d => { d.open = true; });
    body.replaceChildren(copy);
    dialog.showModal();
    body.scrollTop = 0;
  });
  root.append(button, content);
}

let overviewChart;

// Plot the exact daily values already in this bundle. A missing point breaks the line.
function overviewMetrics(dashboard) {
  const settings = [
    ["anchor_spreads_30d", "SOFR_ANCHOR", "回购溢价", "SOFR − IORB", "bp", 1],
    ["real_yields_30d", "DFII5", "实际利率", "5 年期 TIPS 实际收益率", "%", 2],
    ["credit_oas_30d", "BAMLH0A0HYM2", "信用利差", "高收益债 OAS", "%", 2],
    ["risk_appetite_30d", "VIXCLS", "VIX", "标普 500 隐含波动率", "点", 2],
    ["options_squeezemetrics_daily_gex", "option:SP500:squeezemetrics_daily_gex", "GEX", "标普 500 日频 GEX · 模型估计", "亿美元", 2]
  ];
  const byId = new Map((dashboard.charts || []).map(chart => [chart.id, chart]));
  return settings.flatMap(([chartId, id, label, caption, unit, decimals]) => {
    const series = byId.get(chartId)?.series?.find(item => item.id === id);
    if (!series) return [];
    const points = (series.points || []).filter(p => p.date).slice(-23);
    const latest = points.at(-1);
    const prev = points.at(-2);
    const value = latest?.value;
    const change = latest && Object.hasOwn(latest, "change") ? latest.change :
      Number.isFinite(value) && Number.isFinite(prev?.value) ? value - prev.value : null;
    const stale = (label === "GEX" && dashboard.option_readings?.daily_gex?.status === "stale") ||
      dashboard.data_quality?.stale?.some(item => item.id === id || (id === "SOFR_ANCHOR" && ["SOFR", "IORB"].includes(item.id)));
    if (id === "SOFR_ANCHOR") {
      const base = window.INVESTMENT_FACTS?.catalog?.["derived:SOFR_ANCHOR"]?.base_fact_ids;
      if (!base?.includes("metric:IORB")) caption = "SOFR − 政策锚";
    }
    return [{label, caption, unit, decimals, points, value, change, date:latest?.date, stale}];
  });
}

function renderOverviewChart(dashboard, host) {
  const metrics = overviewMetrics(dashboard);
  overviewChart?.destroy();
  overviewChart = null;
  if (!metrics.length) return;
  const panel = el("section", "surface trend-panel");
  const top = el("div", "trend-top");
  const label = el("h2", "trend-title");
  label.append(glyph("trend"), document.createTextNode("指标走势"));
  const tabs = el("div", "trend-tabs");
  const stats = el("div", "trend-stats");
  const plot = el("div", "overview-plot");
  top.append(label, tabs);
  panel.append(top, stats, plot);
  host.appendChild(panel);
  const render = metric => {
    const {points, value, unit, decimals, date, change, caption} = metric;
    Array.from(tabs.children).forEach((btn, i) => btn.setAttribute("aria-pressed", String(metrics[i] === metric)));
    const format = n => n.toLocaleString("zh-CN", {minimumFractionDigits:decimals, maximumFractionDigits:decimals});
    const row = el("div", "trend-number");
    row.append(el("strong", "", Number.isFinite(value) ? format(value) : "缺口"), el("span", "", unit));
    if (Number.isFinite(value) && Number.isFinite(change)) {
      const bp = unit === "%";
      const delta = Number((change * (bp ? 100 : 1)).toFixed(bp ? 1 : decimals));
      const tone = metric.label === "GEX" || delta === 0 ? "flat" : delta > 0 ? "rise" : "fall";
      const direction = delta > 0 ? "↑ " : delta < 0 ? "↓ " : "";
      const text = !delta ? "持平" : direction + Math.abs(delta) + " " + (bp ? "bp" : unit);
      const diff = el("span", "trend-delta " + tone, text);
      diff.title = "较上一期 " + text;
      row.append(diff, el("small", "", "较上期"));
    } else row.append(el("small", "", "缺少可比观测"));
    const desc = el("div", "trend-caption");
    desc.append(el("strong", "", caption), el("span", "", (metric.stale ? "滞后 · " : "") + (date || "缺少日期")));
    stats.replaceChildren(row, desc);
    overviewChart?.destroy();
    overviewChart = null;
    plot.replaceChildren();
    if (!points.some(p => Number.isFinite(p.value)) || !window.Chart) {
      plot.appendChild(el("p", "empty", "暂无可绘制的序列"));
      return;
    }
    const canvas = el("canvas");
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", caption + "，" + points.map(p => p.date + " " + (Number.isFinite(p.value) ? format(p.value) + unit : "缺口")).join("，"));
    plot.appendChild(canvas);
    const color = chartColors[0];
    const dates = points.map(p => p.date);
    overviewChart = new Chart(canvas, {
      type: "line",
      data: {labels:dates, datasets:[{
        label:caption, data: points.map(p => Number.isFinite(p.value) ? +p.value.toFixed(6) : null),
        borderColor:color, borderWidth:2.5, tension:0.17, cubicInterpolationMode:"monotone",
        fill: "start", spanGaps:false,
        backgroundColor: ({chart}) => {
          const area = chart.chartArea;
          if (!area) return "transparent";
          const gradient = chart.ctx.createLinearGradient(0, area.top, 0, area.bottom);
          gradient.addColorStop(0, "rgba(107, 103, 91, .17)");
          gradient.addColorStop(1, "rgba(107, 103, 91, .012)");
          return gradient;
        },
        pointRadius: ctx => ctx.dataIndex === dates.length-1 ? 4 : 0, pointHoverRadius:5,
        pointBackgroundColor:color, pointBorderColor:"#fff", pointBorderWidth:1.5
      }]},
      options:{animation:false, responsive:true, maintainAspectRatio:false,
        interaction:{mode:"index", intersect:false}, layout:{padding:{right:6}},
        scales:{
          x:{border:{display:false}, grid:{display:false}, ticks:{
            color:"#716e64", font:{size:11}, maxRotation:0, autoSkip:false, padding:7,
            callback(value, i) {
              const intervals = Math.min(dates.length - 1, this.width < 440 ? 4 : 6);
              const step = (dates.length - 1) / intervals;
              return !intervals || Math.round(Math.round(i / step) * step) === i ? dates[i].slice(5).replace("-", "/") : "";
            }
          }},
          y:{border:{display:false}, grid:{drawTicks:false, color: c => c.tick?.value === 0 ? "#cac7bc" : "#eae8e1"},
            ticks:{color:"#716e64",font:{size:11},padding:9, maxTicksLimit:6,precision:decimals}}
        },
        plugins:{legend:{display:false},tooltip:{displayColors:false,backgroundColor:"#34332e",padding:11,
          callbacks:{label: context => caption + "  " + format(context.raw) + " " + unit}}}
      }
    });
  };
  for (const metric of metrics) {
    const btn = el("button", "", metric.label);
    btn.type = "button";
    btn.addEventListener("click", () => render(metric));
    tabs.appendChild(btn);
  }
  render(metrics[0]);
}

function renderBriefAsset(asset, research, focus) {
  const stock = asset.name === "美股";
  const block = el("article", "surface asset-summary");
  const top = el("div", "asset-top");
  const title = el("h3", stock ? "asset-title stocks" : "asset-title coin");
  title.appendChild(glyph(stock ? "stock" : "bitcoin"));
  title.appendChild(el("strong", "", asset.name));
  const tone = {支持:"supportive", 压制:"restrictive", 分化:"mixed", 中性:"neutral"}[asset.bias] || "uncovered";
  top.append(title, el("span", "investment-bias " + tone, asset.bias || "数据不足"));
  const meta = [asset.horizon, asset.confidence && "置信度 " + asset.confidence].filter(Boolean);
  top.appendChild(el("span", "asset-period", meta.join(" · ")));
  block.append(top, el("p", "asset-view", asset.summary || "本期暂无结论。"));
  const condition = asset.invalidation || research[stock ? "equities" : "bitcoin"]?.invalidation;
  if (condition) {
    const line = el("div", "condition-line");
    line.append(el("strong", "", "改判条件"), el("p", "", condition));
    block.appendChild(line);
  }
  if (focus) {
    const link = el("div", "asset-interest");
    link.appendChild(el("span", "", "近期关注"));
    const body = el("div");
    body.append(el("h3", "", focus.label), el("p", "scope-line", focus.scope || "近期观察"),
      el("p", "", focus.reason), el("h3", "", "如何核验"), el("p", "", focus.recheck));
    appendBriefEvidence(body, "查看" + asset.name + "依据", focus.evidence);
    readerLink(link, focus.label, asset.name + "近期关注", body);
    block.appendChild(link);
  }
  return block;
}


function appendBriefEvidence(root, title, rows) {
  if (!rows?.length) return;
  const details = el("details", "brief-sources");
  const list = el("ul", "brief-evidence");
  for (const row of rows) {
    const item = el("li", "", row.text);
    if (row.context) item.appendChild(el("p", "brief-reference", row.context));
    list.appendChild(item);
  }
  details.append(el("summary", "", title + "（" + rows.length + "）"), list);
  root.appendChild(details);
}

function renderDailyBrief(analysis, dashboard = {}) {
  const root = document.getElementById("daily-brief");
  const research = analysis.investment_assessment || {};
  const brief = window.DAILY_BRIEF || {
    date: analysis.meta?.generated_at_bjt, stance: analysis.stance?.label, confidence: analysis.stance?.confidence,
    headline: analysis.stance?.one_liner || analysis.stance?.summary,
    comparison: research.change_summary, watch: research.next_checks?.[0],
    assets: [["equities", "美股"], ["bitcoin", "BTC"]].filter(([key]) => research[key]).map(([key, name]) => ({
      name, bias: research[key].liquidity_bias, horizon: research[key].horizon,
      confidence: research[key].confidence, summary: research[key].summary, invalidation: research[key].invalidation
    })),
    alerts: (analysis.risk_flags || []).filter(risk => risk.priority === "P0")
      .map(risk => risk.text + (risk.condition ? " 触发条件：" + risk.condition : ""))
  };
  root.replaceChildren();
  setupDownload(brief);
  for (const alert of brief.alerts || []) root.appendChild(el("p", "brief-alert", "优先关注 · " + alert));
  const hero = el("div", "brief-primary");
  const panel = el("section", "stance-panel");
  const heading = el("div", "outlook-heading");
  const label = el("h2");
  label.append(glyph("pulse"), document.createTextNode("美元资金面"));
  heading.appendChild(label);
  if (brief.confidence) heading.appendChild(el("span", "outlook-confidence", "置信度 " + brief.confidence));
  panel.append(heading, el("strong", "outlook", brief.stance || "数据不足"));
  const scale = dashboard.status_scale?.values || ["宽松", "中性偏松", "中性", "中性偏紧", "紧张"];
  if (scale.includes(brief.stance)) {
    const levels = el("div", "outlook-scale");
    for (const item of scale) levels.appendChild(el("span", item === brief.stance ? "current" : "", item));
    panel.appendChild(levels);
  }
  panel.appendChild(el("p", "outlook-summary", brief.headline || "本期缺少总判断。"));
  const driver = brief.dominant_factor;
  const foot = el("div", "driver-line");
  if (driver?.label) foot.append(el("span", "driver-tag", driver.kind || "主因"), el("span", "", driver.label));
  const more = el("div");
  const explanation = brief.explanation || analysis.stance?.score_text;
  if (explanation && explanation !== brief.headline) more.appendChild(el("p", "", explanation));
  const support = [...(driver?.evidence || []), ...(brief.cross_checks || [])];
  appendBriefEvidence(more, "主因与交叉核对", support);
  if (explanation || support.length) readerLink(foot, "查看依据", "资金面判断依据", more);
  if (driver?.label || explanation || support.length) panel.appendChild(foot);
  hero.appendChild(panel);
  root.appendChild(hero);
  if (dashboard.charts?.length) renderOverviewChart(dashboard, hero);
  if (brief.comparison) {
    const delta = el("section", "surface brief-change");
    const name = el("h3");
    name.append(glyph("change"), document.createTextNode("与上期相比"));
    delta.append(name, el("p", "", brief.comparison));
    const info = el("div");
    if (brief.reanalyzed) info.appendChild(el("p", "", "本次使用已采集的数据重新分析，变化与上一个采集时点比较。"));
    if (brief.follow_up?.text) info.appendChild(el("p", "", "上期关注的读数 · " + brief.follow_up.text));
    appendBriefEvidence(info, "变化明细", brief.evidence);
    if (brief.evidence?.length || brief.follow_up?.text || brief.reanalyzed) readerLink(delta, "变化明细", "与上次采集对照", info);
    root.appendChild(delta);
  }
  if (brief.assets?.length) {
    const heading = el("div", "asset-heading");
    const link = el("a", "read-more", "完整研究");
    link.href = "#assets";
    link.appendChild(glyph("arrow"));
    heading.append(el("h2", "subheading", "风险资产影响"), link);
    const grid = el("div", "brief-assets");
    for (const asset of brief.assets) {
      const focus = asset.name === "美股" ? brief.market_focus : brief.btc_focus;
      grid.appendChild(renderBriefAsset(asset, research, focus));
    }
    root.append(heading, grid);
  }
  if (brief.watch) {
    const watch = el("section", "surface brief-watch");
    const title = el("h3");
    title.append(glyph("watch"), document.createTextNode("下次看什么"));
    watch.append(title, el("p", "", brief.watch));
    appendBriefEvidence(watch, "查看当前读数", brief.watch_evidence);
    root.appendChild(watch);
  }
}

function investmentFactMap(facts = window.INVESTMENT_FACTS || {}) {
  const map = new Map();
  ["trend_facts", "calendar_facts", "market_facts", "comparison_facts", "coverage_facts"].forEach(group => {
    (Array.isArray(facts[group]) ? facts[group] : []).forEach(fact => {
      if (fact && typeof fact.fact_id === "string") map.set(fact.fact_id, fact);
    });
  });
  // The catalog also contains canonical and derived facts referenced by an asset.
  // Prefer its complete facts to any compact table copies.
  if (facts.catalog && typeof facts.catalog === "object" && !Array.isArray(facts.catalog)) {
    Object.entries(facts.catalog).forEach(([id, fact]) => {
      if (fact && typeof fact === "object" && !Array.isArray(fact)) map.set(id, {...fact, fact_id: id});
    });
  }
  return map;
}

function researchUnit(unit) {
  const labels = {"percentage points": "个百分点", "percentage point": "个百分点", "USD bn": "十亿美元", "USD mn": "百万美元",
    "USD per 1% SPX move": "美元（指数变动1%）", "Delta百分点/标的变动1%": "个百分点（指数变动1%）", "等值期货手": "手期货等值",
    index: "指数点", ratio: "倍", bps: "bp"};
  return labels[unit] || unit || "";
}

function investmentChangeUnit(fact) {
  // Rate levels use %, but their arithmetic differences are percentage points.
  return researchUnit(fact.change_unit || (fact.unit === "%" ? "percentage points" : fact.unit));
}

function researchNumber(value, unit = "", signed = false) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "未知";
  const label = researchUnit(unit);
  return `${signed && value > 0 ? "+" : ""}${value.toLocaleString("zh-CN", {maximumFractionDigits: 2, minimumFractionDigits: 2})}${label ? ` ${label}` : ""}`;
}

function investmentWindow(fact) {
  if (fact.window_label) return fact.window_label;
  if (Number.isFinite(fact.window_observations)) {
    const frequency = String(fact.frequency || "").toLowerCase();
    const cadence = /week|周/.test(frequency) ? "周频" : /month|月/.test(frequency) ? "月频" : /daily|日/.test(frequency) ? "日频" : "";
    return `${fact.window_observations}个有效${cadence}观测间隔`;
  }
  return fact.window_days ? `未来${fact.window_days}个日历日` : "--";
}

function investmentStatus(status) {
  const labels = {
    ok: "有效", available: "有效", missing: "数据不足", insufficient_history: "历史不足",
    partial_announced: "仅已公告部分", stale: "观测滞后", partial: "部分覆盖",
    anchor_mismatch: "历史锚点不匹配", missing_history: "缺少历史", history_missing: "缺少历史",
    cached: "缓存数据", cached_offline: "离线缓存", cached_after_fetch_failure: "本次抓取失败，使用缓存",
    error: "抓取失败", failed: "抓取失败", invalid: "观测无效", unknown_source_status: "来源状态未知",
    canonical_unusable: "选定观测不可用", canonical_source_history_missing: "缺少选定来源历史",
    history_endpoint_mismatch: "历史终点不匹配", incomplete_date_matched_history: "同日匹配历史不足",
    prospective_capture_only: "仅保存本次可见版本", captured_history_not_verified_point_in_time: "回抓历史未验证当时可见版本",
    missing_price: "缺少价格", pending: "等待观察", collecting: "积累中"
  };
  return labels[status] || status || "未知";
}

function investmentFactStatus(fact) {
  const parts = [investmentStatus(fact.status)];
  if (fact.source_status && fact.source_status !== "ok" && fact.source_status !== fact.status) {
    parts.push(`来源：${investmentStatus(fact.source_status)}`);
  }
  return parts.join("；");
}

function investmentFactText(fact) {
  const range = [fact.previous_as_of, fact.as_of].filter(Boolean).join(" 至 ");
  const values = [];
  if (fact.value !== undefined) values.push(`观测值 ${researchNumber(fact.value, fact.unit)}`);
  if (fact.change !== undefined) values.push(`变化 ${researchNumber(fact.change, investmentChangeUnit(fact), true)}`);
  if (!values.length) values.push(fact.summary || fact.message || fact.coverage_note || fact.note || fact.reason || "");
  return [fact.name || fact.id || fact.fact_id, range, ...values, investmentFactStatus(fact)].filter(Boolean).join(" · ");
}

function appendInvestmentRefs(root, ids, facts) {
  if (!Array.isArray(ids) || !ids.length) return;
  const details = el("details", "investment-refs");
  details.appendChild(el("summary", "", `查看依据（${ids.length}项）`));
  const list = el("ul", "analysis-evidence");
  ids.forEach(id => {
    const item = el("li");
    const fact = facts.get(id);
    if (fact) item.appendChild(el("span", "fact-description", investmentFactText(fact)));
    else item.appendChild(el("span", "fact-description", "本页未提供该依据的完整数值。"));
    item.appendChild(el("code", "fact-reference", id));
    list.appendChild(item);
  });
  details.appendChild(list);
  root.appendChild(details);
}

function appendInvestmentField(root, label, text, className = "") {
  if (!text) return;
  const field = el("div", `investment-field ${className}`.trim());
  field.append(el("dt", "", label), el("dd", "", text));
  root.appendChild(field);
}

function renderInvestmentAssessment(analysis) {
  const root = document.getElementById("investment-assessment");
  if (!root) return;
  root.replaceChildren();
  const research = analysis?.investment_assessment;
  if (!research || typeof research !== "object") {
    root.appendChild(el("p", "card investment-empty", "本版尚无投资研究结论。"));
    return;
  }
  const facts = investmentFactMap();
  const overview = el("article", "card investment-overview");
  overview.appendChild(el("p", "investment-summary", research.summary || "本版尚无投资研究结论。"));
  root.appendChild(overview);
  const assets = el("div", "investment-assets");
  [["equities", "美股"], ["bitcoin", "BTC"]].forEach(([key, label]) => {
    const asset = research[key] || {};
    const bias = ["支持", "中性", "压制", "分化", "数据不足"].includes(asset.liquidity_bias) ? asset.liquidity_bias : "数据不足";
    const tone = {支持: "supportive", 压制: "restrictive", 分化: "mixed", 数据不足: "uncovered", 中性: "neutral"}[bias];
    const card = el("article", `card investment-asset ${tone}`);
    const head = el("div", "investment-card-head");
    head.append(el("h3", "", label), el("span", `investment-bias ${tone}`, bias));
    card.appendChild(head);
    card.appendChild(el("p", "investment-asset-meta", `${asset.horizon || "期限待确认"} · 置信度：${asset.confidence || "未知"}`));
    card.appendChild(el("p", "investment-asset-summary", asset.summary || "本版尚无该资产的投资研究结论。"));
    const fields = el("dl", "investment-fields");
    appendInvestmentField(fields, "传导路径", asset.transmission);
    appendInvestmentField(fields, "继续确认", asset.confirmation);
    appendInvestmentField(fields, "改判条件", asset.invalidation, "invalidation");
    appendInvestmentField(fields, "覆盖边界", asset.coverage_limits, "coverage");
    card.appendChild(fields);
    appendInvestmentRefs(card, asset.fact_ids, facts);
    assets.appendChild(card);
  });
  root.appendChild(assets);
  const expectations = research.expectations || {};
  if (expectations.summary || expectations.status) {
    const card = el("article", "card investment-expectations");
    const head = el("div", "investment-card-head");
    head.append(el("h3", "", "市场预期与价格反应"), el("span", "investment-coverage-label", expectations.status || "数据不足"));
    card.append(head, el("p", "", expectations.summary || "缺少直接预期数据，当前无法判断价格已反映多少。"));
    appendInvestmentRefs(card, expectations.fact_ids, facts);
    root.appendChild(card);
  }
  const scenarios = el("div", "investment-scenarios");
  [["base", "基准路径"], ["upside", "改善路径"], ["downside", "恶化路径"]].forEach(([key, label]) => {
    const scenario = research.scenarios?.[key] || {};
    const card = el("article", `card investment-scenario ${key}`);
    card.append(el("h3", "", label), el("p", "investment-path", scenario.path || "本版尚无该情景判断。"));
    const fields = el("dl", "investment-fields");
    appendInvestmentField(fields, "观察条件", scenario.trigger);
    appendInvestmentField(fields, "失效条件", scenario.invalidation);
    card.appendChild(fields);
    appendInvestmentRefs(card, scenario.fact_ids, facts);
    scenarios.appendChild(card);
  });
  const scenarioRoot = document.getElementById("scenario-assessment") || root;
  if (scenarioRoot !== root) scenarioRoot.replaceChildren();
  scenarioRoot.appendChild(scenarios);
  if (Array.isArray(research.next_checks) && research.next_checks.length) {
    const card = el("article", "card investment-next");
    const list = el("ol");
    card.appendChild(el("h3", "", "下一步观察"));
    research.next_checks.forEach(item => list.appendChild(el("li", "", item)));
    card.appendChild(list);
    scenarioRoot.appendChild(card);
  }
}

function investmentTable(headers, rows, caption) {
  const wrapper = el("div", "investment-table-wrap");
  const table = el("table", "investment-table");
  if (caption) table.appendChild(el("caption", "", caption));
  const head = el("thead");
  const header = el("tr");
  headers.forEach(text => {
    const cell = el("th", "", text);
    cell.scope = "col";
    header.appendChild(cell);
  });
  head.appendChild(header);
  table.appendChild(head);
  const body = el("tbody");
  rows.forEach(values => {
    const row = el("tr");
    values.forEach(text => row.appendChild(el("td", "", text)));
    body.appendChild(row);
  });
  table.appendChild(body);
  wrapper.appendChild(table);
  return wrapper;
}

function renderLinkage(dashboard, asset) {
  const btc = asset === "BTC";
  const key = btc ? "btc_linkage" : "equity_linkage";
  const fold = document.getElementById(btc ? "btc-linkage-section" : "linkage-section");
  const panel = document.getElementById(btc ? "btc-linkage" : "equity-linkage");
  const history = dashboard[key + "_history"] || [];
  const facts = window.INVESTMENT_FACTS || {};
  const audit = dashboard.history_coverage?.[key];
  const weekly = dashboard[key + "_weekly"];
  const latest = weekly?.summary || facts[key];
  const checks = weekly?.checks || (btc ? facts.btc_checks : facts.market_checks) || [];
  if (!fold || !panel) return;
  fold.hidden = !history.length && !checks.length;
  panel.replaceChildren();
  if (audit?.captured_at_bjt) {
    const last = history.at(-1)?.date;
    const date = audit.captured_at_bjt.slice(0, 16).replace("T", " ");
    const end = last ? " · 共同区间截至 " + last : "";
    panel.appendChild(el("p", "options-meta", "周度采集 " + date + "（北京时间）" + end));
  }
  if (btc) {
    panel.appendChild(el("p", "options-meta", "BTC 每天交易。联动比较取相邻美股交易日的 BTC 价格，周五到周一按整段涨跌计算。两地收盘时刻有差异。"));
  }
  const signed = value => Number.isFinite(value) ? researchNumber(value, "", true) : "—";
  if (history.length && audit) {
    const picker = el("select");
    history.forEach((point, index) => {
      const option = el("option", "", point.date);
      option.value = String(index);
      picker.appendChild(option);
    });
    picker.value = String(history.length - 1);
    const label = el("label", "linkage-date", "回看截至");
    label.appendChild(picker);
    const view = el("div");
    const update = () => {
      const index = Number(picker.value);
      const point = history[index];
      const recent = point.recent;
      const longer = point.longer;
      const previous = history[index - 60]?.recent;
      view.replaceChildren();
      if (!recent) {
        view.appendChild(el("p", "", "此窗口缺少足够的可区分变化。"));
        return;
      }
      const title = point.leader ? "两段窗口中，" + point.leader + "这组的联动最强。" : "短、长窗口没有给出一致的首位因素。";
      const fit = "最近60个有效区间的整体调整 R² 为 " + researchNumber(recent.adjusted_r2_pct, "%") +
        (longer ? "，最近120个为 " + researchNumber(longer.adjusted_r2_pct, "%") : "") + "。";
      view.append(el("h3", "", title), el("p", "", fit));
      const rows = Object.entries(audit.blocks).map(([name, members]) => [
        name, signed(recent.loss_pp[name]), signed(longer?.loss_pp[name]), signed(previous?.loss_pp[name]),
        Object.values(members).join("、")
      ]);
      view.appendChild(investmentTable(["因素组", "最近60期", "最近120期", "此前60期", "参与比较的变量"], rows,
        "剔除一整组后，" + asset + " 区间收益的调整 R² 下降多少（百分点）"));
      view.appendChild(el("p", "options-meta", "最近60期从 " + recent.start + " 至 " + recent.end +
        "。数值越大，这组提供的额外信息越多。负值表示删去它后拟合反而改善。各项不能相加，也不代表造成了多少涨跌。"));
    };
    picker.addEventListener("change", update);
    panel.append(label, view);
    update();
    const currentPrice = facts.market_facts?.find(row => row.fact_id === (btc ? "market:CBBTCUSD:level" : "market:SP500:level") && row.status === "ok");
    const priceDate = currentPrice?.as_of || audit.latest_price || audit.latest_sp500;
    if (priceDate && history.at(-1).date < priceDate) {
      panel.appendChild(el("p", "options-meta", asset + " 价格已到 " + priceDate +
        "。周度联动只算到 " + history.at(-1).date + "，之后的行情尚未纳入。"));
    }
    panel.appendChild(el("p", "options-meta", "按本次可用历史和变量回算，使用同一对交易日的变化。数据会迟报或修订，联动无法确认因果。"));
  }
  function detail(title, headers, rows, caption) {
    const more = el("details", "investment-refs");
    more.append(el("summary", "", title), investmentTable(headers, rows, caption));
    panel.appendChild(more);
  }
  function effect(stat) {
    if (!stat) return "—";
    if (stat.overlap) return "与其他变量高度重叠";
    if (stat.loss_pp <= 0) return signed(stat.loss_pp);
    return signed(stat.loss_pp) + (stat.positive ? " · 同向" : " · 反向");
  }
  if (latest) {
    detail("单个变量能解释多少 · 截至 " + latest.as_of, ["因素组", "变量", "最近60期", "最近120期"],
      latest.factors.map(row => [row.group, row.name, effect(row.recent), effect(row.longer)]),
      "单项剔除后的调整 R² 降幅（百分点）。方向取控制其他变量后的关系。其余变量解释该项超过九成时标注重叠。");
  }
  const movements = [...(latest?.factors || []).filter(row => row.movement).map(row => ({
    ...row.movement, name: row.name, unit: row.unit
  })), ...checks].sort((a, b) => b.smaller_pct - a.smaller_pct);
  for (const cadence of ["日频", "周频"]) {
    const series = movements.filter(m => m.frequency === cadence);
    if (!series.length) continue;
    detail(cadence + "变化与市场印证", ["指标", "观测日", "本期变化", "历史幅度较小的占比", "简单相关（截至日期）"],
      series.map(row => [row.name, row.end, row.unit === "%" ? researchNumber(row.change * 100, "bp", true)
        : row.unit === "net/OI" ? researchNumber(row.change * 100, "个百分点", true)
        : researchNumber(row.change, row.unit, true), optionNumber(row.smaller_pct) + "%",
        row.paired ? signed(row.paired.r) + "（" + row.paired.end + "）" : "—"]),
      "绝对变化与此前" + series[0].count + "期比较。补充指标另列与" + asset + "同期收益的简单相关，按各自日期取样，不能与分组解释力混排。");
  }
  if (audit) {
    const details = el("details", "investment-refs");
    details.appendChild(el("summary", "", "日期匹配与缺口"));
    details.appendChild(el("p", "options-meta", "有效区间 " + audit.matched_changes + " 个。来源滞后或历史无法核对的指标有 " +
      (audit.unavailable.join("、") || "零项") + "。"));
    for (const [title, dates] of [["缺少同期数据，跳过的区间结束日", audit.skipped_dates], ["无法拟合的日期", audit.unusable_windows]]) {
      if (dates.length) details.appendChild(el("p", "options-meta", title + "（" + dates.length + "） " + dates.join("、")));
    }
    panel.appendChild(details);
  }
}

function renderInvestmentFacts(facts = window.INVESTMENT_FACTS || {}) {
  const root = document.getElementById("investment-facts");
  if (!root) return;
  root.replaceChildren();
  const trends = Array.isArray(facts.trend_facts) ? facts.trend_facts : [];
  if (trends.length) {
    root.appendChild(investmentTable(["指标", "窗口", "观测区间", "变化", "状态"], trends.map(fact => [
      fact.name || fact.id || fact.fact_id,
      investmentWindow(fact),
      [fact.previous_as_of || "未知", fact.as_of || "未知"].join(" 至 "),
      researchNumber(fact.change, investmentChangeUnit(fact), true),
      investmentFactStatus(fact)
    ]), "中期趋势 · 按有效观测计算，周频窗口与日频窗口分别标注"));
  } else root.appendChild(el("p", "empty", "本版尚无中期趋势证据。"));
  const calendar = Array.isArray(facts.calendar_facts) ? facts.calendar_facts : [];
  if (calendar.length) {
    root.appendChild(investmentTable(["窗口", "日期区间", "已公告毛发行", "到期额", "净现金影响", "状态"], calendar.map(fact => [
      investmentWindow(fact),
      [fact.window_start || fact.as_of || "未知", fact.window_end || "未知"].join(" 至 "),
      researchNumber(fact.gross_announced_offering_usd_bn, "十亿美元"),
      researchNumber(fact.maturities_usd_bn, "十亿美元"),
      researchNumber(fact.net_cash_impact_usd_bn, "十亿美元", true),
      `${investmentStatus(fact.status)}${Number.isFinite(fact.unknown_amount_count) && fact.unknown_amount_count > 0 ? `；${fact.unknown_amount_count}项金额未知` : ""}`
    ]), "未来资金日历 · 已公告毛发行不等于净融资或准备金消耗"));
    const notes = [...new Set(calendar.map(fact => fact.coverage_note).filter(note => typeof note === "string" && note.trim()))];
    if (!notes.length) notes.push("仅覆盖已捕获公告；已知金额小计不是完整未来发行预测。到期、净筹资及准备金影响缺失时保持未知。");
    notes.forEach(note => root.appendChild(el("p", "investment-review-note", note)));
  } else root.appendChild(el("p", "empty", "未来资金日历尚无可用事实，净现金影响未知。"));
  const market = Array.isArray(facts.market_facts) ? facts.market_facts : [];
  if (market.length) {
    root.appendChild(investmentTable(["市场确认", "窗口", "日期", "观测值", "状态"], market.map(fact => [
      fact.name || fact.id || fact.fact_id,
      investmentWindow(fact),
      fact.as_of || "未知",
      researchNumber(fact.value, fact.unit),
      investmentFactStatus(fact)
    ]), "价格反应 · 用作市场确认，不能单独证明流动性预测能力"));
  }
  const coverage = Array.isArray(facts.coverage_facts) ? facts.coverage_facts : [];
  if (coverage.length) {
    const details = el("details", "investment-refs");
    details.appendChild(el("summary", "", "来源与覆盖边界"));
    const list = el("ul", "analysis-evidence");
    coverage.forEach(fact => list.appendChild(el("li", "", [fact.name || fact.id || fact.fact_id, fact.summary || fact.note || fact.notes || fact.reason, investmentStatus(fact.status)].filter(Boolean).join(" · "))));
    details.appendChild(list);
    root.appendChild(details);
  }
}

function optionNumber(value) {
  if (!Number.isFinite(value)) return "";
  return value.toLocaleString("zh-CN", {maximumFractionDigits: 2});
}

function appendOptionSource(root, record, dates) {
  const meta = el("p", "options-meta", dates.filter(Boolean).join(" · "));
  if (record.source) {
    if (meta.textContent) meta.appendChild(el("span", "", " · "));
    const link = /^https?:\/\//i.test(record.source_url || "") ? el("a", "", record.source) : el("span", "", record.source);
    if (link.tagName.toLowerCase() === "a") link.href = record.source_url;
    meta.appendChild(link);
  }
  if (meta.textContent) root.appendChild(meta);
}

function appendOptionsCoverage(root, audit, options) {
  if (!root || !audit || !Object.keys(audit).length) return;
  const details = el("details", "investment-refs");
  details.appendChild(el("summary", "", "美股期权数据范围与逐日缺口"));
  const seriesLabels = {model: "30天平值模型", volatility_spread: "隐含与已实现波动率之差",
    positioning: "交易商方向敞口", open_interest_share: "期权未平仓量占比", chain: "真实期权链", daily_gex: "标普500日频 GEX"};
  const fieldLabels = {first: "最早观测", last: "最近观测", observations: "观测数", scope: "覆盖范围",
    status: "状态", missing_sp500_dates: "缺少标普收盘值的日期", missing_vix_dates: "缺少 VIX 的日期",
    missing_futures_only_dates: "缺少仅期货报表的日期", missing_combined_dates: "缺少合并报表的日期",
    missing_dates: "缺失日期", source_status: "抓取状态", target: "待核对交易日", message: "说明", note: "口径", cutoff: "统计截止日期",
    first_common_as_of: "最早匹配日期", latest_common_as_of: "最近匹配日期", latest_sp500_as_of: "最近标普收盘日期",
    latest_vix_as_of: "最近 VIX 日期", sp500_gaps: "标普数据质量", vix_gaps: "VIX 数据质量",
    invalid_dates: "无效值日期", invalid_or_conflicting_dates: "无效或同日冲突的日期",
    conflicting_dates: "同日数值冲突", model_error_dates: "模型不可计算日期",
    after_cutoff_dates: "晚于截止日的记录", undated_rows: "缺少日期的记录数", source_gaps: "分来源核对",
    combined: "合并报表", futures_only: "仅期货报表", excluded_dates: "排除的报告日",
    missing_both_week_starts: "两张报表均缺少的周（周一日期）", incompatible_unit_dates: "合约单位不一致的日期",
    unit_change_dates: "合约单位变更日期", coverage: "合约覆盖", input_status: "输入状态",
    source_histories: "完整源历史", eligible_observations: "有效观测数", eligible_first: "最早有效日期", eligible_last: "最近有效日期",
    missing_snapshot_dates: "缺少期权链快照的交易日", missing_fact_dates: "按读数核对缺失日期",
    "option:SPX:gross_gamma_1pct": "指数变动1%的总 Gamma 敞口", "option:SPX:gamma_share_7d": "7日内到期占比",
    "option:SPX:gamma_share_0dte": "当日到期占比",
    session_reference_first: "交易日参照序列起始日", session_reference_last: "交易日参照序列结束日",
    missing_sp500_session_dates: "美股有交易但缺少标普收盘值的日期", vix_only_dates_within_reference: "交易日参照区间内仅有 VIX 的日期",
    unconfirmed_session_dates: "尚未确认是否开市的日期", interrupted_window_dates: "实现波动率窗口中断日期",
    insufficient_window_dates: "连续收盘记录不足的日期", zero_combined_oi_dates: "合并报表总未平仓量为零的日期",
    futures_oi_exceeds_combined_dates: "仅期货报表未平仓量高于合并报表的日期",
    available_snapshots: "可用快照数", listed_rows: "合约记录", eligible_contracts: "有效合约", expired_contracts: "已到期合约",
    duplicate_rows: "重复记录", missing_contracts: "缺少 Gamma 或持仓的合约", same_day_timing_missing: "当日到期合约时刻缺失",
    quote_stale: "报价滞后", oi_stale: "未平仓量滞后", session_open_at_observation: "报价时开市", reason: "核对结果"};
  const valueLabels = {ok: "有效", stale: "观测滞后", missing: "数据缺失", not_configured: "未接入期权链",
    source_error: "来源抓取失败", history_available: "有历史", missing_history: "暂无历史",
    invalid: "数据校验失败", redistribution_unconfirmed: "向指定仓库导出的权限待确认", unavailable_at_cutoff: "采集时尚不可用",
    partial: "部分覆盖", complete: "完整", incomplete_chain: "合约链不完整", true: "是", false: "否"};
  function addFields(parent, fields) {
    Object.entries(fields).forEach(([key, value]) => {
      const label = fieldLabels[key] || key;
      if (Array.isArray(value)) {
        const more = el("details", "options-audit");
        more.appendChild(el("summary", "", label + "（" + value.length + " 项）"));
        more.appendChild(el("p", "", value.map(item => typeof item === "object" ? JSON.stringify(item) : valueLabels[item] ?? item).join("，") || "无"));
        parent.appendChild(more);
      } else if (value && typeof value === "object") {
        const group = el("details", "options-audit");
        group.appendChild(el("summary", "", label));
        addFields(group, value);
        parent.appendChild(group);
      } else if (value != null) {
        parent.appendChild(el("p", "options-meta", label + "：" + (valueLabels[value] ?? String(value))));
      }
    });
  }
  Object.entries(audit).forEach(([series, fields]) => {
    if (!fields || typeof fields !== "object") return;
    details.appendChild(el("h4", "", seriesLabels[series] || series));
    const message = options?.[series]?.pairing_message;
    addFields(details, message ? {...fields, message} : fields);
  });
  root.appendChild(details);
}

function appendOptionReference(root, fact, windowSize, unit) {
  const ref = fact.reference;
  if (!ref || ref.window !== windowSize || !Number.isInteger(ref.count)) return;
  if (ref.count >= 0 && ref.count < windowSize) {
    root.appendChild(el("p", "options-meta", "此前已有 " + ref.count + " 期可比观测，尚未满 " + windowSize + " 期。"));
  } else if (ref.count === windowSize && ref.start && ref.end && ref.start <= ref.end && ref.end < fact.as_of
      && Number.isFinite(ref.percentile) && ref.percentile >= 0 && ref.percentile <= 100 && Number.isFinite(ref.high)) {
    root.appendChild(el("p", "options-meta", "此前 " + windowSize + " 期（" + ref.start + " 至 " + ref.end +
      "，不含本期）中，" + optionNumber(ref.percentile) + "% 的读数不高于本期，最高为 " + optionNumber(ref.high) + unit + "。"));
  }
}

function renderCDS(readings, audit) {
  const section = document.getElementById("cds-section");
  const panel = document.getElementById("cds-panel");
  if (!section || !panel) return;
  const rows = Object.values(readings || {}).filter(f => Number.isFinite(f.value));
  rows.sort((a, b) => b.as_of.localeCompare(a.as_of));
  section.hidden = rows.length === 0;
  panel.replaceChildren();
  if (!rows.length) return;
  panel.appendChild(el("p", "", "给企业债务买违约保护要花多少钱？下表按公司列出最近的美元 CDS 成交利差。"));
  panel.appendChild(investmentTable(["公司", "成交日期", "利差中位数", "合格笔数", "同合约变化", "使用范围"], rows.map(f => [
    f.name.split(" 五年期")[0], f.as_of, optionNumber(f.value) + " bp", String(f.trade_count),
    Number.isFinite(f.change) ? (f.change > 0 ? "+" : "") + optionNumber(f.change) + " bp（较 " + f.previous_as_of + "）" : "—",
    f.status !== "ok" ? "仅历史" : f.trade_count === 1 ? "单笔参考" : "本期样本"
  ])));
  panel.appendChild(el("p", "options-meta", "DTCC 公开成交 · 本期观察日 " + audit.target +
    "（UTC）。只统计直接披露利差的合格交易，不代表收盘报价。两次样本须到期日相同、相隔不超过七天且各有至少两笔，才显示变化。"));
}

function appendCDSCoverage(root, audit) {
  if (!audit?.target) return;
  const detail = el("details", "options-audit");
  const gaps = Object.entries(audit.file_gaps);
  detail.appendChild(el("summary", "", "企业 CDS · " + audit.files_ok + " 份日文件，" + gaps.length + " 份缺失或抓取异常"));
  detail.appendChild(el("p", "options-meta", audit.start + " 至 " + audit.through +
    "。此前历史未核实。只统计 UTC 当日成交并披露的样本，排除组合、预付费、单位异常及撤回或更正的原记录。无合格成交的工作日含休市日，均保留为空。"));
  if (audit.late_disclosures?.length) {
    const late = el("details", "options-audit");
    late.appendChild(el("summary", "", "迟报记录 " + audit.late_disclosures.length + " 条，仅供核查"));
    late.appendChild(el("p", "options-meta", audit.late_disclosures.map(x => x.ticker + " " + x.executed + " 成交，" + x.reported + " 披露").join("、")));
    detail.appendChild(late);
  }
  if (gaps.length) detail.appendChild(el("p", "options-meta", gaps.map(([d, s]) => d + " " + s).join("、")));
  for (const [ticker, days] of Object.entries(audit.no_observation)) {
    const more = el("details", "options-audit");
    more.appendChild(el("summary", "", ticker + " · " + days.length + " 个工作日无合格利差"));
    more.appendChild(el("p", "options-meta", days.join("、")));
    detail.appendChild(more);
  }
  root.appendChild(detail);
}

function renderOptions(options = window.INVESTMENT_FACTS?.options) {
  const root = document.getElementById("options-panel");
  if (!root) return;
  root.replaceChildren();
  const gex = options?.daily_gex;
  if (Number.isFinite(gex?.value)) {
    const section = el("div", "options-row gex-row");
    section.appendChild(el("h3", "", "标普500 · 日频 GEX"));
    const value = (gex.value > 0 ? "+" : "") + optionNumber(gex.value / 1e8) + " 亿美元";
    const percentile = Number.isFinite(gex.percentile) ? "，居此前252个有效观测的第 " + optionNumber(gex.percentile) + " 百分位" : "";
    section.appendChild(el("p", "", (gex.status === "stale" ? "最近已取得读数 · " : "") + value + percentile + "。"));
    const effect = gex.value < 0 ? "模型指向对冲可能顺着价格变动，放大已经发生的涨跌。"
      : gex.value > 0 ? "模型指向对冲可能逆着价格变动，缓冲已经发生的涨跌。" : "模型读数为零。";
    section.appendChild(el("p", "options-meta", effect + "这是收盘后发布的估计值，盘中挤压仍需核对仓位方向和对冲买盘。"));
    if (Number.isFinite(gex.percentile) && gex.percentile >= 0 && gex.percentile <= 100) {
      const rank = el("div", "gex-rank");
      const track = el("div", "rank-track");
      const marker = el("i");
      marker.style.left = gex.percentile + "%";
      track.appendChild(marker);
      rank.append(el("span", "", "低"), track, el("span", "", "高"));
      rank.title = "与此前 252 个有效观测比较，分位只反映历史位置。";
      section.appendChild(rank);
    }
    appendOptionSource(section, gex, ["观测日 " + gex.as_of]);
    root.appendChild(section);
  }
  const readings = [
    ["volatility_spread", "标普500 · 期权隐含波动率与近期实际波动", "VIX 减去过去21个交易日收益率的年化波动率，差值为", "个波动率点",
      "正值表示期权反映的未来30天波动幅度高于近期已实现波动，负值表示低于近期已实现波动。"],
    ["model", "标普500平值期权 · 30天模型", "指数上涨1%时，模型估算期权 Delta 增加", "个百分点",
      "Delta 表示期权价格对指数涨跌的敏感度。模型取同日 VIX 作为波动率假设，行权价等于指数点位。"],
    ["open_interest_share", "标普500股指期货市场 · 期权未平仓量占比", "以期货等值计，期权占该市场总未平仓量的", "%",
      "计算覆盖全部参与者。将合并报表总持仓减去仅期货持仓，再除以合并报表总持仓。"],
    ["positioning", "标普500股指期货期权 · 交易商方向敞口", "交易商期权净敞口折算为", "手股指期货",
      "取 CFTC 两张持仓报表中交易商净持仓之差。正数代表净多，负数代表净空。"]
  ];
  readings.forEach(([key, title, prefix, unit, note]) => {
    const fact = options?.[key];
    if (!["ok", "stale", "partial_latest"].includes(fact?.status) || !Number.isFinite(fact.value)) return;
    const section = el("div", "options-row");
    section.appendChild(el("h3", "", title));
    const freshness = {stale: "上次读数（已滞后）· ", partial_latest: "最近可比读数 · "};
    const weekly = key === "positioning";
    const direction = weekly && fact.value !== 0 ? (fact.value < 0 ? "净空 " : "净多 ") : "";
    const level = weekly ? Math.abs(fact.value) : fact.value;
    let reading = (freshness[fact.status] || "") + prefix + " " + direction + optionNumber(level) + (unit === "%" ? "" : " ") + unit + "。";
    if (weekly && Number.isFinite(fact.change) && fact.previous_as_of) {
      reading += fact.change === 0 ? "与上周持平。" : "较上周向" + (fact.change < 0 ? "净空" : "净多") + "方向变动 " + optionNumber(Math.abs(fact.change)) + " 手。";
    }
    const spread = key === "volatility_spread";
    const share = key === "open_interest_share";
    if ((spread || share) && Number.isFinite(fact.change) && fact.previous_as_of) {
      reading += "较 " + fact.previous_as_of + (fact.change === 0 ? " 持平。" :
        (fact.change > 0 ? " 上升 " : " 下降 ") + optionNumber(Math.abs(fact.change)) + (spread ? " 个波动率点。" : " 个百分点。"));
    }
    section.appendChild(el("p", "", reading));
    let inputs = "";
    if (spread && Number.isFinite(fact.vix_pct) && Number.isFinite(fact.realized_vol_pct)) {
      inputs = "VIX 为 " + optionNumber(fact.vix_pct) + "%，已实现波动率为 " + optionNumber(fact.realized_vol_pct) + "%。";
    } else if (share && Number.isFinite(fact.combined_oi) && Number.isFinite(fact.futures_only_oi)) {
      inputs = "合并报表共 " + optionNumber(fact.combined_oi) + " 手期货等值，仅期货报表共 " + optionNumber(fact.futures_only_oi) + " 手。";
    }
    section.appendChild(el("p", "options-meta", inputs + note));
    if (spread || share) appendOptionReference(section, fact, spread ? 252 : 52, spread ? "个波动率点" : "%");
    appendOptionSource(section, fact, [fact.as_of && "观测日 " + fact.as_of]);
    root.appendChild(section);
  });
  const chain = options?.chain || {};
  const facts = Array.isArray(chain.facts) ? chain.facts : [];
  const byId = new Map(facts.filter(fact => ["ok", "stale"].includes(fact.status) && Number.isFinite(fact.value)).map(fact => [fact.fact_id, fact.value]));
  const gross = byId.get("option:SPX:gross_gamma_1pct");
  if (["ok", "stale"].includes(chain.status) && Number.isFinite(gross)) {
    const section = el("div", "options-row");
    section.appendChild(el("h3", "", "SPX 与 SPXW · 真实期权链"));
    if (chain.status === "stale") section.appendChild(el("p", "", "以下为上次完整观测，行情已滞后。"));
    section.appendChild(el("p", "", "按各合约的未平仓量和 Gamma 汇总绝对敞口。"));
    const measures = el("dl", "options-measures");
    for (const [label, value, unit] of [
      ["指数变动1%的总 Gamma 敞口", gross >= 1e8 ? gross / 1e8 : gross, gross >= 1e8 ? " 亿美元" : " 美元"],
      ["7日内到期占比", byId.get("option:SPX:gamma_share_7d"), "%"],
      ["当日到期占比", byId.get("option:SPX:gamma_share_0dte"), "%"]
    ]) {
      if (!Number.isFinite(value)) continue;
      const entry = el("div", "");
      entry.append(el("dt", "", label), el("dd", "", optionNumber(value) + unit));
      measures.appendChild(entry);
    }
    section.appendChild(measures);
    const strikes = (chain.strike_distribution || []).filter(row => Number.isFinite(row.strike) && Number.isFinite(row.share_pct));
    if (strikes.length) {
      section.appendChild(el("p", "options-meta", "敞口集中的行权价（指数点／占总量）：" +
        strikes.slice(0, 5).map(row => optionNumber(row.strike) + " 点／" + optionNumber(row.share_pct) + "%").join("，")));
    }
    appendOptionSource(section, chain, [chain.observed_at ? "行情时刻 " + chain.observed_at : chain.as_of && "行情日期 " + chain.as_of,
      chain.open_interest_as_of && "未平仓量日期 " + chain.open_interest_as_of,
      chain.available_at && "可用时刻 " + chain.available_at]);
    root.appendChild(section);
  }
}

// Keep every observation in the table, including pending and incomplete ones.
function tableFilters(wrapper, fields) {
  const body = wrapper.querySelector?.("tbody");
  if (!body || body.rows.length < 10) return;
  const rows = Array.from(body.rows);
  const tools = el("div", "row-filters");
  const count = el("span");
  count.setAttribute("aria-live", "polite");
  const selects = fields.map(([column, label]) => {
    const field = el("label", "", label);
    const select = el("select");
    const values = new Set(rows.map(row => row.cells[column].textContent));
    for (const value of ["", ...values]) {
      const option = el("option", "", value || "全部");
      option.value = value;
      select.appendChild(option);
    }
    field.appendChild(select);
    tools.appendChild(field);
    return {column, select};
  });
  function apply() {
    let visible = 0;
    for (const row of rows) {
      row.hidden = selects.some(({column, select}) => select.value && row.cells[column].textContent !== select.value);
      if (!row.hidden) visible++;
    }
    count.textContent = visible ? "显示 " + visible + " / " + rows.length + " 条" : "暂无符合条件的记录";
    wrapper.scrollTop = 0;
  }
  tools.appendChild(count);
  tools.addEventListener("change", apply);
  wrapper.before(tools);
  wrapper.classList.add("filtered-table");
  apply();
}

function renderResearchReview(review = window.RESEARCH_REVIEW || {}) {
  const root = document.getElementById("research-review");
  if (!root) return;
  root.replaceChildren();
  root.appendChild(el("p", "investment-review-note", review.methodology_note || "按判断发布后可观察到的价格持续记录；新判断需要等待观察窗口结束。"));
  const rows = Array.isArray(review.records) ? review.records : [];
  const mature = rows.filter(row => /^(complete|completed|matured|available|已完成)$/.test(row.status) && Number.isFinite(row.return_pct));
  root.appendChild(el("p", "investment-review-status", mature.length ? `已有${mature.length}项完成观察，结果按原始判断逐条展示。` : "观察样本积累中，当前尚无完成观察的验证结果。"));
  if (!rows.length) return;
  const statusLabels = {pending: "等待观察", collecting: "积累中", complete: "已完成", completed: "已完成", matured: "已完成", available: "已完成", missing: "缺少价格", missing_price: "缺少价格", insufficient_data: "价格不足"};
  const assetLabels = {equities: "美股", bitcoin: "BTC", SP500: "标普500", NASDAQCOM: "纳斯达克综合", CBBTCUSD: "BTC"};
  const groups = (review.groups || []).filter(group => group.n > 0 && Number.isInteger(group.non_overlapping_n));
  if (groups.length) {
    const coverage = el("details", "investment-refs");
    coverage.append(el("summary", "", "样本有多少个不重叠的窗口"), investmentTable(
      ["方法版本", "资产", "期限", "流动性判断", "已完成", "不重叠窗口"], groups.map(group => [
        group.method_version, group.asset_name, group.horizon, group.liquidity_bias,
        String(group.n), String(group.non_overlapping_n)
      ])));
    root.appendChild(coverage);
  }
  root.appendChild(el("p", "investment-review-note", "基准为同一资产、同一观察窗口的持有价格变化，不是策略超额收益。最大回撤从窗口内高点计算，最大不利变动相对观察起点计算。"));
  const performance = investmentTable(["判断发布时间", "资产", "原始流动性判断", "观察窗口", "状态", "区间收益", "最大回撤", "最大不利变动", "同资产持有基准"], rows.map(row => [
    row.published_at_bjt || row.run_id || "未知",
    assetLabels[row.asset] || row.asset || "未知",
    row.liquidity_bias || "未知",
    row.horizon || "未知",
    statusLabels[row.status] || row.status || "未知",
    researchNumber(row.return_pct, "%", true),
    researchNumber(row.max_drawdown_pct, "%", true),
    researchNumber(row.max_adverse_excursion_pct, "%", true),
    researchNumber(row.benchmark_return_pct, "%", true)
  ]), "后续表现记录 · 收益与回撤是市场表现，不等于执行策略的收益");
  root.appendChild(performance);
  tableFilters(performance, [[1, "资产"], [2, "判断"], [3, "观察窗口"], [4, "状态"]]);
}

const AXIS_META = {
  funding_price: { label: "资金价格", horizon: "即时" },
  liquidity_buffer: { label: "数量与缓冲", horizon: "结构" },
  treasury_pricing: { label: "美债供给与定价", horizon: "战术" },
  cross_market_transmission: { label: "跨市场传导", horizon: "即时 / 战术" }
};

const HORIZON_META = {
  immediate: { label: "即时状态", fallbackWindow: "1—3个交易日" },
  tactical: { label: "战术趋势", fallbackWindow: "1—4周" },
  structural: { label: "结构环境", fallbackWindow: "1—3个月" }
};

function renderStance(dashboard, analysis) {
  const stance = analysis.stance || {};
  const label = stance.label || dashboard.status_scale?.current_from_rule || "--";
  document.getElementById("stance-label").textContent = label;
  document.getElementById("stance-confidence").textContent = `置信度：${stance.confidence || "--"}`;
  
  // 日元Carry状态：优先用模型分析，fallback 到 dashboard 中的确定性历史数据。
  const jpy = analysis.narrative_blocks?.jpy_carry || {};
  const jpyFallback = dashboard.jpy_carry?.risk || {};
  document.getElementById("stance-jpy-label").textContent = jpy.label || jpyFallback.label || "--";
  
  // 渲染状态刻度尺
  const scale = document.getElementById("status-scale");
  scale.innerHTML = "";
  (dashboard.status_scale?.values || []).forEach(item => {
    const chip = el("span", item === label ? "active" : "", item);
    scale.appendChild(chip);
  });

  renderAxisAssessment(analysis.axis_assessment || {});
}

function renderAxisAssessment(axes) {
  const root = document.getElementById("axis-assessment");
  if (!root) return;
  root.innerHTML = "";
  Object.entries(AXIS_META).forEach(([key, meta]) => {
    const item = axes[key] || {};
    const card = el("article", `axis-item ${severityClass(item.label)}`);
    const top = el("div", "axis-top");
    top.appendChild(el("span", "axis-name", meta.label));
    top.appendChild(el("span", "axis-horizon", meta.horizon));
    card.appendChild(top);
    card.appendChild(el("strong", "axis-label", item.label || "待分析"));
    appendExpandableText(card, "axis-summary", item.summary || "暂无轴判断。");
    root.appendChild(card);
  });
}

function renderHorizonAssessment(horizons) {
  const root = document.getElementById("horizon-assessment");
  if (!root) return;
  root.innerHTML = "";
  Object.entries(HORIZON_META).forEach(([key, meta]) => {
    const item = horizons?.[key] || {};
    const card = el("article", `horizon-card card ${severityClass(item.label)}`);
    const top = el("div", "horizon-top");
    top.appendChild(el("span", "horizon-name", meta.label));
    top.appendChild(el("span", "horizon-window", item.window || meta.fallbackWindow));
    card.appendChild(top);
    card.appendChild(el("strong", "horizon-label", item.label || "待分析"));
    appendExpandableText(card, "horizon-summary", item.summary || "当前 analysis.json 尚未提供该期限判断。");
    root.appendChild(card);
  });
}

/**
 * 渲染关键变化与风险信号（合并）
 * 格式：每个信号卡片包含 title, text, evidence, priority, type
 */
function renderKeySignals(analysis) {
  const container = document.getElementById("key-signals");
  container.innerHTML = "";
  
  const signals = [];
  
  // 1. 风险信号优先，按 P0/P1/P2 排序。
  if (analysis.risk_flags) {
    const sorted = [...analysis.risk_flags].sort((a, b) => {
      const order = { "P0": 0, "P1": 1, "P2": 2, "P3": 3 };
      return (order[a.priority] ?? 9) - (order[b.priority] ?? 9);
    });
    sorted.forEach(item => {
      signals.push({
        priority: item.priority || "P2",
        title: item.title,
        text: item.text,
        condition: item.condition,
        evidence: item.evidence || [],
        type: "risk"
      });
    });
  }
  
  // 同一利率可以同时支持一条已发生的观察和一条未来风险。
  for (const item of analysis.key_takeaways || []) {
    signals.push({
      priority: "INFO", title: item.title, text: item.text,
      evidence: item.evidence || [], type: "takeaway"
    });
  }
  
  // 3. 日元 Carry 只作为一条补充状态，不再重复渲染整段 narrative。
  const jpy = analysis.narrative_blocks?.jpy_carry;
  if (jpy?.one_liner || jpy?.analysis) {
    signals.push({
      priority: "INFO",
      title: `日元 Carry：${jpy.label || "--"}`,
      text: jpy.one_liner || jpy.analysis,
      evidence: [],
      type: "jpy"
    });
  }
  
  if (!signals.length) {
    container.appendChild(el("p", "empty", "暂无关键变化与风险信号"));
    return;
  }
  
  signals.forEach(sig => {
    const card = el("article", `signal-card ${getPriorityClass(sig.priority)}`);
    const head = el("div", "signal-head");
    head.appendChild(el("span", `signal-priority ${getPriorityClass(sig.priority)}`, sig.priority));
    head.appendChild(el("h4", "signal-title", sig.title));
    card.appendChild(head);

    if (sig.text) {
      appendExpandableText(card, "signal-text", sig.text);
    }
    if (sig.condition) card.appendChild(el("p", "signal-text", "触发条件：" + sig.condition));

    if (sig.evidence && sig.evidence.length) {
      const details = el("details", "signal-details");
      details.appendChild(el("summary", "", `查看证据（${sig.evidence.length}项）`));
      const evidenceList = el("ul", "signal-evidence");
      sig.evidence.forEach(e => evidenceList.appendChild(el("li", "", e)));
      details.appendChild(evidenceList);
      card.appendChild(details);
    }

    container.appendChild(card);
  });
}

function getPriorityClass(priority) {
  if (priority === "P0") return "p0";
  if (priority === "P1") return "p1";
  if (priority === "P2") return "p2";
  if (priority === "INFO") return "info";
  if (priority === "NARR") return "narr";
  return "p2";
}

function severityClass(severity) {
  if (["偏紧", "紧张", "中性偏高"].includes(severity)) return "tight";
  if (severity === "偏松") return "loose";
  if (severity === "缺失" || severity === "数据缺口") return "data-gap";
  return "neutral";
}

// Treasury yield cards indicate the change from the previous observation, not
// the separate level-based research severity. This also works for older bundles.
function treasuryYieldRadarDisplay(item) {
  const isLevel = /^(?:UST_(?:1Y|3Y|5Y|7Y)_YIELD|UST_(?:5Y|7Y|10Y)_REAL_LEVEL|UST_10Y_NOMINAL_LEVEL|NOMINAL_10Y|REAL_10Y)$/.test(item.id);
  const isChange = /^UST_(?:(?:1Y|3Y|5Y|7Y|10Y)_CHANGE_BP|(?:5Y|7Y|10Y)_REAL_CHANGE_BP|10Y_NOMINAL_CHANGE_BP)$/.test(item.id);
  if (!isLevel && !isChange) return null;
  const reading = String(isLevel ? item.change_text : item.value_text).trim();
  const match = reading.match(/^([+-]?\d+(?:\.\d+)?)\s*(?:%|bp)$/i);
  if (severityClass(item.severity) === "data-gap" || !match) {
    return {tone: "data-gap", label: "缺少可比变化"};
  }
  const change = Number(match[1]);
  if (change < 0) return {tone: "loose", label: "边际下行"};
  if (change > 0) return {tone: "tight", label: "边际上行"};
  return {tone: "neutral", label: "持平"};
}

function renderTradingRadar(radar) {
  const root = document.getElementById("trading-radar");
  if (!root) return;
  root.innerHTML = "";
  const core = radar?.core || [];
  const confirm = radar?.confirm || [];
  const background = radar?.background || [];

  // CORE/CONFIRM/BACKGROUND 是监控层级，不是风险优先级；P0/P1/P2 只属于模型 risk_flags。
  const grid = el("div", "radar-grid");
  root.appendChild(el("p", "radar-note", "美债名义与实际收益率按较上期变化着色，下降为绿，上升为红，持平为中性。其他指标按各自研究规则显示。"));
  core.forEach(item => grid.appendChild(renderRadarItem(item)));
  root.appendChild(grid);

  // 其他指标折叠
  if (confirm.length || background.length) {
    const details = el("details", "radar-details");
    const summary = el("summary", "", `二级确认与背景指标（${confirm.length + background.length}项）`);
    details.appendChild(summary);
    const rows = el("div", "radar-mini-list");
    [...confirm, ...background].forEach(item => rows.appendChild(renderRadarMiniItem(item)));
    details.appendChild(rows);
    root.appendChild(details);
  }
}

function renderRadarItem(item) {
  const yieldDisplay = treasuryYieldRadarDisplay(item);
  const card = el("div", `radar-item ${yieldDisplay?.tone || severityClass(item.severity)}${yieldDisplay ? " yield-direction" : ""}`);
  const top = el("div", "radar-top");
  top.appendChild(el("span", "priority", item.as_of || "日期缺失"));
  top.appendChild(el("span", "radar-status", yieldDisplay?.label || item.severity || "数据缺口"));
  if (yieldDisplay) card.title = "颜色按较上期变化；原研究判断：" + (item.severity || "未知") + "。" + (item.interpretation || "");
  card.appendChild(top);
  const label = item.label || item.id || "未命名指标";
  const shortLabels = {SOFR_ANCHOR:"回购溢价 · " + (label.includes("IORB") ? "SOFR − IORB" : "SOFR − 政策锚"), SOFR_VOLUME_IMPACT:"回购额外成本估算",
    TGA:"财政部一般账户 · TGA", RRP_FLOW:"隔夜逆回购流量 · RRP", RRP_BUFFER:"隔夜逆回购余额 · RRP",
    WRESBAL:"银行准备金余额", HY_CHANGE:"高收益债信用利差 · HY OAS"};
  const name = el("strong", "", shortLabels[item.id] || label.replace(/^.+?（(.+)）$/, "$1").replace(/^(\d+)Y美国国债/, "$1 年期美债"));
  name.title = label;
  card.appendChild(name);
  const value = el("div", "radar-value", item.value_text || "NA");
  card.appendChild(value);
  // Keep the research assessment accessible separately from the yield's direction.
  const metaLine = el("p", "radar-meta");
  metaLine.appendChild(el("span", "meta-prev", `上期 ${item.previous_text || "NA"}`));
  metaLine.appendChild(el("span", "meta-change", `变化 ${item.change_text || "NA"}`));
  card.appendChild(metaLine);
  card.appendChild(el("p", "radar-why", item.why || item.interpretation || ""));
  if (item.frequency || item.interpretation) {
    const extra = el("details", "radar-reading");
    extra.append(el("summary", "", "指标说明"), el("p", "", label));
    if (yieldDisplay && item.severity) extra.appendChild(el("p", "", "原研究判断 · " + item.severity));
    if (item.frequency) extra.appendChild(el("p", "", item.frequency));
    if (item.interpretation) extra.appendChild(el("p", "", item.interpretation));
    card.appendChild(extra);
  }
  return card;
}

function renderRadarMiniItem(item) {
  const yieldDisplay = treasuryYieldRadarDisplay(item);
  const row = el("div", `radar-mini ${yieldDisplay?.tone || severityClass(item.severity)}${yieldDisplay ? " yield-direction" : ""}`);
  if (yieldDisplay) row.title = "颜色按较上期变化；原研究判断：" + (item.severity || "未知") + "。" + (item.interpretation || "");
  row.appendChild(el("span", "priority", yieldDisplay?.label || ({CONFIRM:"确认", BACKGROUND:"背景"})[item.priority] || item.priority || ""));
  row.appendChild(el("strong", "", item.label || item.id));
  row.appendChild(el("span", "mono", item.value_text || "NA"));
  // 时间信息
  row.appendChild(el("span", "meta", [item.as_of || "日期缺失", item.frequency].filter(Boolean).join(" ")));
  row.appendChild(el("span", "mono", `上期 ${item.previous_text || "NA"}`));
  row.appendChild(el("span", "mono", `变化 ${item.change_text || "NA"}`));
  row.appendChild(el("span", "", item.why || ""));
  return row;
}

function renderUpcomingAuctions(payload) {
  const root = document.getElementById("upcoming-auctions");
  if (!root) return;
  root.innerHTML = "";
  if (!payload || payload.status !== "ok") {
    root.appendChild(el("p", "empty", payload?.notes || "暂无未来拍卖日程"));
    return;
  }

  const billSchedule = payload.bill_schedule || [];
  const nextAuctions = payload.next_auctions || [];
  const largeAuctions = payload.large_auctions || [];

  // 下一场拍卖
  const hero = el("div", "auction-hero");
  const next = nextAuctions[0] || {};
  const nextBox = el("div", "auction-focus");
  nextBox.appendChild(el("span", "card-label", "下一场拍卖"));
  nextBox.appendChild(el("strong", "", next.auctionDate || "--"));
  nextBox.appendChild(el("p", "", `${next.securityTerm || "--"} / ${next.offeringAmountText || "待公布"}`));
  hero.appendChild(nextBox);

  // 未来大额发行
  const largeBox = el("div", "auction-summary");
  largeBox.appendChild(el("h3", "", "未来大额发行"));
  if (largeAuctions.length) {
    largeAuctions.slice(0, 4).forEach(item => {
      largeBox.appendChild(el("p", "", `${item.auctionDate}：${item.securityTerm} ${item.securityType} ${item.offeringAmountText}`));
    });
  } else {
    largeBox.appendChild(el("p", "", "未来窗口暂无已公布的大额发行，或发行规模待公布。"));
  }
  hero.appendChild(largeBox);
  root.appendChild(hero);

  // 未来拍卖日程（精简显示）
  const grid = el("div", "auction-grid");
  billSchedule.slice(0, 8).forEach(day => {
    const card = el("div", "auction-day");
    card.appendChild(el("div", "auction-date", day.auctionDate || "--"));
    card.appendChild(el("div", "auction-size", day.totalBillOfferingText || "待公布"));
    const terms = (day.items || []).map(item => `${item.securityTerm} ${item.offeringAmountText || "待公布"}`).join(" / ");
    card.appendChild(el("p", "", terms || "发行规模待公布"));
    grid.appendChild(card);
  });
  if (!billSchedule.length) grid.appendChild(el("p", "empty", "未来窗口暂无 T-bill 拍卖日程"));
  root.appendChild(grid);

  // 展开全部
  const details = el("details", "auction-details");
  details.appendChild(el("summary", "", "展开全部未来拍卖"));
  const tableWrap = el("div", "table-wrap");
  const table = el("table", "indicator-table");
  const thead = el("thead");
  const headRow = el("tr");
  ["拍卖日", "结算日", "期限/类型", "发行规模"].forEach(label => headRow.appendChild(el("th", "", label)));
  thead.appendChild(headRow);
  table.appendChild(thead);
  const tbody = el("tbody");
  nextAuctions.forEach(item => {
    const row = el("tr");
    row.appendChild(el("td", "mono", item.auctionDate || "--"));
    row.appendChild(el("td", "mono", item.issueDate || "--"));
    const typeTerm = [item.securityTerm || "", item.securityType || ""].filter(Boolean).join(" ") || "--";
    row.appendChild(el("td", "", typeTerm));
    row.appendChild(el("td", "mono", item.offeringAmountText || "待公布"));
    tbody.appendChild(row);
  });
  table.appendChild(tbody);
  tableWrap.appendChild(table);
  details.appendChild(tableWrap);
  root.appendChild(details);
}

function renderIndicators(groups) {
  const root = document.getElementById("indicator-groups");
  root.innerHTML = "";
  const article = el("article", "card indicator-table-card");
  const tableWrap = el("div", "table-wrap");
  const table = el("table", "indicator-table");
  const thead = el("thead");
  const headRow = el("tr");
  ["模块", "指标", "最新值", "上一期", "边际变化", "日期", "频率 / 口径", "状态"].forEach(label => headRow.appendChild(el("th", "", label)));
  thead.appendChild(headRow);
  table.appendChild(thead);

  const tbody = el("tbody");
  (groups || []).forEach(group => {
    (group.indicators || []).forEach(item => {
      const row = el("tr");
      row.appendChild(el("td", "group-name", group.title || "--"));
      const nameCell = el("td", "indicator-name");
      nameCell.appendChild(el("strong", "", item.label || item.id || "--"));
      nameCell.appendChild(el("span", "indicator-meaning", item.meaning || ""));
      row.appendChild(nameCell);
      row.appendChild(el("td", "mono", item.value_text || "NA"));
      row.appendChild(el("td", "mono", item.previous !== null && item.previous !== undefined ? formatTableValue(item.previous, item.unit) : "NA"));
      row.appendChild(el("td", `mono change ${item.change_direction || "unknown"}`, item.change_text || "NA"));
      row.appendChild(el("td", "mono", item.as_of || "NA"));
      const freqCell = el("td", "frequency-cell");
      freqCell.appendChild(el("span", "", item.frequency || "频率未知"));
      freqCell.appendChild(el("small", "", item.comparison_basis || "口径未知"));
      row.appendChild(freqCell);
      row.appendChild(el("td", "", item.freshness || item.status || "unknown"));
      tbody.appendChild(row);
    });
  });
  table.appendChild(tbody);
  tableWrap.appendChild(table);
  article.appendChild(tableWrap);
  root.appendChild(article);
}

function formatTableValue(value, unit) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "NA";
  if (unit === "%") return `${Number(value).toFixed(3)}%`;
  if (unit === "USD bn") return `${Number(value).toLocaleString(undefined, { maximumFractionDigits: 1, minimumFractionDigits: 1 })}bn`;
  if (unit === "ratio") return `${Number(value).toFixed(2)}x`;
  if (unit === "index") return Number(value).toFixed(2);
  return `${Number(value).toFixed(2)}${unit || ""}`;
}

// Chart.js needs a visible container to calculate canvas dimensions.
function mountChartGroup(container, charts) {
  const fold = container.closest?.("details");
  container.replaceChildren();
  const mounted = [];
  function draw() {
    if (fold && !fold.open) return;
    if (mounted.length) {
      mounted.forEach(chart => chart.resize());
      return;
    }
    container.replaceChildren();
    for (const chart of charts) {
      const instance = renderChartCard(chart, container);
      if (instance) mounted.push(instance);
    }
    chartInstances.push(...mounted);
  }
  if (fold) fold.ontoggle = draw;
  draw();
}

function renderCharts(charts, chartGroups, dashboard) {
  const coreContainer = document.getElementById("charts-core");
  const bgContainer = document.getElementById("charts-background");
  
  chartInstances.forEach(c => c.destroy());
  chartInstances = [];
  
  const optionsContainer = document.getElementById("options-charts");
  const allCharts = charts || [];
  if (optionsContainer) {
    const options = allCharts.filter(chart => chart.id.startsWith("options_"));
    const fold = optionsContainer.closest?.("details");
    if (fold) fold.hidden = !options.length && !document.getElementById("options-panel").childElementCount;
    mountChartGroup(optionsContainer, options);
  }
  const cdsContainer = document.getElementById("cds-charts");
  if (cdsContainer) mountChartGroup(cdsContainer, allCharts.filter(c => c.id.startsWith("cds_")));
  const otherCharts = allCharts.filter(c => !c.id.startsWith("cds_") && !(optionsContainer && c.id.startsWith("options_")));
  const byId = new Map(otherCharts.map(chart => [chart.id, chart]));
  
  const defaultCoreChartIds = [
    "anchor_spreads_30d",
    "fed_liability_30d",
    "treasury_combined_supply_30d",
    "us_jp_spread",
    "treasury_yields_30d",
    "jpy_usdjpy_funding_1y"
  ];
  const groups = Array.isArray(chartGroups) ? chartGroups : [];
  const coreGroup = groups.find(group => group.default_open !== false);
  const backgroundGroups = groups.filter(group => group.default_open === false);
  const coreChartIds = coreGroup?.chart_ids?.length ? coreGroup.chart_ids : defaultCoreChartIds;
  const backgroundChartIds = backgroundGroups.flatMap(group => group.chart_ids || []);
  
  mountChartGroup(coreContainer, coreChartIds.map(id => byId.get(id)).filter(Boolean));
  
  const backgroundCharts = backgroundChartIds.length
    ? backgroundChartIds.map(id => byId.get(id)).filter(Boolean)
    : otherCharts.filter(c => !coreChartIds.includes(c.id));
  mountChartGroup(bgContainer, backgroundCharts);
}

function parseChartDate(value) {
  if (!value) return null;
  const raw = String(value);
  const normalized = /^\d{8}$/.test(raw)
    ? `${raw.slice(0, 4)}-${raw.slice(4, 6)}-${raw.slice(6, 8)}`
    : raw;
  const parsed = new Date(normalized);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function limitChartToRecentMonth(chart) {
  const cloned = { ...chart, series: (chart.series || []).map(s => ({ ...s, points: [...(s.points || [])] })) };
  const parsedDates = cloned.series
    .flatMap(s => s.points || [])
    .map(p => parseChartDate(p.date))
    .filter(Boolean)
    .sort((a, b) => a - b);
  if (!parsedDates.length) return cloned;
  const latest = parsedDates[parsedDates.length - 1];
  const cutoff = new Date(latest);
  cutoff.setDate(cutoff.getDate() - 35);
  cloned.series = cloned.series.map(s => ({
    ...s,
    points: (s.points || []).filter(p => {
      const d = parseChartDate(p.date);
      return d && d >= cutoff;
    })
  }));
  return cloned;
}

function formatChartNumber(value, unit) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "NA";
  const number = Number(value);
  if (unit === "%") return `${number.toFixed(2)}%`;
  if (unit === "bp") return `${number.toFixed(1)}bp`;
  if (unit === "USD bn") return `${number.toFixed(1)}bn`;
  if (unit === "ratio") return `${number.toFixed(2)}x`;
  return `${number.toFixed(2)}${researchUnit(unit)}`;
}

function renderChartStats(chart) {
  const root = el("div", "chart-stats");
  (chart.series || []).slice(0, 4).forEach(series => {
    const points = (series.points || []).filter(point => point.value !== null && point.value !== undefined);
    if (!points.length) return;
    const latest = points[points.length - 1];
    const previous = points.length > 1 ? points[points.length - 2] : null;
    const delta = Object.hasOwn(latest, "change") ? latest.change : previous ? Number(latest.value) - Number(previous.value) : null;
    const stat = el("div", "chart-stat");
    stat.appendChild(el("span", "chart-stat-label", series.label));
    const valueRow = el("div", "chart-stat-value");
    valueRow.appendChild(document.createTextNode(formatChartNumber(latest.value, chart.unit)));
    if (Number.isFinite(delta)) {
      const changeUnit = chart.id.startsWith("options_") && chart.unit === "%" ? "个百分点" : chart.unit;
      valueRow.appendChild(el("small", delta > 0 ? "up" : delta < 0 ? "down" : "flat", `${delta > 0 ? "+" : ""}${formatChartNumber(delta, changeUnit)}`));
    }
    stat.appendChild(valueRow);
    stat.appendChild(el("span", "chart-stat-date", latest.date || "--"));
    root.appendChild(stat);
  });
  return root;
}

function renderChartCard(rawChart, container) {
  const isCDS = rawChart.id.startsWith("cds_");
  const chart = container.id === "charts-core" ? limitChartToRecentMonth(rawChart) : rawChart;
  const card = el("article", "card chart-card");
  container.appendChild(card);
  card.appendChild(el("h3", "", chart.title));
  if (!isCDS) card.appendChild(renderChartStats(chart));
  if (!chart.series || !chart.series.length) {
    card.appendChild(el("p", "empty", "暂无可绘制数据"));
  } else {
    const chartBox = el("div", "chart-canvas-wrap");
    const canvas = document.createElement("canvas");
    chartBox.appendChild(canvas);
    card.appendChild(chartBox);
    card.appendChild(renderLegend(chart.series));
    return drawChartJS(chart, canvas);
  }
}

function renderLegend(series) {
  const legend = el("div", "legend");
  series.forEach((s, index) => {
    const item = el("span");
    const dot = el("i");
    dot.style.background = chartColors[index % chartColors.length];
    item.appendChild(dot);
    item.appendChild(document.createTextNode(s.label));
    legend.appendChild(item);
  });
  return legend;
}

function buildScales(chart, unit) {
  const base = {
    x: {
      ticks: { maxRotation: 45, minRotation: 0, font: { size: 9 }, color: "#716e64" },
      grid: { color: "#eae8e1" }
    },
    y: {
      type: "linear",
      position: "left",
      title: { display: true, text: chart.y_axes?.y || unit, color: "#55534a", font: { size: 11 } },
      ticks: { font: { size: 10 }, color: "#716e64" },
      grid: { color: "#eae8e1" }
    }
  };
  if (chart.dual_axis) {
    base.y1 = {
      type: "linear",
      position: "right",
      title: { display: true, text: chart.y_axes?.y1 || unit, color: "#55534a", font: { size: 11 } },
      ticks: { font: { size: 10 }, color: "#716e64" },
      grid: { drawOnChartArea: false }
    };
  }
  return base;
}

function drawChartJS(chart, canvas) {
  const allDates = chart.series.flatMap(s => s.points || []);
  const labels = Array.from(new Set(allDates.map(p => p.date))).sort();
  const sparse = chart.id.startsWith("cds_");
  if (sparse && labels.length > 1) {
    const start = Date.parse(labels[0]), end = Date.parse(labels[labels.length - 1]);
    labels.length = 0;
    for (let d = start; d <= end; d += 86400000) labels.push(new Date(d).toISOString().slice(0, 10));
  }
  const unit = chart.id.startsWith("options_") ? researchUnit(chart.unit) : chart.unit || "";

  const datasets = chart.series.map((s, index) => {
    const pointMap = {};
    (s.points || []).forEach(p => { pointMap[p.date] = p.value; });
    return {
      label: s.label,
      data: labels.map(date => pointMap[date] !== undefined ? pointMap[date] : null),
      borderColor: chartColors[index % chartColors.length],
      backgroundColor: chartColors[index % chartColors.length] + "20",
      borderWidth: 2,
      showLine: !sparse,
      pointRadius: sparse ? 3 : labels.length > 500 ? 0 : 2,
      pointBackgroundColor: sparse ? chartColors[index % chartColors.length] : undefined,
      pointHoverRadius: 5,
      tension: 0.1,
      fill: false,
      yAxisID: s.y_axis || "y"
    };
  });
  const scales = buildScales(chart, unit);

  const ctx = canvas.getContext("2d");
  return new Chart(ctx, {
    type: "line",
    data: { labels, datasets },
    options: {
      animation: false,
      responsive: true,
      maintainAspectRatio: false,
      interaction: {
        mode: "index",
        intersect: false
      },
      plugins: {
        tooltip: {
          backgroundColor: "#34332e",
          titleColor: "#fffefa",
          bodyColor: "#fffefa",
          borderColor: "#4e4c46",
          borderWidth: 1,
          callbacks: {
            title: (items) => items[0].label,
            label: (item) => `${item.dataset.label}: ${item.raw !== null ? item.raw : "N/A"}${unit}`
          }
        },
        legend: { display: false }
      },
      scales
    }
  });
}

function renderDataQuality(dataQuality) {
  const root = document.getElementById("data-quality");
  root.innerHTML = "";
  const blocks = [
    ["缺失数据", dataQuality?.missing || []],
    ["滞后数据", dataQuality?.stale || []],
    ["替代观察", dataQuality?.degraded_sources || []]
  ];
  blocks.forEach(([title, items]) => {
    const block = el("div", "quality-block");
    block.appendChild(el("h3", "", title));
    if (!items.length) {
      block.appendChild(el("p", "empty", "暂无"));
    } else {
      const ul = el("ul");
    items.forEach(item => {
        const li = el("li", "", item.label || item.name || item.id || "未知项");
        if (item.reason) li.title = item.reason;
        ul.appendChild(li);
      });
      block.appendChild(ul);
    }
    root.appendChild(block);
  });
}


function appendExpandableText(root, className, text) {
  const preview = el("p", className, text);
  const details = el("details", "analysis-expand");
  const summary = el("summary", "", "展开全文");
  details.append(summary, el("p", "analysis-prose", text));
  details.addEventListener("toggle", () => {
    preview.hidden = details.open;
    summary.textContent = details.open ? "收起全文" : "展开全文";
  });
  root.append(preview, details);
}

function renderFullAnalysis(analysis) {
  const root = document.getElementById("full-analysis-content");
  root.replaceChildren();
  const add = (title, text) => {
    if (!text) return;
    const block = el("article", "analysis-block");
    block.append(el("h3", "", title), el("p", "analysis-prose", text));
    root.appendChild(block);
  };
  add("数据日期与可用性", analysis.meta?.input_freshness_note);
  const titles = {summary:"分析总述", rates:"资金价格", balance_sheet:"资产负债表与现金流", market_transmission:"跨市场传导", treasury_yields:"美债收益率", jpy_carry:"日元套利"};
  Object.entries(analysis.narrative_blocks || {}).forEach(([key, value]) => {
    if (typeof value === "string") add(titles[key] || key, value);
    else if (value) add(titles[key] || key, [value.label, value.one_liner, value.analysis].filter(Boolean).join("\n\n"));
  });
}

async function init() {
  try {
    const dashboard = await loadJson(DATA_URLS.dashboard);
    const analysis = await loadJson(DATA_URLS.analysis);
    
    renderMeta(dashboard);
    renderDailyBrief(analysis, dashboard);
    const optionReadings = dashboard.option_readings ?? window.INVESTMENT_FACTS?.options;
    renderOptions(optionReadings);
    renderCDS(dashboard.cds_readings, dashboard.history_coverage?.cds_details);
    renderLinkage(dashboard, "标普500");
    renderLinkage(dashboard, "BTC");
    renderInvestmentAssessment(analysis);
    renderInvestmentFacts();
    renderResearchReview();
    renderStance(dashboard, analysis);
    renderHorizonAssessment(analysis.horizon_assessment);
    renderKeySignals(analysis);
    renderFullAnalysis(analysis);
    renderTradingRadar(dashboard.trading_dashboard);
    renderUpcomingAuctions(dashboard.upcoming_auctions);
    renderCharts(dashboard.charts, dashboard.trading_dashboard?.chart_groups, dashboard);
    renderIndicators(dashboard.indicator_groups);
    renderDataQuality(dashboard.data_quality);
    appendOptionsCoverage(document.getElementById("data-quality"), dashboard.history_coverage?.option_details, optionReadings);
    appendCDSCoverage(document.getElementById("data-quality"), dashboard.history_coverage?.cds_details);
    if(dashboard.history_coverage){
      const host=document.getElementById('data-quality');
      const gaps = dashboard.history_coverage.missing || [];
      if (gaps.length) {
        const labels = {"option:SPX:gross_gamma_1pct":"标普总 Gamma 敞口", "option:SPX:gamma_share_7d":"7 日内到期 Gamma 占比",
          "option:SPX:gamma_share_0dte":"当日到期 Gamma 占比"};
        const section = el("div", "gap-list");
        section.appendChild(el("h3", "", "缺少历史的序列 · " + gaps.length + " 项"));
        for (const id of gaps) {
          const tag = el("span", "", labels[id] || String(id).replace(/^cds:(.+):5Y$/, "$1 五年期 CDS"));
          tag.title = id;
          section.appendChild(tag);
        }
        host.prepend(section);
      }
      const detail=el('details','history-coverage');
      const rows = dashboard.history_coverage.series || [];
      detail.appendChild(el('summary','',`全部历史覆盖核对（${rows.length} 项，${gaps.length} 项缺口）`));
      detail.appendChild(el('p','',dashboard.history_coverage.scope));
      const kinds = {metric:"原始指标", derived:"派生信号", jpy:"日元套利", options:"期权", cds:"企业 CDS", market:"资产价格", linkage:"市场联动"};
      const history = investmentTable(['类型','指标','来源','起始日期','结束日期','观测数','状态'],
        rows.map(r=>[kinds[r.kind] || r.kind,r.id,r.source||'依赖原始指标',r.first||'未知',r.last||'未知',String(r.observations ?? "未知"),r.status==='history_available'?'有历史':'历史缺失']));
      detail.appendChild(history);
      tableFilters(history, [[0, "类型"], [6, "状态"]]);
      host.appendChild(detail);
    }
    setupPages();
    const reader = document.getElementById("reader");
    reader.addEventListener("click", event => {
      if (event.target !== reader) return;
      const rect = reader.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right ||
          event.clientY < rect.top || event.clientY > rect.bottom) reader.close();
    });
  } catch (error) {
    const main = el("main", "page-shell");
    const card = el("article", "card");
    card.append(el("h1", "", "美元流动性与风险资产"), el("p", "meaning", `数据加载失败：${error.message}`), el("p", "meaning", "请确认本地服务可用，并在数据更新完成后刷新页面。"));
    main.appendChild(card);
    document.body.replaceChildren(main);
  }
}

init();
