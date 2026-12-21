// Los avisos se muestran dentro del diálogo activo para que no queden tras el fondo modal.
import { t } from "./i18n.js";

let timer;
const notice = document.createElement("div");
notice.className = "action-notice";
const label = document.createElement("span");
const button = document.createElement("button");
button.type = "button";
notice.append(label, button);
const hide = () => { notice.hidden = true; };

// `action`: { key, run } añade un botón (p. ej. «Deshacer») y deja más tiempo para pulsarlo.
export function notify(key, failed = false, action = null) {
  notifyText(t(key), failed, action);
}

export function notifyText(text, failed = false, action = null) {
  clearTimeout(timer);
  const host = document.querySelector("dialog[open]:not(#confirmation)") || document.body;
  if (notice.parentElement !== host) host.append(notice);
  notice.setAttribute("role", failed ? "alert" : "status");
  notice.classList.toggle("failed", failed);
  notice.classList.toggle("has-action", Boolean(action));
  label.textContent = text;
  button.hidden = !action;
  if (action) button.textContent = t(action.key);
  button.onclick = action ? () => { hide(); action.run(); } : null;
  notice.hidden = false;
  const wait = failed || action ? 7000 : 2400;
  const later = () => {
    timer = setTimeout(() => {
      // Con el puntero o el foco en el botón no se retira.
      if (action && !notice.hidden && notice.matches(":hover, :focus-within")) later(); else hide();
    }, wait);
  };
  later();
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
