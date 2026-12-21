"""Agregación principal (collect), servidor HTTP local y punto de entrada CLI."""

from __future__ import annotations

import argparse
import collections
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import chain
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser

from chostoken import impact, notifications, obs, pricing, profile as profile_mod, state, updater, utils, snapshots
from chostoken.providers import antigravity, claude, codex, gemini

# ---------------------------------------------------------------- agregado y collect()

_last_ingestion: dict = {}
_FAILED_INGESTION = object()
_summary_memo = utils.LastResult()
_profile_merge = (None, None)

def merged_profile(parts, plans):
    global _profile_merge
    before, last = _profile_merge
    key = (dt.date.today(), pricing.PRICES["version"], tuple(sorted(plans.items())), tuple(parts))
    if before and key[:3] == before[:3] and all(x is y for x, y in zip(key[3], before[3])):
        return last
    result = dict(profile_mod.merge_profile_parts(parts), plans=plans)
    _profile_merge = key, result
    return result


def collect(force: bool = False, scrub: bool = True) -> dict:
    # Una sola carga: sin tabla de precios no hay que releerla (ni invalidar cachés) en cada lectura.
    if not pricing.PRICES.get("loaded"):
        pricing.load_prices()
    with utils._lock:
        utils.check_zone()
        utils.begin_inventory_cycle()
        data_warnings = []

        def read_source(source, default, reader, *args):
            value = utils.safe(source, _FAILED_INGESTION, reader, *args)
            if value is _FAILED_INGESTION:
                data_warnings.append({"source": source, "message": "Lectura incompleta. Se conservan los datos disponibles."})
                return _last_ingestion.get(source, default)
            _last_ingestion[source] = value
            return value

        profiles = utils.safe("perfiles de Claude", [], claude.claude_profiles)
        # Las consultas por red y a `agy` van en paralelo mientras se leen los registros.
        with ThreadPoolExecutor(max_workers=4) as pool:
            claude_job = pool.submit(utils.safe, "límites de Claude", [], claude.claude_limits, profiles, force) \
                if profiles else None
            agy_job = pool.submit(utils.safe, "límites de Antigravity", [], antigravity.antigravity_limits, force)
            gemini_job = pool.submit(utils.safe, "límites de Gemini CLI", [], gemini.gemini_cli_limits, force)
            codex_live_job = pool.submit(utils.safe, "límites de Codex en vivo", {}, codex.codex_live_limits, force)
            gemini_app_tiles, gemini_app = read_source("Gemini", ([], None), gemini.gemini_app_data)
            antigravity_records, antigravity_sum = read_source(
                "Antigravity", ([], {"models": [], "months": [], "total": 0, "cost": 0, "media": {}}),
                antigravity.antigravity_data)
            gemini_records = read_source("Gemini CLI", [], gemini.gemini_cli_records)
            codex_records, codex_tiles, codex_accounts = read_source(
                "Codex", ([], [], []), codex.codex_data, codex_live_job)
            # Los límites de Claude traen el email de cada cuenta: hacen falta para nombrar sus tokens.
            claude_tiles = claude_job.result() if claude_job else []
            agy_tiles, gemini_tiles = agy_job.result(), gemini_job.result()
        records, claude_accounts = read_source("Claude Code", ([], []), claude.claude_records, profiles)
        for source, caches in (
            ("Claude Code", (claude.claude_files, claude.desktop_files)), ("Codex", (codex.codex_files,)),
            ("Antigravity", (antigravity.antigravity_files,)), ("Gemini CLI", (gemini.gemini_files,)),
            ("Gemini", (gemini.gemini_app_logs,)),
        ):
            if any(cache.has_failures() for cache in caches) and not any(w["source"] == source for w in data_warnings):
                data_warnings.append({"source": source, "message": "Algunos archivos no se pudieron leer. Se conserva la última lectura disponible."})
        for label in sorted(utils.incomplete_inventories()):
            if not any(w["source"] == label for w in data_warnings):
                data_warnings.append({"source": label, "message":
                    "Lectura incompleta. Se conserva lo ya conocido del directorio no disponible."})
        if antigravity_sum.get("unknownDateTokens"):
            data_warnings.append({"source": "Antigravity", "message": "El consumo sin fecha se conserva en el histórico, fuera de Hoy y 30 días."})
        if antigravity_sum.get("excludedOtherFamilies"):
            data_warnings.append({"source": "Antigravity", "message": "El uso de Claude y GPT en Antigravity se indica aparte para no sumar duplicados sin verificar."})
        tiles = list(claude_tiles) + codex_tiles + agy_tiles + gemini_tiles
        ready_profiles, waiting_profiles = utils.safe("perfiles locales", ([], []), state._scan_profiles)
        utils.safe("previsión de cuotas", None, state.forecast_windows, tiles)
        providers = utils.safe("historial de cuotas", tiles, state.remember_tiles, tiles) + gemini_app_tiles
        providers = utils.safe("alias de tarjetas", providers, state.apply_tile_aliases, providers)
        sources = (records, codex_records, antigravity_records, gemini_records)
        # Los lectores entregan listas nuevas al cambiar. Nunca se modifican las listas reutilizadas.
        summary = _summary_memo.get(sources, lambda: usage_summary(sources))
        # Cada fuente con su actividad: al usar una herramienta solo se recalcula su parte del perfil.
        parts = (("claude", records), ("codex", codex_records), ("antigravity", antigravity_records),
                 ("gemini", gemini_records))
        plans = {tile.get("name"): tile.get("plan") for tile in providers
                 if isinstance(tile, dict) and tile.get("plan") and tile.get("name")}
        profile_data = utils.safe("perfil", {"streams": []}, lambda: merged_profile([
            profile_mod._profile_memo[name].get((rows, utils._activity.get(name, ())),
                                                lambda rows=rows, name=name: profile_mod.profile_part(rows, utils._activity.get(name, ())))
            for name, rows in parts], plans))
        current_state = state.load_state()
        result = {
            "refreshedAt": utils.iso(dt.datetime.now(dt.timezone.utc)),
            "providers": providers,
            **summary,
            "antigravity": antigravity_sum,
            "profile": profile_data,
            "geminiApp": gemini_app,
            "dataWarnings": data_warnings,
            "platform": utils.SYSTEM,
            "claudeAccounts": [dict(a, service="Claude", account=bool(a["account"])) for a in claude_accounts],
            "codexAccounts": [dict(a, account=bool(a["account"])) for a in codex_accounts],
            "profiles": ready_profiles,
            "pendingProfiles": waiting_profiles,
            "hiddenTiles": utils.safe("tarjetas ocultas", [], state.migrate_hidden, providers),
            "alerts": notifications.current_alerts(),
            "notifyEnabled": bool(state.get_pref("notifyEnabled", current_state)),
            "lang": state.get_pref("lang", current_state),
        }
        # También las rutas y los modelos locales pueden contener un correo. Dentro de refresh() se
        # comprueba sobre el JSON que genera de todos modos, sin convertir el resultado dos veces.
        if scrub and not getattr(_scrub_in_refresh, "on", False) and "@" in json.dumps(result, separators=(",", ":"), allow_nan=False):
            return utils.private_copy(result)
        return result


def usage_summary(sources):
    cutoff = utils.period_start()
    today = dt.datetime.now().strftime("%Y-%m-%d")
    by_day: dict[str, dict[str, int]] = {}
    totals: dict[str, int] = {}
    models: dict[tuple, dict] = {}
    tools: dict[str, dict] = {}
    projects: dict[str, dict] = {}
    cost_total = {"cost": 0.0, "cost30": 0.0, "costToday": 0.0}
    day_costs: dict[str, dict] = {}
    impact_total = {"wh30": 0.0, "whToday": 0.0, "waterDirectMl30": 0.0, "waterDirectMlToday": 0.0,
                    "waterTotalMl30": 0.0, "waterTotalMlToday": 0.0}
    impact_by_day: dict[str, dict[str, float]] = {}
    impact_by_family: dict[str, dict] = {}
    activity = set()
    # 1.º Agrupa las filas iguales (día, familia, herramienta, modelo, carpeta). Hay decenas de miles
    # de registros, pero pocos grupos: el trabajo caro de abajo se hace una vez por grupo.
    groups: dict[tuple, list] = {}
    for row in chain.from_iterable(sources):
        day = row[0]
        if not day or day > today:
            continue  # el gráfico admite todo el historial; los totales siguen siendo de 30 días
        activity.add(day)
        family, model, tokens, cost = row[1], row[3], row[4], row[6]
        imp = row[7] if len(row) > 7 and row[7] is not None else impact.impact_of(family, model, None, tokens)
        key = (day, family, row[2], model, row[5])
        group = groups.get(key)
        if group is None:
            # tokens, coste con precio, ¿hay filas con precio?, tokens sin precio, ¿hay filas sin precio?, Wh, agua
            group = groups[key] = [0, 0.0, False, 0, False, 0.0, 0.0, 0.0]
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

    def add_group_cost(entry, day, priced, cost, tokens, missing, unpriced):
        if unpriced:
            utils.add_cost(entry, day, cutoff, today, None, missing)
        if priced:
            utils.add_cost(entry, day, cutoff, today, cost, tokens - missing)

    folders: dict[str, tuple] = {}
    for (day, family, tool, model, folder), group in groups.items():
        tokens, cost, priced, missing, unpriced, wh, water_direct, water_total = group
        # Series por día: todo el historial (el panel elige 7, 30, 90 días o todo).
        add_group_cost(day_costs.setdefault(day, {"cost": 0.0}), day, priced, cost, tokens, missing, unpriced)
        day_imp = impact_by_day.setdefault(day, {"wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0})
        day_imp["wh"] += wh
        day_imp["waterDirectMl"] += water_direct
        day_imp["waterTotalMl"] += water_total
        fam_imp = impact_by_family.setdefault(family, {
            "family": family, "label": utils.LABELS.get(family, family.title()),
            "tokens": 0, "wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0,
            "byDay": {},
        })
        fam_day = fam_imp["byDay"].setdefault(day, [0, 0.0, 0.0, 0.0])
        fam_day[0] += tokens
        fam_day[1] += wh
        fam_day[2] += water_direct
        fam_day[3] += water_total
        daily = by_day.setdefault(day, {})
        daily[family] = daily.get(family, 0) + tokens
        if day < cutoff:
            continue
        # A partir de aquí, solo los últimos 30 días: totales, tablas y proyectos.
        add_group_cost(cost_total, day, priced, cost, tokens, missing, unpriced)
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
        if folder not in folders:
            clean_folder = utils.normalize_project_path(folder)
            folders[folder] = (clean_folder, utils.project_key(clean_folder), utils.project_name(clean_folder))
        clean_folder, pkey, name = folders[folder]
        if pkey not in projects:
            projects[pkey] = {"name": name, "path": clean_folder, "tokens": 0, "today": 0,
                              "tools": {}, "models": {}, "last": day,
                              "cost": 0.0, "cost30": 0.0, "costToday": 0.0}
        project = projects[pkey]
        add_group_cost(project, day, priced, cost, tokens, missing, unpriced)
        project["tokens"] += tokens
        project["tools"][tool] = project["tools"].get(tool, 0) + tokens
        project["models"][model] = project["models"].get(model, 0) + tokens
        project["last"] = max(project["last"], day)
        if day == today:
            project["today"] += tokens
        totals[family] = totals.get(family, 0) + tokens
        key = (model, tool)
        if key not in models:
            models[key] = {"model": model, "tool": tool, "family": family, "tokens": 0, "today": 0,
                           "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
                           "wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0}
        entry = models[key]
        add_group_cost(entry, day, priced, cost, tokens, missing, unpriced)
        entry["tokens"] += tokens
        entry["wh"] += wh
        entry["waterDirectMl"] += water_direct
        entry["waterTotalMl"] += water_total
        if tool not in tools:
            tools[tool] = {"tool": tool, "tokens": 0, "today": 0, "days": set(),
                           "cost": 0.0, "cost30": 0.0, "costToday": 0.0}
        tool_entry = tools[tool]
        add_group_cost(tool_entry, day, priced, cost, tokens, missing, unpriced)
        tool_entry["tokens"] += tokens
        tool_entry["days"].add(day)
        if day == today:
            entry["today"] += tokens
            tool_entry["today"] += tokens

    # Días seguidos con actividad, contando hasta hoy (o ayer si hoy aún no).
    streak, cursor = 0, dt.date.today()
    if today not in activity:
        cursor -= dt.timedelta(days=1)
    while cursor.isoformat() in activity:
        streak += 1
        cursor -= dt.timedelta(days=1)

    repeated = collections.Counter(p["name"] for p in projects.values())
    for item in projects.values():
        if repeated[item["name"]] > 1:
            item["name"] = item["name"] + " · " + (os.path.basename(os.path.dirname(item["path"])) or "raíz")
    for entry in chain(models.values(), tools.values(), projects.values(), day_costs.values(),
                       (cost_total,)):
        utils.finalize_cost(entry)

    def project_row(project):
        return dict(
            {key: value for key, value in project.items() if key != "path"},
            tools=sorted(({"tool": tool, "tokens": tokens} for tool, tokens in project["tools"].items()),
                         key=lambda item: -item["tokens"]),
            models=sorted(project["models"], key=project["models"].get, reverse=True)[:3],
        )

    ranked_projects = sorted(projects.values(), key=lambda p: -p["tokens"])
    projects_by_tool = {}
    for service in ("claude", "codex", "antigravity"):
        # Cada lista elige sus 12 proyectos por los tokens de esa herramienta, no por el total de todas.
        used = {id(p): sum(t for tool, t in p["tools"].items() if profile_mod.service_of(tool) == service)
                for p in ranked_projects if any(profile_mod.service_of(tool) == service for tool in p["tools"])}
        matching = sorted((p for p in ranked_projects if id(p) in used), key=lambda p: -used[id(p)])
        projects_by_tool[service] = [project_row(p) for p in matching[:12]]

    return {
        "spend": {
            "providers": [{"provider": f, "label": utils.LABELS.get(f, f.title()), "tokens": t}
                          for f, t in totals.items() if t > 0],
            "days": [{"date": d, "providers": [{"provider": f, "tokens": t} for f, t in fams.items()]}
                     for d, fams in sorted(by_day.items())],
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
                 "usdEur": pricing.PRICES["usd_eur"], "pricesDate": pricing.PRICES["date"], "fxDate": pricing.PRICES["fx_date"]},
        "impact": {
            **impact_total,
            "byDay": dict(sorted(impact_by_day.items())),
            "byFamily": [
                dict(item, byDay=dict(sorted(item["byDay"].items())))
                for item in sorted(impact_by_family.values(), key=lambda x: -x["wh"]) if item["tokens"] > 0
            ],
            "reference": impact.IMPACT_REFERENCE,
        },
        "streak": streak,
        "projects": [project_row(p) for p in ranked_projects[:12]],
        "projectsByTool": projects_by_tool,
    }


# ---------------------------------------------------------------- instantánea y refresco

SNAPSHOT = {"body": None, "bar": None, "overlay": None, "overlay_version": 0, "at": 0.0}
_refresh_lock = threading.Lock()
_overlay_changed = threading.Condition(_refresh_lock)
_OVERLAY_WAIT = 25.0
_OVERLAY_WAITERS = 8
_inflight = None
_pending_force = False
_forcing = False
_stopping = threading.Event()
_last_refresh_failed = False
_FAILED_REFRESH = object()
_scrub_in_refresh = threading.local()  # refresh() comprueba los correos sobre el JSON que ya genera


def refresh_failed():
    """Hay una lectura anterior visible, pero el último intento terminado falló."""
    with _refresh_lock:
        return bool(_last_refresh_failed and _inflight is None and (SNAPSHOT["body"] is not None or SNAPSHOT.get("document") is not None))


def refresh(force: bool = False):
    """Publica todas las vistas de la misma lectura. La barra solo necesita el límite más bajo."""
    global _last_refresh_failed
    local_day = dt.date.today()
    _scrub_in_refresh.on = True
    try:
        data = collect(force=force)
    finally:
        _scrub_in_refresh.on = False
    hidden = set(data.get("hiddenTiles") or [])
    # Una sola lectura de las preferencias para las tres reglas y el formato de bandeja.
    with _refresh_lock:
        pref_revision = SNAPSHOT.get("pref_revision", 0)
        previous = SNAPSHOT.get("document")
    current_state = state.load_state()
    notify_enabled = bool(state.get_pref("notifyEnabled", current_state))
    lang = state.get_pref("lang", current_state)
    alerts = utils.safe("notificaciones", [], lambda: notifications.evaluate_notifications(
        data["providers"], hidden, notify_enabled=notify_enabled,
        low_percent=state.get_pref("notifyLowPercent", current_state),
        notify_reset=state.get_pref("notifyReset", current_state)))
    data = dict(data, alerts=alerts, notifyEnabled=notify_enabled, lang=lang)
    document = snapshots.Document(data, previous)
    bar = []
    for provider in data["providers"]:
        if provider.get("status") != "ok" or state.tile_hidden(provider, hidden):
            continue
        used = [w["usedPercent"] for w in provider.get("windows", [])
                if isinstance(w.get("usedPercent"), (int, float))]
        if used:
            bar.append({"name": provider["name"], "offline": bool(provider.get("offline")),
                        "stale": bool(provider.get("stale") or provider.get("cachedAt")),
                        "cachedAt": provider.get("cachedAt"),
                        "remaining": max(0, min(100, 100 - max(used)))})
    bar_body = snapshots.encode(bar)
    compact_values = {"bar": bar, "notifyEnabled": notify_enabled, "lang": lang, "alerts": alerts}
    compact_body = snapshots.encode(compact_values)
    # El overlay publica solo una proyección independiente del JSON privado del panel.
    overlay = utils.safe("overlay OBS", obs.empty("unavailable"), obs.project, data)
    with _overlay_changed:
        # No pisar un cambio de preferencias que coincidió con esta lectura.
        if SNAPSHOT.get("pref_revision", 0) != pref_revision:
            compact_values.update(SNAPSHOT.get("pref_edits", {}))
            compact_body = None
        SNAPSHOT.update(body=None, document=document, bar=bar_body, compact=compact_body,
                        compact_values=compact_values, overlay=overlay,
                        overlay_version=SNAPSHOT.get("overlay_version", 0) + 1, overlay_day=local_day,
                        at=time.monotonic(), refreshed=data.get("refreshedAt"))
        _last_refresh_failed = False
        _overlay_changed.notify_all()
    utils.safe("caché de historial", None, lambda: utils.save_disk_cache(defer=True))


def refresh_in_background(force=False):
    """Agrupa ventanas y conserva una petición manual si la lectura era automática."""
    global _inflight, _forcing, _pending_force
    with _overlay_changed:
        if _inflight is not None:
            _pending_force |= force and not _forcing
            return _inflight
        done = threading.Event()
        if _stopping.is_set():
            done.set()
            return done
        _inflight, _forcing = done, force
        if SNAPSHOT.get("overlay") is None:
            _overlay_changed.notify_all()

    def run():
        global _inflight, _forcing, _pending_force, _last_refresh_failed
        while True:
            result = utils.safe("refresco", _FAILED_REFRESH, refresh, _forcing)
            with _overlay_changed:
                if _pending_force:
                    _pending_force, _forcing = False, True
                    continue
                _last_refresh_failed = result is _FAILED_REFRESH
                _inflight, _forcing = None, False
                _overlay_changed.notify_all()
                done.set()
                return

    threading.Thread(target=run, daemon=True).start()
    return done


def update_prices():
    while not _stopping.is_set():
        if utils.safe("precios", False, pricing.refresh_prices_if_old):
            with _refresh_lock:
                pending = _inflight
            if pending:
                pending.wait()
            refresh_in_background()
        # También cubre cambios de fecha durante la suspensión del equipo.
        _stopping.wait(3600)


# ---------------------------------------------------------------- activos estáticos (/web/)

WEB_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}


def resolve_web_asset(route: str) -> tuple[int, tuple[Path, str] | None]:
    """Resuelve una ruta /web/<relpath> dentro de HERE/web con contención estricta."""
    if not route.startswith("/web/"):
        return 404, None
    raw_rel = route[len("/web/"):]
    rel = urllib.parse.unquote(raw_rel)
    if not rel or rel.startswith("/") or "\\" in raw_rel or "\\" in rel or "\x00" in raw_rel or "\x00" in rel:
        return 403, None
    parts = rel.split("/")
    if any(part in ("", ".", "..") or part.startswith(".") for part in parts):
        return 403, None
    ext = Path(parts[-1]).suffix.lower()
    if ext not in WEB_MIME_TYPES:
        return 403, None
    web_dir = utils.HERE / "web"
    try:
        if not web_dir.is_dir() or web_dir.is_symlink():
            return 404, None
        web_root = web_dir.resolve()
        current = web_root
        for part in parts:
            current = current / part
            try:
                info = current.lstat()
            except FileNotFoundError:
                return 404, None
            if utils.is_reference(info):
                return 403, None
        candidate = current.resolve()
        if not candidate.is_relative_to(web_root):
            return 403, None
        if not stat.S_ISREG(current.lstat().st_mode):
            return 404, None
    except OSError:
        return 404, None
    return 200, (candidate, WEB_MIME_TYPES[ext])


# ---------------------------------------------------------------- servidor HTTP local

LAST_SEEN = [time.monotonic()]  # monotónico: el tiempo con el Mac dormido no cuenta
IDLE_EXIT_SECONDS = 180  # la ventana propia consulta cada minuto; si se cierra, salimos
# Una pestaña de Safari o Firefox en segundo plano puede quedarse congelada varios minutos sin dejar de estar
# abierta: con 3 minutos el motor se apagaba y el panel se quedaba sin datos al volver.
IDLE_EXIT_BROWSER_SECONDS = 30 * 60


def exit_when_idle(server, limit: float = IDLE_EXIT_SECONDS):
    while True:
        time.sleep(15)
        if time.monotonic() - LAST_SEEN[0] > limit:
            server.shutdown()
            return


def open_and_watch(url: str, server):
    """Abre la ventana y apaga el motor cuando deja de consultarlo."""
    LAST_SEEN[0] = time.monotonic()
    own_window = open_window(url)
    limit = IDLE_EXIT_SECONDS if own_window else IDLE_EXIT_BROWSER_SECONDS
    if not getattr(server, "idle_watch", False):
        server.idle_watch = True
        threading.Thread(target=exit_when_idle, args=(server, limit), daemon=True).start()


# ---------------------------------------------------------------- una sola instancia por carpeta de datos

INSTANCE_LOCK = ".motor.lock"
INSTANCE_INFO = ".motor.json"  # solo el puerto: nunca la clave temporal


def take_instance_lock():
    """Bloqueo exclusivo de DATA mientras viva el motor. Dos motores sobre los mismos datos renovarían
    sesiones y escribirían el estado y la caché a la vez. Devuelve el archivo abierto o None si ya hay otro."""
    path = utils.DATA / INSTANCE_LOCK
    handle = os.fdopen(os.open(path, os.O_CREAT | os.O_RDWR, 0o600), "r+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def ask_running_instance() -> bool:
    """Pide al motor que ya está abierto que enseñe su ventana. Solo se envía el puerto, que no es secreto."""
    try:
        info = json.loads((utils.DATA / INSTANCE_INFO).read_text(encoding="utf-8"))
        port = int(info["port"])
        if not 0 < port < 65536:
            return False
        request = urllib.request.Request(f"http://127.0.0.1:{port}/api/ventana", data=b"{}", method="POST",
                                         headers={"X-ChosToken-Ventana": "1", "Content-Type": "application/json"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=3) as response:
            return response.status == 200
    except (OSError, ValueError, KeyError, TypeError):
        return False


class LocalHTTPServer(ThreadingHTTPServer):
    """Capacidad de vida corta e independiente del puerto y de las credenciales de proveedores."""
    daemon_threads = True
    allow_reuse_address = utils.SYSTEM != "Windows"

    def server_bind(self):
        if utils.SYSTEM == "Windows" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, address, handler):
        self.capability = secrets.token_hex(32)
        self.allow_reuse_address = utils.SYSTEM != "Windows"
        super().__init__(address, handler)
        self.overlay_link = obs.Link(self.server_port)
        self.overlay_epoch = secrets.token_hex(8)
        self.overlay_waiters = threading.BoundedSemaphore(_OVERLAY_WAITERS)

    @property
    def launch_url(self):
        return f"http://127.0.0.1:{self.server_port}/#{self.capability}"


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # una conexión que no envía nada no retiene un hilo para siempre

    def log_message(self, *args):
        pass

    def send(self, status: int, body: bytes, kind: str, *, allow_same_origin_frame=False):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        frame_ancestors = "'self'" if allow_same_origin_frame else "'none'"
        self.send_header("Content-Security-Policy", f"frame-ancestors {frame_ancestors}; connect-src 'self'; base-uri 'none'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        if getattr(self, "usage_updating", _inflight is not None):
            self.send_header("X-ChosToken-Updating", "1")
        if status in (200, 204) and self.path.partition("?")[0] == "/api/usage" and refresh_failed():
            self.send_header("X-ChosToken-Refresh-Failed", "1")
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # el panel se cerró o agotó su espera

    def allowed(self, private=False):
        host = self.headers.get("Host")
        port = self.server.server_port
        if not (host in (f"127.0.0.1:{port}", f"localhost:{port}")
                and self.headers.get("Origin") in (None, "http://" + host)
                and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin")):
            return False
        if not private:
            return True
        cap = self.headers.get("X-ChosToken", "")
        return (len(cap) == 64 and cap.isascii()
                and secrets.compare_digest(cap, self.server.capability))

    def error_message(self, status, message):
        self.send(status, json.dumps({"message": message}).encode(), "application/json")

    def do_POST(self):
        if self.path == "/api/ventana":
            # Otro arranque de ChosToken con la misma carpeta de datos pide reabrir la ventana. Un navegador no
            # puede añadir esta cabecera desde otra web sin CORS, y la clave nunca sale de este proceso.
            if not self.allowed() or self.headers.get("X-ChosToken-Ventana") != "1" \
                    or not getattr(self.server, "interactive", False):
                return self.send(403, b"Acceso denegado", "text/plain")
            now = time.monotonic()
            if now - getattr(self.server, "window_asked", -10.0) >= 3:
                self.server.window_asked = now
                threading.Thread(target=open_and_watch, args=(self.server.launch_url, self.server),
                                 daemon=True).start()
            return self.send(200, b"{}", "application/json")
        if self.path not in ("/api/profiles", "/api/currency", "/api/prefs", "/api/aliases", "/api/tiles",
                             "/api/actualizacion", "/api/perfil", "/api/perfil/exportar",
                             "/api/overlay-obs/link") or not self.allowed(True):
            return self.send(403, b"Acceso denegado", "text/plain")
        payload = None
        limit = {"/api/perfil": profile_mod.PROFILE_BODY_MAX, "/api/perfil/exportar": profile_mod.EXPORT_BODY_MAX}.get(self.path, 512)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= limit:
                raise ValueError
            try:
                body = self.rfile.read(size)
            except OSError:  # el cliente no envió el cuerpo anunciado (tiempo límite del Handler)
                return self.send(408, b"Tiempo de espera agotado", "text/plain")
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError
            if self.path == "/api/overlay-obs/link":
                action = payload.get("action")
                if action not in ("ensure", "rotate"):
                    raise ValueError
                try:
                    link = self.server.overlay_link.issue(rotate=action == "rotate", scope=obs.scope_from_payload(payload))
                except OSError:
                    return self.error_message(503, "No se pudo guardar el enlace de OBS.")
                if action == "rotate":
                    with _overlay_changed:
                        _overlay_changed.notify_all()
                return self.send(200, json.dumps(link).encode(), "application/json")
            if self.path in ("/api/currency", "/api/prefs"):
                # /api/currency se mantiene por compatibilidad con paneles ya abiertos.
                name, value = (("currency", payload["currency"]) if self.path == "/api/currency"
                               else (payload["name"], payload["value"]))
                if not state.valid_pref(name, value):
                    raise ValueError
                if not state.save_state(name, value):
                    return self.send(503, b"Sin acceso al estado", "text/plain")
                if name in ("notifyEnabled", "lang"):
                    with _refresh_lock:
                        SNAPSHOT["pref_revision"] = SNAPSHOT.get("pref_revision", 0) + 1
                        SNAPSHOT.setdefault("pref_edits", {})[name] = value
                        if "compact_values" in SNAPSHOT:
                            SNAPSHOT["compact_values"] = dict(SNAPSHOT["compact_values"], **{name: value})
                            SNAPSHOT["compact"] = None
                return self.send(200, b"{}", "application/json")
            if self.path == "/api/aliases":
                if "key" not in payload:
                    raise state.AliasValidationError("Falta la clave de la cuenta.")
                result = state.set_tile_alias(payload["key"], payload.get("name"))
                refresh_in_background()
                return self.send(200, json.dumps(result).encode(), "application/json")
            if self.path == "/api/actualizacion":
                action = payload.get("action")
                if action not in ("buscar", "auto", "descargar"):
                    raise ValueError
                status = (updater.check_update() if action == "buscar" else updater.auto_check_update() if action == "auto"
                          else updater.start_update_download())
                return self.send(200, json.dumps(status).encode(), "application/json")
            if self.path == "/api/perfil":
                saved = profile_mod.save_profile(payload)
                return self.send(200, json.dumps(saved).encode(), "application/json")
            if self.path == "/api/perfil/exportar":
                name, folder = profile_mod.save_export(payload)
                return self.send(200, json.dumps({"file": name, "folder": folder}).encode(), "application/json")
            if self.path == "/api/tiles":
                hidden = state.update_hidden_tiles(payload.get("action", ""), payload.get("name"))
                refresh_in_background()
                return self.send(200, json.dumps({"hiddenTiles": hidden}).encode(), "application/json")
            mode = payload.get("mode", "login")
            with utils._lock:  # No mezclar una lectura de perfiles con un cambio de vínculo.
                message = state.start_profile(payload["provider"], payload["alias"], mode)
            if mode != "use":
                refresh_in_background(force=True)
        except state.AliasValidationError as error:
            return self.error_message(400, str(error))
        except state.ProfileActionError as error:
            return self.error_message(error.status, str(error))
        except (ValueError, KeyError, TypeError):
            return self.error_message(400, "Solicitud no permitida.")
        except (OSError, subprocess.SubprocessError):
            if self.path in ("/api/tiles", "/api/aliases"):
                return self.error_message(503, "Sin acceso al estado.")
            if self.path.startswith("/api/perfil"):
                return self.error_message(503, "No se pudo guardar el archivo.")
            return self.error_message(503, "No se pudo abrir la terminal. Usa la configuración manual.")
        self.send(200, json.dumps({"message": message}).encode(), "application/json")

    def _wait_overlay(self, previous, capability, scope):
        """Espera la publicación de la app; no consulta fuentes ni hace E/S de red bajo el bloqueo."""
        deadline = time.monotonic() + _OVERLAY_WAIT
        waiting = False
        try:
            with _overlay_changed:
                while True:
                    if not self.server.overlay_link.accepts(capability, scope):
                        return 403, None
                    if _stopping.is_set():
                        return 503, None
                    now = time.monotonic()
                    view = SNAPSHOT.get("overlay")
                    stale_in = SNAPSHOT["at"] + obs.STALE_AFTER - now
                    local_now = dt.datetime.now()
                    published_day = SNAPSHOT.get("overlay_day")
                    if published_day is not None:
                        if published_day != local_now.date():
                            stale_in = 0  # ya no corresponde al «hoy» que muestra la tarjeta
                        else:
                            midnight = dt.datetime.combine(published_day + dt.timedelta(days=1), dt.time())
                            stale_in = min(stale_in, (midnight - local_now).total_seconds())
                    if view is None:
                        status = "loading" if _inflight is not None else "unavailable"
                    elif _last_refresh_failed or stale_in <= 0:
                        status = "stale"
                    else:
                        status = view["status"]
                    revision = f'{self.server.overlay_epoch}:{SNAPSHOT.get("overlay_version", 0)}:{status}'
                    expired, resets_in = obs.quota_clock(view, scope, local_now.astimezone()) if view and status == "ok" else ((), None)
                    if expired:
                        revision += ":" + ",".join(expired)
                    if previous != revision:
                        return 200, dict(view or obs.empty(status), status=status, revision=revision, _expired_quotas=expired)
                    remaining = deadline - now
                    if remaining <= 0:
                        return 204, None
                    if not waiting:
                        waiting = self.server.overlay_waiters.acquire(blocking=False)
                        if not waiting:
                            return 429, None
                    if view is not None and status != "stale":
                        remaining = min(remaining, stale_in)
                    if resets_in is not None:
                        remaining = min(remaining, resets_in)
                    _overlay_changed.wait(remaining)
        finally:
            if waiting:
                self.server.overlay_waiters.release()

    def do_GET(self):
        try:
            target = urllib.parse.urlsplit(self.path)
            route = target.path  # sin «?embed=1» y similares
        except ValueError:
            return self.error_message(400, "Solicitud no permitida.")
        if route == "/api/overlay-obs/feed":
            denied = "Abre el overlay con un enlace de ChosToken vigente."
            if not self.allowed():
                return self.error_message(403, denied)
            capability = self.headers.get("X-ChosToken-Overlay", "")
            try:
                # Si el identificador es de otra sesión, se devuelve el estado actual al instante.
                fields = urllib.parse.parse_qs(target.query, max_num_fields=4, keep_blank_values=True)
                scope = obs.scope_from_query(fields)
                previous = fields.get("after", [""])[0]
            except ValueError:
                return self.error_message(400, "Solicitud no permitida.")
            status, view = self._wait_overlay(previous, capability, scope)
            if status == 403 or not self.server.overlay_link.accepts(capability, scope):
                return self.error_message(403, denied)
            if status == 503:
                return self.error_message(503, "ChosToken se está cerrando.")
            if status == 429:
                return self.error_message(429, "Hay demasiadas fuentes de navegador en espera.")
            LAST_SEEN[0] = time.monotonic()
            body = snapshots.encode(obs.filter_scope(view, scope)) if status == 200 else b""
            return self.send(status, body, "application/json")
        if not self.allowed(route.startswith("/api/")):
            return self.error_message(403, "Acceso denegado. Abre ChosToken desde la aplicación.")
        if route == "/api/currency":
            currency = state.load_state().get("currency")
            return self.send(200, json.dumps(currency if currency in ("EUR", "USD") else None).encode(),
                             "application/json")
        if route == "/api/prefs":
            return self.send(200, json.dumps(state.get_prefs()).encode(), "application/json")
        if route == "/api/aliases":
            return self.send(200, json.dumps(state.get_alias_payload()).encode(), "application/json")
        if route == "/api/perfil":
            return self.send(200, json.dumps(profile_mod.read_profile()).encode(), "application/json")
        if route == "/api/actualizacion":
            return self.send(200, json.dumps(updater.update_status()).encode(), "application/json")
        if route == "/logo.png":
            try:
                return self.send(200, (utils.HERE / "assets/logo.png").read_bytes(), "image/png")
            except OSError:
                return self.send(404, b"No encontrado", "text/plain")
        if route == "/overlay-obs":
            try:
                source = urllib.parse.parse_qs(target.query).get("vista") == ["obs"]
                body = (utils.HERE / "web/obs" / ("source.html" if source else "index.html")).read_bytes()
            except OSError:
                return self.send(404, b"No encontrado", "text/plain")
            return self.send(200, body, "text/html; charset=utf-8", allow_same_origin_frame=True)
        if route.startswith("/web/"):
            status_code, resolved = resolve_web_asset(route)
            if status_code != 200 or resolved is None:
                msg = b"Acceso denegado" if status_code == 403 else b"No encontrado"
                return self.send(status_code, msg, "text/plain")
            asset_path, mime = resolved
            try:
                return self.send(200, asset_path.read_bytes(), mime)
            except OSError:
                return self.send(404, b"No encontrado", "text/plain")
        if route == "/api/ping":
            if self.path == "/api/ping?keep=1":
                LAST_SEEN[0] = time.monotonic()
            return self.send(200, b"chostoken", "text/plain")
        if route in ("/", "/index.html"):
            return self.send(200, (utils.HERE / "dashboard.html").read_bytes(), "text/html; charset=utf-8")
        if route == "/api/usage-profile":
            with _refresh_lock:
                document = SNAPSHOT.get("document")
            if document is None:
                return self.send(202, b'{"loading":true}', "application/json")
            return self.send(200, document.bytes("profile"), "application/json")
        if route == "/api/usage":
            LAST_SEEN[0] = time.monotonic()
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            force = query.get("refresh") == ["1"]
            bar = query.get("bar") == ["1"]
            compact = query.get("compact") == ["1"]
            light = bar or compact
            first = SNAPSHOT["body"] is None and SNAPSHOT.get("document") is None
            done = _inflight
            if force or first or time.monotonic() - SNAPSHOT["at"] > 45:
                done = refresh_in_background(force)
            if done and (query.get("wait") == ["1"] or (force and not light)):
                if not done.wait(timeout=3):
                    return self.send(202, b'{"loading":true}', "application/json")
            # El cuerpo, su fecha y la señal de actualización corresponden a la misma lectura.
            with _refresh_lock:
                compact_values = SNAPSHOT.get("compact_values") if compact else None
                document = SNAPSHOT.get("document") if not light else None
                body = SNAPSHOT.get("compact" if compact else "bar" if bar else "body")
                refreshed = SNAPSHOT.get("refreshed")
                self.usage_updating = _inflight is not None
            if not light and refreshed and self.headers.get("X-ChosToken-Since") == refreshed:
                return self.send(204, b"", "application/json")
            if compact and body is None and compact_values is not None:
                body = snapshots.encode(compact_values)
                with _refresh_lock:
                    if compact_values is SNAPSHOT.get("compact_values"):
                        SNAPSHOT["compact"] = body
            if document is not None:
                body = document.bytes("panel" if query.get("view") == ["panel"] else "full")
            if body is None:
                return self.send(202 if self.usage_updating else 503, b'{"loading":true}', "application/json")
            return self.send(200, body, "application/json")
        self.send(404, b"No encontrado", "text/plain")


def find_app_browser() -> list[str] | None:
    """Chrome/Edge/Brave en modo app dan una ventana limpia, como un widget."""
    candidates = []
    if utils.SYSTEM == "Darwin":
        for app_name in ("Google Chrome", "Brave Browser", "Microsoft Edge", "Chromium"):
            candidates.append(f"/Applications/{app_name}.app/Contents/MacOS/{app_name}")
    elif utils.SYSTEM == "Windows":
        for base in filter(None, (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                                  os.environ.get("LOCALAPPDATA"))):
            candidates += [
                os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(base, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
            ]
    else:
        candidates += [shutil.which(n) or "" for n in ("google-chrome", "chromium", "brave", "microsoft-edge")]
    for path in candidates:
        if path and os.path.exists(path):
            return [path]
    return None


def open_window(url: str) -> bool:
    browser = find_app_browser()
    if browser:
        try:
            subprocess.Popen(browser + [f"--app={url}", "--window-size=1400,820",
                                        f"--user-data-dir={utils.DATA / '.window-profile'}", "--no-first-run",
                                        "--no-default-browser-check", "--disable-component-update", "--disable-background-networking"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if utils.SYSTEM == "Windows" else 0)
            return True
        except OSError:
            pass
    webbrowser.open(url)
    return False


def main():
    parser = argparse.ArgumentParser(description="Panel local de uso de IA")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--no-open", action="store_true", help="no abrir la ventana")
    parser.add_argument("--json", action="store_true", help="imprimir los datos y salir")
    parser.add_argument("--parent-stdin", action="store_true", help="cerrar al salir la aplicación")
    parser.add_argument("--connect", choices=state.PROFILE_TYPES, help="asistente de perfil secundario")
    args = parser.parse_args()

    if args.connect:
        utils.DATA.mkdir(parents=True, exist_ok=True)
        alias = input("Nombre corto para el perfil nuevo: ").strip().lower()
        try:
            print(state.start_profile(args.connect, alias))
        except state.ProfileActionError as error:
            print(error, file=sys.stderr)
            return 1
        except ValueError:
            print("Usa de 1 a 24 letras sin acentos, números, guiones o guiones bajos.", file=sys.stderr)
            return 1
        except (OSError, subprocess.SubprocessError):
            print("No se pudo abrir la terminal. Usa la configuración manual de Cuentas.", file=sys.stderr)
            return 1
        return 0
    if args.json:
        state._state_read_only = True
        try:
            utils.load_disk_cache()
            pricing.load_prices()
            print(json.dumps(collect(force=True), indent=2))
        finally:
            state._state_read_only = False
        return

    utils.DATA.mkdir(parents=True, exist_ok=True)
    instance = take_instance_lock()
    if instance is None:
        if not args.no_open and not args.parent_stdin and ask_running_instance():
            print("ChosToken ya estaba abierto con esta carpeta de datos: se ha abierto su ventana.", flush=True)
            return 0
        print("Ya hay un motor de ChosToken abierto con esta carpeta de datos. Ciérralo antes de abrir otro.",
              file=sys.stderr)
        return 1
    server = None
    saved_overlay = obs.load_link() if args.port == 0 else None
    # Cuando OBS tiene enlace, reutiliza su puerto local si se puede vincular. Un puerto
    # ocupado nunca es un servidor propio: si no se puede vincular, deja que el SO elija otro.
    ports = (saved_overlay[0], 0) if saved_overlay else range(args.port, args.port + 10)
    for port in ports:
        try:
            server = LocalHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            # No confiar en un servidor desconocido aunque ocupe el puerto del panel.
            continue
    if server is None:
        print("No hay ningún puerto libre entre", args.port, "y", args.port + 9)
        instance.close()
        return 1
    server.interactive = not args.parent_stdin
    utils.safe("puerto del motor", None, lambda: utils.atomic_write(
        utils.DATA / INSTANCE_INFO, lambda f: f.write(json.dumps({"port": server.server_port}).encode())))

    def shutdown(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()

    def watch_parent():
        try:
            sys.stdin.buffer.read(1)
        finally:
            shutdown()

    signal.signal(signal.SIGTERM, shutdown)
    if args.parent_stdin:
        threading.Thread(target=watch_parent, daemon=True).start()
    url = server.launch_url
    if args.parent_stdin:
        # Canal privado al lanzador nativo. Nunca enviar la capacidad a stderr.
        print(url, flush=True)
    elif args.no_open:
        # Modo manual explícito: se entrega el acceso temporal solo en su terminal.
        print(f"Acceso local temporal (no compartir): {url}  (Ctrl+C para salir)", flush=True)
    else:
        print(f"ChosToken en 127.0.0.1:{server.server_port}  (Ctrl+C para salir)", flush=True)
    utils.safe("actualización preparada", None, updater.clean_installed_update)
    utils.load_disk_cache()
    if state.load_state().get("knownAccounts"):
        state.save_state("knownAccounts", {})  # Retira el índice histórico de IDs y nombres derivados.
    pricing.load_prices()
    refresh_in_background()
    # Precios y cambio del día en segundo plano; al llegar, se recalcula.
    threading.Thread(target=update_prices, daemon=True).start()
    if not args.no_open:
        # Al cerrar la ventana el servidor se apaga solo (con --no-open sigue).
        threading.Timer(0.6, open_and_watch, args=(url, server)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with _overlay_changed:
            _stopping.set()
            _overlay_changed.notify_all()
            pending = _inflight
        server.server_close()
        if pending:
            pending.wait()
        state.flush_tiles()
        state.flush_quota(force=True)
        utils.save_disk_cache()
        try:
            (utils.DATA / INSTANCE_INFO).unlink(missing_ok=True)
        except OSError:
            pass
        instance.close()
