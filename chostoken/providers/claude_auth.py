"""Llavero macOS, credenciales locales y renovación OAuth para Claude Code."""

from __future__ import annotations

import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from chostoken import state, utils

_services_cache = {"at": 0.0, "names": []}


def _claude():
    from chostoken.providers import claude
    return claude


def keychain_services() -> list[str]:
    c = _claude()
    if c._services_cache["names"] and time.monotonic() - c._services_cache["at"] < 1800:
        return c._services_cache["names"]
    names = c.discover_services()
    c._services_cache.update(at=time.monotonic(), names=names)
    return names


def discover_services() -> list[str]:
    """Entradas del Llavero de Claude Code (una por perfil). Solo nombres, sin secretos."""
    try:
        dump = _claude().subprocess.run(["security", "dump-keychain"], capture_output=True,
                                        text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ["Claude Code-credentials"]
    names = set(re.findall(r'"svce"<blob>="(Claude Code-credentials[^"]*)"', dump))
    return sorted(names) or ["Claude Code-credentials"]


def keychain_profile(service: str, profiles: list) -> dict | None:
    """Perfil al que pertenece una entrada del Llavero, sin red y aunque la sesión haya caducado.

    Claude Code llama «Claude Code-credentials» a la del perfil por defecto y añade
    «-<8 primeros hex del SHA-256 de la carpeta>» a la de cada CLAUDE_CONFIG_DIR."""
    suffix = service[len("Claude Code-credentials"):].lstrip("-")
    for prof in profiles:
        folder = str(prof["dir"])
        if suffix and hashlib.sha256(folder.encode()).hexdigest()[:8] == suffix.lower():
            return prof
        if not suffix and Path(folder) == utils.HOME / ".claude":
            return prof
    return None


def claude_credentials(profiles: list) -> list[dict]:
    """Sesiones guardadas por Claude Code (Llavero en Mac, archivo en Windows/Linux).

    Solo se leen aquí. Si una ya caducó, renew_claude() la renueva y la guarda en el mismo sitio."""
    c = _claude()
    raws = []
    if utils.SYSTEM == "Darwin":
        detached = any(key.startswith("claude/") for key in state.unlinked_profiles())
        # Un servicio secundario no identifica de forma fiable la carpeta que lo creó.
        services = [service for service in c.keychain_services()
                    if not detached or service == "Claude Code-credentials" or c.keychain_profile(service, profiles)]
        for service in services:
            raw = c.keychain_item(service)[1] or ""
            if raw:
                prof = c.keychain_profile(service, profiles)
                owner = prof["account"] if prof and prof.get("account") else None
                raws.append((raw, service, owner, ("keychain", service)))
    for prof in profiles:
        file = prof["dir"] / ".credentials.json"
        if utils.local_source(file, root=prof["dir"]):
            try:
                raws.append((file.read_text(encoding="utf-8", errors="replace"), str(file), prof["account"],
                             ("file", str(file))))
            except OSError:
                continue
    sessions: dict[str, dict] = {}
    for raw, source, owner, store in raws:
        try:
            parsed_raw = json.loads(raw)
            oauth = parsed_raw.get("claudeAiOauth") if isinstance(parsed_raw, dict) else None
        except (ValueError, AttributeError):
            continue
        if not isinstance(oauth, dict):
            continue
        uuid = oauth.get("accountUuid")
        account = (uuid if isinstance(uuid, str) else None) or owner or state.profile_key(source)
        if not oauth.get("accessToken"):
            continue
        previous = sessions.get(account)
        # La misma cuenta en dos perfiles: gana la primera salvo que haya caducado y la otra siga vigente.
        if previous and (_still_valid({"expiresAt": previous["expires"]}) or not _still_valid(oauth)):
            continue
        sessions[account] = {"token": oauth["accessToken"], "expires": oauth.get("expiresAt"),
                             "account": account, "plan": oauth.get("subscriptionType"),
                             "tier": oauth.get("rateLimitTier") if isinstance(oauth.get("rateLimitTier"), str) else None,
                             "refresh": oauth.get("refreshToken"), "store": store}
    return list(sessions.values())


def keychain_account(attributes: str) -> str | None:
    """«"acct"<blob>="ana"», o en hexadecimal si lleva tildes: «"acct"<blob>=0x4A6F73C3A9  "Jos\\303\\251"»."""
    match = re.search(r'"acct"<blob>=(?:0x([0-9A-Fa-f]+)|"([^"\n]*)")', attributes)
    if not match:
        return None
    if match.group(1):
        try:
            return bytes.fromhex(match.group(1)).decode("utf-8")
        except ValueError:
            return None
    return match.group(2)


def keychain_item(service: str, account: str | None = None) -> tuple[str | None, str | None]:
    """Cuenta del ítem del Llavero y su contenido.

    Si hay varios ítems con el mismo servicio, «security» devuelve el primero que encuentra. Por eso se pide
    primero el de la cuenta indicada o, si no se indica, el de la cuenta del sistema, que es la que usa Claude
    Code al guardar; solo si no existe se acepta cualquiera."""
    c = _claude()
    for owner in ([account] if account else [getpass.getuser(), None]):
        query = ["security", "find-generic-password", "-s", service] + (["-a", owner] if owner else [])
        try:
            found = c.subprocess.run(query, capture_output=True, text=True, timeout=5)
            if not isinstance(found.stdout, str) or not found.stdout.strip():
                continue  # «security» no encontró ese ítem
            secret = c.subprocess.run(query + ["-w"], capture_output=True, text=True, timeout=5).stdout.strip()
            # macOS «security -w» devuelve hexadecimal si el secreto contiene UTF-8 no ASCII o saltos de línea.
            if secret and not secret.startswith("{") and len(secret) % 2 == 0 and re.fullmatch(r"[0-9a-fA-F]+", secret):
                try:
                    decoded = bytes.fromhex(secret).decode("utf-8")
                    if decoded.lstrip().startswith("{"):
                        secret = decoded
                except ValueError:
                    pass
        except (OSError, subprocess.SubprocessError):
            return None, None
        return keychain_account(found.stdout), (secret or None)
    return None, None


def keychain_writable(service: str, account: str | None, content_size: int) -> bool:
    """Si se podría guardar la sesión renovada. Se comprueba ANTES de renovarla: una sesión renovada
    que no se puede guardar deja a Claude Code con un refresh ya gastado, o sea, sin sesión."""
    if not account or any(c in account + service for c in '"\\\r\n'):
        return False
    # El contenido renovado ocupa algo más (tokens nuevos) y va en hexadecimal: el doble.
    return len(f'add-generic-password -U -a "{account}" -s "{service}" -X ""') + (content_size + 600) * 2 \
        <= utils.KEYCHAIN_LINE_LIMIT


def keychain_save(service: str, account: str, content: str) -> bool:
    """Igual que Claude Code: «security -i» por la entrada estándar, nunca en los argumentos."""
    c = _claude()
    if not c.keychain_writable(service, account, 0):
        return False
    command = f'add-generic-password -U -a "{account}" -s "{service}" -X "{content.encode().hex()}"\n'
    if len(command) > utils.KEYCHAIN_LINE_LIMIT:
        return False
    try:
        c.subprocess.run(["security", "-i"], input=command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return c.keychain_item(service, account)[1] == content  # se relee: más fiable que el código de salida de «security -i»


def read_claude_store(store) -> tuple[str | None, dict | None]:
    kind, where = store
    if kind == "keychain":
        account, raw = _claude().keychain_item(where)
    else:
        try:
            account, raw = None, Path(where).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return None, None
    try:
        data = json.loads(raw or "")
    except ValueError:
        return account, None
    return account, data if isinstance(data, dict) else None


def claude_store_writable(store, account, data: dict) -> bool:
    if store[0] == "keychain":
        return _claude().keychain_writable(store[1], account, len(json.dumps(data, separators=(",", ":"))))
    path = Path(store[1])
    return os.access(path, os.W_OK) and os.access(path.parent, os.W_OK)


def write_claude_store(store, account, data: dict) -> bool:
    content = json.dumps(data, separators=(",", ":"))
    if store[0] == "keychain":
        return _claude().keychain_save(store[1], account, content)
    return utils.write_secret_file(Path(store[1]), content)


def _still_valid(oauth: dict) -> bool:
    expires = oauth.get("expiresAt")  # en texto o ausente cuenta como caducada, sin fallar
    return isinstance(expires, (int, float)) and expires / 1000 > time.time() + 60


def renew_claude(session: dict) -> bool:
    """Renueva una sesión caducada de Claude y la guarda donde la guarda Claude Code."""
    c = _claude()
    store = session.get("store")
    if not store:
        return False
    key = "claude:" + ":".join(store)
    with utils._renew_lock:
        account, data = c.read_claude_store(store)
        oauth = (data or {}).get("claudeAiOauth")
        if not isinstance(oauth, dict) or not oauth.get("accessToken"):
            return False
        if _still_valid(oauth):
            # Claude Code ya la renovó: se usa la suya.
            session.update(token=oauth["accessToken"], expires=oauth["expiresAt"], refresh=oauth.get("refreshToken"))
            return True
        used = oauth.get("refreshToken")
        if not utils.renew_allowed(key, used):
            return False
        if utils.official_cli_running("claude"):
            return False  # la CLI abierta la renovará: se muestra la última lectura buena mientras tanto
        if not c.claude_store_writable(store, account, data):
            return False  # mejor no renovarla que dejar a Claude Code con un refresh gastado y sin sesión
        utils.mark_renewal(key)
        status, reply = utils.oauth_refresh(utils.CLAUDE_OAUTH[0], {"grant_type": "refresh_token", "refresh_token": used,
                                                                    "client_id": utils.CLAUDE_OAUTH[1]})
        if status in (400, 401, 403):
            utils.mark_renewal(key, utils.secret_mark(used))
            return False
        access = reply.get("access_token")
        if status != 200 or not isinstance(access, str) or not access:
            return False
        fresh = dict(oauth, accessToken=access, refreshToken=reply.get("refresh_token") or used,
                     expiresAt=int((time.time() + utils.seconds_or(reply.get("expires_in"), 3600)) * 1000))
        if isinstance(reply.get("scope"), str) and reply["scope"].strip():
            fresh["scopes"] = reply["scope"].split()
        # Justo antes de guardar se relee: si Claude Code la cambió entretanto, manda la suya.
        latest_account, latest = c.read_claude_store(store)
        current = latest.get("claudeAiOauth") if isinstance(latest, dict) else None
        if isinstance(current, dict) and current.get("refreshToken") not in (None, used):
            if current.get("accessToken") and _still_valid(current):
                session.update(token=current["accessToken"], expires=current["expiresAt"],
                               refresh=current["refreshToken"])
            else:
                session.update(token=access, expires=fresh["expiresAt"])
            return True
        # Si no se pudo releer, se guarda sobre lo leído al principio: perderla dejaría a Claude Code sin sesión.
        target = dict(latest if isinstance(current, dict) else data, claudeAiOauth=fresh)
        if not c.write_claude_store(store, latest_account or account, target):
            print("[ChosToken] No se pudo guardar la sesión renovada de Claude: abre Claude Code con esa cuenta.",
                  file=sys.stderr)
        session.update(token=access, expires=fresh["expiresAt"], refresh=fresh["refreshToken"])
        return True
