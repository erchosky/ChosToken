"""Verifica el overlay de OBS exclusivamente con datos ficticios."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from chostoken import obs, server, utils


def tool(name, today, amount, priced=0, unpriced=0):
    return {"tool": name, "today": today, "costToday": amount,
            "pricedTokensToday": priced, "unpricedTokensToday": unpriced}


def tile(key, used, stamp, **attrs):
    return {"key": key, "status": "ok", "name": "Alias privado ficticio",
            "windows": [{"windowSeconds": 18_000, "usedPercent": used, "resetsAt": stamp}], **attrs}


class ObsProjection(unittest.TestCase):
    def test_solo_totales_y_cobertura_no_confunde_cero_con_desconocido(self):
        data = {"refreshedAt": "2026-03-01T10:00:00Z",
                "tools": [tool("Claude Code", 60, 2.5, 60), tool("Claude Desktop", 40, None, unpriced=40),
                          tool("Codex", 50, 0, unpriced=50), tool("Codex IDE", 0, 0),
                          tool("Antigravity", 20, 0, 20), tool("Gemini CLI", 900, 17, 900)],
                "cost": {"usdEur": .92}, "profile": {"name": "Alias ficticio"},
                "projects": [{"name": "Proyecto ficticio"}]}
        projected = obs.project(data)
        self.assertEqual(set(projected), {"status", "refreshedAt", "usdEur", "fxRates", "lowPercent", "tools"})
        self.assertEqual(set(projected["tools"]), set(obs.SERVICES))
        self.assertIsNone(projected["usdEur"])
        rows = projected["tools"]
        self.assertEqual((rows["claude"]["tokens"], rows["claude"]["apiUsd"], rows["claude"]["apiPartial"]),
                         (100, 2.5, True))
        self.assertEqual((rows["codex"]["tokens"], rows["codex"]["apiUsd"], rows["codex"]["apiPartial"]),
                         (50, None, False))
        self.assertEqual((rows["antigravity"]["tokens"], rows["antigravity"]["apiUsd"]), (20, 0))
        encoded = json.dumps(projected)
        for private in ("Proyecto", "Alias", "Gemini CLI", "Claude Desktop"):
            self.assertNotIn(private, encoded)
        data["cost"]["fxDate"] = "2026-03-01"
        self.assertEqual(obs.project(data)["usdEur"], .92)

    def test_menor_cuota_visible_vigente_con_su_reinicio(self):
        stamp = "2026-03-01T14:00:00Z"
        data = {"refreshedAt": "2026-03-01T10:00:00Z",
                "providers": [tile("claude:liveA", 44, stamp), tile("claude:liveB", 75, "2026-03-01T11:00:00Z"),
                              tile("claude:cached", 98, stamp, stale=True), tile("claude:hidden", 99, stamp),
                              tile("codex:old", 57, "2026-03-01T09:00:00Z", cachedAt=stamp)],
                "hiddenTiles": ["claude:hidden"]}
        projected = obs.project(data)["tools"]
        self.assertEqual(projected["claude"]["short"], {"remaining": 25, "resetsAt": "2026-03-01T11:00:00Z"})
        self.assertEqual(projected["claude"]["status"], "ok")
        self.assertIsNone(projected["claude"]["weekly"])
        self.assertEqual(projected["codex"]["status"], "stale")
        self.assertEqual(projected["antigravity"]["status"], "unavailable")
        self.assertIsNone(projected["antigravity"]["tokens"])


class ObsLinkAndFeed(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        data = patch.object(utils, "DATA", Path(temp.name))
        data.start()
        self.addCleanup(data.stop)

    def test_enlace_persiste_mismo_puerto_y_cambia_al_rotar_o_colisionar(self):
        original = obs.Link(15000)
        first = original.issue()
        self.assertEqual(obs.load_link()[0], 15000)
        self.assertNotEqual(obs.load_link()[1], first["capability"])
        self.assertEqual(obs.Link(15000).issue(), first)
        other = obs.Link(15001)
        self.assertFalse(other.accepts(first["capability"]))
        replaced = other.issue()
        self.assertTrue(replaced["portChanged"])
        self.assertNotEqual(replaced["capability"], first["capability"])
        rotated = other.issue(rotate=True)
        self.assertFalse(other.accepts(replaced["capability"]))
        self.assertTrue(other.accepts(rotated["capability"]))

    def test_preset_limita_campos_y_permanece_tras_reiniciar(self):
        token_only = obs.scope_from_payload({"tools":["codex"], "metrics":["tokens"]})
        reset_only = obs.scope_from_query({"tools":["codex"], "metrics":["reset"]})
        link = obs.Link(15000)
        first = link.issue(scope=token_only)["capability"]
        self.assertTrue(obs.Link(15000).accepts(first, token_only))
        self.assertFalse(link.accepts(first, reset_only))
        self.assertNotEqual(first, link.issue(scope=reset_only)["capability"])
        link.issue(rotate=True)
        self.assertFalse(link.accepts(first, token_only))
        original = obs.project({"tools":[tool("Codex", 4, .1, 4)], "providers":[
            tile("codex:example", 29, "2036-01-01T10:00:00Z")]})
        view = obs.filter_scope(original, token_only)
        self.assertEqual(view["tools"], {"codex":{"tokens":4, "status":"ok"}})
        self.assertNotIn("usdEur", view)
        remaining = obs.filter_scope(original, reset_only)["tools"]["codex"]["short"]
        self.assertEqual(set(remaining), {"resetsAt"})
        self.assertEqual(original["tools"]["codex"]["short"]["remaining"],71)
        empty = obs.filter_scope(original, obs.scope_from_query({"tools":["claude"],"metrics":[""]}))
        self.assertEqual(empty["tools"], {"claude":{"status":"unavailable"}})

    def test_migracion_de_enlace_previo_reutiliza_puerto_no_credencial(self):
        old = "a" * 64
        (utils.DATA / obs.LINK_FILE).write_text(json.dumps({"port":15432,"capability":old}))
        self.assertEqual(obs.load_link(), (15432, None))
        link = obs.Link(15432)
        self.assertFalse(link.accepts(old))
        self.assertNotEqual(link.issue()["capability"], old)
        self.assertFalse(link.accepts(old))
        self.assertEqual(obs.load_link()[0], 15432)

    def start_server(self):
        local = server.LocalHTTPServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(local.server_close)
        self.addCleanup(local.shutdown)
        threading.Thread(target=local.serve_forever, kwargs={"poll_interval": .025}, daemon=True).start()

        def request(path, headers=None, action=None):
            conn = http.client.HTTPConnection("127.0.0.1", local.server_port, timeout=3)
            try:
                payload = json.dumps({"action": action}).encode() if action else None
                supplied = dict(headers or {})
                if action:
                    supplied["Content-Type"] = "application/json"
                conn.request("POST" if action else "GET", path, payload, supplied)
                reply = conn.getresponse()
                body = reply.read()
                result = json.loads(body) if body and reply.getheader("Content-Type") == "application/json" else None
                return reply.status, result
            finally:
                conn.close()

        master = {"X-ChosToken": local.capability}
        code, link = request("/api/overlay-obs/link", master, "ensure")
        self.assertEqual(code, 200)
        self.assertNotEqual(link["capability"], local.capability)
        overlay = {"X-ChosToken-Overlay": link["capability"]}
        return local, request, master, overlay

    def test_feed_lee_snapshot_sin_refrescar_y_capacidad_separada(self):
        _local, request, master, overlay = self.start_server()
        self.assertEqual(request("/api/overlay-obs/feed", master)[0], 403)
        self.assertEqual(request("/api/overlay-obs/link", overlay, "rotate")[0], 403)
        self.assertEqual(request("/api/prefs", overlay)[0], 403)
        data = obs.project({"tools": [tool("Codex", 123, 1, 123)]})
        with patch.dict(server.SNAPSHOT, {"overlay": data, "at": time.monotonic() - obs.STALE_AFTER - 1}), \
                patch.object(server, "refresh_in_background") as refresh:
            code, projected = request("/api/overlay-obs/feed", overlay)
            self.assertEqual(code, 200)
            self.assertEqual(projected["status"], "stale")
            self.assertEqual(projected["tools"]["codex"]["tokens"], 123)
            refresh.assert_not_called()
        self.assertEqual(request("/api/overlay-obs/link", master, "rotate")[0], 200)
        self.assertEqual(request("/api/overlay-obs/feed", overlay)[0], 403)

    def test_publicacion_real_despierta_sin_nuevo_escaneo_ni_revision_por_segundo(self):
        local, request, _master, overlay = self.start_server()
        source = {"providers": [], "tools": [tool("Codex", 345, 3, 345)]}
        feed = "/api/overlay-obs/feed"
        parked = threading.Event()
        acquire = local.overlay_waiters.acquire

        def mark_wait(*args, **kwargs):
            result = acquire(*args, **kwargs)
            if result:
                parked.set()
            return result

        with patch.object(server, "SNAPSHOT", dict(server.SNAPSHOT, overlay=None, overlay_version=0)), \
                patch.object(server, "collect", return_value=source) as collect, \
                patch.object(server.state, "load_state", return_value={}), \
                patch.object(server.notifications, "evaluate_notifications", return_value=[]), \
                patch.object(utils, "save_disk_cache"), \
                patch.object(local.overlay_waiters, "acquire", side_effect=mark_wait), \
                ThreadPoolExecutor() as threads:
            initial = request(feed, overlay)[1]
            self.assertEqual(initial["status"], "unavailable")
            pending = threads.submit(request, f'{feed}?after={initial["revision"]}', overlay)
            self.assertTrue(parked.wait(1))
            self.assertFalse(pending.done())
            collect.assert_not_called()
            server.refresh()
            code, updated = pending.result(1)
            self.assertEqual(code, 200)
            self.assertEqual(updated["status"], "ok")
            self.assertEqual(updated["tools"]["codex"]["tokens"], 345)
            self.assertNotEqual(updated["revision"], initial["revision"])
            self.assertIsNone(updated["refreshedAt"])  # la revisión no depende de la fecha redondeada
            collect.assert_called_once_with(force=False)
            server.refresh(force=True)
            again = request(f'{feed}?after={updated["revision"]}', overlay)[1]
            self.assertNotEqual(again["revision"], updated["revision"])
            self.assertEqual(again["tools"], updated["tools"])

    def test_espera_acotada_204_y_revocacion_despierta_inmediatamente(self):
        local, request, master, overlay = self.start_server()
        feed = "/api/overlay-obs/feed"
        with patch.object(server, "_OVERLAY_WAIT", .05):
            revision = request(feed, overlay)[1]["revision"]
            self.assertEqual(request(f"{feed}?after={revision}", overlay), (204, None))
        active = threading.Event()
        slots = threading.BoundedSemaphore(1)

        class OneSlot:
            def acquire(self, **kwargs):
                accepted = slots.acquire(**kwargs)
                if accepted:
                    active.set()
                return accepted

            def release(self):
                slots.release()

        with patch.object(local, "overlay_waiters", OneSlot()), ThreadPoolExecutor() as threads:
            pending = threads.submit(request, f"{feed}?after={revision}", overlay)
            self.assertTrue(active.wait(1))
            self.assertEqual(request(f"{feed}?after={revision}", overlay)[0], 429)
            self.assertEqual(request("/api/overlay-obs/link", master, "rotate")[0], 200)
            self.assertEqual(pending.result(1)[0], 403)

    def test_edad_del_snapshot_despierta_sin_cambiar_datos(self):
        _local, request, _master, overlay = self.start_server()
        feed = "/api/overlay-obs/feed"
        good = obs.project({"tools": [tool("Claude Code", 25, 0, 25)]})
        with patch.object(server, "SNAPSHOT", dict(server.SNAPSHOT, overlay=good, at=time.monotonic())), \
                patch.object(obs, "STALE_AFTER", .45):
            first = request(feed, overlay)[1]
            self.assertEqual(first["status"], "ok")
            code, stale = request(f'{feed}?after={first["revision"]}', overlay)
            self.assertEqual(code, 200)
            self.assertEqual(stale["status"], "stale")
            self.assertEqual(stale["tools"], first["tools"])

    def test_porcentaje_caduca_sin_publicar_hora_ni_pedir_otra_lectura(self):
        _local, request, master, _overlay = self.start_server()
        scope = obs.scope_from_payload({"tools":["codex"], "metrics":["short"]})
        headers = {"X-ChosToken-Overlay":_local.overlay_link.issue(scope=scope)["capability"]}
        future = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=.35)
        good = obs.project({"providers":[tile("codex:ejemplo", 30, future.isoformat())]})
        feed = "/api/overlay-obs/feed?tools=codex&metrics=short"
        with patch.object(server, "SNAPSHOT", dict(server.SNAPSHOT, overlay=good, at=time.monotonic())), \
                patch.object(server, "collect") as collect:
            code, before = request(feed, headers)
            self.assertEqual((code, before["tools"]["codex"]["status"]), (200, "ok"))
            code, after = request(feed + "&after=" + before["revision"], headers)
            self.assertEqual((code, after["tools"]["codex"]["status"]), (200, "stale"))
            self.assertEqual(after["tools"]["codex"]["short"], {"remaining":70})
            self.assertNotIn("resetsAt", json.dumps(after))
            self.assertNotIn("_expired_quotas", after)
            collect.assert_not_called()

    def test_datos_del_dia_anterior_no_se_marcan_actuales(self):
        _local, request, _master, overlay = self.start_server()
        good = obs.project({"tools": [tool("Claude Code", 25, 0, 25)]})
        yesterday = dt.date.today() - dt.timedelta(days=1)
        with patch.object(server, "SNAPSHOT",
                          dict(server.SNAPSHOT, overlay=good, at=time.monotonic(), overlay_day=yesterday)):
            code, stale = request("/api/overlay-obs/feed", overlay)
            self.assertEqual(code, 200)
            self.assertEqual(stale["status"], "stale")
            self.assertEqual(stale["tools"]["claude"]["tokens"], 25)
