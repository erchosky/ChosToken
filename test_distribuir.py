"""Pruebas del empaquetador con artefactos ficticios y sin herramientas externas."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import distribuir as pack


class Distribucion(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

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


if __name__ == "__main__":
    unittest.main()
