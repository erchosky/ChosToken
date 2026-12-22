"""Pruebas del empaquetador con artefactos ficticios y sin herramientas externas."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch
import zipfile

import distribuir as pack


class Distribucion(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        # El empaquetador informa por la salida estándar (hashes, Inno Setup ausente): en las pruebas solo es ruido.
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def test_proyecto_incluye_toda_la_suite_offline_y_el_overlay(self):
        # La lista blanca es deliberada: no copiar otros archivos locales de la carpeta.
        # Una prueba oficial nueva obliga a anadirla al manifiesto de Proyecto.
        tests_fuente = {path.name for path in pack.ROOT.glob("test_*.py")}
        tests_distribuidos = {name for name in pack.PROJECT_FILES
                              if name.startswith("test_") and name.endswith(".py")}
        self.assertEqual(tests_distribuidos, tests_fuente)
        self.assertTrue({"web/obs/index.html", "web/obs/overlay.css", "web/obs/overlay.js"}
                        <= set(pack.panel_files(pack.ROOT)))

    def test_mismos_ids_de_prueba_desde_el_zip_proyecto_extraido(self):
        # No ejecutar la suite dentro de sí misma: --listar importa en procesos limpios
        # con HOME temporal y red bloqueada, y devuelve los identificadores descubiertos.
        target = self.root / "stage" / "Proyecto"
        target.mkdir(parents=True)
        pack.project(target, {"version": pack.VERSION, "revision": "fixture"})
        archive_path = self.root / "Proyecto.zip"
        pack.create_archive(target.parent, archive_path)
        with zipfile.ZipFile(archive_path) as z:
            self.assertFalse(any(name.endswith("/.overlay-obs.json") for name in z.namelist()))
            z.extractall(self.root / "extraido")
        def inventory(root):
            text = subprocess.check_output(
                [sys.executable, "-B", "probar_offline.py", "--listar"],
                cwd=root, text=True, timeout=30)
            return json.loads(text)
        expected = inventory(pack.ROOT)
        self.assertTrue(expected)
        self.assertEqual(expected, inventory(self.root / "extraido" / "ChosToken" / "Proyecto"))

    def test_version_del_exe_windows_procede_del_empaquetador(self):
        for version, numeric in ((pack.VERSION, ".".join((pack.VERSION.split(".") + ["0"] * 4)[:4])),
                                 ("2.4", "2.4.0.0")):
            source = pack.windows_version_source(self.root, version).read_text(encoding="utf-8")
            self.assertIn(f'AssemblyVersion("{numeric}")', source)
            self.assertIn(f'AssemblyFileVersion("{numeric}")', source)
            self.assertIn(f'AssemblyInformationalVersion("{version}")', source)
        with self.assertRaises(ValueError):
            pack.windows_version_source(self.root, "1.5.1 beta")

    def test_motor_windows_incluye_la_raiz_de_la_app_en_las_rutas_aisladas(self):
        motor = self.root / "motor"
        motor.mkdir()
        paths = motor / "python314._pth"
        paths.write_bytes(b"python314.zip\r\n.\r\n\r\n# Uncomment to run site.main() automatically\r\n#import site\r\n")
        with zipfile.ZipFile(motor / "python314.zip", "w") as archive:
            archive.writestr("pathlib/__init__.pyc", b"biblioteca")
            archive.writestr("tkinter/__init__.pyc", b"excluido")

        pack.prepare_windows_motor(motor)

        self.assertEqual(paths.read_text(encoding="utf-8").splitlines(),
                         ["python314.zip", ".", "", "# Uncomment to run site.main() automatically",
                          "#import site", ".."])
        with zipfile.ZipFile(motor / "python314.zip") as archive:
            self.assertEqual(archive.namelist(), ["pathlib/__init__.pyc"])

    def fake_sdk(self, cache):
        sdk = cache / "fake.zip"
        with zipfile.ZipFile(sdk, "w") as archive:
            archive.writestr("motor.txt", "verificado")
        return {"fake.zip": ("https://sdk.invalid/fake.zip", pack.file_sha256(sdk))}

    def test_descarta_extraccion_persistente_y_usa_archivo_verificado(self):
        cache = self.root / "cache"
        work = self.root / "work"
        (cache / "fake").mkdir(parents=True)
        work.mkdir()
        (cache / "fake/motor.txt").write_text("extracción antigua", encoding="utf-8")
        with patch.object(pack, "SDK", self.fake_sdk(cache)), patch.object(pack, "download") as download:
            dest = pack.unpack("fake.zip", work, cache)
            download.assert_not_called()
        self.assertIn(work, dest.parents)
        self.assertEqual((dest / "motor.txt").read_text(encoding="utf-8"), "verificado")
        self.assertEqual((cache / "fake/motor.txt").read_text(encoding="utf-8"), "extracción antigua")

    def test_no_extrae_ni_descarga_si_el_archivo_cacheado_es_invalido(self):
        cache = self.root / "cache"
        work = self.root / "work"
        cache.mkdir()
        work.mkdir()
        sdk = self.fake_sdk(cache)
        (cache / "fake.zip").write_bytes(b"fixture incompleta")
        with patch.object(pack, "SDK", sdk), patch.object(pack, "download") as download:
            with self.assertRaisesRegex(ValueError, "No se pudo verificar"):
                pack.unpack("fake.zip", work, cache)
            download.assert_not_called()
        self.assertEqual(list(work.glob("*/expanded")), [])

    def test_publicacion_windows_reemplaza_el_arbol_completo(self):
        previous = self.root / "Windows"
        new = self.root / "stage"
        previous.mkdir()
        new.mkdir()
        (previous / "ChosToken.exe").write_bytes(b"anterior")
        (previous / "residuo.txt").touch()
        (new / "ChosToken.exe").write_bytes(b"nueva")
        pack.publish_directory(new, previous, "ChosToken.exe")
        self.assertEqual((previous / "ChosToken.exe").read_bytes(), b"nueva")
        self.assertFalse((previous / "residuo.txt").exists())
        self.assertFalse(new.exists())

    def test_publicacion_mac_restaura_la_entrega_anterior_si_falla(self):
        old = self.root / "ChosToken.app"
        new = self.root / "stage"
        marker = "Contents/MacOS/ChosToken"
        for folder, data in ((old, b"anterior"), (new, b"nueva")):
            (folder / marker).parent.mkdir(parents=True)
            (folder / marker).write_bytes(data)
        replace = Path.replace

        def fail_new(source, target):
            if source == new:
                raise OSError("fallo simulado al publicar")
            return replace(source, target)

        with patch.object(Path, "replace", fail_new):
            with self.assertRaisesRegex(OSError, "fallo simulado"):
                pack.publish_directory(new, old, marker)
        self.assertEqual((old / marker).read_bytes(), b"anterior")
        self.assertEqual(list(self.root.glob(".ChosToken-anterior-*")), [])

    def test_no_reemplaza_una_carpeta_ajena(self):
        old = self.root / "Windows"
        new = self.root / "stage"
        old.mkdir()
        new.mkdir()
        (old / "datos.txt").write_bytes(b"datos de prueba")
        (new / "ChosToken.exe").touch()
        with self.assertRaisesRegex(ValueError, "no contiene una entrega"):
            pack.publish_directory(new, old, "ChosToken.exe")
        self.assertEqual((old / "datos.txt").read_bytes(), b"datos de prueba")

    def test_el_lanzador_windows_conserva_la_huella_al_convertir_a_crlf(self):
        launcher = self.root / "Abrir ChosToken.bat"
        launcher.write_bytes(b"@echo off\nexit /b 0\n")
        target = self.root / "entrega"
        with patch.object(pack, "ROOT", self.root), patch.object(pack, "PROJECT_FILES", (launcher.name,)):
            before = pack.source_fingerprint()
            pack.copy_files(target, pack.PROJECT_FILES)
            self.assertEqual((target / launcher.name).read_bytes(), b"@echo off\r\nexit /b 0\r\n")
            self.assertEqual(pack.source_fingerprint(target), before)

    def test_huella_cambia_con_las_fuentes_y_se_escribe_en_json(self):
        source = self.root / "fuente.py"
        source.write_bytes(b"pass\n")
        with patch.object(pack, "ROOT", self.root), patch.object(pack, "PROJECT_FILES", (source.name,)), \
                patch.object(pack.shutil, "which", return_value=None):
            first = pack.build_info()
            source.write_bytes(b"print(1)\n")
            second = pack.build_info()
        self.assertEqual(first["version"], pack.VERSION)
        self.assertEqual(first["revision"], "local")
        self.assertNotEqual(first["sourceHash"], second["sourceHash"])
        pack.write_build_info(self.root, second)
        self.assertEqual(json.loads((self.root / "build-info.json").read_text(encoding="utf-8")), second)

    def test_el_zip_contiene_un_manifiesto_y_rechaza_entradas_extra(self):
        stage = self.root / "stage"
        stage.mkdir()
        (stage / "prueba.txt").write_bytes(b"fuentes")
        target = self.root / "package.zip"
        digest = hashlib.sha256(b"fuentes").hexdigest()
        manifest = (digest + "  prueba.txt\n").encode()
        self.assertEqual(pack.create_archive(stage, target), pack.file_sha256(target))
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.read("ChosToken/SHA256SUMS"), manifest)
        with zipfile.ZipFile(target, "a") as archive:
            archive.writestr("ChosToken/otro.txt", b"contenido inesperado")
        with self.assertRaisesRegex(ValueError, "lista del ZIP"):
            pack.validate_archive(target, {"ChosToken/prueba.txt": digest}, manifest)


class MotorPrecompilado(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_el_bytecode_solo_vale_para_su_fuente_y_es_reproducible(self):
        found = []
        for name in ("a", "b"):
            package = self.root / name / "chostoken/providers"
            package.mkdir(parents=True)
            (package / "uno.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run([sys.executable, "-B", "-c", pack.COMPILE_ENGINE, str(self.root / name)], check=True)
            found.append(next(package.rglob("*.pyc")).read_bytes())
        self.assertEqual(found[0], found[1])
        self.assertEqual(int.from_bytes(found[0][4:8], "little"), 0b11)  # hash de la fuente, comprobado al importar

    def test_solo_se_acepta_el_bytecode_del_motor(self):
        for name in ("macOS/ChosToken.app/Contents/Resources/chostoken/__pycache__/server.cpython-314.pyc",
                     "Windows/chostoken/providers/__pycache__/claude_auth.cpython-314.pyc"):
            self.assertTrue(pack.ENGINE_BYTECODE.fullmatch(name), name)
        for index, name in enumerate(("Proyecto/chostoken/__pycache__/server.cpython-314.pyc",
                                      "Windows/__pycache__/ai_usage.cpython-314.pyc")):
            stage = self.root / f"stage{index}"
            (stage / name).parent.mkdir(parents=True)
            (stage / name).write_bytes(b"x")
            with self.assertRaisesRegex(ValueError, "no permitida"):
                pack.create_archive(stage, self.root / "x.zip")


class Instalador(unittest.TestCase):
    """El instalador de Windows con un ISCC simulado: no hace falta Inno Setup para probarlo."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        # El empaquetador informa por la salida estándar (hashes, Inno Setup ausente): en las pruebas solo es ruido.
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.app = self.root / "app"
        self.app.mkdir()
        (self.app / "ChosToken.exe").write_bytes(b"app")
        self.output = self.root / "salida"

    def fake_iscc(self, *args, **kwargs):
        self.calls.append(args)
        out = next(a for a in args if a.startswith("/DOutputDir="))[len("/DOutputDir="):]
        (Path(out) / f"ChosToken-{pack.VERSION}-Windows-Setup.exe").write_bytes(b"instalador")

    def build(self, environ=None):
        self.calls = []
        compiler = self.root / "ISCC.exe"
        environ = {"CHOSTOKEN_SIGNTOOL": "", **(environ or {})}
        with patch.object(pack, "inno_compiler", return_value=compiler), \
                patch.object(pack, "run", side_effect=self.fake_iscc), \
                patch.dict(pack.os.environ, environ):
            return pack.windows_setup(self.app, self.root, self.output)

    def test_sin_inno_setup_no_falla_ni_crea_instalador(self):
        with patch.object(pack, "inno_compiler", return_value=None), patch.object(pack, "run") as run:
            self.assertIsNone(pack.windows_setup(self.app, self.root, self.output))
            run.assert_not_called()

    def test_pasa_version_carpeta_e_icono_y_devuelve_el_setup(self):
        setup = self.build()
        self.assertEqual(setup, self.output / f"ChosToken-{pack.VERSION}-Windows-Setup.exe")
        args = self.calls[0]
        self.assertIn(f"/DAppVersion={pack.VERSION}", args)
        self.assertIn(f"/DSourceDir={self.app}", args)
        self.assertIn(f"/DIconFile={self.root / 'app.ico'}", args)
        self.assertTrue(args[-1].endswith("instalador.iss"))
        self.assertFalse(any(a.startswith("/DSignTool") for a in args))

    def test_firma_solo_si_se_indica_la_herramienta(self):
        self.build({"CHOSTOKEN_SIGNTOOL": "signtool sign /a $f"})
        self.assertIn("/DSignTool=chostoken", self.calls[0])
        self.assertIn("/Schostoken=signtool sign /a $f", self.calls[0])

    def test_publica_el_setup_junto_a_la_entrega(self):
        setup = self.build()
        folder = self.root / "dist"
        folder.mkdir()
        pack.publish_setup(setup, folder)
        self.assertEqual((folder / setup.name).read_bytes(), b"instalador")
        pack.publish_setup(None, folder)  # sin instalador no hace nada

    def test_marca_en_instalador_y_desinstalador(self):
        script = (pack.ROOT / "windows/instalador.iss").read_text(encoding="utf-8-sig")
        self.assertIn("SetupIconFile={#IconFile}", script)
        self.assertIn(r"UninstallDisplayIcon={app}\ChosToken.exe", script)
        assets = {}
        for directive in ("WizardImageFile", "WizardSmallImageFile"):
            files = next(line for line in script.splitlines() if line.startswith(directive + "="))
            assets[directive] = [f"windows/{name}" for name in files.split("=")[1].split(",")]
        self.assertEqual(set(sum(assets.values(), [])), set(pack.WIZARD_ART))
        for paths, sizes in zip(assets.values(), (((164, 314), (328, 628)), ((55, 55), (110, 110)))):
            for path, (width, height) in zip(paths, sizes):
                self.assertIn(path, pack.PROJECT_FILES)
                header = (pack.ROOT / path).read_bytes()[:26]
                self.assertEqual(header[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(int.from_bytes(header[16:20], "big"), width)
                self.assertEqual(int.from_bytes(header[20:24], "big"), height)
                self.assertEqual(header[25], 6)  # RGBA

    def test_el_guion_instala_en_archivos_de_programa_y_abre_sin_administrador(self):
        script = (pack.ROOT / "windows/instalador.iss").read_text(encoding="utf-8-sig")
        self.assertIn("windows/instalador.iss", pack.PROJECT_FILES)
        for line in ("AppId={{8F3C2A6E-5B1D-4E7A-9C42-1D6B0E9F7A31}", "PrivilegesRequired=admin",
                     r"DefaultDirName={autopf}\ChosToken", "DisableDirPage=no", "CloseApplications=yes",
                     'MessagesFile: "compiler:Languages\\Spanish.isl"', 'MessagesFile: "compiler:Default.isl"',
                     "en.FaltaNet=", "es.FaltaNet=", "en.FaltaWebView=", "es.FaltaWebView="):
            self.assertIn(line, script)
        run = next(line for line in script.splitlines() if line.startswith('Filename: "{app}\\ChosToken.exe"'))
        self.assertIn("runasoriginaluser", run)


if __name__ == "__main__":
    unittest.main()
