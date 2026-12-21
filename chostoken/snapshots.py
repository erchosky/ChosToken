"""Bloques de un mismo refresco. Ninguna petición a proveedores; sin E/S bajo el bloqueo de publicación."""
from __future__ import annotations

import json
import threading
from chostoken import pricing, state, utils
from chostoken.quota import clone_json

CURRENCY_SYMBOLS = {
    "EUR": "€", "USD": "$", "GBP": "£", "MXN": "MX$", "BRL": "R$",
    "CAD": "CA$", "JPY": "¥", "CHF": "CHF ", "AUD": "A$", "ARS": "AR$", "COP": "COP ", "CLP": "CLP ",
}


def format_bar_compact_tokens(n: int) -> str:
    # Los umbrales cuentan el redondeo: 999 950 es «1.0M», no «1000.0k».
    if n >= 999_950_000:
        return f"{n / 1_000_000_000:.1f}G"
    if n >= 999_950:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(int(n))


def compute_bar_text(bar: list, mode: str, today_tokens: int, today_cost_usd: float | None,
                     currency: str, rates: dict) -> str | None:
    """Genera el texto corto para la barra de menús de macOS / bandeja de Windows."""
    if mode == "tokens":
        return format_bar_compact_tokens(today_tokens) + " tok"
    if mode == "cost":
        if today_cost_usd is None:
            return "—"
        rate = float((rates or {}).get(currency) or pricing.DEFAULT_FX_RATES.get(currency, 1.0))
        val = today_cost_usd * rate
        sym = CURRENCY_SYMBOLS.get(currency, currency + " ")
        whole = currency in ("JPY", "CLP", "COP")  # monedas sin céntimos, como en el panel
        if 0 < val < 0.01 and not whole:
            return f"<0.01{sym}" if currency == "EUR" else f"{sym}<0.01"
        formatted = f"{val:.0f}" if val >= 100 or whole else f"{val:.2f}"
        return f"{formatted} {sym}" if currency == "EUR" else f"{sym}{formatted}"
    if isinstance(mode, str) and mode.startswith("tile:"):
        target = mode[5:]
        match = next((row for row in bar if row.get("key") == target or row.get("name") == target), None)
        if match is not None and not match.get("offline"):
            rem = int(round(match["remaining"]))
            short = (match["name"] or "").split(" · ")[0][:2]
            return f"{short} {rem}%" if short else f"{rem}%"
    live = [row for row in bar if not row.get("offline") and not row.get("stale")]
    if live:
        return f"{int(round(min(live, key=lambda r: r['remaining'])['remaining']))}%"
    return None


def build_bar_rows(providers: list, hidden: set) -> tuple[list, list]:
    bar, bar_with_keys = [], []
    for provider in providers:
        if provider.get("status") != "ok" or state.tile_hidden(provider, hidden):
            continue
        used = [w["usedPercent"] for w in provider.get("windows") or []
                if isinstance(w.get("usedPercent"), (int, float)) and not isinstance(w["usedPercent"], bool)]
        if used:
            row = {"name": provider["name"], "offline": bool(provider.get("offline")),
                   "stale": bool(provider.get("stale") or provider.get("cachedAt")),
                   "cachedAt": provider.get("cachedAt"),
                   "remaining": max(0, min(100, 100 - max(used)))}
            bar.append(row)
            bar_with_keys.append(dict(row, key=provider.get("key") or provider["name"]))
    return bar, bar_with_keys

def encode(value):
    raw = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
    if b"@" in raw:
        raw = json.dumps(utils.private_copy(value), separators=(",", ":"), allow_nan=False).encode()
    return raw

class Block:
    """Su origen no se modifica después de publicarlo. Se codifica solo cuando se solicita."""
    def __init__(self, value):
        self.value = value
        self.raw = None
        self.lock = threading.Lock()

    def bytes(self):
        with self.lock:
            if self.raw is None:
                self.raw = encode(self.value)
            return self.raw

class Document:
    HISTORY = ("spend", "models", "tools", "cost", "impact", "projects", "projectsByTool", "projectsIndex", "daySessions", "streak", "antigravity")
    def __init__(self, data, previous=None):
        self.blocks = {}
        for key in (*self.HISTORY, "profile"):
            if key not in data:
                continue
            old = previous.blocks.get(key) if previous else None
            self.blocks[key] = old if old is not None and old.value is data[key] else Block(data[key])
        self.profile_revision = (previous.profile_revision if previous else 0) + int(
            previous is None or self.blocks.get("profile") is not previous.blocks.get("profile"))
        # Las ventanas de cuotas SÍ se modifican en posteriores previsiones. Congelarlas ya con una copia
        # propia: update_meta() vuelve a codificarlas desde otro hilo mientras el refresco sigue trabajando.
        self._meta_values = {key: clone_json(value) for key, value in data.items() if key not in self.blocks}
        self.meta = encode(self._meta_values)
        self.lock = threading.Lock()
        self.cached = {}
        # Cambia con cada update_meta(): orden, fijadas o idioma no cambian refreshedAt, y sin esto otra
        # ventana que pregunta «¿hay algo desde X?» recibía 204 y se quedaba con lo anterior.
        self.meta_revision = 0

    def update_meta(self, edits: dict):
        with self.lock:
            self.meta_revision += 1
            self._meta_values = dict(self._meta_values, **clone_json(edits), metaRevision=self.meta_revision)
            self.meta = encode(self._meta_values)
            self.cached.clear()

    def since_token(self, refreshed: str) -> str:
        """Lo que el panel devuelve en X-ChosToken-Since para saber si ya tiene esta versión."""
        return refreshed if not self.meta_revision else f"{refreshed}#{self.meta_revision}"

    def bytes(self, view="full"):
        with self.lock:
            if view in self.cached:
                return self.cached[view]
            revision = b'"profileRevision":' + str(self.profile_revision).encode()
            if view == "profile":
                block = self.blocks.get("profile")
                parts = [revision, b'"profile":' + (block.bytes() if block else b'{}')]
            else:
                parts = [self.meta[1:-1]] if len(self.meta) > 2 else []
                for key, block in self.blocks.items():
                    if view == "panel" and key == "profile":
                        continue
                    parts.append(b'"' + key.encode("ascii") + b'":' + block.bytes())
                if view == "panel":
                    parts.append(revision)
            result = b'{' + b','.join(parts) + b'}'
            # Retiene `panel` y `profile` simultáneamente (vistas disjuntas); no retiene `full` junto a ellas.
            if view == "full":
                self.cached.clear()
            else:
                self.cached.pop("full", None)
            self.cached[view] = result
            return result
