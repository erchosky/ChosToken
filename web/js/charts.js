// Gráfico de consumo de tokens, actividad de hoy, racha, precios y huella ambiental.
import {
  t,
  integerFormat,
  chartDateFormat,
  chartTipFormat,
  axisDayFormat,
  formatShortDate,
  localDate,
  localNumber,
} from "./i18n.js";
import { savePref } from "./api.js";
import { notify } from "./feedback.js";
import { canMove, play, tween } from "./motion.js";
import { dateKeysBetween, openDayDetail } from "./day-detail.js";
import {
  state,
  hooks,
  byId,
  esc,
  updateText,
  markButtons,
  css,
  graphColorOf,
  toolColor,
  localizeServerName,
  renderFocusedMarkup,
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
  currencyRate,
} from "./state.js";

const FAMILY_LABELS = { anthropic: "Claude", openai: "Codex", gemini: "Gemini" };
const FAMILY_ORDER = { anthropic: 0, openai: 1, gemini: 2 };
const TOOL_ORDER = ["Claude", "Codex", "Antigravity", "Gemini"];

export function spanDays(spend) {
  if (state.period === "custom" && state.customRange?.from && state.customRange?.to) {
    return Math.max(1, dateKeysBetween(state.customRange.from, state.customRange.to).length);
  }
  if (state.period !== "all") return state.period;
  const first = spend.days.length ? new Date(spend.days[0].date + "T12:00:00") : null;
  if (!first) return 7;
  const last = new Date(state.data.refreshedAt);
  last.setHours(12, 0, 0, 0);
  return Math.max(7, Math.round((last - first) / 86400000) + 1);
}

export function periodText() {
  if (state.period === "custom" && state.customRange?.from && state.customRange?.to) {
    return t("chart.customLabel", { from: formatShortDate(state.customRange.from), to: formatShortDate(state.customRange.to) });
  }
  return state.period === "all" ? t("chart.periodAll") : t("chart.periodDays", { days: state.period });
}

// Una serie por cuenta si el motor da su detalle; si no, una por familia.
function chartSeries(spend, byDate, keys) {
  const sums = new Map();
  const add = (id, tokens) => { if (tokens > 0) sums.set(id, (sums.get(id) || 0) + tokens); };
  const byTool = spend.tools && Object.keys(spend.tools).length ? spend.tools : null;
  for (const key of keys) {
    if (byTool) for (const [tool, days] of Object.entries(byTool)) add(tool, days[key]?.[0]);
    else for (const slice of byDate[key]?.providers || []) add(slice.provider, slice.tokens);
  }
  const labels = Object.fromEntries((spend.providers || []).map(p => [p.provider, p.label]));
  const order = id => byTool ? TOOL_ORDER.findIndex(name => id.startsWith(name)) : FAMILY_ORDER[id] ?? 9;
  return [...sums].map(([id, tokens]) => {
    const label = byTool ? localizeServerName(id) : labels[id] || FAMILY_LABELS[id] || id;
    return { id, label, tokens, color: byTool ? toolColor(id) : graphColorOf(label),
      on: key => byTool ? Math.max(0, byTool[id][key]?.[0] || 0)
        : Math.max(0, (byDate[key]?.providers || []).find(x => x.provider === id)?.tokens || 0) };
  }).sort((a, b) => order(a.id) - order(b.id) || b.tokens - a.tokens);
}

export function chartData(spend) {
  const byDate = Object.fromEntries(spend.days.map(d => [d.date, d]));
  let keys = [];
  if (state.period === "custom" && state.customRange?.from && state.customRange?.to) {
    keys = dateKeysBetween(state.customRange.from, state.customRange.to);
  }
  if (!keys.length) {
    const n = spanDays(spend);
    const cursor = new Date(state.data.refreshedAt);
    cursor.setHours(12, 0, 0, 0);
    cursor.setDate(cursor.getDate() - n + 1);
    for (let i = 0; i < n; i++) {
      keys.push(dateKey(cursor));
      cursor.setDate(cursor.getDate() + 1);
    }
  }
  const n = keys.length;
  const all = chartSeries(spend, byDate, keys);
  const shown = all.filter(s => !state.hiddenSeries.has(s.id));
  const series = shown.length ? shown : all;  // apagadas todas, no quedaría nada que mirar
  const filtered = series.length < all.length;
  const days = [];
  let total = 0, peak = 0;
  for (const key of keys) {
    const values = series.map(s => s.on(key));
    const sum = values.reduce((a, b) => a + b, 0);
    total += sum;
    peak = Math.max(peak, sum);
    days.push({ key, values, total: sum, everyone: filtered ? all.reduce((acc, s) => acc + s.on(key), 0) : sum });
  }
  // Los periodos de antes pueden tener cuentas que ya no salen en este: sin filtro cuentan todas.
  const tokensOn = key => filtered ? series.reduce((acc, s) => acc + s.on(key), 0)
    : (byDate[key]?.providers || []).reduce((acc, slice) => acc + Math.max(0, slice.tokens), 0);
  let previous = null;
  let compareTotal = null;
  if (state.period === "custom" && state.compareRange?.from && state.compareRange?.to) {
    compareTotal = dateKeysBetween(state.compareRange.from, state.compareRange.to).reduce((acc, key) => acc + tokensOn(key), 0);
  } else if (state.period !== "all" && state.period !== "custom") {
    previous = 0;
    const cursor = new Date(keys[0] + "T12:00:00");
    cursor.setDate(cursor.getDate() - n);
    for (let i = 0; i < n; i++) {
      previous += tokensOn(dateKey(cursor));
      cursor.setDate(cursor.getDate() + 1);
    }
  }
  return { series, all, filtered, days, total, peak, n, previous, compareTotal };
}

// Con cuentas apagadas, el valor de API y la huella del gráfico son también solo los de las que se ven.
function chartCosts() {
  const c = state.chart, tools = state.data.spend?.tools;
  if (!c?.filtered || !tools) return state.data.cost || {};
  const costs = { byDay: {}, coverageByDay: {}, cost30: 0, pricedTokens: 0, unpricedTokens: 0 };
  for (const { key } of c.days) {
    for (const { id } of c.series) {
      const v = tools[id]?.[key];
      if (!v) continue;
      const day = costs.coverageByDay[key] ||= { pricedTokens: 0, unpricedTokens: 0 };
      day.pricedTokens += v[0] - v[2];
      day.unpricedTokens += v[2];
      costs.byDay[key] = (costs.byDay[key] || 0) + v[1];
      costs.cost30 += v[1];
      costs.pricedTokens += v[0] - v[2];
      costs.unpricedTokens += v[2];
    }
  }
  return costs;
}

function dayImpact(key) {
  const c = state.chart, tools = state.data.spend?.tools;
  if (!c?.filtered || !tools) return state.data.impact?.byDay?.[key];
  const parts = c.series.map(s => tools[s.id]?.[key]).filter(Boolean);
  if (!parts.length) return undefined;
  const sum = i => parts.reduce((acc, v) => acc + v[i], 0);
  return { wh: sum(3), waterDirectMl: sum(4), waterTotalMl: sum(5) };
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
// Rectas entre días: una curva suave dibujaba subidas y mesetas que no existieron.
const line = points => points.length < 2 ? "" : "M" + points.map(([x, y]) => `${coord(x)},${coord(y)}`).join(" L");

export function renderStreak() {
  const streak = state.data.streak || 0;
  const box = byId("streak")?.closest(".streak");
  if (box) box.classList.toggle("is-zero", streak === 0);
  if (streak === 0) {
    byId("streak").textContent = t("chart.streakStart");
    return;
  }
  const unit = streak === 1 ? t("common.dayOne") : t("common.dayMany");
  byId("streak").innerHTML = t("chart.streak", { count: streak, unit });
}

let lastImpactRefKey = null;
let lastImpactRefObj = null;
export function renderImpactRef(imp = state.data?.impact) {
  const refBody = byId("impactRef");
  if (!refBody || !imp) return;
  const key = state.waterScope + ":" + (imp.reference?.length || 0);
  if (lastImpactRefKey === key && imp.reference === lastImpactRefObj) return;
  lastImpactRefObj = imp.reference;
  lastImpactRefKey = key;
  refBody.innerHTML = (imp.reference || []).map(r => `<tr>
    <td><span class="tool">${dot(familyColor(r.family))}${esc(r.tier)}</span></td>
    <td>${formatWh(r.inWhPerM)}</td><td>${formatWh(r.outWhPerM)}</td><td>${formatWh(r.cacheWhPerM)}</td>
    <td>${state.waterScope === "direct" ? formatWater(r.waterDirectMlPerKwh) : formatWater(r.waterTotalMlPerKwh)}</td>
  </tr>`).join("");
}

export function renderImpact() {
  const data = state.data;
  const imp = data.impact;
  if (!imp) { byId("impactBox").hidden = true; return; }
  byId("impactBox").hidden = false;
  byId("impactPeriod").textContent = state.period === "custom"
    ? periodText()
    : state.period === "all"
      ? t("impact.allHistory")
      : t("impact.lastDays", { days: state.period });
  const days = (state.chart || chartData(data.spend || { providers: [], days: [] })).days;
  const dayKeys = new Set(days.map(d => d.key));
  const totalTokens = days.reduce((s, d) => s + d.everyone, 0);  // la huella es de todas las cuentas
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
  }).filter(f => f.tokens > 0)
    .sort((a, b) => (FAMILY_ORDER[a.family] ?? 9) - (FAMILY_ORDER[b.family] ?? 9) || b.wh - a.wh);

  const famBar = families.map(f => `<div style="flex:${Math.max(f.wh, 0.001)};background:${familyColor(f.family)}"></div>`).join("");
  const famRows = families.map(f => {
    const rate = f.tokens > 0 ? formatWh(f.wh / (f.tokens / 1e6)) + "/M" : "—";
    return `<div class="part" title="${esc(f.label)}: ${rate} · ${compact(f.tokens)} tokens">
      <span>${dot(familyColor(f.family))}${esc(f.label)}</span>
      <b>${formatWh(f.wh)} · ${formatWater(f.water)}</b></div>`;
  }).join("") || `<p class="muted">${esc(t("impact.noTokensRecorded"))}</p>`;

  const waterTitle = state.waterScope === "direct" ? t("impact.waterDirectShort") : t("impact.waterTotalShort");
  const waterTip = state.waterScope === "direct" ? t("impact.waterDirectLabel") : t("impact.waterTotalLabel");
  byId("impactGrid").innerHTML = `
    <div class="impact-card">
      <div class="label"><span>${icon("bolt")}${esc(t("impact.elecShort"))}</span><span class="muted impact-today">${esc(t("impact.todayValue", { value: formatWh(whToday) }))}</span></div>
      <div class="big energy">${formatWh(whTotal)}</div>
      <div class="rate">${whPerM !== null ? t("impact.avgPerM", { value: formatWh(whPerM) }) : esc(t("impact.noTokensPeriod"))}</div>
      <div class="equiv">${esc(formatEquivEnergy(whTotal))}</div>
    </div>
    <div class="impact-card">
      <div class="label" title="${esc(waterTip)}"><span>${icon("drop")}${esc(waterTitle)}</span><span class="muted impact-today">${esc(t("impact.todayValue", { value: formatWater(waterToday) }))}</span></div>
      <div class="big water">${formatWater(waterTotal)}</div>
      <div class="rate">${waterPerM !== null ? t("impact.avgPerM", { value: formatWater(waterPerM) }) : esc(t("impact.noTokensPeriod"))}</div>
      <div class="equiv">${esc(formatEquivWater(waterTotal))}</div>
    </div>
    <div class="impact-card">
      <div class="label"><span>${esc(t("impact.byProvider"))}</span><span class="muted impact-today">${compact(totalTokens)} tok</span></div>
      <div class="bar">${famBar}</div>
      <div>${famRows}</div>
      <div class="equiv">${esc(t("impact.kvCacheNote"))}</div>
    </div>`;

  if (byId("impactHelp")?.open) renderImpactRef(imp);
}

export function renderChartTable() {
  const costs = chartCosts();
  updateText(byId("graphWaterLabel"), state.waterScope === "direct" ? t("chart.waterDirectCol") : t("chart.waterTotalCol"));
  byId("graphRows").innerHTML = state.chart.days.map(d => {
    const impact = dayImpact(d.key);
    const water = state.waterScope === "direct" ? impact?.waterDirectMl : impact?.waterTotalMl;
    const date = chartDateFormat.format(new Date(d.key + "T12:00:00"));
    return `<tr><th scope="row">${esc(date)}</th><td>${integerFormat.format(d.total)}</td><td class="money">${esc(dayCost(costs, d))}</td>
      <td>${impact ? formatWh(impact.wh) : "—"}</td><td>${impact ? formatWater(water) : "—"}</td></tr>`;
  }).join("");
}

// «Actividad de hoy» es siempre hoy: con un rango propio que acaba antes, el último día del gráfico
// no es hoy (antes enseñaba sus tokens junto al coste real de hoy).
export function todayActivity(spend) {
  const key = dateKey(new Date(state.data?.refreshedAt || Date.now()));
  const entry = (spend?.days || []).find(d => d.date === key);
  const labels = Object.fromEntries((spend?.providers || []).map(p => [p.provider, p.label]));
  const parts = (entry?.providers || [])
    .filter(p => p.tokens > 0)
    .sort((a, b) => (FAMILY_ORDER[a.provider] ?? 9) - (FAMILY_ORDER[b.provider] ?? 9) || b.tokens - a.tokens);
  return {
    key,
    series: parts.map(p => ({ id: p.provider, label: labels[p.provider] || FAMILY_LABELS[p.provider] || p.provider })),
    values: parts.map(p => p.tokens),
    total: parts.reduce((sum, p) => sum + p.tokens, 0),
  };
}

export function renderChartValues() {
  const costs = state.data.cost || {};
  const today = todayActivity(state.data.spend);
  byId("value").textContent = rangeCost(chartCosts(), state.chart.days);
  byId("todayCost").textContent = costText(costs.today ?? (!today.total ? 0 : null), costs.unpricedTokensToday, costs.pricedTokensToday);
  showDay(state.selectedDay ?? state.chart.n - 1, state.selectedDay !== null);
}

export function renderChart() {
  const plot = byId("plot");
  const c = state.chart = chartData(state.data.spend || { providers: [], days: [] });
  byId("graphDetails").hidden = !c.peak;
  byId("chartModes").hidden = !c.peak;
  byId("total").textContent = compact(c.total);
  byId("total").title = localNumber(c.total) + " tokens";
  const trend = byId("trend");
  if (state.period === "custom" && typeof c.compareTotal === "number") {
    trend.hidden = false;
    const diff = c.compareTotal > 0 ? ((c.total - c.compareTotal) / c.compareTotal) * 100 : null;
    trend.textContent = t("chart.compareDelta", {
      a: compact(c.total),
      b: compact(c.compareTotal),
      arrow: diff === null ? "·" : diff >= 0 ? "▲" : "▼",
      pct: diff === null ? "—" : integerFormat.format(Math.abs(diff)) + " %",
    });
    trend.title = "";
  } else {
    trend.hidden = !(c.previous > 0);
    if (c.previous > 0) {
      const change = (c.total - c.previous) / c.previous * 100;
      const word = state.period === 7 ? t("chart.prevWeek") : t("chart.prevDays", { days: state.period });
      trend.textContent = t("chart.trend", {
        arrow: change >= 0 ? "▲" : "▼",
        pct: integerFormat.format(Math.abs(change)),
        word,
      });
      trend.title = t("chart.trendTitle", { tokens: localNumber(c.previous), word });
    }
  }
  const visible = new Set(c.series.map(s => s.id));
  // Cada cuenta se enciende y apaga: sin la que domina, el eje se ajusta y las demás dejan de ser una línea en el cero.
  renderFocusedMarkup(byId("legend"), c.all.length < 2
    ? c.all.map(s => `<span>${dot(s.color)}<span class="acct-mask">${esc(s.label)}</span></span>`).join("")
    : c.all.map(s => `<button type="button" data-series="${esc(s.id)}" aria-pressed="${visible.has(s.id)}" title="${esc(t("chart.toggleSeries"))}">${dot(s.color)}<span class="acct-mask">${esc(s.label)}</span><small>${compact(s.tokens)}</small></button>`).join("")
      + (c.filtered ? `<button type="button" class="link" data-series="">${esc(t("chart.showAllSeries"))}</button>` : ""), "data-series", plot);
  const today = todayActivity(state.data.spend);
  byId("todayBig").textContent = compact(today.total);
  byId("todayBig").title = localNumber(today.total) + " tokens";
  byId("todayBar").innerHTML = today.series.map((s, i) => today.values[i]
    ? `<div style="flex:${today.values[i]};background:${graphColorOf(s.label)}"></div>` : "").join("");
  const share = value => localNumber(value, { style: "percent", maximumFractionDigits: 1 });
  const shareText = value => value > 0 && value / today.total < .001 ? "&lt;" + share(.001) : share(value / today.total);
  byId("todayBar").hidden = !today.total;
  byId("todayParts").innerHTML = today.total ? today.series.map((s, i) => `<div class="part">
    <span>${dot(graphColorOf(s.label))}${esc(s.label)}</span>
    <b>${compact(today.values[i])}</b><small>${shareText(today.values[i])}</small></div>`).join("") :
    `<p class="muted">${esc(t("chart.noToday"))}</p>`;
  plot.hidden = !c.peak;
  byId("noTokens").hidden = !!c.peak;
  markButtons("chartmode", inBars(c.n) ? "bars" : "area");
  byId("noTokens").textContent = t("chart.noTokens", { period: periodText() });
  if (!c.peak) { lastPlot = null; hideDay(); return; }

  const unit = 10 ** Math.floor(Math.log10(c.peak / 4));
  const max = 4 * Math.ceil(c.peak / (4 * unit)) * unit;
  const x = i => 1000 * dayPosition(i, c.n);
  plot.classList.toggle("wide-axis", compact(max).length > 6);
  const gridColor = css("--chart-grid") || "#363a49";
  let grid = "", axes = "";
  for (let i = 0; i <= 4; i++) {
    grid += `<path d="M0 ${i * 37.5}H1000" stroke="${gridColor}" stroke-dasharray="${i === 4 ? "none" : "4 5"}"/>`;
    axes += `<span class="axis y" style="top:${i * 25}%">${compact(max * (4 - i) / 4)}</span>`;
  }
  const todayKey = dateKey(new Date(state.data.refreshedAt));
  const labelled = new Set();
  for (let n = 0; n <= 6; n++) {
    const i = Math.round(n * (c.n - 1) / 6);
    if (labelled.has(i)) continue;  // con menos de 7 días no se repite la misma etiqueta
    labelled.add(i);
    const date = new Date(c.days[i].key + "T12:00:00");
    // «Hoy» solo si ese día es hoy: un rango propio puede terminar antes.
    const label = n === 6 && c.days[i].key === todayKey ? t("common.today") : c.n > 330
      ? localDate(date, { month: "short", year: "2-digit" }) : axisDayFormat.format(date);
    axes += `<span class="axis x${n % 2 ? " minor" : ""}" data-index="${i}" style="left:${x(i) / 10}%">${esc(label)}</span>`;
  }
  byId("axes").innerHTML = axes;
  // El ancho ya lo sabe el ResizeObserver: medirlo aquí obligaba a maquetar toda la página en cada clic.
  const width = plotWidth || Math.max(1, Math.round(plot.getBoundingClientRect().width) || 800);
  const before = lastPlot, motion = nextMotion;
  nextMotion = "";
  lastPlot = { c, grid, max, width };
  if (motion === "series" && before && canMove() && sameDays(before.c, c)) moveSeries(before, lastPlot);
  else {
    drawLayers(c, grid, max, width);
    if (motion) growLayers();
  }
  plot.setAttribute("aria-valuemax", c.n);
  if (state.selectedDay !== null && state.selectedDay > c.n - 1) state.selectedDay = null;
}

// En barras los extremos del eje son los bordes de los días, en áreas son sus centros.
// Con un solo día (rango propio de un día) i / (n - 1) daba NaN y el gráfico salía vacío.
// Hasta un mes cada día se lee por separado y van barras; con más días importa la forma y van áreas.
const BARS_UP_TO = 31;
export const inBars = n => n <= 1 || (state.chartMode === "auto" ? n <= BARS_UP_TO : state.chartMode === "bars");
const dayPosition = (i, n) => inBars(n) ? (i + .5) / Math.max(1, n) : i / (n - 1);
let lastPlot;
let plotWidth = 0;

// Solo se mueve lo que se pide: abrir la vista, cambiar de periodo, de forma o de cuentas. Una lectura nueva no anima nada.
let nextMotion = "open";
let stopSeries = () => {};
const growLayers = () => play(byId("chart").querySelector(".layers"), { transform: ["scaleY(0)", "scaleY(1)"] });
const sameDays = (a, b) => a.n === b.n && a.n <= 400 && a.days[0].key === b.days[0].key;

// Al encender o apagar una cuenta, las demás suben o bajan hasta su sitio en el eje nuevo en vez de saltar.
function moveSeries(from, to) {
  const series = to.c.all.filter(s => [from, to].some(p => p.c.series.some(x => x.id === s.id)));
  const values = ({ c }) => {
    const at = series.map(s => c.series.findIndex(x => x.id === s.id));
    return c.days.map(d => at.map(i => i < 0 ? 0 : d.values[i]));
  };
  const a = values(from), b = values(to);
  stopSeries();
  stopSeries = tween(part => {
    if (part >= 1) { drawLayers(to.c, to.grid, to.max, to.width); return; }
    const days = a.map((row, i) => ({ values: row.map((v, j) => v + (b[i][j] - v) * part) }));
    paintLayers({ n: to.c.n, series, days }, to.grid, from.max + (to.max - from.max) * part, to.width);
  });
}

function drawLayers(...args) {
  stopSeries();
  paintLayers(...args);
}

function paintLayers(c, grid, max, width) {
  const indices = chartIndices(c.days, c.series.length, width);
  const drawn = indices ? indices.map(i => c.days[i]) : c.days;
  const x = i => 1000 * dayPosition(indices ? indices[i] : i, c.n);
  const y = v => 150 * (1 - v / max);
  const base = drawn.map(() => 0);
  const layers = [];
  for (let si = c.series.length - 1; si >= 0; si--) {
    const color = c.series[si].color;
    if (inBars(c.n)) {  // un solo día no da para un área: se dibuja su barra
      // Un único trazado por proveedor, incluso con varios años de historial.
      const half = Math.min(26, 390 / c.n);
      const path = drawn.map((d, i) => {
        if (!d.values[si]) return "";
        const bottom = y(base[i]);
        base[i] += d.values[si];
        return `M${coord(x(i) - half)} ${coord(bottom)}V${coord(y(base[i]))}H${coord(x(i) + half)}V${coord(bottom)}Z`;
      }).join("");
      layers.push(`<path fill="${color}" d="${path}"/>`);
      continue;
    }
    const lower = base.map((v, i) => [x(i), y(v)]);
    drawn.forEach((d, i) => { base[i] += d.values[si]; });
    const upper = line(base.map((v, i) => [x(i), y(v)]));
    const area = upper + " L" + line(lower.reverse()).slice(1) + " Z";
    layers.push(`<defs><linearGradient id="fill${si}" x2="0" y2="1">
      <stop stop-color="${color}" stop-opacity=".54"/><stop offset="1" stop-color="${color}" stop-opacity=".09"/>
      </linearGradient></defs><path d="${area}" fill="url(#fill${si})"/>
      <path d="${upper}" fill="none" stroke="${color}" stroke-width="2.2" vector-effect="non-scaling-stroke"/>`);
  }
  byId("chart").innerHTML = `${grid}<g class="layers">${layers.reverse().join("")}</g>`;
}

export function showDay(index, visible = true) {
  const c = state.chart;
  if (!c?.peak) return;
  const plot = byId("plot");
  const i = Math.max(0, Math.min(c.n - 1, index));
  const d = c.days[i];
  const date = chartTipFormat.format(new Date(d.key + "T12:00:00"));
  const value = dayCost(chartCosts(), d);
  const parts = c.series.map((s, j) => ({ label: s.label, color: s.color, tokens: localNumber(d.values[j]) }));
  const dayImp = dayImpact(d.key);
  const dayWater = dayImp ? (state.waterScope === "direct" ? dayImp.waterDirectMl : dayImp.waterTotalMl) : 0;
  const impactLabel = dayImp ? [
    `${t("chart.elecCol")}: ${formatWh(dayImp.wh)}`,
    `${state.waterScope === "direct" ? t("chart.waterDirectCol") : t("chart.waterTotalCol")}: ${formatWater(dayWater)}`,
  ] : [];
  plot.setAttribute("aria-valuenow", i + 1);
  plot.setAttribute("aria-valuetext", [
    date,
    `${localNumber(d.total)} tokens`,
    `${t("common.apiValue")}: ${value}`,
    ...impactLabel,
    ...parts.map(p => `${p.label} ${p.tokens}`),
  ].join(", "));
  if (!visible) return;
  state.selectedDay = i;
  const tip = byId("tooltip");
  tip.hidden = byId("cursor").hidden = false;
  tip.innerHTML = `<b>${esc(date)}</b><div>${localNumber(d.total)} tokens <span class="money">${esc(value)}</span></div>` +
    parts.map(p => `<div><span>${dot(p.color)}<span class="acct-mask">${esc(p.label)}</span></span>${p.tokens}</div>`).join("") +
    (dayImp && dayImp.wh > 0 ? `<div class="tip-eco"><span>${esc(t("chart.tipEco"))}</span><span>${formatWh(dayImp.wh)} · ${formatWater(dayWater)}</span></div>` : "") +
    (d.total ? `<div class="tip-hint">${esc(t("chart.dayHint"))}</div>` : "");
  const plotWidth = plot.clientWidth;
  const x = dayPosition(i, c.n) * plotWidth;
  const cursor = byId("cursor");
  cursor.style.left = x + "px";
  if (lastPlot) cursor.style.setProperty("--point", (1 - d.total / lastPlot.max) * 100 + "%");
  const tipWidth = tip.offsetWidth;
  tip.style.left = Math.max(0, Math.min(x + 10 + tipWidth <= plotWidth ? x + 10 : x - tipWidth - 10,
    plotWidth - tipWidth)) + "px";
}

export function hideDay() {
  state.selectedDay = null;
  byId("tooltip").hidden = byId("cursor").hidden = true;
}

export function renderPrices(costs) {
  byId("unpriced").textContent = costs.unpricedTokens ? t("footer.unpriced", { tokens: compact(costs.unpricedTokens) }) : "";
  const rate = localNumber(costs.usdEur || 0.92, { maximumFractionDigits: 4 });
  byId("costNote").textContent = t("prices.note", {
    pricesDate: costs.pricesDate || t("prices.noDate"),
    rate,
    fxDate: costs.fxDate || t("prices.savedCopy"),
  }) + (costs.unpricedTokens ? t("prices.excluded", { tokens: compact(costs.unpricedTokens) }) : "");
}

export function initCharts() {
  const plot = byId("plot");
  byId("chartModes").addEventListener("click", event => {
    const mode = event.target.closest("[data-chartmode]")?.dataset.chartmode;
    if (!mode || !lastPlot || (inBars(lastPlot.c.n) ? "bars" : "area") === mode) return;
    state.chartMode = mode;
    state.chartModeChosen = true;
    savePref("chartMode", mode);
    markButtons("chartmode", mode);
    hideDay();
    const { c, grid, max, width } = lastPlot;
    byId("axes").querySelectorAll(".axis.x").forEach(label => {
      label.style.left = 100 * dayPosition(Number(label.dataset.index), c.n) + "%";
    });
    drawLayers(c, grid, max, width);
    growLayers();
  });
  byId("legend").addEventListener("click", event => {
    const id = event.target.closest("[data-series]")?.dataset.series;
    if (id === undefined || !state.chart) return;
    const hidden = state.hiddenSeries;
    if (!id) hidden.clear();
    else if (!hidden.delete(id)) hidden.add(id);
    // Apagar la última vuelve a encenderlas todas.
    if (state.chart.all.every(s => hidden.has(s.id))) hidden.clear();
    nextMotion = "series";
    hideDay();
    hooks.renderView();
  });
  byId("graphDetails").addEventListener("toggle", e => {
    if (e.currentTarget.open && state.view === "resumen") hooks.renderView();
  });
  document.querySelectorAll('[data-dialog="impactHelp"]').forEach(btn => {
    btn.addEventListener("click", () => renderImpactRef());
  });
  // Pulsar un día abre sus proyectos, modelos y sesiones. Con el dedo, el primer toque enseña sus cifras y el
  // segundo sobre el mismo día lo abre: si no, no habría forma de leerlas.
  let touched = null, openOnClick = false;
  const openSelected = () => {
    const day = state.chart?.days[state.selectedDay ?? state.chart.n - 1];
    if (day?.total && openDayDetail(day.key, plot)) hideDay();
  };
  plot.addEventListener("pointerdown", e => { touched = e.pointerType === "touch" ? state.selectedDay : null; });
  for (const event of ["pointermove", "pointerdown"]) {
    plot.addEventListener(event, e => {
      if (!state.chart) return;
      const rect = plot.getBoundingClientRect();
      if (!rect.width) return;
      const fraction = (e.clientX - rect.left) / rect.width;
      const n = state.chart.n;
      const rawDay = inBars(n) ? Math.floor(fraction * n) : Math.round(fraction * (n - 1));
      const day = Math.max(0, Math.min(n - 1, rawDay));
      if (day !== state.selectedDay) showDay(day);
    });
  }
  plot.addEventListener("pointerdown", e => {
    openOnClick = e.button === 0 && (e.pointerType !== "touch" || touched === state.selectedDay);
  });
  plot.addEventListener("click", () => { if (openOnClick) openSelected(); });
  plot.addEventListener("pointerleave", e => { if (e.pointerType !== "touch") hideDay(); });
  document.addEventListener("pointerdown", e => { if (!plot.contains(e.target)) hideDay(); });
  plot.addEventListener("focus", () => showDay(state.selectedDay ?? (state.chart?.n || 1) - 1));
  plot.addEventListener("blur", hideDay);
  window.addEventListener("resize", hideDay);
  // Solo recalcula la geometría cuando cambia la anchura visible de una serie
  // larga. No reconstruye la tabla accesible, los totales ni el modelo de días.
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(entries => {
    const width = Math.round(entries[0].contentRect.width);
    if (width) plotWidth = width;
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
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openSelected(); }
    if (Number.isInteger(keys[e.key])) { e.preventDefault(); showDay(keys[e.key]); }
  });
  document.querySelectorAll("[data-days]").forEach(b => b.addEventListener("click", () => {
    const val = b.dataset.days;
    const rangeBar = byId("chartRangeBar");
    if (val === "custom") {
      if (rangeBar) {
        rangeBar.hidden = !rangeBar.hidden;
        if (!rangeBar.hidden) {
          const todayIso = dateKey(new Date(state.data?.refreshedAt || Date.now()));
          const startD = new Date(todayIso + "T12:00:00");
          startD.setDate(startD.getDate() - 14);
          if (!byId("rangeFrom").value) byId("rangeFrom").value = state.customRange?.from || dateKey(startD);
          if (!byId("rangeTo").value) byId("rangeTo").value = state.customRange?.to || todayIso;
        }
      }
      return;
    }
    if (rangeBar) rangeBar.hidden = true;
    state.periodChosen = true;
    state.period = val === "all" ? "all" : Number(val);
    nextMotion = "period";
    state.customRange = null;
    state.compareRange = null;
    state.selectedDay = null;
    savePref("period", String(state.period));
    markButtons("days", state.period);
    hideDay();
    hooks.renderView();
  }));
  byId("rangeCompareToggle")?.addEventListener("change", e => {
    const cmpFields = byId("rangeCompareFields");
    if (cmpFields) cmpFields.hidden = !e.currentTarget.checked;
  });
  byId("rangeApply")?.addEventListener("click", () => {
    const from = byId("rangeFrom")?.value;
    const to = byId("rangeTo")?.value;
    const cmpWanted = byId("rangeCompareToggle")?.checked;
    if (!from || !to || (cmpWanted && (!byId("compareFrom")?.value || !byId("compareTo")?.value))) {
      notify("chart.rangeIncomplete", true);
      return;
    }
    state.periodChosen = true;
    state.period = "custom";
    nextMotion = "period";
    state.customRange = from <= to ? { from, to } : { from: to, to: from };
    const cmpOn = byId("rangeCompareToggle")?.checked;
    const cFrom = byId("compareFrom")?.value;
    const cTo = byId("compareTo")?.value;
    state.compareRange = cmpOn && cFrom && cTo ? (cFrom <= cTo ? { from: cFrom, to: cTo } : { from: cTo, to: cFrom }) : null;
    state.selectedDay = null;
    markButtons("days", "custom");
    hideDay();
    hooks.renderView();
  });
  document.querySelectorAll("[data-water]").forEach(b => b.addEventListener("click", () => {
    state.waterChosen = true;
    state.waterScope = b.dataset.water === "direct" ? "direct" : "total";
    savePref("waterScope", state.waterScope);
    try { localStorage.setItem("aiusage.waterScope", state.waterScope); } catch { /* Preferencia solo para esta ventana. */ }
    markButtons("water", state.waterScope);
    hideDay();
    hooks.renderView();
  }));
}
