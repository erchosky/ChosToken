// Vista de Cuentas (cuota, uso, nombre y plan de cada una), asistente de perfiles independientes y vista Antigravity.
import { t, localDate, localNumber } from "./i18n.js";
import { confirmAction } from "./feedback.js";
import { moveQuotas } from "./motion.js";
import { fetchProfileInfo, postProfileOperation } from "./api.js";
import {
  changeHiddenTile, forecastLine, freshness, openRename, openTileTerminal, orderedWindows, quotaRow, quotaState,
  sortProviders, stateBadge, tightestWindow,
} from "./tiles.js";
import {
  state,
  hooks,
  byId,
  esc,
  updateText,
  renderFocusedMarkup,
  showChosDialog,
  getColors,
  colorOf,
  keyOf,
  localizeServerError,
  localizeServerPlan,
  brandIcon,
  icon,
  compact,
  moneySpan,
  shortDate,
} from "./state.js";

export const tools = {
  claude: { name: "Claude", env: "CLAUDE_CONFIG_DIR", folder: ".claude-", login: "claude auth login --claudeai", use: "claude" },
  codex: { name: "Codex", env: "CODEX_HOME", folder: ".codex-", login: "codex login", use: "codex" },
  gemini: { name: "Gemini CLI", env: "GEMINI_CLI_HOME", folder: ".chostoken-", login: "gemini", use: "gemini" },
};

// Todo lo de una cuenta en una ficha: su tarjeta de cuota (por clave anónima), su historial y la carpeta con que se abre.
export function accountCards(data) {
  const history = [...(data.claudeAccounts || []), ...(data.codexAccounts || [])];
  const tiles = sortProviders((data.providers || []).filter(p => p.layout !== "app"));
  const used = new Set();
  const cards = tiles.map(tile => {
    const service = keyOf(tile.name);
    let past = tile.key && history.find(a => a.key === tile.key);
    if (!past) {
      // Sin sesión la tarjeta no sabe de quién es. Si solo hay una cuenta de esa herramienta, es la suya.
      const mine = history.filter(a => keyOf(a.service) === service);
      if (mine.length === 1 && !tile.name.includes(" · ") && tiles.filter(p => p.name.startsWith(tile.name)).length === 1) past = mine[0];
    }
    if (past) used.add(past);
    // El nombre que se le haya puesto está en su historial (`stream`), no en una tarjeta sin sesión.
    const name = !tile.key && past?.stream?.includes(" · ") ? past.stream : tile.name;
    return { id: tile.key || tile.name, key: tile.key || past?.key, name, service, tile, past,
      open: data.openers?.[tile.key || tile.name] || tile.open };
  });
  for (const past of history) {
    if (used.has(past)) continue;
    cards.push({ id: past.key || past.service + ":", key: past.key, service: keyOf(past.service), past, tile: null, open: null,
      name: past.service + " · " + (past.account ? past.name : t("common.unidentifiedCap")) });
  }
  return cards;
}

function planText({ past, tile }) {
  const saved = past?.stream && state.pfInfo.plans?.[past.stream];
  if (saved) {
    return saved.label === "No contar" ? t("pf.planSkip")
      : t("tiles.plan", { plan: saved.label }) + (saved.price ? " · " + t("accounts.perMonth", { price: localNumber(saved.price, { style: "currency", currency: saved.currency || "USD", currencyDisplay: "narrowSymbol",
        minimumFractionDigits: 0, maximumFractionDigits: 2 }) }) : "");
  }
  const plan = tile?.plan || past?.plan;
  return plan ? t("tiles.plan", { plan: plan === "Free" ? t("tiles.planFree") : localizeServerPlan(plan) }) : "";
}

function accountCard(card) {
  const { id, key, name, service, tile, past, open } = card;
  const brand = colorOf(name), windows = tile ? orderedWindows(tile) : [];
  const lead = windows.length > 1 ? tightestWindow(windows) : null;
  const hidden = tile && (state.data.hiddenTiles || []).some(h => h === tile.key || h === tile.name);
  const plan = planText(card);
  const stat = (period, tokens, suffix) => `<div>${esc(period)}<b>${compact(tokens)}</b>${moneySpan(past, suffix)}</div>`;
  const action = (kind, label, iconName) => `<button type="button" data-account-action="${kind}" data-account="${esc(id)}" data-account-focus="${esc(kind + ":" + id)}" aria-label="${esc(label + ": " + name)}">${icon(iconName)}<span>${esc(label)}</span></button>`;
  const quota = windows.length
    ? `<div class="quota-rows">${windows.map(w => quotaRow(w, brand, w === lead, id)).join("")}</div>${tile.offline || tile.stale ? "" : forecastLine(windows)}${freshness(tile)}`
    : tile ? `<p class="acct-note">${icon("info")}<span>${esc(localizeServerError(tile.error) || t("tiles.noLimits"))}</span></p>`
      : `<p class="acct-note">${icon("clock")}<span>${esc(t(past.account ? "accounts.noQuotaNow" : "accounts.unrecorded"))}</span></p>`;
  return `<article class="box acct${past ? "" : " is-short"}" style="--brand:${brand}">
    <div class="acct-top"><h2 class="name who">${brandIcon(name)}<span>${esc(name)}</span></h2>${windows.length ? stateBadge(quotaState(windows, tile.layout)) : ""}</div>
    <div class="sub">${[plan ? `<span class="money-plan">${esc(plan)}</span>` : "", hidden ? `<span>${esc(t("accounts.hiddenNote"))} <button type="button" class="link" data-account-action="show" data-account="${esc(id)}" data-account-focus="${esc("show:" + id)}">${esc(t("hidden.show"))}</button></span>` : ""].filter(Boolean).join("")}</div>
    ${quota}
    ${past ? `<div class="nums">${stat(t("common.today"), past.today, "Today")}${stat(t("common.days30"), past.days30, "30")}${stat(t("common.allTime"), past.total, "")}</div>
      ${past.images ? `<div class="meta">${t("accounts.imagesMeta", { total: past.images.total, days30: past.images.days30 })}</div>` : ""}
      <div class="model-list">${past.models.map(m => `<div class="part"><span>${esc(m.model)}</span><b>${compact(m.tokens)}</b></div>`).join("")}</div>
      <div class="meta">${icon("calendar")}${esc(t("accounts.sinceLast", { first: shortDate(past.first), last: shortDate(past.last) }))}</div>`
      : windows.length ? `<p class="acct-note">${icon("info")}<span>${esc(t("accounts.noHistory"))}</span></p>` : ""}
    <div class="acct-actions">
      ${key ? action("rename", t("tiles.rename"), "edit") : ""}
      ${past?.stream && past.account ? action("plan", t("accounts.changePlan"), "coins") : ""}
      ${open ? action("open", t("tiles.openTerminal"), "expand") : ""}
      ${open?.alias && Object.hasOwn(tools, open.provider) ? action("manage", t("accounts.manage"), "settings") : ""}
    </div>
  </article>`;
}

let cards = [];
export function renderAccounts() {
  const data = state.data;
  cards = accountCards(data);
  renderFocusedMarkup(byId("accts"), cards.map(accountCard).join("") || `<p class="empty">${esc(t("accounts.empty"))}</p>`,
    "data-account-focus", byId("addAccounts"));
  moveQuotas(byId("accts"));
  // Las cuentas añadidas que aún no tienen ficha (sin sesión o a medias) quedan aparte.
  const shown = new Set(cards.filter(c => c.open?.alias).map(c => c.open.provider + ":" + c.open.alias));
  const entries = [
    ...(data.profiles || []).map(p => ({ ...p, pending: false })),
    ...(data.pendingProfiles || []).map(p => ({ ...p, pending: true })),
  ].filter(p => Object.hasOwn(tools, p.provider) && !shown.has(p.provider + ":" + p.alias));
  renderFocusedMarkup(byId("profiles"), entries.map(({ alias, provider, pending }) =>
    `<button data-select-profile="${esc(provider + ":" + alias)}" data-provider="${esc(provider)}"
      data-alias="${esc(alias)}"${pending ? ' class="pending"' : ""}>${brandIcon(provider)}<span class="acct-mask">${esc(tools[provider].name + " · " + alias)}</span>${pending ? esc(t("accounts.pendingTag")) : ""}</button>`
  ).join(""), "data-select-profile", byId("addAccounts"));
  byId("otherProfiles").hidden = !entries.length;
  if (!state.pfInfoLoaded) loadPlans();
}

// Los planes guardados viven en Mi perfil; aquí se piden sin cargar el resto de esa vista.
let plansJob = null;
function loadPlans() {
  plansJob ??= fetchProfileInfo().then(info => {
    if (!info) return;
    state.pfInfo = { plans: {}, ...info };
    state.pfInfoLoaded = true;
    hooks.renderView();
  }).catch(() => {}).finally(() => { plansJob = null; });
}

async function accountAction(button) {
  const card = cards.find(c => c.id === button.dataset.account);
  if (!card) return;
  switch (button.dataset.accountAction) {
    case "rename": return openRename(card.key, button, card.name);
    case "plan": {
      const { openAccountPlan } = await import("./profile-edit.js");
      return openAccountPlan({ stream: card.past.stream, service: card.service, plan: card.tile?.plan || card.past.plan }, button);
    }
    case "open": return openTileTerminal(card.id, button);
    case "manage": return openProfile(card.open.provider, card.open.alias, button);
    case "show": return changeHiddenTile("show", card.id);
  }
}

export function renderAntigravity() {
  const colors = getColors();
  const groupColors = { "Gemini (Antigravity)": colors.gemini };
  const ag = state.data.antigravity;
  const empty = !ag?.models?.length;
  const caveats = [];
  if (ag?.unknownDateTokens > 0) caveats.push(t("ag.unknownDate", { tokens: compact(ag.unknownDateTokens) }));
  const excluded = Object.values(ag?.excludedOtherFamilies || {}).filter(Number.isFinite).reduce((a, b) => a + b, 0);
  if (excluded > 0) caveats.push(t("ag.excludedFamilies", { tokens: compact(excluded) }));
  byId("agCoverage").hidden = !caveats.length;
  updateText(byId("agCoverage"), caveats.join(" "));
  byId("agBox").hidden = empty;
  byId("noAg").hidden = !empty;
  if (empty) { byId("agSince").textContent = ""; return; }
  byId("agSince").textContent = t("ag.sinceTotal", { since: shortDate(ag.since), total: compact(ag.total) });
  const top = ag.models[0].total || 1;
  const cell = (v, label) => `<td data-label="${esc(label)}">${v ? compact(v) : "—"}</td>`;
  byId("agRows").innerHTML = ag.models.map(m => `<tr>
      <td class="m">${esc(m.name)}${m.efforts.length ? `<small>${m.efforts.map(esc).join(" · ")}</small>` : ""}
        <div class="track"><div style="width:${Math.max(1.5, 100 * m.total / top)}%;background:${groupColors[m.group] || colors.gemini}"></div></div></td>
      ${cell(m.today, t("common.today"))}${cell(m.days30, t("common.days30"))}<td data-label="${esc(t("common.allTime"))}"><b>${compact(m.total)}</b></td><td data-label="${esc(t("common.apiValue"))}">${moneySpan(m)}</td><td data-label="${esc(t("common.lastUsed"))}">${shortDate(m.last)}</td></tr>`).join("");
  const peak = Math.max(...ag.months.map(m => m.total), 1);
  byId("agMonths").innerHTML = ag.months.map(m => {
    const segs = Object.entries(m.groups).map(([g, v]) =>
      `<div style="flex:${v};background:${groupColors[g] || "#888"}"></div>`).join("");
    const label = localDate(new Date(m.month + "-15T12:00:00"), { month: "short", year: "2-digit" });
    return `<div class="col"><span class="v">${compact(m.total)} tokens</span>
      <div class="bar" aria-hidden="true" style="height:${Math.max(2, 100 * m.total / peak)}%">${segs}</div><span class="l">${esc(label)}</span>${moneySpan(m)}</div>`;
  }).join("");
  const best = ag.months.reduce((a, b) => (!a || b.total > a.total ? b : a), null);
  const media = ag.media || {};
  const stat = (label, m, emptyMsg) => {
    if (!m || !m.total) return `<div class="stat"><div class="k">${esc(label)}</div><div class="n" style="color:var(--faint)">0</div><div class="d">${esc(emptyMsg)}</div></div>`;
    return `<div class="stat"><div class="k">${esc(label)}</div><div class="n">${m.total}</div>
      <div class="d">${esc(t("ag.mediaToday30", { today: m.today, days30: m.days30 }))}<br>${esc(t("ag.mediaLast", { date: shortDate(m.last) }))}<br>${m.models.map(x => `${esc(x.name)} (${x.count})`).join("<br>")}</div></div>`;
  };
  byId("agMedia").innerHTML = stat(t("ag.imagesHead"), media.image, t("ag.noImages")) + stat(t("ag.videosHead"), media.video, t("ag.noVideos"));
  const bestMonth = best ? localDate(new Date(best.month + "-15T12:00:00"), { month: "long", year: "numeric" }) : "";
  byId("agTotal").innerHTML = t("ag.apiEstimate", { value: moneySpan(ag) }) + "<br>" +
    (best ? t("ag.bestMonth", { month: esc(bestMonth), tokens: compact(best.total) }) + "<br>" : "") +
    (ag.total ? t("ag.topModel", { model: esc(ag.models[0].name), pct: Math.round(100 * ag.models[0].total / ag.total) }) : "");
}

// ---- Asistente de conexión de perfiles independientes
let profileBusy = false;
let profileSession = 0;

export function selectedProfile() {
  const provider = byId("provider").value;
  const alias = byId("alias").value.trim().toLowerCase();
  const valid = /^[a-z0-9][a-z0-9_-]{0,23}$/.test(alias);
  const known = state.data?.profiles?.some(p => p.alias === alias && p.provider === provider);
  const pending = !known && state.data?.pendingProfiles?.some(p => p.alias === alias && p.provider === provider);
  return { provider, alias, valid, known, pending };
}

function setFeedback(text, warn = false) {
  const el = byId("feedback");
  el.textContent = text;
  el.classList.toggle("warn", warn);
}

export function openProfile(provider, alias = "", opener = document.activeElement) {
  profileSession++;
  if (provider) byId("provider").value = provider;
  byId("alias").value = alias;
  byId("manual").open = false;
  profilePreview();
  showChosDialog(byId("connect"), opener);
  if (!profileBusy) byId("alias").focus();
}

export function profilePreview() {
  const { provider, alias, valid, known, pending } = selectedProfile();
  const tool = tools[provider];
  const folder = tool.folder + (valid ? alias : "trabajo");
  const run = known ? tool.use : tool.login;
  const windows = state.data?.platform === "Windows";
  byId("command").textContent = windows
    ? `$env:${tool.env} = Join-Path $HOME '${folder}'\nNew-Item -ItemType Directory -Force $env:${tool.env} | Out-Null\n${run}`
    : `(export ${tool.env}="$HOME/${folder}" && mkdir -p "$${tool.env}" && ${run})`;
  byId("manual").querySelector("summary").textContent = windows
    ? (known ? t("connect.manualUsePs") : t("connect.manualSetupPs"))
    : (known ? t("connect.manualUseTerm") : t("connect.manualSetupTerm"));
  if (state.data?.platform === "Linux") byId("manual").open = true;
  byId("alias").setAttribute("aria-invalid", String(!!alias && !valid));
  byId("launch").disabled = !valid;
  byId("launch").hidden = state.data?.platform === "Linux";
  byId("launch").textContent = known ? t("connect.launchKnown") : pending ? t("connect.launchRetry") : t("connect.launch");
  byId("discard").hidden = !pending;
  byId("discard").disabled = !pending;
  byId("removeProfile").hidden = !known;
  byId("removeProfile").disabled = !known;
  byId("connectTitleText").textContent = known ? tool.name + " · " + alias : t("connect.title");
  byId("check").disabled = byId("copy").disabled = !valid;
  byId("check").textContent = known || state.data?.platform === "Linux" ? t("connect.checkSimple") : t("connect.check");
  const note = byId("providerNote");
  if (provider === "gemini") {
    note.textContent = t("connect.geminiNote");
    note.hidden = false;
  } else {
    note.textContent = "";
    note.hidden = true;
  }
  if (known) setFeedback(t("connect.knownFeedback"));
  else if (pending) setFeedback(t("connect.pendingFeedback"), true);
  else if (!valid && alias) setFeedback(t("connect.invalidFeedback"), true);
  else setFeedback("");
}

function setProfileBusy(busy) {
  profileBusy = busy;
  byId("provider").disabled = byId("alias").disabled = busy;
  for (const id of ["launch", "discard", "removeProfile", "check"]) {
    if (busy) byId(id).setAttribute("aria-disabled", "true");
    else byId(id).removeAttribute("aria-disabled");
  }
}

async function profileOperation(mode, { provider, alias }) {
  if (profileBusy) return;
  const session = profileSession;
  const stillOpen = () => byId("connect").open && session === profileSession;
  const action = document.activeElement;
  setProfileBusy(true);
  setFeedback(mode === "check" ? t("connect.checking") : t("connect.working"));
  try {
    const message = mode === "check" ? "" : await postProfileOperation(provider, alias, mode);
    if (mode === "unlink" || mode === "discard" || mode === "check") {
      const updated = await hooks.load(true);
      if (!stillOpen()) return;
      profilePreview();
      if (!updated) {
        setFeedback(message ? t("connect.refreshFailed", { message }) : t("connect.checkFailed"), true);
      } else if (mode === "check" && !selectedProfile().known) {
        setFeedback(t("connect.notDetected"), true);
      } else if (message) {
        setFeedback(message);
      }
    } else if (stillOpen()) {
      setFeedback(message);
    }
  } catch (error) {
    if (!stillOpen()) return;
    setFeedback(error?.message && !(error instanceof TypeError) ? error.message : t("connect.opRetry"), true);
    if (mode === "login" || mode === "use") byId("manual").open = true;
  } finally {
    setProfileBusy(false);
    if (stillOpen() && action?.hidden && byId("connect").contains(action)) byId("alias").focus();
  }
}

export function initAccounts() {
  byId("accts").addEventListener("click", event => {
    const button = event.target.closest("[data-account-action]");
    if (button) accountAction(button);
  });
  byId("profiles").addEventListener("click", event => {
    const button = event.target.closest("[data-select-profile]");
    if (button) openProfile(button.dataset.provider, button.dataset.alias, button);
  });
  byId("alias").oninput = byId("provider").onchange = profilePreview;
  byId("launch").onclick = () => {
    const profile = selectedProfile();
    if (profile.valid) profileOperation(profile.known ? "use" : "login", profile);
  };
  for (const [id, mode] of [["discard", "discard"], ["removeProfile", "unlink"]]) {
    byId(id).onclick = async () => {
      const profile = selectedProfile();
      const unlink = mode === "unlink";
      if (profileBusy || !(unlink ? profile.known : profile.pending)) return;
      const title = tools[profile.provider].name + " · " + profile.alias;
      if (await confirmAction(unlink ? "connect.unlink" : "connect.discard",
        unlink ? "connect.unlinkWarn" : "ui.confirmDiscard", title)) profileOperation(mode, profile);
    };
  }
  byId("copy").onclick = async () => {
    try {
      await navigator.clipboard.writeText(byId("command").textContent);
      setFeedback(t("connect.copied"));
    } catch {
      const range = document.createRange();
      range.selectNodeContents(byId("command"));
      getSelection().removeAllRanges();
      getSelection().addRange(range);
      setFeedback(t("connect.copyFallback"));
    }
  };
  byId("check").onclick = () => {
    const profile = selectedProfile();
    if (profile.valid) profileOperation("check", profile);
  };
}
