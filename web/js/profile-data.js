// Cálculo y agregación memorizada de estadísticas, KPIs, récords y celdas para Mi perfil.
import {
  t,
  getLocale,
  integerFormat,
  decimalFormat,
  pfMonthFormat,
  weekStartsSunday,
} from "./i18n.js";
import { analyzePlanFit } from "./plan-fit.js";
import {
  state,
  stableKey,
  css,
  getColors,
  isLightTheme,
  compact,
  money,
  costText,
  currencyRate,
  dateKey,
  shortDate,
  localizeServerName,
} from "./state.js";
import {
  PF_SERVICES,
  pfCatalogPlan,
  PF_SKIP,
  PF_MILESTONES,
  PF_LEVEL_DEFS,
  pfDate,
  pfShift,
  pfDiff,
  pfDay,
  pfLongDay,
  pfAccount,
  pfPct,
  pfRate,
  pfDuration,
} from "./profile-constants.js";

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
  if (p === "custom" && state.pfCustomRange?.from && state.pfCustomRange?.to) {
    const start = state.pfCustomRange.from <= state.pfCustomRange.to ? state.pfCustomRange.from : state.pfCustomRange.to;
    const end = state.pfCustomRange.from <= state.pfCustomRange.to ? state.pfCustomRange.to : state.pfCustomRange.from;
    const days = Math.max(1, pfDiff(start, end) + 1);
    return {
      start,
      end,
      days,
      custom: true,
      label: t("chart.customLabel", { from: shortDate(start), to: shortDate(end) }),
    };
  }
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

export function pfDetectedPlan(st) {
  const detected = state.data?.profile?.plans?.[st.name];
  if (!detected) return null;
  const found = pfCatalogPlan(st.service, detected);
  return found ? { label: found[0], price: found[1], currency: found[2] || "USD", auto: true } : { label: detected, price: null, auto: true };
}

export function pfPlanOf(st) {
  const saved = state.pfInfo.plans?.[st.name];
  if (saved) return saved.label === PF_SKIP ? null : { ...saved, auto: false };
  const detected = pfDetectedPlan(st);
  return detected && detected.price !== null ? detected : null;
}

// Cualquier moneda admitida, no solo euros: el resto se tomaba como dólares.
const pfPlanUsd = plan => !plan.currency || plan.currency === "USD" ? plan.price
  : plan.currency === "EUR" ? plan.price / pfRate() : plan.price / currencyRate(plan.currency);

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
  const weekHours = Array.from({ length: 7 }, () => new Array(24).fill(0));  // [día de la semana, 0 = domingo][hora]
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
    for (const key in st.hourTokens) {
      if (!inRange(key)) continue;
      const week = weekHours[pfDate(key).getDay()];
      st.hourTokens[key].forEach((n, h) => { hourTokens[h] += n; week[h] += n; });
    }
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
  // Lo anterior al primer día registrado no es «sin uso»: no se sabe. No cuenta en medias ni en constancia.
  const since = first && first > range.start ? (first > range.end ? range.end : first) : range.start;
  const span = Math.max(1, pfDiff(since, range.end) + 1);
  const previous = pfPrevious(range);
  if (previous) {
    let totalPrev = 0;
    for (const [key, d] of days) if (key >= previous.start && key <= previous.end) totalPrev += d.v[0];
    previous.tokens = totalPrev;
    previous.unknown = !first || previous.start < first;  // sin el periodo entero no hay con qué comparar
    previous.avg = totalPrev / Math.max(1, pfDiff(previous.start, previous.end) + 1);
  }
  const peak = hourTokens.some(Boolean) ? hourTokens.indexOf(Math.max(...hourTokens)) : null;
  let together = null;
  for (const [key, n] of slots) if (!together || n > together.n) together = { n, key };
  const promptTokens = streams.filter(st => (st.measures || []).includes("prompts"))
    .reduce((acc, st) => acc + (streamTokens.get(st.name) || 0), 0);
  const allTime = streams.reduce((s, st) => s + st.tokens, 0);
  const planFit = analyzePlanFit({
    streams,
    range,
    span,
    firstOf,
    quotaPeaks: state.data?.profile?.quotaPeaks || {},
    planOf: pfPlanOf,
    rate: { ...(state.data?.cost?.rates || {}), EUR: pfRate() },
    diffDays: pfDiff,
  });
  return {
    streams, days, today, first, activeKeys, range, sum, maxDay, active, span, since, best, record, current,
    rangeDays: Math.max(1, pfDiff(range.start, range.end) + 1), sessions, sessionTokens, sessionMessages, longest, hours, hourTokens, weekHours, peak, allTime, previous, roi,
    act, together, promptTokens, streamTokens, subSessions, subTokens, agentSeconds, planFit,
    projects: [...projects.values()].filter(p => p.tokens > 0).sort((x, y) => y.tokens - x.tokens),
    models: [...models.values()].sort((a, b) => b.v[0] - a.v[0]),
    services,
    color: pfColor(streams),
  };
}

export function pfCurrent() {
  const revision = state.data.profileRevision ?? stableKey("profile", state.data.profile);
  const source = JSON.stringify([revision, state.pfState.services, state.pfState.off]);
  // El tema solo afecta colores: no debe invalidar la agregación de sesiones, modelos ni planes.
  const key = JSON.stringify([
    source, state.pfState.period, state.pfCustomRange, state.pfCompareMonths,
    stableKey("pfPlans", state.pfInfo.plans), pfRate(), getLocale(),
    state.weekStart, state.timeFormat, state.dateFormat,
  ]);
  if (state.pfMemo.key !== key) {
    const history = state.pfMemo.source === source ? state.pfMemo.history : pfHistory();
    state.pfMemo = { source, history, key, value: pfAggregate(history) };
  }
  const agg = state.pfMemo.value;
  agg.color = pfColor(agg.streams);
  return agg;
}

export function pfLevel(tokens) {
  const def = PF_LEVEL_DEFS.find(([min]) => tokens >= min);
  return [def[0], t(def[1]), isLightTheme() ? def[3] : def[2], def[2]];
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
  if (a.previous.unknown) return { avg, note: t("pf.dataSince", { day: pfDay(a.first || a.today) }) };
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

export function pfMissing(a, measure, { skipSilent = false } = {}) {
  const missing = a.streams.filter(st => (a.streamTokens.get(st.name) || 0) > 0 && !(st.measures || []).includes(measure)
      && !(skipSilent && !(st.measures || []).length))
    .map(st => PF_SERVICES[st.service].label);
  return [...new Set(missing)];
}
export function pfMeasured(a, measure) {
  return a.streams.some(st => (st.measures || []).includes(measure) && (a.streamTokens.get(st.name) || 0) > 0);
}

const TIER_MAP = {
  "rápidos": "fast",
  "equilibrados": "balanced",
  "avanzados": "advanced",
  "sin datos": "unknown",
};
export function pfTierKey(name) {
  const known = state.data?.profile?.modelTiers?.[name];
  if (known) return TIER_MAP[known.tier] || "unknown";
  const n = name.toLowerCase();
  if (/haiku|flash|lite|(^|[\s-])(mini|nano)\b|spark|gemma/.test(n)) return "fast";
  if (/opus|\bpro\b|ultra|\bo[134]\b/.test(n)) return "advanced";
  if (/sonnet/.test(n)) return "balanced";
  return "unknown";
}
export function pfTierInfo(name) {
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
  if (a.previous.unknown) return a.sum[0] ? { text: t("pf.dataSinceCap", { day: pfDay(a.first) }), cls: "" } : null;
  if (!a.previous.tokens) return a.sum[0] ? { text: t("pf.noActivityInCap", { label: a.previous.label }), cls: "" } : null;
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
    // Un periodo propio que acaba antes de hoy termina en su último día; si empieza hace más de un año, entra entero.
    end = a.range.custom && a.range.end < a.today ? a.range.end : a.today;
    start = pfShift(end, -364);
    if (a.range.custom && a.range.start < start) start = a.range.start;
    if (a.range.all && a.range.start < start) start = a.range.start;
  }
  const offset = weekStartsSunday() ? pfDate(start).getDay() : (pfDate(start).getDay() + 6) % 7;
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
      known: Boolean(a.first) && key >= a.first,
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

export function pfCumulative(a) {
  const points = [];
  let acc = 0;
  const cursor = pfDate(a.since);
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

export function pfEfficiency(a) {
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
