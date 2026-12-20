// Tarjetas de límites de uso, creaciones y gestión de tarjetas ocultas.
import { t, getLocale, decimalFormat } from "./i18n.js";
import { postTileAction } from "./api.js";
import {
  state,
  hooks,
  rendered,
  byId,
  esc,
  updateText,
  renderFocusedMarkup,
  css,
  getColors,
  colorOf,
  mix,
  alpha,
  isLightTheme,
  rank,
  icon,
  brandIcon,
  dot,
  compact,
  duration,
  ago,
} from "./state.js";

export function slotOf(w) {
  const l = (w.label || "").toLowerCase();
  if (l === "monthly" || w.windowSeconds === 2592000) return "monthly";
  if (l === "weekly" || l === "7 days" || w.windowSeconds === 604800) return "weekly";
  if (l === "5 hours" || w.windowSeconds === 18000) return "short";
  return null;
}

export function slotLabel(w) {
  const s = slotOf(w);
  if (s === "short") return t("tiles.slotShort");
  if (s === "weekly") return t("tiles.slotWeekly");
  if (s === "monthly") return t("tiles.slotMonthly");
  return w.slotLabel || w.label;
}

export function remainingOf(w) {
  if (!w || typeof w.usedPercent !== "number" || !isFinite(w.usedPercent)) return null;
  const remaining = Math.max(0, Math.min(100, 100 - w.usedPercent));
  return remaining > 0 && remaining < 1 ? remaining : Math.round(remaining);
}

export function formatQuota(rem) {
  if (rem === null) return "—";
  return rem > 0 && rem < 1 ? "&lt;1%" : rem + "%";
}

export function compactReset(w) {
  const target = new Date((w && w.resetsAt) || "").getTime();
  if (!isFinite(target)) return "—";
  const minutes = Math.ceil((target - state.now) / 60000);
  if (minutes <= 0) return t("common.now");
  if (minutes < 60) return minutes + " min";
  if (minutes < 600) {
    const m = minutes % 60;
    return Math.floor(minutes / 60) + "h" + (m ? " " + m + "m" : "");
  }
  const hours = Math.round(minutes / 60);
  if (hours < 24) return hours + " h";
  const d = Math.floor(hours / 24), h = hours % 24;
  return d + "d" + (h && d < 10 ? " " + h + "h" : "");
}

// Marca roja de "ritmo parejo": dónde debería estar el anillo si gastaras
// el límite de forma uniforme. Ventanas largas se miden por días enteros.
export function paceOf(w) {
  if (!w || !(w.windowSeconds > 0) || typeof w.resetsAt !== "string") return null;
  const reset = new Date(w.resetsAt).getTime();
  if (!(reset > state.now)) return null;
  let horizon = state.now;
  if (w.windowSeconds > 2 * 86400) {
    const m = new Date(state.now);
    m.setHours(0, 0, 0, 0);
    m.setDate(m.getDate() + 1);
    horizon = m.getTime();
  }
  return Math.max(0, Math.min(100, (reset - horizon) / (w.windowSeconds * 1000) * 100));
}

export function tone(rem) {
  if (rem === null) return css("--faint");
  if (rem <= 10) return css("--critical");
  if (rem <= 30) return css("--warn");
  return null;
}

export function arc(cx, r, th, remaining, windowInfo, color) {
  const pace = paceOf(windowInfo);
  const c = 2 * Math.PI * r;
  const len = remaining === null ? 0 : c * remaining / 100;
  const cap = remaining !== null && (remaining >= 99.9 || remaining < 2) ? "butt" : "round";
  const track = css("--ring-track") || "rgba(255,255,255,0.09)";
  let out = `<circle cx="${cx}" cy="${cx}" r="${r}" fill="none" stroke="${track}" stroke-width="${th}"/>`;
  if (len > 0) out += `<circle class="arc" cx="${cx}" cy="${cx}" r="${r}" fill="none" stroke="${color}" stroke-width="${th}" stroke-linecap="${cap}" stroke-dasharray="${len} ${c}" transform="rotate(-90 ${cx} ${cx})"/>`;
  if (windowInfo?.resetsAt) {
    out += `<rect x="${cx - 1.5}" y="${cx - r - (th + 5) / 2}" width="3" height="${th + 5}" rx="1.5" fill="${css("--critical")}" transform="rotate(${3.6 * pace} ${cx} ${cx})" data-pace-at="${esc(windowInfo.resetsAt)}" data-pace-seconds="${Number(windowInfo.windowSeconds) || 0}" data-pace-center="${cx}"${pace === null ? ' style="display:none"' : ""}/>`;
  }
  return out;
}

function keyRow(w, i, color) {
  const rem = remainingOf(w);
  const label = slotLabel(w);
  const time = w.resetsAt ? new Date(w.resetsAt).toLocaleString(getLocale()) : t("tiles.noResetDate");
  return `<span class="slot"><i class="sw" style="height:${i === 0 ? 5 : 3}px;background:${color}"></i>${esc(label)}</span>
    <span class="pct" style="color:${tone(rem) || "inherit"}">${formatQuota(rem)}</span>
    <span class="reset" title="${esc(time)}">${icon("clock")}<span data-reset-at="${esc(w.resetsAt || "")}">${compactReset(w)}</span></span>`;
}

function forecastLine(windows) {
  const named = w => windows.length > 1 ? slotLabel(w) + ": " : "";
  const rate = w => t("tiles.ratePerHour", { rate: decimalFormat.format(w.forecast.ratePerHour || 0) });
  const soon = windows.filter(w => w.forecast?.exhaustsAt && Date.parse(w.forecast.exhaustsAt) > state.now)
    .sort((a, b) => Date.parse(a.forecast.exhaustsAt) - Date.parse(b.forecast.exhaustsAt))[0];
  if (soon) {
    const prefix = named(soon);
    const time = duration(Date.parse(soon.forecast.exhaustsAt) - state.now);
    const body = prefix ? prefix + t("tiles.exhaustsIn", { time }) : t("tiles.exhaustsInCap", { time });
    return `<div class="forecast warn" title="${esc(rate(soon))}">${esc(body)}</div>`;
  }
  const calm = windows.find(w => typeof w.forecast?.leftAtReset === "number");
  if (calm) {
    const prefix = named(calm);
    const pct = Math.round(calm.forecast.leftAtReset);
    const body = prefix ? prefix + t("tiles.leftAtReset", { pct }) : t("tiles.leftAtResetCap", { pct });
    return `<div class="forecast" title="${esc(rate(calm))}">${esc(body)}</div>`;
  }
  return "";
}

function tileHeading(p, subtitle, warning = false) {
  return `<button class="tile-hide" data-hide-tile="${esc(p.key || p.name)}" aria-label="${esc(t("tiles.hideAria", { name: p.name }))}" title="${esc(t("tiles.hideTitle"))}">${icon("eyeOff")}</button>
    <h2 class="name">${brandIcon(p.name)}${esc(p.name)}</h2>
    <div class="sub${warning ? " warning" : ""}" title="${esc(p.note || subtitle)}">${esc(subtitle)}${p.cachedAt ? ` · <span data-cached-at="${esc(p.cachedAt)}">${ago(p.cachedAt)}</span>` : ""}</div>`;
}

function appTile(p) {
  const colors = getColors();
  const kinds = [
    ["image", t("tiles.images"), colors.gemini],
    ["video", t("tiles.videos"), colors.claude],
    ["music", t("tiles.music"), css("--accent")],
  ].map(([id, label, color]) => ({ label, color, ...((p.stats || {})[id] || {}) }));
  const total = kinds.reduce((sum, k) => sum + (k.days30 || 0), 0);
  let offset = 0;
  const rings = kinds.map(k => {
    const share = total ? (k.days30 || 0) * 100 / total : 0;
    const ring = `<circle cx="56" cy="56" r="47" fill="none" stroke="${k.color}" stroke-width="10" pathLength="100"
      stroke-dasharray="${Math.max(0, share - (share < 100 ? .9 : 0))} 100" stroke-dashoffset="-${offset}" transform="rotate(-90 56 56)"/>`;
    offset += share;
    return ring;
  }).join("");
  return `<article class="tile creations" style="--brand:${css("--accent")};--wash:${alpha(css("--accent"), .08)}">
    ${tileHeading(p, p.limitReached ? t("tiles.limitReachedToday") : t("tiles.creationsNoWarnings"), p.limitReached)}
    <div class="ring"><svg viewBox="0 0 112 112" aria-hidden="true">${total ? rings : arc(56, 47, 10, 0, null, colors.gemini)}</svg>
      <span class="value">${compact(total)}</span><small>${esc(t("common.days30"))}</small></div>
    <div class="keys"><span></span><small>${esc(t("common.today"))}</small><small>${esc(t("common.days30Short"))}</small><small>${esc(t("common.total"))}</small>
      ${kinds.map(k => `<span class="slot">${dot(k.color)}${esc(k.label)}</span><span>${k.today || 0}</span><span>${k.days30 || 0}</span><span>${k.total || 0}</span>`).join("")}
    </div></article>`;
}

export function renderHiddenDialog() {
  const data = state.data;
  const ids = new Set(data?.hiddenTiles || []);
  const hidden = [...(data?.providers || [])].filter(p => ids.has(p.key || p.name) || ids.has(p.name))
    .map(p => ({ id: p.key || p.name, name: p.name }));
  const btn = byId("hiddenBtn");
  const showAll = byId("showAllTiles");
  const dialog = byId("hiddenTilesDialog");
  const close = dialog.querySelector(".head button");
  if (!hidden.length && document.activeElement === btn && !dialog.open) byId("addFirst").focus();
  if (!hidden.length && document.activeElement === showAll) close.focus();
  btn.hidden = !hidden.length;
  const label = t("hidden.btn", { count: hidden.length });
  if (btn.textContent !== label) btn.innerHTML = `${icon("eye")}<span>${esc(label)}</span>`;
  showAll.hidden = !hidden.length;
  btn.title = t("hidden.btnTitle");
  const noteKey = data?.platform === "Darwin" ? "hidden.noteMac"
    : data?.platform === "Windows" ? "hidden.noteWin" : "hidden.note";
  byId("hiddenNote").textContent = t(noteKey);
  const markup = hidden.map(item => `<div class="hidden-row">
    <span>${esc(item.name)}</span>
    <button data-show-tile="${esc(item.id)}" aria-label="${esc(t("hidden.showAria", { name: item.name }))}">${esc(t("hidden.show"))}</button>
  </div>`).join("") || `<p class="muted">${esc(t("hidden.none"))}</p>`;
  renderFocusedMarkup(byId("hiddenList"), markup, "data-show-tile", hidden.length ? showAll : close);
}

let tileMutation = false;
export async function changeHiddenTile(action, name) {
  if (tileMutation) return;
  tileMutation = true;
  const dialog = byId("hiddenTilesDialog");
  const focusedError = dialog.open ? byId("hiddenTilesError") : byId("tileError");
  focusedError.hidden = true;
  try {
    const out = await postTileAction(action, name);
    if (state.data) state.data.hiddenTiles = out.hiddenTiles || [];
    rendered.delete(renderTiles);
    hooks.renderView();
    if (dialog.open && (action === "show_all" || byId("hiddenBtn").hidden)) dialog.close();
  } catch {
    const error = dialog.open ? byId("hiddenTilesError") : byId("tileError");
    updateText(error, t("tiles.visibilityError"));
    error.hidden = false;
  } finally {
    tileMutation = false;
  }
}

export function renderTiles() {
  const data = state.data;
  const all = [...(data.providers || [])].sort((a, b) => rank(a) - rank(b));
  const hiddenSet = new Set(data.hiddenTiles || []);
  const providers = all.filter(p => !hiddenSet.has(p.key || p.name) && !hiddenSet.has(p.name));
  const count = providers.length;
  renderHiddenDialog();
  byId("welcome").hidden = all.length > 0;
  byId("tiles").hidden = !all.length;
  byId("tiles").style.setProperty("--columns", count > 6 ? Math.ceil(count / Math.ceil(count / 6)) : Math.max(1, count));
  const secondaryMixTarget = isLightTheme() ? "#151824" : "#ffffff";
  const markup = providers.map(p => {
    if (p.layout === "app") return appTile(p);
    const brand = colorOf(p.name);
    const shades = [brand, mix(brand, secondaryMixTarget, isLightTheme() ? .35 : .48), css("--dim")];
    const windows = p.layout === "models" ? p.windows || [] :
      [...(p.windows || [])].sort((a, b) => {
        const order = { weekly: 0, monthly: 1, short: 2 };
        return (order[slotOf(a)] ?? 3) - (order[slotOf(b)] ?? 3);
      });
    const paused = p.status === "paused";
    const meta = [];
    if (p.plan) meta.push(t("tiles.plan", { plan: p.plan === "Free" ? t("tiles.planFree") : p.plan }));
    if (p.offline) meta.push(t("tiles.offline"));
    else if (p.stale) meta.push(t("tiles.stale"));
    else if (p.cachedAt) meta.push(t("tiles.cache"));
    else if (p.layout === "models") meta.push(t("tiles.dailyQuota"));

    const fallbackSub = windows.length ? t("tiles.quotaAvailable") : t("tiles.noQuotaAvailable");
    const head = tileHeading(p, meta.join(" · ") || fallbackSub, p.stale || p.offline || p.cachedAt);
    const style = `--brand:${brand};--wash:${alpha(brand, windows.length ? .085 : .03)}`;
    if (!windows.length) {
      return `<article class="tile inactive" style="${style}">${head}
        <div class="ring">${icon(paused ? "pause" : "info")}<small>${esc(paused ? t("tiles.paused") : t("status.noData"))}</small></div>
        <div class="err">${esc(p.error || t("tiles.noLimits"))}</div></article>`;
    }
    const rem = remainingOf(windows[0]);
    return `<article class="tile" style="${style}">${head}
      <div class="ring">
        <svg viewBox="0 0 112 112" aria-hidden="true">
          ${arc(56, 47, 9, rem, windows[0], brand)}
          ${windows[1] ? arc(56, 35, 5, remainingOf(windows[1]), windows[1], shades[1]) : ""}
        </svg>
        <span class="value${rem === 100 ? " full" : ""}" style="color:${tone(rem) || "inherit"}">${formatQuota(rem)}</span>
        <small>${esc(t("tiles.left"))}</small>
      </div>
      <div class="keys">${windows.map((w, i) => keyRow(w, i, shades[i] || brand)).join("")}</div>
      ${p.offline || p.stale ? "" : forecastLine(windows)}</article>`;
  }).join("") || (all.length ? `<p class="empty">${esc(t("tiles.allHidden"))}</p>` :
    `<p class="empty">${esc(t("tiles.noneFound"))}</p>`);
  renderFocusedMarkup(byId("tiles"), markup, "data-hide-tile", byId("hiddenBtn").hidden ? byId("addFirst") : byId("hiddenBtn"));
}

export function updateTileClock() {
  const tiles = byId("tiles");
  for (const el of tiles.querySelectorAll("[data-reset-at]")) updateText(el, compactReset({ resetsAt: el.dataset.resetAt }));
  for (const el of tiles.querySelectorAll("[data-cached-at]")) updateText(el, ago(el.dataset.cachedAt));
  for (const el of tiles.querySelectorAll("[data-pace-at]")) {
    const pace = paceOf({ resetsAt: el.dataset.paceAt, windowSeconds: Number(el.dataset.paceSeconds) });
    el.style.display = pace === null ? "none" : "";
    const center = el.dataset.paceCenter;
    if (pace !== null) el.setAttribute("transform", `rotate(${3.6 * pace} ${center} ${center})`);
  }
}

export function initTiles() {
  byId("tiles").addEventListener("click", e => {
    const btn = e.target.closest("[data-hide-tile]");
    if (btn) changeHiddenTile("hide", btn.dataset.hideTile);
  });
  byId("hiddenList").addEventListener("click", e => {
    const btn = e.target.closest("[data-show-tile]");
    if (btn) changeHiddenTile("show", btn.dataset.showTile);
  });
  byId("showAllTiles").addEventListener("click", () => changeHiddenTile("show_all"));
}
