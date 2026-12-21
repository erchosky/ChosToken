// Diálogo de Preferencias: tema (sistema/oscuro/claro), idioma en vivo, notificaciones y alias de cuentas.
import {
  t,
  getLang,
  getLangPref,
  hasLangQueryOverride,
  setLang,
  applyI18n,
} from "./i18n.js";
import { apiRequest, savePref, getAliases, saveAlias } from "./api.js";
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
} from "./state.js";

const VALID_THEMES = ["system", "dark", "light"];
const VALID_LANGS = ["auto", "es", "en"];
const VALID_THRESHOLDS = [5, 10, 15, 20, 25, 30];

let lastAliasesData = null;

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
  if (toggle) toggle.checked = enabled;
  if (select) {
    select.value = String(state.notifyLowPercent);
    select.disabled = !enabled;
  }
  if (resetToggle) {
    resetToggle.checked = Boolean(state.notifyReset);
    resetToggle.disabled = !enabled;
  }
  document.querySelectorAll(".prefs-sub").forEach(el => el.classList.toggle("is-disabled", !enabled));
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

function renderAliasesList(payload) {
  lastAliasesData = payload;
  const list = byId("prefAliasesList");
  if (!list) return;
  const accounts = Array.isArray(payload?.accounts) ? payload.accounts : [];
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
}

async function loadAliases() {
  const list = byId("prefAliasesList");
  if (!list) return;
  showAliasesError("");
  showAliasesStatus("");
  list.innerHTML = `<p class="muted">${esc(t("prefs.aliasesLoading"))}</p>`;
  try {
    const payload = await getAliases();
    renderAliasesList(payload);
  } catch (error) {
    list.innerHTML = "";
    showAliasesError(error?.message || t("prefs.aliasesLoadError"));
  }
}

async function handleAliasSubmit(key, reset = false) {
  const row = byId("prefAliasesList")?.querySelector(`.pref-alias-row[data-alias-key="${CSS.escape(key)}"]`);
  const input = row?.querySelector("[data-alias-input]");
  const saveBtn = row?.querySelector("[data-alias-save]");
  const resetBtn = row?.querySelector("[data-alias-reset]");
  if (!row || !input) return;

  const raw = reset ? "" : input.value.trim();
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

  showAliasesError("");
  showAliasesStatus("");
  if (saveBtn) saveBtn.disabled = true;
  if (resetBtn) resetBtn.disabled = true;

  try {
    const updated = await saveAlias(key, raw);
    const acc = (updated.accounts || []).find(a => a.key === key);
    const label = acc?.name || acc?.defaultName || raw || key;
    renderAliasesList(updated);
    showAliasesStatus(reset || !raw
      ? t("prefs.aliasesReset", { name: label })
      : t("prefs.aliasesSaved", { name: label }));
    // Refresca la instantánea en vivo para que tarjetas, cuentas y perfil muestren el nuevo nombre.
    hooks.load(true);
  } catch (error) {
    if (saveBtn) saveBtn.disabled = false;
    if (resetBtn) resetBtn.disabled = !(lastAliasesData?.accounts?.find(a => a.key === key)?.customName);
    showAliasesError(error?.message || t("prefs.aliasesSaveError"));
  }
}

export function applySavedPrefs(saved, { onLanguageChanged } = {}) {
  if (!saved || typeof saved !== "object") return false;
  let redraw = false;
  if (!state.currencyChosen && ["USD", "EUR"].includes(saved.currency) && saved.currency !== state.currency) {
    state.currency = saved.currency;
    markButtons("currency", state.currency);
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
  if (typeof saved.notifyLowPercent === "number" && VALID_THRESHOLDS.includes(saved.notifyLowPercent)) {
    state.notifyLowPercent = saved.notifyLowPercent;
  }
  if (typeof saved.notifyReset === "boolean") state.notifyReset = saved.notifyReset;
  syncNotifyControls();
  return redraw;
}

export function openPrefsDialog(opener) {
  markButtons("pref-theme", state.theme);
  markButtons("pref-lang", getLangPref());
  syncNotifyControls();
  showChosDialog(byId("prefsDialog"), opener);
  loadAliases();
}

export function initPrefs({ onLanguageChanged } = {}) {
  // Sincroniza estado inicial de controles de tema, idioma y notificaciones.
  applyTheme(state.theme, { persistLocal: false, redraw: false });
  markButtons("pref-lang", getLangPref());
  syncNotifyControls();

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
    url.searchParams.set("moneda", state.currency);
    overlayRotate.disabled = true;
    showOverlayNotice("prefs.overlayLoading");
    overlayFrame.src = url.href; // El frame solicita solo la clave de su selección.
  });
  overlayRotate.addEventListener("click", () => issueOverlay("rotate"));
  overlayDialog.addEventListener("close", () => {
    if (overlayDialog.open) return;
    generation++;
    preset = null;
    // Conservar solo ajustes visuales, nunca un fragmento/capacidad. Destruir JS y su espera.
    const params = new URLSearchParams(overlayFrame.contentWindow?.location.search);
    const saved = new URLSearchParams();
    for (const key of ["herramientas","metricas","modo","segundos"]) {
      if (params.has(key)) saved.set(key, params.get(key));
    }
    uiSearch = "?" + saved;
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
      savePref("theme", value).catch(() => {});
    });
  });

  document.querySelectorAll("[data-pref-lang]").forEach(btn => {
    btn.addEventListener("click", () => {
      const value = btn.dataset.prefLang;
      if (!VALID_LANGS.includes(value)) return;
      state.langChosen = true;
      applyLanguage(value, { persistLocal: true, redraw: true, onLanguageChanged });
      savePref("lang", value).catch(() => {});
    });
  });

  byId("prefNotifyEnabled")?.addEventListener("change", e => {
    state.notifyEnabled = Boolean(e.currentTarget.checked);
    syncNotifyControls();
    savePref("notifyEnabled", state.notifyEnabled).catch(() => {});
  });

  byId("prefNotifyLowPercent")?.addEventListener("change", e => {
    const val = Number(e.currentTarget.value);
    if (!VALID_THRESHOLDS.includes(val)) return;
    state.notifyLowPercent = val;
    savePref("notifyLowPercent", val).catch(() => {});
  });

  byId("prefNotifyReset")?.addEventListener("change", e => {
    state.notifyReset = Boolean(e.currentTarget.checked);
    savePref("notifyReset", state.notifyReset).catch(() => {});
  });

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
