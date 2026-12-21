"""Utilidades para detectar y lanzar perfiles secundarios CLI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from chostoken import utils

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


class ProfileActionError(Exception):
    """Fallo esperado del asistente, sin incluir rutas ni texto externo."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def find_profile_cli(provider: str) -> str | None:
    """Localiza el ejecutable oficial de una herramienta antes de crear carpetas en Windows."""
    cmd = PROFILE_TYPES[provider][2].split()[0]
    found = shutil.which(cmd)
    if found:
        return found
    if utils.SYSTEM != "Windows":
        return None
    appdata = os.environ.get("APPDATA", "")
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        shutil.which(cmd + ".exe") or "",
        shutil.which(cmd + ".cmd") or "",
        str(utils.HOME / ".local" / "bin" / f"{cmd}.exe"),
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
        content = json.loads(file.read_text(encoding="utf-8")) if utils.local_source(file, root=folder) else {}
        key = {"claude": "oauthAccount", "codex": "tokens", "gemini": "access_token"}[provider]
        if bool(content.get(key)):
            return True
    except (OSError, ValueError, AttributeError):
        pass
    if provider == "claude" and utils.local_source(folder / ".credentials.json", root=folder):
        return True
    return False


def profile_linked(provider, folder, detached):
    _, prefix, _, _ = PROFILE_TYPES[provider]
    # También excluye la misma carpeta si el proveedor la abre por otra ruta.
    home_resolved = utils.HOME.resolve()
    for path in (folder.absolute(), folder.resolve()):
        if path.parent == home_resolved and path.name.lower().startswith(prefix):
            if f"{provider}/{path.name[len(prefix):].lower()}" in detached:
                return False
    return True


def tool_to_open(provider: str, folder: Path | None) -> dict | None:
    """Qué abre el botón «Abrir terminal» de una tarjeta: la cuenta principal (alias vacío) o la de una carpeta
    secundaria. None si esa carpeta no la sabe abrir el asistente o el sistema no abre terminales."""
    if folder is None or utils.SYSTEM not in ("Windows", "Darwin"):
        return None
    prefix = PROFILE_TYPES[provider][1]
    name = Path(folder).name
    if Path(folder).parent == utils.HOME and name.startswith(prefix):
        alias = name[len(prefix):]
        return {"provider": provider, "alias": alias} if re.fullmatch("[a-z0-9][a-z0-9_-]{0,23}", alias) else None
    return {"provider": provider, "alias": ""}


def unlinked_cache_path(path, detached):
    if not detached:
        return False
    path = Path(path)
    try:
        relative = path.absolute().relative_to(utils.HOME.absolute())
    except ValueError:
        return False
    if not relative.parts:
        return False
    folder = relative.parts[0].lower()
    return any(folder.startswith(prefix) and f"{provider}/{folder[len(prefix):]}" in detached
               for provider, (_, prefix, _, _) in PROFILE_TYPES.items())


def remove_old_launchers(max_age: float = 3600):
    """Borra los conectar-*.command que quedaron sin abrir (p. ej. si se cerró Terminal antes de tiempo)."""
    now = time.time()
    for launcher in utils.DATA.glob("conectar-*.command"):
        try:
            if now - launcher.stat().st_mtime > max_age and not launcher.is_symlink():
                launcher.unlink()
        except OSError:
            continue


def launch_profile_terminal(provider: str, alias: str, variable: str | None, prefix: str,
                            command: str, folder: Path, cli: str | None) -> None:
    """Abre el lanzador nativo de Terminal (macOS) o consola (Windows). Sin `variable`, con la cuenta principal."""
    if utils.SYSTEM == "Darwin":
        launcher = utils.DATA / f"conectar-{provider}-{alias or 'principal'}.command"
        remove_old_launchers()
        export = f'export {variable}="$HOME/{prefix}{alias}"\n' if variable else ""
        script = (f'#!/bin/zsh -il\nrm -f -- "$0"\ncd "$HOME"\n{export}'
                  'export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"\n'
                  f'{command}\n')
        utils.atomic_write(launcher, lambda f: f.write(script.encode()))
        launcher.chmod(0o700)
        subprocess.run(["/usr/bin/open", "-a", "Terminal", str(launcher)], check=True, timeout=5)
        return
    env = dict(os.environ, **({variable: str(folder)} if variable else {}))
    if cli:
        cli_dir = os.path.dirname(cli)
        env["PATH"] = cli_dir + os.pathsep + env.get("PATH", "")
    comspec = os.environ.get("COMSPEC") or "cmd.exe"
    subprocess.Popen([comspec, "/d", "/k", *command.split()], env=env, cwd=utils.HOME,
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0), close_fds=True)
