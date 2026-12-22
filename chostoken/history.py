"""Historial propio por cuenta: lo que ya se ha leído sigue contando cuando su herramienta borra el registro.

Claude Code elimina por defecto las conversaciones de más de 30 días y con ellas desaparecían los tokens de esa cuenta.
Aquí se guarda un resumen por tramos de 5 minutos: cifras, modelo, carpeta del proyecto y nombres de herramientas. Nunca
el texto de una conversación, un correo ni la ruta de un archivo editado (van como hash, igual que en la actividad).

Una misma respuesta puede estar en dos registros (sesión bifurcada o copiada). Para no contarla dos veces, los datos van en
grupos según qué registros la contienen, y un grupo solo se usa cuando ya no queda ninguno de ellos."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
import zlib

from chostoken import state, utils
from chostoken.profiles_cli import PROFILE_TYPES

SLOT_SECONDS = 300
SAVE_SECONDS = 600
FIRST_SAVE_SECONDS = 60  # al arrancar manda pintar el panel: preparar lo que se guarda compite con él por el procesador
_lock = threading.RLock()
_where: str | None = None
_index: dict[str, dict[str, tuple]] = {}  # fuente → grupo → (registros que lo contienen, cuentas secundarias, huella)
_loaded: dict[tuple, tuple] = {}  # (fuente, grupo) → (huella, contenido)
_pending: dict = {}
_saved_at: float | None = None
_started_at = time.monotonic()


def history_file():
    """Al lado del estado: las dos cosas se copian juntas al cambiar de equipo."""
    return state.STATE_FILE.with_name(".historial.db")


def mark(text) -> str:
    return hashlib.sha256(str(text).encode("utf-8", "surrogatepass")).hexdigest()[:16]


def place(provider: str, path) -> str:
    """«claude/trabajo» si el registro es de una cuenta secundaria: al desvincularla, lo guardado deja de salir."""
    try:
        folder = os.path.relpath(path, utils.HOME).split(os.sep)[0].lower()
    except ValueError:  # otra unidad de Windows
        return ""
    prefix = PROFILE_TYPES[provider][1]
    return f"{provider}/{folder[len(prefix):]}" if folder.startswith(prefix) else ""


def compact_rows(rows) -> list:
    """Filas (cuenta, instante, familia, modelo, carpeta, tokens, desglose, sesión, ¿subagente?) sumadas por tramos."""
    out: dict[tuple, list] = {}
    for owner, moment, family, model, folder, tokens, breakdown, session, subagent in rows:
        if moment is None:
            continue
        key = (owner, family, model, folder, session, subagent, len(breakdown) if breakdown else 0, moment // SLOT_SECONDS)
        slot = out.get(key)
        if slot is None:
            out[key] = [owner, moment, family, model, folder, tokens, list(breakdown) if breakdown else None,
                        session, int(subagent), 1]
            continue
        slot[1] = min(slot[1], moment)
        slot[5] += tokens
        if breakdown:
            slot[6] = [a + b for a, b in zip(slot[6], breakdown)]
        slot[9] += 1
    return sorted(out.values(), key=lambda r: (r[1], str(r)))


def compact_events(events) -> list:
    """Eventos (cuenta, tipo, instante, detalle, ¿subagente?) sumados por cuarto de hora; los límites, uno a uno."""
    out: dict[tuple, list] = {}
    for owner, kind, moment, extra, subagent in events:
        label, server, targets, folder = _event_parts(extra)
        key = (owner, kind, moment if kind == "l" else moment // 900, label, server, folder, subagent)
        slot = out.get(key)
        if slot is None:
            slot = out[key] = [owner, kind, moment, label, server, folder, int(subagent), 0, set()]
        slot[2] = min(slot[2], moment)
        slot[7] += 1
        slot[8].update(targets)
    return sorted(([*slot[:8], sorted(slot[8])] for slot in out.values()), key=lambda r: (r[2], str(r)))


def _event_parts(extra):
    if not extra:
        return None, None, (), None
    return extra[0], extra[1], extra[2] or (), extra[3] if len(extra) > 3 else None


def event_extra(event):
    """El detalle de un evento guardado con la misma forma que da su lector."""
    _, _, _, label, server, folder, _, _, targets = event
    if label is None:
        return None
    return (label, server, tuple(targets), folder or "") if server else (label, server, tuple(targets))


# ---------------------------------------------------------------- base de datos

def _connect(readonly: bool):
    db = sqlite3.connect(history_file().resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rwc"), uri=True, timeout=2)
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def _read_index() -> dict:
    """Índice en memoria. Un archivo dañado se aparta: no puede dejar el panel sin datos ni impedir guardar."""
    global _where
    path = history_file()
    if _where == str(path):
        return _index
    _where = None
    _index.clear()
    _loaded.clear()
    if path.exists():
        try:
            with closing(_connect(True)) as db:
                for source, gid, holders, places, digest in db.execute("SELECT source,id,holders,places,digest FROM groups"):
                    _index.setdefault(source, {})[gid] = (frozenset(json.loads(holders)), frozenset(json.loads(places)), digest)
        except (sqlite3.DatabaseError, ValueError, TypeError) as error:
            _index.clear()
            if isinstance(error, sqlite3.OperationalError) and "malformed" not in str(error) and "no such table" not in str(error):
                return _index  # ocupado o sin permiso: se reintenta en la siguiente lectura
            os.replace(path, path.with_name(path.name + ".danado"))
            print("[ChosToken] El historial guardado estaba dañado: se ha apartado una copia.", file=sys.stderr)
    _where = str(path)
    return _index


def absent(source: str, live: set) -> list:
    """Lo guardado de los registros que ya no están: [(grupo, filas, eventos)]."""
    detached = state.unlinked_profiles()
    out = []
    with _lock:
        wanted = [(gid, digest) for gid, (holders, places, digest) in _read_index().get(source, {}).items()
                  if holders.isdisjoint(live) and not (places and places <= detached)]
        missing = [gid for gid, digest in wanted if _loaded.get((source, gid), (None,))[0] != digest]
        if missing:
            try:
                with closing(_connect(True)) as db:
                    for gid in missing:
                        found = db.execute("SELECT digest,payload FROM groups WHERE source=? AND id=?", (source, gid)).fetchone()
                        if found and (content := _decode(found[1])):
                            _loaded[(source, gid)] = (found[0], content)
            except sqlite3.Error:
                print("[ChosToken] No se pudo leer el historial guardado; se reintentará.", file=sys.stderr)
        for gid, digest in wanted:
            hit = _loaded.get((source, gid))
            if hit and hit[0] == digest:
                out.append((gid, *hit[1]))
    return out


def _decode(payload):
    try:
        data = json.loads(zlib.decompress(payload))
        share = sys.intern
        rows = [(r[0] and share(r[0]), r[1], share(r[2]), share(r[3]), share(r[4]), r[5], tuple(r[6]) if r[6] else None,
                 share(r[7]), bool(r[8]), r[9]) for r in data["rows"]]
        return rows, [tuple(e) for e in data["events"] if len(e) == 9]
    except (zlib.error, ValueError, TypeError, KeyError, IndexError):
        return None


def save(source: str, groups: dict, live: set) -> int:
    """Sustituye lo guardado de los registros vivos y no toca lo de los que ya no están. Devuelve cuántos grupos cambian."""
    fresh = {}
    for holders, (places, rows, events) in groups.items():
        raw = json.dumps({"rows": compact_rows(rows), "events": compact_events(events)},
                         separators=(",", ":"), ensure_ascii=False).encode("utf-8", "replace")
        ids = sorted(holders)
        fresh[mark(",".join(ids))] = (ids, sorted(places), hashlib.sha256(raw).hexdigest()[:24], raw)
    with _lock:
        known = _read_index().setdefault(source, {})
        if _where is None:
            return 0
        changed = [gid for gid, item in fresh.items() if gid not in known or known[gid][2] != item[2]
                   or known[gid][1] != frozenset(item[1])]
        # Lo que compartían un registro borrado y uno vivo está entero en el vivo: se guarda ya con él.
        gone = [gid for gid, (holders, _, _) in known.items() if gid not in fresh and not holders.isdisjoint(live)]
        if not changed and not gone:
            return 0
        path = history_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        with closing(_connect(False)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS groups(source TEXT, id TEXT, holders TEXT, places TEXT, digest TEXT,"
                       " payload BLOB, PRIMARY KEY(source,id)) WITHOUT ROWID")
            db.executemany("DELETE FROM groups WHERE source=? AND id=?", [(source, gid) for gid in gone])
            db.executemany("INSERT OR REPLACE INTO groups VALUES (?,?,?,?,?,?)",
                           [(source, gid, json.dumps(fresh[gid][0]), json.dumps(fresh[gid][1]), fresh[gid][2],
                             zlib.compress(fresh[gid][3], 6)) for gid in changed])
        if new:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        for gid in gone:
            del known[gid]
        for gid in changed:
            known[gid] = (frozenset(fresh[gid][0]), frozenset(fresh[gid][1]), fresh[gid][2])
        return len(changed) + len(gone)


def later(source: str, build) -> None:
    """Anota qué guardar. `build` devuelve (grupos, registros vivos) y no se ejecuta hasta save_pending()."""
    with _lock:
        _pending[source] = (str(history_file()), build)


def save_pending(force: bool = False) -> None:
    """Guarda cada 10 minutos como mucho (la primera vez, pasado un minuto) y fuera de la lectura; al salir, lo que quede."""
    global _saved_at
    with _lock:
        wait_until = _started_at + FIRST_SAVE_SECONDS if _saved_at is None else _saved_at + SAVE_SECONDS
        if state._state_read_only or not _pending or (not force and time.monotonic() < wait_until):
            return
        jobs = dict(_pending)
        _pending.clear()
        _saved_at = time.monotonic()
    for source, (where, build) in jobs.items():
        if where != str(history_file()):
            continue
        try:
            save(source, *build())
        except (sqlite3.Error, OSError):
            print("[ChosToken] No se pudo guardar el historial; se reintentará.", file=sys.stderr)
            with _lock:
                _pending.setdefault(source, (where, build))
