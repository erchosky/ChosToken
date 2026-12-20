// Vista de Proyectos: búsqueda, ordenación y filtro por herramienta.
import { t, getLocale } from "./i18n.js";
import {
  state,
  hooks,
  byId,
  esc,
  markButtons,
  toolColor,
  dot,
  compact,
  moneySpan,
  localizeServerName,
} from "./state.js";

export function renderProjects() {
  const data = state.data;
  const locale = getLocale();
  const all = data.projects || [];
  const projects = state.projectTool
    ? data.projectsByTool?.[state.projectTool] ??
      all.filter(p => p.tools.some(item => item.tool.toLowerCase().startsWith(state.projectTool)))
    : all;
  const query = byId("query").value.trim().toLocaleLowerCase(locale);
  const sort = byId("sort").value;
  const list = projects.filter(p => [p.name, ...p.models, ...p.tools.map(item => item.tool)]
    .some(value => value.toLocaleLowerCase(locale).includes(query)));
  list.sort((a, b) => sort === "name" ? a.name.localeCompare(b.name, locale)
    : ((b[sort] ?? -Infinity) - (a[sort] ?? -Infinity)) || b.tokens - a.tokens);
  byId("projectCount").textContent = !projects.length
    ? (state.projectTool ? t("projects.noneTool") : t("projects.none"))
    : !list.length
      ? t("projects.noMatch")
      : t("projects.count", { shown: list.length, total: projects.length });
  byId("projectTable").hidden = !list.length;
  const top = projects[0]?.tokens || 1;
  byId("projRows").innerHTML = list.map(p => `<tr>
    <td class="p" title="${esc(p.path || "")}"><b>${esc(p.name)}</b><small>${esc(p.models.join(" · "))}</small>
      <div class="seg" style="width:${Math.max(3, 100 * p.tokens / top)}%">${p.tools.map(item =>
        `<div style="flex:${item.tokens};background:${toolColor(item.tool)}"></div>`).join("")}</div></td>
    <td data-label="${esc(t("common.today"))}">${p.today ? compact(p.today) : "—"}</td>
    <td data-label="${esc(t("common.days30"))}"><b>${compact(p.tokens)}</b></td><td data-label="${esc(t("common.apiValue"))}">${moneySpan(p, "30")}</td>
    <td class="t">${p.tools.map(item => `${dot(toolColor(item.tool))}${esc(localizeServerName(item.tool))} ${compact(item.tokens)}`).join("<br>")}</td>
  </tr>`).join("");
}

export function initProjects() {
  byId("query").addEventListener("input", () => hooks.renderView());
  byId("sort").addEventListener("change", () => hooks.renderView());
  byId("projectTools").addEventListener("click", event => {
    const button = event.target.closest("[data-projecttool]");
    if (!button) return;
    state.projectTool = button.dataset.projecttool;
    markButtons("projecttool", state.projectTool);
    hooks.renderView();
  });
}
