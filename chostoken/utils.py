"""Configuración compartida, utilidades, cachés de archivos y transporte OAuth/HTTP."""

from __future__ import annotations

import bisect
import collections
import datetime as dt
from functools import lru_cache
import hashlib
import io
import json
import math
import ntpath
import os
from pathlib import Path
import pickle
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# Raíz del proyecto (el archivo `ai_usage.py` vive junto a esta carpeta).
HERE = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("CHOSTOKEN_DATA") or HERE)
HOME = Path.home()
CODEX_DIR = Path(os.environ.get("CODEX_HOME") or HOME / ".codex")
GEMINI_DIR = HOME / ".gemini"
ANTIGRAVITY_DIRS = [
    GEMINI_DIR / name
    for name in ("antigravity", "antigravity-ide", "antigravity-insiders", "antigravity-cli")
]
DAYS = 30


def _system_name(platform_id: str) -> str:
    # platform.system() consulta más que el nombre. Si WMI falla en Windows,
    # la biblioteca estándar puede arrancar «cmd /c ver» incluso en pythonw.exe.
    name = {"win32": "Windows", "darwin": "Darwin", "linux": "Linux"}.get(platform_id)
    if name is not None:
        return name
    # Mantener el comportamiento previo en otros intérpretes/plataformas.
    import platform
    return platform.system()


SYSTEM = _system_name(sys.platform)
VERSION = "1.5"  # única fuente de la versión: la usan las peticiones y distribuir.py
USER_AGENT = f"ChosToken/{VERSION}"

LABELS = {"anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Gemini"}
_lock = threading.Lock()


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
    stripped = text.rstrip("/\\")
    if re.fullmatch(r"[a-zA-Z]:", stripped) and len(text) > 2:
        return stripped + text[2]  # «C:\\» es la raíz de la unidad; «C:» sería la carpeta actual de esa unidad
    return stripped or text


def project_key(folder: str) -> str:
    norm = normalize_project_path(folder)
    return norm.lower() if SYSTEM == "Windows" else norm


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


# Un correo: algo@dominio, donde el dominio tiene al menos una letra. Así «claude-opus-4@20250514» (Vertex) o
# «node_modules/@google/…» no cuentan como correo, pero «ana@empresa.com» o «ana@localhost» sí.
EMAIL_PATTERN = re.compile(r"[\w.%+\-]+@(?=[\w.\-]*[A-Za-z])[\w\-]+(?:\.[\w\-]+)*")
SAFE_AT = "\uff20"  # «＠»: se ve igual, pero no es la arroba ASCII y nunca forma un correo


def private_text(value):
    """Sustituye solo el correo por «privado» y conserva el resto (rutas, modelos de Vertex…)."""
    if isinstance(value, str) and "@" in value:
        value = EMAIL_PATTERN.sub("privado", value)
        if "@" in value:
            value = value.replace("@", SAFE_AT)
    return value


def private_copy(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            name = private_text(key)
            if name in out:  # dos claves distintas que quedan iguales al quitar el correo: no se mezclan
                number = 2
                while f"{name} ({number})" in out:
                    number += 1
                name = f"{name} ({number})"
            out[name] = private_copy(item)
        return out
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
    if "gpt" in m or "codex" in m or re.match(r"^o\d", m) or re.search(r"(?<![a-z])oss(?![a-z])", m):
        return "openai"
    if "gemini" in m or "gemma" in m:
        return "gemini"
    return fallback


def safe(label: str, default, function, *args):
    """Si una fuente falla, el panel sigue con las demás (y lo deja escrito en la consola)."""
    try:
        return function(*args)
    except Exception as error:  # noqa: BLE001 — un fallo en una fuente no debe tumbar el panel
        print(f"[ChosToken] {label}: {type(error).__name__}", file=sys.stderr)
        return default


# ---------------------------------------------------------------- caché de archivos

CACHE_VERSION = 18  # súbelo si cambia lo que devuelve algún lector
CACHE_FILE = DATA / ".cache" / "parsed.pickle"
MAX_PARSED_CACHE = 96 * 1024 * 1024
CACHES: dict[str, "FileCache"] = {}


def file_stamp(path):
    """Fecha y tamaño, también del diario SQLite si la base está en modo WAL."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    key = (info.st_mtime, info.st_size)
    if str(path).endswith(".db"):
        wal = file_stamp(str(path) + "-wal")
        if wal and wal[1]:
            key += wal
    return key


def is_reference(info):
    """Los puntos de reanálisis de Windows incluyen las uniones de directorios."""
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


# Solo datos de descubrimiento (rutas/firmas), nunca archivos ni credenciales.
_inventory_previous = collections.OrderedDict()
_inventory_thread = threading.local()


def begin_inventory_cycle():
    _inventory_thread.partial = set()
    _inventory_thread.unavailable = set()


def inventory_path_unavailable(path):
    return path in getattr(_inventory_thread, "unavailable", ())


def incomplete_inventories():
    return set(getattr(_inventory_thread, "partial", ()))


def _inventory_error(exc, path):
    errors = getattr(_inventory_thread, "scanning", None)
    if errors is not None and not isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        errors.add(os.path.normcase(os.path.abspath(path)))


def _under_failure(path, blocked):
    if not blocked:
        return False
    key = os.path.normcase(os.path.abspath(path))
    return any(key == parent or key.startswith(parent + os.sep) for parent in blocked)


def inventory(source, root, kind, scan, path_of):
    """Una baja confirmada desaparece; un subárbol ilegible aporta su último inventario.
    Los lectores nunca abren rutas retenidas: solo recuperan el análisis anterior en memoria."""
    key = (source, str(root), kind)
    errors = set()
    previous_scope = getattr(_inventory_thread, "scanning", None)
    _inventory_thread.scanning = errors
    try:
        current = list(scan())
    finally:
        _inventory_thread.scanning = previous_scope
    if errors:
        if not hasattr(_inventory_thread, "partial"):
            begin_inventory_cycle()
        _inventory_thread.partial.add(source)
        known = {path_of(row) for row in current}
        for row in _inventory_previous.get(key, ()):
            path = path_of(row)
            if path not in known and _under_failure(path, errors):
                current.append(row)
                _inventory_thread.unavailable.add(path)
    keep_recent(_inventory_previous, key, current, limit=128)
    return current


def profile_candidates(root, prefix):
    """Como glob, pero un acceso denegado no se confunde con que no haya perfiles."""
    for entry, _ in local_entries(root, directories=True, prefix=prefix, hidden=True):
        if entry.name[len(prefix):len(prefix) + 1] in ("-", "_", "."):
            yield Path(entry.path)


def profile_has_sources(folder, names):
    error = None
    for name in names:
        try:
            if not is_reference((folder / name).lstat()):
                return True
        except (FileNotFoundError, NotADirectoryError):
            pass
        except OSError as exc:
            error = exc
    if error is not None:
        _inventory_error(error, folder)
    return False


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
    except OSError as exc:
        _inventory_error(exc, current)
        return False


def tree_files(root: Path, endings=(".jsonl",), *, source=None):
    if source:
        return inventory(source, root, tuple(endings), lambda: _tree_files(root, endings), lambda pair: pair[0])
    return _tree_files(root, endings)


def _tree_files(root, endings):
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
                    except OSError as exc:
                        _inventory_error(exc, entry.path)
                        continue
        except OSError as exc:
            _inventory_error(exc, folder)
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
                except OSError as exc:
                    _inventory_error(exc, entry.path)
                    continue
                if not is_reference(info) and accepts(info.st_mode):
                    yield entry, (info.st_mtime, info.st_size)
    except OSError as exc:
        _inventory_error(exc, folder)
        return


def conversation_files(base):
    return inventory("Antigravity", base, "sqlite", lambda: _conversation_files(base), lambda row: row[0])


def _conversation_files(base):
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
            except OSError as exc:
                _inventory_error(exc, entry.path)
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

# Solo en memoria. Nunca guardar líneas de las conversaciones en la caché.
_tails = collections.OrderedDict()
_ag_steps = collections.OrderedDict()


def check_zone():
    global _zone
    current = zone_key()
    if current != _zone:
        _zone = current
        for cache in CACHES.values():
            with cache.lock:
                cache.entries.clear()
                cache.pending.clear()
                cache.reset_pending = True
                cache.dirty = True
        _tails.clear()
        _ag_steps.clear()


class LastResult:
    """Guarda un solo resultado por fuente. Se usa dentro del bloqueo de collect()."""

    def __init__(self):
        self.key = self.value = None

    def get(self, key, build):
        from chostoken import pricing
        key = (_zone, dt.date.today(), pricing.PRICES["version"], key)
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
        self.pending = set()
        self.reset_pending = False
        CACHES[parser.__name__] = self

    def get(self, path: str, stamp=None):
        if inventory_path_unavailable(path):
            with self.lock:
                return self.entries.get(path, (None, None))[1]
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
            self.pending.add(path)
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
    from chostoken import state
    if not (isinstance(path, str) and 0 < len(path) <= 32768 and not EMAIL_PATTERN.search(path)
            and not state.unlinked_cache_path(path, detached)
            and isinstance(entry, tuple) and len(entry) == 2):
        return False
    stamp = entry[0]
    # Gemini añade a la firma de la sesión la del archivo .project_root, que puede faltar.
    return (source_stamp(stamp) or isinstance(stamp, tuple) and len(stamp) == 2
            and source_stamp(stamp[0]) and (stamp[1] is None or source_stamp(stamp[1])))


def load_disk_cache():
    """Una caché alterada, excesiva o antigua se ignora y se vuelve a leer la fuente."""
    from chostoken import state
    from chostoken import parsed_store
    if not local_source(CACHE_FILE, root=DATA):
        return
    try:
        with open(CACHE_FILE, "rb") as handle:
            if os.fstat(handle.fileno()).st_size > MAX_PARSED_CACHE:
                return
            if handle.read(len(parsed_store.MAGIC)) == parsed_store.MAGIC:
                parsed_store.read(CACHE_FILE,state.unlinked_profiles())
                return
            handle.seek(0)
            raw = handle.read(MAX_PARSED_CACHE + 1)
        if len(raw) > MAX_PARSED_CACHE:
            return
        saved = CacheReader(io.BytesIO(raw)).load()
    except (OSError, sqlite3.Error, pickle.PickleError, EOFError, AttributeError, TypeError, ValueError, RecursionError, OverflowError):
        return
    if not isinstance(saved, dict) or saved.get("version") != CACHE_VERSION or saved.get("zone") != _zone:
        return
    caches = saved.get("caches")
    if not isinstance(caches, dict):
        return
    detached = state.unlinked_profiles()
    for name, entries in caches.items():
        if isinstance(name, str) and name in CACHES and isinstance(entries, dict):
            CACHES[name].entries.update({path: entry for path, entry in entries.items()
                                         if cache_entry_valid(path, entry, detached)})


def atomic_write(path, write):
    """Cada proceso usa su propio temporal. Los lectores siempre ven un archivo completo.

    Si el destino es un enlace simbólico (p. ej. un auth.json de unos dotfiles), se escribe en el archivo
    al que apunta: sustituir el enlace por un archivo normal rompería la sincronización del usuario."""
    path = Path(path)
    if path.is_symlink():
        path = Path(os.path.realpath(path))
    handle = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with handle:
            write(handle)
        os.replace(handle.name, path)
    finally:
        Path(handle.name).unlink(missing_ok=True)


_last_cache_write = 0.0


def _entry_age(entry) -> float:
    """Fecha de modificación guardada en la firma de una entrada (0 si no se puede saber)."""
    stamp = entry[0] if isinstance(entry, tuple) and entry else None
    if isinstance(stamp, tuple) and stamp and isinstance(stamp[0], tuple):
        stamp = stamp[0]  # Gemini: (firma de la sesión, firma de .project_root)
    first = stamp[0] if isinstance(stamp, tuple) and stamp else 0
    return float(first) if isinstance(first, (int, float)) else 0.0


def cache_blob(payload: dict) -> bytes:
    """La caché que se guarda nunca supera MAX_PARSED_CACHE, el límite con el que se carga.

    Si no cabe, se quedan fuera los archivos que llevan más tiempo sin cambiar (los únicos que habrá
    que releer al arrancar); antes se guardaba entera y al arrancar se descartaba toda."""
    blob = pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL)
    if len(blob) <= MAX_PARSED_CACHE:
        return blob
    entries = sorted(((_entry_age(entry), name, path) for name, cache in payload["caches"].items()
                      for path, entry in cache.items()), key=lambda row: row[0])
    caches = {name: dict(cache) for name, cache in payload["caches"].items()}
    trimmed = dict(payload, caches=caches)
    while entries and len(blob) > MAX_PARSED_CACHE:
        # Se quita una parte proporcional al exceso (al menos un 5 %) y se vuelve a medir.
        drop = max(1, int(len(entries) * max(0.05, 1 - MAX_PARSED_CACHE / len(blob))))
        for _, name, path in entries[:drop]:
            caches[name].pop(path, None)
        entries = entries[drop:]
        blob = pickle.dumps(trimmed, protocol=pickle.HIGHEST_PROTOCOL)
    print("[ChosToken] La caché supera el límite: se guardan los archivos más recientes.", file=sys.stderr)
    return blob


def save_disk_cache(*, defer=False):
    """Agrupa escrituras del servidor. Una salida abrupta solo obliga a releer lo reciente."""
    from chostoken import state
    global _last_cache_write
    if defer and _last_cache_write and time.monotonic() - _last_cache_write < 300:
        return
    if not any(cache.dirty for cache in CACHES.values()):
        return
    from chostoken import parsed_store
    try:
        if parsed_store.save(CACHE_FILE, state.unlinked_profiles()):
            _last_cache_write = time.monotonic()
    except (OSError, sqlite3.Error, pickle.PickleError, ValueError):
        print("[ChosToken] No se pudo guardar la caché; se reintentará.", file=sys.stderr)


# ---------------------------------------------------------------- costes y ventanas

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


# ---------------------------------------------------------------- lectura incremental y actividad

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
    info = os.fstat(handle.fileno())
    if old:
        inode, end, digest, state = old
        if inode and info.st_ino == inode and info.st_size > end and digest and boundary(handle, end) == digest:
            return state
    handle.seek(0)
    return None


def mark_log(handle, path, state):
    end = handle.tell()
    keep_recent(_tails, path, (os.fstat(handle.fileno()).st_ino, end, boundary(handle, end), state))


EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_NOT_PROMPTS = ("<local-command-stdout>", "<local-command-stderr>", "[Request interrupted")
_activity: dict[str, list] = {}  # fuente → eventos por cuenta; lo rellenan los lectores al reconstruir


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


# ---------------------------------------------------------------- OAuth y HTTP de proveedores

CLAUDE_OAUTH = ("https://platform.claude.com/v1/oauth/token", "9d1c250a-e61b-44d9-88ed-5944d1962f5e")
CODEX_OAUTH = ("https://auth.openai.com/oauth/token", "app_EMoamEEZ73f0CkXaXp7hrann")
RENEW_RETRY_SECONDS = 600
KEYCHAIN_LINE_LIMIT = 3800  # «security -i» no admite líneas mucho más largas
_renew_lock = threading.Lock()
_renewals: dict = {}  # almacén → (último intento, huella del refresh rechazado o None)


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


# Claude y OpenAI rotan el refresh en cada renovación: si ChosToken y la CLI oficial gastan el mismo a la vez,
# una de las dos se queda con uno ya usado y la CLI puede perder la sesión. Con la CLI abierta, renueva ella.
_CLI_PATTERNS = {
    "claude": r"(^|/)claude( |$)|claude-code/cli",
    "codex": r"(^|/)codex( |$)|@openai/codex",
}
_CLI_IMAGES = {"claude": "claude.exe", "codex": "codex.exe"}
_cli_seen: dict = {}  # herramienta → (instante monotónico, ¿abierta?)


def official_cli_running(tool: str) -> bool:
    """Si la CLI oficial de esa herramienta está en marcha en este equipo (se recuerda 30 s)."""
    seen = _cli_seen.get(tool)
    if seen and time.monotonic() - seen[0] < 30:
        return seen[1]
    running = False
    try:
        if SYSTEM == "Windows":
            listed = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {_CLI_IMAGES[tool]}", "/NH"],
                                    capture_output=True, text=True, timeout=5, **hidden_subprocess_kwargs())
            running = _CLI_IMAGES[tool] in (listed.stdout or "").lower()
        else:
            found = subprocess.run(["pgrep", "-f", _CLI_PATTERNS[tool]], capture_output=True, text=True, timeout=5)
            running = found.returncode == 0 and bool((found.stdout or "").strip())
    except (OSError, subprocess.SubprocessError, KeyError):
        running = False
    _cli_seen[tool] = (time.monotonic(), running)
    return running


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
