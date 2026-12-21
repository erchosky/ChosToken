"""Pruebas de las correcciones de la revisión de diciembre de 2026 (1.5)."""
import json
import os
from pathlib import Path
import pickle
import tempfile
import unittest
from unittest.mock import patch

import ai_usage as app
from chostoken import profile, server, state, updater, utils


class Privacidad(unittest.TestCase):
    def test_solo_se_tapa_el_correo(self):
        self.assertEqual(utils.private_text("/Users/ana@empresa.com/proyecto"), "/Users/privado/proyecto")
        self.assertEqual(utils.private_text("ana@localhost"), "privado")
        # Un modelo de Vertex o un paquete con ámbito no son correos: se conservan sin la arroba ASCII.
        self.assertEqual(utils.private_text("claude-opus-4@20250514"), "claude-opus-4\uff2020250514")
        self.assertNotIn("@", utils.private_text("node_modules/@google/gemini-cli"))

    def test_claves_que_quedan_iguales_no_se_mezclan(self):
        out = utils.private_copy({"a@b.com": 1, "c@d.com": 2, "privado": 3})
        self.assertEqual(sorted(out.values()), [1, 2, 3])
        self.assertNotIn("@", json.dumps(out))

    def test_rutas_con_arroba_que_no_es_correo_se_cachean(self):
        entry = ((1.0, 10), [])
        self.assertTrue(utils.cache_entry_valid("/x/node_modules/@scope/a.jsonl", entry, set()))
        self.assertFalse(utils.cache_entry_valid("/Users/ana@empresa.com/a.jsonl", entry, set()))


class Utilidades(unittest.TestCase):
    def test_raiz_de_unidad_en_windows(self):
        with patch.object(utils, "SYSTEM", "Windows"):
            self.assertEqual(utils.normalize_project_path("C:\\"), "C:\\")
            self.assertEqual(utils.normalize_project_path("c:/proyectos/"), "C:\\proyectos")
        self.assertEqual(utils.normalize_project_path("/"), "/")

    def test_oss_solo_como_palabra(self):
        self.assertEqual(utils.family_of("gpt-oss-120b", "x"), "openai")
        self.assertEqual(utils.family_of("oss-20b", "x"), "openai")
        self.assertEqual(utils.family_of("boss-model", "x"), "x")

    def test_escritura_atomica_respeta_enlaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "dotfiles" / "auth.json"
            real.parent.mkdir()
            real.write_text("{}")
            link = Path(tmp) / "auth.json"
            try:
                link.symlink_to(real)
            except OSError as error:
                if os.name == "nt" and getattr(error, "winerror", None) == 1314:
                    self.skipTest("La cuenta de Windows no tiene permiso para crear enlaces simbolicos.")
                raise
            utils.atomic_write(link, lambda f: f.write(b'{"nuevo":1}'))
            self.assertTrue(link.is_symlink())
            self.assertEqual(json.loads(real.read_text()), {"nuevo": 1})

    def test_la_cache_guardada_nunca_supera_el_limite_de_carga(self):
        caches = {"lector": {f"/a/{n}.jsonl": ((float(n), 1), f"{n:04d}" * 500) for n in range(200)}}
        payload = {"version": 1, "zone": "z", "caches": caches}
        with patch.object(utils, "MAX_PARSED_CACHE", 100_000), patch("sys.stderr"):
            blob = utils.cache_blob(payload)
        self.assertLessEqual(len(blob), 100_000)
        kept = pickle.loads(blob)["caches"]["lector"]
        self.assertIn("/a/199.jsonl", kept)  # los más recientes se quedan
        self.assertNotIn("/a/0.jsonl", kept)


class Renovacion(unittest.TestCase):
    def test_con_la_cli_abierta_no_se_gasta_el_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            auth = Path(tmp) / "auth.json"
            auth.write_text(json.dumps({"tokens": {"access_token": "a.e30.b", "refresh_token": "r1"}}))
            with patch.object(app, "official_cli_running", return_value=True), \
                    patch.object(app, "oauth_refresh") as refresh:
                self.assertIsNone(app.renew_codex(auth))
                refresh.assert_not_called()


class Perfil(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.file = Path(temporary.name) / ".perfil.json"
        patcher = patch.object(profile, "PROFILE_FILE", self.file)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_un_plan_roto_no_borra_los_demas(self):
        self.file.write_text(json.dumps({"plans": {
            "Buena": {"price": 20, "currency": "EUR"},
            "Rota": {"price": 99999, "currency": "EUR"},
        }}))
        self.assertEqual(list(profile.read_profile()["plans"]), ["Buena"])
        with self.assertRaises(ValueError):  # al guardar sigue siendo estricto
            profile.clean_plans({"Rota": {"price": 99999}})


class NombresDeCuenta(unittest.TestCase):
    def test_el_nombre_no_cambia_al_llegar_otra_cuenta_parecida(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(state, "STATE_FILE", Path(tmp) / "estado.json"), \
                patch.dict(state.ACCOUNT_NAMES, {}, clear=True):
            state.ACCOUNT_NAMES["a"] = "erchosky@example.com"
            first = state.email_tag("erchosky@example.com")
            state.ACCOUNT_NAMES["b"] = "erchos2@example.com"
            self.assertEqual(state.email_tag("erchosky@example.com"), first)
            self.assertNotEqual(state.email_tag("erchos2@example.com"), first)
            saved = json.loads((Path(tmp) / "estado.json").read_text())["emailTags"]
            self.assertNotIn("@", json.dumps(saved))


class Actualizaciones(unittest.TestCase):
    def test_una_descarga_fallida_conserva_la_preparada(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            staged = data / "actualizacion"
            staged.mkdir()
            (staged / "listo.json").write_text("{}")
            release = {"tag": "v9.9-abcdef0", "version": "9.9",
                       "asset": {"url": "https://github.com/x", "size": 10, "sha256": "0" * 64}}
            with patch.object(utils, "DATA", data), patch.object(updater, "install_kind", return_value="windows"), \
                    patch.object(updater._UPDATE_HTTP, "open", side_effect=OSError):
                updater.download_update(release)
            self.assertTrue((staged / "listo.json").exists())
            self.assertFalse((data / "actualizacion.nueva").exists())


class UnaInstancia(unittest.TestCase):
    def test_segundo_bloqueo_falla_mientras_vive_el_primero(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(utils, "DATA", Path(tmp)):
            first = server.take_instance_lock()
            self.assertIsNotNone(first)
            if os.name != "nt":  # en POSIX flock es por descriptor: un segundo open lo nota
                self.assertIsNone(server.take_instance_lock())
            first.close()
            again = server.take_instance_lock()
            self.assertIsNotNone(again)
            again.close()


class RegresionesAuditoria(unittest.TestCase):
    def test_version_sincronizada_entre_fachada_y_motor(self):
        import re
        src = (utils.HERE / "ai_usage.py").read_text(encoding="utf-8")
        declared = re.search(r'^VERSION = "([^"]+)"', src, re.M).group(1)
        self.assertEqual(utils.VERSION, declared)
        self.assertEqual(app.VERSION, declared)
        self.assertEqual(updater.build_identity()["version"], declared)

    def test_parse_time_acepta_nanosegundos_y_rechaza_booleanos(self):
        self.assertIsNone(utils.parse_time(True))
        self.assertIsNone(utils.parse_time(False))
        for raw in (
            "2026-12-21T10:20:30.5Z",
            "2026-12-21T10:20:30.12z",
            "2026-12-21T10:20:30.12345+02:00",
            "2026-12-21T10:20:30.123456789Z",
        ):
            parsed = utils.parse_time(raw)
            self.assertIsNotNone(parsed, raw)

    def test_official_cli_running_falla_cerrado_y_no_cachea_falso(self):
        from unittest.mock import Mock
        utils._cli_seen.clear()
        with patch.object(utils, "SYSTEM", "Darwin"), \
                patch.object(utils.subprocess, "run", side_effect=OSError("sin pgrep")):
            self.assertTrue(utils.official_cli_running("claude"))
        utils._cli_seen.clear()
        calls = [Mock(returncode=1, stdout=""), Mock(returncode=0, stdout="1234\n")]
        with patch.object(utils, "SYSTEM", "Darwin"), \
                patch.object(utils.subprocess, "run", side_effect=calls):
            self.assertFalse(utils.official_cli_running("claude"))
            self.assertTrue(utils.official_cli_running("claude"))
        utils._cli_seen.clear()
        win_calls = [
            Mock(returncode=0, stdout="INFO: No tasks"),
            Mock(returncode=0, stdout="node.exe  123 Console"),
            Mock(returncode=0, stdout="node.exe C:\\npm\\@anthropic-ai\\claude-code\\cli.js"),
        ]
        with patch.object(utils, "SYSTEM", "Windows"), \
                patch.object(utils.subprocess, "run", side_effect=win_calls):
            self.assertTrue(utils.official_cli_running("claude"))
        utils._cli_seen.clear()

    def test_quota_forecast_uso_plano_sin_reset_no_desborda(self):
        now = 1_770_000_000.0
        samples = [[now - 1000, 55.7], [now - 500, 55.7], [now, 55.7]]
        self.assertIsNone(state.quota_forecast(samples, 55.7, None, now))

    def test_impact_by_family_conserva_familias_anteriores_a_30_dias(self):
        import datetime as dt
        old_day = (dt.date.today() - dt.timedelta(days=45)).isoformat()
        rows = [(old_day, "gemini", "Gemini CLI", "gemini-2.5-pro", 10_000, "/p", 0.05, (1.2, 0.5, 1.0))]
        summary = server.usage_summary((rows,))
        families = [f["family"] for f in summary["impact"]["byFamily"]]
        self.assertIn("gemini", families)
        self.assertIn(old_day, summary["impact"]["byFamily"][0]["byDay"])

    def test_notifications_reset_bucket_agrupa_jitter_en_hora_en_punto(self):
        from chostoken import notifications
        a = notifications._reset_bucket("2026-12-21T17:59:59Z")
        b = notifications._reset_bucket("2026-12-21T18:00:01Z")
        self.assertEqual(a, b)

    def test_parsed_store_reconstruye_si_falta_entries(self):
        import sqlite3
        from chostoken import parsed_store
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            db_path = data / ".cache" / "parsed.pickle"
            db_path.parent.mkdir()
            with sqlite3.connect(db_path) as db:
                db.execute("CREATE TABLE format(id TEXT)")
                db.execute("INSERT INTO format VALUES (?)", (parsed_store.format_id(),))
            db.close()  # «with» no la cierra, y Windows no deja sustituir un archivo abierto
            sample = data / "s.txt"
            sample.write_text("ok")
            cache = utils.FileCache(lambda p: Path(p).read_text())
            try:
                with patch.object(utils, "DATA", data), patch.object(utils, "CACHE_FILE", db_path):
                    cache.get(str(sample))
                    self.assertTrue(parsed_store.save(db_path, set()))
                    cache.entries.clear()
                    parsed_store.read(db_path, set())
                    self.assertEqual(cache.entries[str(sample)][1], "ok")
            finally:
                utils.CACHES.pop("<lambda>", None)

    def test_codex_cache_write_sin_doble_conteo_y_ventanas_invalidas(self):
        from chostoken.providers import codex
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "s.jsonl"
            lines = [
                json.dumps({"type": "turn_context", "payload": {"model": "gpt-5", "cwd": tmp}}),
                json.dumps({
                    "type": "event_msg", "timestamp": "2026-12-21T10:00:00Z",
                    "payload": {
                        "type": "token_count",
                        "info": {"total_token_usage": {
                            "input_tokens": 1000, "cached_input_tokens": 200,
                            "cache_write_input_tokens": 300, "output_tokens": 500, "total_tokens": 1500,
                        }},
                    },
                }),
            ]
            log.write_text("\n".join(lines) + "\n")
            records, _, _, _ = codex.parse_codex_file(str(log))
            breakdown = records[0][6]
            self.assertEqual(breakdown, (500, 500, 200, 300))
            self.assertEqual(sum(breakdown), 1500)
        self.assertEqual(codex.codex_windows({"primary": {"used_percent": None, "window_minutes": 300}}), [])
        self.assertEqual(codex.codex_windows({"primary": {"used_percent": "bad", "window_minutes": "bad"}}), [])

    def test_gemini_eventos_sin_id_no_colisionan_entre_sesiones_ni_duplican_set(self):
        from chostoken.providers import gemini
        with tempfile.TemporaryDirectory() as tmp:
            s1 = Path(tmp) / "session-1.json"
            s2 = Path(tmp) / "session-2.json"
            msg = {"type": "user", "timestamp": "2026-12-21T10:00:00Z", "content": "hola"}
            s1.write_text(json.dumps({"messages": [msg]}))
            s2.write_text(json.dumps({"messages": [msg]}))
            e1 = gemini.parse_gemini_activity(str(s1))
            e2 = gemini.parse_gemini_activity(str(s2))
            self.assertEqual(len(e1), 1)
            self.assertEqual(len(e2), 1)
            self.assertNotEqual(set(e1.keys()), set(e2.keys()))
            jl = Path(tmp) / "session-3.jsonl"
            jl.write_text(
                json.dumps({"$set": {"messages": [msg]}}) + "\n"
                + json.dumps({"$set": {"messages": [msg]}}) + "\n"
            )
            e3 = gemini.parse_gemini_activity(str(jl))
            self.assertEqual(len(e3), 1)

    def test_antigravity_pb_truncado_y_modelo_opaco_excluido(self):
        from chostoken.providers import antigravity
        with self.assertRaises(ValueError):
            antigravity.pb_fields(bytes([(1 << 3) | 1, 0, 1]))
        with self.assertRaises(ValueError):
            antigravity.pb_fields(bytes([(1 << 3) | 5, 0]))

    def test_claude_llavero_hex_y_uuid_real_prevalece(self):
        from unittest.mock import Mock
        from chostoken.providers import claude
        raw_json = '{"claudeAiOauth":{"accessToken":"tok","note":"café"}}'
        hex_secret = raw_json.encode("utf-8").hex()
        calls = [
            Mock(stdout='"acct"<blob>="ana"\n'),
            Mock(stdout=hex_secret + "\n"),
        ]
        with patch.object(claude.subprocess, "run", side_effect=calls):
            acct, secret = claude.keychain_item("Claude Code-credentials", "ana")
        self.assertEqual(acct, "ana")
        self.assertEqual(secret, raw_json)


if __name__ == "__main__":
    unittest.main()
