"""Agregación de uso, costes, huella ambiental, proyectos y racha."""

from __future__ import annotations

import collections
import datetime as dt
from itertools import chain, groupby
import os

from chostoken import impact, pricing, profile as profile_mod, utils

# Orden canónico de familias en todo el panel (Anthropic primero).
_FAMILY_ORDER = {"anthropic": 0, "openai": 1, "gemini": 2}
SESSIONS_SHOWN = 6  # sesiones que enseña el panel en el detalle de un proyecto o de un día


def _group_rows(sources, today: str):
    """Agrupa filas iguales (día, familia, herramienta, modelo, carpeta) en una sola pasada."""
    groups: dict[tuple, list] = {}
    folders_meta: dict[str, tuple] = {}
    project_sessions: dict[str, dict] = {}
    model_names: dict[str, str] = {}
    activity: set[str] = set()
    last_models: dict[str, tuple] = {}
    _impact_of = impact.impact_of
    _norm_path = utils.normalize_project_path
    _proj_key = utils.project_key
    _proj_name = utils.project_name
    _model_disp = profile_mod.model_display

    for row in chain.from_iterable(sources):
        day = row[0]
        if not day or day > today:
            continue
        activity.add(day)
        family, tool, model, tokens, folder, cost = row[1], row[2], row[3], row[4], row[5], row[6]
        imp = row[7] if len(row) > 7 and row[7] is not None else _impact_of(family, model, None, tokens)
        meta = row[8] if len(row) > 8 and isinstance(row[8], tuple) else None
        breakdown = meta[2] if meta and len(meta) >= 3 else None
        if meta and meta[0] and not (len(meta) > 3 and meta[3]):  # el modelo de un subagente no es el elegido
            latest = last_models.get(tool)
            if latest is None or meta[0] >= latest[0]:
                last_models[tool] = (meta[0], model)
        key = (day, family, tool, model, folder)
        group = groups.get(key)
        if group is None:
            group = groups[key] = [0, 0.0, False, 0, False, 0.0, 0.0, 0.0, 0, 0, 0, 0]
        group[0] += tokens
        if cost is None:
            group[3] += tokens
            group[4] = True
        else:
            group[1] += cost
            group[2] = True
        group[5] += imp[0]
        group[6] += imp[1]
        group[7] += imp[2]
        if breakdown and len(breakdown) >= 4:
            group[8] += breakdown[0]
            group[9] += breakdown[1]
            group[10] += breakdown[2]
            group[11] += breakdown[3]
        if meta and meta[0] and meta[1]:
            fmeta = folders_meta.get(folder)
            if fmeta is None:
                clean_f = _norm_path(folder)
                fmeta = folders_meta[folder] = (clean_f, _proj_key(clean_f), _proj_name(clean_f))
            pkey_m = fmeta[1]
            sess_key = (meta[1], tool)
            ps_map = project_sessions.get(pkey_m)
            if ps_map is None:
                ps_map = project_sessions[pkey_m] = {}
            disp_m = model_names.get(model)
            if disp_m is None:
                disp_m = model_names[model] = _model_disp(model)
            rows = ps_map.get(sess_key)
            if rows is None:
                rows = ps_map[sess_key] = []
            rows.append((meta[0], day, tokens, disp_m, meta[4] if len(meta) > 4 else 1))
    return groups, folders_meta, project_sessions, model_names, activity, last_models


def _add_group_cost(entry, day, cutoff, today, priced, cost, tokens, missing, unpriced):
    if unpriced:
        utils.add_cost(entry, day, cutoff, today, None, missing)
    if priced:
        utils.add_cost(entry, day, cutoff, today, cost, tokens - missing)


def _compute_streak(activity: set[str], today: str) -> int:
    streak, cursor = 0, dt.date.today()
    if today not in activity:
        cursor -= dt.timedelta(days=1)
    while cursor.isoformat() in activity:
        streak += 1
        cursor -= dt.timedelta(days=1)
    return streak


def _disambiguate_projects(projects: dict, all_projects: dict) -> None:
    repeated = collections.Counter(p["name"] for p in projects.values())
    for item in projects.values():
        if repeated[item["name"]] > 1:
            item["name"] = item["name"] + " · " + (os.path.basename(os.path.dirname(item["path"])) or "raíz")
    repeated_all = collections.Counter(p["name"] for p in all_projects.values())
    for pkey, item in all_projects.items():
        if pkey in projects:
            item["name"] = projects[pkey]["name"]
        elif repeated_all[item["name"]] > 1:
            item["name"] = item["name"] + " · " + (os.path.basename(os.path.dirname(item["path"])) or "raíz")
    # Si dos carpetas siguen con el mismo nombre (…/x/app y …/y/x/app), el panel abría el detalle de la
    # primera al pulsar la segunda: se añade una marca corta y anónima de su ruta.
    for group in (projects, all_projects):
        still = collections.Counter(p["name"] for p in group.values())
        for pkey, item in group.items():
            if still[item["name"]] > 1:
                item["name"] += " · " + (utils.file_mark(item["path"] or pkey) or "0000")[:4]
    for pkey, item in all_projects.items():
        if pkey in projects:
            item["name"] = projects[pkey]["name"]


def _project_row(project: dict) -> dict:
    return dict(
        {key: value for key, value in project.items() if key != "path"},
        tools=sorted(({"tool": tool, "tokens": tokens} for tool, tokens in project["tools"].items()),
                     key=lambda item: -item["tokens"]),
        models=sorted(project["models"], key=project["models"].get, reverse=True)[:3],
    )


def _session_row(rows: list, tool: str) -> list:
    """[día, inicio, segundos activos, tokens, mensajes, modelo principal, herramienta] de unas filas ya ordenadas."""
    active, tokens, messages, models = 0, 0, 0, {}
    previous = None
    for moment, _, toks, model, sent in rows:
        messages += sent
        if previous is not None and moment - previous <= profile_mod.ACTIVE_GAP_SECONDS:
            active += moment - previous
        previous = moment
        tokens += toks
        models[model] = models.get(model, 0) + toks
    return [rows[0][1], rows[0][0], active, tokens, messages, max(models, key=models.get), tool]


def _longest_by_service(rows: list) -> list:
    """Las más largas de cada servicio: el panel filtra por herramienta después y no puede quedarse sin ninguna."""
    rows.sort(key=lambda s: (-s[2], -s[3]))
    taken: collections.Counter = collections.Counter()
    out = []
    for row in rows:
        service = profile_mod.service_of(row[6])
        if taken[service] < SESSIONS_SHOWN:
            taken[service] += 1
            out.append(row)
    return out


def _project_session_rows(sessions: dict, today: str) -> dict:
    """Sesiones más largas de cada periodo del panel, contando solo lo que pasó dentro de él.

    Antes se guardaban las 8 más largas de todo el historial y el panel las filtraba por fecha: con «7 d»
    podía decir que no había ninguna. Un periodo igual que el siguiente más amplio no se repite."""
    if not sessions:
        return {}
    whole = []
    for (_, tool), rows in sessions.items():
        rows.sort()
        whole.append((rows, tool, _session_row(rows, tool)))
    out = {"all": _longest_by_service([row for _, _, row in whole])}
    end = dt.date.fromisoformat(today)
    wider = out["all"]
    for days in (90, 30, 7, 1):
        cutoff = (end - dt.timedelta(days=days - 1)).isoformat()
        inside = []
        for rows, tool, row in whole:
            if row[0] >= cutoff:
                inside.append(row)
            elif rows[-1][1] >= cutoff:
                inside.append(_session_row([r for r in rows if r[1] >= cutoff], tool))
        found = _longest_by_service(inside)
        if found != wider:
            out[str(days)] = found
        wider = found
    return out


def _day_sessions(project_sessions: dict, positions: dict) -> dict:
    """Por día: cuántas sesiones hubo y las que más tokens gastaron, con la posición de su proyecto en el índice."""
    counted: dict[str, set] = {}
    found: dict[str, list] = {}
    for pkey, sessions in project_sessions.items():
        position = positions.get(pkey)
        if position is None:
            continue
        for key, rows in sessions.items():
            rows.sort()
            for day, chunk in groupby(rows, key=lambda r: r[1]):
                counted.setdefault(day, set()).add(key)
                found.setdefault(day, []).append([position, *_session_row(list(chunk), key[1])[1:]])
    return {day: {"count": len(counted[day]),
                  "top": sorted(rows, key=lambda s: (-s[3], -s[2]))[:SESSIONS_SHOWN]}
            for day, rows in sorted(found.items())}


def _project_mcp(activity, today: str) -> dict:
    """Llamadas a servidores MCP por proyecto, día y herramienta. Los eventos repetidos cuentan una vez."""
    out: dict[str, dict] = {}
    seen, keys = set(), {}
    for tool, kind, epoch, extra, uid, _, *repeated in chain.from_iterable(activity):
        if kind != "t" or not epoch or not extra or not extra[1] or len(extra) < 4 or (tool, uid) in seen:
            continue
        seen.add((tool, uid))
        day = utils.local_day_epoch(epoch)
        if day > today:
            continue
        folder = extra[3]
        pkey = keys.get(folder)
        if pkey is None:
            pkey = keys[folder] = utils.project_key(utils.normalize_project_path(folder))
        servers = out.setdefault(pkey, {}).setdefault(day, {}).setdefault(tool, {})
        servers[extra[1]] = servers.get(extra[1], 0) + (repeated[0] if repeated else 1)
    return out


def _project_index_row(pkey: str, project: dict, project_sessions: dict, project_mcp: dict, today: str) -> dict:
    return {
        "name": project["name"],
        "tokens": project["tokens"],
        "total": project["total"],
        "today": project["today"],
        "last": project["last"],
        "cost": project.get("cost"),
        "cost30": project.get("cost30"),
        "costToday": project.get("costToday"),
        "pricedTokens": project.get("pricedTokens", 0),
        "unpricedTokens": project.get("unpricedTokens", 0),
        "pricedTokens30": project.get("pricedTokens30", 0),
        "unpricedTokens30": project.get("unpricedTokens30", 0),
        "tools": sorted(({"tool": tool, "tokens": tokens} for tool, tokens in project["tools"].items()),
                        key=lambda item: -item["tokens"]),
        "models": sorted(project["models"], key=project["models"].get, reverse=True)[:5],
        "modelTokens": dict(sorted(project["models"].items(), key=lambda kv: -kv[1])[:10]),
        "byDay": {d: [v[0], round(v[1], 6), v[2], v[3], v[4], v[5], v[6]]
                  for d, v in sorted(project["byDay"].items())},
        "byDayTools": dict(sorted(project["byDayTools"].items())),
        "byDayToolCost": {d: {tool: [round(v[0], 6), v[1]] for tool, v in tools.items()}
                          for d, tools in sorted(project["byDayToolCost"].items())},
        "byDayModels": dict(sorted(project["byDayModels"].items())),
        "inputTokens": project["inputTokens"],
        "outputTokens": project["outputTokens"],
        "cacheRead": project["cacheRead"],
        "cacheWrite": project["cacheWrite"],
        "byDayMcp": dict(sorted((project_mcp.get(pkey) or {}).items())),
        "sessions": _project_session_rows(project_sessions.get(pkey) or {}, today),
    }


def _build_projects_by_tool(ranked_projects: list[dict]) -> dict[str, list[dict]]:
    """Indexa los 12 principales proyectos por servicio en una sola pasada."""
    buckets: dict[str, list[tuple[int, dict]]] = {
        "claude": [], "codex": [], "antigravity": [], "gemini": [],
    }
    _svc = profile_mod.service_of
    for proj in ranked_projects:
        per_svc: dict[str, int] = {}
        for tool, toks in proj["tools"].items():
            svc = _svc(tool)
            per_svc[svc] = per_svc.get(svc, 0) + toks
        for svc, toks in per_svc.items():
            if svc in buckets:
                buckets[svc].append((toks, proj))
    out: dict[str, list[dict]] = {}
    for svc, items in buckets.items():
        items.sort(key=lambda pair: -pair[0])
        out[svc] = [_project_row(proj) for _, proj in items[:12]]
    return out


def usage_summary(sources, events=()) -> dict:
    """Agrega totales diarios, modelos, herramientas, costes, huella ambiental y proyectos.

    `events` son las listas de actividad de cada lector (`utils._activity`): dan los MCP de cada proyecto."""
    cutoff = utils.period_start()
    today = dt.datetime.now().strftime("%Y-%m-%d")
    groups, folders, project_sessions, model_names, activity, last_models = _group_rows(sources, today)

    by_day: dict[str, dict[str, int]] = {}
    tool_days: dict[str, dict[str, list]] = {}
    totals: dict[str, int] = {}
    models: dict[tuple, dict] = {}
    tools: dict[str, dict] = {}
    projects: dict[str, dict] = {}
    all_projects: dict[str, dict] = {}
    cost_total = {"cost": 0.0, "cost30": 0.0, "costToday": 0.0}
    day_costs: dict[str, dict] = {}
    impact_total = {"wh30": 0.0, "whToday": 0.0, "waterDirectMl30": 0.0, "waterDirectMlToday": 0.0,
                    "waterTotalMl30": 0.0, "waterTotalMlToday": 0.0}
    impact_by_day: dict[str, dict[str, float]] = {}
    impact_by_family: dict[str, dict] = {}
    _norm_path = utils.normalize_project_path
    _proj_key = utils.project_key
    _proj_name = utils.project_name
    _model_disp = profile_mod.model_display

    for (day, family, tool, model, folder), group in groups.items():
        tokens, cost, priced, missing, unpriced, wh, water_direct, water_total, b_in, b_out, b_cr, b_cw = group
        dc = day_costs.get(day)
        if dc is None:
            dc = day_costs[day] = {"cost": 0.0}
        _add_group_cost(dc, day, cutoff, today, priced, cost, tokens, missing, unpriced)
        day_imp = impact_by_day.get(day)
        if day_imp is None:
            day_imp = impact_by_day[day] = {"wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0}
        day_imp["wh"] += wh
        day_imp["waterDirectMl"] += water_direct
        day_imp["waterTotalMl"] += water_total
        fam_imp = impact_by_family.get(family)
        if fam_imp is None:
            fam_imp = impact_by_family[family] = {
                "family": family, "label": utils.LABELS.get(family, family.title()),
                "tokens": 0, "wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0, "byDay": {},
            }
        fam_day = fam_imp["byDay"].get(day)
        if fam_day is None:
            fam_day = fam_imp["byDay"][day] = [0, 0.0, 0.0, 0.0]
        fam_day[0] += tokens
        fam_day[1] += wh
        fam_day[2] += water_direct
        fam_day[3] += water_total
        daily = by_day.get(day)
        if daily is None:
            daily = by_day[day] = {}
        daily[family] = daily.get(family, 0) + tokens
        # Lo mismo por herramienta y cuenta: es lo que deja elegir en el gráfico qué cuentas se ven.
        tool_day = tool_days.setdefault(tool, {}).get(day)
        if tool_day is None:
            tool_day = tool_days[tool][day] = [0, 0.0, 0, 0.0, 0.0, 0.0]
        tool_day[0] += tokens
        tool_day[1] += cost if priced else 0
        tool_day[2] += missing
        tool_day[3] += wh
        tool_day[4] += water_direct
        tool_day[5] += water_total

        fmeta = folders.get(folder)
        if fmeta is None:
            clean_folder = _norm_path(folder)
            fmeta = folders[folder] = (clean_folder, _proj_key(clean_folder), _proj_name(clean_folder))
        clean_folder, pkey, name = fmeta
        disp_model = model_names.get(model)
        if disp_model is None:
            disp_model = model_names[model] = _model_disp(model)
        ap = all_projects.get(pkey)
        if ap is None:
            ap = all_projects[pkey] = {
                "name": name, "path": clean_folder, "tokens": 0, "today": 0, "total": 0,
                "tools": {}, "models": {}, "last": day,
                "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
                "byDay": {}, "byDayTools": {}, "byDayToolCost": {}, "byDayModels": {},
                "inputTokens": 0, "outputTokens": 0, "cacheRead": 0, "cacheWrite": 0,
            }
        _add_group_cost(ap, day, cutoff, today, priced, cost, tokens, missing, unpriced)
        ap["total"] += tokens
        if day >= cutoff:
            ap["tokens"] += tokens
        if day == today:
            ap["today"] += tokens
        ap["tools"][tool] = ap["tools"].get(tool, 0) + tokens
        ap["models"][disp_model] = ap["models"].get(disp_model, 0) + tokens
        if day > ap["last"]:
            ap["last"] = day
        ap["inputTokens"] += b_in
        ap["outputTokens"] += b_out
        ap["cacheRead"] += b_cr
        ap["cacheWrite"] += b_cw
        pday = ap["byDay"].get(day)
        if pday is None:
            pday = ap["byDay"][day] = [0, 0.0, 0, 0, 0, 0, 0]
        pday[0] += tokens
        if priced:
            pday[1] += cost
        if unpriced:
            pday[2] += missing
        pday[3] += b_in
        pday[4] += b_out
        pday[5] += b_cr
        pday[6] += b_cw
        dt_map = ap["byDayTools"].get(day)
        if dt_map is None:
            dt_map = ap["byDayTools"][day] = {}
        dt_map[tool] = dt_map.get(tool, 0) + tokens
        # Coste real por herramienta: al filtrar Proyectos por servicio, repartir el coste del día en
        # proporción a los tokens daba a un servicio barato el precio de otro caro (y viceversa).
        tc_map = ap["byDayToolCost"].get(day)
        if tc_map is None:
            tc_map = ap["byDayToolCost"][day] = {}
        tool_cost = tc_map.get(tool)
        if tool_cost is None:
            tool_cost = tc_map[tool] = [0.0, 0]
        if priced:
            tool_cost[0] += cost
        if unpriced:
            tool_cost[1] += missing
        dm_map = ap["byDayModels"].get(day)
        if dm_map is None:
            dm_map = ap["byDayModels"][day] = {}
        dm_map[disp_model] = dm_map.get(disp_model, 0) + tokens

        if day < cutoff:
            continue
        _add_group_cost(cost_total, day, cutoff, today, priced, cost, tokens, missing, unpriced)
        impact_total["wh30"] += wh
        impact_total["waterDirectMl30"] += water_direct
        impact_total["waterTotalMl30"] += water_total
        fam_imp["tokens"] += tokens
        fam_imp["wh"] += wh
        fam_imp["waterDirectMl"] += water_direct
        fam_imp["waterTotalMl"] += water_total
        if day == today:
            impact_total["whToday"] += wh
            impact_total["waterDirectMlToday"] += water_direct
            impact_total["waterTotalMlToday"] += water_total
        project = projects.get(pkey)
        if project is None:
            project = projects[pkey] = {
                "name": name, "path": clean_folder, "tokens": 0, "today": 0,
                "tools": {}, "models": {}, "last": day,
                "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
            }
        _add_group_cost(project, day, cutoff, today, priced, cost, tokens, missing, unpriced)
        project["tokens"] += tokens
        project["tools"][tool] = project["tools"].get(tool, 0) + tokens
        project["models"][disp_model] = project["models"].get(disp_model, 0) + tokens
        if day > project["last"]:
            project["last"] = day
        if day == today:
            project["today"] += tokens
        totals[family] = totals.get(family, 0) + tokens
        mkey = (model, tool)
        entry = models.get(mkey)
        if entry is None:
            entry = models[mkey] = {
                "model": model, "tool": tool, "family": family, "tokens": 0, "today": 0,
                "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
                "wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0,
            }
        _add_group_cost(entry, day, cutoff, today, priced, cost, tokens, missing, unpriced)
        entry["tokens"] += tokens
        entry["wh"] += wh
        entry["waterDirectMl"] += water_direct
        entry["waterTotalMl"] += water_total
        tool_entry = tools.get(tool)
        if tool_entry is None:
            tool_entry = tools[tool] = {
                "tool": tool, "tokens": 0, "today": 0, "days": set(),
                "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
            }
        _add_group_cost(tool_entry, day, cutoff, today, priced, cost, tokens, missing, unpriced)
        tool_entry["tokens"] += tokens
        tool_entry["days"].add(day)
        if day == today:
            entry["today"] += tokens
            tool_entry["today"] += tokens

    streak = _compute_streak(activity, today)
    _disambiguate_projects(projects, all_projects)
    for entry in chain(models.values(), tools.values(), projects.values(), all_projects.values(), day_costs.values(), (cost_total,)):
        utils.finalize_cost(entry)

    ranked_projects = sorted(projects.values(), key=lambda p: -p["tokens"])
    ranked_all_projects = sorted(all_projects.items(), key=lambda kv: (-kv[1]["tokens"], -kv[1]["total"]))

    project_mcp = _project_mcp(events, today)
    return {
        "spend": {
            "providers": [{"provider": f, "label": utils.LABELS.get(f, f.title()), "tokens": t}
                          for f, t in sorted(totals.items(), key=lambda kv: (_FAMILY_ORDER.get(kv[0], 9), -kv[1])) if t > 0],
            "days": [{"date": d, "providers": [{"provider": f, "tokens": t} for f, t in fams.items()]}
                     for d, fams in sorted(by_day.items())],
            "tools": {tool: {d: [v[0], round(v[1], 6), v[2], *(round(n, 3) for n in v[3:])] for d, v in sorted(days.items())}
                      for tool, days in sorted(tool_days.items())},
        },
        "models": sorted(models.values(), key=lambda m: -m["tokens"])[:8],
        "tools": [dict({k: v for k, v in t.items() if k != "days"}, activeDays=len(t["days"]))
                  for t in sorted(tools.values(), key=lambda t: -t["tokens"])],
        "cost": {"cost30": cost_total["cost30"], "today": cost_total["costToday"],
                 "byDay": {day: entry["cost"] for day, entry in day_costs.items()},
                 "coverageByDay": {day: {k: entry[k] for k in ("pricedTokens", "unpricedTokens")}
                                   for day, entry in day_costs.items()},
                 "pricedTokens": cost_total["pricedTokens30"],
                 "unpricedTokens": cost_total["unpricedTokens30"],
                 "pricedTokensToday": cost_total["pricedTokensToday"],
                 "unpricedTokensToday": cost_total["unpricedTokensToday"],
                 "usdEur": pricing.PRICES["usd_eur"],
                 "rates": dict(pricing.PRICES.get("fx_rates") or pricing.DEFAULT_FX_RATES),
                 "pricesDate": pricing.PRICES["date"], "fxDate": pricing.PRICES["fx_date"]},
        "impact": {
            **impact_total,
            "byDay": dict(sorted(impact_by_day.items())),
            "byFamily": [
                dict(item, byDay=dict(sorted(item["byDay"].items())))
                for item in sorted(impact_by_family.values(), key=lambda x: (_FAMILY_ORDER.get(x["family"], 9), -x["wh"]))
                if item["tokens"] > 0 or any(day[0] > 0 for day in item["byDay"].values())
            ],
            "reference": impact.IMPACT_REFERENCE,
        },
        "streak": streak,
        "lastModels": {tool: list(latest) for tool, latest in last_models.items()},
        "projects": [_project_row(p) for p in ranked_projects[:12]],
        "projectsByTool": _build_projects_by_tool(ranked_projects),
        "projectsIndex": [_project_index_row(pk, p, project_sessions, project_mcp, today)
                          for pk, p in ranked_all_projects],
        "daySessions": _day_sessions(project_sessions, {pk: i for i, (pk, _) in enumerate(ranked_all_projects)}),
    }
