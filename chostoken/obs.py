"""Vista reducida de ChosToken para un overlay local de solo lectura (OBS)."""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import tempfile
import threading

from chostoken import profile, state, utils


LINK_FILE = ".overlay-obs.json"
SERVICES = ("claude", "codex", "antigravity")
WINDOWS = {18_000: "short", 604_800: "weekly"}
# Las nuevas van al final: la clave de un enlace depende de su lista de métricas y los ya copiados deben seguir valiendo.
METRICS = ("short", "weekly", "tokens", "api", "reset", "model", "limit")
MODEL_IN_USE_SECONDS = 6 * 3600  # sin uso en este tiempo ya no se puede decir que sea el modelo en uso
RECENT_READING_SECONDS = 30 * 60
JUST_RESET_SECONDS = 5 * 60  # como BACK_WAIT en overlay.js: margen para que llegue la primera lectura tras el reinicio
# Solo familias públicas: un nombre propio o de empresa (ajustes finos, pasarelas) no debe salir en un directo.
_PUBLIC_MODEL = re.compile(r"(?:(?:[a-z]{2,6}\.)?anthropic\.)?claude-[a-z0-9]|gpt-(?:\d|oss)|o\d|codex-|gemini[- ]\d|gemma[- ]\d")
DEFAULT_SCOPE = (SERVICES, METRICS[:3])


def _scope(tools, metrics):
    if (not isinstance(tools, list) or not tools or not isinstance(metrics, list) or
            len(tools) > len(SERVICES) or len(metrics) > len(METRICS) or
            any(not isinstance(tool, str) or tool not in SERVICES for tool in tools) or
            any(not isinstance(metric, str) or metric not in METRICS for metric in metrics) or
            len(set(tools)) != len(tools) or len(set(metrics)) != len(metrics)):
        raise ValueError("Selección de overlay no válida.")
    return tuple(s for s in SERVICES if s in tools), tuple(m for m in METRICS if m in metrics)


def scope_from_payload(payload):
    if "tools" not in payload and "metrics" not in payload:
        return DEFAULT_SCOPE
    return _scope(payload.get("tools"), payload.get("metrics"))


def scope_from_query(query):
    if "tools" not in query and "metrics" not in query:
        return DEFAULT_SCOPE
    if len(query.get("tools", ())) != 1 or len(query.get("metrics", ())) != 1:
        raise ValueError("Selección de overlay incompleta.")
    return _scope(query["tools"][0].split(","), query["metrics"][0].split(",") if query["metrics"][0] else [])


def quota_clock(view, scope, now):
    """Solo ventanas elegidas: estado vencido y tiempo hasta el siguiente cambio, sin publicar la fecha."""
    expired = []
    next_seconds = None
    services, metrics = scope
    windows = [name for name in WINDOWS.values() if name in metrics]
    if not windows and "reset" in metrics:
        windows = list(WINDOWS.values())
    if not windows:
        return (), None
    for service in services:
        row = view["tools"].get(service) or {}
        if row.get("status") != "ok":
            continue
        delays = []
        for name in windows:
            stamp = utils.parse_time((row.get(name) or {}).get("resetsAt"))
            if stamp is not None:
                delays.append((stamp - now).total_seconds())
        if any(delay <= 0 for delay in delays):
            expired.append(service)
        elif delays:
            nearest = min(delays)
            next_seconds = nearest if next_seconds is None else min(next_seconds, nearest)
    return tuple(expired), next_seconds


def filter_scope(view, scope):
    """Proyección mínima: nunca incluye cifras o reinicios no elegidos para esta fuente."""
    tools, metrics = scope
    result = {k: view.get(k) for k in ("status", "refreshedAt", "revision", "lowPercent")}
    if "api" in metrics:
        result["usdEur"] = view.get("usdEur")
        if isinstance(view.get("fxRates"), dict):
            result["fxRates"] = view.get("fxRates")
    result["tools"] = {}
    for service in tools:
        row = view["tools"].get(service) or {}
        visible = {}
        if "tokens" in metrics:
            visible["tokens"] = row.get("tokens")
        if "api" in metrics:
            visible.update(apiUsd=row.get("apiUsd"), apiPartial=bool(row.get("apiPartial")))
        for key in ("short", "weekly"):
            show_reset = "reset" in metrics and (key in metrics or not {"short", "weekly"}.intersection(metrics))
            if key not in metrics and not show_reset:
                continue
            raw = row.get(key) or {}
            quota = {}
            if key in metrics:
                quota["remaining"] = raw.get("remaining")
            if show_reset:
                quota["resetsAt"] = raw.get("resetsAt")
            visible[key] = quota if any(v is not None for v in quota.values()) else None
        if "model" in metrics:
            visible["model"] = row.get("model")
        if "limit" in metrics:
            visible["limit"] = row.get("limit")
        has_value = any(v is not None for k, v in visible.items() if k != "apiPartial")
        visible["status"] = row.get("status", "unavailable") if has_value else "unavailable"
        if has_value and service in view.get("_expired_quotas", ()):
            visible["status"] = "stale"
        result["tools"][service] = visible
    return result


STALE_AFTER = 180.0  # la bandeja refresca cada 125 s; deja margen para completar la lectura


def load_link():
    """Lee únicamente la preferencia del overlay. No sigue enlaces a otros archivos."""
    path = utils.DATA / LINK_FILE
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 512:
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        port, token = payload["port"], payload.get("secret", payload.get("capability"))
        if (type(port) is int and 0 < port <= 65535 and isinstance(token, str)
                and len(token) == 64 and all(char in "0123456789abcdef" for char in token)):
            return port, token if payload.get("version") == 2 and "secret" in payload else None
    except (OSError, UnicodeError, ValueError, TypeError, KeyError):
        pass
    return None


def store_link(port, secret):
    # El temporal es privado y se sustituye la entrada, nunca el destino de un posible enlace.
    path = utils.DATA / LINK_FILE
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = handle.name
        try:
            handle.write(json.dumps({"port": port, "version": 2, "secret": secret}).encode())
            handle.close()
            os.replace(temp, path)
        finally:
            try:
                os.unlink(temp)
            except FileNotFoundError:
                pass


class Link:
    """Capacidad separada; solo sirve para el feed agregado, no para el panel."""

    def __init__(self, port):
        self.port = port
        self.lock = threading.Lock()
        stored = load_link()
        self.secret = stored[1] if stored and stored[0] == port else None
        self._secret_bytes = bytes.fromhex(self.secret) if self.secret else None
        self.port_changed = bool(stored and stored[0] != port)

    def _key(self, scope):
        tools, metrics = scope
        # Solo el motor conoce el secreto. La clave exportada no deriva otros permisos.
        label = ("overlay-v2/" + ",".join(tools) + "/" + ",".join(metrics)).encode("ascii")
        key_bytes = self._secret_bytes if self._secret_bytes is not None else bytes.fromhex(self.secret)
        return hmac.new(key_bytes, label, hashlib.sha256).hexdigest()

    def issue(self, rotate=False, scope=DEFAULT_SCOPE):
        with self.lock:
            if rotate or self.secret is None:
                secret = secrets.token_hex(32)
                store_link(self.port, secret)
                self.secret = secret
                self._secret_bytes = bytes.fromhex(secret)
            return {"capability": self._key(scope), "portChanged": self.port_changed}

    def accepts(self, presented, scope=DEFAULT_SCOPE):
        with self.lock:
            return bool(self.secret is not None and len(presented) == 64 and presented.isascii()
                        and secrets.compare_digest(presented, self._key(scope)))


def _number(value):
    if type(value) is int:
        return value if value >= 0 else None
    return value if type(value) is float and math.isfinite(value) and value >= 0 else None


def _tool():
    return {"status": "unavailable", "tokens": None, "apiUsd": None, "apiPartial": False,
            "short": None, "weekly": None, "model": None, "limit": None}


def public_model(model) -> str | None:
    """«Opus 5.5», «GPT-5»… o None si no se reconoce como un modelo público."""
    if not isinstance(model, str) or not _PUBLIC_MODEL.match(model.strip().lower().split("/")[-1]):
        return None
    name = profile.model_display(model.strip().split("/")[-1])
    return name if len(name) <= 32 and re.fullmatch(r"[\w .()+-]+", name) else None


def _account_limit(tile, refreshed):
    """(¿agotada?, reinicio, ventana) de una cuenta, o None si su lectura ya no permite saberlo."""
    cached = bool(tile.get("stale") or tile.get("cachedAt") or tile.get("offline"))
    blocked, known = [], False
    for window in tile.get("windows") or []:
        metric, used = WINDOWS.get(window.get("windowSeconds")), _number(window.get("usedPercent"))
        if metric is None or used is None:
            continue
        known = True
        reset = utils.parse_time(window.get("resetsAt"))
        # Recién reiniciada y aún sin lectura nueva: sigue «volviendo», no con un 0 % que ya no es verdad.
        if used >= 100 and not (reset and refreshed and (refreshed - reset).total_seconds() > JUST_RESET_SECONDS):
            blocked.append((reset, metric))
    if not known:
        return None
    if blocked:
        if any(reset is None for reset, _ in blocked):
            return None if cached else (True, None, blocked[0][1])
        # Con la de 5 h y la semanal agotadas no se vuelve hasta que se reinicie la última.
        return (True, *max(blocked, key=lambda item: item[0]))
    seen = utils.parse_time(tile.get("cachedAt"))
    if cached and not (seen and refreshed and (refreshed - seen).total_seconds() <= RECENT_READING_SECONDS):
        return None
    return False, None, None


def _service_limit(accounts):
    """Una herramienta está en pausa solo si lo están todas sus cuentas visibles; vuelve con la primera."""
    if not accounts:
        return None
    if not all(reached for reached, _, _ in accounts):
        return {"reached": False}
    dated = [item for item in accounts if item[1] is not None]
    _, reset, metric = min(dated, key=lambda item: item[1]) if dated else accounts[0]
    return {"reached": True, "window": metric, "resetsAt": utils.iso(reset)}


def empty(status):
    return {"status": status, "refreshedAt": None, "usdEur": None, "fxRates": None, "lowPercent": 20,
            "tools": {name: _tool() for name in SERVICES}}


def project(data, low_percent: int | None = None):
    """Proyección literal: no devuelve alias, claves, proyectos, perfiles ni historial."""
    result = empty("ok")
    known_prices = set()
    refreshed = utils.parse_time(data.get("refreshedAt"))
    result["refreshedAt"] = utils.iso(refreshed)
    result["lowPercent"] = int(state.get_pref("notifyLowPercent") if low_percent is None else low_percent)
    cost = data.get("cost") or {}
    rate = _number(cost.get("usdEur"))
    if rate and cost.get("fxDate"):
        result["usdEur"] = rate
    raw_rates = cost.get("rates")
    if isinstance(raw_rates, dict) and cost.get("fxDate"):
        clean_rates = {k: float(v) for k, v in raw_rates.items() if isinstance(k, str) and _number(v) and v > 0}
        if clean_rates:
            result["fxRates"] = clean_rates
    tools = result["tools"]
    missing_price = set()
    for row in data.get("tools") or []:
        label = row.get("tool")
        if not isinstance(label, str):
            continue
        service = profile.service_of(label)
        if service not in tools:
            continue
        tokens = _number(row.get("today"))
        if tokens is None:
            continue
        view = tools[service]
        view["tokens"] = (view["tokens"] or 0) + tokens
        priced = _number(row.get("pricedTokensToday")) or 0
        amount = _number(row.get("costToday"))
        if amount is not None and (tokens == 0 or priced > 0):
            view["apiUsd"] = (view["apiUsd"] or 0) + amount
            if priced > 0:
                known_prices.add(service)
        if row.get("unpricedTokensToday") or (tokens and (not priced or amount is None)):
            missing_price.add(service)

    newest = {}
    for label, latest in (data.get("lastModels") or {}).items():
        service = profile.service_of(label)
        if service in tools and refreshed and latest[0] >= refreshed.timestamp() - MODEL_IN_USE_SECONDS:
            newest[service] = max(newest.get(service, (0, "")), tuple(latest))
    for service, (_, model) in newest.items():
        tools[service]["model"] = public_model(model)

    hidden = set(data.get("hiddenTiles") or ())
    chosen = {}
    accounts = {}
    for tile in data.get("providers") or []:
        key = tile.get("key")
        if not isinstance(key, str):
            continue
        service = key.partition(":")[0]
        if service not in tools or state.tile_hidden(tile, hidden) or tile.get("status") != "ok":
            continue
        if (limit := _account_limit(tile, refreshed)) is not None:
            accounts.setdefault(service, []).append(limit)
        cached = bool(tile.get("stale") or tile.get("cachedAt") or tile.get("offline"))
        for window in tile.get("windows") or []:
            metric = WINDOWS.get(window.get("windowSeconds"))
            used = _number(window.get("usedPercent"))
            if metric is None or used is None or used > 100:
                continue
            reset = utils.parse_time(window.get("resetsAt"))
            old = cached or bool(reset and refreshed and reset <= refreshed)
            rank = (old, 100 - used)
            current = chosen.get((service, metric))
            if current is None or rank < current:
                chosen[(service, metric)] = rank
                tools[service][metric] = {"remaining": rank[1], "resetsAt": utils.iso(reset)}

    source_services = {"Claude Code": "claude", "Codex": "codex", "Antigravity": "antigravity"}
    stale = {source_services[w["source"]] for w in data.get("dataWarnings") or ()
             if w.get("source") in source_services
             and w.get("message", "").startswith(("Lectura incompleta.", "Algunos archivos"))}
    for service, view in tools.items():
        view["limit"] = _service_limit(accounts.get(service))
        if service in missing_price and service not in known_prices:
            # Una fila histórica con cero hoy no convierte otro uso sin precio en 0 €.
            view["apiUsd"] = None
        view["apiPartial"] = view["apiUsd"] is not None and service in missing_price
        if any(view[k] is not None for k in ("tokens", "apiUsd", "short", "weekly", "model")):
            old_quota = any(chosen.get((service, metric), (False,))[0] for metric in WINDOWS.values())
            view["status"] = "stale" if service in stale or old_quota else "ok"
    return result
