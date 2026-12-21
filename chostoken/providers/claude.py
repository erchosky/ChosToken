"""Lector de registros, actividad, Llavero/credenciales, renovación y cuotas de Claude Code."""

from __future__ import annotations

import bisect
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import getpass
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

from chostoken import impact, pricing, profile as profile_mod, state, utils

# Cada cuenta de Claude Code vive en su propio perfil (carpeta CLAUDE_CONFIG_DIR):
#   ~/.claude  + ~/.claude.json         → perfil por defecto
#   ~/.claude-pro/ (con .claude.json)   → otro perfil, p. ej. tu cuenta Pro
# El panel encuentra todos los perfiles ~/.claude* y muestra una tarjeta por cuenta.


def claude_profiles() -> list[dict]:
    profiles = utils.inventory("Claude Code", utils.HOME, ("profiles", os.environ.get("CLAUDE_CONFIG_DIR")),
                               _claude_profiles, lambda p: str(p["dir"]))
    detached = state.unlinked_profiles()
    return [p for p in profiles if state.profile_linked("claude", p["dir"], detached)]


def _claude_profiles() -> list[dict]:
    """Perfiles de Claude Code: carpeta de registros y archivo de configuración."""
    profiles = [{"dir": utils.HOME / ".claude", "config": utils.HOME / ".claude.json"}]
    extra = list(utils.profile_candidates(utils.HOME, ".claude"))
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        extra.append(Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser())
    detached = state.unlinked_profiles()
    for folder in extra:
        if not utils.local_source(folder) or not state.profile_linked("claude", folder, detached):
            continue
        if folder.resolve() != (utils.HOME / ".claude").resolve() and utils.profile_has_sources(folder, (".claude.json", ".credentials.json", "projects")):
            if all(p["dir"].resolve() != folder.resolve() for p in profiles):
                profiles.append({"dir": folder, "config": folder / ".claude.json"})
    for prof in profiles:
        try:
            file = prof["config"]
            root = file.parent
            config = json.loads(file.read_text(encoding="utf-8")) if utils.local_source(file, root=root) else {}
        except (OSError, ValueError):
            config = {}
        account = config.get("oauthAccount") or {}
        prof["account"] = account.get("accountUuid")
        prof["email"] = account.get("emailAddress")
        prof["cache"] = config.get("cachedUsageUtilization") or {}
        prof["label"] = state.profile_label(prof["dir"], "claude")
        if prof["label"] and not prof["account"]:
            prof["account"] = state.profile_key(prof["dir"])
    return [p for p in profiles if utils.local_source(p["dir"]) or utils.local_source(p["config"])]


def parse_claude_file(path: str):
    malformed = False
    try:
        with open(path, "rb") as handle:
            seen = (utils.resume_log(handle, path) or {}).copy()
            for raw in handle:
                if b'"usage"' not in raw:
                    continue
                row = utils.json_object(raw)
                if row is None:
                    malformed = True
                    continue
                message = row.get("message")
                usage = message.get("usage") if isinstance(message, dict) else None
                if not isinstance(usage, dict):
                    continue
                moment = utils.parse_time(row.get("timestamp"))
                parts = utils.token_values(usage, ("input_tokens", "output_tokens",
                                                   "cache_creation_input_tokens", "cache_read_input_tokens"))
                if not moment or parts is None:
                    malformed = True
                    continue
                tokens = sum(parts.values())
                model = utils.safe_label(message.get("model")) or "claude"
                if model == "<synthetic>" or tokens <= 0:
                    continue
                message_id = utils.stable_event_id(message.get("id")) or utils.stable_event_id(row.get("uuid"))
                request_id = utils.stable_event_id(row.get("requestId"))
                if not message_id and not request_id:
                    message_id = f"{state.profile_key(path)}:{len(seen)}"
                key = (message_id, request_id)
                # Descarta copias parciales si ya se vio una más completa.
                if key in seen and seen[key][3] > tokens:
                    continue
                written = parts["cache_creation_input_tokens"]
                cache = usage.get("cache_creation")
                cache_parts = utils.token_values(cache, ("ephemeral_1h_input_tokens",)) if isinstance(cache, dict) else None
                hour = min(written, cache_parts["ephemeral_1h_input_tokens"]) if cache_parts else 0
                breakdown = (parts["input_tokens"], parts["output_tokens"], parts["cache_read_input_tokens"],
                             written - hour, hour)
                seen[key] = (utils.local_day(moment), utils.family_of(model, "anthropic"), model, tokens,
                             utils.safe_label(row.get("sessionId")) or "", utils.safe_label(row.get("cwd")) or "", breakdown,
                             int(moment.timestamp()))
            if malformed and not seen:
                return None
            utils.mark_log(handle, path, seen)
    except OSError:
        return None
    return seen


claude_files = utils.FileCache(parse_claude_file)


def parse_claude_activity(path: str):
    """Prompts, llamadas a herramientas, archivos editados, compactaciones y límites de una sesión de Claude Code.

    Clave de cada evento: (tipo, id) para no contar dos veces lo que se repite al reanudar una sesión."""
    key = path + "#actividad"
    try:
        with open(path, "rb") as handle:
            prior = utils.resume_log(handle, key)
            session, agent, events = (prior[0], prior[1], dict(prior[2])) if prior else ("", "", {})
            for raw in handle:
                if b'"tool_result"' in raw or not (b'"user"' in raw or b'"tool_use"' in raw
                                                   or b"compact_boundary" in raw or b'"rate_limit"' in raw):
                    continue
                row = utils.json_object(raw)
                if row is None:
                    continue
                moment = utils.parse_time(row.get("timestamp"))
                uid = utils.stable_event_id(row.get("uuid"))
                if not moment or not uid:
                    continue
                epoch = int(moment.timestamp())
                session = utils.safe_label(row.get("sessionId")) or session
                if row.get("isSidechain") and isinstance(row.get("agentId"), str):
                    agent = utils.safe_label(row["agentId"]) or agent
                kind = row.get("type")
                message = row.get("message") if isinstance(row.get("message"), dict) else {}
                if kind == "user":
                    if not (row.get("isSidechain") or row.get("isMeta") or row.get("isCompactSummary")) \
                            and utils.prompt_text(message.get("content")):
                        events[("p", uid)] = (epoch, None)
                elif kind == "system":
                    if row.get("subtype") == "compact_boundary":
                        events[("c", uid)] = (epoch, None)
                elif kind == "assistant":
                    if row.get("error") == "rate_limit":
                        events[("l", uid)] = (epoch, None)
                    for block in message.get("content") if isinstance(message.get("content"), list) else ():
                        if not isinstance(block, dict) or block.get("type") != "tool_use":
                            continue
                        name, tool_id = utils.safe_label(block.get("name")), utils.stable_event_id(block.get("id"))
                        if not name or not tool_id:
                            continue
                        label, server = utils.tool_label(name)
                        target = None
                        if name in utils.EDIT_TOOLS and isinstance(block.get("input"), dict):
                            values = block["input"]
                            target = utils.file_mark(values.get("file_path") or values.get("notebook_path"))
                        events[("t", tool_id)] = (epoch, (label, server, (target,) if target else ()))
            utils.mark_log(handle, key, (session, agent, events))
    except OSError:
        return None
    return session, agent, events


claude_activity_files = utils.FileCache(parse_claude_activity)


def parse_desktop_session(path: str) -> tuple | None:
    try:
        data = utils.json_object(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data is None:
        return None
    return tuple(utils.private_text(data[k]) for k in ("cliSessionId", "lastAssistantCliSessionId") if isinstance(data.get(k), str))


desktop_files = utils.FileCache(parse_desktop_session)


def desktop_sessions() -> dict[str, str]:
    """Sesión → cuenta, según la app de escritorio de Claude.

    La app guarda cada sesión en claude-code-sessions/<cuenta>/<organización>/,
    así que el historial se puede repartir entre cuentas."""
    if utils.SYSTEM == "Darwin":
        base = utils.HOME / "Library" / "Application Support" / "Claude"
    elif utils.SYSTEM == "Windows":
        base = Path(os.environ.get("APPDATA") or utils.HOME / "AppData" / "Roaming") / "Claude"
    else:
        base = utils.HOME / ".config" / "Claude"
    owners = {}
    # La lista de plugins de la cuenta comparte carpeta con las sesiones.
    folder = base / "claude-code-sessions"
    paths = []
    if utils.local_source(folder, root=base):
        for account, _ in utils.local_entries(folder, directories=True):
            for org, _ in utils.local_entries(account.path, directories=True):
                for entry, stamp in utils.local_entries(org.path, endings=(".json",)):
                    if entry.name == "account-plugins-sent.json":
                        continue
                    paths.append(entry.path)
                    for session in desktop_files.get(entry.path, stamp) or ():
                        owners[session] = account.name
    desktop_files.has_failures(paths)
    return owners


_claude_memo = utils.LastResult()
_timeline: dict | None = None


def account_timeline(profiles: list) -> dict:
    """Qué cuenta tenía abierta cada perfil de Claude Code y desde cuándo.

    Si alguien cierra sesión y entra con otra cuenta en la misma carpeta (p. ej. dos cuentas Pro),
    sus registros no dicen de qué cuenta son: se reparten según esta línea temporal. Solo guarda
    ids de cuenta, nunca correos."""
    global _timeline
    if _timeline is None:
        saved = state.load_state().get("claudeTimeline")
        _timeline = {k: [[int(t), a] for t, a in v if isinstance(a, str)]
                     for k, v in (saved.items() if isinstance(saved, dict) else ()) if isinstance(v, list)}
    changed, now = False, int(time.time())
    for prof in profiles:
        account = prof.get("account")
        if not account or account.startswith("local-"):
            continue  # sin sesión o sin id real de cuenta: no hay nada que anotar
        entries = _timeline.setdefault(state.profile_key(prof["dir"]), [])
        if not entries or entries[-1][1] != account:
            entries.append([now, account])
            del entries[:-100]
            changed = True
    if changed:
        state.save_state("claudeTimeline", _timeline)
    return _timeline


def timeline_owner(entries: list, moment: int):
    """Cuenta abierta en ese momento. Lo anterior a la primera anotación, a la primera cuenta vista."""
    if len(entries) == 1 or moment < entries[0][0]:
        return entries[0][1]
    index = bisect.bisect_right([t for t, _ in entries], moment) - 1
    return entries[index][1]


def claude_records(profiles: list) -> tuple[list, list]:
    """Solo agrupa de nuevo si cambian sesiones, cuentas, precios o fecha."""
    files = [(prof, utils.tree_files(prof["dir"] / "projects", source="Claude Code")) for prof in profiles]
    owners = desktop_sessions()
    for prof in profiles:
        if prof["account"] and prof["email"]:
            state.ACCOUNT_NAMES.setdefault(prof["account"], prof["email"])
    timeline = account_timeline(profiles)
    custom_aliases = state.tile_aliases()
    key = ([(p["account"], p["label"], paths) for p, paths in files],
           owners, state.ACCOUNT_NAMES.copy(), state.account_aliases(), custom_aliases,
           json.dumps(timeline, sort_keys=True))
    result = _claude_memo.get(key, lambda: claude_records_uncached(files, owners, timeline))
    if claude_files.has_failures(path for _, paths in files for path, _ in paths):
        _claude_memo.key = None
    return result


def claude_records_uncached(files: list, owners: dict, timeline: dict | None = None) -> tuple[list, list]:
    """Registros locales y el resumen histórico por cuenta de Claude."""
    merged: dict = {}
    raw_activity = []
    for prof, paths in files:
        default_owner = prof["account"] if prof["label"] else None
        entries = (timeline or {}).get(state.profile_key(prof["dir"]))
        for path, stamp in paths:
            parts = Path(path).parts
            path_owner = next((owners[part] for part in parts if part in owners), None) or owners.get(Path(path).stem)
            # Los subagentes de Claude Code se guardan en <sesión>/subagents/agent-<id>.jsonl
            agent = Path(path).stem if "subagents" in parts else ""
            activity = claude_activity_files.get(path, stamp)
            if activity:
                act_session, act_agent, act_events = activity
                for (kind, uid), (epoch, extra) in act_events.items():
                    owner = (owners.get(act_session) or path_owner
                             or (timeline_owner(entries, epoch) if entries else None) or default_owner)
                    raw_activity.append((owner, kind, epoch, extra, uid, bool(agent or act_agent)))
            for key, row in (claude_files.get(path, stamp) or {}).items():
                day, family, model, tokens, session, cwd, breakdown = row[:7]
                owner = (owners.get(session) or path_owner
                         or (timeline_owner(entries, row[7]) if entries and len(row) > 7 else None) or default_owner)
                previous = merged.get(key)
                if previous and (previous[3], previous[4] is not None) > (tokens, owner is not None):
                    continue
                merged[key] = (day, family, model, tokens, owner, cwd, breakdown,
                               row[7] if len(row) > 7 else None,
                               profile_mod.activity_session(f"claude:{session or path}:{agent}"), bool(agent))
    today = dt.datetime.now().strftime("%Y-%m-%d")
    cutoff = utils.period_start()
    named = {value[4] for value in merged.values() if value[4]}
    several = len(named) > 1
    custom_aliases = state.tile_aliases()
    records, accounts, labels, custom_owners = [], {}, {}, set()

    def resolve_label(owner):
        if owner in labels:
            return labels[owner]
        custom = custom_aliases.get(state.tile_key("claude", owner)) if owner else None
        if custom:
            custom_owners.add(owner)
            labels[owner] = state.strip_service_prefix(custom, "Claude")
        else:
            labels[owner] = state.profile_name(next((p for p, _ in files if p["account"] == owner), None),
                                               state.ACCOUNT_NAMES.get(owner or ""), owner)
        return labels[owner]

    for day, family, model, tokens, owner, cwd, breakdown, moment, session_key, subagent in merged.values():
        name = resolve_label(owner)
        tool = f"Claude · {name}" if several or not owner or owner in custom_owners else "Claude Code"
        cost = pricing.cost_of(model, breakdown)
        imp = impact.impact_of(family, model, breakdown, tokens)
        records.append((day, family, tool, model, tokens, cwd, cost, imp,
                        profile_mod.activity_meta(moment, session_key, breakdown, subagent)))
        entry = accounts.setdefault(owner or "", {"account": owner, "name": name,
                                                  "today": 0, "days30": 0, "total": 0,
                                                  "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
                                                  "first": day, "last": day, "models": {}})
        utils.add_cost(entry, day, cutoff, today, cost, tokens)
        entry["total"] += tokens
        entry["first"], entry["last"] = min(entry["first"], day), max(entry["last"], day)
        entry["models"][model] = entry["models"].get(model, 0) + tokens
        if day >= cutoff:
            entry["days30"] += tokens
        if day == today:
            entry["today"] += tokens
    for owner in {item[0] for item in raw_activity}:
        resolve_label(owner)
    utils._activity["claude"] = [
        (f"Claude · {labels[owner]}" if several or not owner or owner in custom_owners else "Claude Code", *rest)
        for owner, *rest in raw_activity
    ]
    summary = []
    for entry in sorted(accounts.values(), key=lambda e: (e["account"] is None, -e["total"])):
        top = sorted(entry["models"].items(), key=lambda kv: -kv[1])[:3]
        summary.append(dict(utils.finalize_cost(entry), models=[{"model": m, "tokens": t} for m, t in top]))
    return records, summary


# ---------------------------------------------------------------- Llavero, credenciales y renovación

_services_cache = {"at": 0.0, "names": []}


def keychain_services() -> list[str]:
    if _services_cache["names"] and time.monotonic() - _services_cache["at"] < 1800:
        return _services_cache["names"]
    names = discover_services()
    _services_cache.update(at=time.monotonic(), names=names)
    return names


def discover_services() -> list[str]:
    """Entradas del Llavero de Claude Code (una por perfil). Solo nombres, sin secretos."""
    try:
        dump = subprocess.run(["security", "dump-keychain"], capture_output=True,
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
    raws = []
    if utils.SYSTEM == "Darwin":
        detached = any(key.startswith("claude/") for key in state.unlinked_profiles())
        # Un servicio secundario no identifica de forma fiable la carpeta que lo creó.
        services = [service for service in keychain_services()
                    if not detached or service == "Claude Code-credentials" or keychain_profile(service, profiles)]
        for service in services:
            raw = keychain_item(service)[1] or ""
            if raw:
                prof = keychain_profile(service, profiles)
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
    sessions, seen = [], set()
    for raw, source, owner, store in raws:
        try:
            oauth = json.loads(raw).get("claudeAiOauth") or {}
        except (ValueError, AttributeError):
            continue
        account = oauth.get("accountUuid") or owner or state.profile_key(source)
        if not oauth.get("accessToken") or account in seen:
            continue
        seen.add(account)
        sessions.append({"token": oauth["accessToken"], "expires": oauth.get("expiresAt"),
                         "account": account, "plan": oauth.get("subscriptionType"),
                         "tier": oauth.get("rateLimitTier") if isinstance(oauth.get("rateLimitTier"), str) else None,
                         "refresh": oauth.get("refreshToken"), "store": store})
    return sessions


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
    for owner in ([account] if account else [getpass.getuser(), None]):
        query = ["security", "find-generic-password", "-s", service] + (["-a", owner] if owner else [])
        try:
            found = subprocess.run(query, capture_output=True, text=True, timeout=5)
            if not isinstance(found.stdout, str) or not found.stdout.strip():
                continue  # «security» no encontró ese ítem
            secret = subprocess.run(query + ["-w"], capture_output=True, text=True, timeout=5).stdout.strip()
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
    if not keychain_writable(service, account, 0):
        return False
    command = f'add-generic-password -U -a "{account}" -s "{service}" -X "{content.encode().hex()}"\n'
    if len(command) > utils.KEYCHAIN_LINE_LIMIT:
        return False
    try:
        subprocess.run(["security", "-i"], input=command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return keychain_item(service, account)[1] == content  # se relee: más fiable que el código de salida de «security -i»


def read_claude_store(store) -> tuple[str | None, dict | None]:
    kind, where = store
    if kind == "keychain":
        account, raw = keychain_item(where)
    else:
        try:
            account, raw = None, Path(where).read_text(encoding="utf-8")
        except OSError:
            return None, None
    try:
        data = json.loads(raw or "")
    except ValueError:
        return account, None
    return account, data if isinstance(data, dict) else None


def claude_store_writable(store, account, data: dict) -> bool:
    if store[0] == "keychain":
        return keychain_writable(store[1], account, len(json.dumps(data, separators=(",", ":"))))
    path = Path(store[1])
    return os.access(path, os.W_OK) and os.access(path.parent, os.W_OK)


def write_claude_store(store, account, data: dict) -> bool:
    content = json.dumps(data, separators=(",", ":"))
    if store[0] == "keychain":
        return keychain_save(store[1], account, content)
    return utils.write_secret_file(Path(store[1]), content)


def renew_claude(session: dict) -> bool:
    """Renueva una sesión caducada de Claude y la guarda donde la guarda Claude Code."""
    store = session.get("store")
    if not store:
        return False
    key = "claude:" + ":".join(store)
    with utils._renew_lock:
        account, data = read_claude_store(store)
        oauth = (data or {}).get("claudeAiOauth")
        if not isinstance(oauth, dict) or not oauth.get("accessToken"):
            return False
        if (oauth.get("expiresAt") or 0) / 1000 > time.time() + 60:
            # Claude Code ya la renovó: se usa la suya.
            session.update(token=oauth["accessToken"], expires=oauth["expiresAt"], refresh=oauth.get("refreshToken"))
            return True
        used = oauth.get("refreshToken")
        if not utils.renew_allowed(key, used):
            return False
        if utils.official_cli_running("claude"):
            return False  # la CLI abierta la renovará: se muestra la última lectura buena mientras tanto
        if not claude_store_writable(store, account, data):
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
        latest_account, latest = read_claude_store(store)
        current = latest.get("claudeAiOauth") if isinstance(latest, dict) else None
        if isinstance(current, dict) and current.get("refreshToken") not in (None, used):
            if current.get("accessToken") and (current.get("expiresAt") or 0) / 1000 > time.time() + 60:
                session.update(token=current["accessToken"], expires=current["expiresAt"],
                               refresh=current["refreshToken"])
            else:
                session.update(token=access, expires=fresh["expiresAt"])
            return True
        # Si no se pudo releer, se guarda sobre lo leído al principio: perderla dejaría a Claude Code sin sesión.
        target = dict(latest if isinstance(current, dict) else data, claudeAiOauth=fresh)
        if not write_claude_store(store, latest_account or account, target):
            print("[ChosToken] No se pudo guardar la sesión renovada de Claude: abre Claude Code con esa cuenta.",
                  file=sys.stderr)
        session.update(token=access, expires=fresh["expiresAt"], refresh=fresh["refreshToken"])
        return True


# ---------------------------------------------------------------- límites de Claude

def claude_windows(body: dict) -> list:
    windows = []
    for key, label, seconds in (("five_hour", "5 hours", 18000), ("seven_day", "weekly", 604800)):
        part = body.get(key)
        if isinstance(part, dict) and part.get("utilization") is not None:
            # «utilization_precise» puede venir como null: entonces vale la normal.
            used = part.get("utilization_precise")
            if not isinstance(used, (int, float)) or isinstance(used, bool):
                used = part["utilization"]
            if not isinstance(used, (int, float)) or isinstance(used, bool):
                continue
            windows.append(utils.window(label, seconds, used, part.get("resets_at")))
    return windows


def claude_cached_copy(prof: dict | None) -> dict | None:
    """Copia que guarda Claude Code en su .claude.json (idea de TokenTracker).

    No gasta consultas. Solo vale si es de esa cuenta y sus ventanas siguen vigentes."""
    if not prof:
        return None
    cached = prof["cache"]
    if not cached.get("utilization") or not prof["account"] or cached.get("accountUuid") != prof["account"]:
        return None
    fetched = (cached.get("fetchedAtMs") or 0) / 1000
    windows = claude_windows(cached["utilization"])
    now = time.time()
    for w in windows:
        reset = utils.parse_time(w["resetsAt"])
        if reset and reset.timestamp() < now:
            return None  # una ventana ya se reinició: la copia está desfasada
    if not windows or now - fetched > 6 * 3600:
        return None
    return {"windows": windows, "cachedAt": utils.iso(utils.parse_time(fetched))}


def fetch_claude_usage(token: str) -> tuple[list | None, str | None]:
    request = urllib.request.Request(
        "https://api.anthropic.com/api/oauth/usage",
        headers={"Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20",
                 "User-Agent": utils.USER_AGENT, "Accept": "application/json"})
    try:
        with utils.open_provider_request(request) as response:
            body = utils.json_object(response.read())
        if body is None:
            return None, "Respuesta inesperada"
        return claude_windows(body), None
    except urllib.error.HTTPError as error:
        # El cuerpo de un error puede no ser JSON o traer "error" como texto: nunca debe
        # hacer desaparecer la tarjeta de la cuenta.
        try:
            detail = json.loads(error.read().decode("utf-8"))
        except (ValueError, OSError):
            detail = {}
        detail = detail.get("error") if isinstance(detail, dict) else None
        details = detail.get("details") if isinstance(detail, dict) else None
        code = str((details.get("error_code") if isinstance(details, dict) else None) or "")
        if error.code == 401:
            return None, "Sesión caducada: abre Claude Code"
        if "oauth_not_allowed" in code:
            return None, "Tu cuenta no permite consultar límites"
        if error.code == 429:
            return None, "429"
        return None, f"HTTP {error.code}"
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None, "Sin conexión"


_claude_cache: dict[str, tuple[float, dict]] = {}
_profile_info: dict = {}


def claude_profile_info(token: str) -> dict:
    """Email y tipo de plan de una sesión (solo lectura)."""
    request = urllib.request.Request(
        "https://api.anthropic.com/api/oauth/profile",
        headers={"Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20",
                 "User-Agent": utils.USER_AGENT, "Accept": "application/json"})
    try:
        with utils.open_provider_request(request) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    account, org = data.get("account") or {}, data.get("organization") or {}
    if not isinstance(account, dict) or not isinstance(org, dict):
        return {}
    return {"uuid": account.get("uuid") or account.get("id"),
            "email": account.get("email") or account.get("email_address"),
            "orgType": org.get("organization_type"), "status": org.get("subscription_status")}


PLAN_NAMES = {"pro": "Pro", "max": "Max", "team": "Team", "enterprise": "Enterprise", "free": "Free"}
_claude_tiles = {"at": 0.0, "key": None, "value": None}


def claude_limits(profiles: list, force: bool) -> list[dict]:
    if force:
        _services_cache["at"] = -1800
    # Mientras la cuota esté en caché, tampoco hace falta volver a consultar el Llavero.
    key = ([(p["dir"], p["account"], p["email"], utils.file_stamp(p["dir"] / ".credentials.json"))
            for p in profiles], state.account_aliases())
    if _claude_tiles["key"] != key:
        _services_cache["at"] = -1800
    # Con alguna tarjeta en error se vuelve a mirar antes: la sesión puede renovarse en Claude Code.
    ttl = 30 if any(t.get("status") == "error" for t in _claude_tiles["value"] or []) else 180
    if not force and _claude_tiles["key"] == key and time.monotonic() - _claude_tiles["at"] < ttl:
        return _claude_tiles["value"]
    result = claude_limits_uncached(profiles, force)
    _claude_tiles.update(at=time.monotonic(), key=key, value=result)
    return result


def claude_account_reference(account):
    if re.fullmatch(r"h1:[0-9a-f]{64}", account):
        return account
    return "h1:" + hashlib.sha256(account.encode()).hexdigest()


def claude_limits_uncached(profiles: list, force: bool) -> list[dict]:
    current_state = state.load_state()
    sessions = claude_credentials(profiles)
    if not sessions:
        return [{"name": "Claude", "status": "error", "windows": [], "error": "Inicia sesión en Claude Code"}]
    saved_free = {key for key in current_state.get("freeAccounts") or [] if isinstance(key, str)}
    free = {claude_account_reference(key) for key in saved_free}

    def query(session):
        key = session["account"]
        expired = isinstance(session["expires"], (int, float)) and session["expires"] / 1000 < time.time()
        if expired and utils.safe("renovar sesión de Claude", False, renew_claude, session):
            expired = isinstance(session["expires"], (int, float)) and session["expires"] / 1000 < time.time()
        # Un mismo servicio del Llavero puede cambiar de cuenta sin cambiar de nombre.
        identity = (key, hashlib.sha256(str(session["token"]).encode()).digest())
        timestamp, info = _profile_info.get(identity, (0, {}))
        if not info:
            # Con el token caducado no se puede preguntar quién es: se usa lo último que se supo
            # de esa misma sesión, así la tarjeta conserva su nombre en vez de duplicarse.
            info = next((value for previous, (_, value) in list(_profile_info.items())
                         if previous[0] == key), {})
        if not expired and (not timestamp or time.monotonic() - timestamp > 3600):
            fresh = claude_profile_info(session["token"])
            if fresh:
                info = fresh
                for previous in list(_profile_info):
                    if previous[0] == key and previous != identity:
                        _profile_info.pop(previous, None)
                _profile_info[identity] = (time.monotonic(), fresh)
        account = info.get("uuid") or key
        prof = next((p for p in profiles if p["account"] in (account, key)
                     or (info.get("email") and p["email"] == info["email"])), None)
        if prof and prof["account"]:
            account = prof["account"]
        email = info.get("email") or (prof or {}).get("email") or state.ACCOUNT_NAMES.get(account)
        if email:
            state.ACCOUNT_NAMES[account] = email
        name = "Claude · " + state.profile_name(prof, email, account)
        # Sin respuesta del perfil, el plan de la propia sesión manda sobre la marca guardada:
        # una cuenta que pasa de gratis a Pro no debe quedarse en «Plan gratis».
        session_plan = str(session.get("plan") or "").lower()
        if info.get("orgType"):
            is_free = info["orgType"] == "claude_free"
        elif session_plan:
            is_free = session_plan == "free"
        else:
            is_free = claude_account_reference(account) in free
        if is_free:
            return account, True, {"name": name, "key": state.tile_key("claude", account), "status": "paused",
                                   "windows": [], "plan": "Free",
                                   "error": "El plan gratuito no incluye cuotas de Claude Code."}
        hit = _claude_cache.get(account)
        # Solo se reutiliza una lectura buena y con el mismo token: un error («Sesión caducada», sin red)
        # no debe seguir saliendo cuando la sesión ya se ha renovado.
        if (not expired and hit and time.time() - hit[0] < (60 if force else 180)
                and hit[1].get("status") == "ok" and hit[2] == utils.secret_mark(session["token"])):
            return account, False, dict(hit[1], name=name)
        plan = session.get("plan") or ""
        plan = PLAN_NAMES.get(plan.lower(), plan.title()) if isinstance(plan, str) else ""
        tier = (session.get("tier") or "").lower()
        if plan == "Max":  # el nivel dice si es Max 5x o Max 20x
            plan += " 20x" if "20x" in tier else " 5x" if "5x" in tier else ""
        tile = {"name": name, "key": state.tile_key("claude", account), "status": "ok", "windows": [],
                "plan": plan or None}
        if expired:
            windows, message = None, "Sesión caducada. Abre Claude Code con este perfil."
        else:
            windows, message = fetch_claude_usage(session["token"])
        if windows is not None:
            tile["windows"] = windows
        else:
            copy = claude_cached_copy(prof)
            if copy:
                tile.update(copy)
            else:
                tile.update(status="error", error="Demasiadas consultas, reintento en breve"
                            if message == "429" else message)
        _claude_cache[account] = (time.time(), tile, utils.secret_mark(session["token"]))
        return account, False, tile

    tiles = {}
    with ThreadPoolExecutor(max_workers=min(len(sessions), 6)) as pool:
        for result in pool.map(lambda x: utils.safe("cuenta de Claude", None, query, x), sessions):
            if not result:
                continue
            account, is_free, tile = result
            if is_free:
                free.add(claude_account_reference(account))
            else:
                free.discard(claude_account_reference(account))
            if account not in tiles or tile["status"] == "ok":
                tiles[account] = tile
    if saved_free != free:
        state.save_state("freeAccounts", sorted(free))
    state.disambiguate(tiles)
    return list(tiles.values())
