// Sección Mi perfil: cálculo, gráficos, reloj de 24 h, edición de perfil y planes.
import {
  t,
  getLocale,
  integerFormat,
  decimalFormat,
  pfDayFormat,
  pfMonthFormat,
} from "./i18n.js";
import { savePref, fetchProfileInfo, postProfileInfo } from "./api.js";
import {
  state,
  hooks,
  rendered,
  byId,
  esc,
  markButtons,
  stableKey,
  modalOpeners,
  showChosDialog,
  css,
  getColors,
  isLightTheme,
  mix,
  alpha,
  icon,
  dot,
  compact,
  money,
  costText,
  dateKey,
  shortDate,
  formatWh,
  formatWater,
  formatEquivEnergy,
  formatEquivWater,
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
  claude: [["Free", 0], ["Pro", 20], ["Max 5x", 100], ["Max 20x", 200], ["Team", 30]],
  codex: [["Free", 0], ["Plus", 20], ["Pro", 200], ["Business", 30]],
  antigravity: PF_GOOGLE_PLANS,
  gemini: PF_GOOGLE_PLANS,
};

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

const PF_BOOKS_SPEC = [
  ["pf.book.0", 70], ["pf.book.1", 400], ["pf.book.2", 900], ["pf.book.3", 3e3], ["pf.book.4", 9e3],
  ["pf.book.5", 21e3], ["pf.book.6", 28e3], ["pf.book.7", 30e3], ["pf.book.8", 33e3], ["pf.book.9", 36e3],
  ["pf.book.10", 110e3], ["pf.book.11", 123e3], ["pf.book.12", 127e3], ["pf.book.13", 260e3], ["pf.book.14", 640e3],
  ["pf.book.15", 760e3], ["pf.book.16", 780e3], ["pf.book.17", 1.05e6], ["pf.book.18", 1.2e6], ["pf.book.19", 1.2e6],
  ["pf.book.20", 1.4e6], ["pf.book.21", 1.7e6], ["pf.book.22", 2.4e6], ["pf.book.23", 3.6e6], ["pf.book.24", 7.8e6],
  ["pf.book.25", 6e8], ["pf.book.26", 1.3e9], ["pf.book.27", 6.3e9],
];
const PF_HEIGHTS_SPEC = [
  ["pf.height.0", .12], ["pf.height.1", .75], ["pf.height.2", 1.75], ["pf.height.3", 5.5], ["pf.height.4", 30],
  ["pf.height.5", 172.5], ["pf.height.6", 330], ["pf.height.7", 828], ["pf.height.8", 8849],
  ["pf.height.9", 11e3], ["pf.height.10", 408e3],
];
const PF_DISTANCES_SPEC = [
  ["pf.dist.0", 50], ["pf.dist.1", 105], ["pf.dist.2", 1300], ["pf.dist.3", 42195], ["pf.dist.4", 70e3],
  ["pf.dist.5", 355e3], ["pf.dist.6", 505e3], ["pf.dist.7", 1e6], ["pf.dist.8", 5.77e6],
  ["pf.dist.9", 40075e3], ["pf.dist.10", 384400e3],
];
const PF_WORDS_PER_TOKEN = .75;
const PF_TOKENS_PER_PAGE = 400;
const PF_ROTATE_MS = 12000;

export function pfWeekdays() {
  return [t("common.weekdayShort.mon"), "", t("common.weekdayShort.wed"), "", t("common.weekdayShort.fri"), "", ""];
}

export function pfEmptyCellColor() {
  return css("--pf-empty-cell") || "#232736";
}

function pfPlanPrice([, price, cur = "USD"]) {
  return price.toLocaleString(getLocale(), { maximumFractionDigits: 2 }) + (cur === "EUR" ? " €" : " $");
}

export function pfSave(remote = false) {
  try { localStorage.setItem("chostoken.perfil", JSON.stringify(state.pfState)); } catch { /* Solo en memoria. */ }
  if (remote && ["7", "30", "90", "365", "all"].includes(state.pfState.period)) {
    savePref("profilePeriod", state.pfState.period).catch(() => {});
  }
}

export const pfDate = key => new Date(key + "T12:00:00");
export const pfShift = (key, days) => { const d = pfDate(key); d.setDate(d.getDate() + days); return dateKey(d); };
export const pfDiff = (a, b) => Math.round((pfDate(b) - pfDate(a)) / 864e5);
export const pfDay = key => pfDayFormat.format(pfDate(key));
export const pfLongDay = key => pfDate(key).toLocaleDateString(getLocale(), { weekday: "long", day: "numeric", month: "long", year: "numeric" });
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

export function pfStreams() {
  const all = state.data?.profile?.streams || [];
  const services = state.pfState.services.length ? state.pfState.services : null;
  return all.filter(st => (!services || services.includes(st.service)) && !state.pfState.off.includes(st.name));
}

export function pfColor(streams = pfStreams()) {
  const used = [...new Set(streams.map(st => st.service))];
  return used.length === 1 ? PF_SERVICES[used[0]].color() : css("--accent");
}

function pfRange(first, today) {
  const p = state.pfState.period;
  if (/^\d{4}$/.test(p)) {
    return {
      start: p + "-01-01",
      end: p === today.slice(0, 4) ? today : p + "-12-31",
      label: t("pf.periodYear", { year: p }),
      year: p,
    };
  }
  if (p === "all") return { start: first || today, end: today, label: t("pf.periodAll"), all: true };
  const days = Number(p) || 365;
  return {
    start: pfShift(today, -(days - 1)),
    end: today,
    days,
    label: days === 365 ? t("pf.periodLast12m") : t("impact.lastDays", { days }),
  };
}

function pfPrevious(range) {
  if (range.all) return null;
  if (range.year) {
    const year = range.year - 1;
    const end = range.end.endsWith("-02-29") ? "-02-28" : range.end.slice(4);
    return { start: year + "-01-01", end: year + end, label: t("pf.prevYear") };
  }
  return { start: pfShift(range.start, -range.days), end: pfShift(range.start, -1), label: t("pf.prevDays", { days: range.days }) };
}

function pfDetectedPlan(st) {
  const detected = state.data?.profile?.plans?.[st.name];
  if (!detected) return null;
  const found = (PF_PLANS[st.service] || []).find(([label]) => label.toLowerCase() === detected.toLowerCase());
  return found ? { label: found[0], price: found[1], currency: found[2] || "USD", auto: true } : { label: detected, price: null, auto: true };
}

function pfPlanOf(st) {
  const saved = state.pfInfo.plans?.[st.name];
  if (saved) return saved.label === PF_SKIP ? null : { ...saved, auto: false };
  const detected = pfDetectedPlan(st);
  return detected && detected.price !== null ? detected : null;
}
const pfPlanUsd = plan => plan.currency === "EUR" ? plan.price / pfRate() : plan.price;

function pfSessionInRange(session, inRange) {
  const parts = session[8];
  if (!parts) return inRange(session[0]) ? session : null;
  const selected = parts.filter(([day]) => inRange(day));
  if (!selected.length) return null;
  if (selected.length === parts.length) return session;
  const [day, start] = selected[0], used = new Map();
  let active = 0, tokens = 0, messages = 0;
  for (const part of selected) {
    const [, , , elapsed, bridge, count, models] = part;
    active += elapsed + (part === selected[0] ? 0 : bridge);
    messages += count;
    for (const [name, n] of Object.entries(models)) {
      used.set(name, (used.get(name) || 0) + n);
      tokens += n;
    }
  }
  const model = [...used].sort((a, b) => b[1] - a[1])[0][0];
  return [day, start, active, selected.at(-1)[2] - start, tokens, messages, model, session[7]];
}

function pfHistory() {
  const streams = pfStreams();
  const today = state.data.profile.today || dateKey(new Date());
  const days = new Map();
  let first = null;
  const firstOf = new Map();
  for (const st of streams) {
    for (const [key, v] of Object.entries(st.days)) {
      let d = days.get(key);
      if (!d) days.set(key, d = { v: new Array(14).fill(0), svc: {}, str: {} });
      v.forEach((x, i) => { d.v[i] += x || 0; });
      d.svc[st.service] = (d.svc[st.service] || 0) + v[0];
      d.str[st.name] = (d.str[st.name] || 0) + v[0];
      if (!first || key < first) first = key;
      if (!firstOf.has(st.name) || key < firstOf.get(st.name)) firstOf.set(st.name, key);
    }
  }
  const activeKeys = [...days.keys()].filter(key => days.get(key).v[0]).sort();
  let record = 0, run = 0, prev = null;
  for (const key of activeKeys) {
    run = prev && pfDiff(prev, key) === 1 ? run + 1 : 1;
    days.get(key).run = run;
    record = Math.max(record, run);
    prev = key;
  }
  const current = prev && (prev === today || prev === pfShift(today, -1)) ? run : 0;
  return { streams, today, days, first, firstOf, activeKeys, record, current };
}

function pfAggregate(history = pfHistory()) {
  const { streams, today, days, first, firstOf, activeKeys, record, current } = history;
  const range = pfRange(first, today);
  const inRange = key => key >= range.start && key <= range.end;
  const sum = new Array(14).fill(0);
  let maxDay = null, active = 0, best = 0;
  for (const key of activeKeys) {
    if (!inRange(key)) continue;
    const d = days.get(key);
    d.v.forEach((x, i) => { sum[i] += x; });
    active++;
    best = Math.max(best, Math.min(active, d.run));
    if (!maxDay || d.v[0] > maxDay.t) maxDay = { key, t: d.v[0], d };
  }
  const models = new Map(), hours = new Array(24).fill(0), hourTokens = new Array(24).fill(0), services = {};
  let sessions = 0, sessionTokens = 0, sessionMessages = 0, longest = null;
  let subSessions = 0, subTokens = 0, agentSeconds = 0;
  const act = { p: 0, t: 0, c: 0, l: 0, tools: new Map(), mcp: new Map(), files: new Set(), lastLimit: null };
  const projects = new Map(), slots = new Map();
  for (const st of streams) {
    for (const key in st.models) {
      if (!inRange(key)) continue;
      const list = st.models[key];
      for (const [name, v] of Object.entries(list)) {
        const m = models.get(name) || models.set(name, { name, v: new Array(7).fill(0), service: st.service }).get(name);
        const values = Array.isArray(v) ? v : [v, 0, 0, 0, 0, 0, v];
        values.forEach((x, i) => { m.v[i] += x || 0; });
      }
    }
    for (const key in st.hours) if (inRange(key)) st.hours[key].forEach((n, h) => { hours[h] += n; });
    for (const key in st.hourTokens) if (inRange(key)) st.hourTokens[key].forEach((n, h) => { hourTokens[h] += n; });
    for (const session of st.sessions) {
      const s = pfSessionInRange(session, inRange);
      if (!s) continue;
      agentSeconds += s[2];
      if (s[7]) { subSessions++; subTokens += s[4]; continue; }
      sessions++;
      sessionTokens += s[4];
      sessionMessages += s[5];
      if (!longest || s[2] > longest.s[2]) longest = { s, stream: st };
    }
    for (const key in st.acts) {
      if (!inRange(key)) continue;
      const x = st.acts[key];
      act.p += x.p; act.t += x.t; act.c += x.c; act.l += x.l;
      if (x.l && (!act.lastLimit || key > act.lastLimit)) act.lastLimit = key;
      for (const [n, c] of Object.entries(x.tools)) act.tools.set(n, (act.tools.get(n) || 0) + c);
      for (const [n, c] of Object.entries(x.mcp)) act.mcp.set(n, (act.mcp.get(n) || 0) + c);
      for (const f of x.files) act.files.add(f);
    }
    for (const key in st.projects) {
      if (!inRange(key)) continue;
      const list = st.projects[key];
      for (const [name, v] of Object.entries(list)) {
        const pr = projects.get(name) || projects.set(name, { name, tokens: 0, cost: 0, unpriced: 0, tools: new Set() }).get(name);
        pr.tokens += v[0]; pr.cost += v[1]; pr.unpriced += v[2]; pr.tools.add(st.service);
      }
    }
    for (const key in st.agents) {
      if (!inRange(key)) continue;
      const list = st.agents[key];
      for (const [slot, n] of list) slots.set(key + "|" + slot, (slots.get(key + "|" + slot) || 0) + n);
    }
  }
  const roi = { value: 0, unpriced: 0, cost: 0, plans: [], unknown: [], free: [] };
  const streamTokens = new Map();
  for (const st of streams) {
    let stValue = 0, stUnpriced = 0, stTokens = 0;
    for (const key in st.days) {
      if (!inRange(key)) continue;
      const v = st.days[key];
      stValue += v[2]; stUnpriced += v[3]; stTokens += v[0];
    }
    streamTokens.set(st.name, stTokens);
    services[st.service] = (services[st.service] || 0) + stTokens;
    const plan = pfPlanOf(st);
    if (!plan) { if (stTokens) roi.unknown.push(st); continue; }
    const since = firstOf.get(st.name);
    if (!since || since > range.end) continue;
    const from = since > range.start ? since : range.start;
    const paidDays = pfDiff(from, range.end) + 1;
    roi.value += stValue;
    roi.unpriced += stUnpriced;
    roi.cost += pfPlanUsd(plan) * paidDays / 30.4375;
    (plan.price > 0 ? roi.plans : roi.free).push({ st, plan });
  }
  const span = Math.max(1, pfDiff(range.start, range.end) + 1);
  const previous = pfPrevious(range);
  if (previous) {
    let totalPrev = 0;
    for (const [key, d] of days) if (key >= previous.start && key <= previous.end) totalPrev += d.v[0];
    previous.tokens = totalPrev;
    previous.avg = totalPrev / Math.max(1, pfDiff(previous.start, previous.end) + 1);
  }
  const peak = hourTokens.some(Boolean) ? hourTokens.indexOf(Math.max(...hourTokens)) : null;
  let together = null;
  for (const [key, n] of slots) if (!together || n > together.n) together = { n, key };
  const promptTokens = streams.filter(st => (st.measures || []).includes("prompts"))
    .reduce((acc, st) => acc + (streamTokens.get(st.name) || 0), 0);
  const allTime = streams.reduce((s, st) => s + st.tokens, 0);
  return {
    streams, days, today, first, activeKeys, range, sum, maxDay, active, span, best, record, current,
    sessions, sessionTokens, sessionMessages, longest, hours, hourTokens, peak, allTime, previous, roi,
    act, together, promptTokens, streamTokens, subSessions, subTokens, agentSeconds,
    projects: [...projects.values()].filter(p => p.tokens > 0).sort((x, y) => y.tokens - x.tokens),
    models: [...models.values()].sort((a, b) => b.v[0] - a.v[0]),
    services,
    color: pfColor(streams),
  };
}

export function pfLevel(tokens) {
  const def = PF_LEVEL_DEFS.find(([min]) => tokens >= min);
  return [def[0], t(def[1]), isLightTheme() ? def[3] : def[2], def[2]];
}

let pfTick = 0;
function pfSeed(a) {
  const day = pfDiff("2024-01-01", dateKey(new Date()));
  if (!a) return day;
  const sig = Math.round(a.sum[0] / 997) + Math.round(a.sum[7] / 313) * 3 + Math.round(a.sum[8] / 211) * 7 +
    (a.peak ?? 0) * 17 + (a.active || 0) * 31 + (a.sessions || 0) * 13;
  return Math.abs((day * 37 + sig) | 0);
}
function pfPick(list, seedOrOffset = 0, offset = 0) {
  if (!list.length) return "";
  const base = typeof seedOrOffset === "object" ? pfSeed(seedOrOffset) : pfSeed(null) + seedOrOffset;
  return list[(base + pfTick + offset) % list.length];
}
const pfTimes = x => (x >= 10 ? integerFormat : decimalFormat).format(x);
const pfPlural = (n, one, many) => `${pfTimes(n)} ${n >= 1 && n < 1.5 ? one : many}`;
function pfSpan(sec) {
  const h = sec / 3600, d = h / 24;
  if (h < 1) return `${integerFormat.format(Math.max(1, sec / 60))} min`;
  if (h < 48) return `${decimalFormat.format(h)} h`;
  if (d < 60) return `${integerFormat.format(d)} ${t("common.dayMany")}`;
  if (d < 730) return `${integerFormat.format(d / 30.44)} ${t("common.monthMany")}`;
  return `${decimalFormat.format(d / 365.25)} ${t("common.yearMany")}`;
}
function pfMeters(m) {
  if (m < 1) return `${integerFormat.format(Math.max(1, m * 100))} cm`;
  if (m < 1000) return `${decimalFormat.format(m)} m`;
  return `${(m >= 1e5 ? integerFormat : decimalFormat).format(m / 1000)} km`;
}
function pfFits(list, value, min = 2, max = 5000) {
  return list.filter(([, unit]) => value / unit >= min && value / unit <= max).reverse();
}
function pfSpread(list, n) {
  if (list.length <= n) return list;
  return Array.from({ length: n }, (_, i) => list[Math.round(i * (list.length - 1) / (n - 1))]);
}

export function pfFunLines(a, { trollOnly = false, mix: mixMode = state.pfState.mix } = {}) {
  const total = a.sum[0], inp = a.sum[7], out = a.sum[8], read = a.sum[9], write = a.sum[10], raw = a.sum[11];
  const nocache = mixMode === "nocache";
  const shown = Math.max(0, total - (nocache ? read : 0));
  const io = inp + out, cat = {};
  const add = (kind, text, troll = false) => { (cat[kind] = cat[kind] || []).push({ text, troll }); };
  if (!(io > 0) && !(total > 0)) return [];
  const books = PF_BOOKS_SPEC.map(([key, amount]) => [t(key), amount]);
  const heights = PF_HEIGHTS_SPEC.map(([key, amount]) => [t(key), amount]);
  const distances = PF_DISTANCES_SPEC.map(([key, amount]) => [t(key), amount]);

  const cacheRate = pfCacheRate(a);
  if (nocache) {
    const barTotal = inp + out + write;
    const inpPct = barTotal > 0 ? 100 * inp / barTotal : 0;
    const outPct = barTotal > 0 ? 100 * out / barTotal : 0;
    const wrPct = barTotal > 0 ? 100 * write / barTotal : 0;
    if (read > 0 && shown > 0) {
      add("desglose", t("pf.fun.nc.hide1", { read: compact(read), shown: compact(shown) }), true);
      add("desglose", t("pf.fun.nc.hide2", { read: compact(read), shown: compact(shown) }), true);
      add("desglose", t("pf.fun.nc.hide3", { total: compact(total), shown: compact(shown) }), true);
      const wrTail = write > 0 ? t("pf.fun.nc.wrTail", { wrPct: pfPct(wrPct, 1) }) : "";
      add("desglose", t("pf.fun.nc.hide4", { shown: compact(shown), inpPct: pfPct(inpPct, 1), outPct: pfPct(outPct, 1), wrTail }), false);
      add("desglose", t("pf.fun.nc.hide5", { shown: compact(shown), inpPct: pfPct(inpPct, 1) }), false);
    } else if (shown > 0) {
      add("desglose", t("pf.fun.nc.noRead1", { shown: compact(shown) }), true);
      add("desglose", t("pf.fun.nc.noRead2", { shown: compact(shown) }), true);
    }
    if (write > 0 && barTotal > 0) {
      if (wrPct >= 30) {
        add("desglose", t("pf.fun.nc.wrHigh1", { wrPct: pfPct(wrPct, 1), write: compact(write) }), true);
        add("desglose", t("pf.fun.nc.wrHigh2", { wrPct: pfPct(wrPct, 1), write: compact(write) }), true);
      } else if (wrPct >= 10) {
        add("desglose", t("pf.fun.nc.wrMid", { wrPct: pfPct(wrPct, 1), write: compact(write) }), false);
      }
    }
    if (inp > 0 && out > 0) {
      if (inp / out >= 8) {
        const ratio = pfTimes(inp / out);
        add("ratio", t("pf.fun.nc.inHuge1", { inp: compact(inp), out: compact(out), ratio }), true);
        add("ratio", t("pf.fun.nc.inHuge2", { inpPct: pfPct(inpPct, 1), outPct: pfPct(outPct, 1) }), true);
        add("ratio", t("pf.fun.nc.inHuge3", { ratio }), true);
      } else if (inp / out >= 2.5) {
        const ratio = pfTimes(inp / out);
        add("ratio", t("pf.fun.nc.inHigh1", { inp: compact(inp), inpPct: pfPct(inpPct, 1), out: compact(out), outPct: pfPct(outPct, 1) }), true);
        add("ratio", t("pf.fun.nc.inHigh2", { ratio }), true);
        add("ratio", t("pf.fun.nc.inHigh3", { out: compact(out), inp: compact(inp), ratio }), false);
      } else if (out / inp >= 2.5) {
        const ratio = pfTimes(out / inp);
        add("ratio", t("pf.fun.nc.outHigh1", { out: compact(out), outPct: pfPct(outPct, 1), inp: compact(inp) }), true);
        add("ratio", t("pf.fun.nc.outHigh2", { ratio }), true);
        add("ratio", t("pf.fun.nc.outHigh3", { ratio, out: compact(out), inp: compact(inp) }), true);
      } else if (out / inp >= 1.4) {
        const ratio = pfTimes(out / inp);
        add("ratio", t("pf.fun.nc.outMid1", { ratio, out: compact(out), inp: compact(inp) }), true);
        add("ratio", t("pf.fun.nc.outMid2", { ratio, out: compact(out), inp: compact(inp) }), false);
      } else {
        add("ratio", t("pf.fun.nc.even1", { inpPct: pfPct(inpPct, 1), outPct: pfPct(outPct, 1) }), true);
        add("ratio", t("pf.fun.nc.even2", { inp: compact(inp), out: compact(out) }), false);
      }
    }
    if (write > read && write > 5e4) add("ratio", t("pf.fun.nc.wrTragedy", { write: compact(write) }), true);
    if (raw > 0 && shown > 0 && raw / shown >= .4) {
      add("ratio", t("pf.fun.nc.rawHigh", { rawPct: pfPct(100 * raw / shown), raw: compact(raw) }), true);
    }
    const v = shown > 0 ? shown : total;
    const vc = compact(v);
    if (v < 1e5) {
      add("volumen", t("pf.fun.nc.vol1a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol1b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol1c", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol1d", { v: vc }), false);
    } else if (v < 2e6) {
      add("volumen", t("pf.fun.nc.vol2a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol2b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol2c", { v: vc }), true);
    } else if (v < 2e7) {
      add("volumen", t("pf.fun.nc.vol3a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol3b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol3c", { v: vc }), true);
    } else if (v < 1e8) {
      add("volumen", t("pf.fun.nc.vol4a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol4b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol4c", { v: vc }), true);
    } else if (v < 5e8) {
      add("volumen", t("pf.fun.nc.vol5a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol5b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol5c", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol5d", { v: vc }), true);
    } else {
      add("volumen", t("pf.fun.nc.vol6a", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol6b", { v: vc }), true);
      add("volumen", t("pf.fun.nc.vol6c", { v: vc }), true);
    }
    if (io > 0) {
      const fits = pfFits(books, io);
      if (!fits.length) fits.push([...books].reverse().find(([, amount]) => io >= amount) || books[0]);
      const forms = [
        [(x, name) => t("pf.fun.nc.book1", { io: compact(io), x, name }), true],
        [(x, name) => t("pf.fun.nc.book2", { io: compact(io), x, name }), true],
        [(x, name) => t("pf.fun.nc.book3", { io: compact(io), x, name }), false],
      ];
      pfSpread(fits, 3).forEach(([name, amount], i) => {
        const [fn, troll] = forms[i % forms.length];
        add("obras", fn(pfTimes(io / amount), name), troll);
      });
    }
    if (out > 0) {
      const words = out * PF_WORDS_PER_TOKEN;
      const work = words / 40 / 60 / 8;
      const workText = work >= 440
        ? `${decimalFormat.format(work / 220)} ${t("common.workingYears")}`
        : pfPlural(Math.max(1, work), t("common.workdayOne"), t("common.workdayMany"));
      add("tiempo", t("pf.fun.nc.type", { out: compact(out), work: workText }), true);
      add("tiempo", t("pf.fun.nc.read", { out: compact(out), span: pfSpan(words / 250 * 60) }), true);
    }
    if (io > 0) {
      const pages = io / PF_TOKENS_PER_PAGE, pile = pages * .05 / 1000;
      const tall = [...heights].reverse().find(([, h]) => pile >= h);
      const tail = tall
        ? (pile / tall[1] >= 2 ? t("pf.fun.nc.pileMulti", { times: pfTimes(pile / tall[1]), name: tall[0] }) : t("pf.fun.nc.pileTaller", { name: tall[0] }))
        : "";
      const end = pile >= 50 ? t("pf.fun.nc.pileTroll") : ".";
      add("papel", t("pf.fun.nc.pile", { io: compact(io), pages: integerFormat.format(Math.max(1, pages)), height: pfMeters(pile), tail, end }), pile >= 50);
    }
  } else {
    if (cacheRate !== null) {
      const pct = pfPct(cacheRate, 1);
      const rc = compact(read);
      if (cacheRate >= 95) {
        add("desglose", t("pf.fun.c.cr95a", { pct, read: rc }), true);
        add("desglose", t("pf.fun.c.cr95b", { pct }), true);
        add("desglose", t("pf.fun.c.cr95c", { pct }), true);
        add("desglose", t("pf.fun.c.cr95d", { pct, read: rc }), true);
        add("desglose", t("pf.fun.c.cr95e", { pct }), true);
        add("desglose", t("pf.fun.c.cr95f", { pct, read: rc }), false);
      } else if (cacheRate >= 85) {
        add("desglose", t("pf.fun.c.cr85a", { pct }), true);
        add("desglose", t("pf.fun.c.cr85b", { pct, read: rc }), true);
        add("desglose", t("pf.fun.c.cr85c", { pct }), true);
        add("desglose", t("pf.fun.c.cr85d", { pct, read: rc }), false);
      } else if (cacheRate >= 60) {
        add("desglose", t("pf.fun.c.cr60a", { pct }), true);
        add("desglose", t("pf.fun.c.cr60b", { pct }), true);
        add("desglose", t("pf.fun.c.cr60c", { pct, read: rc }), false);
      } else if (cacheRate >= 20) {
        add("desglose", t("pf.fun.c.cr20a", { pct }), true);
        add("desglose", t("pf.fun.c.cr20b", { pct }), true);
        add("desglose", t("pf.fun.c.cr20c", { pct }), true);
        add("desglose", t("pf.fun.c.cr20d", { pct, read: rc }), false);
      } else if (cacheRate > 0) {
        add("desglose", t("pf.fun.c.crLow1", { pct }), true);
        add("desglose", t("pf.fun.c.crLow2", { pct }), true);
        add("desglose", t("pf.fun.c.crLow3", { pct }), true);
      } else if (inp > 0) {
        add("desglose", t("pf.fun.c.crZero1"), true);
        add("desglose", t("pf.fun.c.crZero2"), true);
        add("desglose", t("pf.fun.c.crZero3", { inp: compact(inp) }), false);
      }
    }
    if (read > 0 && io > 0 && read / io >= 10) {
      add("ratio", t("pf.fun.c.reread1", { io: compact(io), ratio: pfTimes(read / io), read: compact(read) }), true);
      add("ratio", t("pf.fun.c.reread2", { pct: pfPct(100 * read / total, 1), inp: compact(inp), out: compact(out) }), true);
    } else if (inp > 0 && out > 0) {
      if (inp / out >= 4) {
        const ratio = pfTimes(inp / out);
        add("ratio", t("pf.fun.c.in4a", { ratio, inp: compact(inp), out: compact(out) }), true);
        add("ratio", t("pf.fun.c.in4b", { ratio }), true);
      } else if (out / inp >= 2) {
        add("ratio", t("pf.fun.c.out2", { ratio: pfTimes(out / inp), out: compact(out), inp: compact(inp) }), true);
      } else {
        add("ratio", t("pf.fun.c.even", { inp: compact(inp), out: compact(out), total: compact(total) }), false);
      }
    }
    if (write > 0 && read / write >= 50) {
      const ratio = pfTimes(read / write);
      add("ratio", t("pf.fun.c.wr50a", { write: compact(write), ratio }), true);
      add("ratio", t("pf.fun.c.wr50b", { write: compact(write), ratio, read: compact(read) }), true);
      add("ratio", t("pf.fun.c.wr50c", { ratio, read: compact(read) }), false);
    } else if (write > 0 && read / write >= 15) {
      add("ratio", t("pf.fun.c.wr15", { ratio: pfTimes(read / write) }), true);
    } else if (write > read && write > 5e4) {
      add("ratio", t("pf.fun.c.wrMore1", { write: compact(write), read: compact(read) }), true);
      add("ratio", t("pf.fun.c.wrMore2", { write: compact(write), read: compact(read) }), true);
    }
    if (raw > 0 && raw / total >= .4) {
      const pct = pfPct(100 * raw / total);
      add("ratio", t("pf.fun.c.raw1", { pct, total: compact(total) }), true);
      add("ratio", t("pf.fun.c.raw2", { pct, raw: compact(raw) }), true);
    }
    const tc = compact(total);
    if (total < 1e5) {
      add("volumen", t("pf.fun.c.vol1a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol1b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol1c", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol1d", { total: tc }), false);
    } else if (total < 2e6) {
      add("volumen", t("pf.fun.c.vol2a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol2b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol2c", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol2d", { total: tc }), false);
    } else if (total < 5e7) {
      add("volumen", t("pf.fun.c.vol3a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol3b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol3c", { total: tc }), true);
    } else if (total < 5e8) {
      add("volumen", t("pf.fun.c.vol4a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol4b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol4c", { total: tc }), true);
    } else if (total < 2.5e9) {
      add("volumen", t("pf.fun.c.vol5a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol5b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol5c", { total: tc }), true);
    } else {
      add("volumen", t("pf.fun.c.vol6a", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol6b", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol6c", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol6d", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol6e", { total: tc }), true);
      add("volumen", t("pf.fun.c.vol6f", { total: tc }), true);
    }
    if (io > 0) {
      const fits = pfFits(books, io);
      if (!fits.length) fits.push([...books].reverse().find(([, amount]) => io >= amount) || books[0]);
      const forms = [
        [(x, name) => t("pf.fun.c.book1", { io: compact(io), x, name }), true],
        [(x, name) => t("pf.fun.c.book2", { x, name }), false],
        [(x, name) => t("pf.fun.c.book3", { io: compact(io), x, name }), true],
        [(x, name) => t("pf.fun.c.book4", { io: compact(io), x, name }), false],
      ];
      pfSpread(fits, 4).forEach(([name, amount], i) => {
        const [fn, troll] = forms[i % forms.length];
        add("obras", fn(pfTimes(io / amount), name), troll);
      });
    }
    if (out > 0) {
      const words = out * PF_WORDS_PER_TOKEN;
      add("tiempo", t("pf.fun.c.audio", { out: compact(out), span: pfSpan(words / 150 * 60) }), false);
      const work = words / 40 / 60 / 8;
      const workText = work >= 440
        ? `${decimalFormat.format(work / 220)} ${t("common.workingYears")}`
        : pfPlural(Math.max(1, work), t("common.workdayOne"), t("common.workdayMany"));
      add("tiempo", t("pf.fun.c.type", { out: compact(out), work: workText }), true);
      if (a.agentSeconds > 600) {
        const wpm = words / (a.agentSeconds / 60);
        if (wpm >= 40) add("tiempo", t("pf.fun.c.wpm", { wpm: integerFormat.format(wpm), times: pfTimes(wpm / 40) }), true);
      }
    }
    if (io > 0) {
      const line = io * 4 * .0025;
      const far = [...distances].reverse().find(([, d]) => line >= d);
      const tail = far
        ? (line / far[1] >= 2 ? t("pf.fun.c.lineMulti", { times: pfTimes(line / far[1]), name: far[0] }) : t("pf.fun.c.lineFar", { name: far[0] }))
        : ".";
      add("papel", t("pf.fun.c.line", { io: compact(io), dist: pfMeters(line), tail }), false);
    }
  }

  const order = ["desglose", "volumen", "ratio", "obras", "tiempo", "papel"];
  const lines = [];
  for (let i = 0; order.some(k => cat[k] && cat[k][i]); i++) {
    for (const k of order) {
      const item = cat[k] && cat[k][i];
      if (item && (!trollOnly || item.troll)) lines.push(item.text);
    }
  }
  return lines.length || !trollOnly ? lines : pfFunLines(a, { trollOnly: false, mix: mixMode });
}

export function pfFunLine(a, opts = {}) {
  const mixMode = opts.mix || state.pfState.mix;
  return pfPick(pfFunLines(a, { ...opts, mix: mixMode }), a, mixMode === "nocache" ? 1 : 0);
}

export function pfWater(a) { return state.waterScope === "direct" ? a.sum[5] : a.sum[6]; }
export function pfCacheRate(a) {
  const prompt = a.sum[7] + a.sum[9] + a.sum[10];
  return prompt > 0 ? 100 * a.sum[9] / prompt : null;
}
export function pfCacheTier(rate) {
  if (rate === null) return t("pf.noBreakdown");
  if (rate >= 95) return t("pf.cacheElite");
  if (rate >= 85) return t("pf.cacheVeryHigh");
  if (rate >= 60) return t("pf.cacheGood");
  return t("pf.cacheImprovable");
}
function pfOutput(a) {
  const known = a.sum[0] - a.sum[11];
  return {
    share: known > 0 ? 100 * a.sum[8] / known : null,
    generative: a.sum[7] + a.sum[8] > 0 ? 100 * a.sum[8] / (a.sum[7] + a.sum[8]) : null,
  };
}
function pfAverage(a) {
  const avg = a.sum[0] / a.span;
  if (!a.previous) return { avg, note: t("pf.avgPerActiveDay", { tokens: compact(a.sum[0] / Math.max(1, a.active)) }) };
  if (!a.previous.tokens) return { avg, note: t("pf.noActivityIn", { label: a.previous.label }) };
  const ratio = avg / a.previous.avg;
  return {
    avg, ratio,
    note: ratio >= 1.05 ? t("pf.moreThan", { ratio: decimalFormat.format(ratio), label: a.previous.label })
      : ratio <= .95 ? t("pf.lessThan", { pct: integerFormat.format(100 - 100 * ratio), label: a.previous.label })
        : t("pf.sameAs", { label: a.previous.label }),
  };
}

export function pfRoiText(a) {
  const r = a.roi;
  const paid = r.plans.map(({ st, plan }) => (a.streams.filter(o => o.service === st.service).length > 1 ? pfAccount(st) + " " : "") + plan.label);
  if (r.cost > 0) {
    const times = r.value / r.cost;
    const formattedTimes = times >= 10 ? integerFormat.format(times) : decimalFormat.format(times);
    return {
      big: "×" + formattedTimes,
      line: t("pf.roiTimes", { times: formattedTimes }),
      sub: t("pf.roiSub", { plans: [...new Set(paid)].join(" + "), cost: money(r.cost), value: costText(r.value, r.unpriced, 1) }),
    };
  }
  if (r.free.length) {
    return {
      big: t("pf.roiFree"),
      line: t("pf.roiFreeLine", { value: costText(r.value, r.unpriced, 1) }),
      sub: t("pf.roiFreeSub"),
    };
  }
  return { big: "×?", line: t("pf.roiUnknownLine"), sub: t("pf.roiUnknownSub") };
}

function pfMissing(a, measure, { skipSilent = false } = {}) {
  const missing = a.streams.filter(st => (a.streamTokens.get(st.name) || 0) > 0 && !(st.measures || []).includes(measure)
      && !(skipSilent && !(st.measures || []).length))
    .map(st => PF_SERVICES[st.service].label);
  return [...new Set(missing)];
}
function pfMeasured(a, measure) {
  return a.streams.some(st => (st.measures || []).includes(measure) && (a.streamTokens.get(st.name) || 0) > 0);
}
export function pfMcpName(server) {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-/i.test(server) ? t("pf.mcpConnector", { id: server.slice(0, 8) }) : server;
}

const TIER_MAP = {
  "rápidos": "fast",
  "equilibrados": "balanced",
  "avanzados": "advanced",
  "sin datos": "unknown",
};
function pfTierKey(name) {
  const known = state.data?.profile?.modelTiers?.[name];
  if (known) return TIER_MAP[known.tier] || "unknown";
  const n = name.toLowerCase();
  if (/haiku|flash|lite|(^|[\s-])(mini|nano)\b|spark|gemma/.test(n)) return "fast";
  if (/opus|\bpro\b|ultra|\bo[134]\b/.test(n)) return "advanced";
  if (/sonnet/.test(n)) return "balanced";
  return "unknown";
}
function pfTierInfo(name) {
  const info = state.data?.profile?.modelTiers?.[name];
  const key = pfTierKey(name);
  const labelSing = t(`pf.tierSing.${key}`);
  if (!info) return t(`pf.tier.${key}`);
  if (info.by === "nombre") return t("pf.tierByName", { tier: labelSing });
  if (info.price !== null && info.price !== undefined) {
    const price = decimalFormat.format(info.price);
    return info.by === "precio"
      ? t("pf.tierByPrice", { tier: labelSing, price })
      : t("pf.tierByOther", { tier: labelSing, price });
  }
  return t("pf.tierUnknown");
}

export function pfEvolution(a) {
  if (!a.previous) return null;
  if (!a.previous.tokens) return a.sum[0] ? { text: t("pf.noActivityInCap", { label: a.previous.label }), cls: "up" } : null;
  const change = 100 * (a.sum[0] / a.previous.tokens - 1);
  if (Math.abs(change) < 1) return { text: t("pf.similarTo", { label: a.previous.label }), cls: "" };
  const pct = Math.abs(change) >= 1000
    ? `×${decimalFormat.format(a.sum[0] / a.previous.tokens)}`
    : t(change > 0 ? "pf.evoMore" : "pf.evoLess", { pct: integerFormat.format(Math.abs(change)) });
  return { text: t("pf.evoVs", { pct, label: a.previous.label }), cls: change > 0 ? "up" : "down" };
}

export function pfWork(a) {
  const when = a.together ? (() => {
    const [key, slot] = a.together.key.split("|");
    const minutes = Number(slot) * 5;
    const time = `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
    return t("pf.workWhen", { day: pfDay(key), time });
  })() : "";
  const delegated = a.sum[0] ? 100 * a.subTokens / a.sum[0] : 0;
  return [
    ["agents", "users", t("pf.workAgents"), a.together ? `${a.together.n}` : "—",
      a.together ? [a.together.n === 1 ? t("pf.workAgentOne") : t("pf.workAgentMany"), when] : [t("pf.workNoTimed")], "subagents"],
    ["subagents", "layers", t("pf.workSubagents"), integerFormat.format(a.subSessions),
      [t("pf.workDelegated", { pct: pfPct(delegated, 1) }), t("pf.workSubTokens", { tokens: compact(a.subTokens) })], "subagents"],
    ["hours", "clock", t("pf.workHours"), a.agentSeconds >= 3600 ? `${integerFormat.format(a.agentSeconds / 3600)} h` : pfDuration(a.agentSeconds),
      [t("pf.workHoursParallel"), t("pf.workHoursSessions", { n: integerFormat.format(a.sessions + a.subSessions) })], null],
    ["prompts", "chart", t("pf.workPrompts"), integerFormat.format(a.act.p),
      [a.active ? t("pf.workPerActiveDay", { n: decimalFormat.format(a.act.p / a.active) }) : "—", t("pf.workPromptsSub")], "prompts"],
    ["power", "bolt", t("pf.workPower"), a.act.p ? compact(a.promptTokens / a.act.p) : "—",
      [t("pf.workPowerSub"), ""], "prompts"],
    ["tools", "tools", t("pf.workTools"), integerFormat.format(a.act.t),
      [a.act.p ? t("pf.workPerPrompt", { n: decimalFormat.format(a.act.t / a.act.p) }) : "—", t("pf.workToolsSub")], "tools"],
    ["files", "folder", t("pf.workFiles"), integerFormat.format(a.act.files.size), [t("pf.workFilesSub"), ""], "files"],
    ["compactions", "layers", t("pf.workCompactions"), integerFormat.format(a.act.c), [t("pf.workCompactionsSub"), ""], "compactions"],
    ["limits", "flame", t("pf.workLimits"), integerFormat.format(a.act.l),
      [a.act.l ? t("pf.workLimitsLast", { day: pfDay(a.act.lastLimit) }) : t("pf.workLimitsNone"), t("pf.workLimitsSub")], "limits"],
  ].map(([id, iconName, title, value, lines, measure]) => {
    const measured = !measure || pfMeasured(a, measure);
    const missing = measure ? pfMissing(a, measure) : [];
    const partial = measure ? pfMissing(a, measure, { skipSilent: true }) : [];
    return {
      id, iconName, title, value: measured ? value : "—", measured,
      lines: measured ? lines.filter(Boolean) : [t("pf.workUnavailable", { list: missing.join(", ") })],
      note: measured && partial.length ? t("pf.workMissingPartial", { list: partial.join(", ") }) : "",
    };
  });
}

export function pfKpis(a) {
  const cache = pfCacheRate(a), out = pfOutput(a), avg = pfAverage(a);
  const avgMsgs = a.sessions ? a.sessionMessages / a.sessions : 0;
  const kind = avgMsgs >= 60 ? t("pf.sessionDense") : avgMsgs < 15 ? t("pf.sessionShort") : t("pf.sessionBalanced");
  return [
    [compact(a.sum[0]), t("pf.kpiTotal"), a.range.label],
    [compact(avg.avg), t("pf.kpiAvg"), avg.note],
    [cache === null ? "—" : pfPct(cache, 1), t("pf.kpiCache"), pfCacheTier(cache)],
    [out.share === null ? "—" : pfPct(out.share, 1), t("pf.kpiOut"), out.generative === null ? "—" : t("pf.kpiOutSub", { pct: pfPct(out.generative) })],
    [a.sessions ? compact(a.sessionTokens / a.sessions) : "—", t("pf.kpiSession"),
      !a.sessions ? t("pf.kpiNoSessions") : t("pf.kpiSessionAvg", { msgs: integerFormat.format(avgMsgs), kind })],
  ];
}

export function pfRecords(a) {
  const L = a.longest, top = a.maxDay && Object.entries(a.maxDay.d.str).sort((x, y) => y[1] - x[1])[0];
  const toGo = a.record - a.current;
  return {
    session: L ? {
      value: pfDuration(L.s[2]),
      lines: [
        t("pf.recSessionLine1", { tokens: compact(L.s[4]), msgs: integerFormat.format(L.s[5]) }),
        `${L.s[6] || "—"} · ${localizeServerName(L.stream.name)}`,
        t("pf.recSessionLine3", { day: pfDay(L.s[0]), span: pfDuration(L.s[3]) }),
      ],
    } : null,
    day: a.maxDay ? {
      value: compact(a.maxDay.t),
      lines: [
        pfLongDay(a.maxDay.key),
        t("pf.recDayDom", { name: localizeServerName(top[0]), pct: integerFormat.format(100 * top[1] / a.maxDay.t) }),
        t("pf.recDayLine3", { msgs: integerFormat.format(a.maxDay.d.v[1]), cost: costText(a.maxDay.d.v[2], a.maxDay.d.v[3], a.maxDay.t - a.maxDay.d.v[3]) }),
      ],
    } : null,
    streak: {
      current: a.current, record: a.record, best: a.best,
      note: !a.record ? t("pf.recNoActivityShort")
        : a.current >= a.record ? t("pf.recStreakAtRecord")
          : toGo + 1 === 1 ? t("pf.recStreakOneToGo")
            : t("pf.recStreakManyToGo", { n: toGo + 1 }),
    },
    active: { active: a.active, span: a.span, pct: 100 * a.active / a.span },
  };
}

export function pfWindow(a) {
  let start, end;
  if (a.range.year) { start = a.range.year + "-01-01"; end = a.range.year + "-12-31"; }
  else {
    end = a.today;
    start = pfShift(end, -364);
    if (a.range.all && a.range.start < start) start = a.range.start;
  }
  const offset = (pfDate(start).getDay() + 6) % 7;
  start = pfShift(start, -offset);
  const weeks = Math.ceil((pfDiff(start, end) + 1) / 7);
  return { start, end, weeks };
}

export function pfThresholds(values) {
  const sorted = values.filter(v => v > 0).sort((x, y) => x - y);
  if (!sorted.length) return [];
  return [.2, .4, .6, .8].map(q => sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))]);
}
export function pfLevelOf(v, th) {
  if (!(v > 0)) return -1;
  let level = 0;
  while (level < th.length && v > th[level]) level++;
  return Math.min(level, 4);
}

export function pfCells(a, win, onlyRange = false) {
  const cells = [];
  const offset = onlyRange ? Math.max(0, pfDiff(win.start, a.range.start)) : 0;
  const cursor = pfDate(win.start);
  cursor.setDate(cursor.getDate() + offset);
  for (let i = offset; i < win.weeks * 7; i++) {
    const key = dateKey(cursor);
    if (key > a.today || key > win.end) break;
    const d = a.days.get(key);
    cells.push({
      key, col: Math.floor(i / 7), row: i % 7, t: d?.v[0] || 0,
      inRange: key >= a.range.start && key <= a.range.end,
    });
    cursor.setDate(cursor.getDate() + 1);
  }
  return cells;
}

export function pfMonthMarks(win) {
  const marks = [];
  const cursor = pfDate(win.start);
  if (cursor.getDate() !== 1) cursor.setMonth(cursor.getMonth() + 1, 1);
  while (dateKey(cursor) <= win.end) {
    const col = Math.floor(pfDiff(win.start, dateKey(cursor)) / 7);
    marks.push({ col, label: pfMonthFormat.format(cursor).replace(".", "") });
    cursor.setMonth(cursor.getMonth() + 1);
  }
  return marks;
}

function pfCumulative(a) {
  const points = [];
  let acc = 0;
  const cursor = pfDate(a.range.start);
  for (let i = 0; i < a.span; i++) {
    const key = dateKey(cursor);
    acc += a.days.get(key)?.v[0] || 0;
    points.push([key, acc]);
    cursor.setDate(cursor.getDate() + 1);
  }
  const reached = PF_MILESTONES.filter(m => m <= acc).slice(-4)
    .map(m => ({ value: m, key: points.find(p => p[1] >= m)?.[0] }));
  const next = PF_MILESTONES.find(m => m > acc);
  return { points, total: acc, reached, next };
}

let pfPlotInfo = null, pfTipKey = null;
function pfBar(x, y, w, h, r) {
  r = Math.min(r, h);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

export function renderProfilePlot(a) {
  const box = byId("pfPlot");
  if (byId("pfUsagePanel").hidden) return;
  pfHideTip();
  if (!a.active) {
    pfPlotInfo = null;
    box.tabIndex = -1;
    box.innerHTML = `<p class="empty">${esc(t("pf.plotEmpty"))}</p>`;
    byId("pfLegend").replaceChildren();
    return;
  }
  const win = pfWindow(a);
  const cumulative = state.pfState.mode === "cumulative";
  const cells = cumulative ? [] : pfCells(a, win, true);
  const color = a.color;
  const top = 20, width = box.clientWidth || 900;
  let height = 190, svgW = width;
  let months = "", body = "", legend = "";
  const info = { points: null, cum: null };
  const emptyCell = pfEmptyCellColor();

  if (state.pfState.mode === "weekly" || (state.pfState.mode === "daily" && a.span <= 90)) {
    const weekly = state.pfState.mode === "weekly";
    const groups = [];
    for (const c of cells) {
      if (!weekly || groups.at(-1)?.col !== c.col) groups.push({ key: c.key, col: c.col, value: 0 });
      const group = groups.at(-1);
      group.end = c.key;
      group.value += c.t;
    }
    if (weekly) info.weeks = new Map(groups.map(g => [g.col, g]));
    const max = groups.reduce((m, g) => Math.max(m, g.value), 0);
    const left = 54, h = 126, base = h + 8;
    height = base + 27;
    svgW = Math.max(width, left + groups.length * 9);
    const step = (svgW - left) / Math.max(1, groups.length);
    const bar = Math.min(64, step * .7), skip = Math.ceil(58 / step);
    body = [0, .5, 1].map(f => {
      const y = base - h * f;
      return `<line x1="${left}" y1="${y}" x2="${svgW}" y2="${y}" stroke="var(--border)"/>
        <text x="${left - 9}" y="${y + 4}" text-anchor="end">${max || !f ? compact(max * f) : ""}</text>`;
    }).join("") + groups.map(({ key, col, value }, i) => {
      const x = left + i * step, center = x + step / 2;
      const bh = value ? Math.max(2, h * value / max) : 0;
      const label = (groups.length - 1 - i) % skip === 0;
      const attr = weekly ? `data-w="${col}"` : `data-k="${key}"`;
      return `<g class="pf-bar"><rect ${attr} x="${x}" y="0" width="${step}" height="${base}" fill="transparent"/>
        <path d="${pfBar(center - bar / 2, base - bh, bar, bh, Math.min(5, bar / 2))}" fill="${color}" pointer-events="none"/>
        ${label ? `<text x="${Math.min(center, svgW - 25)}" y="${base + 19}" text-anchor="middle">${esc(pfDay(key))}</text>` : ""}</g>`;
    }).join("");
    legend = esc(weekly ? t("pf.plotWeeklyLegend") : t("pf.plotDailyLegend"));
  } else if (state.pfState.mode === "daily") {
    const levels = PF_LEVELS.map(ratio => mix(emptyCell, color, ratio));
    const th = pfThresholds(cells.map(c => c.t));
    const labelW = 30, first = cells[0].col, last = cells.at(-1).col;
    const weeks = last - first + 1;
    const rows = Math.min(3, Math.ceil(weeks * 10 / Math.max(1, width - labelW)));
    const columns = Math.ceil(weeks / rows);
    const cell = Math.max(9, Math.min(24, (width - labelW) / columns));
    const size = cell - Math.max(2, Math.round(cell * .16)), rx = Math.max(1.5, size * .26);
    const rowHeight = top + 7 * cell + 10;
    height = rows * rowHeight - 10;
    svgW = labelW + columns * cell;
    const x = col => labelW + ((col - first) % columns) * cell;
    const y = col => Math.floor((col - first) / columns) * rowHeight;
    const weekdays = pfWeekdays();
    months = pfMonthMarks(win).filter(m => m.col >= first && m.col <= last).map(m =>
      `<text x="${Math.min(x(m.col), svgW - 25)}" y="${y(m.col) + 12}">${esc(m.label)}</text>`).join("");
    body = Array.from({ length: rows }, (_, row) => weekdays.map((w, r) =>
      w ? `<text x="0" y="${row * rowHeight + top + r * cell + size * .8}">${esc(w)}</text>` : "").join("")).join("") +
      cells.map(c => {
        const lv = pfLevelOf(c.t, th);
        return `<rect data-k="${c.key}" x="${x(c.col)}" y="${y(c.col) + top + c.row * cell}" width="${size}" height="${size}" rx="${rx}"
          fill="${lv < 0 ? emptyCell : levels[lv]}"/>`;
      }).join("");
    const max = cells.reduce((m, c) => Math.max(m, c.t), 0);
    legend = `<span>0</span><i style="background:${emptyCell}"></i>${levels.map(l => `<i style="background:${l}"></i>`).join("")}<span>${compact(max)}</span>`;
  } else {
    const cum = pfCumulative(a), pts = cum.points;
    const left = 64;
    const h = height - top - 6, plotW = svgW - left - 8;
    const max = Math.max(cum.total, cum.reached.at(-1)?.value || 0, 1);
    const x = i => left + (i / Math.max(1, pts.length - 1)) * plotW;
    const y = v => top + h - h * v / max;
    const line = pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[1]).toFixed(1)}`).join("");
    const span = pts.length;
    const skip = Math.max(1, Math.ceil(span * (span > 365 ? 84 : 62) / plotW));
    const locale = getLocale();
    const milestoneStroke = css("--pf-milestone-line") || "#ffffff26";
    const crossStroke = css("--pf-crosshair") || "#ffffff55";
    months = pts.map(([key], i) => {
      if ((span - 1 - i) % skip) return "";
      const label = span > 365 ? pfDate(key).toLocaleDateString(locale, { month: "short", year: "2-digit" }) : pfDay(key);
      return `<text x="${x(i)}" y="12" text-anchor="${i === span - 1 ? "end" : "middle"}">${esc(label)}</text>`;
    }).join("");
    let lastLabel = top + h;
    const marks = cum.reached.map(m => {
      const i = pts.findIndex(p => p[0] === m.key);
      const showLabel = lastLabel - y(m.value) >= 15;
      if (showLabel) lastLabel = y(m.value);
      return `<line x1="${left}" x2="${left + plotW}" y1="${y(m.value)}" y2="${y(m.value)}" stroke="${milestoneStroke}" stroke-dasharray="3 5"/>
        ${showLabel ? `<text x="${left - 8}" y="${y(m.value) + 4}" text-anchor="end">${compact(m.value)}</text>` : ""}
        <circle cx="${x(i)}" cy="${y(m.value)}" r="4.5" fill="${color}" stroke="var(--card)" stroke-width="2"/>`;
    }).join("");
    body = `<defs><linearGradient id="pfFill" x2="0" y2="1"><stop offset="0" stop-color="${color}" stop-opacity=".35"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>
      <path d="${line}L${x(pts.length - 1).toFixed(1)},${top + h}L${x(0)},${top + h}Z" fill="url(#pfFill)"/>
      ${marks}
      <path d="${line}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/>
      <line id="pfCross" x1="0" x2="0" y1="${top}" y2="${top + h}" stroke="${crossStroke}" stroke-width="1" visibility="hidden"/>
      <rect id="pfHit" x="${left}" y="${top}" width="${plotW}" height="${h}" fill="transparent"/>
      <text x="${left - 8}" y="${top + h}" text-anchor="end">0</text>`;
    info.points = pts;
    info.cum = { left, plotW };
    const reachedText = cum.reached.length
      ? t("pf.plotMilestones", { list: cum.reached.map(m => t("pf.plotMilestoneAt", { value: compact(m.value), day: pfDay(m.key) })).join(" · ") })
      : t("pf.plotNoMilestones");
    const nextText = cum.next ? t("pf.plotNextMilestone", { next: compact(cum.next), left: compact(cum.next - cum.total) }) : "";
    legend = `<span>${esc(reachedText + nextText)}</span>`;
  }
  const aria = t("pf.plotSvgAria", { label: a.range.label, tokens: compact(a.sum[0]), active: a.active });
  box.innerHTML = `<svg width="${svgW}" height="${height}" role="img" aria-label="${esc(aria)}">${months}${body}</svg>`;
  pfPlotInfo = info;
  pfTipKey = null;
  byId("pfLegend").innerHTML = legend;
  box.tabIndex = 0;
  if (box.scrollWidth > box.clientWidth) box.scrollLeft = box.scrollWidth;
}

function pfTipHtml(title, key) {
  const d = state.pfLast.days.get(key);
  const rows = Object.entries(d?.svc || {}).filter(([, val]) => val).sort((x, y) => y[1] - x[1])
    .map(([s, val]) => `<div><span>${dot(PF_SERVICES[s].color())}${PF_SERVICES[s].label}</span><span>${compact(val)}</span></div>`).join("");
  return `<b>${esc(title)}</b><div><span>${esc(t("common.tokens"))}</span><span>${compact(d?.v[0] || 0)}</span></div>${rows}` +
    (d?.v[1] ? `<div><span>${esc(t("common.messages"))}</span><span>${integerFormat.format(d.v[1])}</span></div>` : "") +
    (d?.v[0] ? `<div><span>${esc(t("common.apiValue"))}</span><span>${esc(costText(d.v[2], d.v[3], d.v[0] - d.v[3]))}</span></div>` : "");
}

function pfShowTip(html, event, key = null) {
  const tip = byId("pfTip"), box = tip.parentElement.getBoundingClientRect();
  if (key === null || key !== pfTipKey || tip.hidden) tip.innerHTML = html;
  pfTipKey = key;
  tip.hidden = false;
  const x = Math.min(event.clientX - box.left + 14, box.width - tip.offsetWidth - 8);
  const y = event.clientY - box.top - tip.offsetHeight - 12;
  tip.style.left = Math.max(8, x) + "px";
  tip.style.top = (y < 8 && event.clientY + tip.offsetHeight + 18 <= innerHeight ? event.clientY - box.top + 18 : y) + "px";
}

function pfHover(event) {
  if (!state.pfLast || !pfPlotInfo) return;
  const target = event.target;
  const tip = byId("pfTip");
  if (pfPlotInfo.selected !== target) {
    pfPlotInfo.selected?.classList.remove("pf-point");
    pfPlotInfo.selected = null;
  }
  const same = key => key === pfTipKey && !tip.hidden;
  if (target.dataset?.k) {
    const key = "k" + target.dataset.k;
    return pfShowTip(same(key) ? "" : pfTipHtml(pfLongDay(target.dataset.k), target.dataset.k), event, key);
  }
  if (target.dataset?.w !== undefined && target.dataset.w !== "") {
    const key = "w" + target.dataset.w;
    if (same(key)) return pfShowTip("", event, key);
    const group = pfPlotInfo.weeks.get(Number(target.dataset.w));
    const dates = group.key === group.end ? pfDay(group.key) : `${pfDay(group.key)} – ${pfDay(group.end)}`;
    return pfShowTip(`<b>${esc(dates)}</b><div><span>${esc(t("common.tokens"))}</span><span>${compact(group.value)}</span></div>`, event, key);
  }
  if (target.id === "pfHit") {
    const pts = pfPlotInfo.points || [];
    const { left, plotW } = pfPlotInfo.cum;
    const rect = target.getBoundingClientRect();
    const i = Math.max(0, Math.min(pts.length - 1, Math.round((event.clientX - rect.left) / rect.width * (pts.length - 1))));
    const key = "c" + i;
    if (same(key)) return pfShowTip("", event, key);
    const cross = byId("pfCross");
    const x = left + (i / Math.max(1, pts.length - 1)) * plotW;
    cross.setAttribute("x1", x); cross.setAttribute("x2", x); cross.setAttribute("visibility", "visible");
    const day = state.pfLast.days.get(pts[i][0])?.v[0] || 0;
    return pfShowTip(`<b>${esc(pfDay(pts[i][0]))}</b><div><span>${esc(t("pf.modeCumulative"))}</span><span>${compact(pts[i][1])}</span></div>` +
      `<div><span>${esc(t("pf.tipThatDay"))}</span><span>${compact(day)}</span></div>`, event, key);
  }
  pfHideTip();
}

export function pfHideTip() {
  if (pfPlotInfo?.selected) {
    pfPlotInfo.selected.classList.remove("pf-point");
    pfPlotInfo.selected = null;
  }
  byId("pfTip").hidden = true;
  byId("pfCross")?.setAttribute("visibility", "hidden");
}

function pfClockSvg(a, size = 260) {
  const c = size / 2, inner = size * .2, outer = size * .44, max = Math.max(...a.hourTokens, 1);
  const pt = (r, deg) => [c + r * Math.sin(deg * Math.PI / 180), c - r * Math.cos(deg * Math.PI / 180)];
  const wedges = a.hourTokens.map((val, h) => {
    const r = inner + (outer - inner) * Math.sqrt(val / max);
    const a0 = h * 15 + 1.2, a1 = (h + 1) * 15 - 1.2;
    const [x0, y0] = pt(inner, a0), [x1, y1] = pt(r, a0), [x2, y2] = pt(r, a1), [x3, y3] = pt(inner, a1);
    const fill = h === a.peak ? a.color : alpha(a.color, val ? .25 + .5 * val / max : .08);
    const title = t("pf.clockWedgeTitle", { h, hNext: h + 1, tokens: compact(val), msgs: integerFormat.format(a.hours[h]) });
    return `<path d="M${x0},${y0}L${x1},${y1}A${r},${r} 0 0 1 ${x2},${y2}L${x3},${y3}A${inner},${inner} 0 0 0 ${x0},${y0}Z" fill="${fill}">
      <title>${esc(title)}</title></path>`;
  }).join("");
  const ringStroke = css("--pf-clock-ring") || "#ffffff12";
  const ring = `<circle cx="${c}" cy="${c}" r="${outer}" fill="none" stroke="${ringStroke}"/>`;
  const labels = [0, 3, 6, 9, 12, 15, 18, 21].map(h => {
    const [x, y] = pt(outer + 14, h * 15 + 7.5);
    return `<text x="${x}" y="${y + 4}" text-anchor="middle">${h}</text>`;
  }).join("");
  const center = a.peak === null ? ""
    : `<text x="${c}" y="${c - 2}" text-anchor="middle" class="pf-clock-big">${a.peak}:00</text><text x="${c}" y="${c + 16}" text-anchor="middle">${esc(t("pf.clockPeak"))}</text>`;
  const aria = a.peak === null ? t("pf.clockSvgAria") : t("pf.clockSvgAriaPeak", { peak: a.peak });
  return `<svg viewBox="-18 -18 ${size + 36} ${size + 36}" width="${size + 36}" height="${size + 36}" role="img" aria-label="${esc(aria)}">${ring}${wedges}${labels}${center}</svg>`;
}

const PF_CHRONO_SPEC = [
  [3, 9], [6, 8], [9, 7], [12, 7], [14, 6], [16, 6], [18, 6], [21, 6], [24, 7],
];

const pfClockTime = epoch => {
  const d = new Date(epoch * 1000);
  return `${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`;
};

function pfHourFacts(a) {
  const ht = a.hourTokens, total = ht.reduce((x, y) => x + y, 0);
  if (!(total > 0)) return [];
  const share = (from, to) => 100 * ht.slice(from, to).reduce((x, y) => x + y, 0) / total;
  const facts = [];
  const night = Math.round(share(0, 6));
  if (night >= 35) {
    facts.push(t("pf.hour.n35a", { night }), t("pf.hour.n35b", { night }), t("pf.hour.n35c", { night }), t("pf.hour.n35d", { night }));
  } else if (night >= 15) {
    facts.push(t("pf.hour.n15a", { night }), t("pf.hour.n15b", { night }), t("pf.hour.n15c", { night }), t("pf.hour.n15d", { night }));
  } else if (night >= 5) {
    facts.push(t("pf.hour.n5a", { night }), t("pf.hour.n5b", { night }));
  } else if (night > 0) {
    facts.push(t("pf.hour.n1", { night }));
  } else {
    facts.push(t("pf.hour.n0a"), t("pf.hour.n0b"));
  }
  const blocks = [
    [t("pf.block.night"), 0, 6],
    [t("pf.block.morning"), 6, 12],
    [t("pf.block.afternoon"), 12, 18],
    [t("pf.block.evening"), 18, 24],
  ];
  const block = blocks.map(([name, from, to]) => [name, from, to, share(from, to)]).sort((x, y) => y[3] - x[3])[0];
  facts.push(t("pf.hour.block", { block: block[0], from: block[1], to: block[2], pct: pfPct(block[3]) }));
  if (block[3] >= 55) facts.push(t("pf.hour.blockDom", { pct: pfPct(block[3]), block: block[0] }));
  const sorted = [...ht].sort((x, y) => y - x);
  let half = 0, acc = 0;
  while (acc < total / 2) acc += sorted[half++];
  if (half <= 2) facts.push(t("pf.hour.half2", { half, unit: half === 1 ? t("common.hourOne") : t("common.hourMany") }));
  else if (half <= 4) facts.push(t("pf.hour.half4", { half }));
  else if (half >= 9) facts.push(t("pf.hour.half9", { half }));
  else if (half >= 8) facts.push(t("pf.hour.half8", { half }));
  const top = Math.round(100 * sorted[0] / total);
  if (top >= 25) facts.push(t("pf.hour.top25", { peak: a.peak, top }));
  else if (top >= 12) facts.push(t("pf.hour.top12", { peak: a.peak, top }));
  else facts.push(t("pf.hour.topLow", { peak: a.peak, top }));

  if (a.sum[0] >= 5e8 && (a.peak < 6 || a.peak >= 22)) {
    facts.push(t("pf.hour.heavyNight1", { tokens: compact(a.sum[0]), peak: a.peak }));
    facts.push(t("pf.hour.heavyNight2", { tokens: compact(a.sum[0]), peak: a.peak }));
  } else if (a.sum[0] < 1e6 && (a.peak < 6 || a.peak >= 22)) {
    facts.push(t("pf.hour.lightNight", { tokens: compact(a.sum[0]), peak: a.peak }));
  } else if (a.sum[0] >= 5e8 && a.peak >= 9 && a.peak < 18) {
    facts.push(t("pf.hour.heavyDay", { tokens: compact(a.sum[0]), peak: a.peak }));
  }

  let gap = null;
  for (let h = 0; h < 24; h++) {
    if (ht[h] || !ht[(h + 23) % 24]) continue;
    let n = 0;
    while (n < 24 && !ht[(h + n) % 24]) n++;
    if (!gap || n > gap.n) gap = { h, n };
  }
  if (gap && gap.n >= 9) {
    const to = (gap.h + gap.n) % 24;
    facts.push(t("pf.hour.gap9a", { from: gap.h, to, n: gap.n }), t("pf.hour.gap9b", { from: gap.h, to }));
  } else if (gap && gap.n >= 5) {
    const to = (gap.h + gap.n) % 24;
    facts.push(t("pf.hour.gap5a", { from: gap.h, to, n: gap.n }), t("pf.hour.gap5b", { from: gap.h, to }));
  } else if (gap && gap.n >= 2) {
    const to = (gap.h + gap.n) % 24;
    facts.push(t("pf.hour.gap2a", { from: gap.h, to, n: gap.n }), t("pf.hour.gap2b", { from: gap.h, to, n: gap.n }));
  } else if (gap && gap.n === 1) {
    facts.push(t("pf.hour.gap1", { from: gap.h }));
  } else if (ht.every(Boolean)) {
    facts.push(t("pf.hour.all24a"), t("pf.hour.all24b"), t("pf.hour.all24c"), t("pf.hour.all24d"));
  }
  const msgPeak = a.hours.some(Boolean) ? a.hours.indexOf(Math.max(...a.hours)) : null;
  if (msgPeak !== null && msgPeak !== a.peak) {
    facts.push(t("pf.hour.msgPeak1", { msgPeak, peak: a.peak }), t("pf.hour.msgPeak2", { msgPeak, peak: a.peak }));
  }
  const week = new Array(7).fill(0);
  for (const [key, d] of a.days) if (key >= a.range.start && key <= a.range.end) week[pfDate(key).getDay()] += d.v[0];
  const weekTotal = week.reduce((x, y) => x + y, 0);
  if (weekTotal > 0) {
    const weekend = Math.round(100 * (week[0] + week[6]) / weekTotal);
    if (weekend >= 35) facts.push(t("pf.hour.wknd35a", { pct: weekend }), t("pf.hour.wknd35b", { pct: weekend }));
    else if (weekend >= 15) facts.push(t("pf.hour.wknd15a", { pct: weekend }), t("pf.hour.wknd15b", { pct: weekend }));
    else if (weekend >= 5) facts.push(t("pf.hour.wknd5", { pct: weekend }));
    else if (a.active >= 10 && a.span >= 14) facts.push(t("pf.hour.wknd0"));
    const dayNames = [0, 1, 2, 3, 4, 5, 6].map(i => t(`common.weekday.${i}`));
    const best = week.indexOf(Math.max(...week));
    const bestPct = pfPct(100 * week[best] / weekTotal);
    if (best === 0 || best === 6) facts.push(t("pf.hour.bestWknd", { day: dayNames[best], pct: bestPct }));
    else if (best === 1) facts.push(t("pf.hour.bestMon", { pct: bestPct }));
    else if (best === 5) facts.push(t("pf.hour.bestFri", { pct: bestPct }));
    else facts.push(t("pf.hour.bestOther", { day: dayNames[best], pct: bestPct }));
    const quiet = week.indexOf(Math.min(...week));
    if (quiet !== best && a.span >= 14) {
      facts.push(t("pf.hour.quietDay", { day: dayNames[quiet], pct: pfPct(100 * week[quiet] / weekTotal) }));
    }
  }
  if (a.longest) {
    const dur = pfDuration(a.longest.s[2]), time = pfClockTime(a.longest.s[1]);
    if (a.longest.s[2] >= 6 * 3600) facts.push(t("pf.hour.sess6", { dur, time }));
    else if (a.longest.s[2] >= 4 * 3600) facts.push(t("pf.hour.sess4", { dur, time }));
    else if (a.longest.s[2] >= 2 * 3600) facts.push(t("pf.hour.sess2", { dur, time }));
    else facts.push(t("pf.hour.sessShort", { dur, time }));
  }
  if (a.sessions && a.active) {
    const perDay = a.sessions / a.active;
    if (perDay >= 8) facts.push(t("pf.hour.perDay8", { n: pfTimes(perDay) }));
    else if (perDay >= 5) facts.push(t("pf.hour.perDay5", { n: pfTimes(perDay) }));
    else facts.push(t("pf.hour.perDayLow", { n: pfTimes(perDay) }));
  }
  if (a.maxDay) facts.push(t("pf.hour.recordDay", { day: pfLongDay(a.maxDay.key), tokens: compact(a.maxDay.t) }));
  return facts;
}

function pfHourLine(a) {
  if (a.peak === null) return "";
  const [until, count] = PF_CHRONO_SPEC.find(([u]) => a.peak < u);
  const titles = Array.from({ length: count }, (_, idx) => t(`pf.chrono.${until}.${idx}`, { h: `${a.peak}:00` }));
  const title = pfPick(titles, a);
  const fact = pfPick(pfHourFacts(a), a, 3);
  return fact ? `${title} ${fact}` : title;
}

const pfCalm = matchMedia("(prefers-reduced-motion: reduce)");
let pfRotateTimer = null;
const pfSwapTimers = new Map();
const pfRotating = [
  ["pfFun", () => pfFunLine(state.pfLast)],
  ["pfHourText", () => pfHourLine(state.pfLast)],
];

function pfRotate() {
  if (!state.pfLast) return;
  pfTick++;
  for (const [id, line] of pfRotating) {
    const el = byId(id);
    if (pfCalm.matches) { el.textContent = line(); continue; }
    el.classList.add("pf-swap");
    clearTimeout(pfSwapTimers.get(el));
    pfSwapTimers.set(el, setTimeout(() => {
      pfSwapTimers.delete(el);
      if (profileMotionVisible()) el.textContent = line();
      el.classList.remove("pf-swap");
    }, 220));
  }
}
function profileMotionVisible() {
  return state.view === "perfil" && state.panelActive && !document.hidden &&
    !!state.pfLast && !byId("pfUsagePanel").hidden;
}
export function syncProfileMotion(restart = false) {
  const active = !pfCalm.matches && profileMotionVisible();
  if (!active || restart === true) {
    clearInterval(pfRotateTimer);
    pfRotateTimer = null;
  }
  if (!active) {
    for (const [el, timer] of pfSwapTimers) {
      clearTimeout(timer);
      el.classList.remove("pf-swap");
    }
    pfSwapTimers.clear();
    return;
  }
  if (pfRotateTimer === null) pfRotateTimer = setInterval(() => {
    if (!profileMotionVisible()) { syncProfileMotion(); return; }
    if (pfRotating.some(([id]) => byId(id).matches(":hover, :focus"))) return;
    pfRotate();
  }, PF_ROTATE_MS);
}

export function renderProfileLevels() {
  const tokens = state.pfLast.allTime;
  const level = pfLevel(tokens);
  const idx = PF_LEVEL_DEFS.findIndex(([min]) => min === level[0]);
  const nextDef = PF_LEVEL_DEFS[idx - 1];
  const progress = nextDef ? 100 * (tokens - level[0]) / (nextDef[0] - level[0]) : 100;
  const note = nextDef
    ? t("pf.levelsToGo", { tokens: compact(nextDef[0] - tokens), name: t(nextDef[1]) })
    : t("pf.levelsMax");
  const light = isLightTheme();
  byId("pfLevelDetail").innerHTML = `<p>${t("pf.levelsProgress", { tokens: integerFormat.format(tokens), note: esc(note) })}</p>
    <div class="pf-progress" aria-hidden="true"><div style="width:${progress}%"></div></div>
    <ol>${[...PF_LEVEL_DEFS].reverse().map(([min, key, darkColor, lightColor]) => {
      const color = light ? lightColor : darkColor;
      return `<li style="--level:${color};--level-bg:${color}1c"${min === level[0] ? ' aria-current="step"' : ""}>
        ${icon("gem")}<b>${esc(t(key))}</b>${min === level[0] ? esc(t("pf.levelsCurrent")) : ""}<small>${esc(t("pf.levelsFrom", { min: compact(min) }))}</small></li>`;
    }).join("")}</ol>`;
}

let lastAvatarMarkup = null;
function renderProfileHero() {
  const name = state.pfInfo.name || t("nav.profile");
  byId("pfName").textContent = name;
  byId("pfHandle").hidden = !state.pfInfo.handle;
  byId("pfHandle").textContent = "@" + state.pfInfo.handle;
  const initials = (state.pfInfo.name || "").trim().split(/\s+/).slice(0, 2).map(w => Array.from(w)[0]).join("").toUpperCase();
  const avatar = state.pfInfo.avatar ? `<img src="${esc(state.pfInfo.avatar)}" alt="">` : initials ? esc(initials) : icon("user");
  if (lastAvatarMarkup !== avatar) {
    byId("pfAvatar").innerHTML = lastAvatarMarkup = avatar;
    byId("pfPreview").replaceChildren(byId("pfAvatar").firstChild.cloneNode(true));
  }
}

export function renderProfileFilters() {
  const all = state.data.profile?.streams || [];
  const present = Object.keys(PF_SERVICES).filter(s => all.some(st => st.service === s));
  state.pfState.services = state.pfState.services.filter(s => present.includes(s));
  for (const service of present) {
    const names = all.filter(st => st.service === service).map(st => st.name);
    if (names.every(name => state.pfState.off.includes(name))) {
      state.pfState.off = state.pfState.off.filter(name => !names.includes(name));
    }
  }
  const focus = document.activeElement?.dataset;
  const on = s => !state.pfState.services.length || state.pfState.services.includes(s);
  byId("pfServices").hidden = present.length < 2;
  byId("pfServices").innerHTML = `<button class="chip" data-pfsvc="" aria-pressed="${!state.pfState.services.length}">${esc(t("common.allMasc"))}</button>` +
    present.map(s => `<button class="chip" data-pfsvc="${s}" style="--brand:${PF_SERVICES[s].color()}" aria-pressed="${!!state.pfState.services.length && on(s)}">${icon(PF_SERVICES[s].icon, "brand")}${PF_SERVICES[s].label}</button>`).join("");
  const multi = all.filter(st => on(st.service) && all.filter(o => o.service === st.service).length > 1);
  const toggle = byId("pfToggleAccounts");
  const selected = multi.filter(st => !state.pfState.off.includes(st.name)).length;
  toggle.hidden = !multi.length;
  toggle.classList.toggle("filtered", selected < multi.length);
  byId("pfCount").textContent = t("pf.accountsCount", { selected, total: multi.length });
  byId("pfAccounts").hidden = toggle.hidden || toggle.getAttribute("aria-expanded") !== "true";
  byId("pfAccounts").innerHTML = multi.length ? `<span class="muted">${esc(t("pf.filterByAccount"))}</span>` + multi.map(st =>
    `<button class="chip sub" data-pfacc="${esc(st.name)}" aria-pressed="${!state.pfState.off.includes(st.name)}">${dot(PF_SERVICES[st.service].color())}${esc(pfAccount(st))}${state.pfState.services.length === 1 ? "" : " · " + PF_SERVICES[st.service].label}</button>`).join("") : "";
  for (const key of ["pfsvc", "pfacc"]) {
    if (focus?.[key] !== undefined) {
      [...document.querySelectorAll(".pf-filters button")].find(b => b.dataset[key] === focus[key])?.focus({ preventScroll: true });
    }
  }
}

export function renderProfilePeriods() {
  const all = state.data.profile.streams;
  const years = [...new Set(all.flatMap(st => Object.keys(st.days).map(k => k.slice(0, 4))))].sort().reverse();
  const options = [
    ["7", t("pf.periodLast7")],
    ["30", t("pf.periodLast30")],
    ["90", t("pf.periodLast90")],
    ["365", t("pf.periodLast12m")],
    ...years.map(y => [y, t("pf.periodYear", { year: y })]),
    ["all", t("pf.periodAll")],
  ];
  if (!options.some(([v]) => v === state.pfState.period)) state.pfState.period = "365";
  byId("pfPeriod").innerHTML = options.map(([v, l]) => `<option value="${v}"${v === state.pfState.period ? " selected" : ""}>${esc(l)}</option>`).join("");
}

export function pfMixParts(a) {
  const mixDefs = [
    [t("pf.mixInput"), 7, isLightTheme() ? "#2563eb" : "#86b6ff"],
    [t("pf.mixOutput"), 8, getColors().claude],
    [t("pf.mixCacheRead"), 9, getColors().codex],
    [t("pf.mixCacheWrite"), 10, css("--accent") || "#b3a2ff"],
  ];
  return mixDefs.filter(([, i]) => state.pfState.mix === "all" || i !== 9)
    .map(([label, i, color]) => ({ label, value: a.sum[i], color }));
}

function pfEfficiency(a) {
  const rows = a.models.filter(m => m.v[0] > 0).map(m => {
    const [tokens, inp, out, read, write, cost, unpriced] = m.v;
    const prompt = inp + read + write;
    const priced = unpriced < tokens;
    return {
      name: m.name, tokens, out, outShare: tokens ? 100 * out / tokens : 0,
      cache: prompt ? 100 * read / prompt : null, cost: priced ? cost : null, unpriced, priced,
      perOut: priced && out > 0 && !unpriced ? cost / (out / 1e6) : null,
    };
  });
  const candidates = rows.filter(r => r.perOut !== null && r.out >= 5e4);
  const cheapest = candidates.length > 1 ? candidates.reduce((x, y) => y.perOut < x.perOut ? y : x) : null;
  return { rows, cheapest };
}

export function pfCurrent() {
  const revision = state.data.profileRevision ?? stableKey("profile", state.data.profile);
  const source = JSON.stringify([revision, state.pfState.services, state.pfState.off]);
  const key = JSON.stringify([source, state.pfState.period, stableKey("pfPlans", state.pfInfo.plans), pfRate(), getLocale(), isLightTheme()]);
  if (state.pfMemo.key !== key) {
    const history = state.pfMemo.source === source ? state.pfMemo.history : pfHistory();
    state.pfMemo = { source, history, key, value: pfAggregate(history) };
  }
  return state.pfMemo.value;
}

export const pfHasStreams = () => (state.data?.profile?.streams || []).length > 0;
export const pfExpanded = list => byId("pfMore" + list).getAttribute("aria-expanded") === "true";

export function renderProfilePlotView() {
  markButtons("pfmode", state.pfState.mode);
  renderProfilePlot(state.pfLast);
}

export function renderProfileMix() {
  markButtons("pfmix", state.pfState.mix);
  const a = state.pfLast;
  const parts = pfMixParts(a), partTotal = parts.reduce((s, p) => s + p.value, 0);
  byId("pfMix").innerHTML = `<div class="pf-split pf-mixbar">${parts.filter(p => p.value > 0).map(p =>
      `<div style="flex:${p.value};background:${p.color}" title="${esc(p.label)}: ${compact(p.value)}"></div>`).join("")}</div>` +
    parts.map(p => `<div class="pf-row"><span class="tool">${dot(p.color)}${esc(p.label)}</span><b>${compact(p.value)} <small class="muted">${partTotal ? pfPct(100 * p.value / partTotal, 1) : "—"}</small></b></div>`).join("") +
    (a.sum[11] ? `<div class="pf-row"><span>${esc(t("pf.noBreakdown"))}</span><b>${compact(a.sum[11])}</b></div>` : "") +
    `<div class="pf-row"><span>${esc(state.pfState.mix === "nocache" ? t("pf.totalNoCache") : t("common.total"))}</span><b>${compact(a.sum[0] - (state.pfState.mix === "nocache" ? a.sum[9] : 0))}</b></div>`;
  byId("pfFun").textContent = pfFunLine(a);
}

export function renderProfile() {
  pfHideTip();
  renderProfileHero();
  const has = pfHasStreams();
  byId("pfEmpty").hidden = has;
  byId("pfBody").hidden = !has;
  byId("pfLevel").hidden = !has;
  byId("pfExport").disabled = byId("pfCopy").disabled = !has;
  if (!has) {
    state.pfLast = null;
    state.pfMemo = { key: null, value: null };
    pfHideTip();
    return;
  }
  byId("pfPeriod").value = state.pfState.period;
  const a = state.pfLast = pfCurrent();
  const [, levelName, levelColor] = pfLevel(a.allTime);
  if (byId("pfLevels").open) renderProfileLevels();
  byId("pfTierName").textContent = t("pf.levelLabel", { name: levelName });
  byId("pfLifetime").textContent = t("pf.lifetimeTokens", { tokens: compact(a.allTime) });
  byId("pfLevel").style.setProperty("--level", levelColor);
  byId("pfLevel").style.setProperty("--level-bg", levelColor + "1c");
  byId("pfRangeLabel").textContent = "· " + a.range.label;
  byId("pfTotal").textContent = compact(a.sum[0]);
  byId("pfDays").textContent = t("pf.daysActive", { active: a.active, span: a.span });
  const evo = pfEvolution(a);
  byId("pfEvolution").innerHTML = evo ? `<span class="${evo.cls}">${esc(evo.text)}</span>`
    : `${esc(pfDay(a.range.start))} ${a.range.start.slice(0, 4)} – ${esc(pfDay(a.range.end))} ${a.range.end.slice(0, 4)}`;
  byId("pfValue").textContent = a.sum[3] && a.sum[3] === a.sum[0] ? t("common.noPrice") : money(a.sum[2]);
  byId("pfSaving").innerHTML = a.sum[9]
    ? t(a.sum[13] ? "pf.cacheSavingPartial" : "pf.cacheSaving", { amount: esc(money(a.sum[12])) })
    : esc(t("pf.noCacheReads"));
  byId("pfValueNote").textContent = a.sum[3]
    ? t("pf.partialEstimate", { tokens: compact(a.sum[3]) })
    : t("pf.apiRateEstimate");
  const roi = pfRoiText(a), r = a.roi, known = r.cost > 0 || r.free.length > 0;
  byId("pfPlansBtn").hidden = !known;
  byId("pfConfigure").hidden = known;
  byId("pfPlanDetail").hidden = !known;
  byId("pfMultiple").textContent = known ? roi.big : t("pf.noPlan");
  byId("pfPlanCost").textContent = r.cost > 0 ? t("pf.estimatedCost", { amount: money(r.cost) })
    : known ? roi.line : t("pf.enterMonthly");
  const unit = state.currency === "EUR" ? t("pf.unitEuro") : t("pf.unitDollar");
  byId("pfPlanDetail").textContent = r.unknown.length
    ? t("pf.excluding", {
        who: r.unknown.length === 1 ? localizeServerName(r.unknown[0].name) : t("pf.excludingAccounts", { count: r.unknown.length }),
        value: costText(r.value, r.unpriced, 1),
      })
    : r.cost
      ? t(r.unpriced ? "pf.apiPerUnitPartial" : "pf.apiPerUnit", { unit })
      : roi.sub;
  const excluded = r.unknown.length ? t("pf.excludingTitle", { list: r.unknown.map(st => localizeServerName(st.name)).join(", ") }) : "";
  byId("pfPlanDetail").title = excluded;
  byId("pfMultiple").title = known ? [roi.sub, excluded].filter(Boolean).join(" · ") : "";
}

export function renderProfileUsage() {
  const a = state.pfLast;
  byId("pfKpis").innerHTML = pfKpis(a).slice(1).map(([v, l, c]) =>
    `<div><span>${esc(l)}</span><b>${esc(v)}</b><small>${esc(c)}</small></div>`).join("");
  byId("pfFun").textContent = pfFunLine(a);
  byId("pfClock").innerHTML = pfClockSvg(a);
  byId("pfHourText").textContent = pfHourLine(a);
}

export function renderProfileRows() {
  const a = state.pfLast;
  const rows = a.activeKeys.filter(k => k >= a.range.start && k <= a.range.end).reverse();
  byId("pfRows").innerHTML = rows.map(k => {
    const d = a.days.get(k);
    return `<tr><td>${esc(shortDate(k))}</td><td>${compact(d.v[0])}</td><td>${integerFormat.format(d.v[1])}</td><td class="money">${esc(costText(d.v[2], d.v[3], d.v[0] - d.v[3]))}</td></tr>`;
  }).join("") || `<tr><td colspan="4">${esc(t("pf.recNoActivity"))}</td></tr>`;
}

export function renderProfileActivity() {
  const a = state.pfLast;
  const measuredIn = [...new Set(a.streams.filter(st => (st.measures || []).length && (a.streamTokens.get(st.name) || 0) > 0)
    .map(st => PF_SERVICES[st.service].label))];
  const silent = [...new Set(a.streams.filter(st => !(st.measures || []).length && (a.streamTokens.get(st.name) || 0) > 0)
    .map(st => PF_SERVICES[st.service].label))];
  byId("pfWorkNote").textContent = [
    measuredIn.length ? t("pf.workDataFrom", { list: measuredIn.join(", ") }) : "",
    silent.length ? t("pf.workSilent", { list: silent.join(", ") }) : "",
  ].filter(Boolean).join(" · ");
  byId("pfWork").innerHTML = pfWork(a).map(w => `<div class="pf-card"><span class="pf-eyebrow">${icon(w.iconName)}${esc(w.title)}</span>
    <b class="${w.measured ? "" : "pf-na"}">${esc(w.value)}</b>${w.lines.map(l => `<small>${esc(l)}</small>`).join("")}${w.note ? `<small class="warning">${esc(w.note)}</small>` : ""}</div>`).join("");

  const rec = pfRecords(a);
  const card = (title, iconName, value, lines) =>
    `<div class="pf-card"><span class="pf-eyebrow">${icon(iconName)}${esc(title)}</span><b>${esc(value)}</b>${lines.map(l => `<small>${esc(l)}</small>`).join("")}</div>`;
  const streakPct = rec.streak.record ? Math.min(100, 100 * rec.streak.current / rec.streak.record) : 0;
  const curUnit = rec.streak.current === 1 ? t("common.dayOne") : t("common.dayMany");
  const recUnit = rec.streak.record === 1 ? t("common.dayOne") : t("common.dayMany");
  const unused = rec.active.span - rec.active.active;
  byId("pfRecords").innerHTML =
    card(t("pf.recSession"), "clock", rec.session?.value || "—", rec.session?.lines || [t("pf.recNoSessions")]) +
    card(t("pf.recDay"), "bolt", rec.day?.value || "—", rec.day?.lines || [t("pf.recNoActivity")]) +
    `<div class="pf-card"><span class="pf-eyebrow">${icon("flame")}${esc(t("pf.recStreak"))}</span><b>${rec.streak.current} ${esc(curUnit)}</b>
      <div class="pf-progress" role="img" aria-label="${esc(t("pf.recStreakAria", { current: rec.streak.current, record: rec.streak.record }))}"><div style="width:${streakPct}%;background:${streakPct >= 100 ? "var(--warn)" : a.color}"></div></div>
      <small>${esc(t("pf.recStreakSub", { record: rec.streak.record, unit: recUnit, best: rec.streak.best }))}</small><small>${esc(rec.streak.note)}</small></div>` +
    `<div class="pf-card"><span class="pf-eyebrow">${icon("calendar")}${esc(t("pf.recConsistency"))}</span><b>${pfPct(rec.active.pct, 0)}</b>
      <div class="pf-progress" role="img" aria-label="${esc(t("pf.recConsistencyAria", { active: rec.active.active, span: rec.active.span }))}"><div style="width:${rec.active.pct}%;background:${a.color}"></div></div>
      <small>${esc(t("pf.daysActive", { active: rec.active.active, span: rec.active.span }))}</small><small>${esc(unused === 0 ? t("pf.recEveryDay") : unused === 1 ? t("pf.recUnusedOne") : t("pf.recUnusedMany", { n: unused }))}</small></div>`;
}

function pfListRows(list, rows, limit, allKey) {
  const button = byId("pfMore" + list);
  button.hidden = rows.length <= limit;
  const expanded = pfExpanded(list);
  button.innerHTML = esc(expanded ? t("pf.showLess") : t(allKey, { count: integerFormat.format(rows.length) })) + icon("chevron");
  return expanded ? rows : rows.slice(0, limit);
}

export function renderProfileProjects() {
  const a = state.pfLast;
  const locale = getLocale();
  const toolsList = [...a.act.tools].sort((x, y) => y[1] - x[1]), toolMax = toolsList[0]?.[1] || 1;
  const mcp = [...a.act.mcp].sort((x, y) => y[1] - x[1]), mcpMax = mcp[0]?.[1] || 1;
  const missingTools = pfMissing(a, "tools");
  byId("pfToolsNote").textContent = a.act.t ? t("pf.callsCount", { count: integerFormat.format(a.act.t) }) : "";
  const bar = (name, n, max, total) => `<div class="pf-model"><div class="top"><b>${esc(name)}</b><span>${integerFormat.format(n)} · ${pfPct(100 * n / Math.max(1, total), 1)}</span></div>
    <div class="track"><div style="width:${Math.max(1.5, 100 * n / max)}%;background:${a.color}"></div></div></div>`;
  byId("pfTools").innerHTML = (toolsList.length
    ? `<div class="pf-rank">${toolsList.slice(0, 8).map(([n, c]) => bar(n.replace(/^MCP · (.*)$/, (_, s) => "MCP · " + pfMcpName(s)), c, toolMax, a.act.t)).join("")}</div>`
    : `<p class="muted">${esc(pfMeasured(a, "tools") ? t("pf.noToolCalls") : t("pf.unavailableDot", { list: missingTools.join(", ") }))}</p>`) +
    `<div class="pf-rank"><h3>${esc(t("pf.topMcp"))}</h3>${mcp.length ? mcp.slice(0, 6).map(([n, c]) => bar(pfMcpName(n), c, mcpMax, mcp.reduce((x, y) => x + y[1], 0))).join("")
      : `<p class="muted">${esc(t("pf.noMcpCalls"))}</p>`}</div>` +
    (missingTools.length && toolsList.length ? `<p class="muted">${esc(t("pf.noDataDot", { list: missingTools.join(", ") }))}</p>` : "");

  const priced = a.projects.filter(pr => pr.unpriced < pr.tokens);
  const costly = priced.length ? priced.reduce((x, y) => y.cost > x.cost ? y : x) : null;
  const sort = byId("pfProjectSort").value;
  const byCost = sort === "cost";
  const projects = [...a.projects];
  if (sort === "name") projects.sort((x, y) => x.name.localeCompare(y.name, locale, { numeric: true }));
  if (byCost) projects.sort((x, y) => Number(x.unpriced === x.tokens) - Number(y.unpriced === y.tokens) || y.cost - x.cost);
  byId("pfProjectSort").disabled = projects.length < 2;
  const max = byCost ? costly?.cost : a.projects[0]?.tokens;
  const projectRows = pfListRows("Projects", projects, 6, "pf.showAllProjects");
  byId("pfProjectsNote").textContent = integerFormat.format(a.projects.length);
  byId("pfProjects").innerHTML = (costly ? `<div class="pf-highlight"><span class="pf-eyebrow">${icon("coins")}${esc(t("pf.topApiProject"))}</span><b>${esc(costly.name)}</b>
      <small><span class="money">${esc(costText(costly.cost, costly.unpriced, costly.tokens - costly.unpriced))}</span> ${esc(t("common.inApi"))} · ${compact(costly.tokens)} tokens</small></div>` : "") +
    `<div class="pf-rank">${projectRows.map(pr => {
      const price = `<span class="money">${esc(costText(pr.cost, pr.unpriced, pr.tokens - pr.unpriced))}</span>`;
      const tokens = compact(pr.tokens) + " tokens";
      const share = max ? 100 * (byCost ? pr.cost : pr.tokens) / max : 0;
      return `<div class="pf-model"><div class="top"><b>${esc(pr.name)}</b>
        <span>${byCost ? price + " · " + tokens : tokens + " · " + price}</span></div>
        <div class="track"><div style="width:${share}%;background:${byCost ? "var(--codex)" : a.color}"></div></div></div>`;
    }).join("") || `<p class="muted">${esc(t("pf.noProjectsPeriod"))}</p>`}</div>`;
}

export function renderProfileModels() {
  const a = state.pfLast;
  const locale = getLocale();
  const services = Object.entries(a.services).filter(([, val]) => val > 0).sort((x, y) => y[1] - x[1]);
  byId("pfSplit").innerHTML = services.length > 1 ? `<div class="pf-split">${services.map(([sv, val]) =>
    `<div style="flex:${val};background:${PF_SERVICES[sv].color()}" title="${PF_SERVICES[sv].label}: ${compact(val)}"></div>`).join("")}</div>
    <div class="legend">${services.map(([sv, val]) => `<span>${dot(PF_SERVICES[sv].color())}${PF_SERVICES[sv].label} ${pfPct(Math.round(100 * val / Math.max(1, a.sum[0])))}</span>`).join("")}</div>` : "";
  const tiers = {};
  for (const m of a.models) if (m.v[0] > 0) {
    const tk = pfTierKey(m.name);
    tiers[tk] = (tiers[tk] || 0) + m.v[0];
  }
  const tierColors = {
    fast: isLightTheme() ? "#2563eb" : "#86b6ff",
    balanced: css("--accent") || "#b3a2ff",
    advanced: getColors().codex,
    unknown: css("--faint") || "#9299b2",
  };
  const tierList = ["fast", "balanced", "advanced", "unknown"].filter(k => tiers[k]);
  const used = a.models.filter(m => m.v[0] > 0).length;
  byId("pfDiversity").innerHTML = used ? `<div class="pf-diversity"><span><b>${used}</b> ${esc(used === 1 ? t("pf.modelOne") : t("pf.modelMany"))}</span>
      ${tierList.map(k => `<span class="tool">${dot(tierColors[k])}${esc(t(`pf.tier.${k}`))} ${pfPct(100 * tiers[k] / Math.max(1, a.sum[0]), 1)}</span>`).join("")}</div>
    <div class="pf-split">${tierList.map(k => `<div style="flex:${tiers[k]};background:${tierColors[k]}" title="${esc(t(`pf.tier.${k}`))}"></div>`).join("")}</div>
    <details class="muted"><summary>${esc(t("pf.tierHowTitle"))}</summary>
      <p>${esc(t("pf.tierHowBody"))}</p>
    </details>` : "";

  const eff = pfEfficiency(a), modelMax = eff.rows[0]?.tokens || 1;
  const { field, ascending } = state.pfModelSort;
  document.querySelectorAll("[data-pfsort]").forEach(button => {
    const th = button.parentElement;
    if (button.dataset.pfsort === field) th.setAttribute("aria-sort", ascending ? "ascending" : "descending");
    else th.removeAttribute("aria-sort");
  });
  eff.rows.sort((x, y) => {
    const left = x[field], right = y[field];
    if (left === null || right === null) return Number(left === null) - Number(right === null);
    const diff = field === "name" ? left.localeCompare(right, locale, { numeric: true }) : left - right;
    return ascending ? diff : -diff;
  });
  byId("pfModels").innerHTML = pfListRows("Models", eff.rows, 10, "pf.showAllModels").map(r => `<tr>
    <td>${esc(r.name)}${r === eff.cheapest ? ` <span class="pf-badge">${esc(t("pf.cheapestBadge"))}</span>` : ""}<small>${esc(pfTierInfo(r.name))}</small><div class="track"><div style="width:${Math.max(1.5, 100 * r.tokens / modelMax)}%;background:${a.color}"></div></div></td>
    <td>${compact(r.tokens)}<small>${pfPct(100 * r.tokens / Math.max(1, a.sum[0]), 1)}</small></td>
    <td>${compact(r.out)}<small>${pfPct(r.outShare, 1)}</small></td>
    <td>${r.cache === null ? "—" : pfPct(r.cache, 1)}</td>
    <td class="money">${esc(costText(r.cost, r.unpriced, r.tokens - r.unpriced))}</td>
    <td class="money">${r.perOut === null ? "—" : esc(money(r.perOut))}</td></tr>`).join("") ||
    `<tr><td colspan="6">${esc(t("pf.noModelsPeriod"))}</td></tr>`;

  const water = pfWater(a), wh = a.sum[4];
  byId("pfImpactLabel").textContent = a.range.label;
  byId("pfImpact").innerHTML = `
    <div class="impact-card"><div class="label"><span>${icon("bolt")}${esc(t("impact.elecLabel"))}</span></div>
      <div class="big energy">${formatWh(wh)}</div><div class="equiv">${esc(formatEquivEnergy(wh))}</div></div>
    <div class="impact-card"><div class="label"><span>${icon("drop")}${esc(state.waterScope === "direct" ? t("pf.impactWaterDirect") : t("pf.impactWaterTotal"))}</span></div>
      <div class="big water">${formatWater(water)}</div><div class="equiv">${esc(formatEquivWater(water))}</div></div>
    <div class="impact-card"><div class="label"><span>${esc(t("pf.impactPerMillion"))}</span></div>
      <div class="big">${a.sum[0] ? formatWh(wh / (a.sum[0] / 1e6)) : "—"}</div><div class="equiv">${esc(a.sum[0] ? t("pf.impactWaterPerMillion", { water: formatWater(water / (a.sum[0] / 1e6)) }) : t("impact.noTokensPeriod"))}</div></div>`;
}

// ---- Foto, nombre, alias y planes
export function pfToast(text) {
  const toast = byId("pfToast");
  toast.textContent = text;
  toast.hidden = false;
  clearTimeout(pfToast.timer);
  pfToast.timer = setTimeout(() => { toast.hidden = true; }, 4200);
}

async function pfStore(patch) {
  state.pfInfo = await postProfileInfo(patch);
  rendered.delete(renderProfile);
  hooks.renderView();
}

export function pfLoadImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error(t("pf.photoReadError")));
    img.src = src;
  });
}

async function pfAvatarFrom(file) {
  if (!file) return;
  const url = URL.createObjectURL(file);
  const editing = byId("pfEdit").open;
  const status = byId("pfPhotoStatus");
  const controls = byId("pfEditForm").querySelectorAll("button");
  if (editing) {
    status.hidden = false;
    status.textContent = t("pf.photoSaving");
    controls.forEach(button => button.disabled = true);
  }
  try {
    const img = await pfLoadImage(url);
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 320;
    const side = Math.min(img.naturalWidth, img.naturalHeight);
    canvas.getContext("2d").drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, 320, 320);
    let quality = .88, out = canvas.toDataURL("image/jpeg", quality);
    while (out.length > 500000 && quality > .4) out = canvas.toDataURL("image/jpeg", quality -= .15);
    await pfStore({ avatar: out });
    byId("pfRemovePhoto").hidden = false;
    if (editing) status.textContent = t("pf.photoSaved");
    else pfToast(t("pf.photoSaved"));
  } catch (error) {
    const message = error.message || t("pf.photoUseError");
    if (editing) status.textContent = message;
    else pfToast(message);
  } finally {
    if (editing) controls.forEach(button => button.disabled = false);
    URL.revokeObjectURL(url);
  }
}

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

function pfPlanRows() {
  const streams = state.data?.profile?.streams || [];
  byId("pfPlansEmpty").hidden = streams.length > 0;
  byId("pfPlans").innerHTML = streams.map((st, i) => {
    const saved = state.pfInfo.plans?.[st.name], detected = pfDetectedPlan(st);
    const catalog = PF_PLANS[st.service] || [];
    const known = saved && catalog.find(([label]) => label === saved.label);
    const choice = !saved ? "auto" : saved.label === PF_SKIP ? "skip" : known ? known[0] : "custom";
    const price = saved?.price ?? detected?.price ?? "";
    const shownCurrency = saved ? saved.currency : detected?.currency;
    const displayName = localizeServerName(st.name);
    const options = `<option value="auto"${choice === "auto" ? " selected" : ""}>${esc(t("pf.planAuto"))}</option>` +
      catalog.map(plan => `<option value="${esc(plan[0])}"${choice === plan[0] ? " selected" : ""}>${esc(plan[0])} · ${pfPlanPrice(plan)}</option>`).join("") +
      `<option value="custom"${choice === "custom" ? " selected" : ""}>${esc(t("pf.planCustom"))}</option><option value="skip"${choice === "skip" ? " selected" : ""}>${esc(t("pf.planSkip"))}</option>`;
    return `<div class="pf-plan" data-name="${esc(st.name)}" data-service="${st.service}">
      <span>${dot(PF_SERVICES[st.service].color())}${esc(displayName)}${detected ? `<small>${esc(t("pf.planDetected", { label: detected.label }))}</small>` : ""}</span>
      <select aria-label="${esc(t("pf.planSelectAria", { name: displayName }))}" data-plan-select="${i}">${options}</select>
      <input type="number" min="0" max="10000" step="0.01" inputmode="decimal" aria-label="${esc(t("pf.planPriceAria", { name: displayName }))}" value="${choice === "skip" ? "" : esc(price)}"${choice === "skip" ? " disabled" : ""}>
      <select aria-label="${esc(t("pf.planCurrencyAria", { name: displayName }))}"${choice === "skip" ? " disabled" : ""}><option value="USD"${shownCurrency !== "EUR" ? " selected" : ""}>$</option><option value="EUR"${shownCurrency === "EUR" ? " selected" : ""}>€</option></select>
    </div>`;
  }).join("");
}

function pfReadPlans() {
  const plans = { ...state.pfInfo.plans };
  for (const row of byId("pfPlans").querySelectorAll(".pf-plan")) {
    const [select, cur] = row.querySelectorAll("select");
    const input = row.querySelector("input");
    if (select.value === "auto") { delete plans[row.dataset.name]; continue; }
    if (select.value === "skip") { plans[row.dataset.name] = { label: PF_SKIP, price: 0, currency: "USD" }; continue; }
    const price = Number(input.value);
    if (input.value === "" || !Number.isFinite(price) || price < 0 || price > 10000) {
      throw new Error(t("pf.planPriceError", { name: localizeServerName(row.dataset.name) }));
    }
    plans[row.dataset.name] = { label: select.value === "custom" ? t("pf.planCustomLabel") : select.value, price, currency: cur.value };
  }
  return plans;
}

function pfOpenEdit(opener, focusPlans = false) {
  byId("pfNameInput").value = state.pfInfo.name || "";
  byId("pfHandleInput").value = state.pfInfo.handle || "";
  byId("pfRemovePhoto").hidden = !state.pfInfo.avatar;
  byId("pfPhotoStatus").hidden = false;
  byId("pfPhotoStatus").textContent = t("pf.photoInstant");
  byId("pfEditError").hidden = true;
  pfPlanRows();
  showChosDialog(byId("pfEdit"), opener);
  if (focusPlans) byId("pfPlans").querySelector("select")?.focus();
}

async function pfSubmitEdit(event) {
  event.preventDefault();
  const name = byId("pfNameInput").value.trim(), handle = byId("pfHandleInput").value.trim().replace(/^@/, "");
  const error = byId("pfEditError");
  const fail = text => { error.textContent = text; error.hidden = false; };
  if (name.includes("@") || handle.includes("@")) return fail(t("pf.noEmailError"));
  if (handle && !/^[\p{L}\p{N}_.-]{1,24}$/u.test(handle)) return fail(t("pf.handleInvalid"));
  try {
    await pfStore({ name, handle, plans: pfReadPlans() });
    const opener = modalOpeners.get(byId("pfEdit"))?.opener;
    if (opener?.hidden) modalOpeners.set(byId("pfEdit"), { opener: byId(byId("pfConfigure").hidden ? "pfPlansBtn" : "pfConfigure") });
    byId("pfEdit").close();
    pfToast(t("pf.savedToast"));
  } catch (e) {
    fail(e.message);
  }
}

export function pfLoadInfo() {
  return fetchProfileInfo().then(info => {
    if (!info) return;
    state.pfInfo = { plans: {}, ...info };
    if (state.view === "perfil") { rendered.delete(renderProfile); hooks.renderView(); }
  }).catch(() => {});
}

export function initProfile({ onExport, onCopy }) {
  // Curvas decorativas del fondo de la cabecera (una sola vez).
  byId("pfRibbon").innerHTML = Array.from({ length: 16 }, (_, i) =>
    `<path d="M0 85 C245 80 350 ${-25 + 6 * i} 480 ${22 + 4 * i} C650 ${86 + 5 * i} 650 ${100 - 5 * i} 795 ${47 - 2 * i} S1010 ${-20 + 7 * i} 1120 ${84 - 6 * i}"/>`
  ).join("");

  for (const [id] of pfRotating) {
    const el = byId(id);
    const next = () => { pfRotate(); syncProfileMotion(true); };
    el.addEventListener("click", next);
    el.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); next(); } });
  }
  pfCalm.addEventListener("change", syncProfileMotion);

  byId("pfBadge").addEventListener("click", event => {
    renderProfileLevels();
    showChosDialog(byId("pfLevels"), event.currentTarget);
  });
  for (const list of ["Projects", "Models"]) {
    byId("pfMore" + list).addEventListener("click", e => {
      const button = e.currentTarget;
      button.setAttribute("aria-expanded", String(!pfExpanded(list)));
      hooks.renderView();
      if (!pfExpanded(list)) button.scrollIntoView({ block: "nearest" });
    });
  }
  byId("pfProjectSort").addEventListener("change", () => hooks.renderView());
  document.querySelectorAll("[data-pfsort]").forEach(button => button.addEventListener("click", () => {
    const field = button.dataset.pfsort;
    state.pfModelSort.ascending = field === state.pfModelSort.field ? !state.pfModelSort.ascending : ["name", "perOut"].includes(field);
    state.pfModelSort.field = field;
    hooks.renderView();
  }));
  byId("pfDetailsToggle").addEventListener("click", e => {
    const expanded = byId("pfSummary").classList.toggle("expanded");
    e.currentTarget.setAttribute("aria-expanded", String(expanded));
    const span = e.currentTarget.querySelector("span");
    span.dataset.i18n = expanded ? "pf.hideDetails" : "pf.viewDetails";
    span.textContent = t(span.dataset.i18n);
  });
  const pfTabs = [...document.querySelectorAll(".pf-tabs [role=tab]")];
  function pfSelectTab(tab) {
    const strip = tab.parentElement;
    const pinned = strip.getBoundingClientRect().top <= 1 && getComputedStyle(strip).position === "sticky";
    pfHideTip();
    for (const button of pfTabs) {
      const active = button === tab;
      button.setAttribute("aria-selected", String(active));
      button.tabIndex = active ? 0 : -1;
      byId(button.getAttribute("aria-controls")).hidden = !active;
    }
    hooks.renderView();
    if (pinned) {
      const panel = byId(tab.getAttribute("aria-controls"));
      window.scrollBy(0, panel.getBoundingClientRect().top - strip.offsetHeight - 12);
    }
  }
  pfTabs.forEach((tab, i) => {
    tab.addEventListener("click", () => pfSelectTab(tab));
    tab.addEventListener("keydown", event => {
      const n = pfTabs.length;
      const target = { ArrowLeft: (i + n - 1) % n, ArrowRight: (i + 1) % n, Home: 0, End: n - 1 }[event.key];
      if (target === undefined) return;
      event.preventDefault();
      pfTabs[target].focus();
      pfSelectTab(pfTabs[target]);
    });
  });
  byId("pfToggleAccounts").addEventListener("click", e => {
    const panel = byId("pfAccounts");
    panel.hidden = !panel.hidden;
    e.currentTarget.setAttribute("aria-expanded", String(!panel.hidden));
  });
  for (const id of ["pfPlansBtn", "pfConfigure"]) {
    byId(id).addEventListener("click", e => pfOpenEdit(e.currentTarget, true));
  }
  byId("pfAvatar").addEventListener("click", () => byId("pfFile").click());
  byId("pfFile").addEventListener("change", e => { pfAvatarFrom(e.target.files[0]); e.target.value = ""; });
  byId("pfEditBtn").addEventListener("click", e => pfOpenEdit(e.currentTarget));
  byId("pfEditForm").addEventListener("submit", pfSubmitEdit);
  byId("pfCancel").addEventListener("click", () => byId("pfEdit").close());
  byId("pfChangePhoto").addEventListener("click", () => byId("pfFile").click());
  byId("pfRemovePhoto").addEventListener("click", async () => {
    const status = byId("pfPhotoStatus");
    status.hidden = false;
    try {
      await pfStore({ avatar: null });
      byId("pfRemovePhoto").hidden = true;
      status.textContent = t("pf.photoRemoved");
    } catch (e) { status.textContent = e.message; }
  });
  byId("pfPlans").addEventListener("input", e => {
    if (e.target.matches("[data-plan-select]")) return;
    const select = e.target.closest(".pf-plan").querySelector("[data-plan-select]");
    if (select.value === "auto") select.value = "custom";
  });
  byId("pfPlans").addEventListener("change", e => {
    const select = e.target.closest("[data-plan-select]");
    if (!select) return;
    const row = select.closest(".pf-plan");
    const [, cur] = row.querySelectorAll("select");
    const input = row.querySelector("input");
    const found = (PF_PLANS[row.dataset.service] || []).find(([label]) => label === select.value);
    input.disabled = cur.disabled = select.value === "skip";
    if (select.value === "skip") input.value = "";
    else if (select.value === "auto") {
      const stream = state.data.profile.streams.find(st => st.name === row.dataset.name);
      const detected = stream ? pfDetectedPlan(stream) : null;
      input.value = detected?.price ?? "";
      cur.value = detected?.currency || "USD";
    } else if (found) { input.value = found[1]; cur.value = found[2] || "USD"; }
    else if (select.value === "custom") input.focus();
  });
  byId("pfExport").addEventListener("click", onExport);
  byId("pfCopy").hidden = !(window.ClipboardItem && navigator.clipboard?.write);
  byId("pfCopy").addEventListener("click", onCopy);
  byId("pfServices").addEventListener("click", e => {
    const chip = e.target.closest("[data-pfsvc]");
    if (!chip) return;
    const s = chip.dataset.pfsvc;
    if (!s) { state.pfState.services = []; state.pfState.off = []; }
    else if (state.pfState.services.includes(s)) state.pfState.services = state.pfState.services.filter(x => x !== s);
    else state.pfState.services = [...state.pfState.services, s];
    const present = new Set((state.data.profile?.streams || []).map(st => st.service));
    if (state.pfState.services.length >= present.size) state.pfState.services = [];
    pfSave();
    hooks.renderView();
  });
  byId("pfAccounts").addEventListener("click", e => {
    const chip = e.target.closest("[data-pfacc]");
    if (!chip) return;
    const name = chip.dataset.pfacc;
    const service = (state.data.profile?.streams || []).find(st => st.name === name)?.service;
    const siblings = (state.data.profile?.streams || []).filter(st => st.service === service).map(st => st.name);
    if (state.pfState.off.includes(name)) state.pfState.off = state.pfState.off.filter(x => x !== name);
    else if (siblings.filter(n => n !== name && !state.pfState.off.includes(n)).length) state.pfState.off = [...state.pfState.off, name];
    else { pfToast(t("pf.keepOneAccount")); return; }
    pfSave();
    hooks.renderView();
  });
  byId("pfPeriod").addEventListener("change", e => {
    state.pfStoredLocally = true;
    state.pfState.period = e.target.value;
    pfSave(true);
    hooks.renderView();
  });
  document.querySelectorAll("[data-pfmode]").forEach(b => b.addEventListener("click", () => {
    state.pfState.mode = b.dataset.pfmode;
    pfSave();
    hooks.renderView();
  }));
  document.querySelectorAll("[data-pfmix]").forEach(b => b.addEventListener("click", () => {
    state.pfState.mix = b.dataset.pfmix;
    pfSave();
    hooks.renderView();
  }));
  byId("pfPlot").addEventListener("mousemove", pfHover);
  byId("pfPlot").addEventListener("mouseleave", pfHideTip);
  byId("pfPlot").addEventListener("blur", pfHideTip);
  byId("pfPlot").addEventListener("scroll", () => { if (!pfPlotInfo?.selected) pfHideTip(); });
  byId("pfPlot").addEventListener("keydown", event => {
    if (!pfPlotInfo || event.altKey || event.ctrlKey || event.metaKey) return;
    const box = event.currentTarget, info = pfPlotInfo;
    const arrows = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
    if (arrows[event.key] === undefined && !["Home", "End"].includes(event.key)) return;
    event.preventDefault();
    info.targets ??= box.querySelectorAll("[data-k], [data-w]");
    const last = (info.points || info.targets).length - 1;
    if (last < 0) return;
    const index = event.key === "Home" ? 0 : event.key === "End" ? last
      : Math.max(0, Math.min(last, (info.index ?? last) + arrows[event.key]));
    const target = info.points ? byId("pfHit") : info.targets[index];
    const area = box.getBoundingClientRect();
    let rect = target.getBoundingClientRect();
    if (rect.left < area.left || rect.right > area.right) {
      box.scrollLeft += rect.left - area.left - area.width / 2;
      rect = target.getBoundingClientRect();
    }
    info.index = index;
    pfHover({
      target,
      clientX: rect.left + rect.width * (info.points ? index / Math.max(1, last) : .5),
      clientY: rect.top + rect.height / 2,
    });
    if (!info.points) {
      info.selected = target;
      target.classList.add("pf-point");
    }
  });
  byId("pfPlot").addEventListener("click", pfHover);
  document.addEventListener("pointerdown", e => {
    if (!byId("pfTip").hidden && !byId("pfPlot").contains(e.target)) pfHideTip();
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") pfHideTip(); });
  byId("pfDaily").addEventListener("toggle", () => {
    if (state.view === "perfil" && byId("pfDaily").open) hooks.renderView();
  });
  let pfResize;
  window.addEventListener("resize", () => {
    clearTimeout(pfResize);
    if (!profileMotionVisible()) { rendered.delete(renderProfilePlotView); return; }
    pfResize = setTimeout(() => {
      rendered.delete(renderProfilePlotView);
      if (state.view === "perfil" && state.pfLast && !byId("pfUsagePanel").hidden) hooks.renderView();
    }, 150);
  });
}
