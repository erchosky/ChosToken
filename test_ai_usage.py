"""Pruebas locales. Usan datos ficticios y no consultan cuentas ni servicios de IA."""

import datetime as dt
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import call, patch

import ai_usage as app


class Rendimiento(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.multiple(app, HERE=self.root, DATA=self.root, HOME=self.root,
                             CODEX_DIR=self.root / ".codex", GEMINI_DIR=self.root / ".gemini",
                             _tile_buffer=None, _tile_dirty=False, _tile_saved_at=0.0, _tails=app.collections.OrderedDict(),
                             _profile_info={}, _claude_cache={}, ACCOUNT_NAMES={}, STATE_FILE=self.root / "estado.json",
                             CACHE_FILE=self.root / "cache" / "prueba.pickle", CACHES={},
                             SNAPSHOT={"body": None, "bar": None, "at": 0.0},
                             _last_cache_write=0.0, _known_names={}, _codex_memo=app.LastResult(),
                             PRICES=dict(app.PRICES), _rate_memo={})
        env.start()
        self.addCleanup(env.stop)

    def test_historial_y_cuotas_independientes(self):
        folder = self.root / "sessions"
        folder.mkdir()
        log = folder / "sesion.jsonl"
        profile = {"account": "cuenta123", "dir": self.root, "email": None, "plan": None}
        stamp = dt.datetime.now(dt.timezone.utc).isoformat()

        def linea(n):
            info = {"total_token_usage": {"total_tokens": n, "input_tokens": n}}
            return json.dumps({"timestamp": stamp, "payload": {"type": "token_count", "info": info}}) + "\n"

        log.write_text(linea(40) + linea(40), encoding="utf-8")
        with patch.object(app, "codex_profiles", return_value=[profile]), \
                patch.object(app, "codex_files", app.FileCache(app.parse_codex_file)), \
                patch.object(app, "codex_history", wraps=app.codex_history) as history:
            first = app.codex_data()
            live = {"cuenta123": [{"usedPercent": 75}]}
            second = app.codex_data(live)
            self.assertEqual(history.call_count, 1)
            self.assertEqual(first[2][0]["total"], 40)
            self.assertEqual(second[1][0]["windows"], live["cuenta123"])
            log.write_text(linea(40) + linea(70), encoding="utf-8")
            self.assertEqual(app.codex_data()[2][0]["total"], 70)
            (self.root / "nombres.json").write_text('{"cuenta123":"Nombre"}', encoding="utf-8")
            self.assertEqual(app.codex_data()[2][0]["name"], "Nombre")
            app.PRICES["version"] += 1
            app.codex_data()
            self.assertEqual(history.call_count, 4)
            log.unlink()
            self.assertEqual(app.codex_data()[0], [])

    def test_wal_y_escritura_aplazada(self):
        db = self.root / "ejemplo.db"
        db.touch()
        diario = self.root / "ejemplo.db-wal"
        cache = app.FileCache(lambda _: diario.stat().st_size)
        diario.touch()
        self.assertEqual(cache.get(str(db)), 0)
        app.save_disk_cache(defer=True)
        initial = app.CACHE_FILE.read_bytes()
        diario.write_bytes(b"datos")
        self.assertEqual(cache.get(str(db)), 5)
        app.save_disk_cache(defer=True)
        self.assertTrue(cache.dirty)
        self.assertEqual(initial, app.CACHE_FILE.read_bytes())
        app.save_disk_cache()
        self.assertFalse(cache.dirty)
        self.assertNotEqual(initial, app.CACHE_FILE.read_bytes())

    def test_estado_en_paralelo(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda i: app.save_state(str(i), i), range(12)))
        self.assertEqual(app.load_state(), {str(i): i for i in range(12)})

    def test_una_lectura_para_varias_ventanas(self):
        gate = threading.Event()
        providers = [{"status": "ok", "name": "Ejemplo", "windows": [{"usedPercent": 2}, {"usedPercent": 74}]},
                     {"status": "paused", "name": "En pausa", "windows": []}]

        def collect(force):
            gate.wait(5)
            return {"providers": providers}

        with patch.object(app, "collect", side_effect=collect) as collect_mock:
            job = app.refresh_in_background()
            try:
                for _ in range(10):
                    self.assertIs(job, app.refresh_in_background(force=True))
            finally:
                gate.set()
            self.assertTrue(job.wait(5))
            self.assertEqual(collect_mock.call_args_list, [call(force=False), call(force=True)])
            self.assertEqual(json.loads(app.SNAPSHOT["bar"]),
                             [{"name": "Ejemplo", "remaining": 26, "offline": False, "stale": False, "cachedAt": None}])
            self.assertEqual(json.loads(app.SNAPSHOT["body"])["providers"], providers)

    def test_cambio_de_dia(self):
        memo = app.LastResult()
        hoy = dt.date.today()
        with patch.object(app.dt, "date") as date:
            date.today.return_value = hoy
            self.assertEqual(memo.get(1, lambda: "primero"), "primero")
            self.assertEqual(memo.get(1, lambda: "segundo"), "primero")
            date.today.return_value = hoy + dt.timedelta(days=1)
            self.assertEqual(memo.get(1, lambda: "segundo"), "segundo")

    def test_precios_y_ampliacion_claude(self):
        app.PRICES["table"] = {"claude": [1, 2, 0.1, 1.25, 2]}
        log = self.root / "ejemplo.jsonl"
        usage = {"cache_creation_input_tokens": 100, "cache_creation": {"ephemeral_1h_input_tokens": 90}}

        def line(identifier):
            return json.dumps({"timestamp": "2026-01-01T10:00:00Z",
                               "message": {"id": identifier, "usage": usage}}) + "\n"
        log.write_text(line(1) * 2)
        parsed = app.parse_claude_file(log)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(app.cost_of("claude", next(iter(parsed.values()))[-1]), 192.5)
        with log.open("a") as out:
            out.write(line(2))
        with patch.object(app.json, "loads", wraps=json.loads) as loads:
            more = app.parse_claude_file(log)
            self.assertEqual(loads.call_count, 1)
        self.assertEqual(len(more), 2)
        self.assertEqual(len(parsed), 1)
        log.write_text(line(3))
        self.assertEqual(list(app.parse_claude_file(log)), [(3, None)])

    def test_codex_delta_y_fragmento(self):
        log = self.root / "ejemplo.jsonl"

        def line(n):
            return json.dumps({"timestamp": "2026-01-01T10:00:00Z", "payload": {
                "type": "token_count", "info": {"total_token_usage": {"total_tokens": n}}}}) + "\n"
        log.write_text(line(18))
        app.parse_codex_file(log)
        with log.open("a") as out:
            out.write(line(32) + line(40)[:15])
        self.assertEqual([x[4] for x in app.parse_codex_file(log)[0]], [18, 14])
        with log.open("a") as out:
            out.write(line(40)[15:])
        self.assertEqual([x[4] for x in app.parse_codex_file(log)[0]], [18, 14, 8])

    def test_racha_y_proyectos(self):
        days = [(dt.date.today() - dt.timedelta(days=i)).isoformat() for i in range(50)]
        registros = [(day, "gemini", "Gemini", "m", 1, ("/a/" if i % 2 else "/b/") + "sitio", 0)
                     for i, day in enumerate(days)]
        summary = app.usage_summary([registros])
        self.assertEqual(summary["streak"], 50)
        self.assertEqual(len(summary["spend"]["days"]), 30)
        self.assertEqual(len(set(p["name"] for p in summary["projects"])), 2)

    def test_estado_ilegible(self):
        app.STATE_FILE.write_bytes(b"{")
        with patch.object(app.sys, "stderr"):
            self.assertFalse(app.save_state("dato", 1))
        self.assertEqual(app.STATE_FILE.read_bytes(), b"{")

    def test_bloqueo_sqlite_transitorio(self):
        path = self.root / "datos.db"
        db = app.sqlite3.connect(path)
        self.addCleanup(db.close)
        for table in ("steps(idx integer primary key, metadata, step_payload)", "gen_metadata(data)",
                      "trajectory_metadata_blob(data)"):
            db.execute("CREATE TABLE " + table)
        db.commit()
        cache = app.FileCache(app.parse_antigravity_db)
        db.execute("BEGIN EXCLUSIVE")
        self.assertIsNone(cache.get(str(path)))
        self.assertNotIn(str(path), cache.entries)
        db.rollback()
        self.assertEqual(cache.get(str(path)), {"tokens": [], "media": []})

    def test_gemini_antiguo_y_eventos_mismo_segundo(self):
        folder = self.root / "Logs"
        folder.mkdir()
        (folder / "test.log").write_text("20261212-123622.233 VideoGeneration: Polling complete\n" * 2)
        app.save_state("geminiApp", {"image": {}, "video": {}})
        with patch.multiple(app, SYSTEM="Darwin", GEMINI_APP_CACHE=self.root, _gemini_images=app.LastResult()):
            for _ in range(2):
                _, summary = app.gemini_app_data()
                self.assertEqual(summary["music"]["total"], 0)
                self.assertEqual(summary["video"]["total"], 2)

    def test_perfiles_aislados(self):
        for provider, (_, prefix, _, config) in app.PROFILE_TYPES.items():
            path = self.root / (prefix + "pro") / config
            path.parent.mkdir(parents=True, exist_ok=True)
            data = {"claude": {"oauthAccount": {"accountUuid": "c1"}},
                    "codex": {"tokens": {"account_id": "c2"}}, "gemini": {"access_token": True}}
            path.write_text(json.dumps(data[provider]))
        self.assertEqual(len(app.configured_profiles()), 3)
        self.assertEqual(app.codex_profiles()[0]["label"], "pro")
        self.assertIn("pro", [p["label"] for p in app.claude_profiles()])
        self.assertEqual(list(app.gemini_profiles())[-1][1], "Gemini CLI · Pro")
        with patch.object(app, "SYSTEM", "Darwin"), patch.object(app.subprocess, "run") as proc:
            for alias in ("../otra", "ejemplo@dominio", "a;salir", "-d", "a" * 25):
                with self.assertRaises(ValueError):
                    app.start_profile("codex", alias)
            self.assertIn("ya existe", app.start_profile("codex", "pro"))
            proc.assert_not_called()
            app.start_profile("codex", "nuevo")
            self.assertEqual(proc.call_count, 1)
            self.assertIn(".codex-nuevo", (self.root / "conectar-codex-nuevo.command").read_text())

    def test_lecturas_antiguas_y_escritura_agrupada(self):
        tile = {"name": "Ejemplo", "status": "ok", "windows": [{"usedPercent": 25}]}
        with patch.object(app, "save_state", wraps=app.save_state) as save:
            app.remember_tiles([tile])
            app.remember_tiles([dict(tile, windows=[{"usedPercent": 35}])])
            self.assertEqual(save.call_count, 1)
            app.flush_tiles()
            self.assertEqual(save.call_count, 2)
        with patch.object(app, "collect", return_value={"providers": app.remember_tiles([])}):
            app.refresh()
            bar = json.loads(app.SNAPSHOT["bar"])[0]
            self.assertTrue(bar["stale"] and bar["offline"])
            self.assertEqual(bar["remaining"], 65)

    def test_perfil_claude_reintenta_fallo(self):
        sessions = [{"account": "a", "expires": None, "token": None}]
        with patch.object(app, "claude_credentials", return_value=sessions), \
                patch.object(app, "claude_profile_info", side_effect=[{}, {"orgType": "claude_free"}]), \
                patch.object(app, "fetch_claude_usage", return_value=([], None)):
            app.claude_limits_uncached([], False)
            self.assertFalse(app._profile_info)
            self.assertEqual(app.claude_limits_uncached([], False)[0]["status"], "paused")

    def test_llavero_sin_uuid(self):
        with patch.object(app, "SYSTEM", "Darwin"), \
                patch.object(app, "keychain_services", return_value=["uno", "dos"]), \
                patch.object(app.subprocess, "run") as run:
            run.return_value.stdout = json.dumps({"claudeAiOauth": {"accessToken": True}})
            sessions = app.claude_credentials([])
            self.assertEqual(len({s["account"] for s in sessions}), 2)

    def test_gemini_proyecto_en_memoria(self):
        path = self.root / "cuenta.json"
        path.write_text(json.dumps({"access_token": True, "expiry_date": 9e12}))
        quota = (200, {"buckets": [{"modelId": "flash", "remainingFraction": 0.3}]})
        cache = {}
        with patch.object(app, "google_post", side_effect=[(200, {"cloudaicompanionProject": "local"}),
                                                          quota, quota]) as post:
            for _ in range(2):
                app.gemini_cli_limits_uncached(None, path, cache, "Prueba")
            self.assertEqual(post.call_count, 3)

    def test_servidor_sin_esperas_y_sin_refresco_externo(self):
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/api/usage"
        gate = threading.Event()
        with patch.object(app, "_inflight", gate), patch.object(app, "refresh_in_background", return_value=gate) as refresh:
            for headers in ({}, {"Origin": "https://otro.invalid", "X-ChosToken": "1"}):
                with self.assertRaises(app.urllib.error.HTTPError) as response:
                    app.urllib.request.urlopen(app.urllib.request.Request(url + "?refresh=1", headers=headers))
                self.assertEqual(response.exception.code, 403)
                response.exception.close()
            refresh.assert_not_called()
            with app.urllib.request.urlopen(url) as res:
                self.assertEqual(res.status, 202)
            app.SNAPSHOT.update(body=b"{}", bar=b"[]")
            request = app.urllib.request.Request(url + "?bar=1&refresh=1", headers={"X-ChosToken": "1"})
            with app.urllib.request.urlopen(request, timeout=1) as res:
                self.assertEqual(res.read(), b"[]")
            refresh.assert_called_with(True)


if __name__ == "__main__":
    unittest.main()
