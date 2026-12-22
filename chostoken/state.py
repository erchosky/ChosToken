"""Estado persistente, preferencias, alias de cuentas, tarjetas recordadas, previsión y perfiles."""

from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
from functools import lru_cache
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import time

from chostoken import aliases as _aliases, prefs as _prefs, profiles_cli as _pcli, quota as _quota, utils
from chostoken.aliases import (
    ALIAS_MAX_LEN, EMAIL_TAG_LETTERS, EMAIL_TAG_MAX, AliasValidationError,
    _DOMAIN_PATTERN, _email_letters, _grow_tag, _prefix_for, _service_from_name,
    disambiguate, format_tile_name, profile_key, profile_label,
    strip_service_prefix, tile_key, validate_alias_key, validate_alias_name,
)
from chostoken.prefs import PREFS, PREFS_DEFAULTS, _HOURS_HHMM, _has_control_chars, valid_pref
from chostoken.profiles_cli import (
    PROFILE_INSTALL_HINTS, PROFILE_TYPES, ProfileActionError,
    _profile_ready, find_profile_cli, profile_linked, remove_old_launchers, unlinked_cache_path,
)
from chostoken.quota import (
    KEEP_TILE_DAYS, QUOTA_DAILY_KEEP_DAYS, QUOTA_KEEP_SECONDS, QUOTA_RESETS_MAX, QUOTA_SAMPLE_SECONDS,
    clean_hidden as _clean_hidden, clean_key_list as _clean_key_list,
    clean_quota_daily as _clean_quota_daily, clean_quota_history as _clean_quota_history,
    clean_quota_resets as _clean_quota_resets, clean_tiles as _clean_tiles,
    clone_json as _clone_json, detached_tile, quota_forecast, quota_lookback,
    same_reset, stale_tile, tile_hidden, without_forecast,
)
STATE_FILE = utils.DATA / ".ai-usage-state.json"
_state_lock = threading.Lock()
_state_read_only = False
_state_cache: tuple[str, int, int, dict] | None = None


def _invalidate_state_cache() -> None:
    global _state_cache
    _state_cache = None

def read_state():
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("Estado no válido")
        return state
    except FileNotFoundError:
        return {}
    except (ValueError, UnicodeError):
        # Un estado ilegible bloqueaba para siempre todos los guardados (preferencias, alias, tarjetas…)
        # mientras load_state() devolvía {} sin avisar. Se aparta una copia y se empieza de nuevo.
        try:
            os.replace(STATE_FILE, STATE_FILE.with_name(STATE_FILE.name + ".danado"))
            print("[ChosToken] El estado estaba dañado: se ha apartado una copia y se empieza de nuevo.",
                  file=sys.stderr)
        except OSError:
            raise ValueError("Estado no válido") from None
        _invalidate_state_cache()
        return {}

def load_state():
    """Lee el estado con caché validada por ruta, mtime_ns y tamaño de archivo."""
    global _state_cache
    path = STATE_FILE
    where = str(path)
    try:
        st = path.stat()
    except FileNotFoundError:
        _state_cache = None
        return {}
    except OSError:
        return {}
    stamp_m, stamp_s = st.st_mtime_ns, st.st_size
    cached = _state_cache
    if cached is not None and cached[0] == where and cached[1] == stamp_m and cached[2] == stamp_s:
        return dict(cached[3])
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
    except (OSError, ValueError):
        return {}
    _state_cache = (where, stamp_m, stamp_s, data)
    return dict(data)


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


def _write_state_locked(state: dict) -> None:
    utils.atomic_write(STATE_FILE, lambda f: f.write(json.dumps(state).encode()))
    _invalidate_state_cache()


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
                    _write_state_locked(state)
            return True
        except (OSError, ValueError):
            print("[ChosToken] No se pudo guardar el estado. Se conserva el original.", file=sys.stderr)
            return False


def update_state_many(updates: dict, transforms: dict | None = None) -> bool:
    """Aplica múltiples cambios de sección en una sola lectura y escritura atómica."""
    if _state_read_only or (not updates and not transforms):
        return True
    with _state_lock:
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            with state_file_lock():
                state = read_state()
                changed = False
                for section, raw_val in (updates or {}).items():
                    value = utils.private_copy(raw_val)
                    if state.get(section) != value:
                        state[section] = value
                        changed = True
                for section, transform in (transforms or {}).items():
                    value = utils.private_copy(transform(state.get(section)))
                    if state.get(section) != value:
                        state[section] = value
                        changed = True
                if changed:
                    _write_state_locked(state)
            return True
        except (OSError, ValueError):
            print("[ChosToken] No se pudo guardar el estado. Se conserva el original.", file=sys.stderr)
            return False


def save_state(section, value):
    return update_state(section, lambda _: value)


def get_prefs(state: dict | None = None) -> dict:
    return _prefs.extract_prefs(load_state() if state is None else state)

def get_pref(name: str, state: dict | None = None):
    return _prefs.extract_pref(name, load_state() if state is None else state)

ACCOUNT_NAMES: dict[str, str] = {}
_account_names_lock = threading.RLock()
_known_names: dict = {}
_known_lock = threading.Lock()
_email_tags_lock = threading.RLock()
_email_tags_memo: tuple | None = None
_alias_accounts_lock = threading.Lock()
_alias_accounts: list[dict] = []


def set_account_name(account: str, email: str | None) -> None:
    if account and email:
        with _account_names_lock:
            ACCOUNT_NAMES[account] = email


def get_account_name(account: str) -> str | None:
    with _account_names_lock:
        return ACCOUNT_NAMES.get(account)


def account_aliases() -> dict:
    path = utils.DATA / "nombres.json"
    return _read_aliases(path, utils.file_stamp(path))


@lru_cache(maxsize=1)
def _read_aliases(path, stamp) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k.lower(): v for k, v in data.items() if not k.startswith("_") and isinstance(v, str) and "@" not in v}


def _email_tags() -> dict:
    global _email_tags_memo
    where = str(STATE_FILE)
    if _email_tags_memo is None or _email_tags_memo[0] != where:
        stored = load_state().get("emailTags")
        tags = {k: v for k, v in stored.items()
                if isinstance(k, str) and re.fullmatch(r"[0-9a-f]{16}", k)
                and isinstance(v, str) and 0 < len(v) <= 12 and "@" not in v} if isinstance(stored, dict) else {}
        _email_tags_memo = (where, tags)
    return _email_tags_memo[1]


def email_tag(email: str | None) -> str | None:
    letters = _email_letters(email or "")
    if not letters:
        return None
    own = (email or "").strip().lower()
    digest = hashlib.sha256(own.encode()).hexdigest()
    mark = digest[:16]
    with _email_tags_lock:
        saved = _email_tags()
        if mark in saved:
            return saved[mark]
        with _account_names_lock:
            known_emails = list(ACCOUNT_NAMES.values())
        others = [o for e in known_emails if isinstance(e, str) and e.strip().lower() != own
                  and (o := _email_letters(e))]
        tag = _grow_tag(letters, others)
        clash = any(_grow_tag(o, [x for i, x in enumerate(others) if i != n] + [letters]) == tag
                    for n, o in enumerate(others))
        name = tag[:1].upper() + tag[1:]
        if clash or name in {v for k, v in saved.items() if k != mark}:
            name = f"{name} {digest[:3]}"
        saved[mark] = name
        update_state("emailTags", lambda current: dict(current if isinstance(current, dict) else {}, **{mark: name}))
        return name


def _saved_account_names(state: dict | None = None) -> dict:
    stored = (load_state() if state is None else state).get("accountNames")
    return {key: name for key, name in (stored.items() if isinstance(stored, dict) else ())
            if isinstance(key, str) and isinstance(name, str) and 0 < len(name) <= 48
            and "@" not in name and not _has_control_chars(name)}


def remember_name(account: str, name: str):
    """Nombre de una cuenta, también para después: al entrar con otra en la misma carpeta desaparece su correo, y en el
    siguiente arranque la anterior se quedaba en «cuenta 5194e0b5». Se guarda con clave anónima, nunca el correo."""
    with _known_lock:
        first = account not in _known_names
        _known_names[account] = name
    key = profile_key(account)
    # Una vez por arranque: la misma cuenta en dos carpetas puede tener dos nombres y se reescribiría en cada lectura.
    if first and _saved_account_names().get(key) != name:
        update_state("accountNames", lambda saved: dict(_saved_account_names({"accountNames": saved}), **{key: name}))


def saved_name(account: str) -> str | None:
    """Último nombre conocido de una cuenta que ya no está abierta: el guardado o el de su última tarjeta."""
    current = load_state()
    if name := _saved_account_names(current).get(profile_key(account)):
        return name
    tiles = _clean_tiles(current.get("lastTiles"))
    for service, prefix in (("claude", "Claude · "), ("codex", "Codex · ")):
        name = ((tiles.get(tile_key(service, account)) or {}).get("tile") or {}).get("name")
        if isinstance(name, str) and name.startswith(prefix) and not name.startswith(prefix + "cuenta ") and "@" not in name:
            return name[len(prefix):]
    return None


def short_name(email: str | None, account: str | None) -> str:
    aliases = account_aliases()
    alias = next((n for frag, n in aliases.items() if email and frag in email.lower()), None)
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
        if not known and (known := saved_name(account)):
            remember_name(account, known)
        return known or ("cuenta " + profile_key(account)[-8:])
    return "sin identificar"


def profile_name(profile, email, account):
    label = (profile or {}).get("label")
    if label:
        name = label[:1].upper() + label[1:]
        if account:
            remember_name(account, name)
        return name
    return short_name(email, account)


def tile_aliases(state: dict | None = None) -> dict[str, str]:
    current = load_state() if state is None else state
    return _aliases.clean_alias_map(current.get("tileAliases") if isinstance(current, dict) else None)


def custom_alias(key: str | None) -> str | None:
    return tile_aliases().get(key) if key else None


def apply_tile_aliases(providers: list, current_state: dict | None = None) -> list:
    out, accounts = _aliases.apply_aliases_to_providers(providers, tile_aliases(current_state))
    with _alias_accounts_lock:
        _alias_accounts[:] = accounts
    return out


def get_alias_payload() -> dict:
    current = load_state()
    with _alias_accounts_lock:
        snapshot = [dict(item) for item in _alias_accounts]
    return _aliases.build_alias_payload(current, snapshot, tile_aliases(current))


def set_tile_alias(key, name) -> dict:
    clean_key = validate_alias_key(key)
    clean_name = validate_alias_name(name)

    def transform(previous):
        current = _aliases.clean_alias_map(previous)
        if clean_name is None:
            current.pop(clean_key, None)
        else:
            current[clean_key] = clean_name
        return current

    if not update_state("tileAliases", transform):
        raise OSError("Sin acceso al estado")
    renamed = {}
    with _alias_accounts_lock:
        for item in _alias_accounts:
            if item["key"] == clean_key:
                old_name = item["name"]
                item["customName"] = clean_name
                item["name"] = format_tile_name(item["defaultName"], clean_name, item["service"])
                if item["service"] not in ("claude", "codex"):  # el historial de estas lo sigue follow_streams()
                    renamed[old_name] = item["name"]
    if renamed:
        # Los planes de Mi perfil se guardan por nombre de cuenta: renombrarla dejaba el precio configurado
        # sin cuenta y el ROI volvía a «sin plan».
        from chostoken import profile as profile_mod
        utils.safe("planes del perfil", None, profile_mod.rename_plans, renamed)
    return get_alias_payload()


_plans_revision = 0


def plans_revision() -> int:
    """Cambia cuando un plan guardado pasa a otro nombre: el panel vuelve entonces a pedir el perfil."""
    return _plans_revision


def follow_streams(streams: dict, first_days: dict | None = None) -> None:
    """Lleva el plan de cada cuenta al nombre que tiene ahora su historial.

    Los planes se guardan por nombre, y el de una misma cuenta cambia: «Claude Code» si es la única, «Claude · Ana» en
    cuanto entras con otra, o el que le pongas. Se sigue a la cuenta por su clave anónima (`streamNames`).

    `first_days` es el primer día con uso de cada cuenta. Un plan guardado como «Claude Code» antes de que existiera
    `streamNames` es de la única cuenta que había entonces: la del historial más antiguo. Si dos empatan, no se toca."""
    global _plans_revision
    if _state_read_only or not streams:
        return
    stored = load_state().get("streamNames")
    saved = {k: v for k, v in (stored.items() if isinstance(stored, dict) else ()) if isinstance(k, str) and isinstance(v, str)}
    if all(saved.get(key) == name for key, name in streams.items()):
        return
    from chostoken import profile as profile_mod
    renamed = {saved[key]: name for key, name in streams.items() if key in saved and saved[key] != name}
    for service, single in (("claude", "Claude Code"), ("codex", "Codex")):
        known = [key for key in {**saved, **streams} if key.startswith(service + ":")]
        if single in streams.values() or any(key in saved for key in known):
            continue
        dated = sorted((first_days[key], key) for key in known if (first_days or {}).get(key))
        if dated and (len(dated) == 1 or dated[0][0] < dated[1][0]):
            renamed[single] = streams[dated[0][1]]
    if profile_mod.rename_plans(renamed):
        _plans_revision += 1
    save_state("streamNames", {**saved, **streams})


# ---------------------------------------------------------------- tarjetas ocultas y recordadas

_tile_buffer = None
_tile_saved_at = 0.0
_tile_dirty = False
_tile_lock = threading.RLock()


def hidden_tiles() -> set[str]:
    return _clean_hidden(load_state().get("hiddenTiles"))


def migrate_hidden(providers: list) -> list[str]:
    keys = {p["name"]: p["key"] for p in providers if p.get("key")}
    stored = _clean_hidden(load_state().get("hiddenTiles"))
    if not any(item in keys and keys[item] != item for item in stored):
        # Caso habitual: nada que migrar. Antes cada lectura bloqueaba y releía el archivo de estado.
        return sorted(stored)
    result = [None]

    def transform(stored):
        hidden = _clean_hidden(stored)
        current = {keys.get(item, item) for item in hidden}
        result[0] = sorted(current)
        return result[0] if current != hidden else stored

    if not update_state("hiddenTiles", transform):
        return sorted({keys.get(item, item) for item in hidden_tiles()})
    return result[0] if result[0] is not None else sorted(hidden_tiles())


def update_hidden_tiles(action: str, name: str | None = None) -> list[str]:
    if action == "show_all":
        pass
    elif action == "hide" and isinstance(name, str) and 0 < len(name.strip()) <= 120:
        name = name.strip()
        if "@" in name or _has_control_chars(name):
            raise ValueError  # igual que al fijar: el estado nunca guarda un correo
    elif action == "show" and isinstance(name, str) and name.strip():
        name = name.strip()
    else:
        raise ValueError
    result = [None]

    def transform(stored):
        current = _clean_hidden(stored)
        current.clear() if action == "show_all" else (current.add(name) if action == "hide" else current.discard(name))
        result[0] = sorted(current)
        return result[0]

    if not update_state("hiddenTiles", transform):
        raise OSError("Sin acceso al estado")
    return result[0]


def tile_order(state: dict | None = None) -> list[str]:
    return _clean_key_list((load_state() if state is None else state).get("tileOrder"))


def set_tile_order(order) -> list[str]:
    if not isinstance(order, list):
        raise ValueError("Orden de tarjetas no válido.")
    cleaned = _clean_key_list(order)
    if not save_state("tileOrder", cleaned):
        raise OSError("Sin acceso al estado")
    return cleaned


def pinned_tiles(state: dict | None = None) -> list[str]:
    return _clean_key_list((load_state() if state is None else state).get("pinnedTiles"))


def update_pinned_tiles(action: str, name: str | None = None) -> list[str]:
    if action not in ("pin", "unpin") or not isinstance(name, str) or not 0 < len(name.strip()) <= 120:
        raise ValueError
    key = name.strip()
    if "@" in key or _has_control_chars(key):
        raise ValueError
    result = [None]

    def transform(stored):
        current = _clean_key_list(stored)
        if action == "pin":
            if key not in current:
                current.append(key)
        else:
            current = [item for item in current if item != key]
        result[0] = current
        return current

    if not update_state("pinnedTiles", transform):
        raise OSError("Sin acceso al estado")
    return result[0]


def forget_profile_tiles(provider: str, alias: str):
    """Retira las tarjetas recordadas de una cuenta secundaria desvinculada."""
    from chostoken.providers import claude, codex, gemini
    from chostoken import server
    global _tile_buffer, _tile_dirty, _quota_history
    service = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini CLI"}[provider]
    prefixes = (f"{service} · {alias[:1].upper() + alias[1:]}", f"{service} · {alias.capitalize()}")
    with _tile_lock:
        if _tile_buffer is None:
            _tile_buffer = _own_tiles(load_state().get("lastTiles"))
        removed_keys = set()
        for key, entry in list(_tile_buffer.items()):
            name = (entry.get("tile") or {}).get("name") or key
            if any(name == p or name.startswith(p + " · ") for p in prefixes):
                del _tile_buffer[key]
                removed_keys.add(key)
        if removed_keys:
            _tile_dirty = True
            flush_tiles()
    if removed_keys:
        with _quota_lock:
            for section, table in (("quotaDaily", _load_quota_daily_locked()), ("quotaResets", _load_quota_resets_locked())):
                # Lista, no any(): se detenía en la primera cuenta y dejaba las demás del perfil.
                if [rkey for rkey in removed_keys if table.pop(rkey, None) is not None]:
                    save_state(section, _clone_json(table))

            def forget_samples(history):
                return {k: v for k, v in (history or {}).items() if k.rpartition("|")[0] not in removed_keys}

            if _quota_history is not None:
                _quota_history = forget_samples(_quota_history)
            update_state("quotaHistory", lambda saved: forget_samples(saved) if isinstance(saved, dict) else saved)

    def clean_hidden(stored):
        hidden = _clean_hidden(stored)
        cleaned = [h for h in hidden if h not in removed_keys and not any(h == p or h.startswith(p + " · ") for p in prefixes)]
        return sorted(cleaned) if len(cleaned) != len(hidden) else stored

    update_state("hiddenTiles", clean_hidden)
    claude._claude_tiles.update(at=0.0, key=None, value=None)
    claude._services_cache.update(at=0.0, names=[])
    claude._claude_cache.clear()
    if provider == "claude":
        claude._profile_info.clear()
    codex._codex_live_cache.update(at=0.0, value={}, profiles=None)
    gemini._gemini_caches.clear()
    claude._claude_memo.key = codex._codex_memo.key = gemini._gemini_memo.key = server._summary_memo.key = None
    server._last_ingestion.pop({"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}[provider], None)


def _own_tiles(saved) -> dict:
    """Copia propia de lastTiles: load_state() comparte sus objetos anidados con la caché del estado,
    y modificarlos en memoria hacía que otras lecturas vieran datos que aún no estaban guardados."""
    return _clean_tiles(saved)


def flush_tiles():
    global _tile_dirty, _tile_saved_at
    with _tile_lock:
        if _tile_dirty and save_state("lastTiles", _tile_buffer):
            _tile_dirty = False
            _tile_saved_at = time.monotonic()


def remember_tiles(tiles: list) -> list:
    with _tile_lock:
        return _remember_tiles(tiles)


def _remember_tiles(tiles: list) -> list:
    global _tile_buffer, _tile_dirty
    if _tile_buffer is None:
        _tile_buffer = _own_tiles(load_state().get("lastTiles"))
    saved, important, now, changed = _tile_buffer, False, time.time(), False
    out, present, shown = [], set(), set()
    for tile in tiles:
        key = tile.get("key") or tile["name"]
        present.add(key)
        shown.add(tile["name"])
        legacy = saved.get(tile["name"]) if key != tile["name"] else None
        if legacy and not (legacy.get("tile") or {}).get("key"):
            del saved[tile["name"]]
            saved.setdefault(key, legacy)
            changed = True
        if (tile.get("status") == "paused" and key.startswith("codex:")
                and ((saved.get(key) or {}).get("tile") or {}).get("windows")):
            # Codex «en pausa» solo significa que ahora no hay lectura, p. ej. por haber entrado con otra cuenta: no
            # puede borrar la última buena de esta.
            stale = stale_tile(saved[key])
            stale["name"] = tile["name"]
            out.append(stale)
        elif (tile.get("status") == "ok" and tile.get("windows")) or tile.get("status") == "paused":
            seen_at = now if not tile.get("cachedAt") else (utils.parse_time(tile["cachedAt"]).timestamp() if utils.parse_time(tile["cachedAt"]) else now)
            entry = {"tile": without_forecast(tile), "seenAt": seen_at}
            previous = saved.get(key, {})
            old, prev_seen = previous.get("tile", {}), previous.get("seenAt", 0)
            if not (tile.get("cachedAt") and prev_seen and seen_at < prev_seen):
                important |= any(old.get(k) != tile.get(k) for k in ("name", "plan", "status"))
                if old != entry["tile"] or seen_at - prev_seen >= 300:
                    saved[key] = entry
                    changed = True
            out.append(tile)
        elif saved.get(key):
            stale = stale_tile(saved[key], note=tile.get("error"))
            stale["name"] = tile["name"]
            out.append(stale)
        else:
            out.append(tile)
    detached = unlinked_profiles()
    used = load_state().get("streamNames")  # una cuenta con historial no caduca: solo cambia de cuenta quien la usa
    used = used if isinstance(used, dict) else {}
    for key, entry in list(saved.items()):
        if key in present:
            continue
        name = (entry.get("tile") or {}).get("name") or key
        if any(detached_tile(name, profile) for profile in detached) or (
                key not in used and now - entry.get("seenAt", 0) > KEEP_TILE_DAYS * 86400):
            del saved[key]
            changed = True
        elif (entry.get("tile") or {}).get("name", key) not in shown:
            out.append(stale_tile(entry))
    _tile_dirty |= changed
    if important or time.monotonic() - _tile_saved_at >= 300:
        flush_tiles()
    services = {t["name"].split(" · ")[0] for t in out if " · " in t["name"]}
    return [t for t in out if not (t["name"] in services and t.get("status") == "error")]


# ---------------------------------------------------------------- previsión de cuotas

_quota_history: dict | None = None
_quota_daily: tuple[str, dict] | None = None
_quota_resets: tuple[str, dict] | None = None
_quota_daily_dirty = False
_quota_resets_dirty = False
_quota_lock = threading.Lock()
_quota_saved_at = 0.0


def invalidate_quota_cache(*, daily: bool = True, resets: bool = True) -> None:
    global _quota_daily, _quota_resets
    with _quota_lock:
        if daily:
            _quota_daily = None
        if resets:
            _quota_resets = None


def _load_quota_daily_locked() -> dict:
    global _quota_daily, _quota_daily_dirty
    where = str(STATE_FILE)
    if _quota_daily is None or _quota_daily[0] != where:
        stored = load_state()
        daily = _clean_quota_daily(stored.get("quotaDaily"))
        if _quota.seed_daily_from_history(daily, stored.get("quotaHistory")):
            _quota_daily_dirty = True
        _quota_daily = (where, daily)
    return _quota_daily[1]


def _record_daily_peak_locked(tkey: str, label: str, used: float, day: str) -> None:
    global _quota_daily_dirty
    if not tkey or not label or "@" in tkey or "@" in label:
        return
    pct = round(max(0.0, min(100.0, float(used))), 1)
    by_day = _load_quota_daily_locked().setdefault(tkey, {}).setdefault(day, {})
    if pct > by_day.get(label, -1.0):
        by_day[label] = pct
        _quota_daily_dirty = True


def _load_quota_resets_locked() -> dict:
    global _quota_resets
    where = str(STATE_FILE)
    if _quota_resets is None or _quota_resets[0] != where:
        _quota_resets = (where, _clean_quota_resets(load_state().get("quotaResets")))
    return _quota_resets[1]


def _record_window_reset_locked(tkey: str, label: str, window_seconds: int, last_used: float, day: str) -> None:
    global _quota_resets_dirty
    if not tkey or not label or "@" in tkey or "@" in label:
        return
    u = round(max(0.0, min(100.0, float(last_used))), 1)
    items = _load_quota_resets_locked().setdefault(tkey, [])
    if items and items[-1].get("day") == day and items[-1].get("window") == label and abs(items[-1].get("used", -1) - u) < 0.2:
        return
    items.append({"day": day, "window": label, "windowSeconds": int(window_seconds) if window_seconds > 0 else 0,
                  "used": u, "wasted": round(max(0.0, 100.0 - u), 1), "hitLimit": u >= 99.5})
    if len(items) > QUOTA_RESETS_MAX:
        del items[:-QUOTA_RESETS_MAX]
    _quota_resets_dirty = True


def quota_resets_by_tile(providers: list) -> dict:
    with _quota_lock:
        resets = _load_quota_resets_locked()
        return {tile["name"]: [dict(item) for item in saved]
                for tile in providers or ()
                if isinstance(tile, dict) and isinstance(tile.get("name"), str) and tile["name"]
                and isinstance(tkey := tile.get("key") or tile["name"], str) and (saved := resets.get(tkey))}


def quota_peaks_by_tile(providers: list) -> dict:
    with _quota_lock:
        daily = _load_quota_daily_locked()
        return {tile["name"]: {day: dict(wins) for day, wins in sorted(saved.items())}
                for tile in providers or ()
                if isinstance(tile, dict) and isinstance(tile.get("name"), str) and tile["name"]
                and isinstance(tkey := tile.get("key") or tile["name"], str) and (saved := daily.get(tkey))}


def forecast_windows(tiles: list, now: float | None = None) -> None:
    """Añade «forecast» a cada ventana en vivo y guarda los picos diarios."""
    global _quota_history, _quota_daily_dirty
    now = now or time.time()
    today_dt = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    today_day = utils.local_day(today_dt)
    cutoff_day = (today_dt.astimezone().date() - dt.timedelta(days=QUOTA_DAILY_KEEP_DAYS)).isoformat()
    with _quota_lock:
        if _quota_history is None:
            _quota_history = _clean_quota_history(load_state().get("quotaHistory"))
        for tile in tiles:
            live = tile.get("status") == "ok" and not (tile.get("cachedAt") or tile.get("stale") or tile.get("offline"))
            tkey = tile.get("key") or tile["name"]
            for w in tile.get("windows") or []:
                w.pop("forecast", None)
                w.pop("surplusPercent", None)
                used, seconds = w.get("usedPercent"), w.get("windowSeconds") or 0
                if not live or isinstance(used, bool) or not isinstance(used, (int, float)) or not math.isfinite(used) or seconds <= 0:
                    continue
                label = w.get("label") or ""
                _record_daily_peak_locked(tkey, label, float(used), today_day)
                key = f"{tkey}|{label}"
                entry = _quota_history.get(key)
                known = isinstance(entry, dict) and bool(entry.get("samples") or entry.get("peak") is not None)
                last = entry.get("last", entry["samples"][-1][1] if entry.get("samples") else None) if known else None
                dropped = last is not None and used < last - 0.5
                if not isinstance(entry, dict) or dropped or not same_reset(entry.get("resetsAt"), w.get("resetsAt")):
                    fresh = {"resetsAt": w.get("resetsAt"), "samples": []}
                    if known:
                        # El máximo se lleva aparte: las muestras van cada minuto y un pico entre dos se perdía.
                        peak = max([float(entry.get("peak") or 0.0), *(float(s[1]) for s in entry.get("samples") or ())])
                        prev_reset = utils.parse_time(entry.get("resetsAt"))
                        if dropped or (prev_reset and prev_reset.timestamp() <= now + 120):
                            if peak > 0 or not entry.get("idle"):
                                closed = min(prev_reset, today_dt) if prev_reset else today_dt
                                _record_window_reset_locked(tkey, label, int(seconds), peak, utils.local_day(closed))
                        else:
                            # La hora cambia sin que la ventana haya terminado: sin uso se desliza en cada lectura,
                            # y al empezar a usarla pasa de no tener hora a tenerla. No es un cierre.
                            fresh.update(peak=peak, idle=peak == 0)
                    entry = _quota_history[key] = fresh
                entry["peak"] = max(float(entry.get("peak") or 0.0), round(float(used), 2))
                entry["last"] = round(float(used), 2)
                samples = entry["samples"]
                if not samples or now - samples[-1][0] >= QUOTA_SAMPLE_SECONDS:
                    samples.append([int(now), round(float(used), 2)])
                horizon = now - quota_lookback(seconds)
                if forecast := quota_forecast([s for s in samples if s[0] >= horizon], float(used), w.get("resetsAt"), now):
                    w["forecast"] = forecast
                if (surplus := _quota.surplus_percent(w, now)) is not None:
                    w["surplusPercent"] = surplus
        for key in list(_quota_history):
            samples = [s for s in (_quota_history[key].get("samples") or []) if isinstance(s, list) and s and s[0] >= now - QUOTA_KEEP_SECONDS]
            reset = utils.parse_time(_quota_history[key].get("resetsAt"))
            if samples or (_quota_history[key].get("peak") and reset and reset.timestamp() > now - 7 * 86400):
                # Sin muestras recientes (equipo dormido o sin red) se conserva el máximo hasta poder anotar
                # el cierre de esa ventana al volver.
                _quota_history[key]["samples"] = samples[-400:]
            else:
                del _quota_history[key]
        daily = _load_quota_daily_locked()
        for tkey in list(daily):
            days = daily[tkey]
            for d in [d for d in days if d < cutoff_day]:
                del days[d]
                _quota_daily_dirty = True
            if not days:
                del daily[tkey]
                _quota_daily_dirty = True
    flush_quota()


def flush_quota(force: bool = False):
    """Guarda muestras, picos diarios y cierres de ventana cada 5 minutos (y al salir)."""
    global _quota_saved_at, _quota_daily_dirty, _quota_resets_dirty
    if _quota_history is None and not _quota_daily_dirty and not _quota_resets_dirty:
        return
    if not force and time.monotonic() - _quota_saved_at < 300:
        return
    with _quota_lock:
        snapshot = _clone_json(_quota_history) if _quota_history is not None else None
        daily_snapshot = _clone_json(_quota_daily[1]) if (_quota_daily is not None and _quota_daily_dirty) else None
        resets_snapshot = _clone_json(_quota_resets[1]) if (_quota_resets is not None and _quota_resets_dirty) else None
    saved_ok = True
    if snapshot is not None:
        saved_ok &= bool(save_state("quotaHistory", snapshot))
    if daily_snapshot is not None:
        if save_state("quotaDaily", daily_snapshot):
            with _quota_lock:
                _quota_daily_dirty = False
        else:
            saved_ok = False
    if resets_snapshot is not None:
        if save_state("quotaResets", resets_snapshot):
            with _quota_lock:
                _quota_resets_dirty = False
        else:
            saved_ok = False
    if saved_ok:
        _quota_saved_at = time.monotonic()


# ---------------------------------------------------------------- perfiles secundarios (asistente)

_profile_lock = threading.Lock()


def unlinked_profiles():
    items = load_state().get("unlinkedProfiles")
    return {i for i in items if isinstance(i, str)} if isinstance(items, list) else set()


def _scan_profiles():
    ready_list, pending_list = [], []
    detached = unlinked_profiles()
    for provider, (_, prefix, _, _) in PROFILE_TYPES.items():
        for folder in sorted(utils.HOME.glob(prefix + "*")):
            alias = folder.name[len(prefix):]
            if (not re.fullmatch("[a-z0-9][a-z0-9_-]{0,23}", alias) or not folder.is_dir()
                    or not utils.local_source(folder) or not profile_linked(provider, folder, detached)):
                continue
            (ready_list if _profile_ready(provider, folder) else pending_list).append({"provider": provider, "alias": alias})
    return ready_list, pending_list


def configured_profiles():
    return _scan_profiles()[0]


def pending_profiles():
    return _scan_profiles()[1]


def set_profile_linked(provider, alias, linked):
    key = f"{provider}/{alias}"

    def transform(previous):
        current = {i for i in previous if isinstance(i, str)} if isinstance(previous, list) else set()
        current.discard(key) if linked else current.add(key)
        return sorted(current)

    with _profile_lock:
        if not update_state("unlinkedProfiles", transform):
            raise ProfileActionError(503, "No se pudo guardar el cambio. La cuenta no se ha modificado.")


def open_tool(provider, alias=""):
    """Abre la herramienta oficial en la terminal para resolver el fallo de una tarjeta.

    Sin alias es la cuenta principal. No crea carpetas ni toca credenciales: la sesión la renueva la herramienta."""
    if alias:
        return start_profile(provider, alias, "use")
    if provider == "antigravity":
        from chostoken.providers import antigravity
        cli = antigravity.find_agy()
        known = load_state().get("agyHasUsage")
        # Las versiones sin «usage» no dan cuotas: lo que lo resuelve es actualizar.
        command = "agy update" if isinstance(known, dict) and False in known.values() else "agy"
        hint = "Instala Antigravity CLI para ver límites"
    elif isinstance(provider, str) and provider in PROFILE_TYPES:
        cli = find_profile_cli(provider) if utils.SYSTEM == "Windows" else None
        command, hint = PROFILE_TYPES[provider][2].split()[0], PROFILE_INSTALL_HINTS[provider]
    else:
        raise ValueError
    if utils.SYSTEM not in ("Windows", "Darwin"):
        raise ProfileActionError(501, "El asistente no abre la terminal en este sistema. Usa el comando manual.")
    if not cli and (utils.SYSTEM == "Windows" or provider == "antigravity"):
        raise ProfileActionError(503, hint)
    _pcli.launch_profile_terminal(provider, "", None, "", command, utils.HOME, cli)
    return "Herramienta abierta en la terminal. Cuando termines, pulsa Reintentar."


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
            return "La cuenta ya estaba desvinculada. Sus archivos siguen intactos."
        if not folder.is_dir():
            raise ProfileActionError(404, "No se encontró esa cuenta secundaria.")
        if mode == "delete" and _profile_ready(provider, folder):
            raise ProfileActionError(409, "Esa cuenta ya tiene sesión. Usa «Desvincular».")
        set_profile_linked(provider, alias, False)
        forget_profile_tiles(provider, alias)
        for cache in utils.CACHES.values():
            with cache.lock:
                for path in list(cache.entries):
                    if unlinked_cache_path(path, {f"{provider}/{alias}"}):
                        del cache.entries[path]
                        cache.pending.add(path)
                        cache.dirty = True
        return "Cuenta desvinculada de ChosToken. No se ha borrado ningún archivo ni historial."
    if detached and mode == "login" and _profile_ready(provider, folder):
        set_profile_linked(provider, alias, True)
        return "Cuenta vuelta a vincular. ChosToken usará la sesión existente."
    if utils.SYSTEM not in ("Windows", "Darwin"):
        raise ProfileActionError(501, "El asistente no abre la terminal en este sistema. Usa el comando manual.")
    created = retrying = False
    cli = find_profile_cli(provider) if utils.SYSTEM == "Windows" else None
    if mode == "use":
        if {"alias": alias, "provider": provider} not in configured_profiles():
            raise ProfileActionError(409, "La cuenta no está vinculada o todavía no tiene una sesión.")
        if utils.SYSTEM == "Windows" and not cli:
            raise ProfileActionError(503, PROFILE_INSTALL_HINTS[provider])
        command = command.split()[0]
    else:
        if folder.exists():
            if _profile_ready(provider, folder):
                raise ProfileActionError(409, "Esa cuenta ya existe. Comprueba la conexión o elige otro nombre.")
            retrying = True
        if utils.SYSTEM == "Windows" and not cli:
            raise ProfileActionError(503, PROFILE_INSTALL_HINTS[provider])
        if not folder.exists():
            folder.mkdir(mode=0o700)
            created = True
    try:
        _pcli.launch_profile_terminal(provider, alias, variable, prefix, command, folder, cli)
    except (OSError, subprocess.SubprocessError):
        if created:
            try:
                folder.rmdir()
            except OSError:
                pass
        raise
    if detached and mode == "login":
        set_profile_linked(provider, alias, True)
    if mode == "use":
        return "Cuenta abierta en la terminal."
    if retrying:
        return "Reintentando el inicio de sesión en esta cuenta. Termínalo en la herramienta y pulsa Comprobar."
    return "Termina el inicio de sesión en la herramienta y pulsa Comprobar."
