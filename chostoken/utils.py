"""Configuración compartida, utilidades, cachés de archivos y transporte OAuth/HTTP."""

from __future__ import annotations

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
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

from chostoken.fs_scan import (  # noqa: E402, F401
    _inventory_error,
    _inventory_previous,
    _inventory_thread,
    _under_failure,
    begin_inventory_cycle,
    conversation_files,
    incomplete_inventories,
    inventory,
    inventory_path_unavailable,
    is_reference,
    keep_recent,
    local_entries,
    local_source,
    profile_candidates,
    profile_has_sources,
    safe_sqlite_source,
    tree_files,
)
from chostoken.provider_http import (  # noqa: E402, F401
    CLAUDE_OAUTH,
    CODEX_OAUTH,
    KEYCHAIN_LINE_LIMIT,
    NoProviderRedirect,
    RENEW_RETRY_SECONDS,
    _CLI_IMAGES,
    _CLI_NODE_PATTERNS,
    _CLI_PATTERNS,
    _PROVIDER_ENDPOINTS,
    _PROVIDER_HTTP,
    _TLS,
    _cli_seen,
    _renew_lock,
    _renewals,
    _shared_tls,
    _windows_node_cli_running,
    build_opener,
    mark_renewal,
    oauth_refresh,
    official_cli_running,
    open_provider_request,
    renew_allowed,
    secret_mark,
    seconds_or,
    write_secret_file,
)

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


def _read_version() -> str:
    """Lee la versión desde ai_usage.py para mantener una única fuente de verdad."""
    try:
        src = (HERE / "ai_usage.py").read_text(encoding="utf-8")
        found = re.search(r'^VERSION\s*=\s*"([^"]+)"', src, re.M)
        if found:
            return found.group(1)
    except OSError:
        pass
    return "0.0.0"


SYSTEM = _system_name(sys.platform)
VERSION = _read_version()
USER_AGENT = f"ChosToken/{VERSION}"

# Los nombres que ve la persona: los mismos que en las tarjetas, no los de la empresa.
LABELS = {"anthropic": "Claude", "openai": "Codex", "gemini": "Gemini"}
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


_FRACTION_RE = re.compile(r"(\.\d+)(?=(?:[+-]\d{2}:?\d{2})?$)")
_PARSE_TIME_CACHE: dict[str, dt.datetime | None] = {}
_PARSE_TIME_BAD = object()  # texto ya visto que no es una fecha: no volver a intentarlo
_DAY_CACHE: dict[int, tuple[int, int, str]] = {}  # epoch // 86400 → (start_epoch, end_epoch, "YYYY-MM-DD")


def parse_time(value) -> dt.datetime | None:
    """ISO 8601 o epoch (s) → datetime con zona horaria."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        cached = _PARSE_TIME_CACHE.get(value)
        if cached is not None:
            return None if cached is _PARSE_TIME_BAD else cached
        try:
            n = len(value)
            if n >= 20 and value[10] == "T" and value[-1] in ("Z", "z"):
                if n == 20 or n == 24 or n == 27:
                    moment = dt.datetime.fromisoformat(value[:-1]).replace(tzinfo=dt.timezone.utc)
                    if len(_PARSE_TIME_CACHE) >= 4096:
                        _PARSE_TIME_CACHE.clear()
                    _PARSE_TIME_CACHE[value] = moment
                    return moment
            text = value.strip()
            if text.endswith(("Z", "z")):
                text = text[:-1] + "+00:00"
            # Python 3.9–3.10 solo acepta 0, 3 o 6 decimales en fromisoformat().
            if "." in text:
                text = _FRACTION_RE.sub(lambda m: "." + m.group(1)[1:7].ljust(6, "0"), text)
            moment = dt.datetime.fromisoformat(text)
            moment = moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)
            if len(_PARSE_TIME_CACHE) >= 4096:
                _PARSE_TIME_CACHE.clear()
            _PARSE_TIME_CACHE[value] = moment
            return moment
        except (ValueError, OSError, OverflowError):
            if len(_PARSE_TIME_CACHE) >= 4096:
                _PARSE_TIME_CACHE.clear()
            _PARSE_TIME_CACHE[value] = _PARSE_TIME_BAD
            return None
    try:
        if isinstance(value, (int, float)):
            return dt.datetime.fromtimestamp(float(value), dt.timezone.utc)
        text = str(value).strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        if "." in text:
            text = _FRACTION_RE.sub(lambda m: "." + m.group(1)[1:7].ljust(6, "0"), text)
        moment = dt.datetime.fromisoformat(text)
        return moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None


def iso(moment: dt.datetime | None) -> str | None:
    return moment.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z") if moment else None


def local_day_epoch(epoch: int) -> str:
    """Día local YYYY-MM-DD para un epoch en segundos, cacheado por rango exacto [medianoche, medianoche)."""
    bucket = epoch // 86400
    hit = _DAY_CACHE.get(bucket)
    if hit is not None and hit[0] <= epoch < hit[1]:
        return hit[2]
    local_dt = dt.datetime.fromtimestamp(epoch, dt.timezone.utc).astimezone()
    day_str = local_dt.strftime("%Y-%m-%d")
    # Medianoches sin desplazamiento fijo: cada una usa el suyo. Con el de «ahora», el día del cambio de hora
    # medía 24 h y la primera hora del día siguiente se apuntaba al anterior.
    midnight = dt.datetime.combine(local_dt.date(), dt.time.min)
    start_epoch = int(midnight.timestamp())
    next_epoch = int((midnight + dt.timedelta(days=1)).timestamp())
    if start_epoch <= epoch < next_epoch:
        if len(_DAY_CACHE) >= 2048:
            _DAY_CACHE.clear()
        _DAY_CACHE[bucket] = (start_epoch, next_epoch, day_str)
    return day_str


def local_day(moment: dt.datetime) -> str:
    ts = moment.timestamp()
    if ts >= 0:
        return local_day_epoch(int(ts))
    return moment.astimezone().strftime("%Y-%m-%d")


# Un correo: algo@dominio, donde el dominio tiene al menos una letra. Así «claude-opus-4@20250514» (Vertex) o
# «node_modules/@google/…» no cuentan como correo, pero «ana@empresa.com» o «ana@localhost» sí.
EMAIL_PATTERN = re.compile(r"[\w.%+\-]+@(?=[\w.\-]*[A-Za-z])[\w\-]+(?:\.[\w\-]+)*")
SAFE_AT = "\uff20"  # «＠»: se ve igual, pero no es la arroba ASCII y nunca forma un correo


_HOME_UNIX_RE = re.compile(r"(?:/Users|/home)/[^/\\]+")
_HOME_WIN_RE = re.compile(r"[A-Za-z]:\\Users\\[^\\]+", re.IGNORECASE)


def redact_home(value: str) -> str:
    """Oculta la carpeta personal del usuario en rutas para no exponer el nombre de usuario del sistema."""
    if not isinstance(value, str) or not value:
        return ""
    clean = normalize_project_path(value)
    home = normalize_project_path(str(HOME)).rstrip("/\\")
    if home:
        if SYSTEM == "Windows":
            if clean.lower() == home.lower():
                return "~"
            if clean.lower().startswith(home.lower() + "\\"):
                return "~\\" + clean[len(home) + 1:]
        else:
            if clean == home:
                return "~"
            if clean.startswith(home + "/"):
                return "~/" + clean[len(home) + 1:]
    clean = _HOME_UNIX_RE.sub("~", clean)
    clean = _HOME_WIN_RE.sub("~", clean)
    return clean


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
    except (ValueError, TypeError, RecursionError):  # RecursionError: una línea con miles de niveles anidados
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

CACHE_VERSION = 20  # súbelo si cambia el formato del contenedor o de las firmas (un lector: su FileCache version=)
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
        _DAY_CACHE.clear()
        _PARSE_TIME_CACHE.clear()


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

    def __init__(self, parser, version: int = 1):
        self.parser = parser
        self.version = int(version)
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
        except Exception:  # noqa: BLE001 — un archivo con una forma inesperada no puede dejar sin datos a toda su fuente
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
    return hashlib.sha256(normalize_project_path(path.strip()).encode("utf-8", "surrogatepass")).hexdigest()[:12]


def prompt_text(content) -> bool:
    """¿Es una instrucción escrita por la persona (no un resultado de herramienta ni un aviso del sistema)?"""
    if isinstance(content, str):
        text = content.strip()
        return bool(text) and not text.startswith(_NOT_PROMPTS)
    if not isinstance(content, list):
        return False
    kinds = {block["type"] for block in content if isinstance(block, dict) and isinstance(block.get("type"), str)}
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
