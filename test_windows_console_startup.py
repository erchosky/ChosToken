"""El arranque del motor no necesita ejecutar comandos para reconocer Windows."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from chostoken import utils

ROOT = Path(__file__).resolve().parent


class DeteccionDelSistema(unittest.TestCase):
    def test_plataformas_soportadas_sin_sondeo(self):
        with patch("platform.system", side_effect=AssertionError("sondeo innecesario")):
            for platform_id, name in (("win32", "Windows"), ("darwin", "Darwin"), ("linux", "Linux")):
                with self.subTest(platform_id=platform_id):
                    self.assertEqual(utils._system_name(platform_id), name)

    def test_otras_plataformas_conservan_el_nombre(self):
        with patch("platform.system", return_value="FreeBSD") as probe:
            self.assertEqual(utils._system_name("freebsd14"), "FreeBSD")
            probe.assert_called_once_with()

    def test_importar_motor_no_intenta_crear_procesos(self):
        # La importación se hace de cero, en un hijo de prueba que no puede iniciar otros procesos.
        # Los datos y las rutas de los proveedores quedan aislados. No se inicia el servidor.
        script = """
import os, platform, sys
sys.path.insert(0, sys.argv[1])
blocked = []
def audit(event, args):
    if event in ("subprocess.Popen", "os.system", "os.startfile", "os.posix_spawn", "os.fork",
                 "os.exec", "socket.connect"):
        blocked.append(event)
        raise OSError("operación bloqueada en el ensayo")
sys.addaudithook(audit)
def unavailable(*args, **kwargs):
    raise OSError("WMI de prueba no disponible")
platform._wmi_query = unavailable
import ai_usage
from chostoken import utils
expected = {"win32": "Windows", "linux": "Linux", "darwin": "Darwin"}[sys.platform]
assert utils.SYSTEM == expected
assert not blocked, blocked
"""
        if sys.platform not in ("win32", "linux", "darwin"):
            self.skipTest("esta prueba cubre los tres sistemas con lanzador")
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, LOCALAPPDATA=tmp, APPDATA=tmp,
                       CHOSTOKEN_DATA=tmp, CODEX_HOME=tmp, CLAUDE_CONFIG_DIR=tmp, GEMINI_CLI_HOME=tmp)
            subprocess.run([sys.executable, "-B", "-I", "-S", "-c", script, str(ROOT)],
                           env=env, cwd=tmp, check=True, timeout=20)
