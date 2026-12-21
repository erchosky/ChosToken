"""Contrato de los lanzadores sin abrir la aplicación, consultar cuotas ni ejecutar instaladores."""
import os
from pathlib import Path
import tempfile
import subprocess
import unittest

ROOT = Path(__file__).resolve().parent


class NativeLifecycleTests(unittest.TestCase):
    def test_consumo_completo_solo_en_una_vista_presentada(self):
        win = (ROOT / "windows/ChosToken.cs").read_text(encoding="utf-8-sig")
        mac = (ROOT / "macos/AIUsageBar.swift").read_text(encoding="utf-8")
        self.assertIn("Visible && WindowState != FormWindowState.Minimized", win)
        self.assertIn("else if (PanelPresented && web != null", win)
        self.assertIn("if self.windowPresented {", mac)
        self.assertIn("!w.isMiniaturized && w.occlusionState.contains(.visible)", mac)
        for host in (win, mac):
            self.assertIn("api/usage?compact=1&wait=1", host)
            self.assertIn("setPanelOpen", host)

    def test_la_verificacion_no_se_hace_en_el_hilo_de_la_ventana(self):
        win = (ROOT / "windows/ChosToken.cs").read_text(encoding="utf-8-sig")
        mac = (ROOT / "macos/AIUsageBar.swift").read_text(encoding="utf-8")
        self.assertLess(win.index("if (exiting || verifyingUpdate)"), win.index("await Task.Run(new Func<FileStream>"))
        install = mac.split("@objc private func installUpdate()", 1)[1].split("private func launchVerifiedUpdate", 1)[0]
        before, after = install.split("AppDelegate.stagedIntact(in: folder)", 1)
        self.assertIn("guard !verifyingUpdate && !stopping", before)
        self.assertIn("DispatchQueue.global(qos: .userInitiated).async", before)
        self.assertIn("guard valid && self.updateReady()", after)

    @unittest.skipUnless(os.name == "nt" and os.environ.get("CHOSTOKEN_NATIVE_TEST_EXE"),
                         "prueba de binario: requiere ChosToken.exe recién compilado en Windows")
    def test_contrato_del_binario_compilado_sin_lanzarlo(self):
        # Carga únicamente dos métodos estáticos. No crea formularios, toca perfiles ni inicia el motor.
        script = r"""
$ErrorActionPreference = 'Stop'
$t = [Reflection.Assembly]::LoadFrom($env:CHOSTOKEN_NATIVE_TEST_EXE).GetType('ChosToken', $true)
$flags = [Reflection.BindingFlags]'Static,NonPublic'
$retry = $t.GetMethod('NextRetryDelay', $flags)
$r = @(0..7 | ForEach-Object { $retry.Invoke($null, @([int]$_)) })
if (($r -join ',') -ne '2000,4000,8000,16000,30000,0,0,0') { throw 'presupuesto incorrecto' }
$m = $t.GetMethod('VerifiedSetupStream', $flags)
$exe = Join-Path $env:CHOSTOKEN_NATIVE_FIXTURE 'inocuo.bin'
$marker = Join-Path $env:CHOSTOKEN_NATIVE_FIXTURE 'listo.json'
[IO.File]::WriteAllText($exe, 'datos de prueba, no es un instalador')
$sha = [Security.Cryptography.SHA256]::Create()
try { $d = [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($exe))).Replace('-','').ToLowerInvariant() } finally { $sha.Dispose() }
[IO.File]::WriteAllText($marker, ('{"sha256":"' + $d + '"}'))
$file = $m.Invoke($null,@([string]$exe,[string]$marker))
if (!$file) { throw 'rechaza contenido intacto' }
try {
    $blocked = $false
    try { $other = [IO.File]::OpenWrite($exe); $other.Dispose() } catch [IO.IOException] { $blocked = $true }
    if (!$blocked) { throw 'no conserva el archivo comprobado' }
} finally { $file.Dispose() }
[IO.File]::WriteAllText($exe, 'datos distintos')
if ($null -ne $m.Invoke($null,@([string]$exe,[string]$marker))) { throw 'acepta contenido cambiado' }
if (Test-Path -LiteralPath $marker) { throw 'deja marcador incorrecto' }
"""
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                           env={**os.environ, "CHOSTOKEN_NATIVE_FIXTURE": tmp}, check=True, timeout=30)
