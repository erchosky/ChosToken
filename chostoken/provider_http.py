"""Transporte HTTP/TLS compartido, renovación OAuth y detección de CLIs oficiales."""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request

CLAUDE_OAUTH = ("https://platform.claude.com/v1/oauth/token", "9d1c250a-e61b-44d9-88ed-5944d1962f5e")
CODEX_OAUTH = ("https://auth.openai.com/oauth/token", "app_EMoamEEZ73f0CkXaXp7hrann")
RENEW_RETRY_SECONDS = 600
KEYCHAIN_LINE_LIMIT = 3800  # «security -i» no admite líneas mucho más largas
_renew_lock = threading.Lock()
_renewals: dict = {}  # almacén → (último intento, huella del refresh rechazado o None)

_PROVIDER_ENDPOINTS = frozenset({
    CLAUDE_OAUTH[0], CODEX_OAUTH[0],
    "https://api.anthropic.com/api/oauth/profile",
    "https://api.anthropic.com/api/oauth/usage",
    "https://chatgpt.com/backend-api/wham/usage",
    "https://oauth2.googleapis.com/token",
    "https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
    "https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuota",
})

# Claude y OpenAI rotan el refresh en cada renovación: si ChosToken y la CLI oficial gastan el mismo a la vez,
# una de las dos se queda con uno ya usado y la CLI puede perder la sesión. Con la CLI abierta, renueva ella.
_CLI_PATTERNS = {
    "claude": r"(^|/)claude( |$)|claude-code/cli",
    "codex": r"(^|/)codex( |$)|@openai/codex",
}
_CLI_IMAGES = {"claude": "claude.exe", "codex": "codex.exe"}
_CLI_NODE_PATTERNS = {
    "claude": re.compile(r"claude-code[/\\]cli|@anthropic-ai[/\\]claude-code|claude\.cmd", re.I),
    "codex": re.compile(r"@openai[/\\]codex|codex\.cmd", re.I),
}
_cli_seen: dict = {}  # herramienta → (instante monotónico, ¿abierta?)


def _utils():
    from chostoken import utils
    return utils


class NoProviderRedirect(urllib.request.HTTPRedirectHandler):
    """Una redirección no puede reenviar credenciales a otro servidor."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _shared_tls():
    """El mismo contexto que crea urllib por defecto (certificados del sistema, HTTP/1.1)."""
    try:
        import ssl
        context = ssl.create_default_context()
        context.set_alpn_protocols(["http/1.1"])
        if context.post_handshake_auth is not None:
            context.post_handshake_auth = True
        return context
    except (ImportError, AttributeError, NotImplementedError, OSError):
        return None


_TLS = _shared_tls()


def build_opener(*handlers):
    """Cada build_opener() cargaba de nuevo los certificados raíz (≈1–4 MiB y varios ms por cliente).
    Los clientes del motor comparten un único contexto; la verificación es la misma."""
    if _TLS is not None:
        handlers = (urllib.request.HTTPSHandler(context=_TLS), *handlers)
    return urllib.request.build_opener(*handlers)


_PROVIDER_HTTP = build_opener(NoProviderRedirect())


def open_provider_request(request, timeout=5):
    if request.full_url not in _PROVIDER_ENDPOINTS:
        raise ValueError("Destino de cuota no permitido")
    return _utils()._PROVIDER_HTTP.open(request, timeout=timeout)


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
    last, rejected = _utils()._renewals.get(store, (None, None))
    if not refresh or (rejected and rejected == secret_mark(refresh)):
        return False  # ese refresh ya fue rechazado: hay que volver a iniciar sesión en la CLI
    return last is None or time.monotonic() - last >= RENEW_RETRY_SECONDS


def mark_renewal(store: str, rejected=None):
    _utils()._renewals[store] = (time.monotonic(), rejected)


def _windows_node_cli_running(tool: str) -> bool:
    """Comprueba si alguna instancia de node.exe ejecuta la CLI instalada vía npm/pnpm."""
    pattern = _CLI_NODE_PATTERNS.get(tool)
    if not pattern:
        return False
    u = _utils()
    kwargs = u.hidden_subprocess_kwargs()
    listed = u.subprocess.run(["tasklist", "/FI", "IMAGENAME eq node.exe", "/NH"],
                              capture_output=True, text=True, timeout=5, **kwargs)
    if listed.returncode != 0:
        return True  # si no se puede comprobar, mejor no arriesgar el refresh
    if "node.exe" not in (listed.stdout or "").lower():
        return False
    for cmd in (
        ["wmic", "process", "where", "name='node.exe'", "get", "CommandLine"],
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "(Get-CimInstance Win32_Process -Filter \"Name='node.exe'\").CommandLine"],
    ):
        try:
            probe = u.subprocess.run(cmd, capture_output=True, text=True, timeout=5, **kwargs)
        except OSError:
            continue
        if probe.returncode == 0:
            return bool(pattern.search(probe.stdout or ""))
    return True  # hay node.exe pero no se pudo leer su línea de comandos: no arriesgar


def official_cli_running(tool: str) -> bool:
    """Si la CLI oficial de esa herramienta está en marcha en este equipo.

    Solo recuerda el resultado positivo durante 30 s; si la CLI no estaba abierta se vuelve a
    comprobar antes de renovar, y ante un fallo del sondeo se asume abierta para no quemar el refresh."""
    u = _utils()
    seen = u._cli_seen.get(tool)
    if seen and seen[1] and time.monotonic() - seen[0] < 30:
        return True
    try:
        if u.SYSTEM == "Windows":
            listed = u.subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {_CLI_IMAGES[tool]}", "/NH"],
                                      capture_output=True, text=True, timeout=5, **u.hidden_subprocess_kwargs())
            if listed.returncode != 0:
                running = True
            else:
                running = _CLI_IMAGES[tool] in (listed.stdout or "").lower() or _windows_node_cli_running(tool)
        else:
            found = u.subprocess.run(["pgrep", "-f", _CLI_PATTERNS[tool]], capture_output=True, text=True, timeout=5)
            # pgrep devuelve 0 si hay coincidencias, 1 si no hay ninguna, >1 si hubo error.
            running = found.returncode != 1
    except (OSError, subprocess.SubprocessError, KeyError):
        running = True
    if running:
        u._cli_seen[tool] = (time.monotonic(), True)
    else:
        u._cli_seen.pop(tool, None)
    return running


def oauth_refresh(url: str, body: dict) -> tuple[int, dict]:
    u = _utils()
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": u.USER_AGENT})
    try:
        with open_provider_request(request, timeout=8) as response:
            return response.status, u.json_object(response.read()) or {}
    except urllib.error.HTTPError as error:
        error.close()
        return error.code, {}
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
        return 0, {}


def write_secret_file(path: Path, content: str) -> bool:
    u = _utils()
    try:
        u.atomic_write(path, lambda f: f.write(content.encode()))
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
