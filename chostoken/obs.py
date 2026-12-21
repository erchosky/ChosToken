"""Vista reducida de ChosToken para un overlay local de solo lectura (OBS)."""
from __future__ import annotations

import json
import math
import os
import secrets
import tempfile
import threading

from chostoken import profile, state, utils


LINK_FILE = ".overlay-obs.json"
SERVICES = ("claude", "codex", "antigravity")
WINDOWS = {18_000: "short", 604_800: "weekly"}
STALE_AFTER = 180.0  # la bandeja refresca cada 125 s; deja margen para completar la lectura


def load_link():
    """Lee únicamente la preferencia del overlay. No sigue enlaces a otros archivos."""
    path = utils.DATA / LINK_FILE
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 512:
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        port, token = payload["port"], payload["capability"]
        if (type(port) is int and 0 < port <= 65535 and isinstance(token, str)
                and len(token) == 64 and all(char in "0123456789abcdef" for char in token)):
            return port, token
    except (OSError, UnicodeError, ValueError, TypeError, KeyError):
        pass
    return None


def store_link(port, capability):
    # El temporal es privado y se sustituye la entrada, nunca el destino de un posible enlace.
    path = utils.DATA / LINK_FILE
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = handle.name
        try:
            handle.write(json.dumps({"port": port, "capability": capability}).encode())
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
        self.capability = stored[1] if stored and stored[0] == port else None
        self.port_changed = bool(stored and stored[0] != port)

    def issue(self, rotate=False):
        with self.lock:
            if rotate or self.capability is None:
                capability = secrets.token_hex(32)
                store_link(self.port, capability)
                self.capability = capability
            return {"capability": self.capability, "portChanged": self.port_changed}

    def accepts(self, presented):
        with self.lock:
            return bool(self.capability is not None and len(presented) == 64 and presented.isascii()
                        and secrets.compare_digest(presented, self.capability))


def _number(value):
    if type(value) is int:
        return value if value >= 0 else None
    return value if type(value) is float and math.isfinite(value) and value >= 0 else None


def _tool():
    return {"status": "unavailable", "tokens": None, "apiUsd": None, "apiPartial": False,
            "short": None, "weekly": None}


def empty(status):
    return {"status": status, "refreshedAt": None, "usdEur": None,
            "tools": {name: _tool() for name in SERVICES}}


def project(data):
    """Proyección literal: no devuelve alias, claves, proyectos, perfiles ni historial."""
    result = empty("ok")
    known_prices = set()
    refreshed = utils.parse_time(data.get("refreshedAt"))
    result["refreshedAt"] = utils.iso(refreshed)
    cost = data.get("cost") or {}
    rate = _number(cost.get("usdEur"))
    if rate and cost.get("fxDate"):
        result["usdEur"] = rate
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

    hidden = set(data.get("hiddenTiles") or ())
    chosen = {}
    for tile in data.get("providers") or []:
        key = tile.get("key")
        if not isinstance(key, str):
            continue
        service = key.partition(":")[0]
        if service not in tools or state.tile_hidden(tile, hidden) or tile.get("status") != "ok":
            continue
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
        if service in missing_price and service not in known_prices:
            # Una fila histórica con cero hoy no convierte otro uso sin precio en 0 €.
            view["apiUsd"] = None
        view["apiPartial"] = view["apiUsd"] is not None and service in missing_price
        if any(view[k] is not None for k in ("tokens", "apiUsd", "short", "weekly")):
            old_quota = any(chosen.get((service, metric), (False,))[0] for metric in WINDOWS.values())
            view["status"] = "stale" if service in stale or old_quota else "ok"
    return result
