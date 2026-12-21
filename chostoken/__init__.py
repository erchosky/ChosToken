"""Paquete modular del motor local de ChosToken (solo biblioteca estándar de Python)."""

from chostoken import (
    exports,
    impact,
    notifications,
    pricing,
    profile,
    providers,
    server,
    state,
    updater,
    utils,
)
from chostoken.providers import antigravity, claude, codex, gemini

# Orden de búsqueda canónico para la fachada de compatibilidad `ai_usage.py`.
MODULES = (
    utils,
    pricing,
    impact,
    state,
    claude,
    codex,
    antigravity,
    gemini,
    profile,
    notifications,
    exports,
    updater,
    server,
)

__all__ = [
    "MODULES",
    "antigravity",
    "claude",
    "codex",
    "exports",
    "gemini",
    "impact",
    "notifications",
    "pricing",
    "profile",
    "providers",
    "server",
    "state",
    "updater",
    "utils",
]
