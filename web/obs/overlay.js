import { duration, esc, icon } from "../js/presentation.js";
import { applyI18n, getLang, getLocale, t } from "./strings.js";

const tools = {
  claude: { name: "Claude" },
  codex: { name: "Codex" },
  antigravity: { name: "Antigravity" },
};
const defaultMetrics = ["short", "weekly", "tokens"];
const metrics = [...defaultMetrics, "api", "reset", "model", "limit"];
const speeds = [5, 8, 12, 20];
const validCurrencies = ["EUR", "USD", "GBP", "MXN", "BRL", "CAD", "CHF", "AUD", "JPY", "ARS", "COP", "CLP"];
const validThemes = ["dark", "light", "transparent"];
const validScales = ["sm", "md", "lg"];
const params = new URLSearchParams(location.search);
const obs = params.get("vista") === "obs";
const embedded = !obs && params.get("integrado") === "1";
if (!obs) {
  const uiTheme = embedded ? params.get("interfaz") || params.get("tema") : "";
  const system = window.matchMedia?.("(prefers-color-scheme: light)");
  const paint = () => { document.documentElement.dataset.scheme = system?.matches ? "light" : "dark"; };
  if (uiTheme === "light" || uiTheme === "dark") document.documentElement.dataset.scheme = uiTheme;
  else { paint(); system?.addEventListener?.("change", paint); }
}
let currency = validCurrencies.includes(params.get("moneda")) ? params.get("moneda") : "EUR";
let obsTheme = validThemes.includes(params.get("tema")) ? params.get("tema") : "dark";
let obsScale = validScales.includes(params.get("escala")) ? params.get("escala") : "md";
let obsCompact = params.get("compacto") === "1";
const rawAccent = params.get("acento") || "";
let obsAccent = /^#[0-9a-fA-F]{6}$/.test(rawAccent) ? rawAccent : "";
const rawOpacity = params.has("opacidad") ? Number(params.get("opacidad")) : 95;
let obsOpacity = Number.isFinite(rawOpacity) ? Math.max(0, Math.min(100, Math.round(rawOpacity))) : 95;
const rawRadius = params.has("radio") ? Number(params.get("radio")) : 12;
let obsRadius = Number.isFinite(rawRadius) ? Math.max(0, Math.min(24, Math.round(rawRadius))) : 12;
let obsBorder = params.get("borde") !== "0";
let obsHideLogo = params.get("sinlogo") === "1";
// Clave de solo lectura, distinta de la que usa el panel privado.
const fragment = location.hash.slice(1);
let capability = /^[0-9a-f]{64}$/.test(fragment) ? fragment : null;
const updateDelay = 1_000;
const maxRetry = 10_000;
let snapshot = null;
let revision = null;
let pollFailed = false;
let recover = false;
let revoked = false;
let closed = false;
let sourceVisible = true;
let pausedByPage = false;
let lifecycle = 0;
let countdown;
let viewSignature = null;
let layoutSignature = null;
let controlsSignature = null;
let presetTicket = 0;
let presetKey = "";
let controller = null;
let pollTimer;
let applyTimer;
let retryDelay = 1_000;
let busyDelay = 2_000;
const lastTools = Object.create(null);
const $ = selector => document.querySelector(selector);
const number = new Intl.NumberFormat(getLocale(), { useGrouping: "always" });
let money = new Intl.NumberFormat(getLocale(), { style: "currency", currency });
const rebuildMoney = () => {
  money = new Intl.NumberFormat(getLocale(), { style: "currency", currency, maximumFractionDigits: ["JPY", "COP", "CLP"].includes(currency) ? 0 : 2 });
};
rebuildMoney();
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
let visibleMetrics = params.has("metricas") ? choices("metricas", metrics)
  : obs ? [...defaultMetrics] : [...defaultMetrics, "model", "limit"];
const rawMode = params.get("modo");
let mode = rawMode === "fijo" ? "fixed" : rawMode === "fila" ? "row" : "rotation";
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
const pauseExample = $("#pause-example");
const manualCopy = $("#overlay-url");

const presentNumber = value => typeof value === "number" && Number.isFinite(value) && value >= 0;
const presentQuota = value => presentNumber(value) && value <= 100;
const parsedTime = value => typeof value === "string" ? Date.parse(value) : NaN;
const hasStats = data => !!data && (
  typeof data.model === "string" || typeof data.limit?.reached === "boolean" ||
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
  if (issuingPreset && !revoked) return {state: "loading"};
  if (!capability || revoked) return {state: "noLink"};
  if (pollFailed) return {state: "unreachable"};
  if (!snapshot || snapshot.status === "loading") return {state: "loading"};
  return {state: "unavailable"};
}

// ---- Pausa por límite. La hora de vuelta llega con los datos y la cuenta atrás sigue el reloj de esta fuente, así que
// no necesita más consultas. Al cumplirse, la tarjeta espera la siguiente lectura en vez de enseñar un 0 % ya vencido.
const BACK_WAIT = 5 * 60_000;
let examplePause = 0;

function pauseOf(data) {
  if (!visibleMetrics.includes("limit")) return null;
  if (examplePause) return { phase: "example", window: "short", until: examplePause };
  if (data?.limit?.reached !== true) return null;
  const until = parsedTime(data.limit.resetsAt), window = data.limit.window === "weekly" ? "weekly" : "short";
  if (!Number.isFinite(until)) return { phase: "unknown", window, until: null };
  if (until > Date.now()) return { phase: "waiting", window, until };
  return Date.now() - until < BACK_WAIT ? { phase: "back", window, until: null } : null;
}

function clockLabel(until) {
  const seconds = Math.max(0, Math.ceil((until - Date.now()) / 1000));
  const two = value => String(value).padStart(2, "0");
  const days = Math.floor(seconds / 86400), hours = Math.floor(seconds % 86400 / 3600);
  const rest = `${two(Math.floor(seconds % 3600 / 60))}:${two(seconds % 60)}`;
  if (days) return t("obs.pauseDays", { days, clock: `${two(hours)}:${rest}` });
  return hours ? `${hours}:${rest}` : rest;
}

let ticker = null;
function tick() {
  const clocks = output.querySelectorAll("[data-until]");
  if (!clocks.length) { clearInterval(ticker); ticker = null; return; }
  let done = false;
  for (const node of clocks) {
    const until = Number(node.dataset.until), label = clockLabel(until);
    if (node.textContent !== label) node.textContent = label;
    done ||= until <= Date.now();
  }
  if (done) {
    examplePause = examplePause > Date.now() ? examplePause : 0;
    render();
  }
}
function startTicker() {
  if (!ticker && output.querySelector("[data-until]")) ticker = setInterval(tick, 1_000);
}

const modelTag = model => visibleMetrics.includes("model")
  ? `<span class="overlay-model"${model ? "" : " hidden"}>${esc(model || "")}</span>` : "";

function resetLabel(resetAt) {
  if (!Number.isFinite(resetAt)) return t("obs.resetUnknown");
  const remaining = resetAt - Date.now();
  return remaining > 0 ? t("obs.resets", { duration: duration(remaining) }) : t("obs.resetPending");
}

function lowThreshold() {
  const lp = snapshot?.lowPercent;
  return typeof lp === "number" && Number.isFinite(lp) && lp >= 5 && lp <= 50 ? lp : 20;
}

function quotaTone(remaining) {
  if (!presentQuota(remaining)) return "";
  const low = lowThreshold();
  if (remaining <= Math.max(5, low / 2)) return "critical";
  if (remaining <= low) return "warn";
  return "";
}

function currencyMultiplier(rate, fxRates) {
  if (currency === "USD") return 1;
  if (fxRates && presentNumber(fxRates[currency]) && fxRates[currency] > 0) return fxRates[currency];
  if (currency === "EUR" && presentNumber(rate) && rate > 0) return rate;
  return null;
}

function cardStyleVars() {
  const parts = [
    `--obs-opacity:${obsTheme === "transparent" ? 0 : (obsOpacity / 100)}`,
    `--obs-radius:${obsRadius}px`,
  ];
  if (obsAccent) parts.push(`--obs-accent:${obsAccent}`);
  return parts.join(";");
}

function quota(key, label, raw, showPercent, showReset) {
  if (!showPercent && !showReset) return "";
  const remaining = raw?.remaining;
  const valid = presentQuota(remaining);
  const tone = quotaTone(remaining);
  const resetAt = parsedTime(raw?.resetsAt);
  const reset = showReset
    ? `<span class="quota-reset"${Number.isFinite(resetAt) ? ` data-reset-at="${resetAt}"` : ""}>${esc(resetLabel(resetAt))}</span>`
    : "";
  const value = showPercent
    ? `<strong aria-label="${esc(valid ? t("obs.percentRemaining", { value: number.format(remaining) }) : t("obs.valueUnknown"))}">${valid ? percentage.format(remaining / 100) : "—"}</strong>`
    : "";
  return `<div class="quota${tone ? " is-" + tone : ""}" data-quota="${key}">
    <div class="quota-label"><span>${label}</span>${reset}${value}</div>
    ${showPercent ? `<div class="quota-track" aria-hidden="true"><span style="--fill:${valid ? remaining : 0}%"></span></div>` : ""}
  </div>`;
}

function patchValues(card, d){
  const text=(node,value)=>{ if(node && node.textContent !== value) node.textContent=value; };
  if(card.dataset.status!==d.state) card.dataset.status=d.state;
  const model = card.querySelector(".overlay-model");
  if (model) { if(model.hidden!==!d.model)model.hidden=!d.model; text(model,d.model||""); }
  const sub = card.querySelector(".overlay-title small");
  if (sub) {
    sub.classList.toggle("overlay-status", d.state!=="ok");
    if(sub.hidden!==!d.sub)sub.hidden=!d.sub; text(sub,d.sub);
  }
  for(const name of ["tokens","api"]){
    if(d[name]===false) continue;
    const group=card.querySelector(`[data-count="${name}"]`);
    text(group?.querySelector("strong"),d[name]);
    if(name==="api") text(group?.querySelector("span"),d.apiLabel);
  }
  for(const [key,q] of Object.entries(d.quotas)){
    const row=card.querySelector(`[data-quota="${key}"]`);
    if(!row) continue;
    const tone = quotaTone(q.remaining);
    row.classList.toggle("is-warn", tone === "warn");
    row.classList.toggle("is-critical", tone === "critical");
    const v=row.querySelector("strong");
    if(v){
      text(v,q.remaining===null?"—":percentage.format(q.remaining/100));
      const aria=q.remaining===null?t("obs.valueUnknown"):t("obs.percentRemaining",{value:number.format(q.remaining)});
      if(v.getAttribute("aria-label")!==aria)v.setAttribute("aria-label",aria);
      const fill=row.querySelector(".quota-track span"), width=(q.remaining??0)+"%";
      if(fill.style.getPropertyValue("--fill")!==width)fill.style.setProperty("--fill",width);
    }
    const node=row.querySelector(".quota-reset");
    if(node){
      if(q.reset===null){if(node.hasAttribute("data-reset-at"))node.removeAttribute("data-reset-at");}
      else if(node.dataset.resetAt!==String(q.reset))node.dataset.resetAt=String(q.reset);
      text(node,resetLabel(q.reset===null?NaN:q.reset));
    }
  }
}

function buildCardHtml(provider) {
  const { name } = tools[provider];
  const { data, rate, state } = getTool(provider);
  const fxRates = snapshot?.fxRates || null;
  const showShort = visibleMetrics.includes("short");
  const showWeekly = visibleMetrics.includes("weekly");
  const showReset = visibleMetrics.includes("reset");
  const resetOnly = showReset && !showShort && !showWeekly;
  const quotas = [
    quota("short", t("obs.short"), data?.short, showShort, showReset && (showShort || resetOnly)),
    quota("weekly", t("obs.weekly"), data?.weekly, showWeekly, showReset && (showWeekly || resetOnly)),
  ].join("");
  const tokens = visibleMetrics.includes("tokens")
    ? `<div class="overlay-count" data-count="tokens"><strong>${presentNumber(data?.tokens) ? number.format(data.tokens) : "—"}</strong><span>${t("obs.tokensToday")}</span></div>`
    : "";
  const exactZero = data?.apiUsd === 0 && !data.apiPartial;
  const mult = currencyMultiplier(rate, fxRates);
  const realApi = exactZero ? 0 : (presentNumber(data?.apiUsd) && mult !== null ? data.apiUsd * mult : null);
  const api = visibleMetrics.includes("api")
    ? `<div class="overlay-count" data-count="api"><strong>${presentNumber(realApi) ? money.format(realApi) : "—"}</strong><span>${t(presentNumber(realApi) && data?.apiPartial ? "obs.apiPartial" : "obs.apiEstimate")}</span></div>`
    : "";
  const stateKeys = {
    loading: "obs.state.loading", noLink: "obs.state.noLink", stale: "obs.state.stale",
    unavailable: "obs.state.unavailable", unreachable: "obs.state.unreachable",
  };
  const stateText = stateKeys[state] ? t(stateKeys[state]) : "";
  const pause = pauseOf(data);
  const model = visibleMetrics.includes("model") && typeof data?.model === "string" ? data.model : null;
  const pauseSub = pause && (pause.phase === "example" ? t("obs.pauseExample") : pause.phase === "back" ? t("obs.pauseUpdating")
    : stateText || t(pause.window === "weekly" ? "obs.weeklyQuota" : "obs.shortQuota"));
  const sub = pauseSub || stateText || (showShort || showWeekly ? t("obs.remaining")
    : visibleMetrics.includes("limit") && data?.limit?.reached === false ? t("obs.quotaLeft") : "");
  const classes = [
    "overlay-card",
    `theme-${obsTheme}`,
    `scale-${obsScale}`,
    obsCompact ? "is-compact" : "",
    !obsBorder ? "no-border" : "",
    obsAccent ? "has-accent" : "",
    pause ? "is-paused" : "",
  ].filter(Boolean).join(" ");
  const credit = obsHideLogo ? "" : `<footer class="overlay-credit">
      <span>Powered by <strong>ChosToken</strong></span>
      <a href="https://github.com/erchosky/ChosToken" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">GitHub · erchosky/ChosToken</a>
    </footer>`;
  const header = stats => `<div class="overlay-header">
      ${obsHideLogo ? "" : `<div class="overlay-mark">${icon(provider)}</div>`}
      <div class="overlay-title"><span class="overlay-name"><strong>${esc(name)}</strong>${modelTag(model)}</span><small class="${stateText || pause?.phase === "back" ? "overlay-status" : ""}"${sub ? "" : " hidden"}>${esc(sub)}</small></div>
      ${stats}
    </div>`;
  const open = `<article class="${classes}" data-tool="${provider}" data-status="${state}" data-pause="${pause?.phase || ""}" style="${cardStyleVars()}" aria-label="${esc(t("obs.card", { name }))}">`;
  if (pause) {
    const clock = pause.until
      ? `<span>${esc(t("obs.pauseBackIn"))}</span><strong class="pause-clock" role="timer" data-until="${pause.until}">${esc(clockLabel(pause.until))}</strong>`
      : pause.phase === "back" ? "" : `<span>${esc(t("obs.resetUnknown"))}</span>`;
    return {
      html: `${open}
    ${header("")}
    <div class="pause">
      <strong class="pause-title">${esc(t(pause.phase === "back" ? "obs.pauseDone" : "obs.pauseTitle"))}</strong>
      ${clock ? `<div class="pause-back">${clock}</div>` : ""}
    </div>
    ${credit}
  </article>`,
      displayed: { state, sub, model, tokens: false, api: false, quotas: {} },
      pauseKey: `${pause.phase}:${pause.until || ""}`,
    };
  }
  const displayed = {
    state, sub, model,
    tokens: visibleMetrics.includes("tokens") && (presentNumber(data?.tokens) ? number.format(data.tokens) : "—"),
    api: visibleMetrics.includes("api") && (presentNumber(realApi) ? money.format(realApi) : "—"),
    apiLabel: visibleMetrics.includes("api") && t(presentNumber(realApi) && data?.apiPartial ? "obs.apiPartial" : "obs.apiEstimate"),
    quotas: {},
    lowPercent: lowThreshold(),
  };
  for (const [key, show] of [["short", showShort], ["weekly", showWeekly]]) {
    if (!show && !resetOnly) continue;
    const raw = data?.[key], amount = raw?.remaining;
    const stamp = parsedTime(raw?.resetsAt);
    displayed.quotas[key] = { remaining: show && presentQuota(amount) ? amount : null,
      reset: showReset && Number.isFinite(stamp) ? stamp : null };
  }
  const html = `${open}
    ${header(tokens + api)}
    ${quotas ? `<div class="quota-list">${quotas}</div>` : ""}
    ${!visibleMetrics.length ? `<p class="overlay-empty">${t("obs.empty")}</p>` : ""}
    ${credit}
  </article>`;
  return { html, displayed, pauseKey: "" };
}

function render(transition = false) {
  if (closed) return;
  output.classList.toggle("is-row-mode", mode === "row");
  paint(transition);
  startTicker();
}

function paint(transition) {
  const styleSig = [mode, obsTheme, obsScale, obsCompact, obsAccent, obsOpacity, obsRadius, obsBorder, obsHideLogo, currency].join("|");
  if (mode === "row") {
    const cards = selected.map(p => buildCardHtml(p));
    const layout = ["row", ...selected, ...visibleMetrics, styleSig, ...cards.map(c => c.pauseKey)].join("/");
    const signature = JSON.stringify(cards.map(c => c.displayed));
    const existing = [...output.querySelectorAll(".overlay-card")];
    if (existing.length === selected.length && layoutSignature === layout) {
      if (signature !== viewSignature) cards.forEach((c, i) => patchValues(existing[i], c.displayed));
      viewSignature = signature;
      renderControls(selected[0]);
      return;
    }
    layoutSignature = layout;
    viewSignature = signature;
    output.innerHTML = `<div class="overlay-row${obsHideLogo ? " is-bare" : ""}">${cards.map(c => c.html).join("")}</div>`;
    renderControls(selected[0]);
    return;
  }
  const previous = output.querySelector(".overlay-card:not(.is-leaving)");
  const creditFocused = previous?.contains(document.activeElement);
  const provider = selected[current];
  const { html, displayed, pauseKey } = buildCardHtml(provider);
  const layout = [provider, ...visibleMetrics, styleSig, pauseKey].join("/");
  const signature = JSON.stringify(displayed);
  if (previous && layoutSignature === layout) {
    if (signature !== viewSignature) patchValues(previous, displayed);
    viewSignature = signature;
    renderControls(provider);
    return;
  }
  layoutSignature = layout;
  viewSignature = signature;
  output.innerHTML = html;
  if (transition && previous && previous.dataset.tool !== provider && !reducedMotion.matches) {
    const incoming = output.firstElementChild;
    incoming.classList.add("is-entering");
    previous.classList.remove("is-entering");
    previous.classList.add("is-leaving");
    previous.setAttribute("aria-hidden", "true");
    previous.inert = true;
    const retire = event => {
      if (event.target === previous && event.animationName === "obs-retire") previous.remove();
    };
    previous.addEventListener("animationend", retire);
    previous.addEventListener("animationcancel", retire);
    output.prepend(previous);
  }
  if (creditFocused) output.querySelector(".overlay-card:not(.is-leaving) .overlay-credit a")?.focus({ preventScroll: true });
  renderControls(provider);
}

function renderControls(provider) {
  const key = [provider, ...selected, mode, paused].join("/");
  if (!obs && controlsSignature !== key) {
    controlsSignature = key;
    sequence.innerHTML = selected.map(k =>
      `<span data-tool="${k}"${mode === "row" || k === provider ? ' aria-current="true"' : ""}>${tools[k].name}</span>`).join("");
    pauseButton.hidden = mode !== "rotation" || selected.length < 2;
    pauseButton.innerHTML = `${symbol(paused ? "play" : "pause")}${paused ? t("obs.resume") : t("obs.pause")}`;
    pauseButton.setAttribute("aria-label", paused ? t("obs.resumeRotation") : t("obs.pauseRotation"));
  }
}

function restart() {
  clearInterval(timer);
  if (!closed && !revoked && mode === "rotation" && selected.length > 1 && !paused) {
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
  url.searchParams.set("tema", obsTheme);
  url.searchParams.set("modo", mode === "fixed" ? "fijo" : mode === "row" ? "fila" : "rotacion");
  url.searchParams.set("herramientas", selected.join(","));
  url.searchParams.set("metricas", visibleMetrics.join(","));
  url.searchParams.set("segundos", String(speed));
  if (obsScale !== "md") url.searchParams.set("escala", obsScale);
  if (obsCompact) url.searchParams.set("compacto", "1");
  if (obsAccent) url.searchParams.set("acento", obsAccent);
  if (obsOpacity !== 95) url.searchParams.set("opacidad", String(obsOpacity));
  if (obsRadius !== 12) url.searchParams.set("radio", String(obsRadius));
  if (!obsBorder) url.searchParams.set("borde", "0");
  if (obsHideLogo) url.searchParams.set("sinlogo", "1");
  return url;
}

let issuingPreset = false;

function issuePresetIfNeeded() {
  const key = [selected.join(","), visibleMetrics.join(",")].join("/");
  if (!embedded || presetKey === key) return;
  presetKey = key;
  capability = null;
  issuingPreset = true;
  output.querySelectorAll(".is-leaving").forEach(card => card.remove());
  stopNetwork();
  clearData();
  window.parent.postMessage({type:"chostoken-obs-preset", ticket:++presetTicket,
    tools:[...selected], metrics:[...visibleMetrics]}, location.origin);
}

function updateSettings() {
  issuePresetIfNeeded();
  for (const input of form.querySelectorAll('[name="tool"]')) {
    input.type = mode === "fixed" ? "radio" : "checkbox";
    input.checked = selected.includes(input.value);
  }
  for (const input of form.querySelectorAll('[name="metric"]')) input.checked = visibleMetrics.includes(input.value);
  $("#api-rate").hidden = !visibleMetrics.includes("api");
  const canPause = visibleMetrics.includes("limit");
  if (!canPause) examplePause = 0;
  $("#limit-note").hidden = !canPause;
  pauseExample.textContent = t(examplePause ? "obs.pauseHideExample" : "obs.pauseShowExample");
  pauseExample.setAttribute("aria-pressed", String(Boolean(examplePause)));
  form.elements.mode.value = mode;
  form.elements.speed.value = String(speed);
  if (form.elements.obsTheme) form.elements.obsTheme.value = obsTheme;
  if (form.elements.obsCurrency) form.elements.obsCurrency.value = currency;
  if (form.elements.obsScale) form.elements.obsScale.value = obsScale;
  if (form.elements.obsCompact) form.elements.obsCompact.checked = obsCompact;
  if (form.elements.obsAccentMode) form.elements.obsAccentMode.value = obsAccent ? "custom" : "auto";
  if (form.elements.obsAccentColor) {
    form.elements.obsAccentColor.hidden = !obsAccent;
    if (obsAccent) form.elements.obsAccentColor.value = obsAccent;
  }
  if (form.elements.obsOpacity) form.elements.obsOpacity.value = String(obsOpacity);
  if (form.elements.obsRadius) form.elements.obsRadius.value = String(obsRadius);
  if (form.elements.obsBorder) form.elements.obsBorder.checked = obsBorder;
  if (form.elements.obsHideLogo) form.elements.obsHideLogo.checked = obsHideLogo;
  $("#speed-row").hidden = mode !== "rotation";
  const canCopy = capability && !revoked;
  openLink.hidden = embedded || !canCopy;
  if (canCopy) openLink.href = sourceUrl(true);
  $("#copy-overlay").disabled = !canCopy;
  manualCopy.hidden = true;
  const large = obsScale === "lg";
  const sizeHint = mode === "row" ? t(large ? "obs.rowSizeLarge" : "obs.rowSize")
    : t(large ? "obs.sourceSizeLarge" : "obs.sourceSize");
  feedback.textContent = canCopy ? sizeHint : issuingPreset ? t("obs.state.loading") : t("obs.openInside");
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
  output.querySelectorAll(".is-leaving").forEach(card => card.remove());
  clearInterval(timer);
  clearInterval(countdown);
  // Una revocación explícita no debe dejar cifras anteriores visibles en el directo.
  revoked = true;
  issuingPreset = false;
  clearTimeout(applyTimer);
  snapshot = null;
  for (const key of Object.keys(lastTools)) delete lastTools[key];
  if (!obs) {
  $("#copy-overlay").disabled = true;
  openLink.hidden = true;
  openLink.removeAttribute("href");
  manualCopy.value = "";
  manualCopy.hidden = true;
  feedback.textContent = t("obs.openInside");
  }
  render();
}

async function poll() {
  if (!capability || revoked || closed || controller) return;
  clearTimeout(pollTimer);
  const generation = lifecycle;
  const request = new AbortController();
  controller = request;
  const timeout = setTimeout(() => request.abort(), 32_000);
  const url = new URL("/api/overlay-obs/feed", location.origin);
  url.searchParams.set("tools", selected.join(","));
  url.searchParams.set("metrics", visibleMetrics.join(","));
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
    if (closed || generation !== lifecycle) return;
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
    if (closed || generation !== lifecycle) return;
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
    if (closed || generation !== lifecycle) return;
    clearTimeout(applyTimer);
    pollFailed = true;
    recover = true;
    render();
    wait = retryDelay;
    retryDelay = Math.min(maxRetry, retryDelay * 2);
  } finally {
    clearTimeout(timeout);
    if (generation === lifecycle && controller === request) {
      controller = null;
      if (!revoked && !closed) pollTimer = setTimeout(poll, wait);
    }
  }
}

// Un cambio de preferencia antes del primer fotograma puede suprimir la
// animación sin emitir animationcancel. No dejar una segunda tarjeta en OBS.
reducedMotion.addEventListener("change", event => {
  if (event.matches) output.querySelectorAll(".is-leaving").forEach(card => card.remove());
});

applyI18n(document);
if (!obs) $("#api-rate").textContent = t("obs.apiExplanation");
const updateCountdowns = () => {
  // En fila hay varias tarjetas: cada una se compara con su propia herramienta.
  const cards = [...output.querySelectorAll(".overlay-card:not(.is-leaving)")];
  if (cards.some(card => {
    const { state, data } = getTool(card.dataset.tool);
    return card.dataset.status !== state || card.dataset.pause !== (pauseOf(data)?.phase || "");
  })) render();
  for (const node of output.querySelectorAll("[data-reset-at]")) {
    const label = resetLabel(Number(node.dataset.resetAt));
    if (node.textContent !== label) node.textContent = label;
  }
};
function stopNetwork() {
  lifecycle++;
  clearTimeout(pollTimer);
  clearTimeout(applyTimer);
  controller?.abort();
  controller = null;
}
function clearData() {
  snapshot = null;
  revision = null;
  recover = pollFailed = false;
  for (const key of Object.keys(lastTools)) delete lastTools[key];
}
function startCountdown() {
  clearInterval(countdown);
  if (!closed && !revoked && capability && visibleMetrics.some(metric => ["short", "weekly", "reset", "limit"].includes(metric))) {
    countdown = setInterval(updateCountdowns, 15_000);
  }
}
function setSleeping() {
  const shouldSleep = pausedByPage || document.hidden || !sourceVisible;
  if (closed === shouldSleep) return;
  closed = shouldSleep;
  if (closed) {
    stopNetwork();
    clearInterval(timer);
    clearInterval(countdown);
    clearData();
    output.replaceChildren();
    viewSignature = layoutSignature = null;
  } else {
    render();
    restart();
    startCountdown();
    poll(); // Al regresar, revalidar antes de volver a mostrar cifras.
  }
}
window.addEventListener("online", () => { retryDelay = 1_000; poll(); });
document.addEventListener("visibilitychange", setSleeping);
window.addEventListener("pagehide", () => { pausedByPage = true; setSleeping(); });
window.addEventListener("pageshow", () => { pausedByPage = false; setSleeping(); });
if (obs) {
  // Emite visibilidad efectiva incluso si CEF mantiene viva una escena no emitida.
  window.addEventListener("obsSourceVisibleChanged", event => {
    if (typeof event.detail?.visible !== "boolean") return;
    sourceVisible = event.detail.visible;
    setSleeping();
  });
  document.body.dataset.view = "obs";
  obsOutput.hidden = false;
  render();
  restart();
} else {
  for (const option of form.elements.speed.options) {
    option.textContent = t("obs.seconds", { count: option.value });
  }
  if (embedded) {
    document.body.dataset.view = "embedded";
    openLink.hidden = true;
    window.addEventListener("message", event => {
      const m = event.data;
      if (event.origin !== location.origin || event.source !== window.parent ||
          !m || m.type !== "chostoken-obs-cap" || m.ticket !== presetTicket ||
          typeof m.capability !== "string" || !/^[0-9a-f]{64}$/.test(m.capability)) return;
      stopNetwork();
      clearData();
      revoked = false;
      issuingPreset = false;
      capability = m.capability;
      updateSettings();
      startCountdown();
      poll();
    });
  }
  document.querySelectorAll("[data-icon]").forEach(node => { node.outerHTML = symbol(node.dataset.icon); });
  form.addEventListener("submit", event => event.preventDefault());
  const handleStyleChange = event => {
    const active = selected[current];
    const name = event.target.name;
    if (name === "mode") {
      mode = event.target.value;
      if (mode === "fixed") {
        rotationTools = selected;
        selected = [active];
      } else {
        selected = rotationTools.length ? rotationTools : selected;
      }
    } else if (name === "tool") {
      const checked = [...form.querySelectorAll('[name="tool"]:checked')].map(input => input.value);
      if (!checked.length) {
        event.target.checked = true;
        feedback.textContent = t("obs.selectTool");
        return;
      }
      selected = checked;
      if (mode !== "fixed") rotationTools = selected;
    } else if (name === "metric") {
      visibleMetrics = [...form.querySelectorAll('[name="metric"]:checked')].map(input => input.value);
    } else if (name === "speed") {
      speed = Number(event.target.value);
    } else if (name === "obsTheme") {
      obsTheme = validThemes.includes(event.target.value) ? event.target.value : "dark";
    } else if (name === "obsCurrency") {
      currency = validCurrencies.includes(event.target.value) ? event.target.value : "EUR";
      rebuildMoney();
    } else if (name === "obsScale") {
      obsScale = validScales.includes(event.target.value) ? event.target.value : "md";
    } else if (name === "obsCompact") {
      obsCompact = Boolean(event.target.checked);
    } else if (name === "obsAccentMode") {
      obsAccent = event.target.value === "custom" ? (form.elements.obsAccentColor?.value || "#b3a2ff") : "";
    } else if (name === "obsAccentColor") {
      obsAccent = /^#[0-9a-fA-F]{6}$/.test(event.target.value) ? event.target.value : "";
    } else if (name === "obsOpacity") {
      obsOpacity = Math.max(0, Math.min(100, Number(event.target.value) || 0));
    } else if (name === "obsRadius") {
      obsRadius = Math.max(0, Math.min(24, Number(event.target.value) || 0));
    } else if (name === "obsBorder") {
      obsBorder = Boolean(event.target.checked);
    } else if (name === "obsHideLogo") {
      obsHideLogo = Boolean(event.target.checked);
    }
    current = Math.max(0, selected.indexOf(active));
    updateSettings();
  };
  form.addEventListener("change", handleStyleChange);
  form.addEventListener("input", e => {
    if (["obsOpacity", "obsRadius", "obsAccentColor"].includes(e.target.name)) handleStyleChange(e);
  });
  pauseButton.addEventListener("click", () => {
    paused = !paused;
    render();
    restart();
  });
  // Solo en la vista previa: enseña la pausa sin esperar a quedarse sin cuota. Nunca viaja en el enlace.
  pauseExample.addEventListener("click", () => {
    examplePause = examplePause ? 0 : Date.now() + 80 * 60_000;
    updateSettings();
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
setSleeping();
startCountdown();
poll();
