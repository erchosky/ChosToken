// Barras diarias con ejes y huecos (detalle de proyecto) y detalle de un día del gráfico de Resumen.
import { t, getLocale, localDate, formatShortDate, formatTime, chartTipFormat, axisDayFormat } from "./i18n.js";
import {
  state,
  byId,
  esc,
  showChosDialog,
  toolColor,
  dot,
  compact,
  money,
  costText,
  duration,
  dateKey,
  formatPct,
  localizeServerName,
} from "./state.js";

const noon = key => new Date(key + "T12:00:00");

export function dateKeysBetween(fromIso, toIso) {
  const start = new Date(fromIso + "T12:00:00");
  const end = new Date(toIso + "T12:00:00");
  if (!Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime())) return [];
  const [a, b] = start <= end ? [start, end] : [end, start];
  // Con un inicio muy antiguo se recorta por ahí: antes el tope de 4000 días se comía los días recientes.
  const oldest = new Date(b);
  oldest.setDate(oldest.getDate() - 3999);
  if (a < oldest) a.setTime(oldest.getTime());
  const out = [];
  const cursor = new Date(a);
  let guard = 0;
  while (cursor <= b && guard++ < 4000) {
    out.push(dateKey(cursor));
    cursor.setDate(cursor.getDate() + 1);
  }
  return out;
}

// Techo del eje con 2 divisiones redondas (ajustado al máximo, sin dejar medio gráfico vacío).
export function axisMax(peak) {
  if (!(peak > 0)) return 2;
  const unit = 10 ** Math.floor(Math.log10(peak / 2));
  const step = [1, 1.5, 2, 2.5, 3, 4, 5, 7.5, 10].find(n => n * unit * 2 >= peak) * unit;
  return step * 2;
}

/** Una barra por día natural entre `from` y `to`: los días sin uso quedan como hueco. */
export function dailyBars(daily, from, to) {
  const byDay = new Map(daily.map(d => [d.day, d]));
  const keys = dateKeysBetween(from, to);
  if (!keys.length) return "";
  const peakDay = daily.reduce((best, d) => (!best || d.tokens > best.tokens ? d : best), null);
  const max = axisMax(peakDay?.tokens || 0);
  const width = Math.min(26, 780 / keys.length);
  const bars = keys.map((key, i) => {
    const d = byDay.get(key);
    if (!d?.tokens) return "";
    const x = 1000 * (i + .5) / keys.length, height = Math.max(1.5, 100 * d.tokens / max);
    return `<g><title>${esc(formatShortDate(key))}: ${compact(d.tokens)} tokens · ${esc(money(d.cost))}</title>` +
      `<rect class="hit" x="${(x - 500 / keys.length).toFixed(2)}" y="0" width="${(1000 / keys.length).toFixed(2)}" height="100"/>` +
      `<rect x="${(x - width / 2).toFixed(2)}" y="${(100 - height).toFixed(2)}" width="${width.toFixed(2)}" height="${height.toFixed(2)}"/></g>`;
  }).join("");
  const ticks = new Set([0, 1, 2, 3, 4].map(n => Math.round(n * (keys.length - 1) / 4)));
  const format = key => keys.length > 330
    ? localDate(noon(key), { month: "short", year: "2-digit" }) : axisDayFormat.format(noon(key));
  const label = t("projects.dailyAria", {
    from: formatShortDate(from), to: formatShortDate(to), active: daily.filter(d => d.tokens > 0).length, total: keys.length,
    peak: compact(peakDay?.tokens || 0), day: peakDay ? formatShortDate(peakDay.day) : "—",
  });
  return `<div class="daily-bars" role="img" aria-label="${esc(label)}">
    <div class="daily-y" aria-hidden="true"><span>${compact(max)}</span><span>${compact(max / 2)}</span><span>0</span></div>
    <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">
      <path class="grid" d="M0 0H1000M0 50H1000M0 100H1000"/>${bars}</svg>
    <div class="daily-x" aria-hidden="true">${[...ticks].map(i =>
      `<span style="left:${(100 * (i + .5) / keys.length).toFixed(2)}%">${esc(format(keys[i]))}</span>`).join("")}</div>
  </div>`;
}

/** Una fila de sesión: cuándo, cuánto duró y qué gastó. */
export function sessionRow({ when, project, model, tool, active, tokens, messages }) {
  const about = [project && `<span class="acct-mask">${esc(localizeServerName(project))}</span>`, esc(model || "—")].filter(Boolean).join(" · ");
  return `<div class="proj-detail-session">
    <span><b>${esc(when)}</b> · ${about} <small class="muted">(<span class="acct-mask">${esc(localizeServerName(tool || ""))}</span>)</small></span>
    <span>${active > 0 ? esc(duration(active * 1000)) + " · " : ""}<b>${compact(tokens)}</b> tok · ${esc(t("projects.messages", { count: messages }))}</span>
  </div>`;
}

const part = (label, value) => `<div class="part"><span>${label}</span><b>${value}</b></div>`;

export function dayBreakdown(data, day) {
  const projects = [], models = new Map(), tools = new Map();
  for (const entry of data?.projectsIndex || []) {
    const values = entry.byDay?.[day];
    if (!values?.[0]) continue;
    projects.push({ name: entry.name, tokens: values[0], cost: values[1], unpriced: values[2] });
    for (const [name, tokens] of Object.entries(entry.byDayModels?.[day] || {})) models.set(name, (models.get(name) || 0) + tokens);
    for (const [name, tokens] of Object.entries(entry.byDayTools?.[day] || {})) tools.set(name, (tools.get(name) || 0) + tokens);
  }
  const ranked = map => [...map].sort((a, b) => b[1] - a[1]);
  const saved = data?.daySessions?.[day];
  return {
    projects: projects.sort((a, b) => b.tokens - a.tokens),
    models: ranked(models),
    tools: ranked(tools),
    sessionCount: saved?.count || 0,
    sessions: (saved?.top || []).map(([index, start, active, tokens, messages, model, tool]) =>
      ({ project: data.projectsIndex?.[index]?.name, start, active, tokens, messages, model, tool })),
  };
}

const SHOWN = 8;

/** Proyectos, modelos y sesiones del día elegido en el gráfico de Resumen. */
export function openDayDetail(day, opener) {
  const info = dayBreakdown(state.data, day);
  const total = info.projects.reduce((sum, p) => sum + p.tokens, 0);
  if (!total) return false;
  const unpriced = info.projects.reduce((sum, p) => sum + p.unpriced, 0);
  const cost = info.projects.reduce((sum, p) => sum + p.cost, 0);
  const title = chartTipFormat.format(noon(day));
  byId("dayDetailTitle").textContent = title.charAt(0).toLocaleUpperCase(getLocale()) + title.slice(1);
  const kpi = (label, value, cls = "") => `<div class="proj-detail-kpi"><small>${esc(label)}</small><b class="${cls}">${esc(value)}</b></div>`;
  byId("dayDetailKpis").innerHTML = kpi(t("common.tokens"), compact(total)) +
    kpi(t("common.apiValue"), costText(total > unpriced ? cost : null, unpriced, total - unpriced), "money") +
    kpi(t("day.projects"), String(info.projects.length)) + kpi(t("day.sessions"), String(info.sessionCount));
  const more = (count, shown) => count > shown ? `<p class="muted">${esc(t("day.more", { count: count - shown }))}</p>` : "";
  const share = tokens => formatPct(100 * tokens / total, 0);
  byId("dayDetailProjects").innerHTML = info.projects.slice(0, SHOWN).map(p =>
    part(`<span class="acct-mask">${esc(localizeServerName(p.name))}</span>`,
      `${compact(p.tokens)} · <span class="money">${esc(costText(p.tokens > p.unpriced ? p.cost : null, p.unpriced, p.tokens - p.unpriced))}</span>`)).join("") +
    more(info.projects.length, SHOWN);
  byId("dayDetailModels").innerHTML = info.models.slice(0, SHOWN).map(([name, tokens]) =>
    part(esc(name), `${compact(tokens)} · ${esc(share(tokens))}`)).join("") + more(info.models.length, SHOWN) +
    `<div class="day-tools">${info.tools.map(([name, tokens]) =>
      part(`${dot(toolColor(name))}<span class="acct-mask">${esc(localizeServerName(name))}</span>`, compact(tokens))).join("")}</div>`;
  byId("dayDetailSessions").innerHTML = info.sessions.map(s => sessionRow({ ...s, when: formatTime(new Date(s.start * 1000)) })).join("") ||
    `<p class="muted">${esc(t("day.noSessions"))}</p>`;
  showChosDialog(byId("dayDetailDialog"), opener);
  return true;
}
