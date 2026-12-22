"""Lógica pura de previsión de cuotas, limpieza de picos/cierres y utilidades de tarjetas."""

from __future__ import annotations

import datetime as dt
import math
import re
import time

from chostoken import utils
from chostoken.prefs import _has_control_chars

KEEP_TILE_DAYS = 45
QUOTA_SAMPLE_SECONDS = 60
QUOTA_KEEP_SECONDS = 6 * 3600
QUOTA_DAILY_KEEP_DAYS = 400
QUOTA_RESETS_MAX = 180
SURPLUS_MIN_PERCENT = 20
JUST_RESET_SECONDS = 5 * 60  # como BACK_WAIT en overlay.js: margen para que llegue la primera lectura tras el reinicio


def clone_json(value):
    """Copia estructural rápida para árboles JSON (dicts, listas y escalares)."""
    if isinstance(value, dict):
        return {k: clone_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clone_json(v) for v in value]
    return value


def clean_hidden(items) -> set[str]:
    return {item for item in (items if isinstance(items, (list, tuple, set)) else ()) if isinstance(item, str) and item.strip()}


def clean_key_list(items, limit: int = 64) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in (items if isinstance(items, (list, tuple)) else ()):
        if isinstance(item, str):
            clean = item.strip()
            if 0 < len(clean) <= 120 and "@" not in clean and not _has_control_chars(clean) and clean not in seen:
                seen.add(clean)
                out.append(clean)
                if len(out) >= limit:
                    break
    return out


def tile_hidden(tile: dict, hidden) -> bool:
    return (tile.get("key") or tile.get("name")) in hidden or tile.get("name") in hidden


def detached_tile(name, key):
    provider, _, alias = key.partition("/")
    service = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini CLI"}.get(provider)
    if not service or not alias:
        return False
    prefixes = (f"{service} · {alias[:1].upper() + alias[1:]}", f"{service} · {alias.capitalize()}")
    return any(name == p or name.startswith(p + " · ") for p in prefixes)


def surplus_percent(window: dict, now: float) -> int | None:
    """% que se va a perder en una ventana larga a punto de reiniciarse, o None si no merece un aviso.

    Solo cuenta en el último séptimo de la ventana (un día en la semanal, tres como mucho en la mensual):
    en las de 5 h y las diarias siempre sobra algo y avisar cada vez sería ruido."""
    seconds, used = window.get("windowSeconds"), window.get("usedPercent")
    if not is_number(seconds) or seconds < 2 * 86400 or not is_number(used):
        return None
    reset = utils.parse_time(window.get("resetsAt"))
    if reset is None or not 0 < reset.timestamp() - now <= min(seconds / 7, 3 * 86400):
        return None
    left = max(0.0, min(100.0, 100.0 - used))
    forecast = window.get("forecast")
    if isinstance(forecast, dict):
        if forecast.get("exhaustsAt"):
            return None  # a este ritmo se agota antes: no sobra nada
        if is_number(forecast.get("leftAtReset")):
            left = min(left, float(forecast["leftAtReset"]))
    return round(left) if left >= SURPLUS_MIN_PERCENT else None


def without_forecast(tile: dict) -> dict:
    """Copia para guardar: una previsión antigua no debe reaparecer en una tarjeta sin conexión."""
    if not any("forecast" in w or "surplusPercent" in w for w in tile.get("windows") or []):
        return tile
    return dict(tile, windows=[{k: v for k, v in w.items() if k not in ("forecast", "surplusPercent")}
                               for w in tile["windows"]])


def past_reset(window: dict, now: float) -> dict:
    """Ventana de una lectura antigua cuya hora de reinicio ya pasó: vuelve a estar libre y se dice (`wasReset`).

    Sin esto, una cuenta agotada que se cierra para entrar con otra seguía en 0 % para siempre."""
    reset = utils.parse_time(window.get("resetsAt"))
    if reset is None or now - reset.timestamp() <= JUST_RESET_SECONDS or not is_number(window.get("usedPercent")):
        return window
    return dict(window, usedPercent=0.0, resetsAt=None, wasReset=True)


def stale_tile(entry: dict, note: str | None = None, now: float | None = None) -> dict:
    tile = clone_json(without_forecast(entry["tile"]))
    if tile.get("status") == "paused":
        return tile
    now = time.time() if now is None else now
    tile["windows"] = [past_reset(w, now) for w in tile.get("windows") or []]
    tile.update(offline=note is None, stale=note is not None,
                cachedAt=utils.iso(utils.parse_time(entry.get("seenAt"))), note=note)
    return tile


def clean_quota_daily(raw) -> dict:
    """Normaliza los picos diarios guardados: solo claves anónimas, días ISO y % 0–100."""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for tkey, days in raw.items():
        if not isinstance(tkey, str) or not tkey or "@" in tkey or not isinstance(days, dict):
            continue
        clean_days = {}
        for day, wins in days.items():
            if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not isinstance(wins, dict):
                continue
            clean_wins = {}
            for label, pct in wins.items():
                if (isinstance(label, str) and label and "@" not in label
                        and not isinstance(pct, bool) and isinstance(pct, (int, float))
                        and math.isfinite(pct) and 0.0 <= float(pct) <= 100.0):
                    clean_wins[label] = round(float(pct), 1)
            if clean_wins:
                clean_days[day] = clean_wins
        if clean_days:
            out[tkey] = clean_days
    return out


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def clean_quota_history(raw) -> dict:
    """Muestras guardadas con su forma esperada: una entrada dañada dejaba sin previsión a todas las cuentas."""
    out: dict = {}
    for key, entry in (raw.items() if isinstance(raw, dict) else ()):
        if not isinstance(key, str) or not isinstance(entry, dict):
            continue
        samples = [list(s[:2]) for s in (entry.get("samples") if isinstance(entry.get("samples"), list) else ())
                   if isinstance(s, list) and len(s) >= 2 and is_number(s[0]) and is_number(s[1])]
        clean = {"resetsAt": entry.get("resetsAt"), "samples": samples}
        if is_number(entry.get("peak")):
            clean["peak"] = float(entry["peak"])
        if is_number(entry.get("last")):
            clean["last"] = float(entry["last"])
        if entry.get("idle") is True:
            clean["idle"] = True
        out[key] = clean
    return out


def clean_tiles(raw) -> dict:
    """Tarjetas recordadas utilizables: {clave: {"tile": {"name", …}, "seenAt"}}, en copia propia."""
    out: dict = {}
    for key, entry in (raw.items() if isinstance(raw, dict) else ()):
        tile = entry.get("tile") if isinstance(entry, dict) else None
        if not isinstance(key, str) or not isinstance(tile, dict):
            continue
        windows = tile.get("windows")
        clean = clone_json(entry)
        clean["tile"]["windows"] = [clone_json(w) for w in windows if isinstance(w, dict)] if isinstance(windows, list) else []
        clean["tile"].setdefault("name", key)
        clean["seenAt"] = entry["seenAt"] if is_number(entry.get("seenAt")) else 0
        out[key] = clean
    return out


def seed_daily_from_history(daily: dict, history) -> bool:
    """Siembra picos diarios desde muestras existentes de quotaHistory. Devuelve True si añadió datos."""
    if not isinstance(history, dict):
        return False
    dirty = False
    for composite, entry in history.items():
        if not isinstance(composite, str) or "|" not in composite or not isinstance(entry, dict):
            continue
        tkey, label = composite.split("|", 1)
        if not tkey or not label or "@" in tkey or "@" in label:
            continue
        for sample in entry.get("samples") or ():
            if (not isinstance(sample, list) or len(sample) < 2
                    or isinstance(sample[0], bool) or not isinstance(sample[0], (int, float))
                    or isinstance(sample[1], bool) or not isinstance(sample[1], (int, float))
                    or not math.isfinite(sample[1]) or not 0.0 <= float(sample[1]) <= 100.0):
                continue
            try:
                day = utils.local_day(dt.datetime.fromtimestamp(float(sample[0]), dt.timezone.utc))
            except (OverflowError, OSError, ValueError):
                continue
            pct = round(float(sample[1]), 1)
            by_day = daily.setdefault(tkey, {}).setdefault(day, {})
            if pct > by_day.get(label, -1.0):
                by_day[label] = pct
                dirty = True
    return dirty


def clean_quota_resets(raw) -> dict:
    """Normaliza el historial de ventanas cerradas al reiniciarse (cuota desperdiciada y 100 %)."""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for tkey, items in raw.items():
        if not isinstance(tkey, str) or not tkey or "@" in tkey or not isinstance(items, list):
            continue
        clean_items = []
        for item in items[-QUOTA_RESETS_MAX:]:
            if not isinstance(item, dict):
                continue
            day, win, used, secs = item.get("day"), item.get("window"), item.get("used"), item.get("windowSeconds")
            if (isinstance(day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)
                    and isinstance(win, str) and win and "@" not in win
                    and not isinstance(used, bool) and isinstance(used, (int, float))
                    and math.isfinite(used) and 0.0 <= float(used) <= 100.0):
                u = round(float(used), 1)
                clean_items.append({
                    "day": day, "window": win,
                    "windowSeconds": int(secs) if isinstance(secs, (int, float)) and not isinstance(secs, bool)
                    and math.isfinite(secs) and secs > 0 else 0,
                    "used": u, "wasted": round(max(0.0, 100.0 - u), 1),
                    "hitLimit": bool(item.get("hitLimit") or u >= 99.5),
                })
        if clean_items:
            out[tkey] = clean_items
    return out


def quota_lookback(window_seconds: float) -> float:
    return min(max(window_seconds / 5, 1800), QUOTA_KEEP_SECONDS)


def same_reset(a, b) -> bool:
    ta, tb = utils.parse_time(a), utils.parse_time(b)
    if not ta or not tb:
        return a == b
    return abs(ta.timestamp() - tb.timestamp()) < 120


def quota_forecast(samples: list, used: float, resets, now: float) -> dict | None:
    if len(samples) < 2 or samples[-1][0] - samples[0][0] < 600 or used >= 100:
        return None
    count = len(samples)
    used_values = [u for _, u in samples]
    if max(used_values) == min(used_values):
        rate = 0.0
    else:
        mean_t = sum(t for t, _ in samples) / count
        mean_u = sum(used_values) / count
        spread = sum((t - mean_t) ** 2 for t, _ in samples)
        rate = max(0.0, sum((t - mean_t) * (u - mean_u) for t, u in samples) / spread) if spread else 0.0
        if not math.isfinite(rate) or rate < 1e-12:
            rate = 0.0
    reset_time = utils.parse_time(resets) if resets else None
    reset = reset_time.timestamp() if reset_time else None
    left = 100.0 - used
    out = {"ratePerHour": round(rate * 3600, 2)}
    if rate > 0:
        seconds = left / rate
        if seconds < 10 * 365 * 86400 and (reset is None or now + seconds < reset):
            try:
                out["exhaustsAt"] = utils.iso(dt.datetime.fromtimestamp(now + seconds, dt.timezone.utc))
                return out
            except (OverflowError, OSError, ValueError):
                pass
    if reset and reset > now:
        out["leftAtReset"] = round(max(0.0, left - rate * (reset - now)), 1)
        return out
    return None
