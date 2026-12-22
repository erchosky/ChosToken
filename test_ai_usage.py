"""Pruebas locales. Usan datos ficticios y no consultan cuentas ni servicios de IA."""

import datetime as dt
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call, patch

import ai_usage as app



# La renovación se cede a la CLI oficial si está abierta: en las pruebas, nunca lo está.
_cli = patch.object(app, "official_cli_running", return_value=False)


def setUpModule():
    _cli.start()


def tearDownModule():  # con addModuleCleanup no bastaba: Python 3.9.6 solo lo ejecuta si existe esta función
    _cli.stop()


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
                             PRICES=dict(app.PRICES), _rate_memo={}, _timeline=None, _renewals={}, _quota_history={}, _quota_saved_at=0.0,
                             _claude_memo=app.LastResult())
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

    def test_nombre_implicito_solo_primeras_letras(self):
        mocked_email = "nombre.privado@example.invalid"
        account = "identificador-no-publico"
        name = app.short_name(mocked_email, account)
        self.assertEqual(name, "Nomb")  # solo las 4 primeras letras, sin dominio ni id
        self.assertNotIn("@", name)
        self.assertNotIn("identificador", name)
        self.assertNotIn("knownAccounts", app.load_state())
        self.assertEqual(name, app.short_name(None, account))
        self.assertEqual(app.claude_account_reference(app.claude_account_reference(account)),
                         app.claude_account_reference(account))

    def test_email_tag_distingue_correos_parecidos(self):
        with patch.dict(app.ACCOUNT_NAMES, {"a": "anaperez@example.invalid"}, clear=True):
            self.assertEqual(app.email_tag("ana.otra@example.invalid"), "Anao")
        # Mismas 6 primeras letras: se distinguen con un sufijo corto y estable, nunca con el correo.
        with patch.dict(app.ACCOUNT_NAMES, {"a": "carlosmartin@example.invalid",
                                            "b": "carlosmateo@example.invalid"}, clear=True):
            first = app.email_tag("carlosmartin@example.invalid")
            second = app.email_tag("carlosmateo@example.invalid")
            self.assertNotEqual(first, second)
            self.assertRegex(first, r"^Carlos [0-9a-f]{3}$")
            self.assertEqual(first, app.email_tag("CarlosMartin@example.invalid"))
            self.assertNotIn("example", first + second)
        # «jo» es prefijo de «jorge», pero sus nombres ya son distintos: sin sufijo.
        with patch.dict(app.ACCOUNT_NAMES, {"a": "jorge@example.invalid"}, clear=True):
            self.assertEqual(app.email_tag("jo@example.invalid"), "Jo")
        with patch.dict(app.ACCOUNT_NAMES, {}, clear=True):
            self.assertEqual(app.email_tag("marcosraw@example.invalid"), "Marc")
            self.assertEqual(app.email_tag("jo@example.invalid"), "Jo")
            self.assertEqual(app.email_tag("Íñigo@example.invalid"), "Inig")
            self.assertIsNone(app.email_tag("@example.invalid"))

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
            self.assertEqual(json.loads(app.SNAPSHOT["document"].bytes())["providers"], providers)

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
        self.assertEqual(app.cost_of("claude", next(iter(parsed.values()))[6]), 192.5)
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
        # El gráfico recibe todo el historial diario (7, 30, 90 días o todo); los totales siguen siendo de 30.
        self.assertEqual(len(summary["spend"]["days"]), 50)
        self.assertEqual(len(set(p["name"] for p in summary["projects"])), 2)

    def test_proyectos_por_herramienta_incluyen_los_que_quedan_fuera_del_top_general(self):
        day = dt.date.today().isoformat()
        registros = [(day, "anthropic", "Claude · Trabajo", "m", 100, str(self.root / f"claude-{i}"), 0)
                     for i in range(13)]
        shared = str(self.root / "compartido")
        registros.extend([
            (day, "openai", "Codex · Personal", "m", 30, shared, 0),
            (day, "gemini", "Antigravity", "m", 20, shared, 0),
            (day, "openai", "Codex", "m", 10, str(self.root / "codex"), 0),
        ])

        summary = app.usage_summary([registros])
        filtered = summary["projectsByTool"]
        self.assertEqual(summary["projects"], filtered["claude"])
        self.assertEqual(len(filtered["claude"]), 12)
        self.assertEqual([p["name"] for p in filtered["codex"]], ["compartido", "codex"])
        self.assertEqual(filtered["antigravity"], [filtered["codex"][0]])
        self.assertEqual(filtered["codex"][0]["tokens"], 50)

    def test_proyectos_por_herramienta_se_ordenan_por_esa_herramienta(self):
        # Un proyecto con mucho Codex y poco Claude no quita sitio en la lista de Claude a uno solo de Claude.
        day = dt.date.today().isoformat()
        registros = []
        for i in range(12):
            folder = str(self.root / f"mixto-{i}")
            registros += [(day, "openai", "Codex", "m", 5_000, folder, 0),
                          (day, "anthropic", "Claude", "m", 1, folder, 0)]
        registros.append((day, "anthropic", "Claude", "m", 900, str(self.root / "solo-claude"), 0))
        claude = app.usage_summary([registros])["projectsByTool"]["claude"]
        self.assertEqual(len(claude), 12)
        self.assertEqual(claude[0]["name"], "solo-claude")

    def test_estado_ilegible(self):
        # El original dañado se conserva aparte, intacto, y los guardados vuelven a funcionar
        # (antes ninguno volvía a guardarse mientras el archivo siguiera ilegible).
        app.STATE_FILE.write_bytes(b"{")
        with patch("sys.stderr"):
            self.assertTrue(app.save_state("dato", 1))
        self.assertEqual(app.STATE_FILE.with_name(app.STATE_FILE.name + ".danado").read_bytes(), b"{")
        self.assertEqual(app.load_state().get("dato"), 1)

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

    def test_perfil_claude_consulta_su_endpoint(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(
            {"account": {"uuid": "u", "email": "a@b.c"}, "organization": {"organization_type": "claude_pro"}}).encode()
        with patch.object(app, "open_provider_request", return_value=response) as call:
            info = app.claude_profile_info("t")
        self.assertEqual(call.call_args[0][0].full_url, "https://api.anthropic.com/api/oauth/profile")
        self.assertEqual(info["orgType"], "claude_pro")

    def test_cuenta_que_pasa_a_pro_deja_de_ser_gratis(self):
        app.save_state("freeAccounts", [app.claude_account_reference("a")])
        sessions = [{"account": "a", "expires": None, "token": "t", "plan": "pro"}]
        with patch.object(app, "claude_credentials", return_value=sessions), \
                patch.object(app, "claude_profile_info", return_value={}), \
                patch.object(app, "fetch_claude_usage", return_value=([], None)):
            tile = app.claude_limits_uncached([], False)[0]
        self.assertEqual(tile["status"], "ok")
        self.assertEqual(tile["plan"], "Pro")
        self.assertEqual(app.load_state().get("freeAccounts"), [])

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

    def test_instantanea_repetida_sin_cuerpo_y_barra_independiente(self):
        date = "2026-03-05T12:00:00Z"
        with patch.object(app, "collect", return_value={"refreshedAt": date, "providers": []}):
            app.refresh()
        headers = {"X-ChosToken": "c" * 64, "X-ChosToken-Since": date}
        for path, expected, body in (
                ("/api/usage", 204, b""),
                ("/api/usage?bar=1&wait=1", 200, b"[]")):
            handler = self.make_request(path, headers)
            handler.do_GET()
            handler.send.assert_called_once_with(expected, body, "application/json")
        for since in ("", "2026-03-05T11:59:59Z"):
            handler = self.make_request("/api/usage", {**headers, "X-ChosToken-Since": since})
            handler.do_GET()
            handler.send.assert_called_once_with(200, app.SNAPSHOT["document"].bytes(), "application/json")
        handler = self.make_request("/api/usage", {"X-ChosToken-Since": date})
        handler.do_GET()
        self.assertEqual(handler.send.call_args.args[0], 403)

    def test_barra_espera_la_lectura_en_curso_sin_duplicarla(self):
        handler = self.make_request("/api/usage?bar=1&wait=1", {"X-ChosToken": "c" * 64})
        gate = Mock()
        gate.wait.return_value = False
        app.SNAPSHOT.update(at=app.time.monotonic(), body=b"{}", bar=b"[]")
        with patch.object(app, "_inflight", gate), patch.object(app, "refresh_in_background") as refresh:
            handler.do_GET()
            gate.wait.assert_called_once_with(timeout=3)
            self.assertEqual(handler.send.call_args.args[0], 202)
            refresh.assert_not_called()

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
                patch.object(app.subprocess, "CREATE_NEW_CONSOLE", 0x10, create=True), \
                patch.object(app.subprocess, "Popen") as popen:
            msg = app.start_profile("gemini", "trabajo")
            self.assertIn("Reintentando", msg)
            self.assertEqual(popen.call_count, 1)

        msg = app.start_profile("gemini", "trabajo", mode="discard")
        self.assertIn("desvinculada", msg)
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
                patch.object(app.subprocess, "CREATE_NEW_CONSOLE", 0x10, create=True), \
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
        self.assertIn("desvinculada", msg)
        self.assertEqual(history.read_bytes(), b"registro local")
        self.assertTrue(sec.exists())
        self.assertTrue(main_codex.exists())
        self.assertNotIn(sec.parent, [p["dir"] for p in app.codex_profiles()])
        self.assertNotIn("Codex · Extra", app.load_state().get("lastTiles") or {})
        with patch.object(app, "CODEX_DIR", sec.parent):
            self.assertNotIn(sec.parent, [p["dir"] for p in app.codex_profiles()])
        self.assertIn("vuelta a vincular", app.start_profile("codex", "extra", mode="login"))
        self.assertIn(sec.parent, [p["dir"] for p in app.codex_profiles()])

    def test_no_anuncia_desvinculacion_si_no_se_guarda(self):
        path = self.root / ".codex-reserva"
        path.mkdir()
        with patch.object(app, "update_state", return_value=False), self.assertRaises(app.ProfileActionError):
            app.start_profile("codex", "reserva", mode="remove")
        self.assertTrue(path.is_dir())
        self.assertEqual(app.pending_profiles(), [{"provider": "codex", "alias": "reserva"}])


class Auditoria(unittest.TestCase):
    """Fallos corregidos en la auditoría del 15 de diciembre de 2026."""

    setUp = Rendimiento.setUp

    def test_error_http_con_texto_no_borra_la_cuenta(self):
        import io
        for code, body in ((500, b'{"error": "texto"}'), (502, b"<html>")):
            error = app.urllib.error.HTTPError("https://x", code, "error", {}, io.BytesIO(body))
            self.addCleanup(error.close)
            with patch.object(app, "open_provider_request", side_effect=error):
                self.assertEqual(app.fetch_claude_usage("t"), (None, f"HTTP {code}"))

    def test_token_caducado_conserva_el_nombre(self):
        (app.DATA / "nombres.json").write_text(json.dumps({"cuenta-1": "ana"}))
        app._profile_info[("cuenta-1", b"viejo")] = (1.0, {"uuid": "cuenta-1", "email": "ana@example.com"})
        sessions = [{"account": "cuenta-1", "expires": 1000, "token": "nuevo", "plan": "pro"}]
        with patch.object(app, "claude_credentials", return_value=sessions), \
                patch.object(app, "claude_profile_info") as info:
            tile = app.claude_limits_uncached([], False)[0]
        info.assert_not_called()
        self.assertEqual(tile["name"], "Claude · ana")
        self.assertIn("caducada", tile["error"])

    def test_gemini_tool_es_entrada(self):
        path = self.root / ".gemini" / "tmp" / "p" / "chats" / "session-1.json"
        path.parent.mkdir(parents=True)
        stamp = dt.datetime.now(dt.timezone.utc).isoformat()
        path.write_text(json.dumps({"messages": [{"id": "m", "timestamp": stamp, "model": "gemini-x", "tokens": {
            "input": 100, "cached": 40, "output": 10, "thoughts": 5, "tool": 7, "total": 122}}]}))
        record = next(iter(app.parse_gemini_file(str(path)).values()))
        self.assertEqual(record[4], 122)
        self.assertEqual(record[6], (67, 15, 40, 0))

    def test_sin_tabla_de_precios_no_invalida_cachés(self):
        with patch.object(app, "HERE", self.root / "vacio"):
            app.load_prices()
            version = app.PRICES["version"]
            app.load_prices()
            self.assertEqual(app.PRICES["version"], version)
            self.assertTrue(app.PRICES["loaded"])

    def test_resumen_agrupado_con_y_sin_precio(self):
        today = dt.date.today().isoformat()
        rows = [(today, "openai", "Codex", "m", 10, "/p", 0.5, (1.0, 0.1, 2.0)),
                (today, "openai", "Codex", "m", 5, "/p", None, (1.0, 0.1, 2.0)),
                (today, "openai", "Codex", "m", 3, "/p", 0.25, (1.0, 0.1, 2.0))]
        summary = app.usage_summary((rows,))
        self.assertEqual(summary["cost"]["unpricedTokens"], 5)
        self.assertAlmostEqual(summary["cost"]["today"], 0.75)
        self.assertTrue(summary["models"][0]["unpriced"])
        self.assertEqual(summary["models"][0]["tokens"], 18)
        self.assertAlmostEqual(summary["impact"]["whToday"], 3.0)
        self.assertEqual(summary["projects"][0]["tokens"], 18)

    def test_agy_lento_no_pide_iniciar_sesion(self):
        (self.root / ".gemini" / "antigravity").mkdir(parents=True)
        app.save_state("agyHasUsage", {})
        with patch.object(app, "ANTIGRAVITY_DIRS", [self.root / ".gemini" / "antigravity"]), \
                patch.object(app, "find_agy", return_value=str(self.root / "agy")), \
                patch.object(app.os.path, "getmtime", return_value=1.0), \
                patch.object(app.subprocess, "run") as run:
            run.return_value.returncode, run.return_value.stdout, run.return_value.stderr = 0, "Usage: agy usage", ""
            run.side_effect = [run.return_value, app.subprocess.TimeoutExpired("agy", 5)]
            tile = app.antigravity_limits_uncached()[0]
        self.assertIn("no responde", tile["error"])

    def test_agy_windows_solo_resuelve_el_ejecutable_en_segundo_plano(self):
        wrapper = self.root / "agy.cmd"
        wrapper.touch()
        binary = self.root / "AGY.EXE"
        binary.touch()
        with patch.object(app, "SYSTEM", "Windows"), \
                patch.dict(app.os.environ, {"LOCALAPPDATA": str(self.root / "local")}), \
                patch.object(app.shutil, "which", return_value=str(wrapper)) as which:
            self.assertIsNone(app.find_agy())
            which.assert_called_once_with("agy.exe")
            which.return_value = str(binary)
            self.assertEqual(app.find_agy(), str(binary))


def pb(number, value):
    """Codificador mínimo de protobuf para las pruebas (enteros y bytes)."""
    def varint(n):
        out = b""
        while True:
            byte, n = n & 0x7F, n >> 7
            out += bytes([byte | (0x80 if n else 0)])
            if not n:
                return out
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    value = value.encode() if isinstance(value, str) else value
    return varint(number << 3 | 2) + varint(len(value)) + value


class Incoherencias(unittest.TestCase):
    """Incoherencias corregidas tras la auditoría del 15 de diciembre de 2026."""

    setUp = Rendimiento.setUp

    def test_antigravity_sin_hora_hereda_la_anterior(self):
        path = self.root / "conversacion.db"
        db = app.sqlite3.connect(path)
        self.addCleanup(db.close)
        for table in ("steps(idx integer primary key, metadata, step_payload)", "gen_metadata(data)",
                      "trajectory_metadata_blob(data)"):
            db.execute("CREATE TABLE " + table)
        old = int((dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=10)).timestamp())
        db.execute("INSERT INTO steps VALUES (1, ?, '')", (pb(1, pb(1, old)),))
        db.execute("INSERT INTO steps VALUES (2, NULL, '')")
        for step, model in ((1, "gemini-alfa"), (2, "gemini-beta"), (None, "claude-c")):
            inner = pb(4, pb(2, 100) + pb(3, 10)) + pb(19, model)
            if step:
                inner += pb(20, pb(1, "last_step_index") + pb(2, str(step)))
            db.execute("INSERT INTO gen_metadata VALUES (?)", (pb(1, inner),))
        db.commit()
        records = app.parse_antigravity_db(str(path))["tokens"]
        expected = app.local_day(dt.datetime.fromtimestamp(old, dt.timezone.utc))
        self.assertEqual([r[0] for r in records], [expected] * 3)
        # Solo modelos de Google: Claude dentro de Antigravity no se cuenta.
        summary = app.antigravity_summary(records, [])[1]
        self.assertEqual([m["name"] for m in summary["models"]], ["Gemini Alfa", "Gemini Beta"])

    def test_renombrar_cuenta_no_deja_tarjeta_fantasma(self):
        window = [{"usedPercent": 10}]
        # Tarjeta guardada por una versión anterior: por nombre y sin clave.
        app.save_state("lastTiles", {"Codex · Viejo": {"tile": {"name": "Codex · Viejo", "status": "ok",
                                                                 "windows": window}, "seenAt": app.time.time()}})
        out = app.remember_tiles([{"name": "Codex · Viejo", "key": "codex:1", "status": "ok", "windows": window}])
        self.assertEqual([t["name"] for t in out], ["Codex · Viejo"])
        # Se renombra en nombres.json y además falla la consulta: una sola tarjeta, con el nombre nuevo.
        out = app.remember_tiles([{"name": "Codex · Nuevo", "key": "codex:1", "status": "error", "error": "x"}])
        self.assertEqual([(t["name"], t.get("stale")) for t in out], [("Codex · Nuevo", True)])
        app.flush_tiles()
        self.assertEqual(list(app.load_state()["lastTiles"]), ["codex:1"])
        # Borrar el perfil busca por nombre visible, no por la clave.
        app.forget_profile_tiles("codex", "viejo")
        self.assertEqual(app.load_state()["lastTiles"], {})

    def test_gemini_sin_cuotas_no_pide_sesion(self):
        path = self.root / "cuenta.json"
        path.write_text(json.dumps({"access_token": True, "expiry_date": 9e12}))
        cache = {"project": "p", "projectAt": app.time.monotonic()}
        with patch.object(app, "google_post", return_value=(200, {"buckets": []})):
            tile = app.gemini_cli_limits_uncached(None, path, cache, "Gemini CLI")[0]
        self.assertEqual(tile["status"], "paused")
        self.assertEqual(cache["project"], "p")

    def test_gemini_sin_licencia_no_pide_sesion_ni_tira_la_cache(self):
        path = self.root / "cuenta.json"
        path.write_text(json.dumps({"access_token": True, "expiry_date": 9e12}))
        cache = {"project": "p", "projectAt": app.time.monotonic()}
        denied = {"error": {"code": 403, "status": "PERMISSION_DENIED", "details": [
            {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "SUBSCRIPTION_REQUIRED"}]}}
        with patch.object(app, "google_post", return_value=(403, denied)):
            tile = app.gemini_cli_limits_uncached(None, path, cache, "Gemini CLI")[0]
        self.assertEqual(tile["status"], "paused")
        self.assertIn("licencia", tile["error"])
        self.assertEqual(cache["project"], "p")
        # Un 403 sin ese motivo sigue siendo una sesión que no vale.
        with patch.object(app, "google_post", return_value=(403, {"error": {"code": 403}})):
            tile = app.gemini_cli_limits_uncached(None, path, cache, "Gemini CLI")[0]
        self.assertEqual(tile["status"], "error")
        self.assertNotIn("project", cache)

    def test_gemini_consultas_simultaneas_no_renuevan_dos_veces(self):
        import threading
        from chostoken.providers import gemini as gemini_mod
        root = self.root / "gemini-perfil"
        root.mkdir()
        calls, gate = [], threading.Event()

        def slow(package, creds, cache, name):
            calls.append(name)
            gate.wait(2)
            return [{"name": name, "status": "ok", "windows": []}]

        with patch.object(gemini_mod, "gemini_cli_installed", return_value=None), \
                patch.object(gemini_mod, "gemini_profiles", return_value=[(root, "Gemini CLI")]), \
                patch.object(gemini_mod, "gemini_cli_limits_uncached", side_effect=slow), \
                patch.dict(gemini_mod._gemini_caches, clear=True):
            results = []
            threads = [threading.Thread(target=lambda: results.append(gemini_mod.gemini_cli_limits(True)))
                       for _ in range(2)]
            for thread in threads:
                thread.start()
            app.time.sleep(0.2)
            gate.set()
            for thread in threads:
                thread.join(5)
        self.assertEqual(len(calls), 1)
        self.assertEqual([r[0]["status"] for r in results], ["ok", "ok"])

    def test_codex_solo_imagenes(self):
        image = self.root / "generated_images" / "sesion" / "a.png"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"png")
        profile = {"account": "cuenta-img", "dir": self.root, "email": None, "plan": "plus", "label": ""}
        stamp = app.file_stamp(image)
        accounts = app.codex_history([profile], [], [("cuenta-img", self.root / "generated_images",
                                                           str(image), stamp)])[1]
        self.assertEqual([(a["total"], a["images"]["total"]) for a in accounts], [(0, 1)])

    def test_dos_cuentas_en_la_misma_carpeta(self):
        log = self.root / ".claude" / "projects" / "p" / "s.jsonl"
        log.parent.mkdir(parents=True)

        def linea(n, moment):
            return json.dumps({"timestamp": moment.isoformat(), "requestId": str(n), "message": {
                "id": str(n), "model": "claude-x", "usage": {"input_tokens": 10, "output_tokens": 1}}}) + "\n"

        now = dt.datetime.now(dt.timezone.utc)
        profile = {"dir": self.root / ".claude", "config": self.root / ".claude.json", "account": "cuenta-a",
                   "email": None, "label": "", "cache": {}}
        with patch.object(app, "desktop_sessions", return_value={}), \
                patch.object(app, "claude_files", app.FileCache(app.parse_claude_file)), \
                patch.object(app.time, "time", return_value=(now - dt.timedelta(hours=2)).timestamp()):
            log.write_text(linea(1, now - dt.timedelta(hours=3)), encoding="utf-8")
            app.claude_records([profile])
        with patch.object(app, "desktop_sessions", return_value={}), \
                patch.object(app, "claude_files", app.FileCache(app.parse_claude_file)):
            # Se cierra sesión y se entra con otra cuenta Pro en la misma carpeta.
            log.write_text(linea(1, now - dt.timedelta(hours=3)) + linea(2, now + dt.timedelta(minutes=1)), encoding="utf-8")
            (app.DATA / "nombres.json").write_text(json.dumps({"cuenta-a": "Ana", "cuenta-b": "Bea"}))
            app._known_names.clear()
            accounts = app.claude_records([dict(profile, account="cuenta-b")])[1]
        self.assertEqual(sorted((a["name"], a["total"]) for a in accounts), [("Ana", 11), ("Bea", 11)])
        self.assertNotIn("@", json.dumps(app.load_state()["claudeTimeline"]))

    def test_renovar_claude_y_guardar_en_su_sitio(self):
        file = self.root / ".credentials.json"
        old = {"claudeAiOauth": {"accessToken": "viejo", "refreshToken": "r1", "expiresAt": 1000,
                                 "subscriptionType": "pro"}, "mcpOAuth": {"x": 1}}
        file.write_text(json.dumps(old))
        session = {"token": "viejo", "expires": 1000, "refresh": "r1", "store": ("file", str(file))}
        reply = (200, {"access_token": "nuevo", "refresh_token": "r2", "expires_in": 28800})
        with patch.object(app, "oauth_refresh", return_value=reply) as call:
            self.assertTrue(app.renew_claude(session))
        self.assertEqual(call.call_args[0][1]["client_id"], app.CLAUDE_OAUTH[1])
        saved = json.loads(file.read_text())
        self.assertEqual((saved["claudeAiOauth"]["accessToken"], saved["claudeAiOauth"]["refreshToken"]), ("nuevo", "r2"))
        self.assertEqual(saved["mcpOAuth"], {"x": 1})  # lo demás no se toca
        self.assertEqual(saved["claudeAiOauth"]["subscriptionType"], "pro")
        self.assertGreater(session["expires"] / 1000, app.time.time() + 3600)
        if app.SYSTEM != "Windows":
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        # Ya vigente (la renovó Claude Code o nosotros): no se vuelve a pedir.
        with patch.object(app, "oauth_refresh") as call:
            self.assertTrue(app.renew_claude(dict(session, token="viejo")))
            call.assert_not_called()

    def test_renovacion_rechazada_no_insiste(self):
        file = self.root / ".credentials.json"
        file.write_text(json.dumps({"claudeAiOauth": {"accessToken": "a", "refreshToken": "r", "expiresAt": 1}}))
        session = {"token": "a", "expires": 1, "refresh": "r", "store": ("file", str(file))}
        with patch.object(app, "oauth_refresh", return_value=(400, {})) as call:
            self.assertFalse(app.renew_claude(session))
            app._renewals["claude:file:" + str(file)] = (-10_000.0, app._renewals["claude:file:" + str(file)][1])
            self.assertFalse(app.renew_claude(session))
        self.assertEqual(call.call_count, 1)
        self.assertNotIn('"r"', json.dumps(app._renewals))  # solo una huella, nunca el secreto

    def test_cli_renueva_a_la_vez_no_se_pisa(self):
        file = self.root / ".credentials.json"
        file.write_text(json.dumps({"claudeAiOauth": {"accessToken": "a", "refreshToken": "r1", "expiresAt": 1}}))
        session = {"token": "a", "expires": 1, "refresh": "r1", "store": ("file", str(file))}

        def cli_renueva(*_):
            file.write_text(json.dumps({"claudeAiOauth": {"accessToken": "cli", "refreshToken": "r9", "expiresAt": 1}}))
            return 200, {"access_token": "nuestro", "refresh_token": "r2", "expires_in": 100}

        with patch.object(app, "oauth_refresh", side_effect=cli_renueva):
            self.assertTrue(app.renew_claude(session))
        self.assertEqual(json.loads(file.read_text())["claudeAiOauth"]["refreshToken"], "r9")

    def test_renovar_codex(self):
        import base64

        def jwt(exp):
            body = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
            return "x." + body + ".y"

        auth = self.root / "auth.json"
        auth.write_text(json.dumps({"auth_mode": "chatgpt", "tokens": {
            "access_token": jwt(1), "refresh_token": "r1", "id_token": "i1", "account_id": "acc"}}))
        fresh = jwt(int(app.time.time()) + 864000)
        with patch.object(app, "oauth_refresh", return_value=(200, {"access_token": fresh, "refresh_token": "r2"})):
            tokens = app.renew_codex(auth)
        saved = json.loads(auth.read_text())
        self.assertEqual(tokens["access_token"], fresh)
        self.assertEqual((saved["tokens"]["refresh_token"], saved["tokens"]["account_id"], saved["auth_mode"]),
                         ("r2", "acc", "chatgpt"))
        self.assertTrue(saved["last_refresh"].endswith("Z"))

    def test_llavero_por_stdin(self):
        with patch.object(app.subprocess, "run") as run, \
                patch.object(app, "keychain_item", return_value=("yo", '{"a":1}')):
            self.assertTrue(app.keychain_save("Claude Code-credentials", "yo", '{"a":1}'))
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["security", "-i"])
        self.assertIn(b'{"a":1}'.hex(), kwargs["input"])  # el secreto va por la entrada, no en los argumentos
        self.assertFalse(app.keychain_save('ma"l', "yo", "{}"))

    def test_antigravity_solo_google_aunque_el_id_sea_opaco(self):
        today = dt.date.today().isoformat()
        raw = [(today, "gemini", "MODEL_PLACEHOLDER_M26", "Claude Sonnet 4.6 (Thinking)", 10, "", (10, 0, 0, 0)),
               (today, "gemini", "MODEL_PLACEHOLDER_M9", "GPT-OSS 120B (Medium)", 10, "", (10, 0, 0, 0)),
               (today, "gemini", "MODEL_PLACEHOLDER_M1", "", 10, "", (10, 0, 0, 0)),
               (today, "gemini", "gemini-4-neon", "Gemini 4 Neon (High)", 7, "", (7, 0, 0, 0))]
        records, summary = app.antigravity_summary(raw, [])
        self.assertEqual([m["name"] for m in summary["models"]], ["Gemini 4 Neon"])
        self.assertEqual(summary["total"], 7)
        self.assertEqual([r[3] for r in records], ["Gemini 4 Neon"])

    def test_dos_cuentas_de_claude_y_dos_de_codex(self):
        import base64
        now = dt.datetime.now(dt.timezone.utc)

        def jwt(claims):
            return "x." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".y"

        # --- Claude: perfil por defecto (Ana) y perfil secundario «trabajo» (Bea), sesiones en el Llavero.
        for folder, config, uuid, email in ((".claude", ".claude.json", "uuid-ana", "ana@correo.es"),
                                            (".claude-trabajo", ".claude-trabajo/.claude.json", "uuid-bea", "bea@empresa.com")):
            (self.root / folder / "projects" / "p").mkdir(parents=True)
            (self.root / config).write_text(json.dumps({"oauthAccount": {"accountUuid": uuid, "emailAddress": email}}))
            (self.root / folder / "projects" / "p" / "s.jsonl").write_text(json.dumps({
                "timestamp": now.isoformat(), "requestId": uuid, "sessionId": uuid, "cwd": "/proyecto",
                "message": {"id": uuid, "model": "claude-x", "usage": {
                    "input_tokens": 100 if uuid == "uuid-ana" else 300, "output_tokens": 0}}}) + "\n")
        second = "Claude Code-credentials-" + app.hashlib.sha256(str(self.root / ".claude-trabajo").encode()).hexdigest()[:8]
        keychain = {"Claude Code-credentials": "token-ana", second: "token-bea"}

        def security(args, **_):
            result = app.subprocess.CompletedProcess(args, 0, "", "")
            # Sin accountUuid en el Llavero: el emparejamiento debe salir del nombre de la entrada.
            result.stdout = json.dumps({"claudeAiOauth": {"accessToken": keychain[args[3]], "expiresAt": 9e12,
                                                          "subscriptionType": "pro"}})
            return result

        usage = {"token-ana": 20.0, "token-bea": 70.0}
        # --- Codex: ~/.codex (Carla) y ~/.codex-trabajo (Dani), cada uno con su sesión y su cuenta.
        for folder, account, email, tokens in ((".codex", "acc-carla", "carla@correo.es", 40),
                                               (".codex-trabajo", "acc-dani", "dani@empresa.com", 90)):
            (self.root / folder / "sessions").mkdir(parents=True)
            (self.root / folder / "auth.json").write_text(json.dumps({"tokens": {
                "access_token": jwt({"exp": now.timestamp() + 86400}), "account_id": account,
                "id_token": jwt({"email": email, "https://api.openai.com/auth": {"chatgpt_plan_type": "plus"}})}}))
            (self.root / folder / "sessions" / f"{account}.jsonl").write_text(
                json.dumps({"timestamp": now.isoformat(), "type": "session_meta",
                            "payload": {"id": account, "creator_account_id": account, "cwd": "/proyecto"}}) + "\n" +
                json.dumps({"timestamp": now.isoformat(), "payload": {"type": "token_count", "info": {
                    "total_token_usage": {"total_tokens": tokens, "input_tokens": tokens}}}}) + "\n")

        class Respuesta:
            def __init__(self, body): self.body = json.dumps(body).encode()
            def read(self): return self.body
            def __enter__(self): return self
            def __exit__(self, *_): return False

        (app.DATA / "nombres.json").write_text(json.dumps({"ana": "ana", "carla": "carla"}))

        def red(request, timeout=None):
            account = request.get_header("Chatgpt-account-id")
            used = {"acc-carla": 10, "acc-dani": 55}[account]
            return Respuesta({"rate_limit": {"primary_window": {"used_percent": used, "limit_window_seconds": 18000}}})

        with patch.multiple(app, SYSTEM="Darwin", ANTIGRAVITY_DIRS=[], CODEX_DIR=self.root / ".codex",
                            _claude_tiles={"at": 0.0, "key": None, "value": None},
                            _codex_live_cache={"at": 0.0, "value": {}}, _codex_memo=app.LastResult(),
                            _summary_memo=app.LastResult(), _gemini_caches={}), \
                patch.object(app, "keychain_services", return_value=list(keychain)), \
                patch.object(app.subprocess, "run", side_effect=security), \
                patch.object(app, "claude_profile_info", return_value={}), \
                patch.object(app, "fetch_claude_usage",
                             side_effect=lambda token: ([app.window("5 hours", 18000, usage[token], None)], None)), \
                patch.object(app, "open_provider_request", side_effect=red), \
                patch.object(app, "desktop_sessions", return_value={}), \
                patch.object(app, "gemini_app_data", return_value=([], None)), \
                patch.object(app, "antigravity_limits", return_value=[]), \
                patch.object(app, "gemini_cli_limits", return_value=[]), \
                patch.object(app, "claude_files", app.FileCache(app.parse_claude_file)), \
                patch.object(app, "codex_files", app.FileCache(app.parse_codex_file)):
            data = app.collect(force=True)

        tiles = {t["name"]: t["windows"][0]["usedPercent"] for t in data["providers"]}
        self.assertEqual(tiles, {"Claude · ana": 20.0, "Claude · Trabajo": 70.0,
                                 "Codex · carla": 10.0, "Codex · Trabajo": 55.0})
        self.assertEqual(sorted((a["name"], a["total"]) for a in data["claudeAccounts"]),
                         [("Trabajo", 300), ("ana", 100)])
        self.assertEqual(sorted((a["name"], a["total"], a["plan"]) for a in data["codexAccounts"]),
                         [("Trabajo", 90, "Plus"), ("carla", 40, "Plus")])
        self.assertEqual(sorted(t["tool"] for t in data["tools"]),
                         ["Claude · Trabajo", "Claude · ana", "Codex · Trabajo", "Codex · carla"])
        self.assertNotIn("@", json.dumps(data))

    def test_primera_lectura_no_espera_a_los_limites_lentos(self):
        import threading
        from chostoken import server as srv
        tile = {"name": "Antigravity", "key": "antigravity", "status": "ok",
                "windows": [app.window("weekly", 604800, 30, None)]}
        app.save_state("lastTiles", {"antigravity": {"tile": tile, "seenAt": app.time.time() - 60}})
        gate, finished = threading.Event(), threading.Event()

        def slow(force):
            gate.wait(5)
            finished.set()
            return [dict(tile, windows=[app.window("weekly", 604800, 40, None)])]

        with patch.object(app, "claude_profiles", return_value=[]), \
                patch.object(app, "desktop_sessions", return_value={}), \
                patch.object(app, "gemini_app_data", return_value=([], None)), \
                patch.object(app, "codex_live_limits", return_value={}), \
                patch.object(app, "gemini_cli_limits", return_value=[]), \
                patch.object(app, "antigravity_limits", side_effect=slow):
            start = app.time.monotonic()
            data = app.collect(limits_wait=0.05)
            self.assertLess(app.time.monotonic() - start, 3)
            self.assertEqual(len(srv._late_limits), 1)
            shown = [t for t in data["providers"] if t["name"] == "Antigravity"]
            # Se ve la última lectura buena como «anterior», nunca como cuenta desconectada.
            self.assertEqual([(t.get("stale"), t.get("offline"), t["windows"][0]["usedPercent"]) for t in shown],
                             [(True, False, 30)])
            gate.set()
            self.assertTrue(finished.wait(5))
            # Sin plazo (p. ej. --json) se espera a todo, como antes.
            data = app.collect()
            self.assertEqual(srv._late_limits, [])
            shown = [t for t in data["providers"] if t["name"] == "Antigravity"]
            self.assertEqual([(t.get("stale"), t["windows"][0]["usedPercent"]) for t in shown], [(None, 40)])

    def test_plazo_inicial_solo_espera_sin_tarjetas_guardadas(self):
        from chostoken import server as srv
        self.assertEqual(srv.first_limits_wait(), srv.FIRST_LIMITS_WAIT)
        app.save_state("lastTiles", {"antigravity": {"tile": {"name": "Antigravity"}, "seenAt": 1}})
        self.assertEqual(srv.first_limits_wait(), srv.FIRST_LIMITS_WAIT_SAVED)

    def test_republica_cada_limite_al_llegar_sin_esperar_al_mas_lento(self):
        import threading
        from chostoken import server as srv

        def tile(name, key, used):
            return {"name": name, "key": key, "status": "ok", "windows": [app.window("weekly", 604800, used, None)]}

        app.save_state("lastTiles", {k: {"tile": tile(n, k, 10), "seenAt": app.time.time() - 60}
                                     for n, k in (("Gemini CLI", "gemini-cli:x"), ("Antigravity", "antigravity"))})
        quick, slow = threading.Event(), threading.Event()
        calls = {"gemini": 0, "antigravity": 0}

        def reader(name, gate, value):
            def read(force):
                calls[name] += 1
                gate.wait(5)
                return [value]
            return read

        def shown():
            return {t["name"]: (bool(t.get("stale")), t["windows"][0]["usedPercent"])
                    for t in srv.SNAPSHOT["document"]._meta_values["providers"]}

        snapshot = dict(srv.SNAPSHOT)
        self.addCleanup(lambda: (srv.SNAPSHOT.clear(), srv.SNAPSHOT.update(snapshot)))
        self.addCleanup(srv._late_waiting.clear)
        self.addCleanup(srv._limits_running.clear)
        self.addCleanup(slow.set)
        self.addCleanup(quick.set)
        srv.SNAPSHOT.update(body=None, document=None)
        srv._limits_running.clear()
        with patch.object(app, "claude_profiles", return_value=[]), \
                patch.object(app, "desktop_sessions", return_value={}), \
                patch.object(app, "gemini_app_data", return_value=([], None)), \
                patch.object(app, "codex_live_limits", return_value={}), \
                patch.object(srv, "refresh_again"), \
                patch.object(app, "gemini_cli_limits", side_effect=reader("gemini", quick, tile("Gemini CLI", "gemini-cli:x", 20))), \
                patch.object(app, "antigravity_limits", side_effect=reader("antigravity", slow, tile("Antigravity", "antigravity", 40))):
            srv.refresh()
            self.assertEqual(shown(), {"Gemini CLI": (True, 10), "Antigravity": (True, 10)})
            quick.set()
            srv._limits_running["gemini"].result(5)
            start = app.time.monotonic()
            srv.refresh()
            self.assertLess(app.time.monotonic() - start, 3)
            self.assertEqual(shown(), {"Gemini CLI": (False, 20), "Antigravity": (True, 10)})
            self.assertEqual(calls["antigravity"], 1)  # la consulta en curso no se repite
            slow.set()
            srv._limits_running["antigravity"].result(5)
            srv.refresh()
            self.assertEqual(shown(), {"Gemini CLI": (False, 20), "Antigravity": (False, 40)})

    def test_dos_cuentas_de_claude_en_windows(self):
        profiles = []
        for folder, uuid, label in ((".claude", "uuid-ana", ""), (".claude-trabajo", "uuid-bea", "trabajo")):
            (self.root / folder).mkdir()
            (self.root / folder / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
                "accessToken": "token-" + uuid, "expiresAt": 9e12, "subscriptionType": "max"}}))
            profiles.append({"dir": self.root / folder, "account": uuid, "email": None, "label": label, "cache": {}})
        (app.DATA / "nombres.json").write_text(json.dumps({"uuid-ana": "Ana"}))
        with patch.object(app, "SYSTEM", "Windows"), \
                patch.object(app, "claude_profile_info", return_value={}), \
                patch.object(app, "fetch_claude_usage", side_effect=lambda token: (
                    [app.window("weekly", 604800, 30.0 if token == "token-uuid-ana" else 80.0, None)], None)):
            tiles = app.claude_limits_uncached(profiles, False)
        self.assertEqual(sorted((t["name"], t["windows"][0]["usedPercent"], t["plan"]) for t in tiles),
                         [("Claude · Ana", 30.0, "Max"), ("Claude · Trabajo", 80.0, "Max")])

    def test_llavero_con_tildes_y_sin_cuenta(self):
        self.assertEqual(app.keychain_account('    "acct"<blob>=0x4A6F73C3A9  "Jos\\303\\251"'), "José")
        self.assertEqual(app.keychain_account('    "acct"<blob>="ana"'), "ana")
        self.assertIsNone(app.keychain_account('    "acct"<blob>=<NULL>'))
        # Si no se sabe la cuenta del Llavero no se podría guardar: no se renueva (no se gasta el refresh).
        data = {"claudeAiOauth": {"accessToken": "a", "refreshToken": "r", "expiresAt": 1}}
        with patch.object(app, "read_claude_store", return_value=(None, data)), \
                patch.object(app, "oauth_refresh") as call:
            self.assertFalse(app.renew_claude({"token": "a", "expires": 1, "store": ("keychain", "Claude Code-credentials")}))
            call.assert_not_called()

    def test_relectura_fallida_guarda_igualmente(self):
        file = self.root / ".credentials.json"
        data = {"claudeAiOauth": {"accessToken": "a", "refreshToken": "r1", "expiresAt": 1}, "otro": 1}
        file.write_text(json.dumps(data))
        reads = iter([(None, data), (None, None)])  # la segunda lectura (justo antes de guardar) falla
        with patch.object(app, "read_claude_store", side_effect=lambda store: next(reads)), \
                patch.object(app, "oauth_refresh", return_value=(200, {"access_token": "b", "refresh_token": "r2"})):
            self.assertTrue(app.renew_claude({"token": "a", "expires": 1, "store": ("file", str(file))}))
        saved = json.loads(file.read_text())
        self.assertEqual((saved["claudeAiOauth"]["refreshToken"], saved["otro"]), ("r2", 1))

    def test_error_en_cache_no_se_repite_tras_renovar(self):
        sessions = [{"account": "c", "expires": 9e12, "token": "t1", "plan": "pro"}]
        replies = iter([(None, "Sin conexión"), ([app.window("5 hours", 18000, 40, None)], None)])
        with patch.object(app, "claude_credentials", side_effect=lambda _: [dict(s) for s in sessions]), \
                patch.object(app, "claude_profile_info", return_value={}), \
                patch.object(app, "fetch_claude_usage", side_effect=lambda token: next(replies)):
            self.assertEqual(app.claude_limits_uncached([], False)[0]["status"], "error")
            self.assertEqual(app.claude_limits_uncached([], False)[0]["status"], "ok")

    def test_preferencias_en_el_motor(self):
        server = app.LocalHTTPServer(("127.0.0.1", 0), app.Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/api/prefs"
        headers = {"X-ChosToken": server.capability, "Content-Type": "application/json"}

        def post(body):
            request = app.urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
            return app.urllib.request.urlopen(request, timeout=2)

        post({"name": "waterScope", "value": "direct"}).close()
        post({"name": "currency", "value": "USD"}).close()
        for bad in ({"name": "waterScope", "value": "x"}, {"name": "otra", "value": "direct"}):
            with self.assertRaises(app.urllib.error.HTTPError) as error:
                post(bad)
            self.assertEqual(error.exception.code, 400)
            error.exception.close()
        with app.urllib.request.urlopen(app.urllib.request.Request(url, headers=headers), timeout=2) as res:
            self.assertEqual(json.loads(res.read()), {"currency": "USD", "waterScope": "direct"})

    def test_codex_renovacion_con_las_mismas_protecciones(self):
        import base64
        jwt = lambda exp: "x." + base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=") + ".y"
        auth = self.root / "auth.json"
        data = {"tokens": {"access_token": jwt(1), "refresh_token": "r1", "account_id": "a"}, "otro": 1}
        auth.write_text(json.dumps(data))
        fresh = jwt(int(app.time.time()) + 864000)
        # 1) La relectura falla: se guarda igualmente.
        real_read = Path.read_text
        calls = {"n": 0}

        def read_text(path, *args, **kwargs):
            calls["n"] += 1
            if path == auth and calls["n"] == 2:
                raise OSError("bloqueado")
            return real_read(path, *args, **kwargs)

        with patch.object(Path, "read_text", read_text), \
                patch.object(app, "oauth_refresh", return_value=(200, {"access_token": fresh, "refresh_token": "r2"})):
            self.assertEqual(app.renew_codex(auth)["access_token"], fresh)
        saved = json.loads(auth.read_text())
        self.assertEqual((saved["tokens"]["refresh_token"], saved["otro"]), ("r2", 1))
        # 2) Sin permiso de escritura no se renueva (no se gasta el refresh).
        auth.write_text(json.dumps(data))
        with patch.object(app.os, "access", return_value=False), patch.object(app, "oauth_refresh") as call:
            self.assertIsNone(app.renew_codex(auth))
            call.assert_not_called()

    def test_carpeta_antigravity_por_longitud(self):
        uri = "file:///Users/ana/Proyectos/caf%C3%A9 app".encode()
        # Tras la URI viene otro campo cuyo byte de etiqueta es imprimible («"», campo 4): no debe tragárselo.
        meta = b"\x0a" + bytes([len(uri)]) + uri + b'"\x05extra'
        self.assertEqual(app.antigravity_workspace(meta), "/Users/ana/Proyectos/café app")
        long_uri = ("file:///" + "x" * 200).encode()
        self.assertEqual(app.antigravity_workspace(b"\x0a" + bytes([0x80 | (len(long_uri) & 0x7F), len(long_uri) >> 7]) + long_uri),
                         "/" + "x" * 200)

    def test_prevision_de_agotamiento(self):
        reset = app.iso(dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=4))
        start = app.time.time()
        app._quota_history = {}

        def tile(used):
            return {"name": "Claude · Ana", "key": "claude:1", "status": "ok",
                    "windows": [{"label": "5 hours", "windowSeconds": 18000, "usedPercent": used, "resetsAt": reset}]}

        # 20 % → 40 % en 40 minutos: 30 % por hora; quedan 60 % → se agota en ~2 h, antes del reinicio (4 h).
        for minute, used in ((0, 20), (10, 25), (20, 30), (30, 35), (40, 40)):
            t = tile(used)
            app.forecast_windows([t], now=start + minute * 60)
        forecast = t["windows"][0]["forecast"]
        self.assertAlmostEqual(forecast["ratePerHour"], 30, delta=0.5)
        eta = app.parse_time(forecast["exhaustsAt"]).timestamp() - (start + 40 * 60)
        self.assertAlmostEqual(eta / 3600, 2, delta=0.05)
        # Ritmo lento (2 % por hora): en el minuto 60 quedan 3 h para el reinicio.
        app._quota_history = {}
        for minute, used in ((0, 10), (30, 11), (60, 12)):
            t = tile(used)
            app.forecast_windows([t], now=start + minute * 60)
        self.assertAlmostEqual(t["windows"][0]["forecast"]["leftAtReset"], 82, delta=0.5)  # 88 % − 2 %/h × 3 h
        # Una tarjeta sin conexión nunca lleva previsión, ni la guarda en «lastTiles».
        stale = dict(tile(50), stale=True)
        app.forecast_windows([stale], now=start + 3600)
        self.assertNotIn("forecast", stale["windows"][0])
        self.assertNotIn("forecast", app.without_forecast(t)["windows"][0])
        # Se reinicia la ventana: el ritmo anterior se descarta.
        later = app.iso(dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9))
        moved = tile(2)
        moved["windows"][0]["resetsAt"] = later
        app.forecast_windows([moved], now=start + 2 * 3600)
        self.assertEqual(len(app._quota_history["claude:1|5 hours"]["samples"]), 1)

    def test_historial_completo_para_periodos(self):
        old = (dt.date.today() - dt.timedelta(days=80)).isoformat()
        today = dt.date.today().isoformat()
        rows = [(old, "openai", "Codex", "m", 10, "/p", 1.0, (1.0, 0.1, 2.0)),
                (today, "openai", "Codex", "m", 5, "/p", 0.5, (1.0, 0.1, 2.0))]
        summary = app.usage_summary((rows,))
        self.assertEqual([d["date"] for d in summary["spend"]["days"]], [old, today])
        self.assertIn(old, summary["cost"]["byDay"])
        self.assertEqual(summary["cost"]["cost30"], 0.5)          # los totales siguen siendo de 30 días
        self.assertEqual(summary["models"][0]["tokens"], 5)

    def test_ocultas_por_clave_y_migracion(self):
        app.save_state("hiddenTiles", ["Codex · Viejo"])
        providers = [{"name": "Codex · Viejo", "key": "codex:9"}]
        self.assertEqual(app.migrate_hidden(providers), ["codex:9"])
        self.assertTrue(app.tile_hidden({"name": "Codex · Nuevo", "key": "codex:9"}, {"codex:9"}))

    def test_lineas_raras_no_borran_el_historial(self):
        log = self.root / "s.jsonl"
        stamp = dt.datetime.now(dt.timezone.utc).isoformat()
        good = {"timestamp": stamp, "requestId": "r", "message": {"id": "m", "model": "claude-x",
                "usage": {"input_tokens": 10, "output_tokens": 1}}}
        bad = dict(good, requestId="r2", message={"id": "m2", "model": "claude-x", "usage": {"input_tokens": "mucho"}})
        log.write_text("null\n[\"usage\"]\n" + json.dumps(bad) + "\n" + json.dumps(good) + "\n")
        self.assertEqual([v[3] for v in app.parse_claude_file(str(log)).values()], [11])
        codex = self.root / "c.jsonl"
        # Un mensaje que habla de «session_meta» no cambia la sesión; una fila rota no tumba la sesión.
        codex.write_text("\n".join(json.dumps(r) for r in (
            {"timestamp": stamp, "type": "session_meta", "payload": {"id": "sesion-1", "creator_account_id": "acc"}},
            {"timestamp": stamp, "type": "response_item", "payload": {"id": "msg-x", "text": "el \"session_meta\" y \"turn_context\""}},
            {"timestamp": stamp, "payload": {"type": "token_count", "info": {"total_token_usage": {"total_tokens": "x"}}}},
            {"timestamp": stamp, "payload": {"type": "token_count", "info": {"total_token_usage": {"total_tokens": 30, "input_tokens": 30}}}},
        )) + "\n")
        records, _, account, session_id = app.parse_codex_file(str(codex))
        self.assertEqual((session_id, account, [r[4] for r in records]), ("sesion-1", "acc", [30]))

    def test_utilizacion_nula_y_nan(self):
        windows = app.claude_windows({"five_hour": {"utilization": 40, "utilization_precise": None},
                                      "seven_day": {"utilization": None}})
        self.assertEqual([w["usedPercent"] for w in windows], [40.0])
        self.assertEqual(app.window("x", 1, float("nan"), None)["usedPercent"], 0.0)
        self.assertEqual(app.seconds_or("abc", 3600), 3600)

    def test_servidor_local_y_tiempo_limite(self):
        server = app.LocalHTTPServer(("127.0.0.1", 0), app.Handler)
        self.addCleanup(server.server_close)
        self.assertEqual(app.Handler.timeout, 10)
        self.assertEqual(server.allow_reuse_address, app.SYSTEM != "Windows")

    def test_version_unica(self):
        import re
        source = Path(app.__file__).with_name("distribuir.py").read_text(encoding="utf-8")
        self.assertNotIn('"1.0"', re.sub(r'"1\.0\.[\d.]+"', "", source))
        self.assertRegex(app.USER_AGENT, r"^ChosToken/\d")


class Actualizaciones(unittest.TestCase):
    """Actualizador: sin red, con releases y zips ficticios."""

    REV = "a" * 40

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app_dir = self.root / "Windows"
        (self.app_dir / "motor").mkdir(parents=True)
        (self.app_dir / "ChosToken.exe").write_bytes(b"exe")
        (self.app_dir / "build-info.json").write_text(json.dumps({"version": "1.0", "revision": self.REV}))
        self.data = self.root / "datos"
        self.data.mkdir()
        env = patch.multiple(app, HERE=self.app_dir, DATA=self.data, SYSTEM="Windows", VERSION="1.0",
                             _update={"state": "idle", "release": None, "received": 0, "total": 0,
                                      "message": None, "checkedAt": None}, _update_auto=[None])
        env.start()
        self.addCleanup(env.stop)

    def windows_setup(self, body=b"instalador"):
        """Un ejecutable PE mínimo: cabecera MZ que apunta a la firma PE."""
        return b"MZ" + b"\0" * 58 + (64).to_bytes(4, "little") + b"PE\0\0" + body

    def mac_zip(self, tag_revision="b" * 40, version="1.1", prefix="ChosToken/macOS/", extra=None):
        import io
        import zipfile
        buffer = io.BytesIO()
        app_prefix = prefix + "ChosToken.app/Contents/"
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("ChosToken/LEEME.txt", "léeme")
            archive.writestr(app_prefix + "MacOS/ChosToken", "binario nuevo")
            archive.writestr(app_prefix + "Resources/build-info.json",
                             json.dumps({"version": version, "revision": tag_revision}))
            archive.writestr("__MACOSX/" + app_prefix + "._Info.plist", "basura")
            for name, body in (extra or {}).items():
                archive.writestr(name, body)
        return buffer.getvalue()

    def extract_mac(self, body):
        path = self.root / "mac.zip"
        path.write_bytes(body)
        destination = self.root / "ext" / "ChosToken.app"
        if destination.parent.exists():
            import shutil
            shutil.rmtree(destination.parent)
        app.extract_update(path, "mac", destination)
        return destination

    def release(self, body, tag="v1.1-bbbbbbb", url=None):
        import hashlib
        setup = "ChosToken-1.1-Windows-Setup.exe"
        return {"tag_name": tag, "name": "ChosToken 1.1", "html_url": app.UPDATE_PREFIX + "releases/tag/" + tag,
                "published_at": "2026-12-20T10:00:00Z", "body": "Novedades",
                "assets": [{"name": "ChosToken-1.1-macOS.zip", "size": 10, "digest": "sha256:" + "0" * 64,
                            "browser_download_url": app.UPDATE_PREFIX + "releases/download/x/ChosToken-1.1-macOS.zip"},
                           {"name": setup, "size": len(body),
                            "digest": "sha256:" + hashlib.sha256(body).hexdigest(),
                            "browser_download_url": url or app.UPDATE_PREFIX + "releases/download/x/" + setup}]}

    def fake_http(self, payload, body):
        import io

        def open_(request, timeout=None):
            data = json.dumps(payload).encode() if request.full_url == app.UPDATE_API else body
            response = io.BytesIO(data)
            response.__enter__ = lambda *a: response
            return response
        return patch.object(app._UPDATE_HTTP, "open", side_effect=open_)

    def run_update(self, payload, body):
        with self.fake_http(payload, body):
            status = app.check_update()
            self.assertTrue(status["canInstall"], status)
            with patch.object(app.threading, "Thread") as thread:
                app.start_update_download()
                target, args = thread.call_args.kwargs["target"], thread.call_args.kwargs["args"]
            target(*args)
        return app.update_status()

    def test_comparacion_de_versiones(self):
        ident = {"version": "1.0", "revision": self.REV}
        self.assertTrue(app.is_newer_release("v1.1", ident))
        self.assertTrue(app.is_newer_release("v1.0-bbbbbbb", ident))
        self.assertFalse(app.is_newer_release("v1.0-aaaaaaa", ident))
        self.assertFalse(app.is_newer_release("v0.9-bbbbbbb", ident))
        self.assertFalse(app.is_newer_release("v1.0.0", ident))
        self.assertFalse(app.is_newer_release("v1.0-bbbbbbb", {"version": "1.0", "revision": "local"}))
        self.assertFalse(app.is_newer_release("ultima", ident))

    def test_solo_se_aceptan_descargas_del_repositorio(self):
        body = self.windows_setup()
        info = app.release_info(self.release(body, url="https://ejemplo.com/ChosToken-1.1-Windows-Setup.exe"), "windows")
        self.assertIsNone(info["asset"])
        sin_digest = self.release(body)
        del sin_digest["assets"][1]["digest"]
        self.assertIsNone(app.release_info(sin_digest, "windows")["asset"])
        self.assertEqual(app.release_info(self.release(body), "windows")["asset"]["size"], len(body))
        with self.assertRaises(app.UpdateError):
            app.release_info({"tag_name": "sin-version"}, "windows")

    def test_redireccion_fuera_de_github(self):
        handler = app.UpdateRedirect()
        request = app.urllib.request.Request("https://github.com/x")
        with self.assertRaises(app.UpdateError):
            handler.redirect_request(request, None, 302, "", {}, "https://ejemplo.com/zip")
        with self.assertRaises(app.UpdateError):
            handler.redirect_request(request, None, 302, "", {}, "http://objects.githubusercontent.com/zip")
        self.assertIsNotNone(handler.redirect_request(request, None, 302, "", {},
                                                      "https://release-assets.githubusercontent.com/zip"))

    def test_descarga_comprobada_y_preparada(self):
        body = self.windows_setup()
        status = self.run_update(self.release(body), body)
        self.assertEqual(status["state"], "ready", status)
        self.assertEqual(status["staged"], {"tag": "v1.1-bbbbbbb", "version": "1.1"})
        self.assertEqual((self.data / "actualizacion" / app.WINDOWS_SETUP).read_bytes(), body)
        self.assertFalse((self.data / "actualizacion" / "descarga.zip.part").exists())
        # La app nueva arranca: el instalador preparado ya está instalado y se borra.
        (self.app_dir / "build-info.json").write_text(json.dumps({"version": "1.1", "revision": "b" * 40}))
        with patch.object(app, "VERSION", "1.1"):
            app.clean_installed_update()
        self.assertFalse((self.data / "actualizacion").exists())

    def test_windows_ya_no_acepta_el_zip_portatil(self):
        body = self.windows_setup()
        payload = self.release(body)
        payload["assets"][1]["name"] = "ChosToken-1.1-Windows.zip"
        self.assertIsNone(app.release_info(payload, "windows")["asset"])

    def test_instalador_que_no_es_un_ejecutable_no_se_prepara(self):
        body = b"no es un exe" * 10
        status = self.run_update(self.release(body), body)
        self.assertEqual(status["state"], "error")
        self.assertIn("ejecutable", status["message"])
        self.assertFalse((self.data / "actualizacion").exists())
        self.assertIsNone(app.staged_update())

    def test_zip_de_mac_en_la_raiz_tambien_vale(self):
        destination = self.extract_mac(self.mac_zip(prefix=""))
        self.assertEqual((destination / "Contents/MacOS/ChosToken").read_text(), "binario nuevo")

    def test_sha256_distinto_no_instala(self):
        body = self.windows_setup()
        payload = self.release(body)
        with self.fake_http(payload, body[:-1] + b"x"):
            app.check_update()
            with patch.object(app.threading, "Thread") as thread:
                app.start_update_download()
            thread.call_args.kwargs["target"](*thread.call_args.kwargs["args"])
        status = app.update_status()
        self.assertEqual(status["state"], "error")
        self.assertIn("SHA-256", status["message"])
        self.assertFalse((self.data / "actualizacion").exists())

    def test_version_del_zip_distinta_de_la_etiqueta(self):
        destination = self.extract_mac(self.mac_zip(tag_revision="c" * 40))
        with self.assertRaisesRegex(app.UpdateError, "etiqueta"):
            app.verify_staged("mac", destination, {"tag": "v1.1-bbbbbbb"})

    def test_rutas_peligrosas_y_enlaces(self):
        for extra in ({"ChosToken/macOS/../../fuera.txt": "x"}, {"/absoluta.txt": "x"},
                      {"ChosToken/Otra/ChosToken.app/Contents/MacOS/ChosToken": "segunda app"}):
            with self.subTest(extra=extra):
                with self.assertRaises(app.UpdateError):
                    self.extract_mac(self.mac_zip(extra=extra))
                self.assertFalse((self.root / "fuera.txt").exists())
        import io
        import zipfile
        buffer = io.BytesIO(self.mac_zip())
        with zipfile.ZipFile(buffer, "a") as archive:
            link = zipfile.ZipInfo("ChosToken/macOS/ChosToken.app/Contents/enlace")
            link.external_attr = (0o120777 << 16)
            archive.writestr(link, "/etc/passwd")
        with self.assertRaises(app.UpdateError):
            self.extract_mac(buffer.getvalue())

    def test_permisos_de_ejecucion_en_mac(self):
        import io
        import os
        import zipfile
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            info = zipfile.ZipInfo("ChosToken.app/Contents/MacOS/ChosToken")
            info.external_attr = 0o100755 << 16
            archive.writestr(info, "binario")
            archive.writestr("ChosToken.app/._Contents", "basura")
        path = self.root / "mac.zip"
        path.write_bytes(buffer.getvalue())
        app.extract_update(path, "mac", self.root / "ext" / "ChosToken.app")
        binary = self.root / "ext/ChosToken.app/Contents/MacOS/ChosToken"
        self.assertTrue(os.access(binary, os.X_OK))
        self.assertFalse((self.root / "ext/ChosToken.app/._Contents").exists())

    def test_comprobacion_automatica_espaciada(self):
        body = self.windows_setup()
        with self.fake_http(self.release(body), body) as http:
            self.assertTrue(app.auto_check_update()["available"])
            self.assertTrue(app.auto_check_update()["available"])
            self.assertEqual(http.call_count, 1)
            app._update_auto[0] -= app.UPDATE_AUTO_SECONDS
            app.auto_check_update()
            self.assertEqual(http.call_count, 2)

    def test_proyecto_solo_avisa(self):
        (self.app_dir / "ChosToken.exe").unlink()
        body = self.windows_setup()
        with self.fake_http(self.release(body), body):
            status = app.check_update()
        self.assertIsNone(status["kind"])
        self.assertTrue(status["available"])
        self.assertFalse(status["canInstall"])
        self.assertEqual(app.start_update_download()["state"], "idle")


if __name__ == "__main__":
    unittest.main()
