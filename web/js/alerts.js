// Historial de avisos: los mismos que salen como notificación del sistema, con los que llegaron sin mirar el panel.
import { t, getLang, formatDateTime } from "./i18n.js";
import { state, byId, esc, icon, showChosDialog } from "./state.js";

const SEEN_KEY = "chostoken.alertsSeen";
const ICONS = { low: "bolt", reset: "refresh", surplus: "clock" };
let memorySeen = 0;

function seenAt() {
  try { return Number(localStorage.getItem(SEEN_KEY)) || 0; } catch { return memorySeen; }
}

const history = () => Array.isArray(state.data?.alertHistory) ? state.data.alertHistory : [];

export function renderAlerts() {
  const items = history(), lang = getLang(), seen = seenAt();
  const unread = items.filter(item => item.createdAt > seen).length;
  const button = byId("alertsOpen");
  const label = unread ? t("alerts.openUnread", { count: unread }) : t("alerts.open");
  button.classList.toggle("has-unread", unread > 0);
  button.title = label;
  button.setAttribute("aria-label", label);
  byId("alertsList").innerHTML = items.map(item => `<li class="alert-item ${esc(item.type)}${item.createdAt > seen ? " is-new" : ""}">
    ${icon(ICONS[item.type] || "bell")}
    <div><b class="acct-mask">${esc(item.title[lang] || item.title.es)}</b><p>${esc(item.body[lang] || item.body.es)}</p>
      <time datetime="${new Date(item.createdAt * 1000).toISOString()}">${esc(formatDateTime(new Date(item.createdAt * 1000)))}</time></div>
  </li>`).join("");
  byId("alertsList").hidden = !items.length;
  byId("alertsEmpty").hidden = items.length > 0;
  byId("alertsOff").hidden = state.notifyEnabled;
}

export function initAlerts() {
  byId("alertsOpen").addEventListener("click", event => {
    renderAlerts();
    showChosDialog(byId("alertsDialog"), event.currentTarget);
    memorySeen = history()[0]?.createdAt || 0;
    try { localStorage.setItem(SEEN_KEY, String(memorySeen)); } catch { /* Solo para esta ventana. */ }
  });
  byId("alertsDialog").addEventListener("close", renderAlerts);
  byId("alertsPrefs").addEventListener("click", () => {
    byId("alertsDialog").close();
    byId("prefsOpen").click();
    document.querySelector('.prefs-links [data-jump="notifications"]')?.click();
  });
}
