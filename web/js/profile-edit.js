// Edición de foto, nombre, alias y planes de suscripción en Mi perfil.
import { t } from "./i18n.js";
import { fetchProfileInfo, postProfileInfo } from "./api.js";
import {
  state,
  hooks,
  rendered,
  byId,
  esc,
  modalOpeners,
  showChosDialog,
  dot,
  localizeServerName,
  SUPPORTED_CURRENCIES,
} from "./state.js";
import {
  PF_SERVICES,
  PF_PLANS,
  PF_SKIP,
  pfPlanPrice,
} from "./profile-constants.js";
import { pfDetectedPlan } from "./profile-data.js";
import { renderProfile } from "./profile-panels.js";

export function pfToast(text) {
  const toast = byId("pfToast");
  toast.textContent = text;
  toast.hidden = false;
  clearTimeout(pfToast.timer);
  pfToast.timer = setTimeout(() => { toast.hidden = true; }, 4200);
}

export async function pfStore(patch) {
  state.pfInfo = await postProfileInfo(patch);
  state.pfInfoLoaded = true;
  rendered.delete(renderProfile);
  hooks.renderView();
}

export function pfLoadImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error(t("pf.photoReadError")));
    img.src = src;
  });
}

export async function pfAvatarFrom(file) {
  if (!file) return;
  const url = URL.createObjectURL(file);
  const editing = byId("pfEdit").open;
  const status = byId("pfPhotoStatus");
  const controls = byId("pfEditForm").querySelectorAll("button");
  if (editing) {
    status.hidden = false;
    status.textContent = t("pf.photoSaving");
    controls.forEach(button => button.disabled = true);
  }
  try {
    const img = await pfLoadImage(url);
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 320;
    const side = Math.min(img.naturalWidth, img.naturalHeight);
    canvas.getContext("2d").drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, 320, 320);
    let quality = .88, out = canvas.toDataURL("image/jpeg", quality);
    while (out.length > 500000 && quality > .4) out = canvas.toDataURL("image/jpeg", quality -= .15);
    await pfStore({ avatar: out });
    byId("pfRemovePhoto").hidden = false;
    if (editing) status.textContent = t("pf.photoSaved");
    else pfToast(t("pf.photoSaved"));
  } catch (error) {
    const message = error instanceof TypeError ? t("pf.photoUseError") : error.message || t("pf.photoUseError");
    if (editing) status.textContent = message;
    else pfToast(message);
  } finally {
    if (editing) controls.forEach(button => button.disabled = false);
    URL.revokeObjectURL(url);
  }
}

// Un plan guardado en otra moneda (p. ej. importado de una copia) se enseñaba como «$» y, al guardar,
// su precio pasaba a dólares sin convertir. Se conserva la moneda que ya tenía.
function planCurrencyOptions(current) {
  const symbols = { USD: "$", EUR: "€" };
  const codes = ["USD", "EUR", ...(current && !["USD", "EUR"].includes(current) && SUPPORTED_CURRENCIES.includes(current) ? [current] : [])];
  const selected = codes.includes(current) ? current : "USD";
  return codes.map(code => `<option value="${code}"${code === selected ? " selected" : ""}>${symbols[code] || code}</option>`).join("");
}

function pfPlanRows() {
  const streams = state.data?.profile?.streams || [];
  byId("pfPlansEmpty").hidden = streams.length > 0;
  byId("pfPlans").innerHTML = streams.map((st, i) => {
    const saved = state.pfInfo.plans?.[st.name], detected = pfDetectedPlan(st);
    const catalog = PF_PLANS[st.service] || [];
    const known = saved && catalog.find(([label]) => label === saved.label);
    const choice = !saved ? "auto" : saved.label === PF_SKIP ? "skip" : known ? known[0] : "custom";
    const price = saved?.price ?? detected?.price ?? "";
    const shownCurrency = saved ? saved.currency : detected?.currency;
    const displayName = localizeServerName(st.name);
    const options = `<option value="auto"${choice === "auto" ? " selected" : ""}>${esc(t("pf.planAuto"))}</option>` +
      catalog.map(plan => `<option value="${esc(plan[0])}"${choice === plan[0] ? " selected" : ""}>${esc(plan[0])} · ${pfPlanPrice(plan)}</option>`).join("") +
      `<option value="custom"${choice === "custom" ? " selected" : ""}>${esc(t("pf.planCustom"))}</option><option value="skip"${choice === "skip" ? " selected" : ""}>${esc(t("pf.planSkip"))}</option>`;
    return `<div class="pf-plan" data-name="${esc(st.name)}" data-service="${st.service}">
      <span>${dot(PF_SERVICES[st.service].color())}${esc(displayName)}${detected ? `<small>${esc(t("pf.planDetected", { label: detected.label }))}</small>` : ""}</span>
      <select aria-label="${esc(t("pf.planSelectAria", { name: displayName }))}" data-plan-select="${i}">${options}</select>
      <input type="number" min="0" max="10000" step="0.01" inputmode="decimal" aria-label="${esc(t("pf.planPriceAria", { name: displayName }))}" value="${choice === "skip" ? "" : esc(price)}"${choice === "skip" ? " disabled" : ""}>
      <select aria-label="${esc(t("pf.planCurrencyAria", { name: displayName }))}"${choice === "skip" ? " disabled" : ""}>${planCurrencyOptions(shownCurrency)}</select>
    </div>`;
  }).join("");
}

function pfReadPlans() {
  const plans = { ...state.pfInfo.plans };
  for (const row of byId("pfPlans").querySelectorAll(".pf-plan")) {
    const [select, cur] = row.querySelectorAll("select");
    const input = row.querySelector("input");
    if (select.value === "auto") { delete plans[row.dataset.name]; continue; }
    if (select.value === "skip") { plans[row.dataset.name] = { label: PF_SKIP, price: 0, currency: "USD" }; continue; }
    const price = Number(input.value);
    if (input.value === "" || !Number.isFinite(price) || price < 0 || price > 10000) {
      throw new Error(t("pf.planPriceError", { name: localizeServerName(row.dataset.name) }));
    }
    plans[row.dataset.name] = { label: select.value === "custom" ? t("pf.planCustomLabel") : select.value, price, currency: cur.value };
  }
  return plans;
}

export async function pfOpenEdit(opener, focusPlans = false) {
  // Sin lo guardado, el formulario saldría vacío y al guardarlo se borrarían nombre, alias y planes.
  if (!state.pfInfoLoaded) await pfLoadInfo();
  if (!state.pfInfoLoaded) { pfToast(t("pf.loadInfoError")); return; }
  byId("pfNameInput").value = state.pfInfo.name || "";
  byId("pfHandleInput").value = state.pfInfo.handle || "";
  byId("pfRemovePhoto").hidden = !state.pfInfo.avatar;
  byId("pfPhotoStatus").hidden = false;
  byId("pfPhotoStatus").textContent = t("pf.photoInstant");
  byId("pfEditError").hidden = true;
  pfPlanRows();
  showChosDialog(byId("pfEdit"), opener);
  if (focusPlans) byId("pfPlans").querySelector("select")?.focus();
}

export async function pfSubmitEdit(event) {
  event.preventDefault();
  const name = byId("pfNameInput").value.trim(), handle = byId("pfHandleInput").value.trim().replace(/^@/, "");
  const error = byId("pfEditError");
  const fail = text => { error.textContent = text; error.hidden = false; };
  if (name.includes("@") || handle.includes("@")) return fail(t("pf.noEmailError"));
  if (handle && !/^[\p{L}\p{N}_.-]{1,24}$/u.test(handle)) return fail(t("pf.handleInvalid"));
  try {
    await pfStore({ name, handle, plans: pfReadPlans() });
    const opener = modalOpeners.get(byId("pfEdit"))?.opener;
    if (opener?.hidden) modalOpeners.set(byId("pfEdit"), { opener: byId(byId("pfConfigure").hidden ? "pfPlansBtn" : "pfConfigure") });
    byId("pfEdit").close();
    pfToast(t("pf.savedToast"));
  } catch (e) {
    fail(e instanceof TypeError ? t("pf.saveError") : e.message);
  }
}

export function pfLoadInfo() {
  return fetchProfileInfo().then(info => {
    if (!info) return;
    state.pfInfo = { plans: {}, ...info };
    state.pfInfoLoaded = true;
    if (state.view === "perfil") { rendered.delete(renderProfile); hooks.renderView(); }
  }).catch(() => {});
}
