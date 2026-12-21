"""Comprobación, descarga y verificación de actualizaciones desde GitHub Releases."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from chostoken import utils

# La única fuente de versiones nuevas es la última release pública del repositorio. Solo se descarga el zip
# de la plataforma en uso, se comprueba con el SHA-256 que publica GitHub y se prepara en DATA/actualizacion.
# Los archivos los cambia el lanzador nativo al cerrarse, porque el motor vive dentro de la app que se sustituye.
UPDATE_REPO = "erchosky/ChosToken"
UPDATE_API = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
UPDATE_PREFIX = f"https://github.com/{UPDATE_REPO}/"
UPDATE_HOSTS = frozenset({"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"})
UPDATE_MAX_BYTES = 300 * 1024 * 1024
UPDATE_NOTES_MAX = 4000
# Plataforma → (final del nombre del archivo en la release, archivo que marca la carpeta que se instala).
# En Windows se descarga el instalador: la app vive en Archivos de programa y solo él puede sustituirla.
UPDATE_ASSETS = {"mac": ("-macOS.zip", "ChosToken.app/Contents/MacOS/ChosToken"),
                 "windows": ("-Windows-Setup.exe", "ChosToken.exe")}
WINDOWS_SETUP = "ChosToken-Setup.exe"  # nombre del instalador ya comprobado dentro de DATA/actualizacion
UPDATE_TAG = re.compile(r"v?(\d{1,4}(?:\.\d{1,4}){0,3})(?:-([0-9a-f]{7,40}))?")
MAC_BUNDLE_ID = "local.chostoken.desktop"
_update_lock = threading.Lock()
_update = {"state": "idle", "release": None, "received": 0, "total": 0, "message": None, "checkedAt": None}
# El panel comprueba solo al abrirse para encender el LED del pie; como mucho una vez cada 6 horas por motor,
# muy por debajo del límite de la API pública de GitHub (60 consultas por hora sin token).
UPDATE_AUTO_SECONDS = 6 * 3600
_update_auto = [None]  # instante monotónico del último intento automático, salga bien o mal


class UpdateError(Exception):
    """Fallo de una actualización con un mensaje que se puede enseñar en el panel."""


class UpdateRedirect(urllib.request.HTTPRedirectHandler):
    """Las descargas de GitHub redirigen a su almacenamiento: solo se siguen destinos HTTPS de GitHub."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urllib.parse.urlsplit(newurl)
        if parts.scheme != "https" or parts.hostname not in UPDATE_HOSTS:
            raise UpdateError("La descarga redirige a un servidor que no es de GitHub.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_UPDATE_HTTP = utils.build_opener(UpdateRedirect())


def update_dir() -> Path:
    return utils.DATA / "actualizacion"


def build_identity() -> dict:
    """Versión y commit de esta compilación (build-info.json); «local» si no salió de un commit limpio."""
    info = {}
    try:
        info = json.loads((utils.HERE / "build-info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    revision = info.get("revision") if isinstance(info, dict) else None
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision):
        revision = "local"
    return {"version": utils.VERSION, "revision": revision}


def install_kind() -> str | None:
    """«mac» o «windows» si el motor corre dentro de una app instalable; None desde el proyecto."""
    if (utils.SYSTEM == "Darwin" and utils.HERE.name == "Resources" and utils.HERE.parent.name == "Contents"
            and utils.HERE.parent.parent.suffix == ".app" and (utils.HERE / "motor").is_dir()):
        return "mac"
    if utils.SYSTEM == "Windows" and (utils.HERE / "ChosToken.exe").is_file() and (utils.HERE / "motor").is_dir():
        return "windows"
    return None


def version_tuple(text: str) -> tuple:
    numbers = [int(part) for part in text.split(".")]
    return tuple(numbers + [0] * (4 - len(numbers)))


def parse_release_tag(tag) -> tuple[tuple, str | None] | None:
    match = UPDATE_TAG.fullmatch(tag) if isinstance(tag, str) else None
    return (version_tuple(match[1]), match[2]) if match else None


def is_newer_release(tag, identity: dict) -> bool:
    """Más nueva si sube la versión o, con la misma, si la release es de otro commit que el instalado."""
    parsed = parse_release_tag(tag)
    if not parsed:
        return False
    remote, revision = parsed
    local = version_tuple(identity["version"])
    if remote != local:
        return remote > local
    # Una compilación «local» (de desarrollo) solo se actualiza cuando sube la versión.
    return bool(revision) and identity["revision"] != "local" and not identity["revision"].startswith(revision)


def release_info(payload, kind: str | None) -> dict:
    """Extrae de la respuesta de GitHub solo lo necesario y comprueba que todo apunte al repositorio."""
    if not isinstance(payload, dict) or not parse_release_tag(payload.get("tag_name")):
        raise UpdateError("La última release no tiene una etiqueta de versión válida (v1.2 o v1.2-abc1234).")
    page = payload.get("html_url")
    if not isinstance(page, str) or not page.startswith(UPDATE_PREFIX + "releases/"):
        page = UPDATE_PREFIX + "releases/latest"
    notes = payload.get("body") if isinstance(payload.get("body"), str) else ""
    info = {"tag": payload["tag_name"], "version": UPDATE_TAG.fullmatch(payload["tag_name"])[1],
            "name": str(payload.get("name") or payload["tag_name"])[:120], "url": page,
            "publishedAt": payload.get("published_at") if isinstance(payload.get("published_at"), str) else None,
            "notes": notes[:UPDATE_NOTES_MAX], "asset": None}
    if kind:
        suffix = UPDATE_ASSETS[kind][0]
        for asset in payload.get("assets") or ():
            if not isinstance(asset, dict) or not str(asset.get("name", "")).endswith(suffix):
                continue
            url, digest, size = asset.get("browser_download_url"), asset.get("digest"), asset.get("size")
            if (isinstance(url, str) and url.startswith(UPDATE_PREFIX + "releases/download/")
                    and isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                    and isinstance(size, int) and 0 < size <= UPDATE_MAX_BYTES):
                info["asset"] = {"name": asset["name"][:200], "url": url, "sha256": digest[7:], "size": size}
                break
    return info


def update_status() -> dict:
    identity = build_identity()
    kind = install_kind()
    with _update_lock:
        state = dict(_update)
    release = state.pop("release")
    staged = staged_update(identity)
    if state["state"] == "idle" and staged:
        state["state"] = "ready"
    available = bool(release) and is_newer_release(release["tag"], identity)
    public = None
    if release:
        public = {key: release[key] for key in ("tag", "version", "name", "url", "publishedAt", "notes")}
    return {**state, "current": {"version": identity["version"], "revision": identity["revision"][:7]},
            "kind": kind, "latest": public, "available": available or bool(staged),
            "staged": {"tag": staged["tag"], "version": staged["version"]} if staged else None,
            "canInstall": bool(kind and release and release.get("asset") and available)}


def check_update() -> dict:
    """Consulta la última release (una petición a la API pública de GitHub, sin token)."""
    with _update_lock:
        if _update["state"] in ("checking", "downloading", "verifying"):
            busy = True
        else:
            busy = False
            _update.update(state="checking", message=None)
    if busy:
        return update_status()
    try:
        request = urllib.request.Request(UPDATE_API, headers={
            "Accept": "application/vnd.github+json", "User-Agent": utils.USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28"})
        with _UPDATE_HTTP.open(request, timeout=8) as response:
            payload = json.loads(response.read(2 * 1024 * 1024))
        release = release_info(payload, install_kind())
        with _update_lock:
            _update.update(state="idle", release=release, checkedAt=utils.iso(dt.datetime.now(dt.timezone.utc)))
    except urllib.error.HTTPError as error:
        error.close()
        message = ("Todavía no hay ninguna release publicada." if error.code == 404 else
                   "GitHub ha limitado las consultas. Prueba dentro de un rato." if error.code in (403, 429) else
                   f"GitHub respondió con el código {error.code}.")
        with _update_lock:
            _update.update(state="error", message=message)
    except UpdateError as error:
        with _update_lock:
            _update.update(state="error", message=str(error))
    except Exception:  # noqa: BLE001 — OSError, ValueError, http.client.HTTPException…
        # IncompleteRead o RemoteDisconnected no son OSError: antes dejaban el estado en «checking»
        # para siempre y ninguna comprobación ni descarga posterior llegaba a empezar.
        with _update_lock:
            _update.update(state="error", message="No se pudo consultar GitHub. Comprueba la conexión.")
    return update_status()


def auto_check_update() -> dict:
    """Comprobación automática al abrir el panel: la primera vez y luego cada UPDATE_AUTO_SECONDS."""
    now = time.monotonic()
    with _update_lock:
        due = _update_auto[0] is None or now - _update_auto[0] >= UPDATE_AUTO_SECONDS
        if due:
            _update_auto[0] = now
    return check_update() if due else update_status()


def staged_update(identity: dict | None = None) -> dict | None:
    """La actualización ya descargada y comprobada, si sigue siendo más nueva que la instalada."""
    try:
        ready = json.loads((update_dir() / "listo.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    kind = install_kind()
    if not isinstance(ready, dict) or ready.get("kind") != kind or not kind:
        return None
    payload = update_dir() / ("ChosToken.app/Contents/MacOS/ChosToken" if kind == "mac" else WINDOWS_SETUP)
    if not payload.is_file() or not is_newer_release(ready.get("tag"), identity or build_identity()):
        return None
    return ready


def start_update_download() -> dict:
    with _update_lock:
        release = _update["release"]
        allowed = (_update["state"] not in ("checking", "downloading", "verifying") and release
                   and release.get("asset") and install_kind()
                   and is_newer_release(release["tag"], build_identity()))
        if allowed:
            _update.update(state="downloading", received=0, total=release["asset"]["size"], message=None)
    if allowed:
        threading.Thread(target=download_update, args=(release,), daemon=True).start()
    return update_status()


def safe_zip_name(name: str) -> bool:
    parts = name.rstrip("/").split("/")
    return (bool(name) and "\\" not in name and ":" not in name and not name.startswith("/")
            and all(part not in ("", ".", "..") for part in parts))


def zip_junk(name: str) -> bool:
    """Restos que añade el Finder al comprimir (AppleDouble, __MACOSX, .DS_Store): no se extraen."""
    return any(part == "__MACOSX" or part == ".DS_Store" or part.startswith("._") for part in name.split("/"))


def update_prefix(names, kind: str) -> str:
    """Carpeta del zip que contiene la app, esté en la raíz o dentro de ChosToken/macOS, Windows…"""
    marker = UPDATE_ASSETS[kind][1]
    found = {name[:-len(marker)] + marker.split("/")[0] + "/" if kind == "mac" else name[:-len(marker)]
             for name in names if not zip_junk(name) and (name == marker or name.endswith("/" + marker))
             and name.count("/") <= marker.count("/") + 3}
    if len(found) != 1:
        raise UpdateError("El archivo descargado no contiene una sola app para esta plataforma.")
    return found.pop()


def extract_update(archive_path: Path, kind: str, destination: Path):
    """Extrae solo la carpeta de la app, sin enlaces ni rutas que salgan del destino."""
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        total = 0
        for member in members:
            if not safe_zip_name(member.filename):
                raise UpdateError("El archivo descargado contiene rutas no válidas.")
            if stat.S_ISLNK(member.external_attr >> 16):
                raise UpdateError("El archivo descargado contiene enlaces simbólicos.")
            total += member.file_size
            if total > 3 * UPDATE_MAX_BYTES:
                raise UpdateError("El archivo descargado es demasiado grande al descomprimirlo.")
        prefix = update_prefix([m.filename for m in members], kind)
        destination.mkdir(parents=True)
        for member in members:
            name = member.filename
            if not name.startswith(prefix) or name == prefix or zip_junk(name):
                continue
            target = destination.joinpath(*name[len(prefix):].rstrip("/").split("/"))
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, open(target, "wb") as out:
                shutil.copyfileobj(source, out, 1024 * 1024)
            mode = (member.external_attr >> 16) & 0o777
            if mode:
                target.chmod(mode | stat.S_IRUSR | stat.S_IWUSR)


def verify_staged(kind: str, folder: Path, release: dict):
    """Comprueba que lo extraído es ChosToken, de la misma versión que la etiqueta, y que funciona."""
    try:
        info = json.loads(((folder / "Contents/Resources") if kind == "mac" else folder)
                          .joinpath("build-info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise UpdateError("La versión descargada no incluye su build-info.json.") from None
    version, revision = parse_release_tag(release["tag"])
    if not isinstance(info, dict) or not isinstance(info.get("version"), str) \
            or not re.fullmatch(r"\d{1,4}(?:\.\d{1,4}){0,3}", info["version"]) \
            or version_tuple(info["version"]) != version \
            or (revision and not str(info.get("revision", "")).startswith(revision)):
        raise UpdateError("La versión descargada no coincide con la etiqueta de la release.")
    if kind == "windows":
        if not (folder / "ChosToken.exe").is_file() or not (folder / "ai_usage.py").is_file() \
                or not any((folder / "motor" / name).is_file() for name in ("pythonw.exe", "python.exe")):
            raise UpdateError("Faltan archivos en la versión de Windows descargada.")
        return
    for executable in ("Contents/MacOS/ChosToken", "Contents/Resources/motor/bin/python3.14"):
        if not os.access(folder / executable, os.X_OK):
            raise UpdateError("La app descargada no es ejecutable.")
    try:
        bundle = subprocess.run(["/usr/bin/plutil", "-extract", "CFBundleIdentifier", "raw", "-o", "-",
                                 str(folder / "Contents/Info.plist")], capture_output=True, text=True, timeout=10)
        if bundle.returncode or bundle.stdout.strip() != MAC_BUNDLE_ID:
            raise UpdateError("La app descargada no es ChosToken.")
        check = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(folder)],
                               capture_output=True, timeout=120)
        if check.returncode:
            raise UpdateError("La firma de la app descargada no es válida.")
        # La marca de cuarentena solo se quita de una app cuya firma ya se ha comprobado.
        subprocess.run(["/usr/bin/xattr", "-dr", "com.apple.quarantine", str(folder)],
                       capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise UpdateError("No se pudo comprobar la firma de la app descargada.") from None


def verify_windows_setup(path: Path):
    """El instalador ya coincide con el SHA-256 de GitHub; además ha de ser un ejecutable de Windows."""
    with open(path, "rb") as handle:
        header = handle.read(64)
        if len(header) < 64 or header[:2] != b"MZ":
            raise UpdateError("El instalador descargado no es un ejecutable de Windows.")
        handle.seek(int.from_bytes(header[60:64], "little"))
        if handle.read(4) != b"PE\0\0":
            raise UpdateError("El instalador descargado no es un ejecutable de Windows.")


def download_update(release: dict):
    kind = install_kind()
    asset = release["asset"]
    final = update_dir()
    # Se prepara aparte: si esta descarga falla, la actualización ya preparada antes sigue lista para instalar.
    root = final.with_name(final.name + ".nueva")
    part = root / "descarga.zip.part"
    try:
        if root.exists():
            shutil.rmtree(root)
        root.mkdir(parents=True)
        digest = hashlib.sha256()
        received = 0
        request = urllib.request.Request(asset["url"], headers={"User-Agent": utils.USER_AGENT,
                                                                "Accept": "application/octet-stream"})
        with _UPDATE_HTTP.open(request, timeout=30) as response, open(part, "wb") as out:
            while chunk := response.read(256 * 1024):
                received += len(chunk)
                if received > asset["size"]:
                    raise UpdateError("La descarga es más grande de lo que indica GitHub.")
                digest.update(chunk)
                out.write(chunk)
                with _update_lock:
                    _update["received"] = received
        if received != asset["size"] or not secrets.compare_digest(digest.hexdigest(), asset["sha256"]):
            raise UpdateError("La descarga no coincide con el SHA-256 que publica GitHub. No se instalará.")
        with _update_lock:
            _update["state"] = "verifying"
        if kind == "windows":
            verify_windows_setup(part)
            part.replace(root / WINDOWS_SETUP)
        else:
            staging = root / "ChosToken.app"
            extract_update(part, kind, staging)
            part.unlink()
            verify_staged(kind, staging, release)
        ready = {"kind": kind, "tag": release["tag"], "version": release["version"], "sha256": asset["sha256"]}
        utils.atomic_write(root / "listo.json", lambda f: f.write(json.dumps(ready).encode()))
        if final.exists():
            shutil.rmtree(final)
        root.replace(final)
        with _update_lock:
            _update.update(state="ready", message=None)
    except Exception as error:  # noqa: BLE001 — cualquier fallo deja la versión instalada intacta
        message = str(error) if isinstance(error, UpdateError) else (
            "No se pudo descargar la actualización. Comprueba la conexión y el espacio libre.")
        shutil.rmtree(root, ignore_errors=True)
        with _update_lock:
            _update.update(state="error", message=message)


def clean_installed_update():
    """Al arrancar, borra la copia preparada si ya es la versión instalada (o si es más antigua)."""
    root = update_dir()
    if root.exists() and not staged_update():
        shutil.rmtree(root, ignore_errors=True)
    # Restos de una descarga que se cortó al cerrar la app.
    shutil.rmtree(root.with_name(root.name + ".nueva"), ignore_errors=True)
