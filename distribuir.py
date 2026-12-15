"""Compila en macOS o Windows los paquetes portátiles de ChosToken. Sin paquetes de pip."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
import re
import plistlib
import shutil
import struct
import subprocess
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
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


def unpack(name, work):
    url, digest = SDK[name]
    file = work / name
    if not file.exists():
        # Se descarga a un temporal y solo se renombra si la huella coincide: una descarga cortada
        # no puede dejar la caché de SDK rota para siempre.
        part = file.with_name(file.name + ".part")
        part.unlink(missing_ok=True)
        if shutil.which("curl"):
            run("curl", "-fLsS", "--retry", "2", url, "-o", part)
        else:
            req = urllib.request.Request(url, headers={"User-Agent": f"ChosToken-Builder/{VERSION}"})
            with urllib.request.urlopen(req, timeout=60) as response:
                part.write_bytes(response.read())
        if hashlib.sha256(part.read_bytes()).hexdigest() != digest:
            part.unlink(missing_ok=True)
            raise ValueError(f"No se pudo verificar {name}")
        part.replace(file)
    if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
        raise ValueError(f"No se pudo verificar {name}")
    dest = work / file.stem
    if not dest.exists():
        if file.suffix == ".pkg":
            run("pkgutil", "--expand-full", file, dest)
        else:
            with zipfile.ZipFile(file) as package:
                package.extractall(dest)
    return dest


def copy_files(dest, names):
    for name in names:
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(".bat"):
            # cmd.exe necesita saltos CRLF (etiquetas y «goto» fallan con LF), como pide .gitattributes.
            text = Path(name).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            target.write_bytes(text)
        else:
            shutil.copy(name, target)


PANEL = ["dashboard.html", "ai_usage.py", "precios.json", "assets/logo.png"]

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


def unused_stdlib(folder, names):
    """Filtro de copytree: solo actúa en la raíz de la biblioteca estándar y en lib-dynload."""
    ignored = {n for n in names if n in ("__pycache__", "site-packages", "test", "tests") or n.startswith("config-3.14-")}
    if Path(folder).name == "python3.14":
        ignored |= {n for n in names if n.split(".")[0] in STDLIB_EXCLUDE}
    elif Path(folder).name == "lib-dynload":
        ignored |= {n for n in names if n.startswith(EXT_EXCLUDE)}
    return ignored


def motor_mac(work, dest):
    base = unpack("mac.pkg", work)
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
    with tempfile.TemporaryDirectory() as data:  # que la comprobación no escriba nada dentro de la app
        run(exe, "-B", "-s", "-S", "-c", MOTOR_CHECK, dest, dest.parent, env=dict(env, CHOSTOKEN_DATA=data))


# Todo lo que importa ai_usage.py, comprobado con el motor ya recortado.
MOTOR_CHECK = ("import sys, argparse, base64, bisect, collections, concurrent.futures, datetime, glob, hashlib, "
               "http.server, json, mmap, ntpath, pickle, platform, shutil, signal, sqlite3, ssl, subprocess, "
               "tempfile, threading, urllib.request, webbrowser, encodings.idna, unicodedata; "
               "assert sys.prefix == sys.argv[1]; "
               # Además se carga el propio motor: si importa algo que se ha recortado, la compilación falla aquí.
               "sys.path.insert(0, sys.argv[2]); import ai_usage")


def mac(work, out):
    app = out / "ChosToken.app"
    contents = app / "Contents"
    resources = contents / "Resources"
    binaries = contents / "MacOS"
    binaries.mkdir(parents=True)
    copy_files(resources, PANEL)
    iconset = work / "AppIcon.iconset"
    iconset.mkdir(exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        for factor, suffix in ((1, ""), (2, "@2x")):
            run("sips", "-Z", str(size * factor), "assets/icon.png", "--out",
                iconset / f"icon_{size}x{size}{suffix}.png", stdout=subprocess.DEVNULL)
    run("iconutil", "-c", "icns", iconset, "-o", resources / "AppIcon.icns")
    plist = dict(CFBundleName="ChosToken", CFBundleDisplayName="ChosToken",
                 CFBundleIdentifier="local.chostoken.desktop", CFBundleExecutable="ChosToken",
                 CFBundleIconFile="AppIcon", CFBundlePackageType="APPL",
                 CFBundleShortVersionString=VERSION, CFBundleVersion="1", LSMinimumSystemVersion="12.0",
                 LSUIElement=True, NSHighResolutionCapable=True,
                 NSAppTransportSecurity=dict(NSAllowsLocalNetworking=True))
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    motor_mac(work, resources / "motor")
    for arch in ("arm64", "x86_64"):
        run("swiftc", "-O", "-target", arch + "-apple-macosx12.0", "-o", work / arch, "macos/AIUsageBar.swift")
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


def prune_windows_motor(motor: Path):
    """Quita del Python embebido de Windows lo mismo que se quita en Mac."""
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


def windows(work, out):
    if out.exists():
        # Se empieza de cero: restos de una compilación anterior no deben acabar en el paquete.
        if any(out.iterdir()) and not (out / "ChosToken.exe").exists():
            raise ValueError(f"{out} no parece una compilación anterior de ChosToken")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    net = unpack("net.zip", work) / "build/.NETFramework/v4.8"
    wv = unpack("wv.zip", work)
    shutil.copytree(unpack("win.zip", work), out / "motor", dirs_exist_ok=True)
    prune_windows_motor(out / "motor")
    copy_files(out, PANEL)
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
        resize_png(ROOT / "assets/icon.png", png, size)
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
        "-win32manifest:" + str(ROOT / "windows" / "app.manifest"), "-out:" + str(out / "ChosToken.exe"),
        *["-r:" + str(path) for path in refs], str(ROOT / "windows" / "ChosToken.cs"))


def project(out):
    launchers = [f"{name}.{ext}" for name in ("Abrir ChosToken", "Conectar otra cuenta de Claude",
                                              "Conectar otra cuenta de Codex", "Conectar otra cuenta de Gemini")
                 for ext in ("bat", "command")]
    copy_files(out, PANEL + launchers + [".gitignore", ".gitattributes", "CLAUDE.md", "assets/icon.png", "assets/original.png", "LEEME.md", "AGENTS.md", "AUDITORIA.md",
                             "macos/AIUsageBar.swift", "macos/AppIcon.swift", "crear-app-mac.sh", "distribuir.py",
                             "windows/ChosToken.cs", "windows/app.manifest", "test_ai_usage.py"])
    (out / "nombres.json").write_text("{}\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=["mac", "windows", "todo"], default="todo", nargs="?")
    parser.add_argument("--salida", type=Path, default=ROOT)
    args = parser.parse_args()
    output = args.salida.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(os.environ.get("CHOSTOKEN_SDK", tmp)).resolve()
        work.mkdir(parents=True, exist_ok=True)
        stage = Path(tmp) / "ChosToken"
        if args.target == "mac":
            mac(work, stage)
            target = output / "ChosToken.app"
            if target.exists():
                if not (target / "Contents/MacOS/ChosToken").exists():
                    raise ValueError("Ya existe una carpeta con este nombre")
                shutil.move(target, Path(tmp) / "anterior.app")
            shutil.move(stage / "ChosToken.app", target)
        elif args.target == "windows":
            windows(work, output / "dist/Windows")
        else:
            mac(work, stage / "macOS")
            windows(work, stage / "Windows")
            project(stage / "Proyecto")
            shutil.copy("LEEME.md", stage / "LEEME.txt")
            with zipfile.ZipFile(output / f"ChosToken-{VERSION}.zip", "w", zipfile.ZIP_DEFLATED) as archive:
                for file in sorted(stage.rglob("*")):
                    if file.is_file() and file.name != ".DS_Store":
                        archive.write(file, file.relative_to(stage.parent))


if __name__ == "__main__":
    main()
