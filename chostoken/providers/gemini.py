"""Lectores de la app de Gemini (macOS) y de Gemini CLI (registros, actividad y cuotas)."""

from __future__ import annotations

import collections
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import glob
import hashlib
import http.client
from itertools import chain
import json
import mmap
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from chostoken import impact, pricing, profile as profile_mod, profiles_cli, quota as quota_mod, state, utils

# ---------------------------------------------------------------- App de Gemini (macOS)
#
# La app de Gemini no guarda tokens ni cuotas en números, pero sí deja rastro de lo que
# genera. Vídeos y música: en sus registros de diagnóstico ("VideoGeneration: Polling
# complete"). Imágenes: cada imagen nueva se descarga una vez desde lh3…/gg-dl/<id>. Límites:
# "CheckModeFeatureQuota: N modes disabled, M actions disabled". Como la app borra registros
# y caché antiguos, lo que vemos se apunta en .ai-usage-state.json y no se pierde.

GEMINI_APP_CACHE = utils.HOME / "Library" / "Caches" / "com.google.GeminiMacOS"
_GEMINI_MEDIA = (("video", re.compile(r"VideoGeneration: Polling complete")),
                 ("music", re.compile(r"(?:Music|Audio)Generation: Polling complete")))
_QUOTA_INLINE = re.compile(r"CheckModeFeatureQuota:\s*(\d+) modes disabled,\s*(\d+) actions disabled")


def log_time(line: str) -> str | None:
    """«20261212-123622.233 …» → «2026-12-12T12:36:22» (hora local)."""
    if len(line) < 15 or line[8] != "-" or not line[:8].isdigit() or not line[9:15].isdigit():
        return None
    return f"{line[0:4]}-{line[4:6]}-{line[6:8]}T{line[9:11]}:{line[11:13]}:{line[13:15]}"


def parse_gemini_app_log(path: str) -> dict | None:
    events: dict = {"video": [], "music": [], "quota": []}
    pending_quota = None
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                when = log_time(line)
                if pending_quota is not None and not when:
                    # El aviso de cuota normal ocupa varias líneas: «N modes disabled,» / «M actions disabled».
                    pending_quota["text"] += " " + line.strip()
                    numbers = re.findall(r"(\d+) (?:modes|actions) disabled", pending_quota["text"])
                    if len(numbers) == 2:
                        events["quota"].append((pending_quota["when"], int(numbers[0]), int(numbers[1])))
                        pending_quota = None
                    continue
                pending_quota = None
                if not when:
                    continue
                for kind, pattern in _GEMINI_MEDIA:
                    if pattern.search(line):
                        events[kind].append(when)
                if "CheckModeFeatureQuota" in line and "QuotaEnforcementServiceImpl" in line:
                    inline = _QUOTA_INLINE.search(line)
                    if inline:
                        events["quota"].append((when, int(inline.group(1)), int(inline.group(2))))
                    elif line.rstrip().endswith("CheckModeFeatureQuota:"):
                        pending_quota = {"when": when, "text": ""}
    except OSError:
        return None
    return events


gemini_app_logs = utils.FileCache(parse_gemini_app_log)


def gemini_app_images() -> dict[str, str]:
    """Imágenes generadas que la app ha descargado: id → día (de su caché de red)."""
    found: dict[str, str] = {}
    database = GEMINI_APP_CACHE / "Cache.db"
    if not utils.safe_sqlite_source(database, root=GEMINI_APP_CACHE):
        return found
    connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    try:
        rows = connection.execute(
            "select request_key, time_stamp from cfurl_cache_response "
            "where request_key like '%googleusercontent.com/gg-dl/%'").fetchall()
    finally:
        connection.close()
    for url, stamp in rows:
        image_id = url.split("/gg-dl/", 1)[1].split("=", 1)[0].split("?", 1)[0]
        if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
            moment = utils.parse_time(stamp)
        elif stamp:
            text = str(stamp).strip().replace(" ", "T")
            if not text.endswith(("Z", "z")) and not re.search(r"[+-]\d{2}:?\d{2}$", text):
                text += "Z"
            moment = utils.parse_time(text)
        else:
            moment = None
        day = utils.local_day(moment) if moment else dt.date.today().isoformat()
        key = image_id[:40]
        if key not in found or day < found[key]:
            found[key] = day
    return found


_gemini_images = utils.LastResult()


def gemini_image_reference(image_id):
    """Deduplica sin almacenar el identificador original de una imagen."""
    if re.fullmatch(r"h1:[0-9a-f]{64}", image_id):
        return image_id
    return "h1:" + hashlib.sha256(image_id.encode()).hexdigest()


def gemini_image_history(values):
    """Migra claves antiguas sin volver a contar el mismo registro."""
    result = {}
    if isinstance(values, dict):
        for image_id, day in values.items():
            if isinstance(image_id, str) and isinstance(day, str):
                key = gemini_image_reference(image_id)
                result[key] = min(result.get(key, day), day)
    return result


def gemini_app_data() -> tuple[list, dict | None]:
    """Tarjeta y resumen de la app de Gemini: imágenes, vídeos, música y límites."""
    if utils.SYSTEM != "Darwin" or not GEMINI_APP_CACHE.exists():
        return [], None
    previous = state.load_state().get("geminiApp")
    previous = previous if isinstance(previous, dict) else {}
    memory = {kind: dict(previous[kind]) if isinstance(previous.get(kind), dict) else {}
              for kind in ("image", "video", "music")}
    image_keys = gemini_image_history(memory["image"])
    changed = image_keys != memory["image"]
    memory["image"] = image_keys
    quota = []
    counts = collections.Counter()
    logs = GEMINI_APP_CACHE / "Logs"
    paths = sorted((entry.path, stamp) for entry, stamp in utils.local_entries(logs, endings=(".log",))) \
        if utils.local_source(logs, root=GEMINI_APP_CACHE) else []
    for path, stamp in paths:
        events = gemini_app_logs.get(path, stamp) or {}
        for kind in ("video", "music"):
            for when in events.get(kind, []):
                counts[kind, when] += 1
                n = counts[kind, when]
                key = when if n == 1 else f"{when}#{n}"
                if key not in memory[kind]:
                    memory[kind][key] = when[:10]
                    changed = True
        quota += events.get("quota", [])
    gemini_app_logs.has_failures(path for path, _ in paths)
    stamp = utils.file_stamp(GEMINI_APP_CACHE / "Cache.db")
    images = utils.safe("imágenes de la app de Gemini", {}, _gemini_images.get, stamp, gemini_app_images)
    for image_id, day in images.items():
        key = gemini_image_reference(image_id)
        if key not in memory["image"]:
            memory["image"][key] = day
            changed = True
    if changed:
        def merge_history(prev):
            prev = prev if isinstance(prev, dict) else {}
            merged = {}
            for kind, events in memory.items():
                current = prev.get(kind)
                current = current if isinstance(current, dict) else {}
                if kind == "image":
                    merged[kind] = gemini_image_history({**current, **events})
                else:
                    merged[kind] = {**current, **events}
            return merged
        if state.update_state("geminiApp", merge_history) and not state._state_read_only:
            memory = state.load_state().get("geminiApp") or memory

    today = dt.date.today().isoformat()
    cutoff = utils.period_start()
    stats = {}
    for kind in ("image", "video", "music"):
        days = list(memory[kind].values())
        months: dict[str, int] = {}
        for day in days:
            months[day[:7]] = months.get(day[:7], 0) + 1
        stats[kind] = {"total": len(days), "today": sum(d == today for d in days),
                       "days30": sum(d >= cutoff for d in days), "last": max(days, default=None),
                       "months": months}
    latest = max(quota, default=None)
    blocked = bool(latest and latest[0][:10] == today and (latest[1] or latest[2]))
    tile = {"name": "Gemini", "status": "ok", "windows": [], "layout": "app", "stats": stats,
            "limitReached": blocked, "limitCheckedAt": latest[0] if latest else None}
    summary = dict(stats, imagesSince=min(memory["image"].values(), default=None))
    return [tile], summary


# ---------------------------------------------------------------- Gemini CLI
#
# Tokens: ~/.gemini/tmp/<proyecto>/chats/session-*.json(l), cada respuesta de
# Gemini trae "tokens" y "model". Cuota: la misma consulta que usa TokenTracker
# (loadCodeAssist + retrieveUserQuota) con la sesión de ~/.gemini/oauth_creds.json.

def gemini_messages(path: str) -> list | None:
    """Mensajes de una sesión en streaming; None indica que conviene volver a leer."""
    if str(path).lower().endswith(".json"):
        try:
            with open(path, "rb") as handle:
                row = json.load(handle)
        except (OSError, ValueError, TypeError):
            return None
        messages = row.get("messages") if isinstance(row, dict) else None
        return messages if isinstance(messages, list) else None
    messages = []
    malformed = False
    try:
        with open(path, "rb") as handle:
            for line in handle:
                if not line.strip():
                    continue
                row = utils.json_object(line)
                if row is None:
                    malformed = True
                    continue
                patch = row.get("$set")
                if isinstance(patch, dict) and isinstance(patch.get("messages"), list):
                    messages += patch["messages"]
                elif row.get("type") and row.get("id"):
                    messages.append(row)
    except OSError:
        return None
    return None if malformed and not messages else messages


def gemini_project(path: str) -> str:
    """~/.gemini/tmp/<proyecto>/.project_root guarda la carpeta real del proyecto."""
    root = Path(path).parent.parent
    try:
        file = root / ".project_root"
        is_safe = utils.local_source(file, root=root)
        return (file.read_text(encoding="utf-8", errors="replace").strip() or root.name) if is_safe else root.name
    except OSError:
        return root.name


GEMINI_EDIT_TOOLS = {"write_file", "replace", "edit", "write", "edit_file"}


def _gemini_tokens(message, path, project, seen, moment):
    if not isinstance(message.get("tokens"), dict):
        return True
    counts = utils.token_values(message["tokens"], ("input", "output", "thoughts", "tool", "total", "cached"))
    if counts is None or not moment:
        return False
    output = counts["output"] + counts["thoughts"]
    # toolUsePromptTokenCount corresponde a la entrada.
    input_tokens = counts["input"] + counts["tool"]
    total = max(counts["total"], input_tokens + output)
    if total <= 0:
        return True
    model = utils.safe_label(message.get("model")) or "gemini"
    breakdown = None
    if total == input_tokens + output and counts["cached"] <= counts["input"]:
        breakdown = (input_tokens - counts["cached"], output, counts["cached"], 0)
    identifier = utils.stable_event_id(message.get("id")) or f"{state.profile_key(path)}:{len(seen)}"
    if identifier not in seen or seen[identifier][4] <= total:
        epoch = int(moment.timestamp())
        seen[identifier] = (utils.local_day_epoch(epoch), utils.family_of(model, "gemini"), "Gemini CLI", model,
                            total, project, breakdown, epoch)
    return True


def _gemini_event(message, path, index, events, moment):
    if not moment:
        return
    epoch = int(moment.timestamp())
    uid = utils.stable_event_id(message.get("id")) or f"{state.profile_key(path)}:{index}"
    content = message.get("content")
    if isinstance(content, list):  # Gemini guarda partes {"text": ...} sin tipo
        content = " ".join(part["text"] for part in content if isinstance(part, dict) and isinstance(part.get("text"), str))
    if message.get("type") == "user" and utils.prompt_text(content):
        events[("p", uid)] = (epoch, None)
    calls = message.get("toolCalls")
    for number, call in enumerate(calls if isinstance(calls, list) else ()):
        if not isinstance(call, dict):
            continue
        name = utils.safe_label(call.get("name")) or "herramienta"
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        target = utils.file_mark(args.get("file_path") or args.get("absolute_path")) if name in GEMINI_EDIT_TOOLS else None
        events[("t", utils.stable_event_id(call.get("id")) or f"{uid}:{number}")] = (epoch, (name, None, (target,) if target else ()))


def parse_gemini_session(path: str):
    """Una lectura para tokens y actividad. Solo se recuerdan resúmenes; nunca mensajes."""
    path = os.fspath(path)
    project = utils.safe_label(gemini_project(path))
    seen, events = {}, {}
    count = 0
    malformed = False

    def add(message):
        nonlocal count, malformed
        if isinstance(message, dict):
            moment = utils.parse_time(message.get("timestamp"))
            if not _gemini_tokens(message, path, project, seen, moment):
                malformed = True
            _gemini_event(message, path, count, events, moment)
        count += 1

    try:
        if str(path).lower().endswith(".json"):
            messages = gemini_messages(path)
            if messages is None:
                return None
            for message in messages:
                add(message)
        else:
            key = path + "#gemini"
            with open(path, "rb") as handle:
                prior = utils.resume_log(handle, key)
                if prior and prior[0] == project:
                    # No mutar las filas de la instantánea anterior.
                    seen, events, count = prior[1].copy(), prior[2].copy(), prior[3]
                else:
                    handle.seek(0)
                bad_line = False
                for line in handle:
                    if not line.strip():
                        continue
                    row = utils.json_object(line)
                    if row is None:
                        bad_line = True
                        continue
                    patch = row.get("$set")
                    if isinstance(patch, dict) and isinstance(patch.get("messages"), list):
                        # $set sustituye la lista completa de mensajes: reiniciar para no duplicar sin id.
                        seen.clear()
                        events.clear()
                        count = 0
                        for message in patch["messages"]:
                            add(message)
                    elif row.get("type") and row.get("id"):
                        add(row)
                if (bad_line and not count) or (malformed and not seen):
                    return None
                utils.mark_log(handle, key, (project, seen, events, count))
    except OSError:
        return None
    return None if malformed and not seen else (seen, events)


def parse_gemini_file(path: str):
    result = parse_gemini_session(path)
    return result[0] if result is not None else None


def parse_gemini_activity(path: str):
    result = parse_gemini_session(path)
    return result[1] if result is not None else None


gemini_files = utils.FileCache(parse_gemini_session)
# Se conserva el lector público de actividad. El recolector no abre el archivo dos veces.


def gemini_profiles():
    yield utils.GEMINI_DIR, "Gemini CLI"
    detached = state.unlinked_profiles()
    for folder in sorted(utils.profile_candidates(utils.HOME, ".chostoken")):
        label = state.profile_label(folder, "chostoken")
        if label and utils.local_source(folder / ".gemini") and state.profile_linked("gemini", folder, detached) :
            yield folder / ".gemini", "Gemini CLI · " + label.capitalize()


_gemini_memo = utils.LastResult()


def gemini_session_files(root, name):
    for path, stamp, marker in utils.inventory("Gemini CLI", root, "sessions",
                                               lambda: _gemini_session_files(root), lambda row: row[0]):
        yield name, path, stamp, marker


def _gemini_session_files(root):
    """Detecta sesiones nuevas en cada pasada y consulta .project_root una vez por proyecto."""
    folder = root / "tmp"
    if not utils.local_source(folder, root=root):
        return
    for project, _ in utils.local_entries(folder, directories=True, hidden=True):
        chats = os.path.join(project.path, "chats")
        try:
            info = os.lstat(chats)
        except OSError as exc:
            utils._inventory_error(exc, chats)
            continue
        if utils.is_reference(info) or not stat.S_ISDIR(info.st_mode):
            continue
        project_stamp = None
        try:
            marker = os.lstat(os.path.join(project.path, ".project_root"))
            if not utils.is_reference(marker) and stat.S_ISREG(marker.st_mode):
                project_stamp = (marker.st_mtime, marker.st_size)
        except (FileNotFoundError, NotADirectoryError):
            pass
        except OSError as exc:
            utils._inventory_error(exc, chats)
            continue
        for entry, stamp in utils.local_entries(chats, prefix="session-", endings=(".json", ".jsonl")):
            yield entry.path, stamp, project_stamp


def gemini_cli_records() -> list:
    custom_aliases = state.tile_aliases()
    files = []
    profiles = utils.inventory("Gemini CLI", utils.HOME, ("profiles", str(utils.GEMINI_DIR)),
                               gemini_profiles, lambda pair: str(pair[0]))
    detached = state.unlinked_profiles()
    for root, default_name in profiles:
        if root != utils.GEMINI_DIR and not state.profile_linked("gemini", root.parent, detached):
            continue
        tkey = state.tile_key("gemini-cli", root)
        custom = custom_aliases.get(tkey)
        display_name = state.format_tile_name(default_name, custom, "gemini") if custom else default_name
        files.extend(gemini_session_files(root, display_name))

    def build():
        merged, events = {}, {}
        for name, path, stamp, project_stamp in files:
            parsed = gemini_files.get(path, (stamp, project_stamp)) if stamp else None
            if parsed is None:
                continue
            records, actions = parsed
            for key, record in records.items():
                identity = (name, key)
                if identity not in merged or merged[identity][1][4] <= record[4]:
                    merged[identity] = (profile_mod.activity_session(f"gemini:{path}"), record)
            for (kind, uid), (epoch, extra) in actions.items():
                events[(name, kind, uid)] = (name, kind, epoch, extra, f"{path}:{uid}", False)
        utils._activity["gemini"] = list(events.values())
        out = []
        for (name, _), (session_key, record) in merged.items():
            day, family, _, model, total, project, breakdown = record[:7]
            out.append((day, family, name, model, total, project, pricing.cost_of(model, breakdown),
                        impact.impact_of(family, model, breakdown, total),
                        profile_mod.activity_meta(record[7] if len(record) > 7 else None, session_key, breakdown)))
        return out
    result = _gemini_memo.get(files, build)
    if gemini_files.has_failures(path for _, path, stamp, _ in files if stamp):
        _gemini_memo.key = None
    return result


_gemini_cli_cache = {"at": 0.0, "checked": False, "path": None}


def gemini_cli_installed() -> str | None:
    """Carpeta del paquete @google/gemini-cli instalado con npm, si lo hay (cacheado 30 min)."""
    now = time.monotonic()
    if _gemini_cli_cache["checked"] and now - _gemini_cli_cache["at"] < 1800:
        return _gemini_cli_cache["path"]
    found = _find_gemini_cli_package()
    _gemini_cli_cache.update(at=now, checked=True, path=found)
    return found


def _find_gemini_cli_package() -> str | None:
    appdata = os.environ.get("APPDATA", "")
    localappdata = os.environ.get("LOCALAPPDATA", "")
    roots = [
        appdata and os.path.join(appdata, "npm", "node_modules"),
        os.environ.get("NVM_SYMLINK") and os.path.join(os.environ["NVM_SYMLINK"], "node_modules"),
        # pnpm cambia el número de la carpeta global según la versión de su formato (5, 6…): se aceptan todas.
        *(glob.glob(os.path.join(os.environ["PNPM_HOME"], "global", "*", "node_modules"))
          if os.environ.get("PNPM_HOME") else ()),
        *(glob.glob(os.path.join(localappdata, "pnpm", "global", "*", "node_modules")) if localappdata else ()),
        *glob.glob(str(utils.HOME / "Library" / "pnpm" / "global" / "*" / "node_modules")),
        *glob.glob(str(utils.HOME / ".local" / "share" / "pnpm" / "global" / "*" / "node_modules")),
        "/opt/homebrew/lib/node_modules", "/usr/local/lib/node_modules",
        *glob.glob(str(utils.HOME / ".nvm" / "versions" / "node" / "*" / "lib" / "node_modules")),
        *glob.glob(str(utils.HOME / ".volta" / "tools" / "image" / "packages" / "@google" / "gemini-cli" / "lib" / "node_modules")),
        *glob.glob(str(utils.HOME / "scoop" / "persist" / "nodejs*" / "bin" / "node_modules")),
    ]
    binary = (shutil.which("gemini.cmd") or shutil.which("gemini")) if utils.SYSTEM == "Windows" else shutil.which("gemini")
    if binary:
        real = os.path.realpath(binary)
        roots.insert(0, os.path.join(os.path.dirname(real), "node_modules"))
        roots.insert(0, os.path.join(os.path.dirname(os.path.dirname(real)), "lib", "node_modules"))
        parent3 = os.path.dirname(os.path.dirname(os.path.dirname(real)))
        roots.insert(0, parent3)
        roots.insert(0, os.path.dirname(parent3))
    for root in filter(None, roots):
        package = os.path.join(root, "@google", "gemini-cli")
        if os.path.isdir(package):
            return package
    return None


def gemini_oauth_client(package: str) -> tuple[str, str] | None:
    """El cliente OAuth público que trae Gemini CLI (para renovar su sesión)."""
    candidates = glob.glob(os.path.join(package, "bundle", "*.js")) + [os.path.join(
        package, "node_modules", "@google", "gemini-cli-core", "dist", "src", "code_assist", "oauth2.js")]
    for path in candidates:
        try:
            # El paquete puede ocupar decenas de MB. Buscar en bytes evita decodificarlo entero.
            with open(path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as source:
                cid = re.search(rb"OAUTH_CLIENT_ID\s*=\s*['\"]([^'\"]+)", source)
                secret = re.search(rb"OAUTH_CLIENT_SECRET\s*=\s*['\"]([^'\"]+)", source)
                if cid and secret:
                    return cid.group(1).decode(), secret.group(1).decode()
        except (OSError, ValueError):
            continue
    return None


def google_post(url: str, body: bytes, headers: dict) -> tuple[int, dict]:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")

    def as_dict(raw):
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}

    try:
        with utils.open_provider_request(request) as response:
            return response.status, as_dict(response.read())
    except urllib.error.HTTPError as error:
        try:
            return error.code, as_dict(error.read())
        except (ValueError, OSError):
            return error.code, {}
        finally:
            error.close()
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
        return 0, {}


def gemini_needs_license(body: dict) -> bool:
    """True si un 403 de Code Assist indica que falta licencia, no que la sesión sea mala."""
    error = body.get("error") if isinstance(body, dict) else None
    details = error.get("details") if isinstance(error, dict) else None
    return any(isinstance(item, dict) and item.get("reason") == "SUBSCRIPTION_REQUIRED"
               for item in (details if isinstance(details, list) else ()))


_gemini_caches = {}
_gemini_locks: dict = {}
_gemini_locks_guard = threading.Lock()


def gemini_cli_limits(force: bool) -> list:
    package = gemini_cli_installed()

    def query(item):
        root, name = item
        creds = root / "oauth_creds.json"
        with _gemini_locks_guard:
            lock = _gemini_locks.setdefault(root, threading.Lock())
        # Una consulta por perfil a la vez: el token renovado solo vive en esta caché, así que
        # una segunda consulta simultánea vería «renovación reciente» sin token y pediría
        # iniciar sesión. Esperando, reutiliza el resultado recién obtenido.
        with lock:
            stamp = utils.file_stamp(creds)
            cache = _gemini_caches.setdefault(root, {})
            if cache.get("stamp") != stamp:
                cache.clear()
            cached_val = cache.get("value")
            has_error = bool(cached_val and any(t.get("status") == "error" for t in cached_val))
            ttl = 30 if (force or has_error) else 300
            if cached_val is None or time.monotonic() - cache["at"] >= ttl:
                result = gemini_cli_limits_uncached(package, creds, cache, name)
                cache.update(at=time.monotonic(), value=result, stamp=stamp)
            return cache["value"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(chain.from_iterable(pool.map(lambda p: utils.safe("perfil de Gemini", [], query, p),
                                                 gemini_profiles())))


def gemini_cli_limits_uncached(package, creds_file, cache, name) -> list:
    if not package and not creds_file.exists():
        return []
    tile = {"name": name, "key": state.tile_key("gemini-cli", creds_file.parent), "status": "error", "windows": [],
            "layout": "models"}
    opener = profiles_cli.tool_to_open("gemini", creds_file.parent.parent if creds_file.parent != utils.GEMINI_DIR
                                       else utils.GEMINI_DIR)
    if opener:
        tile["open"] = opener
    login_hint = "Abre «gemini» en la terminal e inicia sesión con Google"
    try:
        if not utils.local_source(creds_file, root=creds_file.parent):
            return [dict(tile, error=login_hint)]
        creds = json.loads(creds_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [dict(tile, error=login_hint)]
    if not isinstance(creds, dict):
        return [dict(tile, error=login_hint)]
    token = creds.get("access_token")
    expiry = creds.get("expiry_date")
    if not token or not quota_mod.is_number(expiry) or expiry / 1000 < time.time() + 60:
        # Renovamos solo en memoria: el archivo de Gemini CLI no se toca.
        if cache.get("token") and cache["expires"] > time.time() + 60:
            token = cache["token"]
        else:
            client = gemini_oauth_client(package) if package else None
            if not client or not creds.get("refresh_token"):
                return [dict(tile, error="Instala o actualiza Gemini CLI e inicia sesión")]
            renew_key = "gemini:" + str(creds_file)
            with utils._renew_lock:
                if not utils.renew_allowed(renew_key, creds["refresh_token"]):
                    return [dict(tile, error=login_hint)]
                utils.mark_renewal(renew_key)
            status, data = google_post("https://oauth2.googleapis.com/token", urllib.parse.urlencode({
                "client_id": client[0], "client_secret": client[1],
                "refresh_token": creds["refresh_token"], "grant_type": "refresh_token"}).encode(),
                {"Content-Type": "application/x-www-form-urlencoded"})
            with utils._renew_lock:
                if status in (400, 401) and str(data.get("error")) in ("invalid_grant", "unauthorized_client"):
                    utils.mark_renewal(renew_key, utils.secret_mark(creds["refresh_token"]))  # revocado: no se insiste
                elif status == 200 and data.get("access_token"):
                    utils._renewals.pop(renew_key, None)  # funcionó: la próxima vez puede renovar sin esperar
            if status != 200 or not data.get("access_token"):
                return [dict(tile, error=login_hint if status else "Sin conexión")]
            token = data["access_token"]
            cache.update(token=token, expires=time.time() + utils.seconds_or(data.get("expires_in"), 3000))
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    project, tier = cache.get("project"), cache.get("tier")
    if not project or time.monotonic() - cache["projectAt"] > 86400:
        status, assist = google_post("https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
                                     json.dumps({"metadata": {"ideType": "GEMINI_CLI", "pluginType": "GEMINI"}}).encode(),
                                     headers)
        project = assist.get("cloudaicompanionProject") if status == 200 else None
        if isinstance(project, dict):
            project = project.get("id") or project.get("projectId")
        current = assist.get("currentTier") if status == 200 else None
        tier = current.get("id") if isinstance(current, dict) and isinstance(current.get("id"), str) else ""
        if project:
            cache.update(project=project, tier=tier, projectAt=time.monotonic())
    status, quota = google_post("https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuota",
                                json.dumps({"project": project} if project else {}).encode(), headers)
    if status == 403 and gemini_needs_license(quota):
        # La sesión es válida (Google la ha aceptado), pero la cuenta no tiene licencia de
        # Code Assist: pedir que vuelva a iniciar sesión sería engañoso y, al vaciar la caché,
        # obligaría a renovar el token cada 30 s. Se conserva el token y se espera el TTL normal.
        return [dict(tile, status="paused", error="Esta cuenta no tiene licencia de Gemini Code Assist")]
    if status in (401, 403):
        cache.clear()
        return [dict(tile, error=login_hint)]
    no_quota = dict(tile, status="paused", error="Esta cuenta no informa de cuotas de Gemini CLI")
    # Un cubo con otra forma lanzaba una excepción: la tarjeta desaparecía y la consulta se repetía en cada lectura.
    raw_buckets = quota.get("buckets")
    buckets = [b for b in raw_buckets if isinstance(b, dict)] if isinstance(raw_buckets, list) else []
    if status == 200 and not buckets:
        return [no_quota]  # la sesión es válida: no hay que pedir que vuelva a entrar
    if status != 200:
        return [dict(tile, error="Sin conexión" if not status else f"HTTP {status}")]
    lowest: dict[str, dict] = {}
    for bucket in buckets:
        model = str(bucket.get("modelId") or "").lower()
        fraction = bucket.get("remainingFraction")
        if not model or not quota_mod.is_number(fraction):
            continue
        kind = "Flash Lite" if "flash-lite" in model else "Flash" if "flash" in model else "Pro" if "pro" in model else None
        if kind and (kind not in lowest or fraction < lowest[kind]["fraction"]):
            reset = bucket.get("resetTime")
            if isinstance(reset, str) and reset.replace(".", "", 1).isdigit():
                reset = float(reset)
            lowest[kind] = {"fraction": fraction, "reset": reset, "model": model}
    windows = []
    for kind in ("Pro", "Flash", "Flash Lite"):
        if kind in lowest:
            item = lowest[kind]
            w = utils.window(kind, 86400, (1 - item["fraction"]) * 100, item["reset"])
            w["slotLabel"] = kind
            windows.append(w)
    plan = {"free-tier": "gratis", "standard-tier": "de pago", "legacy-tier": "legacy"}.get(tier, "")
    return [dict(tile, status="ok", windows=windows, plan=plan)] if windows else [dict(no_quota, plan=plan)]
