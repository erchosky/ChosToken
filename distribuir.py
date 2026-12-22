"""Compila en macOS o Windows los paquetes portátiles de ChosToken. Sin paquetes de pip."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
# La versión se lee de ai_usage.py (sin importarlo) para que app, ZIP y motor coincidan.
VERSION = re.search(r'^VERSION = "([^"]+)"', (ROOT / "ai_usage.py").read_text(encoding="utf-8"), re.M).group(1)
PYTHON = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-"
NUGET = "https://api.nuget.org/v3-flatcontainer/"
SDK = {
    "mac.pkg": (PYTHON + "macos11.pkg", "ce89b7aaf6567e80fb08ff2e99626c5779ebf40cba81bcae477060a4b7eefbf9"),
    "win.zip": (PYTHON + "embed-amd64.zip", "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"),
}
for key, package, version, digest in (
        ("net", "microsoft.netframework.referenceassemblies.net48", "1.0.3",
         "8a7e348538e7eb91351696911689f49e3d4f63f8bab517432bbe159b8b1104a2"),
        ("wv", "microsoft.web.webview2", "1.0.4370.26",
         "1c0dacac84b70109b3fd42f90c53a0ba942abc3a87590d7a4e0ccd86e4a06cf4")):
    SDK[key + ".zip"] = (f"{NUGET}{package}/{version}/{package}.{version}.nupkg", digest)


def run(*args, **kwargs):
    if args[0] == "install_name_tool":
        # Las firmas de origen se sustituyen después de reubicar las bibliotecas.
        kwargs["stderr"] = subprocess.PIPE
    try:
        subprocess.run(args, check=True, **kwargs)
    except subprocess.CalledProcessError as error:
        if error.stderr:
            print(error.stderr.decode(errors="replace"))
        raise


def stream_sha256(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def file_sha256(path):
    with path.open("rb") as stream:
        return stream_sha256(stream)


def download(url, target):
    if shutil.which("curl"):
        run("curl", "-fLsS", "--retry", "2", url, "-o", target)
    else:
        request = urllib.request.Request(url, headers={"User-Agent": "ChosToken-Builder/" + VERSION})
        with urllib.request.urlopen(request, timeout=60) as response, target.open("wb") as stream:
            shutil.copyfileobj(response, stream)


def unpack(name, work, sdk_cache=None):
    """Solo acepta archivos verificados; nunca reutiliza una extracción de caché."""
    url, digest = SDK[name]
    private = Path(tempfile.mkdtemp(prefix="sdk-", dir=work))
    file = private / name
    cached = sdk_cache / name if sdk_cache is not None else None
    reuse = cached is not None and cached.exists()
    if reuse:
        shutil.copyfile(cached, file)
    else:
        download(url, file)
    if file_sha256(file) != digest:
        raise ValueError(f"No se pudo verificar {name}; no se usó el SDK")
    if cached is not None and not reuse:
        with tempfile.TemporaryDirectory(prefix="descarga-", dir=sdk_cache) as pending:
            verified = Path(pending) / name
            shutil.copyfile(file, verified)
            verified.replace(cached)

    dest = private / "expanded"
    if file.suffix == ".pkg":
        run("pkgutil", "--expand-full", file, dest)
    else:
        with zipfile.ZipFile(file) as package:
            package.extractall(dest)
    return dest


PANEL_BASE = ("dashboard.html", "ai_usage.py", "precios.json", "assets/logo.png")
WEB_EXTENSIONS = (".css", ".js", ".png", ".svg", ".json")


def discover_tree(folder: str, extensions: tuple[str, ...], source: Path | None = None) -> tuple[str, ...]:
    """Devuelve rutas relativas POSIX ordenadas bajo `folder` con las extensiones permitidas.

    Si la carpeta no existe o está vacía, devuelve una tupla vacía."""
    base_root = ROOT if source is None else source
    folder_path = base_root / folder
    if not folder_path.is_dir() or folder_path.is_symlink():
        return ()
    root_resolved = base_root.resolve()
    found = []
    for path in sorted(folder_path.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(base_root)
        if any(part in ("__pycache__", ".git", ".cache") or part.startswith(".") for part in rel.parts):
            continue
        if path.suffix.lower() not in extensions:
            continue
        if not path.resolve().is_relative_to(root_resolved):
            continue
        found.append(rel.as_posix())
    return tuple(found)


def panel_files(source: Path | None = None) -> tuple[str, ...]:
    """Archivos necesarios para ejecutar el motor y servir el panel modular."""
    root = ROOT if source is None else source
    overlays = ("web/obs/index.html", "web/obs/source.html")
    return (
        PANEL_BASE
        + discover_tree("chostoken", (".py",), source)
        + discover_tree("web", WEB_EXTENSIONS, source)
        + tuple(name for name in overlays if (root / name).is_file())
    )


PANEL = panel_files(ROOT)
LAUNCHERS = tuple(
    f"{name}.{ext}"
    for name in ("Abrir ChosToken", "Conectar otra cuenta de Claude",
                 "Conectar otra cuenta de Codex", "Conectar otra cuenta de Gemini")
    for ext in ("bat", "command")
)
WIZARD_ART = tuple(f"windows/{name}" for name in (
    "asistente-grande-164.png", "asistente-grande-328.png",
    "asistente-pequeno-55.png", "asistente-pequeno-110.png",
))
_OPTIONAL_PROJECT_FILES = tuple(
    name for name in ("CLAUDE.md", "README.md", "README.en.md", "CONTRIBUTING.md", "test_i18n.py",
                      "test_native_lifecycle.py", "tests/e2e/panel_perf.py")
    if (ROOT / name).is_file()
)
PROJECT_FILES = PANEL + LAUNCHERS + WIZARD_ART + (
    ".gitignore", ".gitattributes", "assets/icon.png", "assets/original.png",
    "LEEME.md", "AGENTS.md", "chostoken/AGENTS.md", "web/AGENTS.md", "macos/AIUsageBar.swift", "macos/AppIcon.swift",
    "crear-app-mac.sh", "distribuir.py", "windows/ChosToken.cs", "windows/app.manifest", "windows/instalador.iss",
    "test_ai_usage.py", "test_backend_features.py", "test_cost_impact.py", "test_distribuir.py",
    "test_ingestion_regression.py", "test_perfil.py", "test_obs.py", "test_correcciones.py", "test_nuevas_funciones.py", "test_auditoria.py", "test_robustez.py", "test_panel_mejoras.py",
    "test_qa_harness.py", "test_motor_incremental.py", "test_windows_console_startup.py", "test_js_imports.py", "tests/perf_motor.py", "tests/e2e/run_e2e.py", "tests/e2e/obs_fixture.py",
    "tests/e2e/obs_perf.cjs", "tests/e2e/obs_dom.cjs", "probar_offline.py",
) + _OPTIONAL_PROJECT_FILES


def source_file(name, source=None):
    source = ROOT if source is None else source
    candidate = source / name
    if (candidate.is_symlink() or not candidate.is_file()
            or not candidate.resolve().is_relative_to(source.resolve())):
        raise ValueError(f"El archivo de entrega no es una fuente local: {name}")
    return candidate


def batch_bytes(path):
    """Normaliza los lanzadores de Windows igual al copiar y al calcular la huella."""
    return path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


def copy_files(dest, names, source=None):
    for name in names:
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        original = source_file(name, source)
        if target.suffix == ".bat":
            target.write_bytes(batch_bytes(original))
        else:
            shutil.copy(original, target)
        if target.suffix in (".command", ".sh"):
            target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def source_fingerprint(source=None):
    digest = hashlib.sha256()
    for name in sorted(PROJECT_FILES):
        digest.update(name.encode("utf-8") + b"\0")
        path = source_file(name, source)
        if path.suffix == ".bat":
            digest.update(hashlib.sha256(batch_bytes(path)).digest())
        else:
            digest.update(bytes.fromhex(file_sha256(path)))
    return digest.hexdigest()


def build_info():
    fingerprint = source_fingerprint()
    revision = "local"
    if shutil.which("git"):
        def git(*args):
            return subprocess.check_output(
                ["git", "--no-optional-locks", "-C", str(ROOT), *args],
                text=True, stderr=subprocess.DEVNULL,
            ).strip()

        try:
            if Path(git("rev-parse", "--show-toplevel")).resolve() == ROOT.resolve():
                head = git("rev-parse", "HEAD")
                untracked = git("ls-files", "--others", "--exclude-standard", "--", *PANEL)
                if re.fullmatch(r"[a-f0-9]{40}", head) and not git("status", "--short", "--untracked-files=no") and not untracked:
                    revision = head
        except (OSError, subprocess.SubprocessError):
            pass
    return {"version": VERSION, "revision": revision, "sourceHash": fingerprint}


def write_build_info(out, info):
    (out / "build-info.json").write_text(json.dumps(info, sort_keys=True) + "\n", encoding="utf-8")


# Partes de Python que el motor no carga nunca. Se comprobó ejecutando el motor completo (todas las
# fuentes, servidor, red, SQLite y Llavero) y registrando sys.modules. bz2, lzma y zstd solo los
# intenta importar shutil dentro de un try/except ImportError: sin ellos todo funciona igual.
STDLIB_EXCLUDE = {
    "__phello__", "_pydecimal", "_pyrepl", "asyncio", "bdb", "bz2", "cProfile", "ctypes", "curses", "dbm",
    "decimal", "doctest", "ensurepip", "fractions", "ftplib", "idlelib", "imaplib", "lzma", "mailbox",
    "multiprocessing", "pdb", "pickletools", "poplib", "profile", "pstats", "pydoc", "pydoc_data", "smtplib",
    "statistics", "tabnanny", "test", "tests", "timeit", "tkinter", "tomllib", "trace", "turtle", "turtledemo",
    "unittest", "venv", "wsgiref", "xml", "xmlrpc", "zipapp", "zoneinfo"}
# Módulos compilados (.so en Mac, .pyd en Windows) de esas mismas partes, por prefijo.
EXT_EXCLUDE = (
    "_asyncio", "_bz2", "_codecs_", "_ctypes", "_curses", "_dbm", "_decimal", "_elementtree", "_gdbm",
    "_interpchannels", "_interpqueues", "_lsprof", "_lzma", "_msi", "_multibytecodec", "_multiprocessing",
    "_overlapped", "_posixshmem", "_remote_debugging", "_statistics", "_test", "_tkinter", "_uuid",
    "_xxtestfuzz", "_zoneinfo", "_zstd", "pyexpat", "readline", "winsound", "xxlimited", "xxsubtype")
# En Windows: libffi solo la usa ctypes, libtommath no la usa ningún módulo y python.cat es un catálogo de firmas.
WIN_EXTRA_EXCLUDE = ("libffi", "libtommath", "python.cat")

# Lo ejecuta el Python de la propia app: compila la biblioteca estándar a .pyc con su misma versión y
# la guarda comprimida en lib/python314.zip, que Python busca por defecto. Ocupa mucho menos y arranca
# antes: con -B, sin .pyc, se recompilaba todo en cada arranque.
ZIP_STDLIB = """
import os, shutil, sys, zipfile
lib = sys.argv[1]
names = sorted(n for n in os.listdir(lib) if n != "lib-dynload")
with zipfile.PyZipFile(os.path.join(os.path.dirname(lib), "python314.zip"), "w", zipfile.ZIP_DEFLATED, optimize=0) as z:
    for name in names:
        path = os.path.join(lib, name)
        if name.endswith(".py") or os.path.isfile(os.path.join(path, "__init__.py")):
            z.writepy(path)
# Se borra después (durante la compilación aún se importan módulos de aquí), también el __pycache__
# que deja la propia compilación.
for name in [n for n in os.listdir(lib) if n != "lib-dynload"]:
    path = os.path.join(lib, name)
    shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
"""


# Lo mismo para el motor (chostoken/). El .pyc lleva el hash de su fuente: si no coincide, Python lo ignora y vuelve
# a compilar, así que nunca se ejecuta código antiguo. Las rutas van relativas para que la entrega sea reproducible.
COMPILE_ENGINE = """
import os, py_compile, sys
root = sys.argv[1]
for folder, dirs, files in os.walk(os.path.join(root, "chostoken")):
    dirs.sort()
    for name in sorted(files):
        if name.endswith(".py"):
            path = os.path.join(folder, name)
            # Ruta explícita: el Python de Apple y PYTHONPYCACHEPREFIX mandan los .pyc a otra carpeta.
            target = os.path.join(folder, "__pycache__", name[:-3] + "." + sys.implementation.cache_tag + ".pyc")
            py_compile.compile(path, target, dfile=os.path.relpath(path, root).replace(os.sep, "/"), doraise=True,
                               invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)
"""
ENGINE_BYTECODE = re.compile(r"(?:macOS/ChosToken\.app/Contents/Resources|Windows)/chostoken/(?:providers/)?__pycache__"
                             r"(?:/[a-z_]+\.cpython-314\.pyc)?")


def same_bytecode(archive):
    """¿Compila este Python el mismo formato de .pyc que el Python incluido (su biblioteca estándar)?"""
    with zipfile.ZipFile(archive) as stdlib:
        name = next((n for n in stdlib.namelist() if n.endswith(".pyc")), None)
        return name is not None and stdlib.read(name)[:4] == importlib.util.MAGIC_NUMBER


def unused_stdlib(folder, names):
    """Filtro de copytree: solo actúa en la raíz de la biblioteca estándar y en lib-dynload."""
    ignored = {n for n in names if n in ("__pycache__", "site-packages", "test", "tests") or n.startswith("config-3.14-")}
    if Path(folder).name == "python3.14":
        ignored |= {n for n in names if n.split(".")[0] in STDLIB_EXCLUDE}
    elif Path(folder).name == "lib-dynload":
        ignored |= {n for n in names if n.startswith(EXT_EXCLUDE)}
    return ignored

def motor_mac(work, dest, sdk_cache=None):
    base = unpack("mac.pkg", work, sdk_cache)
    src = base / "Python_Framework.pkg/Payload/Versions/3.14"
    (dest / "bin").mkdir(parents=True)
    shutil.copy(base / "Resources/License.rtf", dest)
    lib = dest / "lib/python3.14"
    shutil.copytree(src / "lib/python3.14", lib, ignore=unused_stdlib)
    old = "/Library/Frameworks/Python.framework/Versions/3.14/"
    # libzstd solo la usaba _zstd, que no se incluye.
    for name in ("Python", "lib/libcrypto.3.dylib", "lib/libssl.3.dylib"):
        shutil.copy(src / name, dest / name)
    exe = dest / "bin/python3.14"
    shutil.copy(src / "Resources/Python.app/Contents/MacOS/Python", exe)
    run("install_name_tool", "-change", old + "Python", "@loader_path/../Python", exe)
    run("install_name_tool", "-id", "@loader_path/Python", dest / "Python")
    libs = list((dest / "lib").glob("*.dylib"))
    for dylib in libs:
        run("install_name_tool", "-id", "@loader_path/" + dylib.name, "-change",
            old + "lib/libcrypto.3.dylib", "@loader_path/libcrypto.3.dylib", dylib)
    modules = list((lib / "lib-dynload").glob("*.so"))
    for module in modules:
        if module.name.startswith(("_ssl.", "_hashlib.")):
            for dylib in libs:
                run("install_name_tool", "-change", old + "lib/" + dylib.name,
                    "@loader_path/../../" + dylib.name, module)
    binaries = [exe, dest / "Python", *libs, *modules]
    if old in subprocess.check_output(["otool", "-L", *binaries], text=True):
        raise ValueError("El motor todavía depende de la instalación de Python del equipo")
    for binary in binaries:
        # Sin símbolos de depuración (~8 % menos). La firma se rehace justo después.
        run("strip", "-x", binary, stderr=subprocess.PIPE)
        run("codesign", "-f", "-s", "-", binary, stderr=subprocess.PIPE)
    env = {"PYTHONHOME": str(dest), "PATH": "/usr/bin:/bin", "SSL_CERT_FILE": "/etc/ssl/cert.pem"}
    run(exe, "-B", "-s", "-S", "-c", ZIP_STDLIB, lib, env=env)
    run(exe, "-B", "-s", "-S", "-c", COMPILE_ENGINE, dest.parent, env=env)
    with tempfile.TemporaryDirectory() as data:  # que la comprobación no escriba nada dentro de la app
        run(exe, "-B", "-s", "-S", "-c", MOTOR_CHECK, dest, dest.parent, env=dict(env, CHOSTOKEN_DATA=data))


# Todo lo que importa ai_usage.py (y chostoken/), comprobado con el motor ya recortado.
MOTOR_CHECK = ("import sys, argparse, base64, bisect, collections, concurrent.futures, datetime, glob, hashlib, "
               "http.server, json, mmap, ntpath, pickle, platform, shutil, signal, sqlite3, ssl, subprocess, "
               "tempfile, threading, types, urllib.request, webbrowser, zipfile, encodings.idna, unicodedata; "
               "assert sys.prefix == sys.argv[1]; "
               # Además se carga el propio motor: si importa algo que se ha recortado, la compilación falla aquí.
               "sys.path.insert(0, sys.argv[2]); import ai_usage")


def mac(work, out, info, sdk_cache=None, source=None):
    app = out / "ChosToken.app"
    contents = app / "Contents"
    resources = contents / "Resources"
    binaries = contents / "MacOS"
    binaries.mkdir(parents=True)
    copy_files(resources, panel_files(source) if source is not None else PANEL, source)
    write_build_info(resources, info)
    iconset = work / "AppIcon.iconset"
    iconset.mkdir(exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        for factor, suffix in ((1, ""), (2, "@2x")):
            run("sips", "-Z", str(size * factor), source_file("assets/icon.png", source), "--out",
                iconset / f"icon_{size}x{size}{suffix}.png", stdout=subprocess.DEVNULL)
    run("iconutil", "-c", "icns", iconset, "-o", resources / "AppIcon.icns")
    plist = dict(CFBundleName="ChosToken", CFBundleDisplayName="ChosToken",
                 CFBundleIdentifier="local.chostoken.desktop", CFBundleExecutable="ChosToken",
                 CFBundleIconFile="AppIcon", CFBundlePackageType="APPL",
                 CFBundleShortVersionString=VERSION, CFBundleVersion="1", LSMinimumSystemVersion="12.0",
                 LSUIElement=True, NSHighResolutionCapable=True,
                 NSAppTransportSecurity=dict(NSAllowsLocalNetworking=True))
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    motor_mac(work, resources / "motor", sdk_cache)
    for arch in ("arm64", "x86_64"):
        run("swiftc", "-O", "-target", arch + "-apple-macosx12.0", "-o", work / arch,
            source_file("macos/AIUsageBar.swift", source))
    run("lipo", "-create", work / "arm64", work / "x86_64", "-output", binaries / "ChosToken")
    run("codesign", "--force", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)


def resize_png(src: Path, dest: Path, size: int):
    if platform.system() == "Darwin":
        run("sips", "-Z", str(size), str(src), "--out", str(dest), stdout=subprocess.DEVNULL)
        return
    if platform.system() == "Windows":
        ps = (
            "Add-Type -AssemblyName System.Drawing;"
            "$size=[int]$env:CHOS_SIZE;"
            "$img=[System.Drawing.Image]::FromFile($env:CHOS_SRC);"
            "$bmp=New-Object System.Drawing.Bitmap($size,$size);"
            "$g=[System.Drawing.Graphics]::FromImage($bmp);"
            "$g.InterpolationMode=[System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic;"
            "$g.DrawImage($img,0,0,$size,$size);"
            "$bmp.Save($env:CHOS_DEST,[System.Drawing.Imaging.ImageFormat]::Png);"
            "$g.Dispose();$bmp.Dispose();$img.Dispose()"
        )
        env = dict(os.environ, CHOS_SRC=str(src), CHOS_DEST=str(dest), CHOS_SIZE=str(size))
        run("powershell", "-NoProfile", "-Command", ps, env=env)
        return
    raise RuntimeError("Se necesita macOS (sips) o Windows (PowerShell System.Drawing) para generar app.ico")


def windows_compiler():
    if shutil.which("dotnet"):
        try:
            lines = [line.strip() for line in subprocess.check_output(["dotnet", "--list-sdks"], text=True).splitlines() if line.strip()]
            if lines:
                version = lines[-1]
                compiler = Path(version.split("[")[1].rstrip("]")) / version.split()[0] / "Roslyn/bincore/csc.dll"
                if compiler.exists():
                    return ["dotnet", str(compiler)], True
        except (OSError, subprocess.SubprocessError, IndexError):
            pass
    if platform.system() == "Windows":
        framework_csc = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if framework_csc.exists():
            return [str(framework_csc)], False
    raise RuntimeError("No se encontró el compilador de C# (.NET SDK o .NET Framework 4.8 csc.exe).")


def prepare_windows_motor(motor: Path):
    """Recorta el Python embebido de Windows y añade la raíz de la app a sus rutas."""
    paths = motor / "python314._pth"
    entries = paths.read_text(encoding="utf-8").splitlines()
    if ".." not in entries:
        paths.write_text("\n".join([*entries, "..", ""]), encoding="utf-8")

    for item in motor.iterdir():
        if (item.suffix == ".pyd" and item.name.startswith(EXT_EXCLUDE)) or item.name.startswith(WIN_EXTRA_EXCLUDE):
            item.unlink()
    archive = motor / "python314.zip"
    pruned = archive.with_suffix(".tmp")
    with zipfile.ZipFile(archive) as old, zipfile.ZipFile(pruned, "w", zipfile.ZIP_DEFLATED) as new:
        for entry in old.infolist():
            top = entry.filename.split("/")[0]
            if top.removesuffix(".pyc") not in STDLIB_EXCLUDE:
                new.writestr(entry, old.read(entry))
    pruned.replace(archive)


def windows_version_source(work, version):
    """Genera los metadatos de Propiedades del EXE desde la misma versión que el Setup."""
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", version):
        raise ValueError("La versión de Windows debe ser numérica")
    parts = version.split(".")
    if any(int(part) > 65534 for part in parts):
        raise ValueError("Componente de versión fuera del rango de .NET")
    numeric = ".".join(parts + ["0"] * (4 - len(parts)))
    path = work / "ChosToken.Version.cs"
    path.write_text(
        f'[assembly: System.Reflection.AssemblyVersion("{numeric}")]\n'
        f'[assembly: System.Reflection.AssemblyFileVersion("{numeric}")]\n'
        f'[assembly: System.Reflection.AssemblyInformationalVersion("{version}")]\n', encoding="utf-8")
    return path


def windows(work, out, info, sdk_cache=None, source=None):
    out.mkdir(parents=True)
    net = unpack("net.zip", work, sdk_cache) / "build/.NETFramework/v4.8"
    wv = unpack("wv.zip", work, sdk_cache)
    shutil.copytree(unpack("win.zip", work, sdk_cache), out / "motor")
    prepare_windows_motor(out / "motor")
    copy_files(out, panel_files(source) if source is not None else PANEL, source)
    if platform.system() == "Windows":
        # El ._pth debe bastar para cargar la app con el mismo motor que usará el lanzador.
        with tempfile.TemporaryDirectory() as data:
            run(out / "motor/python.exe", "-B", "-c", "import ai_usage, chostoken",
                cwd=data, env=dict(os.environ, CHOSTOKEN_DATA=data), timeout=30)
        run(out / "motor/python.exe", "-B", "-c", COMPILE_ENGINE, out, timeout=60)
    elif same_bytecode(out / "motor/python314.zip"):
        run(sys.executable, "-B", "-c", COMPILE_ENGINE, out)
    else:
        print("Este Python no es el 3.14 de la app: el motor de Windows va sin precompilar (arranca algo más lento).")
    write_build_info(out, info)
    for name in ("LICENSE.txt", "NOTICE.txt"):
        shutil.copy(wv / name, out / ("WebView2-" + name))
    shutil.copy(wv / "runtimes/win-x64/native/WebView2Loader.dll", out)
    refs = [net / (name + ".dll") for name in ("mscorlib", "System", "System.Core", "System.Drawing",
                                               "System.Windows.Forms", "System.Web.Extensions", "System.Net.Http")]
    for name in ("Core", "WinForms"):
        dll = wv / f"lib/net462/Microsoft.Web.WebView2.{name}.dll"
        shutil.copy(dll, out)
        refs.append(dll)
    sizes = [16, 32, 48, 64, 128, 256]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    data = b""
    for size in sizes:
        png = work / f"{size}.png"
        resize_png(source_file("assets/icon.png", source), png, size)
        image = png.read_bytes()
        header += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image),
                              6 + 16 * len(sizes) + len(data))
        data += image
    (work / "app.ico").write_bytes(header + data)
    cmd, deterministic = windows_compiler()
    flags = ["-nologo", "-noconfig", "-nostdlib", "-target:winexe", "-platform:x64", "-optimize+"]
    if deterministic:
        flags.append("-deterministic")
    run(*cmd, *flags, "-win32icon:" + str(work / "app.ico"),
        "-win32manifest:" + str(source_file("windows/app.manifest", source)), "-out:" + str(out / "ChosToken.exe"),
        *["-r:" + str(path) for path in refs], str(source_file("windows/ChosToken.cs", source)),
        str(windows_version_source(work, VERSION)))


def inno_compiler():
    """ISCC.exe de Inno Setup 6 (CHOSTOKEN_ISCC, el PATH o sus carpetas de instalación). None si no está."""
    candidates = [os.environ.get("CHOSTOKEN_ISCC"), shutil.which("ISCC")]
    for variable, folder in (("LOCALAPPDATA", "Programs/Inno Setup 6"), ("ProgramFiles(x86)", "Inno Setup 6"),
                             ("ProgramFiles", "Inno Setup 6")):
        if os.environ.get(variable):
            candidates.append(str(Path(os.environ[variable]) / folder / "ISCC.exe"))
    return next((Path(c) for c in candidates if c and Path(c).is_file()), None)


def windows_setup(app, work, output, source=None):
    """Empaqueta la carpeta de la app en ChosToken-<versión>-Windows-Setup.exe (Inno Setup, solo en Windows).

    Sin Inno Setup no falla: el ZIP sigue siendo la entrega y se avisa de que falta el instalador.
    Con CHOSTOKEN_SIGNTOOL (orden de firma con $f en lugar del archivo, p. ej. la de signtool.exe)
    se firman el instalador, su desinstalador y el ChosToken.exe que contiene."""
    compiler = inno_compiler()
    if compiler is None:
        print("Sin Inno Setup 6 (ISCC.exe): no se crea el instalador. Instálalo o indica CHOSTOKEN_ISCC.")
        return None
    output.mkdir(parents=True, exist_ok=True)
    args = [str(compiler), "/Q", f"/DAppVersion={VERSION}", f"/DSourceDir={app}", f"/DOutputDir={output}",
            f"/DIconFile={work / 'app.ico'}"]
    sign = os.environ.get("CHOSTOKEN_SIGNTOOL")
    if sign:
        args += ["/DSignTool=chostoken", f"/Schostoken={sign}"]
    run(*args, str(source_file("windows/instalador.iss", source)))
    setup = output / f"ChosToken-{VERSION}-Windows-Setup.exe"
    if not setup.is_file():
        raise RuntimeError("Inno Setup terminó sin crear el instalador")
    return setup


def publish_setup(setup, folder):
    """Deja el instalador junto a la entrega y muestra su SHA-256 para la release."""
    if setup is None:
        return
    target = folder / setup.name
    setup.replace(target)
    print(f"{target.name}: {file_sha256(target)}")


def project(out, info, source=None):
    copy_files(out, PROJECT_FILES, source)
    write_build_info(out, info)
    (out / "nombres.json").write_text("{}\n", encoding="utf-8")


def publish_directory(staged, output, marker):
    """Reemplaza la entrega entera y conserva la anterior si falla la publicación."""
    if not (staged / marker).is_file():
        raise ValueError("La entrega preparada está incompleta")
    if output.is_symlink() or (output.exists() and not (output / marker).is_file()):
        raise ValueError("La ruta de salida no contiene una entrega de ChosToken")
    backup = None
    if output.exists():
        backup_dir = Path(tempfile.mkdtemp(prefix=".ChosToken-anterior-", dir=output.parent))
        backup = backup_dir / output.name
        try:
            output.replace(backup)
        except OSError:
            backup_dir.rmdir()
            raise
    try:
        staged.replace(output)
    except OSError:
        if backup is not None:
            try:
                backup.replace(output)
            except OSError as error:
                raise RuntimeError(f"No se pudo restaurar; la entrega anterior sigue en {backup}") from error
            backup.parent.rmdir()
        raise
    if backup is not None:
        try:
            shutil.rmtree(backup.parent)
        except OSError:
            print(f"Entrega nueva publicada; copia anterior conservada en {backup.parent}")


def validate_archive(path, expected, manifest):
    with zipfile.ZipFile(path) as archive:
        manifest_name = "ChosToken/SHA256SUMS"
        names = archive.namelist()
        if len(names) != len(expected) + 1 or set(names) != {*expected, manifest_name}:
            raise ValueError("La lista del ZIP no coincide con la entrega")
        if archive.read(manifest_name) != manifest:
            raise ValueError("El manifiesto interno del ZIP no coincide")
        for name, digest in expected.items():
            with archive.open(name) as stream:
                if stream_sha256(stream) != digest:
                    raise ValueError(f"No se pudo verificar el contenido empaquetado: {name}")


def create_archive(stage, archive_path, include=None):
    """include: si se da, solo entran esas carpetas o archivos de primer nivel de stage."""
    files = []
    for path in sorted(stage.rglob("*")):
        relative = path.relative_to(stage)
        if include is not None and relative.parts[0] not in include:
            continue
        if path.is_symlink() or (not ENGINE_BYTECODE.fullmatch(relative.as_posix()) and any(
            part.startswith(".env") or part in (".git", ".local", ".cache", "__pycache__", "dist")
            or part.endswith(".log") for part in relative.parts
        )):
            raise ValueError(f"Entrada no permitida en la entrega: {relative}")
        if path.is_file() and path.name != ".DS_Store":
            name = relative.as_posix()
            if name == "SHA256SUMS" or any(char in name for char in "\n\r\\"):
                raise ValueError(f"No se puede identificar de forma inequívoca: {relative}")
            files.append((path, name))
    expected = {"ChosToken/" + relative: file_sha256(path) for path, relative in files}
    manifest = "".join(
        f"{expected['ChosToken/' + relative]}  {relative}\n" for _, relative in files
    ).encode("utf-8")
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, relative in files:
            archive.write(path, "ChosToken/" + relative)
        archive.writestr("ChosToken/SHA256SUMS", manifest)
    validate_archive(archive_path, expected, manifest)
    return file_sha256(archive_path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=["mac", "windows", "todo"], nargs="?")
    parser.add_argument("--salida", type=Path, default=ROOT)
    args = parser.parse_args()
    system = platform.system()
    target = args.target or ("windows" if system == "Windows" else "todo")
    if system not in ("Darwin", "Windows") or (system == "Windows" and target != "windows"):
        parser.error("Para mac o todo necesitas macOS; en Windows usa el destino windows.")
    output = args.salida.resolve()
    destination = output / ("dist/Windows" if target == "windows" else "ChosToken.app")
    publish_at = output if target == "todo" else destination.parent
    publish_at.mkdir(parents=True, exist_ok=True)
    cache_env = os.environ.get("CHOSTOKEN_SDK")
    cache = Path(cache_env).resolve() if cache_env else None
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
    info = build_info()
    with tempfile.TemporaryDirectory(prefix=".chostoken-build-", dir=publish_at) as tmp:
        work = Path(tmp) / "work"
        work.mkdir()
        stage = Path(tmp) / "ChosToken"
        sources = Path(tmp) / "sources"
        copy_files(sources, PROJECT_FILES)
        if source_fingerprint(sources) != info["sourceHash"]:
            raise ValueError("Las fuentes cambiaron mientras se preparaba la compilación")
        if target == "mac":
            mac(work, stage, info, cache, sources)
            publish_directory(stage / "ChosToken.app", destination, "Contents/MacOS/ChosToken")
        elif target == "windows":
            windows(work, stage, info, cache, sources)
            setup = windows_setup(stage, work, Path(tmp) / "instalador", sources)
            publish_directory(stage, destination, "ChosToken.exe")
            publish_setup(setup, destination.parent)
        else:
            mac(work, stage / "macOS", info, cache, sources)
            windows(work, stage / "Windows", info, cache, sources)
            # En macOS no suele haber Inno Setup: entonces solo salen los ZIP.
            publish_setup(windows_setup(stage / "Windows", work, Path(tmp) / "instalador", sources), output)
            project(stage / "Proyecto", info, sources)
            shutil.copy(source_file("LEEME.md", sources), stage / "LEEME.txt")
            staged_zip = Path(tmp) / "portable.zip"
            digest = create_archive(stage, staged_zip)
            fingerprint = (
                info["revision"][:12] if info["revision"] != "local" else info["sourceHash"][:12]
            )
            name = f"ChosToken-{VERSION}-{fingerprint}-{digest[:12]}.zip"
            target_zip = output / name
            if target_zip.exists() and file_sha256(target_zip) != digest:
                raise ValueError("Ya existe un ZIP diferente con el mismo identificador")
            staged_zip.replace(target_zip)
            checksum = Path(tmp) / "portable.sha256"
            checksum.write_text(f"{digest}  {name}\n", encoding="utf-8")
            checksum.replace(output / (name + ".sha256"))
            print(f"{target_zip.name}: {digest}")
            # Uno por plataforma para la release de GitHub: el actualizador de la app busca los que
            # acaban en -macOS.zip y -Windows.zip (con LEEME.txt y su SHA256SUMS dentro).
            for folder in ("macOS", "Windows"):
                platform_zip = Path(tmp) / f"{folder}.zip"
                create_archive(stage, platform_zip, {folder, "LEEME.txt"})
                published = output / f"ChosToken-{VERSION}-{folder}.zip"
                platform_zip.replace(published)
                print(f"{published.name}: {file_sha256(published)}")


if __name__ == "__main__":
    main()
