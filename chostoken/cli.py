"""Punto de entrada CLI para el motor local de ChosToken."""

from __future__ import annotations

import argparse
import json
import signal
import subprocess
import sys
import threading

from chostoken import history, obs, pricing, runtime, state, updater, utils


def _port(value: str) -> int:
    port = int(value)
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("el puerto debe estar entre 0 y 65535")
    return port


def main(server_mod=None):
    """Arranca el servidor HTTP local, ejecuta --json o gestiona --connect."""
    if server_mod is None:
        from chostoken import server as server_mod

    parser = argparse.ArgumentParser(description="Panel local de uso de IA")
    parser.add_argument("--port", type=_port, default=8787)
    parser.add_argument("--no-open", action="store_true", help="no abrir la ventana")
    parser.add_argument("--json", action="store_true", help="imprimir los datos y salir")
    parser.add_argument("--parent-stdin", action="store_true", help="cerrar al salir la aplicación")
    parser.add_argument("--connect", choices=state.PROFILE_TYPES, help="asistente de cuenta secundaria")
    args = parser.parse_args()

    if args.connect:
        utils.DATA.mkdir(parents=True, exist_ok=True)
        try:
            alias = input("Nombre corto para la cuenta nueva: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nNo se ha añadido ninguna cuenta.", file=sys.stderr)
            return 1
        try:
            print(state.start_profile(args.connect, alias))
        except state.ProfileActionError as error:
            print(error, file=sys.stderr)
            return 1
        except ValueError:
            print("Usa de 1 a 24 letras sin acentos, números, guiones o guiones bajos.", file=sys.stderr)
            return 1
        except (OSError, subprocess.SubprocessError):
            print("No se pudo abrir la terminal. Usa la configuración manual de Cuentas.", file=sys.stderr)
            return 1
        return 0
    if args.json:
        state._state_read_only = True
        try:
            utils.load_disk_cache()
            pricing.load_prices()
            print(json.dumps(server_mod.collect(force=True), indent=2))
        finally:
            state._state_read_only = False
        return

    utils.DATA.mkdir(parents=True, exist_ok=True)
    instance = server_mod.take_instance_lock()
    if instance is None:
        if not args.no_open and not args.parent_stdin and server_mod.ask_running_instance():
            print("ChosToken ya estaba abierto con esta carpeta de datos: se ha abierto su ventana.", flush=True)
            return 0
        print("Ya hay un motor de ChosToken abierto con esta carpeta de datos. Ciérralo antes de abrir otro.",
              file=sys.stderr)
        return 1
    srv = None
    saved_overlay = obs.load_link() if args.port == 0 else None
    ports = (saved_overlay[0], 0) if saved_overlay else range(args.port, min(args.port + 10, 65536))
    for port in ports:
        try:
            srv = server_mod.LocalHTTPServer(("127.0.0.1", port), server_mod.Handler)
            break
        except OSError:
            continue
    if srv is None:
        print("No hay ningún puerto libre entre", args.port, "y", ports[-1])
        instance.close()
        return 1
    srv.interactive = not args.parent_stdin
    utils.safe("puerto del motor", None, lambda: utils.atomic_write(
        utils.DATA / runtime.INSTANCE_INFO, lambda f: f.write(json.dumps({"port": srv.server_port}).encode())))

    def shutdown(*_):
        threading.Thread(target=srv.shutdown, daemon=True).start()

    def watch_parent():
        try:
            sys.stdin.buffer.read(1)
        finally:
            shutdown()

    signal.signal(signal.SIGTERM, shutdown)
    if args.parent_stdin:
        threading.Thread(target=watch_parent, daemon=True).start()
    url = srv.launch_url
    if args.parent_stdin:
        print(url, flush=True)
    elif args.no_open:
        print(f"Acceso local temporal (no compartir): {url}  (Ctrl+C para salir)", flush=True)
    else:
        print(f"ChosToken en 127.0.0.1:{srv.server_port}  (Ctrl+C para salir)", flush=True)
    utils.safe("actualización preparada", None, updater.clean_installed_update)
    utils.load_disk_cache()
    if state.load_state().get("knownAccounts"):
        state.save_state("knownAccounts", {})
    pricing.load_prices()
    server_mod.refresh_in_background()
    threading.Thread(target=server_mod.update_prices, daemon=True).start()
    if not args.no_open:
        threading.Timer(0.6, server_mod.open_and_watch, args=(url, srv)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with server_mod._overlay_changed:
            server_mod._stopping.set()
            server_mod._overlay_changed.notify_all()
            pending = server_mod._inflight
        srv.server_close()
        if pending:
            pending.wait()
        state.flush_tiles()
        state.flush_quota(force=True)
        utils.safe("historial propio", None, history.save_pending, True)
        utils.save_disk_cache()
        try:
            (utils.DATA / runtime.INSTANCE_INFO).unlink(missing_ok=True)
        except OSError:
            pass
        instance.close()
