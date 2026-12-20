"""Motor de notificaciones proactivas (cuota baja y reinicio recuperado)."""

from __future__ import annotations

import hashlib
import math
import threading
import time

from chostoken import state, utils

MAX_SESSION_ALERTS = 20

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
    return str(int(moment.timestamp() // 120))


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


def _build_alert(
    alert_type: str,
    tile_key: str,
    provider: str,
    window_label: str,
    remaining_pct: int,
    reset_bucket: str,
    exhausts_in_minutes: int | None,
    created_at: int,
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
        "id": _alert_id(tile_key, safe_window, reset_bucket, alert_type),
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


class NotificationEngine:
    """Detecta caídas de cuota y recuperaciones tras reinicio durante la sesión del servidor."""

    def __init__(self, max_alerts: int = MAX_SESSION_ALERTS):
        self._max_alerts = max_alerts
        self._lock = threading.Lock()
        self._initialized = False
        self._was_low: set[tuple[str, str]] = set()
        self._emitted: set[tuple[str, str, str, str]] = set()
        self._alerts: list[dict] = []

    def reset(self):
        with self._lock:
            self._initialized = False
            self._was_low.clear()
            self._emitted.clear()
            self._alerts.clear()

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
        now: float | None = None,
    ) -> list[dict]:
        """Evalúa las tarjetas en vivo y devuelve la lista actual de alertas de sesión."""
        now = time.time() if now is None else float(now)
        if notify_enabled is None:
            notify_enabled = bool(state.get_pref("notifyEnabled"))
        if low_percent is None:
            low_percent = int(state.get_pref("notifyLowPercent"))
        if notify_reset is None:
            notify_reset = bool(state.get_pref("notifyReset"))
        hidden = {item for item in (hidden_tiles or ()) if isinstance(item, str)}

        with self._lock:
            first_pass = not self._initialized
            self._initialized = True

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
                    reset_bucket = _reset_bucket(w.get("resetsAt"))
                    win_key = (tkey, wlabel)
                    is_low = remaining_f <= float(low_percent)
                    is_critical_for_reset = is_low or float(used) >= 90.0

                    if first_pass:
                        # Establece la línea base sin generar ruido al arrancar el servidor.
                        if is_critical_for_reset:
                            self._was_low.add(win_key)
                        if is_low:
                            self._emitted.add((tkey, wlabel, reset_bucket, "low"))
                        continue

                    if is_low:
                        self._was_low.add(win_key)
                        if notify_enabled:
                            dedup = (tkey, wlabel, reset_bucket, "low")
                            if dedup not in self._emitted:
                                self._emitted.add(dedup)
                                alert = _build_alert(
                                    "low",
                                    tkey,
                                    provider_name,
                                    wlabel,
                                    remaining_pct,
                                    reset_bucket,
                                    _exhausts_in_minutes(w, now),
                                    int(now),
                                )
                                self._alerts.append(alert)
                    else:
                        if float(used) >= 90.0:
                            self._was_low.add(win_key)
                        if remaining_f >= 90.0 and win_key in self._was_low:
                            self._was_low.discard(win_key)
                            if notify_enabled and notify_reset:
                                dedup = (tkey, wlabel, reset_bucket, "reset")
                                if dedup not in self._emitted:
                                    self._emitted.add(dedup)
                                    alert = _build_alert(
                                        "reset",
                                        tkey,
                                        provider_name,
                                        wlabel,
                                        remaining_pct,
                                        reset_bucket,
                                        None,
                                        int(now),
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
    now: float | None = None,
) -> list[dict]:
    return _engine.evaluate(
        providers,
        hidden_tiles,
        notify_enabled=notify_enabled,
        low_percent=low_percent,
        notify_reset=notify_reset,
        now=now,
    )


def current_alerts() -> list[dict]:
    return _engine.alerts()


def reset_notifications():
    _engine.reset()
