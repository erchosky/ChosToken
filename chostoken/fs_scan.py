"""Inventario local seguro y descubrimiento de árboles de archivos sin enlaces."""

from __future__ import annotations

import collections
import os
from pathlib import Path
import stat
import threading


# Solo datos de descubrimiento (rutas/firmas), nunca archivos ni credenciales.
_inventory_previous = collections.OrderedDict()
_inventory_thread = threading.local()


def _utils():
    from chostoken import utils
    return utils


_recent_lock = threading.Lock()


def keep_recent(store, key, value, limit=64):
    # Varias fuentes se leen a la vez en hilos distintos y comparten estos registros.
    with _recent_lock:
        store[key] = value
        store.move_to_end(key)
        while len(store) > limit:
            store.popitem(last=False)


def is_reference(info):
    """Los puntos de reanálisis de Windows incluyen las uniones de directorios."""
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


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
    home = Path(os.path.abspath(_utils().HOME))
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
