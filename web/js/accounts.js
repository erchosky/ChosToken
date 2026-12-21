// Vista de Cuentas, asistente de perfiles independientes y vista Antigravity.
import { t, getLocale } from "./i18n.js";
import { confirmAction } from "./feedback.js";
import { postProfileOperation } from "./api.js";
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
  brandIcon,
  icon,
  compact,
  rowCost,
  moneySpan,
  shortDate,
} from "./state.js";

export const tools = {
  claude: { name: "Claude", env: "CLAUDE_CONFIG_DIR", folder: ".claude-", login: "claude auth login --claudeai", use: "claude" },
  codex: { name: "Codex", env: "CODEX_HOME", folder: ".codex-", login: "codex login", use: "codex" },
  gemini: { name: "Gemini CLI", env: "GEMINI_CLI_HOME", folder: ".chostoken-", login: "gemini", use: "gemini" },
};

export function renderAccounts() {
  const data = state.data;
  const list = [...(data.claudeAccounts || []), ...(data.codexAccounts || [])];
  const profiles = byId("profiles");
  const entries = [
    ...(data.profiles || []).map(p => ({ ...p, pending: false })),
    ...(data.pendingProfiles || []).map(p => ({ ...p, pending: true })),
  ];
  const markup = entries.filter(p => Object.hasOwn(tools, p.provider)).map(({ alias, provider, pending }) =>
    `<button data-select-profile="${esc(provider + ":" + alias)}" data-provider="${esc(provider)}"
      data-alias="${esc(alias)}"${pending ? ' class="pending"' : ""}>${brandIcon(provider)}${esc(tools[provider].name + " · " + alias)}${pending ? esc(t("accounts.pendingTag")) : ""}</button>`
  ).join("");
  renderFocusedMarkup(profiles, markup, "data-select-profile", byId("addAccounts"));
  profiles.hidden = !profiles.childElementCount;
  profiles.previousElementSibling.textContent = profiles.hidden ? t("accounts.introEmpty") : t("accounts.introSelect");
  byId("accts").innerHTML = list.map(a => {
    const stat = (period, tokens, suffix) => `<div>${esc(period)}<b>${compact(tokens)}</b>${moneySpan(a, suffix)}</div>`;
    return `<article class="box acct" style="--brand:${colorOf(a.service)}">
      <h2 class="name who">${brandIcon(a.service)}${esc(a.service)} · ${esc(a.account ? a.name : t("common.unidentifiedCap"))}</h2>
      <div class="sub">${a.account ? (a.plan ? esc(t("tiles.plan", { plan: a.plan })) : esc(t("accounts.tokensAndApi"))) : esc(t("accounts.unrecorded"))}</div>
      <div class="nums">${stat(t("common.today"), a.today, "Today")}${stat(t("common.days30"), a.days30, "30")}${stat(t("common.allTime"), a.total, "")}</div>
      ${a.images ? `<div class="meta">${t("accounts.imagesMeta", { total: a.images.total, days30: a.images.days30 })}</div>` : ""}
      <div class="model-list">${a.models.map(m =>
        `<div class="part"><span>${esc(m.model)}</span><b>${compact(m.tokens)}</b></div>`).join("")}</div>
      <div class="meta">${icon("calendar")}${esc(t("accounts.sinceLast", { first: shortDate(a.first), last: shortDate(a.last) }))}</div>
    </article>`;
  }).join("") || `<p class="empty">${esc(t("accounts.empty"))}</p>`;
}

export function renderAntigravity() {
  const colors = getColors();
  const groupColors = { "Gemini (Antigravity)": colors.gemini };
  const locale = getLocale();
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
    const label = new Date(m.month + "-15T12:00:00").toLocaleDateString(locale, { month: "short", year: "2-digit" });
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
  const bestMonth = best ? new Date(best.month + "-15T12:00:00").toLocaleDateString(locale, { month: "long", year: "numeric" }) : "";
  byId("agTotal").innerHTML = t("ag.apiEstimate", { value: esc(rowCost(ag)) }) + "<br>" +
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
