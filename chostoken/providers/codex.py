"""Lector de sesiones, actividad, renovación y límites de Codex (ChatGPT)."""

from __future__ import annotations

import base64
import collections
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import glob
import json
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

from chostoken import impact, pricing, profile as profile_mod, state, utils


def parse_codex_file(path: str):
    """Registros de tokens y el último aviso de límites de una sesión de Codex."""
    records = []
    last_limits = None
    previous_total = 0
    previous = {}
    model, cwd, account, session_id = "gpt", "", None, utils.private_text(Path(path).stem)
    malformed = False
    keys = ("input_tokens", "cached_input_tokens", "output_tokens", "cache_write_input_tokens")
    try:
        with open(path, "rb") as handle:
            prior = utils.resume_log(handle, path)
            if prior:
                records, last_limits, account, session_id, model, cwd, previous_total, previous = prior
                records = records.copy()
            for raw in handle:
                if not any(marker in raw for marker in (b'"turn_context"', b'"session_meta"', b'"token_count"')):
                    continue
                row = utils.json_object(raw)
                if row is None:
                    malformed = True
                    continue
                payload = row.get("payload")
                if not isinstance(payload, dict):
                    malformed = True
                    continue
                shape = row.get("type")
                if shape in ("turn_context", "session_meta"):
                    if shape == "turn_context":
                        model = utils.safe_label(payload.get("model")) or model
                    else:
                        account = utils.safe_label(payload.get("creator_account_id")) or account
                        session_id = utils.safe_label(payload.get("id")) or session_id
                    cwd = utils.safe_label(payload.get("cwd")) or cwd
                    continue
                if payload.get("type") != "token_count":
                    continue
                moment = utils.parse_time(row.get("timestamp"))
                info = payload.get("info")
                usage = info.get("total_token_usage") if isinstance(info, dict) else None
                if isinstance(usage, dict):
                    counts = utils.token_values(usage, (*keys, "total_tokens"))
                    if counts is None:
                        malformed = True
                    elif moment and counts["total_tokens"] > previous_total:
                        total = counts["total_tokens"] - previous_total
                        delta = {key: counts[key] - previous.get(key, 0) for key in keys}
                        breakdown = None
                        if (all(delta[key] >= 0 for key in keys)
                                and delta["cached_input_tokens"] <= delta["input_tokens"]
                                and delta["input_tokens"] + delta["output_tokens"] == total):
                            breakdown = (delta["input_tokens"] - delta["cached_input_tokens"],
                                         delta["output_tokens"], delta["cached_input_tokens"],
                                         delta["cache_write_input_tokens"])
                        records.append((utils.local_day(moment), utils.family_of(model, "openai"), "Codex", model,
                                        total, cwd, breakdown, int(moment.timestamp())))
                        previous_total, previous = counts["total_tokens"], counts
                limits = payload.get("rate_limits")
                if isinstance(limits, dict) and moment:
                    windows = {
                        slot: {key: utils.private_text(part.get(key)) for key in ("window_minutes", "resets_at", "used_percent")}
                        for slot in ("primary", "secondary")
                        if isinstance((part := limits.get(slot)), dict)
                    }
                    if windows and (last_limits is None or moment.timestamp() >= last_limits[0]):
                        last_limits = (moment.timestamp(), windows)
            if malformed and not records and not last_limits:
                return None
            utils.mark_log(handle, path, (records, last_limits, account, session_id, model, cwd,
                                          previous_total, previous))
    except OSError:
        return None
    return records, last_limits, account, session_id


codex_files = utils.FileCache(parse_codex_file)

_CODEX_SILENT = {"UserMessage", "AgentMessage", "Reasoning", "ContextCompaction", "SubAgentActivity"}
_CODEX_TOOLS = {"CommandExecution": "Terminal", "FileChange": "Editar archivos", "ImageView": "Ver imagen",
                "WebSearch": "Búsqueda web", "Extension": "Extensión"}


def parse_codex_activity(path: str):
    """Actividad de una sesión de Codex: prompts, herramientas, MCP, archivos, compactaciones y límites agotados."""
    key = path + "#actividad"
    try:
        with open(path, "rb") as handle:
            prior = utils.resume_log(handle, key)
            subagent, events, compacted = (prior[0], dict(prior[1]), prior[2]) if prior else (False, {}, 0)
            for raw in handle:
                if not any(m in raw for m in (b"item_completed", b'"session_meta"', b'"compacted"', b'"rate_limits"')):
                    continue
                row = utils.json_object(raw)
                payload = row.get("payload") if row else None
                if not isinstance(payload, dict):
                    continue
                moment = utils.parse_time(row.get("timestamp"))
                epoch = int(moment.timestamp()) if moment else None
                kind = row.get("type")
                if kind == "session_meta":
                    source = payload.get("source")
                    subagent = subagent or (isinstance(source, dict) and "subagent" in source)
                    continue
                if kind == "compacted":
                    compacted += 1
                    if epoch:
                        events[("cx", str(compacted))] = (epoch, None)
                    continue
                if epoch is None:
                    continue
                if payload.get("type") == "item_completed" and isinstance(payload.get("item"), dict):
                    item = payload["item"]
                    item_type, item_id = utils.safe_label(item.get("type")), utils.stable_event_id(item.get("id"))
                    if not item_type or not item_id:
                        continue
                    if item_type == "UserMessage":
                        events[("p", item_id)] = (epoch, None)
                    elif item_type == "ContextCompaction":
                        events[("c", item_id)] = (epoch, None)
                    elif item_type == "McpToolCall":
                        server = utils.safe_label(item.get("server")) or "mcp"
                        events[("t", item_id)] = (epoch, ("MCP · " + server, server, ()))
                    elif item_type not in _CODEX_SILENT:
                        targets = ()
                        if item_type == "FileChange" and isinstance(item.get("changes"), dict):
                            targets = tuple(filter(None, (utils.file_mark(p) for p in item["changes"])))
                        events[("t", item_id)] = (epoch, (_CODEX_TOOLS.get(item_type, item_type), None, targets))
                    continue
                limits = payload.get("rate_limits")
                if payload.get("type") == "token_count" and isinstance(limits, dict):
                    for slot in ("primary", "secondary"):
                        part = limits.get(slot)
                        used = part.get("used_percent") if isinstance(part, dict) else None
                        if isinstance(used, (int, float)) and not isinstance(used, bool) and used >= 100:
                            # Una vez por ventana: el mismo límite agotado se repite en cada aviso.
                            win = f"{slot}:{part.get('resets_at') or part.get('window_minutes')}"
                            events.setdefault(("l", win), (epoch, None))
            utils.mark_log(handle, key, (subagent, events, compacted))
    except OSError:
        return None
    # «compacted» y ContextCompaction describen lo mismo: solo se usa el primero si falta el segundo.
    if any(k[0] == "c" for k in events):
        events = {k: v for k, v in events.items() if k[0] != "cx"}
    else:
        events = {(("c", k[1]) if k[0] == "cx" else k): v for k, v in events.items()}
    return subagent, events


codex_activity_files = utils.FileCache(parse_codex_activity)


def jwt_claims(token: str) -> dict:
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError):
        return {}


def renew_codex(path: Path) -> dict | None:
    """Renueva una sesión caducada de Codex y la guarda en su auth.json, como hace Codex."""
    key = "codex:" + str(path)
    with utils._renew_lock:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        tokens = data.get("tokens") if isinstance(data, dict) else None
        if not isinstance(tokens, dict) or not tokens.get("access_token"):
            return None
        if (jwt_claims(tokens["access_token"]).get("exp") or 0) > time.time() + 60:
            return tokens  # Codex ya la renovó
        used = tokens.get("refresh_token")
        if not utils.renew_allowed(key, used):
            return None
        if utils.official_cli_running("codex"):
            return None  # la CLI abierta la renovará: se muestra la última lectura buena mientras tanto
        if not (os.access(path, os.W_OK) and os.access(path.parent, os.W_OK)):
            return None  # sin poder guardarla, renovarla gastaría el refresh y dejaría a Codex sin sesión
        utils.mark_renewal(key)
        status, reply = utils.oauth_refresh(utils.CODEX_OAUTH[0], {
            "client_id": utils.CODEX_OAUTH[1], "grant_type": "refresh_token",
            "refresh_token": used, "scope": "openid profile email",
        })
        if status in (400, 401, 403):
            utils.mark_renewal(key, utils.secret_mark(used))
            return None
        access = reply.get("access_token")
        if status != 200 or not isinstance(access, str) or not access:
            return None
        try:
            latest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            latest = None
        current = latest.get("tokens") if isinstance(latest, dict) else None
        if isinstance(current, dict) and current.get("refresh_token") not in (None, used):
            # Codex la renovó entretanto: no se pisa y, si la suya está vigente, se usa la suya.
            if current.get("access_token") and (jwt_claims(current["access_token"]).get("exp") or 0) > time.time() + 60:
                return current
            return dict(tokens, access_token=access)
        if not isinstance(current, dict):
            # No se pudo releer: se guarda sobre lo leído al principio. Perderla dejaría a Codex sin sesión.
            latest, current = data, tokens
        current = dict(current, access_token=access, id_token=reply.get("id_token") or current.get("id_token"),
                       refresh_token=reply.get("refresh_token") or used)
        latest = dict(latest, tokens=current, last_refresh=utils.iso(dt.datetime.now(dt.timezone.utc)))
        if not utils.write_secret_file(path, json.dumps(latest, indent=2)):
            print("[ChosToken] No se pudo guardar la sesión renovada de Codex: abre Codex con esa cuenta.",
                  file=sys.stderr)
        return current


def codex_profiles() -> list[dict]:
    """Perfiles de Codex: ~/.codex y ~/.codex-<nombre> (CODEX_HOME), uno por cuenta."""
    folders = [utils.CODEX_DIR, utils.HOME / ".codex"] + [
        p for p in sorted(utils.profile_candidates(utils.HOME, ".codex"))
    ]
    profiles, seen = [], set()
    detached = state.unlinked_profiles()
    for folder in folders:
        if not utils.local_source(folder) or not state.profile_linked("codex", folder, detached):
            continue
        if folder.resolve() in seen:
            continue
        seen.add(folder.resolve())
        if not utils.profile_has_sources(folder, ("auth.json", "sessions", "archived_sessions", "generated_images")):
            continue
        info = {"dir": folder, "account": None, "email": None, "plan": None,
                "label": state.profile_label(folder, "codex")}
        try:
            file = folder / "auth.json"
            tokens = (json.loads(file.read_text(encoding="utf-8")).get("tokens") or {}
                      if utils.local_source(file, root=folder) else {})
            claims = jwt_claims(tokens.get("id_token") or "")
            auth = claims.get("https://api.openai.com/auth") or {}
            info.update(account=tokens.get("account_id") or auth.get("chatgpt_account_id"),
                        email=claims.get("email"), plan=auth.get("chatgpt_plan_type"))
        except (OSError, ValueError, AttributeError):
            pass
        profiles.append(info)
    return profiles


def codex_windows(limits: dict) -> list:
    windows = []
    for slot in ("primary", "secondary"):
        part = limits.get(slot)
        if not isinstance(part, dict):
            continue
        minutes = part.get("window_minutes") or 0
        resets = part.get("resets_at")
        used = float(part.get("used_percent") or 0)
        # Por duración, no por posición: en el plan gratuito la semana llega en "primary".
        label = ("5 hours" if minutes == 300 else "weekly" if minutes == 10080
                 else "monthly" if minutes >= 40000 else f"{minutes} min")
        windows.append(utils.window(label, minutes * 60, used, resets))
    return windows


_codex_live_cache: dict = {"at": 0.0, "value": {}}


def codex_live_limits(force: bool) -> dict:
    """Límites de cada cuenta de ChatGPT consultados en vivo (como TokenTracker). Incluyen lo
    que gastes en otros ordenadores. Si una sesión ya caducó, renew_codex() la renueva y la
    guarda en su auth.json, como haría Codex."""
    profiles = {p["account"]: p for p in codex_profiles() if p["account"]}
    signature = [(key, utils.file_stamp(p["dir"] / "auth.json")) for key, p in profiles.items()]
    if _codex_live_cache.get("profiles") == signature and time.time() - _codex_live_cache["at"] < (30 if force else 120):
        return _codex_live_cache["value"]

    def query(prof):
        try:
            file = prof["dir"] / "auth.json"
            if not utils.local_source(file, root=prof["dir"]):
                return None
            tokens = json.loads(file.read_text(encoding="utf-8")).get("tokens") or {}
        except (OSError, ValueError):
            return None
        token, account = tokens.get("access_token"), tokens.get("account_id") or prof["account"]
        if not token or not account:
            return None
        if (jwt_claims(token).get("exp") or 0) < time.time():
            # Caducado: se renueva y se guarda como lo haría Codex, para que la cuenta siga al día.
            renewed = utils.safe("renovar sesión de Codex", None, renew_codex, prof["dir"] / "auth.json") or {}
            token = renewed.get("access_token")
            if not token or (jwt_claims(token).get("exp") or 0) < time.time():
                return None
        request = urllib.request.Request("https://chatgpt.com/backend-api/wham/usage", headers={
            "Authorization": f"Bearer {token}", "ChatGPT-Account-Id": account,
            "Accept": "application/json", "User-Agent": utils.USER_AGENT})
        try:
            with utils.open_provider_request(request) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError):
            return None
        windows = []
        for part in ((body.get("rate_limit") or {}).get(k) for k in ("primary_window", "secondary_window")):
            if not isinstance(part, dict) or part.get("used_percent") is None:
                continue
            seconds = int(part.get("limit_window_seconds") or 0)
            label = ("5 hours" if seconds == 18000 else "weekly" if seconds == 604800
                     else "monthly" if seconds >= 2400000 else f"{seconds // 60} min")
            windows.append(utils.window(label, seconds, float(part["used_percent"]), part.get("reset_at")))
        return (account, windows) if windows else None

    with ThreadPoolExecutor(max_workers=6) as pool:
        live = dict(item for item in pool.map(lambda p: utils.safe("cuenta de Codex", None, query, p),
                                              profiles.values()) if item)
    # La firma se toma después: si se ha renovado algún auth.json, la siguiente lectura no repite la consulta.
    signature = [(key, utils.file_stamp(p["dir"] / "auth.json")) for key, p in profiles.items()]
    _codex_live_cache.update(at=time.time(), value=live, profiles=signature)
    return live


_codex_memo = utils.LastResult()
# Puntuaciones por copia y contribuciones por sesión. Solo almacenes activos, sin textos.
_codex_scores = {}
_codex_parts = {}


def _same_prefix(old, rows):
    # El lector incremental copia la lista, pero comparte sus tuplas inmutables.
    return len(old) < len(rows) and all(a is b for a, b in zip(old, rows))


def _copy_score(path, rows, current):
    cached = _codex_scores.get(path)
    if cached and cached[0] is rows:
        score = cached[1]
    else:
        start, tokens, priced = 0, 0, 0
        if cached and _same_prefix(cached[0], rows):
            start = len(cached[0])
            tokens, priced = cached[1]
        for i in range(start, len(rows)):
            tokens += rows[i][4]
            priced += rows[i][6] is not None
        score = (tokens, priced)
    current[path] = (rows, score)
    return score


def _session_part(session, rows, tool, subagent, today, cutoff, current):
    key = (tool, subagent, today, cutoff, pricing.PRICES["version"], utils._zone)
    cached = _codex_parts.get(session)
    if cached and cached[0] is rows and cached[1] == key:
        current[session] = cached
        return cached[2:]
    if cached and cached[1] == key and _same_prefix(cached[0], rows):
        start = len(cached[0])
        out = list(cached[2])
        stats = dict(cached[3], models=cached[3]["models"].copy())
    else:
        start, out = 0, []
        stats = {"today": 0, "days30": 0, "total": 0, "cost": 0.0, "cost30": 0.0,
                 "costToday": 0.0, "first": rows[0][0], "last": rows[0][0], "models": {}}
    session_key = profile_mod.activity_session(f"codex:{session}")
    for i in range(start, len(rows)):
        row = rows[i]
        day, family, _, model, tokens, cwd, breakdown = row[:7]
        cost = pricing.cost_of(model, breakdown)
        imp = impact.impact_of(family, model, breakdown, tokens)
        out.append((day, family, tool, model, tokens, cwd, cost, imp,
                    profile_mod.activity_meta(row[7] if len(row) > 7 else None, session_key, breakdown, subagent)))
        utils.add_cost(stats, day, cutoff, today, cost, tokens)
        stats["total"] += tokens
        stats["first"], stats["last"] = min(stats["first"], day), max(stats["last"], day)
        stats["models"][model] = stats["models"].get(model, 0) + tokens
        stats["days30"] += tokens if day >= cutoff else 0
        stats["today"] += tokens if day == today else 0
    current[session] = (rows, key, out, stats)
    return out, stats


def _merge_stats(entry, part):
    for k, v in part.items():
        if k == "first":
            entry[k] = min(entry.get(k, v), v)
        elif k == "last":
            entry[k] = max(entry.get(k, v), v)
        elif k == "models":
            for model, t in v.items():
                entry[k][model] = entry[k].get(model, 0) + t
        elif k == "unpriced":
            entry[k] = bool(entry.get(k) or v)
        else:
            entry[k] = entry.get(k, 0) + v


def codex_data(live=None):
    """Registros recientes, tarjetas de límites y resumen histórico por cuenta de ChatGPT."""
    live = live or {}
    profiles = utils.inventory("Codex", utils.HOME, ("profiles", str(utils.CODEX_DIR)),
                               codex_profiles, lambda p: str(p["dir"]))
    detached = state.unlinked_profiles()
    profiles = [p for p in profiles if state.profile_linked("codex", p["dir"], detached)]
    if not profiles:
        _codex_scores.clear()
        _codex_parts.clear()
        _codex_memo.key = _codex_memo.value = None
        utils._activity["codex"] = []
        return [], [], []
    sessions = [(p["account"], utils.tree_files(p["dir"] / sub, source="Codex"))
                for p in profiles for sub in ("sessions", "archived_sessions")]
    images = []
    for prof in profiles:
        root = prof["dir"] / "generated_images"
        for path, stamp in utils.tree_files(root, (".png", ".jpg", ".jpeg", ".webp"), source="Codex"):
            images.append((prof["account"], root, path, stamp))
    key = (profiles, sessions, images, state.account_aliases(), state.tile_aliases())
    records, accounts, labels, newest = _codex_memo.get(
        key, lambda: codex_history(profiles, sessions, images))
    if codex_files.has_failures(path for _, paths in sessions for path, _ in paths):
        _codex_memo.key = None
    tiles = codex_tiles(profiles, labels, newest, live.result() if hasattr(live, "result") else live)
    return records, tiles, accounts


def codex_history(profiles, files, image_files):
    names = {p["account"]: p for p in profiles if p["account"]}
    sessions, newest, copies = {}, {}, {}
    active_scores, active_parts = {}, {}
    for default_account, paths in files:
        for path, stamp in paths:
            parsed = codex_files.get(path, stamp)
            if not parsed:
                continue
            records, limits, account, session_id = parsed
            # Primero el historial más íntegro; mtime/ruta solo desempatan copias equivalentes.
            score = (*_copy_score(path, records, active_scores),
                     len(records), account is not None, stamp[0] if stamp else 0, str(path))
            copies.setdefault(session_id, []).append((score, records, limits, account, default_account,
                                                      codex_activity_files.get(path, stamp)))

    activity = {}
    for session_id, variants in copies.items():
        records = max(variants, key=lambda variant: variant[0])[1]
        owners = {v[3] for v in variants if v[3]} or {v[4] for v in variants if v[4]}
        # Si las copias discrepan en su propietario no atribuimos sus tokens a otro perfil.
        account = next(iter(owners)) if len(owners) == 1 else None
        sessions[session_id] = (records, account)
        # Las copias de una sesión reanudada repiten eventos: se unen por su id.
        merged_events, subagent = {}, False
        for variant in variants:
            if variant[5]:
                subagent = subagent or variant[5][0]
                merged_events.update(variant[5][1])
        activity[session_id] = (subagent, merged_events)
        for _, _, limits, explicit, default, _ in variants:
            if limits and (explicit or default) == account and (
                    account not in newest or limits[0] > newest[account][0]):
                newest[account] = limits
    accounts = {a for _, a in sessions.values()} | set(names)
    several = len([a for a in accounts if a]) > 1

    def label(account):
        email = (names.get(account) or {}).get("email")
        return state.profile_name(names.get(account), email, account) if (email or account) else "sin identificar"

    default_labels = {account: label(account) for account in accounts}
    counts = collections.Counter(default_labels.values())
    for account, name in list(default_labels.items()):
        if counts[name] > 1:
            default_labels[account] += " · " + state.profile_key(account)[-5:]

    custom_aliases = state.tile_aliases()
    display_labels = dict(default_labels)
    custom_accounts = set()
    for account in accounts:
        tkey = state.tile_key("codex", account)
        custom = custom_aliases.get(tkey)
        if custom:
            display_labels[account] = state.strip_service_prefix(custom, "Codex")
            custom_accounts.add(account)

    images: dict = {}
    for default_account, root, path, stamp in image_files:
        session_id = Path(path).relative_to(root).parts[0]
        owner = sessions.get(session_id, (None, default_account))[1]
        day = utils.local_day(dt.datetime.fromtimestamp(stamp[0], dt.timezone.utc))
        images.setdefault(owner, []).append(day)

    today = dt.datetime.now().strftime("%Y-%m-%d")
    cutoff = utils.period_start()
    out, summary = [], {}
    codex_events = []
    for session_id, (records, account) in sessions.items():
        tool = f"Codex · {display_labels[account]}" if several or account in custom_accounts else "Codex"
        subagent, events = activity.get(session_id, (False, {}))
        for (kind, uid), (epoch, extra) in events.items():
            codex_events.append((tool, kind, epoch, extra, f"{session_id}:{uid}", subagent))
        if records:
            output, partial = _session_part(session_id, records, tool, subagent, today, cutoff, active_parts)
            out.extend(output)
            entry = summary.setdefault(account, {"service": "Codex", "account": account, "name": display_labels[account],
                                                 "plan": (names.get(account) or {}).get("plan"), "models": {}})
            _merge_stats(entry, partial)
    # No conservar cuentas desvinculadas, archivos rotados ni sesiones desaparecidas.
    _codex_scores.clear()
    _codex_scores.update(active_scores)
    _codex_parts.clear()
    _codex_parts.update(active_parts)
    for account, days in images.items():
        # Una cuenta que solo ha generado imágenes también aparece, aunque no tenga tokens.
        entry = summary.get(account) or summary.setdefault(account, {
            "service": "Codex", "account": account, "name": display_labels.get(account) or label(account),
            "plan": (names.get(account) or {}).get("plan"), "today": 0, "days30": 0, "total": 0,
            "cost": 0.0, "cost30": 0.0, "costToday": 0.0, "first": min(days), "last": max(days), "models": {}})
        entry["images"] = {"total": len(days), "days30": sum(d >= cutoff for d in days),
                           "today": sum(d == today for d in days)}

    utils._activity["codex"] = codex_events
    accounts_out = []
    for entry in sorted(summary.values(), key=lambda e: -e["total"]):
        top = sorted(entry["models"].items(), key=lambda kv: -kv[1])[:3]
        accounts_out.append(dict(utils.finalize_cost(entry), models=[{"model": m, "tokens": t} for m, t in top]))
    return out, accounts_out, default_labels, newest


def codex_tiles(profiles, labels, newest, live):
    """Las ventanas de límites cambian incluso cuando los registros no cambian."""
    names = {p["account"]: p for p in profiles if p["account"]}
    several = sum(bool(a) for a in labels) > 1
    tiles = []
    for account in sorted(labels, key=lambda a: (a not in names, a or "")):
        if not account and several:
            continue
        name = f"Codex · {labels[account]}" if account else "Codex"
        meta = names.get(account) or {}
        tile = {"name": name, "key": state.tile_key("codex", account), "status": "ok", "windows": [],
                "plan": (meta.get("plan") or "").title() or None}
        limits = newest.get(account)
        if account in live:
            tile["windows"] = live[account]  # en vivo: toda la cuenta, también otros ordenadores
        elif not limits:
            tile.update(status="paused", error="Usa Codex con esta cuenta para ver sus límites")
        else:
            tile["windows"] = codex_windows(limits[1])
            tile["cachedAt"] = utils.iso(utils.parse_time(limits[0]))
        tiles.append(tile)
    return tiles
