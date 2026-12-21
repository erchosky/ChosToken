// Punto de entrada del panel modular de ChosToken.
import { t, getLocale, applyI18n } from "./i18n.js";
import { localCapability, apiRequest, getPrefs, savePref, pingKeepAlive } from "./api.js";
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
} from "./state.js";
import { renderTiles, updateTileClock, initTiles } from "./tiles.js";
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
import { renderAccounts, renderAntigravity, openProfile, profilePreview, initAccounts } from "./accounts.js";

import { applySavedPrefs, initPrefs } from "./prefs.js";
import { renderUpdate, showPendingUpdate, scheduleUpdateCheck, clearUpdateCheckTimer, initUpdater } from "./updater.js";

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
  byId("dataWarnings").innerHTML = warnings.map(w => `<li>${esc(w.source)}: ${esc(w.message)}</li>`).join("");
}

// El resumen nunca necesita los módulos de Perfil ni su historial. Se conserva solo la
// última revisión solicitada; una respuesta tardía no se mezcla con otro resumen.
let profileUi, profileModules, profileJob, profileCache, resyncRevision;
let needPanelBody = false;
const viewingProfile = () => state.panelActive && !document.hidden && state.view === "perfil";
function profileStatus(key = null) {
  const el = byId("pfLoadStatus");
  if (key) updateText(el, t(key));
  el.hidden = !key;
}
function stopProfileJob() {
  profileJob?.abort();
  profileJob = null;
  profileUi?.syncProfileMotion();
}
function ensureProfile() {
  if (!viewingProfile() || profileJob) return;
  const job = profileJob = new AbortController();
  const wanted = state.data.profileRevision;
  profileStatus("common.loading");
  (async () => {
    if (!profileModules) {
      // Importar el exportador al abrir Perfil, no en el clic de Copiar: Safari
      // necesita conservar el gesto original para poder acceder al portapapeles.
      profileModules = Promise.all([import("./profile.js"), import("./profile-export.js")])
        .catch(error => { profileModules = null; throw error; });
    }
    const [ui, exporter] = await profileModules;
    if (job.signal.aborted || !viewingProfile()) return;
    if (!profileUi) {
      ui.initProfile({ onExport: exporter.pfExport, onCopy: exporter.pfCopy });
      profileUi = ui;
      void ui.pfLoadInfo();
    }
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
  const { cost, impact, providers, spend, streak, projects, claudeAccounts, codexAccounts, antigravity } = data;
  const rate = cost?.usdEur;
  const accounts = [claudeAccounts, codexAccounts].map(list => list?.map(a => a.name));
  if (state.view === "resumen") {
    changed(renderTiles, providers, data.hiddenTiles);
    updateTileClock();
    const series = [stableKey("spend", spend), state.period, dateKey(new Date(data.refreshedAt))];
    const footprint = stableKey("impact", impact);
    const values = [...series, stableKey("cost", cost), footprint, state.currency, state.waterScope];
    changed(renderChart, ...series);
    changed(renderChartValues, ...values);
    if (state.chart?.peak && byId("graphDetails").open) changed(renderChartTable, ...values);
    changed(renderImpact, ...series, footprint, state.waterScope);
    changed(renderStreak, streak);
  } else if (state.view === "proyectos") {
    changed(renderProjects, data.projectsByTool?.[state.projectTool] ?? projects, accounts, state.currency, rate,
      state.projectTool, byId("query").value, byId("sort").value);
  } else if (state.view === "cuentas") {
    changed(renderAccounts, claudeAccounts, codexAccounts, state.currency, rate, data.profiles, data.pendingProfiles);
  } else if (state.view === "perfil") {
    if (!profileUi || !data.profile) { ensureProfile(); return; }
    profileStatus();
    const { pfHasStreams, pfExpanded, renderProfilePeriods, renderProfileFilters, renderProfile,
      renderProfileUsage, renderProfileMix, renderProfileRows, renderProfilePlotView,
      renderProfileActivity, renderProfileProjects, renderProfileModels } = profileUi;
    const profile = data.profileRevision ?? stableKey("profile", data.profile);
    if (pfHasStreams()) {
      changed(renderProfilePeriods, profile);
      changed(renderProfileFilters, profile, state.pfState.services, state.pfState.off);
    }
    const base = [profile, state.pfState.services, state.pfState.off, state.pfState.period];
    changed(renderProfile, ...base, stableKey("pfInfo", state.pfInfo), state.currency, rate);
    profileUi.syncProfileMotion();
    if (!state.pfLast) return;
    if (!byId("pfUsagePanel").hidden) {
      changed(renderProfileUsage, ...base);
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
    changed(renderAntigravity, antigravity, state.currency, rate);
  }
}

function render() {
  const data = state.data;
  if (!data) return;
  byId("geminiAppHelp").hidden = data.platform !== "Darwin";
  renderPrices(data.cost || {});
  changed(renderDataWarnings, data.dataWarnings);
  renderView();
  const locale = getLocale();
  const time = new Date(data.refreshedAt);
  const stamp = byId("stamp");
  const full = time.toLocaleString(locale);
  updateText(stamp, time.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" }));
  stamp.dateTime = data.refreshedAt;
  const fromLabel = t("status.dataFrom", { time: full });
  stamp.setAttribute("aria-label", fromLabel);
  byId("status").title = fromLabel;
}

// ---- Carga periódica desde /api/usage
const REFRESH_DEADLINE_MS = 20000;
const SNAPSHOT_MAX_AGE_MS = 60000;
let currentLoad = null;
let queuedForce = null;
let lastStatusState = null;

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

function refreshState(statusKind, message = "") {
  lastStatusState = statusKind;
  const status = byId("status");
  const error = byId("error");
  status.classList.toggle("problem", statusKind === "failed" || statusKind === "old");
  status.classList.toggle("updating", statusKind === "updating");
  status.dataset.state = statusKind;
  const labelKey = {
    fresh: "status.fresh",
    updating: "status.updating",
    old: "status.old",
    failed: "status.failed",
  }[statusKind] || "status.noData";
  updateText(byId("stampLabel"), t(labelKey));
  if (message) updateText(error, message);
  error.hidden = !message;
}

function applySnapshot(snapshot) {
  if (!Number.isFinite(Date.parse(snapshot?.refreshedAt))) throw new Error(t("common.incompleteData"));
  if (state.data && Date.parse(snapshot.refreshedAt) < Date.parse(state.data.refreshedAt)) return;
  if (!snapshot.profile && profileCache && snapshot.profileRevision === profileCache.revision) {
    snapshot.profile = profileCache.value;
  }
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
      const since = !needPanelBody && state.data?.refreshedAt;
      needPanelBody = false;
      const res = await apiRequest(url, {
        cache: "no-store",
        signal: job.controller.signal,
        headers: since ? { "X-ChosToken-Since": since } : {},
      });
      if (job.paused) return false;
      const updating = res.status === 202 || res.headers.get("X-ChosToken-Updating") === "1";
      if (res.status === 403) {
        refreshState("failed", t("common.sessionExpired"));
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
        refreshState("failed", t("common.refreshFailed"));
        return false;
      }
      if (Date.now() - Date.parse(state.data.refreshedAt) > SNAPSHOT_MAX_AGE_MS) {
        refreshState("old");
        if (query === "") { query = "?wait=1"; continue; }
        return false;
      }
      if (res.status === 204 && viewingProfile() && (!state.data.profile || !profileUi)) ensureProfile();
      refreshState("fresh");
      return true;
    }
  } catch {
    if (job.paused) return false;
    refreshState("failed", state.data ? t("common.updateError") : t("common.loadError"));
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
hooks.showPendingUpdate = showPendingUpdate;

function onLanguageChanged() {
  updateDocumentTitle();
  if (lastStatusState) refreshState(lastStatusState);
  if (byId("connect").open) profilePreview();
  renderUpdate();
}

// ---- Inicialización de módulos
initTiles();
initCharts();
initProjects();
initAccounts();
initUpdater();
initPrefs({ onLanguageChanged });

// ---- Eventos globales de cabecera y diálogos
window.addEventListener("hashchange", () => navigate(true));
byId("skipLink").addEventListener("click", event => {
  event.preventDefault();
  focusSection();
  byId("contenido").scrollIntoView();
});
byId("refresh").addEventListener("click", () => {
  if (byId("refresh").getAttribute("aria-disabled") !== "true") load(true);
});
document.querySelectorAll("[data-currency]").forEach(b => b.addEventListener("click", () => {
  state.currencyChosen = true;
  state.currency = b.dataset.currency;
  savePref("currency", state.currency).catch(() => {});
  try { localStorage.setItem("aiusage.currency", state.currency); } catch { /* Preferencia solo para esta ventana. */ }
  markButtons("currency", state.currency);
  render();
}));
document.querySelectorAll("[data-dialog]").forEach(b => b.addEventListener("click", () => {
  if (b.dataset.dialog === "connect") openProfile(undefined, "", b);
  else showChosDialog(byId(b.dataset.dialog), b);
}));
document.querySelectorAll("dialog").forEach(d => {
  d.querySelector("button")?.addEventListener("click", () => d.close());
  d.addEventListener("click", e => { if (e.target === d) d.close(); });
  d.addEventListener("close", () => {
    if (document.querySelector("dialog[open]")) return;
    const { opener, key } = modalOpeners.get(d) || {};
    const replacement = key && [...byId("profiles").querySelectorAll("[data-select-profile]")]
      .find(el => el.dataset.selectProfile === key);
    const target = replacement || (opener?.isConnected && !opener.closest("[hidden]") ? opener : null);
    (target || (state.view === "cuentas" ? byId("addAccounts") : byId("addFirst"))).focus({ preventScroll: true });
    showPendingUpdate();
  });
});

// ---- Ventana propia de Windows (PR #4): botones minimizar/maximizar/cerrar en la cabecera
if (window.chosTokenVentana === true && window.chrome?.webview &&
    (CSS.supports("app-region", "drag") || CSS.supports("-webkit-app-region", "drag"))) {
  const ventana = byId("ventana");
  const maximize = ventana.querySelector('[data-ventana="maximizar"]');
  const root = document.documentElement;
  const header = ventana.closest("header");
  root.classList.add("ventana-windows");
  const setHeaderHeight = () => root.style.setProperty("--ventana-alto", Math.ceil(header.getBoundingClientRect().height) + "px");
  setHeaderHeight();
  new ResizeObserver(setHeaderHeight).observe(header);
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

function setPanelOpen(open) {
  state.panelOpen = open;
  const active = open && !document.hidden;
  if (active === state.panelActive) return;
  state.panelActive = active;
  clearInterval(pollTimer);
  clearInterval(clockTimer);
  clearUpdateCheckTimer();
  if (!localCapability) return;
  if (!active) {
    stopProfileJob();
    if (currentLoad) {
      currentLoad.paused = true;
      currentLoad.controller.abort();
    }
    if (!document.documentElement.classList.contains("embed")) {
      pollTimer = setInterval(() => pingKeepAlive(), 60000);
    }
    return;
  }
  state.now = Date.now();
  render();
  load(false);
  showPendingUpdate();
  scheduleUpdateCheck();
  pollTimer = setInterval(() => load(false), 60000);
  clockTimer = setInterval(() => {
    state.now = Date.now();
    if (state.data && state.view === "resumen") updateTileClock();
  }, 30000);
}
window.setPanelOpen = setPanelOpen;

document.addEventListener("visibilitychange", () => setPanelOpen(state.panelOpen));

// ---- Arranque inicial
navigate();
markButtons("currency", state.currency);
markButtons("water", state.waterScope);

if (!localCapability) {
  byId("loading").hidden = true;
  byId("currency").hidden = byId("refresh").hidden = true;
  const prefsOpen = byId("prefsOpen");
  if (prefsOpen) prefsOpen.hidden = true;
  byId("error").textContent = t("common.openFromApp");
  byId("error").hidden = false;
} else {
  setPanelOpen(true);
  getPrefs().then(saved => {
    if (applySavedPrefs(saved, { onLanguageChanged })) render();
  }).catch(() => {});
}
