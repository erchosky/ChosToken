"""Definiciones y validación pura de preferencias del panel."""

from __future__ import annotations

_HOURS_HHMM = tuple(f"{h:02d}:00" for h in range(24))

PREFS = {
    "currency": ("EUR", "USD", "GBP", "MXN", "BRL", "CAD", "JPY", "CHF", "AUD", "ARS", "COP", "CLP"),
    "waterScope": ("total", "direct"),
    "period": ("7", "30", "90", "all"),
    "profilePeriod": ("7", "30", "90", "365", "all"),
    "lang": ("auto", "es", "en"),
    "theme": ("system", "dark", "light"),
    "notifyEnabled": (True, False),
    "notifyLowPercent": (5, 10, 15, 20, 25, 30),
    "notifyReset": (True, False),
    "notifySurplus": (True, False),
    "quietHoursEnabled": (True, False),
    "quietHoursStart": _HOURS_HHMM,
    "quietHoursEnd": _HOURS_HHMM,
    "refreshInterval": ("30", "60", "120", "300", "manual"),
    "batterySaver": (True, False),
    "timeFormat": ("auto", "24h", "12h"),
    "weekStart": ("auto", "mon", "sun"),
    "dateFormat": ("auto", "dmy", "mdy", "iso"),
    "tileView": ("detailed", "compact"),
    "chartMode": ("auto", "bars", "area"),
    "projectPeriod": ("1", "7", "30", "90", "all"),
    "projectSort": ("tokens", "today", "cost30", "name"),
    "barDisplay": ("min", "tokens", "cost"),  # también admite "tile:<clave>" en valid_pref()
}

PREFS_DEFAULTS = {
    "currency": "EUR",
    "waterScope": "total",
    "period": "30",
    "profilePeriod": "30",
    "lang": "auto",
    "theme": "system",
    "notifyEnabled": True,
    "notifyLowPercent": 20,
    "notifyReset": True,
    "notifySurplus": True,
    "quietHoursEnabled": False,
    "quietHoursStart": "23:00",
    "quietHoursEnd": "08:00",
    "refreshInterval": "60",
    "batterySaver": False,
    "timeFormat": "auto",
    "weekStart": "auto",
    "dateFormat": "auto",
    "tileView": "detailed",
    "chartMode": "auto",
    "projectPeriod": "30",
    "projectSort": "tokens",
    "barDisplay": "min",
}


def _has_control_chars(text: str) -> bool:
    """Controles y medios emojis: un carácter cortado por la mitad (U+D800–DFFF) no se puede escribir en UTF-8."""
    return any(ord(ch) < 32 or 0x7F <= ord(ch) < 0xA0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def valid_pref(name, value) -> bool:
    """Valida preferencia comparando tipo exacto (evita que True cuente como 1 o 1 como True)."""
    if not isinstance(name, str) or name not in PREFS:
        return False
    if name == "barDisplay" and isinstance(value, str) and value.startswith("tile:"):
        target = value[5:].strip()
        return bool(target) and len(target) <= 120 and "@" not in target and not _has_control_chars(target)
    return any(type(value) is type(option) and value == option for option in PREFS[name])


def extract_prefs(current) -> dict:
    """Devuelve solo las preferencias válidas de un diccionario de estado ya cargado."""
    if not isinstance(current, dict):
        return {}
    return {name: current[name] for name in PREFS if name in current and valid_pref(name, current[name])}


def extract_pref(name: str, current):
    """Devuelve el valor guardado de una preferencia o su valor por defecto."""
    if isinstance(current, dict) and name in current and valid_pref(name, current[name]):
        return current[name]
    return PREFS_DEFAULTS.get(name)
