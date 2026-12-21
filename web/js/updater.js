// Comprobación, descarga y aviso de actualizaciones (sin innerHTML en las notas de la release).
import { t, getLocale, formatShortDate } from "./i18n.js";
import { confirmAction } from "./feedback.js";
import { updateRequest } from "./api.js";
import { state, byId, updateText, showChosDialog, engineMessage } from "./state.js";

const updateBridge = () => window.webkit?.messageHandlers?.chostoken
  ? m => window.webkit.messageHandlers.chostoken.postMessage(m)
  : window.chrome?.webview ? m => window.chrome.webview.postMessage(m) : null;

const updateCheckInterval = 30 * 60 * 1000;
let updateState = null;
let updateTimer = null;
let updateSearch = null;
let updateCheckTimer = null;
let nextAutoCheckAt = 0;

const updateMB = n => (n / 1048576).toLocaleString(getLocale(), { maximumFractionDigits: 1 }) + " MB";
const updateName = (version, revision) => "v" + version + (revision && revision !== "local" ? " · " + revision : "");

// Notas de la release (Markdown de GitHub). Se pintan con nodos y textContent, nunca con innerHTML.
export function renderUpdateNotes(box, markdown) {
  box.replaceChildren();
  const lines = String(markdown || "").replace(/\r\n?/g, "\n").split("\n");
  const cut = lines.findIndex(l => /^\s*(#{1,6}\s*)?descargas\s*:?\s*$/i.test(l));
  const inline = (parent, text) => {
    text = text.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1").replace(/<[^>]*>/g, "");
    for (const part of text.split(/(\*\*[^*]+\*\*|`[^`]+`)/)) {
      if (!part) continue;
      const tag = part.startsWith("**") && part.endsWith("**") && part.length > 4 ? "b"
        : part.startsWith("`") && part.endsWith("`") && part.length > 2 ? "code" : null;
      if (!tag) { parent.append(part.replace(/\*\*|__/g, "")); continue; }
      const el = document.createElement(tag);
      el.textContent = tag === "b" ? part.slice(2, -2) : part.slice(1, -1);
      parent.append(el);
    }
  };
  let list = null, para = null, quote = null;
  const close = () => { list = para = quote = null; };
  for (const raw of cut < 0 ? lines : lines.slice(0, cut)) {
    const line = raw.trim();
    if (!line || /^(-{3,}|\*{3,}|_{3,})$/.test(line)) { close(); continue; }
    const heading = line.match(/^#{1,6}\s+(.+?)\s*#*$/);
    const item = line.match(/^(?:[-*•]|\d+[.)])\s+(.+)$/);
    const cite = line.match(/^>\s?(.*)$/);
    if (heading || (!list && !para && !quote && line.length <= 40 && line.endsWith(":") && !item)) {
      close();
      const h = document.createElement("h3");
      inline(h, heading ? heading[1] : line.slice(0, -1));
      box.append(h);
    } else if (item) {
      if (!list) { close(); list = box.appendChild(document.createElement("ul")); }
      const li = list.appendChild(document.createElement("li"));
      const label = item[1].match(/^([^:*`]{1,32}):\s+(.+)$/);
      if (label) {
        li.appendChild(document.createElement("b")).textContent = label[1] + ":";
        li.append(" ");
        inline(li, label[2]);
      } else inline(li, item[1]);
    } else if (cite) {
      if (!quote) { close(); quote = box.appendChild(document.createElement("p")); quote.className = "note-callout"; }
      else quote.append(" ");
      inline(quote, cite[1]);
    } else if (list && /^\s{2,}/.test(raw)) {
      list.lastElementChild.append(" ");
      inline(list.lastElementChild, line);
    } else {
      if (!para) { close(); para = box.appendChild(document.createElement("p")); }
      else para.append(" ");
      inline(para, line);
    }
  }
  return box.childElementCount > 0;
}

export function renderUpdate(s = updateState) {
  if (!s) return;
  updateState = s;
  renderStrip();
  const updateDialog = byId("updateDialog");
  const latest = s.latest, staged = s.staged;
  const target = staged || latest;
  byId("versionLabel").textContent = "ChosToken " + updateName(s.current.version, s.current.revision);
  const led = byId("updateLed"), mode = s.available ? "nueva" : s.latest ? "aldia" : null;
  led.hidden = !mode;
  led.className = "update-led" + (mode ? " " + mode : "");
  byId("updateOpenText").textContent = s.state === "ready" ? t("update.readyOpen")
    : mode === "nueva" ? t("update.availableOpen") : t("update.check");
  byId("updateOpen").title = mode === "aldia" ? t("update.upToDateTitle") : "";
  const text = byId("updateText"), action = byId("updateAction"), hint = byId("updateHint"), notes = byId("updateNotes");
  const progress = byId("updateProgress"), check = byId("updateCheck"), page = byId("updatePage");
  const busy = ["checking", "downloading", "verifying"].includes(s.state);
  const notice = updateDialog.hasAttribute("data-notice") && s.state === "idle" && s.available && latest;
  updateDialog.toggleAttribute("data-notice", Boolean(notice));
  byId("updateHeading").textContent = notice ? t("update.newVersionTitle") : t("update.title");
  byId("updateLater").hidden = !notice;
  check.hidden = Boolean(notice);
  const bridge = updateBridge();
  const release = byId("updateRelease");
  action.hidden = true; hint.hidden = true; progress.hidden = true; release.hidden = true;
  check.disabled = busy;
  check.textContent = latest ? t("update.checkAgain") : t("update.check");
  page.hidden = !(latest && s.available && !bridge);
  if (latest) page.href = latest.url;
  notes.hidden = !(latest && s.available && latest.notes && s.state !== "ready" && renderUpdateNotes(notes, latest.notes));
  // En el diálogo, solo la versión: el commit ya está en el pie («ChosToken v1.5.2 · 4b7ce69»).
  const installed = t("update.installed", { version: s.current.version });
  if (s.state === "checking") text.textContent = t("update.checking");
  else if (s.state === "downloading") {
    text.textContent = t("update.downloading", { version: target.version || target.tag, received: updateMB(s.received), total: updateMB(s.total) });
    progress.hidden = false; progress.value = s.total ? s.received / s.total : 0;
  } else if (s.state === "verifying") {
    text.textContent = t("update.verifying");
    progress.hidden = false; progress.removeAttribute("value");
  } else if (s.state === "ready") {
    text.textContent = t("update.ready", { version: target.version || target.tag });
    if (bridge) {
      action.hidden = false; action.disabled = false;
      action.textContent = t("update.restartInstall");
      hint.hidden = false;
      hint.textContent = t("update.restartHint");
    } else {
      hint.hidden = false;
      hint.textContent = t("update.menuHint");
    }
  } else if (s.state === "error") {
    text.textContent = engineMessage(s.message, "update.error");
  } else if (!latest) {
    text.textContent = installed + " " + t("update.promptCheck");
  } else if (!s.available) {
    text.textContent = installed + " " + t("update.isLatest");
  } else {
    // Ficha limpia: versión y estado; debajo fecha (con el formato de Preferencias) y la versión instalada.
    // Sin etiqueta ni commit: el título de la release y su código ya están en GitHub.
    const published = new Date(latest.publishedAt || "");
    const date = Number.isFinite(published.getTime())
      ? formatShortDate([published.getFullYear(), String(published.getMonth() + 1).padStart(2, "0"),
        String(published.getDate()).padStart(2, "0")].join("-")) : "";
    const installedVersion = s.current.version;
    text.textContent = "";
    release.hidden = false;
    byId("updateReleaseName").textContent = t("update.releaseName", { version: latest.version || latest.tag });
    byId("updateReleaseMeta").textContent = date
      ? t("update.releaseMeta", { date, installed: installedVersion })
      : t("update.releaseMetaNoDate", { installed: installedVersion });
    if (s.canInstall) {
      action.hidden = false; action.disabled = false;
      action.textContent = t("update.download");
    } else {
      hint.hidden = false;
      hint.textContent = !s.kind ? t("update.gitHint") : t("update.noAssetHint");
      page.hidden = false;
    }
  }
  clearTimeout(updateTimer);
  if (busy) {
    let retries = 0;
    const poll = () => {
      updateRequest().then(next => {
        retries = 0;
        renderUpdate(next);
      }).catch(() => {
        if (++retries >= 5) updateFailed();
        else updateTimer = setTimeout(poll, 1200);
      });
    };
    updateTimer = setTimeout(poll, 600);
  }
}

function updateFailed() {
  clearTimeout(updateTimer);
  byId("updateText").textContent = t("update.engineError");
  byId("updateCheck").disabled = false;
  byId("updateAction").disabled = false;
}

function searchUpdate() {
  if (!updateSearch) {
    updateSearch = updateRequest("buscar").finally(() => { updateSearch = null; });
  }
  return updateSearch;
}

// Franja discreta sobre el contenido: avisa sin tapar las cuotas. «Más tarde» la cierra para esa versión.
const DISMISSED_KEY = "chostoken.updateDismissed";
let dismissed = "";
try { dismissed = localStorage.getItem(DISMISSED_KEY) || ""; } catch { /* Solo para esta ventana. */ }

const stripId = s => s?.state === "ready" ? "ready:" + (s.staged?.tag || s.staged?.version || "")
  : s?.state === "idle" && s.available && s.latest ? s.latest.tag : "";

function renderStrip() {
  const id = stripId(updateState);
  const strip = byId("updateStrip");
  strip.hidden = !id || id === dismissed;
  if (strip.hidden) return;
  const ready = updateState.state === "ready";
  const target = ready ? updateState.staged || updateState.latest : updateState.latest;
  const version = target?.version || target?.tag || "";
  updateText(byId("updateStripText"), t(ready ? "update.ready" : "update.stripText", { version }));
  updateText(byId("updateStripOpen"), t(ready ? "update.restartInstall" : "update.stripOpen"));
}

function dismissStrip() {
  dismissed = stripId(updateState) || dismissed;
  try { localStorage.setItem(DISMISSED_KEY, dismissed); } catch { /* Solo para esta ventana. */ }
  renderStrip();
}

async function checkUpdateAutomatically() {
  try {
    if (!updateState) renderUpdate(await updateRequest());
    if (!state.panelActive || ["downloading", "verifying", "ready"].includes(updateState.state)) return;
    const status = await updateRequest("auto");
    if (byId("updateDialog").open) return;
    renderUpdate(status);
  } catch { /* La comprobación automática se reintentará mientras se use el panel. */ }
}

export function scheduleUpdateCheck() {
  if (!state.panelActive) return;
  const time = Date.now();
  if (time >= nextAutoCheckAt) {
    nextAutoCheckAt = time + updateCheckInterval;
    checkUpdateAutomatically();
  }
  updateCheckTimer = setTimeout(scheduleUpdateCheck, nextAutoCheckAt - time);
}

export function clearUpdateCheckTimer() {
  clearTimeout(updateCheckTimer);
}

function checkUpdateManually() {
  byId("updateCheck").disabled = true;
  byId("updateText").textContent = t("update.checking");
  searchUpdate().then(renderUpdate).catch(updateFailed);
}

export function initUpdater() {
  const updateDialog = byId("updateDialog");
  byId("updateLater").addEventListener("click", () => { dismissStrip(); updateDialog.close(); });
  byId("updateStripClose").addEventListener("click", () => {
    dismissStrip();
    byId("updateOpen").focus({ preventScroll: true });
  });
  byId("updateStripOpen").addEventListener("click", e => {
    updateDialog.setAttribute("data-notice", "");
    renderUpdate(updateState);
    showChosDialog(updateDialog, e.currentTarget);
  });
  updateDialog.addEventListener("close", () => updateDialog.removeAttribute("data-notice"));
  byId("updateOpen").addEventListener("click", e => {
    showChosDialog(updateDialog, e.currentTarget);
    if (updateState && ["downloading", "verifying", "ready"].includes(updateState.state)) renderUpdate(updateState);
    else checkUpdateManually();
  });
  byId("updateCheck").addEventListener("click", checkUpdateManually);
  byId("updateAction").addEventListener("click", async () => {
    const action = byId("updateAction");
    if (updateState?.state === "ready") {
      const ready = updateState;
      if (!await confirmAction("update.restartInstall", "ui.confirmInstall") || ready !== updateState) return;
      const bridge = updateBridge();
      if (bridge) {
        action.disabled = true;
        byId("updateText").textContent = t("update.closing");
        bridge("instalar-actualizacion");
      }
      return;
    }
    action.disabled = true;
    updateRequest("descargar").then(renderUpdate).catch(updateFailed);
  });
}
