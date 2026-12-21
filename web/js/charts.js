// Gráfico de consumo de tokens, actividad de hoy, racha, precios y huella ambiental.
import {
  t,
  getLocale,
  integerFormat,
  chartDateFormat,
  chartTipFormat,
} from "./i18n.js";
import { savePref } from "./api.js";
import {
  state,
  hooks,
  byId,
  esc,
  updateText,
  markButtons,
  css,
  graphColorOf,
  familyColor,
  icon,
  dot,
  compact,
  costText,
  dayCost,
  rangeCost,
  dateKey,
  formatWh,
  formatWater,
  formatEquivEnergy,
  formatEquivWater,
} from "./state.js";

const FAMILY_LABELS = { anthropic: "Anthropic", openai: "OpenAI", gemini: "Gemini" };

export function spanDays(spend) {
  if (state.period !== "all") return state.period;
  const first = spend.days.length ? new Date(spend.days[0].date + "T12:00:00") : null;
  if (!first) return 7;
  const last = new Date(state.data.refreshedAt);
  last.setHours(12, 0, 0, 0);
  return Math.max(7, Math.round((last - first) / 86400000) + 1);
}

export function periodText() {
  return state.period === "all" ? t("chart.periodAll") : t("chart.periodDays", { days: state.period });
}

export function chartData(spend) {
  const n = spanDays(spend);
  const byDate = Object.fromEntries(spend.days.map(d => [d.date, d]));
  const cursor = new Date(state.data.refreshedAt);
  cursor.setHours(12, 0, 0, 0);
  cursor.setDate(cursor.getDate() - n + 1);
  const keys = [];
  const sums = {};
  for (let i = 0; i < n; i++) {
    const key = dateKey(cursor);
    keys.push(key);
    for (const slice of byDate[key]?.providers || []) sums[slice.provider] = (sums[slice.provider] || 0) + slice.tokens;
    cursor.setDate(cursor.getDate() + 1);
  }
  const labels = Object.fromEntries((spend.providers || []).map(p => [p.provider, p.label]));
  const series = Object.entries(sums).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1])
    .map(([id]) => ({ id, label: labels[id] || FAMILY_LABELS[id] || id }));
  const days = [];
  let total = 0, peak = 0;
  for (const key of keys) {
    const values = series.map(s => {
      const slice = ((byDate[key] || {}).providers || []).find(x => x.provider === s.id);
      return slice ? Math.max(0, slice.tokens) : 0;
    });
    const sum = values.reduce((a, b) => a + b, 0);
    total += sum;
    peak = Math.max(peak, sum);
    days.push({ key, values, total: sum });
  }
  let previous = null;
  if (state.period !== "all") {
    previous = 0;
    cursor.setDate(cursor.getDate() - 2 * n);
    for (let i = 0; i < n; i++) {
      for (const slice of byDate[dateKey(cursor)]?.providers || []) previous += Math.max(0, slice.tokens);
      cursor.setDate(cursor.getDate() + 1);
    }
  }
  return { series, days, total, peak, n, previous };
}

// Un índice compartido para todas las capas: conserva extremos de cada familia y
// de cada frontera apilada por bloque. Los días originales nunca se recortan.
export function chartIndices(days, families, pixels) {
  const count = days.length;
  const budget = Math.max(32, Math.floor(pixels || 800));
  if (!families || count <= budget) return null;
  const features = 2 * families - 1;
  const buckets = Math.max(1, Math.floor((budget - 2) / (2 * features)));
  const kept = new Set([0, count - 1]);
  for (let b = 0; b < buckets; b++) {
    const start = Math.floor(b * count / buckets), end = Math.floor((b + 1) * count / buckets);
    const lo = Array(features).fill(Infinity), hi = Array(features).fill(-Infinity);
    const iLo = Array(features).fill(start), iHi = Array(features).fill(start);
    for (let i = start; i < end; i++) {
      const values = days[i].values;
      let sum = 0;
      for (let j = families - 1; j >= 0; j--) {
        sum += values[j];
        if (values[j] < lo[j]) { lo[j] = values[j]; iLo[j] = i; }
        if (values[j] > hi[j]) { hi[j] = values[j]; iHi[j] = i; }
        if (j === families - 1) continue;  // la primera frontera ya es una familia
        const k = families + j;
        if (sum < lo[k]) { lo[k] = sum; iLo[k] = i; }
        if (sum > hi[k]) { hi[k] = sum; iHi[k] = i; }
      }
    }
    for (const i of iLo) kept.add(i);
    for (const i of iHi) kept.add(i);
  }
  return [...kept].sort((a, b) => a - b);
}

const coord = value => Math.round(value * 100) / 100;
function smooth(points) {
  if (points.length < 2) return "";
  let d = `M${coord(points[0][0])},${coord(points[0][1])}`;
  for (let i = 0; i < points.length - 1; i++) {
    const [x0, y0] = points[i], [x1, y1] = points[i + 1];
    const mx = coord((x0 + x1) / 2);
    d += ` C${mx},${coord(y0)} ${mx},${coord(y1)} ${coord(x1)},${coord(y1)}`;
  }
  return d;
}

export function renderStreak() {
  const streak = state.data.streak || 0;
  const unit = streak === 1 ? t("common.dayOne") : t("common.dayMany");
  byId("streak").innerHTML = t("chart.streak", { count: streak, unit });
}

export function renderImpact() {
  const data = state.data;
  const imp = data.impact;
  if (!imp) { byId("impactBox").hidden = true; return; }
  byId("impactBox").hidden = false;
  byId("impactPeriod").textContent = state.period === "all"
    ? t("impact.allHistory")
    : t("impact.lastDays", { days: state.period });
  const days = (state.chart || chartData(data.spend || { providers: [], days: [] })).days;
  const dayKeys = new Set(days.map(d => d.key));
  const totalTokens = days.reduce((s, d) => s + d.total, 0);
  const waterKey = state.waterScope === "direct" ? "waterDirectMl" : "waterTotalMl";
  const whTotal = days.reduce((s, d) => s + ((imp.byDay?.[d.key]?.wh) || 0), 0);
  const waterTotal = days.reduce((s, d) => s + ((imp.byDay?.[d.key]?.[waterKey]) || 0), 0);
  const whToday = imp.whToday || 0;
  const waterToday = (state.waterScope === "direct" ? imp.waterDirectMlToday : imp.waterTotalMlToday) || 0;
  const whPerM = totalTokens > 0 ? whTotal / (totalTokens / 1e6) : null;
  const waterPerM = totalTokens > 0 ? waterTotal / (totalTokens / 1e6) : null;

  const families = (imp.byFamily || []).map(f => {
    let tokens = 0, wh = 0, water = 0;
    for (const [day, vals] of Object.entries(f.byDay || {})) {
      if (!dayKeys.has(day)) continue;
      tokens += vals[0] || 0;
      wh += vals[1] || 0;
      water += vals[state.waterScope === "direct" ? 2 : 3] || 0;
    }
    return { family: f.family, label: f.label, tokens, wh, water };
  }).filter(f => f.tokens > 0).sort((a, b) => b.wh - a.wh);

  const famBar = families.map(f => `<div style="flex:${Math.max(f.wh, 0.001)};background:${familyColor(f.family)}"></div>`).join("");
  const famRows = families.map(f => {
    const rate = f.tokens > 0 ? formatWh(f.wh / (f.tokens / 1e6)) + "/M" : "—";
    return `<div class="part" title="${esc(f.label)}: ${rate} · ${compact(f.tokens)} tokens">
      <span>${dot(familyColor(f.family))}${esc(f.label)}</span>
      <b>${formatWh(f.wh)} · ${formatWater(f.water)}</b></div>`;
  }).join("") || `<p class="muted">${esc(t("impact.noTokensRecorded"))}</p>`;

  const waterLabel = state.waterScope === "direct" ? t("impact.waterDirectLabel") : t("impact.waterTotalLabel");
  byId("impactGrid").innerHTML = `
    <div class="impact-card">
      <div class="label"><span>${icon("bolt")}${esc(t("impact.elecLabel"))}</span><span class="muted">${esc(t("impact.todayValue", { value: formatWh(whToday) }))}</span></div>
      <div class="big energy">${formatWh(whTotal)}</div>
      <div class="rate">${whPerM !== null ? t("impact.avgPerM", { value: formatWh(whPerM) }) : esc(t("impact.noTokensPeriod"))}</div>
      <div class="equiv">${esc(formatEquivEnergy(whTotal))}</div>
    </div>
    <div class="impact-card">
      <div class="label"><span>${icon("drop")}${esc(waterLabel)}</span><span class="muted">${esc(t("impact.todayValue", { value: formatWater(waterToday) }))}</span></div>
      <div class="big water">${formatWater(waterTotal)}</div>
      <div class="rate">${waterPerM !== null ? t("impact.avgPerM", { value: formatWater(waterPerM) }) : esc(t("impact.noTokensPeriod"))}</div>
      <div class="equiv">${esc(formatEquivWater(waterTotal))}</div>
    </div>
    <div class="impact-card">
      <div class="label"><span>${esc(t("impact.byProvider"))}</span><span class="muted">${compact(totalTokens)} tok</span></div>
      <div class="bar">${famBar}</div>
      <div>${famRows}</div>
      <div class="equiv">${esc(t("impact.kvCacheNote"))}</div>
    </div>`;

  byId("impactRef").innerHTML = (imp.reference || []).map(r => `<tr>
    <td><span class="tool">${dot(familyColor(r.family))}${esc(r.tier)}</span></td>
    <td>${formatWh(r.inWhPerM)}</td><td>${formatWh(r.outWhPerM)}</td><td>${formatWh(r.cacheWhPerM)}</td>
    <td>${state.waterScope === "direct" ? formatWater(r.waterDirectMlPerKwh) : formatWater(r.waterTotalMlPerKwh)}</td>
  </tr>`).join("");
}

export function renderChartTable() {
  const data = state.data;
  const costs = data.cost || {};
  updateText(byId("graphWaterLabel"), state.waterScope === "direct" ? t("chart.waterDirectCol") : t("chart.waterTotalCol"));
  byId("graphRows").innerHTML = state.chart.days.map(d => {
    const impact = data.impact?.byDay?.[d.key];
    const water = state.waterScope === "direct" ? impact?.waterDirectMl : impact?.waterTotalMl;
    const date = chartDateFormat.format(new Date(d.key + "T12:00:00"));
    return `<tr><th scope="row">${esc(date)}</th><td>${integerFormat.format(d.total)}</td><td>${esc(dayCost(costs, d))}</td>
      <td>${impact ? formatWh(impact.wh) : "—"}</td><td>${impact ? formatWater(water) : "—"}</td></tr>`;
  }).join("");
}

export function renderChartValues() {
  const costs = state.data.cost || {};
  const today = state.chart.days.at(-1);
  byId("value").textContent = rangeCost(costs, state.chart.days);
  byId("todayCost").textContent = costText(costs.today ?? (!today.total ? 0 : null), costs.unpricedTokensToday, costs.pricedTokensToday);
  showDay(state.selectedDay ?? state.chart.n - 1, state.selectedDay !== null);
}

export function renderChart() {
  const plot = byId("plot");
  const c = state.chart = chartData(state.data.spend || { providers: [], days: [] });
  const locale = getLocale();
  byId("graphDetails").hidden = !c.peak;
  byId("total").textContent = compact(c.total);
  byId("total").title = c.total.toLocaleString(locale) + " tokens";
  const trend = byId("trend");
  trend.hidden = !(c.previous > 0);
  if (c.previous > 0) {
    const change = (c.total - c.previous) / c.previous * 100;
    const word = state.period === 7 ? t("chart.prevWeek") : t("chart.prevDays", { days: state.period });
    trend.textContent = t("chart.trend", {
      arrow: change >= 0 ? "▲" : "▼",
      pct: integerFormat.format(Math.abs(change)),
      word,
    });
    trend.title = t("chart.trendTitle", { tokens: c.previous.toLocaleString(locale), word });
  }
  byId("legend").innerHTML = c.series.map(s => `<span>${dot(graphColorOf(s.label))}${esc(s.label)}</span>`).join("");
  const today = c.days[c.days.length - 1];
  byId("todayBig").textContent = compact(today.total);
  byId("todayBig").title = today.total.toLocaleString(locale) + " tokens";
  byId("todayBar").innerHTML = c.series.map((s, i) => today.values[i]
    ? `<div style="flex:${today.values[i]};background:${graphColorOf(s.label)}"></div>` : "").join("");
  byId("todayParts").innerHTML = c.series.map((s, i) => `<div class="part">
    <span>${dot(graphColorOf(s.label))}${esc(s.label)}</span><b>${compact(today.values[i])}</b></div>`).join("") ||
    `<p class="muted">${esc(t("chart.noToday"))}</p>`;
  plot.hidden = !c.peak;
  byId("noTokens").hidden = !!c.peak;
  byId("noTokens").textContent = t("chart.noTokens", { period: periodText() });
  if (!c.peak) { lastPlot = null; hideDay(); return; }

  const unit = 10 ** Math.floor(Math.log10(c.peak / 4));
  const max = 4 * Math.ceil(c.peak / (4 * unit)) * unit;
  const x = i => 1000 * i / (c.n - 1);
  const gridColor = css("--chart-grid") || "#363a49";
  let grid = "", axes = "";
  for (let i = 0; i <= 4; i++) {
    grid += `<path d="M0 ${i * 37.5}H1000" stroke="${gridColor}" stroke-dasharray="${i === 4 ? "none" : "4 5"}"/>`;
    axes += `<span class="axis y" style="top:${i * 25}%">${compact(max * (4 - i) / 4)}</span>`;
  }
  for (let n = 0; n <= 6; n++) {
    const i = Math.round(n * (c.n - 1) / 6);
    const date = new Date(c.days[i].key + "T12:00:00");
    const label = n === 6 ? t("common.today") : date.toLocaleDateString(locale,
      c.n > 330 ? { month: "short", year: "2-digit" } : { day: "numeric", month: "short" });
    axes += `<span class="axis x${n % 2 ? " minor" : ""}" style="left:${x(i) / 10}%">${esc(label)}</span>`;
  }
  byId("axes").innerHTML = axes;
  const width = Math.max(1, Math.round(plot.getBoundingClientRect().width) || 800);
  lastPlot = { c, grid, max, width };
  drawLayers(c, grid, max, width);
  plot.setAttribute("aria-valuemax", c.n);
  if (state.selectedDay !== null && state.selectedDay > c.n - 1) state.selectedDay = null;
}

let lastPlot;
function drawLayers(c, grid, max, width) {
  const indices = chartIndices(c.days, c.series.length, width);
  const drawn = indices ? indices.map(i => c.days[i]) : c.days;
  const x = i => 1000 * (indices ? indices[i] : i) / (c.n - 1);
  const y = v => 150 * (1 - v / max);
  const base = drawn.map(() => 0);
  const layers = [];
  for (let si = c.series.length - 1; si >= 0; si--) {
    const color = graphColorOf(c.series[si].label);
    const lower = base.map((v, i) => [x(i), y(v)]);
    drawn.forEach((d, i) => { base[i] += d.values[si]; });
    const upper = smooth(base.map((v, i) => [x(i), y(v)]));
    const area = upper + " L" + smooth(lower.reverse()).slice(1) + " Z";
    layers.push(`<defs><linearGradient id="fill${si}" x2="0" y2="1">
      <stop stop-color="${color}" stop-opacity=".68"/><stop offset="1" stop-color="${color}" stop-opacity=".16"/>
      </linearGradient></defs><path d="${area}" fill="url(#fill${si})"/>
      <path d="${upper}" fill="none" stroke="${color}" stroke-width="2.2" vector-effect="non-scaling-stroke"/>`);
  }
  byId("chart").innerHTML = grid + layers.reverse().join("");
}

export function showDay(index, visible = true) {
  const c = state.chart;
  if (!c?.peak) return;
  const plot = byId("plot");
  const locale = getLocale();
  const i = Math.max(0, Math.min(c.n - 1, index));
  const d = c.days[i];
  const date = chartTipFormat.format(new Date(d.key + "T12:00:00"));
  const value = dayCost(state.data.cost || {}, d);
  const parts = c.series.map((s, j) => ({ label: s.label, tokens: d.values[j].toLocaleString(locale) }));
  const dayImp = state.data.impact?.byDay?.[d.key];
  const dayWater = dayImp ? (state.waterScope === "direct" ? dayImp.waterDirectMl : dayImp.waterTotalMl) : 0;
  const impactLabel = dayImp ? [
    `${t("chart.elecCol")}: ${formatWh(dayImp.wh)}`,
    `${state.waterScope === "direct" ? t("chart.waterDirectCol") : t("chart.waterTotalCol")}: ${formatWater(dayWater)}`,
  ] : [];
  plot.setAttribute("aria-valuenow", i + 1);
  plot.setAttribute("aria-valuetext", [
    date,
    `${d.total.toLocaleString(locale)} tokens`,
    `${t("common.apiValue")}: ${value}`,
    ...impactLabel,
    ...parts.map(p => `${p.label} ${p.tokens}`),
  ].join(", "));
  if (!visible) return;
  state.selectedDay = i;
  const tip = byId("tooltip");
  tip.hidden = byId("cursor").hidden = false;
  tip.innerHTML = `<b>${esc(date)}</b><div>${d.total.toLocaleString(locale)} tokens <span class="money">${esc(value)}</span></div>` +
    parts.map(p => `<div><span>${dot(graphColorOf(p.label))}${esc(p.label)}</span>${p.tokens}</div>`).join("") +
    (dayImp && dayImp.wh > 0 ? `<div class="tip-eco"><span>${esc(t("chart.tipEco"))}</span><span>${formatWh(dayImp.wh)} · ${formatWater(dayWater)}</span></div>` : "");
  const x = i * plot.clientWidth / (c.n - 1);
  byId("cursor").style.left = x + "px";
  tip.style.left = Math.max(0, Math.min(x + 10 + tip.offsetWidth <= plot.clientWidth ? x + 10 : x - tip.offsetWidth - 10,
    plot.clientWidth - tip.offsetWidth)) + "px";
}

export function hideDay() {
  state.selectedDay = null;
  byId("tooltip").hidden = byId("cursor").hidden = true;
}

export function renderPrices(costs) {
  byId("unpriced").textContent = costs.unpricedTokens ? t("footer.unpriced", { tokens: compact(costs.unpricedTokens) }) : "";
  const rate = (costs.usdEur || 0.92).toLocaleString(getLocale(), { maximumFractionDigits: 4 });
  byId("costNote").textContent = t("prices.note", {
    pricesDate: costs.pricesDate || t("prices.noDate"),
    rate,
    fxDate: costs.fxDate || t("prices.savedCopy"),
  }) + (costs.unpricedTokens ? t("prices.excluded", { tokens: compact(costs.unpricedTokens) }) : "");
}

export function initCharts() {
  const plot = byId("plot");
  byId("graphDetails").addEventListener("toggle", e => {
    if (e.currentTarget.open && state.view === "resumen") hooks.renderView();
  });
  for (const event of ["pointermove", "pointerdown"]) {
    plot.addEventListener(event, e => {
      const rect = plot.getBoundingClientRect();
      const day = Math.round((e.clientX - rect.left) / rect.width * ((state.chart?.n || 2) - 1));
      if (day !== state.selectedDay) showDay(day);
    });
  }
  plot.addEventListener("pointerleave", e => { if (e.pointerType !== "touch") hideDay(); });
  document.addEventListener("pointerdown", e => { if (!plot.contains(e.target)) hideDay(); });
  plot.addEventListener("focus", () => showDay(state.selectedDay ?? (state.chart?.n || 1) - 1));
  plot.addEventListener("blur", hideDay);
  window.addEventListener("resize", hideDay);
  // Solo recalcula la geometría cuando cambia la anchura visible de una serie
  // larga. No reconstruye la tabla accesible, los totales ni el modelo de días.
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(entries => {
    const width = Math.round(entries[0].contentRect.width);
    if (!lastPlot || !width || width === lastPlot.width || !state.panelActive ||
        document.hidden || state.view !== "resumen" || lastPlot.c !== state.chart) return;
    if (lastPlot.c.n > Math.min(width, lastPlot.width)) drawLayers(lastPlot.c, lastPlot.grid, lastPlot.max, width);
    lastPlot.width = width;
  }).observe(plot);
  plot.addEventListener("keydown", e => {
    const last = (state.chart?.n || 1) - 1;
    const i = state.selectedDay ?? last;
    const keys = { ArrowLeft: i - 1, ArrowDown: i - 1, ArrowRight: i + 1, ArrowUp: i + 1, Home: 0, End: last };
    if (e.key === "Escape") hideDay();
    if (Number.isInteger(keys[e.key])) { e.preventDefault(); showDay(keys[e.key]); }
  });
  document.querySelectorAll("[data-days]").forEach(b => b.addEventListener("click", () => {
    state.periodChosen = true;
    state.period = b.dataset.days === "all" ? "all" : Number(b.dataset.days);
    state.selectedDay = null;
    savePref("period", String(state.period)).catch(() => {});
    markButtons("days", state.period);
    hideDay();
    hooks.renderView();
  }));
  document.querySelectorAll("[data-water]").forEach(b => b.addEventListener("click", () => {
    state.waterChosen = true;
    state.waterScope = b.dataset.water === "direct" ? "direct" : "total";
    savePref("waterScope", state.waterScope).catch(() => {});
    try { localStorage.setItem("aiusage.waterScope", state.waterScope); } catch { /* Preferencia solo para esta ventana. */ }
    markButtons("water", state.waterScope);
    hideDay();
    hooks.renderView();
  }));
}
