// Diálogo de Preferencias: tema (sistema/oscuro/claro), idioma en vivo, notificaciones y alias de cuentas.
import {
  t,
  getLang,
  getLangPref,
  hasLangQueryOverride,
  setLang,
  applyI18n,
  setDisplayFormats,
  getTimeFormat,
  getWeekStart,
  getDateFormat,
} from "./i18n.js";
import { confirmAction, notify, searchTerms } from "./feedback.js";
import {
  apiRequest,
  getPrefs,
  savePref,
  getAliases,
  saveAlias,
  getAutostart,
  setAutostart,
  fetchExportBlob,
  fetchBackupBlob,
  uploadBackup,
} from "./api.js";
import {
  state,
  hooks,
  byId,
  esc,
  markButtons,
  showChosDialog,
  clearPalette,
  clearRendered,
  colorOf,
  dot,
  dateKey,
  SUPPORTED_CURRENCIES,
} from "./state.js";

const VALID_THEMES = ["system", "dark", "light"];
const VALID_LANGS = ["auto", "es", "en"];
const VALID_THRESHOLDS = [5, 10, 15, 20, 25, 30];
const VALID_REFRESH = ["30", "60", "120", "300", "manual"];
const VALID_TIME_FORMATS = ["auto", "24h", "12h"];
const VALID_WEEK_STARTS = ["auto", "mon", "sun"];
const VALID_DATE_FORMATS = ["auto", "dmy", "mdy", "iso"];
const VALID_HOURS = Array.from({ length: 24 }, (_, h) => String(h).padStart(2, "0") + ":00");

// El periodo que se ve en Resumen: antes, con 7, 30 o 90 días se exportaba todo el historial.
function exportRange() {
  if (state.period === "custom") return { from: state.customRange?.from, to: state.customRange?.to };
  const days = Number(state.period);
  if (!Number.isInteger(days) || days <= 0) return {};
  const end = new Date(state.data?.refreshedAt || Date.now());
  end.setHours(12, 0, 0, 0);
  const start = new Date(end);
  start.setDate(start.getDate() - (days - 1));
  return { from: dateKey(start), to: dateKey(end) };
}

function triggerDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

function populateHourSelects() {
  for (const id of ["prefQuietStart", "prefQuietEnd"]) {
    const el = byId(id);
    if (!el || el.options.length) continue;
    el.innerHTML = VALID_HOURS.map(h => `<option value="${h}">${h}</option>`).join("");
  }
}

function syncBarDisplayOptions() {
  const sel = byId("prefBarDisplay");
  if (!sel) return;
  const fixedOpts = [
    ["min", t("prefs.barMin")],
    ["tokens", t("prefs.barTokens")],
    ["cost", t("prefs.barCost")],
  ];
  const tileOpts = (state.data?.providers || [])
    .filter(p => p && p.layout !== "app" && (p.key || p.name))
    .map(p => [`tile:${p.key || p.name}`, t("prefs.barAccount", { name: p.name })]);
  const all = [...fixedOpts, ...tileOpts];
  sel.innerHTML = all.map(([val, label]) => `<option value="${esc(val)}">${esc(label)}</option>`).join("");
  sel.value = all.some(([v]) => v === state.barDisplay) ? state.barDisplay : "min";
}

function setActivePrefsTab(sectionId) {
  document.querySelectorAll("[data-jump]").forEach(link => {
    if (link.dataset.jump === sectionId) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  });
}

let lastAliasesData = null;
let nativeAutostartWanted = null;  // cambio pedido a macOS a la espera de su respuesta

export function applyTheme(theme, { persistLocal = true, redraw = true } = {}) {
  const value = VALID_THEMES.includes(theme) ? theme : "system";
  state.theme = value;
  document.documentElement.dataset.theme = value;
  if (persistLocal) {
    try { localStorage.setItem("chostoken.theme", value); } catch { /* Sin almacenamiento local. */ }
  }
  markButtons("pref-theme", value);
  clearPalette();
  if (redraw) {
    clearRendered();
    hooks.render();
  }
}

export function applyLanguage(pref, { persistLocal = true, redraw = true, onLanguageChanged } = {}) {
  const value = VALID_LANGS.includes(pref) ? pref : "auto";
  setLang(value, { persist: persistLocal });
  markButtons("pref-lang", value);
  applyI18n(document);
  if (lastAliasesData && byId("prefsDialog")?.open) {
    renderAliasesList(lastAliasesData);
  }
  if (onLanguageChanged) onLanguageChanged();
  if (redraw) {
    clearRendered();
    hooks.render();
  }
}

function syncNotifyControls() {
  const enabled = Boolean(state.notifyEnabled);
  const toggle = byId("prefNotifyEnabled");
  const select = byId("prefNotifyLowPercent");
  const resetToggle = byId("prefNotifyReset");
  const quietToggle = byId("prefQuietEnabled");
  const quietRow = byId("prefQuietTimesRow");
  const quietStart = byId("prefQuietStart");
  const quietEnd = byId("prefQuietEnd");
  if (toggle) toggle.checked = enabled;
  if (select) {
    select.value = String(state.notifyLowPercent);
    select.disabled = !enabled;
  }
  if (resetToggle) {
    resetToggle.checked = Boolean(state.notifyReset);
    resetToggle.disabled = !enabled;
  }
  const surplusToggle = byId("prefNotifySurplus");
  if (surplusToggle) {
    surplusToggle.checked = Boolean(state.notifySurplus);
    surplusToggle.disabled = !enabled;
  }
  if (quietToggle) {
    quietToggle.checked = Boolean(state.quietHoursEnabled);
    quietToggle.disabled = !enabled;
  }
  if (quietRow) quietRow.hidden = !state.quietHoursEnabled || !enabled;
  if (quietStart) { quietStart.value = state.quietHoursStart; quietStart.disabled = !enabled; }
  if (quietEnd) { quietEnd.value = state.quietHoursEnd; quietEnd.disabled = !enabled; }
  document.querySelectorAll(".prefs-sub").forEach(el => el.classList.toggle("is-disabled", !enabled));
}

function syncGeneralControls() {
  const cur = byId("prefCurrency");
  if (cur) cur.value = state.currency;
  const tf = byId("prefTimeFormat");
  if (tf) tf.value = state.timeFormat;
  const ws = byId("prefWeekStart");
  if (ws) ws.value = state.weekStart;
  const df = byId("prefDateFormat");
  if (df) df.value = state.dateFormat;
  const ri = byId("prefRefreshInterval");
  if (ri) ri.value = state.refreshInterval;
  const bs = byId("prefBatterySaver");
  if (bs) bs.checked = Boolean(state.batterySaver);
  syncBarDisplayOptions();
}

function showAliasesError(message) {
  const err = byId("prefAliasesError");
  const ok = byId("prefAliasesStatus");
  if (ok) ok.hidden = true;
  if (!err) return;
  err.textContent = message;
  err.hidden = !message;
}

function showAliasesStatus(message) {
  const err = byId("prefAliasesError");
  const ok = byId("prefAliasesStatus");
  if (err) err.hidden = true;
  if (!ok) return;
  ok.textContent = message;
  ok.hidden = !message;
}

function filterAliases() {
  const terms = searchTerms(byId("aliasSearch").value);
  let shown = 0;
  for (const row of byId("prefAliasesList").children) {
    const input = row.querySelector("input");
    if (!input) continue;
    const text = searchTerms(row.querySelector(".pref-alias-meta").textContent + " " + input.value).join(" ");
    row.hidden = !terms.every(term => text.includes(term));
    if (!row.hidden) shown++;
  }
  byId("aliasNone").hidden = !terms.length || shown > 0;
}

function renderAliasesList(payload, savedKey = null) {
  lastAliasesData = payload;
  const list = byId("prefAliasesList");
  if (!list) return;
  const accounts = Array.isArray(payload?.accounts) ? payload.accounts : [];
  const drafts = new Map([...list.querySelectorAll("input")].filter(input =>
    input.dataset.aliasInput !== savedKey && input.value !== input.defaultValue
  ).map(input => [input.dataset.aliasInput, input.value]));
  byId("aliasSearchBox").hidden = accounts.length < 2;
  if (!accounts.length) {
    list.innerHTML = `<p class="muted">${esc(t("prefs.aliasesEmpty"))}</p>`;
    return;
  }
  list.innerHTML = accounts.map(acc => {
    const key = acc.key || "";
    const defaultName = acc.defaultName || acc.name || key;
    const customName = acc.customName || "";
    const color = colorOf(acc.service || defaultName);
    const hasCustom = Boolean(customName);
    return `<div class="pref-alias-row" data-alias-key="${esc(key)}">
      <div class="pref-alias-meta">
        <span class="tool">${dot(color)}${esc(acc.name || defaultName)}</span>
        <span class="muted">${esc(t("prefs.aliasesDefault", { name: defaultName }))}</span>
      </div>
      <input type="text" class="pref-alias-input" maxlength="32" autocomplete="off" spellcheck="false"
        data-alias-input="${esc(key)}"
        value="${esc(customName)}"
        placeholder="${esc(t("prefs.aliasesPlaceholder", { defaultName }))}"
        aria-label="${esc(t("prefs.aliasesInputAria", { name: defaultName }))}">
      <div class="pref-alias-actions">
        <button type="button" class="primary pref-alias-save" data-alias-save="${esc(key)}">${esc(t("common.save"))}</button>
        <button type="button" class="pref-alias-reset" data-alias-reset="${esc(key)}"${hasCustom ? "" : " disabled"}>${esc(t("common.reset"))}</button>
      </div>
    </div>`;
  }).join("");
  for (const input of list.querySelectorAll("input")) {
    if (drafts.has(input.dataset.aliasInput)) input.value = drafts.get(input.dataset.aliasInput);
  }
  filterAliases();
}

async function loadAliases() {
  const list = byId("prefAliasesList");
  if (!list) return;
  showAliasesError("");
  showAliasesStatus("");
  byId("aliasesRetry").hidden = byId("aliasNone").hidden = byId("aliasSearchBox").hidden = true;
  byId("aliasSearch").value = "";
  lastAliasesData = null;
  list.innerHTML = `<p class="muted alias-loading" role="status">${esc(t("prefs.aliasesLoading"))}</p>`;
  try {
    const payload = await getAliases();
    renderAliasesList(payload);
  } catch (error) {
    list.innerHTML = "";
    byId("aliasesRetry").hidden = false;
    showAliasesError(t("prefs.aliasesLoadError"));
  }
}

async function handleAliasSubmit(key, reset = false) {
  const row = byId("prefAliasesList")?.querySelector(`.pref-alias-row[data-alias-key="${CSS.escape(key)}"]`);
  const input = row?.querySelector("[data-alias-input]");
  const saveBtn = row?.querySelector("[data-alias-save]");
  const resetBtn = row?.querySelector("[data-alias-reset]");
  if (!row || !input || saveBtn.disabled) return;

  const raw = reset ? "" : input.value.trim();
  if (!raw && input.defaultValue && !await confirmAction("common.reset", "ui.confirmReset", row.querySelector(".tool").textContent)) return;
  if (raw.includes("@")) {
    showAliasesError(t("prefs.aliasesNoEmail"));
    input.focus();
    return;
  }
  if (raw.length > 32) {
    showAliasesError(t("prefs.aliasesTooLong"));
    input.focus();
    return;
  }

  showAliasesStatus(t("ui.saving"));
  input.readOnly = true;
  if (saveBtn) saveBtn.disabled = true;
  if (resetBtn) resetBtn.disabled = true;

  try {
    const updated = await saveAlias(key, raw);
    const acc = (updated.accounts || []).find(a => a.key === key);
    const label = acc?.name || acc?.defaultName || raw || key;
    renderAliasesList(updated, key);
    const next = byId("prefAliasesList").querySelector(`[data-alias-input="${CSS.escape(key)}"]`);
    if (byId("prefsDialog").open) (next?.closest("[hidden]") ? byId("aliasSearch") : next)?.focus({ preventScroll: true });
    showAliasesStatus(reset || !raw
      ? t("prefs.aliasesReset", { name: label })
      : t("prefs.aliasesSaved", { name: label }));
    // Refresca la instantánea en vivo para que tarjetas, cuentas y perfil muestren el nuevo nombre.
    hooks.load(true);
  } catch (error) {
    input.readOnly = false;
    if (saveBtn) saveBtn.disabled = false;
    if (resetBtn) resetBtn.disabled = !(lastAliasesData?.accounts?.find(a => a.key === key)?.customName);
    showAliasesError(error instanceof TypeError ? t("prefs.aliasesSaveError") : error.message);
  }
}

export function applySavedPrefs(saved, { onLanguageChanged } = {}) {
  if (!saved || typeof saved !== "object") return false;
  let redraw = false;
  if (!state.currencyChosen && SUPPORTED_CURRENCIES.includes(saved.currency) && saved.currency !== state.currency) {
    state.currency = saved.currency;
    redraw = true;
  }
  if (!state.periodChosen && ["7", "30", "90", "all"].includes(saved.period) && saved.period !== String(state.period)) {
    state.period = saved.period === "all" ? "all" : Number(saved.period);
    markButtons("days", state.period);
    redraw = true;
  }
  if (!state.waterChosen && ["total", "direct"].includes(saved.waterScope) && saved.waterScope !== state.waterScope) {
    state.waterScope = saved.waterScope;
    markButtons("water", state.waterScope);
    redraw = true;
  }
  if (["7", "30", "90", "365", "all"].includes(saved.profilePeriod) && !state.pfStoredLocally) {
    state.pfState.period = saved.profilePeriod;
    redraw = true;
  }
  if (!state.themeChosen && VALID_THEMES.includes(saved.theme) && saved.theme !== state.theme) {
    applyTheme(saved.theme, { persistLocal: true, redraw: false });
    redraw = true;
  }
  if (!state.langChosen && !hasLangQueryOverride() && VALID_LANGS.includes(saved.lang) && saved.lang !== getLangPref()) {
    applyLanguage(saved.lang, { persistLocal: true, redraw: false, onLanguageChanged });
    redraw = true;
  }
  if (typeof saved.notifyEnabled === "boolean") state.notifyEnabled = saved.notifyEnabled;
  if (typeof saved.notifyLowPercent === "number" && VALID_THRESHOLDS.includes(saved.notifyLowPercent)
      && saved.notifyLowPercent !== state.notifyLowPercent) {
    state.notifyLowPercent = saved.notifyLowPercent;
    redraw = true;  // las tarjetas ya pintadas siguen este umbral
  }
  if (typeof saved.notifyReset === "boolean") state.notifyReset = saved.notifyReset;
  if (typeof saved.notifySurplus === "boolean") state.notifySurplus = saved.notifySurplus;
  if (typeof saved.quietHoursEnabled === "boolean") state.quietHoursEnabled = saved.quietHoursEnabled;
  if (VALID_HOURS.includes(saved.quietHoursStart)) state.quietHoursStart = saved.quietHoursStart;
  if (VALID_HOURS.includes(saved.quietHoursEnd)) state.quietHoursEnd = saved.quietHoursEnd;
  let timersChanged = false;
  if (VALID_REFRESH.includes(saved.refreshInterval) && saved.refreshInterval !== state.refreshInterval) {
    state.refreshInterval = saved.refreshInterval;
    timersChanged = true;
  }
  if (typeof saved.batterySaver === "boolean" && saved.batterySaver !== state.batterySaver) {
    state.batterySaver = saved.batterySaver;
    timersChanged = true;
  }
  let fmtChanged = false;
  if (VALID_TIME_FORMATS.includes(saved.timeFormat) && saved.timeFormat !== state.timeFormat) {
    state.timeFormat = saved.timeFormat;
    fmtChanged = true;
  }
  if (VALID_WEEK_STARTS.includes(saved.weekStart) && saved.weekStart !== state.weekStart) {
    state.weekStart = saved.weekStart;
    fmtChanged = true;
  }
  if (VALID_DATE_FORMATS.includes(saved.dateFormat) && saved.dateFormat !== state.dateFormat) {
    state.dateFormat = saved.dateFormat;
    fmtChanged = true;
  }
  if (fmtChanged) {
    setDisplayFormats({ timeFormat: state.timeFormat, weekStart: state.weekStart, dateFormat: state.dateFormat });
    redraw = true;
  }
  if (saved.tileView === "compact" || saved.tileView === "detailed") {
    if (saved.tileView !== state.tileView) {
      state.tileView = saved.tileView;
      redraw = true;
    }
  }
  if (typeof saved.barDisplay === "string" && (["min", "tokens", "cost"].includes(saved.barDisplay) || saved.barDisplay.startsWith("tile:"))) {
    state.barDisplay = saved.barDisplay;
  }
  if (timersChanged && hooks.rescheduleTimers) hooks.rescheduleTimers();
  syncNotifyControls();
  syncGeneralControls();
  return redraw;
}

async function syncAutostartControl() {
  const row = byId("prefAutostartRow");
  const toggle = byId("prefAutostart");
  if (!row || !toggle) return;
  try {
    const info = await getAutostart();
    row.hidden = !info.supported;
    if (info.native && window.webkit?.messageHandlers?.chostoken) {
      window.webkit.messageHandlers.chostoken.postMessage("autostart:get");
    } else {
      toggle.checked = Boolean(info.enabled);
    }
  } catch {
    row.hidden = true;
  }
}

export function openPrefsDialog(opener) {
  populateHourSelects();
  markButtons("pref-theme", state.theme);
  markButtons("pref-lang", getLangPref());
  syncNotifyControls();
  syncGeneralControls();
  showChosDialog(byId("prefsDialog"), opener);
  byId("prefsDialog").scrollTop = 0;
  setActivePrefsTab("appearance");
  loadAliases();
  syncAutostartControl();
}

export function initPrefs({ onLanguageChanged } = {}) {
  populateHourSelects();
  state.timeFormat = getTimeFormat();
  state.weekStart = getWeekStart();
  state.dateFormat = getDateFormat();
  applyTheme(state.theme, { persistLocal: false, redraw: false });
  markButtons("pref-lang", getLangPref());
  syncNotifyControls();
  syncGeneralControls();

  // Puente nativo para sincronizar el estado de inicio automático en macOS (.app).
  window.setAutostartState = enabled => {
    const toggle = byId("prefAutostart");
    if (toggle) toggle.checked = Boolean(enabled);
    if (nativeAutostartWanted === null) return;
    notify(Boolean(enabled) === nativeAutostartWanted ? "prefs.autostartSaved" : "prefs.autostartError",
      Boolean(enabled) !== nativeAutostartWanted);
    nativeAutostartWanted = null;
  };

  // Resalta la pestaña activa de Preferencias al desplazarse por el diálogo.
  const prefsDialog = byId("prefsDialog");
  const jumpIds = ["appearance", "notifications", "dataSection", "streaming", "names"];
  let prefsScrollRaf = 0;
  // Tras pulsar una pestaña manda la pestaña pulsada hasta que el desplazamiento termina: antes el cálculo
  // por posición (umbral de 120 px frente a un margen de salto de 130 px) marcaba la sección anterior.
  let jumping = false, jumpSettle = 0;
  const releaseJump = delay => {
    clearTimeout(jumpSettle);
    jumpSettle = setTimeout(() => { jumping = false; }, delay);
  };
  const activeFromScroll = () => {
    // La sección activa es la última cuyo título ya pasó bajo la barra de pestañas (fija arriba).
    const edge = (prefsDialog.querySelector(".prefs-links")?.getBoundingClientRect().bottom ?? 0) + 16;
    let active = jumpIds[0];
    for (const id of jumpIds) {
      const sec = byId(id);
      if (sec && sec.getBoundingClientRect().top <= edge) active = id;
    }
    // Al final del todo, la última sección aunque sea corta y no llegue arriba.
    const last = byId(jumpIds.at(-1));
    if (prefsDialog.scrollTop + prefsDialog.clientHeight >= prefsDialog.scrollHeight - 4 &&
        last && last.getBoundingClientRect().top < prefsDialog.getBoundingClientRect().bottom) active = jumpIds.at(-1);
    return active;
  };
  prefsDialog?.addEventListener("scroll", () => {
    if (jumping) { releaseJump(160); return; }
    if (prefsScrollRaf) return;
    prefsScrollRaf = requestAnimationFrame(() => {
      prefsScrollRaf = 0;
      setActivePrefsTab(activeFromScroll());
    });
  }, { passive: true });

  // Si el tema es «Sistema», reacciona en vivo a cambios del SO.
  const media = window.matchMedia?.("(prefers-color-scheme: light)");
  if (media?.addEventListener) {
    media.addEventListener("change", () => {
      if (state.theme === "system") {
        clearPalette();
        clearRendered();
        hooks.render();
      }
    });
  }

  byId("prefsOpen")?.addEventListener("click", e => openPrefsDialog(e.currentTarget));

  byId("aliasSearch").addEventListener("input", filterAliases);
  byId("aliasesRetry").addEventListener("click", loadAliases);
  document.querySelectorAll("[data-jump]").forEach(button => button.addEventListener("click", () => {
    jumping = true;
    setActivePrefsTab(button.dataset.jump);
    const section = byId(button.dataset.jump);
    section.focus({ preventScroll: true });
    section.scrollIntoView({ block: "start" });
    releaseJump(400);  // si no hay nada que desplazar, se libera igual
  }));

  const overlayOpen = byId("prefOverlayOpen");
  const overlayDialog = byId("prefsOverlayDialog");
  let overlayFrame = byId("prefsOverlayFrame");
  const overlayRotate = byId("prefsOverlayRotate");
  const overlayNotice = byId("prefsOverlayNotice");
  let preset = null, generation = 0, request = Promise.resolve();
  let uiSearch = "";
  function showOverlayNotice(key) {
    overlayNotice.textContent = key ? t(key) : "";
    overlayNotice.hidden = !key;
  }
  function issueOverlay(action) {
    if (!preset || !overlayDialog.open) return;
    const job = ++generation, target = overlayFrame.contentWindow, chosen = preset;
    overlayRotate.disabled = true;
    showOverlayNotice("prefs.overlayLoading");
    // Una rotación ya solicitada siempre precede a la emisión del preset siguiente.
    request = request.then(async () => {
      if (action !== "rotate" && (job !== generation || !overlayDialog.open)) return;
      const response = await apiRequest("/api/overlay-obs/link", {
        method:"POST", headers:{"Content-Type":"application/json"}, cache:"no-store",
        body:JSON.stringify({action, tools:chosen.tools, metrics:chosen.metrics}),
      });
      if (!response.ok) throw new Error("overlay link");
      const {capability, portChanged} = await response.json();
      if (typeof capability !== "string" || !/^[0-9a-f]{64}$/.test(capability)) throw new Error("overlay capability");
      if (job !== generation || target !== overlayFrame.contentWindow || !overlayDialog.open) return;
      target.postMessage({type:"chostoken-obs-cap", ticket:chosen.ticket, capability}, location.origin);
      showOverlayNotice(action === "rotate" ? "prefs.overlayRotated" : portChanged ? "prefs.overlayPortChanged" : null);
    }).catch(() => {
      if (job === generation && overlayDialog.open) showOverlayNotice("prefs.overlayLinkError");
    }).finally(() => {
      if (job === generation) overlayRotate.disabled = false;
    });
  }
  window.addEventListener("message", event => {
    const m = event.data;
    if (!overlayDialog.open || event.source !== overlayFrame.contentWindow || event.origin !== location.origin ||
        !m || m.type !== "chostoken-obs-preset" || !Number.isSafeInteger(m.ticket) ||
        !Array.isArray(m.tools) || !Array.isArray(m.metrics) || !m.tools.length || m.tools.length > 3 ||
        m.metrics.length > 5 || !m.tools.every(t => ["claude","codex","antigravity"].includes(t)) ||
        !m.metrics.every(k => ["short","weekly","tokens","api","reset"].includes(k))) return;
    preset = {tools:m.tools, metrics:m.metrics, ticket:m.ticket};
    issueOverlay("ensure");
  });
  overlayOpen.addEventListener("click", () => {
    byId("prefsDialog").close();
    showChosDialog(overlayDialog, byId("prefsOpen"));
    const url = new URL("/overlay-obs" + uiSearch, location.origin);
    url.searchParams.set("integrado","1");
    url.searchParams.set("lang", getLang());
    // «interfaz» es el tema del configurador; tema y moneda de la fuente solo se proponen la primera vez.
    url.searchParams.set("interfaz", state.theme);
    if (!url.searchParams.has("moneda")) url.searchParams.set("moneda", state.currency);
    if (!url.searchParams.has("tema")) url.searchParams.set("tema", state.theme);
    overlayRotate.disabled = true;
    showOverlayNotice("prefs.overlayLoading");
    overlayFrame.src = url.href; // El frame solicita solo la clave de su selección.
  });
  overlayRotate.addEventListener("click", async () => {
    if (await confirmAction("prefs.overlayRotate", "ui.confirmRotate")) issueOverlay("rotate");
  });
  overlayDialog.addEventListener("close", () => {
    if (overlayDialog.open) return;
    generation++;
    preset = null;
    // Conservar solo ajustes visuales, nunca un fragmento/capacidad. Destruir JS y su espera.
    if (overlayFrame.contentWindow?.location?.pathname === "/overlay-obs") {
      const params = new URLSearchParams(overlayFrame.contentWindow.location.search);
      const saved = new URLSearchParams();
      for (const key of ["herramientas", "metricas", "modo", "segundos", "tema", "moneda", "escala", "compacto", "acento", "opacidad", "radio", "borde", "sinlogo"]) {
        if (params.has(key)) saved.set(key, params.get(key));
      }
      uiSearch = "?" + saved;
    }
    const blank = overlayFrame.cloneNode(false);
    blank.removeAttribute("src");
    overlayFrame.replaceWith(blank);
    overlayFrame = blank;
  });
  byId("prefsOverlayBack").addEventListener("click", () => {
    overlayDialog.close();
    openPrefsDialog(byId("prefsOpen"));
    overlayOpen.focus();
  });

  document.querySelectorAll("[data-pref-theme]").forEach(btn => {
    btn.addEventListener("click", () => {
      const value = btn.dataset.prefTheme;
      if (!VALID_THEMES.includes(value)) return;
      state.themeChosen = true;
      applyTheme(value, { persistLocal: true, redraw: true });
      savePref("theme", value);
    });
  });

  document.querySelectorAll("[data-pref-lang]").forEach(btn => {
    btn.addEventListener("click", () => {
      const value = btn.dataset.prefLang;
      if (!VALID_LANGS.includes(value)) return;
      state.langChosen = true;
      applyLanguage(value, { persistLocal: true, redraw: true, onLanguageChanged });
      savePref("lang", value);
    });
  });

  byId("prefNotifyEnabled")?.addEventListener("change", e => {
    state.notifyEnabled = Boolean(e.currentTarget.checked);
    syncNotifyControls();
    savePref("notifyEnabled", state.notifyEnabled);
  });

  byId("prefNotifyLowPercent")?.addEventListener("change", e => {
    const val = Number(e.currentTarget.value);
    if (!VALID_THRESHOLDS.includes(val)) return;
    state.notifyLowPercent = val;
    savePref("notifyLowPercent", val);
    hooks.render();  // los colores de aviso de las tarjetas siguen este umbral
  });

  byId("prefNotifyReset")?.addEventListener("change", e => {
    state.notifyReset = Boolean(e.currentTarget.checked);
    savePref("notifyReset", state.notifyReset);
  });

  byId("prefNotifySurplus")?.addEventListener("change", e => {
    state.notifySurplus = Boolean(e.currentTarget.checked);
    savePref("notifySurplus", state.notifySurplus);
  });

  byId("prefQuietEnabled")?.addEventListener("change", e => {
    state.quietHoursEnabled = Boolean(e.currentTarget.checked);
    syncNotifyControls();
    savePref("quietHoursEnabled", state.quietHoursEnabled);
  });
  byId("prefQuietStart")?.addEventListener("change", e => {
    const val = e.currentTarget.value;
    if (!VALID_HOURS.includes(val)) return;
    state.quietHoursStart = val;
    savePref("quietHoursStart", val);
  });
  byId("prefQuietEnd")?.addEventListener("change", e => {
    const val = e.currentTarget.value;
    if (!VALID_HOURS.includes(val)) return;
    state.quietHoursEnd = val;
    savePref("quietHoursEnd", val);
  });

  byId("prefCurrency")?.addEventListener("change", e => {
    const val = e.currentTarget.value;
    if (!SUPPORTED_CURRENCIES.includes(val)) return;
    state.currencyChosen = true;
    state.currency = val;
    try { localStorage.setItem("aiusage.currency", val); } catch { /* noop */ }
    savePref("currency", val);
    clearRendered();
    hooks.render();
  });

  const applyFormatPref = (key, value) => {
    state[key] = value;
    setDisplayFormats({ timeFormat: state.timeFormat, weekStart: state.weekStart, dateFormat: state.dateFormat });
    savePref(key, value);
    clearRendered();
    hooks.render();
  };
  byId("prefTimeFormat")?.addEventListener("change", e => applyFormatPref("timeFormat", e.currentTarget.value));
  byId("prefWeekStart")?.addEventListener("change", e => applyFormatPref("weekStart", e.currentTarget.value));
  byId("prefDateFormat")?.addEventListener("change", e => applyFormatPref("dateFormat", e.currentTarget.value));

  byId("prefRefreshInterval")?.addEventListener("change", e => {
    const val = e.currentTarget.value;
    if (!VALID_REFRESH.includes(val)) return;
    state.refreshInterval = val;
    savePref("refreshInterval", val);
    hooks.rescheduleTimers?.();
  });
  byId("prefBatterySaver")?.addEventListener("change", e => {
    state.batterySaver = Boolean(e.currentTarget.checked);
    savePref("batterySaver", state.batterySaver);
    hooks.rescheduleTimers?.();
  });
  byId("prefBarDisplay")?.addEventListener("change", e => {
    state.barDisplay = e.currentTarget.value;
    savePref("barDisplay", state.barDisplay);
  });
  byId("prefAutostart")?.addEventListener("change", async e => {
    const wanted = Boolean(e.currentTarget.checked);
    const input = e.currentTarget;
    if (window.webkit?.messageHandlers?.chostoken) {
      // El resultado llega por setAutostartState(): si macOS lo rechaza, no se anuncia «guardado».
      nativeAutostartWanted = wanted;
      window.webkit.messageHandlers.chostoken.postMessage("autostart:" + (wanted ? "on" : "off"));
      return;
    }
    try {
      const res = await setAutostart(wanted);
      input.checked = Boolean(res.enabled);
      notify("prefs.autostartSaved");
    } catch {
      input.checked = !wanted;
      notify("prefs.autostartError", true);
    }
  });

  // Exportación CSV/JSON y copia de seguridad
  const showDataStatus = (msg, isError = false) => {
    const ok = byId("prefDataStatus");
    const err = byId("prefDataError");
    if (ok) { ok.textContent = isError ? "" : msg; ok.hidden = isError || !msg; }
    if (err) { err.textContent = isError ? msg : ""; err.hidden = !isError || !msg; }
  };
  document.querySelectorAll("[data-export-kind]").forEach(btn => btn.addEventListener("click", async () => {
    const kind = btn.dataset.exportKind;
    const fmt = btn.dataset.exportFmt;
    showDataStatus("");
    btn.disabled = true;
    try {
      const { blob, filename } = await fetchExportBlob(kind, fmt, {
        currency: state.currency,
        waterScope: state.waterScope,
        ...exportRange(),
      });
      triggerDownload(blob, filename);
      showDataStatus(t("prefs.exportDone"));
    } catch (err) {
      showDataStatus(err?.message || t("prefs.exportError"), true);
    } finally {
      btn.disabled = false;
    }
  }));
  byId("prefBackupExport")?.addEventListener("click", async e => {
    const btn = e.currentTarget;
    showDataStatus("");
    btn.disabled = true;
    try {
      const { blob, filename } = await fetchBackupBlob();
      triggerDownload(blob, filename);
      showDataStatus(t("prefs.backupExported"));
    } catch (err) {
      showDataStatus(err?.message || t("prefs.exportError"), true);
    } finally {
      btn.disabled = false;
    }
  });
  byId("prefBackupImport")?.addEventListener("click", () => byId("prefBackupFile")?.click());
  byId("prefBackupFile")?.addEventListener("change", async e => {
    const file = e.currentTarget.files?.[0];
    e.currentTarget.value = "";
    if (!file) return;
    showDataStatus("");
    try {
      const text = await file.text();
      let parsed;
      try { parsed = JSON.parse(text); } catch { throw new Error(t("prefs.backupImportError")); }
      if (!await confirmAction("prefs.backupImport", "prefs.backupConfirm")) return;
      const res = await uploadBackup(parsed);
      showDataStatus(t("prefs.backupImported", {
        prefs: res?.imported?.prefs ?? 0,
        aliases: res?.imported?.aliases ?? 0,
      }));
      // Las preferencias importadas mandan sobre las elegidas en esta ventana: antes el panel seguía con
      // el tema, el idioma o la moneda anteriores hasta recargar, y el siguiente cambio las pisaba.
      Object.assign(state, { currencyChosen: false, periodChosen: false, waterChosen: false,
        themeChosen: false, langChosen: false, pfStoredLocally: false });
      applySavedPrefs(await getPrefs().catch(() => ({})), { onLanguageChanged });
      // El periodo de Perfil importado también debe quedar guardado: si no, al reabrir volvía el anterior.
      try { localStorage.setItem("chostoken.perfil", JSON.stringify({ ...state.pfState, range: state.pfCustomRange })); } catch { /* noop */ }
      clearRendered();
      hooks.render();
      hooks.load(true);
      loadAliases();
    } catch (err) {
      showDataStatus(err instanceof TypeError || !err?.message ? t("prefs.backupImportError") : err.message, true);
    }
  });

  // Integración rápida con Stream Deck (reutiliza clave read-only scoped de OBS)
  async function copyStreamDeckUrl(endpoint) {
    const tool = byId("sdTool")?.value || "";
    const win = byId("sdWindow")?.value || "short";
    const tools = tool ? [tool] : ["claude", "codex", "antigravity"];
    const metrics = [win];
    const link = (async () => {
      const response = await apiRequest("/api/overlay-obs/link", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        cache: "no-store",
        body: JSON.stringify({ action: "ensure", tools, metrics }),
      });
      if (!response.ok) throw new Error();
      const { capability } = await response.json();
      const url = new URL(endpoint, location.origin);
      url.searchParams.set("tools", tools.join(","));
      url.searchParams.set("metrics", metrics.join(","));
      if (tool) url.searchParams.set("tool", tool);
      url.searchParams.set("window", win);
      url.searchParams.set("key", capability);
      return url.href;
    })();
    try {
      // Como promesa: Safari solo deja escribir en el portapapeles dentro del propio clic, no tras la respuesta.
      if (window.ClipboardItem && navigator.clipboard?.write) {
        await navigator.clipboard.write([new ClipboardItem({
          "text/plain": link.then(href => new Blob([href], { type: "text/plain" })),
        })]);
      } else await navigator.clipboard.writeText(await link);
      notify("prefs.streamdeckCopied");
    } catch {
      notify(await link.then(() => "prefs.copyFailed", () => "prefs.overlayLinkError"), true);
    }
  }
  byId("sdCopyJson")?.addEventListener("click", () => copyStreamDeckUrl("/api/streamdeck/feed"));
  byId("sdCopySvg")?.addEventListener("click", () => copyStreamDeckUrl("/api/streamdeck/icon.svg"));

  const list = byId("prefAliasesList");
  list?.addEventListener("click", e => {
    const saveBtn = e.target.closest("[data-alias-save]");
    if (saveBtn) {
      handleAliasSubmit(saveBtn.dataset.aliasSave, false);
      return;
    }
    const resetBtn = e.target.closest("[data-alias-reset]");
    if (resetBtn && !resetBtn.disabled) {
      handleAliasSubmit(resetBtn.dataset.aliasReset, true);
    }
  });
  list?.addEventListener("keydown", e => {
    if (e.key !== "Enter") return;
    const input = e.target.closest("[data-alias-input]");
    if (!input) return;
    e.preventDefault();
    handleAliasSubmit(input.dataset.aliasInput, false);
  });
  list?.addEventListener("input", e => {
    const input = e.target.closest("[data-alias-input]");
    if (!input) return;
    if (input.value.includes("@")) showAliasesError(t("prefs.aliasesNoEmail"));
    else showAliasesError("");
  });
}
