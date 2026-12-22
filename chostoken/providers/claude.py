"""Lector de registros, actividad, Llavero/credenciales, renovación y cuotas de Claude Code."""

from __future__ import annotations

import bisect
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess  # noqa: F401 — claude_auth lo usa desde aquí para que las pruebas puedan sustituirlo
import threading
import time
import urllib.error
import urllib.request

from chostoken import history, impact, pricing, profile as profile_mod, profiles_cli, quota, state, utils
from chostoken.providers.claude_auth import (  # noqa: F401
    _services_cache,
    claude_credentials,
    claude_store_writable,
    discover_services,
    keychain_account,
    keychain_item,
    keychain_profile,
    keychain_save,
    keychain_services,
    keychain_writable,
    read_claude_store,
    renew_claude,
    write_claude_store,
)

# Cada cuenta de Claude Code vive en su propio perfil (carpeta CLAUDE_CONFIG_DIR):
#   ~/.claude  + ~/.claude.json         → perfil por defecto
#   ~/.claude-pro/ (con .claude.json)   → otro perfil, p. ej. tu cuenta Pro
# El panel encuentra todos los perfiles ~/.claude* y muestra una tarjeta por cuenta.

_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
_STOP_TOOL_USE = b'"stop_reason":"tool_use"'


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
        # Un .claude.json a medio escribir o editado («[]», «null») hacía desaparecer todos los datos de Claude.
        config = config if isinstance(config, dict) else {}
        account, cache = config.get("oauthAccount"), config.get("cachedUsageUtilization")
        account = account if isinstance(account, dict) else {}
        for field, source in (("account", "accountUuid"), ("email", "emailAddress")):
            value = account.get(source)
            prof[field] = value if isinstance(value, str) and value else None
        prof["cache"] = cache if isinstance(cache, dict) else {}
        prof["label"] = state.profile_label(prof["dir"], "claude")
        if prof["label"] and not prof["account"]:
            prof["account"] = state.profile_key(prof["dir"])
    return [p for p in profiles if utils.local_source(p["dir"]) or utils.local_source(p["config"])]


def tool_use_block(raw: bytes) -> bool:
    """¿Puede la línea traer un bloque tool_use? Claude Code escribe una línea por bloque y todas
    repiten `"stop_reason":"tool_use"`: si esa es la única aparición, no hay herramienta que leer
    (cerca de un tercio de las líneas de asistente). Cualquier otra forma se descodifica."""
    if b'"tool_use"' not in raw:  # la mayoría de líneas: una búsqueda que se detiene antes que contar
        return False
    return raw.count(b'"tool_use"') > raw.count(_STOP_TOOL_USE)


def tool_result_line(raw: bytes) -> bool:
    """¿Es la respuesta de una herramienta? Son la mitad de los bytes de los registros y nunca traen
    consumo ni actividad: se descartan mirando solo el principio, sin recorrer la salida entera.

    Dentro de un texto JSON las comillas van escapadas, así que estas marcas solo aparecen como campos. En
    una fila de asistente el primer «type» es el del mensaje («message»), nunca «user»."""
    first = raw.find(b'"type":"', 0, 4096)
    return (first >= 0 and raw.startswith(b'"type":"user"', first)
            and raw.find(b'"type":"tool_result"', first, first + 1024) >= 0)


def _ingest_claude_usage(row: dict, message: dict | None, moment, epoch: int, path: str, seen: dict) -> bool:
    """Extrae el registro de tokens de una fila. Devuelve False si el uso está malformado."""
    usage = message.get("usage") if isinstance(message, dict) else None
    if not isinstance(usage, dict):
        return True
    parts = utils.token_values(usage, _USAGE_KEYS)
    if not moment or parts is None:
        return False
    tokens = parts["input_tokens"] + parts["output_tokens"] + parts["cache_creation_input_tokens"] + parts["cache_read_input_tokens"]
    model = utils.safe_label(message.get("model")) or "claude"
    if model == "<synthetic>" or tokens <= 0:
        return True
    message_id = utils.stable_event_id(message.get("id")) or utils.stable_event_id(row.get("uuid"))
    request_id = utils.stable_event_id(row.get("requestId"))
    if not message_id and not request_id:
        message_id = f"{state.profile_key(path)}:{len(seen)}"
    key = (message_id, request_id)
    if key in seen and seen[key][3] > tokens:
        return True
    written = parts["cache_creation_input_tokens"]
    cache = usage.get("cache_creation")
    cache_parts = utils.token_values(cache, ("ephemeral_1h_input_tokens",)) if isinstance(cache, dict) else None
    hour = min(written, cache_parts["ephemeral_1h_input_tokens"]) if cache_parts else 0
    breakdown = (parts["input_tokens"], parts["output_tokens"], parts["cache_read_input_tokens"],
                 written - hour, hour)
    seen[key] = (utils.local_day_epoch(epoch), utils.family_of(model, "anthropic"), model, tokens,
                 utils.safe_label(row.get("sessionId")) or "", utils.safe_label(row.get("cwd")) or "",
                 breakdown, epoch)
    return True


def _ingest_claude_activity(row: dict, message: dict | None, uid: str | None, epoch: int,
                            events: dict, session: str, agent: str) -> tuple[str, str]:
    """Extrae eventos de actividad (prompts, tool_use, compactaciones y límites)."""
    if not uid:
        return session, agent
    session = utils.safe_label(row.get("sessionId")) or session
    if row.get("isSidechain") and isinstance(row.get("agentId"), str):
        agent = utils.safe_label(row["agentId"]) or agent
    kind = row.get("type")
    msg = message if isinstance(message, dict) else {}
    if kind == "user":
        if not (row.get("isSidechain") or row.get("isMeta") or row.get("isCompactSummary")) \
                and utils.prompt_text(msg.get("content")):
            events[("p", uid)] = (epoch, None)
    elif kind == "system":
        if row.get("subtype") == "compact_boundary":
            events[("c", uid)] = (epoch, None)
    elif kind == "assistant":
        if row.get("error") == "rate_limit":
            events[("l", uid)] = (epoch, None)
        content = msg.get("content")
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                name = utils.safe_label(block.get("name"))
                tool_id = utils.stable_event_id(block.get("id"))
                if not name or not tool_id:
                    continue
                label, server = utils.tool_label(name)
                target = None
                if name in utils.EDIT_TOOLS and isinstance(block.get("input"), dict):
                    values = block["input"]
                    target = utils.file_mark(values.get("file_path") or values.get("notebook_path"))
                extra = (label, server, (target,) if target else ())
                if server:  # la carpeta solo hace falta para contar los MCP de cada proyecto
                    extra += (utils.safe_label(row.get("cwd")) or "",)
                events[("t", tool_id)] = (epoch, extra)
    return session, agent


def _ingest_claude_owner(row: dict | None, reached: int, events: dict) -> None:
    """Cuenta con la que se abrió la sesión (y con la que se reanudó, si cambió): eventos «o», solo para el motor."""
    if row is None or row.get("type") != "bridge-session":
        return
    account = utils.safe_label(row.get("ownerAccountUuid"))
    count = sum(1 for kind, _ in events if kind == "o") if account and len(account) <= 64 else None
    if count is not None and (not count or events[("o", str(count - 1))][1] != account):
        events[("o", str(count))] = (reached + 1 if count else 0, account)


def parse_claude_session(path: str):
    """Pasada única unificada: tokens y actividad de una sesión de Claude Code.

    Lee el JSONL una sola vez (un único SHA-256 de frontera y un único json.loads por línea)."""
    path = os.fspath(path)
    log_key = path + "#sesion"
    malformed = False
    try:
        with open(path, "rb") as handle:
            prior = utils.resume_log(handle, log_key)
            if prior:
                seen = prior[0].copy()
                session, agent, events = prior[1], prior[2], prior[3].copy()
            else:
                seen, session, agent, events = {}, "", "", {}
            reached = prior[4] if prior else 0
            for raw in handle:
                if tool_result_line(raw):
                    continue
                if len(raw) < 1024 and b'"bridge-session"' in raw:
                    _ingest_claude_owner(utils.json_object(raw), reached, events)
                    continue
                has_usage = b'"usage"' in raw
                # Cortocircuito: en cuanto una marca encaja ya no se recorre la línea buscando las demás.
                has_act = (tool_use_block(raw) or b"compact_boundary" in raw or b'"rate_limit"' in raw
                           or (b'"user"' in raw and b'"tool_result"' not in raw))
                if not has_usage and not has_act:
                    continue
                row = utils.json_object(raw)
                if row is None:
                    if has_usage:
                        malformed = True
                    continue
                moment = utils.parse_time(row.get("timestamp"))
                epoch = int(moment.timestamp()) if moment else 0
                reached = max(reached, epoch)
                message = row.get("message")
                if has_usage and not _ingest_claude_usage(row, message, moment, epoch, path, seen):
                    malformed = True
                if has_act and moment:
                    uid = utils.stable_event_id(row.get("uuid"))
                    session, agent = _ingest_claude_activity(row, message, uid, epoch, events, session, agent)
            if malformed and not seen:
                return None
            utils.mark_log(handle, log_key, (seen, session, agent, events, reached))
    except OSError:
        return None
    return seen, (session, agent, events)


def parse_claude_file(path: str):
    result = parse_claude_session(path)
    return result[0] if result is not None else None


def parse_claude_activity(path: str):
    result = parse_claude_session(path)
    return result[1] if result is not None else None


# version=2: las llamadas a MCP llevan la carpeta del proyecto. version=3: cuenta con la que se abrió cada sesión.
claude_session_files = utils.FileCache(parse_claude_session, version=3)
claude_files = utils.FileCache(parse_claude_file, version=3)
claude_activity_files = utils.FileCache(parse_claude_activity, version=3)


def parse_desktop_session(path: str) -> tuple | None:
    try:
        data = utils.json_object(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data is None:
        return None
    return tuple(utils.private_text(data[k]) for k in ("cliSessionId", "lastAssistantCliSessionId") if isinstance(data.get(k), str))


desktop_files = utils.FileCache(parse_desktop_session, version=1)


_desktop_last: dict[str, int] = {}  # cuenta → última vez que la app de escritorio escribió algo suyo
_owner_seen: dict[str, str] = {}  # sesión → cuenta en la última lectura de este arranque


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
    folder = base / "claude-code-sessions"
    paths = []
    if utils.local_source(folder, root=base):
        for account, _ in utils.local_entries(folder, directories=True):
            for org, _ in utils.local_entries(account.path, directories=True):
                for entry, stamp in utils.local_entries(org.path, endings=(".json",)):
                    if entry.name == "account-plugins-sent.json":
                        continue
                    paths.append(entry.path)
                    _desktop_last[account.name] = max(_desktop_last.get(account.name, 0), int(stamp[0]) if stamp else 0)
                    for session in desktop_files.get(entry.path, stamp) or ():
                        owners[session] = account.name
    desktop_files.has_failures(paths)
    return owners


_claude_memo = utils.LastResult()
_timeline: dict | None = None


def account_timeline(profiles: list) -> dict:
    """Qué cuenta tenía abierta cada perfil de Claude Code y desde cuándo.

    Solo guarda ids de cuenta, nunca correos."""
    global _timeline
    if _timeline is None:
        saved = state.load_state().get("claudeTimeline")
        # Una anotación con otra forma (estado editado o a medias) dejaba a Claude sin historial en cada lectura.
        _timeline = {k: [[int(e[0]), e[1]] for e in v if isinstance(e, list) and len(e) == 2
                         and quota.is_number(e[0]) and isinstance(e[1], str)]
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


def timeline_owner(entries: list, moment: int, times: list[int] | None = None):
    """Cuenta abierta en ese momento. Lo anterior a la primera anotación, a la primera cuenta vista."""
    if len(entries) == 1 or moment < entries[0][0]:
        return entries[0][1]
    keys = times if times is not None else [t for t, _ in entries]
    index = bisect.bisect_right(keys, moment) - 1
    return entries[index][1]


def session_spans(files: list, owners: dict, timeline: dict | None, now: int | None = None) -> dict:
    """{sesión: [(desde, cuenta)]} de las sesiones que dicen con qué cuenta se abrieron.

    Al cambiar de cuenta, la app de escritorio mueve la sesión entera a la carpeta de la nueva, y con ella se le apuntaba
    también lo gastado con la anterior. El momento del cambio es la primera sesión que se abre después con la cuenta
    nueva o, si llega antes, la primera vez que ChosToken ve la sesión en su carpeta (`sessionMoves`). Si entonces estaba
    cerrado, lo último que hizo la app de escritorio con la anterior."""
    found = {}
    for prof, paths in files:
        for path, stamp in paths:
            parsed = claude_session_files.get(path, stamp)
            marks = [value for (kind, _), value in parsed[1][2].items() if kind == "o"] if parsed and parsed[1] else []
            if not marks:
                continue
            moments = [row[7] for row in parsed[0].values() if row[7]]
            start = min(moments, default=marks[-1][0])
            found[Path(path).stem] = (start, max(moments, default=start), marks, prof)
    opened = sorted((max(since, start), account) for session, (start, _, marks, _) in found.items() if session in owners
                    for since, account in marks)
    now = int(time.time()) if now is None else now
    stored = state.load_state().get("sessionMoves")
    moves = {k: v for k, v in (stored.items() if isinstance(stored, dict) else ())
             if isinstance(v, list) and len(v) == 2 and quota.is_number(v[0])}
    noted, spans = {}, {}
    for session, (start, end, marks, prof) in found.items():
        steps = list(marks)
        last = max(steps[-1][0], start)
        current = owners.get(session)
        if current and current != steps[-1][1]:
            key, account = history.mark(session), history.mark(current)
            if moves.get(key, (0, None))[1] != account:
                changed = now
                if _owner_seen.get(session) != steps[-1][1] and last < _desktop_last.get(steps[-1][1], 0) < now:
                    changed = _desktop_last[steps[-1][1]] + 1
                moves[key] = noted[key] = [changed, account]
            seen_open = next((t for t, who in opened if t > last and who == current), None)
            steps.append((min(moves[key][0], seen_open or now), current))
        elif not current:
            # Sesión de la terminal: además, los cambios que ChosToken ha visto en su carpeta.
            for since, account in (timeline or {}).get(state.profile_key(prof["dir"])) or ():
                if last < since <= end and account != steps[-1][1]:
                    steps.append((since, account))
        spans[session] = steps
        if current:
            _owner_seen[session] = current
    if noted:
        state.update_state("sessionMoves", lambda saved: dict(
            sorted({**(saved if isinstance(saved, dict) else {}), **noted}.items(), key=lambda item: item[1][0])[-1000:]))
    return spans


def _owner_at(steps: list, moment) -> str:
    owner = steps[0][1]
    for since, account in steps:
        if moment is not None and moment >= since:
            owner = account
    return owner


def claude_inventory(profiles: list) -> list:
    """Sesiones de cada perfil con su firma (ruta, firma). No lee ningún archivo."""
    return [(prof, utils.tree_files(prof["dir"] / "projects", source="Claude Code")) for prof in profiles]


def warm_claude_files(files: list) -> None:
    """Lee las sesiones nuevas o cambiadas en una sola pasada mientras llegan las cuotas por red."""
    for _, paths in files:
        for path, stamp in paths:
            claude_session_files.get(path, stamp)


def claude_records(profiles: list, files: list | None = None) -> tuple[list, list]:
    """Solo agrupa de nuevo si cambian sesiones, cuentas, precios o fecha."""
    if files is None:
        files = claude_inventory(profiles)
    owners = desktop_sessions()
    for prof in profiles:
        if prof["account"] and prof["email"]:
            with state._account_names_lock:
                state.ACCOUNT_NAMES.setdefault(prof["account"], prof["email"])
    timeline = account_timeline(profiles)
    custom_aliases = state.tile_aliases()
    with state._account_names_lock:
        names_copy = state.ACCOUNT_NAMES.copy()
    key = ([(p["account"], p["label"], paths) for p, paths in files],
           owners, names_copy, state.account_aliases(), custom_aliases,
           json.dumps(timeline, sort_keys=True))
    result = _claude_memo.get(key, lambda: claude_records_uncached(files, owners, timeline))
    all_paths = [path for _, paths in files for path, _ in paths]
    failed = claude_session_files.has_failures(all_paths)
    # Mantener sincronizado el estado de fallos con `claude_files` para `server.py`.
    with claude_files.lock:
        with claude_session_files.lock:
            claude_files.failures = set(claude_session_files.failures)
    if failed:
        _claude_memo.key = None
    return result


def _collect_claude_sessions(files: list, owners: dict, timeline: dict | None, spans: dict | None = None,
                             holders: dict | None = None) -> tuple[dict, list]:
    """Recorre las sesiones de Claude en una sola pasada y deduplica registros de tokens.

    `holders` recibe, si se pide, qué archivos contienen cada fila y cada evento (para el historial propio)."""
    spans = spans or {}
    merged: dict = {}
    raw_activity = []
    owners_get = owners.get
    act_session_fn = profile_mod.activity_session
    for prof, paths in files:
        default_owner = prof["account"] if prof["label"] else None
        entries = (timeline or {}).get(state.profile_key(prof["dir"]))
        times = [t for t, _ in entries] if entries else None
        for path, stamp in paths:
            parsed = claude_session_files.get(path, stamp)
            if not parsed:
                continue
            usage_rows, activity = parsed
            p = Path(path)
            parts = p.parts
            path_owner = next((owners[part] for part in parts if part in owners), None) or owners_get(p.stem)
            # Los subagentes de Claude Code se guardan en <sesión>/subagents/agent-<id>.jsonl
            agent = p.stem if "subagents" in parts else ""
            steps = spans.get(p.stem) or next((spans[part] for part in parts if part in spans), None)
            here = history.mark(path) if holders is not None else None
            if activity:
                act_session, act_agent, act_events = activity
                is_sub = bool(agent or act_agent)
                base_owner = owners_get(act_session) or path_owner
                for (kind, uid), (epoch, extra) in act_events.items():
                    if kind == "o":
                        continue
                    if here:
                        holders.setdefault((kind, uid), set()).add(here)
                    owner = ((_owner_at(steps, epoch) if steps else None) or base_owner
                             or (timeline_owner(entries, epoch, times) if entries else None) or default_owner)
                    raw_activity.append((owner, kind, epoch, extra, uid, is_sub))
            for key, row in usage_rows.items():
                day, family, model, tokens, session, cwd, breakdown = row[:7]
                moment = row[7] if len(row) > 7 else None
                if here:
                    holders.setdefault(key, set()).add(here)
                owner = ((_owner_at(steps, moment) if steps else None) or owners_get(session) or path_owner
                         or (timeline_owner(entries, moment, times) if entries and moment is not None else None)
                         or default_owner)
                previous = merged.get(key)
                if previous and (previous[3], previous[4] is not None) > (tokens, owner is not None):
                    continue
                merged[key] = (day, family, model, tokens, owner, cwd, breakdown,
                               moment, act_session_fn(f"claude:{session or path}:{agent}"), bool(agent))
    return merged, raw_activity


def _claude_history(files: list, owners: dict, timeline: dict | None, spans: dict) -> tuple[dict, set]:
    """Lo que hay que guardar de los registros actuales, agrupado por qué archivos contienen cada dato."""
    holders: dict = {}
    merged, raw_activity = _collect_claude_sessions(files, owners, timeline, spans, holders)
    places = {history.mark(path): history.place("claude", path) for _, paths in files for path, _ in paths}
    groups: dict = {}

    def group(key):
        where = frozenset(holders[key])
        if where not in groups:
            groups[where] = ({places[item] for item in where}, [], [])
        return groups[where]

    for key, (_, family, model, tokens, owner, cwd, breakdown, moment, session, subagent) in merged.items():
        group(key)[1].append((owner, moment, family, model, cwd, tokens, breakdown, session, subagent))
    seen = set()
    for owner, kind, epoch, extra, uid, subagent in raw_activity:
        if (kind, uid) not in seen:
            seen.add((kind, uid))
            group((kind, uid))[2].append((owner, kind, epoch, extra, subagent))
    return groups, _live_marks(files)


def _live_marks(files: list) -> set:
    return {history.mark(path) for _, paths in files for path, stamp in paths if claude_session_files.get(path, stamp)}


def claude_records_uncached(files: list, owners: dict, timeline: dict | None = None) -> tuple[list, list]:
    """Registros locales y el resumen histórico por cuenta de Claude, también de los registros ya borrados."""
    spans = session_spans(files, owners, timeline)
    merged, raw_activity = _collect_claude_sessions(files, owners, timeline, spans)
    history.later("claude", lambda: _claude_history(files, owners, timeline, spans))
    rows = [(*row, 1) for row in merged.values()]
    for gid, saved_rows, saved_events in history.absent("claude", _live_marks(files)):
        rows.extend((utils.local_day_epoch(moment), family, model, tokens, owner, cwd, breakdown, moment, session, subagent, times)
                    for owner, moment, family, model, cwd, tokens, breakdown, session, subagent, times in saved_rows)
        raw_activity.extend((event[0], event[1], event[2], history.event_extra(event), f"{gid}:{i}", bool(event[6]), event[7])
                            for i, event in enumerate(saved_events))
    today = dt.datetime.now().strftime("%Y-%m-%d")
    cutoff = utils.period_start()
    named = {row[4] for row in rows if row[4]}
    several = len(named) > 1
    custom_aliases = state.tile_aliases()
    records, accounts, labels, custom_owners = [], {}, {}, set()
    cost_of = pricing.cost_of
    impact_of = impact.impact_of
    activity_meta = profile_mod.activity_meta
    add_cost = utils.add_cost
    prof_by_account = {p["account"]: p for p, _ in files if p.get("account")}

    def resolve_label(owner):
        if owner in labels:
            return labels[owner]
        custom = custom_aliases.get(state.tile_key("claude", owner)) if owner else None
        if custom:
            custom_owners.add(owner)
            labels[owner] = state.strip_service_prefix(custom, "Claude")
        else:
            labels[owner] = state.profile_name(prof_by_account.get(owner),
                                               state.ACCOUNT_NAMES.get(owner or ""), owner)
        return labels[owner]

    for day, family, model, tokens, owner, cwd, breakdown, moment, session_key, subagent, times in rows:
        name = resolve_label(owner)
        tool = f"Claude · {name}" if several or not owner or owner in custom_owners else "Claude Code"
        cost = cost_of(model, breakdown)
        imp = impact_of(family, model, breakdown, tokens)
        records.append((day, family, tool, model, tokens, cwd, cost, imp,
                        activity_meta(moment, session_key, breakdown, subagent, times)))
        acct_key = owner or ""
        entry = accounts.get(acct_key)
        if entry is None:
            entry = {"account": owner, "name": name, "stream": tool, "today": 0, "days30": 0, "total": 0,
                     "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
                     "first": day, "last": day, "models": {}}
            accounts[acct_key] = entry
        add_cost(entry, day, cutoff, today, cost, tokens)
        entry["total"] += tokens
        if day < entry["first"]:
            entry["first"] = day
        if day > entry["last"]:
            entry["last"] = day
        models = entry["models"]
        models[model] = models.get(model, 0) + tokens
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
        display_models: dict[str, int] = {}
        for m, t in entry["models"].items():
            label = profile_mod.model_display(m)
            display_models[label] = display_models.get(label, 0) + t
        top = sorted(display_models.items(), key=lambda kv: -kv[1])[:3]
        summary.append(dict(utils.finalize_cost(entry), models=[{"model": m, "tokens": t} for m, t in top]))
    return records, summary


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
    if (not isinstance(cached, dict) or not isinstance(cached.get("utilization"), dict) or not prof["account"]
            or cached.get("accountUuid") != prof["account"]):
        return None
    raw_fetched = cached.get("fetchedAtMs")
    if isinstance(raw_fetched, bool) or not isinstance(raw_fetched, (int, float)):
        raw_fetched = 0
    fetched = raw_fetched / 1000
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
        try:
            detail = json.loads(error.read(64 * 1024).decode("utf-8"))
        except (ValueError, OSError):
            detail = {}
        finally:
            error.close()  # sin cerrar, cada error dejaba la conexión abierta hasta el recolector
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
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
        return None, "Sin conexión"


_claude_cache: dict[str, tuple[float, dict]] = {}
_profile_info: dict = {}
_claude_limits_lock = threading.RLock()


def claude_profile_info(token: str) -> dict:
    """Email y tipo de plan de una sesión (solo lectura)."""
    request = urllib.request.Request(
        "https://api.anthropic.com/api/oauth/profile",
        headers={"Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20",
                 "User-Agent": utils.USER_AGENT, "Accept": "application/json"})
    try:
        with utils.open_provider_request(request) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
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
_TOO_MANY = "Demasiadas consultas, reintento en breve"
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


def _query_claude_session(session: dict, profiles: list, free: set, force: bool):
    key = session["account"]
    expired = isinstance(session["expires"], (int, float)) and session["expires"] / 1000 < time.time()
    if expired and utils.safe("renovar sesión de Claude", False, renew_claude, session):
        expired = isinstance(session["expires"], (int, float)) and session["expires"] / 1000 < time.time()
    # Un mismo servicio del Llavero puede cambiar de cuenta sin cambiar de nombre.
    identity = (key, hashlib.sha256(str(session["token"]).encode()).digest())
    with _claude_limits_lock:
        timestamp, info = _profile_info.get(identity, (0, {}))
        if not info:
            info = next((value for previous, (_, value) in list(_profile_info.items())
                         if previous[0] == key), {})
    if not expired and (not timestamp or time.monotonic() - timestamp > 3600):
        fresh = claude_profile_info(session["token"])
        if fresh:
            info = fresh
            with _claude_limits_lock:
                for previous in list(_profile_info):
                    if previous[0] == key and previous != identity:
                        _profile_info.pop(previous, None)
                _profile_info[identity] = (time.monotonic(), fresh)
    resolved_uuid = info.get("uuid")
    account = resolved_uuid or key
    if resolved_uuid:
        prof = next((p for p in profiles if p["account"] == resolved_uuid
                     or (info.get("email") and p["email"] == info["email"])), None)
    else:
        prof = next((p for p in profiles if p["account"] == key
                     or (info.get("email") and p["email"] == info["email"])), None)
        if prof and prof["account"]:
            account = prof["account"]
    email = info.get("email") or (prof or {}).get("email") or state.get_account_name(account)
    if email:
        state.set_account_name(account, email)
    name = "Claude · " + state.profile_name(prof, email, account)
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
    token_mark = utils.secret_mark(session["token"])
    with _claude_limits_lock:
        hit = _claude_cache.get(account)
    # Tras un 429 se espera lo mismo que tras una lectura buena: insistir cada 30 s alargaba el bloqueo.
    if (not expired and hit and 0 <= time.time() - hit[0] < (60 if force else 180) and hit[2] == token_mark
            and (hit[1].get("status") == "ok" or hit[1].get("error") == _TOO_MANY)):
        return account, False, dict(hit[1], name=name)
    plan = session.get("plan") or ""
    plan = PLAN_NAMES.get(plan.lower(), plan.title()) if isinstance(plan, str) else ""
    tier = (session.get("tier") or "").lower()
    if plan == "Max":  # el nivel dice si es Max 5x o Max 20x
        plan += " 20x" if "20x" in tier else " 5x" if "5x" in tier else ""
    tile = {"name": name, "key": state.tile_key("claude", account), "status": "ok", "windows": [],
            "plan": plan or None}
    opener = profiles_cli.tool_to_open("claude", (prof or {}).get("dir"))
    if opener:
        tile["open"] = opener
    if expired:
        windows, message = None, "Sesión caducada. Abre Claude Code con esta cuenta."
    else:
        windows, message = fetch_claude_usage(session["token"])
    if windows is not None:
        tile["windows"] = windows
    else:
        copy = claude_cached_copy(prof) if (prof and prof.get("account") == account) else None
        if copy:
            tile.update(copy)
        else:
            tile.update(status="error", error=_TOO_MANY if message == "429" else message)
    with _claude_limits_lock:
        _claude_cache[account] = (time.time(), tile, token_mark)
    return account, False, tile


def claude_limits_uncached(profiles: list, force: bool) -> list[dict]:
    current_state = state.load_state()
    sessions = claude_credentials(profiles)
    if not sessions:
        return [{"name": "Claude", "status": "error", "windows": [], "error": "Inicia sesión en Claude Code",
                 "open": profiles_cli.tool_to_open("claude", utils.HOME / ".claude")}]
    stored_free = current_state.get("freeAccounts")
    saved_free = {key for key in (stored_free if isinstance(stored_free, list) else ()) if isinstance(key, str)}
    free = {claude_account_reference(key) for key in saved_free}
    tiles = {}
    with ThreadPoolExecutor(max_workers=min(len(sessions), 6)) as pool:
        for result in pool.map(lambda x: utils.safe("cuenta de Claude", None, _query_claude_session, x, profiles, free, force),
                               sessions):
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
