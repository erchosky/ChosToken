// Vista de Proyectos: periodo, filtro por herramienta o cuenta, orden por cabecera, Ver todos y detalle.
import { searchTerms } from "./feedback.js";
import { dailyBars, sessionRow } from "./day-detail.js";
import { t, getLocale, formatShortDate, integerFormat } from "./i18n.js";
import { savePref } from "./api.js";
import {
  state,
  hooks,
  byId,
  esc,
  markButtons,
  showChosDialog,
  icon,
  toolColor,
  dot,
  compact,
  costText,
  dateKey,
  formatPct,
  localizeServerName,
} from "./state.js";

const DEFAULT_VISIBLE = 12;

// El filtro es una herramienta entera («claude») o una sola cuenta («=Claude · Trabajo»).
function serviceMatches(toolName, filter) {
  if (!filter) return true;
  if (filter.startsWith("=")) return toolName === filter.slice(1);
  const low = (toolName || "").toLowerCase();
  if (filter === "claude") return low.startsWith("claude");
  if (filter === "codex") return low.startsWith("codex");
  if (filter === "antigravity") return low.startsWith("antigravity");
  if (filter === "gemini") return low.startsWith("gemini");
  return low.startsWith(filter);
}

function periodCutoff(period) {
  if (period === "all") return null;
  const days = Number(period) || 30;
  const d = new Date(state.data?.refreshedAt || Date.now());
  d.setHours(12, 0, 0, 0);
  d.setDate(d.getDate() - (days - 1));
  return dateKey(d);
}

function periodLabel(period) {
  if (period === "all") return t("chart.periodAll");
  if (period === "1") return t("common.today");
  return t("impact.lastDays", { days: Number(period) || 30 });
}

// «los últimos 7 días» o «todo el historial», para meterlo dentro de una frase.
const periodPhrase = period => period === "all" ? t("chart.periodAll") : period === "1" ? t("projects.phraseToday") : t("chart.periodDays", { days: Number(period) || 30 });

// El motor solo manda la lista de un periodo si es distinta de la del siguiente más amplio.
const SESSION_PERIODS = ["1", "7", "30", "90", "all"];
export function sessionsFor(sessions, period, toolFilter) {
  const from = Math.max(0, SESSION_PERIODS.indexOf(String(period)));
  const key = SESSION_PERIODS.slice(from).find(name => Array.isArray(sessions?.[name]));
  return (key ? sessions[key] : []).filter(s => !toolFilter || serviceMatches(s[6], toolFilter));
}

function mcpFor(byDayMcp, cutoff, toolFilter) {
  const counts = new Map();
  for (const [day, tools] of Object.entries(byDayMcp || {})) {
    if (cutoff && day < cutoff) continue;
    for (const [tool, servers] of Object.entries(tools)) {
      if (toolFilter && !serviceMatches(tool, toolFilter)) continue;
      for (const [server, count] of Object.entries(servers)) counts.set(server, (counts.get(server) || 0) + count);
    }
  }
  return [...counts].sort((a, b) => b[1] - a[1]);
}

function aggregateProject(entry, cutoff, toolFilter, todayIso) {
  const byDay = entry.byDay || {};
  const byDayTools = entry.byDayTools || {};
  const byDayModels = entry.byDayModels || {};
  const byDayToolCost = entry.byDayToolCost || null;
  let tokens = 0;
  let todayTokens = 0;
  let costUsd = 0;
  let unpriced = 0;
  let priced = 0;
  let inTok = 0, outTok = 0, crTok = 0, cwTok = 0;
  let last = "";
  const toolTotals = new Map();
  const modelTotals = new Map();
  const daily = [];

  for (const [day, vals] of Object.entries(byDay)) {
    if (cutoff && day < cutoff) continue;
    if (!Array.isArray(vals) || vals.length < 3) continue;
    const dayTools = byDayTools[day] || {};
    let dayTok = vals[0] || 0;
    let ratio = 1;
    if (toolFilter) {
      let matched = 0;
      for (const [tname, tval] of Object.entries(dayTools)) {
        if (serviceMatches(tname, toolFilter)) {
          matched += tval;
          toolTotals.set(tname, (toolTotals.get(tname) || 0) + tval);
        }
      }
      if (matched <= 0) continue;
      ratio = dayTok > 0 ? matched / dayTok : 0;
      dayTok = matched;
    } else {
      for (const [tname, tval] of Object.entries(dayTools)) {
        toolTotals.set(tname, (toolTotals.get(tname) || 0) + tval);
      }
    }
    const dayModels = byDayModels[day] || {};
    for (const [mname, mval] of Object.entries(dayModels)) {
      modelTotals.set(mname, (modelTotals.get(mname) || 0) + Math.round(mval * ratio));
    }
    tokens += dayTok;
    if (day === todayIso) todayTokens += dayTok;
    let dCost = (vals[1] || 0) * ratio;
    let dUnpriced = Math.round((vals[2] || 0) * ratio);
    const toolCosts = toolFilter && byDayToolCost ? byDayToolCost[day] : null;
    if (toolCosts) {
      // Coste real de las herramientas elegidas, no una parte proporcional a sus tokens.
      dCost = 0;
      dUnpriced = 0;
      for (const [tname, pair] of Object.entries(toolCosts)) {
        if (!serviceMatches(tname, toolFilter) || !Array.isArray(pair)) continue;
        dCost += Number(pair[0]) || 0;
        dUnpriced += Number(pair[1]) || 0;
      }
    }
    costUsd += dCost;
    unpriced += dUnpriced;
    priced += Math.max(0, dayTok - dUnpriced);
    inTok += Math.round((vals[3] || 0) * ratio);
    outTok += Math.round((vals[4] || 0) * ratio);
    crTok += Math.round((vals[5] || 0) * ratio);
    cwTok += Math.round((vals[6] || 0) * ratio);
    if (day > last) last = day;
    daily.push({ day, tokens: dayTok, cost: dCost });
  }
  if (tokens <= 0) return null;

  const tools = [...toolTotals.entries()]
    .sort((a, b) => b[1] - a[1])
    .map(([tool, tok]) => ({ tool, tokens: tok }));
  const models = [...modelTotals.entries()]
    .sort((a, b) => b[1] - a[1]);

  return {
    name: entry.name,
    tokens,
    today: todayTokens,
    cost30: priced > 0 || unpriced === 0 ? costUsd : null,
    pricedTokens30: priced,
    unpricedTokens30: unpriced,
    tools,
    models: models.slice(0, 3).map(([m]) => m),
    modelBreakdown: models,
    last: last || entry.last,
    daily: daily.sort((a, b) => a.day.localeCompare(b.day)),
    inputTokens: inTok,
    outputTokens: outTok,
    cacheRead: crTok,
    cacheWrite: cwTok,
    sessions: sessionsFor(entry.sessions, state.projectPeriod, toolFilter),
    mcp: mcpFor(entry.byDayMcp, cutoff, toolFilter),
  };
}

let renderedList = [];
let projectsCache = { indexRef: null, period: null, tool: null, todayIso: null, list: [] };

function openProjectDetail(name, opener) {
  const project = renderedList.find(p => p.name === name);
  const dialog = byId("projectDetailDialog");
  if (!project || !dialog) return;

  const displayName = localizeServerName(project.name);
  byId("projectDetailTitle").textContent = t("projects.detailTitle", { name: displayName });

  const totalInput = project.inputTokens + project.cacheRead + project.cacheWrite;
  const cacheRate = totalInput > 0 ? (100 * project.cacheRead) / totalInput : null;
  const costDisplay = costText(project.cost30, project.unpricedTokens30, project.pricedTokens30);

  byId("projectDetailKpis").innerHTML = `
    <div class="proj-detail-kpi">
      <small>${esc(t("common.tokens"))} (${esc(periodLabel(state.projectPeriod))})</small>
      <b>${compact(project.tokens)}</b>
    </div>
    <div class="proj-detail-kpi">
      <small>${esc(t("common.apiValue"))}</small>
      <b class="money">${esc(costDisplay)}</b>
    </div>
    <div class="proj-detail-kpi">
      <small>${esc(t("projects.detailCacheRate"))}</small>
      <b>${cacheRate !== null ? esc(formatPct(cacheRate, 1)) : "—"}</b>
      ${totalInput > 0 ? `<small>${esc(t("projects.detailCacheSub", { read: compact(project.cacheRead), total: compact(totalInput) }))}</small>` : ""}
    </div>
    <div class="proj-detail-kpi">
      <small>${esc(t("common.lastUsed"))}</small>
      <b>${esc(formatShortDate(project.last))}</b>
    </div>`;

  // Gráfica diaria del proyecto: todos los días del periodo, también los que no tienen uso
  const cutoff = periodCutoff(state.projectPeriod);
  const daily = project.daily || [];
  const today = dateKey(new Date(state.data?.refreshedAt || Date.now()));
  byId("projectDetailDaily").innerHTML = daily.length
    ? dailyBars(daily, cutoff || daily[0].day, today)
    : `<p class="muted">${esc(t("projects.nonePeriod", { period: periodPhrase(state.projectPeriod) }))}</p>`;

  // Reparto de modelos
  const modelTotal = Math.max(1, project.modelBreakdown.reduce((s, [, v]) => s + v, 0));
  byId("projectDetailModels").innerHTML = project.modelBreakdown.slice(0, 8).map(([m, tok]) =>
    `<div class="part"><span>${esc(m)}</span><b>${compact(tok)} · ${esc(formatPct(100 * tok / modelTotal, 0))}</b></div>`
  ).join("") || `<p class="muted">—</p>`;

  // Herramientas y servidores MCP usados en este proyecto
  const toolsHtml = project.tools.map(item =>
    `<div class="part"><span>${dot(toolColor(item.tool))}<span class="acct-mask">${esc(localizeServerName(item.tool))}</span></span><b>${compact(item.tokens)}</b></div>`
  ).join("");
  const mcpList = project.mcp.slice(0, 6);
  const mcpHtml = mcpList.length
    ? `<p class="muted mcp-title">${esc(t("projects.detailMcp"))}</p>` +
      mcpList.map(([srv, cnt]) => `<div class="part"><span>${esc(srv)}</span><b>${integerFormat.format(cnt)}</b></div>`).join("")
    : "";
  byId("projectDetailTools").innerHTML = (toolsHtml || `<p class="muted">—</p>`) + mcpHtml;

  // Sesiones más largas del proyecto en el periodo
  byId("projectDetailSessions").innerHTML = project.sessions.slice(0, 6)
    .map(([day, , active, tokens, messages, model, tool]) =>
      sessionRow({ when: formatShortDate(day), active, tokens, messages, model, tool })).join("")
    || `<p class="muted">${esc(t("projects.detailNoSessions"))}</p>`;

  showChosDialog(dialog, opener);
}

const SERVICES = [["claude", "Claude"], ["codex", "Codex"], ["antigravity", "Antigravity"], ["gemini", "Gemini CLI"]];

// Solo las herramientas con uso y, si una tiene varias cuentas, cada una debajo.
export function toolOptions(index) {
  const names = [...new Set((index || []).flatMap(entry => (entry.tools || []).map(item => item.tool)))];
  return SERVICES.flatMap(([id, label]) => {
    const accounts = names.filter(name => serviceMatches(name, id)).sort((a, b) => a.localeCompare(b));
    if (!accounts.length) return [];
    return [{ value: id, label }, ...(accounts.length > 1 ? accounts.map(name => ({ value: "=" + name, label: name, account: true })) : [])];
  });
}

let toolMarkup = null;
function renderToolFilter(index) {
  const options = toolOptions(index);
  // Una cuenta renombrada o sin datos ya no está en la lista: mejor verlo todo que una tabla vacía.
  if (options.length && state.projectTool && !options.some(o => o.value === state.projectTool)) state.projectTool = "";
  const select = byId("projectTool");
  let n = 0;
  const markup = `<option value="">${esc(t("projects.allAccounts"))}</option>` + options.map(o => {
    if (o.account) n++;
    // La lista desplegada no se puede difuminar: con la pantalla compartida, las cuentas van numeradas.
    const label = o.account && state.shareMode ? t("projects.accountNumber", { n }) : localizeServerName(o.label);
    return `<option value="${esc(o.value)}">${o.account ? "\u2003" : ""}${esc(label)}</option>`;
  }).join("");
  if (toolMarkup !== markup) select.innerHTML = toolMarkup = markup;
  select.value = state.projectTool;
  select.closest(".field-select").classList.toggle("is-active", Boolean(state.projectTool));
}

function renderSortHeaders() {
  for (const th of document.querySelectorAll("#projectTable th[data-sort]")) {
    const active = th.dataset.sort === state.projectSort;
    const ascending = (th.dataset.sort === "name") !== state.projectSortReverse;
    th.setAttribute("aria-sort", !active ? "none" : ascending ? "ascending" : "descending");
  }
  byId("sort").value = state.projectSort;
}

export function renderProjects() {
  const data = state.data;
  const locale = getLocale();
  const todayIso = dateKey(new Date(data.refreshedAt || Date.now()));
  const cutoff = periodCutoff(state.projectPeriod);

  renderToolFilter(data.projectsIndex);
  renderSortHeaders();
  let projects = [];
  if (Array.isArray(data.projectsIndex) && data.projectsIndex.length) {
    if (projectsCache.indexRef === data.projectsIndex && projectsCache.period === state.projectPeriod &&
        projectsCache.tool === state.projectTool && projectsCache.todayIso === todayIso) {
      projects = projectsCache.list;
    } else {
      for (const entry of data.projectsIndex) {
        const agg = aggregateProject(entry, cutoff, state.projectTool, todayIso);
        if (agg) projects.push(agg);
      }
      projectsCache = { indexRef: data.projectsIndex, period: state.projectPeriod, tool: state.projectTool, todayIso, list: projects };
    }
  } else {
    const all = data.projects || [];
    const fallback = state.projectTool
      ? data.projectsByTool?.[state.projectTool] ??
        all.filter(p => p.tools.some(item => serviceMatches(item.tool, state.projectTool)))
      : all;
    projects = fallback.map(p => ({
      ...p,
      modelBreakdown: (p.models || []).map(m => [m, 0]),
      daily: [],
      inputTokens: 0,
      outputTokens: 0,
      cacheRead: 0,
      cacheWrite: 0,
      sessions: [],
      mcp: [],
    }));
  }

  const terms = searchTerms(byId("query").value);
  const sort = state.projectSort, direction = state.projectSortReverse ? -1 : 1;
  const list = projects.filter(p => {
    const fields = [p.name, localizeServerName(p.name), ...p.models,
      ...p.tools.flatMap(item => [item.tool, localizeServerName(item.tool)])];
    const text = searchTerms(fields.join(" ")).join(" ");
    return terms.every(term => text.includes(term));
  });
  // Sin precio conocido van siempre al final, se ordene como se ordene.
  const missing = p => sort !== "name" && typeof p[sort] !== "number";
  list.sort((a, b) => missing(a) - missing(b)
    || direction * (sort === "name" ? a.name.localeCompare(b.name, locale) : (b[sort] || 0) - (a[sort] || 0)) || b.tokens - a.tokens);

  renderedList = list;
  const visible = state.projectShowAll ? list : list.slice(0, DEFAULT_VISIBLE);
  const periodCol = byId("projPeriodCol");
  if (periodCol) {
    periodCol.querySelector("span").textContent = state.projectPeriod === "all"
      ? t("common.allTime")
      : t(`projects.period${state.projectPeriod}`);
  }
  byId("projectCount").textContent = !projects.length
    ? (!data.projectsIndex?.length && !data.projects?.length ? t("ui.missing")
      : t(state.projectTool ? "projects.noneToolPeriod" : "projects.nonePeriod", { period: periodPhrase(state.projectPeriod) }))
    : !list.length
      ? t("projects.noMatch")
      : t("projects.countPeriod", { shown: visible.length, total: list.length, period: periodLabel(state.projectPeriod) });

  byId("projectTable").hidden = !list.length;
  byId("projectTable").classList.toggle("only-today", state.projectPeriod === "1");  // las dos columnas dirían lo mismo
  byId("projectHint").hidden = !list.length;
  byId("clearProjects").hidden = !terms.length && !state.projectTool;

  const showAllBtn = byId("projectsShowAll");
  if (showAllBtn) {
    showAllBtn.hidden = list.length <= DEFAULT_VISIBLE;
    showAllBtn.textContent = state.projectShowAll
      ? t("projects.showLess")
      : t("projects.showAll", { count: list.length });
    showAllBtn.setAttribute("aria-expanded", String(state.projectShowAll));
  }

  const top = Math.max(1, ...list.map(p => p.tokens));
  const periodCellLabel = periodCol ? periodCol.querySelector("span").textContent : t("common.days30");
  byId("projRows").innerHTML = visible.map(p => {
    const displayName = localizeServerName(p.name);
    const costStr = costText(p.cost30, p.unpricedTokens30, p.pricedTokens30);
    return `<tr role="row" class="proj-clickable" tabindex="0" data-project-open="${esc(p.name)}" aria-label="${esc(t("projects.detailOpenAria", { name: displayName }))}">
      <td role="cell" class="p"><div class="project-name">${icon("folder")}<b>${esc(displayName)}</b></div><small>${esc(p.models.join(" · "))}</small>
        <div class="seg" style="width:${Math.max(3, 100 * p.tokens / top)}%">${p.tools.map(item =>
          `<div style="flex:${item.tokens};background:${toolColor(item.tool)}"></div>`).join("")}</div></td>
      <td role="cell" class="d" data-label="${esc(t("common.today"))}">${p.today ? compact(p.today) : "—"}</td>
      <td role="cell" data-label="${esc(periodCellLabel)}"><b>${compact(p.tokens)}</b></td>
      <td role="cell" data-label="${esc(t("common.apiValue"))}"><span class="money">${esc(costStr)}</span></td>
      <td role="cell" class="t">${p.tools.map(item => `${dot(toolColor(item.tool))}<span class="acct-mask">${esc(localizeServerName(item.tool))}</span> ${compact(item.tokens)}`).join("<br>")}</td>
    </tr>`;
  }).join("");
}

export function initProjects() {
  byId("clearProjects").addEventListener("click", () => {
    byId("query").value = "";
    state.projectTool = "";
    state.projectShowAll = false;
    hooks.renderView();
    byId("query").focus();
  });
  let queryTimer = 0;
  byId("query").addEventListener("input", () => {
    clearTimeout(queryTimer);
    queryTimer = setTimeout(() => hooks.renderView(), 90);
  });
  const sortBy = (field, reverse = false) => {
    state.projectSort = field;
    state.projectSortReverse = reverse;
    state.projectSortChosen = true;
    savePref("projectSort", field);
    hooks.renderView();
  };
  byId("sort").addEventListener("change", event => sortBy(event.currentTarget.value));
  // Volver a pulsar la misma cabecera invierte el orden.
  byId("projectTable").querySelector("thead").addEventListener("click", event => {
    const field = event.target.closest("th[data-sort] button")?.closest("th").dataset.sort;
    if (field) sortBy(field, field === state.projectSort && !state.projectSortReverse);
  });
  byId("projectTool").addEventListener("change", event => {
    state.projectTool = event.currentTarget.value;
    state.projectShowAll = false;
    hooks.renderView();
  });
  byId("projectPeriods").addEventListener("click", event => {
    const button = event.target.closest("[data-projperiod]");
    if (!button) return;
    state.projectPeriod = button.dataset.projperiod;
    state.projectPeriodChosen = true;
    state.projectShowAll = false;
    savePref("projectPeriod", state.projectPeriod);
    markButtons("projperiod", state.projectPeriod);
    hooks.renderView();
  });
  byId("projectsShowAll")?.addEventListener("click", () => {
    state.projectShowAll = !state.projectShowAll;
    hooks.renderView();
  });
  byId("projRows").addEventListener("click", event => {
    const row = event.target.closest("[data-project-open]");
    if (row) openProjectDetail(row.dataset.projectOpen, row);
  });
  byId("projRows").addEventListener("keydown", event => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const row = event.target.closest("[data-project-open]");
    if (!row) return;
    event.preventDefault();
    openProjectDetail(row.dataset.projectOpen, row);
  });
}
