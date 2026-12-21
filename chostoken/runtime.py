"""Ciclo de vida local: bloqueo de instancia única, ventana nativa y cierre por inactividad."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import urllib.request
import webbrowser

from chostoken import utils

LAST_SEEN = [time.monotonic()]  # monotónico: el tiempo con el Mac dormido no cuenta
IDLE_EXIT_SECONDS = 180  # la ventana propia consulta cada minuto; si se cierra, salimos
IDLE_EXIT_BROWSER_SECONDS = 30 * 60

INSTANCE_LOCK = ".motor.lock"
INSTANCE_INFO = ".motor.json"  # solo el puerto: nunca la clave temporal


def find_app_browser() -> list[str] | None:
    """Chrome/Edge/Brave en modo app dan una ventana limpia, como un widget."""
    candidates = []
    if utils.SYSTEM == "Darwin":
        for app_name in ("Google Chrome", "Brave Browser", "Microsoft Edge", "Chromium"):
            candidates.append(f"/Applications/{app_name}.app/Contents/MacOS/{app_name}")
    elif utils.SYSTEM == "Windows":
        for base in filter(None, (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                                  os.environ.get("LOCALAPPDATA"))):
            candidates += [
                os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(base, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
            ]
    else:
        candidates += [shutil.which(n) or "" for n in (
            "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave", "brave-browser",
            "microsoft-edge", "microsoft-edge-stable")]
    for path in candidates:
        if path and os.path.exists(path):
            return [path]
    return None


def open_window(url: str) -> bool:
    browser = find_app_browser()
    if browser:
        try:
            subprocess.Popen(
                browser + [f"--app={url}", "--window-size=1400,820",
                           f"--user-data-dir={utils.DATA / '.window-profile'}", "--no-first-run",
                           "--no-default-browser-check", "--disable-component-update", "--disable-background-networking"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if utils.SYSTEM == "Windows" else 0,
            )
            return True
        except OSError:
            pass
    webbrowser.open(url)
    return False


def exit_when_idle(server, limit: float = IDLE_EXIT_SECONDS):
    while True:
        time.sleep(15)
        if time.monotonic() - LAST_SEEN[0] > limit:
            server.shutdown()
            return


def open_and_watch(url: str, server):
    """Abre la ventana y apaga el motor cuando deja de consultarlo."""
    LAST_SEEN[0] = time.monotonic()
    own_window = open_window(url)
    limit = IDLE_EXIT_SECONDS if own_window else IDLE_EXIT_BROWSER_SECONDS
    if not getattr(server, "idle_watch", False):
        server.idle_watch = True
        threading.Thread(target=exit_when_idle, args=(server, limit), daemon=True).start()


def take_instance_lock():
    """Bloqueo exclusivo de DATA mientras viva el motor."""
    path = utils.DATA / INSTANCE_LOCK
    handle = os.fdopen(os.open(path, os.O_CREAT | os.O_RDWR, 0o600), "r+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def ask_running_instance() -> bool:
    """Pide al motor que ya está abierto que enseñe su ventana."""
    try:
        info = json.loads((utils.DATA / INSTANCE_INFO).read_text(encoding="utf-8"))
        port = int(info["port"])
        if not 0 < port < 65536:
            return False
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/ventana", data=b"{}", method="POST",
            headers={"X-ChosToken-Ventana": "1", "Content-Type": "application/json"},
        )
        with utils.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=3) as response:
            return response.status == 200
    except (OSError, ValueError, KeyError, TypeError):
        return False
