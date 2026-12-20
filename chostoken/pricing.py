"""Tabla de precios por token (LiteLLM) y tipo de cambio USD→EUR."""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

from chostoken import utils

# Como t3code y aiusage: precio por token de cada modelo según la tabla pública de
# LiteLLM, y el cambio USD→EUR de open.er-api.com. `precios.json` es una copia para
# funcionar sin internet; cada día se intenta renovar en `.cache/`. Con suscripción
# no pagas por token: es el valor que tendría ese uso a precio de API.

LITELLM_URL = "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
FX_URL = "https://open.er-api.com/v6/latest/USD"
PRICES: dict = {"table": {}, "usd_eur": 0.92, "date": None, "version": 0, "fx_date": None, "loaded": False}
_price_lock = threading.Lock()
_rate_memo: dict = {}
PRICE_PROVIDER_PREFIX = {"anthropic": "anthropic/", "openai": "openai/", "gemini": "gemini/"}
PRICES_MAX_BYTES = 16 * 1024 * 1024  # la tabla de LiteLLM ronda 1-2 MB
FX_MAX_BYTES = 256 * 1024


class SameHostRedirect(urllib.request.HTTPRedirectHandler):
    """Solo se sigue una redirección HTTPS al mismo servidor: los datos no pueden llegar de otro sitio."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if new.scheme != "https" or new.hostname != old.hostname:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_PUBLIC_HTTP = urllib.request.build_opener(SameHostRedirect())


def _public_open(request, timeout):
    return _PUBLIC_HTTP.open(request, timeout=timeout)


def fetch_public_json(url: str, limit: int):
    """GET con límite de tamaño: una respuesta más grande de lo razonable se descarta entera."""
    with _public_open(urllib.request.Request(url, headers={"User-Agent": utils.USER_AGENT}), timeout=5) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Respuesta demasiado grande")
    return json.loads(raw.decode("utf-8"))


def valid_rate(value) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def validated_rates(row) -> tuple | None:
    if not isinstance(row, (list, tuple)) or len(row) != 5:
        return None
    if not all(valid_rate(v) for v in row[:2]):
        return None
    if not all(v is None or valid_rate(v) for v in row[2:]):
        return None
    return tuple(row)


def validated_price_table(rows) -> dict:
    if not isinstance(rows, dict):
        return {}
    return {key: rates for key, row in rows.items()
            if isinstance(key, str) and key
            and (rates := validated_rates(row)) is not None}


def valid_price_date(value):
    if not isinstance(value, str):
        return None
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def load_prices():
    """Carga la copia más reciente: la renovada en .cache/ o la que viene con el programa."""
    best = None
    for path in (utils.DATA / ".cache" / "prices.json", utils.HERE / "precios.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        table = validated_price_table(data.get("precios"))
        date = valid_price_date(data.get("_fecha"))
        if table and (best is None or (date or "") > (best["date"] or "")):
            best = {"table": table, "date": date, "fx": data.get("_usd_eur")}
    fx = None
    try:
        fx = json.loads((utils.DATA / ".cache" / "fx.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    with _price_lock:
        before = (PRICES["table"], PRICES["date"], PRICES["usd_eur"], PRICES["fx_date"])
        if best:
            PRICES.update(table=best["table"], date=best["date"])
            if valid_rate(best["fx"]) and best["fx"] > 0:
                PRICES["usd_eur"] = float(best["fx"])
        if isinstance(fx, dict) and valid_rate(fx.get("usd_eur")) and fx["usd_eur"] > 0:
            PRICES.update(usd_eur=float(fx["usd_eur"]), fx_date=valid_price_date(fx.get("date")))
        PRICES["loaded"] = True
        if before != (PRICES["table"], PRICES["date"], PRICES["usd_eur"], PRICES["fx_date"]):
            PRICES["version"] += 1
            _rate_memo.clear()


def refresh_prices_if_old():
    """Una vez al día: precios nuevos de LiteLLM y cambio del día. Sin internet no pasa nada."""
    cache = utils.DATA / ".cache"
    today = dt.date.today().isoformat()
    changed = False
    try:
        cache.mkdir(exist_ok=True)
        if PRICES.get("date") != today:
            raw = fetch_public_json(LITELLM_URL, PRICES_MAX_BYTES)
            table = {}
            for key, entry in (raw.items() if isinstance(raw, dict) else ()):
                if not isinstance(entry, dict) or entry.get("mode") not in (None, "chat", "completion", "responses"):
                    continue
                rates = validated_rates([entry.get("input_cost_per_token"),
                                         entry.get("output_cost_per_token"),
                                         entry.get("cache_read_input_token_cost"),
                                         entry.get("cache_creation_input_token_cost"),
                                         entry.get("cache_creation_input_token_cost_above_1hr")])
                if isinstance(key, str) and key and rates is not None:
                    table[key] = rates
            if len(table) > 100:
                payload = json.dumps(
                    {"_fuente": "LiteLLM", "_fecha": today, "_usd_eur": PRICES["usd_eur"], "precios": table},
                    separators=(",", ":")).encode("utf-8")
                utils.atomic_write(cache / "prices.json", lambda f: f.write(payload))
                changed = True
    except (OSError, ValueError, urllib.error.URLError, TimeoutError):
        pass
    try:
        if PRICES.get("fx_date") != today:
            payload = fetch_public_json(FX_URL, FX_MAX_BYTES)
            rates = payload.get("rates") if isinstance(payload, dict) else None
            rate = rates.get("EUR") if isinstance(rates, dict) else None
            if valid_rate(rate) and rate > 0:
                payload = json.dumps({"usd_eur": rate, "date": today}).encode("utf-8")
                utils.atomic_write(cache / "fx.json", lambda f: f.write(payload))
                changed = True
    except (OSError, ValueError, urllib.error.URLError, TimeoutError):
        pass
    if changed:
        # Cambiar la tabla entre lecturas para que una suma no mezcle dos versiones.
        with utils._lock:
            load_prices()
    return changed


def rates_for(model: str):
    """Precio de entrada, salida, lectura de caché y escrituras de 5 minutos y de 1 hora."""
    key = (model or "").strip().lower()
    if key in _rate_memo:
        return _rate_memo[key]
    table = PRICES["table"]
    slug = re.sub(r"[^a-z0-9.]+", "-", key).strip("-")  # "Gemini 4 Neon" → "gemini-4-neon"
    found = None
    names = tuple(name for name in dict.fromkeys((key, slug)) if name)
    for name in names:
        generic = validated_rates(table.get(name))
        prefix = PRICE_PROVIDER_PREFIX.get(utils.family_of(name, ""))
        official = validated_rates(table.get(prefix + name)) if prefix else None
        found = generic if generic is not None else official
        if found is not None:
            break
    if found is None:
        # Dos revendedores no tienen por qué cobrar lo mismo por el mismo nombre.
        suffixes = tuple("/" + name for name in names)
        alternatives = {rates for k, row in table.items() if k.endswith(suffixes)
                        and (rates := validated_rates(row)) is not None}
        if len(alternatives) == 1:
            found = alternatives.pop()
    _rate_memo[key] = found
    return found


def cost_of(model: str, breakdown) -> float | None:
    """Coste en USD de (entrada sin caché, salida, caché leída, caché escrita)."""
    rates = rates_for(model)
    if not rates or not breakdown:
        return None
    i, o, cache_read, cache_write = rates[:4]
    inp, out, cr, cw = breakdown[:4]
    long_write = breakdown[4] if len(breakdown) > 4 else 0
    long_rate = rates[4] if len(rates) > 4 else None
    if long_rate is None:
        long_rate = (i * 2 if "claude" in model.lower()
                     else cache_write if cache_write is not None else i)
    try:
        subtotal = (inp * i + out * o + cr * (cache_read if cache_read is not None else i)
                    + cw * (cache_write if cache_write is not None else i) + long_write * long_rate)
    except OverflowError:
        return None
    return subtotal if valid_rate(subtotal) else None
