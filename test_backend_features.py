"""Pruebas de las nuevas funciones del motor modular: preferencias, alias, notificaciones, /web/ y empaquetado."""

from __future__ import annotations

import ast
import datetime as dt
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

import ai_usage as app
import distribuir as pack
from chostoken import notifications, server as srv, state, utils


def _start_server(testcase: unittest.TestCase):
    server = app.LocalHTTPServer(("127.0.0.1", 0), app.Handler)
    testcase.addCleanup(server.server_close)
    testcase.addCleanup(server.shutdown)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
    return server


def _request(server, path: str, *, method: str = "GET", body=None, token: str | None = None, host: str | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    headers = {}
    if host is not None:
        headers["Host"] = host
    else:
        headers["Host"] = f"127.0.0.1:{server.server_port}"
    if token is not None:
        headers["X-ChosToken"] = token
    raw = None
    if body is not None:
        raw = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        conn.request(method, path, body=raw, headers=headers)
        res = conn.getresponse()
        return res.status, dict(res.getheaders()), res.read()
    finally:
        conn.close()


class AligerarMotor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.multiple(app, HOME=self.root, DATA=self.root, STATE_FILE=self.root / "state.json",
                             CACHE_FILE=self.root / ".cache" / "parsed.pickle", CACHES={},
                             SNAPSHOT={"body":None,"bar":None,"at":0}, _last_cache_write=0)
        env.start()
        self.addCleanup(env.stop)

    def test_caché_incremental_y_rollback(self):
        import sqlite3
        from chostoken import parsed_store
        def read(path):
            return Path(path).read_bytes()
        files = [self.root / (str(i) + ".txt") for i in range(24)]
        c = utils.FileCache(read)
        for f in files:
            f.write_bytes(b"0123456789")
            c.get(str(f))
        utils.save_disk_cache()
        files[-1].write_bytes(b"nuevo")
        c.get(str(files[-1]))
        with patch.object(parsed_store, "prune", side_effect=sqlite3.OperationalError("disco simulado")):
            utils.save_disk_cache()
        self.assertTrue(c.dirty)
        with patch.object(parsed_store.pickle, "dumps", wraps=parsed_store.pickle.dumps) as counted:
            utils.save_disk_cache()
            self.assertEqual(counted.call_count, 1)
        c.entries.clear()
        utils.load_disk_cache()
        self.assertEqual({key: val[1] for key,val in c.entries.items()},
                         {str(f): f.read_bytes() for f in files})

    def test_tope_y_migracion_cache_anterior(self):
        import pickle
        from chostoken import parsed_store
        def read(path):
            return Path(path).read_bytes()
        c = utils.FileCache(read)
        f=self.root/"registro.txt"
        f.write_bytes(b"primero")
        utils.CACHE_FILE.parent.mkdir()
        prev={"version":utils.CACHE_VERSION,"zone":utils._zone,
              "caches":{"read":{str(f):(utils.file_stamp(f),b"primero")}}}
        utils.CACHE_FILE.write_bytes(pickle.dumps(prev))
        utils.load_disk_cache()
        self.assertEqual(c.get(str(f)),b"primero")
        for i in range(100):
            x=self.root/f"{i:04d}.txt"
            x.write_bytes(bytes([i])*1024)
            c.get(str(x))
        with patch.object(utils,"MAX_PARSED_CACHE",81920):
            utils.save_disk_cache()
            self.assertTrue(parsed_store.is_sqlite(utils.CACHE_FILE))
            self.assertLessEqual(utils.CACHE_FILE.stat().st_size,81920)
            c.entries.clear()
            utils.load_disk_cache()
            self.assertTrue(0<len(c.entries)<101)

    def test_reposo_vista_ligera_detalle_privado_y_revision(self):
        from chostoken import snapshots
        detail={"streams":[{"name":"demo@example.test"}]}
        src={"providers":[],"profile":detail,"hiddenTiles":[],"refreshedAt":"2026-03-04T12:00:00Z"}
        with patch.object(srv,"collect",return_value=src), patch.object(utils,"save_disk_cache"):
            srv.refresh()
        api=_start_server(self)
        url=lambda arg: _request(api,arg,token=api.capability)
        self.assertEqual(_request(api,"/api/usage-profile")[0],403)
        with patch.object(state,"load_state",side_effect=AssertionError("E/S innecesaria")):
            for _ in range(100):
                self.assertEqual(url("/api/usage?compact=1")[0],200)
        doc=srv.SNAPSHOT["document"]
        self.assertIsNone(doc.blocks["profile"].raw)
        panel=json.loads(url("/api/usage?view=panel")[2])
        self.assertNotIn("profile",panel)
        self.assertIsNone(doc.blocks["profile"].raw)
        resp=json.loads(url("/api/usage-profile")[2])
        self.assertNotIn("@",json.dumps(resp))
        self.assertEqual(resp["profileRevision"],panel["profileRevision"])
        with patch.object(srv,"collect",return_value=dict(src)),patch.object(utils,"save_disk_cache"):
            srv.refresh()
        self.assertIs(doc.blocks["profile"],srv.SNAPSHOT["document"].blocks["profile"])
        self.assertEqual(json.loads(url("/api/usage-profile")[2]),resp)
        with patch.object(srv,"collect",return_value=dict(src,profile={"streams":[]})),patch.object(utils,"save_disk_cache"):
            srv.refresh()
        self.assertNotEqual(json.loads(url("/api/usage-profile")[2])["profileRevision"],resp["profileRevision"])
        self.assertIn("profile",json.loads(url("/api/usage")[2]))


class PreferenciasYBoolInt(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.multiple(app, DATA=self.root, STATE_FILE=self.root / ".ai-usage-state.json")
        env.start()
        self.addCleanup(env.stop)

    def test_validacion_estricta_bool_vs_int(self):
        self.assertTrue(state.valid_pref("notifyEnabled", True))
        self.assertTrue(state.valid_pref("notifyEnabled", False))
        self.assertFalse(state.valid_pref("notifyEnabled", 1))
        self.assertFalse(state.valid_pref("notifyEnabled", 0))
        self.assertFalse(state.valid_pref("notifyEnabled", "true"))

        self.assertTrue(state.valid_pref("notifyReset", True))
        self.assertFalse(state.valid_pref("notifyReset", 1))
        self.assertFalse(state.valid_pref("notifyReset", 0))

        for pct in (5, 10, 15, 20, 25, 30):
            self.assertTrue(state.valid_pref("notifyLowPercent", pct))
        for bad in (True, False, 0, 1, 12, 20.0, "20", None):
            self.assertFalse(state.valid_pref("notifyLowPercent", bad))

        for lang in ("auto", "es", "en"):
            self.assertTrue(state.valid_pref("lang", lang))
        self.assertFalse(state.valid_pref("lang", "fr"))

        for theme in ("system", "dark", "light"):
            self.assertTrue(state.valid_pref("theme", theme))
        self.assertFalse(state.valid_pref("theme", "sepia"))

    def test_api_prefs_guarda_y_rechaza_tipos_mezclados(self):
        server = _start_server(self)
        for name, value in (
            ("lang", "en"),
            ("theme", "light"),
            ("notifyEnabled", False),
            ("notifyLowPercent", 15),
            ("notifyReset", True),
        ):
            status, _, _ = _request(
                server, "/api/prefs", method="POST",
                body={"name": name, "value": value}, token=server.capability,
            )
            self.assertEqual(status, 200, (name, value))

        for bad in (
            {"name": "notifyEnabled", "value": 1},
            {"name": "notifyEnabled", "value": 0},
            {"name": "notifyReset", "value": 1},
            {"name": "notifyLowPercent", "value": True},
            {"name": "notifyLowPercent", "value": "15"},
            {"name": "notifyLowPercent", "value": 17},
            {"name": "lang", "value": "de"},
            {"name": "theme", "value": "oled"},
        ):
            status, _, _ = _request(
                server, "/api/prefs", method="POST", body=bad, token=server.capability,
            )
            self.assertEqual(status, 400, bad)

        status, _, data = _request(server, "/api/prefs", token=server.capability)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {
            "lang": "en",
            "theme": "light",
            "notifyEnabled": False,
            "notifyLowPercent": 15,
            "notifyReset": True,
        })
        self.assertEqual(state.get_pref("notifyLowPercent"), 15)
        self.assertEqual(state.get_pref("period"), "30")


class AliasDeCuentas(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.multiple(
            app,
            DATA=self.root,
            HOME=self.root,
            STATE_FILE=self.root / ".ai-usage-state.json",
            _tile_buffer=None,
            _tile_dirty=False,
            _tile_saved_at=0.0,
            _claude_memo=app.LastResult(),
            _codex_memo=app.LastResult(),
            _summary_memo=app.LastResult(),
            ACCOUNT_NAMES={},
            _known_names={},
        )
        env.start()
        self.addCleanup(env.stop)
        state._alias_accounts.clear()

    def test_api_aliases_requiere_token_y_valida_privacidad(self):
        server = _start_server(self)
        status, _, _ = _request(server, "/api/aliases")
        self.assertEqual(status, 403)
        status, _, _ = _request(server, "/api/aliases", method="POST", body={"key": "claude:1", "name": "Trabajo"})
        self.assertEqual(status, 403)

        with patch.object(app, "refresh_in_background") as refresh_mock:
            for bad_name in (
                "juan@empresa.com",
                "@alias",
                "miempresa.com",
                "https://ejemplo.es",
                "Cuenta\nNueva",
                "Cuenta\x00",
                "x" * 33,
                123,
            ):
                status, _, raw = _request(
                    server, "/api/aliases", method="POST",
                    body={"key": "claude:abc123", "name": bad_name}, token=server.capability,
                )
                self.assertEqual(status, 400, repr(bad_name))
                msg = json.loads(raw).get("message", "")
                self.assertTrue(msg, repr(bad_name))
            refresh_mock.assert_not_called()

    def test_api_aliases_guarda_persiste_y_restaura_default(self):
        key = state.tile_key("claude", "acc-1")
        tiles = [{"name": "Claude · Erch", "key": key, "status": "ok", "windows": []}]
        applied = state.apply_tile_aliases(tiles)
        self.assertEqual(applied[0]["name"], "Claude · Erch")

        server = _start_server(self)
        with patch.object(app, "refresh_in_background") as refresh_mock:
            status, _, raw = _request(
                server, "/api/aliases", method="POST",
                body={"key": key, "name": "  Equipo   Pro  "}, token=server.capability,
            )
            self.assertEqual(status, 200)
            payload = json.loads(raw)
            self.assertEqual(payload["aliases"], {key: "Equipo Pro"})
            self.assertEqual(payload["accounts"][0]["name"], "Claude · Equipo Pro")
            self.assertEqual(payload["accounts"][0]["defaultName"], "Claude · Erch")
            self.assertEqual(payload["accounts"][0]["customName"], "Equipo Pro")
            self.assertEqual(payload["accounts"][0]["service"], "claude")
            refresh_mock.assert_called_once()

            # Persistido en disco sin correos.
            disk = json.loads((self.root / ".ai-usage-state.json").read_text(encoding="utf-8"))
            self.assertEqual(disk["tileAliases"], {key: "Equipo Pro"})
            self.assertNotIn("@", json.dumps(disk))

            # Al aplicar sobre tarjetas (incluso copias sin conectar), no muta el diccionario original.
            original_tile = {"name": "Claude · Erch", "key": key, "status": "ok", "offline": True, "windows": []}
            renamed = state.apply_tile_aliases([original_tile])
            self.assertEqual(renamed[0]["name"], "Claude · Equipo Pro")
            self.assertEqual(original_tile["name"], "Claude · Erch")

            # Vaciar restaura el nombre por defecto.
            status, _, raw = _request(
                server, "/api/aliases", method="POST",
                body={"key": key, "name": ""}, token=server.capability,
            )
            self.assertEqual(status, 200)
            payload = json.loads(raw)
            self.assertEqual(payload["aliases"], {})
            self.assertEqual(payload["accounts"][0]["name"], "Claude · Erch")
            self.assertIsNone(payload["accounts"][0]["customName"])

        # Compatibilidad con nombres.json: si existe, sigue dando defaultName al quitar el alias de UI.
        (self.root / "nombres.json").write_text(json.dumps({"ana": "Estudio"}), encoding="utf-8")
        self.assertEqual(state.short_name("ana@ejemplo.invalid", "acc-1"), "Estudio")

    def test_alias_personalizado_actualiza_cuentas_y_perfil(self):
        project = self.root / ".claude" / "projects" / "demo"
        project.mkdir(parents=True)
        now = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        line = json.dumps({
            "timestamp": now, "sessionId": "s1", "cwd": "/tmp/demo", "uuid": "u1",
            "message": {"id": "m1", "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 100, "output_tokens": 50,
                                  "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}},
        })
        (project / "s1.jsonl").write_text(line + "\n", encoding="utf-8")
        (self.root / ".claude.json").write_text(json.dumps({
            "oauthAccount": {"accountUuid": "acc-42", "emailAddress": "ana@ejemplo.invalid"}
        }), encoding="utf-8")

        key = state.tile_key("claude", "acc-42")
        state.set_tile_alias(key, "Personalizado")
        profiles = app.claude_profiles()
        records, accounts = app.claude_records(profiles)
        self.assertEqual(accounts[0]["name"], "Personalizado")
        self.assertEqual(records[0][2], "Claude · Personalizado")
        prof = app.profile_summary((records,))
        self.assertEqual(prof["streams"][0]["name"], "Claude · Personalizado")


class NotificacionesProactivas(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.multiple(
            app,
            DATA=self.root,
            STATE_FILE=self.root / ".ai-usage-state.json",
            SNAPSHOT={"body": None, "bar": None, "at": 0.0},
            _inflight=None,
        )
        env.start()
        self.addCleanup(env.stop)
        notifications.reset_notifications()

    def _tile(self, used: float, resets: str = "2026-12-21T18:00:00Z", *, key="claude:111111111111",
              name="Claude · Trabajo", forecast=None, **extra):
        win = {"label": "5 hours", "windowSeconds": 18000, "usedPercent": used, "resetsAt": resets}
        if forecast is not None:
            win["forecast"] = forecast
        tile = {"name": name, "key": key, "status": "ok", "windows": [win]}
        tile.update(extra)
        return tile

    def test_sin_spam_al_arrancar_y_alerta_al_bajar_con_deduplicacion(self):
        engine = notifications.NotificationEngine()
        t0 = 1_766_270_000.0
        # Arranque con cuota ya baja: establece línea base, sin alertas.
        self.assertEqual(engine.evaluate([self._tile(90.0)], now=t0), [])
        # Siguiente lectura en la misma ventana ya baja: sigue sin duplicar.
        self.assertEqual(engine.evaluate([self._tile(92.0)], now=t0 + 60), [])

        # Otra tarjeta sana en arranque que luego cae por debajo del 20 % libre.
        engine2 = notifications.NotificationEngine()
        self.assertEqual(engine2.evaluate([self._tile(40.0)], now=t0), [])
        exhausts = utils.iso(dt.datetime.fromtimestamp(t0 + 25 * 60, dt.timezone.utc))
        alerts = engine2.evaluate([self._tile(85.0, forecast={"exhaustsAt": exhausts})], now=t0 + 60)
        self.assertEqual(len(alerts), 1)
        alert = alerts[0]
        self.assertEqual(alert["type"], "low")
        self.assertEqual(len(alert["id"]), 16)
        self.assertEqual(alert["tileKey"], "claude:111111111111")
        self.assertEqual(alert["provider"], "Claude · Trabajo")
        self.assertEqual(alert["windowLabel"], "5 hours")
        self.assertEqual(alert["remainingPercent"], 15)
        self.assertEqual(alert["exhaustsInMinutes"], 24)
        self.assertIn("cuota baja", alert["title"]["es"])
        self.assertIn("low quota", alert["title"]["en"])
        self.assertIn("~24 min", alert["body"]["es"])
        self.assertIn("~24m", alert["body"]["en"])

        # Jitter de 30 s en resetsAt no dispara un duplicado.
        alerts_again = engine2.evaluate([self._tile(88.0, resets="2026-12-21T18:00:30Z")], now=t0 + 120)
        self.assertEqual(len(alerts_again), 1)

    def test_recuperacion_tras_reinicio_y_respeto_de_preferencias(self):
        engine = notifications.NotificationEngine()
        t0 = 1_766_270_000.0
        # Aunque el umbral sea 5 %, llegar al >=90 % usado cuenta para detectar el reinicio.
        self.assertEqual(engine.evaluate([self._tile(91.0, resets="2026-12-21T18:00:00Z")],
                                         low_percent=5, now=t0), [])
        alerts = engine.evaluate([self._tile(5.0, resets="2026-12-21T23:00:00Z")],
                                 low_percent=5, notify_reset=True, now=t0 + 3600)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["type"], "reset")
        self.assertEqual(alerts[0]["remainingPercent"], 95)
        self.assertIsNone(alerts[0]["exhaustsInMinutes"])
        self.assertIn("reiniciada", alerts[0]["title"]["es"])
        self.assertIn("quota reset", alerts[0]["title"]["en"])

        # Sin duplicar reset en la misma ventana.
        alerts2 = engine.evaluate([self._tile(2.0, resets="2026-12-21T23:00:10Z")],
                                  low_percent=5, notify_reset=True, now=t0 + 3660)
        self.assertEqual(len(alerts2), 1)

        # Con notifyReset=False no se emite aviso de reinicio.
        engine_no_reset = notifications.NotificationEngine()
        engine_no_reset.evaluate([self._tile(92.0, resets="2026-12-21T18:00:00Z")], now=t0)
        self.assertEqual(engine_no_reset.evaluate([self._tile(0.0, resets="2026-12-21T23:00:00Z")],
                                                  notify_reset=False, now=t0 + 3600), [])

        # Con notifyEnabled=False no se emiten alertas nuevas.
        engine_off = notifications.NotificationEngine()
        engine_off.evaluate([self._tile(30.0)], notify_enabled=False, now=t0)
        self.assertEqual(engine_off.evaluate([self._tile(95.0)], notify_enabled=False, now=t0 + 60), [])

    def test_excluye_tarjetas_ocultas_stale_offline_pausadas_y_app(self):
        engine = notifications.NotificationEngine()
        t0 = 1_766_270_000.0
        engine.evaluate([self._tile(20.0)], now=t0)
        ignored = [
            self._tile(95.0, key="claude:hidden"),
            self._tile(95.0, key="claude:stale", stale=True),
            self._tile(95.0, key="claude:offline", offline=True),
            self._tile(95.0, key="claude:cached", cachedAt="2026-12-21T10:00:00Z"),
            self._tile(95.0, key="claude:paused", status="paused"),
            self._tile(95.0, key="claude:err", status="error"),
            self._tile(95.0, key="gemini-app", layout="app"),
        ]
        self.assertEqual(engine.evaluate(ignored, hidden_tiles=["claude:hidden"], now=t0 + 60), [])

    def test_arranque_con_proveedores_pendientes_no_avisa_de_cuota_ya_baja(self):
        engine = notifications.NotificationEngine()
        t0 = 1_766_270_000.0
        # Primera publicación: aún falta un proveedor lento.
        self.assertEqual(engine.evaluate([self._tile(20.0)], now=t0, settling=True), [])
        # Llega ya en cuota baja: forma parte de la línea base del arranque, no es una caída nueva.
        late = self._tile(95.0, key="antigravity", name="Antigravity")
        self.assertEqual(engine.evaluate([self._tile(20.0), late], now=t0 + 2), [])
        # A partir de ahí, una caída real sí avisa.
        alerts = engine.evaluate([self._tile(96.0), late], now=t0 + 60)
        self.assertEqual([a["type"] for a in alerts], ["low"])

    def test_limita_alertas_de_sesion_al_maximo(self):
        engine = notifications.NotificationEngine()
        t0 = 1_766_270_000.0
        engine.evaluate([], now=t0)
        tiles = [self._tile(90.0, key=f"claude:{i:012d}", name=f"Claude · C{i}") for i in range(25)]
        alerts = engine.evaluate(tiles, now=t0 + 60)
        self.assertEqual(len(alerts), notifications.MAX_SESSION_ALERTS)
        self.assertEqual(alerts[-1]["provider"], "Claude · C24")

    def test_compact_y_usage_exponen_alerts_notifyEnabled_y_lang(self):
        server = _start_server(self)
        t0 = 1_766_270_000.0
        sample = {
            "refreshedAt": "2026-12-21T12:00:00Z",
            "providers": [self._tile(50.0)],
            "hiddenTiles": [],
        }
        with patch.object(app, "collect", return_value=dict(sample)):
            app.refresh()
        sample["providers"] = [self._tile(85.0)]
        with patch.object(app, "collect", return_value=dict(sample)):
            app.refresh()

        # Legado ?bar=1 sigue devolviendo array JSON puro.
        status, _, raw_bar = _request(server, "/api/usage?bar=1", token=server.capability)
        self.assertEqual(status, 200)
        bar_data = json.loads(raw_bar)
        self.assertIsInstance(bar_data, list)
        self.assertEqual(bar_data[0]["remaining"], 15.0)

        # ?compact=1 devuelve el objeto con bar, notifyEnabled, lang y alerts.
        status, _, raw_compact = _request(server, "/api/usage?compact=1", token=server.capability)
        self.assertEqual(status, 200)
        compact = json.loads(raw_compact)
        self.assertEqual(compact["bar"], bar_data)
        self.assertTrue(compact["notifyEnabled"])
        self.assertEqual(compact["lang"], "auto")
        self.assertEqual(len(compact["alerts"]), 1)
        self.assertEqual(compact["alerts"][0]["type"], "low")

        # Cambiar preferencias se refleja de inmediato en ?compact=1.
        _request(server, "/api/prefs", method="POST",
                 body={"name": "lang", "value": "en"}, token=server.capability)
        _request(server, "/api/prefs", method="POST",
                 body={"name": "notifyEnabled", "value": False}, token=server.capability)
        status, _, raw_compact2 = _request(server, "/api/usage?compact=1", token=server.capability)
        self.assertEqual(status, 200)
        compact2 = json.loads(raw_compact2)
        self.assertFalse(compact2["notifyEnabled"])
        self.assertEqual(compact2["lang"], "en")

        # Full /api/usage también incluye alerts, notifyEnabled y lang.
        status, _, raw_full = _request(server, "/api/usage", token=server.capability)
        self.assertEqual(status, 200)
        full = json.loads(raw_full)
        self.assertIn("alerts", full)
        self.assertIn("notifyEnabled", full)
        self.assertIn("lang", full)
        self.assertEqual(len(full["alerts"]), 1)

        # Con refresco en curso y wait=1, compact=1 responde 202 + X-ChosToken-Updating: 1.
        class _SlowEvent:
            def wait(self, timeout=None):
                return False

        with patch.object(srv, "_inflight", _SlowEvent()):
            status, headers, _ = _request(server, "/api/usage?compact=1&wait=1", token=server.capability)
            self.assertEqual(status, 202)
            self.assertEqual(headers.get("X-ChosToken-Updating"), "1")


class ActivosEstaticosWeb(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "ai_usage.py").write_text("# secreto\n", encoding="utf-8")
        web = self.root / "web"
        (web / "css").mkdir(parents=True)
        (web / "js").mkdir(parents=True)
        (web / "css" / "tokens.css").write_text(":root { --bg: #000; }\n", encoding="utf-8")
        (web / "js" / "app.js").write_text("export const ok = true;\n", encoding="utf-8")
        (web / "js" / "secret.py").write_text("print('no')\n", encoding="utf-8")
        (web / ".hidden.js").write_text("export const h = 1;\n", encoding="utf-8")
        try:
            (web / "js" / "escape.js").symlink_to(self.root / "ai_usage.py")
            self.has_symlink = True
        except OSError:
            self.has_symlink = False
        env = patch.multiple(app, HERE=self.root, DATA=self.root)
        env.start()
        self.addCleanup(env.stop)

    def test_sirve_activos_permitidos_con_mime_y_no_store(self):
        server = _start_server(self)
        status, headers, body = _request(server, "/web/css/tokens.css")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "text/css; charset=utf-8")
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertIn(b"--bg", body)

        status, headers, body = _request(server, "/web/js/app.js")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/javascript; charset=utf-8")
        self.assertIn(b"export const ok", body)

        # Archivo inexistente con extensión válida -> 404.
        status, _, _ = _request(server, "/web/js/inexistente.js")
        self.assertEqual(status, 404)

    def test_bloquea_traversal_extensiones_enlaces_y_host_ajeno(self):
        server = _start_server(self)
        for bad_path in (
            "/web/../ai_usage.py",
            "/web/%2e%2e/ai_usage.py",
            "/web/js/../../ai_usage.py",
            "/web/..%5cai_usage.py",
            "/web/js/secret.py",
            "/web/.hidden.js",
            "/web/",
        ):
            status, _, body = _request(server, bad_path)
            self.assertIn(status, (403, 404), bad_path)
            self.assertNotIn(b"# secreto", body, bad_path)

        if self.has_symlink:
            status, _, body = _request(server, "/web/js/escape.js")
            self.assertEqual(status, 403)
            self.assertNotIn(b"# secreto", body)

        status, _, _ = _request(server, "/web/js/app.js", host="evil.example:8787")
        self.assertEqual(status, 403)

    def test_configurador_obs_se_carga_dentro_del_panel(self):
        overlay = self.root / "web" / "obs"
        overlay.mkdir()
        (overlay / "index.html").write_text("<h1>Overlay para OBS</h1>", encoding="utf-8")
        server = _start_server(self)
        status, headers, body = _request(server, "/overlay-obs?integrado=1")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        self.assertIn("frame-ancestors 'self'", headers["Content-Security-Policy"])
        self.assertIn(b"Overlay para OBS", body)
        self.assertIn("web/obs/index.html", pack.panel_files(self.root))


class EmpaquetadoYModularidad(unittest.TestCase):
    def test_distribuir_empaqueta_chostoken_y_web_y_tolera_web_ausente(self):
        self.assertIn("chostoken/__init__.py", pack.PANEL)
        self.assertIn("chostoken/server.py", pack.PANEL)
        self.assertIn("chostoken/notifications.py", pack.PANEL)
        self.assertIn("chostoken/providers/claude.py", pack.PANEL)
        for path in pack.PANEL:
            self.assertIn(path, pack.PROJECT_FILES)

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            (src / "chostoken" / "providers").mkdir(parents=True)
            (src / "chostoken" / "__init__.py").write_text("", encoding="utf-8")
            (src / "chostoken" / "providers" / "claude.py").write_text("", encoding="utf-8")
            (src / "chostoken" / "__pycache__").mkdir()
            (src / "chostoken" / "__pycache__" / "x.pyc").write_bytes(b"pyc")
            # Sin carpeta web/ no falla.
            without_web = pack.panel_files(src)
            self.assertIn("chostoken/__init__.py", without_web)
            self.assertIn("chostoken/providers/claude.py", without_web)
            self.assertFalse(any("__pycache__" in p for p in without_web))

            # Con web/ incluye css/js/png/svg/json e ignora otros archivos.
            (src / "web" / "css").mkdir(parents=True)
            (src / "web" / "js").mkdir(parents=True)
            (src / "web" / "css" / "tokens.css").write_text("", encoding="utf-8")
            (src / "web" / "js" / "app.js").write_text("", encoding="utf-8")
            (src / "web" / "logo.svg").write_text("<svg/>", encoding="utf-8")
            (src / "web" / "ignored.txt").write_text("no", encoding="utf-8")
            with_web = pack.panel_files(src)
            self.assertIn("web/css/tokens.css", with_web)
            self.assertIn("web/js/app.js", with_web)
            self.assertIn("web/logo.svg", with_web)
            self.assertNotIn("web/ignored.txt", with_web)

    def test_instalador_limpia_chostoken_y_web_al_actualizar(self):
        script = (pack.ROOT / "windows/instalador.iss").read_text(encoding="utf-8-sig")
        self.assertIn(r'Type: filesandordirs; Name: "{app}\chostoken"', script)
        self.assertIn(r'Type: filesandordirs; Name: "{app}\web"', script)

    def test_paquete_no_importa_modulos_excluidos_ni_externos(self):
        root = Path(app.__file__).resolve().parent
        files = [root / "ai_usage.py", *sorted((root / "chostoken").rglob("*.py"))]
        for path in files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertNotIn(top, pack.STDLIB_EXCLUDE, f"{path}: {top}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    self.assertNotIn(top, pack.STDLIB_EXCLUDE, f"{path}: {top}")


class OptimizacionesNucleo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state_file = self.root / ".ai-usage-state.json"

    def test_update_state_many_y_cache_load_state(self):
        with patch.object(state, "STATE_FILE", self.state_file):
            state._invalidate_state_cache()
            self.assertTrue(state.update_state_many({"currency": "USD", "lang": "en"}))
            loaded = state.load_state()
            self.assertEqual(loaded["currency"], "USD")
            self.assertEqual(loaded["lang"], "en")
            # Mutar la copia devuelta no corrompe la caché interna.
            loaded["currency"] = "JPY"
            self.assertEqual(state.load_state()["currency"], "USD")
            # Actualizar solo una sección preserva las demás e invalida la caché.
            self.assertTrue(state.update_state_many({"period": "7"}, {"hiddenTiles": lambda prev: ["claude:a"]}))
            after = state.load_state()
            self.assertEqual(after["currency"], "USD")
            self.assertEqual(after["period"], "7")
            self.assertEqual(after["hiddenTiles"], ["claude:a"])
            # Modo solo lectura no modifica el archivo.
            with patch.object(state, "_state_read_only", True):
                self.assertTrue(state.update_state_many({"currency": "GBP"}))
            self.assertEqual(state.load_state()["currency"], "USD")

    def test_snapshots_document_retiene_panel_y_profile_sin_eviccion_mutua(self):
        from chostoken import snapshots
        doc = snapshots.Document({"spend": {"days": []}, "profile": {"streams": []}, "lang": "es"})
        panel_bytes = doc.bytes("panel")
        profile_bytes = doc.bytes("profile")
        self.assertIn("panel", doc.cached)
        self.assertIn("profile", doc.cached)
        self.assertIs(doc.bytes("panel"), panel_bytes)
        self.assertIs(doc.bytes("profile"), profile_bytes)
        full_bytes = doc.bytes("full")
        self.assertEqual(list(doc.cached.keys()), ["full"])
        self.assertIn(b'"spend"', full_bytes)

    def test_pricing_suffix_index_resuelve_unico_y_rechaza_ambiguo(self):
        from chostoken import pricing
        table = {
            "reseller-a/model-unique": (1e-6, 2e-6, None, None, None),
            "reseller-a/model-ambig": (1e-6, 2e-6, None, None, None),
            "reseller-b/model-ambig": (3e-6, 4e-6, None, None, None),
        }
        with patch.dict(pricing.PRICES, {"table": table}):
            with patch.object(pricing, "_rate_memo", {}), patch.object(pricing, "_suffix_index", pricing._build_suffix_index(table)):
                self.assertEqual(pricing.rates_for("model-unique"), (1e-6, 2e-6, None, None, None))
                self.assertIsNone(pricing.rates_for("model-ambig"))

    def test_static_assets_etag_cache(self):
        from chostoken import static_assets
        asset = self.root / "sample.js"
        asset.write_text("export const x = 1;\n", encoding="utf-8")
        raw1, etag1 = static_assets.read_cached_asset(asset)
        raw2, etag2 = static_assets.read_cached_asset(asset)
        self.assertEqual(raw1, raw2)
        self.assertEqual(etag1, etag2)

    def test_obs_project_acepta_low_percent_sin_leer_estado(self):
        from chostoken import obs
        with patch.object(state, "get_pref", side_effect=AssertionError("no debe leer disco")):
            view = obs.project({"refreshedAt": "2026-12-21T12:00:00Z", "tools": [], "providers": []}, low_percent=15)
        self.assertEqual(view["lowPercent"], 15)


if __name__ == "__main__":
    unittest.main()
