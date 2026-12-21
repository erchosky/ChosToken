"""Lector de conversaciones SQLite/protobuf y cuotas `agy usage` de Antigravity."""

from __future__ import annotations

import collections
import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.parse

from chostoken import impact, pricing, profile as profile_mod, state, utils


def pb_varint(buf: bytes, offset: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if offset >= len(buf) or shift > 63:
            raise ValueError("varint")
        byte = buf[offset]
        offset += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return result, offset


def pb_fields_view(buf: bytes | memoryview) -> dict[int, list]:
    """Lector rápido de protobuf sin copiar campos wire=2 (devuelve memoryviews)."""
    out: dict[int, list] = {}
    view = buf if isinstance(buf, memoryview) else memoryview(buf)
    offset = 0
    total = len(view)
    while offset < total:
        tag = shift = 0
        while True:
            if offset >= total or shift > 63:
                raise ValueError("varint")
            byte = view[offset]
            offset += 1
            tag |= (byte & 0x7F) << shift
            if byte < 0x80:
                break
            shift += 7
        number, wire = tag >> 3, tag & 7
        if number <= 0:
            raise ValueError("campo")
        if wire == 0:
            value = shift = 0
            while True:
                if offset >= total or shift > 63:
                    raise ValueError("varint")
                byte = view[offset]
                offset += 1
                value |= (byte & 0x7F) << shift
                if byte < 0x80:
                    break
                shift += 7
        elif wire == 2:
            length = shift = 0
            while True:
                if offset >= total or shift > 63:
                    raise ValueError("varint")
                byte = view[offset]
                offset += 1
                length |= (byte & 0x7F) << shift
                if byte < 0x80:
                    break
                shift += 7
            if length > total - offset:
                raise ValueError("truncado")
            value = view[offset:offset + length]
            offset += length
        elif wire == 1:
            if offset + 8 > total:
                raise ValueError("truncado")
            value, offset = None, offset + 8
        elif wire == 5:
            if offset + 4 > total:
                raise ValueError("truncado")
            value, offset = None, offset + 4
        else:
            raise ValueError("tipo")
        lst = out.get(number)
        if lst is None:
            out[number] = [value]
        else:
            lst.append(value)
    return out


def pb_fields(buf: bytes | memoryview) -> dict[int, list]:
    """Lector mínimo de protobuf: {campo: [valores]} (enteros o bytes)."""
    out: dict[int, list] = {}
    offset = 0
    while offset < len(buf):
        tag, offset = pb_varint(buf, offset)
        number, wire = tag >> 3, tag & 7
        if number <= 0:
            raise ValueError("campo")
        if wire == 0:
            value, offset = pb_varint(buf, offset)
        elif wire == 2:
            length, offset = pb_varint(buf, offset)
            if length > len(buf) - offset:
                raise ValueError("truncado")
            # Una generación puede contener varios MB anidados. Solo copiar campos pequeños.
            value = memoryview(buf)[offset:offset + length] if length > 4096 else bytes(buf[offset:offset + length])
            offset += length
        elif wire == 1:
            if offset + 8 > len(buf):
                raise ValueError("truncado")
            value, offset = None, offset + 8
        elif wire == 5:
            if offset + 4 > len(buf):
                raise ValueError("truncado")
            value, offset = None, offset + 4
        else:
            raise ValueError("tipo")
        out.setdefault(number, []).append(value)
    return out


def pb_first(fields: dict, number: int, default=None):
    values = fields.get(number)
    return values[0] if values else default


def pb_text(fields, number):
    value = pb_first(fields, number)
    if not isinstance(value, (bytes, memoryview)):
        return ""
    return bytes(value).decode("utf-8", "replace")


def parse_antigravity_db(path: str):
    """Tokens de una conversación de Antigravity (método de TokenTracker).

    gen_metadata.data → campo 1: 4 = uso (1 sistema, 2 prompt, 3 salida, 5 caché),
    19 = modelo, 20 = pares clave/valor con last_step_index. La fecha sale del
    paso correspondiente (steps.metadata → campo 1 = Timestamp)."""
    try:
        connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=0.15)
        try:
            connection.execute("BEGIN")
            return read_antigravity_rows(connection, path)
        finally:
            connection.close()
    except (sqlite3.Error, OSError):
        return None


def antigravity_workspace(meta: bytes) -> str:
    """Carpeta de trabajo: la primera URI file:// de los metadatos.

    Es un campo de texto protobuf, así que justo antes va su longitud (varint de 1 o 2 bytes): se lee
    exacta, sin adivinar dónde acaba ni tragarse el campo siguiente. Si no cuadra, se usa el patrón."""
    for match in re.finditer(rb"file://", meta):
        start = match.start()
        lengths = []
        if start >= 1 and meta[start - 1] < 0x80:
            lengths.append(meta[start - 1])
        if start >= 2 and meta[start - 2] >= 0x80 and meta[start - 1] < 0x80:
            lengths.append((meta[start - 2] & 0x7F) | (meta[start - 1] << 7))
        for length in lengths:
            text = meta[start:start + length]
            if length > 8 and start + length <= len(meta) and min(text) >= 0x20:
                try:
                    uri = text.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                return utils.normalize_project_path(urllib.parse.unquote(uri[len("file://"):]))
    found = re.search(rb"file://(/[\x21-\x7e]+?)(?=[^\x21-\x7e]|$)", meta)
    return utils.normalize_project_path(urllib.parse.unquote(found.group(1).decode("ascii", "replace"))) if found else ""


def _prefetch_step_meta(connection, steps: dict, indices) -> None:
    """Precarga metadatos de pasos en lotes para evitar consultas N+1."""
    missing = sorted({idx for idx in indices if idx is not None and idx not in steps})
    for offset in range(0, len(missing), 500):
        chunk = missing[offset:offset + 500]
        placeholders = ",".join("?" for _ in chunk)
        for idx, meta in connection.execute(f"select idx, metadata from steps where idx in ({placeholders})", chunk):
            steps[idx] = meta
        for idx in chunk:
            steps.setdefault(idx, None)


def read_antigravity_rows(connection, path):
    """Recorre una fila a la vez. Prefetch de metadatos de pasos en lotes y protobuf sin copias."""
    records, media = [], []
    # Si el registro crece, revisar también los últimos pasos que estaban en curso.
    last = connection.execute("select max(idx) from steps").fetchone()[0]
    inode = os.stat(path).st_ino
    prior = utils._ag_steps.get(path)
    start = -1
    if prior and inode and prior[0] == inode and last is not None and prior[1] is not None and last > prior[1]:
        start = prior[1] - 8
        media = [row for row in prior[2] if row[0] <= start]
    # La fecha del archivo no es evidencia del momento de consumo.
    steps = {}

    def step_moment(index):
        """Hora guardada en los metadatos de un paso (steps.metadata → campo 1 = Timestamp)."""
        if index is None:
            return None
        if index not in steps:
            row = connection.execute("select metadata from steps where idx=?", (index,)).fetchone()
            steps[index] = row[0] if row else None
        raw = steps[index]
        if not raw:
            return None
        try:
            stamp = pb_first(pb_fields_view(pb_first(pb_fields_view(raw), 1, b"")), 1)
        except (ValueError, TypeError, IndexError):
            return None
        if not isinstance(stamp, int) or not 1_500_000_000 < stamp < 4_102_444_800:
            return None  # 2017–2100: fuera de eso es un dato dañado (o en ms)
        return dt.datetime.fromtimestamp(stamp, dt.timezone.utc)

    # Con texto, SQLite convierte cada paso (hasta varios MB) antes de buscar; con bytes busca directamente.
    # El prefijo común descarta casi todos los pasos con una sola pasada en vez de dos.
    tool_steps = list(connection.execute(
        "select idx,step_payload from steps where idx>? and instr(step_payload, ?)>0 and "
        "(instr(step_payload, ?)>0 or instr(step_payload, ?)>0)",
        (start, b"generate_", b"generate_image", b"generate_video")))
    if tool_steps:
        _prefetch_step_meta(connection, steps, (idx for idx, _ in tool_steps))
    for idx, payload in tool_steps:
        payload = payload.encode() if isinstance(payload, str) else payload or b""
        for kind, call, done in (("image", b"generate_image", b"Generated image is saved"),
                                 ("video", b"generate_video", b"Generated video")):
            if call in payload and done in payload:
                stamp = re.search(rb"Created At: (\d{4}-\d\d-\d\dT[\d:]+(?:[+-]\d\d:\d\d|Z)?)", payload)
                moment = (utils.parse_time(stamp.group(1).decode()) if stamp else None) or step_moment(idx)
                found = re.search(rb"(gemini-[\d.]+(?:-[a-z]+)*-(?:image|video)(?:-preview)?|veo-[\d.]+(?:-[a-z]+)*|imagen-[\d.]+(?:-[a-z]+)*)", payload)
                # Sin «Created At» se usa la hora del paso y, si tampoco la hay, no se imputa a ningún día.
                media.append((idx, utils.local_day(moment) if moment else None, kind,
                              found.group(1).decode() if found else ""))
    meta = b"".join(row[0] or b"" for row in connection.execute("select data from trajectory_metadata_blob"))
    # Carpeta de trabajo de la conversación: el primer file:// que guarda Antigravity.
    workspace = antigravity_workspace(meta)
    pending_records = []
    for (data,) in connection.execute("select data from gen_metadata"):
        try:
            inner = pb_fields_view(pb_first(pb_fields_view(data), 1, b""))
            usage = pb_fields_view(pb_first(inner, 4, b""))
            parts = [v if isinstance(v, int) else 0 for v in (pb_first(usage, n, 0) for n in (1, 2, 3, 5))]
            tokens = sum(parts)
            breakdown = (parts[0] + parts[1], parts[2], parts[3], 0)  # entrada, salida, caché leída
            if tokens <= 0:
                continue
            model = utils.private_text(pb_text(inner, 19).strip())
            # Campo 21: el nombre que enseña Antigravity, p. ej. "Gemini 4 Neon (High)".
            display = utils.private_text(pb_text(inner, 21).strip())
            if not model and not display:
                continue
            step_index = None
            for pair in inner.get(20, []):
                kv = pb_fields_view(pair)
                if pb_first(kv, 1) == b"last_step_index":
                    text = pb_text(kv, 2)
                    step_index = int(text) if text.isascii() and text.isdigit() and len(text) <= 12 else None
            family = utils.family_of(model, "") or utils.family_of(display, "gemini")
            pending_records.append((step_index, family, model, display, tokens, breakdown))
        except (ValueError, TypeError, IndexError):
            continue
    if pending_records:
        _prefetch_step_meta(connection, steps, (r[0] for r in pending_records))
    safe_workspace = utils.private_text(workspace)
    for step_index, family, model, display, tokens, breakdown in pending_records:
        records.append([step_moment(step_index), family, model, display, tokens, safe_workspace, breakdown])
    known = next((r[0] for r in records if r[0]), None)
    for record in records:
        known = record[0] = record[0] or known
        record.append(int(record[0].timestamp()) if record[0] else None)  # 8.º campo: instante, para el perfil
        record[0] = utils.local_day(record[0]) if record[0] else None
    records = [tuple(r) for r in records]
    utils.keep_recent(utils._ag_steps, path, (inode, last, media), 256)
    media = [(day, kind, model) for _, day, kind, model in media]
    return {"tokens": records, "media": media}


antigravity_files = utils.FileCache(parse_antigravity_db)
_antigravity_memo = utils.LastResult()


def antigravity_data():
    files = tuple(item for base in utils.ANTIGRAVITY_DIRS for item in utils.conversation_files(base))
    key = (files, state.custom_alias("antigravity"))
    result = _antigravity_memo.get(key, lambda: antigravity_summary(*antigravity_raw(files)))
    if antigravity_files.has_failures(path for path, _ in files):
        _antigravity_memo.key = None  # reintentar las bases bloqueadas en la siguiente lectura
    return result


def antigravity_raw(files) -> tuple[list, list]:
    """Todo el historial: cada conversación que siga guardada, sin límite de fecha."""
    records, media = [], []
    for path, stamp in files:
        parsed = antigravity_files.get(path, stamp)
        if parsed is None:
            parsed = antigravity_files.entries.get(path, (None, {}))[1]
        session_key = profile_mod.activity_session(f"antigravity:{path}")
        records.extend(tuple(row) + (session_key,) for row in parsed.get("tokens", []))
        media.extend(parsed.get("media", []))
    return records, media


def media_summary(media: list) -> dict:
    today = dt.datetime.now().strftime("%Y-%m-%d")
    cutoff = utils.period_start()
    out = {}
    for kind in ("image", "video"):
        items = [m for m in media if m[1] == kind]
        models, months = {}, {}
        days = [day for day, _, _ in items if day]
        for day, _, model in items:
            name = pretty_model(model) if model else "Modelo sin nombre"
            models[name] = models.get(name, 0) + 1
            if day:
                months[day[:7]] = months.get(day[:7], 0) + 1
        out[kind] = {"total": len(items), "today": sum(day == today for day in days),
                     "days30": sum(cutoff <= day <= today for day in days),
                     "unknownDate": len(items) - len(days),
                     "last": max(days, default=None),
                     "models": sorted(({"name": k, "count": v} for k, v in models.items()), key=lambda x: -x["count"]),
                     "months": months}
    return out


def pretty_model(model_id: str) -> str:
    """gemini-3.8-flash-n → Gemini 3.8 Flash (para registros sin nombre visible)."""
    words = re.sub(r"-(default|tiered-\w+|preview|[a-z])$", "", model_id or "").split("-")
    return " ".join(w.upper() if w in ("gpt", "oss") else w.capitalize() for w in words if w) or "Antigravity"


def google_model(model: str, display: str) -> bool:
    """Solo cuenta lo que es seguro que es de Google. El id interno puede ser opaco
    («MODEL_PLACEHOLDER_…»), así que se mira también el nombre visible, y ante la duda se descarta."""
    for name in (model, display):
        if utils.family_of(name or "", "") in ("anthropic", "openai"):
            return False
    text = f"{model} {display}".lower()
    return "gemini" in text or "gemma" in text


def antigravity_summary(raw: list, media: list) -> tuple[list, dict]:
    """Registros locales con el nombre original del modelo, y el resumen histórico."""
    # Nombre visible más habitual de cada id, para los registros que no lo traen.
    seen: dict[str, dict[str, int]] = {}
    # Decisión del proyecto: de Antigravity solo se cuentan los modelos de Google. Claude y GPT
    # usados dentro de Antigravity se descartan a propósito (no aparecen en ningún otro sitio).
    excluded = collections.Counter()
    confirmed = []
    for row in raw:
        if google_model(row[2], row[3]):
            confirmed.append(row)
        elif row[1] in ("anthropic", "openai"):
            excluded[row[1]] += row[4]
    raw = confirmed
    for _, _, model, display, tokens, _, _ in (row[:7] for row in raw):
        if model and display:
            base = re.sub(r"\s*\(.*\)$", "", display)
            seen.setdefault(model, {}).setdefault(base, 0)
            seen[model][base] += tokens
    today = dt.datetime.now().strftime("%Y-%m-%d")
    cutoff = utils.period_start()
    custom = state.custom_alias("antigravity")
    tool_name = state.format_tile_name("Antigravity", custom, "antigravity") if custom else "Antigravity"
    records, models, months = [], {}, {}
    cost_total = {"cost": 0.0, "cost30": 0.0, "costToday": 0.0}
    first = None
    for row in raw:
        day, family, model, display, tokens, workspace, breakdown = row[:7]
        match = re.match(r"^(.*?)\s*\((.*)\)$", display)
        base = match.group(1) if match else display
        effort = match.group(2) if match else ""
        if not base:
            names = seen.get(model)
            base = max(names, key=names.get) if names else pretty_model(model)
        group = "Gemini (Antigravity)"
        entry = models.setdefault(base, {"name": base, "group": group, "family": family, "ids": set(),
                                         "efforts": {}, "today": 0, "days30": 0, "total": 0,
                                         "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
                                         "first": day, "last": day})
        cost = pricing.cost_of(base, breakdown) if pricing.rates_for(base) else pricing.cost_of(model, breakdown)
        utils.add_cost(entry, day or "", cutoff, today, cost, tokens)
        utils.add_cost(cost_total, day or "", cutoff, today, cost, tokens)
        entry["ids"].add(model or "?")
        if effort:
            entry["efforts"][effort] = entry["efforts"].get(effort, 0) + tokens
        entry["total"] += tokens
        if not day:
            entry["unknownDateTokens"] = entry.get("unknownDateTokens", 0) + tokens
            continue
        entry["first"] = min(entry["first"] or day, day)
        entry["last"] = max(entry["last"] or day, day)
        month = months.setdefault(day[:7], {"month": day[:7], "total": 0, "cost": 0.0, "groups": {}})
        month["total"] += tokens
        utils.add_cost(month, day, cutoff, today, cost, tokens)
        month["groups"][group] = month["groups"].get(group, 0) + tokens
        first = min(first or day, day)
        if cutoff <= day <= today:
            entry["days30"] += tokens
        records.append((day, family, tool_name, base, tokens, workspace, cost,
                        # Con un id opaco («MODEL_PLACEHOLDER_…») el nombre visible dice si es Flash o Pro.
                        impact.impact_of(family, f"{model} {base}".strip(), breakdown, tokens),
                        profile_mod.activity_meta(row[7] if len(row) > 7 else None, row[8] if len(row) > 8 else "",
                                                  breakdown)))
        if day == today:
            entry["today"] += tokens
    summary = {
        "since": first,
        "total": sum(m["total"] for m in models.values()),
        "unknownDateTokens": sum(m.get("unknownDateTokens", 0) for m in models.values()),
        "excludedOtherFamilies": dict(excluded),
        **utils.finalize_cost(cost_total),
        "models": [utils.finalize_cost(dict(
            m, ids=sorted(m["ids"]),
            efforts=[e for e, _ in sorted(m["efforts"].items(), key=lambda kv: -kv[1])],
        )) for m in sorted(models.values(), key=lambda m: -m["total"])],
        "months": [utils.finalize_cost(months[k]) for k in sorted(months)],
        "media": media_summary(media),
    }
    return records, summary


def find_agy() -> str | None:
    if utils.SYSTEM == "Windows":
        local = os.environ.get("LOCALAPPDATA") or str(utils.HOME / "AppData" / "Local")
        # La consulta periódica ejecuta directamente la CLI, sin pasar por lanzadores de CMD.
        candidates = [
            os.path.join(local, "agy", "bin", "agy.exe"),
            shutil.which("agy.exe") or "",
        ]
        return next((path for path in candidates if path.lower().endswith(".exe") and os.path.isfile(path)), None)
    else:
        candidates = [str(utils.HOME / ".local" / "bin" / "agy"), shutil.which("agy") or ""]
    return next((c for c in candidates if c and os.path.isfile(c)), None)


_agy_cache = {"at": 0.0, "value": None}
AGY_BUCKETS = {  # cubo de `agy usage` → (tarjeta, ventana)
    # Solo la cuota de Gemini: la de Claude/GPT dentro de Antigravity no se muestra.
    "gemini-weekly": ("Antigravity", "weekly", 604800),
    "gemini-5h": ("Antigravity", "5 hours", 18000),
}


_agy_lock = threading.Lock()


def antigravity_limits(force: bool) -> list:
    # `agy usage` tarda segundos: una sola consulta a la vez. Quien llega mientras otra
    # está en curso espera y reutiliza su resultado en vez de lanzar otro proceso.
    with _agy_lock:
        cached = _agy_cache["value"]
        has_error = bool(cached and any(t.get("status") == "error" for t in cached))
        ttl = 30 if (force or has_error) else 300
        if cached is not None and 0 <= time.time() - _agy_cache["at"] < ttl:
            return cached
        result = antigravity_limits_uncached()
        _agy_cache.update(at=time.time(), value=result)
        return result


def _agy_groups(report: dict) -> list:
    """Cubos de cada grupo de `agy usage --json`, descartando lo que no tenga la forma esperada."""
    node = report
    for name in ("command", "data"):
        node = node.get(name) if isinstance(node, dict) else None
    if not isinstance(node, dict):
        return []
    groups = node.get("groups")
    found = [g.get("buckets") for g in groups if isinstance(g, dict)] if isinstance(groups, list) else []
    return [[b for b in buckets if isinstance(b, dict)] for buckets in found if isinstance(buckets, list)]


def antigravity_limits_uncached() -> list:
    if not any(d.exists() for d in utils.ANTIGRAVITY_DIRS):
        return []
    binary = find_agy()
    unavailable = [{"name": "Antigravity", "key": "antigravity", "status": "error", "windows": [],
                    "error": "Instala Antigravity CLI para ver límites"}]
    if not binary:
        return unavailable
    if utils.SYSTEM in ("Windows", "Darwin"):
        unavailable[0]["open"] = {"provider": "antigravity", "alias": ""}
    options = dict(capture_output=True, text=True, cwd=str(utils.HOME), **utils.hidden_subprocess_kwargs())
    try:
        # Las versiones antiguas no tienen "usage": lo comprobamos una vez por versión instalada.
        version = f"{state.profile_key(binary)}:{os.path.getmtime(binary)}"
        # Copia propia: load_state() comparte los objetos anidados con su caché, y un valor que no sea
        # un diccionario (estado editado a mano) hacía fallar la consulta entera.
        stored = state.load_state().get("agyHasUsage")
        known = {k: v for k, v in stored.items() if isinstance(v, bool)} if isinstance(stored, dict) else {}
        if version not in known:
            help_run = subprocess.run([binary, "usage", "--help"], timeout=4, **options)
            output = (help_run.stdout or "") + "\n" + (help_run.stderr or "")
            has_usage = help_run.returncode == 0 and bool(re.search(r"^Usage:\s+agy(?:\.exe)? usage\b", output, re.M))
            clearly_old = help_run.returncode == 0 or bool(re.search(r"unknown|unrecognized|invalid\s+command", output, re.I))
            if has_usage or clearly_old:
                known.clear()  # solo nos importa la versión instalada ahora
                known[version] = has_usage
                state.save_state("agyHasUsage", known)
            else:
                unavailable[0]["error"] = "Antigravity CLI no responde. Reintento en breve"
                return unavailable
        if not known[version]:
            unavailable[0]["error"] = "Actualiza Antigravity CLI: agy update"
            return unavailable
        run = subprocess.run([binary, "usage", "--json"], timeout=5, **options)
        report = json.loads(run.stdout)
    except subprocess.TimeoutExpired:
        # Un agy lento no es una sesión cerrada: no hay que pedir al usuario que vuelva a entrar.
        unavailable[0]["error"] = "Antigravity CLI no responde. Reintento en breve"
        return unavailable
    except (OSError, subprocess.SubprocessError, ValueError):
        unavailable[0]["error"] = "Inicia sesión en Antigravity CLI"
        return unavailable
    if not isinstance(report, dict) or report.get("status") != "SUCCESS":
        unavailable[0]["error"] = "Inicia sesión en Antigravity CLI"
        return unavailable
    tiles: dict[str, dict] = {}
    now = time.time()
    # Un informe con otra forma (versión nueva de agy) lanzaba una excepción que no se guardaba en la caché:
    # la consulta, de varios segundos, se repetía en cada lectura.
    for group in _agy_groups(report):
        for bucket in group:
            bucket_id = bucket.get("id")
            spec = AGY_BUCKETS.get(bucket_id) if isinstance(bucket_id, str) else None
            remaining = bucket.get("remaining_fraction")
            if (not spec or bucket.get("disabled") or isinstance(remaining, bool)
                    or not isinstance(remaining, (int, float)) or not math.isfinite(remaining)):
                continue
            reset = utils.parse_time(bucket.get("reset_time"))
            used = (1 - remaining) * 100
            if reset and reset.timestamp() <= now:
                used, reset = 0.0, None
            tile = tiles.setdefault(spec[0], {"name": spec[0], "key": "antigravity", "status": "ok", "windows": []})
            tile["windows"].append(utils.window(spec[1], spec[2], used, utils.iso(reset) if reset else None))
    if not tiles:
        return [{"name": "Antigravity", "key": "antigravity", "status": "paused", "windows": [],
                 "error": "Esta cuenta no informa de cuotas de Gemini en Antigravity"}]
    return list(tiles.values())
