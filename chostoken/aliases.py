"""Validación y formateo puro de nombres, claves anónimas y alias de cuentas."""

from __future__ import annotations

import collections
import hashlib
import re
import unicodedata

from chostoken.prefs import _has_control_chars

EMAIL_TAG_LETTERS = 4  # letras del principio del correo que se enseñan si la cuenta no tiene nombre
EMAIL_TAG_MAX = 6      # como mucho, para distinguir dos correos que empiezan igual

ALIAS_MAX_LEN = 32
_DOMAIN_PATTERN = re.compile(
    r"(?:https?://|mailto:|\b[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\."
    r"(?:com|net|org|io|es|eu|co|ai|dev|edu|gov|app|me|uk|de|fr|it|pt|mx|ar|cl|br|info|biz|xyz|cloud|tech)\b)",
    re.IGNORECASE,
)


class AliasValidationError(ValueError):
    """Error de validación con mensaje legible en español para /api/aliases."""


def _email_letters(email: str) -> str:
    local = email.split("@", 1)[0].lower()
    plain = unicodedata.normalize("NFKD", local).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", plain)


def _grow_tag(letters: str, others) -> str:
    size = min(EMAIL_TAG_LETTERS, len(letters))
    while size < min(EMAIL_TAG_MAX, len(letters)) and any(o.startswith(letters[:size]) for o in others):
        size += 1
    return letters[:size]


def profile_label(folder, provider):
    match = re.fullmatch(r"\." + provider + r"[-_.]([a-zA-Z0-9_-]{1,32})", folder.name)
    return match.group(1) if match else ""


def profile_key(source):
    return "local-" + hashlib.sha256(str(source).encode("utf-8", "surrogatepass")).hexdigest()[:16]


def tile_key(service: str, identity) -> str:
    """Identificador estable y anónimo de una tarjeta (nunca el id de la cuenta ni el correo)."""
    return f"{service}:" + hashlib.sha256(str(identity).encode("utf-8", "surrogatepass")).hexdigest()[:12]


def disambiguate(tiles):
    names = collections.Counter(t["name"] for t in tiles.values())
    for key, tile in tiles.items():
        if names[tile["name"]] > 1:
            tile["name"] += " · " + profile_key(key)[-5:]


def validate_alias_key(key) -> str:
    if not isinstance(key, str):
        raise AliasValidationError("Clave de cuenta no válida.")
    if _has_control_chars(key) or "@" in key:
        raise AliasValidationError("Clave de cuenta no válida.")
    clean = key.strip()
    if not 0 < len(clean) <= 120:
        raise AliasValidationError("Clave de cuenta no válida.")
    return clean


def validate_alias_name(name) -> str | None:
    """Valida un nombre personalizado. Devuelve None si se borra el alias."""
    if name is None:
        return None
    if not isinstance(name, str):
        raise AliasValidationError("El nombre debe ser texto.")
    if _has_control_chars(name):
        raise AliasValidationError("El nombre contiene caracteres de control no permitidos.")
    if "@" in name:
        raise AliasValidationError("Por privacidad, el nombre no puede contener correos ni el símbolo @.")
    clean = " ".join(name.split())
    if not clean:
        return None
    if _DOMAIN_PATTERN.search(clean):
        raise AliasValidationError("Por privacidad, el nombre no puede incluir correos ni dominios.")
    if len(clean) > ALIAS_MAX_LEN:
        raise AliasValidationError(f"El nombre no puede superar {ALIAS_MAX_LEN} caracteres.")
    return clean


def _service_from_name(name: str, key: str = "") -> str:
    low_key = (key or "").lower()
    if low_key.startswith("claude:") or (name or "").startswith("Claude"):
        return "claude"
    if low_key.startswith("codex:") or (name or "").startswith("Codex"):
        return "codex"
    if low_key == "antigravity" or low_key.startswith("antigravity:") or (name or "").startswith("Antigravity"):
        return "antigravity"
    return "gemini"


def _prefix_for(default_name: str, service: str) -> str:
    if service == "claude":
        return "Claude"
    if service == "codex":
        return "Codex"
    if service == "antigravity":
        return "Antigravity"
    if (default_name or "").startswith("Gemini CLI"):
        return "Gemini CLI"
    return "Gemini"


def strip_service_prefix(custom: str, prefix: str) -> str:
    if custom.lower().startswith(prefix.lower() + " · "):
        return custom[len(prefix) + 3:]
    return custom


def format_tile_name(default_name: str, custom: str | None, service: str) -> str:
    if not custom:
        return default_name
    prefix = _prefix_for(default_name, service)
    low = custom.lower()
    if low == prefix.lower() or low.startswith(prefix.lower() + " · "):
        return custom
    return f"{prefix} · {custom}"


def clean_alias_map(raw) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        try:
            key = validate_alias_key(k)
            clean = validate_alias_name(v)
        except AliasValidationError:
            continue
        if clean:
            out[key] = clean
    return out


def alias_row(key: str, default_name: str, service: str, aliases: dict[str, str]) -> dict:
    custom = aliases.get(key)
    return {
        "key": key,
        "name": format_tile_name(default_name, custom, service),
        "defaultName": default_name,
        "customName": custom,
        "service": service,
    }


def build_alias_payload(current_state: dict, snapshot: list[dict], aliases: dict[str, str]) -> dict:
    accounts, seen = [], set()
    if snapshot:
        for item in snapshot:
            seen.add(item["key"])
            accounts.append(alias_row(item["key"], item["defaultName"], item["service"], aliases))
    else:
        saved = current_state.get("lastTiles") if isinstance(current_state.get("lastTiles"), dict) else {}
        for saved_key, entry in saved.items():
            tile = (entry or {}).get("tile") if isinstance(entry, dict) else None
            if isinstance(tile, dict) and (key := tile.get("key") or saved_key) and key not in seen:
                seen.add(key)
                default_name = tile.get("name") or saved_key
                accounts.append(alias_row(key, default_name, _service_from_name(default_name, key), aliases))
    for key in sorted(aliases):
        if key not in seen:
            service = _service_from_name(key, key)
            accounts.append(alias_row(key, _prefix_for(key, service), service, aliases))
    return {"aliases": aliases, "accounts": accounts}


def apply_aliases_to_providers(providers: list, aliases: dict[str, str]) -> tuple[list, list[dict]]:
    out, accounts, seen_keys = [], [], set()
    for tile in providers:
        if not isinstance(tile, dict):
            out.append(tile)
            continue
        default_name = tile.get("name") or ""
        key = tile.get("key") or default_name
        service = _service_from_name(default_name, key)
        custom = aliases.get(key)
        display_name = format_tile_name(default_name, custom, service)
        out.append(dict(tile, name=display_name) if display_name != default_name else tile)
        if key and key not in seen_keys:
            seen_keys.add(key)
            accounts.append({"key": key, "name": display_name, "defaultName": default_name,
                             "customName": custom, "service": service})
    return out, accounts
