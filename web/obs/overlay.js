import { duration, esc, icon } from "../js/state.js";
import { applyI18n, getLang, getLocale, t } from "../js/i18n.js";

const tools = {
  claude: { name: "Claude" },
  codex: { name: "Codex" },
  antigravity: { name: "Antigravity" },
};
const defaultMetrics = ["short", "weekly", "tokens"];
const metrics = [...defaultMetrics, "api", "reset"];
const speeds = [5, 8, 12, 20];
const params = new URLSearchParams(location.search);
const obs = params.get("vista") === "obs";
const embedded = !obs && params.get("integrado") === "1";
const currency = params.get("moneda") === "USD" ? "USD" : "EUR";
// Clave de solo lectura, distinta de la que usa el panel privado.
const fragment = location.hash.slice(1);
const capability = /^[0-9a-f]{64}$/.test(fragment) ? fragment : null;
const updateDelay = 1_000;
const maxRetry = 10_000;
let snapshot = null;
let revision = null;
let pollFailed = false;
let recover = false;
let revoked = false;
let closed = false;
let controller = null;
let pollTimer;
let applyTimer;
let retryDelay = 1_000;
let busyDelay = 2_000;
const lastTools = Object.create(null);
const $ = selector => document.querySelector(selector);
const number = new Intl.NumberFormat(getLocale(), { useGrouping: "always" });
const money = new Intl.NumberFormat(getLocale(), { style: "currency", currency });
const percentage = new Intl.NumberFormat(getLocale(), { style: "percent", maximumFractionDigits: 1 });
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const symbols = {
  pin: '<path d="M12 17v5M5 17h14v-2l-3-3V5h2V3H6v2h2v7l-3 3v2Z"/>',
  play: '<path d="m8 5 12 7-12 7Z"/>',
  external: '<path d="M13 5h6v6m0-6-9 9M9 5H5v14h14v-4"/>',
};
const symbol = name => symbols[name]
  ? `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${symbols[name]}</svg>`
  : icon(name);

function choices(key, allowed) {
  const configured = params.get(key);
  if (configured === null) return [...allowed];
  return allowed.filter(value => configured.split(",").includes(value));
}

let selected = choices("herramientas", Object.keys(tools));
if (!selected.length) selected = ["claude"];
let visibleMetrics = params.has("metricas") ? choices("metricas", metrics) : [...defaultMetrics];
let mode = params.get("modo") === "fijo" ? "fixed" : "rotation";
let speed = Number(params.get("segundos"));
if (!speeds.includes(speed)) speed = 12;
let rotationTools = selected;
if (mode === "fixed") selected = selected.slice(0, 1);
let current = 0;
let paused = false;
let timer;

const studioOutput = $("#preview-output");
const obsOutput = $("#obs-output");
const output = obs ? obsOutput : studioOutput;
const form = $("#settings");
const pauseButton = $("#preview-toggle");
const sequence = $("#sequence");
const openLink = $("#open-overlay");
const feedback = $("#feedback");
const manualCopy = $("#overlay-url");
const sourceSize = t("obs.sourceSize");

const presentNumber = value => typeof value === "number" && Number.isFinite(value) && value >= 0;
const presentQuota = value => presentNumber(value) && value <= 100;
const parsedTime = value => typeof value === "string" ? Date.parse(value) : NaN;
const hasStats = data => !!data && (
  presentNumber(data.tokens) || presentNumber(data.apiUsd) ||
  [data.short, data.weekly].some(q => presentQuota(q?.remaining) || Number.isFinite(parsedTime(q?.resetsAt)))
);

function getTool(provider) {
  const item = snapshot?.tools?.[provider];
  if (hasStats(item) && item.status !== "unavailable") {
    const resetOnly = visibleMetrics.includes("reset") &&
      !visibleMetrics.some(metric => metric === "short" || metric === "weekly");
    const pastReset = ["short", "weekly"].some(metric =>
      (resetOnly || visibleMetrics.includes(metric)) && parsedTime(item[metric]?.resetsAt) <= Date.now());
    return {
      data: item, rate: snapshot.usdEur,
      state: pollFailed || snapshot.status === "stale" || item.status === "stale" || pastReset ? "stale" : "ok",
    };
  }
  if (lastTools[provider]) return {...lastTools[provider], state: "stale"};
  if (!capability || revoked) return {state: "noLink"};
  if (pollFailed) return {state: "unreachable"};
  if (!snapshot || snapshot.status === "loading") return {state: "loading"};
  return {state: "unavailable"};
}

function resetLabel(resetAt) {
  if (!Number.isFinite(resetAt)) return t("obs.resetUnknown");
  const remaining = resetAt - Date.now();
  return remaining > 0 ? t("obs.resets", { duration: duration(remaining) }) : t("obs.resetPending");
}

function quota(label, raw, showPercent, showReset) {
  if (!showPercent && !showReset) return "";
  const remaining = raw?.remaining;
  const valid = presentQuota(remaining);
  const resetAt = parsedTime(raw?.resetsAt);
  const reset = showReset
    ? `<span class="quota-reset"${Number.isFinite(resetAt) ? ` data-reset-at="${resetAt}"` : ""}>${esc(resetLabel(resetAt))}</span>`
    : "";
  const value = showPercent
    ? `<strong aria-label="${esc(valid ? t("obs.percentRemaining", { value: number.format(remaining) }) : t("obs.valueUnknown"))}">${valid ? percentage.format(remaining / 100) : "—"}</strong>`
    : "";
  return `<div class="quota">
    <div class="quota-label"><span>${label}</span>${reset}${value}</div>
    ${showPercent ? `<div class="quota-track" aria-hidden="true"><span style="--fill:${valid ? remaining : 0}%"></span></div>` : ""}
  </div>`;
}

function render(transition = false) {
  const previous = output.querySelector(".overlay-card:not(.is-leaving)");
  const creditFocused = previous?.contains(document.activeElement);
  const provider = selected[current];
  const {name} = tools[provider];
  const {data, rate, state} = getTool(provider);
  const showShort = visibleMetrics.includes("short");
  const showWeekly = visibleMetrics.includes("weekly");
  const showReset = visibleMetrics.includes("reset");
  const resetOnly = showReset && !showShort && !showWeekly;
  const quotas = [
    quota(t("obs.short"), data?.short, showShort, showReset && (showShort || resetOnly)),
    quota(t("obs.weekly"), data?.weekly, showWeekly, showReset && (showWeekly || resetOnly)),
  ].join("");
  const tokens = visibleMetrics.includes("tokens")
    ? `<div class="overlay-count"><strong>${presentNumber(data?.tokens) ? number.format(data.tokens) : "—"}</strong><span>${t("obs.tokensToday")}</span></div>`
    : "";
  const exactZero = data?.apiUsd === 0 && !data.apiPartial;
  const realApi = exactZero ? 0
    : presentNumber(data?.apiUsd) && (currency === "USD" || (presentNumber(rate) && rate > 0))
      ? data.apiUsd * (currency === "EUR" ? rate : 1)
      : null;
  const api = visibleMetrics.includes("api")
    ? `<div class="overlay-count"><strong>${presentNumber(realApi) ? money.format(realApi) : "—"}</strong><span>${t(presentNumber(realApi) && data?.apiPartial ? "obs.apiPartial" : "obs.apiEstimate")}</span></div>`
    : "";
  const stateKeys = {
    loading: "obs.state.loading", noLink: "obs.state.noLink", stale: "obs.state.stale",
    unavailable: "obs.state.unavailable", unreachable: "obs.state.unreachable",
  };
  const stateText = stateKeys[state] ? t(stateKeys[state]) : "";
  output.innerHTML = `<article class="overlay-card" data-tool="${provider}" data-status="${state}" aria-label="${esc(t("obs.card", { name }))}">
    <div class="overlay-header">
      <div class="overlay-mark">${icon(provider)}</div>
      <div class="overlay-title"><strong>${esc(name)}</strong>${stateText ? `<small class="overlay-status">${esc(stateText)}</small>` : showShort || showWeekly ? `<small>${t("obs.remaining")}</small>` : ""}</div>
      ${tokens}${api}
    </div>
    ${quotas ? `<div class="quota-list">${quotas}</div>` : ""}
    ${!quotas && !tokens && !api ? `<p class="overlay-empty">${t("obs.empty")}</p>` : ""}
    <footer class="overlay-credit">
      <span>Powered by <strong>ChosToken</strong></span>
      <a href="https://github.com/erchosky/ChosToken" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">GitHub · erchosky/ChosToken</a>
    </footer>
  </article>`;
  if (transition && previous && previous.dataset.tool !== provider && !reducedMotion.matches) {
    const incoming = output.firstElementChild;
    incoming.classList.add("is-entering");
    previous.classList.remove("is-entering");
    previous.classList.add("is-leaving");
    previous.setAttribute("aria-hidden", "true");
    previous.inert = true;
    // Los eventos de filas y emblemas también burbujean; solo el relevo de
    // la propia tarjeta decide cuándo retirar la capa anterior.
    const retire = event => {
      if (event.target === previous && event.animationName === "obs-retire") previous.remove();
    };
    previous.addEventListener("animationend", retire);
    previous.addEventListener("animationcancel", retire);
    output.prepend(previous);
  }
  if (creditFocused) output.querySelector(".overlay-card:not(.is-leaving) .overlay-credit a").focus({ preventScroll: true });
  if (!obs) {
    sequence.innerHTML = selected.map(key =>
      `<span data-tool="${key}"${key === provider ? ' aria-current="true"' : ""}>${tools[key].name}</span>`).join("");
    pauseButton.hidden = mode === "fixed" || selected.length < 2;
    pauseButton.innerHTML = `${symbol(paused ? "play" : "pause")}${paused ? t("obs.resume") : t("obs.pause")}`;
    pauseButton.setAttribute("aria-label", paused ? t("obs.resumeRotation") : t("obs.pauseRotation"));
  }
}

function restart() {
  clearInterval(timer);
  if (mode === "rotation" && selected.length > 1 && !paused) {
    timer = setInterval(() => {
      current = (current + 1) % selected.length;
      render(true);
    }, speed * 1000);
  }
}

function sourceUrl(renderOnly) {
  const url = new URL(location.pathname, location.origin);
  if (renderOnly) {
    url.searchParams.set("vista", "obs");
    if (capability) url.hash = capability;
  }
  if (!renderOnly && embedded) url.searchParams.set("integrado", "1");
  if (renderOnly || params.has("lang")) url.searchParams.set("lang", getLang());
  url.searchParams.set("moneda", currency);
  url.searchParams.set("modo", mode === "fixed" ? "fijo" : "rotacion");
  url.searchParams.set("herramientas", selected.join(","));
  url.searchParams.set("metricas", visibleMetrics.join(","));
  url.searchParams.set("segundos", String(speed));
  return url;
}

function updateSettings() {
  for (const input of form.querySelectorAll('[name="tool"]')) {
    input.type = mode === "fixed" ? "radio" : "checkbox";
    input.checked = selected.includes(input.value);
  }
  for (const input of form.querySelectorAll('[name="metric"]')) input.checked = visibleMetrics.includes(input.value);
  $("#api-rate").hidden = !visibleMetrics.includes("api");
  form.elements.mode.value = mode;
  form.elements.speed.value = String(speed);
  $("#speed-row").hidden = mode === "fixed";
  const canCopy = capability && !revoked;
  openLink.hidden = embedded || !canCopy;
  if (canCopy) openLink.href = sourceUrl(true);
  $("#copy-overlay").disabled = !canCopy;
  manualCopy.hidden = true;
  feedback.textContent = canCopy ? sourceSize : t("obs.openInside");
  history.replaceState(null, "", sourceUrl(false));
  render(true);
  restart();
}

function applySnapshot(next) {
  snapshot = next;
  pollFailed = false;
  for (const key of Object.keys(tools)) {
    const item = next.tools[key];
    if (hasStats(item) && item.status !== "unavailable") lastTools[key] = {data: item, rate: next.usdEur};
    else if (next.status === "ok" || next.status === "unavailable") delete lastTools[key];
  }
  render();
}

function revoke() {
  // Una revocación explícita no debe dejar cifras anteriores visibles en el directo.
  revoked = true;
  clearTimeout(applyTimer);
  snapshot = null;
  for (const key of Object.keys(lastTools)) delete lastTools[key];
  $("#copy-overlay").disabled = true;
  openLink.hidden = true;
  openLink.removeAttribute("href");
  manualCopy.value = "";
  manualCopy.hidden = true;
  feedback.textContent = t("obs.openInside");
  render();
}

async function poll() {
  if (!capability || revoked || closed || controller) return;
  clearTimeout(pollTimer);
  const request = new AbortController();
  controller = request;
  const timeout = setTimeout(() => request.abort(), 32_000);
  const url = new URL("/api/overlay-obs/feed", location.origin);
  // Tras un corte pide la lectura actual, aunque su revisión no haya cambiado.
  if (revision !== null && !recover) url.searchParams.set("after", revision);
  let wait = 0;
  try {
    const response = await fetch(url, {
      headers: {"X-ChosToken-Overlay": capability},
      cache: "no-store",
      credentials: "omit",
      signal: request.signal,
    });
    if (closed) return;
    if (response.status === 401 || response.status === 403) {
      revoke();
      return;
    }
    if (response.status === 429) {
      // Si todas las esperas están ocupadas, volver a consultar sin monopolizar un hilo.
      if (!pollFailed) {
        pollFailed = true;
        render();
      }
      wait = busyDelay;
      busyDelay = Math.min(maxRetry, busyDelay * 2);
      return;
    }
    if (response.status === 204) {
      retryDelay = 1_000;
      busyDelay = 2_000;
      if (pollFailed) {
        pollFailed = false;
        render();
      }
      wait = 100;
      return;
    }
    if (!response.ok) throw new Error("overlay-feed");
    const next = await response.json();
    if (closed) return;
    if (!next || !["ok", "stale", "loading", "unavailable"].includes(next.status) ||
        typeof next.revision !== "string" || !next.revision || next.revision.length > 120 ||
        !next.tools || typeof next.tools !== "object" || Array.isArray(next.tools)) throw new Error("overlay-payload");
    retryDelay = 1_000;
    busyDelay = 2_000;
    recover = false;
    const updated = revision !== null && revision !== next.revision;
    revision = next.revision;
    clearTimeout(applyTimer);
    // El primer estado se pinta enseguida. Los datos nuevos dejan un segundo entre el panel y OBS.
    // Los estados de error o revocación no se retrasan, y la próxima espera ya puede recibirlos.
    if (updated && next.status === "ok") applyTimer = setTimeout(() => applySnapshot(next), updateDelay);
    else applySnapshot(next);
    if (!updated) wait = 100;
  } catch {
    if (closed) return;
    clearTimeout(applyTimer);
    pollFailed = true;
    recover = true;
    render();
    wait = retryDelay;
    retryDelay = Math.min(maxRetry, retryDelay * 2);
  } finally {
    clearTimeout(timeout);
    controller = null;
    if (!revoked && !closed) pollTimer = setTimeout(poll, wait);
  }
}

// Un cambio de preferencia antes del primer fotograma puede suprimir la
// animación sin emitir animationcancel. No dejar una segunda tarjeta en OBS.
reducedMotion.addEventListener("change", event => {
  if (event.matches) output.querySelectorAll(".is-leaving").forEach(card => card.remove());
});

applyI18n(document);
$("#api-rate").textContent = t("obs.apiExplanation");
const updateCountdowns = () => {
  const active = output.querySelector(".overlay-card:not(.is-leaving)");
  if (active && active.dataset.status !== getTool(selected[current]).state) render();
  for (const node of output.querySelectorAll("[data-reset-at]")) {
    const label = resetLabel(Number(node.dataset.resetAt));
    if (node.textContent !== label) node.textContent = label;
  }
};
setInterval(updateCountdowns, 15_000);
window.addEventListener("online", () => { retryDelay = 1_000; poll(); });
window.addEventListener("pagehide", () => {
  closed = true;
  clearTimeout(pollTimer);
  clearTimeout(applyTimer);
  controller?.abort();
});
window.addEventListener("pageshow", event => {
  if (!event.persisted) return;
  closed = false;
  revision = null;
  poll();
});
for (const option of form.elements.speed.options) {
  option.textContent = t("obs.seconds", { count: option.value });
}

if (obs) {
  document.body.dataset.view = "obs";
  $("#studio-header").hidden = true;
  $("#studio").hidden = true;
  obsOutput.hidden = false;
  render();
  restart();
} else {
  if (embedded) {
    document.body.dataset.view = "embedded";
    openLink.hidden = true;
  }
  document.querySelectorAll("[data-icon]").forEach(node => { node.outerHTML = symbol(node.dataset.icon); });
  form.addEventListener("submit", event => event.preventDefault());
  form.addEventListener("change", event => {
    const active = selected[current];
    if (event.target.name === "mode") {
      mode = event.target.value;
      if (mode === "fixed") {
        rotationTools = selected;
        selected = [active];
      } else {
        selected = rotationTools;
      }
    } else if (event.target.name === "tool") {
      const checked = [...form.querySelectorAll('[name="tool"]:checked')].map(input => input.value);
      if (!checked.length) {
        event.target.checked = true;
        feedback.textContent = t("obs.selectTool");
        return;
      }
      selected = checked;
      if (mode === "rotation") rotationTools = selected;
    } else if (event.target.name === "metric") {
      visibleMetrics = [...form.querySelectorAll('[name="metric"]:checked')].map(input => input.value);
    } else if (event.target.name === "speed") {
      speed = Number(event.target.value);
    }
    current = Math.max(0, selected.indexOf(active));
    updateSettings();
  });
  pauseButton.addEventListener("click", () => {
    paused = !paused;
    render();
    restart();
  });
  $("#copy-overlay").addEventListener("click", async () => {
    if (!capability || revoked) return;
    const url = sourceUrl(true).href;
    try {
      await navigator.clipboard.writeText(url);
      feedback.textContent = t("obs.copied");
    } catch {
      manualCopy.value = url;
      manualCopy.hidden = false;
      manualCopy.focus();
      manualCopy.select();
      feedback.textContent = t("obs.copyManual");
    }
  });
  updateSettings();
}
poll();
