"""Lector de sesiones, actividad, renovación y límites de Codex (ChatGPT)."""

from __future__ import annotations

import base64
import collections
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import http.client
import json
import math
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

from chostoken import history, impact, pricing, profile as profile_mod, profiles_cli, quota, state, utils


_CODEX_USAGE_KEYS = ("input_tokens", "cached_input_tokens", "output_tokens", "cache_write_input_tokens")
_CODEX_ALL_KEYS = (*_CODEX_USAGE_KEYS, "total_tokens")
_CODEX_SILENT = {"UserMessage", "AgentMessage", "Reasoning", "ContextCompaction", "SubAgentActivity"}
_CODEX_TOOLS = {"CommandExecution": "Terminal", "FileChange": "Editar archivos", "ImageView": "Ver imagen",
                "WebSearch": "Búsqueda web", "Extension": "Extensión"}


def _finalize_codex_events(events: dict) -> dict:
    """«compacted» y ContextCompaction describen lo mismo: solo se usa el primero si falta el segundo."""
    if any(k[0] == "c" for k in events):
        return {k: v for k, v in events.items() if k[0] != "cx"}
    return {(("c", k[1]) if k[0] == "cx" else k): v for k, v in events.items()}


def _ingest_codex_activity(kind, payload: dict, epoch: int, events: dict, subagent: bool, compacted: int,
                           cwd: str = ""):
    if kind == "compacted":
        compacted += 1
        events[("cx", str(compacted))] = (epoch, None)
        return subagent, compacted
    ptype = payload.get("type")
    if ptype == "item_completed" and isinstance(payload.get("item"), dict):
        item = payload["item"]
        item_type, item_id = utils.safe_label(item.get("type")), utils.stable_event_id(item.get("id"))
        if not item_type or not item_id:
            return subagent, compacted
        if item_type == "UserMessage":
            events[("p", item_id)] = (epoch, None)
        elif item_type == "ContextCompaction":
            events[("c", item_id)] = (epoch, None)
        elif item_type == "McpToolCall":
            server = utils.safe_label(item.get("server")) or "mcp"
            events[("t", item_id)] = (epoch, ("MCP · " + server, server, (), cwd))
        elif item_type not in _CODEX_SILENT:
            targets = ()
            if item_type == "FileChange" and isinstance(item.get("changes"), dict):
                targets = tuple(filter(None, (utils.file_mark(p) for p in item["changes"])))
            events[("t", item_id)] = (epoch, (_CODEX_TOOLS.get(item_type, item_type), None, targets))
        return subagent, compacted
    limits = payload.get("rate_limits")
    if ptype == "token_count" and isinstance(limits, dict):
        for slot in ("primary", "secondary"):
            part = limits.get(slot)
            used = part.get("used_percent") if isinstance(part, dict) else None
            if isinstance(used, (int, float)) and not isinstance(used, bool) and used >= 100:
                win = f"{slot}:{part.get('resets_at') or part.get('window_minutes')}"
                events.setdefault(("l", win), (epoch, None))
    return subagent, compacted


def _session_window(part: dict, epoch: int) -> dict:
    """Ventana de rate_limits de un registro. Las versiones de Codex que dan «resets_in_seconds» (relativo
    al evento) en vez de «resets_at» se quedaban sin hora de reinicio en la tarjeta."""
    window = {key: utils.private_text(part.get(key)) for key in ("window_minutes", "resets_at", "used_percent")}
    relative = part.get("resets_in_seconds")
    if (window["resets_at"] is None and isinstance(relative, (int, float)) and not isinstance(relative, bool)
            and math.isfinite(relative) and 0 <= relative < 400 * 86400):
        window["resets_at"] = int(epoch + relative)
    return window


def parse_codex_session(path: str):
    """Pasada única unificada: tokens, límites y actividad de una sesión de Codex."""
    path = os.fspath(path)
    records = []
    last_limits = None
    previous_total = 0
    previous = {}
    model, cwd, account, session_id = "gpt", "", None, utils.private_text(Path(path).stem)
    subagent, events, compacted = False, {}, 0
    own_header, parent = False, None
    malformed = False
    log_key = path + "#sesion"
    try:
        with open(path, "rb") as handle:
            prior = utils.resume_log(handle, log_key)
            if prior:
                (records, last_limits, account, session_id, model, cwd,
                 previous_total, previous, subagent, events, compacted, own_header, parent) = prior
                records = records.copy()
                events = events.copy()
            for raw in handle:
                has_turn = b'"turn_context"' in raw
                has_meta = b'"session_meta"' in raw
                has_tok = b'"token_count"' in raw
                has_item = b"item_completed" in raw
                has_comp = b'"compacted"' in raw
                has_lim = b'"rate_limits"' in raw
                if not (has_turn or has_meta or has_tok or has_item or has_comp or has_lim):
                    continue
                row = utils.json_object(raw)
                if row is None:
                    if has_turn or has_meta or has_tok:
                        malformed = True
                    continue
                payload = row.get("payload")
                if not isinstance(payload, dict):
                    if has_turn or has_meta or has_tok:
                        malformed = True
                    continue
                shape = row.get("type")
                if shape == "turn_context":
                    model = utils.safe_label(payload.get("model")) or model
                    cwd = utils.safe_label(payload.get("cwd")) or cwd
                    continue
                if shape == "session_meta":
                    header_id = utils.safe_label(payload.get("id"))
                    if own_header and header_id and header_id != session_id:
                        # Un subagente (o una sesión bifurcada) copia detrás de su cabecera la de la sesión de la que
                        # sale. No es la suya: con ella pasaba por una copia de la principal y sus tokens se perdían.
                        parent = parent or header_id
                        account = account or utils.safe_label(payload.get("creator_account_id"))
                        continue
                    own_header = True
                    account = utils.safe_label(payload.get("creator_account_id")) or account
                    session_id = header_id or session_id
                    cwd = utils.safe_label(payload.get("cwd")) or cwd
                    source = payload.get("source")
                    subagent = subagent or (isinstance(source, dict) and "subagent" in source)
                    continue
                moment = utils.parse_time(row.get("timestamp"))
                epoch = int(moment.timestamp()) if moment else None
                if shape == "compacted":
                    if epoch is not None:
                        subagent, compacted = _ingest_codex_activity(shape, payload, epoch, events, subagent, compacted)
                    else:
                        compacted += 1
                    continue
                if has_item or has_lim:
                    if epoch is not None:
                        subagent, compacted = _ingest_codex_activity(shape, payload, epoch, events, subagent, compacted, cwd)
                if payload.get("type") != "token_count":
                    continue
                info = payload.get("info")
                usage = info.get("total_token_usage") if isinstance(info, dict) else None
                if isinstance(usage, dict):
                    counts = utils.token_values(usage, _CODEX_ALL_KEYS)
                    if counts is None:
                        malformed = True
                    elif moment and counts["total_tokens"] > previous_total:
                        total = counts["total_tokens"] - previous_total
                        delta = {key: counts[key] - previous.get(key, 0) for key in _CODEX_USAGE_KEYS}
                        breakdown = None
                        if all(delta[key] >= 0 for key in _CODEX_USAGE_KEYS):
                            cw = delta["cache_write_input_tokens"]
                            cr = delta["cached_input_tokens"]
                            if (delta["input_tokens"] + delta["output_tokens"] == total
                                    and cr + cw <= delta["input_tokens"]):
                                breakdown = (delta["input_tokens"] - cr - cw, delta["output_tokens"], cr, cw)
                            elif (cw > 0 and delta["input_tokens"] + delta["output_tokens"] + cw == total
                                  and cr <= delta["input_tokens"]):
                                breakdown = (delta["input_tokens"] - cr, delta["output_tokens"], cr, cw)
                        records.append((utils.local_day_epoch(epoch), utils.family_of(model, "openai"), "Codex", model,
                                        total, cwd, breakdown, epoch))
                        previous_total, previous = counts["total_tokens"], counts
                limits = payload.get("rate_limits")
                if isinstance(limits, dict) and moment:
                    windows = {
                        slot: _session_window(part, epoch)
                        for slot in ("primary", "secondary")
                        if isinstance((part := limits.get(slot)), dict)
                    }
                    if windows and (last_limits is None or epoch >= last_limits[0]):
                        last_limits = (float(epoch), windows)
            if malformed and not records and not last_limits:
                return None
            utils.mark_log(handle, log_key, (records, last_limits, account, session_id, model, cwd,
                                             previous_total, previous, subagent, events, compacted, own_header, parent))
    except OSError:
        return None
    return (records, last_limits, account, session_id), (subagent, _finalize_codex_events(events)), parent


def parse_codex_file(path: str):
    """Registros de tokens y el último aviso de límites de una sesión de Codex."""
    result = parse_codex_session(path)
    return result[0] if result is not None else None


def parse_codex_activity(path: str):
    """Actividad de una sesión de Codex: prompts, herramientas, MCP, archivos, compactaciones y límites agotados."""
    result = parse_codex_session(path)
    return result[1] if result is not None else None


# version=2: reinicios relativos («resets_in_seconds»). version=3: carpeta en las llamadas a MCP. version=4: los subagentes
# conservan su propia sesión. Solo se vuelve a leer Codex, no toda la caché.
codex_session_files = utils.FileCache(parse_codex_session, version=4)
codex_files = utils.FileCache(parse_codex_file, version=4)
codex_activity_files = utils.FileCache(parse_codex_activity, version=4)


def jwt_claims(token: str) -> dict:
    if not isinstance(token, str):
        return {}
    try:
        part = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return data if isinstance(data, dict) else {}
    except (IndexError, ValueError, TypeError):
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
            found = {"account": tokens.get("account_id") or auth.get("chatgpt_account_id"),
                     "email": claims.get("email"), "plan": auth.get("chatgpt_plan_type")}
            info.update({name: value for name, value in found.items() if isinstance(value, str) and value})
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
        raw_used = part.get("used_percent")
        if raw_used is None or isinstance(raw_used, bool):
            continue
        try:
            used = float(raw_used)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(used):
            continue
        raw_minutes = part.get("window_minutes")
        if raw_minutes is None:
            minutes = 0
        elif isinstance(raw_minutes, bool) or not isinstance(raw_minutes, (int, float)) or not math.isfinite(raw_minutes):
            continue
        else:
            minutes = int(raw_minutes)
        resets = part.get("resets_at")
        # Por duración, no por posición: en el plan gratuito la semana llega en "primary". Con margen:
        # algunas versiones dan 299 o 10079 minutos y la ventana salía como «299 min», sin su lugar.
        label = ("5 hours" if 290 <= minutes <= 310 else "weekly" if 9900 <= minutes <= 10300
                 else "monthly" if minutes >= 40000 else f"{minutes} min")
        if label in ("5 hours", "weekly"):
            minutes = 300 if label == "5 hours" else 10080
        windows.append(utils.window(label, minutes * 60, used, resets))
    return windows


# Nombres de los planes como los enseña Codex. Uno desconocido se muestra tal cual, sin precio.
CODEX_PLANS = {"free": "Free", "go": "Go", "plus": "Plus", "prolite": "Pro 100", "pro": "Pro 200", "promax": "Pro 500",
               "team": "Business", "self_serve_business_usage_based": "Business", "self_serve_business_prolite": "Business Premium",
               "business": "Enterprise", "enterprise": "Enterprise", "edu": "Edu"}


def plan_name(plan) -> str | None:
    text = plan.strip().lower() if isinstance(plan, str) else ""
    return CODEX_PLANS.get(text) or text.replace("_", " ").title() or None


_codex_live_cache: dict = {"at": 0.0, "value": {}}


def codex_live_windows(body) -> list:
    """Ventanas de la respuesta de `wham/usage`. Una con otra forma se descarta sin perder las demás."""
    limits = body.get("rate_limit") if isinstance(body, dict) else None
    windows = []
    for slot in ("primary_window", "secondary_window"):
        part = limits.get(slot) if isinstance(limits, dict) else None
        if not isinstance(part, dict) or not quota.is_number(part.get("used_percent")):
            continue
        raw_seconds = part.get("limit_window_seconds")
        seconds = int(raw_seconds) if quota.is_number(raw_seconds) else 0
        if 17400 <= seconds <= 18600:
            seconds = 18000
        elif 594000 <= seconds <= 618000:
            seconds = 604800
        label = ("5 hours" if seconds == 18000 else "weekly" if seconds == 604800
                 else "monthly" if seconds >= 2400000 else f"{seconds // 60} min")
        windows.append(utils.window(label, seconds, part["used_percent"], part.get("reset_at")))
    return windows


def codex_live_limits(force: bool) -> dict:
    """Límites de cada cuenta de ChatGPT consultados en vivo (como TokenTracker). Incluyen lo
    que gastes en otros ordenadores. Si una sesión ya caducó, renew_codex() la renueva y la
    guarda en su auth.json, como haría Codex."""
    profiles = [p for p in codex_profiles() if p["account"]]

    def stamps():
        return [(p["account"], str(p["dir"]), utils.file_stamp(p["dir"] / "auth.json")) for p in profiles]

    signature = stamps()
    if _codex_live_cache.get("profiles") == signature and 0 <= time.time() - _codex_live_cache["at"] < (30 if force else 120):
        return _codex_live_cache["value"]

    def query(prof):
        try:
            file = prof["dir"] / "auth.json"
            if not utils.local_source(file, root=prof["dir"]):
                return None
            parsed_auth = json.loads(file.read_text(encoding="utf-8"))
            tokens = parsed_auth.get("tokens") if isinstance(parsed_auth, dict) else None
            if not isinstance(tokens, dict):
                return None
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
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
            return None
        windows = codex_live_windows(body)
        return (account, windows) if windows else None

    by_account: dict[str, list] = {}
    for prof in profiles:
        by_account.setdefault(prof["account"], []).append(prof)

    def first_answer(candidates):
        # La misma cuenta puede estar en dos perfiles: si la sesión de uno ha caducado, vale la del otro.
        return next((found for prof in candidates
                     if (found := utils.safe("cuenta de Codex", None, query, prof))), None)

    with ThreadPoolExecutor(max_workers=6) as pool:
        live = dict(item for item in pool.map(first_answer, by_account.values()) if item)
    # La firma se toma después: si se ha renovado algún auth.json, la siguiente lectura no repite la consulta.
    _codex_live_cache.update(at=time.time(), value=live, profiles=stamps())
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


def _without_copied(rows, parent_rows):
    """Quita los consumos que una sesión bifurcada trae copiados del principio de la sesión de la que sale."""
    copied = 0
    for own, other in zip(rows, parent_rows):
        if own[4] != other[4] or own[6] != other[6]:
            break
        copied += 1
    return rows[copied:] if copied else rows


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
                    profile_mod.activity_meta(row[7] if len(row) > 7 else None, session_key, breakdown, subagent,
                                              row[8] if len(row) > 8 else 1)))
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
    all_paths = [path for _, paths in sessions for path, _ in paths]
    failed = codex_session_files.has_failures(all_paths)
    with codex_files.lock:
        with codex_session_files.lock:
            codex_files.failures = set(codex_session_files.failures)
    if failed:
        _codex_memo.key = None
    tiles = codex_tiles(profiles, labels, newest, live.result() if hasattr(live, "result") else live)
    return records, tiles, accounts


def _codex_history_groups(sessions: dict, activity: dict, places: dict) -> dict:
    """Lo que hay que guardar de cada sesión de Codex. Sus copias ya se han reducido a una."""
    groups = {}
    for session_id, (records, account) in sessions.items():
        subagent, events = activity.get(session_id, (False, {}))
        rows = [(account, row[7], row[1], row[3], row[5], row[4], row[6], "", subagent) for row in records if len(row) > 7]
        if rows or events:
            groups[frozenset((history.mark(session_id),))] = (
                places.get(session_id) or {""}, rows,
                [(account, kind, epoch, extra, subagent) for (kind, _), (epoch, extra) in events.items()])
    return groups


_archived: dict = {}  # grupo → (zona, filas guardadas, filas de Codex, ¿subagente?)


def _archived_rows(gid: str, rows: list) -> list:
    """Filas guardadas con la forma de las del lector. La misma lista mientras no cambien: así no se recalculan."""
    hit = _archived.get(gid)
    if hit is None or hit[0] != utils._zone or hit[1] is not rows:
        hit = _archived[gid] = (utils._zone, rows, [
            (utils.local_day_epoch(moment), family, "Codex", model, tokens, cwd, breakdown, moment, times)
            for _, moment, family, model, cwd, tokens, breakdown, _, _, times in rows], bool(rows and rows[0][8]))
    return hit[2]


def _archived_subagent(gid: str) -> bool:
    return bool(_archived.get(gid) and _archived[gid][3])


def codex_history(profiles, files, image_files):
    names = {p["account"]: p for p in profiles if p["account"]}
    sessions, newest, copies, parents = {}, {}, {}, {}
    archived_events = []
    active_scores, active_parts = {}, {}
    use_split_caches = (
        getattr(codex_files.get, "__func__", None) is not utils.FileCache.get
        or getattr(codex_activity_files.get, "__func__", None) is not utils.FileCache.get
    )
    for default_account, paths in files:
        for path, stamp in paths:
            if use_split_caches:
                parsed = codex_files.get(path, stamp)
                if not parsed:
                    continue
                records, limits, account, session_id = parsed
                act = codex_activity_files.get(path, stamp)
            else:
                parsed = codex_session_files.get(path, stamp)
                if not parsed:
                    continue
                (records, limits, account, session_id), act, parent = parsed
                if parent:
                    parents[session_id] = parent
            # Primero el historial más íntegro; mtime/ruta solo desempatan copias equivalentes.
            score = (*_copy_score(path, records, active_scores),
                     len(records), account is not None, stamp[0] if stamp else 0, str(path))
            copies.setdefault(session_id, []).append((score, records, limits, account, default_account, act))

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
    originals = {session_id: sessions[session_id][0] for session_id in sessions}
    for session_id, parent in parents.items():
        if parent in originals:
            records, account = sessions[session_id]
            sessions[session_id] = (_without_copied(records, originals[parent]), account)
    places: dict = {}
    for _, paths in files:
        for path, stamp in paths:
            parsed = codex_session_files.get(path, stamp) if not use_split_caches else None
            if parsed:
                places.setdefault(parsed[0][3], set()).add(history.place("codex", path))
    live, current, acts = {history.mark(session_id) for session_id in sessions}, dict(sessions), dict(activity)
    if not use_split_caches:
        history.later("codex", lambda: (_codex_history_groups(current, acts, places), live))
    for gid, rows, events in history.absent("codex", live):
        owner = next((row[0] for row in (*rows, *events)), None)
        sessions["historial:" + gid] = (_archived_rows(gid, rows), owner)
        archived_events.append((owner, gid, events))
    accounts = {a for _, a in sessions.values()} | set(names)
    several = len([a for a in accounts if a]) > 1

    for prof in profiles:
        if prof.get("account") and prof.get("email"):
            state.set_account_name(prof["account"], prof["email"])

    def label(account):
        email = (names.get(account) or {}).get("email") or state.get_account_name(account)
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
        if session_id.startswith("historial:") and records:
            subagent = _archived_subagent(session_id[10:])
        for (kind, uid), (epoch, extra) in events.items():
            codex_events.append((tool, kind, epoch, extra, f"{session_id}:{uid}", subagent))
        if records:
            output, partial = _session_part(session_id, records, tool, subagent, today, cutoff, active_parts)
            out.extend(output)
            entry = summary.setdefault(account, {"service": "Codex", "account": account, "name": display_labels[account],
                                                 "stream": tool,
                                                 "plan": plan_name((names.get(account) or {}).get("plan")), "models": {}})
            _merge_stats(entry, partial)
    for account, gid, events in archived_events:
        tool = f"Codex · {display_labels[account]}" if several or account in custom_accounts else "Codex"
        codex_events.extend((tool, event[1], event[2], history.event_extra(event), f"{gid}:{i}", bool(event[6]), event[7])
                            for i, event in enumerate(events))
    # No conservar cuentas desvinculadas, archivos rotados ni sesiones desaparecidas.
    _codex_scores.clear()
    _codex_scores.update(active_scores)
    _codex_parts.clear()
    _codex_parts.update(active_parts)
    for account, days in images.items():
        # Una cuenta que solo ha generado imágenes también aparece, aunque no tenga tokens.
        entry = summary.get(account) or summary.setdefault(account, {
            "service": "Codex", "account": account, "name": display_labels.get(account) or label(account),
            "plan": plan_name((names.get(account) or {}).get("plan")), "today": 0, "days30": 0, "total": 0,
            "cost": 0.0, "cost30": 0.0, "costToday": 0.0, "first": min(days), "last": max(days), "models": {}})
        entry["images"] = {"total": len(days), "days30": sum(d >= cutoff for d in days),
                           "today": sum(d == today for d in days)}

    utils._activity["codex"] = codex_events
    accounts_out = []
    for entry in sorted(summary.values(), key=lambda e: -e["total"]):
        display_models: dict[str, int] = {}
        for m, t in entry["models"].items():
            shown = profile_mod.model_display(m)
            display_models[shown] = display_models.get(shown, 0) + t
        top = sorted(display_models.items(), key=lambda kv: -kv[1])[:3]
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
                "plan": plan_name(meta.get("plan"))}
        opener = profiles_cli.tool_to_open("codex", meta.get("dir"))
        if opener:
            tile["open"] = opener
        limits = newest.get(account)
        if account in live:
            tile["windows"] = live[account]  # en vivo: toda la cuenta, también otros ordenadores
        elif not limits:
            tile.update(status="paused", error="Usa Codex con esta cuenta para ver sus límites")
        else:
            # Una ventana cuya hora ya pasó se ha reiniciado: antes el último «97 % usado» se quedaba para siempre.
            now = dt.datetime.now(dt.timezone.utc)
            tile["windows"] = [dict(w, usedPercent=0.0, resetsAt=None, wasReset=True)
                               if (reset := utils.parse_time(w["resetsAt"])) and reset <= now else w
                               for w in codex_windows(limits[1])]
            tile["cachedAt"] = utils.iso(utils.parse_time(limits[0]))
            tile["source"] = "session"
        tiles.append(tile)
    return tiles
