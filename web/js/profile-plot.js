// Gráficos de actividad (mapa de calor, barras, acumulado), reloj de 24 h y tooltip accesible.
import {
  t,
  localDate,
  integerFormat,
  formatHourLabel,
  weekStartsSunday,
} from "./i18n.js";
import {
  state,
  byId,
  esc,
  markButtons,
  css,
  mix,
  alpha,
  dot,
  compact,
  costText,
} from "./state.js";
import { play } from "./motion.js";
import {
  PF_SERVICES,
  PF_LEVELS,
  pfWeekdays,
  pfEmptyCellColor,
  pfDate,
  pfDay,
  pfLongDay,
} from "./profile-constants.js";
import {
  pfWindow,
  pfThresholds,
  pfLevelOf,
  pfCells,
  pfMonthMarks,
  pfCumulative,
} from "./profile-data.js";

export let pfPlotInfo = null;
let lastShown = null;
let pfTipKey = null;
let pfTipBoxRect = null;
let pfHitRect = null;
let pfHoverRaf = 0;
let pfPendingHover = null;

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

  if (state.pfState.mode === "weekly" || (state.pfState.mode === "daily" && a.rangeDays <= 90)) {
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
          ${c.known ? `fill="${lv < 0 ? emptyCell : levels[lv]}"` : 'class="pf-unknown"'}/>`;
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
    const milestoneStroke = css("--pf-milestone-line") || "#ffffff26";
    const crossStroke = css("--pf-crosshair") || "#ffffff55";
    months = pts.map(([key], i) => {
      if ((span - 1 - i) % skip) return "";
      const label = span > 365 ? localDate(pfDate(key), { month: "short", year: "2-digit" }) : pfDay(key);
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
  // Cambiar de periodo o de vista se nota; una lectura nueva del mismo gráfico, no.
  const shown = [state.pfState.mode, state.pfState.period, state.pfState.services, state.pfState.off].join("|");
  if (shown !== lastShown) {
    const bars = box.querySelectorAll(".pf-bar path");
    if (bars.length) bars.forEach(bar => play(bar, { transform: ["scaleY(0)", "scaleY(1)"] }));
    else play(box.firstElementChild, { opacity: [0, 1] });
  }
  lastShown = shown;
  pfPlotInfo = info;
  pfTipKey = null;
  pfTipBoxRect = null;
  pfHitRect = null;
  byId("pfLegend").innerHTML = legend;
  box.tabIndex = 0;
  if (box.scrollWidth > box.clientWidth) box.scrollLeft = box.scrollWidth;
}

export function renderProfilePlotView() {
  markButtons("pfmode", state.pfState.mode);
  renderProfilePlot(state.pfLast);
}

function pfTipHtml(title, key) {
  const d = state.pfLast.days.get(key);
  if (!d && key < (state.pfLast.first || "")) return `<b>${esc(title)}</b><div><span>${esc(t("pf.noDataYet"))}</span></div>`;
  const rows = Object.entries(d?.svc || {}).filter(([, val]) => val).sort((x, y) => y[1] - x[1])
    .map(([s, val]) => `<div><span>${dot(PF_SERVICES[s].color())}${PF_SERVICES[s].label}</span><span>${compact(val)}</span></div>`).join("");
  return `<b>${esc(title)}</b><div><span>${esc(t("common.tokens"))}</span><span>${compact(d?.v[0] || 0)}</span></div>${rows}` +
    (d?.v[1] ? `<div><span>${esc(t("common.messages"))}</span><span>${integerFormat.format(d.v[1])}</span></div>` : "") +
    (d?.v[0] ? `<div><span>${esc(t("common.apiValue"))}</span><span class="money">${esc(costText(d.v[2], d.v[3], d.v[0] - d.v[3]))}</span></div>` : "");
}

function pfShowTip(html, event, key = null) {
  const tip = byId("pfTip");
  const changedContent = key === null || key !== pfTipKey || tip.hidden;
  if (changedContent) tip.innerHTML = html;
  pfTipKey = key;
  tip.hidden = false;
  if (!pfTipBoxRect) pfTipBoxRect = tip.parentElement.getBoundingClientRect();
  const box = pfTipBoxRect;
  const tw = tip.offsetWidth, th = tip.offsetHeight;
  const x = Math.min(event.clientX - box.left + 14, box.width - tw - 8);
  const y = event.clientY - box.top - th - 12;
  tip.style.left = Math.max(8, x) + "px";
  tip.style.top = (y < 8 && event.clientY + th + 18 <= innerHeight ? event.clientY - box.top + 18 : y) + "px";
}

function applyPfHover(event) {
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
    if (!pfHitRect) pfHitRect = target.getBoundingClientRect();
    const rect = pfHitRect;
    const i = Math.max(0, Math.min(pts.length - 1, Math.round((event.clientX - rect.left) / Math.max(1, rect.width) * (pts.length - 1))));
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

export function pfHover(event) {
  if (event.type !== "mousemove") {
    if (pfHoverRaf) { cancelAnimationFrame(pfHoverRaf); pfHoverRaf = 0; }
    pfPendingHover = null;
    applyPfHover(event);
    return;
  }
  pfPendingHover = { target: event.target, clientX: event.clientX, clientY: event.clientY };
  if (pfHoverRaf) return;
  pfHoverRaf = requestAnimationFrame(() => {
    pfHoverRaf = 0;
    const pending = pfPendingHover;
    pfPendingHover = null;
    if (pending) applyPfHover(pending);
  });
}

export function pfHideTip() {
  if (pfHoverRaf) { cancelAnimationFrame(pfHoverRaf); pfHoverRaf = 0; }
  pfPendingHover = null;
  pfTipBoxRect = null;
  pfHitRect = null;
  if (pfPlotInfo?.selected) {
    pfPlotInfo.selected.classList.remove("pf-point");
    pfPlotInfo.selected = null;
  }
  byId("pfTip").hidden = true;
  byId("pfCross")?.setAttribute("visibility", "hidden");
}

export function pfClockSvg(a, size = 260) {
  const c = size / 2, inner = size * .2, outer = size * .44, max = Math.max(...a.hourTokens, 1);
  const pt = (r, deg) => [c + r * Math.sin(deg * Math.PI / 180), c - r * Math.cos(deg * Math.PI / 180)];
  const wedges = a.hourTokens.map((val, h) => {
    const r = inner + (outer - inner) * Math.sqrt(val / max);
    const a0 = h * 15 + 1.2, a1 = (h + 1) * 15 - 1.2;
    const [x0, y0] = pt(inner, a0), [x1, y1] = pt(r, a0), [x2, y2] = pt(r, a1), [x3, y3] = pt(inner, a1);
    const fill = h === a.peak ? a.color : alpha(a.color, val ? .25 + .5 * val / max : .08);
    const title = t("pf.clockWedgeTitle", { h: formatHourLabel(h), hNext: formatHourLabel(h + 1), tokens: compact(val), msgs: integerFormat.format(a.hours[h]) });
    return `<path d="M${x0},${y0}L${x1},${y1}A${r},${r} 0 0 1 ${x2},${y2}L${x3},${y3}A${inner},${inner} 0 0 0 ${x0},${y0}Z" fill="${fill}">
      <title>${esc(title)}</title></path>`;
  }).join("");
  const ringStroke = css("--pf-clock-ring") || "#ffffff12";
  const ring = `<circle cx="${c}" cy="${c}" r="${outer}" fill="none" stroke="${ringStroke}"/>`;
  const labels = [0, 3, 6, 9, 12, 15, 18, 21].map(h => {
    const [x, y] = pt(outer + 14, h * 15 + 7.5);
    return `<text x="${x}" y="${y + 4}" text-anchor="middle">${esc(formatHourLabel(h).replace(":00", ""))}</text>`;
  }).join("");
  const center = a.peak === null ? ""
    : `<text x="${c}" y="${c - 2}" text-anchor="middle" class="pf-clock-big">${esc(formatHourLabel(a.peak))}</text><text x="${c}" y="${c + 16}" text-anchor="middle">${esc(t("pf.clockPeak"))}</text>`;
  const aria = a.peak === null ? t("pf.clockSvgAria") : t("pf.clockSvgAriaPeak", { peak: formatHourLabel(a.peak) });
  return `<svg viewBox="-18 -18 ${size + 36} ${size + 36}" width="${size + 36}" height="${size + 36}" role="img" aria-label="${esc(aria)}">${ring}${wedges}${labels}${center}</svg>`;
}

// Semana por horas: los mismos tokens del reloj, repartidos por día de la semana. El 1 de enero de 2023 fue domingo.
const weekdayName = (day, format) => localDate(new Date(2023, 0, 1 + day, 12), { weekday: format });

export function pfWeekText(a, day, hour) {
  return t("pf.weekSlot", { day: weekdayName(day, "long"), h: formatHourLabel(hour), hNext: formatHourLabel(hour + 1), tokens: compact(a.weekHours[day][hour]) });
}

export function pfWeekPeak(a) {
  let best = null;
  a.weekHours.forEach((row, day) => row.forEach((value, hour) => { if (value > (best?.value || 0)) best = { value, day, hour }; }));
  return best ? t("pf.weekPeak", { slot: pfWeekText(a, best.day, best.hour) }) : t("pf.weekEmpty");
}

export function pfWeekHtml(a) {
  const empty = pfEmptyCellColor(), shades = PF_LEVELS.map(ratio => mix(empty, a.color, ratio));
  const steps = pfThresholds(a.weekHours.flat());
  const days = [0, 1, 2, 3, 4, 5, 6].map(i => (i + (weekStartsSunday() ? 0 : 1)) % 7);
  const rows = days.map(day => `<span>${esc(weekdayName(day, "short"))}</span>` + a.weekHours[day].map((value, hour) => {
    const level = pfLevelOf(value, steps);
    return `<i data-slot="${day}-${hour}" style="background:${level < 0 ? empty : shades[level]}"></i>`;
  }).join("")).join("");
  const hours = [0, 6, 12, 18].map(h => `<span class="pf-week-hour">${esc(formatHourLabel(h))}</span>`).join("");
  return `<div class="pf-week" role="img" aria-label="${esc(t("pf.weekAria") + " " + pfWeekPeak(a))}">${rows}<span></span>${hours}</div>
    <p class="pf-week-note" id="pfWeekNote">${esc(pfWeekPeak(a))}</p>`;
}
