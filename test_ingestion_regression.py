"""Regresiones sin historiales, credenciales ni servicios reales."""

import datetime as dt
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ai_usage as app


class IngestionRegression(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        settings = patch.multiple(
            app,
            DATA=self.directory,
            STATE_FILE=self.directory / ".ai-usage-state.json",
            CACHE_FILE=self.directory / ".cache" / "parsed.pickle",
            CACHES={},
        )
        settings.start()
        self.addCleanup(settings.stop)

    def jsonl(self, name, rows):
        path = self.directory / name
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return str(path)

    def test_codex_salta_schemas_invalidos_y_no_inventa_desglose(self):
        def event(usage):
            return {"timestamp": "2026-01-03T11:00:00Z",
                    "payload": {"type": "token_count", "info": {"total_token_usage": usage}}}

        records, _, _, _ = app.parse_codex_file(self.jsonl("codex.jsonl", [
            event({"total_tokens": 10}),
            event({"total_tokens": {"valor": 18}}),
            event({"total_tokens": "25"}),
        ]))
        self.assertEqual([row[4] for row in records], [10, 15])
        self.assertTrue(all(row[6] is None for row in records))

    def test_claude_salta_una_fila_y_no_aplasta_una_respuesta_mas_completa(self):
        def event(identifier, tokens):
            return {"timestamp": "2026-01-03T11:00:00Z", "message": {
                "id": identifier, "model": "claude-sonnet", "usage": {"output_tokens": tokens}}}

        parsed = app.parse_claude_file(self.jsonl("claude.jsonl", [
            event("uno", 12), event("inválido", {}), event("uno", 8),
            event(None, 3), event(None, 4),
        ]))
        self.assertEqual(sorted(row[3] for row in parsed.values()), [3, 4, 12])

    def test_codex_copia_archivada_mas_corta_no_gana_y_respeta_cuenta_explicita(self):
        day = "2026-01-03"
        long = (day, "openai", "Codex", "gpt", 99, "", None)
        short = (day, "openai", "Codex", "gpt", 5, "", None)
        parsed = {
            "active": ([long], None, None, "session-id"),
            "archived": ([short], None, "propietaria", "session-id"),
        }
        profiles = [{"account": "propietaria", "label": "correcta"}, {"account": "otra", "label": "otro"}]
        with patch.object(app.codex_files, "get", side_effect=lambda path, _: parsed[path]), \
                patch.object(app, "remember_name"):
            for paths in [[("active", (1, 200)), ("archived", (2, 100))],
                          [("archived", (2, 100)), ("active", (1, 200))]]:
                records, accounts, _, _ = app.codex_history(profiles, [("otra", paths)], [])
                self.assertEqual([item[4] for item in records], [99])
                self.assertEqual(accounts[0]["account"], "propietaria")

    def test_lectura_interrumpida_conserva_copia_y_reintenta_sin_nuevo_mtime(self):
        path = self.directory / "fixture.json"
        path.write_text("{}", encoding="utf-8")
        read = unittest.mock.Mock(side_effect=[["anterior"], None, ["nueva"]])
        read.__name__ = "fixture_read"
        cache = app.FileCache(read)
        self.assertEqual(cache.get(str(path), (1, 2)), ["anterior"])
        self.assertEqual(cache.get(str(path), (2, 2)), ["anterior"])
        self.assertTrue(cache.has_failures())
        self.assertEqual(cache.get(str(path), (2, 2)), ["nueva"])
        self.assertFalse(cache.has_failures())

    def test_proyecto_gemini_cambia_sin_tocar_sesion_y_salta_un_contador_malformado(self):
        root = self.directory / "gemini"
        project = root / "tmp" / "id"
        chats = project / "chats"
        chats.mkdir(parents=True)
        marker = project / ".project_root"
        marker.write_text("carpetaUno", encoding="utf-8")
        (chats / "session-test.json").write_text(json.dumps({"messages": [
            {"id": "ok", "model": "gemini", "timestamp": "2026-01-03T11:00:00Z", "tokens": {"input": 5}},
            {"id": "bad", "timestamp": "2026-01-03T11:00:00Z", "tokens": {"input": {"valor": 8}}},
        ]}), encoding="utf-8")
        cache = app.FileCache(app.parse_gemini_file)
        with patch.multiple(app, gemini_files=cache, _gemini_memo=app.LastResult()), \
                patch.object(app, "gemini_profiles", return_value=[(root, "Gemini CLI")]):
            first = app.gemini_cli_records()
            marker.write_text("carpetaDosDistinta", encoding="utf-8")
            second = app.gemini_cli_records()
        self.assertEqual([(r[4], r[5]) for r in first], [(5, "carpetaUno")])
        self.assertEqual([(r[4], r[5]) for r in second], [(5, "carpetaDosDistinta")])

    def test_gemini_detecta_altas_bajas_y_reutiliza_el_proyecto(self):
        root = self.directory / ".gemini"
        project = root / "tmp" / "proyecto"
        chats = project / "chats"
        chats.mkdir(parents=True)
        marker = project / ".project_root"
        marker.write_text("demo", encoding="utf-8")
        for i in range(5):
            (chats / f"session-{i}.json").write_text('{"messages":[]}', encoding="utf-8")
        (chats / "session-5.json.bak").touch()
        (chats / "otra.json").touch()
        with patch.object(app.os, "lstat", wraps=os.lstat) as probe:
            files = list(app.gemini_session_files(root, "Gemini CLI"))
        self.assertEqual(len(files), 5)
        self.assertEqual(sum(Path(c.args[0]) == marker for c in probe.call_args_list), 1)
        self.assertTrue(all(stamp == app.file_stamp(marker) for _, _, _, stamp in files))
        with patch.object(app, "gemini_profiles", return_value=[(root, "Gemini CLI")]), \
                patch.multiple(app, _gemini_memo=app.LastResult(), _activity={},
                               gemini_files=app.FileCache(app.parse_gemini_file),
                               gemini_activity_files=app.FileCache(app.parse_gemini_activity)):
            self.assertEqual(app.gemini_cli_records(), [])
            new = chats / "session-nueva.jsonl"
            new.write_text(json.dumps({"type": "gemini", "id": "nueva", "timestamp": "2026-01-03T11:00:00Z",
                                       "tokens": {"input": 42}}), encoding="utf-8")
            self.assertEqual([r[4] for r in app.gemini_cli_records()], [42])
            new.unlink()
            self.assertEqual(app.gemini_cli_records(), [])

    def test_base_con_diario_y_referencias_excluidas(self):
        folder = self.directory / "conversations"
        folder.mkdir()
        db = folder / "uno.db"
        db.touch()
        wal = folder / "uno.db-wal"
        wal.write_bytes(b"diario")
        self.assertEqual(list(app.conversation_files(self.directory)), [(str(db), app.file_stamp(db))])
        target = self.directory / "otro"
        target.mkdir()
        (target / "session-1.json").touch()
        project = self.directory / "tmp" / "proyecto"
        project.mkdir(parents=True)
        try:
            (project / "chats").symlink_to(target, target_is_directory=True)
            (folder / "uno.db-shm").symlink_to(wal)
        except OSError:
            self.skipTest("La cuenta no puede crear enlaces simbólicos.")
        self.assertEqual(list(app.conversation_files(self.directory)), [])
        self.assertEqual(list(app.gemini_session_files(self.directory, "Gemini CLI")), [])

    def test_antigravity_separa_proveedores_y_periodos_inciertos(self):
        today = dt.date.today().isoformat()
        known = (today, "gemini", "gemini-test", "", 4, "", None)
        unknown = (None, "gemini", "gemini-test", "", 7, "", None)
        secondary = (today, "openai", "gpt-test", "", 10, "", None)
        records, history = app.antigravity_summary([known, unknown, secondary], [(None, "video", "")])
        self.assertEqual([r[4] for r in records], [4])
        self.assertEqual(history["total"], 11)
        self.assertEqual(history["unknownDateTokens"], 7)
        self.assertEqual(history["excludedOtherFamilies"], {"openai": 10})
        self.assertEqual(history["media"]["video"]["total"], 1)
        self.assertEqual(history["media"]["video"]["days30"], 0)

    def test_procesos_concurrentes_incorporan_todas_las_escrituras(self):
        worker = ("import ai_usage as a\nfor _ in range(10):\n"
                  " assert a.update_state('steps', lambda previous: (previous or 0) + 1)\n")
        env = dict(os.environ, CHOSTOKEN_DATA=str(self.directory))
        processes = [subprocess.Popen([sys.executable, "-B", "-c", worker], env=env,
                                      cwd=Path(app.__file__).parent) for _ in range(2)]
        try:
            self.assertEqual([process.wait(timeout=20) for process in processes], [0, 0])
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        self.assertEqual(app.load_state(), {"steps": 20})

    def test_json_no_escribe_estado_ni_precios(self):
        def current(force=False):
            self.assertTrue(force)
            self.assertTrue(app.save_state("sample", 1))
            self.assertFalse(app.STATE_FILE.exists())
            return {"dataWarnings": []}

        with patch.object(sys, "argv", ["ai_usage.py", "--json"]), \
                patch.object(app, "collect", side_effect=current), \
                patch.object(app, "load_prices"), patch.object(app, "load_disk_cache"), \
                patch.object(app, "refresh_prices_if_old") as prices, \
                patch.object(app, "save_disk_cache") as cache, patch.object(sys, "stdout", io.StringIO()):
            app.main()
            prices.assert_not_called()
            cache.assert_not_called()
        self.assertFalse(app.STATE_FILE.exists())


    def test_cabecera_de_lectura_anterior_en_respuesta_de_uso(self):
        headers = {}
        handler = SimpleNamespace(
            path="/api/usage?bar=1", send_response=lambda status: None,
            send_header=lambda key, value: headers.update({key: value}),
            end_headers=lambda: None, wfile=io.BytesIO(),
        )
        with patch.object(app, "_inflight", None), patch.object(app, "refresh_failed", return_value=True):
            app.Handler.send(handler, 200, b"[]", "application/json")
        self.assertEqual(headers["X-ChosToken-Refresh-Failed"], "1")
        self.assertNotIn("X-ChosToken-Updating", headers)
        self.assertEqual(handler.wfile.getvalue(), b"[]")

    def test_refresco_fallido_conserva_instantanea_y_el_siguiente_restaura_estado(self):
        previous = {"body": b'{"providers":[]}', "bar": b'[]', "at": 1.0}
        with patch.multiple(app, SNAPSHOT=previous, _inflight=None, _forcing=False,
                            _pending_force=False, _last_refresh_failed=False, _stopping=threading.Event()):
            with patch.object(app, "collect", side_effect=[ValueError(), {"providers": [], "ok": True}]), \
                    patch.object(app, "save_disk_cache"), patch.object(sys, "stderr", io.StringIO()):
                self.assertTrue(app.refresh_in_background(force=True).wait(5))
                self.assertEqual(app.SNAPSHOT["body"], b'{"providers":[]}')
                self.assertTrue(app.refresh_failed())
                self.assertTrue(app.refresh_in_background(force=True).wait(5))
                self.assertFalse(app.refresh_failed())
                self.assertTrue(json.loads(app.SNAPSHOT["document"].bytes())["ok"])
