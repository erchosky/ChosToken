// Comunicación HTTP local con el motor (clave X-ChosToken por sesión).
import { t } from "./i18n.js";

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

export function savePref(name, value) {
  return apiRequest("/api/prefs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, value }),
    keepalive: true,
  });
}

export async function getAliases() {
  const res = await apiRequest("/api/aliases", { cache: "no-store" });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(body?.message || t("prefs.aliasesLoadError"));
  return body || { aliases: {}, accounts: [] };
}

export async function saveAlias(key, name) {
  const res = await apiRequest("/api/aliases", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key, name }),
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(body?.message || t("prefs.aliasesSaveError"));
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
  if (!res.ok) throw new Error(body?.message || t("pf.saveError"));
  return body;
}

export async function postProfileExport(imageDataUrl) {
  const res = await apiRequest("/api/perfil/exportar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ image: imageDataUrl }),
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(body?.message || t("pf.exportSaveError"));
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

export async function postProfileOperation(provider, alias, mode) {
  const res = await apiRequest("/api/profiles", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ provider, alias, mode }),
  });
  const result = await res.json().catch(() => null);
  if (!res.ok) throw new Error(result?.message || t("connect.opFailed"));
  return result?.message || "";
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
