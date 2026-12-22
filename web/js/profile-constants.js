// Constantes, catálogos y utilidades puras de formato y fechas para Mi perfil.
import {
  t,
  localDate,
  localNumber,
  pfDayFormat,
  weekStartsSunday,
} from "./i18n.js";
import { savePref } from "./api.js";
import {
  state,
  byId,
  css,
  getColors,
  isLightTheme,
  dateKey,
  formatPct,
  localizeServerName,
} from "./state.js";

export const PF_SERVICES = {
  claude: { label: "Claude", icon: "claude", color: () => getColors().claude },
  codex: { label: "Codex", icon: "codex", color: () => getColors().codex },
  antigravity: { label: "Antigravity", icon: "antigravity", color: () => getColors().gemini },
  gemini: { label: "Gemini CLI", icon: "gemini", color: () => (isLightTheme() ? "#3b82f6" : "#8fbcff") },
};

const PF_GOOGLE_PLANS = [
  ["Gratis", 0], ["Google AI Pro", 19.99],
  ["Google AI Ultra 5x", 99.99, "EUR"], ["Google AI Ultra 20x", 219.99, "EUR"],
];
export const PF_PLANS = {
  // Precio mensual en dólares pagando mes a mes, según claude.com/pricing y learn.chatgpt.com/docs/pricing (diciembre de 2026).
  claude: [["Free", 0], ["Pro", 20], ["Max 5x", 100], ["Max 20x", 200], ["Team", 25]],
  codex: [["Free", 0], ["Go", 8], ["Plus", 20], ["Pro 100", 100], ["Pro 200", 200], ["Pro 500", 500], ["Business", 25]],
  antigravity: PF_GOOGLE_PLANS,
  gemini: PF_GOOGLE_PLANS,
};

/** Plan del catálogo por su nombre, también con el que tenía antes (Codex «Pro» es ahora «Pro 200»). */
export function pfCatalogPlan(service, label) {
  const name = String(label || "").toLowerCase();
  const wanted = service === "codex" && name === "pro" ? "pro 200" : name;
  return (PF_PLANS[service] || []).find(([known]) => known.toLowerCase() === wanted) || null;
}

// Valor persistido en .perfil.json para «No contar» (se mantiene compatible con datos guardados).
export const PF_SKIP = "No contar";
export const PF_LEVELS = [.3, .48, .66, .83, 1];
export const PF_MILESTONES = [1e6, 1e7, 1e8, 5e8, 1e9, 2.5e9, 5e9, 1e10, 2.5e10, 5e10, 1e11, 2.5e11, 5e11, 1e12];

export const PF_LEVEL_DEFS = [
  [1e10, "pf.levelName.diamond", "#b9f2ff", "#0e7490"],
  [1e9, "pf.levelName.platinum", "#d9dcf2", "#475569"],
  [1e8, "pf.levelName.gold", "#ffd36b", "#b45309"],
  [1e7, "pf.levelName.silver", "#c8ccd8", "#64748b"],
  [0, "pf.levelName.bronze", "#e0a273", "#9a3412"],
];

export const PF_BOOKS_SPEC = [
  ["pf.book.0", 70], ["pf.book.1", 400], ["pf.book.2", 900], ["pf.book.3", 3e3], ["pf.book.4", 9e3],
  ["pf.book.5", 21e3], ["pf.book.6", 28e3], ["pf.book.7", 30e3], ["pf.book.8", 33e3], ["pf.book.9", 36e3],
  ["pf.book.10", 110e3], ["pf.book.11", 123e3], ["pf.book.12", 127e3], ["pf.book.13", 260e3], ["pf.book.14", 640e3],
  ["pf.book.15", 760e3], ["pf.book.16", 780e3], ["pf.book.17", 1.05e6], ["pf.book.18", 1.2e6], ["pf.book.19", 1.2e6],
  ["pf.book.20", 1.4e6], ["pf.book.21", 1.7e6], ["pf.book.22", 2.4e6], ["pf.book.23", 3.6e6], ["pf.book.24", 7.8e6],
  ["pf.book.25", 6e8], ["pf.book.26", 1.3e9], ["pf.book.27", 6.3e9],
];
export const PF_HEIGHTS_SPEC = [
  ["pf.height.0", .12], ["pf.height.1", .75], ["pf.height.2", 1.75], ["pf.height.3", 5.5], ["pf.height.4", 30],
  ["pf.height.5", 172.5], ["pf.height.6", 330], ["pf.height.7", 828], ["pf.height.8", 8849],
  ["pf.height.9", 11e3], ["pf.height.10", 408e3],
];
export const PF_DISTANCES_SPEC = [
  ["pf.dist.0", 50], ["pf.dist.1", 105], ["pf.dist.2", 1300], ["pf.dist.3", 42195], ["pf.dist.4", 70e3],
  ["pf.dist.5", 355e3], ["pf.dist.6", 505e3], ["pf.dist.7", 1e6], ["pf.dist.8", 5.77e6],
  ["pf.dist.9", 40075e3], ["pf.dist.10", 384400e3],
];
export const PF_WORDS_PER_TOKEN = .75;
export const PF_TOKENS_PER_PAGE = 400;
export const PF_ROTATE_MS = 12000;
export const PF_CHRONO_SPEC = [
  [3, 9], [6, 8], [9, 7], [12, 7], [14, 6], [16, 6], [18, 6], [21, 6], [24, 7],
];

export function pfWeekdays() {
  if (weekStartsSunday()) {
    return ["", t("common.weekdayShort.mon"), "", t("common.weekdayShort.wed"), "", t("common.weekdayShort.fri"), ""];
  }
  return [t("common.weekdayShort.mon"), "", t("common.weekdayShort.wed"), "", t("common.weekdayShort.fri"), "", ""];
}

export function pfEmptyCellColor() {
  return css("--pf-empty-cell") || "#232736";
}

export function pfPlanPrice([, price, cur = "USD"]) {
  return localNumber(price, { maximumFractionDigits: 2 }) + (cur === "EUR" ? " €" : " $");
}

export function pfSave(remote = false) {
  try { localStorage.setItem("chostoken.perfil", JSON.stringify({ ...state.pfState, range: state.pfCustomRange })); } catch { /* Solo en memoria. */ }
  if (remote && ["7", "30", "90", "365", "all"].includes(state.pfState.period)) {
    savePref("profilePeriod", state.pfState.period);
  }
}

export const pfDate = key => new Date(key + "T12:00:00");
export const pfShift = (key, days) => { const d = pfDate(key); d.setDate(d.getDate() + days); return dateKey(d); };
export const pfDiff = (a, b) => Math.round((pfDate(b) - pfDate(a)) / 864e5);
export const pfDay = key => pfDayFormat.format(pfDate(key));
export const pfLongDay = key => localDate(pfDate(key), { weekday: "long", day: "numeric", month: "long", year: "numeric" });
export const pfAccount = st => st.name.includes(" · ") ? localizeServerName(st.name.split(" · ").slice(1).join(" · ")) : PF_SERVICES[st.service].label;
export const pfPct = (v, digits = 0) => formatPct(v, digits);
export const pfRate = () => (state.data?.cost?.usdEur) || 0.92;

export function pfDuration(sec) {
  if (!(sec > 0)) return "—";
  const m = Math.round(sec / 60), h = Math.floor(m / 60), d = Math.floor(h / 24);
  if (d) return `${d} d ${h % 24} h`;
  if (h) return `${h} h ${m % 60} min`;
  return `${Math.max(1, m)} min`;
}

export function pfMcpName(server) {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-/i.test(server) ? t("pf.mcpConnector", { id: server.slice(0, 8) }) : server;
}

export const pfHasStreams = () => (state.data?.profile?.streams || []).length > 0;
export const pfExpanded = list => byId("pfMore" + list).getAttribute("aria-expanded") === "true";

export function pfFilterLabel(a) {
  const all = state.data.profile?.streams || [];
  if (a.streams.length === all.length) return t("pf.allTools");
  return Object.keys(PF_SERVICES).map(service => {
    const chosen = a.streams.filter(st => st.service === service);
    if (!chosen.length) return null;
    const label = PF_SERVICES[service].label;
    return chosen.length === all.filter(st => st.service === service).length ? label
      : `${label} (${chosen.map(pfAccount).join(", ")})`;
  }).filter(Boolean).join(" + ");
}
