// Comunicación HTTP local con el motor (clave X-ChosToken por sesión).
import { notify } from "./feedback.js";
import { t } from "./i18n.js";
import { engineMessage } from "./state.js";

const CAP_STORAGE_KEY = "chostoken.localAccess";
const CAP_PATTERN = /^[a-f0-9]{64}$/;

function localAccess() {
  const fragment = location.hash.slice(1);
  if (CAP_PATTERN.test(fragment)) {
    history.replaceState(null, "", location.pathname + location.search);
    try { sessionStorage.setItem(CAP_STORAGE_KEY, fragment); } catch { /* Solo en memoria. */ }
    return fragment;
  }
  if (fragment && !["resumen", "proyectos", "cuentas", "antigravity", "perfil", "contenido"].includes(fragment)) {
    history.replaceState(null, "", location.pathname + location.search);
  }
  try {
    const saved = sessionStorage.getItem(CAP_STORAGE_KEY);
    if (CAP_PATTERN.test(saved || "")) return saved;
  } catch { /* El contenedor puede denegar el almacenamiento. */ }
  return null;
}

export const localCapability = localAccess();

export function apiRequest(path, { headers, ...options } = {}) {
  if (!localCapability) return Promise.reject(new Error(t("common.openFromApp")));
  return fetch(path, { ...options, headers: { ...headers, "X-ChosToken": localCapability } });
}

export async function getPrefs() {
  const res = await apiRequest("/api/prefs", { cache: "no-store" });
  return res.ok ? res.json() : {};
}

// Mantener el orden de las escrituras cuando se cambia de opción rápidamente.
let pendingSave = Promise.resolve();
let lastSave = 0;
let batchFailed = false;
export function savePref(name, value) {
  const id = ++lastSave;
  pendingSave = pendingSave.then(() => apiRequest("/api/prefs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, value }),
    keepalive: true,
  })).then(response => {
    if (!response.ok) throw new Error();
    if (id === lastSave) {
      if (!batchFailed) notify("ui.saved");
      batchFailed = false;
    }
  }).catch(() => {
    batchFailed = true;
    notify("ui.saveFailed", true);
    if (id === lastSave) batchFailed = false;
  });
  return pendingSave;
}

export async function getAliases() {
  const res = await apiRequest("/api/aliases", { cache: "no-store" });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(engineMessage(body?.message, "prefs.aliasesLoadError"));
  return body || { aliases: {}, accounts: [] };
}

export async function saveAlias(key, name) {
  const res = await apiRequest("/api/aliases", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key, name }),
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(engineMessage(body?.message, "prefs.aliasesSaveError"));
  return body || { aliases: {}, accounts: [] };
}

export async function fetchProfileInfo() {
  const res = await apiRequest("/api/perfil", { cache: "no-store" });
  return res.ok ? res.json() : null;
}

export async function postProfileInfo(patch) {
  const res = await apiRequest("/api/perfil", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(engineMessage(body?.message, "pf.saveError"));
  return body;
}

export async function postProfileExport(imageDataUrl) {
  const res = await apiRequest("/api/perfil/exportar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ image: imageDataUrl }),
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(engineMessage(body?.message, "pf.exportSaveError"));
  return body;
}

export async function postTileAction(action, name) {
  const res = await apiRequest("/api/tiles", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(name ? { action, name } : { action }),
  });
  if (!res.ok) throw new Error();
  return res.json();
}

export async function postTileOrder(order) {
  const res = await apiRequest("/api/tiles", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: "reorder", order }),
  });
  if (!res.ok) throw new Error();
  return res.json();
}

export async function getAutostart() {
  const res = await apiRequest("/api/autostart", { cache: "no-store" });
  return res.ok ? res.json() : { supported: false, enabled: false, native: false };
}

export async function setAutostart(enabled) {
  const res = await apiRequest("/api/autostart", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled: Boolean(enabled) }),
  });
  if (!res.ok) throw new Error();
  return res.json();
}

export async function fetchExportBlob(kind, format, { from, to, currency, waterScope } = {}) {
  const qs = new URLSearchParams({ kind, format });
  if (from) qs.set("from", from);
  if (to) qs.set("to", to);
  if (currency) qs.set("currency", currency);
  if (waterScope) qs.set("waterScope", waterScope);
  const res = await apiRequest("/api/export?" + qs.toString(), { cache: "no-store" });
  if (!res.ok) {
    const err = await res.json().catch(() => null);
    throw new Error(engineMessage(err?.message, "prefs.exportError"));
  }
  const cd = res.headers.get("Content-Disposition") || "";
  const match = /filename="([^"]+)"/.exec(cd);
  return { blob: await res.blob(), filename: match ? match[1] : `chostoken-${kind}.${format}` };
}

export async function fetchBackupBlob() {
  const res = await apiRequest("/api/backup", { cache: "no-store" });
  if (!res.ok) throw new Error(t("prefs.exportError"));
  const cd = res.headers.get("Content-Disposition") || "";
  const match = /filename="([^"]+)"/.exec(cd);
  return { blob: await res.blob(), filename: match ? match[1] : "chostoken-backup.json" };
}

export async function uploadBackup(bundle) {
  const res = await apiRequest("/api/backup", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(bundle),
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(engineMessage(body?.message, "prefs.backupImportError"));
  return body;
}

export async function postProfileOperation(provider, alias, mode) {
  const res = await apiRequest("/api/profiles", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ provider, alias, mode }),
  });
  const result = await res.json().catch(() => null);
  if (!res.ok) throw new Error(engineMessage(result?.message, "connect.opFailed"));
  return result?.message ? engineMessage(result.message, "connect.done") : "";
}

export async function updateRequest(action) {
  const res = await apiRequest("/api/actualizacion", action
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action }) }
    : {});
  if (!res.ok) throw new Error(t("update.noReply"));
  return res.json();
}

export function pingKeepAlive() {
  return apiRequest("/api/ping?keep=1", { cache: "no-store" }).catch(() => {});
}
