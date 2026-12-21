"""Resolución segura y caché en memoria de activos estáticos (/web/ y HTML)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
import urllib.parse

from chostoken import utils

WEB_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}

_ASSET_URL_RE = re.compile(r'((?:href|src)=["\'])(/(?:web/[^"\'?#]+|logo\.png))(["\'])')
_REV_CACHE_TTL = 2.0

_cache_lock = threading.Lock()
_rev_cache: tuple[str, float, str, str] | None = None  # (root, ts, rev, importmap)
_html_cache: dict[str, tuple[int, int, str, bytes]] = {}  # path -> (mtime_ns, size, rev, bytes)
_etag_cache: dict[str, tuple[int, int, str, bytes]] = {}  # path -> (mtime_ns, size, etag, raw)


def resolve_web_asset(route: str) -> tuple[int, tuple[Path, str] | None]:
    """Resuelve una ruta /web/<relpath> dentro de HERE/web con contención estricta."""
    if not route.startswith("/web/"):
        return 404, None
    raw_rel = route[len("/web/"):]
    rel = urllib.parse.unquote(raw_rel)
    if not rel or rel.startswith("/") or "\\" in raw_rel or "\\" in rel or "\x00" in raw_rel or "\x00" in rel:
        return 403, None
    parts = rel.split("/")
    if any(part in ("", ".", "..") or part.startswith(".") for part in parts):
        return 403, None
    ext = Path(parts[-1]).suffix.lower()
    if ext not in WEB_MIME_TYPES:
        return 403, None
    web_dir = utils.HERE / "web"
    try:
        if not web_dir.is_dir() or web_dir.is_symlink():
            return 404, None
        web_root = web_dir.resolve()
        current = web_root
        for part in parts:
            current = current / part
            try:
                info = current.lstat()
            except FileNotFoundError:
                return 404, None
            if utils.is_reference(info):
                return 403, None
        candidate = current.resolve()
        if not candidate.is_relative_to(web_root):
            return 403, None
        if not stat.S_ISREG(current.lstat().st_mode):
            return 404, None
    except OSError:
        return 404, None
    return 200, (candidate, WEB_MIME_TYPES[ext])


def _scan_asset_rev_and_importmap() -> tuple[str, str]:
    digest = hashlib.sha256(utils.VERSION.encode("utf-8"))
    web_dir = utils.HERE / "web"
    imports: dict[str, str] = {}
    if web_dir.is_dir():
        for root, dirs, files in os.walk(web_dir):
            dirs.sort()
            for fname in sorted(files):
                fpath = Path(root) / fname
                try:
                    st = fpath.stat()
                except OSError:
                    continue
                rel = fpath.relative_to(web_dir).as_posix()
                digest.update(f"{rel}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
                if fname.endswith(".js") and rel.startswith(("js/", "obs/")) and rel.count("/") == 1:
                    imports[f"/web/{rel}"] = f"/web/{rel}"
    logo = utils.HERE / "assets" / "logo.png"
    try:
        st = logo.stat()
        digest.update(f"logo:{st.st_mtime_ns}:{st.st_size}".encode("utf-8"))
    except OSError:
        pass
    rev = f"{utils.VERSION}-{digest.hexdigest()[:8]}"
    versioned = {url: f"{url}?v={rev}" for url in sorted(imports)}
    imap = '<script type="importmap">' + json.dumps({"imports": versioned}, separators=(",", ":")) + "</script>"
    return rev, imap


def _cached_rev_and_importmap() -> tuple[str, str]:
    global _rev_cache
    root_key = str(utils.HERE)
    now = time.monotonic()
    with _cache_lock:
        if _rev_cache is not None and _rev_cache[0] == root_key and now - _rev_cache[1] < _REV_CACHE_TTL:
            return _rev_cache[2], _rev_cache[3]
    rev, imap = _scan_asset_rev_and_importmap()
    with _cache_lock:
        _rev_cache = (root_key, now, rev, imap)
    return rev, imap


def compute_asset_rev() -> str:
    """Revisión corta para URLs estáticas (?v=<rev>) basada en versión y sellos de web/."""
    return _scan_asset_rev_and_importmap()[0]


def _js_importmap(rev: str) -> str:
    """Genera un importmap con ?v=<rev> para que todos los módulos ES compartan caché."""
    imports = {}
    web_dir = utils.HERE / "web"
    if web_dir.is_dir():
        for sub in ("js", "obs"):
            folder = web_dir / sub
            if not folder.is_dir():
                continue
            for item in sorted(folder.glob("*.js")):
                url = f"/web/{sub}/{item.name}"
                imports[url] = f"{url}?v={rev}"
    return '<script type="importmap">' + json.dumps({"imports": imports}, separators=(",", ":")) + "</script>"


def versioned_html(path: Path) -> bytes:
    """Sirve HTML añadiendo ?v=<rev> a CSS/JS/logo e importmap con caché por sello."""
    st = path.stat()
    key = str(path)
    rev, imap = _cached_rev_and_importmap()
    with _cache_lock:
        cached = _html_cache.get(key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size and cached[2] == rev:
            return cached[3]
    raw = path.read_text(encoding="utf-8")
    rewritten = _ASSET_URL_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}?v={rev}{m.group(3)}", raw)
    if "</head>" in rewritten:
        rewritten = rewritten.replace("</head>", f"{imap}\n</head>", 1)
    encoded = rewritten.encode("utf-8")
    with _cache_lock:
        if len(_html_cache) >= 16:
            _html_cache.clear()
        _html_cache[key] = (st.st_mtime_ns, st.st_size, rev, encoded)
    return encoded


def asset_etag(data: bytes) -> str:
    return '"' + hashlib.sha256(data).hexdigest()[:16] + '"'


def read_cached_asset(path: Path) -> tuple[bytes, str]:
    """Lee un activo estático y cachea su ETag por (mtime_ns, size)."""
    st = path.stat()
    key = str(path)
    with _cache_lock:
        cached = _etag_cache.get(key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[3], cached[2]
    raw = path.read_bytes()
    etag = asset_etag(raw)
    if len(raw) <= 2 * 1024 * 1024:
        with _cache_lock:
            if len(_etag_cache) >= 128:
                _etag_cache.clear()
            _etag_cache[key] = (st.st_mtime_ns, st.st_size, etag, raw)
    return raw, etag
