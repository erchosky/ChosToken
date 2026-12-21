"""Estado persistente, preferencias, alias de cuentas, tarjetas recordadas, previsión y perfiles."""

from __future__ import annotations

import collections
from contextlib import contextmanager
import datetime as dt
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata

from chostoken import utils

# ---------------------------------------------------------------- estado (.ai-usage-state.json)

STATE_FILE = utils.DATA / ".ai-usage-state.json"
_state_lock = threading.Lock()
_state_read_only = False


def read_state():
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("Estado no válido")
        return state
    except FileNotFoundError:
        return {}


def load_state():
    try:
        return read_state()
    except (OSError, ValueError):
        return {}


@contextmanager
def state_file_lock():
    """El archivo centinela no se reemplaza: cada proceso bloquea el mismo inode."""
    lock_path = STATE_FILE.with_suffix(".lock")
    with os.fdopen(os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600), "r+b") as handle:
        fd = handle.fileno()
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)


def update_state(section, transform):
    """Lee, modifica y guarda una sección con exclusión de hilos y procesos."""
    if _state_read_only:
        return True
    with _state_lock:
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            with state_file_lock():
                state = read_state()
                value = utils.private_copy(transform(state.get(section)))
                if state.get(section) != value:
                    state[section] = value
                    utils.atomic_write(STATE_FILE, lambda f: f.write(json.dumps(state).encode()))
            return True
        except (OSError, ValueError):
            print("[ChosToken] No se pudo guardar el estado. Se conserva el original.", file=sys.stderr)
            return False


def save_state(section, value):
    return update_state(section, lambda _: value)


# ---------------------------------------------------------------- preferencias

# Preferencias del panel que se guardan en el motor: las apps de Mac y Windows abren el panel en un
# puerto nuevo en cada arranque y el navegador interno trata cada puerto como otra web (pierde localStorage).
PREFS = {
    "currency": ("EUR", "USD"),
    "waterScope": ("total", "direct"),
    "period": ("7", "30", "90", "all"),
    "profilePeriod": ("7", "30", "90", "365", "all"),
    "lang": ("auto", "es", "en"),
    "theme": ("system", "dark", "light"),
    "notifyEnabled": (True, False),
    "notifyLowPercent": (5, 10, 15, 20, 25, 30),
    "notifyReset": (True, False),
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
}


def valid_pref(name, value) -> bool:
    """Valida preferencia comparando tipo exacto (evita que True cuente como 1 o 1 como True)."""
    if not isinstance(name, str) or name not in PREFS:
        return False
    return any(type(value) is type(option) and value == option for option in PREFS[name])


def get_prefs(state: dict | None = None) -> dict:
    """Devuelve solo las preferencias válidas guardadas en el estado."""
    current = load_state() if state is None else state
    if not isinstance(current, dict):
        return {}
    return {name: current[name] for name in PREFS if name in current and valid_pref(name, current[name])}


def get_pref(name: str, state: dict | None = None):
    """Devuelve el valor guardado de una preferencia o su valor por defecto."""
    current = load_state() if state is None else state
    if isinstance(current, dict) and name in current and valid_pref(name, current[name]):
        return current[name]
    return PREFS_DEFAULTS.get(name)


# ---------------------------------------------------------------- nombres de cuentas y alias

ACCOUNT_NAMES: dict[str, str] = {}  # cuenta → email (se rellena al consultar)


def account_aliases() -> dict:
    path = utils.DATA / "nombres.json"
    return _read_aliases(path, utils.file_stamp(path))


@lru_cache(maxsize=1)
def _read_aliases(path, stamp) -> dict:
    """nombres.json: trozo del email → nombre que se muestra (p. ej. "trabajo" → "Trabajo")."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k.lower(): v for k, v in data.items() if not k.startswith("_") and isinstance(v, str) and "@" not in v}


_known_names: dict = {}
_known_lock = threading.Lock()

EMAIL_TAG_LETTERS = 4  # letras del principio del correo que se enseñan si la cuenta no tiene nombre
EMAIL_TAG_MAX = 6      # como mucho, para distinguir dos correos que empiezan igual


def _email_letters(email: str) -> str:
    local = email.split("@", 1)[0].lower()
    plain = unicodedata.normalize("NFKD", local).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", plain)


def _grow_tag(letters: str, others) -> str:
    size = min(EMAIL_TAG_LETTERS, len(letters))
    while size < min(EMAIL_TAG_MAX, len(letters)) and any(o.startswith(letters[:size]) for o in others):
        size += 1
    return letters[:size]


def email_tag(email: str | None) -> str | None:
    """Las primeras letras del correo (p. ej. «Erch»), nunca el correo entero ni el dominio.

    Si otra cuenta conocida empieza igual, se añade alguna letra más para distinguirlas. Si aun así
    coinciden (mismas 6 primeras letras), se añaden 3 caracteres de un hash del correo: dos cuentas
    distintas nunca comparten nombre, porque el perfil y sus planes se agrupan por nombre."""
    letters = _email_letters(email or "")
    if not letters:
        return None
    own = (email or "").strip().lower()
    digest = hashlib.sha256(own.encode()).hexdigest()
    mark = digest[:16]
    with _email_tags_lock:
        saved = _email_tags()
        if mark in saved:
            # El nombre de una cuenta no cambia al añadir otra que empieza igual: los planes, las tarjetas
            # ocultas y el historial de cuota se guardan con él.
            return saved[mark]
        others = [_email_letters(e) for e in ACCOUNT_NAMES.values()
                  if isinstance(e, str) and e.strip().lower() != own]
        others = [o for o in others if o]
        tag = _grow_tag(letters, others)
        clash = any(_grow_tag(o, [x for i, x in enumerate(others) if i != n] + [letters]) == tag
                    for n, o in enumerate(others))
        name = tag[:1].upper() + tag[1:]
        taken = {value for key, value in saved.items() if key != mark}
        if clash or name in taken:
            name = f"{name} {digest[:3]}"
        saved[mark] = name
        update_state("emailTags", lambda current: dict(current if isinstance(current, dict) else {}, **{mark: name}))
        return name


_email_tags_lock = threading.RLock()
_email_tags_memo: tuple | None = None  # (archivo de estado, etiquetas)


def _email_tags() -> dict:
    """Huella (SHA-256 recortado, nunca el correo) → nombre corto ya enseñado. Se lee una vez del estado."""
    global _email_tags_memo
    where = str(STATE_FILE)
    if _email_tags_memo is None or _email_tags_memo[0] != where:
        stored = load_state().get("emailTags")
        tags = {k: v for k, v in stored.items()
                if isinstance(k, str) and re.fullmatch(r"[0-9a-f]{16}", k)
                and isinstance(v, str) and 0 < len(v) <= 12 and "@" not in v} if isinstance(stored, dict) else {}
        _email_tags_memo = (where, tags)
    return _email_tags_memo[1]


def profile_label(folder, provider):
    match = re.fullmatch(r"\." + provider + r"[-_.]([a-zA-Z0-9_-]{1,32})", folder.name)
    return match.group(1) if match else ""


def profile_key(source):
    return "local-" + hashlib.sha256(str(source).encode()).hexdigest()[:16]


def remember_name(account: str, name: str):
    # La asociación entre una cuenta y su alias solo vive en esta ejecución.
    with _known_lock:
        _known_names[account] = name


def short_name(email: str | None, account: str | None) -> str:
    """Nombre elegido en nombres.json (por trozo del correo o principio del id) o, si no hay,
    las primeras letras del correo («Erch»). Nunca el correo entero."""
    aliases = account_aliases()
    alias = None
    if email:
        alias = next((name for fragment, name in aliases.items() if fragment in email.lower()), None)
    if not alias and account:
        alias = next((v for k, v in aliases.items() if len(k) >= 6 and account.lower().startswith(k)), None)
    if not alias and email:
        alias = email_tag(email)
    if alias:
        if account:
            remember_name(account, alias)
        return alias
    if account:
        with _known_lock:
            known = _known_names.get(account)
        if known:
            return known
        return "cuenta " + profile_key(account)[-8:]
    return "sin identificar"


def profile_name(profile, email, account):
    label = (profile or {}).get("label")
    if label:
        name = label[:1].upper() + label[1:]
        if account:
            remember_name(account, name)
        return name
    return short_name(email, account)


def tile_key(service: str, identity) -> str:
    """Identificador estable y anónimo de una tarjeta (nunca el id de la cuenta ni el correo)."""
    return f"{service}:" + hashlib.sha256(str(identity).encode()).hexdigest()[:12]


def disambiguate(tiles):
    names = collections.Counter(t["name"] for t in tiles.values())
    for key, tile in tiles.items():
        if names[tile["name"]] > 1:
            tile["name"] += " · " + profile_key(key)[-5:]


# ---------------------------------------------------------------- alias personalizados (UI /api/aliases)

ALIAS_MAX_LEN = 32
_DOMAIN_PATTERN = re.compile(
    r"(?:https?://|mailto:|\b[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\."
    r"(?:com|net|org|io|es|eu|co|ai|dev|edu|gov|app|me|uk|de|fr|it|pt|mx|ar|cl|br|info|biz|xyz|cloud|tech)\b)",
    re.IGNORECASE,
)
_alias_accounts_lock = threading.Lock()
_alias_accounts: list[dict] = []


class AliasValidationError(ValueError):
    """Error de validación con mensaje legible en español para /api/aliases."""


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or 0x7F <= ord(ch) < 0xA0 for ch in text)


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


def tile_aliases(state: dict | None = None) -> dict[str, str]:
    """Mapa {tile_key: nombre_personalizado} guardado en el estado."""
    current = load_state() if state is None else state
    raw = current.get("tileAliases") if isinstance(current, dict) else None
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


def custom_alias(key: str | None) -> str | None:
    if not key:
        return None
    return tile_aliases().get(key)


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


def apply_tile_aliases(providers: list) -> list:
    """Aplica alias personalizados a las tarjetas y actualiza la lista de cuentas para /api/aliases."""
    aliases = tile_aliases()
    out = []
    accounts = []
    seen_keys = set()
    for tile in providers:
        if not isinstance(tile, dict):
            out.append(tile)
            continue
        default_name = tile.get("name") or ""
        key = tile.get("key") or default_name
        service = _service_from_name(default_name, key)
        custom = aliases.get(key)
        display_name = format_tile_name(default_name, custom, service)
        updated = dict(tile, name=display_name) if display_name != default_name else tile
        out.append(updated)
        if key and key not in seen_keys:
            seen_keys.add(key)
            accounts.append({
                "key": key,
                "name": display_name,
                "defaultName": default_name,
                "customName": custom,
                "service": service,
            })
    with _alias_accounts_lock:
        _alias_accounts[:] = accounts
    return out


def get_alias_payload() -> dict:
    """Construye la respuesta de GET /api/aliases combinando tarjetas conocidas y alias guardados."""
    state = load_state()
    aliases = tile_aliases(state)
    with _alias_accounts_lock:
        snapshot = [dict(item) for item in _alias_accounts]
    accounts = []
    seen = set()
    if snapshot:
        for item in snapshot:
            key = item["key"]
            seen.add(key)
            custom = aliases.get(key)
            default_name = item["defaultName"]
            service = item["service"]
            accounts.append({
                "key": key,
                "name": format_tile_name(default_name, custom, service),
                "defaultName": default_name,
                "customName": custom,
                "service": service,
            })
    else:
        # Antes de la primera lectura del servidor, aprovecha las tarjetas recordadas en disco.
        saved = state.get("lastTiles") if isinstance(state.get("lastTiles"), dict) else {}
        for saved_key, entry in saved.items():
            tile = (entry or {}).get("tile") if isinstance(entry, dict) else None
            if not isinstance(tile, dict):
                continue
            default_name = tile.get("name") or saved_key
            key = tile.get("key") or saved_key
            if not key or key in seen:
                continue
            seen.add(key)
            service = _service_from_name(default_name, key)
            custom = aliases.get(key)
            accounts.append({
                "key": key,
                "name": format_tile_name(default_name, custom, service),
                "defaultName": default_name,
                "customName": custom,
                "service": service,
            })
    for key, custom in sorted(aliases.items()):
        if key not in seen:
            service = _service_from_name(key, key)
            default_name = _prefix_for(key, service)
            accounts.append({
                "key": key,
                "name": format_tile_name(default_name, custom, service),
                "defaultName": default_name,
                "customName": custom,
                "service": service,
            })
    return {"aliases": aliases, "accounts": accounts}


def set_tile_alias(key, name) -> dict:
    """Guarda o borra un alias personalizado en el estado de forma atómica."""
    clean_key = validate_alias_key(key)
    clean_name = validate_alias_name(name)

    def transform(previous):
        current = {}
        if isinstance(previous, dict):
            for k, v in previous.items():
                try:
                    vk = validate_alias_key(k)
                    vn = validate_alias_name(v)
                except AliasValidationError:
                    continue
                if vn:
                    current[vk] = vn
        if clean_name is None:
            current.pop(clean_key, None)
        else:
            current[clean_key] = clean_name
        return current

    if not update_state("tileAliases", transform):
        raise OSError("Sin acceso al estado")
    with _alias_accounts_lock:
        for item in _alias_accounts:
            if item["key"] == clean_key:
                item["customName"] = clean_name
                item["name"] = format_tile_name(item["defaultName"], clean_name, item["service"])
    return get_alias_payload()


# ---------------------------------------------------------------- tarjetas ocultas y recordadas

KEEP_TILE_DAYS = 45

_tile_buffer = None
_tile_saved_at = 0.0
_tile_dirty = False
# El refresco y el borrado de perfiles (otro hilo del servidor) tocan la misma memoria de tarjetas.
_tile_lock = threading.RLock()


def hidden_tiles() -> set[str]:
    items = load_state().get("hiddenTiles") or []
    return {item for item in items if isinstance(item, str) and item.strip()}


def migrate_hidden(providers: list) -> list[str]:
    """Las versiones anteriores ocultaban por nombre visible: se pasa a la clave estable de la cuenta,
    así una tarjeta oculta no reaparece si cambia de nombre (nombres.json o « · a1b2c»)."""
    hidden = hidden_tiles()
    keys = {p["name"]: p["key"] for p in providers if p.get("key")}
    current = {keys.get(item, item) for item in hidden}
    if current != hidden:
        save_state("hiddenTiles", sorted(current))
    return sorted(current)


def tile_hidden(tile: dict, hidden) -> bool:
    return (tile.get("key") or tile.get("name")) in hidden or tile.get("name") in hidden


def update_hidden_tiles(action: str, name: str | None = None) -> list[str]:
    """«name» es el identificador que envía el panel: la clave de la tarjeta (o su nombre si no tiene)."""
    current = hidden_tiles()
    if action == "show_all":
        current.clear()
    elif action == "hide" and isinstance(name, str) and 0 < len(name.strip()) <= 120:
        current.add(name.strip())
    elif action == "show" and isinstance(name, str) and name.strip():
        current.discard(name.strip())
    else:
        raise ValueError
    ordered = sorted(current)
    if not save_state("hiddenTiles", ordered):
        raise OSError("Sin acceso al estado")
    return ordered


def detached_tile(name, key):
    provider, _, alias = key.partition("/")
    service = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini CLI"}.get(provider)
    if not service or not alias:
        return False
    prefixes = (f"{service} · {alias[:1].upper() + alias[1:]}", f"{service} · {alias.capitalize()}")
    return any(name == p or name.startswith(p + " · ") for p in prefixes)


def forget_profile_tiles(provider: str, alias: str):
    """Retira las tarjetas recordadas de un perfil secundario desvinculado."""
    from chostoken.providers import claude, codex, gemini
    from chostoken import server
    global _tile_buffer, _tile_dirty
    service = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini CLI"}[provider]
    pretty = alias[:1].upper() + alias[1:]
    prefixes = (f"{service} · {pretty}", f"{service} · {alias.capitalize()}")
    with _tile_lock:
        if _tile_buffer is None:
            _tile_buffer = load_state().get("lastTiles") or {}
        removed = False
        removed_keys = set()
        for key, entry in list(_tile_buffer.items()):
            name = (entry.get("tile") or {}).get("name") or key
            if any(name == p or name.startswith(p + " · ") for p in prefixes):
                del _tile_buffer[key]
                removed_keys.add(key)
                removed = True
        if removed:
            _tile_dirty = True
            flush_tiles()
    hidden = hidden_tiles()
    cleaned_hidden = [h for h in hidden if h not in removed_keys
                      and not any(h == p or h.startswith(p + " · ") for p in prefixes)]
    if len(cleaned_hidden) != len(hidden):
        save_state("hiddenTiles", sorted(cleaned_hidden))
    claude._claude_tiles.update(at=0.0, key=None, value=None)
    claude._services_cache.update(at=0.0, names=[])
    claude._claude_cache.clear()
    if provider == "claude":
        claude._profile_info.clear()
    codex._codex_live_cache.update(at=0.0, value={}, profiles=None)
    gemini._gemini_caches.clear()
    claude._claude_memo.key = None
    codex._codex_memo.key = None
    gemini._gemini_memo.key = None
    server._summary_memo.key = None
    server._last_ingestion.pop({"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}[provider], None)


def flush_tiles():
    global _tile_dirty, _tile_saved_at
    with _tile_lock:
        if _tile_dirty and save_state("lastTiles", _tile_buffer):
            _tile_dirty = False
            _tile_saved_at = time.monotonic()


def without_forecast(tile: dict) -> dict:
    """Copia para guardar: una previsión antigua no debe reaparecer en una tarjeta sin conexión."""
    if not any("forecast" in w for w in tile.get("windows") or []):
        return tile
    return dict(tile, windows=[{k: v for k, v in w.items() if k != "forecast"} for w in tile["windows"]])


def stale_tile(entry: dict, note: str | None = None) -> dict:
    tile = json.loads(json.dumps(without_forecast(entry["tile"])))
    if tile.get("status") == "paused":
        return tile  # una cuenta en pausa no tiene límites que envejezcan
    # Sin «note», la cuenta ya no tiene sesión; con «note», sí la tiene pero falló la consulta.
    tile.update(offline=note is None, stale=note is not None,
                cachedAt=utils.iso(utils.parse_time(entry.get("seenAt"))), note=note)
    return tile


def remember_tiles(tiles: list) -> list:
    """Cada cuenta sigue en el panel aunque hayas cambiado de sesión: si ahora no se pueden
    leer sus límites, se muestran los últimos conocidos (marcados como «sin conectar»)."""
    with _tile_lock:
        return _remember_tiles(tiles)


def _remember_tiles(tiles: list) -> list:
    global _tile_buffer, _tile_dirty
    if _tile_buffer is None:
        _tile_buffer = load_state().get("lastTiles") or {}
    saved = _tile_buffer
    important = False
    now = time.time()
    changed = False
    out, present, shown = [], set(), set()
    for tile in tiles:
        # Clave estable por cuenta: cambiar su nombre en nombres.json ya no deja una tarjeta fantasma.
        key = tile.get("key") or tile["name"]
        present.add(key)
        shown.add(tile["name"])
        legacy = saved.get(tile["name"]) if key != tile["name"] else None
        if legacy and not (legacy.get("tile") or {}).get("key"):
            # Las versiones anteriores guardaban cada tarjeta por su nombre visible: se migra.
            del saved[tile["name"]]
            saved.setdefault(key, legacy)
            changed = True
        good = (tile.get("status") == "ok" and tile.get("windows")) or tile.get("status") == "paused"
        if good:
            entry = {"tile": without_forecast(tile), "seenAt": now if not tile.get("cachedAt") else
                     (utils.parse_time(tile["cachedAt"]).timestamp() if utils.parse_time(tile["cachedAt"]) else now)}
            previous = saved.get(key, {})
            old = previous.get("tile", {})
            important |= any(old.get(k) != tile.get(k) for k in ("name", "plan", "status"))
            if old != entry["tile"] or entry["seenAt"] - previous.get("seenAt", 0) >= 300:
                saved[key] = entry
                changed = True
            out.append(tile)
        elif saved.get(key):
            stale = stale_tile(saved[key], note=tile.get("error"))
            stale["name"] = tile["name"]  # el nombre actual, aunque la copia sea de antes de renombrarla
            out.append(stale)
        else:
            out.append(tile)
    detached = unlinked_profiles()
    for key, entry in list(saved.items()):
        if key in present:
            continue
        name = (entry.get("tile") or {}).get("name") or key
        if any(detached_tile(name, profile) for profile in detached):
            del saved[key]
            changed = True
            continue
        if now - entry.get("seenAt", 0) > KEEP_TILE_DAYS * 86400:
            del saved[key]
            changed = True
            continue
        if (entry.get("tile") or {}).get("name", key) in shown:
            continue  # ya hay una tarjeta actual con ese nombre
        out.append(stale_tile(entry))
    _tile_dirty |= changed
    if important or time.monotonic() - _tile_saved_at >= 300:
        flush_tiles()
    # Una tarjeta genérica de error («Claude», «Codex») sobra si ya hay cuentas recordadas.
    services = {t["name"].split(" · ")[0] for t in out if " · " in t["name"]}
    return [t for t in out if not (t["name"] in services and t.get("status") == "error")]


# ---------------------------------------------------------------- previsión de cuotas
#
# En cada lectura en vivo se guarda una muestra del % usado de cada ventana. Con las de la última
# hora (más en ventanas largas) se calcula el ritmo y se avisa: «a este ritmo se agota en ~1 h 40 m»
# o «llegarás al reinicio con ~30 % libre». Solo números y horas: nada de cuentas ni correos.

QUOTA_SAMPLE_SECONDS = 60
QUOTA_KEEP_SECONDS = 6 * 3600
_quota_history: dict | None = None  # "clave|ventana" → {"resetsAt": iso, "samples": [[epoch, % usado], ...]}
_quota_lock = threading.Lock()
_quota_saved_at = 0.0


def quota_lookback(window_seconds: float) -> float:
    """Cuánto pasado mirar: 1 h en la ventana de 5 h, hasta 6 h en la semanal."""
    return min(max(window_seconds / 5, 1800), QUOTA_KEEP_SECONDS)


def same_reset(a, b) -> bool:
    """El reinicio puede llegar con segundos de diferencia entre lecturas de la misma ventana."""
    ta, tb = utils.parse_time(a), utils.parse_time(b)
    if not ta or not tb:
        return a == b
    return abs(ta.timestamp() - tb.timestamp()) < 120


def quota_forecast(samples: list, used: float, resets, now: float) -> dict | None:
    if len(samples) < 2 or samples[-1][0] - samples[0][0] < 600 or used >= 100:
        return None  # hacen falta al menos 10 minutos de datos
    # Pendiente por mínimos cuadrados: un salto suelto pesa menos que con dos puntos.
    count = len(samples)
    mean_t = sum(t for t, _ in samples) / count
    mean_u = sum(u for _, u in samples) / count
    spread = sum((t - mean_t) ** 2 for t, _ in samples)
    rate = max(0.0, sum((t - mean_t) * (u - mean_u) for t, u in samples) / spread) if spread else 0.0
    reset_time = utils.parse_time(resets) if resets else None
    reset = reset_time.timestamp() if reset_time else None
    left = 100.0 - used
    out = {"ratePerHour": round(rate * 3600, 2)}
    if rate > 0:
        seconds = left / rate
        if reset is None or now + seconds < reset:
            out["exhaustsAt"] = utils.iso(dt.datetime.fromtimestamp(now + seconds, dt.timezone.utc))
            return out
    if reset and reset > now:
        out["leftAtReset"] = round(max(0.0, left - rate * (reset - now)), 1)
        return out
    return None


def forecast_windows(tiles: list, now: float | None = None) -> None:
    """Añade «forecast» a cada ventana de las tarjetas leídas en vivo."""
    global _quota_history
    now = now or time.time()
    with _quota_lock:
        if _quota_history is None:
            saved = load_state().get("quotaHistory")
            _quota_history = saved if isinstance(saved, dict) else {}
        for tile in tiles:
            live = (tile.get("status") == "ok" and not tile.get("cachedAt")
                    and not tile.get("stale") and not tile.get("offline"))
            for w in tile.get("windows") or []:
                w.pop("forecast", None)
                used, seconds = w.get("usedPercent"), w.get("windowSeconds") or 0
                if not live or not isinstance(used, (int, float)) or seconds <= 0:
                    continue
                key = f"{tile.get('key') or tile['name']}|{w.get('label')}"
                entry = _quota_history.get(key)
                if (not isinstance(entry, dict) or not same_reset(entry.get("resetsAt"), w.get("resetsAt"))
                        or (entry.get("samples") and used < entry["samples"][-1][1] - 0.5)):
                    # Ventana nueva (se reinició): el ritmo anterior ya no sirve.
                    entry = _quota_history[key] = {"resetsAt": w.get("resetsAt"), "samples": []}
                samples = entry["samples"]
                if not samples or now - samples[-1][0] >= QUOTA_SAMPLE_SECONDS:
                    samples.append([int(now), round(float(used), 2)])
                horizon = now - quota_lookback(seconds)
                forecast = quota_forecast([s for s in samples if s[0] >= horizon], float(used), w.get("resetsAt"), now)
                if forecast:
                    w["forecast"] = forecast
        for key in list(_quota_history):
            entry = _quota_history[key]
            samples = [s for s in (entry.get("samples") or []) if isinstance(s, list) and s and s[0] >= now - QUOTA_KEEP_SECONDS]
            if samples:
                entry["samples"] = samples[-400:]
            else:
                del _quota_history[key]
    flush_quota()


def flush_quota(force: bool = False):
    """Las muestras se guardan cada 5 minutos (y al salir) para seguir prediciendo tras reiniciar."""
    global _quota_saved_at
    if _quota_history is None or (not force and time.monotonic() - _quota_saved_at < 300):
        return
    with _quota_lock:
        snapshot = json.loads(json.dumps(_quota_history))
    if save_state("quotaHistory", snapshot):
        _quota_saved_at = time.monotonic()


# ---------------------------------------------------------------- perfiles secundarios (asistente)

PROFILE_TYPES = {
    "claude": ("CLAUDE_CONFIG_DIR", ".claude-", "claude auth login --claudeai", ".claude.json"),
    "codex": ("CODEX_HOME", ".codex-", "codex login", "auth.json"),
    "gemini": ("GEMINI_CLI_HOME", ".chostoken-", "gemini", ".gemini/oauth_creds.json"),
}

PROFILE_INSTALL_HINTS = {
    "claude": "No se encontró Claude Code en este equipo. Instálalo primero y vuelve a intentarlo.",
    "codex": "No se encontró Codex en este equipo. Instálalo primero y vuelve a intentarlo.",
    "gemini": "No se encontró Gemini CLI en este equipo. Instálalo con «npm install -g @google/gemini-cli» y vuelve a intentarlo.",
}


def find_profile_cli(provider: str) -> str | None:
    """Localiza el ejecutable oficial de una herramienta antes de crear carpetas en Windows."""
    cmd = PROFILE_TYPES[provider][2].split()[0]
    found = shutil.which(cmd)
    if found:
        return found
    if utils.SYSTEM != "Windows":
        return None
    appdata = os.environ.get("APPDATA", "")
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        shutil.which(cmd + ".exe") or "",
        shutil.which(cmd + ".cmd") or "",
        str(utils.HOME / ".local" / "bin" / f"{cmd}.exe"),
        appdata and os.path.join(appdata, "npm", f"{cmd}.cmd"),
        os.environ.get("PNPM_HOME") and os.path.join(os.environ["PNPM_HOME"], f"{cmd}.cmd"),
        local and os.path.join(local, "pnpm", f"{cmd}.cmd"),
    ]
    if provider == "codex" and local:
        candidates.append(os.path.join(local, "Programs", "OpenAI", "Codex", "bin", "codex.exe"))
    return next((c for c in candidates if c and os.path.isfile(c)), None)


def _profile_ready(provider: str, folder: Path) -> bool:
    _, _, _, config = PROFILE_TYPES[provider]
    try:
        file = folder / config
        content = json.loads(file.read_text(encoding="utf-8")) if utils.local_source(file, root=folder) else {}
        key = {"claude": "oauthAccount", "codex": "tokens", "gemini": "access_token"}[provider]
        if bool(content.get(key)):
            return True
    except (OSError, ValueError, AttributeError):
        pass
    if provider == "claude" and utils.local_source(folder / ".credentials.json", root=folder):
        return True
    return False


def _scan_profiles():
    ready_list, pending_list = [], []
    detached = unlinked_profiles()
    for provider, (_, prefix, _, _) in PROFILE_TYPES.items():
        for folder in sorted(utils.HOME.glob(prefix + "*")):
            alias = folder.name[len(prefix):]
            if (not re.fullmatch("[a-z0-9][a-z0-9_-]{0,23}", alias) or not folder.is_dir()
                    or not utils.local_source(folder) or not profile_linked(provider, folder, detached)):
                continue
            item = {"provider": provider, "alias": alias}
            if _profile_ready(provider, folder):
                ready_list.append(item)
            else:
                pending_list.append(item)
    return ready_list, pending_list


def configured_profiles():
    return _scan_profiles()[0]


def pending_profiles():
    return _scan_profiles()[1]


class ProfileActionError(Exception):
    """Fallo esperado del asistente, sin incluir rutas ni texto externo."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


_profile_lock = threading.Lock()


def unlinked_profiles():
    items = load_state().get("unlinkedProfiles")
    return set(i for i in items if isinstance(i, str)) if isinstance(items, list) else set()


def profile_linked(provider, folder, detached):
    _, prefix, _, _ = PROFILE_TYPES[provider]
    # También excluye la misma carpeta si el proveedor la abre por otra ruta.
    for path in (folder.absolute(), folder.resolve()):
        if path.parent == utils.HOME.resolve() and path.name.lower().startswith(prefix):
            if f"{provider}/{path.name[len(prefix):].lower()}" in detached:
                return False
    return True


def unlinked_cache_path(path, detached):
    if not detached:
        return False
    path = Path(path)
    try:
        relative = path.absolute().relative_to(utils.HOME.absolute())
    except ValueError:
        return False
    if not relative.parts:
        return False
    folder = relative.parts[0].lower()
    return any(folder.startswith(prefix) and f"{provider}/{folder[len(prefix):]}" in detached
               for provider, (_, prefix, _, _) in PROFILE_TYPES.items())


def set_profile_linked(provider, alias, linked):
    key = f"{provider}/{alias}"

    def transform(previous):
        current = set(item for item in previous if isinstance(item, str)) if isinstance(previous, list) else set()
        if linked:
            current.discard(key)
        else:
            current.add(key)
        return sorted(current)

    with _profile_lock:
        if not update_state("unlinkedProfiles", transform):
            raise ProfileActionError(503, "No se pudo guardar el cambio. El perfil no se ha modificado.")


def remove_old_launchers(max_age: float = 3600):
    """Borra los conectar-*.command que quedaron sin abrir (p. ej. si se cerró Terminal antes de tiempo)."""
    now = time.time()
    for launcher in utils.DATA.glob("conectar-*.command"):
        try:
            if now - launcher.stat().st_mtime > max_age and not launcher.is_symlink():
                launcher.unlink()
        except OSError:
            continue


def start_profile(provider, alias, mode="login"):
    """Gestiona solo perfiles secundarios, sin borrar archivos o historiales del proveedor."""
    if (not isinstance(provider, str) or provider not in PROFILE_TYPES
            or not isinstance(alias, str) or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,23}", alias)):
        raise ValueError
    variable, prefix, command, _ = PROFILE_TYPES[provider]
    folder = utils.HOME / (prefix + alias)
    mode = {"unlink": "remove", "discard": "delete"}.get(mode, mode) if isinstance(mode, str) else mode
    if mode not in ("login", "use", "delete", "remove") or (os.path.lexists(folder) and not utils.local_source(folder)):
        raise ValueError
    detached = not profile_linked(provider, folder, unlinked_profiles())
    if mode in ("remove", "delete"):
        if detached:
            return "El perfil ya estaba desvinculado. Sus archivos siguen intactos."
        if not folder.is_dir():
            raise ProfileActionError(404, "No se encontró ese perfil secundario.")
        if mode == "delete" and _profile_ready(provider, folder):
            raise ProfileActionError(409, "Ese perfil ya tiene sesión. Usa «Desvincular».")
        set_profile_linked(provider, alias, False)
        forget_profile_tiles(provider, alias)
        for cache in utils.CACHES.values():
            with cache.lock:
                for path in list(cache.entries):
                    if unlinked_cache_path(path, {f"{provider}/{alias}"}):
                        del cache.entries[path]
                        cache.pending.add(path)
                        cache.dirty = True
        return "Perfil desvinculado de ChosToken. No se ha borrado ningún archivo ni historial."
    if detached and mode == "login" and _profile_ready(provider, folder):
        set_profile_linked(provider, alias, True)
        return "Perfil vuelto a vincular. ChosToken usará la sesión existente."
    if utils.SYSTEM not in ("Windows", "Darwin"):
        raise ProfileActionError(501, "El asistente no abre la terminal en este sistema. Usa el comando manual.")
    created = False
    retrying = False
    cli = find_profile_cli(provider) if utils.SYSTEM == "Windows" else None
    if mode == "use":
        if {"alias": alias, "provider": provider} not in configured_profiles():
            raise ProfileActionError(409, "El perfil no está vinculado o todavía no tiene una sesión.")
        if utils.SYSTEM == "Windows" and not cli:
            raise ProfileActionError(503, PROFILE_INSTALL_HINTS[provider])
        command = command.split()[0]
    else:
        if folder.exists():
            if _profile_ready(provider, folder):
                raise ProfileActionError(409, "Ese perfil ya existe. Comprueba la conexión o elige otro nombre.")
            retrying = True
        if utils.SYSTEM == "Windows" and not cli:
            raise ProfileActionError(503, PROFILE_INSTALL_HINTS[provider])
        if not folder.exists():
            folder.mkdir(mode=0o700)
            created = True
    try:
        if utils.SYSTEM == "Darwin":
            launcher = utils.DATA / f"conectar-{provider}-{alias}.command"
            remove_old_launchers()
            # El lanzador se borra a sí mismo al abrirse (zsh ya lo tiene abierto y lo lee igual).
            script = (f'#!/bin/zsh -il\nrm -f -- "$0"\ncd "$HOME"\nexport {variable}="$HOME/{prefix}{alias}"\n'
                      'export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"\n'
                      f'{command}\n')
            utils.atomic_write(launcher, lambda f: f.write(script.encode()))
            launcher.chmod(0o700)
            subprocess.run(["/usr/bin/open", "-a", "Terminal", str(launcher)], check=True, timeout=5)
        else:
            env = dict(os.environ, **{variable: str(folder)})
            if cli:
                cli_dir = os.path.dirname(cli)
                env["PATH"] = cli_dir + os.pathsep + env.get("PATH", "")
            comspec = os.environ.get("COMSPEC") or "cmd.exe"
            subprocess.Popen([comspec, "/d", "/k", *command.split()], env=env, cwd=utils.HOME,
                             creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0), close_fds=True)
    except (OSError, subprocess.SubprocessError):
        if created:
            try:
                folder.rmdir()  # Solo si sigue vacía; jamás eliminar datos recién creados.
            except OSError:
                pass
        raise
    if detached and mode == "login":
        set_profile_linked(provider, alias, True)
    if mode == "use":
        return "Perfil abierto en la terminal."
    if retrying:
        return "Reintentando el inicio de sesión en este perfil. Termínalo en la herramienta y pulsa Comprobar."
    return "Termina el inicio de sesión en la herramienta y pulsa Comprobar."
