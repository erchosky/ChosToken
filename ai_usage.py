#!/usr/bin/env python3
"""ChosToken — panel local de límites y tokens de IA (Mac, Windows y Linux).

Solo usa la biblioteca estándar de Python. Lee lo que ya guardan en tu equipo Claude Code
(y la app de escritorio de Claude), Codex, Antigravity (solo modelos de Google), Gemini CLI
y la app de Gemini para Mac, y sirve un panel local. Desde la carpeta escucha en
http://127.0.0.1:8787 (o el siguiente puerto libre); las apps de Mac y Windows piden
un puerto libre al sistema con --port 0.

    python3 ai_usage.py            # abre el panel en una ventana
    python3 ai_usage.py --no-open  # solo el servidor
    python3 ai_usage.py --port 9000
    python3 ai_usage.py --json     # imprime los datos y sale

Ideas tomadas de TokenTracker (copia local de límites de Claude, lectura de
Antigravity y `agy usage`) y de aiusage (todo local, solo en 127.0.0.1).
"""

from __future__ import annotations

import argparse
import bisect
import collections
from contextlib import contextmanager
import hashlib
import signal
import socket
import base64
import binascii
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
import unicodedata
import urllib.request
import webbrowser
import zipfile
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
VERSION = "1.2"  # única fuente de la versión: la usan las peticiones y distribuir.py
USER_AGENT = f"ChosToken/{VERSION}"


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
    if isinstance(value, (list, tuple, set)):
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


CACHE_VERSION = 16  # súbelo si cambia lo que devuelve algún lector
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
    pending = [(str(root), 0)]
    while pending:
        folder, depth = pending.pop()
        children = []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.name.startswith("."):
                        continue
                    try:
                        # En árboles mixtos se descartan los archivos ajenos sin pedir sus metadatos.
                        wanted = entry.name.lower().endswith(endings)
                        if not wanted and not entry.is_dir(follow_symlinks=False):
                            continue
                        info = entry.stat(follow_symlinks=False)
                        if is_reference(info):
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            if depth < 16:
                                children.append((entry.path, depth + 1))
                        elif wanted and stat.S_ISREG(info.st_mode):
                            files.append((entry.path, (info.st_mtime, info.st_size)))
                    except OSError:
                        continue
        except OSError:
            continue
        pending.extend(reversed(children))
    return files


def local_entries(folder, *, directories=False, prefix="", endings=(), hidden=False):
    """Un nivel de una carpeta ya validada. Cada hijo se comprueba antes de abrirlo."""
    accepts = stat.S_ISDIR if directories else stat.S_ISREG
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                name = entry.name
                if not hidden and name.startswith("."):
                    continue
                if not name.startswith(prefix) or (endings and not os.path.normcase(name).endswith(endings)):
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not is_reference(info) and accepts(info.st_mode):
                    yield entry, (info.st_mtime, info.st_size)
    except OSError:
        return


def conversation_files(base):
    """Valida la carpeta una vez y revisa también los auxiliares de cada SQLite."""
    folder = base / "conversations"
    if not local_source(folder, root=base):
        return
    for entry, stamp in local_entries(folder, endings=(".db",)):
        for suffix in ("-wal", "-shm", "-journal"):
            try:
                info = os.lstat(entry.path + suffix)
            except FileNotFoundError:
                continue
            except OSError:
                break
            if is_reference(info) or not stat.S_ISREG(info.st_mode):
                break
            if suffix == "-wal" and info.st_size:
                stamp += (info.st_mtime, info.st_size)
        else:
            yield entry.path, stamp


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
            if self.failures and paths is not None:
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
    value = float(used)
    if not math.isfinite(value):
        value = 0.0  # NaN no debe aparecer como cuota agotada (min/max lo convertían en 100 %)
    return {"label": label, "windowSeconds": seconds,
            "usedPercent": max(0.0, min(100.0, value)),
            "resetsAt": iso(parse_time(resets)) if resets else None}


# ---------------------------------------------------------------- precios (€ / $)
#
# Como t3code y aiusage: precio por token de cada modelo según la tabla pública de
# LiteLLM, y el cambio USD→EUR de open.er-api.com. `precios.json` es una copia para
# funcionar sin internet; cada día se intenta renovar en `.cache/`. Con suscripción
# no pagas por token: es el valor que tendría ese uso a precio de API.

LITELLM_URL = "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
FX_URL = "https://open.er-api.com/v6/latest/USD"
PRICES: dict = {"table": {}, "usd_eur": 0.92, "date": None, "version": 0, "fx_date": None, "loaded": False}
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
        before = (PRICES["table"], PRICES["date"], PRICES["usd_eur"], PRICES["fx_date"])
        if best:
            PRICES.update(table=best["table"], date=best["date"])
            if valid_rate(best["fx"]) and best["fx"] > 0:
                PRICES["usd_eur"] = float(best["fx"])
        if isinstance(fx, dict) and valid_rate(fx.get("usd_eur")) and fx["usd_eur"] > 0:
            PRICES.update(usd_eur=float(fx["usd_eur"]), fx_date=valid_price_date(fx.get("date")))
        PRICES["loaded"] = True
        if before != (PRICES["table"], PRICES["date"], PRICES["usd_eur"], PRICES["fx_date"]):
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
                    LITELLM_URL, headers={"User-Agent": USER_AGENT}), timeout=5) as response:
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
                    FX_URL, headers={"User-Agent": USER_AGENT}), timeout=5) as response:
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
                             safe_label(row.get("sessionId")) or "", safe_label(row.get("cwd")) or "", breakdown,
                             int(moment.timestamp()))
            if malformed and not seen:
                return None
            mark_log(handle, path, seen)
    except OSError:
        return None
    return seen


claude_files = FileCache(parse_claude_file)

# ---------------------------------------------------------------- actividad (sección Perfil)
#
# Solo se guardan recuentos, instantes, nombres de herramientas y servidores MCP y un hash corto de cada
# archivo editado: nunca el texto de los prompts, las órdenes ni las rutas.

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_NOT_PROMPTS = ("<local-command-stdout>", "<local-command-stderr>", "[Request interrupted")


def file_mark(path) -> str | None:
    """Identificador anónimo de un archivo: permite contar archivos distintos sin guardar su ruta."""
    if not isinstance(path, str) or not path.strip():
        return None
    return hashlib.sha256(normalize_project_path(path.strip()).encode()).hexdigest()[:12]


def prompt_text(content) -> bool:
    """¿Es una instrucción escrita por la persona (no un resultado de herramienta ni un aviso del sistema)?"""
    if isinstance(content, str):
        text = content.strip()
        return bool(text) and not text.startswith(_NOT_PROMPTS)
    if not isinstance(content, list):
        return False
    kinds = {block.get("type") for block in content if isinstance(block, dict)}
    if "tool_result" in kinds or not kinds & {"text", "image"}:
        return False
    texts = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]
    return "image" in kinds or any(t.strip() and not t.strip().startswith(_NOT_PROMPTS) for t in texts)


def tool_label(name: str) -> tuple[str, str | None]:
    """mcp__servidor__herramienta → ("MCP · servidor", "servidor"); el resto, tal cual."""
    if name.startswith("mcp__"):
        parts = name.split("__")
        server = parts[1] if len(parts) > 2 and parts[1] else "mcp"
        return "MCP · " + server, server
    return name, None


def parse_claude_activity(path: str):
    """Prompts, llamadas a herramientas, archivos editados, compactaciones y límites de una sesión de Claude Code.

    Clave de cada evento: (tipo, id) para no contar dos veces lo que se repite al reanudar una sesión."""
    key = path + "#actividad"
    try:
        with open(path, "rb") as handle:
            prior = resume_log(handle, key)
            session, agent, events = (prior[0], prior[1], dict(prior[2])) if prior else ("", "", {})
            for raw in handle:
                if b'"tool_result"' in raw or not (b'"user"' in raw or b'"tool_use"' in raw
                                                   or b"compact_boundary" in raw or b'"rate_limit"' in raw):
                    continue
                row = json_object(raw)
                if row is None:
                    continue
                moment = parse_time(row.get("timestamp"))
                uid = stable_event_id(row.get("uuid"))
                if not moment or not uid:
                    continue
                epoch = int(moment.timestamp())
                session = safe_label(row.get("sessionId")) or session
                if row.get("isSidechain") and isinstance(row.get("agentId"), str):
                    agent = safe_label(row["agentId"]) or agent
                kind = row.get("type")
                message = row.get("message") if isinstance(row.get("message"), dict) else {}
                if kind == "user":
                    if not (row.get("isSidechain") or row.get("isMeta") or row.get("isCompactSummary")) \
                            and prompt_text(message.get("content")):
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
                        name, tool_id = safe_label(block.get("name")), stable_event_id(block.get("id"))
                        if not name or not tool_id:
                            continue
                        label, server = tool_label(name)
                        target = None
                        if name in EDIT_TOOLS and isinstance(block.get("input"), dict):
                            values = block["input"]
                            target = file_mark(values.get("file_path") or values.get("notebook_path"))
                        events[("t", tool_id)] = (epoch, (label, server, (target,) if target else ()))
            mark_log(handle, key, (session, agent, events))
    except OSError:
        return None
    return session, agent, events


claude_activity_files = FileCache(parse_claude_activity)
_activity: dict[str, list] = {}  # fuente → eventos por cuenta; lo rellenan los lectores al reconstruir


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
    # La lista de plugins de la cuenta comparte carpeta con las sesiones.
    folder = base / "claude-code-sessions"
    paths = []
    if local_source(folder, root=base):
        for account, _ in local_entries(folder, directories=True):
            for org, _ in local_entries(account.path, directories=True):
                for entry, stamp in local_entries(org.path, endings=(".json",)):
                    if entry.name == "account-plugins-sent.json":
                        continue
                    paths.append(entry.path)
                    for session in desktop_files.get(entry.path, stamp) or ():
                        owners[session] = account.name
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
    others = [_email_letters(e) for e in ACCOUNT_NAMES.values()
              if isinstance(e, str) and e.strip().lower() != own]
    others = [o for o in others if o]
    tag = _grow_tag(letters, others)
    clash = any(_grow_tag(o, [x for i, x in enumerate(others) if i != n] + [letters]) == tag
                for n, o in enumerate(others))
    name = tag[:1].upper() + tag[1:]
    return f"{name} {hashlib.sha256(own.encode()).hexdigest()[:3]}" if clash else name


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


def remember_name(account: str, name: str):
    # La asociación entre una cuenta y su alias solo vive en esta ejecución.
    with _known_lock:
        _known_names[account] = name


_claude_memo = LastResult()


_timeline: dict | None = None


def account_timeline(profiles: list) -> dict:
    """Qué cuenta tenía abierta cada perfil de Claude Code y desde cuándo.

    Si alguien cierra sesión y entra con otra cuenta en la misma carpeta (p. ej. dos cuentas Pro),
    sus registros no dicen de qué cuenta son: se reparten según esta línea temporal. Solo guarda
    ids de cuenta, nunca correos."""
    global _timeline
    if _timeline is None:
        saved = load_state().get("claudeTimeline")
        _timeline = {k: [[int(t), a] for t, a in v if isinstance(a, str)]
                     for k, v in (saved.items() if isinstance(saved, dict) else ()) if isinstance(v, list)}
    changed, now = False, int(time.time())
    for profile in profiles:
        account = profile.get("account")
        if not account or account.startswith("local-"):
            continue  # sin sesión o sin id real de cuenta: no hay nada que anotar
        entries = _timeline.setdefault(profile_key(profile["dir"]), [])
        if not entries or entries[-1][1] != account:
            entries.append([now, account])
            del entries[:-100]
            changed = True
    if changed:
        save_state("claudeTimeline", _timeline)
    return _timeline


def timeline_owner(entries: list, moment: int):
    """Cuenta abierta en ese momento. Lo anterior a la primera anotación, a la primera cuenta vista."""
    if len(entries) == 1 or moment < entries[0][0]:
        return entries[0][1]
    index = bisect.bisect_right([t for t, _ in entries], moment) - 1
    return entries[index][1]


def claude_records(profiles: list) -> tuple[list, list]:
    """Solo agrupa de nuevo si cambian sesiones, cuentas, precios o fecha."""
    files = [(profile, tree_files(profile["dir"] / "projects")) for profile in profiles]
    owners = desktop_sessions()
    for profile in profiles:
        if profile["account"] and profile["email"]:
            ACCOUNT_NAMES.setdefault(profile["account"], profile["email"])
    timeline = account_timeline(profiles)
    key = ([(p["account"], p["label"], paths) for p, paths in files],
           owners, ACCOUNT_NAMES.copy(), account_aliases(), json.dumps(timeline, sort_keys=True))
    result = _claude_memo.get(key, lambda: claude_records_uncached(files, owners, timeline))
    if claude_files.has_failures(path for _, paths in files for path, _ in paths):
        _claude_memo.key = None
    return result


def claude_records_uncached(files: list, owners: dict, timeline: dict | None = None) -> tuple[list, list]:
    """Registros locales y el resumen histórico por cuenta de Claude."""
    merged: dict = {}
    raw_activity = []
    for profile, paths in files:
        default_owner = profile["account"] if profile["label"] else None
        entries = (timeline or {}).get(profile_key(profile["dir"]))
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
                               activity_session(f"claude:{session or path}:{agent}"), bool(agent))
    today = dt.datetime.now().strftime("%Y-%m-%d")
    cutoff = period_start()
    named = {value[4] for value in merged.values() if value[4]}
    several = len(named) > 1
    records, accounts, labels = [], {}, {}
    for day, family, model, tokens, owner, cwd, breakdown, moment, session_key, subagent in merged.values():
        if owner not in labels:
            labels[owner] = profile_name(next((p for p, _ in files if p["account"] == owner), None),
                                         ACCOUNT_NAMES.get(owner or ""), owner)
        name = labels[owner]
        tool = f"Claude · {name}" if several or not owner else "Claude Code"
        cost = cost_of(model, breakdown)
        impact = impact_of(family, model, breakdown, tokens)
        records.append((day, family, tool, model, tokens, cwd, cost, impact,
                        activity_meta(moment, session_key, breakdown, subagent)))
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
    for owner in {item[0] for item in raw_activity}:
        if owner not in labels:
            labels[owner] = profile_name(next((p for p, _ in files if p["account"] == owner), None),
                                         ACCOUNT_NAMES.get(owner or ""), owner)
    _activity["claude"] = [(f"Claude · {labels[owner]}" if several or not owner else "Claude Code", *rest)
                           for owner, *rest in raw_activity]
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


def keychain_profile(service: str, profiles: list) -> dict | None:
    """Perfil al que pertenece una entrada del Llavero, sin red y aunque la sesión haya caducado.

    Claude Code llama «Claude Code-credentials» a la del perfil por defecto y añade
    «-<8 primeros hex del SHA-256 de la carpeta>» a la de cada CLAUDE_CONFIG_DIR."""
    suffix = service[len("Claude Code-credentials"):].lstrip("-")
    for profile in profiles:
        folder = str(profile["dir"])
        if suffix and hashlib.sha256(folder.encode()).hexdigest()[:8] == suffix.lower():
            return profile
        if not suffix and Path(folder) == HOME / ".claude":
            return profile
    return None


def claude_credentials(profiles: list) -> list[dict]:
    """Sesiones guardadas por Claude Code (Llavero en Mac, archivo en Windows/Linux).

    Solo se leen aquí. Si una ya caducó, renew_claude() la renueva y la guarda en el mismo sitio."""
    raws = []
    if SYSTEM == "Darwin":
        detached = any(key.startswith("claude/") for key in unlinked_profiles())
        # Un servicio secundario no identifica de forma fiable la carpeta que lo creó.
        services = [service for service in keychain_services()
                    if not detached or service == "Claude Code-credentials" or keychain_profile(service, profiles)]
        for service in services:
            try:
                raw = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                                     capture_output=True, text=True, timeout=5).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                raw = ""
            if raw:
                profile = keychain_profile(service, profiles)
                owner = profile["account"] if profile and profile.get("account") else None
                raws.append((raw, service, owner, ("keychain", service)))
    for profile in profiles:
        file = profile["dir"] / ".credentials.json"
        if local_source(file, root=profile["dir"]):
            try:
                raws.append((file.read_text(encoding="utf-8", errors="replace"), str(file), profile["account"],
                             ("file", str(file))))
            except OSError:
                continue
    sessions, seen = [], set()
    for raw, source, owner, store in raws:
        try:
            oauth = json.loads(raw).get("claudeAiOauth") or {}
        except (ValueError, AttributeError):
            continue
        account = oauth.get("accountUuid") or owner or profile_key(source)
        if not oauth.get("accessToken") or account in seen:
            continue
        seen.add(account)
        sessions.append({"token": oauth["accessToken"], "expires": oauth.get("expiresAt"),
                         "account": account, "plan": oauth.get("subscriptionType"),
                         "tier": oauth.get("rateLimitTier") if isinstance(oauth.get("rateLimitTier"), str) else None,
                         "refresh": oauth.get("refreshToken"), "store": store})
    return sessions


# ---------------------------------------------------------------- renovación de sesiones
#
# Las cuentas vinculadas que no usas caducan (Claude a las ~8 h, Codex a los ~10 días) y dejarían
# de actualizarse. ChosToken renueva SOLO las sesiones que ya han caducado (si la CLI las estuviera
# usando, las habría renovado ella), con el mismo cliente público que usa cada CLI, y guarda el
# resultado exactamente donde lo guarda la CLI (Llavero o archivo) sin tocar nada más. Antes de
# pedir la renovación y antes de guardarla se vuelve a leer lo guardado: si la CLI ya la renovó,
# se usa la suya. Los tokens nunca se imprimen ni se guardan en ningún otro sitio.

CLAUDE_OAUTH = ("https://platform.claude.com/v1/oauth/token", "9d1c250a-e61b-44d9-88ed-5944d1962f5e")
CODEX_OAUTH = ("https://auth.openai.com/oauth/token", "app_EMoamEEZ73f0CkXaXp7hrann")
RENEW_RETRY_SECONDS = 600
KEYCHAIN_LINE_LIMIT = 3800  # «security -i» no admite líneas mucho más largas
_renew_lock = threading.Lock()
_renewals: dict = {}  # almacén → (último intento, huella del refresh rechazado o None)


def seconds_or(value, default: float) -> float:
    """Duración que manda un servidor: si no es un número razonable, la predeterminada."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) and 0 < number < 10 * 365 * 86400 else default


def secret_mark(value) -> str:
    """Huella para comparar un secreto sin guardarlo."""
    return hashlib.sha256(str(value).encode()).hexdigest()[:16]


def renew_allowed(store: str, refresh) -> bool:
    last, rejected = _renewals.get(store, (None, None))
    if not refresh or (rejected and rejected == secret_mark(refresh)):
        return False  # ese refresh ya fue rechazado: hay que volver a iniciar sesión en la CLI
    return last is None or time.monotonic() - last >= RENEW_RETRY_SECONDS


def mark_renewal(store: str, rejected=None):
    _renewals[store] = (time.monotonic(), rejected)


def oauth_refresh(url: str, body: dict) -> tuple[int, dict]:
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with open_provider_request(request, timeout=8) as response:
            return response.status, json_object(response.read()) or {}
    except urllib.error.HTTPError as error:
        error.close()
        return error.code, {}
    except (urllib.error.URLError, TimeoutError, ValueError):
        return 0, {}


def keychain_item(service: str) -> tuple[str | None, str | None]:
    """Cuenta del ítem del Llavero y su contenido."""
    try:
        attributes = subprocess.run(["security", "find-generic-password", "-s", service],
                                    capture_output=True, text=True, timeout=5).stdout
        secret = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None, None
    return keychain_account(attributes), (secret or None)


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


def keychain_writable(service: str, account: str | None, content_size: int) -> bool:
    """Si se podría guardar la sesión renovada. Se comprueba ANTES de renovarla: una sesión renovada
    que no se puede guardar deja a Claude Code con un refresh ya gastado, o sea, sin sesión."""
    if not account or any(c in account + service for c in '"\\\r\n'):
        return False
    # El contenido renovado ocupa algo más (tokens nuevos) y va en hexadecimal: el doble.
    return len(f'add-generic-password -U -a "{account}" -s "{service}" -X ""') + (content_size + 600) * 2 \
        <= KEYCHAIN_LINE_LIMIT


def keychain_save(service: str, account: str, content: str) -> bool:
    """Igual que Claude Code: «security -i» por la entrada estándar, nunca en los argumentos."""
    if not keychain_writable(service, account, 0):
        return False
    command = f'add-generic-password -U -a "{account}" -s "{service}" -X "{content.encode().hex()}"\n'
    if len(command) > KEYCHAIN_LINE_LIMIT:
        return False
    try:
        subprocess.run(["security", "-i"], input=command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return keychain_item(service)[1] == content  # se relee: más fiable que el código de salida de «security -i»


def write_secret_file(path: Path, content: str) -> bool:
    try:
        atomic_write(path, lambda f: f.write(content.encode()))
    except OSError:
        try:  # Windows no deja sustituir un archivo abierto: se reescribe en su sitio.
            path.write_text(content, encoding="utf-8")
        except OSError:
            return False
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return True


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
    return write_secret_file(Path(store[1]), content)


def renew_claude(session: dict) -> bool:
    """Renueva una sesión caducada de Claude y la guarda donde la guarda Claude Code."""
    store = session.get("store")
    if not store:
        return False
    key = "claude:" + ":".join(store)
    with _renew_lock:
        account, data = read_claude_store(store)
        oauth = (data or {}).get("claudeAiOauth")
        if not isinstance(oauth, dict) or not oauth.get("accessToken"):
            return False
        if (oauth.get("expiresAt") or 0) / 1000 > time.time() + 60:
            # Claude Code ya la renovó: se usa la suya.
            session.update(token=oauth["accessToken"], expires=oauth["expiresAt"], refresh=oauth.get("refreshToken"))
            return True
        used = oauth.get("refreshToken")
        if not renew_allowed(key, used):
            return False
        if not claude_store_writable(store, account, data):
            return False  # mejor no renovarla que dejar a Claude Code con un refresh gastado y sin sesión
        mark_renewal(key)
        status, reply = oauth_refresh(CLAUDE_OAUTH[0], {"grant_type": "refresh_token", "refresh_token": used,
                                                        "client_id": CLAUDE_OAUTH[1]})
        if status in (400, 401, 403):
            mark_renewal(key, secret_mark(used))
            return False
        access = reply.get("access_token")
        if status != 200 or not isinstance(access, str) or not access:
            return False
        fresh = dict(oauth, accessToken=access, refreshToken=reply.get("refresh_token") or used,
                     expiresAt=int((time.time() + seconds_or(reply.get("expires_in"), 3600)) * 1000))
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


def renew_codex(path: Path) -> dict | None:
    """Renueva una sesión caducada de Codex y la guarda en su auth.json, como hace Codex."""
    key = "codex:" + str(path)
    with _renew_lock:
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
        if not renew_allowed(key, used):
            return None
        if not (os.access(path, os.W_OK) and os.access(path.parent, os.W_OK)):
            return None  # sin poder guardarla, renovarla gastaría el refresh y dejaría a Codex sin sesión
        mark_renewal(key)
        status, reply = oauth_refresh(CODEX_OAUTH[0], {"client_id": CODEX_OAUTH[1], "grant_type": "refresh_token",
                                                       "refresh_token": used, "scope": "openid profile email"})
        if status in (400, 401, 403):
            mark_renewal(key, secret_mark(used))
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
        latest = dict(latest, tokens=current, last_refresh=iso(dt.datetime.now(dt.timezone.utc)))
        if not write_secret_file(path, json.dumps(latest, indent=2)):
            print("[ChosToken] No se pudo guardar la sesión renovada de Codex: abre Codex con esa cuenta.",
                  file=sys.stderr)
        return current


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
    CLAUDE_OAUTH[0], CODEX_OAUTH[0],
    "https://api.anthropic.com/api/oauth/profile",
    "https://api.anthropic.com/api/oauth/usage",
    "https://chatgpt.com/backend-api/wham/usage",
    "https://oauth2.googleapis.com/token",
    "https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
    "https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuota",
})


def open_provider_request(request, timeout=5):
    if request.full_url not in _PROVIDER_ENDPOINTS:
        raise ValueError("Destino de cuota no permitido")
    return _PROVIDER_HTTP.open(request, timeout=timeout)


def fetch_claude_usage(token: str) -> tuple[list | None, str | None]:
    request = urllib.request.Request(
        "https://api.anthropic.com/api/oauth/usage",
        headers={"Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20",
                 "User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with open_provider_request(request) as response:
            body = json_object(response.read())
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
                 "User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with open_provider_request(request) as response:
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
    state = load_state()
    sessions = claude_credentials(profiles)
    if not sessions:
        return [{"name": "Claude", "status": "error", "windows": [], "error": "Inicia sesión en Claude Code"}]
    saved_free = {key for key in state.get("freeAccounts") or [] if isinstance(key, str)}
    free = {claude_account_reference(key) for key in saved_free}

    def query(session):
        key = session["account"]
        expired = isinstance(session["expires"], (int, float)) and session["expires"] / 1000 < time.time()
        if expired and safe("renovar sesión de Claude", False, renew_claude, session):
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
        profile = next((p for p in profiles if p["account"] in (account, key)
                        or (info.get("email") and p["email"] == info["email"])), None)
        if profile and profile["account"]:
            account = profile["account"]
        email = info.get("email") or (profile or {}).get("email") or ACCOUNT_NAMES.get(account)
        if email:
            ACCOUNT_NAMES[account] = email
        name = "Claude · " + profile_name(profile, email, account)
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
            return account, True, {"name": name, "key": tile_key("claude", account), "status": "paused",
                                   "windows": [], "plan": "Free",
                                   "error": "El plan gratuito no incluye cuotas de Claude Code."}
        hit = _claude_cache.get(account)
        # Solo se reutiliza una lectura buena y con el mismo token: un error («Sesión caducada», sin red)
        # no debe seguir saliendo cuando la sesión ya se ha renovado.
        if (not expired and hit and time.time() - hit[0] < (60 if force else 180)
                and hit[1].get("status") == "ok" and hit[2] == secret_mark(session["token"])):
            return account, False, dict(hit[1], name=name)
        plan = session.get("plan") or ""
        plan = PLAN_NAMES.get(plan.lower(), plan.title()) if isinstance(plan, str) else ""
        tier = (session.get("tier") or "").lower()
        if plan == "Max":  # el nivel dice si es Max 5x o Max 20x
            plan += " 20x" if "20x" in tier else " 5x" if "5x" in tier else ""
        tile = {"name": name, "key": tile_key("claude", account), "status": "ok", "windows": [],
                "plan": plan or None}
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
        _claude_cache[account] = (time.time(), tile, secret_mark(session["token"]))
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


def tile_key(service: str, identity) -> str:
    """Identificador estable y anónimo de una tarjeta (nunca el id de la cuenta ni el correo)."""
    return f"{service}:" + hashlib.sha256(str(identity).encode()).hexdigest()[:12]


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
                                        total, cwd, breakdown, int(moment.timestamp())))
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

_CODEX_SILENT = {"UserMessage", "AgentMessage", "Reasoning", "ContextCompaction", "SubAgentActivity"}
_CODEX_TOOLS = {"CommandExecution": "Terminal", "FileChange": "Editar archivos", "ImageView": "Ver imagen",
                "WebSearch": "Búsqueda web", "Extension": "Extensión"}


def parse_codex_activity(path: str):
    """Actividad de una sesión de Codex: prompts, herramientas, MCP, archivos, compactaciones y límites agotados."""
    key = path + "#actividad"
    try:
        with open(path, "rb") as handle:
            prior = resume_log(handle, key)
            subagent, events, compacted = (prior[0], dict(prior[1]), prior[2]) if prior else (False, {}, 0)
            for raw in handle:
                if not any(m in raw for m in (b"item_completed", b'"session_meta"', b'"compacted"', b'"rate_limits"')):
                    continue
                row = json_object(raw)
                payload = row.get("payload") if row else None
                if not isinstance(payload, dict):
                    continue
                moment = parse_time(row.get("timestamp"))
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
                    item_type, item_id = safe_label(item.get("type")), stable_event_id(item.get("id"))
                    if not item_type or not item_id:
                        continue
                    if item_type == "UserMessage":
                        events[("p", item_id)] = (epoch, None)
                    elif item_type == "ContextCompaction":
                        events[("c", item_id)] = (epoch, None)
                    elif item_type == "McpToolCall":
                        server = safe_label(item.get("server")) or "mcp"
                        events[("t", item_id)] = (epoch, ("MCP · " + server, server, ()))
                    elif item_type not in _CODEX_SILENT:
                        targets = ()
                        if item_type == "FileChange" and isinstance(item.get("changes"), dict):
                            targets = tuple(filter(None, (file_mark(p) for p in item["changes"])))
                        events[("t", item_id)] = (epoch, (_CODEX_TOOLS.get(item_type, item_type), None, targets))
                    continue
                limits = payload.get("rate_limits")
                if payload.get("type") == "token_count" and isinstance(limits, dict):
                    for slot in ("primary", "secondary"):
                        part = limits.get(slot)
                        used = part.get("used_percent") if isinstance(part, dict) else None
                        if isinstance(used, (int, float)) and not isinstance(used, bool) and used >= 100:
                            # Una vez por ventana: el mismo límite agotado se repite en cada aviso.
                            window = f"{slot}:{part.get('resets_at') or part.get('window_minutes')}"
                            events.setdefault(("l", window), (epoch, None))
            mark_log(handle, key, (subagent, events, compacted))
    except OSError:
        return None
    # «compacted» y ContextCompaction describen lo mismo: solo se usa el primero si falta el segundo.
    if any(k[0] == "c" for k in events):
        events = {k: v for k, v in events.items() if k[0] != "cx"}
    else:
        events = {(("c", k[1]) if k[0] == "cx" else k): v for k, v in events.items()}
    return subagent, events


codex_activity_files = FileCache(parse_codex_activity)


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
    que gastes en otros ordenadores. Si una sesión ya caducó, renew_codex() la renueva y la
    guarda en su auth.json, como haría Codex."""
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
            # Caducado: se renueva y se guarda como lo haría Codex, para que la cuenta siga al día.
            renewed = safe("renovar sesión de Codex", None, renew_codex, profile["dir"] / "auth.json") or {}
            token = renewed.get("access_token")
            if not token or (jwt_claims(token).get("exp") or 0) < time.time():
                return None
        request = urllib.request.Request("https://chatgpt.com/backend-api/wham/usage", headers={
            "Authorization": f"Bearer {token}", "ChatGPT-Account-Id": account,
            "Accept": "application/json", "User-Agent": USER_AGENT})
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
    # La firma se toma después: si se ha renovado algún auth.json, la siguiente lectura no repite la consulta.
    signature = [(key, file_stamp(p["dir"] / "auth.json")) for key, p in profiles.items()]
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
    codex_events = []
    for session_id, (records, account) in sessions.items():
        tool = f"Codex · {labels[account]}" if several else "Codex"
        session_key = activity_session(f"codex:{session_id}")
        subagent, events = activity.get(session_id, (False, {}))
        for (kind, uid), (epoch, extra) in events.items():
            codex_events.append((tool, kind, epoch, extra, f"{session_id}:{uid}", subagent))
        for row in records:
            day, family, _, model, tokens, cwd, breakdown = row[:7]
            cost = cost_of(model, breakdown)
            impact = impact_of(family, model, breakdown, tokens)
            out.append((day, family, tool, model, tokens, cwd, cost, impact,
                        activity_meta(row[7] if len(row) > 7 else None, session_key, breakdown, subagent)))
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
        # Una cuenta que solo ha generado imágenes también aparece, aunque no tenga tokens.
        entry = summary.get(account) or summary.setdefault(account, {
            "service": "Codex", "account": account, "name": labels.get(account) or label(account),
            "plan": (names.get(account) or {}).get("plan"), "today": 0, "days30": 0, "total": 0,
            "cost": 0.0, "cost30": 0.0, "costToday": 0.0, "first": min(days), "last": max(days), "models": {}})
        entry["images"] = {"total": len(days), "days30": sum(d >= cutoff for d in days),
                           "today": sum(d == today for d in days)}

    _activity["codex"] = codex_events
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
        tile = {"name": name, "key": tile_key("codex", account), "status": "ok", "windows": [],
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
                return normalize_project_path(urllib.parse.unquote(uri[len("file://"):]))
    found = re.search(rb"file://(/[\x21-\x7e]+?)(?=[^\x21-\x7e]|$)", meta)
    return normalize_project_path(urllib.parse.unquote(found.group(1).decode("ascii", "replace"))) if found else ""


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
    info = os.stat(path)
    # La fecha de creación no cambia al seguir la conversación otro día; la de modificación sí.
    created = getattr(info, "st_birthtime", None) or info.st_mtime
    fallback = dt.datetime.fromtimestamp(created, dt.timezone.utc)
    fallback_day = local_day(fallback)
    steps = {}

    def step_moment(index):
        """Hora guardada en los metadatos de un paso (steps.metadata → campo 1 = Timestamp)."""
        if index is None:
            return None
        if index not in steps:
            row = connection.execute("select metadata from steps where idx=?", (index,)).fetchone()
            steps[index] = row[0] if row else None
        if not steps[index]:
            return None
        try:
            stamp = pb_first(pb_fields(pb_first(pb_fields(steps[index]), 1, b"")), 1)
        except (ValueError, TypeError, IndexError):
            return None
        if not isinstance(stamp, int) or not 1_500_000_000 < stamp < 4_102_444_800:
            return None  # 2017–2100: fuera de eso es un dato dañado (o en ms)
        return dt.datetime.fromtimestamp(stamp, dt.timezone.utc)

    tool_steps = connection.execute(
        "select idx,step_payload from steps where idx>? and instr(step_payload, 'generate_')>0", (start,))
    for idx, payload in tool_steps:
        payload = payload.encode() if isinstance(payload, str) else payload or b""
        for kind, call, done in (("image", b"generate_image", b"Generated image is saved"),
                                 ("video", b"generate_video", b"Generated video")):
            if call in payload and done in payload:
                stamp = re.search(rb"Created At: (\d{4}-\d\d-\d\dT[\d:]+(?:[+-]\d\d:\d\d|Z)?)", payload)
                moment = (parse_time(stamp.group(1).decode()) if stamp else None) or step_moment(idx)
                found = re.search(rb"(gemini-[\d.]+(?:-[a-z]+)*-(?:image|video)(?:-preview)?|veo-[\d.]+(?:-[a-z]+)*|imagen-[\d.]+(?:-[a-z]+)*)", payload)
                # Sin «Created At» se usa la hora del paso y, si tampoco la hay, la creación del archivo.
                media.append((idx, local_day(moment) if moment else fallback_day, kind,
                              found.group(1).decode() if found else ""))
    meta = b"".join(row[0] or b"" for row in connection.execute("select data from trajectory_metadata_blob"))
    # Carpeta de trabajo de la conversación: el primer file:// que guarda Antigravity.
    workspace = antigravity_workspace(meta)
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
            # Sin hora propia se hereda la de la generación anterior (van en orden); se resuelve al final.
            records.append([step_moment(step_index), family_of(model or display, "gemini"), model, display,
                            tokens, private_text(workspace), breakdown])
        except (ValueError, TypeError, IndexError):
            continue
    known = next((r[0] for r in records if r[0]), None) or fallback
    for record in records:
        known = record[0] = record[0] or known
        record.append(int(record[0].timestamp()))  # 8.º campo: instante, para el perfil
        record[0] = local_day(record[0])
    records = [tuple(r) for r in records]
    keep_recent(_ag_steps, path, (inode, last, media), 256)
    media = [(day, kind, model) for _, day, kind, model in media]
    return {"tokens": records, "media": media}


antigravity_files = FileCache(parse_antigravity_db)


_antigravity_memo = LastResult()


def antigravity_data():
    files = tuple(item for base in ANTIGRAVITY_DIRS for item in conversation_files(base))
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
        session_key = activity_session(f"antigravity:{path}")
        records.extend(tuple(row) + (session_key,) for row in parsed.get("tokens", []))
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


def google_model(model: str, display: str) -> bool:
    """Solo cuenta lo que es seguro que es de Google. El id interno puede ser opaco
    («MODEL_PLACEHOLDER_…»), así que se mira también el nombre visible, y ante la duda se descarta."""
    for name in (model, display):
        if family_of(name or "", "") in ("anthropic", "openai"):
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
    cutoff = period_start()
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
                        # Con un id opaco («MODEL_PLACEHOLDER_…») el nombre visible dice si es Flash o Pro.
                        impact_of(family, f"{model} {base}".strip(), breakdown, tokens),
                        activity_meta(row[7] if len(row) > 7 else None, row[8] if len(row) > 8 else "",
                                      breakdown)))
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
        # La consulta periódica ejecuta directamente la CLI, sin pasar por lanzadores de CMD.
        candidates = [
            os.path.join(local, "agy", "bin", "agy.exe"),
            shutil.which("agy.exe") or "",
        ]
        return next((path for path in candidates if path.lower().endswith(".exe") and os.path.isfile(path)), None)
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
    unavailable = [{"name": "Antigravity", "key": "antigravity", "status": "error", "windows": [],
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
            tile = tiles.setdefault(spec[0], {"name": spec[0], "key": "antigravity", "status": "ok", "windows": []})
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
    logs = GEMINI_APP_CACHE / "Logs"
    paths = sorted((entry.path, stamp) for entry, stamp in local_entries(logs, endings=(".log",))) \
        if local_source(logs, root=GEMINI_APP_CACHE) else []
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
        output = counts["output"] + counts["thoughts"]
        # toolUsePromptTokenCount corresponde a la entrada.
        input_tokens = counts["input"] + counts["tool"]
        total = max(counts["total"], input_tokens + output)
        if total <= 0:
            continue
        model = safe_label(message.get("model")) or "gemini"
        breakdown = None
        if total == input_tokens + output and counts["cached"] <= counts["input"]:
            breakdown = (input_tokens - counts["cached"], output, counts["cached"], 0)
        identifier = stable_event_id(message.get("id")) or f"{profile_key(path)}:{len(seen)}"
        if identifier not in seen or seen[identifier][4] <= total:
            seen[identifier] = (local_day(moment), family_of(model, "gemini"), "Gemini CLI", model,
                                total, project, breakdown, int(moment.timestamp()))
    return None if malformed and not seen else seen


gemini_files = FileCache(parse_gemini_file)

GEMINI_EDIT_TOOLS = {"write_file", "replace", "edit", "write", "edit_file"}


def parse_gemini_activity(path: str):
    """Prompts, herramientas y archivos editados de una sesión de Gemini CLI."""
    messages = gemini_messages(path)
    if messages is None:
        return None
    events = {}
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        moment = parse_time(message.get("timestamp"))
        if not moment:
            continue
        epoch = int(moment.timestamp())
        uid = stable_event_id(message.get("id")) or str(index)
        content = message.get("content")
        if isinstance(content, list):  # Gemini guarda partes {"text": ...} sin tipo
            content = " ".join(part["text"] for part in content if isinstance(part, dict) and isinstance(part.get("text"), str))
        if message.get("type") == "user" and prompt_text(content):
            events[("p", uid)] = (epoch, None)
        for number, call in enumerate(message.get("toolCalls") or ()):
            if not isinstance(call, dict):
                continue
            name = safe_label(call.get("name")) or "herramienta"
            args = call.get("args") if isinstance(call.get("args"), dict) else {}
            target = file_mark(args.get("file_path") or args.get("absolute_path")) if name in GEMINI_EDIT_TOOLS else None
            events[("t", stable_event_id(call.get("id")) or f"{uid}:{number}")] = (epoch, (name, None, (target,) if target else ()))
    return events


gemini_activity_files = FileCache(parse_gemini_activity)


def gemini_profiles():
    yield GEMINI_DIR, "Gemini CLI"
    detached = unlinked_profiles()
    for folder in sorted(HOME.glob(".chostoken-*")):
        label = profile_label(folder, "chostoken")
        if label and local_source(folder / ".gemini") and profile_linked("gemini", folder, detached) and (folder / ".gemini").is_dir():
            yield folder / ".gemini", "Gemini CLI · " + label.capitalize()


_gemini_memo = LastResult()


def gemini_session_files(root, name):
    """Detecta sesiones nuevas en cada pasada y consulta .project_root una vez por proyecto."""
    folder = root / "tmp"
    if not local_source(folder, root=root):
        return
    for project, _ in local_entries(folder, directories=True, hidden=True):
        chats = os.path.join(project.path, "chats")
        try:
            info = os.lstat(chats)
        except OSError:
            continue
        if is_reference(info) or not stat.S_ISDIR(info.st_mode):
            continue
        project_stamp = None
        try:
            marker = os.lstat(os.path.join(project.path, ".project_root"))
            if not is_reference(marker) and stat.S_ISREG(marker.st_mode):
                project_stamp = (marker.st_mtime, marker.st_size)
        except OSError:
            pass
        for entry, stamp in local_entries(chats, prefix="session-", endings=(".json", ".jsonl")):
            yield name, entry.path, stamp, project_stamp


def gemini_cli_records() -> list:
    files = [item for root, name in gemini_profiles() for item in gemini_session_files(root, name)]

    def build():
        merged = {}
        for name, path, stamp, project_stamp in files:
            if stamp:
                for key, record in (gemini_files.get(path, (stamp, project_stamp)) or {}).items():
                    identity = (name, key)
                    if identity not in merged or merged[identity][1][4] <= record[4]:
                        merged[identity] = (activity_session(f"gemini:{path}"), record)
        events = {}
        for name, path, stamp, _ in files:
            for (kind, uid), (epoch, extra) in ((gemini_activity_files.get(path, stamp) or {}).items() if stamp else ()):
                events[(name, kind, uid)] = (name, kind, epoch, extra, f"{path}:{uid}", False)
        _activity["gemini"] = list(events.values())
        out = []
        for (name, _), (session_key, record) in merged.items():
            day, family, _, model, total, project, breakdown = record[:7]
            out.append((day, family, name, model, total, project, cost_of(model, breakdown),
                        impact_of(family, model, breakdown, total),
                        activity_meta(record[7] if len(record) > 7 else None, session_key, breakdown)))
        return out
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
    def as_dict(raw):
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}

    try:
        with open_provider_request(request) as response:
            return response.status, as_dict(response.read())
    except urllib.error.HTTPError as error:
        try:
            return error.code, as_dict(error.read())
        except (ValueError, OSError):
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
    tile = {"name": name, "key": tile_key("gemini-cli", creds_file.parent), "status": "error", "windows": [],
            "layout": "models"}
    login_hint = "Abre «gemini» en la terminal e inicia sesión con Google"
    try:
        if not local_source(creds_file, root=creds_file.parent):
            return [dict(tile, error=login_hint)]
        creds = json.loads(creds_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [dict(tile, error=login_hint)]
    if not isinstance(creds, dict):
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
            renew_key = "gemini:" + str(creds_file)
            if not renew_allowed(renew_key, creds["refresh_token"]):
                return [dict(tile, error=login_hint)]
            mark_renewal(renew_key)
            status, data = google_post("https://oauth2.googleapis.com/token", urllib.parse.urlencode({
                "client_id": client[0], "client_secret": client[1],
                "refresh_token": creds["refresh_token"], "grant_type": "refresh_token"}).encode(),
                {"Content-Type": "application/x-www-form-urlencoded"})
            if status in (400, 401) and str(data.get("error")) in ("invalid_grant", "unauthorized_client"):
                mark_renewal(renew_key, secret_mark(creds["refresh_token"]))  # revocado: no se insiste
            if status != 200 or not data.get("access_token"):
                return [dict(tile, error=login_hint if status else "Sin conexión")]
            token = data["access_token"]
            _renewals.pop(renew_key, None)  # funcionó: la próxima vez puede renovar sin esperar
            cache.update(token=token, expires=time.time() + seconds_or(data.get("expires_in"), 3000))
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
    if status in (401, 403):
        cache.clear()
        return [dict(tile, error=login_hint)]
    no_quota = dict(tile, status="paused", error="Esta cuenta no informa de cuotas de Gemini CLI")
    if status == 200 and not quota.get("buckets"):
        return [no_quota]  # la sesión es válida: no hay que pedir que vuelva a entrar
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
    return [dict(tile, status="ok", windows=windows, plan=plan)] if windows else [dict(no_quota, plan=plan)]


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
    _claude_tiles.update(at=0.0, key=None, value=None)
    _services_cache.update(at=0.0, names=[])
    _claude_cache.clear()
    if provider == "claude":
        _profile_info.clear()
    _codex_live_cache.update(at=0.0, value={}, profiles=None)
    _gemini_caches.clear()
    _claude_memo.key = None
    _codex_memo.key = None
    _gemini_memo.key = None
    _summary_memo.key = None
    _last_ingestion.pop({"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI"}[provider], None)


def flush_tiles():
    global _tile_dirty, _tile_saved_at
    with _tile_lock:
        if _tile_dirty and save_state("lastTiles", _tile_buffer):
            _tile_dirty = False
            _tile_saved_at = time.monotonic()


def remember_tiles(tiles: list) -> list:
    """Cada cuenta sigue en el panel aunque hayas cambiado de sesión: si ahora no se pueden
    leer sus límites, se muestran los últimos conocidos (marcados como «sin conectar»)."""
    with _tile_lock:
        return _remember_tiles(tiles)


def _remember_tiles(tiles: list) -> list:
    global _tile_buffer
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
                     (parse_time(tile["cachedAt"]).timestamp() if parse_time(tile["cachedAt"]) else now)}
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
    global _tile_dirty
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
    ta, tb = parse_time(a), parse_time(b)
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
    reset = parse_time(resets).timestamp() if resets and parse_time(resets) else None
    left = 100.0 - used
    out = {"ratePerHour": round(rate * 3600, 2)}
    if rate > 0:
        seconds = left / rate
        if reset is None or now + seconds < reset:
            out["exhaustsAt"] = iso(dt.datetime.fromtimestamp(now + seconds, dt.timezone.utc))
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
    # Una sola carga: sin tabla de precios no hay que releerla (ni invalidar cachés) en cada lectura.
    if not PRICES.get("loaded"):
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
            gemini_records = read_source("Gemini CLI", [], gemini_cli_records)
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
        ready_profiles, waiting_profiles = safe("perfiles locales", ([], []), _scan_profiles)
        safe("previsión de cuotas", None, forecast_windows, tiles)
        providers = safe("historial de cuotas", tiles, remember_tiles, tiles) + gemini_app_tiles
        sources = (records, codex_records, antigravity_records, gemini_records)
        # Los lectores entregan listas nuevas al cambiar. Nunca se modifican las listas reutilizadas.
        summary = _summary_memo.get(sources, lambda: usage_summary(sources))
        # Cada fuente con su actividad: al usar una herramienta solo se recalcula su parte del perfil.
        parts = (("claude", records), ("codex", codex_records), ("antigravity", antigravity_records),
                 ("gemini", gemini_records))
        profile = safe("perfil", {"streams": []}, lambda: merge_profile_parts([
            _profile_memo[name].get((rows, _activity.get(name, ())),
                                    lambda rows=rows, name=name: profile_part(rows, _activity.get(name, ())))
            for name, rows in parts]))
        plans = {tile.get("name"): tile.get("plan") for tile in providers
                 if isinstance(tile, dict) and tile.get("plan") and tile.get("name")}
        profile = dict(profile, plans=plans)
        result = {
            "refreshedAt": iso(dt.datetime.now(dt.timezone.utc)),
            "providers": providers,
            **summary,
            "antigravity": antigravity,
            "profile": profile,
            "geminiApp": gemini_app,
            "dataWarnings": data_warnings,
            "platform": SYSTEM,
            "claudeAccounts": [dict(a, service="Claude", account=bool(a["account"])) for a in claude_accounts],
            "codexAccounts": [dict(a, account=bool(a["account"])) for a in codex_accounts],
            "profiles": ready_profiles,
            "pendingProfiles": waiting_profiles,
            "hiddenTiles": safe("tarjetas ocultas", [], migrate_hidden, providers),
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
    # 1.º Agrupa las filas iguales (día, familia, herramienta, modelo, carpeta). Hay decenas de miles
    # de registros, pero pocos grupos: el trabajo caro de abajo se hace una vez por grupo.
    groups: dict[tuple, list] = {}
    for row in chain.from_iterable(sources):
        day = row[0]
        if not day or day > today:
            continue  # el gráfico admite todo el historial; los totales siguen siendo de 30 días
        activity.add(day)
        family, model, tokens, cost = row[1], row[3], row[4], row[6]
        impact = row[7] if len(row) > 7 and row[7] is not None else impact_of(family, model, None, tokens)
        key = (day, family, row[2], model, row[5])
        group = groups.get(key)
        if group is None:
            # tokens, coste con precio, ¿hay filas con precio?, tokens sin precio, ¿hay filas sin precio?, Wh, agua
            group = groups[key] = [0, 0.0, False, 0, False, 0.0, 0.0, 0.0]
        group[0] += tokens
        if cost is None:
            group[3] += tokens
            group[4] = True
        else:
            group[1] += cost
            group[2] = True
        group[5] += impact[0]
        group[6] += impact[1]
        group[7] += impact[2]

    def add_group_cost(entry, day, priced, cost, tokens, missing, unpriced):
        if unpriced:
            add_cost(entry, day, cutoff, today, None, missing)
        if priced:
            add_cost(entry, day, cutoff, today, cost, tokens - missing)

    folders: dict[str, tuple] = {}
    for (day, family, tool, model, folder), group in groups.items():
        tokens, cost, priced, missing, unpriced, wh, water_direct, water_total = group
        # Series por día: todo el historial (el panel elige 7, 30, 90 días o todo).
        add_group_cost(day_costs.setdefault(day, {"cost": 0.0}), day, priced, cost, tokens, missing, unpriced)
        day_imp = impact_by_day.setdefault(day, {"wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0})
        day_imp["wh"] += wh
        day_imp["waterDirectMl"] += water_direct
        day_imp["waterTotalMl"] += water_total
        fam_imp = impact_by_family.setdefault(family, {
            "family": family, "label": LABELS.get(family, family.title()),
            "tokens": 0, "wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0,
            "byDay": {},
        })
        fam_day = fam_imp["byDay"].setdefault(day, [0, 0.0, 0.0, 0.0])
        fam_day[0] += tokens
        fam_day[1] += wh
        fam_day[2] += water_direct
        fam_day[3] += water_total
        daily = by_day.setdefault(day, {})
        daily[family] = daily.get(family, 0) + tokens
        if day < cutoff:
            continue
        # A partir de aquí, solo los últimos 30 días: totales, tablas y proyectos.
        add_group_cost(cost_total, day, priced, cost, tokens, missing, unpriced)
        impact_total["wh30"] += wh
        impact_total["waterDirectMl30"] += water_direct
        impact_total["waterTotalMl30"] += water_total
        fam_imp["tokens"] += tokens
        fam_imp["wh"] += wh
        fam_imp["waterDirectMl"] += water_direct
        fam_imp["waterTotalMl"] += water_total
        if day == today:
            impact_total["whToday"] += wh
            impact_total["waterDirectMlToday"] += water_direct
            impact_total["waterTotalMlToday"] += water_total
        if folder not in folders:
            clean_folder = normalize_project_path(folder)
            folders[folder] = (clean_folder, project_key(clean_folder), project_name(clean_folder))
        clean_folder, pkey, name = folders[folder]
        if pkey not in projects:
            projects[pkey] = {"name": name, "path": clean_folder, "tokens": 0, "today": 0,
                              "tools": {}, "models": {}, "last": day,
                              "cost": 0.0, "cost30": 0.0, "costToday": 0.0}
        project = projects[pkey]
        add_group_cost(project, day, priced, cost, tokens, missing, unpriced)
        project["tokens"] += tokens
        project["tools"][tool] = project["tools"].get(tool, 0) + tokens
        project["models"][model] = project["models"].get(model, 0) + tokens
        project["last"] = max(project["last"], day)
        if day == today:
            project["today"] += tokens
        totals[family] = totals.get(family, 0) + tokens
        key = (model, tool)
        if key not in models:
            models[key] = {"model": model, "tool": tool, "family": family, "tokens": 0, "today": 0,
                           "cost": 0.0, "cost30": 0.0, "costToday": 0.0,
                           "wh": 0.0, "waterDirectMl": 0.0, "waterTotalMl": 0.0}
        entry = models[key]
        add_group_cost(entry, day, priced, cost, tokens, missing, unpriced)
        entry["tokens"] += tokens
        entry["wh"] += wh
        entry["waterDirectMl"] += water_direct
        entry["waterTotalMl"] += water_total
        if tool not in tools:
            tools[tool] = {"tool": tool, "tokens": 0, "today": 0, "days": set(),
                           "cost": 0.0, "cost30": 0.0, "costToday": 0.0}
        tool_entry = tools[tool]
        add_group_cost(tool_entry, day, priced, cost, tokens, missing, unpriced)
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

    def project_row(project):
        return dict(
            {key: value for key, value in project.items() if key != "path"},
            tools=sorted(({"tool": tool, "tokens": tokens} for tool, tokens in project["tools"].items()),
                         key=lambda item: -item["tokens"]),
            models=sorted(project["models"], key=project["models"].get, reverse=True)[:3],
        )

    ranked_projects = sorted(projects.values(), key=lambda p: -p["tokens"])
    projects_by_tool = {}
    for service in ("claude", "codex", "antigravity"):
        # Cada lista elige sus 12 proyectos por los tokens de esa herramienta, no por el total de todas.
        used = {id(p): sum(t for tool, t in p["tools"].items() if service_of(tool) == service)
                for p in ranked_projects if any(service_of(tool) == service for tool in p["tools"])}
        matching = sorted((p for p in ranked_projects if id(p) in used), key=lambda p: -used[id(p)])
        projects_by_tool[service] = [project_row(p) for p in matching[:12]]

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
        "projects": [project_row(p) for p in ranked_projects[:12]],
        "projectsByTool": projects_by_tool,
    }


# ---------------------------------------------------------------- perfil

ACTIVE_GAP_SECONDS = 30 * 60  # una pausa más larga no cuenta como tiempo activo de la sesión


@lru_cache(maxsize=65536)
def activity_session(source: str) -> str:
    """Identificador anónimo de una sesión: solo sirve para agruparla, nunca sale del motor."""
    return profile_key(source)


def activity_meta(moment, session: str, breakdown, subagent: bool = False) -> tuple:
    """9.º campo de un registro: (instante epoch | None, sesión, desglose de 4 | None, ¿subagente?) para el perfil."""
    if breakdown and len(breakdown) >= 4:
        # Claude separa la escritura de caché de 5 min y de 1 h; el perfil las suma.
        breakdown = (breakdown[0], breakdown[1], breakdown[2], sum(breakdown[3:]))
    else:
        breakdown = None
    return (int(moment) if isinstance(moment, (int, float)) else None, session, breakdown, bool(subagent))


def service_of(tool: str) -> str:
    if tool.startswith("Claude"):
        return "claude"
    if tool.startswith("Codex"):
        return "codex"
    if tool.startswith("Antigravity"):
        return "antigravity"
    return "gemini"


@lru_cache(maxsize=1024)
def model_display(model: str) -> str:
    """claude-opus-5-5-20261101 → Opus 5.5 · gpt-5.5-codex → GPT-5.5 Codex · gemini-3-pro → Gemini 3 Pro."""
    text = (model or "").strip()
    if not text:
        return "Modelo sin nombre"
    if " " in text or text[:1].isupper():
        return text  # ya es un nombre visible (Antigravity)
    low = text.lower().split("/")[-1]
    found = re.match(r"claude-(?:(\d{1,2})(?:-(\d{1,2}))?-)?([a-z]+)(?:-(\d{1,2})(?!\d)(?:-(\d{1,2})(?!\d))?)?", low)
    if found:
        major, minor = (found[4], found[5]) if found[4] else (found[1], found[2])
        version = f"{major}.{minor}" if major and minor else major or ""
        return f"{found[3].capitalize()} {version}".strip()
    words = [w for w in low.split("-") if w and not (w.isdigit() and len(w) >= 4)]
    if words and words[0] == "gpt" and len(words) > 1:
        return "GPT-" + words[1] + "".join(" " + w.capitalize() for w in words[2:])
    if re.fullmatch(r"o\d.*", low):
        return low
    return pretty_model(low)


AGENT_SLOT_SECONDS = 300  # agentes «a la vez»: con actividad en el mismo intervalo de 5 minutos
LIMIT_EPISODE_SECONDS = 3600  # avisos de límite seguidos cuentan como una sola vez
# Qué mide cada herramienta además de los tokens (Antigravity guarda el resto en un formato cerrado).
PROFILE_MEASURES = {
    "claude": ["prompts", "tools", "mcp", "files", "compactions", "limits", "subagents"],
    "codex": ["prompts", "tools", "mcp", "files", "compactions", "limits", "subagents"],
    "gemini": ["prompts", "tools", "files"],
    "antigravity": [],
}


@lru_cache(maxsize=4096)
def profile_project(folder: str) -> str:
    clean = normalize_project_path(folder or "")
    return project_name(clean) if clean else "Sin carpeta"


# Gama de cada modelo: primero lo que dice su nombre; si no lo dice, su precio de salida real (USD por millón).
TIER_WORDS = (("rápidos", re.compile(r"haiku|flash|lite|(^|[\s-])(mini|nano)\b|spark|gemma")),
              ("avanzados", re.compile(r"opus|\bpro\b|ultra|\bo[134]\b")),
              ("equilibrados", re.compile(r"sonnet")))
TIER_PRICES = ((6.0, "rápidos"), (20.0, "equilibrados"))  # salida < 6 $/M rápidos, < 20 equilibrados, el resto avanzados


def output_price(models) -> float | None:
    for model in models:
        rates = rates_for(model)
        if rates and rates[1] is not None:
            return rates[1] * 1e6
    return None


def model_tiers(raw_by_name: dict) -> dict:
    """{nombre visible: {"tier", "by": "nombre"|"precio"|"precio de otra versión", "price"}}."""
    tiers, prices = {}, {}
    for name, raws in raw_by_name.items():
        prices[name] = output_price([name, *sorted(raws)])
    # Mismo modelo con otra versión («Gemini Neon» / «Gemini 4 Neon»): comparten el nombre sin números.
    family = {}
    for name, price in prices.items():
        if price is not None:
            family.setdefault(re.sub(r"[\d.]+", " ", name.lower()).split().__str__(), []).append(price)
    for name in raw_by_name:
        low = name.lower()
        word = next((tier for tier, pattern in TIER_WORDS if pattern.search(low)), None)
        price, by = prices[name], "precio"
        if price is None:
            kin = family.get(re.sub(r"[\d.]+", " ", low).split().__str__())
            if kin:
                price, by = max(kin), "precio de otra versión"
        if word:
            tiers[name] = {"tier": word, "by": "nombre", "price": price}
        elif price is not None:
            tier = next((t for limit, t in TIER_PRICES if price < limit), "avanzados")
            tiers[name] = {"tier": tier, "by": by, "price": round(price, 2)}
        else:
            tiers[name] = {"tier": "sin datos", "by": "sin precio ni gama en el nombre", "price": None}
    return tiers


def cache_saving(model: str, cache_read: int) -> float | None:
    """Lo que habría costado leer como entrada normal los tokens que vinieron de caché."""
    rates = rates_for(model) if cache_read else None
    if not rates or rates[2] is None:
        return None
    saving = cache_read * (rates[0] - rates[2])
    return saving if valid_rate(saving) and saving >= 0 else None


def profile_summary(sources, activity=()) -> dict:
    """Actividad por cuenta y día para la sección Perfil: el panel filtra por herramienta y periodo.

    Por día: [tokens, mensajes, coste USD, tokens sin precio, Wh, agua directa mL, agua total mL,
    entrada, salida, caché leída, caché escrita, tokens sin desglose, ahorro de caché USD,
    caché leída sin precio]. Solo números, nombres de modelo, de proyecto y de herramienta."""
    return merge_profile_parts([profile_part(chain.from_iterable(sources), activity)])


def merge_profile_parts(parts) -> dict:
    """Une los perfiles de cada fuente. Sus herramientas no se repiten entre fuentes, así que el
    resultado es el mismo que calcularlo todo de una vez (mismo orden incluso con empates)."""
    today = dt.datetime.now().strftime("%Y-%m-%d")
    ranked, raw_by_name = [], {}
    for source, (streams, raws) in enumerate(parts):
        for index, (from_activity, stream) in enumerate(streams):
            ranked.append(((from_activity, source, index), stream))
        for name, models in raws.items():
            raw_by_name.setdefault(name, set()).update(models)
    ranked.sort(key=lambda item: (-item[1]["tokens"], item[0]))
    return {"today": today, "streams": [stream for _, stream in ranked], "modelTiers": model_tiers(raw_by_name)}


def profile_part(rows, activity=()) -> tuple[list, dict]:
    """Perfil de una fuente: ([(¿solo actividad?, herramienta)], {modelo visible: nombres reales})."""
    today = dt.datetime.now().strftime("%Y-%m-%d")
    streams: dict[str, dict] = {}
    raw_by_name: dict[str, set] = {}
    from_records: set = set()
    # Las zonas horarias van por cuartos de hora: la hora y el día locales son los mismos en cada tramo de 15 min.
    local_hours: dict[int, int] = {}
    local_days: dict[int, str] = {}
    savings: dict[str, tuple] = {}

    def hour_of(moment):
        quarter = moment // 900
        hour = local_hours.get(quarter)
        if hour is None:
            hour = local_hours[quarter] = time.localtime(moment).tm_hour
        return hour

    def day_of(moment):
        quarter = moment // 900
        day = local_days.get(quarter)
        if day is None:
            day = local_days[quarter] = time.strftime("%Y-%m-%d", time.localtime(moment))
        return day

    def saving_of(model, cache_read):
        """cache_saving() con las tarifas de cada modelo buscadas una sola vez."""
        rates = savings.get(model)
        if rates is None:
            found = rates_for(model)
            rates = savings[model] = (found[0], found[2]) if found and found[2] is not None else ()
        if not cache_read or not rates:
            return None
        saving = cache_read * (rates[0] - rates[1])
        return saving if valid_rate(saving) and saving >= 0 else None

    def stream_for(tool):
        stream = streams.get(tool)
        if stream is None:
            stream = streams[tool] = {"name": tool, "service": service_of(tool), "days": {}, "models": {},
                                      "hours": {}, "hourTokens": {}, "sessions": {}, "projects": {}, "acts": {}}
        return stream

    for row in rows:
        if len(row) < 9:
            continue
        day = row[0]
        if not day or day > today:
            continue
        _, family, tool, model, tokens, folder, cost, impact, meta = row[:9]
        moment, session, breakdown = meta[:3]
        subagent = bool(meta[3]) if len(meta) > 3 else False
        stream = stream_for(tool)
        from_records.add(tool)
        daily = stream["days"].get(day)
        if daily is None:
            daily = stream["days"][day] = [0, 0, 0.0, 0, 0.0, 0.0, 0.0, 0, 0, 0, 0, 0, 0.0, 0]
        daily[0] += tokens
        daily[1] += 1
        if cost is None:
            daily[3] += tokens
        else:
            daily[2] += cost
        if impact is None:
            impact = impact_of(family, model, None, tokens)
        daily[4] += impact[0]
        daily[5] += impact[1]
        daily[6] += impact[2]
        if breakdown:
            daily[7] += breakdown[0]
            daily[8] += breakdown[1]
            daily[9] += breakdown[2]
            daily[10] += breakdown[3]
            saving = saving_of(model, breakdown[2])
            if saving is None:
                daily[13] += breakdown[2]
            else:
                daily[12] += saving
        else:
            daily[11] += tokens
        # Por modelo y día: [tokens, entrada, salida, caché leída, caché escrita, coste USD, tokens sin precio]
        models = stream["models"].setdefault(day, {})
        name = model_display(model)
        per_model = models.get(name)
        if per_model is None:
            per_model = models[name] = [0, 0, 0, 0, 0, 0.0, 0]
            raw_by_name.setdefault(name, set()).add(model)
        per_model[0] += tokens
        if breakdown:
            for index in range(4):
                per_model[index + 1] += breakdown[index]
        if cost is None:
            per_model[6] += tokens
        else:
            per_model[5] += cost
        # Por proyecto y día: [tokens, coste USD, tokens sin precio]
        projects = stream["projects"].setdefault(day, {})
        project = profile_project(folder)
        per_project = projects.get(project)
        if per_project is None:
            per_project = projects[project] = [0, 0.0, 0]
        per_project[0] += tokens
        if cost is None:
            per_project[2] += tokens
        else:
            per_project[1] += cost
        if moment:
            hour = hour_of(moment)
            hours = stream["hours"].get(day)
            if hours is None:
                hours = stream["hours"][day] = [0] * 24
                stream["hourTokens"][day] = [0] * 24
            hours[hour] += 1
            stream["hourTokens"][day][hour] += tokens
            by_day = stream["sessions"].setdefault((session, subagent), {})
            entry = by_day.get(day)
            if entry is None:
                entry = by_day[day] = [[], 0, {}]
            entry[0].append(moment)
            entry[1] += tokens
            entry[2][name] = entry[2].get(name, 0) + tokens

    # Actividad: prompts, herramientas, MCP, archivos, compactaciones y límites, sin repetir eventos.
    seen = set()
    limit_moments: dict[str, list] = {}
    for tool, kind, epoch, extra, uid, subagent in activity:
        if not epoch or (tool, kind, uid) in seen:
            continue
        seen.add((tool, kind, uid))
        day = day_of(epoch)
        if day > today:
            continue
        stream = stream_for(tool)
        if kind == "l":
            limit_moments.setdefault(tool, []).append(epoch)
            continue
        if kind == "p" and subagent:
            continue  # lo que un agente le encarga a un subagente no es un prompt de la persona
        acts = stream["acts"].setdefault(day, {"p": 0, "t": 0, "c": 0, "l": 0, "tools": {}, "mcp": {}, "files": []})
        if kind in ("p", "c"):
            acts[kind] += 1
        elif kind == "t" and extra:
            label, server, targets = extra
            acts["t"] += 1
            acts["tools"][label] = acts["tools"].get(label, 0) + 1
            if server:
                acts["mcp"][server] = acts["mcp"].get(server, 0) + 1
            acts["files"].extend(targets)
    for tool, moments in limit_moments.items():
        moments.sort()
        last = None
        for epoch in moments:
            if last is None or epoch - last > LIMIT_EPISODE_SECONDS:
                day = day_of(epoch)
                acts = streams[tool]["acts"].setdefault(day, {"p": 0, "t": 0, "c": 0, "l": 0, "tools": {}, "mcp": {}, "files": []})
                acts["l"] += 1
            last = epoch

    out = []
    for stream in streams.values():
        sessions, slots = [], collections.Counter()
        for (_, subagent), by_day in stream["sessions"].items():
            # Solo las sesiones de varios días necesitan desglose para recortarlas al periodo.
            parts, used, occupied = [], collections.Counter(), set()
            active = tokens = messages = 0
            last = None
            for day, (moments, count, models) in sorted(by_day.items()):
                moments.sort()
                elapsed = sum(b - a for a, b in zip(moments, moments[1:]) if b - a <= ACTIVE_GAP_SECONDS)
                gap = moments[0] - last if last is not None else 0
                bridge = gap if 0 < gap <= ACTIVE_GAP_SECONDS else 0
                last = moments[-1]
                parts.append([day, moments[0], last, elapsed, bridge, len(moments), models])
                active += elapsed + bridge
                tokens += count
                messages += len(moments)
                used.update(models)
                if stream["service"] != "antigravity":  # hereda las horas entre pasos
                    occupied.update(moment // AGENT_SLOT_SECONDS for moment in moments)
            slots.update(occupied)
            day, start = parts[0][:2]
            summary = [day, start, active, last - start, tokens, messages, max(used, key=used.get), int(subagent)]
            if len(parts) > 1:
                summary.append(parts)
            sessions.append(summary)
        sessions.sort(key=lambda item: item[1])
        # Agentes activos por intervalo de 5 minutos, agrupados por día local: el panel suma las cuentas elegidas.
        agents: dict[str, list] = {}
        for slot, count in sorted(slots.items()):
            local = time.localtime(slot * AGENT_SLOT_SECONDS)
            agents.setdefault(time.strftime("%Y-%m-%d", local), []).append(
                [(local.tm_hour * 60 + local.tm_min) // 5, count])
        days = {day: [round(v, 6) if isinstance(v, float) else v for v in values]
                for day, values in sorted(stream["days"].items())}
        models = {day: {name: [round(v, 6) if isinstance(v, float) else v for v in values]
                        for name, values in by_model.items()} for day, by_model in stream["models"].items()}
        projects = {day: {name: [values[0], round(values[1], 6), values[2]] for name, values in by_project.items()}
                    for day, by_project in stream["projects"].items()}
        acts = {day: dict(values, files=sorted(set(values["files"]))) for day, values in sorted(stream["acts"].items())}
        out.append({"name": stream["name"], "service": stream["service"], "days": days,
                    "models": models, "hours": stream["hours"], "hourTokens": stream["hourTokens"],
                    "sessions": sessions, "projects": projects, "acts": acts, "agents": agents,
                    "measures": PROFILE_MEASURES.get(stream["service"], []),
                    "tokens": sum(values[0] for values in days.values())})
    return [(item["name"] not in from_records, item) for item in out], raw_by_name


_profile_memo = {name: LastResult() for name in ("claude", "codex", "antigravity", "gemini")}
PROFILE_FILE = DATA / ".perfil.json"
PROFILE_IMAGE_TYPES = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n",
                       "image/webp": b"RIFF"}
PROFILE_IMAGE_MAX = 400 * 1024
PROFILE_BODY_MAX = 600 * 1024
EXPORT_BODY_MAX = 8 * 1024 * 1024


def clean_profile_text(value, limit: int) -> str:
    """Nombre o alias elegido por quien usa la app. Nunca un correo."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError
    text = " ".join(value.split())
    if len(text) > limit or "@" in text or any(ord(c) < 32 or 0x7f <= ord(c) < 0xa0 for c in text):
        raise ValueError
    return text


def clean_avatar(value) -> str | None:
    """Foto de perfil como data URL; se valida el tipo real y el tamaño. Solo se guarda en local."""
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError
    found = re.fullmatch(r"data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)", value)
    if not found:
        raise ValueError
    raw = base64.b64decode(found.group(2), validate=True)
    if not raw or len(raw) > PROFILE_IMAGE_MAX or not raw.startswith(PROFILE_IMAGE_TYPES[found.group(1)]):
        raise ValueError
    if found.group(1) == "image/webp" and raw[8:12] != b"WEBP":
        raise ValueError
    return value


def clean_plans(value) -> dict:
    """Lo que paga cada cuenta al mes: {cuenta: {"label", "price", "currency"}}. Solo números y nombres."""
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 24:
        raise ValueError
    out = {}
    for name, plan in value.items():
        if not isinstance(name, str) or not 0 < len(name) <= 80 or "@" in name:
            raise ValueError
        if plan is None:
            continue
        if not isinstance(plan, dict):
            raise ValueError
        price = plan.get("price")
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not 0 <= price <= 10000 \
                or not math.isfinite(price):
            raise ValueError
        currency = plan.get("currency", "USD")
        if currency not in ("EUR", "USD"):
            raise ValueError
        out[name] = {"label": clean_profile_text(plan.get("label") or "", 40), "price": round(float(price), 2),
                     "currency": currency}
    return out


def read_profile() -> dict:
    try:
        data = json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"name": "", "handle": "", "avatar": None, "plans": {}}
    if not isinstance(data, dict):
        data = {}
    out = {}
    for key, limit in (("name", 40), ("handle", 24)):
        try:
            out[key] = clean_profile_text(data.get(key), limit)
        except ValueError:
            out[key] = ""
    try:
        out["avatar"] = clean_avatar(data.get("avatar"))
    except (ValueError, binascii.Error):
        out["avatar"] = None
    try:
        out["plans"] = clean_plans(data.get("plans"))
    except ValueError:
        out["plans"] = {}
    return out


def save_profile(payload: dict) -> dict:
    current = read_profile()
    if "name" in payload:
        current["name"] = clean_profile_text(payload["name"], 40)
    if "handle" in payload:
        raw = payload["handle"]
        handle = clean_profile_text(raw.strip().lstrip("@") if isinstance(raw, str) else raw, 24)
        if handle and not re.fullmatch(r"[\w.-]{1,24}", handle):
            raise ValueError
        current["handle"] = handle
    if "avatar" in payload:
        try:
            current["avatar"] = clean_avatar(payload["avatar"])
        except binascii.Error:
            raise ValueError from None
    if "plans" in payload:
        current["plans"] = clean_plans(payload["plans"])
    PROFILE_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(PROFILE_FILE, lambda f: f.write(json.dumps(current).encode()))
    try:
        os.chmod(PROFILE_FILE, 0o600)
    except OSError:
        pass
    return current


def export_folder() -> Path:
    for folder in (HOME / "Downloads", HOME / "Descargas", HOME / "Desktop", HOME):
        if folder.is_dir():
            return folder
    return HOME


def save_export(payload: dict) -> tuple[str, str]:
    """Guarda la tarjeta del perfil (PNG generado por el panel) en Descargas con un nombre propio."""
    value = payload.get("image")
    found = re.fullmatch(r"data:image/png;base64,([A-Za-z0-9+/=]+)", value) if isinstance(value, str) else None
    if not found:
        raise ValueError
    try:
        raw = base64.b64decode(found.group(1), validate=True)
    except binascii.Error:
        raise ValueError from None
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError
    folder = export_folder()
    stem = "ChosToken-perfil-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = folder / f"{stem}.png"
    counter = 1
    while target.exists():
        counter += 1
        target = folder / f"{stem}-{counter}.png"
    with open(target, "xb") as handle:  # nunca sobrescribe un archivo existente
        handle.write(raw)
    return target.name, folder.name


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
        if provider.get("status") != "ok" or tile_hidden(provider, hidden):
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
        SNAPSHOT.update(body=body, bar=bar_body, at=time.monotonic(), refreshed=data.get("refreshedAt"))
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


# ---------------------------------------------------------------- actualizaciones

# La única fuente de versiones nuevas es la última release pública del repositorio. Solo se descarga el zip
# de la plataforma en uso, se comprueba con el SHA-256 que publica GitHub y se prepara en DATA/actualizacion.
# Los archivos los cambia el lanzador nativo al cerrarse, porque el motor vive dentro de la app que se sustituye.
UPDATE_REPO = "erchosky/ChosToken"
UPDATE_API = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
UPDATE_PREFIX = f"https://github.com/{UPDATE_REPO}/"
UPDATE_HOSTS = frozenset({"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"})
UPDATE_MAX_BYTES = 300 * 1024 * 1024
UPDATE_NOTES_MAX = 4000
# Plataforma → (final del nombre del archivo en la release, archivo que marca la carpeta que se instala).
# En Windows se descarga el instalador: la app vive en Archivos de programa y solo él puede sustituirla.
UPDATE_ASSETS = {"mac": ("-macOS.zip", "ChosToken.app/Contents/MacOS/ChosToken"),
                 "windows": ("-Windows-Setup.exe", "ChosToken.exe")}
WINDOWS_SETUP = "ChosToken-Setup.exe"  # nombre del instalador ya comprobado dentro de DATA/actualizacion
UPDATE_TAG = re.compile(r"v?(\d{1,4}(?:\.\d{1,4}){0,3})(?:-([0-9a-f]{7,40}))?")
MAC_BUNDLE_ID = "local.chostoken.desktop"
_update_lock = threading.Lock()
_update = {"state": "idle", "release": None, "received": 0, "total": 0, "message": None, "checkedAt": None}
# El panel comprueba solo al abrirse para encender el LED del pie; como mucho una vez cada 6 horas por motor,
# muy por debajo del límite de la API pública de GitHub (60 consultas por hora sin token).
UPDATE_AUTO_SECONDS = 6 * 3600
_update_auto = [None]  # instante monotónico del último intento automático, salga bien o mal


class UpdateError(Exception):
    """Fallo de una actualización con un mensaje que se puede enseñar en el panel."""


class UpdateRedirect(urllib.request.HTTPRedirectHandler):
    """Las descargas de GitHub redirigen a su almacenamiento: solo se siguen destinos HTTPS de GitHub."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urllib.parse.urlsplit(newurl)
        if parts.scheme != "https" or parts.hostname not in UPDATE_HOSTS:
            raise UpdateError("La descarga redirige a un servidor que no es de GitHub.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_UPDATE_HTTP = urllib.request.build_opener(UpdateRedirect())


def update_dir() -> Path:
    return DATA / "actualizacion"


def build_identity() -> dict:
    """Versión y commit de esta compilación (build-info.json); «local» si no salió de un commit limpio."""
    info = {}
    try:
        info = json.loads((HERE / "build-info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    revision = info.get("revision") if isinstance(info, dict) else None
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision):
        revision = "local"
    return {"version": VERSION, "revision": revision}


def install_kind() -> str | None:
    """«mac» o «windows» si el motor corre dentro de una app instalable; None desde el proyecto."""
    if SYSTEM == "Darwin" and HERE.name == "Resources" and HERE.parent.name == "Contents" \
            and HERE.parent.parent.suffix == ".app" and (HERE / "motor").is_dir():
        return "mac"
    if SYSTEM == "Windows" and (HERE / "ChosToken.exe").is_file() and (HERE / "motor").is_dir():
        return "windows"
    return None


def version_tuple(text: str) -> tuple:
    numbers = [int(part) for part in text.split(".")]
    return tuple(numbers + [0] * (4 - len(numbers)))


def parse_release_tag(tag) -> tuple[tuple, str | None] | None:
    match = UPDATE_TAG.fullmatch(tag) if isinstance(tag, str) else None
    return (version_tuple(match[1]), match[2]) if match else None


def is_newer_release(tag, identity: dict) -> bool:
    """Más nueva si sube la versión o, con la misma, si la release es de otro commit que el instalado."""
    parsed = parse_release_tag(tag)
    if not parsed:
        return False
    remote, revision = parsed
    local = version_tuple(identity["version"])
    if remote != local:
        return remote > local
    # Una compilación «local» (de desarrollo) solo se actualiza cuando sube la versión.
    return bool(revision) and identity["revision"] != "local" and not identity["revision"].startswith(revision)


def release_info(payload, kind: str | None) -> dict:
    """Extrae de la respuesta de GitHub solo lo necesario y comprueba que todo apunte al repositorio."""
    if not isinstance(payload, dict) or not parse_release_tag(payload.get("tag_name")):
        raise UpdateError("La última release no tiene una etiqueta de versión válida (v1.2 o v1.2-abc1234).")
    page = payload.get("html_url")
    if not isinstance(page, str) or not page.startswith(UPDATE_PREFIX + "releases/"):
        page = UPDATE_PREFIX + "releases/latest"
    notes = payload.get("body") if isinstance(payload.get("body"), str) else ""
    info = {"tag": payload["tag_name"], "version": UPDATE_TAG.fullmatch(payload["tag_name"])[1],
            "name": str(payload.get("name") or payload["tag_name"])[:120], "url": page,
            "publishedAt": payload.get("published_at") if isinstance(payload.get("published_at"), str) else None,
            "notes": notes[:UPDATE_NOTES_MAX], "asset": None}
    if kind:
        suffix = UPDATE_ASSETS[kind][0]
        for asset in payload.get("assets") or ():
            if not isinstance(asset, dict) or not str(asset.get("name", "")).endswith(suffix):
                continue
            url, digest, size = asset.get("browser_download_url"), asset.get("digest"), asset.get("size")
            if (isinstance(url, str) and url.startswith(UPDATE_PREFIX + "releases/download/")
                    and isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                    and isinstance(size, int) and 0 < size <= UPDATE_MAX_BYTES):
                info["asset"] = {"name": asset["name"][:200], "url": url, "sha256": digest[7:], "size": size}
                break
    return info


def update_status() -> dict:
    identity = build_identity()
    kind = install_kind()
    with _update_lock:
        state = dict(_update)
    release = state.pop("release")
    staged = staged_update(identity)
    if state["state"] == "idle" and staged:
        state["state"] = "ready"
    available = bool(release) and is_newer_release(release["tag"], identity)
    public = None
    if release:
        public = {key: release[key] for key in ("tag", "version", "name", "url", "publishedAt", "notes")}
    return {**state, "current": {"version": identity["version"], "revision": identity["revision"][:7]},
            "kind": kind, "latest": public, "available": available or bool(staged),
            "staged": {"tag": staged["tag"], "version": staged["version"]} if staged else None,
            "canInstall": bool(kind and release and release.get("asset") and available)}


def check_update() -> dict:
    """Consulta la última release (una petición a la API pública de GitHub, sin token)."""
    with _update_lock:
        if _update["state"] in ("checking", "downloading", "verifying"):
            busy = True
        else:
            busy = False
            _update.update(state="checking", message=None)
    if busy:
        return update_status()
    try:
        request = urllib.request.Request(UPDATE_API, headers={
            "Accept": "application/vnd.github+json", "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28"})
        with _UPDATE_HTTP.open(request, timeout=8) as response:
            payload = json.loads(response.read(2 * 1024 * 1024))
        release = release_info(payload, install_kind())
        with _update_lock:
            _update.update(state="idle", release=release, checkedAt=iso(dt.datetime.now(dt.timezone.utc)))
    except urllib.error.HTTPError as error:
        message = ("Todavía no hay ninguna release publicada." if error.code == 404 else
                   "GitHub ha limitado las consultas. Prueba dentro de un rato." if error.code in (403, 429) else
                   f"GitHub respondió con el código {error.code}.")
        with _update_lock:
            _update.update(state="error", message=message)
    except UpdateError as error:
        with _update_lock:
            _update.update(state="error", message=str(error))
    except (OSError, ValueError):
        with _update_lock:
            _update.update(state="error", message="No se pudo consultar GitHub. Comprueba la conexión.")
    return update_status()


def auto_check_update() -> dict:
    """Comprobación automática al abrir el panel: la primera vez y luego cada UPDATE_AUTO_SECONDS."""
    now = time.monotonic()
    with _update_lock:
        due = _update_auto[0] is None or now - _update_auto[0] >= UPDATE_AUTO_SECONDS
        if due:
            _update_auto[0] = now
    return check_update() if due else update_status()


def staged_update(identity: dict | None = None) -> dict | None:
    """La actualización ya descargada y comprobada, si sigue siendo más nueva que la instalada."""
    try:
        ready = json.loads((update_dir() / "listo.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    kind = install_kind()
    if not isinstance(ready, dict) or ready.get("kind") != kind or not kind:
        return None
    payload = update_dir() / ("ChosToken.app/Contents/MacOS/ChosToken" if kind == "mac" else WINDOWS_SETUP)
    if not payload.is_file() or not is_newer_release(ready.get("tag"), identity or build_identity()):
        return None
    return ready


def start_update_download() -> dict:
    with _update_lock:
        release = _update["release"]
        allowed = (_update["state"] not in ("checking", "downloading", "verifying") and release
                   and release.get("asset") and install_kind()
                   and is_newer_release(release["tag"], build_identity()))
        if allowed:
            _update.update(state="downloading", received=0, total=release["asset"]["size"], message=None)
    if allowed:
        threading.Thread(target=download_update, args=(release,), daemon=True).start()
    return update_status()


def safe_zip_name(name: str) -> bool:
    parts = name.rstrip("/").split("/")
    return (bool(name) and "\\" not in name and ":" not in name and not name.startswith("/")
            and all(part not in ("", ".", "..") for part in parts))


def zip_junk(name: str) -> bool:
    """Restos que añade el Finder al comprimir (AppleDouble, __MACOSX, .DS_Store): no se extraen."""
    return any(part == "__MACOSX" or part == ".DS_Store" or part.startswith("._") for part in name.split("/"))


def update_prefix(names, kind: str) -> str:
    """Carpeta del zip que contiene la app, esté en la raíz o dentro de ChosToken/macOS, Windows…"""
    marker = UPDATE_ASSETS[kind][1]
    found = {name[:-len(marker)] + marker.split("/")[0] + "/" if kind == "mac" else name[:-len(marker)]
             for name in names if not zip_junk(name) and (name == marker or name.endswith("/" + marker))
             and name.count("/") <= marker.count("/") + 3}
    if len(found) != 1:
        raise UpdateError("El archivo descargado no contiene una sola app para esta plataforma.")
    return found.pop()


def extract_update(archive_path: Path, kind: str, destination: Path):
    """Extrae solo la carpeta de la app, sin enlaces ni rutas que salgan del destino."""
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        total = 0
        for member in members:
            if not safe_zip_name(member.filename):
                raise UpdateError("El archivo descargado contiene rutas no válidas.")
            if stat.S_ISLNK(member.external_attr >> 16):
                raise UpdateError("El archivo descargado contiene enlaces simbólicos.")
            total += member.file_size
            if total > 3 * UPDATE_MAX_BYTES:
                raise UpdateError("El archivo descargado es demasiado grande al descomprimirlo.")
        prefix = update_prefix([m.filename for m in members], kind)
        destination.mkdir(parents=True)
        for member in members:
            name = member.filename
            if not name.startswith(prefix) or name == prefix or zip_junk(name):
                continue
            target = destination.joinpath(*name[len(prefix):].rstrip("/").split("/"))
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, open(target, "wb") as out:
                shutil.copyfileobj(source, out, 1024 * 1024)
            mode = (member.external_attr >> 16) & 0o777
            if mode:
                target.chmod(mode | stat.S_IRUSR | stat.S_IWUSR)


def verify_staged(kind: str, folder: Path, release: dict):
    """Comprueba que lo extraído es ChosToken, de la misma versión que la etiqueta, y que funciona."""
    try:
        info = json.loads(((folder / "Contents/Resources") if kind == "mac" else folder)
                          .joinpath("build-info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise UpdateError("La versión descargada no incluye su build-info.json.") from None
    version, revision = parse_release_tag(release["tag"])
    if not isinstance(info, dict) or not isinstance(info.get("version"), str) \
            or not re.fullmatch(r"\d{1,4}(?:\.\d{1,4}){0,3}", info["version"]) \
            or version_tuple(info["version"]) != version \
            or (revision and not str(info.get("revision", "")).startswith(revision)):
        raise UpdateError("La versión descargada no coincide con la etiqueta de la release.")
    if kind == "windows":
        if not (folder / "ChosToken.exe").is_file() or not (folder / "ai_usage.py").is_file() \
                or not any((folder / "motor" / name).is_file() for name in ("pythonw.exe", "python.exe")):
            raise UpdateError("Faltan archivos en la versión de Windows descargada.")
        return
    for executable in ("Contents/MacOS/ChosToken", "Contents/Resources/motor/bin/python3.14"):
        if not os.access(folder / executable, os.X_OK):
            raise UpdateError("La app descargada no es ejecutable.")
    try:
        bundle = subprocess.run(["/usr/bin/plutil", "-extract", "CFBundleIdentifier", "raw", "-o", "-",
                                 str(folder / "Contents/Info.plist")], capture_output=True, text=True, timeout=10)
        if bundle.returncode or bundle.stdout.strip() != MAC_BUNDLE_ID:
            raise UpdateError("La app descargada no es ChosToken.")
        subprocess.run(["/usr/bin/xattr", "-dr", "com.apple.quarantine", str(folder)],
                       capture_output=True, timeout=30)
        check = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(folder)],
                               capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        raise UpdateError("No se pudo comprobar la firma de la app descargada.") from None
    if check.returncode:
        raise UpdateError("La firma de la app descargada no es válida.")


def verify_windows_setup(path: Path):
    """El instalador ya coincide con el SHA-256 de GitHub; además ha de ser un ejecutable de Windows."""
    with open(path, "rb") as handle:
        header = handle.read(64)
        if len(header) < 64 or header[:2] != b"MZ":
            raise UpdateError("El instalador descargado no es un ejecutable de Windows.")
        handle.seek(int.from_bytes(header[60:64], "little"))
        if handle.read(4) != b"PE\0\0":
            raise UpdateError("El instalador descargado no es un ejecutable de Windows.")


def download_update(release: dict):
    kind = install_kind()
    asset = release["asset"]
    root = update_dir()
    part = root / "descarga.zip.part"
    try:
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        digest = hashlib.sha256()
        received = 0
        request = urllib.request.Request(asset["url"], headers={"User-Agent": USER_AGENT,
                                                                "Accept": "application/octet-stream"})
        with _UPDATE_HTTP.open(request, timeout=30) as response, open(part, "wb") as out:
            while chunk := response.read(256 * 1024):
                received += len(chunk)
                if received > asset["size"]:
                    raise UpdateError("La descarga es más grande de lo que indica GitHub.")
                digest.update(chunk)
                out.write(chunk)
                with _update_lock:
                    _update["received"] = received
        if received != asset["size"] or not secrets.compare_digest(digest.hexdigest(), asset["sha256"]):
            raise UpdateError("La descarga no coincide con el SHA-256 que publica GitHub. No se instalará.")
        with _update_lock:
            _update["state"] = "verifying"
        if kind == "windows":
            verify_windows_setup(part)
            part.replace(root / WINDOWS_SETUP)
        else:
            staging = root / "ChosToken.app"
            extract_update(part, kind, staging)
            part.unlink()
            verify_staged(kind, staging, release)
        ready = {"kind": kind, "tag": release["tag"], "version": release["version"], "sha256": asset["sha256"]}
        atomic_write(root / "listo.json", lambda f: f.write(json.dumps(ready).encode()))
        with _update_lock:
            _update.update(state="ready", message=None)
    except Exception as error:  # noqa: BLE001 — cualquier fallo deja la versión instalada intacta
        message = str(error) if isinstance(error, UpdateError) else (
            "No se pudo descargar la actualización. Comprueba la conexión y el espacio libre.")
        shutil.rmtree(root, ignore_errors=True)
        with _update_lock:
            _update.update(state="error", message=message)


def clean_installed_update():
    """Al arrancar, borra la copia preparada si ya es la versión instalada (o si es más antigua)."""
    root = update_dir()
    if root.exists() and not staged_update():
        shutil.rmtree(root, ignore_errors=True)


# Preferencias del panel que se guardan en el motor: las apps de Mac y Windows abren el panel en un
# puerto nuevo en cada arranque y el navegador interno trata cada puerto como otra web (pierde localStorage).
PREFS = {"currency": ("EUR", "USD"), "waterScope": ("total", "direct"), "period": ("7", "30", "90", "all"),
         "profilePeriod": ("7", "30", "90", "365", "all")}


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
    daemon_threads = True
    allow_reuse_address = SYSTEM != "Windows"

    def server_bind(self):
        if SYSTEM == "Windows" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, address, handler):
        self.capability = secrets.token_hex(32)
        super().__init__(address, handler)

    @property
    def launch_url(self):
        return f"http://127.0.0.1:{self.server_port}/#{self.capability}"


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # una conexión que no envía nada no retiene un hilo para siempre

    def log_message(self, *args):
        pass

    def send(self, status: int, body: bytes, kind: str):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'; connect-src 'self'; base-uri 'none'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        if getattr(self, "usage_updating", _inflight is not None):
            self.send_header("X-ChosToken-Updating", "1")
        if status in (200, 204) and self.path.partition("?")[0] == "/api/usage" and refresh_failed():
            self.send_header("X-ChosToken-Refresh-Failed", "1")
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # el panel se cerró o agotó su espera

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
        if self.path not in ("/api/profiles", "/api/currency", "/api/prefs", "/api/tiles", "/api/actualizacion",
                             "/api/perfil", "/api/perfil/exportar") or not self.allowed(True):
            return self.send(403, b"Acceso denegado", "text/plain")
        payload = None
        limit = {"/api/perfil": PROFILE_BODY_MAX, "/api/perfil/exportar": EXPORT_BODY_MAX}.get(self.path, 512)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= limit:
                raise ValueError
            try:
                body = self.rfile.read(size)
            except OSError:  # el cliente no envió el cuerpo anunciado (tiempo límite del Handler)
                return self.send(408, b"Tiempo de espera agotado", "text/plain")
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError
            if self.path in ("/api/currency", "/api/prefs"):
                # /api/currency se mantiene por compatibilidad con paneles ya abiertos.
                name, value = (("currency", payload["currency"]) if self.path == "/api/currency"
                               else (payload["name"], payload["value"]))
                if value not in PREFS.get(name, ()):
                    raise ValueError
                if not save_state(name, value):
                    return self.send(503, b"Sin acceso al estado", "text/plain")
                return self.send(200, b"{}", "application/json")
            if self.path == "/api/actualizacion":
                action = payload.get("action")
                if action not in ("buscar", "auto", "descargar"):
                    raise ValueError
                status = (check_update() if action == "buscar" else auto_check_update() if action == "auto"
                          else start_update_download())
                return self.send(200, json.dumps(status).encode(), "application/json")
            if self.path == "/api/perfil":
                saved = save_profile(payload)
                return self.send(200, json.dumps(saved).encode(), "application/json")
            if self.path == "/api/perfil/exportar":
                name, folder = save_export(payload)
                return self.send(200, json.dumps({"file": name, "folder": folder}).encode(), "application/json")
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
            if self.path.startswith("/api/perfil"):
                return self.error_message(503, "No se pudo guardar el archivo.")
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
        if route == "/api/prefs":
            state = load_state()
            return self.send(200, json.dumps({name: state.get(name) for name, allowed in PREFS.items()
                                              if state.get(name) in allowed}).encode(), "application/json")
        if route == "/api/perfil":
            return self.send(200, json.dumps(read_profile()).encode(), "application/json")
        if route == "/api/actualizacion":
            return self.send(200, json.dumps(update_status()).encode(), "application/json")
        if route == "/logo.png":
            try:
                return self.send(200, (HERE / "assets/logo.png").read_bytes(), "image/png")
            except OSError:
                return self.send(404, b"No encontrado", "text/plain")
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
            if done and (query.get("wait") == ["1"] or (force and not bar)):
                if not done.wait(timeout=3):
                    return self.send(202, b'{"loading":true}', "application/json")
            # El cuerpo, su fecha y la señal de actualización corresponden a la misma lectura.
            with _refresh_lock:
                body = SNAPSHOT["bar" if bar else "body"]
                refreshed = SNAPSHOT.get("refreshed")
                self.usage_updating = _inflight is not None
            if body is None:
                return self.send(202 if self.usage_updating else 503, b'{"loading":true}', "application/json")
            if not bar and refreshed and self.headers.get("X-ChosToken-Since") == refreshed:
                return self.send(204, b"", "application/json")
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
    safe("actualización preparada", None, clean_installed_update)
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
        flush_quota(force=True)
        save_disk_cache()


if __name__ == "__main__":
    sys.exit(main())
