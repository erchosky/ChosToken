import { esc, icon } from "./presentation.js";
export { esc, icon, paths, duration } from "./presentation.js";
// Estado compartido, utilidades de DOM, iconos SVG, colores del tema y formateadores.
import {
  t,
  getLang,
  getLocale,
  integerFormat,
  decimalFormat,
  decimal2Format,
  shortDateFormat,
  formatCurrencyValue,
} from "./i18n.js";

export const byId = id => document.getElementById(id);


export function updateText(el, value) {
  if (!el) return;
  const text = String(value);
  if (el.textContent !== text) el.textContent = text;
}

export function markButtons(key, value) {
  const attr = `data-${key}`;
  document.querySelectorAll(`[${attr}]`).forEach(b => b.setAttribute("aria-pressed", String(b.getAttribute(attr) === String(value))));
}

// Estado global de la interfaz (compartido entre módulos).
let savedCurrency = "EUR";
let savedWater = "total";
let savedTheme = "system";
let savedPf = { services: [], off: [], period: "365", mode: "daily", mix: "all" };
let pfStoredLocally = false;

try {
  if (localStorage.getItem("aiusage.currency") === "USD") savedCurrency = "USD";
  if (localStorage.getItem("aiusage.waterScope") === "direct") savedWater = "direct";
  const th = localStorage.getItem("chostoken.theme");
  if (th === "system" || th === "dark" || th === "light") savedTheme = th;
  const pf = JSON.parse(localStorage.getItem("chostoken.perfil") || "null");
  if (pf && typeof pf === "object") {
    pfStoredLocally = true;
    if (Array.isArray(pf.services)) savedPf.services = pf.services.filter(x => typeof x === "string");
    if (Array.isArray(pf.off)) savedPf.off = pf.off.filter(x => typeof x === "string");
    if (typeof pf.period === "string") savedPf.period = pf.period;
    if (["daily", "weekly", "cumulative"].includes(pf.mode)) savedPf.mode = pf.mode;
    if (["all", "nocache"].includes(pf.mix)) savedPf.mix = pf.mix;
  }
} catch { /* Sin almacenamiento local. */ }

export const state = {
  data: null,
  now: Date.now(),
  view: "resumen",
  currency: savedCurrency,
  currencyChosen: false,
  period: 30,
  periodChosen: false,
  waterScope: savedWater,
  waterChosen: false,
  theme: savedTheme,
  themeChosen: false,
  langChosen: false,
  notifyEnabled: true,
  notifyLowPercent: 20,
  notifyReset: true,
  projectTool: "",
  chart: null,
  selectedDay: null,
  pfState: savedPf,
  pfStoredLocally,
  pfInfo: { name: "", handle: "", avatar: null, plans: {} },
  pfLast: null,
  pfMemo: { key: null, value: null },
  pfModelSort: { field: "tokens", ascending: false },
  panelOpen: true,
  panelActive: null,
};

// Ganchos de renderizado/carga registrados por app.js para evitar ciclos de importación.
export const hooks = {
  render: () => {},
  renderView: () => {},
  load: async () => false,
  showPendingUpdate: () => {},
};

// Memorización de vistas pintadas.
export const rendered = new Map();
export function clearRendered() {
  rendered.clear();
  state.pfMemo = { key: null, value: null };
}

export function changed(part, ...inputs) {
  const key = JSON.stringify(inputs);
  if (rendered.get(part) === key) return;
  try {
    part();
    rendered.set(part, key);
  } catch (error) {
    console.error(t("common.sectionError"), part.name, error);
  }
}

const stableIds = new WeakMap();
const stableLast = new Map();
let stableNext = 0;

export function stableKey(slot, value) {
  if (!value || typeof value !== "object") return value;
  let id = stableIds.get(value);
  if (id === undefined) {
    const text = JSON.stringify(value);
    const prev = stableLast.get(slot);
    id = prev && prev.text === text ? prev.id : ++stableNext;
    stableLast.set(slot, { text, id });
    stableIds.set(value, id);
  }
  return slot + "#" + id;
}

const lastMarkup = new WeakMap();
export function renderFocusedMarkup(root, markup, keyAttr, fallback) {
  if (lastMarkup.get(root) === markup) return;
  const previous = document.activeElement;
  const key = root.contains(previous) ? previous.getAttribute(keyAttr) : null;
  root.innerHTML = markup;
  lastMarkup.set(root, markup);
  if (key !== null) {
    const replacement = [...root.querySelectorAll(`[${keyAttr}]`)].find(el => el.getAttribute(keyAttr) === key);
    (replacement || fallback)?.focus({ preventScroll: true });
  }
}

export const modalOpeners = new WeakMap();
export function showChosDialog(dialog, opener) {
  modalOpeners.set(dialog, { opener, key: opener?.dataset?.selectProfile });
  if (dialog.id === "hiddenTilesDialog") byId("hiddenTilesError").hidden = true;
  if (!dialog.open) dialog.showModal();
}

// Paleta de colores ligada a variables CSS (se refresca al cambiar de tema).
const palette = new Map();
export function css(name) {
  if (!palette.has(name)) {
    palette.set(name, getComputedStyle(document.documentElement).getPropertyValue(name).trim());
  }
  return palette.get(name);
}
export function clearPalette() {
  palette.clear();
}

export function isLightTheme() {
  const attr = document.documentElement.dataset.theme;
  if (attr === "light") return true;
  if (attr === "dark") return false;
  return window.matchMedia?.("(prefers-color-scheme: light)").matches ?? false;
}

export function getColors() {
  return {
    claude: css("--claude") || "#ff956e",
    gemini: css("--gemini") || "#73aaff",
    codex: css("--codex") || "#52d9b3",
  };
}

export const ORDER = ["claude", "codex", "antigravity", "gemini", "gemini cli"];

export function rank(p) {
  const n = (p.name || "").toLowerCase();
  const i = ORDER.indexOf(n);
  if (i >= 0) return i;
  const pause = p.status === "paused" ? 0.3 : 0;
  if (n.startsWith("claude") && !n.includes("antigravity")) return 0.5 + pause;
  if (n.startsWith("codex")) return 1.5 + pause;
  if (n.startsWith("antigravity")) return 2.5 + pause;
  if (n.startsWith("gemini cli")) return 4.5 + pause;
  if (n.startsWith("gemini")) return 3.5 + pause;
  return ORDER.length;
}

// Iconos SVG integrados (cero dependencias externas).
export function hydrateIcons(root = document) {
  root.querySelectorAll("[data-icon]").forEach(el => { el.outerHTML = icon(el.dataset.icon); });
}

export const brandIcon = name => icon((name || "").toLowerCase().startsWith("antigravity") ? "antigravity" : keyOf(name), "brand");
export const dot = color => `<i class="dot" style="background:${color}"></i>`;

export function keyOf(name) {
  const n = (name || "").toLowerCase();
  if (n.startsWith("antigravity") || n === "gemini") return "gemini";
  if (n.includes("claude") || n.includes("anthropic")) return "claude";
  if (n.includes("codex") || n.includes("openai") || n.includes("gpt")) return "codex";
  if (n.includes("gemini") || n.includes("google") || n.includes("antigravity")) return "gemini";
  return "";
}

export function colorOf(name) {
  const colors = getColors();
  const k = keyOf(name);
  return colors[k] || css("--accent");
}

export function graphColorOf(name) {
  const k = keyOf(name);
  if (!k) return css("--faint");
  return colorOf(name);
}

export function familyColor(f) {
  return graphColorOf({ anthropic: "Anthropic", openai: "OpenAI", gemini: "Gemini" }[f] || f);
}

export function toolColor(tool) {
  const colors = getColors();
  if (tool.startsWith("Claude")) {
    const names = (state.data?.claudeAccounts || []).map(a => "Claude · " + (a.account ? a.name : "sin identificar"));
    const i = Math.max(0, names.indexOf(tool));
    return [colors.claude, "#ffc4a0", "#ce774f", "#9aa0b4"][tool.includes("sin identificar") ? 3 : Math.min(i, 2)];
  }
  if (tool.startsWith("Codex")) {
    const names = (state.data?.codexAccounts || []).map(a => "Codex · " + a.name);
    return [colors.codex, "#a2edd8", "#4aaf90"][Math.min(Math.max(0, names.indexOf(tool)), 2)];
  }
  if (tool.startsWith("Antigravity")) return colors.gemini;
  if (tool.startsWith("Gemini CLI")) return isLightTheme() ? "#3b82f6" : "#8fbcff";
  return "#a4a8bd";
}

export function mix(a, b, ratio) {
  const parse = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
  const [x, y] = [parse(a), parse(b)];
  return "#" + x.map((v, i) => Math.round(v + (y[i] - v) * ratio).toString(16).padStart(2, "0")).join("");
}

export function alpha(hex, a) {
  const v = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
  return `rgba(${v.join(",")},${a})`;
}

// Formateadores numéricos, monetarios, fechas y huella ambiental.
export function compact(v) {
  if (v >= 1e9) return integerFormat.format(v / 1e6) + " M";
  const [scale, unit] = v >= 1e6 ? [1e6, " M"] : v >= 1e3 ? [1e3, " k"] : [1, ""];
  return (scale === 1 ? integerFormat : decimalFormat).format(v / scale) + unit;
}

export function money(usd) {
  if (usd === null || usd === undefined || !isFinite(usd)) return "—";
  const rate = state.currency === "EUR" ? ((state.data?.cost?.usdEur) || 0.92) : 1;
  const v = usd * rate;
  const digits = v >= 100 ? 0 : v >= 1 ? 2 : v > 0 ? 3 : 0;
  return formatCurrencyValue(v, state.currency, digits);
}

export function costText(usd, unpriced = 0, priced) {
  if (typeof usd !== "number" || !Number.isFinite(usd) || (unpriced > 0 && priced === 0)) return t("common.noPrice");
  const formatted = money(usd);
  return unpriced > 0 ? t("common.partial", { value: formatted }) : formatted;
}

export function rowCost(row, suffix = "") {
  const unknown = row["unpricedTokens" + suffix] ?? row.unpriced;
  const amount = row["cost" + suffix];
  return costText(amount, unknown, row["pricedTokens" + suffix] ?? (row.unpriced && !amount ? 0 : undefined));
}

export const moneySpan = (row, suffix) => `<span class="money">${rowCost(row, suffix)}</span>`;

export function dayCost(costs, day) {
  if (!day.total) return costText(0);
  const coverage = costs.coverageByDay?.[day.key] || {};
  const estimate = costs.byDay?.[day.key];
  if (!costs.coverageByDay && costs.unpricedTokens > 0) {
    return estimate > 0 ? costText(estimate, costs.unpricedTokens) : t("common.noConfirmedPrice");
  }
  return costText(estimate, coverage.unpricedTokens, coverage.pricedTokens);
}

export function rangeCost(costs, days) {
  if (!days.some(day => day.total > 0)) return costText(0);
  if (days.length === 30) return costText(costs.cost30, costs.unpricedTokens, costs.pricedTokens);
  let total = 0, known = false, priced = 0, unpriced = 0;
  for (const { key } of days) {
    const value = costs.byDay?.[key];
    if (typeof value === "number") { total += value; known = true; }
    priced += costs.coverageByDay?.[key]?.pricedTokens || 0;
    unpriced += costs.coverageByDay?.[key]?.unpricedTokens || 0;
  }
  if (!costs.coverageByDay && costs.unpricedTokens > 0) {
    return total > 0 ? costText(total, costs.unpricedTokens) : t("common.noConfirmedPrice");
  }
  return costText(known ? total : null, unpriced, costs.coverageByDay ? priced : undefined);
}

export const dateKey = d =>
  d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");

export function shortDate(d) {
  const date = d && new Date(d + "T12:00:00");
  return date && Number.isFinite(date.getTime()) ? shortDateFormat.format(date) : "—";
}

export function ago(when) {
  const m = Math.max(0, Math.round((state.now - new Date(when).getTime()) / 60000));
  if (!m) return t("common.now");
  if (m < 60) return t("common.agoMin", { n: m });
  if (m < 1440) return t("common.agoHour", { n: Math.round(m / 60) });
  return t("common.agoDay", { n: Math.round(m / 1440) });
}

export function formatWh(wh) {
  if (wh === null || wh === undefined || !isFinite(wh)) return "—";
  if (wh >= 1000) return decimal2Format.format(wh / 1000) + " kWh";
  if (wh >= 100) return integerFormat.format(wh) + " Wh";
  if (wh >= 1) return decimalFormat.format(wh) + " Wh";
  if (wh > 0) return decimalFormat.format(wh) + " Wh";
  return "0 Wh";
}

export function formatWater(ml) {
  if (ml === null || ml === undefined || !isFinite(ml)) return "—";
  if (ml >= 1000) return decimal2Format.format(ml / 1000) + " L";
  if (ml >= 100) return integerFormat.format(ml) + " mL";
  if (ml >= 1) return decimalFormat.format(ml) + " mL";
  if (ml > 0) return decimalFormat.format(ml) + " mL";
  return "0 mL";
}

export function formatEquivEnergy(wh) {
  if (!(wh > 0)) return t("impact.noEnergy");
  const charges = wh / 15;
  if (charges >= 100) return t("impact.equivPhone", { n: integerFormat.format(charges) });
  if (charges >= 0.5) return t("impact.equivPhone", { n: decimalFormat.format(charges) });
  const ledMin = (wh / 10) * 60;
  return t("impact.equivLed", { n: decimalFormat.format(ledMin) });
}

export function formatEquivWater(ml) {
  if (!(ml > 0)) return t("impact.noWater");
  if (ml >= 150000) return t("impact.equivBath", { n: decimalFormat.format(ml / 150000) });
  if (ml >= 1500) return t("impact.equivBottle", { n: decimalFormat.format(ml / 1000) });
  const glasses = ml / 250;
  if (glasses >= 0.2) return t("impact.equivGlass", { n: decimalFormat.format(glasses) });
  if (ml < 5) return t("impact.equivLessTeaspoon");
  return t("impact.equivTeaspoon", { n: decimalFormat.format(ml / 5) });
}

export function formatPct(v, digits = 0) {
  if (v > 0 && v < 0.1) return t("common.lessThanTenth");
  return t("common.pct", { value: v.toLocaleString(getLocale(), { maximumFractionDigits: digits }) });
}

export function localizeServerName(name) {
  if (!name || getLang() === "es") return name;
  return String(name).replace(/sin identificar/gi, t("common.unidentified"));
}
