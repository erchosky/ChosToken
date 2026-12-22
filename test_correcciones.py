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


class CambioDeCuenta(unittest.TestCase):
    """Entrar con otra cuenta en la misma carpeta: la anterior conserva su nombre y el plan que se le puso."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for target, name, value in ((state, "STATE_FILE", root / "estado.json"), (profile, "PROFILE_FILE", root / "perfil.json"),
                                    (state, "_known_names", {}), (state, "ACCOUNT_NAMES", {}), (state, "_email_tags_memo", None)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def restart(self):
        state._known_names.clear()
        state.ACCOUNT_NAMES.clear()

    def plans(self):
        return {name: plan["price"] for name, plan in profile.read_profile()["plans"].items()}

    def test_el_nombre_sobrevive_al_reinicio_sin_guardar_el_correo_ni_la_cuenta(self):
        self.assertEqual(state.short_name("maria@ejemplo.invalid", "uuid-uno"), "Mari")
        self.restart()
        self.assertEqual(state.short_name(None, "uuid-uno"), "Mari")
        saved = state.STATE_FILE.read_text(encoding="utf-8")
        self.assertNotIn("@", saved)
        self.assertNotIn("uuid-uno", saved)

    def test_quien_ya_habia_cambiado_recupera_el_nombre_de_su_ultima_tarjeta(self):
        key = state.tile_key("claude", "uuid-uno")
        state.save_state("lastTiles", {key: {"tile": {"name": "Claude · Mari", "key": key}, "seenAt": 1}})
        self.assertEqual(state.short_name(None, "uuid-uno"), "Mari")
        self.assertTrue(state.short_name(None, "uuid-otro").startswith("cuenta "))

    def test_el_plan_sigue_a_su_cuenta(self):
        plan = {"label": "Max 5x", "price": 100, "currency": "USD"}
        profile.save_profile({"plans": {"Claude Code": plan}})
        state.follow_streams({"claude:uno": "Claude Code"})
        before = state.plans_revision()
        state.follow_streams({"claude:uno": "Claude · Mari", "claude:dos": "Claude · Luis"})
        self.assertEqual(self.plans(), {"Claude · Mari": 100})
        self.assertEqual(state.plans_revision(), before + 1)
        state.follow_streams({"claude:uno": "Claude Code"})  # vuelve a ser la única
        self.assertEqual(self.plans(), {"Claude Code": 100})

    def test_un_plan_guardado_antes_se_enlaza_con_la_cuenta_mas_antigua(self):
        streams = {"claude:uno": "Claude · Mari", "claude:dos": "Claude · Luis"}
        for days, expected in (({"claude:uno": "2026-11-01", "claude:dos": "2026-12-22"}, {"Claude · Mari": 100}),
                               ({"claude:uno": "2026-12-22", "claude:dos": "2026-12-22"}, {"Claude Code": 100})):
            state.save_state("streamNames", {})
            profile.save_profile({"plans": {"Claude Code": {"price": 100}}})
            state.follow_streams(streams, days)
            self.assertEqual(self.plans(), expected)

    def test_codex_en_pausa_no_borra_la_ultima_cuota_de_la_cuenta(self):
        paused = {"name": "Codex · Mari", "key": "codex:uno", "status": "paused", "windows": [], "error": "Usa Codex…"}
        good = {"name": "Codex · Mari", "key": "codex:uno", "status": "ok", "plan": "Plus", "windows": [
            {"label": "weekly", "windowSeconds": 604800, "usedPercent": 40.0, "resetsAt": "2999-01-01T00:00:00Z"}]}
        with patch.multiple(state, _tile_buffer=None, _tile_saved_at=0.0, _tile_dirty=False):
            self.assertEqual(state.remember_tiles([paused])[0]["status"], "paused")  # sin nada anterior, se dice
            state.remember_tiles([good])
            for _ in range(2):
                shown = state.remember_tiles([paused])[0]
                self.assertEqual((shown["windows"][0]["usedPercent"], shown["plan"], shown["offline"]), (40.0, "Plus", True))

    def test_la_cuota_de_una_cuenta_cerrada_se_reinicia_al_pasar_su_hora(self):
        from chostoken import quota
        now = 1_790_000_000
        stamp = lambda seconds: utils.iso(utils.parse_time(now + seconds))
        entry = {"seenAt": now - 9000, "tile": {"name": "Claude · Mari", "status": "ok", "windows": [
            {"label": "5 hours", "windowSeconds": 18000, "usedPercent": 100.0, "resetsAt": stamp(-3600)},
            {"label": "weekly", "windowSeconds": 604800, "usedPercent": 70.0, "resetsAt": stamp(86400)}]}}
        short, weekly = quota.stale_tile(entry, now=now)["windows"]
        self.assertEqual((short["usedPercent"], short["resetsAt"], short["wasReset"]), (0.0, None, True))
        self.assertEqual((weekly["usedPercent"], "wasReset" in weekly), (70.0, False))
        self.assertEqual(entry["tile"]["windows"][0]["usedPercent"], 100.0)  # lo guardado no cambia
        entry["tile"]["windows"][0]["resetsAt"] = stamp(-60)  # recién reiniciada: se espera a la primera lectura
        self.assertEqual(quota.stale_tile(entry, now=now)["windows"][0]["usedPercent"], 100.0)

    def test_dos_cuentas_pueden_intercambiar_el_nombre(self):
        profile.save_profile({"plans": {"Claude · A": {"price": 20}, "Claude · B": {"price": 100}}})
        state.follow_streams({"claude:uno": "Claude · A", "claude:dos": "Claude · B"})
        state.follow_streams({"claude:uno": "Claude · B", "claude:dos": "Claude · A"})
        self.assertEqual(self.plans(), {"Claude · B": 20, "Claude · A": 100})

    def test_renombrar_una_cuenta_sin_historial_no_se_lleva_el_plan_de_otra(self):
        profile.save_profile({"plans": {"Claude Code": {"price": 100}}})
        with patch.object(state, "_alias_accounts", []):
            state.apply_tile_aliases([{"name": "Claude · Ana", "key": "claude:a"}, {"name": "Claude · Luis", "key": "claude:b"}])
            state.set_tile_alias("claude:b", "Personal")
        self.assertEqual(self.plans(), {"Claude Code": 100})

    def test_cada_tarjeta_encuentra_su_historial_aunque_haya_otra_sin_uso(self):
        tiles = [{"name": "Claude · Ana", "key": "claude:a"}, {"name": "Claude · Luis", "key": "claude:b"}]
        self.assertEqual(server._tile_streams(tiles, {"claude:a": "Claude Code"}), {"Claude · Ana": "Claude Code"})
        self.assertEqual(server._tile_streams(tiles[:1], {}), {"Claude · Ana": "Claude Code"})
        self.assertEqual(server._tile_streams(tiles, {}), {})


class HistorialPropio(unittest.TestCase):
    """Lo leído de cada cuenta sigue contando cuando su herramienta borra el registro."""

    def setUp(self):
        from chostoken.providers import claude
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.claude = claude
        self.home = self.root / ".claude"
        for target, values in ((state, {"STATE_FILE": self.root / "datos" / "estado.json", "_known_names": {}, "ACCOUNT_NAMES": {}}),
                               (utils, {"HOME": self.root, "_activity": {}})):
            patcher = patch.multiple(target, **values)
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.root / "datos").mkdir()
        self.owners = {}

    def log(self, name, *messages, opened=(), folder=".claude"):
        """Mensajes (id, segundo, tokens) y cuentas con las que se abre (segundo, cuenta)."""
        rows = [(at, 0, {"type": "bridge-session", "sessionId": name, "ownerAccountUuid": who}) for at, who in opened]
        for uid, at, tokens in messages:
            stamp = utils.iso(utils.parse_time(1_790_000_000 + at))
            rows += [(at, 1, {"type": "user", "timestamp": stamp, "sessionId": name, "cwd": "/x/p", "uuid": "u" + uid,
                              "message": {"content": "secreto"}}),
                     (at, 2, {"type": "assistant", "timestamp": stamp, "sessionId": name, "cwd": "/x/p", "uuid": "a" + uid,
                              "requestId": uid, "message": {"id": uid, "model": "claude-opus-4-5", "content": [
                                  {"type": "tool_use", "id": "t" + uid, "name": "Edit", "input": {"file_path": "/x/p/privado.py"}}],
                                  "usage": {"input_tokens": tokens, "output_tokens": 0}}})]
        path = self.root / folder / "projects/p" / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(row) for *_, row in sorted(rows, key=lambda r: r[:2])) + "\n", encoding="utf-8")
        return path

    def test_el_primer_guardado_no_compite_con_el_arranque(self):
        from chostoken import history
        done = []
        job = {"claude": (str(history.history_file()), lambda: done.append(1) or ({}, set()))}
        with patch.multiple(history, _saved_at=None, _started_at=1000.0, _pending={}), \
                patch.object(history.time, "monotonic") as clock:
            for now, expected in ((1005.0, 0), (1061.0, 1), (1300.0, 1), (1662.0, 2)):
                history._pending.update(job)
                clock.return_value = now
                history.save_pending()
                self.assertEqual(len(done), expected, f"a los {now - 1000:.0f} s")
            history._pending.update(job)
            history.save_pending(force=True)
            self.assertEqual(len(done), 3, "al salir se guarda siempre")

    def read(self, save=True):
        files = [({"dir": self.root / name, "account": "uuid-" + name, "email": None, "label": label},
                  [(str(p), utils.file_stamp(p)) for p in sorted((self.root / name).glob("projects/p/*.jsonl"))])
                 for name, label in ((".claude", ""), (".claude-dos", "dos"))]
        records, accounts = self.claude.claude_records_uncached(files, self.owners)
        if save:
            from chostoken import history
            history.save_pending(force=True)
        self.acts = profile.profile_summary([records], utils._activity["claude"])["streams"]
        return {a["account"]: a["total"] for a in accounts}

    def test_borrar_los_registros_no_cambia_nada(self):
        path = self.log("s1", ("m1", 0, 100), ("m2", 20, 30), ("m3", 4000, 5), opened=[(0, "ana")])
        before = self.read()
        first = self.acts[0]
        self.assertEqual(before, {"ana": 135})
        path.unlink()
        for _ in range(2):  # también después de volver a guardar sin ese registro
            self.assertEqual(self.read(), before)
        after = self.acts[0]
        self.assertEqual([d[:2] for d in after["days"].values()], [d[:2] for d in first["days"].values()])  # tokens y mensajes
        self.assertEqual(after["acts"], first["acts"])
        saved = (self.root / "datos/.historial.db").read_bytes()
        self.assertNotIn(b"privado.py", saved)

    def test_una_respuesta_en_dos_registros_cuenta_una_vez_se_borre_el_que_se_borre(self):
        for gone in (["a"], ["b"], ["a", "b"], ["b", "a"]):
            with self.subTest(gone=gone):
                paths = {"a": self.log("a" + "".join(gone), ("m1", 0, 100), ("m2", 9, 10), opened=[(0, "ana")]),
                         "b": self.log("b" + "".join(gone), ("m1", 0, 100), ("m3", 9, 1), opened=[(0, "ana")])}
                with patch.object(state, "STATE_FILE", self.root / "datos" / ("-".join(gone) + str(len(gone))) / "estado.json"):
                    state.STATE_FILE.parent.mkdir()
                    self.assertEqual(self.read(), {"ana": 111})
                    for name in gone:
                        paths.pop(name).unlink()
                        self.assertEqual(self.read(), {"ana": 111})
                for path in paths.values():
                    path.unlink()

    def test_si_el_registro_vuelve_no_se_duplica(self):
        path = self.log("s1", ("m1", 0, 100), opened=[(0, "ana")])
        self.read()
        text = path.read_text(encoding="utf-8")
        path.unlink()
        self.read()
        path.write_text(text, encoding="utf-8")
        self.assertEqual(self.read(), {"ana": 100})

    def test_desvincular_la_cuenta_oculta_tambien_lo_guardado(self):
        self.log("s1", ("m1", 0, 100), opened=[(0, "ana")])
        path = self.log("s2", ("m2", 0, 50), opened=[(0, "luis")], folder=".claude-dos")
        self.read()
        path.unlink()
        self.assertEqual(self.read(), {"ana": 100, "luis": 50})
        state.save_state("unlinkedProfiles", ["claude/dos"])
        self.assertEqual(self.read(), {"ana": 100})

    def test_un_historial_danado_se_aparta(self):
        self.log("s1", ("m1", 0, 100), opened=[(0, "ana")])
        (self.root / "datos/.historial.db").write_bytes(b"no es una base de datos" * 50)
        self.assertEqual(self.read(), {"ana": 100})
        self.assertTrue((self.root / "datos/.historial.db.danado").exists())
        self.read()
        self.assertTrue((self.root / "datos/.historial.db").read_bytes().startswith(b"SQLite format 3"))

    def test_una_sesion_movida_al_cambiar_de_cuenta_se_reparte(self):
        self.log("s1", ("m1", 0, 100), ("m2", 5000, 7), opened=[(0, "ana")])
        self.log("s2", ("m3", 3000, 1), opened=[(0, "luis")])  # la primera que se abre ya con la nueva
        self.owners = {"s1": "luis", "s2": "luis"}
        self.assertEqual(self.read(), {"ana": 100, "luis": 8})

    def test_sin_otra_sesion_vale_el_momento_en_que_se_ve_movida(self):
        self.log("s1", ("m1", 0, 100), ("m2", 5000, 7), opened=[(0, "ana")])
        files = [({"dir": self.home}, [(str(p), utils.file_stamp(p)) for p in self.home.glob("projects/p/*.jsonl")])]
        for now in (1_790_004_000, 1_790_009_000):  # la segunda lectura no mueve el corte
            with patch.multiple(self.claude, _desktop_last={}, _owner_seen={}):
                spans = self.claude.session_spans(files, {"s1": "luis"}, {}, now)
            self.assertEqual(spans["s1"], [(0, "ana"), (1_790_004_000, "luis")])

    def test_con_chostoken_cerrado_vale_lo_ultimo_que_hizo_la_cuenta_anterior(self):
        self.log("s1", ("m1", 0, 100), ("m2", 5000, 7), opened=[(0, "ana")])
        files = [({"dir": self.home}, [(str(p), utils.file_stamp(p)) for p in self.home.glob("projects/p/*.jsonl")])]
        for seen, cut in (({}, 1_790_003_001), ({"s1": "ana"}, 1_790_009_000)):  # abierto, se ve el cambio al momento
            state.save_state("sessionMoves", {})
            with patch.multiple(self.claude, _desktop_last={"ana": 1_790_003_000}, _owner_seen=dict(seen)):
                spans = self.claude.session_spans(files, {"s1": "luis"}, {}, 1_790_009_000)
            self.assertEqual(spans["s1"][1], (cut, "luis"))

    def test_reanudar_en_la_terminal_con_otra_cuenta(self):
        self.log("s1", ("m1", 0, 100), ("m2", 5000, 7), opened=[(0, "ana"), (4000, "luis")])
        self.assertEqual(self.read(), {"ana": 100, "luis": 7})

    def test_codex_conserva_sus_sesiones_y_da_nombre_a_los_planes(self):
        from chostoken import history
        from chostoken.providers import codex
        path = self.root / "c1.jsonl"
        path.write_text("\n".join(map(json.dumps, [
            {"type": "session_meta", "timestamp": "2026-12-20T10:00:00Z", "payload": {"id": "c1", "creator_account_id": "cx", "cwd": "/x/p"}},
            {"type": "event_msg", "timestamp": "2026-12-20T10:01:00Z", "payload": {"type": "token_count", "info": {
                "total_token_usage": {"input_tokens": 90, "output_tokens": 10, "total_tokens": 100}}}}])) + "\n", encoding="utf-8")
        with patch.multiple(codex, _codex_scores={}, _codex_parts={}):
            before = codex.codex_history([], [(None, [(str(path), utils.file_stamp(path))])], [])
            history.save_pending(force=True)
            after = codex.codex_history([], [], [])
        self.assertEqual([(r[0], r[3], r[4], r[5], r[6]) for r in after[0]], [(r[0], r[3], r[4], r[5], r[6]) for r in before[0]])
        self.assertEqual((after[1][0]["account"], after[1][0]["total"]), ("cx", 100))
        self.assertEqual([codex.plan_name(p) for p in ("plus", "pro", "prolite", "nuevo_plan", None)],
                         ["Plus", "Pro 200", "Pro 100", "Nuevo Plan", None])

    def test_la_tarjeta_de_una_cuenta_con_historial_no_caduca(self):
        tile = {"name": "Claude · Mari", "status": "ok", "windows": [{"label": "weekly", "usedPercent": 1.0}]}
        state.save_state("lastTiles", {key: {"tile": dict(tile, key=key, name=name), "seenAt": 1}
                                       for key, name in (("claude:uno", "Claude · Mari"), ("claude:dos", "Claude · Luis"))})
        state.save_state("streamNames", {"claude:uno": "Claude · Mari"})
        with patch.multiple(state, _tile_buffer=None, _tile_saved_at=0.0, _tile_dirty=False):
            self.assertEqual([t["name"] for t in state.remember_tiles([])], ["Claude · Mari"])


class SubagentesDeCodex(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def session(self, name, headers, totals, source="cli"):
        rows = [{"type": "session_meta", "timestamp": "2026-12-20T10:00:00Z",
                 "payload": {"id": own, "cwd": "/x/p", "source": source if own == name else "cli"}} for own in headers]
        rows += [{"type": "event_msg", "timestamp": f"2026-12-20T10:0{i}:00Z", "payload": {"type": "token_count", "info": {
            "total_token_usage": {"input_tokens": total - 10, "output_tokens": 10, "total_tokens": total}}}}
            for i, total in enumerate(totals, 1)]
        path = self.root / f"{name}.jsonl"
        path.write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")
        return str(path), utils.file_stamp(path)

    def history(self, *files):
        from chostoken.providers import codex
        with patch.object(state, "STATE_FILE", self.root / "estado.json"), patch.dict(utils._activity), \
                patch.multiple(codex, _codex_scores={}, _codex_parts={}):
            rows, _, _, _ = codex.codex_history([], [(None, list(files))], [])
        return sum(row[4] for row in rows), {row[8][1]: row[8][3] for row in rows}

    def test_se_suman_a_la_principal_y_no_la_marcan_como_subagente(self):
        agent = {"subagent": {"thread_spawn": {}}}
        tokens, sessions = self.history(self.session("main", ["main"], [400, 1000]),
                                        self.session("sub1", ["sub1", "main"], [300], agent),
                                        self.session("sub2", ["sub2", "main"], [200], agent))
        self.assertEqual(tokens, 1500)
        self.assertEqual(sorted(sessions.values()), [False, True, True])

    def test_una_bifurcada_no_repite_lo_que_trae_copiado(self):
        tokens, _ = self.history(self.session("main", ["main"], [400, 1000, 1700]),
                                 self.session("fork", ["fork", "main"], [400, 1000, 1200]))
        self.assertEqual(tokens, 1900)  # 1700 de la principal y los 200 nuevos


class AvisosYRefresco(unittest.TestCase):
    def test_avisa_de_cada_reinicio_aunque_la_ventana_vuelva_sin_hora(self):
        from chostoken import notifications
        engine = notifications.NotificationEngine()

        def look(used, reset, now):
            return engine.evaluate([{"name": "Claude", "key": "claude:a", "status": "ok", "windows": [
                {"label": "5 hours", "windowSeconds": 18000, "usedPercent": used, "resetsAt": reset}]}],
                notify_enabled=True, low_percent=20, notify_reset=True, notify_surplus=False, quiet_enabled=False, now=now)

        look(10, None, 1_790_000_000)
        for hour in range(1, 4):
            look(95, f"2026-12-20T{hour * 5:02d}:00:00Z", 1_790_000_000 + hour * 18000)
            alerts = look(0, None, 1_790_000_600 + hour * 18000)
        self.assertEqual([a["type"] for a in alerts], ["low", "reset"] * 3)
        self.assertEqual(len({a["id"] for a in alerts}), 6)

    def test_treinta_segundos_no_reciben_dos_veces_lo_mismo(self):
        for value, limit in (("30", 25.0), ("60", 45.0)):
            with patch.dict(server.SNAPSHOT, compact_values={"refreshInterval": value}):
                self.assertEqual(server.snapshot_max_age(), limit)

    def test_pantalla_compartida_solo_apunta_a_lo_que_existe(self):
        import re
        root = Path(__file__).parent
        css = (root / "web/css/base.css").read_text(encoding="utf-8")
        panel = (root / "dashboard.html").read_text(encoding="utf-8") + "".join(
            path.read_text(encoding="utf-8") for path in (root / "web/js").glob("*.js"))
        rules = " ".join(re.findall(r"html\.share-mode ([^,{]+)", css))
        names = set(re.findall(r"[.#]([\w-]+)", rules))
        self.assertIn("acct-mask", names)
        self.assertEqual({name for name in names if name not in panel}, set())


if __name__ == "__main__":
    unittest.main()
