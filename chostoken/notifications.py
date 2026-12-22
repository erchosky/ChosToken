"""Motor de avisos proactivos (cuota baja, reinicio recuperado y cuota que se va a perder) y su historial."""

from __future__ import annotations

import hashlib
import math
import threading
import time

from chostoken import state, utils

MAX_SESSION_ALERTS = 20
MAX_HISTORY = 50
HISTORY_DAYS = 30
_HISTORY_KEY = "alertHistory"

_WINDOW_LABELS_ES = {
    "5 hours": "de 5 h",
    "weekly": "semanal",
    "monthly": "mensual",
}

_WINDOW_LABELS_EN = {
    "5 hours": "5h",
    "weekly": "weekly",
    "monthly": "monthly",
}


def _reset_bucket(resets_at) -> str:
    """Agrupa marcas de reinicio cercanas (120 s) para evitar duplicados por ligeras variaciones de reloj."""
    moment = utils.parse_time(resets_at)
    if moment is None:
        return str(resets_at or "")
    # Redondeo al múltiplo más cercano: ±59 s alrededor de :00:00 cae en el mismo cubo.
    return str(int(round(moment.timestamp() / 120.0)))


def _alert_id(tile_key: str, window_label: str, reset_bucket: str, alert_type: str) -> str:
    raw = f"{tile_key}|{window_label}|{reset_bucket}|{alert_type}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _format_minutes_es(minutes: int) -> str:
    if minutes >= 60:
        hours, rem = divmod(minutes, 60)
        return f"{hours} h {rem} min" if rem else f"{hours} h"
    return f"{minutes} min"


def _format_minutes_en(minutes: int) -> str:
    if minutes >= 60:
        hours, rem = divmod(minutes, 60)
        return f"{hours}h {rem}m" if rem else f"{hours}h"
    return f"{minutes}m"


def _format_wait(minutes: int, lang: str) -> str:
    """Como el reloj de la tarjeta: horas redondas a partir de 10 h y días a partir de 24."""
    if minutes < 600:
        return _format_minutes_es(minutes) if lang == "es" else _format_minutes_en(minutes)
    hours = int(round(minutes / 60))
    if hours < 24:
        return f"{hours} h" if lang == "es" else f"{hours}h"
    days, rest = divmod(hours, 24)
    if lang == "es":
        return f"{days} d {rest} h" if rest else f"{days} d"
    return f"{days}d {rest}h" if rest else f"{days}d"


def _build_alert(
    alert_type: str,
    tile_key: str,
    provider: str,
    window_label: str,
    remaining_pct: int,
    reset_bucket: str,
    exhausts_in_minutes: int | None,
    created_at: int,
    sequence: int = 0,
    resets_in_minutes: int | None = None,
) -> dict:
    safe_provider = str(utils.private_text(provider or ""))
    safe_window = str(utils.private_text(window_label or ""))
    win_es = _WINDOW_LABELS_ES.get(safe_window, f"«{safe_window}»" if safe_window else "")
    win_en = _WINDOW_LABELS_EN.get(safe_window, safe_window)
    if alert_type == "low":
        title = {
            "es": f"{safe_provider}: cuota baja ({remaining_pct} %)",
            "en": f"{safe_provider}: low quota ({remaining_pct}%)",
        }
        if exhausts_in_minutes is not None:
            body = {
                "es": f"Queda un {remaining_pct} % en la ventana {win_es}. A este ritmo se agota en ~{_format_minutes_es(exhausts_in_minutes)}.",
                "en": f"{remaining_pct}% remaining in the {win_en} window. At this pace it runs out in ~{_format_minutes_en(exhausts_in_minutes)}.",
            }
        else:
            body = {
                "es": f"Queda un {remaining_pct} % en la ventana {win_es}.",
                "en": f"{remaining_pct}% remaining in the {win_en} window.",
            }
    elif alert_type == "surplus":
        wait = resets_in_minutes or 1
        title = {
            "es": f"{safe_provider}: te sobra un {remaining_pct} %",
            "en": f"{safe_provider}: {remaining_pct}% to spare",
        }
        body = {
            "es": f"La ventana {win_es} se reinicia en {_format_wait(wait, 'es')} y lo que no uses se pierde.",
            "en": f"The {win_en} window resets in {_format_wait(wait, 'en')}, and what you don't use is lost.",
        }
    else:
        title = {
            "es": f"{safe_provider}: cuota reiniciada",
            "en": f"{safe_provider}: quota reset",
        }
        body = {
            "es": f"La ventana {win_es} vuelve a estar disponible ({remaining_pct} % libre).",
            "en": f"The {win_en} window is available again ({remaining_pct}% remaining).",
        }
    return {
        # Sin hora de reinicio todos los avisos de una ventana tenían el mismo id y los lanzadores, que recuerdan
        # los ya enseñados, solo mostraban el primero de la sesión.
        "id": _alert_id(tile_key, safe_window, reset_bucket or f"{created_at}#{sequence}", alert_type),
        "type": alert_type,
        "tileKey": str(utils.private_text(tile_key)),
        "provider": safe_provider,
        "windowLabel": safe_window,
        "remainingPercent": int(remaining_pct),
        "exhaustsInMinutes": exhausts_in_minutes,
        "title": title,
        "body": body,
        "createdAt": int(created_at),
    }


def _is_live_tile(tile: dict, hidden: set[str]) -> bool:
    if not isinstance(tile, dict):
        return False
    if tile.get("status") != "ok":
        return False
    if tile.get("stale") or tile.get("offline") or tile.get("cachedAt"):
        return False
    if tile.get("layout") == "app":
        return False
    if state.tile_hidden(tile, hidden):
        return False
    return bool(tile.get("windows"))


def _exhausts_in_minutes(window: dict, now: float) -> int | None:
    forecast = window.get("forecast")
    if not isinstance(forecast, dict):
        return None
    exhausts_at = utils.parse_time(forecast.get("exhaustsAt"))
    if exhausts_at is None:
        return None
    delta = exhausts_at.timestamp() - now
    if delta <= 0:
        return None
    return max(1, int(round(delta / 60.0)))


def _parse_hhmm(value: str | None) -> int | None:
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
        return None
    try:
        hh, mm = int(value[:2]), int(value[3:])
    except ValueError:
        return None
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return hh * 60 + mm


def is_quiet_hours(now: float, enabled: bool, start: str | None, end: str | None) -> bool:
    """True si la hora local cae dentro de la franja de silencio (admite cruce de medianoche)."""
    if not enabled:
        return False
    s_min = _parse_hhmm(start)
    e_min = _parse_hhmm(end)
    if s_min is None or e_min is None or s_min == e_min:
        return False
    local = time.localtime(now)
    cur = local.tm_hour * 60 + local.tm_min
    if s_min < e_min:
        return s_min <= cur < e_min
    return cur >= s_min or cur < e_min


class NotificationEngine:
    """Detecta caídas de cuota y recuperaciones tras reinicio durante la sesión del servidor."""

    def __init__(self, max_alerts: int = MAX_SESSION_ALERTS):
        self._max_alerts = max_alerts
        self._lock = threading.Lock()
        self._initialized = False
        self._was_low: set[tuple[str, str]] = set()
        # Dict ordenado como conjunto: permite olvidar lo más antiguo y no crecer sin límite en sesiones largas.
        self._emitted: dict[tuple[str, str, str, str], None] = {}
        self._alerts: list[dict] = []
        self._sequence = 0

    def reset(self):
        with self._lock:
            self._initialized = False
            self._was_low.clear()
            self._emitted.clear()
            self._alerts.clear()

    def _same_reset(self, tkey: str, wlabel: str, bucket: str) -> str:
        """Un reinicio con unos segundos de diferencia puede caer en el cubo vecino (p. ej. 00:00:59 y
        00:01:01): se reutiliza el cubo ya visto para esa ventana y no se repite el aviso."""
        if not bucket.lstrip("-").isdigit():
            return bucket
        number = int(bucket)
        for near in (str(number - 1), str(number + 1)):
            if any((tkey, wlabel, near, kind) in self._emitted for kind in ("low", "reset", "surplus")):
                return near
        return bucket

    def _remember(self, entry) -> None:
        self._emitted[entry] = None
        if len(self._emitted) > 512:
            for old in list(self._emitted)[:len(self._emitted) - 512]:
                del self._emitted[old]

    def alerts(self) -> list[dict]:
        with self._lock:
            return list(self._alerts)

    def evaluate(
        self,
        providers: list,
        hidden_tiles=(),
        *,
        notify_enabled: bool | None = None,
        low_percent: int | None = None,
        notify_reset: bool | None = None,
        notify_surplus: bool | None = None,
        quiet_enabled: bool | None = None,
        quiet_start: str | None = None,
        quiet_end: str | None = None,
        now: float | None = None,
        settling: bool = False,
        known_ids=(),
    ) -> list[dict]:
        """Evalúa las tarjetas en vivo y devuelve la lista actual de alertas de sesión.

        `settling`: aún faltan proveedores de la primera lectura. La pasada solo fija la línea
        base y la siguiente también lo hará, para no avisar de una cuota que ya estaba baja.
        `known_ids`: avisos ya guardados en el historial. El de cuota sobrante sale una vez por ventana
        aunque ChosToken se cierre y se vuelva a abrir."""
        now = time.time() if now is None else float(now)
        if notify_enabled is None:
            notify_enabled = bool(state.get_pref("notifyEnabled"))
        if low_percent is None:
            low_percent = int(state.get_pref("notifyLowPercent"))
        if notify_reset is None:
            notify_reset = bool(state.get_pref("notifyReset"))
        if notify_surplus is None:
            notify_surplus = bool(state.get_pref("notifySurplus"))
        if quiet_enabled is None:
            quiet_enabled = bool(state.get_pref("quietHoursEnabled"))
        if quiet_start is None:
            quiet_start = state.get_pref("quietHoursStart")
        if quiet_end is None:
            quiet_end = state.get_pref("quietHoursEnd")
        quiet = is_quiet_hours(now, bool(quiet_enabled), quiet_start, quiet_end)
        can_emit = bool(notify_enabled) and not quiet
        hidden = {item for item in (hidden_tiles or ()) if isinstance(item, str)}

        with self._lock:
            first_pass = settling or not self._initialized
            self._initialized = not settling

            for tile in providers or ():
                if not _is_live_tile(tile, hidden):
                    continue
                tkey = tile.get("key") or tile.get("name") or ""
                provider_name = tile.get("name") or tkey
                for w in tile.get("windows") or ():
                    if not isinstance(w, dict):
                        continue
                    used = w.get("usedPercent")
                    if isinstance(used, bool) or not isinstance(used, (int, float)) or not math.isfinite(used):
                        continue
                    wlabel = str(w.get("label") or "")
                    remaining_f = max(0.0, min(100.0, 100.0 - float(used)))
                    remaining_pct = int(round(remaining_f))
                    reset_bucket = self._same_reset(tkey, wlabel, _reset_bucket(w.get("resetsAt")))
                    win_key = (tkey, wlabel)
                    is_low = remaining_f <= float(low_percent)
                    is_critical_for_reset = is_low or float(used) >= 90.0

                    if first_pass:
                        # Establece la línea base sin generar ruido al arrancar el servidor.
                        if is_critical_for_reset:
                            self._was_low.add(win_key)
                        if is_low:
                            self._remember((tkey, wlabel, reset_bucket, "low"))
                        continue

                    surplus = w.get("surplusPercent")
                    if can_emit and notify_surplus and not is_low and reset_bucket and isinstance(surplus, int):
                        dedup = (tkey, wlabel, reset_bucket, "surplus")
                        reset_at = utils.parse_time(w.get("resetsAt"))
                        if dedup not in self._emitted and reset_at is not None:
                            self._remember(dedup)
                            alert = _build_alert("surplus", tkey, provider_name, wlabel, surplus, reset_bucket, None,
                                                 int(now), 0, max(1, int(round((reset_at.timestamp() - now) / 60))))
                            if alert["id"] not in known_ids:
                                self._alerts.append(alert)

                    if is_low:
                        self._was_low.add(win_key)
                        # El próximo reinicio es otro, también si ahora hay hora y al reiniciarse deja de haberla
                        # (una ventana sin usar no la tiene): solo avisaba del primero.
                        self._emitted.pop((tkey, wlabel, "", "reset"), None)
                        if can_emit:
                            dedup = (tkey, wlabel, reset_bucket, "low")
                            if dedup not in self._emitted:
                                self._remember(dedup)
                                self._sequence += 1
                                alert = _build_alert(
                                    "low",
                                    tkey,
                                    provider_name,
                                    wlabel,
                                    remaining_pct,
                                    reset_bucket,
                                    _exhausts_in_minutes(w, now),
                                    int(now),
                                    self._sequence,
                                )
                                self._alerts.append(alert)
                    else:
                        if float(used) >= 90.0:
                            self._was_low.add(win_key)
                        if remaining_f >= 90.0 and win_key in self._was_low:
                            self._was_low.discard(win_key)
                            self._emitted.pop((tkey, wlabel, "", "low"), None)
                            if can_emit and notify_reset:
                                dedup = (tkey, wlabel, reset_bucket, "reset")
                                if dedup not in self._emitted:
                                    self._remember(dedup)
                                    self._sequence += 1
                                    alert = _build_alert(
                                        "reset",
                                        tkey,
                                        provider_name,
                                        wlabel,
                                        remaining_pct,
                                        reset_bucket,
                                        None,
                                        int(now),
                                        self._sequence,
                                    )
                                    self._alerts.append(alert)

            if len(self._alerts) > self._max_alerts:
                self._alerts = self._alerts[-self._max_alerts:]
            return list(self._alerts)


_engine = NotificationEngine()


def evaluate_notifications(
    providers: list,
    hidden_tiles=(),
    *,
    notify_enabled: bool | None = None,
    low_percent: int | None = None,
    notify_reset: bool | None = None,
    notify_surplus: bool | None = None,
    quiet_enabled: bool | None = None,
    quiet_start: str | None = None,
    quiet_end: str | None = None,
    now: float | None = None,
    settling: bool = False,
) -> list[dict]:
    known = {item["id"] for item in alert_history()}
    alerts = _engine.evaluate(
        providers,
        hidden_tiles,
        notify_enabled=notify_enabled,
        low_percent=low_percent,
        notify_reset=notify_reset,
        notify_surplus=notify_surplus,
        quiet_enabled=quiet_enabled,
        quiet_start=quiet_start,
        quiet_end=quiet_end,
        now=now,
        settling=settling,
        known_ids=known,
    )
    fresh = [alert for alert in alerts if alert["id"] not in known]
    if fresh:
        state.update_state(_HISTORY_KEY, lambda saved: _merge_history(saved, fresh))
    return alerts


def _clean_history(raw) -> list[dict]:
    """Avisos guardados con la forma esperada, del más reciente al más antiguo."""
    out = []
    for item in raw if isinstance(raw, list) else ():
        if (isinstance(item, dict) and isinstance(item.get("id"), str) and item.get("type") in ("low", "reset", "surplus")
                and isinstance(item.get("createdAt"), int) and not isinstance(item["createdAt"], bool)
                and all(isinstance(item.get(part), dict) and all(isinstance(item[part].get(lang), str) for lang in ("es", "en"))
                        for part in ("title", "body"))):
            out.append(item)
    return sorted(out, key=lambda item: -item["createdAt"])


def _merge_history(saved, fresh: list[dict]) -> list[dict]:
    fields = ("id", "type", "title", "body", "createdAt")
    merged = {item["id"]: item for item in _clean_history(saved)}
    merged.update({alert["id"]: {name: alert[name] for name in fields} for alert in fresh})
    items = _clean_history(list(merged.values()))
    oldest = items[0]["createdAt"] - HISTORY_DAYS * 86400
    return [item for item in items if item["createdAt"] >= oldest][:MAX_HISTORY]


def alert_history(current: dict | None = None) -> list[dict]:
    """Avisos de los últimos días para el panel, también los de sesiones anteriores."""
    return _clean_history((state.load_state() if current is None else current).get(_HISTORY_KEY))


def current_alerts() -> list[dict]:
    return _engine.alerts()


def reset_notifications():
    _engine.reset()
