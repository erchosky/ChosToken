// Análisis de conveniencia de plan: cruza precio mensual, picos diarios de cuota,
// episodios de límite y valor equivalente en API dentro del periodo elegido.

const GOOGLE_LADDER = [
  { label: "Gratis", price: 0, currency: "USD", factor: 0 },
  { label: "Google AI Pro", price: 19.99, currency: "USD", factor: 1 },
  { label: "Google AI Ultra 5x", price: 99.99, currency: "EUR", factor: 5 },
  { label: "Google AI Ultra 20x", price: 219.99, currency: "EUR", factor: 20 },
];

export const PLAN_LADDERS = {
  claude: [
    { label: "Free", price: 0, currency: "USD", factor: 0 },
    { label: "Pro", price: 20, currency: "USD", factor: 1 },
    { label: "Max 5x", price: 100, currency: "USD", factor: 5 },
    { label: "Max 20x", price: 200, currency: "USD", factor: 20 },
  ],
  codex: [
    { label: "Free", price: 0, currency: "USD", factor: 0 },
    { label: "Plus", price: 20, currency: "USD", factor: 1 },
    // OpenAI no publica cuántas veces es cada uno respecto a Plus. Go no está: no se sabe si bastaría para bajar a él.
    { label: "Pro 100", price: 100, currency: "USD", factor: null },
    { label: "Pro 200", price: 200, currency: "USD", factor: null },
    { label: "Pro 500", price: 500, currency: "USD", factor: null },
  ],
  antigravity: GOOGLE_LADDER,
  gemini: GOOGLE_LADDER,
};

const DAYS_PER_MONTH = 30.4375;

// `rate` es USD→EUR (compatibilidad) o un mapa de tipos USD→moneda. Un plan en otra moneda (libras,
// pesos, yenes… que el motor acepta) se tomaba como dólares y falseaba el ROI y la recomendación.
function toUsd(price, currency, rate) {
  if (!currency || currency === "USD") return price;
  const rates = rate && typeof rate === "object" ? rate : null;
  const value = rates ? rates[currency] : currency === "EUR" ? rate : null;
  if (typeof value === "number" && value > 0) return price / value;
  return currency === "EUR" ? price / 0.92 : price;
}

function ladderIndex(service, label) {
  const ladder = PLAN_LADDERS[service] || [];
  const name = String(label || "").trim().toLowerCase();
  const norm = service === "codex" && name === "pro" ? "pro 200" : name;
  if (!norm) return -1;
  return ladder.findIndex(item => {
    const target = item.label.toLowerCase();
    return target === norm || (target === "gratis" && norm === "free") || (target === "free" && norm === "gratis");
  });
}

function collectPeaks(rawDays, start, end) {
  const byWindow = new Map();
  let quotaDays = 0;
  let maxPeak = null;
  if (rawDays && typeof rawDays === "object") {
    for (const [day, windows] of Object.entries(rawDays)) {
      if (day < start || day > end || !windows || typeof windows !== "object") continue;
      let seenDay = false;
      for (const [win, pct] of Object.entries(windows)) {
        if (typeof pct !== "number" || !Number.isFinite(pct) || pct < 0 || pct > 100) continue;
        seenDay = true;
        byWindow.set(win, Math.max(byWindow.get(win) ?? 0, pct));
        maxPeak = maxPeak === null ? pct : Math.max(maxPeak, pct);
      }
      if (seenDay) quotaDays++;
    }
  }
  return { quotaDays, maxPeak: maxPeak === null ? null : Math.round(maxPeak), byWindow };
}

function pickDowngradeTarget(ladder, idx, maxPeak, currentUsd, monthlyApiUsd, paidDays, unpriced, rate) {
  const current = ladder[idx];
  if (!current || idx <= 1) return null;
  let chosen = null;
  for (let i = 1; i < idx; i++) {
    const candidate = ladder[i];
    const candUsd = toUsd(candidate.price, candidate.currency, rate);
    if (currentUsd - candUsd < 1) continue;
    if (current.factor && candidate.factor) {
      const ratioPct = (candidate.factor / current.factor) * 100;
      const fitsDirectly = maxPeak <= ratioPct;
      // En un plan superior (ej. 20x → 5x), no pasar del 40 % en semanas con 0 límites es señal clara de holgura.
      const immediateOversized = i === idx - 1 && maxPeak <= 45;
      if (fitsDirectly || immediateOversized) {
        chosen = { target: candidate, targetUsd: candUsd, savingUsd: currentUsd - candUsd, tight: !fitsDirectly };
        break;
      }
    } else if (i === idx - 1) {
      const clearlyLow = maxPeak <= 25 || (maxPeak <= 35 && paidDays >= 14 && unpriced === 0 && monthlyApiUsd < currentUsd);
      if (clearlyLow) {
        chosen = { target: candidate, targetUsd: candUsd, savingUsd: currentUsd - candUsd, tight: maxPeak > 25 };
      }
    }
  }
  return chosen;
}

export function evaluateStreamPlan({
  stream,
  plan,
  range,
  span,
  firstDay,
  rawPeaks,
  rate,
  diffDays,
}) {
  const { start, end } = range;
  let tokens = 0;
  let apiValueUsd = 0;
  let unpricedTokens = 0;
  let activeDays = 0;
  for (const [day, v] of Object.entries(stream.days || {})) {
    if (day < start || day > end) continue;
    if (v[0] > 0) activeDays++;
    tokens += v[0] || 0;
    apiValueUsd += v[2] || 0;
    unpricedTokens += v[3] || 0;
  }
  let limits = 0;
  let limitDays = 0;
  for (const [day, a] of Object.entries(stream.acts || {})) {
    if (day < start || day > end) continue;
    if (a?.l > 0) {
      limits += a.l;
      limitDays++;
    }
  }
  const { quotaDays, maxPeak, byWindow } = collectPeaks(rawPeaks, start, end);
  const since = firstDay && firstDay <= end ? (firstDay > start ? firstDay : start) : null;
  const paidDays = since ? Math.max(1, diffDays(since, end) + 1) : 0;
  const monthlyApiUsd = paidDays > 0 ? (apiValueUsd * DAYS_PER_MONTH) / paidDays : 0;
  const currentMonthlyUsd = plan ? toUsd(plan.price, plan.currency, rate) : 0;
  const periodPlanUsd = plan && paidDays > 0 ? (currentMonthlyUsd * paidDays) / DAYS_PER_MONTH : 0;
  const roiMultiple = periodPlanUsd > 0 && unpricedTokens < tokens ? apiValueUsd / periodPlanUsd : null;

  const base = {
    stream,
    service: stream.service,
    name: stream.name,
    plan,
    tokens,
    activeDays,
    paidDays,
    span,
    apiValueUsd,
    unpricedTokens,
    monthlyApiUsd,
    currentMonthlyUsd,
    roiMultiple,
    limits,
    limitDays,
    quotaDays,
    maxPeak,
    byWindow,
    target: null,
    savingUsd: 0,
    extraUsd: 0,
    tight: false,
    apiCoversTarget: false,
    minQuotaDays: Math.min(7, Math.max(5, Math.ceil(span * 0.5))),
    kind: "fit",
  };

  if (!plan) {
    return { ...base, kind: "no_plan" };
  }

  const ladder = PLAN_LADDERS[stream.service] || [];
  const idx = ladderIndex(stream.service, plan.label);
  const next = idx >= 0 && idx < ladder.length - 1 ? ladder[idx + 1] : null;
  const nextUsd = next ? toUsd(next.price, next.currency, rate) : 0;

  if (tokens === 0 && limits === 0 && quotaDays === 0) {
    if (currentMonthlyUsd > 0 && span >= 14) {
      return { ...base, kind: "unused", savingUsd: currentMonthlyUsd };
    }
    return { ...base, kind: "collecting" };
  }

  // 1. Subir compensa si chocas repetidamente con el límite y existe un peldaño superior.
  const hitsHard = limits >= 4 || (limits >= 2 && span <= 14) ||
    (limits >= 3 && (maxPeak === null || maxPeak >= 85 || (unpricedTokens === 0 && monthlyApiUsd >= nextUsd)));
  if (next && hitsHard) {
    return {
      ...base,
      kind: "upgrade",
      target: next,
      extraUsd: Math.max(0, nextUsd - currentMonthlyUsd),
      apiCoversTarget: unpricedTokens === 0 && paidDays >= 7 && monthlyApiUsd >= nextUsd,
    };
  }

  // 2. Plan gratuito sin choques repetidos: cubre bien el uso actual.
  if (currentMonthlyUsd <= 0) {
    return { ...base, kind: "fit" };
  }

  // 3. Bajar a un plan inferior de pago cuando no hay límites y el pico de cuota es bajo durante varios días.
  if (limits === 0 && idx > 1 && quotaDays >= base.minQuotaDays && maxPeak !== null) {
    const down = pickDowngradeTarget(ladder, idx, maxPeak, currentMonthlyUsd, monthlyApiUsd, paidDays, unpricedTokens, rate);
    if (down) {
      return {
        ...base,
        kind: "downgrade",
        target: down.target,
        savingUsd: down.savingUsd,
        tight: down.tight,
      };
    }
  }

  // 4. Si ya estás en el plan de pago base (o sin escalón menor) pero tu equivalente API es muy inferior a la cuota mensual.
  if (limits === 0 && paidDays >= 14 && tokens > 0 && unpricedTokens === 0 &&
      monthlyApiUsd < currentMonthlyUsd * 0.75 && currentMonthlyUsd - monthlyApiUsd >= 3 &&
      (maxPeak === null || maxPeak <= 50)) {
    return {
      ...base,
      kind: "downgrade_api",
      savingUsd: currentMonthlyUsd - monthlyApiUsd,
    };
  }

  // 5. En un plan superior sin límites y con pocos días de historial de cuota aún: ser transparentes.
  if (limits === 0 && idx > 1 && quotaDays < base.minQuotaDays) {
    return { ...base, kind: "collecting" };
  }

  return { ...base, kind: "fit" };
}

export function analyzePlanFit({
  streams,
  range,
  span,
  firstOf,
  quotaPeaks,
  planOf,
  rate,
  diffDays,
}) {
  const items = [];
  for (const stream of streams || []) {
    const plan = planOf(stream);
    const rawPeaks = quotaPeaks?.[stream.name];
    const item = evaluateStreamPlan({
      stream,
      plan,
      range,
      span,
      firstDay: firstOf?.get(stream.name) || null,
      rawPeaks,
      rate,
      diffDays,
    });
    if (item.tokens === 0 && item.limits === 0 && item.quotaDays === 0 && item.kind === "no_plan") continue;
    items.push(item);
  }
  // Orden de atención: primero recomendaciones accionables (ahorrar / subir / sin uso), luego encaja, luego pendientes.
  const rank = { downgrade: 0, unused: 1, upgrade: 2, downgrade_api: 3, fit: 4, collecting: 5, no_plan: 6 };
  items.sort((a, b) => (rank[a.kind] - rank[b.kind]) || (b.savingUsd - a.savingUsd) || (b.limits - a.limits) || (b.tokens - a.tokens));

  let totalSavingUsd = 0;
  let upgradeCount = 0;
  let upgradeLimits = 0;
  let fitCount = 0;
  let collectingCount = 0;
  let noPlanCount = 0;
  for (const item of items) {
    if (item.kind === "downgrade" || item.kind === "downgrade_api" || item.kind === "unused") {
      totalSavingUsd += item.savingUsd;
    } else if (item.kind === "upgrade") {
      upgradeCount++;
      upgradeLimits += item.limits;
    } else if (item.kind === "fit") {
      fitCount++;
    } else if (item.kind === "collecting") {
      collectingCount++;
    } else if (item.kind === "no_plan") {
      noPlanCount++;
    }
  }

  let headline = null;
  if (totalSavingUsd >= 1) headline = "downgrade";
  else if (upgradeCount > 0) headline = "upgrade";
  else if (fitCount > 0 && collectingCount === 0) headline = "fit";
  else if (collectingCount > 0) headline = "collecting";

  return {
    items,
    summary: {
      totalSavingUsd,
      upgradeCount,
      upgradeLimits,
      fitCount,
      collectingCount,
      noPlanCount,
      headline,
    },
  };
}
