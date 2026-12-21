"""Pruebas unitarias para las nuevas funciones: exportación, backup, horas de silencio,
cuota desperdiciada, HTTP/1.1 + caché estática, Stream Deck, reordenación y proyectos ampliados."""

from __future__ import annotations

import datetime as dt
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import ai_usage as app
from chostoken import exports, notifications, obs, pricing, profile, server, snapshots, state, utils


def _start_server(case: unittest.TestCase):
    srv = server.LocalHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
    thread.start()
    case.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
    return srv


def _http(srv, method: str, path: str, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
    try:
        hdrs = dict(headers or {})
        if body is not None and "Content-Type" not in hdrs:
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, dict(resp.getheaders()), data, resp.version
    finally:
        conn.close()


class NuevasFuncionesBackend(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="chostoken-new-")
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "datos"
        self.data_dir.mkdir()
        self._patches = [
            patch.object(utils, "DATA", self.data_dir),
            patch.object(state, "STATE_FILE", self.data_dir / ".ai-usage-state.json"),
            patch.object(profile, "PROFILE_FILE", self.data_dir / ".perfil.json"),
        ]
        for p in self._patches:
            p.start()
        state._tile_buffer = None
        state._tile_dirty = False
        state._quota_history = None
        state._quota_daily = None
        state._quota_resets = None
        state._quota_daily_dirty = False
        state._quota_resets_dirty = False
        notifications.reset_notifications()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def test_version_unica_fuente_sin_duplicar(self):
        utils_src = (utils.HERE / "chostoken" / "utils.py").read_text(encoding="utf-8")
        self.assertNotIn(f'VERSION = "{app.VERSION}"', utils_src)
        self.assertEqual(utils.VERSION, app.VERSION)

    def test_redact_home_oculta_usuario(self):
        self.assertEqual(utils.redact_home("/Users/alice/proyectos/cliente"), "~/proyectos/cliente")
        self.assertEqual(utils.redact_home("/home/bob/code"), "~/code")
        self.assertEqual(utils.redact_home(r"C:\Users\carol\repo"), r"~\repo")

    def test_horas_de_silencio_cruce_medianoche_y_mismo_dia(self):
        # 23:30 local
        t_late = dt.datetime(2026, 12, 21, 23, 30).timestamp()
        t_early = dt.datetime(2026, 12, 22, 7, 15).timestamp()
        t_day = dt.datetime(2026, 12, 21, 14, 0).timestamp()
        self.assertTrue(notifications.is_quiet_hours(t_late, True, "23:00", "08:00"))
        self.assertTrue(notifications.is_quiet_hours(t_early, True, "23:00", "08:00"))
        self.assertFalse(notifications.is_quiet_hours(t_day, True, "23:00", "08:00"))
        self.assertFalse(notifications.is_quiet_hours(t_late, False, "23:00", "08:00"))
        self.assertTrue(notifications.is_quiet_hours(t_day, True, "13:00", "15:00"))

        # Durante horas de silencio no se emiten alertas nuevas
        engine = notifications.NotificationEngine()
        base_tile = [{"key": "claude:a", "name": "Claude", "status": "ok",
                      "windows": [{"label": "5 hours", "windowSeconds": 18000, "usedPercent": 40, "resetsAt": "2026-12-22T02:00:00Z"}]}]
        low_tile = [{"key": "claude:a", "name": "Claude", "status": "ok",
                     "windows": [{"label": "5 hours", "windowSeconds": 18000, "usedPercent": 90, "resetsAt": "2026-12-22T02:00:00Z"}]}]
        engine.evaluate(base_tile, notify_enabled=True, low_percent=20, quiet_enabled=True, quiet_start="23:00", quiet_end="08:00", now=t_late)
        alerts = engine.evaluate(low_tile, notify_enabled=True, low_percent=20, quiet_enabled=True, quiet_start="23:00", quiet_end="08:00", now=t_late + 60)
        self.assertEqual(alerts, [])

    def test_cuota_desperdiciada_al_reiniciarse_ventana(self):
        tile = {"key": "claude:x", "name": "Claude · Trabajo", "status": "ok",
                "windows": [{"label": "weekly", "windowSeconds": 604800, "usedPercent": 40.0, "resetsAt": "2026-12-20T12:00:00Z"}]}
        t0 = dt.datetime(2026, 12, 20, 11, 0, tzinfo=dt.timezone.utc).timestamp()
        state.forecast_windows([tile], now=t0)
        # Se reinicia la ventana con nuevo resetsAt y usedPercent bajo
        tile["windows"][0]["usedPercent"] = 5.0
        tile["windows"][0]["resetsAt"] = "2026-12-27T12:00:00Z"
        state.forecast_windows([tile], now=t0 + 4000)
        resets = state.quota_resets_by_tile([tile])
        self.assertIn("Claude · Trabajo", resets)
        self.assertEqual(resets["Claude · Trabajo"][0]["used"], 40.0)
        self.assertEqual(resets["Claude · Trabajo"][0]["wasted"], 60.0)
        self.assertFalse(resets["Claude · Trabajo"][0]["hitLimit"])

    def test_proyectos_index_gemini_y_modelos_legibles(self):
        today = dt.date.today().isoformat()
        old_day = (dt.date.today() - dt.timedelta(days=45)).isoformat()
        rows = [
            (today, "anthropic", "Claude Code", "claude-sonnet-4-5-20250929", 500, "/Users/demo/app-claude", 0.05, (1.0, 1.0, 2.0), (1700000000, "s1", (100, 50, 300, 50), False)),
            (today, "gemini", "Gemini CLI", "gemini-2.5-pro", 300, "/Users/demo/app-gemini", 0.02, (0.5, 0.5, 1.0), (1700000100, "s2", (200, 100, 0, 0), False)),
            (old_day, "openai", "Codex", "gpt-5-codex", 800, "/Users/demo/app-viejo", 0.04, (0.8, 0.8, 1.6), (1695000000, "s3", (400, 400, 0, 0), False)),
        ]
        summary = server.usage_summary([rows])
        self.assertIn("gemini", summary["projectsByTool"])
        self.assertEqual(summary["projectsByTool"]["gemini"][0]["name"], "app-gemini")
        # Modelo legible, no en crudo
        self.assertEqual(summary["projectsByTool"]["claude"][0]["models"], ["Sonnet 4.5"])
        # projectsIndex incluye también el proyecto de hace 45 días
        names_all = {p["name"] for p in summary["projectsIndex"]}
        self.assertEqual(names_all, {"app-claude", "app-gemini", "app-viejo"})
        # Nunca contiene rutas con /Users/demo
        self.assertNotIn("/Users/demo", json.dumps(summary["projectsIndex"]))

    def test_http11_cache_estatica_versionada_y_etag_304(self):
        srv = _start_server(self)
        status, headers, body, version = _http(srv, "GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(version, 11)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        html = body.decode("utf-8")
        self.assertIn('<script type="importmap">', html)
        self.assertIn("/web/css/tokens.css?v=", html)

        # Con ?v= se cachea como immutable + ETag; If-None-Match devuelve 304
        status, headers, _, _ = _http(srv, "GET", "/web/css/tokens.css?v=testrev")
        self.assertEqual(status, 200)
        self.assertIn("immutable", headers.get("Cache-Control", ""))
        etag = headers.get("ETag")
        self.assertTrue(etag)
        status304, _, body304, _ = _http(srv, "GET", "/web/css/tokens.css?v=testrev", headers={"If-None-Match": etag})
        self.assertEqual(status304, 304)
        self.assertEqual(body304, b"")

        # /api/* mantiene no-store
        status_api, hdr_api, _, _ = _http(srv, "GET", "/api/prefs", headers={"X-ChosToken": srv.capability})
        self.assertEqual(status_api, 200)
        self.assertEqual(hdr_api.get("Cache-Control"), "no-store")

    def test_export_csv_json_y_proteccion_formulas(self):
        today = dt.date.today().isoformat()
        fake_data = {
            "spend": {"days": [{"date": today, "providers": [{"provider": "anthropic", "tokens": 1000}]}]},
            "cost": {"byDay": {today: 1.25}, "usdEur": 0.92, "rates": {"USD": 1.0, "EUR": 0.92, "GBP": 0.79}},
            "impact": {"byDay": {today: {"wh": 2.5, "waterDirectMl": 1.1, "waterTotalMl": 3.4}}},
            "projectsIndex": [{"name": "=CMD()", "byDay": {today: [1000, 1.25, 0, 500, 500, 0, 0]},
                               "tools": [{"tool": "Claude Code", "tokens": 1000}], "models": ["Sonnet 4.5"], "last": today}],
            "profile": {"streams": []},
        }
        csv_raw, mime, fname = exports.export_data(fake_data, "projects", "csv", currency="GBP")
        self.assertIn("text/csv", mime)
        self.assertTrue(fname.endswith(".csv"))
        text = csv_raw.decode("utf-8-sig")
        # Fórmula neutralizada con comilla simple
        self.assertIn("'=CMD()", text)
        self.assertNotIn("@", text)

        json_raw, jmime, _ = exports.export_data(fake_data, "all", "json", currency="GBP")
        self.assertIn("application/json", jmime)
        parsed = json.loads(json_raw.decode("utf-8"))
        self.assertEqual(parsed["currency"], "GBP")
        self.assertEqual(len(parsed["daily"]), 1)

    def test_backup_export_import_y_validacion(self):
        srv = _start_server(self)
        auth = {"X-ChosToken": srv.capability}
        state.save_state("currency", "GBP")
        state.save_state("quietHoursEnabled", True)
        state.set_tile_alias("claude:abc", "Trabajo")
        profile.save_profile({"name": "Elena", "handle": "elena"})

        status, _, body, _ = _http(srv, "GET", "/api/backup", headers=auth)
        self.assertEqual(status, 200)
        bundle = json.loads(body.decode("utf-8"))
        self.assertEqual(bundle["format"], "chostoken-backup")
        self.assertEqual(bundle["state"]["prefs"]["currency"], "GBP")
        self.assertEqual(bundle["state"]["tileAliases"]["claude:abc"], "Trabajo")
        self.assertNotIn("@", body.decode("utf-8"))

        # Rechaza copias con correos
        bad_bundle = json.loads(body.decode("utf-8"))
        bad_bundle["profile"]["name"] = "a@b.com"
        status_bad, _, _, _ = _http(srv, "POST", "/api/backup", headers=auth, body=json.dumps(bad_bundle))
        self.assertEqual(status_bad, 400)

        # Limpia y restaura
        state.save_state("currency", "EUR")
        status_ok, _, res_ok, _ = _http(srv, "POST", "/api/backup", headers=auth, body=body)
        self.assertEqual(status_ok, 200)
        self.assertTrue(json.loads(res_ok)["ok"])
        self.assertEqual(state.get_pref("currency"), "GBP")

    def test_tiles_reorder_pin_y_streamdeck(self):
        srv = _start_server(self)
        auth = {"X-ChosToken": srv.capability}
        st1, _, b1, _ = _http(srv, "POST", "/api/tiles", headers=auth,
                              body=json.dumps({"action": "reorder", "order": ["codex:1", "claude:1"]}))
        self.assertEqual(st1, 200)
        self.assertEqual(json.loads(b1)["tileOrder"], ["codex:1", "claude:1"])

        st2, _, b2, _ = _http(srv, "POST", "/api/tiles", headers=auth,
                              body=json.dumps({"action": "pin", "name": "codex:1"}))
        self.assertEqual(st2, 200)
        self.assertEqual(json.loads(b2)["pinnedTiles"], ["codex:1"])

        # Stream Deck exige capacidad válida y devuelve JSON + SVG
        st_deny, _, _, _ = _http(srv, "GET", "/api/streamdeck/feed?tools=claude&metrics=short")
        self.assertEqual(st_deny, 403)
        issued = srv.overlay_link.issue(scope=(("claude",), ("short",)))
        cap = issued["capability"]
        st_sd, _, b_sd, _ = _http(srv, "GET", f"/api/streamdeck/feed?tools=claude&metrics=short&tool=claude&window=short&key={cap}")
        self.assertEqual(st_sd, 200)
        sd_json = json.loads(b_sd)
        self.assertIn("title", sd_json)
        self.assertIn("color", sd_json)

        st_svg, hdr_svg, b_svg, _ = _http(srv, "GET", f"/api/streamdeck/icon.svg?tools=claude&metrics=short&tool=claude&window=short&key={cap}")
        self.assertEqual(st_svg, 200)
        self.assertIn("image/svg+xml", hdr_svg.get("Content-Type", ""))
        self.assertIn(b"<svg", b_svg)


if __name__ == "__main__":
    unittest.main()
