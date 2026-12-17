"""Pruebas locales. Usan datos ficticios y no consultan cuentas ni servicios de IA."""

import datetime as dt
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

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
                             _claude_memo=app.LastResult(),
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

    def test_cache_local_invalida_se_ignora(self):
        cache = app.FileCache(lambda _: "válido")
        app.CACHE_FILE.parent.mkdir()
        source = self.root / "ejemplo.jsonl"
        source.touch()
        stamp = app.file_stamp(source)
        base = {"version": app.CACHE_VERSION, "zone": app._zone}
        for payload in [
            {"caches": ["formato inesperado"]},
            {"caches": {"<lambda>": {str(source): (stamp,)}}},
        ]:
            app.CACHE_FILE.write_bytes(app.pickle.dumps({**base, **payload}))
            app.load_disk_cache()
            self.assertEqual(cache.entries, {})
        data = {"caches": {"<lambda>": {str(source): (stamp, "contadores")}}}
        app.CACHE_FILE.write_bytes(app.pickle.dumps({**base, **data}))
        with patch.object(app, "MAX_PARSED_CACHE", 8):
            app.load_disk_cache()
        self.assertEqual(cache.entries, {})
        app.load_disk_cache()
        self.assertEqual(cache.entries[str(source)], (stamp, "contadores"))

    def test_referencia_de_imagen_se_migra_sin_duplicar(self):
        image_id = "identificador-de-prueba"
        day = "2026-12-12"
        app.save_state("geminiApp", {"image": {image_id: day}})
        with patch.multiple(app, SYSTEM="Darwin", GEMINI_APP_CACHE=self.root, _gemini_images=app.LastResult()), \
                patch.object(app, "gemini_app_images", return_value={image_id: day}):
            _, summary = app.gemini_app_data()
        self.assertEqual(summary["image"]["total"], 1)
        keys = app.load_state()["geminiApp"]["image"]
        self.assertNotIn(image_id, keys)
        self.assertIn(app.gemini_image_reference(image_id), keys)

    def test_nombre_implicito_no_expone_email_ni_id(self):
        mocked_email = "nombre.privado@example.invalid"
        account = "identificador-no-publico"
        name = app.short_name(mocked_email, account)
        self.assertNotIn("nombre", name)
        self.assertNotIn("identificador", name)
        self.assertNotIn("knownAccounts", app.load_state())
        self.assertEqual(name, app.short_name(None, account))
        self.assertEqual(app.claude_account_reference(app.claude_account_reference(account)),
                         app.claude_account_reference(account))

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
        log.write_text(line(1) + line("1"))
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
        self.assertEqual(list(app.parse_claude_file(log)), [("3", None)])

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
            with self.assertRaisesRegex(app.ProfileActionError, "ya existe"):
                app.start_profile("codex", "pro")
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

    def make_request(self, path, headers=None):
        # Handler sin socket ni conexión: todas las dependencias son sintéticas.
        handler = object.__new__(app.Handler)
        handler.server = SimpleNamespace(server_port=8787, capability="c" * 64)
        handler.path = path
        handler.headers = {"Host": "127.0.0.1:8787", **(headers or {})}
        handler.send = Mock()
        return handler

    def test_capacidad_local_y_refresco_asincrono(self):
        gate = threading.Event()
        with patch.object(app, "_inflight", gate), patch.object(app, "refresh_in_background", return_value=gate) as refresh:
            handler = self.make_request("/api/usage", {"X-ChosToken": "c" * 64})
            handler.do_GET()
            self.assertEqual(handler.send.call_args.args[0], 202)
            app.SNAPSHOT.update(body=b"{}", bar=b"[]")
            handler.path += "?bar=1&refresh=1"
            handler.do_GET()
            handler.send.assert_called_with(200, b"[]", "application/json")
            refresh.assert_called_with(True)

    def test_autorizacion_de_rutas_privadas_precede_trabajo(self):
        with patch.object(app, "refresh_in_background") as refresh, patch.object(app, "start_profile") as profile:
            for path in ("/api/ping?keep=1", "/api/currency", "/api/usage", "/api/usage?bar=1"):
                handler = self.make_request(path)
                handler.do_GET()
                self.assertEqual(handler.send.call_args.args[0], 403)
            protected = self.make_request("/api/profiles")
            protected.do_POST()
            self.assertEqual(protected.send.call_args.args[0], 403)
            refresh.assert_not_called()
            profile.assert_not_called()
        allowed = self.make_request("/api/usage", {"X-ChosToken": "c" * 64})
        self.assertTrue(allowed.allowed(private=True))
        for headers in ({"Origin": "https://otro.invalid"}, {"Sec-Fetch-Site": "cross-site"},
                        {"X-ChosToken": "d" * 64}, {"X-ChosToken": "á" * 64}):
            self.assertFalse(self.make_request("/api/usage", {"X-ChosToken": "c" * 64, **headers}).allowed(private=True))

    def test_red_de_cuotas_restringe_destino_y_redirecciones(self):
        request = app.urllib.request.Request(
            "https://chatgpt.com/backend-api/wham/usage", headers={"Authorization": "Bearer ficticio"})
        with patch.object(app._PROVIDER_HTTP, "open") as opener:
            app.open_provider_request(request)
            opener.assert_called_once_with(request, timeout=5)
            with self.assertRaises(ValueError):
                app.open_provider_request(app.urllib.request.Request("https://otro.invalid/"))
            self.assertEqual(opener.call_count, 1)
        self.assertIsNone(app.NoProviderRedirect().redirect_request(request, None, 302, "", {}, "https://otro.invalid/"))

    def test_lectura_local_no_atraviesa_referencias(self):
        base = self.root / "fuente"
        base.mkdir()
        (base / "local.jsonl").touch()
        other = self.root / "otra"
        other.mkdir()
        (other / "externo.jsonl").touch()
        self.assertFalse(app.local_source(other / "externo.jsonl", root=base))
        # Un punto de reanálisis de Windows también es una referencia aunque tenga modo DIR.
        self.assertTrue(app.is_reference(SimpleNamespace(st_mode=app.stat.S_IFDIR, st_file_attributes=0x400)))
        try:
            (base / "enlace").symlink_to(other, target_is_directory=True)
            (base / "enlace.jsonl").symlink_to(other / "externo.jsonl")
        except OSError:
            self.skipTest("El sistema no permite crear enlaces simbólicos en esta cuenta.")
        self.assertFalse(app.local_source(base / "enlace" / "externo.jsonl", root=base))
        self.assertEqual([Path(path).name for path, _ in app.tree_files(base)], ["local.jsonl"])

    def test_perfiles_pendientes_y_windows(self):
        with patch.object(app, "SYSTEM", "Windows"), patch.object(app, "find_profile_cli", return_value=None), \
                patch.object(app.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(app.ProfileActionError, "No se encontró Gemini CLI"):
                app.start_profile("gemini", "trabajo")
            self.assertFalse((self.root / ".chostoken-trabajo").exists())
            popen.assert_not_called()

        # Carpeta creada a medias (sin oauth_creds.json): permite reintentar y descartar.
        incomplete = self.root / ".chostoken-trabajo"
        incomplete.mkdir()
        self.assertEqual(app.configured_profiles(), [])
        self.assertEqual(app.pending_profiles(), [{"provider": "gemini", "alias": "trabajo"}])
        with patch.object(app, "SYSTEM", "Windows"), \
                patch.object(app, "find_profile_cli", return_value=r"C:\npm\gemini.cmd"), \
                patch.object(app.subprocess, "Popen") as popen:
            msg = app.start_profile("gemini", "trabajo")
            self.assertIn("Reintentando", msg)
            self.assertEqual(popen.call_count, 1)

        msg = app.start_profile("gemini", "trabajo", mode="discard")
        self.assertIn("desvinculado", msg)
        self.assertTrue(incomplete.exists())
        self.assertEqual(app.pending_profiles(), [])

        # Un perfil ya autenticado nunca se borra con mode="delete".
        ready = self.root / ".chostoken-bueno" / ".gemini" / "oauth_creds.json"
        ready.parent.mkdir(parents=True)
        ready.write_text(json.dumps({"access_token": "tok"}), encoding="utf-8")
        with self.assertRaisesRegex(app.ProfileActionError, "ya tiene sesión"):
            app.start_profile("gemini", "bueno", mode="delete")
        self.assertTrue(ready.exists())

        # Si falla al abrir la terminal en un perfil recién creado, no deja carpeta vacía.
        with patch.object(app, "SYSTEM", "Windows"), \
                patch.object(app, "find_profile_cli", return_value=r"C:\npm\gemini.cmd"), \
                patch.object(app.subprocess, "Popen", side_effect=OSError("fallo")):
            with self.assertRaises(OSError):
                app.start_profile("gemini", "limpio")
            self.assertFalse((self.root / ".chostoken-limpio").exists())

    def test_rutas_proyecto_y_subprocesos_windows(self):
        today = dt.date.today().isoformat()
        registros = [
            (today, "gemini", "Antigravity", "gemini-pro", 100, "/c:/workspace/MiApp", 0.0),
            (today, "anthropic", "Claude Code", "claude-sonnet", 200, r"C:\workspace\MiApp\\", 0.0),
            (today, "openai", "Codex", "gpt-5", 300, r"c:/workspace/miapp", 0.0),
        ]
        with patch.object(app, "SYSTEM", "Windows"):
            app.project_name.cache_clear()
            summary = app.usage_summary([registros])
            self.assertEqual(len(summary["projects"]), 1)
            self.assertEqual(summary["projects"][0]["tokens"], 600)
            self.assertEqual(summary["projects"][0]["name"].lower(), "miapp")
            kwargs = app.hidden_subprocess_kwargs()
            self.assertEqual(kwargs["stdin"], app.subprocess.DEVNULL)
            if hasattr(app.subprocess, "CREATE_NO_WINDOW"):
                self.assertEqual(kwargs["creationflags"], app.subprocess.CREATE_NO_WINDOW)
            if hasattr(app.subprocess, "STARTUPINFO"):
                self.assertEqual(kwargs["startupinfo"].wShowWindow, 0)

    def test_huella_ambiental_electricidad_y_agua(self):
        wh_in, wd_in, wt_in = app.impact_of("anthropic", "claude-sonnet-4", (1_000_000, 0, 0, 0), 1_000_000)
        wh_out, _, _ = app.impact_of("anthropic", "claude-sonnet-4", (0, 1_000_000, 0, 0), 1_000_000)
        wh_cache, _, _ = app.impact_of("anthropic", "claude-sonnet-4", (0, 0, 1_000_000, 0), 1_000_000)
        self.assertAlmostEqual(wh_out / wh_in, 5.0, places=5)
        self.assertAlmostEqual(wh_cache / wh_in, 0.1, places=5)
        self.assertGreater(wt_in, wd_in)
        self.assertGreater(wd_in, 0)

        wh_lite = app.impact_of("gemini", "gemini-2.5-flash-lite", (1_000_000, 0, 0, 0), 1_000_000)[0]
        wh_pro = app.impact_of("gemini", "gemini-2.5-pro", (1_000_000, 0, 0, 0), 1_000_000)[0]
        self.assertLess(wh_lite, wh_pro)

        today = dt.date.today().isoformat()
        imp = app.impact_of("openai", "gpt-5", (500_000, 500_000, 0, 0), 1_000_000)
        summary = app.usage_summary([[(today, "openai", "Codex", "gpt-5", 1_000_000, "/tmp/demo", 1.0, imp)]])
        self.assertAlmostEqual(summary["impact"]["wh30"], imp[0], places=2)
        self.assertAlmostEqual(summary["impact"]["whToday"], imp[0], places=2)
        self.assertAlmostEqual(summary["impact"]["waterTotalMl30"], imp[2], places=2)
        self.assertEqual(summary["impact"]["byFamily"][0]["family"], "openai")
        self.assertTrue(summary["impact"]["reference"])
        self.assertNotIn("@", json.dumps(summary["impact"]))
        self.assertNotIn("/tmp/demo", json.dumps(summary["projects"]))
        self.assertEqual(summary["projects"][0]["name"], "demo")

    def test_ocultar_tarjetas_y_desvincular_perfil_secundario(self):
        # Perfil secundario configurado + tarjeta recordada en lastTiles.
        main_codex = self.root / ".codex" / "auth.json"
        main_codex.parent.mkdir(parents=True)
        main_codex.write_text(json.dumps({"tokens": {"account_id": "principal"}}), encoding="utf-8")
        sec = self.root / ".codex-extra" / "auth.json"
        sec.parent.mkdir(parents=True)
        sec.write_text(json.dumps({"tokens": {"account_id": "secundaria"}}), encoding="utf-8")
        app.remember_tiles([
            {"name": "Codex · Principal", "status": "ok", "windows": [{"usedPercent": 20}]},
            {"name": "Codex · Extra", "status": "ok", "windows": [{"usedPercent": 80}]},
        ])
        app.flush_tiles()

        # Ocultar tarjeta en Inicio la excluye también de la barra.
        self.assertEqual(app.update_hidden_tiles("hide", "Codex · Extra"), ["Codex · Extra"])
        with patch.object(app, "collect", return_value={
            "providers": [
                {"name": "Codex · Principal", "status": "ok", "windows": [{"usedPercent": 20}]},
                {"name": "Codex · Extra", "status": "ok", "windows": [{"usedPercent": 80}]},
            ],
            "hiddenTiles": ["Codex · Extra"],
        }):
            app.refresh()
            bar = json.loads(app.SNAPSHOT["bar"])
            self.assertEqual([b["name"] for b in bar], ["Codex · Principal"])

        # Restaurar todas deja hiddenTiles vacío.
        self.assertEqual(app.update_hidden_tiles("show_all"), [])

        # Desvincular conserva datos y evita volver a leerlos en la detección automática.
        history = sec.parent / "historial-ficticio.jsonl"
        history.write_bytes(b"registro local")
        msg = app.start_profile("codex", "extra", mode="unlink")
        self.assertIn("desvinculado", msg)
        self.assertEqual(history.read_bytes(), b"registro local")
        self.assertTrue(sec.exists())
        self.assertTrue(main_codex.exists())
        self.assertNotIn(sec.parent, [p["dir"] for p in app.codex_profiles()])
        self.assertNotIn("Codex · Extra", app.load_state().get("lastTiles") or {})
        with patch.object(app, "CODEX_DIR", sec.parent):
            self.assertNotIn(sec.parent, [p["dir"] for p in app.codex_profiles()])
        self.assertIn("vuelto a vincular", app.start_profile("codex", "extra", mode="login"))
        self.assertIn(sec.parent, [p["dir"] for p in app.codex_profiles()])

    def test_no_anuncia_desvinculacion_si_no_se_guarda(self):
        path = self.root / ".codex-reserva"
        path.mkdir()
        with patch.object(app, "update_state", return_value=False), self.assertRaises(app.ProfileActionError):
            app.start_profile("codex", "reserva", mode="remove")
        self.assertTrue(path.is_dir())
        self.assertEqual(app.pending_profiles(), [{"provider": "codex", "alias": "reserva"}])


if __name__ == "__main__":
    unittest.main()
