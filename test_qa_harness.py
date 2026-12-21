"""Comprueba el arranque de pruebas sin lanzar ChosToken ni usar perfiles."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import time
import unittest


def harness():
    path = Path(__file__).parent / "tests/e2e/run_e2e.py"
    spec = importlib.util.spec_from_file_location("chostoken_e2e_start", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ArranqueE2E(unittest.TestCase):
    def child(self, code):
        return subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, bufsize=1)

    def test_silencio_y_stderr_abundante_no_bloquean_el_plazo(self):
        module = harness()
        proc = self.child("import sys,time; sys.stderr.write('x' * 200000); "
                          "sys.stderr.flush(); print('incompleta', end='', flush=True); time.sleep(20)")
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        # No confiar en velocidad de arranque: el hijo no emite una URL ni termina solo.
        start = time.monotonic()
        with self.assertRaises(TimeoutError):
            module.await_server_url(proc, timeout=.5)
        self.assertIsNotNone(proc.poll())
        self.assertLess(time.monotonic() - start, 8)

