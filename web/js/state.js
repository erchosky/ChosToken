import { esc, icon } from "./presentation.js";
export { esc, icon, paths, duration } from "./presentation.js";
// Estado compartido, utilidades de DOM, iconos SVG, colores del tema y formateadores.
import {
  STRINGS,
  t,
  getLang,
  integerFormat,
  decimalFormat,
  decimal2Format,
  formatShortDate,
  localNumber,
  formatCurrencyValue,
} from "./i18n.js";

export const SUPPORTED_CURRENCIES = ["EUR", "USD", "GBP", "MXN", "BRL", "CAD", "JPY", "CHF", "AUD", "ARS", "COP", "CLP"];
export const DEFAULT_FX_RATES = {
  USD: 1, EUR: 0.92, GBP: 0.79, MXN: 17.2, BRL: 5.1, CAD: 1.36,
  JPY: 152, CHF: 0.88, AUD: 1.53, ARS: 980, COP: 4100, CLP: 940,
};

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
let savedTileView = "detailed";
let savedPf = { services: [], off: [], period: "365", mode: "daily", mix: "all", hours: "clock" };
let savedPfRange = null;
let pfStoredLocally = false;

try {
  const cur = localStorage.getItem("aiusage.currency");
  if (SUPPORTED_CURRENCIES.includes(cur)) savedCurrency = cur;
  if (localStorage.getItem("aiusage.waterScope") === "direct") savedWater = "direct";
  const th = localStorage.getItem("chostoken.theme");
  if (th === "system" || th === "dark" || th === "light") savedTheme = th;
  const tv = localStorage.getItem("chostoken.tileView");
  if (tv === "detailed" || tv === "compact") savedTileView = tv;
  const pf = JSON.parse(localStorage.getItem("chostoken.perfil") || "null");
  if (pf && typeof pf === "object") {
    pfStoredLocally = true;
    if (Array.isArray(pf.services)) savedPf.services = pf.services.filter(x => typeof x === "string");
    if (Array.isArray(pf.off)) savedPf.off = pf.off.filter(x => typeof x === "string");
    if (typeof pf.period === "string") savedPf.period = pf.period;
    const isDay = value => typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
    if (pf.period === "custom") {
      if (isDay(pf.range?.from) && isDay(pf.range?.to)) savedPfRange = { from: pf.range.from, to: pf.range.to };
      else savedPf.period = "365";  // sin fechas guardadas el selector decía «Personalizado» y contaba 12 meses
    }
    if (["daily", "weekly", "cumulative"].includes(pf.mode)) savedPf.mode = pf.mode;
    if (["all", "nocache"].includes(pf.mix)) savedPf.mix = pf.mix;
    if (["clock", "week"].includes(pf.hours)) savedPf.hours = pf.hours;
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
  customRange: null,
  compareRange: null,
  waterScope: savedWater,
  waterChosen: false,
  theme: savedTheme,
  themeChosen: false,
  langChosen: false,
  notifyEnabled: true,
  notifyLowPercent: 20,
  notifyReset: true,
  notifySurplus: true,
  quietHoursEnabled: false,
  quietHoursStart: "23:00",
  quietHoursEnd: "08:00",
  refreshInterval: "60",
  batterySaver: false,
  timeFormat: "auto",
  weekStart: "auto",
  dateFormat: "auto",
  tileView: savedTileView,
  barDisplay: "min",
  shareMode: false,
  mini: false,
  projectTool: "",
  projectPeriod: "30",
  projectSort: "tokens",
  projectSortReverse: false,
  projectShowAll: false,
  chart: null,
  chartMode: "auto",  // barras hasta un mes y áreas en periodos más largos, salvo que se elija otra cosa
  hiddenSeries: new Set(),  // cuentas apagadas en el gráfico: solo para esta ventana
  selectedDay: null,
  pfState: savedPf,
  pfCustomRange: savedPfRange,
  pfCompareMonths: null,
  pfStoredLocally,
  pfInfo: { name: "", handle: "", avatar: null, plans: {} },
  pfInfoLoaded: false,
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
  reload: async () => false,
};

// Memorización de vistas pintadas.
export const rendered = new Map();
export function clearRendered({ keepProfile = false } = {}) {
  rendered.clear();
  // Un cambio de tema solo cambia colores: las cuentas de Perfil siguen valiendo.
  if (!keepProfile) state.pfMemo = { key: null, value: null };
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

// Nombres nuevos de las cuentas en las tarjetas ya pintadas, sin esperar a la siguiente lectura del motor.
export function renameTiles(accounts) {
  if (!state.data?.providers || !Array.isArray(accounts)) return;
  const names = new Map(accounts.map(item => [item.key, item.name]));
  state.data.providers = state.data.providers.map(p => {
    const name = p.key && names.get(p.key);
    return name && name !== p.name ? { ...p, name } : p;
  });
}

export const modalOpeners = new WeakMap();
export function showChosDialog(dialog, opener) {
  modalOpeners.set(dialog, { opener, key: opener?.dataset?.selectProfile });
  if (dialog.id === "hiddenTilesDialog") byId("hiddenTilesError").hidden = true;
  if (!dialog.open) dialog.showModal();
}

// Paleta de colores ligada a variables CSS (se refresca al cambiar de tema).
const palette = new Map();
const PALETTE_NAMES = [
  "--accent", "--chart-grid", "--dur-slow", "--ease", "--claude", "--codex", "--critical", "--dim", "--faint", "--gemini", "--pf-clock-ring",
  "--pf-crosshair", "--pf-empty-cell", "--pf-milestone-line", "--ring-track", "--warn",
];
export function css(name) {
  if (!palette.size) {
    // Todos de una vez: leídos de uno en uno, entre cambios de la página, cada uno recalculaba los estilos enteros.
    const style = getComputedStyle(document.documentElement);
    for (const known of PALETTE_NAMES) palette.set(known, style.getPropertyValue(known).trim());
  }
  if (!palette.has(name)) {
    palette.set(name, getComputedStyle(document.documentElement).getPropertyValue(name).trim());
  }
  return palette.get(name);
}
export function clearPalette() {
  palette.clear();
}

// Tema que toca según lo elegido y el sistema; lo mismo hace dashboard.html antes de pintar nada.
export function syncScheme() {
  const system = window.matchMedia?.("(prefers-color-scheme: light)").matches ? "light" : "dark";
  document.documentElement.dataset.scheme = state.theme === "light" || state.theme === "dark" ? state.theme : system;
  clearPalette();
}

export const isLightTheme = () => document.documentElement.dataset.scheme === "light";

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
    const light = isLightTheme();
    return [colors.claude, light ? "#8f3514" : "#ffc4a0", light ? "#f2a283" : "#b8643f", "#9aa0b4"][tool.includes("sin identificar") ? 3 : Math.min(i, 2)];
  }
  if (tool.startsWith("Codex")) {
    const names = (state.data?.codexAccounts || []).map(a => "Codex · " + a.name);
    return [colors.codex, isLightTheme() ? "#00493a" : "#b4f3e1", isLightTheme() ? "#5fbfa5" : "#2f8f74"][Math.min(Math.max(0, names.indexOf(tool)), 2)];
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
  // Prefijos decimales para que los ejes sigan siendo legibles con historiales grandes.
  // El umbral cuenta con el redondeo a un decimal: 999.960 es «1 M», no «1.000 k».
  if (v >= 0.99995e15) return decimalFormat.format(v / 1e15) + " P";
  if (v >= 0.99995e12) return decimalFormat.format(v / 1e12) + " T";
  if (v >= 0.99995e9) return decimalFormat.format(v / 1e9) + " G";
  const [scale, unit] = v >= 0.99995e6 ? [1e6, " M"] : v >= 1e3 ? [1e3, " k"] : [1, ""];
  return (scale === 1 ? integerFormat : decimalFormat).format(v / scale) + unit;
}

export function currencyRate(currency = state.currency) {
  if (currency === "USD") return 1;
  const rates = state.data?.cost?.rates;
  if (rates && typeof rates[currency] === "number" && rates[currency] > 0) return rates[currency];
  if (currency === "EUR") return state.data?.cost?.usdEur || 0.92;
  return DEFAULT_FX_RATES[currency] || 1;
}

export function money(usd) {
  if (usd === null || usd === undefined || !isFinite(usd)) return "—";
  const rate = currencyRate(state.currency);
  const v = usd * rate;
  const noDecimals = state.currency === "JPY" || state.currency === "CLP" || state.currency === "COP";
  if (v > 0 && !noDecimals && v < 0.01) {
    return "< " + formatCurrencyValue(0.01, state.currency, 2);
  }
  const digits = noDecimals ? 0 : v >= 100 ? 0 : v === 0 ? 0 : 2;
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
  // cost30 son los 30 últimos días: un rango propio de 30 días que termina antes no puede usarlo.
  const lastDay = state.data?.refreshedAt ? dateKey(new Date(state.data.refreshedAt)) : null;
  if (days.length === 30 && days[days.length - 1]?.key === lastDay) {
    return costText(costs.cost30, costs.unpricedTokens, costs.pricedTokens);
  }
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
  return formatShortDate(d);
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
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";  // antes lanzaba TypeError y vaciaba la sección
  if (v > 0 && v < 0.1) return t("common.lessThanTenth");
  return t("common.pct", { value: localNumber(v, { maximumFractionDigits: digits }) });
}

// Los mensajes de las tarjetas llegan del motor en español: se traducen por texto exacto.
// Un mensaje desconocido se muestra tal cual (mejor en español que vacío).
const SERVER_ERRORS = {
  "El plan gratuito no incluye cuotas de Claude Code.": () => t("srvErr.claudeFree"),
  "Demasiadas consultas, reintento en breve": () => t("srvErr.tooMany"),
  "Inicia sesión en Claude Code": () => t("srvErr.claudeLogin"),
  "Sesión caducada: abre Claude Code": () => t("srvErr.claudeExpired"),
  "Sesión caducada. Abre Claude Code con esta cuenta.": () => t("srvErr.claudeExpiredProfile"),
  "Tu cuenta no permite consultar límites": () => t("srvErr.claudeNotAllowed"),
  "Respuesta inesperada": () => t("srvErr.unexpected"),
  "Sin conexión": () => t("srvErr.offline"),
  "Actualizando…": () => t("srvErr.updating"),
  "Usa Codex con esta cuenta para ver sus límites": () => t("srvErr.codexUse"),
  "Abre «gemini» en la terminal e inicia sesión con Google": () => t("srvErr.geminiLogin"),
  "Instala o actualiza Gemini CLI e inicia sesión": () => t("srvErr.geminiInstall"),
  "Esta cuenta no informa de cuotas de Gemini CLI": () => t("srvErr.geminiNoQuota"),
  "Esta cuenta no tiene licencia de Gemini Code Assist": () => t("srvErr.geminiLicense"),
  "Instala Antigravity CLI para ver límites": () => t("srvErr.agyInstall"),
  "Antigravity CLI no responde. Reintento en breve": () => t("srvErr.agyBusy"),
  "Actualiza Antigravity CLI: agy update": () => t("srvErr.agyUpdate"),
  "Inicia sesión en Antigravity CLI": () => t("srvErr.agyLogin"),
  "Esta cuenta no informa de cuotas de Gemini en Antigravity": () => t("srvErr.agyNoQuota"),
};
// Respuestas de las operaciones del panel (perfiles, copia de seguridad, actualizaciones).
const SERVER_MESSAGES = [
  "srvMsg.claudeMissing", "srvMsg.codexMissing", "srvMsg.geminiMissing", "srvMsg.profileNotSaved", "srvMsg.profileAlreadyUnlinked", "srvMsg.profileNotFound",
  "srvMsg.profileHasSession", "srvMsg.profileUnlinked", "srvMsg.profileRelinked", "srvMsg.profileNoTerminal", "srvMsg.profileNoSession", "srvMsg.profileExists",
  "srvMsg.profileOpened", "srvMsg.toolOpened", "srvMsg.profileRetrying", "srvMsg.profileFinish", "srvMsg.terminalFailed", "srvMsg.stateFailed", "srvMsg.exportNotReady", "srvMsg.backupInvalid",
  "srvMsg.backupEmail", "srvMsg.noRelease", "srvMsg.githubLimited", "srvMsg.githubFailed", "srvMsg.downloadFailed", "srvMsg.downloadHash",
];

// Mensaje del motor en el idioma del panel; en inglés, uno sin traducir deja paso al texto genérico.
export function engineMessage(message, fallbackKey) {
  if (!message) return t(fallbackKey);
  if (getLang() === "es") return String(message);
  const id = SERVER_MESSAGES.find(key => STRINGS.es[key] === String(message));
  return t(id || fallbackKey);
}

// Avisos de lectura (dataWarnings): el motor los manda en español; se traducen por texto exacto.
const SERVER_WARNINGS = {
  "Lectura incompleta. Se conservan los datos disponibles.": "warn.partial",
  "Algunos archivos no se pudieron leer. Se conserva la última lectura disponible.": "warn.someFiles",
  "Lectura incompleta. Se conserva lo ya conocido del directorio no disponible.": "warn.folderUnavailable",
  "El consumo sin fecha se conserva en el histórico, fuera de Hoy y 30 días.": "warn.agyUndated",
  "El uso de Claude y GPT en Antigravity se indica aparte para no sumar duplicados sin verificar.": "warn.agyOtherFamilies",
};

export function localizeServerWarning(message) {
  const key = SERVER_WARNINGS[String(message ?? "")];
  return key ? t(key) : message;
}

const SERVER_PLANS = { gratis: () => t("srvPlan.free"), "de pago": () => t("srvPlan.paid") };

export function localizeServerError(message) {
  if (!message || getLang() === "es") return message;
  const text = String(message);
  const known = SERVER_ERRORS[text];
  if (known) return known();
  const http = /^HTTP (\d{3})$/.exec(text);
  return http ? t("srvErr.http", { code: http[1] }) : text;
}

export function localizeServerPlan(plan) {
  if (!plan || getLang() === "es") return plan;
  return SERVER_PLANS[plan]?.() ?? plan;
}

export function localizeServerName(name) {
  if (!name || getLang() === "es") return name;
  return String(name)
    .replace(/sin identificar/gi, t("common.unidentified"))
    .replace(/^Sin carpeta$/i, "No folder")
    .replace(/^Carpeta personal$/i, "Home folder")
    .replace(/^Raíz del disco$/i, "Disk root")
    .replace(/^Chats sin carpeta \(app de Claude\)$/i, "Folderless chats (Claude app)");
}
