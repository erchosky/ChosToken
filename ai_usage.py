#!/usr/bin/env python3
"""ChosToken — panel local de límites y tokens de IA (Mac, Windows y Linux).

Solo usa la biblioteca estándar de Python. Lee lo que ya guardan en tu equipo
Claude Code, Codex y Antigravity, y sirve un panel en http://127.0.0.1:8787.

    python3 ai_usage.py            # abre el panel en una ventana
    python3 ai_usage.py --no-open  # solo el servidor
    python3 ai_usage.py --port 9000
    python3 ai_usage.py --json     # imprime los datos y sale

Ideas tomadas de TokenTracker (copia local de límites de Claude, lectura de
Antigravity y `agy usage`) y de aiusage (todo local, solo en 127.0.0.1).
"""

from __future__ import annotations

import argparse
import collections
from contextlib import contextmanager
import hashlib
import signal
import base64
import datetime as dt
import glob
import io
from functools import lru_cache
from itertools import chain
import json
import math
import mmap
import ntpath
import os
import pickle
import platform
import re
import secrets
import shutil
import sys
import sqlite3
import stat
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("CHOSTOKEN_DATA") or HERE)
HOME = Path.home()
CODEX_DIR = Path(os.environ.get("CODEX_HOME") or HOME / ".codex")
GEMINI_DIR = HOME / ".gemini"
ANTIGRAVITY_DIRS = [GEMINI_DIR / name for name in
                    ("antigravity", "antigravity-ide", "antigravity-insiders", "antigravity-cli")]
DAYS = 30
SYSTEM = platform.system()  # "Darwin", "Windows", "Linux"


# ---------------------------------------------------------------- utilidades

def hidden_subprocess_kwargs() -> dict:
    """Evita ventanas de consola CMD al ejecutar subprocesos auxiliares en Windows."""
    kwargs: dict = {"stdin": subprocess.DEVNULL}
    if SYSTEM != "Windows":
        return kwargs
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if flags:
        kwargs["creationflags"] = flags
    startup_cls = getattr(subprocess, "STARTUPINFO", None)
    if startup_cls is not None:
        info = startup_cls()
        info.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0)
        info.wShowWindow = 0  # SW_HIDE
        kwargs["startupinfo"] = info
    return kwargs


def normalize_project_path(folder: str) -> str:
    """Unifica separadores y unidad en Windows (incl. file:///c:/... de Antigravity)."""
    if not folder:
        return ""
    text = str(folder).strip()
    if SYSTEM == "Windows":
        if re.match(r"^/[a-zA-Z]:/", text):
            text = text[1:]
        if re.match(r"^[a-zA-Z]:[\\/]", text):
            text = text[0].upper() + text[1:].replace("/", "\\")
    return text.rstrip("/\\") or text


def project_key(folder: str) -> str:
    norm = normalize_project_path(folder)
    return norm.lower() if SYSTEM == "Windows" else norm


def period_start() -> str:
    """Primer día incluido en el gráfico y los totales (hoy cuenta como un día)."""
    return (dt.date.today() - dt.timedelta(days=DAYS - 1)).isoformat()


def parse_time(value) -> dt.datetime | None:
    """ISO 8601 o epoch (s) → datetime con zona horaria."""
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return dt.datetime.fromtimestamp(float(value), dt.timezone.utc)
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        moment = dt.datetime.fromisoformat(text)
        return moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None


def iso(moment: dt.datetime | None) -> str | None:
    return moment.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z") if moment else None


def local_day(moment: dt.datetime) -> str:
    return moment.astimezone().strftime("%Y-%m-%d")


def private_text(value):
    """Descarta también los correos que puedan aparecer en rutas o nombres de modelos."""
    if isinstance(value, str) and "@" in value:
        return "privado"
    return value


def private_copy(value):
    if isinstance(value, dict):
        return {private_text(k): private_copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [private_copy(v) for v in value]
    return private_text(value)


def json_object(raw) -> dict | None:
    """Ignora filas que no sean objetos JSON, sin invalidar las demás."""
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def token_values(usage: dict, keys) -> dict | None:
    """Los contadores ausentes son cero; un valor presente inválido invalida la fila."""
    counts = {}
    for key in keys:
        value = usage.get(key)
        if value is None:
            value = 0
        if isinstance(value, str) and len(value) <= 18 and re.fullmatch(r"[0-9]+", value):
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        counts[key] = value
    return counts


def safe_label(value):
    return private_text(value) if isinstance(value, str) else None


def stable_event_id(value):
    """Normaliza ID de texto y enteros, nunca booleanos ni contenedores."""
    return str(value) if type(value) is int else safe_label(value)


def family_of(model: str, fallback: str) -> str:
    """Empresa que hay detrás de un modelo: así se agrupa el gráfico."""
    m = (model or "").lower()
    if "claude" in m or "opus" in m or "sonnet" in m or "haiku" in m:
        return "anthropic"
    if "gpt" in m or "codex" in m or re.match(r"^o\d", m) or "oss" in m:
        return "openai"
    if "gemini" in m or "gemma" in m:
        return "gemini"
    return fallback


CACHE_VERSION = 10  # súbelo si cambia lo que devuelve algún lector
CACHE_FILE = DATA / ".cache" / "parsed.pickle"
MAX_PARSED_CACHE = 96 * 1024 * 1024
CACHES: dict[str, "FileCache"] = {}


def file_stamp(path):
    """Fecha y tamaño, también del diario SQLite si la base está en modo WAL."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = (stat.st_mtime, stat.st_size)
    if str(path).endswith(".db"):
        wal = file_stamp(str(path) + "-wal")
        if wal and wal[1]:
            key += wal
    return key


def is_reference(info):
    """Los puntos de reanálisis de Windows incluyen las uniones de directorios."""
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def local_source(path, *, root=None):
    """Rechaza enlaces y puntos de reanálisis dentro de la raíz de una fuente."""
    path = Path(os.path.abspath(path))
    root = Path(os.path.abspath(root)) if root is not None else path
    if not path.is_relative_to(root):
        return False
    home = Path(os.path.abspath(HOME))
    anchor = home if root.is_relative_to(home) else root
    current = anchor
    try:
        # HOME y raíces de entorno explícitas pueden tener ancestros gestionados por el SO.
        info = current.lstat()
        if is_reference(info):
            return False
        for part in path.relative_to(anchor).parts:
            current /= part
            info = current.lstat()
            if is_reference(info):
                return False
        return stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)
    except OSError:
        return False


def tree_files(root: Path, endings=(".jsonl",)):
    """Una pasada por directorio, sin atravesar enlaces ni carpetas ocultas."""
    files = []
    if not local_source(root):
        return files
    pending = [str(root)]
    while pending:
        folder = pending.pop()
        children = []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.name.startswith("."):
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if is_reference(info):
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            children.append(entry.path)
                        elif stat.S_ISREG(info.st_mode) and entry.name.lower().endswith(endings):
                            files.append((entry.path, (info.st_mtime, info.st_size)))
                    except OSError:
                        continue
        except OSError:
            continue
        pending.extend(reversed(children))
    return files


def inventory(pattern: Path):
    """Conserva el orden de lectura, incluyendo altas y bajas entre consultas."""
    return tuple((path, file_stamp(path)) for path in glob.iglob(str(pattern))
                 if local_source(path, root=pattern.parent))


def safe_sqlite_source(path, *, root=None):
    if not local_source(path, root=root):
        return False
    files = (Path(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal"))
    return all(not os.path.lexists(file) or local_source(file, root=root) for file in files)


def zone_key():
    # En macOS y Linux la zona del sistema se puede cambiar sin reiniciar la app.
    if hasattr(time, "tzset"):
        time.tzset()
    offset = dt.datetime.now().astimezone().utcoffset()
    return (time.tzname, time.timezone, time.altzone, int(offset.total_seconds()) if offset else 0,
            os.environ.get("TZ"), file_stamp("/etc/localtime"))


_zone = zone_key()


def check_zone():
    global _zone
    current = zone_key()
    if current != _zone:
        _zone = current
        for cache in CACHES.values():
            with cache.lock:
                cache.entries.clear()
                cache.dirty = True
        _tails.clear()
        _ag_steps.clear()


class LastResult:
    """Guarda un solo resultado por fuente. Se usa dentro del bloqueo de collect()."""

    def __init__(self):
        self.key = self.value = None

    def get(self, key, build):
        key = (_zone, dt.date.today(), PRICES["version"], key)
        if key != self.key:
            value = build()
            self.key, self.value = key, value
        return self.value


class FileCache:
    """Recuerda el resultado de cada archivo mientras no cambie (también entre arranques)."""

    def __init__(self, parser):
        self.parser = parser
        self.entries: dict[str, tuple[tuple, object]] = {}
        self.lock = threading.Lock()
        self.failures: set[str] = set()
        self.dirty = False
        CACHES[parser.__name__] = self

    def get(self, path: str, stamp=None):
        key = stamp or file_stamp(path)
        if not key:
            return None
        with self.lock:
            hit = self.entries.get(path)
            if hit and hit[0] == key and path not in self.failures:
                return hit[1]
        try:
            result = self.parser(path)
        except (OSError, ValueError, TypeError, UnicodeError):
            result = None
        with self.lock:
            if result is None:
                # Conserva el valor conocido sin dar por leída esta versión.
                self.failures.add(path)
                return hit[1] if hit else None
            self.failures.discard(path)
            self.entries[path] = (key, result)
            self.dirty = True
        return result

    def has_failures(self, paths=None):
        with self.lock:
            if paths is not None:
                self.failures.intersection_update(paths)
            return bool(self.failures)


class CacheReader(pickle.Unpickler):
    # La caché solo usa estructuras básicas de Python, nunca clases externas.
    def find_class(self, module, name):
        raise pickle.UnpicklingError("Tipo de dato inesperado en la caché")


def source_stamp(stamp):
    return (isinstance(stamp, tuple) and len(stamp) in (2, 4)
            and all(type(part) is int or (type(part) is float and math.isfinite(part)) for part in stamp))


def cache_entry_valid(path, entry, detached):
    if not (isinstance(path, str) and 0 < len(path) <= 32768 and "@" not in path
            and not unlinked_cache_path(path, detached)
            and isinstance(entry, tuple) and len(entry) == 2):
        return False
    stamp = entry[0]
    # Gemini añade a la firma de la sesión la del archivo .project_root, que puede faltar.
    return (source_stamp(stamp) or isinstance(stamp, tuple) and len(stamp) == 2
            and source_stamp(stamp[0]) and (stamp[1] is None or source_stamp(stamp[1])))


def load_disk_cache():
    """Una caché alterada, excesiva o antigua se ignora y se vuelve a leer la fuente."""
    if not local_source(CACHE_FILE, root=DATA):
        return
    try:
        with open(CACHE_FILE, "rb") as handle:
            if os.fstat(handle.fileno()).st_size > MAX_PARSED_CACHE:
                return
            raw = handle.read(MAX_PARSED_CACHE + 1)
        if len(raw) > MAX_PARSED_CACHE:
            return
        saved = CacheReader(io.BytesIO(raw)).load()
    except (OSError, pickle.PickleError, EOFError, AttributeError, ValueError, RecursionError, OverflowError):
        return
    if not isinstance(saved, dict) or saved.get("version") != CACHE_VERSION or saved.get("zone") != _zone:
        return
    caches = saved.get("caches")
    if not isinstance(caches, dict):
        return
    detached = unlinked_profiles()
    for name, entries in caches.items():
        if isinstance(name, str) and name in CACHES and isinstance(entries, dict):
            CACHES[name].entries.update({path: entry for path, entry in entries.items()
                                         if cache_entry_valid(path, entry, detached)})


def atomic_write(path, write):
    """Cada proceso usa su propio temporal. Los lectores siempre ven un archivo completo."""
    handle = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with handle:
            write(handle)
        os.replace(handle.name, path)
    finally:
        Path(handle.name).unlink(missing_ok=True)


_last_cache_write = 0.0


def save_disk_cache(*, defer=False):
    """Agrupa escrituras del servidor. Una salida abrupta solo obliga a releer lo reciente."""
    global _last_cache_write
    if defer and _last_cache_write and time.monotonic() - _last_cache_write < 300:
        return
    if not any(cache.dirty for cache in CACHES.values()):
        return
    payload = {"version": CACHE_VERSION, "zone": _zone, "caches": {}}
    detached = unlinked_profiles()
    for name, cache in CACHES.items():
        with cache.lock:
            for path in list(cache.entries):
                if unlinked_cache_path(path, detached) or not os.path.exists(path):
                    del cache.entries[path]
            payload["caches"][name] = {k: v for k, v in cache.entries.items()
                                       if cache_entry_valid(k, v, detached)}
            cache.dirty = False
    try:
        CACHE_FILE.parent.mkdir(exist_ok=True)
        atomic_write(CACHE_FILE, lambda f: pickle.dump(payload, f, protocol=pickle.HIGHEST_PROTOCOL))
        _last_cache_write = time.monotonic()
    except OSError:
        for cache in CACHES.values():
            cache.dirty = True


COST_PERIODS = ("", "30", "Today")


def add_cost(entry: dict, day: str, cutoff: str, today: str, cost, tokens: int = 0):
    """Acumula el valor conocido y su cobertura, sin confundir cero con desconocido."""
    known = cost is not None
    if not known:
        entry["unpriced"] = True  # compatibilidad con instantáneas y consumidores previos
    coverage = "pricedTokens" if known else "unpricedTokens"
    for suffix, included in zip(COST_PERIODS, (True, day >= cutoff, day == today)):
        amount = "cost" + suffix
        if not included or amount not in entry:
            continue
        key = coverage + suffix
        entry[key] = entry.get(key, 0) + tokens
        if known:
            entry[amount] += cost


def finalize_cost(entry: dict) -> dict:
    """Prepara una fila para JSON; un subtotal conocido sigue siendo numérico."""
    for suffix in COST_PERIODS:
        amount = "cost" + suffix
        if amount not in entry:
            continue
        priced = entry.setdefault("pricedTokens" + suffix, 0)
        unpriced = entry.setdefault("unpricedTokens" + suffix, 0)
        if unpriced and not priced:
            entry[amount] = None
    return entry


def window(label: str, seconds: int, used: float, resets) -> dict:
    return {"label": label, "windowSeconds": seconds,
            "usedPercent": max(0.0, min(100.0, float(used))),
            "resetsAt": iso(parse_time(resets)) if resets else None}


# ---------------------------------------------------------------- precios (€ / $)
#
# Como t3code y aiusage: precio por token de cada modelo según la tabla pública de
# LiteLLM, y el cambio USD→EUR de open.er-api.com. `precios.json` es una copia para
# funcionar sin internet; cada día se intenta renovar en `.cache/`. Con suscripción
# no pagas por token: es el valor que tendría ese uso a precio de API.

LITELLM_URL = "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
FX_URL = "https://open.er-api.com/v6/latest/USD"
PRICES: dict = {"table": {}, "usd_eur": 0.92, "date": None, "version": 0, "fx_date": None}
_price_lock = threading.Lock()
_rate_memo: dict = {}
PRICE_PROVIDER_PREFIX = {"anthropic": "anthropic/", "openai": "openai/", "gemini": "gemini/"}


def valid_rate(value) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def validated_rates(row) -> tuple | None:
    if not isinstance(row, (list, tuple)) or len(row) != 5:
        return None
    if not all(valid_rate(v) for v in row[:2]):
        return None
    if not all(v is None or valid_rate(v) for v in row[2:]):
        return None
    return tuple(row)


def validated_price_table(rows) -> dict:
    if not isinstance(rows, dict):
        return {}
    return {key: rates for key, row in rows.items()
            if isinstance(key, str) and key
            and (rates := validated_rates(row)) is not None}


def valid_price_date(value):
    if not isinstance(value, str):
        return None
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def load_prices():
    """Carga la copia más reciente: la renovada en .cache/ o la que viene con el programa."""
    best = None
    for path in (DATA / ".cache" / "prices.json", HERE / "precios.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        table = validated_price_table(data.get("precios"))
        date = valid_price_date(data.get("_fecha"))
        if table and (best is None or (date or "") > (best["date"] or "")):
            best = {"table": table, "date": date, "fx": data.get("_usd_eur")}
    fx = None
    try:
        fx = json.loads((DATA / ".cache" / "fx.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    with _price_lock:
        if best:
            PRICES.update(table=best["table"], date=best["date"])
            if valid_rate(best["fx"]) and best["fx"] > 0:
                PRICES["usd_eur"] = float(best["fx"])
        if isinstance(fx, dict) and valid_rate(fx.get("usd_eur")) and fx["usd_eur"] > 0:
            PRICES.update(usd_eur=float(fx["usd_eur"]), fx_date=valid_price_date(fx.get("date")))
        PRICES["version"] += 1
        _rate_memo.clear()


def refresh_prices_if_old():
    """Una vez al día: precios nuevos de LiteLLM y cambio del día. Sin internet no pasa nada."""
    cache = DATA / ".cache"
    today = dt.date.today().isoformat()
    changed = False
    try:
        cache.mkdir(exist_ok=True)
        if PRICES.get("date") != today:
            with urllib.request.urlopen(urllib.request.Request(
                    LITELLM_URL, headers={"User-Agent": "ChosToken/1.4"}), timeout=5) as response:
                raw = json.loads(response.read().decode("utf-8"))
            table = {}
            for key, entry in (raw.items() if isinstance(raw, dict) else ()):
                if not isinstance(entry, dict) or entry.get("mode") not in (None, "chat", "completion", "responses"):
                    continue
                rates = validated_rates([entry.get("input_cost_per_token"),
                                         entry.get("output_cost_per_token"),
                                         entry.get("cache_read_input_token_cost"),
                                         entry.get("cache_creation_input_token_cost"),
                                         entry.get("cache_creation_input_token_cost_above_1hr")])
                if isinstance(key, str) and key and rates is not None:
                    table[key] = rates
            if len(table) > 100:
                payload = json.dumps(
                    {"_fuente": "LiteLLM", "_fecha": today, "_usd_eur": PRICES["usd_eur"], "precios": table},
                    separators=(",", ":")).encode("utf-8")
                atomic_write(cache / "prices.json", lambda f: f.write(payload))
                changed = True
    except (OSError, ValueError, urllib.error.URLError, TimeoutError):
        pass
    try:
        if PRICES.get("fx_date") != today:
            with urllib.request.urlopen(urllib.request.Request(
                    FX_URL, headers={"User-Agent": "ChosToken/1.4"}), timeout=5) as response:
                payload = json.loads(response.read().decode("utf-8"))
            rates = payload.get("rates") if isinstance(payload, dict) else None
            rate = rates.get("EUR") if isinstance(rates, dict) else None
            if valid_rate(rate) and rate > 0:
                payload = json.dumps({"usd_eur": rate, "date": today}).encode("utf-8")
                atomic_write(cache / "fx.json", lambda f: f.write(payload))
                changed = True
    except (OSError, ValueError, urllib.error.URLError, TimeoutError):
        pass
    if changed:
        # Cambiar la tabla entre lecturas para que una suma no mezcle dos versiones.
        with _lock:
            load_prices()
    return changed


def rates_for(model: str):
    """Precio de entrada, salida, lectura de caché y escrituras de 5 minutos y de 1 hora."""
    key = (model or "").strip().lower()
    if key in _rate_memo:
        return _rate_memo[key]
    table = PRICES["table"]
    slug = re.sub(r"[^a-z0-9.]+", "-", key).strip("-")  # "Gemini 4 Neon" → "gemini-4-neon"
    found = None
    names = tuple(name for name in dict.fromkeys((key, slug)) if name)
    for name in names:
        generic = validated_rates(table.get(name))
        prefix = PRICE_PROVIDER_PREFIX.get(family_of(name, ""))
        official = validated_rates(table.get(prefix + name)) if prefix else None
        found = generic if generic is not None else official
        if found is not None:
            break
    if found is None:
        # Dos revendedores no tienen por qué cobrar lo mismo por el mismo nombre.
        suffixes = tuple("/" + name for name in names)
        alternatives = {rates for k, row in table.items() if k.endswith(suffixes)
                        and (rates := validated_rates(row)) is not None}
        if len(alternatives) == 1:
            found = alternatives.pop()
    _rate_memo[key] = found
    return found


def cost_of(model: str, breakdown) -> float | None:
    """Coste en USD de (entrada sin caché, salida, caché leída, caché escrita)."""
    rates = rates_for(model)
    if not rates or not breakdown:
        return None
    i, o, cache_read, cache_write = rates[:4]
    inp, out, cr, cw = breakdown[:4]
    long_write = breakdown[4] if len(breakdown) > 4 else 0
    long_rate = rates[4] if len(rates) > 4 else None
    if long_rate is None:
        long_rate = (i * 2 if "claude" in model.lower()
                     else cache_write if cache_write is not None else i)
    try:
        subtotal = (inp * i + out * o + cr * (cache_read if cache_read is not None else i)
                    + cw * (cache_write if cache_write is not None else i) + long_write * long_rate)
    except OverflowError:
        return None
    return subtotal if valid_rate(subtotal) else None


# ---------------------------------------------------------------- huella ambiental (Wh y mL)
#
# Estimación operativa por millón de tokens combinando telemetría de proveedores y literatura
# 2025–2026: Google Cloud (Elsworth et al., arXiv:2508.15734), OpenAI (Chun et al., dic. 2026),
# Jegham et al. («How Hungry is AI?», arXiv:2505.09598), Epoch AI (2025), Microsoft FY25 y AWS 2026.
# Relación física de inferencia: entrada sin caché 1x, lectura de caché KV 0,1x, escritura 1,25x,
# salida/razonamiento 5x. El agua separa refrigeración directa in situ de la huella total con red.

IMPACT_CLOUD = {
    "gemini": {"pue": 1.09, "wue_direct": 1.15, "wue_indirect": 1.96},      # Google Cloud (L/kWh)
    "openai": {"pue": 1.12, "wue_direct": 0.27, "wue_indirect": 2.50},      # OpenAI / Azure (L/kWh)
    "anthropic": {"pue": 1.12, "wue_direct": 0.12, "wue_indirect": 2.50},   # Anthropic / AWS (L/kWh)
    "other": {"pue": 1.12, "wue_direct": 0.30, "wue_indirect": 2.50},
}

# Energía base IT en Wh por 1 millón de tokens de entrada sin caché (antes de aplicar PUE).
IMPACT_TIERS = {
    "gemini": (
        ("flash-lite", "Gemini Flash Lite", 60.0),
        ("flash", "Gemini Flash", 120.0),
        ("hydrogen", "Gemini Flash / Hydrogen", 120.0),
        ("gemma", "Gemma / ligero", 60.0),
        ("default", "Gemini Pro / Frontier", 260.0),
    ),
    "openai": (
        ("nano", "GPT Nano / Mini", 100.0),
        ("mini", "GPT Nano / Mini", 100.0),
        ("spark", "GPT Nano / Mini", 100.0),
        ("o3", "OpenAI Razonamiento (o3/o4)", 420.0),
        ("o4", "OpenAI Razonamiento (o3/o4)", 420.0),
        ("o1", "OpenAI Razonamiento (o3/o4)", 420.0),
        ("pro", "OpenAI Razonamiento / Pro", 420.0),
        ("default", "GPT / Codex estándar", 280.0),
    ),
    "anthropic": (
        ("haiku", "Claude Haiku", 100.0),
        ("opus", "Claude Opus", 480.0),
        ("default", "Claude Sonnet", 300.0),
    ),
}

IMPACT_REFERENCE = [
    {"family": "gemini", "tier": "Gemini Flash Lite", "inWhPerM": round(60.0 * 1.09, 1),
     "outWhPerM": round(60.0 * 5.0 * 1.09, 1), "cacheWhPerM": round(60.0 * 0.1 * 1.09, 1),
     "waterDirectMlPerKwh": 1150, "waterTotalMlPerKwh": 3110},
    {"family": "gemini", "tier": "Gemini Flash", "inWhPerM": round(120.0 * 1.09, 1),
     "outWhPerM": round(120.0 * 5.0 * 1.09, 1), "cacheWhPerM": round(120.0 * 0.1 * 1.09, 1),
     "waterDirectMlPerKwh": 1150, "waterTotalMlPerKwh": 3110},
    {"family": "gemini", "tier": "Gemini Pro / Frontier", "inWhPerM": round(260.0 * 1.09, 1),
     "outWhPerM": round(260.0 * 5.0 * 1.09, 1), "cacheWhPerM": round(260.0 * 0.1 * 1.09, 1),
     "waterDirectMlPerKwh": 1150, "waterTotalMlPerKwh": 3110},
    {"family": "openai", "tier": "GPT Mini / Nano", "inWhPerM": round(100.0 * 1.12, 1),
     "outWhPerM": round(100.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(100.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 270, "waterTotalMlPerKwh": 2770},
    {"family": "openai", "tier": "GPT / Codex estándar", "inWhPerM": round(280.0 * 1.12, 1),
     "outWhPerM": round(280.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(280.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 270, "waterTotalMlPerKwh": 2770},
    {"family": "openai", "tier": "OpenAI Razonamiento (o3/o4)", "inWhPerM": round(420.0 * 1.12, 1),
     "outWhPerM": round(420.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(420.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 270, "waterTotalMlPerKwh": 2770},
    {"family": "anthropic", "tier": "Claude Haiku", "inWhPerM": round(100.0 * 1.12, 1),
     "outWhPerM": round(100.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(100.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 120, "waterTotalMlPerKwh": 2620},
    {"family": "anthropic", "tier": "Claude Sonnet", "inWhPerM": round(300.0 * 1.12, 1),
     "outWhPerM": round(300.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(300.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 120, "waterTotalMlPerKwh": 2620},
    {"family": "anthropic", "tier": "Claude Opus", "inWhPerM": round(480.0 * 1.12, 1),
     "outWhPerM": round(480.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(480.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 120, "waterTotalMlPerKwh": 2620},
]


@lru_cache(maxsize=256)
def impact_profile(family: str, model: str) -> tuple[float, float, float, float]:
    """Devuelve (wh_entrada_por_M_con_PUE, wue_directo_ml_por_Wh, wue_total_ml_por_Wh, pue)."""
    fam = family if family in IMPACT_CLOUD else family_of(model, "other")
    cloud = IMPACT_CLOUD.get(fam, IMPACT_CLOUD["other"])
    m = (model or "").lower()
    base_in = 250.0
    for token, _, wh in IMPACT_TIERS.get(fam, ()):
        if token == "default" or token in m:
            base_in = wh
            break
    # L/kWh equivale numéricamente a mL/Wh.
    direct_ml_per_wh = cloud["wue_direct"]
    total_ml_per_wh = cloud["wue_direct"] + cloud["wue_indirect"]
    return base_in * cloud["pue"], direct_ml_per_wh, total_ml_per_wh, cloud["pue"]


def impact_of(family: str, model: str, breakdown, total_tokens: int = 0) -> tuple[float, float, float]:
    """Devuelve (electricidad_Wh, agua_directa_mL, agua_total_mL) de un registro."""
    wh_in_m, direct_ml_wh, total_ml_wh, _ = impact_profile(family, model)
    if breakdown:
        inp, out, cr, cw = breakdown[:4]
        long_cw = breakdown[4] if len(breakdown) > 4 else 0
        equiv_in = inp + 5.0 * out + 0.1 * cr + 1.25 * (cw + long_cw)
    else:
        # Si llega un registro sin desglose (ej. pruebas sintéticas): mezcla conservadora 70% entrada / 30% salida.
        equiv_in = total_tokens * (0.7 + 0.3 * 5.0)
    wh = (equiv_in / 1_000_000.0) * wh_in_m
    return wh, wh * direct_ml_wh, wh * total_ml_wh


# Cada registro de uso: (día, familia, herramienta, modelo, tokens, proyecto, coste USD o None)

# ---------------------------------------------------------------- Claude Code
#
# Cada cuenta de Claude Code vive en su propio perfil (carpeta CLAUDE_CONFIG_DIR):
#   ~/.claude  + ~/.claude.json         → perfil por defecto
#   ~/.claude-pro/ (con .claude.json)   → otro perfil, p. ej. tu cuenta Pro
# El panel encuentra todos los perfiles ~/.claude* y muestra una tarjeta por cuenta.


def profile_label(folder, provider):
    match = re.fullmatch(r"\." + provider + r"[-_.]([a-zA-Z0-9_-]{1,32})", folder.name)
    return match.group(1) if match else ""


def profile_key(source):
    return "local-" + hashlib.sha256(str(source).encode()).hexdigest()[:16]


def profile_name(profile, email, account):
    label = (profile or {}).get("label")
    if label:
        name = label[:1].upper() + label[1:]
        if account:
            remember_name(account, name)
        return name
    return short_name(email, account)


def claude_profiles() -> list[dict]:
    """Perfiles de Claude Code: carpeta de registros y archivo de configuración."""
    profiles = [{"dir": HOME / ".claude", "config": HOME / ".claude.json"}]
    extra = [Path(p) for p in glob.glob(str(HOME / ".claude[-_.]*")) if os.path.isdir(p)]
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        extra.append(Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser())
    detached = unlinked_profiles()
    for folder in extra:
        if not local_source(folder) or not profile_linked("claude", folder, detached):
            continue
        if folder.resolve() != (HOME / ".claude").resolve() and any((folder / f).exists() for f in (".claude.json", ".credentials.json", "projects")):
            if all(p["dir"].resolve() != folder.resolve() for p in profiles):
                profiles.append({"dir": folder, "config": folder / ".claude.json"})
    for profile in profiles:
        try:
            file = profile["config"]
            root = file.parent
            config = json.loads(file.read_text(encoding="utf-8")) if local_source(file, root=root) else {}
        except (OSError, ValueError):
            config = {}
        account = config.get("oauthAccount") or {}
        profile["account"] = account.get("accountUuid")
        profile["email"] = account.get("emailAddress")
        profile["cache"] = config.get("cachedUsageUtilization") or {}
        profile["label"] = profile_label(profile["dir"], "claude")
        if profile["label"] and not profile["account"]:
            profile["account"] = profile_key(profile["dir"])
    return [p for p in profiles if p["dir"].exists() or p["config"].exists()]


# Solo en memoria. Nunca guardar líneas de las conversaciones en la caché.
_tails = collections.OrderedDict()
_ag_steps = collections.OrderedDict()


def keep_recent(store, key, value, limit=64):
    store[key] = value
    store.move_to_end(key)
    while len(store) > limit:
        store.popitem(last=False)


def boundary(handle, end):
    """Comprobar el principio y la antigua frontera antes de reutilizar un registro ampliado."""
    handle.seek(0)
    head = handle.read(min(end, 512))
    handle.seek(max(0, end - 1024))
    tail = handle.read(min(end, 1024))
    return hashlib.sha256(head + tail).digest() if tail.endswith(b"\n") else None


def resume_log(handle, path):
    old = _tails.get(path)
    stat = os.fstat(handle.fileno())
    if old:
        inode, end, digest, state = old
        if inode and stat.st_ino == inode and stat.st_size > end and digest and boundary(handle, end) == digest:
            return state
    handle.seek(0)
    return None


def mark_log(handle, path, state):
    end = handle.tell()
    keep_recent(_tails, path, (os.fstat(handle.fileno()).st_ino, end, boundary(handle, end), state))


def parse_claude_file(path: str):
    malformed = False
    try:
        with open(path, "rb") as handle:
            seen = (resume_log(handle, path) or {}).copy()
            for raw in handle:
                if b'"usage"' not in raw:
                    continue
                row = json_object(raw)
                if row is None:
                    malformed = True
                    continue
                message = row.get("message")
                usage = message.get("usage") if isinstance(message, dict) else None
                if not isinstance(usage, dict):
                    continue
                moment = parse_time(row.get("timestamp"))
                parts = token_values(usage, ("input_tokens", "output_tokens",
                                             "cache_creation_input_tokens", "cache_read_input_tokens"))
                if not moment or parts is None:
                    malformed = True
                    continue
                tokens = sum(parts.values())
                model = safe_label(message.get("model")) or "claude"
                if model == "<synthetic>" or tokens <= 0:
                    continue
                message_id = stable_event_id(message.get("id")) or stable_event_id(row.get("uuid"))
                request_id = stable_event_id(row.get("requestId"))
                if not message_id and not request_id:
                    message_id = f"{profile_key(path)}:{len(seen)}"
                key = (message_id, request_id)
                # Descarta copias parciales si ya se vio una más completa.
                if key in seen and seen[key][3] > tokens:
                    continue
                written = parts["cache_creation_input_tokens"]
                cache = usage.get("cache_creation")
                cache_parts = token_values(cache, ("ephemeral_1h_input_tokens",)) if isinstance(cache, dict) else None
                hour = min(written, cache_parts["ephemeral_1h_input_tokens"]) if cache_parts else 0
                breakdown = (parts["input_tokens"], parts["output_tokens"], parts["cache_read_input_tokens"],
                             written - hour, hour)
                seen[key] = (local_day(moment), family_of(model, "anthropic"), model, tokens,
                             safe_label(row.get("sessionId")) or "", safe_label(row.get("cwd")) or "", breakdown)
            if malformed and not seen:
                return None
            mark_log(handle, path, seen)
    except OSError:
        return None
    return seen


claude_files = FileCache(parse_claude_file)


def desktop_sessions() -> dict[str, str]:
    """Sesión → cuenta, según la app de escritorio de Claude.

    La app guarda cada sesión en claude-code-sessions/<cuenta>/<organización>/,
    así que el historial se puede repartir entre cuentas."""
    if SYSTEM == "Darwin":
        base = HOME / "Library" / "Application Support" / "Claude"
    elif SYSTEM == "Windows":
        base = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming") / "Claude"
    else:
        base = HOME / ".config" / "Claude"
    owners = {}
    paths = [path for path in glob.glob(str(base / "claude-code-sessions" / "*" / "*" / "*.json"))
             if local_source(path, root=base)]
    for path in paths:
        account = Path(path).parent.parent.name
        for session in desktop_files.get(path) or ():
            owners[session] = account
    desktop_files.has_failures(paths)
    return owners


def parse_desktop_session(path: str) -> tuple | None:
    try:
        data = json_object(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data is None:
        return None
    return tuple(private_text(data[k]) for k in ("cliSessionId", "lastAssistantCliSessionId") if isinstance(data.get(k), str))


desktop_files = FileCache(parse_desktop_session)


ACCOUNT_NAMES: dict[str, str] = {}  # cuenta → email (se rellena al consultar)


def account_aliases() -> dict:
    path = DATA / "nombres.json"
    return _read_aliases(path, file_stamp(path))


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


def short_name(email: str | None, account: str | None) -> str:
    """Usa nombres elegidos o una referencia corta, nunca un fragmento automático del correo."""
    if email:
        alias = next((name for fragment, name in account_aliases().items() if fragment in email.lower()), None)
        if alias:
            if account:
                remember_name(account, alias)
            return alias
    if account:
        # nombres.json también admite el principio del ID de la cuenta.
        alias = next((v for k, v in account_aliases().items() if len(k) >= 6 and account.lower().startswith(k)), None)
        if alias:
            return alias
        with _known_lock:
            known = _known_names.get(account)
        if known:
            return known
        return "cuenta " + profile_key(account)[-8:]
    return "sin identificar"


def remember_name(account: str, name: str):
    # La asociación entre una cuenta y su alias solo vive en esta ejecución.
    with _known_lock:
        _known_names[account] = name


_claude_memo = LastResult()


def claude_records(profiles: list) -> tuple[list, list]:
    """Solo agrupa de nuevo si cambian sesiones, cuentas, precios o fecha."""
    files = [(profile, tree_files(profile["dir"] / "projects")) for profile in profiles]
    owners = desktop_sessions()
    for profile in profiles:
        if profile["account"] and profile["email"]:
            ACCOUNT_NAMES.setdefault(profile["account"], profile["email"])
    key = ([(p["account"], p["label"], paths) for p, paths in files],
           owners, ACCOUNT_NAMES.copy(), account_aliases())
    result = _claude_memo.get(key, lambda: claude_records_uncached(files, owners))
    if claude_files.has_failures(path for _, paths in files for path, _ in paths):
        _claude_memo.key = None
    return result


def claude_records_uncached(files: list, owners: dict) -> tuple[list, list]:
    """Registros locales y el resumen histórico por cuenta de Claude."""
    merged: dict = {}
    for profile, paths in files:
        default_owner = profile["account"] if profile["label"] else None
        for path, stamp in paths:
            parts = Path(path).parts
            path_owner = next((owners[part] for part in parts if part in owners), None) or owners.get(Path(path).stem)
            for key, (day, family, model, tokens, session, cwd, breakdown) in (claude_files.get(path, stamp) or {}).items():
                owner = owners.get(session) or path_owner or default_owner
                previous = merged.get(key)
                if previous and (previous[3], previous[4] is not None) > (tokens, owner is not None):
                    continue
                merged[key] = (day, family, model, tokens, owner, cwd, breakdown)
    today = dt.datetime.now().strftime("%Y-%m-%d")
    cutoff = period_start()
    named = {value[4] for value in merged.values() if value[4]}
    several = len(named) > 1
    records, accounts, labels = [], {}, {}
    for day, family, model, tokens, owner, cwd, breakdown in merged.values():
        if owner not in labels:
            labels[owner] = profile_name(next((p for p, _ in files if p["account"] == owner), None),
                                         ACCOUNT_NAMES.get(owner or ""), owner)
        name = labels[owner]
        tool = f"Claude · {name}" if several or not owner else "Claude Code"
        cost = cost_of(model, breakdown)
        impact = impact_of(family, model, breakdown, tokens)
        records.append((day, family, tool, model, tokens, cwd, cost, impact))
        entry = accounts.setdefault(owner or "", {"account": owner, "name": name,
                                                  "today": 0, "days30": 0, "total": 0,
                                                  "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
                                                  "first": day, "last": day, "models": {}})
        add_cost(entry, day, cutoff, today, cost, tokens)
        entry["total"] += tokens
        entry["first"], entry["last"] = min(entry["first"], day), max(entry["last"], day)
        entry["models"][model] = entry["models"].get(model, 0) + tokens
        if day >= cutoff:
            entry["days30"] += tokens
        if day == today:
            entry["today"] += tokens
    summary = []
    for entry in sorted(accounts.values(), key=lambda e: (e["account"] is None, -e["total"])):
        top = sorted(entry["models"].items(), key=lambda kv: -kv[1])[:3]
        summary.append(dict(finalize_cost(entry), models=[{"model": m, "tokens": t} for m, t in top]))
    return records, summary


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


def claude_credentials(profiles: list) -> list[dict]:
    """Sesiones guardadas por Claude Code (Llavero en Mac, archivo en Windows/Linux).

    Solo se leen, nunca se renuevan ni se escriben: renovarlas aquí podría
    cerrar la sesión de Claude Code."""
    raws = []
    if SYSTEM == "Darwin":
        detached = any(key.startswith("claude/") for key in unlinked_profiles())
        # Un servicio secundario no identifica de forma fiable la carpeta que lo creó.
        services = ["Claude Code-credentials"] if detached else keychain_services()
        for service in services:
            try:
                raw = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                                     capture_output=True, text=True, timeout=5).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                raw = ""
            if raw:
                raws.append((raw, service, None))
    for profile in profiles:
        file = profile["dir"] / ".credentials.json"
        if local_source(file, root=profile["dir"]):
            try:
                raws.append((file.read_text(encoding="utf-8", errors="replace"), str(file), profile["account"]))
            except OSError:
                continue
    sessions, seen = [], set()
    for raw, source, owner in raws:
        try:
            oauth = json.loads(raw).get("claudeAiOauth") or {}
        except (ValueError, AttributeError):
            continue
        account = oauth.get("accountUuid") or owner or profile_key(source)
        if not oauth.get("accessToken") or account in seen:
            continue
        seen.add(account)
        sessions.append({"token": oauth["accessToken"], "expires": oauth.get("expiresAt"),
                         "account": account, "plan": oauth.get("subscriptionType")})
    return sessions


def claude_windows(body: dict) -> list:
    windows = []
    for key, label, seconds in (("five_hour", "5 hours", 18000), ("seven_day", "weekly", 604800)):
        part = body.get(key)
        if isinstance(part, dict) and part.get("utilization") is not None:
            used = part.get("utilization_precise", part["utilization"])
            windows.append(window(label, seconds, used, part.get("resets_at")))
    return windows


def claude_cached_copy(profile: dict | None) -> dict | None:
    """Copia que guarda Claude Code en su .claude.json (idea de TokenTracker).

    No gasta consultas. Solo vale si es de esa cuenta y sus ventanas siguen vigentes."""
    if not profile:
        return None
    cached = profile["cache"]
    if not cached.get("utilization") or not profile["account"] or cached.get("accountUuid") != profile["account"]:
        return None
    fetched = (cached.get("fetchedAtMs") or 0) / 1000
    windows = claude_windows(cached["utilization"])
    now = time.time()
    for w in windows:
        reset = parse_time(w["resetsAt"])
        if reset and reset.timestamp() < now:
            return None  # una ventana ya se reinició: la copia está desfasada
    if not windows or now - fetched > 6 * 3600:
        return None
    return {"windows": windows, "cachedAt": iso(parse_time(fetched))}


class NoProviderRedirect(urllib.request.HTTPRedirectHandler):
    """Una redirección no puede reenviar credenciales a otro servidor."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_PROVIDER_HTTP = urllib.request.build_opener(NoProviderRedirect())
_PROVIDER_ENDPOINTS = frozenset({
    "https://api.anthropic.com/api/oauth/profile",
    "https://api.anthropic.com/api/oauth/usage",
    "https://chatgpt.com/backend-api/wham/usage",
    "https://oauth2.googleapis.com/token",
    "https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
    "https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuota",
})


def open_provider_request(request):
    if request.full_url not in _PROVIDER_ENDPOINTS:
        raise ValueError("Destino de cuota no permitido")
    return _PROVIDER_HTTP.open(request, timeout=5)


def fetch_claude_usage(token: str) -> tuple[list | None, str | None]:
    request = urllib.request.Request(
        "https://api.anthropic.com/api/oauth/usage",
        headers={"Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20",
                 "User-Agent": "ChosToken/1.2", "Accept": "application/json"})
    try:
        with open_provider_request(request) as response:
            return claude_windows(json.loads(response.read().decode("utf-8"))), None
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read().decode("utf-8")).get("error") or {}
        except (ValueError, OSError):
            detail = {}
        code = (detail.get("details") or {}).get("error_code") or ""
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
                 "User-Agent": "ChosToken/1.3", "Accept": "application/json"})
    try:
        with open_provider_request(request) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError):
        return {}
    account, org = data.get("account") or {}, data.get("organization") or {}
    return {"uuid": account.get("uuid") or account.get("id"),
            "email": account.get("email") or account.get("email_address"),
            "orgType": org.get("organization_type"), "status": org.get("subscription_status")}
PLAN_NAMES = {"pro": "Pro", "max": "Max", "team": "Team", "enterprise": "Enterprise", "free": "Free"}


STATE_FILE = DATA / ".ai-usage-state.json"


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


_state_lock = threading.Lock()
_state_read_only = False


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
                value = private_copy(transform(state.get(section)))
                if state.get(section) != value:
                    state[section] = value
                    atomic_write(STATE_FILE, lambda f: f.write(json.dumps(state).encode()))
            return True
        except (OSError, ValueError):
            print("[ChosToken] No se pudo guardar el estado. Se conserva el original.", file=sys.stderr)
            return False


def save_state(section, value):
    return update_state(section, lambda _: value)


_claude_tiles = {"at": 0.0, "key": None, "value": None}


def claude_limits(profiles: list, force: bool) -> list[dict]:
    if force:
        _services_cache["at"] = -1800
    # Mientras la cuota esté en caché, tampoco hace falta volver a consultar el Llavero.
    key = ([(p["dir"], p["account"], p["email"], file_stamp(p["dir"] / ".credentials.json"))
            for p in profiles], account_aliases())
    if _claude_tiles["key"] != key:
        _services_cache["at"] = -1800
    if not force and _claude_tiles["key"] == key and time.monotonic() - _claude_tiles["at"] < 180:
        return _claude_tiles["value"]
    result = claude_limits_uncached(profiles, force)
    _claude_tiles.update(at=time.monotonic(), key=key, value=result)
    return result


def claude_account_reference(account):
    if re.fullmatch(r"h1:[0-9a-f]{64}", account):
        return account
    return "h1:" + hashlib.sha256(account.encode()).hexdigest()


def claude_limits_uncached(profiles: list, force: bool) -> list[dict]:
    state = load_state()
    sessions = claude_credentials(profiles)
    if not sessions:
        return [{"name": "Claude", "status": "error", "windows": [], "error": "Inicia sesión en Claude Code"}]
    saved_free = {key for key in state.get("freeAccounts") or [] if isinstance(key, str)}
    free = {claude_account_reference(key) for key in saved_free}

    def query(session):
        key = session["account"]
        expired = isinstance(session["expires"], (int, float)) and session["expires"] / 1000 < time.time()
        # Un mismo servicio del Llavero puede cambiar de cuenta sin cambiar de nombre.
        identity = (key, hashlib.sha256(str(session["token"]).encode()).digest())
        timestamp, info = _profile_info.get(identity, (0, {}))
        if not expired and (not info or time.monotonic() - timestamp > 3600):
            fresh = claude_profile_info(session["token"])
            if fresh:
                info = fresh
                for previous in list(_profile_info):
                    if previous[0] == key and previous != identity:
                        _profile_info.pop(previous, None)
                _profile_info[identity] = (time.monotonic(), fresh)
        account = info.get("uuid") or key
        profile = next((p for p in profiles if p["account"] in (account, key)
                        or (info.get("email") and p["email"] == info["email"])), None)
        if profile and profile["account"]:
            account = profile["account"]
        email = info.get("email") or (profile or {}).get("email") or ACCOUNT_NAMES.get(account)
        if email:
            ACCOUNT_NAMES[account] = email
        name = "Claude · " + profile_name(profile, email, account)
        is_free = info["orgType"] == "claude_free" if info.get("orgType") else claude_account_reference(account) in free
        if is_free:
            return account, True, {"name": name, "status": "paused", "windows": [], "plan": "Free",
                                   "error": "El plan gratuito no incluye cuotas de Claude Code."}
        hit = _claude_cache.get(account)
        if not expired and hit and time.time() - hit[0] < (60 if force else 180):
            return account, False, dict(hit[1], name=name)
        plan = session.get("plan") or ""
        tile = {"name": name, "status": "ok", "windows": [],
                "plan": PLAN_NAMES.get(plan.lower(), plan.title()) or None}
        if expired:
            windows, message = None, "Sesión caducada. Abre Claude Code con este perfil."
        else:
            windows, message = fetch_claude_usage(session["token"])
        if windows is not None:
            tile["windows"] = windows
        else:
            copy = claude_cached_copy(profile)
            if copy:
                tile.update(copy)
            else:
                tile.update(status="error", error="Demasiadas consultas, reintento en breve"
                            if message == "429" else message)
        _claude_cache[account] = (time.time(), tile)
        return account, False, tile

    tiles = {}
    with ThreadPoolExecutor(max_workers=min(len(sessions), 6)) as pool:
        for result in pool.map(lambda x: safe("cuenta de Claude", None, query, x), sessions):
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
        save_state("freeAccounts", sorted(free))
    disambiguate(tiles)
    return list(tiles.values())


def disambiguate(tiles):
    names = collections.Counter(t["name"] for t in tiles.values())
    for key, tile in tiles.items():
        if names[tile["name"]] > 1:
            tile["name"] += " · " + profile_key(key)[-5:]


# ---------------------------------------------------------------- Codex

def parse_codex_file(path: str):
    """Registros de tokens y el último aviso de límites de una sesión de Codex."""
    records = []
    last_limits = None
    previous_total = 0
    previous = {}
    model, cwd, account, session_id = "gpt", "", None, private_text(Path(path).stem)
    malformed = False
    keys = ("input_tokens", "cached_input_tokens", "output_tokens", "cache_write_input_tokens")
    try:
        with open(path, "rb") as handle:
            prior = resume_log(handle, path)
            if prior:
                records, last_limits, account, session_id, model, cwd, previous_total, previous = prior
                records = records.copy()
            for raw in handle:
                if not any(marker in raw for marker in (b'"turn_context"', b'"session_meta"', b'"token_count"')):
                    continue
                row = json_object(raw)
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
                        model = safe_label(payload.get("model")) or model
                    else:
                        account = safe_label(payload.get("creator_account_id")) or account
                        session_id = safe_label(payload.get("id")) or session_id
                    cwd = safe_label(payload.get("cwd")) or cwd
                    continue
                if payload.get("type") != "token_count":
                    continue
                moment = parse_time(row.get("timestamp"))
                info = payload.get("info")
                usage = info.get("total_token_usage") if isinstance(info, dict) else None
                if isinstance(usage, dict):
                    counts = token_values(usage, (*keys, "total_tokens"))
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
                        records.append((local_day(moment), family_of(model, "openai"), "Codex", model,
                                        total, cwd, breakdown))
                        previous_total, previous = counts["total_tokens"], counts
                limits = payload.get("rate_limits")
                if isinstance(limits, dict) and moment:
                    windows = {
                        slot: {key: private_text(part.get(key)) for key in ("window_minutes", "resets_at", "used_percent")}
                        for slot in ("primary", "secondary")
                        if isinstance((part := limits.get(slot)), dict)
                    }
                    if windows and (last_limits is None or moment.timestamp() >= last_limits[0]):
                        last_limits = (moment.timestamp(), windows)
            if malformed and not records and not last_limits:
                return None
            mark_log(handle, path, (records, last_limits, account, session_id, model, cwd,
                                    previous_total, previous))
    except OSError:
        return None
    return records, last_limits, account, session_id


codex_files = FileCache(parse_codex_file)


def jwt_claims(token: str) -> dict:
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError):
        return {}


def codex_profiles() -> list[dict]:
    """Perfiles de Codex: ~/.codex y ~/.codex-<nombre> (CODEX_HOME), uno por cuenta."""
    folders = [CODEX_DIR, HOME / ".codex"] + [Path(p) for p in sorted(glob.glob(str(HOME / ".codex[-_.]*"))) if os.path.isdir(p)]
    profiles, seen = [], set()
    detached = unlinked_profiles()
    for folder in folders:
        if not local_source(folder) or not profile_linked("codex", folder, detached):
            continue
        if folder.resolve() in seen or not folder.exists():
            continue
        seen.add(folder.resolve())
        if not any((folder / f).exists() for f in ("auth.json", "sessions", "archived_sessions", "generated_images")):
            continue
        info = {"dir": folder, "account": None, "email": None, "plan": None,
                "label": profile_label(folder, "codex")}
        try:
            file = folder / "auth.json"
            tokens = (json.loads(file.read_text(encoding="utf-8")).get("tokens") or {}
                      if local_source(file, root=folder) else {})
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
        windows.append(window(label, minutes * 60, used, resets))
    return windows


_codex_live_cache: dict = {"at": 0.0, "value": {}}


def codex_live_limits(force: bool) -> dict:
    """Límites de cada cuenta de ChatGPT consultados en vivo (como TokenTracker). Incluyen lo
    que gastes en otros ordenadores. Solo lectura: el token de Codex no se renueva aquí."""
    profiles = {p["account"]: p for p in codex_profiles() if p["account"]}
    signature = [(key, file_stamp(p["dir"] / "auth.json")) for key, p in profiles.items()]
    if _codex_live_cache.get("profiles") == signature and time.time() - _codex_live_cache["at"] < (30 if force else 120):
        return _codex_live_cache["value"]
    def query(profile):
        try:
            file = profile["dir"] / "auth.json"
            if not local_source(file, root=profile["dir"]):
                return None
            tokens = json.loads(file.read_text(encoding="utf-8")).get("tokens") or {}
        except (OSError, ValueError):
            return None
        token, account = tokens.get("access_token"), tokens.get("account_id") or profile["account"]
        if not token or not account:
            return None
        if (jwt_claims(token).get("exp") or 0) < time.time():
            return None  # caducado: Codex lo renovará la próxima vez que lo uses
        request = urllib.request.Request("https://chatgpt.com/backend-api/wham/usage", headers={
            "Authorization": f"Bearer {token}", "ChatGPT-Account-Id": account,
            "Accept": "application/json", "User-Agent": "ChosToken/1.5"})
        try:
            with open_provider_request(request) as response:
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
            windows.append(window(label, seconds, float(part["used_percent"]), part.get("reset_at")))
        return (account, windows) if windows else None

    with ThreadPoolExecutor(max_workers=6) as pool:
        live = dict(item for item in pool.map(lambda p: safe("cuenta de Codex", None, query, p),
                                            profiles.values()) if item)
    _codex_live_cache.update(at=time.time(), value=live, profiles=signature)
    return live


_codex_memo = LastResult()


def codex_data(live=None):
    """Registros recientes, tarjetas de límites y resumen histórico por cuenta de ChatGPT."""
    live = live or {}
    profiles = codex_profiles()
    if not profiles:
        return [], [], []
    sessions = [(p["account"], tree_files(p["dir"] / sub))
                for p in profiles for sub in ("sessions", "archived_sessions")]
    images = []
    for profile in profiles:
        root = profile["dir"] / "generated_images"
        for path, stamp in tree_files(root, (".png", ".jpg", ".jpeg", ".webp")):
            images.append((profile["account"], root, path, stamp))
    key = (profiles, sessions, images, account_aliases())
    records, accounts, labels, newest = _codex_memo.get(
        key, lambda: codex_history(profiles, sessions, images))
    if codex_files.has_failures(path for _, paths in sessions for path, _ in paths):
        _codex_memo.key = None
    tiles = codex_tiles(profiles, labels, newest, live.result() if hasattr(live, "result") else live)
    return records, tiles, accounts


def codex_history(profiles, files, image_files):
    names = {p["account"]: p for p in profiles if p["account"]}
    sessions, newest, copies = {}, {}, {}
    for default_account, paths in files:
        for path, stamp in paths:
            parsed = codex_files.get(path, stamp)
            if not parsed:
                continue
            records, limits, account, session_id = parsed
            # Primero el historial más íntegro; mtime/ruta solo desempatan copias equivalentes.
            score = (sum(row[4] for row in records), sum(row[6] is not None for row in records),
                     len(records), account is not None, stamp[0] if stamp else 0, str(path))
            copies.setdefault(session_id, []).append((score, records, limits, account, default_account))

    for session_id, variants in copies.items():
        _, records, _, _, _ = max(variants, key=lambda variant: variant[0])
        owners = {v[3] for v in variants if v[3]} or {v[4] for v in variants if v[4]}
        # Si las copias discrepan en su propietario no atribuimos sus tokens a otro perfil.
        account = next(iter(owners)) if len(owners) == 1 else None
        sessions[session_id] = (records, account)
        for _, _, limits, explicit, default in variants:
            if limits and (explicit or default) == account and (
                    account not in newest or limits[0] > newest[account][0]):
                newest[account] = limits
    accounts = {a for _, a in sessions.values()} | set(names)
    several = len([a for a in accounts if a]) > 1

    def label(account):
        email = (names.get(account) or {}).get("email")
        return profile_name(names.get(account), email, account) if (email or account) else "sin identificar"

    labels = {account: label(account) for account in accounts}
    counts = collections.Counter(labels.values())
    for account, name in labels.items():
        if counts[name] > 1:
            labels[account] += " · " + profile_key(account)[-5:]
    images: dict = {}
    for default_account, root, path, stamp in image_files:
        session_id = Path(path).relative_to(root).parts[0]
        owner = sessions.get(session_id, (None, default_account))[1]
        day = local_day(dt.datetime.fromtimestamp(stamp[0], dt.timezone.utc))
        images.setdefault(owner, []).append(day)

    today = dt.datetime.now().strftime("%Y-%m-%d")
    cutoff = period_start()
    out, summary = [], {}
    for records, account in sessions.values():
        tool = f"Codex · {labels[account]}" if several else "Codex"
        for day, family, _, model, tokens, cwd, breakdown in records:
            cost = cost_of(model, breakdown)
            impact = impact_of(family, model, breakdown, tokens)
            out.append((day, family, tool, model, tokens, cwd, cost, impact))
            entry = summary.setdefault(account, {"service": "Codex", "account": account, "name": labels[account],
                                                 "plan": (names.get(account) or {}).get("plan"),
                                                 "today": 0, "days30": 0, "total": 0,
                                                 "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
                                                 "first": day, "last": day, "models": {}})
            add_cost(entry, day, cutoff, today, cost, tokens)
            entry["total"] += tokens
            entry["first"], entry["last"] = min(entry["first"], day), max(entry["last"], day)
            entry["models"][model] = entry["models"].get(model, 0) + tokens
            entry["days30"] += tokens if day >= cutoff else 0
            entry["today"] += tokens if day == today else 0
    for account, days in images.items():
        entry = summary.get(account)
        if entry:
            entry["images"] = {"total": len(days), "days30": sum(d >= cutoff for d in days),
                               "today": sum(d == today for d in days)}

    accounts_out = []
    for entry in sorted(summary.values(), key=lambda e: -e["total"]):
        top = sorted(entry["models"].items(), key=lambda kv: -kv[1])[:3]
        accounts_out.append(dict(finalize_cost(entry), models=[{"model": m, "tokens": t} for m, t in top]))
    return out, accounts_out, labels, newest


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
        tile = {"name": name, "status": "ok", "windows": [],
                "plan": (meta.get("plan") or "").title() or None}
        limits = newest.get(account)
        if account in live:
            tile["windows"] = live[account]  # en vivo: toda la cuenta, también otros ordenadores
        elif not limits:
            tile.update(status="paused", error="Usa Codex con esta cuenta para ver sus límites")
        else:
            tile["windows"] = codex_windows(limits[1])
            tile["cachedAt"] = iso(parse_time(limits[0]))
        tiles.append(tile)
    return tiles


# ---------------------------------------------------------------- Antigravity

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
            value, offset = None, offset + 8
        elif wire == 5:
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


def read_antigravity_rows(connection, path):
    """Recorre una fila a la vez. Solo los metadatos de pasos requieren acceso por índice."""
    records, media = [], []
    # Si el registro crece, revisar también los últimos pasos que estaban en curso.
    last = connection.execute("select max(idx) from steps").fetchone()[0]
    inode = os.stat(path).st_ino
    prior = _ag_steps.get(path)
    start = -1
    if prior and inode and prior[0] == inode and last is not None and prior[1] is not None and last > prior[1]:
        start = prior[1] - 8
        media = [row for row in prior[2] if row[0] <= start]
    tool_steps = connection.execute(
        "select idx,step_payload from steps where idx>? and instr(step_payload, 'generate_')>0", (start,))
    for idx, payload in tool_steps:
        payload = payload.encode() if isinstance(payload, str) else payload or b""
        for kind, call, done in (("image", b"generate_image", b"Generated image is saved"),
                                 ("video", b"generate_video", b"Generated video")):
            if call in payload and done in payload:
                stamp = re.search(rb"Created At: (\d{4}-\d\d-\d\dT[\d:]+(?:[+-]\d\d:\d\d|Z)?)", payload)
                moment = parse_time(stamp.group(1).decode()) if stamp else None
                found = re.search(rb"(gemini-[\d.]+(?:-[a-z]+)*-(?:image|video)(?:-preview)?|veo-[\d.]+(?:-[a-z]+)*|imagen-[\d.]+(?:-[a-z]+)*)", payload)
                media.append((idx, local_day(moment) if moment else None, kind,
                              found.group(1).decode() if found else ""))
    steps = {}
    meta = b"".join(row[0] or b"" for row in connection.execute("select data from trajectory_metadata_blob"))
    # Carpeta de trabajo de la conversación: el primer file:// que guarda Antigravity.
    found = re.search(rb"file://(/[\x21-\x7e]+?)(?=[^\x21-\x7e]|$)", meta)
    workspace = normalize_project_path(urllib.parse.unquote(found.group(1).decode("ascii", "replace"))) if found else ""
    for (data,) in connection.execute("select data from gen_metadata"):
        try:
            inner = pb_fields(pb_first(pb_fields(data), 1, b""))
            usage = pb_fields(pb_first(inner, 4, b""))
            parts = [v if isinstance(v, int) else 0 for v in (pb_first(usage, n, 0) for n in (1, 2, 3, 5))]
            tokens = sum(parts)
            breakdown = (parts[0] + parts[1], parts[2], parts[3], 0)  # entrada, salida, caché leída
            if tokens <= 0:
                continue
            model = private_text(pb_text(inner, 19).strip())
            # Campo 21: el nombre que enseña Antigravity, p. ej. "Gemini 4 Neon (High)".
            display = private_text(pb_text(inner, 21).strip())
            if not model and not display:
                continue
            step_index = None
            for pair in inner.get(20, []):
                kv = pb_fields(pair)
                if pb_first(kv, 1) == b"last_step_index":
                    text = pb_text(kv, 2)
                    step_index = int(text) if text.isascii() and text.isdigit() and len(text) <= 12 else None
            moment = None
            if step_index is not None and step_index not in steps:
                row = connection.execute("select metadata from steps where idx=?", (step_index,)).fetchone()
                steps[step_index] = row[0] if row else None
            if steps.get(step_index):
                stamp = pb_first(pb_fields(pb_first(pb_fields(steps[step_index]), 1, b"")), 1)
                if isinstance(stamp, int) and stamp > 1_500_000_000:
                    moment = parse_time(stamp)
            records.append((local_day(moment) if moment else None, family_of(model or display, "gemini"), model, display, tokens,
                            private_text(workspace), breakdown))
        except (ValueError, TypeError, IndexError):
            continue
    keep_recent(_ag_steps, path, (inode, last, media), 256)
    media = [(day, kind, model) for _, day, kind, model in media]
    return {"tokens": records, "media": media}


antigravity_files = FileCache(parse_antigravity_db)


_antigravity_memo = LastResult()


def antigravity_data():
    files = tuple(item for base in ANTIGRAVITY_DIRS for item in inventory(base / "conversations" / "*.db")
                  if safe_sqlite_source(item[0], root=base))
    result = _antigravity_memo.get(files, lambda: antigravity_summary(*antigravity_raw(files)))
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
        records.extend(parsed.get("tokens", []))
        media.extend(parsed.get("media", []))
    return records, media


def media_summary(media: list) -> dict:
    today = dt.datetime.now().strftime("%Y-%m-%d")
    cutoff = period_start()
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


def antigravity_summary(raw: list, media: list) -> tuple[list, dict]:
    """Registros locales con el nombre original del modelo, y el resumen histórico."""
    # Nombre visible más habitual de cada id, para los registros que no lo traen.
    seen: dict[str, dict[str, int]] = {}
    # No hay un identificador común que permita conciliar Claude/GPT con sus propios historiales.
    # Comunica ese uso por separado, sin sumar posiblemente dos veces los mismos eventos.
    excluded = collections.Counter()
    for row in raw:
        if row[1] != "gemini":
            excluded[row[1]] += row[4]
    raw = [r for r in raw if r[1] == "gemini"]
    for _, _, model, display, tokens, _, _ in raw:
        if model and display:
            base = re.sub(r"\s*\(.*\)$", "", display)
            seen.setdefault(model, {}).setdefault(base, 0)
            seen[model][base] += tokens
    today = dt.datetime.now().strftime("%Y-%m-%d")
    cutoff = period_start()
    records, models, months = [], {}, {}
    cost_total = {"cost": 0.0, "cost30": 0.0, "costToday": 0.0}
    first = None
    for day, family, model, display, tokens, workspace, breakdown in raw:
        match = re.match(r"^(.*?)\s*\((.*)\)$", display)
        base = match.group(1) if match else display
        effort = match.group(2) if match else ""
        if not base:
            names = seen.get(model)
            base = max(names, key=names.get) if names else pretty_model(model)
        group = {"anthropic": "Claude (Antigravity)", "openai": "GPT (Antigravity)"}.get(family, "Gemini (Antigravity)")
        entry = models.setdefault(base, {"name": base, "group": group, "family": family, "ids": set(),
                                         "efforts": {}, "today": 0, "days30": 0, "total": 0,
                                         "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
                                         "first": day, "last": day})
        cost = cost_of(base, breakdown) if rates_for(base) else cost_of(model, breakdown)
        add_cost(entry, day or "", cutoff, today, cost, tokens)
        add_cost(cost_total, day or "", cutoff, today, cost, tokens)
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
        add_cost(month, day, cutoff, today, cost, tokens)
        month["groups"][group] = month["groups"].get(group, 0) + tokens
        first = min(first or day, day)
        if cutoff <= day <= today:
            entry["days30"] += tokens
        records.append((day, family, "Antigravity", base, tokens, workspace, cost,
                        impact_of(family, model or base, breakdown, tokens)))
        if day == today:
            entry["today"] += tokens
    summary = {
        "since": first,
        "total": sum(m["total"] for m in models.values()),
        "unknownDateTokens": sum(m.get("unknownDateTokens", 0) for m in models.values()),
        "excludedOtherFamilies": dict(excluded),
        **finalize_cost(cost_total),
        "models": [finalize_cost(dict(
            m, ids=sorted(m["ids"]),
            efforts=[e for e, _ in sorted(m["efforts"].items(), key=lambda kv: -kv[1])],
        )) for m in sorted(models.values(), key=lambda m: -m["total"])],
        "months": [finalize_cost(months[k]) for k in sorted(months)],
        "media": media_summary(media),
    }
    return records, summary


def find_agy() -> str | None:
    if SYSTEM == "Windows":
        local = os.environ.get("LOCALAPPDATA") or str(HOME / "AppData" / "Local")
        candidates = [
            os.path.join(local, "agy", "bin", "agy.exe"),
            shutil.which("agy.exe") or "",
            shutil.which("agy") or "",
        ]
    else:
        candidates = [str(HOME / ".local" / "bin" / "agy"), shutil.which("agy") or ""]
    return next((c for c in candidates if c and os.path.isfile(c)), None)


_agy_cache = {"at": 0.0, "value": None}
AGY_BUCKETS = {  # cubo de `agy usage` → (tarjeta, ventana)
    # Solo la cuota de Gemini: la de Claude/GPT dentro de Antigravity no se muestra.
    "gemini-weekly": ("Antigravity", "weekly", 604800),
    "gemini-5h": ("Antigravity", "5 hours", 18000),
}


def antigravity_limits(force: bool) -> list:
    if _agy_cache["value"] is not None and time.time() - _agy_cache["at"] < (30 if force else 300):
        return _agy_cache["value"]
    result = antigravity_limits_uncached()
    _agy_cache.update(at=time.time(), value=result)
    return result


def antigravity_limits_uncached() -> list:
    if not any(d.exists() for d in ANTIGRAVITY_DIRS):
        return []
    binary = find_agy()
    unavailable = [{"name": "Antigravity", "status": "error", "windows": [],
                    "error": "Instala Antigravity CLI para ver límites"}]
    if not binary:
        return unavailable
    options = dict(capture_output=True, text=True, cwd=str(HOME), **hidden_subprocess_kwargs())
    try:
        # Las versiones antiguas no tienen "usage": lo comprobamos una vez por versión instalada.
        version = f"{binary}:{os.path.getmtime(binary)}"
        state = load_state()
        known = state.setdefault("agyHasUsage", {})
        if version not in known:
            help_run = subprocess.run([binary, "usage", "--help"], timeout=4, **options)
            known.clear()  # solo nos importa la versión instalada ahora
            known[version] = help_run.returncode == 0 and bool(re.search(
                r"^Usage:\s+agy(?:\.exe)? usage\b", help_run.stdout + "\n" + help_run.stderr, re.M))
            save_state("agyHasUsage", known)
        if not known[version]:
            unavailable[0]["error"] = "Actualiza Antigravity CLI: agy update"
            return unavailable
        run = subprocess.run([binary, "usage", "--json"], timeout=5, **options)
        report = json.loads(run.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        unavailable[0]["error"] = "Inicia sesión en Antigravity CLI"
        return unavailable
    if report.get("status") != "SUCCESS":
        unavailable[0]["error"] = "Inicia sesión en Antigravity CLI"
        return unavailable
    tiles: dict[str, dict] = {}
    now = time.time()
    for group in ((report.get("command") or {}).get("data") or {}).get("groups") or []:
        for bucket in group.get("buckets") or []:
            spec = AGY_BUCKETS.get(bucket.get("id"))
            remaining = bucket.get("remaining_fraction")
            if not spec or bucket.get("disabled") or not isinstance(remaining, (int, float)):
                continue
            reset = parse_time(bucket.get("reset_time"))
            used = (1 - remaining) * 100
            if reset and reset.timestamp() <= now:
                used, reset = 0.0, None
            tile = tiles.setdefault(spec[0], {"name": spec[0], "status": "ok", "windows": []})
            tile["windows"].append(window(spec[1], spec[2], used, iso(reset) if reset else None))
    return list(tiles.values()) or unavailable


# ---------------------------------------------------------------- App de Gemini (macOS)
#
# La app de Gemini no guarda tokens ni cuotas en números, pero sí deja rastro de lo que
# genera. Vídeos y música: en sus registros de diagnóstico ("VideoGeneration: Polling
# complete"). Imágenes: cada imagen nueva se descarga una vez desde lh3…/gg-dl/<id>. Límites:
# "CheckModeFeatureQuota: N modes disabled, M actions disabled". Como la app borra registros
# y caché antiguos, lo que vemos se apunta en .ai-usage-state.json y no se pierde.

GEMINI_APP_CACHE = HOME / "Library" / "Caches" / "com.google.GeminiMacOS"
_GEMINI_MEDIA = (("video", re.compile(r"VideoGeneration: Polling complete")),
                 ("music", re.compile(r"(?:Music|Audio)Generation: Polling complete")))
_QUOTA_INLINE = re.compile(r"CheckModeFeatureQuota:\s*(\d+) modes disabled,\s*(\d+) actions disabled")


def log_time(line: str) -> str | None:
    """«20261212-123622.233 …» → «2026-12-12T12:36:22» (hora local)."""
    if len(line) < 15 or line[8] != "-" or not line[:8].isdigit():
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


gemini_app_logs = FileCache(parse_gemini_app_log)


def gemini_app_images() -> dict[str, str]:
    """Imágenes generadas que la app ha descargado: id → día (de su caché de red)."""
    found: dict[str, str] = {}
    database = GEMINI_APP_CACHE / "Cache.db"
    if not safe_sqlite_source(database, root=GEMINI_APP_CACHE):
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
        moment = parse_time(str(stamp).replace(" ", "T") + "Z") if stamp else None
        found[image_id[:40]] = local_day(moment) if moment else dt.date.today().isoformat()
    return found


_gemini_images = LastResult()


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
    if SYSTEM != "Darwin" or not GEMINI_APP_CACHE.exists():
        return [], None
    previous = load_state().get("geminiApp")
    previous = previous if isinstance(previous, dict) else {}
    memory = {kind: dict(previous[kind]) if isinstance(previous.get(kind), dict) else {}
              for kind in ("image", "video", "music")}
    image_keys = gemini_image_history(memory["image"])
    changed = image_keys != memory["image"]
    memory["image"] = image_keys
    quota = []
    counts = collections.Counter()
    paths = sorted(path for path in glob.glob(str(GEMINI_APP_CACHE / "Logs" / "*.log"))
                   if local_source(path, root=GEMINI_APP_CACHE))
    for path in paths:
        events = gemini_app_logs.get(path) or {}
        for kind in ("video", "music"):
            for when in events.get(kind, []):
                counts[kind, when] += 1
                n = counts[kind, when]
                key = when if n == 1 else f"{when}#{n}"
                if key not in memory[kind]:
                    memory[kind][key] = when[:10]
                    changed = True
        quota += events.get("quota", [])
    gemini_app_logs.has_failures(paths)
    stamp = file_stamp(GEMINI_APP_CACHE / "Cache.db")
    images = safe("imágenes de la app de Gemini", {}, _gemini_images.get, stamp, gemini_app_images)
    for image_id, day in images.items():
        key = gemini_image_reference(image_id)
        if key not in memory["image"]:
            memory["image"][key] = day
            changed = True
    if changed:
        def merge_history(previous):
            previous = previous if isinstance(previous, dict) else {}
            merged = {}
            for kind, events in memory.items():
                current = previous.get(kind)
                current = current if isinstance(current, dict) else {}
                if kind == "image":
                    merged[kind] = gemini_image_history({**current, **events})
                else:
                    merged[kind] = {**current, **events}
            return merged
        if update_state("geminiApp", merge_history) and not _state_read_only:
            memory = load_state().get("geminiApp") or memory

    today = dt.date.today().isoformat()
    cutoff = period_start()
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
    """Mensajes de una sesión; None indica que conviene volver a leer."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if str(path).lower().endswith(".json"):
        row = json_object(text)
        messages = row.get("messages") if row is not None else None
        return messages if isinstance(messages, list) else None
    messages = []
    malformed = False
    for line in text.splitlines():
        if not line.strip():
            continue
        row = json_object(line)
        if row is None:
            malformed = True
            continue
        patch = row.get("$set")
        if isinstance(patch, dict) and isinstance(patch.get("messages"), list):
            messages += patch["messages"]
        elif row.get("type") and row.get("id"):
            messages.append(row)
    return None if malformed and not messages else messages


def gemini_project(path: str) -> str:
    """~/.gemini/tmp/<proyecto>/.project_root guarda la carpeta real del proyecto."""
    root = Path(path).parent.parent
    try:
        file = root / ".project_root"
        safe = local_source(file, root=root)
        return (file.read_text(encoding="utf-8").strip() or root.name) if safe else root.name
    except OSError:
        return root.name


def parse_gemini_file(path: str):
    messages = gemini_messages(path)
    if messages is None:
        return None
    seen = {}
    malformed = False
    project = safe_label(gemini_project(path))
    for message in messages:
        if not isinstance(message, dict) or not isinstance(message.get("tokens"), dict):
            continue
        counts = token_values(message["tokens"], ("input", "output", "thoughts", "tool", "total", "cached"))
        moment = parse_time(message.get("timestamp"))
        if counts is None or not moment:
            malformed = True
            continue
        output = counts["output"] + counts["thoughts"] + counts["tool"]
        total = max(counts["total"], counts["input"] + output)
        if total <= 0:
            continue
        model = safe_label(message.get("model")) or "gemini"
        breakdown = None
        if total == counts["input"] + output and counts["cached"] <= counts["input"]:
            breakdown = (counts["input"] - counts["cached"], output, counts["cached"], 0)
        identifier = safe_label(message.get("id")) or f"{profile_key(path)}:{len(seen)}"
        if identifier not in seen or seen[identifier][4] <= total:
            seen[identifier] = (local_day(moment), family_of(model, "gemini"), "Gemini CLI", model,
                                total, project, breakdown)
    return None if malformed and not seen else seen


gemini_files = FileCache(parse_gemini_file)


def gemini_profiles():
    yield GEMINI_DIR, "Gemini CLI"
    detached = unlinked_profiles()
    for folder in sorted(HOME.glob(".chostoken-*")):
        label = profile_label(folder, "chostoken")
        if label and local_source(folder / ".gemini") and profile_linked("gemini", folder, detached) and (folder / ".gemini").is_dir():
            yield folder / ".gemini", "Gemini CLI · " + label.capitalize()


_gemini_paths = {}
_gemini_memo = LastResult()


def gemini_cli_records(force=False) -> list:
    now = time.monotonic()
    files = []
    for root, name in gemini_profiles():
        stamp, paths = _gemini_paths.get(root, (-301, []))
        if force or now - stamp >= 300:
            paths = [str(p) for p in (root / "tmp").glob("*/chats/session-*.json*")
                     if p.suffix in (".json", ".jsonl") and local_source(p, root=root)]
            _gemini_paths[root] = (now, paths)
        for path in paths:
            if not local_source(path, root=root):
                continue
            project = Path(path).parent.parent / ".project_root"
            project_stamp = file_stamp(project) if local_source(project, root=root) else None
            files.append((name, path, file_stamp(path), project_stamp))

    def build():
        merged = {}
        for name, path, stamp, project_stamp in files:
            if stamp:
                for key, record in (gemini_files.get(path, (stamp, project_stamp)) or {}).items():
                    identity = (name, key)
                    if identity not in merged or merged[identity][4] <= record[4]:
                        merged[identity] = record
        return [(day, family, name, model, total, project, cost_of(model, breakdown),
                 impact_of(family, model, breakdown, total))
                for (name, _), (day, family, _, model, total, project, breakdown) in merged.items()]
    result = _gemini_memo.get(files, build)
    if gemini_files.has_failures(path for _, path, stamp, _ in files if stamp):
        _gemini_memo.key = None
    return result


def gemini_cli_installed() -> str | None:
    """Carpeta del paquete @google/gemini-cli instalado con npm, si lo hay."""
    appdata = os.environ.get("APPDATA", "")
    localappdata = os.environ.get("LOCALAPPDATA", "")
    roots = [
        appdata and os.path.join(appdata, "npm", "node_modules"),
        os.environ.get("NVM_SYMLINK") and os.path.join(os.environ["NVM_SYMLINK"], "node_modules"),
        os.environ.get("PNPM_HOME") and os.path.join(os.environ["PNPM_HOME"], "global", "5", "node_modules"),
        localappdata and os.path.join(localappdata, "pnpm", "global", "5", "node_modules"),
        "/opt/homebrew/lib/node_modules", "/usr/local/lib/node_modules",
        *glob.glob(str(HOME / ".nvm" / "versions" / "node" / "*" / "lib" / "node_modules")),
        *glob.glob(str(HOME / ".volta" / "tools" / "image" / "packages" / "@google" / "gemini-cli" / "lib" / "node_modules")),
        *glob.glob(str(HOME / "scoop" / "persist" / "nodejs*" / "bin" / "node_modules")),
    ]
    binary = (shutil.which("gemini.cmd") or shutil.which("gemini")) if SYSTEM == "Windows" else shutil.which("gemini")
    if binary:
        real = os.path.realpath(binary)
        roots.insert(0, os.path.join(os.path.dirname(real), "node_modules"))
        roots.insert(0, os.path.join(os.path.dirname(os.path.dirname(real)), "lib", "node_modules"))
        roots.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(real))))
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
    try:
        with open_provider_request(request) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read().decode("utf-8"))
        except ValueError:
            return error.code, {}
    except (urllib.error.URLError, TimeoutError, ValueError):
        return 0, {}


_gemini_caches = {}


def gemini_cli_limits(force: bool) -> list:
    package = gemini_cli_installed()

    def query(item):
        root, name = item
        creds = root / "oauth_creds.json"
        stamp = file_stamp(creds)
        cache = _gemini_caches.setdefault(root, {})
        if cache.get("stamp") != stamp:
            cache.clear()
        if cache.get("value") is None or time.monotonic() - cache["at"] >= (30 if force else 300):
            result = gemini_cli_limits_uncached(package, creds, cache, name)
            cache.update(at=time.monotonic(), value=result, stamp=stamp)
        return cache["value"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(chain.from_iterable(pool.map(lambda p: safe("perfil de Gemini", [], query, p),
                                                 gemini_profiles())))


def gemini_cli_limits_uncached(package, creds_file, cache, name) -> list:
    if not package and not creds_file.exists():
        return []
    tile = {"name": name, "status": "error", "windows": [], "layout": "models"}
    login_hint = "Abre «gemini» en la terminal e inicia sesión con Google"
    try:
        if not local_source(creds_file, root=creds_file.parent):
            return [dict(tile, error=login_hint)]
        creds = json.loads(creds_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [dict(tile, error=login_hint)]
    token = creds.get("access_token")
    if not token or (creds.get("expiry_date") or 0) / 1000 < time.time() + 60:
        # Renovamos solo en memoria: el archivo de Gemini CLI no se toca.
        if cache.get("token") and cache["expires"] > time.time() + 60:
            token = cache["token"]
        else:
            client = gemini_oauth_client(package) if package else None
            if not client or not creds.get("refresh_token"):
                return [dict(tile, error="Instala o actualiza Gemini CLI e inicia sesión")]
            status, data = google_post("https://oauth2.googleapis.com/token", urllib.parse.urlencode({
                "client_id": client[0], "client_secret": client[1],
                "refresh_token": creds["refresh_token"], "grant_type": "refresh_token"}).encode(),
                {"Content-Type": "application/x-www-form-urlencoded"})
            if status != 200 or not data.get("access_token"):
                return [dict(tile, error=login_hint if status else "Sin conexión")]
            token = data["access_token"]
            cache.update(token=token, expires=time.time() + float(data.get("expires_in") or 3000))
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    project, tier = cache.get("project"), cache.get("tier")
    if not project or time.monotonic() - cache["projectAt"] > 86400:
        status, assist = google_post("https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
                                     json.dumps({"metadata": {"ideType": "GEMINI_CLI", "pluginType": "GEMINI"}}).encode(),
                                     headers)
        project = assist.get("cloudaicompanionProject") if status == 200 else None
        if isinstance(project, dict):
            project = project.get("id") or project.get("projectId")
        tier = ((assist.get("currentTier") or {}).get("id") or "") if status == 200 else ""
        if project:
            cache.update(project=project, tier=tier, projectAt=time.monotonic())
    status, quota = google_post("https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuota",
                                json.dumps({"project": project} if project else {}).encode(), headers)
    if status in (401, 403) or (status == 200 and not quota.get("buckets")):
        cache.clear()
        return [dict(tile, error=login_hint)]
    if status != 200:
        return [dict(tile, error="Sin conexión" if not status else f"HTTP {status}")]
    lowest: dict[str, dict] = {}
    for bucket in quota.get("buckets") or []:
        model = str(bucket.get("modelId") or "").lower()
        fraction = bucket.get("remainingFraction")
        if not model or not isinstance(fraction, (int, float)):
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
            w = window(kind, 86400, (1 - item["fraction"]) * 100, item["reset"])
            w["slotLabel"] = kind
            windows.append(w)
    plan = {"free-tier": "gratis", "standard-tier": "de pago", "legacy-tier": "legacy"}.get(tier, "")
    return [dict(tile, status="ok", windows=windows, plan=plan)] if windows else [dict(tile, error=login_hint)]


# ---------------------------------------------------------------- agregado

LABELS = {"anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Gemini"}


@lru_cache(maxsize=512)
def project_name(folder: str) -> str:
    """Nombre corto del proyecto a partir de su carpeta."""
    if not folder:
        return "Sin carpeta"
    if "scratch-workspaces" in folder:
        return "Chats sin carpeta (app de Claude)"
    clean = normalize_project_path(folder).rstrip("/\\")
    home = normalize_project_path(str(HOME)).rstrip("/\\")
    if not clean or (clean.lower() == home.lower() if SYSTEM == "Windows" else clean == home):
        return "Carpeta personal" if clean else "Raíz del disco"
    path = ntpath if SYSTEM == "Windows" else os.path
    name = path.basename(clean) or clean
    if name.lower() in {"src", "docs", "app", "lib", "web", "client", "server", "scripts", "tests", "test",
                        "frontend", "backend", "public", "assets", "packages"}:
        parent = path.basename(path.dirname(clean))
        return f"{parent}/{name}" if parent else name
    return name
_lock = threading.Lock()


KEEP_TILE_DAYS = 45


_tile_buffer = None
_tile_saved_at = 0.0
_tile_dirty = False


def hidden_tiles() -> set[str]:
    items = load_state().get("hiddenTiles") or []
    return {item for item in items if isinstance(item, str) and item.strip()}


def update_hidden_tiles(action: str, name: str | None = None) -> list[str]:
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
    """Elimina de la memoria local las tarjetas recordadas de un perfil secundario borrado."""
    global _tile_buffer, _tile_dirty
    detached = f"{provider}/{alias}"
    if _tile_buffer is None:
        _tile_buffer = load_state().get("lastTiles") or {}
    removed = False
    for key in list(_tile_buffer):
        if detached_tile(key, detached):
            del _tile_buffer[key]
            removed = True
    if removed:
        _tile_dirty = True
        flush_tiles()
    hidden = hidden_tiles()
    cleaned_hidden = [h for h in hidden if not detached_tile(h, detached)]
    if len(cleaned_hidden) != len(hidden):
        save_state("hiddenTiles", sorted(cleaned_hidden))
    _claude_tiles.update(at=0.0, key=None, value=None)
    if provider == "claude":
        _profile_info.clear()
        _claude_cache.clear()
    _codex_live_cache.update(at=0.0, value={}, profiles=None)
    _gemini_caches.clear()
    _gemini_paths.clear()
    _claude_memo.key = None
    _codex_memo.key = None
    _gemini_memo.key = None
    _summary_memo.key = None


def flush_tiles():
    global _tile_dirty, _tile_saved_at
    if _tile_dirty and save_state("lastTiles", _tile_buffer):
        _tile_dirty = False
        _tile_saved_at = time.monotonic()


def remember_tiles(tiles: list) -> list:
    """Cada cuenta sigue en el panel aunque hayas cambiado de sesión: si ahora no se pueden
    leer sus límites, se muestran los últimos conocidos (marcados como «sin conectar»)."""
    global _tile_buffer
    if _tile_buffer is None:
        _tile_buffer = load_state().get("lastTiles") or {}
    saved = _tile_buffer
    important = False
    now = time.time()
    changed = False
    out, present = [], set()
    for tile in tiles:
        present.add(tile["name"])
        good = (tile.get("status") == "ok" and tile.get("windows")) or tile.get("status") == "paused"
        if good:
            entry = {"tile": tile, "seenAt": now if not tile.get("cachedAt") else
                     (parse_time(tile["cachedAt"]).timestamp() if parse_time(tile["cachedAt"]) else now)}
            previous = saved.get(tile["name"], {})
            old = previous.get("tile", {})
            important |= any(old.get(k) != tile.get(k) for k in ("name", "plan", "status"))
            if old != tile or entry["seenAt"] - previous.get("seenAt", 0) >= 300:
                saved[tile["name"]] = entry
                changed = True
            out.append(tile)
        elif saved.get(tile["name"]):
            out.append(stale_tile(saved[tile["name"]], note=tile.get("error")))
        else:
            out.append(tile)
    detached = unlinked_profiles()
    for name, entry in list(saved.items()):
        if name in present:
            continue
        if any(detached_tile(name, key) for key in detached):
            del saved[name]
            changed = True
            continue
        if now - entry.get("seenAt", 0) > KEEP_TILE_DAYS * 86400:
            del saved[name]
            changed = True
            continue
        out.append(stale_tile(entry))
    global _tile_dirty
    _tile_dirty |= changed
    if important or time.monotonic() - _tile_saved_at >= 300:
        flush_tiles()
    # Una tarjeta genérica de error («Claude», «Codex») sobra si ya hay cuentas recordadas.
    services = {t["name"].split(" · ")[0] for t in out if " · " in t["name"]}
    return [t for t in out if not (t["name"] in services and t.get("status") == "error")]


def stale_tile(entry: dict, note: str | None = None) -> dict:
    tile = json.loads(json.dumps(entry["tile"]))
    if tile.get("status") == "paused":
        return tile  # una cuenta en pausa no tiene límites que envejezcan
    # Sin «note», la cuenta ya no tiene sesión; con «note», sí la tiene pero falló la consulta.
    tile.update(offline=note is None, stale=note is not None,
                cachedAt=iso(parse_time(entry.get("seenAt"))), note=note)
    return tile


def safe(label: str, default, function, *args):
    """Si una fuente falla, el panel sigue con las demás (y lo deja escrito en la consola)."""
    try:
        return function(*args)
    except Exception as error:  # noqa: BLE001 — un fallo en una fuente no debe tumbar el panel
        print(f"[ChosToken] {label}: {type(error).__name__}", file=sys.stderr)
        return default


_last_ingestion: dict = {}
_FAILED_INGESTION = object()


def collect(force: bool = False) -> dict:
    if not PRICES["table"]:
        load_prices()
    with _lock:
        check_zone()
        data_warnings = []

        def read_source(source, default, reader, *args):
            value = safe(source, _FAILED_INGESTION, reader, *args)
            if value is _FAILED_INGESTION:
                data_warnings.append({"source": source, "message": "Lectura incompleta. Se conservan los datos disponibles."})
                return _last_ingestion.get(source, default)
            _last_ingestion[source] = value
            return value

        profiles = safe("perfiles de Claude", [], claude_profiles)
        # Las consultas por red y a `agy` van en paralelo mientras se leen los registros.
        with ThreadPoolExecutor(max_workers=4) as pool:
            claude_job = pool.submit(safe, "límites de Claude", [], claude_limits, profiles, force) \
                if profiles else None
            agy_job = pool.submit(safe, "límites de Antigravity", [], antigravity_limits, force)
            gemini_job = pool.submit(safe, "límites de Gemini CLI", [], gemini_cli_limits, force)
            codex_live_job = pool.submit(safe, "límites de Codex en vivo", {}, codex_live_limits, force)
            gemini_app_tiles, gemini_app = read_source("Gemini", ([], None), gemini_app_data)
            antigravity_records, antigravity = read_source(
                "Antigravity", ([], {"models": [], "months": [], "total": 0, "cost": 0, "media": {}}),
                antigravity_data)
            gemini_records = read_source("Gemini CLI", [], gemini_cli_records, force)
            codex_records, codex_tiles, codex_accounts = read_source(
                "Codex", ([], [], []), codex_data, codex_live_job)
            # Los límites de Claude traen el email de cada cuenta: hacen falta para nombrar sus tokens.
            claude_tiles = claude_job.result() if claude_job else []
            agy_tiles, gemini_tiles = agy_job.result(), gemini_job.result()
        records, claude_accounts = read_source("Claude Code", ([], []), claude_records, profiles)
        for source, caches in (
            ("Claude Code", (claude_files, desktop_files)), ("Codex", (codex_files,)),
            ("Antigravity", (antigravity_files,)), ("Gemini CLI", (gemini_files,)),
            ("Gemini", (gemini_app_logs,)),
        ):
            if any(cache.has_failures() for cache in caches) and not any(w["source"] == source for w in data_warnings):
                data_warnings.append({"source": source, "message": "Algunos archivos no se pudieron leer. Se conserva la última lectura disponible."})
        if antigravity.get("unknownDateTokens"):
            data_warnings.append({"source": "Antigravity", "message": "El consumo sin fecha se conserva en el histórico, fuera de Hoy y 30 días."})
        if antigravity.get("excludedOtherFamilies"):
            data_warnings.append({"source": "Antigravity", "message": "El uso de Claude y GPT en Antigravity se indica aparte para no sumar duplicados sin verificar."})
        tiles = list(claude_tiles) + codex_tiles + agy_tiles + gemini_tiles
        providers = safe("historial de cuotas", tiles, remember_tiles, tiles) + gemini_app_tiles
        sources = (records, codex_records, antigravity_records, gemini_records)
        # Los lectores entregan listas nuevas al cambiar. Nunca se modifican las listas reutilizadas.
        summary = _summary_memo.get(sources, lambda: usage_summary(sources))
        result = {
            "refreshedAt": iso(dt.datetime.now(dt.timezone.utc)),
            "providers": providers,
            **summary,
            "antigravity": antigravity,
            "geminiApp": gemini_app,
            "dataWarnings": data_warnings,
            "platform": SYSTEM,
            "claudeAccounts": [dict(a, service="Claude", account=bool(a["account"])) for a in claude_accounts],
            "codexAccounts": [dict(a, account=bool(a["account"])) for a in codex_accounts],
            "profiles": safe("perfiles locales", [], configured_profiles),
            "pendingProfiles": safe("perfiles pendientes", [], pending_profiles),
            "hiddenTiles": safe("tarjetas ocultas", [], lambda: sorted(hidden_tiles())),
        }
        # También las rutas y los modelos locales pueden contener un correo.
        return private_copy(result) if "@" in str(result) else result


_summary_memo = LastResult()


def usage_summary(sources):
    cutoff = period_start()
    today = dt.datetime.now().strftime("%Y-%m-%d")
    by_day: dict[str, dict[str, int]] = {}
    totals: dict[str, int] = {}
    models: dict[tuple, dict] = {}
    tools: dict[str, dict] = {}
    projects: dict[str, dict] = {}
    cost_total = {"cost": 0.0, "cost30": 0.0, "costToday": 0.0}
    day_costs: dict[str, dict] = {}
    impact_total = {"wh30": 0.0, "whToday": 0.0, "waterDirectMl30": 0.0, "waterDirectMlToday": 0.0,
                    "waterTotalMl30": 0.0, "waterTotalMlToday": 0.0}
    impact_by_day: dict[str, dict[str, float]] = {}
    impact_by_family: dict[str, dict] = {}
    activity = set()
    for row in chain.from_iterable(sources):
        day, family, tool, model, tokens, folder, cost = row[:7]
        if not day:
            continue
        impact = row[7] if len(row) > 7 and row[7] is not None else impact_of(family, model, None, tokens)
        wh, water_direct, water_total = impact
        activity.add(day)
        if not cutoff <= day <= today:
            continue
        add_cost(cost_total, day, cutoff, today, cost, tokens)
        add_cost(day_costs.setdefault(day, {"cost": 0.0}), day, cutoff, today, cost, tokens)
        impact_total["wh30"] += wh
        impact_total["waterDirectMl30"] += water_direct
        impact_total["waterTotalMl30"] += water_total
        day_imp = impact_by_day.setdefault(day, {"wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0})
        day_imp["wh"] += wh
        day_imp["waterDirectMl"] += water_direct
        day_imp["waterTotalMl"] += water_total
        fam_imp = impact_by_family.setdefault(family, {
            "family": family, "label": LABELS.get(family, family.title()),
            "tokens": 0, "wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0,
            "byDay": {},
        })
        fam_imp["tokens"] += tokens
        fam_imp["wh"] += wh
        fam_imp["waterDirectMl"] += water_direct
        fam_imp["waterTotalMl"] += water_total
        fam_day = fam_imp["byDay"].setdefault(day, [0, 0.0, 0.0, 0.0])
        fam_day[0] += tokens
        fam_day[1] += wh
        fam_day[2] += water_direct
        fam_day[3] += water_total
        if day == today:
            impact_total["whToday"] += wh
            impact_total["waterDirectMlToday"] += water_direct
            impact_total["waterTotalMlToday"] += water_total
        clean_folder = normalize_project_path(folder)
        pkey = project_key(clean_folder)
        name = project_name(clean_folder)
        if pkey not in projects:
            projects[pkey] = {"name": name, "path": clean_folder, "tokens": 0, "today": 0,
                              "tools": {}, "models": {}, "last": day,
                              "cost": 0.0, "cost30": 0.0, "costToday": 0.0}
        project = projects[pkey]
        add_cost(project, day, cutoff, today, cost, tokens)
        project["tokens"] += tokens
        project["tools"][tool] = project["tools"].get(tool, 0) + tokens
        project["models"][model] = project["models"].get(model, 0) + tokens
        project["last"] = max(project["last"], day)
        if day == today:
            project["today"] += tokens
        daily = by_day.setdefault(day, {})
        daily[family] = daily.get(family, 0) + tokens
        totals[family] = totals.get(family, 0) + tokens
        key = (model, tool)
        if key not in models:
            models[key] = {"model": model, "tool": tool, "family": family, "tokens": 0, "today": 0,
                           "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
                           "wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0}
        entry = models[key]
        add_cost(entry, day, cutoff, today, cost, tokens)
        entry["tokens"] += tokens
        entry["wh"] += wh
        entry["waterDirectMl"] += water_direct
        entry["waterTotalMl"] += water_total
        if tool not in tools:
            tools[tool] = {"tool": tool, "tokens": 0, "today": 0, "days": set(),
                           "cost": 0.0, "cost30": 0.0, "costToday": 0.0}
        tool_entry = tools[tool]
        add_cost(tool_entry, day, cutoff, today, cost, tokens)
        tool_entry["tokens"] += tokens
        tool_entry["days"].add(day)
        if day == today:
            entry["today"] += tokens
            tool_entry["today"] += tokens

    # Días seguidos con actividad, contando hasta hoy (o ayer si hoy aún no).
    streak, cursor = 0, dt.date.today()
    if today not in activity:
        cursor -= dt.timedelta(days=1)
    while cursor.isoformat() in activity:
        streak += 1
        cursor -= dt.timedelta(days=1)

    repeated = collections.Counter(p["name"] for p in projects.values())
    for item in projects.values():
        if repeated[item["name"]] > 1:
            item["name"] = item["name"] + " · " + (os.path.basename(os.path.dirname(item["path"])) or "raíz")
    for entry in chain(models.values(), tools.values(), projects.values(), day_costs.values(),
                       (cost_total,)):
        finalize_cost(entry)
    return {
        "spend": {
            "providers": [{"provider": f, "label": LABELS.get(f, f.title()), "tokens": t}
                          for f, t in totals.items() if t > 0],
            "days": [{"date": d, "providers": [{"provider": f, "tokens": t} for f, t in fams.items()]}
                     for d, fams in sorted(by_day.items())],
        },
        "models": sorted(models.values(), key=lambda m: -m["tokens"])[:8],
        "tools": [dict({k: v for k, v in t.items() if k != "days"}, activeDays=len(t["days"]))
                  for t in sorted(tools.values(), key=lambda t: -t["tokens"])],
        "cost": {"cost30": cost_total["cost30"], "today": cost_total["costToday"],
                 "byDay": {day: entry["cost"] for day, entry in day_costs.items()},
                 "coverageByDay": {day: {k: entry[k] for k in ("pricedTokens", "unpricedTokens")}
                                   for day, entry in day_costs.items()},
                 "pricedTokens": cost_total["pricedTokens30"],
                 "unpricedTokens": cost_total["unpricedTokens30"],
                 "pricedTokensToday": cost_total["pricedTokensToday"],
                 "unpricedTokensToday": cost_total["unpricedTokensToday"],
                 "usdEur": PRICES["usd_eur"], "pricesDate": PRICES["date"], "fxDate": PRICES["fx_date"]},
        "impact": {
            **impact_total,
            "byDay": dict(sorted(impact_by_day.items())),
            "byFamily": [
                dict(item, byDay=dict(sorted(item["byDay"].items())))
                for item in sorted(impact_by_family.values(), key=lambda x: -x["wh"]) if item["tokens"] > 0
            ],
            "reference": IMPACT_REFERENCE,
        },
        "streak": streak,
        "projects": [dict({k: v for k, v in p.items() if k != "path"}, tools=sorted(({"tool": t, "tokens": v} for t, v in p["tools"].items()),
                                          key=lambda x: -x["tokens"]),
                          models=[m for m, _ in sorted(p["models"].items(), key=lambda kv: -kv[1])[:3]])
                     for p in sorted(projects.values(), key=lambda p: -p["tokens"])[:12]],
    }


# ---------------------------------------------------------------- servidor

SNAPSHOT = {"body": None, "bar": None, "at": 0.0}
_refresh_lock = threading.Lock()
_inflight = None
_pending_force = False
_forcing = False
_stopping = threading.Event()
_last_refresh_failed = False
_FAILED_REFRESH = object()


def refresh_failed():
    """Hay una lectura anterior visible, pero el último intento terminado falló."""
    with _refresh_lock:
        return bool(_last_refresh_failed and _inflight is None and SNAPSHOT["body"] is not None)


def refresh(force: bool = False):
    """Publica ambas vistas de la misma lectura. La barra solo necesita el límite más bajo."""
    data = collect(force=force)
    hidden = set(data.get("hiddenTiles") or [])
    bar = []
    for provider in data["providers"]:
        if provider.get("status") != "ok" or provider.get("name") in hidden:
            continue
        used = [w["usedPercent"] for w in provider.get("windows", [])
                if isinstance(w.get("usedPercent"), (int, float))]
        if used:
            bar.append({"name": provider["name"], "offline": bool(provider.get("offline")),
                        "stale": bool(provider.get("stale") or provider.get("cachedAt")),
                        "cachedAt": provider.get("cachedAt"),
                        "remaining": max(0, min(100, 100 - max(used)))})
    body = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
    bar_body = json.dumps(bar, separators=(",", ":"), allow_nan=False).encode()
    with _refresh_lock:
        SNAPSHOT.update(body=body, bar=bar_body, at=time.monotonic())
    safe("caché de historial", None, lambda: save_disk_cache(defer=True))


def refresh_in_background(force=False):
    """Agrupa ventanas y conserva una petición manual si la lectura era automática."""
    global _inflight, _forcing, _pending_force
    with _refresh_lock:
        if _inflight is not None:
            _pending_force |= force and not _forcing
            return _inflight
        done = threading.Event()
        if _stopping.is_set():
            done.set()
            return done
        _inflight, _forcing = done, force

    def run():
        global _inflight, _forcing, _pending_force, _last_refresh_failed
        while True:
            result = safe("refresco", _FAILED_REFRESH, refresh, _forcing)
            with _refresh_lock:
                if _pending_force:
                    _pending_force, _forcing = False, True
                    continue
                _last_refresh_failed = result is _FAILED_REFRESH
                _inflight, _forcing = None, False
                done.set()
                return

    threading.Thread(target=run, daemon=True).start()
    return done


def update_prices():
    while not _stopping.is_set():
        if safe("precios", False, refresh_prices_if_old):
            with _refresh_lock:
                pending = _inflight
            if pending:
                pending.wait()
            refresh_in_background()
        # También cubre cambios de fecha durante la suspensión del equipo.
        _stopping.wait(3600)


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
    if SYSTEM != "Windows":
        return None
    appdata = os.environ.get("APPDATA", "")
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        shutil.which(cmd + ".exe") or "",
        shutil.which(cmd + ".cmd") or "",
        str(HOME / ".local" / "bin" / f"{cmd}.exe"),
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
        content = json.loads(file.read_text(encoding="utf-8")) if local_source(file, root=folder) else {}
        key = {"claude": "oauthAccount", "codex": "tokens", "gemini": "access_token"}[provider]
        if bool(content.get(key)):
            return True
    except (OSError, ValueError, AttributeError):
        pass
    if provider == "claude" and local_source(folder / ".credentials.json", root=folder):
        return True
    return False


def _scan_profiles():
    ready_list, pending_list = [], []
    detached = unlinked_profiles()
    for provider, (_, prefix, _, _) in PROFILE_TYPES.items():
        for folder in sorted(HOME.glob(prefix + "*")):
            alias = folder.name[len(prefix):]
            if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,23}", alias) or not folder.is_dir() or not local_source(folder) or not profile_linked(provider, folder, detached):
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
        if path.parent == HOME.resolve() and path.name.lower().startswith(prefix):
            if f"{provider}/{path.name[len(prefix):].lower()}" in detached:
                return False
    return True


def unlinked_cache_path(path, detached):
    if not detached:
        return False
    path = Path(path)
    try:
        relative = path.absolute().relative_to(HOME.absolute())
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


def start_profile(provider, alias, mode="login"):
    """Gestiona solo perfiles secundarios, sin borrar archivos o historiales del proveedor."""
    if not isinstance(provider, str) or provider not in PROFILE_TYPES or not isinstance(alias, str) or not re.fullmatch(
            "[a-z0-9][a-z0-9_-]{0,23}", alias):
        raise ValueError
    variable, prefix, command, _ = PROFILE_TYPES[provider]
    folder = HOME / (prefix + alias)
    mode = {"unlink": "remove", "discard": "delete"}.get(mode, mode) if isinstance(mode, str) else mode
    if mode not in ("login", "use", "delete", "remove") or (os.path.lexists(folder) and not local_source(folder)):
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
        for cache in CACHES.values():
            with cache.lock:
                for path in list(cache.entries):
                    if unlinked_cache_path(path, {f"{provider}/{alias}"}):
                        del cache.entries[path]
                        cache.dirty = True
        return "Perfil desvinculado de ChosToken. No se ha borrado ningún archivo ni historial."
    if detached and mode == "login" and _profile_ready(provider, folder):
        set_profile_linked(provider, alias, True)
        return "Perfil vuelto a vincular. ChosToken usará la sesión existente."
    if SYSTEM not in ("Windows", "Darwin"):
        raise ProfileActionError(501, "El asistente no abre la terminal en este sistema. Usa el comando manual.")
    created = False
    retrying = False
    cli = find_profile_cli(provider) if SYSTEM == "Windows" else None
    if mode == "use":
        if {"alias": alias, "provider": provider} not in configured_profiles():
            raise ProfileActionError(409, "El perfil no está vinculado o todavía no tiene una sesión.")
        if SYSTEM == "Windows" and not cli:
            raise ProfileActionError(503, PROFILE_INSTALL_HINTS[provider])
        command = command.split()[0]
    else:
        if folder.exists():
            if _profile_ready(provider, folder):
                raise ProfileActionError(409, "Ese perfil ya existe. Comprueba la conexión o elige otro nombre.")
            retrying = True
        if SYSTEM == "Windows" and not cli:
            raise ProfileActionError(503, PROFILE_INSTALL_HINTS[provider])
        if not folder.exists():
            folder.mkdir(mode=0o700)
            created = True
    try:
        if SYSTEM == "Darwin":
            launcher = DATA / f"conectar-{provider}-{alias}.command"
            script = (f'#!/bin/zsh -il\ncd "$HOME"\nexport {variable}="$HOME/{prefix}{alias}"\n'
                      'export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"\n'
                      f'{command}\n')
            atomic_write(launcher, lambda f: f.write(script.encode()))
            launcher.chmod(0o700)
            subprocess.run(["/usr/bin/open", "-a", "Terminal", str(launcher)], check=True, timeout=5)
        else:
            env = dict(os.environ, **{variable: str(folder)})
            if cli:
                cli_dir = os.path.dirname(cli)
                env["PATH"] = cli_dir + os.pathsep + env.get("PATH", "")
            comspec = os.environ.get("COMSPEC") or "cmd.exe"
            subprocess.Popen([comspec, "/d", "/k", *command.split()], env=env, cwd=HOME,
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


LAST_SEEN = [time.monotonic()]  # monotónico: el tiempo con el Mac dormido no cuenta
IDLE_EXIT_SECONDS = 180  # la ventana consulta cada minuto; si se cierra, salimos


def exit_when_idle(server):
    while True:
        time.sleep(15)
        if time.monotonic() - LAST_SEEN[0] > IDLE_EXIT_SECONDS:
            server.shutdown()
            return


class LocalHTTPServer(ThreadingHTTPServer):
    """Capacidad de vida corta e independiente del puerto y de las credenciales de proveedores."""

    def __init__(self, address, handler):
        self.capability = secrets.token_hex(32)
        super().__init__(address, handler)

    @property
    def launch_url(self):
        return f"http://127.0.0.1:{self.server_port}/#{self.capability}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status: int, body: bytes, kind: str):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'; connect-src 'self'; base-uri 'none'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        if _inflight is not None:
            self.send_header("X-ChosToken-Updating", "1")
        if status == 200 and self.path.partition("?")[0] == "/api/usage" and refresh_failed():
            self.send_header("X-ChosToken-Refresh-Failed", "1")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self, private=False):
        host = self.headers.get("Host")
        port = self.server.server_port
        if not (host in (f"127.0.0.1:{port}", f"localhost:{port}")
                and self.headers.get("Origin") in (None, "http://" + host)
                and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin")):
            return False
        if not private:
            return True
        cap = self.headers.get("X-ChosToken", "")
        return (len(cap) == 64 and cap.isascii()
                and secrets.compare_digest(cap, self.server.capability))

    def error_message(self, status, message):
        self.send(status, json.dumps({"message": message}).encode(), "application/json")

    def do_POST(self):
        if self.path not in ("/api/profiles", "/api/currency", "/api/tiles") or not self.allowed(True):
            return self.error_message(403, "Acceso denegado. Abre ChosToken desde la aplicación.")
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 512:
                raise ValueError
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError
            if self.path == "/api/currency":
                currency = payload["currency"]
                if currency not in ("EUR", "USD"):
                    raise ValueError
                if not save_state("currency", currency):
                    return self.send(503, b"Sin acceso al estado", "text/plain")
                return self.send(200, b"{}", "application/json")
            if self.path == "/api/tiles":
                hidden = update_hidden_tiles(payload.get("action", ""), payload.get("name"))
                refresh_in_background()
                return self.send(200, json.dumps({"hiddenTiles": hidden}).encode(), "application/json")
            mode = payload.get("mode", "login")
            with _lock:  # No mezclar una lectura de perfiles con un cambio de vínculo.
                message = start_profile(payload["provider"], payload["alias"], mode)
            if mode != "use":
                refresh_in_background(force=True)
        except ProfileActionError as error:
            return self.error_message(error.status, str(error))
        except (ValueError, KeyError, TypeError):
            return self.error_message(400, "Solicitud no permitida.")
        except (OSError, subprocess.SubprocessError):
            if self.path == "/api/tiles":
                return self.error_message(503, "Sin acceso al estado.")
            return self.error_message(503, "No se pudo abrir la terminal. Usa la configuración manual.")
        self.send(200, json.dumps({"message": message}).encode(), "application/json")

    def do_GET(self):
        try:
            route = urllib.parse.urlsplit(self.path).path  # sin «?embed=1» y similares
        except ValueError:
            return self.error_message(400, "Solicitud no permitida.")
        if not self.allowed(route.startswith("/api/")):
            return self.error_message(403, "Acceso denegado. Abre ChosToken desde la aplicación.")
        if route == "/api/currency":
            currency = load_state().get("currency")
            return self.send(200, json.dumps(currency if currency in ("EUR", "USD") else None).encode(),
                             "application/json")
        if route == "/logo.png":
            return self.send(200, (HERE / "assets/logo.png").read_bytes(), "image/png")
        if route == "/api/ping":
            if self.path == "/api/ping?keep=1":
                LAST_SEEN[0] = time.monotonic()
            return self.send(200, b"chostoken", "text/plain")
        if route in ("/", "/index.html"):
            return self.send(200, (HERE / "dashboard.html").read_bytes(), "text/html; charset=utf-8")
        if route == "/api/usage":
            LAST_SEEN[0] = time.monotonic()
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            force = query.get("refresh") == ["1"]
            bar = query.get("bar") == ["1"]
            first = SNAPSHOT["body"] is None
            done = _inflight
            if force or first or time.monotonic() - SNAPSHOT["at"] > 45:
                done = refresh_in_background(force)
            if not bar and done and (force or query.get("wait") == ["1"]):
                if not done.wait(timeout=3):
                    return self.send(202, b'{"loading":true}', "application/json")
            body = SNAPSHOT["bar" if bar else "body"]
            if body is None:
                return self.send(202 if _inflight else 503, b'{"loading":true}', "application/json")
            return self.send(200, body, "application/json")
        self.send(404, b"No encontrado", "text/plain")


def find_app_browser() -> list[str] | None:
    """Chrome/Edge/Brave en modo app dan una ventana limpia, como un widget."""
    candidates = []
    if SYSTEM == "Darwin":
        for app in ("Google Chrome", "Brave Browser", "Microsoft Edge", "Chromium"):
            candidates.append(f"/Applications/{app}.app/Contents/MacOS/{app}")
    elif SYSTEM == "Windows":
        for base in filter(None, (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                                  os.environ.get("LOCALAPPDATA"))):
            candidates += [
                os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(base, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
            ]
    else:
        candidates += [shutil.which(n) or "" for n in ("google-chrome", "chromium", "brave", "microsoft-edge")]
    for path in candidates:
        if path and os.path.exists(path):
            return [path]
    return None


def open_window(url: str):
    browser = find_app_browser()
    if browser:
        try:
            subprocess.Popen(browser + [f"--app={url}", "--window-size=1400,820",
                                        f"--user-data-dir={DATA / '.window-profile'}", "--no-first-run",
                                        "--no-default-browser-check", "--disable-component-update", "--disable-background-networking"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if SYSTEM == "Windows" else 0)
            return
        except OSError:
            pass
    webbrowser.open(url)


def main():
    global _state_read_only
    parser = argparse.ArgumentParser(description="Panel local de uso de IA")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--no-open", action="store_true", help="no abrir la ventana")
    parser.add_argument("--json", action="store_true", help="imprimir los datos y salir")
    parser.add_argument("--parent-stdin", action="store_true", help="cerrar al salir la aplicación")
    parser.add_argument("--connect", choices=PROFILE_TYPES, help="asistente de perfil secundario")
    args = parser.parse_args()

    if args.connect:
        DATA.mkdir(parents=True, exist_ok=True)
        alias = input("Nombre corto para el perfil nuevo: ").strip().lower()
        try:
            print(start_profile(args.connect, alias))
        except ProfileActionError as error:
            print(error, file=sys.stderr)
            return 1
        except ValueError:
            print("Usa de 1 a 24 letras sin acentos, números, guiones o guiones bajos.")
        except (OSError, subprocess.SubprocessError):
            print("No se pudo abrir la terminal. Usa la configuración manual de Cuentas.")
        return
    if args.json:
        _state_read_only = True
        try:
            load_disk_cache()
            load_prices()
            print(json.dumps(collect(force=True), indent=2))
        finally:
            _state_read_only = False
        return

    DATA.mkdir(parents=True, exist_ok=True)
    server = None
    for port in range(args.port, args.port + 10):
        try:
            server = LocalHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            # No confiar en un servidor desconocido aunque ocupe el puerto del panel.
            continue
    if server is None:
        print("No hay ningún puerto libre entre", args.port, "y", args.port + 9)
        return
    def shutdown(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()

    def watch_parent():
        try:
            sys.stdin.buffer.read(1)
        finally:
            shutdown()

    signal.signal(signal.SIGTERM, shutdown)
    if args.parent_stdin:
        threading.Thread(target=watch_parent, daemon=True).start()
    url = server.launch_url
    if args.parent_stdin:
        # Canal privado al lanzador nativo. Nunca enviar la capacidad a stderr.
        print(url, flush=True)
    elif args.no_open:
        # Modo manual explícito: se entrega el acceso temporal solo en su terminal.
        print(f"Acceso local temporal (no compartir): {url}  (Ctrl+C para salir)", flush=True)
    else:
        print(f"ChosToken en 127.0.0.1:{server.server_port}  (Ctrl+C para salir)", flush=True)
    load_disk_cache()
    if load_state().get("knownAccounts"):
        save_state("knownAccounts", {})  # Retira el índice histórico de IDs y nombres derivados.
    load_prices()
    refresh_in_background()
    # Precios y cambio del día en segundo plano; al llegar, se recalcula.
    threading.Thread(target=update_prices, daemon=True).start()
    if not args.no_open:
        threading.Timer(0.6, open_window, args=(url,)).start()
        # Al cerrar la ventana el servidor se apaga solo (con --no-open sigue).
        threading.Thread(target=exit_when_idle, args=(server,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _stopping.set()
        server.server_close()
        with _refresh_lock:
            pending = _inflight
        if pending:
            pending.wait()
        flush_tiles()
        save_disk_cache()


if __name__ == "__main__":
    sys.exit(main())
