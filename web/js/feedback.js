// Los avisos se muestran dentro del diálogo activo para que no queden tras el fondo modal.
import { t } from "./i18n.js";

let timer;
const notice = document.createElement("div");
notice.className = "action-notice";
export function notify(key, failed = false) {
  clearTimeout(timer);
  const host = document.querySelector("dialog[open]:not(#confirmation)") || document.body;
  if (notice.parentElement !== host) host.append(notice);
  notice.setAttribute("role", failed ? "alert" : "status");
  notice.classList.toggle("failed", failed);
  notice.textContent = t(key);
  notice.hidden = false;
  timer = setTimeout(() => { notice.hidden = true; }, failed ? 7000 : 2400);
}

export function confirmAction(actionKey, messageKey, subject = "") {
  const dialog = document.getElementById("confirmation");
  if (dialog.open) return Promise.resolve(false);
  document.getElementById("confirmTitle").textContent = subject || t(actionKey);
  document.getElementById("confirmText").textContent = t(messageKey);
  document.getElementById("confirmAction").textContent = t(actionKey);
  dialog.returnValue = "cancel";
  dialog.showModal();
  return new Promise(resolve => dialog.addEventListener("close", () => {
    resolve(dialog.returnValue === "ok");
  }, { once: true }));
}

export function searchTerms(value) {
  return value.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim().split(/\s+/).filter(Boolean);
}
