// Vista rápida de la barra de menús: solo cuotas y reinicios, en una ventanita, con un botón para abrir el panel entero.
import { t, formatTime } from "./i18n.js";
import { state, hooks, rendered, byId, esc, updateText, colorOf, brandIcon, icon, localizeServerError } from "./state.js";
import { compactReset, forecastLine, formatQuota, remainingOf, slotLabel, sortProviders, tightestWindow, tone } from "./tiles.js";

const send = message => window.webkit?.messageHandlers?.chostoken?.postMessage(message);

function windowRow(w, brand) {
  const left = remainingOf(w), color = tone(left);
  return `<div class="mini-window">
    <span>${esc(slotLabel(w))}</span>
    <div class="mini-bar" aria-hidden="true"><i style="width:${left ?? 0}%;background:${color || brand}"></i></div>
    <b style="color:${color || "inherit"}">${formatQuota(left)}</b>
    <span class="mini-reset">${icon("clock")}${compactReset(w)}</span>
  </div>`;
}

function accountRow(p) {
  const windows = p.windows || [], brand = colorOf(p.name);
  const old = p.offline || p.stale;
  const lead = windows.length ? tightestWindow(windows) : null;
  const rows = lead ? [lead, ...windows.filter(w => w !== lead)].map(w => windowRow(w, brand)).join("") : "";
  return `<article class="mini-account${lead ? "" : " is-idle"}" style="--brand:${brand}">
    <h2>${brandIcon(p.name)}<span class="acct-mask">${esc(p.name)}</span>${old ? `<small>${esc(t("ui.cached"))}</small>` : ""}</h2>
    ${rows || `<p>${esc(localizeServerError(p.error) || t("tiles.noLimits"))}</p>`}
    ${old || !lead ? "" : forecastLine(windows)}
  </article>`;
}

// La ventanita mide lo que ocupa su contenido: la app solo acepta alturas razonables.
let lastHeight = 0;
function fit() {
  const height = Math.ceil(byId("miniView").scrollHeight);
  if (!state.mini || !height || height === lastHeight) return;
  lastHeight = height;
  send("vista-rapida:alto:" + height);
}

export function renderMini() {
  const hidden = new Set(state.data?.hiddenTiles || []);
  const shown = sortProviders(state.data?.providers || [])
    .filter(p => p.layout !== "app" && !hidden.has(p.key || p.name) && !hidden.has(p.name));
  const active = shown.filter(p => p.windows?.length), idle = shown.filter(p => !p.windows?.length);
  byId("miniList").innerHTML = [...active, ...idle].map(accountRow).join("") ||
    `<p class="muted">${esc(t(state.data ? "tiles.noneFound" : "common.loading"))}</p>`;
  fit();
}

export function renderMiniStatus(label, failed) {
  const time = state.data ? " · " + formatTime(new Date(state.data.refreshedAt)) : "";
  updateText(byId("miniStatus"), label + time);
  byId("miniStatus").classList.toggle("problem", failed);
  if (state.mini) fit();
}

export function setMiniView(on) {
  state.mini = Boolean(on);
  document.documentElement.classList.toggle("mini", state.mini);
  lastHeight = 0;
  rendered.clear();
  if (state.data) hooks.render(); else renderMini();
}

export function initMini() {
  byId("miniExpand").addEventListener("click", () => {
    send("vista-rapida:ampliar");
    setMiniView(false);
  });
  byId("miniRefresh").addEventListener("click", () => byId("refresh").click());
  window.setMiniView = setMiniView;
}
