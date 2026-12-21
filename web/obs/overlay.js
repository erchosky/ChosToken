import { duration, esc, icon } from "../js/state.js";
import { applyI18n, getLang, getLocale, t } from "../js/i18n.js";

const tools = {
  claude: { name: "Claude", tokens: 84200, apiUsd: 1.24, short: 62, weekly: 81, shortReset: 94, weeklyReset: 2840 },
  codex: { name: "Codex", tokens: 126400, apiUsd: 2.76, short: 77, weekly: 58, shortReset: 167, weeklyReset: 5260 },
  antigravity: { name: "Antigravity", tokens: 47800, apiUsd: 0.83, short: 88, weekly: 73, shortReset: 212 },
};
const defaultMetrics = ["short", "weekly", "tokens"];
const metrics = [...defaultMetrics, "api", "reset"];
const speeds = [5, 8, 12, 20];
const params = new URLSearchParams(location.search);
const obs = params.get("vista") === "obs";
const embedded = !obs && params.get("integrado") === "1";
const currency = params.get("moneda") === "USD" ? "USD" : "EUR";
const sampleRate = 0.92;
const startedAt = Date.now();
const $ = selector => document.querySelector(selector);
const number = new Intl.NumberFormat(getLocale(), { useGrouping: "always" });
const money = new Intl.NumberFormat(getLocale(), { style: "currency", currency });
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

function resetLabel(resetAt) {
  const remaining = resetAt - Date.now();
  return remaining > 0 ? t("obs.resets", { duration: duration(remaining) }) : "";
}

function quota(label, remaining, resetMinutes) {
  if (remaining === undefined) return "";
  const resetAt = Number.isFinite(resetMinutes) ? startedAt + resetMinutes * 60_000 : 0;
  const reset = visibleMetrics.includes("reset") && resetAt ? resetLabel(resetAt) : "";
  return `<div class="quota">
    <div class="quota-label"><span>${label}</span>${reset ? `<span class="quota-reset" data-reset-at="${resetAt}">${esc(reset)}</span>` : ""}<strong aria-label="${esc(t("obs.percentRemaining", { value: remaining }))}">${remaining} %</strong></div>
    <div class="quota-track" aria-hidden="true"><span style="--fill:${remaining}%"></span></div>
  </div>`;
}

function render(transition = false) {
  const previous = output.querySelector(".overlay-card:not(.is-leaving)");
  const creditFocused = previous?.contains(document.activeElement);
  const provider = selected[current];
  const data = tools[provider];
  const quotas = [
    visibleMetrics.includes("short") ? quota(t("obs.short"), data.short, data.shortReset) : "",
    visibleMetrics.includes("weekly") ? quota(t("obs.weekly"), data.weekly, data.weeklyReset) : "",
  ].join("");
  const tokens = visibleMetrics.includes("tokens")
    ? `<div class="overlay-count"><strong>${number.format(data.tokens)}</strong><span>${t("obs.tokensToday")}</span></div>`
    : "";
  const api = visibleMetrics.includes("api")
    ? `<div class="overlay-count"><strong>${money.format(data.apiUsd * (currency === "EUR" ? sampleRate : 1))}</strong><span>${t("obs.apiEstimate")}</span></div>`
    : "";
  output.innerHTML = `<article class="overlay-card" data-tool="${provider}" aria-label="${esc(t("obs.card", { name: data.name }))}">
    <div class="overlay-header">
      <div class="overlay-mark">${icon(provider)}</div>
      <div class="overlay-title"><strong>${data.name}</strong>${quotas ? `<small>${t("obs.remaining")}</small>` : ""}</div>
      ${tokens}${api}
    </div>
    ${quotas ? `<div class="quota-list">${quotas}</div>` : ""}
    ${!obs && !quotas && !tokens && !api ? `<p class="overlay-empty">${t("obs.empty")}</p>` : ""}
    <footer class="overlay-credit">
      <span>Powered by <strong>ChosToken</strong></span>
      <a href="https://github.com/erchosky/ChosToken" target="_blank" rel="noopener noreferrer">GitHub · erchosky/ChosToken</a>
    </footer>
  </article>`;
  if (transition && !reducedMotion.matches && previous) {
    const incoming = output.firstElementChild;
    incoming.classList.add("is-entering");
    previous.classList.remove("is-entering");
    previous.classList.add("is-leaving");
    previous.setAttribute("aria-hidden", "true");
    previous.inert = true;
    const removePrevious = () => previous.remove();
    previous.addEventListener("animationend", removePrevious, { once: true });
    previous.addEventListener("animationcancel", removePrevious, { once: true });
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
  if (renderOnly) url.searchParams.set("vista", "obs");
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
  openLink.href = sourceUrl(true);
  manualCopy.hidden = true;
  feedback.textContent = sourceSize;
  history.replaceState(null, "", sourceUrl(false));
  render();
  restart();
}

applyI18n(document);
$("#api-rate").textContent = currency === "EUR"
  ? t("obs.sampleRate", { rate: new Intl.NumberFormat(getLocale()).format(sampleRate) })
  : t("obs.sampleUsd");
setInterval(() => {
  for (const node of output.querySelectorAll("[data-reset-at]")) {
    const label = resetLabel(Number(node.dataset.resetAt));
    if (label) node.textContent = label;
    else node.remove();
  }
}, 60_000);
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
