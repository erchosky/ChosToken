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

Este archivo actúa como punto de entrada y fachada compatible con la implementación modular
bajo `chostoken/`.
"""

from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import os
import pickle
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.parse
import urllib.request

# `distribuir.py` lee esta línea sin importar el módulo; mantén sincronizado `chostoken/utils.py`.
VERSION = "1.5.1"  # única fuente de la versión: la usan las peticiones y distribuir.py

from chostoken import MODULES, server, utils  # noqa: E402

# Módulos de la biblioteca estándar reexportados para compatibilidad con pruebas que hacen `app.time`, etc.
_STDLIB_EXPORTS = {
    "collections": collections,
    "dt": dt,
    "hashlib": hashlib,
    "json": json,
    "os": os,
    "pickle": pickle,
    "shutil": shutil,
    "sqlite3": sqlite3,
    "stat": stat,
    "subprocess": subprocess,
    "sys": sys,
    "threading": threading,
    "time": time,
    "urllib": urllib,
}

# Mapa símbolo → submódulo propietario canónico (el primero que lo define como propio).
_OWNERS: dict[str, types.ModuleType] = {}
for _mod in MODULES:
    _mod_name = _mod.__name__
    for _attr, _val in vars(_mod).items():
        if _attr.startswith("__"):
            continue
        if isinstance(_val, types.ModuleType):
            continue
        # Si es función/clase definida en este módulo, o constante/estado propio, queda asignado aquí.
        _defined_here = getattr(_val, "__module__", None) == _mod_name
        if _defined_here or _attr not in _OWNERS:
            _OWNERS[_attr] = _mod

# Garantiza que la versión y los símbolos clave apunten siempre a su propietario canónico.
_OWNERS["VERSION"] = utils
_OWNERS["USER_AGENT"] = utils


class _FacadeModule(types.ModuleType):
    """Fachada transparente hacia `chostoken.*` para que importaciones y monkeypatches funcionen igual."""

    def __getattr__(self, name: str):
        owner = _OWNERS.get(name)
        if owner is not None:
            return getattr(owner, name)
        if name in _STDLIB_EXPORTS:
            return _STDLIB_EXPORTS[name]
        raise AttributeError(f"module {self.__name__!r} has no attribute {name!r}")

    def __setattr__(self, name: str, value):
        owner = _OWNERS.get(name)
        if owner is not None:
            setattr(owner, name, value)
            return
        if name in _STDLIB_EXPORTS:
            _STDLIB_EXPORTS[name] = value
            return
        super().__setattr__(name, value)

    def __delattr__(self, name: str):
        owner = _OWNERS.get(name)
        if owner is not None:
            delattr(owner, name)
            return
        if name in _STDLIB_EXPORTS:
            del _STDLIB_EXPORTS[name]
            return
        super().__delattr__(name)

    def __dir__(self):
        return sorted(set(self.__dict__) | set(_OWNERS) | set(_STDLIB_EXPORTS))


def _install_facade():
    facade = _FacadeModule(__name__, __doc__)
    for meta in ("__file__", "__package__", "__loader__", "__spec__", "__cached__"):
        if meta in globals():
            types.ModuleType.__setattr__(facade, meta, globals()[meta])
    sys.modules[__name__] = facade
    return facade


main = server.main

if __name__ == "__main__":
    sys.exit(main())
else:
    _install_facade()
