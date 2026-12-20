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
export const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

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
export const paths = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  folder: '<path d="M3 7V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Zm0 3h18"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2 20v-1a7 5 0 0 1 14 0v1m0-15a3.5 3.5 0 0 1 0 6.5m2 3a5 5 0 0 1 4 5"/>',
  refresh: '<path d="M20 10a8.3 8.3 0 0 0-14-4L3 9m0-5v5h5m-4 5a8.3 8.3 0 0 0 14 4l3-3m0 5v-5h-5"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.08a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z"/>',
  bell: '<path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/>',
  globe: '<circle cx="12" cy="12" r="9.5"/><path d="M2.5 12h19M12 2.5a14 14 0 0 1 0 19M12 2.5a14 14 0 0 0 0 19"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32 1.41-1.41"/>',
  info: '<circle cx="12" cy="12" r="9.5"/><path d="M12 16v-5m0-3.5v.1"/>',
  close: '<path d="m6 6 12 12M6 18 18 6"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
  eyeOff: '<path d="M10.6 5.1A10 10 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-2.3 3.2M6.6 6.6C3.7 8.4 2 12 2 12s3.5 7 10 7a9.6 9.6 0 0 0 5.4-1.6M9.9 9.9a3 3 0 0 0 4.2 4.2M3 3l18 18"/>',
  chart: '<path d="M3 4v16h18M6 14l5-6 4 4 6-7"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18m-13 5h.2m4 0h.2"/>',
  flame: '<path d="M13 2c1 6-5 7-3 11-2 0-3-2-3-4-7 9 2 15 8 12 6-2 7-10-2-19Z"/>',
  layers: '<path d="m2 7 10-5 10 5-10 5-10-5Zm0 5 10 5 10-5M2 17l10 5 10-5"/>',
  tools: '<path d="M21 5a6 6 0 0 1-7 8L6 21a2.2 2.2 0 0 1-3-3l8-8a6 6 0 0 1 8-7l-4 4 2 2Z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
  pause: '<path stroke-width="4" d="M8 5v14m8-14v14"/>',
  bolt: '<path d="M13 2 4 14h7l-1 8 9-12h-7l1-8Z"/>',
  drop: '<path d="M12 2.5C12 2.5 5.5 10 5.5 14.5a6.5 6.5 0 0 0 13 0C18.5 10 12 2.5 12 2.5Z"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  gem: '<path d="M3 9 7 4h10l4 5-9 11L3 9Zm0 0h18M10 4 8 9l4 11 4-11-2-5"/>',
  edit: '<path d="m15 5 4 4M4 20l5-1L21 7a2.8 2.8 0 0 0-4-4L5 15Z"/>',
  copy: '<rect x="8" y="8" width="13" height="13" rx="3"/><path d="M15 5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2"/>',
  coins: '<ellipse cx="9" cy="6" rx="7" ry="3"/><path d="M2 6v10c0 2 3 3 6 3M2 11c0 2 3 3 6 3M16 6v2"/><circle cx="16" cy="16" r="6"/>',
  sliders: '<path d="M3 7h3m5 0h10M3 17h10m5 0h3"/><circle cx="8.5" cy="7" r="2.5"/><circle cx="15.5" cy="17" r="2.5"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 20h16"/>',
  leaf: '<path d="M19 5c-7 0-12 4-13 11 4 1 11 0 13-11ZM6 16c2-3 5-5 9-7M6 16l-2 4"/>',
  claude: Array.from({ length: 14 }, (_, i) => '<path transform="rotate(' + i * 360 / 14 + ' 12 12)" stroke-width="2.3" d="M12 12V' + (i % 3 ? 1.5 : 3) + '"/>').join(""),
  codex: '<path stroke-width="2.2" d="m9 8 4 4-4 4m5 0h3"/><path d="m10 2-7 4v12l9 5 9-5V6l-9-5Z"/>',
  antigravity: '<path d="M2 19C8 18 7 5 12 5s4 13 10 14" stroke-width="3.5"/>',
  gemini: '<path fill="currentColor" d="M12 1C13 8 16 11 23 12 16 13 13 16 12 23 11 16 8 13 1 12 8 11 11 8 12 1Z"/>',
};

export function icon(name, cls = "icon") {
  return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.grid}</svg>`;
}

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

export function duration(ms) {
  const min = Math.max(1, Math.round(ms / 60000));
  if (min < 60) return min + " min";
  const h = Math.floor(min / 60), m = min % 60;
  if (h < 24) return m ? `${h} h ${m} m` : `${h} h`;
  const d = Math.floor(h / 24), hh = h % 24;
  return hh ? `${d} d ${hh} h` : `${d} d`;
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
