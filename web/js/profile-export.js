// Exportación del perfil como tarjeta PNG (sin librerías externas, adaptada a tema oscuro y claro).
import { t, getLocale, integerFormat, decimalFormat, formatHourLabel } from "./i18n.js";
import { postProfileExport } from "./api.js";
import {
  state,
  byId,
  isLightTheme,
  mix,
  compact,
  money,
  formatWh,
  formatWater,
  formatEquivEnergy,
  formatEquivWater,
  localizeServerName,
} from "./state.js";
import {
  PF_LEVELS,
  pfWindow,
  pfCells,
  pfThresholds,
  pfLevelOf,
  pfMonthMarks,
  pfWeekdays,
  pfLevel,
  pfFilterLabel,
  pfRoiText,
  pfKpis,
  pfRecords,
  pfWork,
  pfEvolution,
  pfMixParts,
  pfCacheRate,
  pfCacheTier,
  pfWater,
  pfFunLine,
  pfDay,
  pfPct,
  pfMcpName,
  pfLoadImage,
  pfToast,
} from "./profile.js";

function pfRound(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function exportPalette() {
  if (isLightTheme()) {
    return {
      bgTop: "#f7f8fc",
      bgBottom: "#edf0f7",
      panel: "#ffffff",
      panelAlt: "#f3f5fa",
      panelApi: "#f2eeff",
      panelRoi: "#ebf9f4",
      panelEco: "#f1f4fa",
      border: "#d7dce8",
      text: "#141824",
      dim: "#464e66",
      faint: "#5f6882",
      muted: "#707994",
      accent: "#5a3cd9",
      apiValue: "#4d2ec9",
      roiValue: "#0c7b5c",
      up: "#0c7b5c",
      down: "#b45309",
      energy: "#b45309",
      water: "#2563eb",
      emptyCell: "#e3e7f1",
      avatarA: "#6347e0",
      avatarB: "#2563eb",
      avatarFg: "#ffffff",
      badgeFg: "#ffffff",
    };
  }
  return {
    bgTop: "#151827",
    bgBottom: "#0b0d14",
    panel: "#171a23",
    panelAlt: "#1b1f2b",
    panelApi: "#1b1830",
    panelRoi: "#13241f",
    panelEco: "#202431",
    border: "#2a2e3b",
    text: "#f3f4fa",
    dim: "#b6bbce",
    faint: "#969db4",
    muted: "#6d7389",
    accent: "#b3a2ff",
    apiValue: "#d4c9ff",
    roiValue: "#7ff0cc",
    up: "#7ff0cc",
    down: "#ffc078",
    energy: "#ffc078",
    water: "#73aaff",
    emptyCell: "#232736",
    avatarA: "#3b2f6b",
    avatarB: "#1d3a5c",
    avatarFg: "#efeaff",
    badgeFg: "#141127",
  };
}

export async function pfRenderCard() {
  const a = state.pfLast;
  const pal = exportPalette();
  const locale = getLocale();
  const W = 1200, pad = 56, scale = 2;
  const font = '-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif';
  const win = pfWindow(a), cells = pfCells(a, win);
  const cell = Math.floor((W - pad * 2 - 40) / win.weeks), H = 2400;
  const canvas = document.createElement("canvas");
  canvas.width = W * scale;
  canvas.height = H * scale;
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);

  const text = (str, x, y, size, color = pal.text, weight = 400, align = "left") => {
    ctx.font = `${weight} ${size}px ${font}`;
    ctx.fillStyle = color;
    ctx.textAlign = align;
    ctx.fillText(String(str), x, y);
  };
  const fit = (str, max, size, weight = 400) => {
    let out = String(str);
    ctx.font = `${weight} ${size}px ${font}`;
    while (out.length > 3 && ctx.measureText(out).width > max) out = out.slice(0, -2) + "…";
    return out;
  };
  const panel = (x, y, w, h, fill = pal.panel) => {
    pfRound(ctx, x, y, w, h, 18);
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.strokeStyle = pal.border;
    ctx.stroke();
  };

  const grad = ctx.createLinearGradient(0, 0, W, H);
  grad.addColorStop(0, pal.bgTop);
  grad.addColorStop(1, pal.bgBottom);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, W, H);

  // Cabecera
  const ax = pad + 60, ay = pad + 60;
  ctx.save();
  ctx.beginPath();
  ctx.arc(ax, ay, 60, 0, Math.PI * 2);
  ctx.closePath();
  ctx.clip();
  if (state.pfInfo.avatar) {
    try { ctx.drawImage(await pfLoadImage(state.pfInfo.avatar), ax - 60, ay - 60, 120, 120); } catch { /* sin foto */ }
  } else {
    const g = ctx.createLinearGradient(ax - 60, ay - 60, ax + 60, ay + 60);
    g.addColorStop(0, pal.avatarA);
    g.addColorStop(1, pal.avatarB);
    ctx.fillStyle = g;
    ctx.fillRect(ax - 60, ay - 60, 120, 120);
    text((state.pfInfo.name || "?").split(/\s+/).map(w => Array.from(w)[0] || "").join("").slice(0, 2).toUpperCase(), ax, ay + 15, 42, pal.avatarFg, 700, "center");
  }
  ctx.restore();
  text(fit(state.pfInfo.name || t("nav.profile"), 560, 40, 700), ax + 90, ay - 8, 40, pal.text, 700, "left");
  if (state.pfInfo.handle) text("@" + state.pfInfo.handle, ax + 90, ay + 26, 20, pal.faint);
  const [, levelName, levelColor] = pfLevel(a.allTime);
  ctx.font = `650 15px ${font}`;
  const badge = t("pf.cardBadge", { level: levelName, tokens: compact(a.allTime) });
  const bw = ctx.measureText(badge).width + 26;
  pfRound(ctx, ax + 90, ay + 40, bw, 28, 14);
  ctx.fillStyle = levelColor;
  ctx.fill();
  text(badge, ax + 90 + bw / 2, ay + 59, 15, pal.badgeFg, 650, "center");
  text("ChosToken", W - pad, pad + 28, 24, pal.accent, 750, "right");
  text(a.range.label, W - pad, pad + 56, 16, pal.dim, 400, "right");
  text(fit(pfFilterLabel(a), 420, 14), W - pad, pad + 80, 14, pal.faint, 400, "right");

  // Valor de API y ROI
  let y = pad + 158;
  const half = (W - pad * 2 - 20) / 2;
  panel(pad, y, half, 140, pal.panelApi);
  text(t("pf.cardApiHead"), pad + 24, y + 34, 13, pal.dim, 650);
  const apiValue = a.sum[3] && a.sum[3] === a.sum[0] ? t("common.noPrice") : money(a.sum[2]);
  text(apiValue, pad + 24, y + 92, 56, pal.apiValue, 750);
  const apiDesc = (a.sum[3] > 0 ? t("pf.cardApiPartial") : t("pf.cardApiNoSub")) +
    (a.sum[9] ? t("pf.cardApiCache", { amount: money(a.sum[12]) }) : "");
  text(fit(apiDesc, half - 48, 14), pad + 24, y + 122, 14, pal.faint);

  const roi = pfRoiText(a);
  panel(pad + half + 20, y, half, 140, pal.panelRoi);
  text(t("pf.cardRoiHead"), pad + half + 44, y + 34, 13, pal.dim, 650);
  text(roi.big, pad + half + 44, y + 92, 56, pal.roiValue, 750);
  ctx.font = `750 56px ${font}`;
  const roiW = ctx.measureText(roi.big).width;
  text(fit(roi.line, half - roiW - 60, 16, 560), pad + half + 60 + roiW, y + 76, 16, pal.text, 560);
  text(fit(roi.sub, half - roiW - 60, 13), pad + half + 60 + roiW, y + 98, 13, pal.faint);

  // Cifras
  y += 164;
  panel(pad, y, W - pad * 2, 112);
  const kw = (W - pad * 2) / 5;
  pfKpis(a).forEach(([v, l, c], i) => {
    const cx = pad + kw * i + kw / 2;
    if (i) {
      ctx.beginPath();
      ctx.moveTo(pad + kw * i, y + 20);
      ctx.lineTo(pad + kw * i, y + 92);
      ctx.strokeStyle = pal.border;
      ctx.stroke();
    }
    text(v, cx, y + 46, 28, pal.text, 650, "center");
    text(l, cx, y + 73, 15, pal.dim, 400, "center");
    text(fit(c, kw - 16, 12), cx, y + 94, 12, pal.faint, 400, "center");
  });

  // Récords
  y += 136;
  const rec = pfRecords(a), qw = (W - pad * 2 - 3 * 16) / 4;
  [
    [t("pf.cardLongest"), rec.session?.value || "—", rec.session?.lines.slice(0, 2) || []],
    [t("pf.cardPeakDay"), rec.day?.value || "—", rec.day ? [pfDay(a.maxDay.key), rec.day.lines[1]] : []],
    [t("pf.cardStreak"), `${rec.streak.current} d`, [
      t("pf.cardStreakRecord", { record: rec.streak.record }),
      rec.streak.current >= rec.streak.record && rec.streak.record
        ? t("pf.cardStreakAtRecord")
        : t("pf.cardStreakToGo", { n: rec.streak.record - rec.streak.current + 1 }),
    ]],
    [t("pf.cardConsistency"), pfPct(rec.active.pct, 0), [t("pf.cardConsistencySub", { active: rec.active.active, span: rec.active.span }), ""]],
  ].forEach(([label, value, lines], i) => {
    const x = pad + i * (qw + 16);
    panel(x, y, qw, 118, pal.panelAlt);
    text(label, x + 18, y + 28, 12, pal.faint, 650);
    text(value, x + 18, y + 64, 28, pal.text, 700);
    lines.forEach((l, j) => l && text(fit(l, qw - 36, 13), x + 18, y + 88 + j * 18, 13, pal.dim));
  });

  // Tu IA trabajando
  y += 162;
  const work = Object.fromEntries(pfWork(a).map(w => [w.id, w]));
  const evo = pfEvolution(a);
  text(t("pf.workTitle"), pad, y + 6, 22, pal.text, 650);
  if (evo) text(fit(evo.text, 640, 15, 560), W - pad, y + 6, 15, evo.cls === "down" ? pal.down : pal.up, 560, "right");
  y += 22;
  ["agents", "subagents", "hours", "prompts", "power"].forEach((id, i) => {
    const w = work[id], cw = (W - pad * 2 - 4 * 14) / 5, x = pad + i * (cw + 14);
    panel(x, y, cw, 96, pal.panelAlt);
    text(fit(w.title.toUpperCase(), cw - 30, 11, 650), x + 16, y + 26, 11, pal.faint, 650);
    text(w.value, x + 16, y + 60, 26, w.measured ? pal.text : pal.muted, 700);
    text(fit(w.lines[0] || "", cw - 30, 12), x + 16, y + 82, 12, pal.dim);
  });
  y += 120;
  const topMcp = [...a.act.mcp].sort((x, y2) => y2[1] - x[1])[0];
  const pricedProjects = a.projects.filter(pr => pr.unpriced < pr.tokens);
  const costly = pricedProjects.length ? pricedProjects.reduce((x, y2) => y2.cost > x.cost ? y2 : x) : null;
  const facts = [
    t("pf.cardToolCalls", { n: integerFormat.format(a.act.t) }),
    t("pf.cardFilesMod", { n: integerFormat.format(a.act.files.size) }),
    t("pf.cardCompactions", { n: integerFormat.format(a.act.c) }),
    t("pf.cardLimits", { n: integerFormat.format(a.act.l) }),
    topMcp ? t("pf.cardTopMcp", { name: pfMcpName(topMcp[0]) }) : "",
    t("pf.cardProjectsCount", { n: a.projects.length }),
    costly ? t("pf.cardCostly", { name: localizeServerName(costly.name), cost: money(costly.cost) }) : "",
  ].filter(Boolean).join("  ·  ");
  text(fit(facts, W - pad * 2, 14), W / 2, y, 14, pal.dim, 400, "center");

  // Mapa de calor
  y += 44;
  text(t("pf.tokenUsage"), pad, y, 22, pal.text, 650);
  y += 24;
  const th = pfThresholds(cells.filter(c => c.inRange).map(c => c.t));
  const levels = PF_LEVELS.map(ratio => mix(pal.emptyCell, a.color, ratio));
  const gx = pad + 40, size = cell - Math.max(2, Math.round(cell * .16));
  pfMonthMarks(win).forEach(m => text(m.label, gx + m.col * cell, y + 12, 12, pal.faint));
  pfWeekdays().forEach((w, r) => w && text(w, pad, y + 20 + r * cell + size * .8, 12, pal.faint));
  for (const c of cells) {
    const lv = pfLevelOf(c.t, th);
    ctx.globalAlpha = c.inRange ? 1 : .28;
    pfRound(ctx, gx + c.col * cell, y + 20 + c.row * cell, size, size, Math.max(2, size * .26));
    ctx.fillStyle = lv < 0 ? pal.emptyCell : levels[lv];
    ctx.fill();
  }
  ctx.globalAlpha = 1;
  y += 20 + 7 * cell + 48;

  // Mezcla de tokens y modelos
  const colW = (W - pad * 2 - 40) / 2;
  text(t("pf.cardMixTitle"), pad, y, 22, pal.text, 650);
  text(t("pf.tabModels"), pad + colW + 40, y, 22, pal.text, 650);
  const parts = pfMixParts(a), partTotal = parts.reduce((s, p) => s + p.value, 0) || 1;
  let bx = pad;
  parts.filter(p => p.value > 0).forEach(p => {
    const w = Math.max(3, colW * p.value / partTotal);
    pfRound(ctx, bx, y + 20, Math.max(2, w - 2), 14, 4);
    ctx.fillStyle = p.color;
    ctx.fill();
    bx += w;
  });
  let ry = y + 34;
  parts.forEach(p => {
    ry += 30;
    ctx.beginPath();
    ctx.arc(pad + 6, ry - 5, 5, 0, Math.PI * 2);
    ctx.fillStyle = p.color;
    ctx.fill();
    text(p.label, pad + 20, ry, 15, pal.dim);
    text(`${compact(p.value)} · ${pfPct(100 * p.value / partTotal, 1)}`, pad + colW, ry, 15, pal.text, 560, "right");
  });
  ry += 14;
  const cache = pfCacheRate(a);
  [
    [t("pf.cardCacheHit"), cache === null ? "—" : `${pfPct(cache, 1)} · ${pfCacheTier(cache)}`],
    [t("pf.cardFavModel"), a.models[0]?.name || "—"],
    [t("pf.cardPeakHour"), a.peak === null ? "—" : `${formatHourLabel(a.peak)}–${formatHourLabel(a.peak + 1)}`],
    [t("pf.cardSessions"), integerFormat.format(a.sessions)],
  ].forEach(([l, v]) => {
    ry += 30;
    text(l, pad, ry, 15, pal.dim);
    text(v, pad + colW, ry, 15, pal.text, 560, "right");
    ctx.fillStyle = pal.border;
    ctx.fillRect(pad, ry + 10, colW, 1);
  });
  let my = y + 8;
  const modelMax = a.models[0]?.v[0] || 1;
  a.models.slice(0, 6).forEach(m => {
    my += 44;
    const mx = pad + colW + 40;
    text(fit(m.name, colW - 120, 16, 560), mx, my, 16, pal.text, 560);
    text(`${compact(m.v[0])} · ${decimalFormat.format(100 * m.v[0] / Math.max(1, a.sum[0]))}%`, mx + colW, my, 14, pal.faint, 400, "right");
    pfRound(ctx, mx, my + 10, colW, 6, 3);
    ctx.fillStyle = pal.border;
    ctx.fill();
    pfRound(ctx, mx, my + 10, Math.max(6, colW * m.v[0] / modelMax), 6, 3);
    ctx.fillStyle = a.color;
    ctx.fill();
  });

  // Huella
  y = Math.max(ry, my) + 46;
  const water = pfWater(a), hw = (W - pad * 2 - 20) / 2;
  [
    [`⚡ ${formatWh(a.sum[4])}`, t("impact.elecLabel"), formatEquivEnergy(a.sum[4]), pal.energy],
    [`💧 ${formatWater(water)}`, state.waterScope === "direct" ? t("pf.impactWaterDirect") : t("chart.waterTotalCol"), formatEquivWater(water), pal.water],
  ].forEach(([v, l, e, c], i) => {
    const x = pad + i * (hw + 20);
    pfRound(ctx, x, y, hw, 104, 16);
    ctx.fillStyle = pal.panelEco;
    ctx.fill();
    ctx.strokeStyle = pal.border;
    ctx.stroke();
    text(l, x + 20, y + 30, 14, pal.dim);
    text(v, x + 20, y + 66, 28, c, 650);
    text(fit(e, hw - 40, 13), x + 20, y + 90, 13, pal.faint);
  });

  y += 140;
  const fun = pfFunLine(a, { trollOnly: true });
  if (fun) {
    ctx.font = `400 16px ${font}`;
    const maxW = W - pad * 2, words = fun.split(" "), wrapped = [""];
    for (const w of words) {
      const next = wrapped.at(-1) ? `${wrapped.at(-1)} ${w}` : w;
      if (ctx.measureText(next).width <= maxW || !wrapped.at(-1)) wrapped[wrapped.length - 1] = next;
      else if (wrapped.length < 2) wrapped.push(w);
      else { wrapped[1] = fit(`${wrapped[1]} ${w}`, maxW, 16); break; }
    }
    wrapped.forEach((line, i) => text(line, W / 2, y + i * 24, 16, pal.dim, 400, "center"));
    y += (wrapped.length - 1) * 24;
  }
  y += 46;
  const dateStr = new Date().toLocaleDateString(locale, { day: "numeric", month: "long", year: "numeric" });
  text(t("pf.cardFooter", { date: dateStr }), W / 2, y, 13, pal.muted, 400, "center");

  const out = document.createElement("canvas");
  out.width = W * scale;
  out.height = Math.min(H, y + 34) * scale;
  out.getContext("2d").drawImage(canvas, 0, 0);
  return out;
}

export async function pfExport() {
  if (!state.pfLast) return;
  const button = byId("pfExport");
  button.disabled = true;
  try {
    const canvas = await pfRenderCard();
    const saved = await postProfileExport(canvas.toDataURL("image/png"));
    pfToast(t("pf.exportSaved", { folder: saved.folder, file: saved.file }));
  } catch (error) {
    pfToast(error instanceof TypeError || !error?.message ? t("pf.exportError") : error.message);
  } finally {
    button.disabled = false;
  }
}

export async function pfCopy() {
  if (!state.pfLast) return;
  try {
    // La imagen va como promesa: Safari solo deja escribir en el portapapeles dentro del propio clic.
    const blob = pfRenderCard().then(canvas => new Promise((resolve, reject) =>
      canvas.toBlob(image => image ? resolve(image) : reject(new Error()), "image/png")));
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    pfToast(t("pf.copyOk"));
  } catch {
    pfToast(t("pf.copyError"));
  }
}
