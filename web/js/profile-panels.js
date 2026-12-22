// Renderizado de cabecera, filtros, resumen, pestañas de consumo, actividad, proyectos y modelos de Mi perfil.
import { t, getLocale, localDate, integerFormat, decimalFormat } from "./i18n.js";
import {
  state,
  byId,
  esc,
  updateText,
  markButtons,
  css,
  getColors,
  isLightTheme,
  icon,
  dot,
  compact,
  money,
  costText,
  shortDate,
  formatWh,
  formatWater,
  formatEquivEnergy,
  formatEquivWater,
  localizeServerName,
} from "./state.js";
import {
  PF_SERVICES,
  PF_LEVEL_DEFS,
  pfDay,
  pfAccount,
  pfPct,
  pfMcpName,
  pfHasStreams,
  pfExpanded,
} from "./profile-constants.js";
import {
  pfCurrent,
  pfLevel,
  pfMixParts,
  pfEfficiency,
  pfRoiText,
  pfEvolution,
  pfKpis,
  pfWork,
  pfRecords,
  pfMissing,
  pfMeasured,
  pfTierKey,
  pfTierInfo,
  pfWater,
} from "./profile-data.js";
import { pfFunLine, pfHourLine } from "./profile-fun.js";
import { pfHideTip, pfClockSvg, pfWeekHtml } from "./profile-plot.js";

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
  updateText(byId("pfName"), name);
  byId("pfAvatar").dataset.caption = t("pf.changePhoto");
  byId("pfHandle").hidden = !state.pfInfo.handle;
  updateText(byId("pfHandle"), "@" + state.pfInfo.handle);
  const initials = (state.pfInfo.name || "").trim().split(/\s+/).slice(0, 2).map(w => Array.from(w)[0]).join("").toUpperCase();
  const avatar = state.pfInfo.avatar ? `<img src="${esc(state.pfInfo.avatar)}" alt="">` : initials ? esc(initials) : icon("user");
  if (lastAvatarMarkup !== avatar) {
    byId("pfAvatar").innerHTML = lastAvatarMarkup = avatar;
    byId("pfPreview").replaceChildren(byId("pfAvatar").firstChild.cloneNode(true));
  }
}

export function renderProfileFilters() {
  const all = state.data.profile?.streams || [];
  const countsByService = new Map();
  for (const st of all) countsByService.set(st.service, (countsByService.get(st.service) || 0) + 1);
  const present = Object.keys(PF_SERVICES).filter(s => countsByService.has(s));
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
  const multi = all.filter(st => on(st.service) && countsByService.get(st.service) > 1);
  const toggle = byId("pfToggleAccounts");
  const selected = multi.filter(st => !state.pfState.off.includes(st.name)).length;
  toggle.hidden = !multi.length;
  toggle.classList.toggle("filtered", selected < multi.length);
  updateText(byId("pfCount"), t("pf.accountsCount", { selected, total: multi.length }));
  byId("pfAccounts").hidden = toggle.hidden || toggle.getAttribute("aria-expanded") !== "true";
  byId("pfAccounts").innerHTML = multi.length ? `<span class="muted">${esc(t("pf.filterByAccount"))}</span>` + multi.map(st =>
    `<button class="chip sub" data-pfacc="${esc(st.name)}" aria-pressed="${!state.pfState.off.includes(st.name)}">${dot(PF_SERVICES[st.service].color())}<span class="acct-mask">${esc(pfAccount(st))}</span>${state.pfState.services.length === 1 ? "" : " · " + PF_SERVICES[st.service].label}</button>`).join("") : "";
  for (const key of ["pfsvc", "pfacc"]) {
    if (focus?.[key] !== undefined) {
      [...document.querySelectorAll(".pf-filters button")].find(b => b.dataset[key] === focus[key])?.focus({ preventScroll: true });
    }
  }
}

export function renderProfilePeriods() {
  const all = state.data.profile.streams;
  const yearSet = new Set();
  const monthSet = new Set();
  for (const st of all) {
    for (const k in st.days) {
      yearSet.add(k.slice(0, 4));
      monthSet.add(k.slice(0, 7));
    }
  }
  const years = [...yearSet].sort().reverse();
  const months = [...monthSet].sort().reverse();
  const options = [
    ["7", t("pf.periodLast7")],
    ["30", t("pf.periodLast30")],
    ["90", t("pf.periodLast90")],
    ["365", t("pf.periodLast12m")],
    ...years.map(y => [y, t("pf.periodYear", { year: y })]),
    ["all", t("pf.periodAll")],
    ["custom", t("pf.periodCustom")],
  ];
  if (!options.some(([v]) => v === state.pfState.period)) state.pfState.period = "365";
  byId("pfPeriod").innerHTML = options.map(([v, l]) => `<option value="${v}"${v === state.pfState.period ? " selected" : ""}>${esc(l)}</option>`).join("");
  const custom = byId("pfCustomBar");
  if (custom) {
    custom.hidden = state.pfState.period !== "custom";
    if (!custom.hidden && state.pfCustomRange) {  // periodo recuperado al abrir el panel
      if (!byId("pfFrom").value) byId("pfFrom").value = state.pfCustomRange.from;
      if (!byId("pfTo").value) byId("pfTo").value = state.pfCustomRange.to;
    }
  }
  const cmpA = byId("pfCompareA");
  const cmpB = byId("pfCompareB");
  if (cmpA && cmpB && months.length) {
    const mOpts = months.map(m => {
      const label = localDate(new Date(m + "-15T12:00:00"), { month: "short", year: "numeric" });
      return `<option value="${m}">${esc(label)}</option>`;
    }).join("");
    const prevA = cmpA.value || months[0];
    const prevB = cmpB.value || months[Math.min(1, months.length - 1)];
    cmpA.innerHTML = mOpts;
    cmpB.innerHTML = mOpts;
    cmpA.value = months.includes(prevA) ? prevA : months[0];
    cmpB.value = months.includes(prevB) ? prevB : months[Math.min(1, months.length - 1)];
  }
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
  updateText(byId("pfFun"), pfFunLine(a));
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
  updateText(byId("pfTierName"), t("pf.levelLabel", { name: levelName }));
  updateText(byId("pfLifetime"), t("pf.lifetimeTokens", { tokens: compact(a.allTime) }));
  byId("pfLevel").style.setProperty("--level", levelColor);
  byId("pfLevel").style.setProperty("--level-bg", levelColor + "1c");
  updateText(byId("pfRangeLabel"), "· " + a.range.label);
  updateText(byId("pfTotal"), compact(a.sum[0]));
  updateText(byId("pfDays"), t("pf.daysActive", { active: a.active, span: a.span }));
  const evo = pfEvolution(a);
  byId("pfEvolution").innerHTML = evo ? `<span class="${evo.cls}">${esc(evo.text)}</span>`
    : `${esc(pfDay(a.range.start))} ${a.range.start.slice(0, 4)} – ${esc(pfDay(a.range.end))} ${a.range.end.slice(0, 4)}`;
  updateText(byId("pfValue"), a.sum[3] && a.sum[3] === a.sum[0] ? t("common.noPrice") : money(a.sum[2]));
  byId("pfSaving").innerHTML = a.sum[9]
    ? t(a.sum[13] ? "pf.cacheSavingPartial" : "pf.cacheSaving", { amount: esc(money(a.sum[12])) })
    : esc(t("pf.noCacheReads"));
  updateText(byId("pfValueNote"), a.sum[3]
    ? t("pf.partialEstimate", { tokens: compact(a.sum[3]) })
    : t("pf.apiRateEstimate"));
  const roi = pfRoiText(a), r = a.roi, known = r.cost > 0 || r.free.length > 0;
  byId("pfPlansBtn").hidden = !known;
  byId("pfConfigure").hidden = known;
  byId("pfPlanDetail").hidden = !known;
  updateText(byId("pfMultiple"), known ? roi.big : t("pf.noPlan"));
  updateText(byId("pfPlanCost"), r.cost > 0 ? t("pf.estimatedCost", { amount: money(r.cost) })
    : known ? roi.line : t("pf.enterMonthly"));
  // Con libras, pesos, yenes… decía «por cada dólar»: se nombra la moneda elegida.
  const unit = { EUR: t("pf.unitEuro"), USD: t("pf.unitDollar") }[state.currency] || state.currency;
  updateText(byId("pfPlanDetail"), r.unknown.length
    ? t("pf.excluding", {
        who: r.unknown.length === 1 ? localizeServerName(r.unknown[0].name) : t("pf.excludingAccounts", { count: r.unknown.length }),
        value: costText(r.value, r.unpriced, 1),
      })
    : r.cost
      ? t(r.unpriced ? "pf.apiPerUnitPartial" : "pf.apiPerUnit", { unit })
      : roi.sub);
  const excluded = r.unknown.length ? t("pf.excludingTitle", { list: r.unknown.map(st => localizeServerName(st.name)).join(", ") }) : "";
  byId("pfPlanDetail").title = excluded;
  byId("pfMultiple").title = known ? [roi.sub, excluded].filter(Boolean).join(" · ") : "";
  const verdict = byId("pfPlanVerdict");
  const fitSum = a.planFit?.summary;
  const headline = fitSum?.headline;
  verdict.classList.remove("is-downgrade", "is-upgrade", "is-fit");
  if (!headline) {
    verdict.hidden = true;
  } else {
    verdict.hidden = false;
    if (headline === "downgrade") {
      verdict.classList.add("is-downgrade");
      updateText(verdict, t("pf.verdictSave", { amount: money(fitSum.totalSavingUsd) }));
    } else if (headline === "upgrade") {
      verdict.classList.add("is-upgrade");
      updateText(verdict, t("pf.verdictUpgrade", { count: integerFormat.format(fitSum.upgradeLimits) }));
    } else if (headline === "fit") {
      verdict.classList.add("is-fit");
      updateText(verdict, t("pf.verdictFit"));
    } else {
      verdict.classList.add("is-fit");
      updateText(verdict, t("pf.verdictCollecting"));
    }
  }
}

function pfAdvisorWindowLabel(win) {
  if (win === "5 hours") return t("tiles.slotShort");
  if (win === "weekly") return t("tiles.slotWeekly");
  if (win === "monthly") return t("tiles.slotMonthly");
  return win;
}

function pfAdvisorMessage(item) {
  const days = t("pf.daysSpan", { days: integerFormat.format(item.span) });
  const current = item.plan?.label || "";
  if (item.kind === "no_plan") return t("pf.advisorMsg.noPlan");
  if (item.kind === "downgrade") {
    const key = item.quotaDays < item.span * 0.65 ? "pf.advisorMsg.downgradeMeasured" : "pf.advisorMsg.downgrade";
    return t(key, {
      days,
      measured: integerFormat.format(item.quotaDays),
      peak: integerFormat.format(item.maxPeak),
      current,
      target: item.target.label,
      saving: money(item.savingUsd),
    });
  }
  if (item.kind === "downgrade_api") {
    return t("pf.advisorMsg.downgradeApi", {
      api: money(item.monthlyApiUsd),
      plan: money(item.currentMonthlyUsd),
      current,
      saving: money(item.savingUsd),
    });
  }
  if (item.kind === "unused") {
    return t("pf.advisorMsg.unused", {
      days,
      plan: money(item.currentMonthlyUsd),
      current,
      saving: money(item.savingUsd),
    });
  }
  if (item.kind === "upgrade") {
    const key = item.apiCoversTarget ? "pf.advisorMsg.upgradeCovered" : "pf.advisorMsg.upgrade";
    return t(key, {
      limits: integerFormat.format(item.limits),
      days,
      target: item.target.label,
      extra: money(item.extraUsd),
      api: money(item.monthlyApiUsd),
    });
  }
  if (item.kind === "collecting") {
    return t("pf.advisorMsg.collecting", {
      measured: integerFormat.format(item.quotaDays),
      needed: integerFormat.format(item.minQuotaDays),
      current,
    });
  }
  if (item.currentMonthlyUsd <= 0) {
    return t("pf.advisorMsg.fitFree", { days, limits: integerFormat.format(item.limits) });
  }
  if (item.maxPeak !== null) {
    return t("pf.advisorMsg.fitPeak", {
      peak: integerFormat.format(item.maxPeak),
      limits: integerFormat.format(item.limits),
      days,
      current,
    });
  }
  if (item.roiMultiple !== null && item.roiMultiple >= 1) {
    return t("pf.advisorMsg.fitRoi", {
      multiple: `${decimalFormat.format(item.roiMultiple)}×`,
      current,
      limits: integerFormat.format(item.limits),
      days,
    });
  }
  return t("pf.advisorMsg.fitBase", { current, limits: integerFormat.format(item.limits), days });
}

function renderProfileAdvisor(a) {
  const section = byId("pfAdvisor");
  const items = a.planFit?.items || [];
  section.hidden = !items.length;
  if (!items.length) return;
  updateText(byId("pfAdvisorNote"), t("pf.advisorNote", { period: a.range.label }));
  const badgeKey = {
    downgrade: "pf.advisorBadge.downgrade",
    downgrade_api: "pf.advisorBadge.downgrade_api",
    unused: "pf.advisorBadge.unused",
    upgrade: "pf.advisorBadge.upgrade",
    fit: "pf.advisorBadge.fit",
    collecting: "pf.advisorBadge.collecting",
    no_plan: "pf.advisorBadge.no_plan",
  };
  byId("pfAdvisorList").innerHTML = items.map(item => {
    const color = PF_SERVICES[item.service].color();
    const displayName = localizeServerName(item.name);
    const planMeta = item.plan
      ? (item.currentMonthlyUsd > 0 ? `${item.plan.label} · ${t("pf.advisorMonth", { amount: money(item.currentMonthlyUsd) })}` : item.plan.label)
      : "";
    let pill = t(badgeKey[item.kind] || "pf.advisorBadge.fit");
    if ((item.kind === "downgrade" || item.kind === "downgrade_api" || item.kind === "unused") && item.savingUsd >= 1) {
      pill = t("pf.advisorSave", { amount: money(item.savingUsd) });
    } else if (item.kind === "upgrade" && item.extraUsd > 0) {
      pill = `${t("pf.advisorBadge.upgrade")} · ${t("pf.advisorExtra", { amount: money(item.extraUsd) })}`;
    }
    const winTitle = [...item.byWindow.entries()]
      .map(([w, pct]) => `${pfAdvisorWindowLabel(w)}: ${integerFormat.format(Math.round(pct))} %`)
      .join(" · ");
    const peakHtml = item.maxPeak !== null
      ? `<span class="pf-adv-peak" title="${esc(winTitle)}"><span class="pf-adv-bar" aria-hidden="true"><i style="width:${Math.min(100, item.maxPeak)}%"></i></span>${esc(t("pf.advisorPeak", { peak: integerFormat.format(item.maxPeak) }))} <small class="muted">${esc(t("pf.advisorPeakDays", { days: integerFormat.format(item.quotaDays) }))}</small></span>`
      : `<span class="muted">${esc(t("pf.advisorNoPeak"))}</span>`;
    const limitsText = item.limits === 1
      ? t("pf.advisorLimitsOne")
      : t("pf.advisorLimitsMany", { count: integerFormat.format(item.limits) });
    const apiHtml = item.paidDays > 0 && item.tokens > 0 && item.unpricedTokens < item.tokens
      ? `<span class="money">${esc(t("pf.advisorApiPace", { amount: money(item.monthlyApiUsd) }))}</span>`
      : "";
    const resetsRaw = (state.data?.profile?.quotaResets?.[item.name] || [])
      .filter(r => r.day >= a.range.start && r.day <= a.range.end);
    const wasteHtml = resetsRaw.length
      ? `<span>${esc(t("pf.wasteAdvisorNote", {
        pct: integerFormat.format(Math.round(resetsRaw.reduce((s, r) => s + (r.wasted || 0), 0) / resetsRaw.length)),
        count: resetsRaw.length,
      }))}</span>`
      : "";
    return `<article class="pf-adv-item is-${item.kind}">
      <div class="pf-adv-top">
        <div class="pf-adv-who"><b>${dot(color)}${esc(displayName)}</b>${planMeta ? `<small class="money">${esc(planMeta)}</small>` : ""}</div>
        <span class="pf-adv-pill money">${esc(pill)}</span>
      </div>
      <p class="pf-adv-msg money">${esc(pfAdvisorMessage(item))}</p>
      <div class="pf-adv-facts">${peakHtml}<span>${esc(limitsText)}</span>${apiHtml}${wasteHtml}</div>
    </article>`;
  }).join("");
}

function renderProfileWaste(a) {
  const section = byId("pfWaste");
  if (!section) return;
  const allResets = state.data?.profile?.quotaResets || {};
  const allPeaks = state.data?.profile?.quotaPeaks || {};
  const streamNames = new Set(a.streams.map(s => s.name));
  const { start, end } = a.range;

  const perStream = [];
  const limitDayCounts = new Map();

  for (const stream of a.streams) {
    for (const [day, act] of Object.entries(stream.acts || {})) {
      if (day < start || day > end) continue;
      if (act?.l > 0) limitDayCounts.set(day, (limitDayCounts.get(day) || 0) + act.l);
    }
    const peaks = allPeaks[stream.name] || {};
    for (const [day, wins] of Object.entries(peaks)) {
      if (day < start || day > end) continue;
      if (Object.values(wins || {}).some(v => typeof v === "number" && v >= 99.5)) {
        limitDayCounts.set(day, Math.max(1, limitDayCounts.get(day) || 0));
      }
    }
    const resets = (allResets[stream.name] || []).filter(r => r.day >= start && r.day <= end);
    if (resets.length) {
      const avgWaste = Math.round(resets.reduce((s, r) => s + (r.wasted || 0), 0) / resets.length);
      const hits = resets.filter(r => r.hitLimit).length;
      for (const r of resets) {
        if (r.hitLimit) limitDayCounts.set(r.day, Math.max(1, limitDayCounts.get(r.day) || 0));
      }
      perStream.push({ name: stream.name, service: stream.service, avgWaste, count: resets.length, hits });
    }
  }

  const limitDays = [...limitDayCounts.entries()].sort((x, y) => x[0].localeCompare(y[0]));
  const hasAny = perStream.length > 0 || limitDays.length > 0;
  section.hidden = !streamNames.size;

  const wasteBody = byId("pfWasteBody");
  if (!wasteBody) return;
  if (!hasAny) {
    wasteBody.innerHTML = `<p class="muted">${esc(t("pf.wasteEmpty"))}</p>`;
    return;
  }

  const streamCards = perStream.map(s => {
    const color = PF_SERVICES[s.service]?.color() || css("--accent");
    return `<div class="pf-waste-card">
      <div class="pf-waste-head"><b>${dot(color)}<span class="acct-mask">${esc(localizeServerName(s.name))}</span></b><span class="muted">${esc(t("pf.wasteResetsCount", { count: s.count }))}</span></div>
      <div class="pf-waste-bar" aria-hidden="true"><i style="width:${Math.min(100, s.avgWaste)}%"></i></div>
      <small>${esc(t("pf.wasteAvgUnused", { pct: integerFormat.format(s.avgWaste) }))}</small>
    </div>`;
  }).join("");

  const calHtml = limitDays.length
    ? `<div class="pf-limit-cal-head"><h3>${esc(t("pf.wasteCalendarTitle"))}</h3><span class="muted">${esc(t("pf.wasteLimitHits", { count: limitDays.length }))}</span></div>
      <div class="pf-limit-cal">${limitDays.map(([day, count]) =>
        `<span class="pf-limit-chip" title="${esc(t("pf.wasteDayHit", { day: shortDate(day), count }))}"><b>${esc(shortDate(day))}</b>${count > 1 ? ` ×${count}` : ""}</span>`
      ).join("")}</div>`
    : `<p class="muted pf-waste-none">${esc(t("pf.wasteCalendarEmpty"))}</p>`;

  wasteBody.innerHTML = (streamCards ? `<div class="pf-waste-grid">${streamCards}</div>` : "") + calHtml;
}

function renderProfileCompare(a) {
  const out = byId("pfCompareResult");
  if (!out) return;
  if (!state.pfCompareMonths?.a || !state.pfCompareMonths?.b) {
    out.hidden = true;
    return;
  }
  const sumMonth = ym => {
    let tokens = 0, cost = 0, unpriced = 0;
    for (const [day, d] of a.days.entries()) {
      if (!day.startsWith(ym)) continue;
      tokens += d.v[0] || 0;
      cost += d.v[2] || 0;
      unpriced += d.v[3] || 0;
    }
    return { tokens, cost: costText(cost, unpriced, tokens - unpriced) };
  };
  const mA = sumMonth(state.pfCompareMonths.a);
  const mB = sumMonth(state.pfCompareMonths.b);
  const fmtMonth = ym => localDate(new Date(ym + "-15T12:00:00"), { month: "short", year: "numeric" });
  const delta = mB.tokens > 0
    ? `${mA.tokens >= mB.tokens ? "▲" : "▼"} ${integerFormat.format(Math.abs(Math.round(100 * (mA.tokens - mB.tokens) / mB.tokens)))} %`
    : "—";
  updateText(out, t("pf.compareSummary", {
    a: fmtMonth(state.pfCompareMonths.a),
    tokA: compact(mA.tokens),
    costA: mA.cost,
    b: fmtMonth(state.pfCompareMonths.b),
    tokB: compact(mB.tokens),
    costB: mB.cost,
    delta,
  }));
  out.hidden = false;
}

export function renderProfileUsage() {
  const a = state.pfLast;
  byId("pfKpis").innerHTML = pfKpis(a).slice(1).map(([v, l, c]) =>
    `<div><span>${esc(l)}</span><b>${esc(v)}</b><small>${esc(c)}</small></div>`).join("");
  renderProfileAdvisor(a);
  renderProfileWaste(a);
  renderProfileCompare(a);
  updateText(byId("pfFun"), pfFunLine(a));
  updateText(byId("pfHourText"), pfHourLine(a));
}

export function renderProfileHours() {
  const week = state.pfState.hours === "week";
  markButtons("pfhours", week ? "week" : "clock");
  byId("pfClock").hidden = week;
  byId("pfWeek").hidden = !week;
  byId(week ? "pfWeek" : "pfClock").innerHTML = (week ? pfWeekHtml : pfClockSvg)(state.pfLast);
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
  updateText(byId("pfWorkNote"), [
    measuredIn.length ? t("pf.workDataFrom", { list: measuredIn.join(", ") }) : "",
    silent.length ? t("pf.workSilent", { list: silent.join(", ") }) : "",
  ].filter(Boolean).join(" · "));
  byId("pfWork").innerHTML = pfWork(a).map(w => `<div class="pf-card"><span class="pf-eyebrow">${icon(w.iconName)}${esc(w.title)}</span>
    <b class="${w.measured ? "" : "pf-na"}">${esc(w.value)}</b>${w.lines.map(l => `<small>${esc(l)}</small>`).join("")}${w.note ? `<small class="warning">${esc(w.note)}</small>` : ""}</div>`).join("");

  const rec = pfRecords(a);
  const card = (title, iconName, value, lines) =>
    `<div class="pf-card"><span class="pf-eyebrow">${icon(iconName)}${esc(title)}</span><b>${esc(value)}</b>${lines.map(l => `<small class="acct-mask">${esc(l)}</small>`).join("")}</div>`;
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
  updateText(byId("pfToolsNote"), a.act.t ? t("pf.callsCount", { count: integerFormat.format(a.act.t) }) : "");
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
  updateText(byId("pfProjectsNote"), integerFormat.format(a.projects.length));
  byId("pfProjects").innerHTML = (costly ? `<div class="pf-highlight"><span class="pf-eyebrow">${icon("coins")}${esc(t("pf.topApiProject"))}</span><b class="acct-mask">${esc(localizeServerName(costly.name))}</b>
      <small><span class="money">${esc(costText(costly.cost, costly.unpriced, costly.tokens - costly.unpriced))}</span> ${esc(t("common.inApi"))} · ${compact(costly.tokens)} tokens</small></div>` : "") +
    `<div class="pf-rank">${projectRows.map(pr => {
      const price = `<span class="money">${esc(costText(pr.cost, pr.unpriced, pr.tokens - pr.unpriced))}</span>`;
      const tokens = compact(pr.tokens) + " tokens";
      const share = max ? 100 * (byCost ? pr.cost : pr.tokens) / max : 0;
      return `<div class="pf-model"><div class="top"><b class="acct-mask">${esc(localizeServerName(pr.name))}</b>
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
  updateText(byId("pfImpactLabel"), a.range.label);
  byId("pfImpact").innerHTML = `
    <div class="impact-card"><div class="label"><span>${icon("bolt")}${esc(t("impact.elecLabel"))}</span></div>
      <div class="big energy">${formatWh(wh)}</div><div class="equiv">${esc(formatEquivEnergy(wh))}</div></div>
    <div class="impact-card"><div class="label"><span>${icon("drop")}${esc(state.waterScope === "direct" ? t("pf.impactWaterDirect") : t("pf.impactWaterTotal"))}</span></div>
      <div class="big water">${formatWater(water)}</div><div class="equiv">${esc(formatEquivWater(water))}</div></div>
    <div class="impact-card"><div class="label"><span>${esc(t("pf.impactPerMillion"))}</span></div>
      <div class="big">${a.sum[0] ? formatWh(wh / (a.sum[0] / 1e6)) : "—"}</div><div class="equiv">${esc(a.sum[0] ? t("pf.impactWaterPerMillion", { water: formatWater(water / (a.sum[0] / 1e6)) }) : t("impact.noTokensPeriod"))}</div></div>`;
}
