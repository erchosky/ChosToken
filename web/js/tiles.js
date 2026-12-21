// Tarjetas de límites de uso, creaciones, reordenación, fijación, vista compacta y tarjetas ocultas.
import { t, getLocale, decimalFormat, formatDateTime } from "./i18n.js";
import { notify, notifyText } from "./feedback.js";
import { postTileAction, postTileOrder, postProfileOperation, getAliases, saveAlias, savePref } from "./api.js";
import {
  state,
  hooks,
  rendered,
  byId,
  esc,
  updateText,
  showChosDialog,
  markButtons,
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
  localizeServerError,
  localizeServerPlan,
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

// Mismo umbral que los avisos y Stream Deck (Preferencias → «avisar con»): con el umbral fijo en 30 %
// la tarjeta ya se ponía en naranja aunque el aviso estuviera en 10 %, y al revés.
export function tone(rem) {
  if (rem === null) return css("--faint");
  const low = [5, 10, 15, 20, 25, 30].includes(state.notifyLowPercent) ? state.notifyLowPercent : 20;
  if (rem <= Math.max(5, low / 2)) return css("--critical");
  if (rem <= low) return css("--warn");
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

// La ventana que antes te puede frenar: la que menos margen tiene y, si empatan, la que tarda más en reiniciarse.
// Es la misma cuenta que hace la barra de menús, así que el número grande de la tarjeta y el suyo coinciden.
export function tightestWindow(windows) {
  const margin = w => remainingOf(w) ?? Infinity;
  const reset = w => Date.parse(w.resetsAt || "") || 0;
  return [...windows].sort((a, b) => margin(a) - margin(b) || reset(b) - reset(a))[0];
}

function keyRow(w, lead, color) {
  const rem = remainingOf(w);
  const label = slotLabel(w);
  const time = w.resetsAt ? formatDateTime(w.resetsAt) : t("tiles.noResetDate");
  return `<span class="slot${lead ? " is-lead" : ""}"><i class="sw" style="height:${lead ? 5 : 3}px;background:${color}"></i>${esc(label)}</span>
    <span class="pct" style="color:${tone(rem) || "inherit"}">${formatQuota(rem)}</span>
    <span class="reset" title="${esc(time)}">${icon("clock")}<span data-reset-at="${esc(w.resetsAt || "")}">${compactReset(w)}</span></span>`;
}

export function forecastLine(windows) {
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
  // Cuota larga a punto de perderse: el motor decide cuándo merece la pena decirlo (`surplus_percent`).
  const spare = windows.find(w => typeof w.surplusPercent === "number" && Date.parse(w.resetsAt) > state.now);
  if (spare) {
    const prefix = named(spare);
    const body = t(prefix ? "tiles.surplus" : "tiles.surplusCap", { pct: spare.surplusPercent, time: compactReset(spare) });
    return `<div class="forecast spare">${esc(prefix + body)}</div>`;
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

function cachedAgo(when) {
  const m = Math.max(0, Math.round((state.now - new Date(when).getTime()) / 60000));
  if (!m) return t("tiles.justNow");
  return ago(when);
}

// Qué puede hacer la persona con cada fallo del motor (textos exactos). Lo que no está aquí se reintenta.
const TERMINAL_ERRORS = new Set([
  "Inicia sesión en Claude Code", "Sesión caducada: abre Claude Code", "Sesión caducada. Abre Claude Code con esta cuenta.",
  "Usa Codex con esta cuenta para ver sus límites", "Abre «gemini» en la terminal e inicia sesión con Google",
  "Inicia sesión en Antigravity CLI", "Actualiza Antigravity CLI: agy update",
]);
const FINAL_ERRORS = new Set([
  "El plan gratuito no incluye cuotas de Claude Code.", "Tu cuenta no permite consultar límites",
  "Esta cuenta no informa de cuotas de Gemini CLI", "Esta cuenta no tiene licencia de Gemini Code Assist",
  "Esta cuenta no informa de cuotas de Gemini en Antigravity",
]);

function tileActions(p) {
  const problem = p.error || p.note;
  if (!problem || problem === "Actualizando…" || FINAL_ERRORS.has(problem)) return "";
  const id = p.key || p.name;
  const terminal = TERMINAL_ERRORS.has(problem) && p.open;
  return `<div class="tile-actions">
    ${terminal ? `<button type="button" class="primary" data-tile-terminal="${esc(id)}" data-tile-focus="${esc("terminal:" + id)}" aria-label="${esc(t("tiles.openTerminalAria", { name: p.name }))}">${esc(t("tiles.openTerminal"))}</button>` : ""}
    <button type="button" data-tile-retry="${esc(id)}" data-tile-focus="${esc("retry:" + id)}" aria-label="${esc(t("tiles.retryAria", { name: p.name }))}">${esc(t("ui.retry"))}</button>
  </div>`;
}

function tileControls(id, name, { pinned, total, canPrev, canNext, canRename }) {
  const pinLabel = pinned ? t("tiles.unpin") : t("tiles.pin");
  return `<div class="tile-controls">
    ${total > 1 ? `<button type="button" class="tile-act" data-move-tile="prev" data-tile-key="${esc(id)}" data-tile-focus="${esc("prev:" + id)}" ${canPrev ? "" : "disabled"} aria-label="${esc(t("tiles.moveLeft"))}" title="${esc(t("tiles.moveLeft"))}">${icon("arrowLeft")}</button>
    <button type="button" class="tile-act" data-move-tile="next" data-tile-key="${esc(id)}" data-tile-focus="${esc("next:" + id)}" ${canNext ? "" : "disabled"} aria-label="${esc(t("tiles.moveRight"))}" title="${esc(t("tiles.moveRight"))}">${icon("arrowRight")}</button>` : ""}
    ${canRename ? `<button type="button" class="tile-act" data-rename-tile="${esc(id)}" data-tile-focus="${esc("rename:" + id)}" aria-label="${esc(t("tiles.renameAria", { name }))}" title="${esc(t("tiles.rename"))}">${icon("edit")}</button>` : ""}
    <button type="button" class="tile-act${pinned ? " is-pinned" : ""}" data-pin-tile="${esc(id)}" data-tile-focus="${esc("pin:" + id)}" aria-pressed="${pinned}" aria-label="${esc(pinLabel)}" title="${esc(pinLabel)}">${icon("pin")}</button>
    <button type="button" class="tile-act tile-hide" data-hide-tile="${esc(id)}" data-tile-focus="${esc("hide:" + id)}" aria-label="${esc(t("tiles.hideAria", { name }))}" title="${esc(t("tiles.hideTitle"))}">${icon("eyeOff")}</button>
  </div>`;
}

function tileHeading(p, subtitle, warning = false, { pinned = false, total = 1, canPrev = false, canNext = false, canRename = false } = {}) {
  const id = p.key || p.name;
  const missing = p.layout !== "app" && !p.windows?.some(w => remainingOf(w) !== null);
  const fromSession = p.source === "session" && !p.offline && !p.stale;
  const old = !fromSession && (p.stale || p.offline || p.cachedAt || p.status === "error");
  const previous = byId("status").classList.contains("problem");
  const label = missing || p.status === "paused" ? t("ui.unavailable")
    : fromSession ? t("tiles.recentLog")
      : old || previous ? t("ui.cached") : t("ui.available");
  const kind = missing || p.status === "paused" ? "missing" : (old || fromSession) ? "old" : previous ? "live previous" : "live";
  const cachedHtml = p.cachedAt ? `<span data-cached-at="${esc(p.cachedAt)}">${esc(cachedAgo(p.cachedAt))}</span>` : "";
  const subText = [subtitle ? esc(subtitle) : "", cachedHtml].filter(Boolean).join(" · ");
  return `${tileControls(id, p.name, { pinned, total, canPrev, canNext, canRename })}
    <h2 class="name">${brandIcon(p.name)}<span class="acct-mask">${esc(p.name)}</span></h2>
    <div class="sub" title="${esc(localizeServerError(p.note) || subtitle)}"><span class="reading ${kind}">${esc(label)}</span>
      ${subText ? `<span class="${warning ? "warning" : ""}">${subText}</span>` : ""}</div>`;
}

function appTile(p, ctrl) {
  const id = p.key || p.name;
  const colors = getColors();
  const kinds = [
    ["image", t("tiles.images"), colors.gemini],
    ["video", t("tiles.videos"), colors.claude],
    ["music", t("tiles.music"), css("--accent")],
  ].map(([k, label, color]) => ({ label, color, ...((p.stats || {})[k] || {}) }));
  const count = value => {
    const exact = (value || 0).toLocaleString(getLocale());
    return `<span title="${esc(exact)}">${value >= 10000 ? compact(value) : exact}</span>`;
  };
  const total = kinds.reduce((sum, k) => sum + (k.days30 || 0), 0);
  let offset = 0;
  const rings = kinds.map(k => {
    const share = total ? (k.days30 || 0) * 100 / total : 0;
    const ring = `<circle cx="56" cy="56" r="47" fill="none" stroke="${k.color}" stroke-width="10" pathLength="100"
      stroke-dasharray="${Math.max(0, share - (share < 100 ? .9 : 0))} 100" stroke-dashoffset="-${offset}" transform="rotate(-90 56 56)"/>`;
    offset += share;
    return ring;
  }).join("");
  return `<article class="tile creations${ctrl?.pinned ? " is-pinned" : ""}" draggable="true" data-tile-card="${esc(id)}" style="--brand:${css("--accent")};--wash:${alpha(css("--accent"), .08)}"><div class="tile-body">
    ${tileHeading(p, p.limitReached ? t("tiles.limitReachedToday") : t("tiles.creationsNoWarnings"), p.limitReached, ctrl)}
    <div class="ring"><svg viewBox="0 0 112 112" aria-hidden="true">${total ? rings : arc(56, 47, 10, 0, null, colors.gemini)}</svg>
      <span class="value">${compact(total)}</span><small>${esc(t("common.days30"))}</small></div>
    <div class="keys"><span></span><small>${esc(t("common.today"))}</small><small>${esc(t("common.days30Short"))}</small><small>${esc(t("common.total"))}</small>
      ${kinds.map(k => `<span class="slot">${dot(k.color)}${esc(k.label)}</span>${count(k.today)}${count(k.days30)}${count(k.total)}`).join("")}
    </div></div></article>`;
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
    if (action === "hide") notify("ui.hidden", false, { key: "ui.undo", run: () => changeHiddenTile("show", name) });
    else notify("ui.shown");
  } catch {
    const error = dialog.open ? byId("hiddenTilesError") : byId("tileError");
    updateText(error, t("tiles.visibilityError"));
    error.hidden = false;
  } finally {
    tileMutation = false;
  }
}

export function sortProviders(list) {
  const pinned = new Set(state.data?.pinnedTiles || []);
  const order = state.data?.tileOrder || [];
  const orderIndex = new Map(order.map((k, i) => [k, i]));
  const idOf = p => p.key || p.name;
  return [...list].sort((a, b) => {
    const pa = pinned.has(idOf(a)) ? 0 : 1;
    const pb = pinned.has(idOf(b)) ? 0 : 1;
    if (pa !== pb) return pa - pb;
    const oa = orderIndex.has(idOf(a)) ? orderIndex.get(idOf(a)) : 1e6;
    const ob = orderIndex.has(idOf(b)) ? orderIndex.get(idOf(b)) : 1e6;
    if (oa !== ob) return oa - ob;
    return rank(a) - rank(b);
  });
}

// Orden completo con las visibles recolocadas: las ocultas y las que no están ahora conservan su sitio.
export function mergeTileOrder(visible, all, saved = []) {
  const shown = new Set(visible), queue = [...visible];
  const base = [...all, ...saved.filter(key => !all.includes(key))];
  return [...base.map(key => shown.has(key) ? queue.shift() : key), ...queue];
}

async function saveTileOrderKeys(visible) {
  if (!state.data) return;
  const before = state.data.tileOrder || [];
  const keys = mergeTileOrder(visible, sortProviders(state.data.providers || []).map(p => p.key || p.name), before);
  state.data.tileOrder = keys;
  rendered.delete(renderTiles);
  hooks.renderView();
  try {
    const out = await postTileOrder(keys);
    if (state.data && Array.isArray(out.tileOrder)) state.data.tileOrder = out.tileOrder;
    notify("tiles.orderSaved");
  } catch {
    // Sin guardar, la tarjeta vuelve a su sitio (si no ha llegado ya otra lectura con otro orden).
    if (state.data?.tileOrder === keys) {
      state.data.tileOrder = before;
      rendered.delete(renderTiles);
      hooks.renderView();
    }
    notify("ui.saveFailed", true);
  }
}

async function toggleTilePin(key) {
  if (!state.data || tileMutation) return;
  tileMutation = true;
  const pinned = new Set(state.data.pinnedTiles || []);
  const action = pinned.has(key) ? "unpin" : "pin";
  try {
    const out = await postTileAction(action, key);
    if (state.data) state.data.pinnedTiles = out.pinnedTiles || [];
    rendered.delete(renderTiles);
    hooks.renderView();
    notify("tiles.pinSaved");
  } catch {
    notify("ui.saveFailed", true);
  } finally {
    tileMutation = false;
  }
}

// Grupo de cada tarjeta visible (fijada y con datos): moverla entre grupos no tendría efecto.
let tileGroups = new Map();
const sameGroup = (a, b) => tileGroups.has(a) && tileGroups.get(a) === tileGroups.get(b);

function neighbour(key, step) {
  const group = [...tileGroups.keys()].filter(other => sameGroup(other, key));
  return group[group.indexOf(key) + step];
}

// ---- Cambiar el nombre desde la tarjeta
let renaming = null;

function renameError(message = "") {
  updateText(byId("renameError"), message);
  byId("renameError").hidden = !message;
}

async function openRename(key, opener) {
  const tile = state.data?.providers?.find(p => p.key === key);
  if (!tile) return;
  const input = byId("renameInput");
  const session = renaming = { key };
  renameError();
  input.value = "";
  input.placeholder = tile.name;
  byId("renameReset").disabled = true;
  showChosDialog(byId("renameDialog"), opener);
  input.focus();
  try {
    const account = (await getAliases()).accounts?.find(item => item.key === key);
    if (renaming !== session || !account) return;
    input.placeholder = account.defaultName || tile.name;
    byId("renameReset").disabled = !account.customName;
    if (!input.value && account.customName) { input.value = account.customName; input.select(); }
  } catch {
    if (renaming === session) renameError(t("prefs.aliasesLoadError"));
  }
}

async function submitRename(name) {
  const session = renaming;
  if (!session || session.busy) return;
  if (name.includes("@")) { renameError(t("prefs.aliasesNoEmail")); return; }
  session.busy = true;
  renameError();
  try {
    await saveAlias(session.key, name);
    if (renaming === session) byId("renameDialog").close();
    notify(name ? "tiles.renamed" : "tiles.renameReset");
    hooks.load(true);
  } catch (error) {
    if (renaming === session) renameError(error instanceof TypeError ? t("prefs.aliasesSaveError") : error.message);
  } finally {
    session.busy = false;
  }
}

async function openTileTerminal(key, button) {
  const tile = state.data?.providers?.find(p => (p.key || p.name) === key);
  if (!tile?.open || button.getAttribute("aria-disabled") === "true") return;
  button.setAttribute("aria-disabled", "true");
  try {
    notifyText(await postProfileOperation(tile.open.provider, tile.open.alias, "open"));
  } catch (error) {
    notifyText(error instanceof TypeError ? t("connect.opRetry") : error.message, true);
  } finally {
    button.removeAttribute("aria-disabled");
  }
}

async function retryTile(button) {
  if (button.getAttribute("aria-disabled") === "true") return;
  button.setAttribute("aria-disabled", "true");
  if (await hooks.load(true)) notify("ui.updated");
  button.removeAttribute("aria-disabled");
}

export function renderTiles() {
  const data = state.data;
  const all = sortProviders(data.providers || []);
  const hiddenSet = new Set(data.hiddenTiles || []);
  const pinnedSet = new Set(data.pinnedTiles || []);
  const providers = all.filter(p => !hiddenSet.has(p.key || p.name) && !hiddenSet.has(p.name));
  const count = providers.length;
  renderHiddenDialog();
  byId("welcome").hidden = all.length > 0;
  byId("paceHint").hidden = !count;
  const viewSwitch = byId("tileViewSwitch");
  if (viewSwitch) {
    viewSwitch.hidden = count < 2;
    markButtons("tileview", state.tileView);
  }
  const container = byId("tiles");
  container.hidden = !all.length;
  container.classList.toggle("is-compact", state.tileView === "compact");
  // Las tarjetas sin datos van aparte, en una fila más baja: no ocupan lo mismo que las que sí informan.
  const isIdle = p => p.layout !== "app" && !p.windows?.length;
  const full = providers.filter(p => !isIdle(p));
  tileGroups = new Map(providers.map(p => [p.key || p.name, `${pinnedSet.has(p.key || p.name)}:${isIdle(p)}`]));
  const columns = full.length;
  container.style.setProperty("--columns", columns > 6 ? Math.ceil(columns / Math.ceil(columns / 6)) : Math.max(1, columns));
  const secondaryMixTarget = isLightTheme() ? "#151824" : "#ffffff";
  const card = p => {
    const id = p.key || p.name;
    const ctrl = { pinned: pinnedSet.has(id), total: count, canRename: Boolean(p.key) && p.layout !== "app",
      canPrev: Boolean(neighbour(id, -1)), canNext: Boolean(neighbour(id, 1)) };
    if (p.layout === "app") return appTile(p, ctrl);
    const brand = colorOf(p.name);
    const shades = [brand, mix(brand, secondaryMixTarget, isLightTheme() ? .35 : .48), css("--dim")];
    const windows = p.layout === "models" ? p.windows || [] :
      [...(p.windows || [])].sort((a, b) => {
        const order = { weekly: 0, monthly: 1, short: 2 };
        return (order[slotOf(a)] ?? 3) - (order[slotOf(b)] ?? 3);
      });
    const paused = p.status === "paused";
    const meta = [];
    if (p.plan) meta.push(t("tiles.plan", { plan: p.plan === "Free" ? t("tiles.planFree") : localizeServerPlan(p.plan) }));
    if (p.offline) meta.push(t("tiles.offline"));
    else if (p.layout === "models") meta.push(t("tiles.dailyQuota"));

    // No repetir "Caché" cuando la etiqueta ya dice "Lectura anterior" o "Último registro".
    const head = tileHeading(p, meta.join(" · "), false, ctrl);
    const style = `--brand:${brand};--wash:${alpha(brand, windows.length ? .085 : .03)}`;
    if (!windows.length) {
      return `<article class="tile inactive${ctrl.pinned ? " is-pinned" : ""}" draggable="true" data-tile-card="${esc(id)}" style="${style}"><div class="tile-body">${head}
        <div class="err">${icon(paused ? "pause" : "info")}<span>${esc(localizeServerError(p.error) || t("tiles.noLimits"))}</span></div>
        ${tileActions(p)}</div></article>`;
    }
    const lead = tightestWindow(windows);
    const inner = windows.find(w => w !== lead);
    const rem = remainingOf(lead);
    const colorFor = w => w === lead ? brand : w === inner ? shades[1] : windows.length > 2 ? shades[2] : brand;
    const leadName = windows.length > 1 && slotOf(lead) ? slotLabel(lead) : "";
    return `<article class="tile${ctrl.pinned ? " is-pinned" : ""}" draggable="true" data-tile-card="${esc(id)}" style="${style}"><div class="tile-body">${head}
      <div class="ring">
        <svg viewBox="0 0 112 112" aria-hidden="true">
          ${arc(56, 47, 9, rem, lead, brand)}
          ${inner ? arc(56, 35, 5, remainingOf(inner), inner, shades[1]) : ""}
        </svg>
        <span class="value${rem === 100 ? " full" : ""}" style="color:${tone(rem) || "inherit"}">${formatQuota(rem)}</span>
        <small${leadName ? ` title="${esc(t("tiles.leadTitle", { window: leadName }))}"` : ""}>${esc(leadName || t("tiles.left"))}${leadName ? `<span class="sr-only"> ${esc(t("tiles.left"))}</span>` : ""}</small>
      </div>
      <div class="keys">${windows.map(w => keyRow(w, w === lead, colorFor(w))).join("")}</div>
      ${p.offline || p.stale ? tileActions(p) : forecastLine(windows)}</div></article>`;
  };
  const idle = providers.filter(isIdle);
  const markup = (full.map(card).join("") + (idle.length ? `<div class="tiles-idle">${idle.map(card).join("")}</div>` : "")) || (all.length ? `<p class="empty">${esc(t("tiles.allHidden"))}</p>` :
    `<p class="empty">${esc(t("tiles.noneFound"))}</p>`);
  renderFocusedMarkup(container, markup, "data-tile-focus", byId("hiddenBtn").hidden ? byId("addFirst") : byId("hiddenBtn"));
}

export function updateTileClock() {
  const tiles = byId("tiles");
  for (const el of tiles.querySelectorAll("[data-reset-at]")) updateText(el, compactReset({ resetsAt: el.dataset.resetAt }));
  for (const el of tiles.querySelectorAll("[data-cached-at]")) updateText(el, cachedAgo(el.dataset.cachedAt));
  for (const el of tiles.querySelectorAll("[data-pace-at]")) {
    const pace = paceOf({ resetsAt: el.dataset.paceAt, windowSeconds: Number(el.dataset.paceSeconds) });
    el.style.display = pace === null ? "none" : "";
    const center = el.dataset.paceCenter;
    if (pace !== null) el.setAttribute("transform", `rotate(${3.6 * pace} ${center} ${center})`);
  }
}

export function initTiles() {
  const container = byId("tiles");
  container.addEventListener("click", e => {
    const hideBtn = e.target.closest("[data-hide-tile]");
    if (hideBtn) { changeHiddenTile("hide", hideBtn.dataset.hideTile); return; }
    const renameBtn = e.target.closest("[data-rename-tile]");
    if (renameBtn) { openRename(renameBtn.dataset.renameTile, renameBtn); return; }
    const terminalBtn = e.target.closest("[data-tile-terminal]");
    if (terminalBtn) { openTileTerminal(terminalBtn.dataset.tileTerminal, terminalBtn); return; }
    const retryBtn = e.target.closest("[data-tile-retry]");
    if (retryBtn) { retryTile(retryBtn); return; }
    const pinBtn = e.target.closest("[data-pin-tile]");
    if (pinBtn) { toggleTilePin(pinBtn.dataset.pinTile); return; }
    const moveBtn = e.target.closest("[data-move-tile]");
    if (moveBtn && !moveBtn.disabled) {
      const key = moveBtn.dataset.tileKey;
      const cards = [...tileGroups.keys()];
      const idx = cards.indexOf(key);
      const nextIdx = cards.indexOf(neighbour(key, moveBtn.dataset.moveTile === "prev" ? -1 : 1));
      if (idx >= 0 && nextIdx >= 0) {
        [cards[idx], cards[nextIdx]] = [cards[nextIdx], cards[idx]];
        saveTileOrderKeys(cards);
        // En el extremo su flecha queda desactivada: el foco pasa a la contraria.
        const [same, other] = moveBtn.dataset.moveTile === "prev" ? ["prev:", "next:"] : ["next:", "prev:"];
        const find = prefix => [...container.querySelectorAll("[data-tile-focus]")].find(el => el.dataset.tileFocus === prefix + key);
        const target = [find(same), find(other)].find(el => el && !el.disabled);
        target?.focus({ preventScroll: true });
      }
    }
  });

  // Arrastrar y soltar tarjetas para reordenar en Resumen.
  let draggedKey = null;
  container.addEventListener("dragstart", e => {
    const card = e.target.closest("[data-tile-card]");
    if (!card || e.target.closest("button")) { e.preventDefault(); return; }
    draggedKey = card.dataset.tileCard;
    card.classList.add("is-dragging");
    e.dataTransfer.effectAllowed = "move";
    try { e.dataTransfer.setData("text/plain", draggedKey); } catch { /* noop */ }
  });
  container.addEventListener("dragend", () => {
    draggedKey = null;
    container.querySelectorAll(".is-dragging, .is-drop-target").forEach(el => {
      el.classList.remove("is-dragging", "is-drop-target");
    });
  });
  container.addEventListener("dragover", e => {
    const card = e.target.closest("[data-tile-card]");
    if (!card || !draggedKey || card.dataset.tileCard === draggedKey || !sameGroup(card.dataset.tileCard, draggedKey)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    container.querySelectorAll(".is-drop-target").forEach(el => el.classList.remove("is-drop-target"));
    card.classList.add("is-drop-target");
  });
  container.addEventListener("drop", e => {
    const card = e.target.closest("[data-tile-card]");
    if (!card || !draggedKey || card.dataset.tileCard === draggedKey || !sameGroup(card.dataset.tileCard, draggedKey)) return;
    e.preventDefault();
    const targetKey = card.dataset.tileCard;
    const cards = [...tileGroups.keys()];
    const from = cards.indexOf(draggedKey);
    const to = cards.indexOf(targetKey);
    if (from >= 0 && to >= 0 && from !== to) {
      const [moved] = cards.splice(from, 1);
      cards.splice(to, 0, moved);
      saveTileOrderKeys(cards);
    }
  });

  byId("tileViewSwitch")?.addEventListener("click", e => {
    const btn = e.target.closest("[data-tileview]");
    if (!btn) return;
    const mode = btn.dataset.tileview === "compact" ? "compact" : "detailed";
    if (state.tileView === mode) return;
    state.tileView = mode;
    try { localStorage.setItem("chostoken.tileView", mode); } catch { /* noop */ }
    savePref("tileView", mode);
    rendered.delete(renderTiles);
    hooks.renderView();
  });

  byId("hiddenList").addEventListener("click", e => {
    const btn = e.target.closest("[data-show-tile]");
    if (btn) changeHiddenTile("show", btn.dataset.showTile);
  });
  byId("showAllTiles").addEventListener("click", () => changeHiddenTile("show_all"));
  byId("renameForm").addEventListener("submit", event => {
    event.preventDefault();
    submitRename(byId("renameInput").value.trim());
  });
  byId("renameReset").addEventListener("click", () => submitRename(""));
  byId("renameDialog").addEventListener("close", () => { renaming = null; });
}
