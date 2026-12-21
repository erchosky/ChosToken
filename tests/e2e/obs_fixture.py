"""Motor HTTP real con historial generado. El controlador usa stdin, nunca una ruta HTTP de prueba."""
import datetime as dt
import ipaddress
import json
import os
from pathlib import Path
import platform
import socket
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit


def peak_rss():
    """Máximo residente del hijo Python, no del navegador ni de OBS."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                    (s, ctypes.c_size_t) for s in ("peak", "current", "pp", "p", "npp", "np", "pf", "ppf")]
            counters = Counters()
            counters.cb = ctypes.sizeof(counters)
            kernel = ctypes.windll.kernel32
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            fn = ctypes.windll.psapi.GetProcessMemoryInfo
            fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            return counters.peak if fn(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb) else None
        except (OSError, AttributeError):
            return None
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return rss if sys.platform == "darwin" else rss * 1024 if sys.platform.startswith("linux") else None
    except (ImportError, OSError):
        return None


def main():
    root = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(root))
    with tempfile.TemporaryDirectory(prefix="chostoken-obs-sintetico-") as tmp:
        home = Path(tmp)
        data = home / "datos"
        data.mkdir()
        # Se fijan antes de importar el motor. Nunca usar un HOME/perfil externo.
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "CODEX_HOME",
                    "CLAUDE_CONFIG_DIR", "GEMINI_CLI_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
            os.environ[key] = str(home)
        os.environ["CHOSTOKEN_DATA"] = str(data)
        def local(event, args):
            if event == "subprocess.Popen":
                raise RuntimeError("La prueba no puede ejecutar herramientas externas")
            if event == "socket.connect" and args[0].family in (socket.AF_INET, socket.AF_INET6):
                if not ipaddress.ip_address(args[1][0]).is_loopback:
                    raise RuntimeError("La prueba no puede abrir una conexión externa")
            if event == "socket.getaddrinfo" and args[0] not in ("127.0.0.1", "::1", "localhost"):
                raise RuntimeError("La prueba no puede resolver nombres externos")
        sys.addaudithook(local)
        from chostoken import server, updater, utils
        assert utils.HOME == home and utils.DATA == data
        counter = {"collect": 0, "tokens": 123, "feed": 0, "usage": 0}
        lock = threading.Lock()
        def collect(force=False):
            with lock:
                counter["collect"] += 1
                tokens = counter["tokens"]
            now = dt.datetime.now(dt.timezone.utc)
            today = dt.date.today()
            rows = [
                ((today - dt.timedelta(days=i % 30 + 1)).isoformat(), "openai", "Codex", "demo",
                 30, "proyecto-ficticio-%02d" % (i % 12), .01, (0, 0, 0))
                for i in range(2048)]
            rows.append((today.isoformat(), "openai", "Codex", "demo", tokens, "demo", .05, (0, 0, 0)))
            result = server.usage_summary([rows])
            result.update(refreshedAt=now.isoformat(), dataWarnings=[], hiddenTiles=[], profile={"streams": []},
                          claudeAccounts=[], codexAccounts=[], antigravity=[], providers=[
                              {"key": "codex:demo", "name": "Cuenta ejemplo", "status": "ok",
                               "windows": [{"windowSeconds": 18000, "label": "5 h", "usedPercent": 25,
                                            "resetsAt": (now + dt.timedelta(hours=3)).isoformat()}]}])
            return result
        server.collect = collect
        # Desde el panel puede consultarse la versión, no queremos acceso a GitHub.
        updater.auto_check_update = updater.update_status

        class Handler(server.Handler):
            def do_GET(self):
                path = urlsplit(self.path).path
                with lock:
                    if path == "/api/overlay-obs/feed":
                        counter["feed"] += 1
                    elif path == "/api/usage":
                        counter["usage"] += 1
                return super().do_GET()

        def stats():
            with lock:
                counts = {k: counter[k] for k in ("collect", "feed", "usage")}
            return {**counts, "python": platform.python_version(), "cpuMs": time.process_time_ns() / 1e6,
                    "peakRssBytes": peak_rss(), "threads": threading.active_count()}

        with server.LocalHTTPServer(("127.0.0.1", 0), Handler) as http:
            thread = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
            server.refresh()
            thread.start()
            def emit(body):
                print(json.dumps(body), flush=True)
            try:
                # Clave temporal sólo para el proceso padre; el controlador no la imprime ni la guarda.
                emit({"port": http.server_port, "key": http.capability})
                for line in sys.stdin:
                    action = json.loads(line)
                    if action == "stop":
                        break
                    if isinstance(action, int):
                        with lock:
                            counter["tokens"] = action
                        server.refresh()
                    elif action == "stale":
                        # Un fallo controlado de fuente, no un fallo de servidor ni un cambio de datos.
                        with server._overlay_changed:
                            server._last_refresh_failed = True
                            server._overlay_changed.notify_all()
                    elif action != "stats":
                        raise ValueError("Orden de prueba desconocida")
                    emit(stats())
            finally:
                http.shutdown()
                thread.join(2)
                # En pruebas no esperar el plazo largo de las peticiones de OBS al cerrar el proceso.
                server._stopping.set()
                with server._overlay_changed:
                    server._overlay_changed.notify_all()


if __name__ == "__main__":
    main()

