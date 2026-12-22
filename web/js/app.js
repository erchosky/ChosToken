// Punto de entrada del panel modular de ChosToken.
import { notify } from "./feedback.js";
import { t, applyI18n, formatTime, formatDateTime, getLang } from "./i18n.js";
import { localCapability, apiRequest, getPrefs, pingKeepAlive } from "./api.js";
import {
  state,
  hooks,
  byId,
  esc,
  updateText,
  markButtons,
  stableKey,
  changed,
  modalOpeners,
  showChosDialog,
  hydrateIcons,
  dateKey,
  localizeServerName,
  localizeServerWarning,
} from "./state.js";
import { renderTiles, renderWelcome, updateTileClock, initTiles } from "./tiles.js";
import {
  renderChart,
  renderChartValues,
  renderChartTable,
  renderImpact,
  renderStreak,
  renderPrices,
  hideDay,
  initCharts,
} from "./charts.js";
import { renderProjects, initProjects } from "./projects.js";
import { renderAlerts, initAlerts } from "./alerts.js";
import { renderMini, renderMiniStatus, setMiniView, initMini } from "./mini.js";
import { renderAccounts, renderAntigravity, openProfile, profilePreview, initAccounts } from "./accounts.js";

import { applySavedPrefs, initPrefs } from "./prefs.js";
import { renderUpdate, scheduleUpdateCheck, clearUpdateCheckTimer, initUpdater } from "./updater.js";

// ---- Integración de ventana nativa macOS (semáforos embebidos en el encabezado)
const pageParams = new URLSearchParams(location.search);
if (pageParams.has("embed")) document.documentElement.classList.add("embed");
if (pageParams.has("mac")) document.documentElement.classList.add("mac-window");

function setMacChrome(left, height, fullScreen, active) {
  const root = document.documentElement;
  root.classList.add("mac-window");
  root.classList.toggle("mac-fullscreen", !!fullScreen);
  root.classList.toggle("mac-inactive", active === false);
  if (Number.isFinite(left)) root.style.setProperty("--mac-traffic-left", `${Math.max(14, left)}px`);
  if (Number.isFinite(height)) root.style.setProperty("--mac-titlebar-h", `${Math.max(44, height)}px`);
}
window.setMacChrome = setMacChrome;

if (document.documentElement.classList.contains("mac-window")) {
  const header = document.querySelector("header");
  const interactive = "a, button, input, select, textarea, summary, [role='button']";
  header?.addEventListener("mousedown", e => {
    if (e.button !== 0 || e.target.closest(interactive)) return;
    e.preventDefault();
    if (e.detail === 1) window.webkit?.messageHandlers?.chostoken?.postMessage("arrastrar-ventana");
  });
  header?.addEventListener("dblclick", e => {
    if (e.target.closest(interactive)) return;
    window.webkit?.messageHandlers?.chostoken?.postMessage("doble-clic-barra");
  });
}

// ---- Hidratación inicial de iconos y textos i18n
hydrateIcons(document);
applyI18n(document);

// ---- Renderizado por vistas
function renderDataWarnings() {
  const warnings = Array.isArray(state.data.dataWarnings) ? state.data.dataWarnings : [];
  byId("dataWarnings").hidden = !warnings.length;
  byId("dataWarnings").innerHTML = warnings.map(w =>
    `<li>${esc(localizeServerName(w.source))}: ${esc(localizeServerWarning(w.message))}</li>`).join("");
}

// El resumen nunca necesita los módulos de Perfil ni su historial. Se conserva solo la
// última revisión solicitada; una respuesta tardía no se mezcla con otro resumen.
let profileUi, profileModules, profileJob, profileCache, resyncRevision;
let needPanelBody = false;
const viewingProfile = () => state.panelActive && !document.hidden && state.view === "perfil";
function profileStatus(key = null) {
  const el = byId("pfLoadStatus");
  const loading = key === "common.loading";
  el.classList.toggle("is-loading", loading);
  byId("pfRetry").hidden = !key || loading;
  if (key) updateText(el, t(loading ? key : "ui.profileError"));
  el.hidden = !key;
}
function stopProfileJob() {
  profileJob?.abort();
  profileJob = null;
  profileUi?.syncProfileMotion();
}
// Importar el exportador al abrir Perfil, no en el clic de Copiar: Safari
// necesita conservar el gesto original para poder acceder al portapapeles.
function loadProfileModules() {
  return profileModules ??= Promise.all([import("./profile.js"), import("./profile-export.js")])
    .catch(error => { profileModules = null; throw error; });
}
function ensureProfile() {
  if (!viewingProfile() || profileJob) return;
  const job = profileJob = new AbortController();
  const wanted = state.data.profileRevision;
  profileStatus("common.loading");
  (async () => {
    const [ui, exporter] = await loadProfileModules();
    if (job.signal.aborted || !viewingProfile()) return;
    if (!profileUi) {
      ui.initProfile({ onExport: exporter.pfExport, onCopy: exporter.pfCopy });
      profileUi = ui;
    }
    if (!state.pfInfoLoaded) void ui.pfLoadInfo();
    if (!state.data.profile) {
      const res = await apiRequest("/api/usage-profile", { cache: "no-store", signal: job.signal });
      if (job.signal.aborted) return;
      if (res.status === 202) { profileStatus("common.loadError"); return; }
      if (!res.ok) throw new Error();
      const detail = await res.json();
      if (job.signal.aborted || !viewingProfile()) return;
      if (!Number.isSafeInteger(detail.profileRevision) || !Array.isArray(detail.profile?.streams)) throw new Error();
      profileCache = { revision: detail.profileRevision, value: detail.profile };
      if (profileCache.revision !== state.data.profileRevision) {
        // La publicación cambió entre ambas peticiones. Una única relectura por
        // pareja de revisiones; jamás girar en un bucle ni mezclar instantáneas.
        const pair = state.data.profileRevision + ":" + profileCache.revision;
        if (pair !== resyncRevision) {
          resyncRevision = pair;
          needPanelBody = true;
          Promise.resolve(currentLoad?.promise).then(() => { if (viewingProfile()) load(false); });
        }
        profileStatus("common.updateError");
        return;
      }
      state.data.profile = profileCache.value;
    }
    profileStatus();
    renderView();
  })().catch(() => {
    if (!job.signal.aborted && viewingProfile()) profileStatus("common.loadError");
  }).finally(() => {
    if (profileJob !== job) return;
    profileJob = null;
    if (wanted !== state.data?.profileRevision && viewingProfile() && !state.data.profile &&
        profileCache?.revision !== state.data.profileRevision) ensureProfile();
  });
}

function renderView() {
  const data = state.data;
  if (!data || !state.panelActive || document.hidden) return;
  if (state.mini) {
    changed(renderMini, stableKey("providers", data.providers), data.hiddenTiles, data.tileOrder, data.pinnedTiles,
      state.notifyLowPercent, getLang(), Math.floor(state.now / 30000));
    return;
  }
  const { cost, impact, providers, spend, streak, projects, claudeAccounts, codexAccounts, antigravity } = data;
  const rate = cost?.usdEur;
  const accounts = [claudeAccounts, codexAccounts].map(list => list?.map(a => a.name));
  if (state.view === "resumen") {
    changed(renderWelcome, stableKey("providers", providers), stableKey("spend", spend), data.dataWarnings);
    changed(renderTiles, stableKey("providers", providers), data.hiddenTiles, data.tileOrder, data.pinnedTiles, state.tileView,
      state.notifyLowPercent, state.shareMode);
    updateTileClock();
    const series = [stableKey("spend", spend), state.period, state.customRange, state.compareRange, dateKey(new Date(data.refreshedAt)), [...state.hiddenSeries], state.chartMode, accounts];
    const footprint = stableKey("impact", impact);
    const values = [...series, stableKey("cost", cost), footprint, state.currency, state.waterScope, state.timeFormat, state.dateFormat];
    changed(renderChart, ...series);
    changed(renderChartValues, ...values);
    if (state.chart?.peak && byId("graphDetails").open) changed(renderChartTable, ...values);
    changed(renderImpact, ...series, footprint, state.waterScope);
    changed(renderStreak, streak);
  } else if (state.view === "proyectos") {
    changed(renderProjects, stableKey("projectsIndex", data.projectsIndex),
      stableKey("projects:" + (state.projectTool || "all"), data.projectsByTool?.[state.projectTool] ?? projects),
      accounts, state.currency, rate,
      state.projectTool, state.projectPeriod, state.projectShowAll, byId("query").value,
      state.projectSort, state.projectSortReverse, state.shareMode);
  } else if (state.view === "cuentas") {
    changed(renderAccounts, stableKey("claudeAccounts", claudeAccounts), stableKey("codexAccounts", codexAccounts),
      state.currency, rate, stableKey("profiles", data.profiles), stableKey("pendingProfiles", data.pendingProfiles), state.dateFormat,
      stableKey("providers", providers), stableKey("openers", data.openers), data.hiddenTiles, data.tileOrder, data.pinnedTiles, state.notifyLowPercent,
      state.pfInfoLoaded, stableKey("pfPlans", state.pfInfo.plans));
    updateTileClock(byId("accts"));
  } else if (state.view === "perfil") {
    if (!profileUi || !data.profile) { ensureProfile(); return; }
    if (!state.pfInfoLoaded) void profileUi.pfLoadInfo();
    profileStatus();
    const { pfHasStreams, pfExpanded, renderProfilePeriods, renderProfileFilters, renderProfile,
      renderProfileUsage, renderProfileHours, renderProfileMix, renderProfileRows, renderProfilePlotView,
      renderProfileActivity, renderProfileProjects, renderProfileModels } = profileUi;
    const profile = data.profileRevision ?? stableKey("profile", data.profile);
    if (pfHasStreams()) {
      changed(renderProfilePeriods, profile);
      changed(renderProfileFilters, profile, state.pfState.services, state.pfState.off);
    }
    const base = [profile, state.pfState.services, state.pfState.off, state.pfState.period, state.pfCustomRange, state.pfCompareMonths, state.weekStart, state.timeFormat, state.dateFormat];
    const pfAvatarKey = state.pfInfo.avatar ? state.pfInfo.avatar.length + ":" + state.pfInfo.avatar.slice(-24) : "";
    const pfInfoKey = [state.pfInfo.name, state.pfInfo.handle, pfAvatarKey, stableKey("pfPlans", state.pfInfo.plans)];
    changed(renderProfile, ...base, pfInfoKey, state.currency, rate);
    profileUi.syncProfileMotion();
    if (!state.pfLast) return;
    if (!byId("pfUsagePanel").hidden) {
      changed(renderProfileUsage, ...base, stableKey("pfPlans", state.pfInfo.plans), state.currency, rate);
      changed(renderProfileHours, ...base, state.pfState.hours);
      changed(renderProfileMix, ...base, state.pfState.mix);
      if (byId("pfDaily").open) changed(renderProfileRows, ...base, state.currency, rate);
      changed(renderProfilePlotView, ...base, state.pfState.mode);
    } else if (!byId("pfActivityPanel").hidden) {
      changed(renderProfileActivity, ...base, state.currency, rate);
    } else if (!byId("pfProjectsPanel").hidden) {
      changed(renderProfileProjects, ...base, state.currency, rate, byId("pfProjectSort").value, pfExpanded("Projects"));
    } else {
      changed(renderProfileModels, ...base, state.currency, rate, state.waterScope, state.pfModelSort, pfExpanded("Models"));
    }
  } else {
    changed(renderAntigravity, stableKey("antigravity", antigravity), state.currency, rate);
  }
}

function render() {
  const data = state.data;
  if (!data) return;
  byId("geminiAppHelp").hidden = data.platform !== "Darwin";
  renderPrices(data.cost || {});
  changed(renderDataWarnings, data.dataWarnings, getLang());
  changed(renderAlerts, stableKey("alertHistory", data.alertHistory), getLang(), state.timeFormat, state.dateFormat, state.notifyEnabled);
  renderView();
  const time = new Date(data.refreshedAt);
  const stamp = byId("stamp");
  const full = formatDateTime(time);
  updateText(stamp, formatTime(time));
  stamp.dateTime = data.refreshedAt;
  const fromLabel = t("status.dataFrom", { time: full });
  stamp.setAttribute("aria-label", fromLabel);
  stamp.title = fromLabel;
  byId("status").title = fromLabel;
}

// ---- Carga periódica desde /api/usage
const REFRESH_DEADLINE_MS = 20000;
const SNAPSHOT_MAX_AGE_MS = 60000;
let currentLoad = null;
let queuedForce = null;
let lastStatusState = null;
let lastErrorKey = "";

function beginLoad(force, wait) {
  const job = { force, controller: new AbortController(), paused: false };
  currentLoad = job;
  job.promise = readUsage(job, wait).finally(() => {
    if (currentLoad === job) currentLoad = null;
  });
  return job.promise;
}

function load(force = false, wait = false) {
  if (!localCapability || !state.panelActive || document.hidden) return Promise.resolve(false);
  if (!currentLoad || currentLoad.controller.signal.aborted) return beginLoad(force, wait);
  if (!force || currentLoad.force) return currentLoad.promise;
  if (!queuedForce) {
    queuedForce = currentLoad.promise.then(() => {
      queuedForce = null;
      return load(true);
    });
  }
  return queuedForce;
}
window.load = load;

// Tras guardar algo que el motor ya está releyendo: recoge esa lectura sin volver a preguntar a los proveedores,
// que tardan segundos. Una carga en curso pudo empezar antes del cambio, así que se espera a que acabe.
const reload = () => Promise.resolve(currentLoad?.promise).then(() => load(false));

function refreshState(statusKind, errorKey = "") {
  lastErrorKey = errorKey;
  lastStatusState = statusKind;
  const status = byId("status");
  const error = byId("error");
  status.classList.toggle("problem", statusKind === "failed" || statusKind === "old");
  status.classList.toggle("updating", statusKind === "updating");
  status.dataset.state = statusKind;
  // Conservar la última lectura sin dar a entender que se ha actualizado.
  if (state.data && statusKind !== "updating") {
    const old = statusKind === "failed" || statusKind === "old";
    for (const mark of document.querySelectorAll("[data-live-fresh]")) mark.hidden = !old;
  }
  const labelKey = {
    fresh: "status.fresh",
    updating: "status.updating",
    old: "status.old",
    failed: "status.failed",
  }[statusKind] || "status.noData";
  updateText(byId("stampLabel"), t(labelKey));
  renderMiniStatus(t(errorKey || labelKey), statusKind === "failed" || statusKind === "old");
  if (errorKey) updateText(error, t(errorKey));
  byId("errorBox").hidden = error.hidden = !errorKey;
  byId("retry").hidden = errorKey === "common.sessionExpired" || errorKey === "common.openFromApp";
}

function applySnapshot(snapshot) {
  if (!Number.isFinite(Date.parse(snapshot?.refreshedAt))) throw new Error(t("common.incompleteData"));
  if (state.data && Date.parse(snapshot.refreshedAt) < Date.parse(state.data.refreshedAt)) return;
  if (!snapshot.profile && profileCache && snapshot.profileRevision === profileCache.revision) {
    snapshot.profile = profileCache.value;
  }
  // El motor ha llevado un plan al nombre nuevo de su cuenta: los planes que tiene el panel ya no valen.
  if (state.data && snapshot.plansRevision !== state.data.plansRevision) state.pfInfoLoaded = false;
  state.data = snapshot;
  state.now = Date.now();
  byId("content").hidden = false;
  byId("loading").hidden = true;
  if (state.panelOpen && !document.hidden) render();
}

async function readUsage(job, wait) {
  const button = byId("refresh");
  if (job.force) button.setAttribute("aria-disabled", "true");
  button.setAttribute("aria-busy", "true");
  if (!state.data) byId("loading").hidden = false;
  if (job.force || !state.data || byId("status").dataset.state === "old") refreshState("updating");
  const deadline = setTimeout(() => job.controller.abort(), REFRESH_DEADLINE_MS);
  let query = job.force ? "?refresh=1" : (wait || state.data) ? "?wait=1" : "";
  try {
    for (;;) {
      const url = "/api/usage?view=panel" + (query ? "&" + query.slice(1) : "");
      const since = !needPanelBody && state.data?.refreshedAt &&
        state.data.refreshedAt + (state.data.metaRevision ? "#" + state.data.metaRevision : "");
      needPanelBody = false;
      const res = await apiRequest(url, {
        cache: "no-store",
        signal: job.controller.signal,
        headers: since ? { "X-ChosToken-Since": since } : {},
      });
      if (job.paused) return false;
      const updating = res.status === 202 || res.headers.get("X-ChosToken-Updating") === "1";
      if (res.status === 403) {
        refreshState("failed", "common.sessionExpired");
        return false;
      }
      if (!res.ok) throw new Error(t("common.readFailed"));
      if (res.status !== 202 && res.status !== 204) {
        const snapshot = await res.json();
        if (job.paused) return false;
        applySnapshot(snapshot);
      }
      if (updating) {
        refreshState("updating");
        if (!state.data) updateText(byId("loading"), t("common.readingData"));
        if (query) await new Promise(resolve => setTimeout(resolve, 250));
        query = "?wait=1";
        continue;
      }
      if (res.headers.get("X-ChosToken-Refresh-Failed") === "1") {
        refreshState("failed", "common.refreshFailed");
        return false;
      }
      if (Date.now() - Date.parse(state.data.refreshedAt) > SNAPSHOT_MAX_AGE_MS) {
        refreshState("old", "ui.older");
        if (query === "") { query = "?wait=1"; continue; }
        if (!job.force && query !== "?refresh=1") { query = "?refresh=1"; continue; }
        return false;
      }
      if (res.status === 204 && viewingProfile() && (!state.data.profile || !profileUi)) ensureProfile();
      refreshState("fresh");
      return true;
    }
  } catch {
    if (job.paused) return false;
    refreshState("failed", job.controller.signal.aborted ? "ui.timeout" : state.data ? "common.updateError" : "common.loadError");
    return false;
  } finally {
    clearTimeout(deadline);
    if (currentLoad === job) {
      byId("loading").hidden = true;
      button.removeAttribute("aria-disabled");
      button.removeAttribute("aria-busy");
    }
  }
}

// ---- Navegación
function updateDocumentTitle() {
  const active = document.querySelector("nav a[aria-current]");
  document.title = (active ? active.textContent.trim() : t("nav.antigravity")) + " · ChosToken";
}

function focusSection() {
  const heading = !byId("content").hidden && document.querySelector(`[data-view="${state.view}"] h1`);
  if (heading) heading.tabIndex = -1;
  (heading || byId("contenido")).focus({ preventScroll: true });
}

function navigate(moveFocus = false) {
  const links = [...document.querySelectorAll("nav a")];
  const active = location.hash === "#antigravity" ? null : links.find(a => a.hash === location.hash) || links[0];
  state.view = active ? active.hash.slice(1) : "antigravity";
  if (!viewingProfile()) stopProfileJob();
  links.forEach(a => a === active ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  document.querySelectorAll("[data-view]").forEach(el => { el.hidden = el.dataset.view !== state.view; });
  updateDocumentTitle();
  hideDay();
  state.now = Date.now();
  renderView();
  if (moveFocus) focusSection();
  window.scrollTo(0, 0);
}

// Registra ganchos compartidos antes de inicializar los módulos.
hooks.render = render;
hooks.renderView = renderView;
hooks.load = load;
hooks.reload = reload;
hooks.rescheduleTimers = rescheduleTimers;

function onLanguageChanged() {
  updateDocumentTitle();
  if (lastStatusState) refreshState(lastStatusState, lastErrorKey);
  if (byId("connect").open) profilePreview();
  renderUpdate();
}

// ---- Inicialización de módulos
initTiles();
initCharts();
initProjects();
initAccounts();
initUpdater();
initAlerts();
initMini();
initPrefs({ onLanguageChanged });

// ---- Eventos globales de cabecera y diálogos
window.addEventListener("hashchange", () => navigate(true));
// Al acercarse a «Mi perfil» se cargan ya sus módulos; los datos, solo si se abre.
for (const type of ["pointerenter", "focus"]) {
  document.querySelector('nav a[href="#perfil"]').addEventListener(type, () => {
    if (localCapability) loadProfileModules().catch(() => {});
  }, { once: true });
}
byId("skipLink").addEventListener("click", event => {
  event.preventDefault();
  focusSection();
  byId("contenido").scrollIntoView();
});
async function manualRefresh() {
  if (byId("refresh").getAttribute("aria-disabled") === "true") return;
  if (document.activeElement === byId("retry")) byId("refresh").focus();
  if (await load(true)) notify("ui.updated");
}
for (const id of ["refresh", "firstRefresh", "retry"]) byId(id).addEventListener("click", manualRefresh);
byId("pfRetry").addEventListener("click", () => {
  byId("pfLoadStatus").tabIndex = -1;
  byId("pfLoadStatus").focus();
  ensureProfile();
});

const mac = document.documentElement.classList.contains("mac-window") || /Mac/.test(navigator.platform);
if (mac) byId("prefShortcut").textContent = "⌘ + ,";
document.addEventListener("keydown", event => {
  if (event.defaultPrevented || event.isComposing || event.repeat) return;
  const { key, altKey, ctrlKey, metaKey, shiftKey } = event;
  const plain = !altKey && !ctrlKey && !metaKey && !shiftKey;
  if (plain && key === "Escape" && event.target.matches("input[type=search]") && event.target.value) {
    event.preventDefault();
    event.target.value = "";
    event.target.dispatchEvent(new Event("input", { bubbles: true }));
    return;
  }
  if (document.querySelector("dialog[open]")) return;
  if (event.target.closest("input,textarea,select,[contenteditable=true]")) return;
  if (altKey && !ctrlKey && !metaKey && !shiftKey && /^Digit[1-4]$/.test(event.code)) {
    event.preventDefault();
    const link = document.querySelectorAll("nav a")[Number(event.code.at(-1)) - 1];
    if (link) {
      if (document.activeElement?.closest?.("nav")) document.activeElement.blur();
      if (location.hash === link.hash) navigate(true);
      else location.hash = link.hash;
    }
  } else if ((mac ? metaKey : ctrlKey) && !altKey && !shiftKey && key === "," && localCapability) {
    event.preventDefault();
    byId("prefsOpen").click();
  } else if (!altKey && !ctrlKey && !metaKey && key === "/" && state.data) {  // en teclados españoles es Mayús+7
    event.preventDefault();
    const search = () => { byId("query").focus(); byId("query").select(); };
    if (state.view === "proyectos") search();
    else {
      window.addEventListener("hashchange", search, { once: true });
      location.hash = "proyectos";
    }
  }
});
const shareBtn = byId("shareModeBtn");
if (shareBtn) {
  shareBtn.addEventListener("click", () => {
    state.shareMode = !state.shareMode;
    document.documentElement.classList.toggle("share-mode", state.shareMode);
    shareBtn.setAttribute("aria-pressed", String(state.shareMode));
    notify(state.shareMode ? "header.shareModeOn" : "header.shareModeOff");
    renderView();
  });
}

document.querySelectorAll("[data-dialog]").forEach(b => b.addEventListener("click", () => {
  if (b.dataset.dialog === "connect") openProfile(undefined, "", b);
  else showChosDialog(byId(b.dataset.dialog), b);
}));
document.querySelectorAll("dialog:not(#confirmation)").forEach(d => {
  d.querySelector("button")?.addEventListener("click", () => d.close());
  d.addEventListener("click", e => {
    // Solo el fondo exterior debe cerrar el diálogo, no el espacio entre campos.
    if (e.target !== d) return;
    const rect = d.getBoundingClientRect();
    if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) d.close();
  });
  d.addEventListener("close", () => {
    d.querySelector(".action-notice")?.remove();
    if (document.querySelector("dialog[open]")) return;
    const { opener, key } = modalOpeners.get(d) || {};
    const replacement = key && [...byId("profiles").querySelectorAll("[data-select-profile]")]
      .find(el => el.dataset.selectProfile === key);
    const target = replacement || (opener?.isConnected && !opener.closest("[hidden]") ? opener : null);
    const viewFallback = {
      cuentas: byId("addAccounts"),
      proyectos: byId("query"),
      perfil: byId("pfEditBtn"),
    }[state.view] || byId("addFirst");
    const fallback = (viewFallback?.isConnected && !viewFallback.closest("[hidden]") ? viewFallback : null)
      || document.querySelector("nav a[aria-current=page]") || byId("prefsOpen");
    (target || fallback)?.focus({ preventScroll: true });
  });
});

// Mantener las pestañas y el foco de teclado por debajo de la cabecera, incluso si ocupa dos filas.
const panelHeader = document.querySelector("header");
function syncHeaderHeight() {
  const height = getComputedStyle(panelHeader).position === "sticky" ? panelHeader.offsetHeight : 0;
  document.documentElement.style.setProperty("--ventana-alto", height + "px");
}
syncHeaderHeight();
new ResizeObserver(syncHeaderHeight).observe(panelHeader);
matchMedia("(max-height: 480px)").addEventListener("change", syncHeaderHeight);

// ---- Ventana propia de Windows (PR #4): botones minimizar/maximizar/cerrar en la cabecera
if (window.chosTokenVentana === true && window.chrome?.webview &&
    (CSS.supports("app-region", "drag") || CSS.supports("-webkit-app-region", "drag"))) {
  const ventana = byId("ventana");
  const maximize = ventana.querySelector('[data-ventana="maximizar"]');
  const root = document.documentElement;
  root.classList.add("ventana-windows");
  ventana.addEventListener("click", event => {
    const button = event.target.closest("[data-ventana]");
    if (button) window.chrome.webview.postMessage("ventana:" + button.dataset.ventana);
  });
  window.chrome.webview.addEventListener("message", event => {
    if (event.data !== "ventana:maximizada" && event.data !== "ventana:normal") return;
    const maximized = event.data === "ventana:maximizada";
    maximize.classList.toggle("maximizada", maximized);
    const key = maximized ? "win.restore" : "win.maximize";
    maximize.dataset.i18nAria = key;
    maximize.dataset.i18nTitle = key;
    const label = t(key);
    maximize.setAttribute("aria-label", label);
    maximize.title = label;
  });
  // Hasta este aviso, la ventana nativa conserva sus controles aunque el panel falle al cargar.
  window.chrome.webview.postMessage("ventana:lista");
}

// ---- Ciclo de vida y visibilidad del panel (llamado por los lanzadores de macOS y Windows)
let pollTimer = null;
let clockTimer = null;
let keepTimer = null;
const KEEP_ALIVE_MS = 60000;

function effectivePollMs() {
  if (state.refreshInterval === "manual") return 0;
  const base = (Number(state.refreshInterval) || 60) * 1000;
  return state.batterySaver ? Math.max(base * 2, 180000) : base;
}

function rescheduleTimers() {
  document.documentElement.classList.toggle("battery-saver", Boolean(state.batterySaver));
  clearInterval(pollTimer);
  clearInterval(clockTimer);
  clearInterval(keepTimer);
  pollTimer = clockTimer = keepTimer = null;
  if (!localCapability || !state.panelActive) return;
  const pollMs = effectivePollMs();
  // El motor se apaga a los 3 minutos sin consultas: con 5 minutos o «manual» se cerraba con la ventana abierta.
  if ((!pollMs || pollMs > KEEP_ALIVE_MS) && !document.documentElement.classList.contains("embed")) {
    keepTimer = setInterval(() => pingKeepAlive(), KEEP_ALIVE_MS);
  }
  if (pollMs > 0) pollTimer = setInterval(() => load(false), pollMs);
  const clockMs = state.batterySaver ? 60000 : 30000;
  clockTimer = setInterval(() => {
    state.now = Date.now();
    if (state.mini) renderView();
    else if (state.data && state.view === "resumen") updateTileClock();
  }, clockMs);
}

function setPanelOpen(open) {
  state.panelOpen = open;
  const active = open && !document.hidden;
  if (active === state.panelActive) return;
  state.panelActive = active;
  clearInterval(pollTimer);
  clearInterval(clockTimer);
  clearInterval(keepTimer);
  clearUpdateCheckTimer();
  if (!localCapability) return;
  if (!active) {
    stopProfileJob();
    if (currentLoad) {
      currentLoad.paused = true;
      currentLoad.controller.abort();
    }
    if (!document.documentElement.classList.contains("embed")) {
      pollTimer = setInterval(() => pingKeepAlive(), state.batterySaver ? 120000 : 60000);
    }
    return;
  }
  state.now = Date.now();
  render();
  load(false);
  scheduleUpdateCheck();
  rescheduleTimers();
}
window.setPanelOpen = setPanelOpen;

document.addEventListener("visibilitychange", () => setPanelOpen(state.panelOpen));

// ---- Arranque inicial
if (pageParams.has("rapida")) setMiniView(true);
navigate();
markButtons("water", state.waterScope);

if (!localCapability) {
  byId("loading").hidden = true;
  byId("refresh").hidden = byId("alertsOpen").hidden = true;
  const prefsOpen = byId("prefsOpen");
  if (prefsOpen) prefsOpen.hidden = true;
  refreshState("failed", "common.openFromApp");
} else {
  setPanelOpen(true);
  getPrefs().then(saved => {
    if (applySavedPrefs(saved, { onLanguageChanged })) render();
  }).catch(() => {});
}
