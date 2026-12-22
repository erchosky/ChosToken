"""Agregación principal (collect), servidor HTTP local y punto de entrada CLI."""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, TimeoutError as FutureTimeout, wait as futures_wait
import datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse

from chostoken import (
    cli as cli_mod,
    exports,
    history,
    impact,
    notifications,
    obs,
    pricing,
    profile as profile_mod,
    runtime,
    snapshots,
    state,
    static_assets,
    summary as summary_mod,
    updater,
    utils,
)
from chostoken.providers import antigravity, claude, codex, gemini
from chostoken.runtime import (
    IDLE_EXIT_BROWSER_SECONDS,
    IDLE_EXIT_SECONDS,
    INSTANCE_INFO,
    INSTANCE_LOCK,
    LAST_SEEN,
    ask_running_instance,
    exit_when_idle,
    find_app_browser,
    open_and_watch,
    open_window,
    take_instance_lock,
)
from chostoken.snapshots import (
    CURRENCY_SYMBOLS as _CURRENCY_SYMBOLS,
    build_bar_rows as _build_bar_rows,
    compute_bar_text as _compute_bar_text,
    format_bar_compact_tokens as _format_bar_compact_tokens,
)
from chostoken.static_assets import (
    WEB_MIME_TYPES,
    _ASSET_URL_RE,
    _js_importmap,
    asset_etag,
    compute_asset_rev,
    read_cached_asset,
    resolve_web_asset,
    versioned_html,
)
from chostoken.summary import _FAMILY_ORDER, usage_summary

# ---------------------------------------------------------------- agregado y collect()

_last_ingestion: dict = {}
_FAILED_INGESTION = object()
_summary_memo = utils.LastResult()
# Primera publicación de la sesión: no se espera más de esto a los límites (red o `agy usage`,
# que tarda segundos). Lo que falte se muestra con su última lectura buena y se republica al llegar.
FIRST_LIMITS_WAIT = 0.8
# Con tarjetas guardadas de otra sesión no hay nada que esperar: se enseñan ya («Actualizando…»). Como `agy`
# tarda segundos, el plazo largo se agotaba siempre y el panel salía 0,8 s más tarde en cada arranque.
FIRST_LIMITS_WAIT_SAVED = 0.05
_late_limits: list = []
_late_waiting: list = []  # consultas lentas de la primera publicación que aún pueden cambiar la vista
_limits_running: dict = {}  # última consulta de límites de cada proveedor, para no repetir la que sigue en curso


def snapshot_max_age() -> float:
    """Segundos que vale una publicación antes de releer. Con «30 segundos» en Preferencias, 45 hacían que una de cada
    dos consultas del panel recibiera lo mismo. Las cuotas mantienen aparte el intervalo de cada proveedor."""
    # La preferencia publicada, no la del disco: responder al panel no debe leer archivos.
    return 25.0 if (SNAPSHOT.get("compact_values") or {}).get("refreshInterval") == "30" else 45.0


def late_limits_pending() -> list:
    return [job for job in _late_waiting if not job.done()]


def first_limits_wait() -> float:
    """Plazo de la primera publicación: mínimo si ya hay tarjetas que enseñar mientras llegan las nuevas."""
    return FIRST_LIMITS_WAIT_SAVED if state.load_state().get("lastTiles") else FIRST_LIMITS_WAIT


_profile_merge = (None, None)


def merged_profile(parts, plans, quota_peaks=None, quota_resets=None):
    global _profile_merge
    before, last = _profile_merge
    peaks = quota_peaks or {}
    resets = quota_resets or {}
    peaks_key = tuple((name, tuple((day, tuple(sorted(wins.items()))) for day, wins in sorted(days.items())))
                      for name, days in sorted(peaks.items()))
    # El contenido entero: con el tope de cierres lleno, uno nuevo no cambia ni la longitud ni, a veces, el último.
    resets_key = tuple((name, tuple((i.get("day"), i.get("window"), i.get("used")) for i in items))
                       for name, items in sorted(resets.items()))
    key = (dt.date.today(), pricing.PRICES["version"], tuple(sorted(plans.items())), peaks_key, resets_key, tuple(parts))
    if before and key[:5] == before[:5] and all(x is y for x, y in zip(key[5], before[5])):
        return last
    result = dict(profile_mod.merge_profile_parts(parts), plans=plans, quotaPeaks=peaks, quotaResets=resets)
    _profile_merge = key, result
    return result


def _limits_job(pool, name, label, default, reader, *args, force=False):
    """Lanza una consulta de límites o, si la anterior aún no ha contestado, se queda con ella: al republicar
    lo que ya ha llegado no se vuelve a preguntar a los proveedores que faltan."""
    running = _limits_running.get(name)
    if running is not None and not force and not running.done():
        return running
    job = _limits_running[name] = pool.submit(utils.safe, label, default, reader, *args, force)
    return job


def _limit_result(job, default, deadline, late: list):
    """Resultado de una consulta de límites; con plazo, la que no ha terminado queda pendiente."""
    if job is None:
        return default
    if deadline is None:
        return job.result()
    try:
        return job.result(timeout=max(0.0, deadline - time.monotonic()))
    except FutureTimeout:
        late.append(job)
        return default


_SINGLE_STREAMS = {"claude:": "Claude Code", "codex:": "Codex"}


def _account_streams(claude_accounts, codex_accounts) -> dict:
    """{clave de tarjeta: nombre de su historial} de cada cuenta identificada con uso."""
    return {state.tile_key(service, entry["account"]): entry["stream"]
            for service, entries in (("claude", claude_accounts), ("codex", codex_accounts))
            for entry in entries if entry.get("account") and entry.get("stream")}


def _public_account(service: str, entry: dict) -> dict:
    """Cuenta del historial para el panel: sin su identificador, con la clave anónima de su tarjeta. Por ella se juntan en
    Cuentas la cuota, el nombre y el plan (que se guarda con el nombre de su historial, `stream`)."""
    account = entry.get("account")
    return dict(entry, account=bool(account), key=state.tile_key(service, account) if account else None)


def _tile_streams(providers, streams: dict) -> dict:
    """{nombre de tarjeta: nombre de historial}. Con una sola cuenta, el historial se llama «Claude Code» o «Codex» pero
    su tarjeta «Claude · Ana»: sin este puente el perfil no encontraba ni el plan ni los picos de cuota."""
    out = {}
    for prefix, single in _SINGLE_STREAMS.items():
        tiles = [t for t in providers if isinstance(t, dict) and str(t.get("key") or "").startswith(prefix)
                 and t.get("name")]
        found = {t["name"]: streams[t["key"]] for t in tiles if t["key"] in streams}
        if not found and len(tiles) == 1:
            found = {tiles[0]["name"]: single}
        out.update(found)
    return out


def _source_in_worker(source, reader, *args):
    """Lee una fuente en un hilo del grupo con su propio ciclo de inventario (es local a cada hilo)."""
    utils.begin_inventory_cycle()
    value = utils.safe(source, _FAILED_INGESTION, reader, *args)
    return value, utils.incomplete_inventories(), set(getattr(utils._inventory_thread, "unavailable", ()))


class _DeadlineResult:
    """Futuro con el mismo plazo que el resto de límites; si no llega a tiempo, queda pendiente."""

    def __init__(self, job, default, deadline, late: list):
        self.job, self.default, self.deadline, self.late = job, default, deadline, late

    def result(self):
        return _limit_result(self.job, self.default, self.deadline, self.late)


def collect(force: bool = False, scrub: bool = True, limits_wait: float | None = None) -> dict:
    """Lee todas las fuentes. Con `limits_wait`, las consultas de límites más lentas no retienen
    la lectura: quedan en `_late_limits` y `remember_tiles` muestra su última tarjeta buena."""
    if not pricing.PRICES.get("loaded"):
        pricing.load_prices()
    with utils._lock:
        utils.check_zone()
        utils.begin_inventory_cycle()
        data_warnings = []

        def read_source(source, default, reader, *args):
            return accept_source(source, default, utils.safe(source, _FAILED_INGESTION, reader, *args))

        def take_source(source, default, job):
            # La fuente se leyó en otro hilo: su inventario parcial se suma al de esta lectura.
            value, partial, unavailable = job.result()
            utils._inventory_thread.partial.update(partial)
            utils._inventory_thread.unavailable.update(unavailable)
            return accept_source(source, default, value)

        def accept_source(source, default, value):
            if value is _FAILED_INGESTION:
                data_warnings.append({"source": source, "message": "Lectura incompleta. Se conservan los datos disponibles."})
                return _last_ingestion.get(source, default)
            _last_ingestion[source] = value
            return value

        profiles = utils.safe("perfiles de Claude", [], claude.claude_profiles)
        if limits_wait is None:
            limits_wait = getattr(_scrub_in_refresh, "limits_wait", None)
        deadline = time.monotonic() + limits_wait if limits_wait else None
        late: list = []
        pool = ThreadPoolExecutor(max_workers=7)
        try:
            # Antigravity (SQLite, que suelta el GIL), Gemini CLI y la app de Gemini se leen a la vez que Codex
            # y Claude. En una lectura en frío (primer arranque o versión nueva) se solapan en vez de sumarse.
            gemini_app_job = pool.submit(_source_in_worker, "Gemini", gemini.gemini_app_data)
            antigravity_source_job = pool.submit(_source_in_worker, "Antigravity", antigravity.antigravity_data)
            gemini_cli_job = pool.submit(_source_in_worker, "Gemini CLI", gemini.gemini_cli_records)
            claude_job = _limits_job(pool, "claude", "límites de Claude", [], claude.claude_limits, profiles,
                                     force=force) if profiles else None
            agy_job = _limits_job(pool, "antigravity", "límites de Antigravity", [], antigravity.antigravity_limits,
                                  force=force)
            gemini_job = _limits_job(pool, "gemini", "límites de Gemini CLI", [], gemini.gemini_cli_limits, force=force)
            codex_live_job = _limits_job(pool, "codex", "límites de Codex en vivo", {}, codex.codex_live_limits,
                                         force=force)
            # codex_data() pide el resultado en vivo después de leer los registros: con plazo, la consulta
            # lenta no retiene la primera publicación (antes esperaba sin límite a chatgpt.com).
            codex_live = _DeadlineResult(codex_live_job, {}, deadline, late)
            codex_records, codex_tiles, codex_accounts = read_source(
                "Codex", ([], [], []), codex.codex_data, codex_live)
            claude_sessions = utils.safe("sesiones de Claude Code", None, claude.claude_inventory, profiles)
            if claude_sessions:
                utils.safe("sesiones de Claude Code", None, claude.warm_claude_files, claude_sessions)
            gemini_app_tiles, gemini_app = take_source("Gemini", ([], None), gemini_app_job)
            antigravity_records, antigravity_sum = take_source(
                "Antigravity", ([], {"models": [], "months": [], "total": 0, "cost": 0, "media": {}}),
                antigravity_source_job)
            gemini_records = take_source("Gemini CLI", [], gemini_cli_job)
            claude_tiles = _limit_result(claude_job, [], deadline, late)
            agy_tiles = _limit_result(agy_job, [], deadline, late)
            gemini_tiles = _limit_result(gemini_job, [], deadline, late)
            late_keys = tuple(prefix for job, prefix in ((claude_job, "claude:"), (agy_job, "antigravity"),
                                                         (gemini_job, "gemini-cli:"), (codex_live_job, "codex:"))
                              if job in late)
        finally:
            # Sin plazo se espera a todo, como siempre. Con plazo, las pendientes siguen solas.
            pool.shutdown(wait=deadline is None)
        _late_limits[:] = late
        records, claude_accounts = read_source("Claude Code", ([], []), claude.claude_records, profiles, claude_sessions)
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
        current_state = state.load_state()
        # Las tarjetas y sus ventanas pueden venir de cachés de proveedor que se reutilizan en la siguiente
        # lectura. forecast_windows() las modifica: copiarlas aquí evita cambiar una instantánea ya publicada
        # (y codificarla a la vez desde otro hilo, que fallaba con «dictionary changed size during iteration»).
        tiles = [dict(tile, windows=[dict(w) if isinstance(w, dict) else w for w in tile.get("windows") or []])
                 if isinstance(tile, dict) else tile
                 for tile in (*claude_tiles, *codex_tiles, *agy_tiles, *gemini_tiles)]
        if "codex:" in late_keys:
            # Sin la lectura en vivo todavía, una cuenta sin registros saldría «en pausa» y esa pausa se
            # guardaría como su última tarjeta buena: se muestra la anterior como «Actualizando…».
            tiles = [dict(tile, status="error", error="Actualizando…")
                     if isinstance(tile, dict) and str(tile.get("key") or "").startswith("codex:")
                     and tile.get("status") == "paused" else tile for tile in tiles]
        # Qué abre el botón de una tarjeta con fallos. Va aparte para no guardarlo con la última lectura buena.
        openers = {(tile.get("key") or tile.get("name")): tile.pop("open", None) for tile in tiles if isinstance(tile, dict)}
        ready_profiles, waiting_profiles = utils.safe("perfiles locales", ([], []), state._scan_profiles)
        utils.safe("previsión de cuotas", None, state.forecast_windows, tiles)
        providers = utils.safe("historial de cuotas", tiles, state.remember_tiles, tiles) + gemini_app_tiles
        if late_keys:
            # Su consulta sigue en curso: es la última lectura buena, no una cuenta desconectada.
            providers = [dict(tile, offline=False, stale=True, note="Actualizando…")
                         if tile.get("offline") and str(tile.get("key") or "").startswith(late_keys) else tile
                         for tile in providers]
        providers = [dict(tile, open=openers[tile.get("key") or tile.get("name")])
                     if (tile.get("status") != "ok" or tile.get("note")) and openers.get(tile.get("key") or tile.get("name"))
                     else tile for tile in providers]
        providers = utils.safe("alias de tarjetas", providers, state.apply_tile_aliases, providers, current_state)
        sources = (records, codex_records, antigravity_records, gemini_records)
        # Cada lector rehace su lista de actividad a la vez que sus registros: si no cambian, son los mismos objetos.
        events = tuple(utils._activity.get(name, ()) for name in ("claude", "codex", "gemini"))
        summary = _summary_memo.get((sources, events), lambda: usage_summary(sources, events))
        parts = (("claude", records), ("codex", codex_records), ("antigravity", antigravity_records),
                 ("gemini", gemini_records))
        plans = {tile.get("name"): tile.get("plan") for tile in providers
                 if isinstance(tile, dict) and tile.get("plan") and tile.get("name")}
        quota_peaks = utils.safe("picos de cuota", {}, state.quota_peaks_by_tile, providers)
        quota_resets = utils.safe("cierres de cuota", {}, state.quota_resets_by_tile, providers)
        streams = _account_streams(claude_accounts, codex_accounts)
        first_days = {state.tile_key(service, entry["account"]): entry.get("first")
                      for service, entries in (("claude", claude_accounts), ("codex", codex_accounts))
                      for entry in entries if entry.get("account")}
        utils.safe("planes por cuenta", None, state.follow_streams, streams, first_days)
        for tile_name, stream_name in _tile_streams(providers, streams).items():
            for table in (plans, quota_peaks, quota_resets):
                if tile_name in table and stream_name not in table:
                    table[stream_name] = table[tile_name]
        profile_data = utils.safe("perfil", {"streams": []}, lambda: merged_profile([
            profile_mod._profile_memo[name].get((rows, utils._activity.get(name, ())),
                                                lambda rows=rows, name=name: profile_mod.profile_part(rows, utils._activity.get(name, ())))
            for name, rows in parts], plans, quota_peaks, quota_resets))
        result = {
            "refreshedAt": utils.iso(dt.datetime.now(dt.timezone.utc)),
            "providers": providers,
            **summary,
            "antigravity": antigravity_sum,
            "profile": profile_data,
            "geminiApp": gemini_app,
            "dataWarnings": data_warnings,
            "platform": utils.SYSTEM,
            "claudeAccounts": [_public_account("claude", dict(a, service="Claude")) for a in claude_accounts],
            "codexAccounts": [_public_account("codex", a) for a in codex_accounts],
            "openers": {key: value for key, value in openers.items() if key and value},
            "plansRevision": state.plans_revision(),
            "profiles": ready_profiles,
            "pendingProfiles": waiting_profiles,
            "hiddenTiles": utils.safe("tarjetas ocultas", [], state.migrate_hidden, providers),
            "tileOrder": state.tile_order(current_state),
            "pinnedTiles": state.pinned_tiles(current_state),
            "alerts": notifications.current_alerts(),
            "alertHistory": utils.safe("historial de avisos", [], notifications.alert_history, current_state),
            "notifyEnabled": bool(state.get_pref("notifyEnabled", current_state)),
            "lang": state.get_pref("lang", current_state),
        }
        if scrub and not getattr(_scrub_in_refresh, "on", False) and "@" in json.dumps(result, separators=(",", ":"), allow_nan=False):
            return utils.private_copy(result)
        return result


# ---------------------------------------------------------------- instantánea y refresco

SNAPSHOT = {"body": None, "bar": None, "overlay": None, "overlay_version": 0, "at": 0.0, "wall": 0.0}
_refresh_lock = threading.Lock()
_overlay_changed = threading.Condition(_refresh_lock)
_OVERLAY_WAIT = 25.0
_OVERLAY_WAITERS = 8
_inflight = None
_pending_force = False
_pending_again = False
_forcing = False
_stopping = threading.Event()
_last_refresh_failed = False
_FAILED_REFRESH = object()
_scrub_in_refresh = threading.local()


def refresh_failed():
    """Hay una lectura anterior visible, pero el último intento terminado falló."""
    with _refresh_lock:
        return bool(_last_refresh_failed and _inflight is None and (SNAPSHOT["body"] is not None or SNAPSHOT.get("document") is not None))


def refresh(force: bool = False):
    """Publica todas las vistas de la misma lectura."""
    global _last_refresh_failed
    local_day = dt.date.today()
    with _refresh_lock:
        first = SNAPSHOT["body"] is None and SNAPSHOT.get("document") is None
    _scrub_in_refresh.on = True
    # Mientras quede alguna consulta lenta de la primera lectura, cada republicación enseña lo que ya ha llegado
    # sin esperar a las demás. Una petición manual sí espera a todo.
    _scrub_in_refresh.limits_wait = first_limits_wait() if first else \
        FIRST_LIMITS_WAIT_SAVED if not force and late_limits_pending() else None
    _late_limits.clear()
    with _refresh_lock:
        # Lo cambiado hasta aquí ya está en el estado que va a leer collect(). Solo hay que volver a aplicar
        # lo que se cambie mientras dura esta lectura.
        SNAPSHOT["pref_edits"], SNAPSHOT["meta_edits"] = {}, {}
    try:
        data = collect(force=force)
        missing = list(_late_limits)
        late = missing if first else []
    finally:
        _scrub_in_refresh.on = False
        _scrub_in_refresh.limits_wait = None
    hidden = set(data.get("hiddenTiles") or [])
    with _refresh_lock:
        previous = SNAPSHOT.get("document")
    current_state = state.load_state()
    notify_enabled = bool(state.get_pref("notifyEnabled", current_state))
    low_percent = state.get_pref("notifyLowPercent", current_state)
    lang = state.get_pref("lang", current_state)
    alerts = utils.safe("notificaciones", [], lambda: notifications.evaluate_notifications(
        data["providers"], hidden, notify_enabled=notify_enabled,
        low_percent=low_percent,
        notify_reset=state.get_pref("notifyReset", current_state),
        notify_surplus=state.get_pref("notifySurplus", current_state),
        quiet_enabled=bool(state.get_pref("quietHoursEnabled", current_state)),
        quiet_start=state.get_pref("quietHoursStart", current_state),
        quiet_end=state.get_pref("quietHoursEnd", current_state),
        # Mientras quede alguna consulta lenta de la primera lectura, cada pasada solo fija la línea base:
        # si llegaban en publicaciones distintas, la última avisaba de una cuota que ya estaba baja al abrir.
        settling=bool(missing or late_limits_pending())))
    data = dict(data, alerts=alerts, notifyEnabled=notify_enabled, lang=lang,
                alertHistory=utils.safe("historial de avisos", [], notifications.alert_history))
    document = snapshots.Document(data, previous)
    bar, bar_with_keys = _build_bar_rows(data["providers"], hidden)
    bar_body = snapshots.encode(bar)
    today_iso = local_day.isoformat()
    today_tokens = 0
    for day_entry in reversed((data.get("spend") or {}).get("days") or ()):
        if day_entry.get("date") == today_iso:
            today_tokens = sum(int(p.get("tokens") or 0) for p in (day_entry.get("providers") or ()))
            break
    cost_obj = data.get("cost") or {}
    today_cost_usd = cost_obj.get("today")
    currency = state.get_pref("currency", current_state) or "EUR"
    bar_display = state.get_pref("barDisplay", current_state) or "min"
    bar_text = _compute_bar_text(bar_with_keys, bar_display, today_tokens, today_cost_usd, currency, cost_obj.get("rates") or {})
    compact_values = {
        "bar": bar,
        "barDisplay": bar_display,
        "barText": bar_text,
        "todayTokens": today_tokens,
        "todayCostUsd": today_cost_usd,
        "currency": currency,
        "refreshInterval": state.get_pref("refreshInterval", current_state) or "60",
        "batterySaver": bool(state.get_pref("batterySaver", current_state)),
        "notifyEnabled": notify_enabled,
        "notifyLowPercent": int(low_percent),
        "lang": lang,
        "alerts": alerts,
    }
    compact_body = snapshots.encode(compact_values)
    overlay = utils.safe("overlay OBS", obs.empty("unavailable"), obs.project, data, int(low_percent))
    with _overlay_changed:
        edits = SNAPSHOT.get("pref_edits") or {}
        if edits:
            compact_values.update({k: v for k, v in edits.items() if k in _COMPACT_PREFS})
            compact_values["barText"] = _bar_text_of(compact_values, bar_with_keys)
            compact_body = None
            if "notifyLowPercent" in edits:
                overlay = dict(overlay, lowPercent=int(edits["notifyLowPercent"]))
        # Orden, fijadas y ocultas cambiadas durante la lectura: si no, se publicaban las de antes.
        meta_edits = {**{k: v for k, v in edits.items() if k in ("notifyEnabled", "lang")},
                      **(SNAPSHOT.get("meta_edits") or {})}
        if meta_edits:
            document.update_meta(meta_edits)
        SNAPSHOT.update(body=None, document=document, bar=bar_body, compact=compact_body, bar_keys=bar_with_keys,
                        compact_values=compact_values, overlay=overlay,
                        overlay_version=SNAPSHOT.get("overlay_version", 0) + 1, overlay_day=local_day,
                        at=time.monotonic(), wall=time.time(), refreshed=data.get("refreshedAt"))
        _last_refresh_failed = False
        _overlay_changed.notify_all()
    if first:
        _late_waiting[:] = late
    for job in late:
        # Republica en cuanto llega cada consulta lenta (si ya ha llegado, ahora mismo).
        job.add_done_callback(lambda _job: refresh_again())
    utils.safe("caché de historial", None, lambda: utils.save_disk_cache(defer=True))
    utils.safe("historial propio", None, history.save_pending)


def refresh_again():
    """Otra lectura normal: si ya hay una en curso, se repite al terminar (sin perder datos nuevos)."""
    global _pending_again
    with _overlay_changed:
        if _inflight is not None:
            _pending_again = True
            return
    refresh_in_background()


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
        global _inflight, _forcing, _pending_force, _pending_again, _last_refresh_failed
        while True:
            result = utils.safe("refresco", _FAILED_REFRESH, refresh, _forcing)
            with _overlay_changed:
                if _pending_force:
                    _pending_force, _forcing, _pending_again = False, True, False
                    continue
                if _pending_again and not _stopping.is_set():
                    _pending_again, _forcing = False, False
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
        _stopping.wait(3600)


# ---------------------------------------------------------------- servidor HTTP local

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


_POST_LIMITS = {
    "/api/perfil": profile_mod.PROFILE_BODY_MAX,
    "/api/perfil/exportar": profile_mod.EXPORT_BODY_MAX,
    "/api/backup": exports.BACKUP_BODY_MAX,
    "/api/tiles": 16 * 1024,
}

_ALLOWED_POST_ROUTES = (
    "/api/profiles", "/api/currency", "/api/prefs", "/api/aliases", "/api/tiles",
    "/api/actualizacion", "/api/perfil", "/api/perfil/exportar",
    "/api/overlay-obs/link", "/api/backup", "/api/autostart",
)


_COMPACT_PREFS = ("notifyEnabled", "notifyLowPercent", "lang", "barDisplay", "currency", "refreshInterval", "batterySaver")


def _bar_text_of(values: dict, rows: list | None = None) -> str | None:
    """Texto de la barra con las filas que llevan clave: sin ella, «tile:<clave>» enseñaba el mínimo global."""
    return _compute_bar_text(
        rows if rows is not None else values.get("bar") or [],
        values.get("barDisplay") or "min",
        int(values.get("todayTokens") or 0),
        values.get("todayCostUsd"),
        values.get("currency") or "EUR",
        pricing.PRICES.get("fx_rates") or pricing.DEFAULT_FX_RATES,
    )


def _apply_meta_to_snapshot(**edits) -> None:
    """Publica ya un cambio de tarjetas y lo conserva si hay una lectura en curso que empezó antes."""
    with _refresh_lock:
        SNAPSHOT.setdefault("meta_edits", {}).update(edits)
        if (doc := SNAPSHOT.get("document")) is not None:
            doc.update_meta(edits)


def _apply_pref_to_snapshot(name: str, actual) -> None:
    with _refresh_lock:
        SNAPSHOT.setdefault("pref_edits", {})[name] = actual
        if "compact_values" in SNAPSHOT:
            cv = dict(SNAPSHOT["compact_values"])
            if name in _COMPACT_PREFS:
                cv[name] = actual
            if name in ("barDisplay", "currency"):
                cv["barText"] = _bar_text_of(cv, SNAPSHOT.get("bar_keys"))
            SNAPSHOT["compact_values"] = cv
            SNAPSHOT["compact"] = None
        doc = SNAPSHOT.get("document")
        if doc is not None and name in ("notifyEnabled", "lang"):
            doc.update_meta({name: actual})
    if name == "notifyLowPercent":
        with _overlay_changed:
            ov = SNAPSHOT.get("overlay")
            if isinstance(ov, dict):
                SNAPSHOT["overlay"] = dict(ov, lowPercent=int(actual))
                SNAPSHOT["overlay_version"] = SNAPSHOT.get("overlay_version", 0) + 1
                _overlay_changed.notify_all()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 10
    body_pending = False

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            pass

    def log_message(self, *args):
        pass

    def send(
        self,
        status: int,
        body: bytes,
        kind: str,
        *,
        allow_same_origin_frame=False,
        cache_control: str = "no-store",
        etag: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ):
        self.send_response(status)
        if status != 304:
            self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", cache_control)
        if etag:
            self.send_header("ETag", etag)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", "0" if status in (204, 304) else str(len(body)))
        frame_ancestors = "'self'" if allow_same_origin_frame else "'none'"
        self.send_header("Content-Security-Policy", f"frame-ancestors {frame_ancestors}; connect-src 'self'; base-uri 'none'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        if getattr(self, "body_pending", False):
            self.send_header("Connection", "close")
        if extra_headers:
            for hk, hv in extra_headers.items():
                self.send_header(hk, hv)
        updating = getattr(self, "usage_updating", None)
        if updating is None:
            updating = _inflight is not None
        if updating:
            self.send_header("X-ChosToken-Updating", "1")
        if status in (200, 204) and self.path.partition("?")[0] == "/api/usage" and refresh_failed():
            self.send_header("X-ChosToken-Refresh-Failed", "1")
        try:
            self.end_headers()
            if status not in (204, 304) and body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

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
        return len(cap) == 64 and cap.isascii() and secrets.compare_digest(cap, self.server.capability)

    def error_message(self, status, message):
        self.send(status, json.dumps({"message": message}).encode(), "application/json")

    def _send_cached_file(self, path: Path, mime: str, target_query: str):
        try:
            raw, etag = read_cached_asset(path)
        except OSError:
            return self.send(404, b"No encontrado", "text/plain")
        has_v = bool(urllib.parse.parse_qs(target_query).get("v"))
        cc = "private, max-age=31536000, immutable" if has_v else "no-store"
        if self.headers.get("If-None-Match") == etag:
            return self.send(304, b"", mime, cache_control=cc, etag=etag)
        return self.send(200, raw, mime, cache_control=cc, etag=etag)

    def _handle_post_payload(self, payload: dict):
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
            name, value = (("currency", payload["currency"]) if self.path == "/api/currency"
                           else (payload["name"], payload["value"]))
            if not state.valid_pref(name, value):
                raise ValueError
            if not state.save_state(name, value):
                return self.send(503, b"Sin acceso al estado", "text/plain")
            if name in _COMPACT_PREFS:
                _apply_pref_to_snapshot(name, state.get_pref(name))
            return self.send(200, b"{}", "application/json")
        if self.path == "/api/backup":
            summary = exports.import_backup(payload)
            refresh_again()
            return self.send(200, json.dumps({"ok": True, "imported": summary}).encode(), "application/json")
        if self.path == "/api/autostart":
            return self.send(200, json.dumps(exports.set_autostart(payload.get("enabled"))).encode(), "application/json")
        if self.path == "/api/aliases":
            if "key" not in payload:
                raise state.AliasValidationError("Falta la clave de la cuenta.")
            result = state.set_tile_alias(payload["key"], payload.get("name"))
            refresh_again()  # si ya había una lectura en curso, empezó con el nombre anterior
            return self.send(200, json.dumps(result).encode(), "application/json")
        if self.path == "/api/actualizacion":
            action = payload.get("action")
            if action not in ("buscar", "auto", "descargar"):
                raise ValueError
            status = (updater.check_update() if action == "buscar" else updater.auto_check_update() if action == "auto"
                      else updater.start_update_download())
            return self.send(200, json.dumps(status).encode(), "application/json")
        if self.path == "/api/perfil":
            return self.send(200, json.dumps(profile_mod.save_profile(payload)).encode(), "application/json")
        if self.path == "/api/perfil/exportar":
            name, folder = profile_mod.save_export(payload)
            return self.send(200, json.dumps({"file": name, "folder": folder}).encode(), "application/json")
        if self.path == "/api/tiles":
            action = payload.get("action", "")
            if action == "reorder":
                order = state.set_tile_order(payload.get("order"))
                _apply_meta_to_snapshot(tileOrder=order)
                return self.send(200, json.dumps({"tileOrder": order}).encode(), "application/json")
            if action in ("pin", "unpin"):
                pinned = state.update_pinned_tiles(action, payload.get("name"))
                _apply_meta_to_snapshot(pinnedTiles=pinned)
                return self.send(200, json.dumps({"pinnedTiles": pinned}).encode(), "application/json")
            hidden = state.update_hidden_tiles(action, payload.get("name"))
            _apply_meta_to_snapshot(hiddenTiles=hidden)
            refresh_again()
            return self.send(200, json.dumps({"hiddenTiles": hidden}).encode(), "application/json")
        mode = payload.get("mode", "login")
        if mode in ("open", "use"):
            # Solo abren una terminal. Con el bloqueo de lectura esperaban a que contestaran los proveedores.
            message = (state.open_tool if mode == "open" else state.start_profile)(
                payload["provider"], payload["alias"], *(("use",) if mode == "use" else ()))
        else:
            with utils._lock:
                message = state.start_profile(payload["provider"], payload["alias"], mode)
        if mode not in ("use", "open"):
            refresh_in_background(force=True)
        return self.send(200, json.dumps({"message": message}).encode(), "application/json")

    def _discard_body(self, limit: int) -> None:
        """Tras rechazar una petición: vacía lo que quede de su cuerpo para que el cliente llegue a leer la
        respuesta (cerrar con datos sin leer la corta) y cierra la conexión."""
        self.close_connection = True
        try:
            left = min(int(self.headers.get("Content-Length") or 0), limit)
            self.connection.settimeout(1)
            while left > 0 and (chunk := self.rfile.read1(min(left, 65536))):
                left -= len(chunk)
        except (AttributeError, OSError, ValueError):
            pass  # AttributeError: sin conexión real (la petición no llegó por un socket)

    def do_POST(self):
        # Mientras el cuerpo no se haya leído entero, la conexión no se puede reutilizar: esos bytes se
        # interpretarían como la siguiente petición (así una web podía colar otra con sus propias cabeceras).
        self.body_pending = True
        try:
            self._do_post()
        finally:
            if self.body_pending:
                self._discard_body(16 * 1024 * 1024 if self.allowed(True) else 64 * 1024)
                self.body_pending = False

    def _do_post(self):
        if self.path == "/api/ventana":
            if not self.allowed() or self.headers.get("X-ChosToken-Ventana") != "1" \
                    or not getattr(self.server, "interactive", False):
                return self.send(403, b"Acceso denegado", "text/plain")
            now = time.monotonic()
            if now - getattr(self.server, "window_asked", -10.0) >= 3:
                self.server.window_asked = now
                threading.Thread(target=open_and_watch, args=(self.server.launch_url, self.server),
                                 daemon=True).start()
            return self.send(200, b"{}", "application/json")
        if self.path not in _ALLOWED_POST_ROUTES or not self.allowed(True):
            return self.send(403, b"Acceso denegado", "text/plain")
        limit = _POST_LIMITS.get(self.path, 512)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= limit or self.headers.get("Transfer-Encoding"):
                raise ValueError
            try:
                body = self.rfile.read(size)
            except OSError:
                return self.send(408, b"Tiempo de espera agotado", "text/plain")
            self.body_pending = len(body) != size
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError
            return self._handle_post_payload(payload)
        except state.AliasValidationError as error:
            return self.error_message(400, str(error))
        except state.ProfileActionError as error:
            return self.error_message(error.status, str(error))
        except exports.BackupError as error:
            return self.error_message(400, str(error))
        except (ValueError, KeyError, TypeError, RecursionError):
            # RecursionError: un JSON con miles de niveles cortaba la conexión sin respuesta.
            return self.error_message(400, "Solicitud no permitida.")
        except (OSError, subprocess.SubprocessError):
            if self.path == "/api/backup":
                return self.error_message(503, "Sin acceso al estado.")
            if self.path == "/api/autostart":
                return self.error_message(503, "No se pudo cambiar el inicio automático.")
            if self.path in ("/api/tiles", "/api/aliases"):
                return self.error_message(503, "Sin acceso al estado.")
            if self.path.startswith("/api/perfil"):
                return self.error_message(503, "No se pudo guardar el archivo.")
            return self.error_message(503, "No se pudo abrir la terminal. Usa la configuración manual.")

    def _overlay_status_revision(self, now: float, local_now: dt.datetime):
        view = SNAPSHOT.get("overlay")
        stale_in = SNAPSHOT["at"] + obs.STALE_AFTER - now
        published_day = SNAPSHOT.get("overlay_day")
        if published_day is not None:
            if published_day != local_now.date():
                stale_in = 0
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
        return view, status, stale_in, revision

    def _wait_overlay(self, previous, capability, scope):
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
                    local_now = dt.datetime.now()
                    view, status, stale_in, revision = self._overlay_status_revision(now, local_now)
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

    def _handle_export(self, query: dict):
        kind = (query.get("kind") or ["daily"])[0]
        fmt = (query.get("format") or ["csv"])[0]
        d_from = (query.get("from") or [None])[0]
        d_to = (query.get("to") or [None])[0]
        cur = (query.get("currency") or [None])[0]
        wscope = (query.get("waterScope") or [None])[0]
        with _refresh_lock:
            document = SNAPSHOT.get("document")
        if document is None:
            return self.error_message(503, "Aún no hay datos cargados para exportar.")
        try:
            # Lee directamente los bloques ya construidos en memoria sin round-trip JSON.
            blocks_data = {k: b.value for k, b in document.blocks.items()}
            body, mime, fname = exports.export_data(
                blocks_data, kind, fmt, date_from=d_from, date_to=d_to, currency=cur, water_scope=wscope)
        except ValueError as err:
            return self.error_message(400, str(err))
        return self.send(200, body, mime, extra_headers={"Content-Disposition": f'attachment; filename="{fname}"'})

    def _handle_usage(self, query: dict):
        LAST_SEEN[0] = time.monotonic()
        force = query.get("refresh") == ["1"]
        bar = query.get("bar") == ["1"]
        compact = query.get("compact") == ["1"]
        light = bar or compact
        first = SNAPSHOT["body"] is None and SNAPSHOT.get("document") is None
        done = _inflight
        wall = SNAPSHOT.get("wall") or 0.0
        limit = snapshot_max_age()
        if force or first or time.monotonic() - SNAPSHOT["at"] > limit or (wall and time.time() - wall > limit):
            done = refresh_in_background(force)
        late = late_limits_pending()
        if not done and late and query.get("wait") == ["1"]:
            # Primera publicación con límites aún en camino: se responde al republicar, sin sondeos.
            futures_wait(late, timeout=3, return_when=FIRST_COMPLETED)
            if len(late_limits_pending()) < len(late):
                done = refresh_in_background()  # o la que ya lanzó la propia consulta al terminar
        if done and (query.get("wait") == ["1"] or (force and not light)):
            if not done.wait(timeout=3):
                return self.send(202, b'{"loading":true}', "application/json")
        with _refresh_lock:
            compact_values = SNAPSHOT.get("compact_values") if compact else None
            document = SNAPSHOT.get("document") if not light else None
            body = SNAPSHOT.get("compact" if compact else "bar" if bar else "body")
            refreshed = SNAPSHOT.get("refreshed")
            self.usage_updating = _inflight is not None or bool(late_limits_pending())
        if (not light and refreshed and document is not None
                and self.headers.get("X-ChosToken-Since") == document.since_token(refreshed)):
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

    def do_GET(self):
        if (self.headers.get("Content-Length") or "0").strip() != "0" or self.headers.get("Transfer-Encoding"):
            self.body_pending = True  # un GET con cuerpo tampoco puede dejar bytes para la siguiente petición
            self.close_connection = True
        try:
            target = urllib.parse.urlsplit(self.path)
            route = target.path
        except ValueError:
            return self.error_message(400, "Solicitud no permitida.")
        if route == "/api/overlay-obs/feed":
            denied = "Abre el overlay con un enlace de ChosToken vigente."
            if not self.allowed():
                return self.error_message(403, denied)
            capability = self.headers.get("X-ChosToken-Overlay", "")
            try:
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
        if route in ("/api/streamdeck/feed", "/api/streamdeck/icon.svg"):
            denied = "Abre Stream Deck con un enlace de ChosToken vigente."
            if not self.allowed():
                return self.error_message(403, denied)
            try:
                fields = urllib.parse.parse_qs(target.query, max_num_fields=8, keep_blank_values=True)
                scope = obs.scope_from_query(fields)
                capability = self.headers.get("X-ChosToken-Overlay") or (fields.get("key", [""])[0])
                tool_arg = fields.get("tool", [""])[0] or None
                win_arg = fields.get("window", ["short"])[0] or "short"
            except ValueError:
                return self.error_message(400, "Solicitud no permitida.")
            if not self.server.overlay_link.accepts(capability, scope):
                return self.error_message(403, denied)
            with _overlay_changed:
                now = dt.datetime.now()
                view, status, _, revision = self._overlay_status_revision(time.monotonic(), now)
                current_view = dict(view or obs.empty(status), status=status, revision=revision)
            LAST_SEEN[0] = time.monotonic()
            info = exports.streamdeck_payload(current_view, scope, tool=tool_arg, window=win_arg, now=now.astimezone())
            if route == "/api/streamdeck/icon.svg":
                return self.send(200, exports.streamdeck_svg(info), "image/svg+xml; charset=utf-8")
            return self.send(200, snapshots.encode(info), "application/json")
        if not self.allowed(route.startswith("/api/")):
            return self.error_message(403, "Acceso denegado. Abre ChosToken desde la aplicación.")
        if route == "/api/currency":
            currency = state.load_state().get("currency")
            return self.send(200, json.dumps(currency if currency in pricing.SUPPORTED_CURRENCIES else None).encode(),
                             "application/json")
        if route == "/api/prefs":
            return self.send(200, json.dumps(state.get_prefs()).encode(), "application/json")
        if route == "/api/autostart":
            return self.send(200, json.dumps(exports.get_autostart()).encode(), "application/json")
        if route == "/api/backup":
            body = json.dumps(exports.export_backup(), ensure_ascii=False, indent=2).encode("utf-8", "replace")
            fname = f"chostoken-backup-{dt.date.today().isoformat()}.json"
            return self.send(200, body, "application/json; charset=utf-8",
                             extra_headers={"Content-Disposition": f'attachment; filename="{fname}"'})
        if route == "/api/export":
            return self._handle_export(urllib.parse.parse_qs(target.query))
        if route == "/api/aliases":
            return self.send(200, json.dumps(state.get_alias_payload()).encode(), "application/json")
        if route == "/api/perfil":
            return self.send(200, json.dumps(profile_mod.read_profile()).encode(), "application/json")
        if route == "/api/actualizacion":
            return self.send(200, json.dumps(updater.update_status()).encode(), "application/json")
        if route == "/logo.png":
            return self._send_cached_file(utils.HERE / "assets/logo.png", "image/png", target.query)
        if route == "/overlay-obs":
            try:
                source = urllib.parse.parse_qs(target.query).get("vista") == ["obs"]
                body = versioned_html(utils.HERE / "web/obs" / ("source.html" if source else "index.html"))
            except OSError:
                return self.send(404, b"No encontrado", "text/plain")
            return self.send(200, body, "text/html; charset=utf-8", allow_same_origin_frame=True)
        if route.startswith("/web/"):
            status_code, resolved = resolve_web_asset(route)
            if status_code != 200 or resolved is None:
                return self.send(status_code, b"Acceso denegado" if status_code == 403 else b"No encontrado", "text/plain")
            asset_path, mime = resolved
            return self._send_cached_file(asset_path, mime, target.query)
        if route == "/api/ping":
            if self.path == "/api/ping?keep=1":
                LAST_SEEN[0] = time.monotonic()
            return self.send(200, b"chostoken", "text/plain")
        if route in ("/", "/index.html"):
            try:
                page = versioned_html(utils.HERE / "dashboard.html")
            except OSError:
                return self.send(503, "No se pudo leer el panel. Vuelve a instalar ChosToken.".encode(), "text/plain; charset=utf-8")
            return self.send(200, page, "text/html; charset=utf-8")
        if route == "/api/usage-profile":
            with _refresh_lock:
                document = SNAPSHOT.get("document")
            if document is None:
                return self.send(202, b'{"loading":true}', "application/json")
            return self.send(200, document.bytes("profile"), "application/json")
        if route == "/api/usage":
            return self._handle_usage(urllib.parse.parse_qs(target.query))
        self.send(404, b"No encontrado", "text/plain")


def main():
    return cli_mod.main(sys.modules[__name__])
