"""Persistencia incremental de resultados ya parseados. SQLite stdlib, local y prescindible."""
from __future__ import annotations

import io
import json
import os
import pickle
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing
from chostoken import utils

MAGIC = b"SQLite format 3\0"
MAX_SWEEP = 64
_cursor = ("", "")


def is_sqlite(path):
    try:
        with path.open("rb") as f:
            return f.read(len(MAGIC)) == MAGIC
    except FileNotFoundError:
        return False


def connect(path, readonly=False):
    uri = path.resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rw")
    db = sqlite3.connect(uri, uri=True, timeout=1)
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def format_id():
    return json.dumps([utils.CACHE_VERSION, utils._zone], separators=(",", ":"))


def current(db):
    return db.execute("SELECT id FROM format").fetchone() == (format_id(),)


def init(db):
    db.execute("PRAGMA auto_vacuum=FULL")
    db.execute("CREATE TABLE format(id TEXT)")
    db.execute("INSERT INTO format VALUES (?)", (format_id(),))
    db.execute("CREATE TABLE reader_versions(reader TEXT PRIMARY KEY, version INTEGER) WITHOUT ROWID")
    db.execute("CREATE TABLE entries(reader TEXT,path TEXT,age REAL, payload BLOB,"
               "PRIMARY KEY(reader,path)) WITHOUT ROWID")
    db.execute("CREATE INDEX oldest ON entries(age)")


def _stored_versions(db) -> dict[str, int]:
    try:
        return {str(r): int(v) for r, v in db.execute("SELECT reader, version FROM reader_versions")}
    except sqlite3.OperationalError:
        return {}


def _sync_reader_versions(db):
    db.execute("CREATE TABLE IF NOT EXISTS reader_versions(reader TEXT PRIMARY KEY, version INTEGER) WITHOUT ROWID")
    for name, cache in utils.CACHES.items():
        db.execute("INSERT OR REPLACE INTO reader_versions VALUES (?, ?)", (name, int(getattr(cache, "version", 1))))


def read(path, detached):
    """Una fila cada vez; un valor corrupto o un lector desactualizado no invalida el resto."""
    from chostoken import state
    with closing(connect(path, True)) as db:
        if not current(db):
            return
        versions = _stored_versions(db)
        stale_readers = set()
        for name, cache in utils.CACHES.items():
            ver = int(getattr(cache, "version", 1))
            if name in versions and versions[name] != ver:
                stale_readers.add(name)
                with cache.lock:
                    cache.reset_pending = True
                    cache.dirty = True
        for reader, source, payload in db.execute("SELECT reader,path,payload FROM entries"):
            if reader in stale_readers:
                continue
            cache = utils.CACHES.get(reader)
            if cache is None or not isinstance(payload, bytes) or not isinstance(source, str):
                continue
            if state.unlinked_cache_path(source, detached):
                # Si el equipo se apagó tras desvincular y antes de vaciar, no recuperar la ruta.
                cache.pending.add(source)
                cache.dirty = True
                continue
            try:
                entry = utils.CacheReader(io.BytesIO(payload)).load()
            except (pickle.PickleError, EOFError, ValueError, TypeError, RecursionError, OverflowError):
                continue
            if utils.cache_entry_valid(source, entry, detached):
                cache.entries[source] = entry


def prune(db, limit):
    page = db.execute("PRAGMA page_size").fetchone()[0]
    while True:
        used = db.execute("PRAGMA page_count").fetchone()[0] - db.execute("PRAGMA freelist_count").fetchone()[0]
        if used * page <= limit:
            return
        # Grupos pequeños según se supera el tope; no serializar de nuevo ninguna entrada.
        rows = list(db.execute("SELECT reader,path FROM entries ORDER BY age LIMIT 32"))
        if not rows:
            return
        db.executemany("DELETE FROM entries WHERE reader=? AND path=?", rows)


def changed_batch(full):
    batches = {}
    for name, cache in utils.CACHES.items():
        with cache.lock:
            keys = cache.pending
            cache.pending = set()
            if full or cache.reset_pending:
                keys = set(cache.entries) | keys
            reset, cache.reset_pending = cache.reset_pending, False
            changes = {path: cache.entries.get(path) for path in keys}
            cache.dirty = False
        if changes or reset:
            batches[name] = (cache, reset, changes)
    return batches


def save(path, detached):
    global _cursor
    path.parent.mkdir(parents=True, exist_ok=True)
    if not utils.local_source(path.parent, root=utils.DATA) or path.is_symlink() or (path.exists() and not utils.local_source(path, root=utils.DATA)):
        return False
    fresh = not is_sqlite(path)
    try:
        return _write_store(path, detached, fresh)
    except sqlite3.DatabaseError as err:
        msg = str(err).lower()
        corrupt = (not isinstance(err, sqlite3.OperationalError)
                   or any(tok in msg for tok in ("no such table", "malformed", "corrupt", "not a database")))
        if fresh or not corrupt:
            raise
        # La tabla `format` era legible pero `entries` u otra página está dañada: reconstruir en limpio.
        return _write_store(path, detached, True)


def _write_store(path, detached, fresh):
    from chostoken import state
    global _cursor
    temp = None
    if fresh:
        fd, name = tempfile.mkstemp(prefix=".parsed-", dir=path.parent)
        os.close(fd)
        temp = Path(name)
    if not fresh:
        # Reconstrucción completa en una sola segunda pasada si cambió el formato o la zona. Se comprueba
        # antes de abrir la transacción: cerrar la base dentro de «with db» hacía fallar su commit y la
        # reconstrucción se repetía entera por el camino de errores.
        with closing(connect(path, True)) as probe:
            outdated = not current(probe)
        if outdated:
            return _write_store(path, detached, True)
    batches = changed_batch(fresh) if fresh else None
    removed = []
    try:
        with closing(connect(temp or path)) as db, db:
            if fresh:
                init(db)
            else:
                batches = changed_batch(False)
            for name, (_, reset, changes) in batches.items():
                if reset:
                    db.execute("DELETE FROM entries WHERE reader=?", (name,))
                for key, entry in changes.items():
                    raw = None
                    if entry is not None and utils.cache_entry_valid(key, entry, detached):
                        val = pickle.dumps(entry, protocol=pickle.HIGHEST_PROTOCOL)
                        if len(val) < utils.MAX_PARSED_CACHE:
                            raw = val
                    if raw is None:
                        db.execute("DELETE FROM entries WHERE reader=? AND path=?", (name, key))
                    else:
                        db.execute("INSERT OR REPLACE INTO entries VALUES (?,?,?,?)",
                                   (name, key, utils._entry_age(entry), raw))
            _sync_reader_versions(db)
            # Las bajas de perfil son explícitas; esta pasada pequeña retira fuentes borradas fuera de la app.
            batch = list(db.execute("SELECT reader,path FROM entries WHERE (reader,path)>(?,?) "
                                    "ORDER BY reader,path LIMIT ?", (*_cursor, MAX_SWEEP)))
            for reader, key in batch:
                if not state.unlinked_cache_path(key, detached):
                    try:
                        os.stat(key)
                    except (FileNotFoundError, NotADirectoryError):
                        if utils.inventory_path_unavailable(key):
                            continue
                    except OSError:
                        continue  # una interrupción de permisos no es una baja
                    else:
                        continue
                db.execute("DELETE FROM entries WHERE reader=? AND path=?", (reader, key))
                removed.append((reader, key))
            prune(db, utils.MAX_PARSED_CACHE)
        if temp is not None:
            os.replace(temp, path)
        _cursor = batch[-1] if len(batch) == MAX_SWEEP else ("", "")
        for reader, key in removed:
            cache = utils.CACHES.get(reader)
            if cache:
                with cache.lock:
                    if key not in cache.pending:
                        cache.entries.pop(key, None)
        return True
    except BaseException:
        if batches:
            for cache, reset, changes in batches.values():
                with cache.lock:
                    cache.pending.update(changes)
                    cache.reset_pending |= reset
                    cache.dirty = True
        raise
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
