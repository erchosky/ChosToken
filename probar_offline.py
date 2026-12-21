"""Ejecuta la suite con perfiles temporales y sin conexiones a Internet."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch


def check_host(host):
    if host in ("localhost", b"localhost"):
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except (ValueError, TypeError):
        pass
    raise OSError("La suite offline no permite conexiones fuera de loopback")


def local_only(connect):
    def checked(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check_host(address[0])
        return connect(sock, address)
    return checked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--listar", action="store_true", help="Lista los identificadores sin ejecutar las pruebas.")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    real_getaddrinfo = socket.getaddrinfo

    def get_local_addrinfo(host, *values, **options):
        check_host(host)
        return real_getaddrinfo(host, *values, **options)

    with tempfile.TemporaryDirectory(prefix="chostoken-tests-") as directory:
        home = Path(directory)
        env = {
            "HOME": str(home), "USERPROFILE": str(home),
            "LOCALAPPDATA": str(home / "local"), "APPDATA": str(home / "roaming"),
            "CODEX_HOME": str(home / ".codex"), "CHOSTOKEN_DATA": str(home / "datos"),
            "NO_PROXY": "127.0.0.1,localhost,::1", "no_proxy": "127.0.0.1,localhost,::1",
        }
        with patch.dict(os.environ, env), \
                patch.object(socket, "getaddrinfo", get_local_addrinfo), \
                patch.object(socket.socket, "connect", local_only(socket.socket.connect)), \
                patch.object(socket.socket, "connect_ex", local_only(socket.socket.connect_ex)):
            suite = unittest.defaultTestLoader.discover(str(root), pattern=args.pattern)
            if not suite.countTestCases():
                parser.error("No se encontraron pruebas con el patrón indicado.")
            if args.listar:
                def ids(tests):
                    for case in tests:
                        if isinstance(case, unittest.TestSuite):
                            yield from ids(case)
                        else:
                            yield case.id()
                inventory = sorted(ids(suite))
                if any("unittest.loader._FailedTest." in name for name in inventory):
                    parser.error("No se pudieron importar todas las pruebas.")
                print(json.dumps(inventory))
                return 0
            result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
