"""Bloques de un mismo refresco. Ninguna petición a proveedores; sin E/S bajo el bloqueo de publicación."""
from __future__ import annotations

import json
import threading
from chostoken import utils

def encode(value):
    raw = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
    if b"@" in raw:
        raw = json.dumps(utils.private_copy(value), separators=(",", ":"), allow_nan=False).encode()
    return raw

class Block:
    """Su origen no se modifica después de publicarlo. Se codifica solo cuando se solicita."""
    def __init__(self, value):
        self.value = value
        self.raw = None
        self.lock = threading.Lock()

    def bytes(self):
        with self.lock:
            if self.raw is None:
                self.raw = encode(self.value)
            return self.raw

class Document:
    HISTORY = ("spend", "models", "tools", "cost", "impact", "projects", "projectsByTool", "streak", "antigravity")
    def __init__(self, data, previous=None):
        self.blocks = {}
        for key in (*self.HISTORY, "profile"):
            if key not in data:
                continue
            old = previous.blocks.get(key) if previous else None
            self.blocks[key] = old if old is not None and old.value is data[key] else Block(data[key])
        self.profile_revision = (previous.profile_revision if previous else 0) + int(
            previous is None or self.blocks.get("profile") is not previous.blocks.get("profile"))
        # Las ventanas de cuotas SÍ se modifican en posteriores previsiones. Congelarlas ya.
        self.meta = encode({key: value for key, value in data.items() if key not in self.blocks})
        self.lock = threading.Lock()
        self.cached = {}

    def bytes(self, view="full"):
        with self.lock:
            if view in self.cached:
                return self.cached[view]
            revision = b'"profileRevision":' + str(self.profile_revision).encode()
            if view == "profile":
                block = self.blocks.get("profile")
                parts = [revision, b'"profile":' + (block.bytes() if block else b'{}')]
            else:
                parts = [self.meta[1:-1]] if len(self.meta) > 2 else []
                for key, block in self.blocks.items():
                    if view == "panel" and key == "profile":
                        continue
                    parts.append(b'"' + key.encode("ascii") + b'":' + block.bytes())
                if view == "panel":
                    parts.append(revision)
            result = b'{' + b','.join(parts) + b'}'
            self.cached.clear()  # No retener copias completas de las tres vistas simultáneamente.
            self.cached[view] = result
            return result
