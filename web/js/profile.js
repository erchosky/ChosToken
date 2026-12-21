// Fachada pública de la sección Mi perfil (re-exporta los módulos cohesivos e inicializa sus eventos).
import { t } from "./i18n.js";
import { confirmAction } from "./feedback.js";
import {
  state,
  hooks,
  rendered,
  byId,
  showChosDialog,
  dateKey,
} from "./state.js";
import {
  PF_PLANS,
  pfSave,
  pfShift,
  pfHasStreams,
  pfExpanded,
} from "./profile-constants.js";
import { pfDetectedPlan } from "./profile-data.js";
import {
  pfCalm,
  pfRotating,
  pfRotate,
  profileMotionVisible,
  syncProfileMotion,
} from "./profile-fun.js";
import {
  pfPlotInfo,
  pfHover,
  pfHideTip,
  renderProfilePlotView,
} from "./profile-plot.js";
import { renderProfileLevels } from "./profile-panels.js";
import {
  pfToast,
  pfStore,
  pfAvatarFrom,
  pfOpenEdit,
  pfSubmitEdit,
} from "./profile-edit.js";

export {
  PF_SERVICES,
  PF_PLANS,
  PF_SKIP,
  PF_LEVELS,
  PF_MILESTONES,
  PF_LEVEL_DEFS,
  pfWeekdays,
  pfEmptyCellColor,
  pfSave,
  pfDate,
  pfShift,
  pfDiff,
  pfDay,
  pfLongDay,
  pfAccount,
  pfPct,
  pfRate,
  pfDuration,
  pfMcpName,
  pfHasStreams,
  pfExpanded,
  pfFilterLabel,
} from "./profile-constants.js";

export {
  pfStreams,
  pfColor,
  pfCurrent,
  pfLevel,
  pfWater,
  pfCacheRate,
  pfCacheTier,
  pfRoiText,
  pfEvolution,
  pfWork,
  pfKpis,
  pfRecords,
  pfWindow,
  pfThresholds,
  pfLevelOf,
  pfCells,
  pfMonthMarks,
  pfMixParts,
} from "./profile-data.js";

export { pfFunLines, pfFunLine, syncProfileMotion } from "./profile-fun.js";
export { renderProfilePlot, renderProfilePlotView, pfHideTip } from "./profile-plot.js";
export {
  renderProfileLevels,
  renderProfileFilters,
  renderProfilePeriods,
  renderProfileMix,
  renderProfile,
  renderProfileUsage,
  renderProfileRows,
  renderProfileActivity,
  renderProfileProjects,
  renderProfileModels,
} from "./profile-panels.js";
export { pfToast, pfLoadImage, pfLoadInfo } from "./profile-edit.js";

function initProfilePlotEvents() {
  const plot = byId("pfPlot");
  plot.addEventListener("mousemove", pfHover);
  plot.addEventListener("mouseleave", pfHideTip);
  plot.addEventListener("blur", pfHideTip);
  plot.addEventListener("scroll", () => { if (!pfPlotInfo?.selected) pfHideTip(); });
  plot.addEventListener("click", pfHover);
  plot.addEventListener("keydown", event => {
    if (!pfPlotInfo || event.altKey || event.ctrlKey || event.metaKey) return;
    const box = event.currentTarget, info = pfPlotInfo;
    const arrows = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
    if (arrows[event.key] === undefined && !["Home", "End"].includes(event.key)) return;
    event.preventDefault();
    info.targets ??= box.querySelectorAll("[data-k], [data-w]");
    const last = (info.points || info.targets).length - 1;
    if (last < 0) return;
    const index = event.key === "Home" ? 0 : event.key === "End" ? last
      : Math.max(0, Math.min(last, (info.index ?? last) + arrows[event.key]));
    const target = info.points ? byId("pfHit") : info.targets[index];
    const area = box.getBoundingClientRect();
    let rect = target.getBoundingClientRect();
    if (rect.left < area.left || rect.right > area.right) {
      box.scrollLeft += rect.left - area.left - area.width / 2;
      rect = target.getBoundingClientRect();
    }
    info.index = index;
    pfHover({
      target,
      clientX: rect.left + rect.width * (info.points ? index / Math.max(1, last) : .5),
      clientY: rect.top + rect.height / 2,
    });
    if (!info.points) {
      info.selected = target;
      target.classList.add("pf-point");
    }
  });
}

function initProfileEditEvents() {
  byId("pfAvatar").addEventListener("click", () => byId("pfFile").click());
  byId("pfFile").addEventListener("change", e => { pfAvatarFrom(e.target.files[0]); e.target.value = ""; });
  byId("pfEditBtn").addEventListener("click", e => pfOpenEdit(e.currentTarget));
  byId("pfEditForm").addEventListener("submit", pfSubmitEdit);
  byId("pfCancel").addEventListener("click", () => byId("pfEdit").close());
  byId("pfChangePhoto").addEventListener("click", () => byId("pfFile").click());
  byId("pfRemovePhoto").addEventListener("click", async () => {
    if (!await confirmAction("pf.removePhoto", "ui.confirmPhoto")) return;
    const status = byId("pfPhotoStatus");
    status.hidden = false;
    try {
      await pfStore({ avatar: null });
      byId("pfRemovePhoto").hidden = true;
      byId("pfChangePhoto").focus({ preventScroll: true });
      status.textContent = t("pf.photoRemoved");
    } catch { status.textContent = t("pf.saveError"); }
  });
  byId("pfPlans").addEventListener("input", e => {
    if (e.target.matches("[data-plan-select]")) return;
    const select = e.target.closest(".pf-plan").querySelector("[data-plan-select]");
    if (select.value === "auto") select.value = "custom";
  });
  byId("pfPlans").addEventListener("change", e => {
    const select = e.target.closest("[data-plan-select]");
    if (!select) return;
    const row = select.closest(".pf-plan");
    const [, cur] = row.querySelectorAll("select");
    const input = row.querySelector("input");
    const found = (PF_PLANS[row.dataset.service] || []).find(([label]) => label === select.value);
    input.disabled = cur.disabled = select.value === "skip";
    if (select.value === "skip") input.value = "";
    else if (select.value === "auto") {
      const stream = state.data.profile.streams.find(st => st.name === row.dataset.name);
      const detected = stream ? pfDetectedPlan(stream) : null;
      input.value = detected?.price ?? "";
      cur.value = detected?.currency || "USD";
    } else if (found) { input.value = found[1]; cur.value = found[2] || "USD"; }
    else if (select.value === "custom") input.focus();
  });
}

function initProfileFilterEvents() {
  byId("pfServices").addEventListener("click", e => {
    const chip = e.target.closest("[data-pfsvc]");
    if (!chip) return;
    const s = chip.dataset.pfsvc;
    if (!s) { state.pfState.services = []; state.pfState.off = []; }
    else if (state.pfState.services.includes(s)) state.pfState.services = state.pfState.services.filter(x => x !== s);
    else state.pfState.services = [...state.pfState.services, s];
    const present = new Set((state.data.profile?.streams || []).map(st => st.service));
    if (state.pfState.services.length >= present.size) state.pfState.services = [];
    pfSave();
    hooks.renderView();
  });
  byId("pfAccounts").addEventListener("click", e => {
    const chip = e.target.closest("[data-pfacc]");
    if (!chip) return;
    const name = chip.dataset.pfacc;
    const service = (state.data.profile?.streams || []).find(st => st.name === name)?.service;
    const siblings = (state.data.profile?.streams || []).filter(st => st.service === service).map(st => st.name);
    if (state.pfState.off.includes(name)) state.pfState.off = state.pfState.off.filter(x => x !== name);
    else if (siblings.filter(n => n !== name && !state.pfState.off.includes(n)).length) state.pfState.off = [...state.pfState.off, name];
    else { pfToast(t("pf.keepOneAccount")); return; }
    pfSave();
    hooks.renderView();
  });
  byId("pfPeriod").addEventListener("change", e => {
    state.pfStoredLocally = true;
    state.pfState.period = e.target.value;
    const customBar = byId("pfCustomBar");
    if (customBar) {
      customBar.hidden = state.pfState.period !== "custom";
      if (!customBar.hidden) {
        const todayIso = state.data?.profile?.today || dateKey(new Date());
        if (!byId("pfFrom").value) byId("pfFrom").value = state.pfCustomRange?.from || pfShift(todayIso, -14);
        if (!byId("pfTo").value) byId("pfTo").value = state.pfCustomRange?.to || todayIso;
        state.pfCustomRange = { from: byId("pfFrom").value, to: byId("pfTo").value };
      }
    }
    pfSave(true);
    hooks.renderView();
  });
  byId("pfCustomApply")?.addEventListener("click", () => {
    const from = byId("pfFrom")?.value;
    const to = byId("pfTo")?.value;
    if (!from || !to) { pfToast(t("chart.rangeIncomplete")); return; }
    state.pfState.period = "custom";
    state.pfCustomRange = { from, to };
    pfSave();
    hooks.renderView();
  });
  byId("pfCompareToggle")?.addEventListener("change", e => {
    const box = byId("pfCompareFields");
    if (box) box.hidden = !e.currentTarget.checked;
    state.pfCompareMonths = e.currentTarget.checked
      ? { a: byId("pfCompareA")?.value || "", b: byId("pfCompareB")?.value || "" }
      : null;
    hooks.renderView();
  });
  for (const id of ["pfCompareA", "pfCompareB"]) {
    byId(id)?.addEventListener("change", () => {
      if (byId("pfCompareToggle")?.checked) {
        state.pfCompareMonths = { a: byId("pfCompareA")?.value || "", b: byId("pfCompareB")?.value || "" };
        hooks.renderView();
      }
    });
  }
}

export function initProfile({ onExport, onCopy }) {
  // Curvas decorativas del fondo de la cabecera (una sola vez).
  byId("pfRibbon").innerHTML = Array.from({ length: 16 }, (_, i) =>
    `<path d="M0 85 C245 80 350 ${-25 + 6 * i} 480 ${22 + 4 * i} C650 ${86 + 5 * i} 650 ${100 - 5 * i} 795 ${47 - 2 * i} S1010 ${-20 + 7 * i} 1120 ${84 - 6 * i}"/>`
  ).join("");

  for (const [id] of pfRotating) {
    const el = byId(id);
    const next = () => { pfRotate(); syncProfileMotion(true); };
    el.addEventListener("click", next);
    el.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); next(); } });
  }
  pfCalm.addEventListener("change", syncProfileMotion);

  byId("pfBadge").addEventListener("click", event => {
    renderProfileLevels();
    showChosDialog(byId("pfLevels"), event.currentTarget);
  });
  for (const list of ["Projects", "Models"]) {
    byId("pfMore" + list).addEventListener("click", e => {
      const button = e.currentTarget;
      button.setAttribute("aria-expanded", String(!pfExpanded(list)));
      hooks.renderView();
      if (!pfExpanded(list)) button.scrollIntoView({ block: "nearest" });
    });
  }
  byId("pfProjectSort").addEventListener("change", () => hooks.renderView());
  document.querySelectorAll("[data-pfsort]").forEach(button => button.addEventListener("click", () => {
    const field = button.dataset.pfsort;
    state.pfModelSort.ascending = field === state.pfModelSort.field ? !state.pfModelSort.ascending : ["name", "perOut"].includes(field);
    state.pfModelSort.field = field;
    hooks.renderView();
  }));
  byId("pfDetailsToggle").addEventListener("click", e => {
    const expanded = byId("pfSummary").classList.toggle("expanded");
    e.currentTarget.setAttribute("aria-expanded", String(expanded));
    const span = e.currentTarget.querySelector("span");
    span.dataset.i18n = expanded ? "pf.hideDetails" : "pf.viewDetails";
    span.textContent = t(span.dataset.i18n);
  });
  const pfTabs = [...document.querySelectorAll(".pf-tabs [role=tab]")];
  function pfSelectTab(tab) {
    const strip = tab.parentElement;
    const stripStyle = getComputedStyle(strip);
    const stickyTop = parseFloat(stripStyle.top) || 0;
    const pinned = stripStyle.position === "sticky" && strip.getBoundingClientRect().top <= stickyTop + 1;
    pfHideTip();
    for (const button of pfTabs) {
      const active = button === tab;
      button.setAttribute("aria-selected", String(active));
      button.tabIndex = active ? 0 : -1;
      byId(button.getAttribute("aria-controls")).hidden = !active;
    }
    hooks.renderView();
    if (pinned) {
      const panel = byId(tab.getAttribute("aria-controls"));
      window.scrollBy(0, panel.getBoundingClientRect().top - stickyTop - strip.offsetHeight - 12);
    }
  }
  pfTabs.forEach((tab, i) => {
    tab.addEventListener("click", () => pfSelectTab(tab));
    tab.addEventListener("keydown", event => {
      const n = pfTabs.length;
      const target = { ArrowLeft: (i + n - 1) % n, ArrowRight: (i + 1) % n, Home: 0, End: n - 1 }[event.key];
      if (target === undefined) return;
      event.preventDefault();
      pfTabs[target].focus();
      pfSelectTab(pfTabs[target]);
    });
  });
  byId("pfToggleAccounts").addEventListener("click", e => {
    const panel = byId("pfAccounts");
    panel.hidden = !panel.hidden;
    e.currentTarget.setAttribute("aria-expanded", String(!panel.hidden));
  });
  for (const id of ["pfPlansBtn", "pfConfigure", "pfAdvisorConfig"]) {
    byId(id).addEventListener("click", e => pfOpenEdit(e.currentTarget, true));
  }
  byId("pfPlanVerdict").addEventListener("click", () => {
    const usageTab = byId("pfUsageTab");
    if (usageTab.getAttribute("aria-selected") !== "true") pfSelectTab(usageTab);
    const advisor = byId("pfAdvisor");
    advisor.open = true;  // el veredicto lleva al detalle: se despliega aunque estuviera plegado
    advisor.scrollIntoView({ behavior: pfCalm.matches ? "auto" : "smooth", block: "nearest" });
  });

  initProfileEditEvents();
  byId("pfExport").addEventListener("click", onExport);
  byId("pfCopy").hidden = !(window.ClipboardItem && navigator.clipboard?.write);
  byId("pfCopy").addEventListener("click", onCopy);
  initProfileFilterEvents();
  document.querySelectorAll("[data-pfmode]").forEach(b => b.addEventListener("click", () => {
    state.pfState.mode = b.dataset.pfmode;
    pfSave();
    hooks.renderView();
  }));
  document.querySelectorAll("[data-pfmix]").forEach(b => b.addEventListener("click", () => {
    state.pfState.mix = b.dataset.pfmix;
    pfSave();
    hooks.renderView();
  }));
  initProfilePlotEvents();
  document.addEventListener("pointerdown", e => {
    if (!byId("pfTip").hidden && !byId("pfPlot").contains(e.target)) pfHideTip();
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") pfHideTip(); });
  byId("pfDaily").addEventListener("toggle", () => {
    if (state.view === "perfil" && byId("pfDaily").open) hooks.renderView();
  });
  let pfResize;
  window.addEventListener("resize", () => {
    clearTimeout(pfResize);
    if (!profileMotionVisible()) { rendered.delete(renderProfilePlotView); return; }
    pfResize = setTimeout(() => {
      rendered.delete(renderProfilePlotView);
      if (state.view === "perfil" && state.pfLast && !byId("pfUsagePanel").hidden) hooks.renderView();
    }, 150);
  });
}
