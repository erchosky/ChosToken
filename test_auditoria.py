"""Regresiones de la auditoría de diciembre de 2026: motor, servidor local, panel y lanzadores."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import ai_usage as app  # noqa: F401  (la fachada deja el paquete enlazado)
from chostoken import cli, exports, notifications, obs, profile, quota, server, snapshots, state, utils
from chostoken.providers import antigravity, claude, claude_auth, gemini

ROOT = Path(__file__).resolve().parent
NODE = shutil.which("node")


class ConDatosTemporales(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="chostoken-auditoria-")
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        for target, name, value in ((utils, "DATA", self.data), (state, "STATE_FILE", self.data / ".ai-usage-state.json"),
                                    (profile, "PROFILE_FILE", self.data / ".perfil.json")):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.clean_memory()
        self.addCleanup(self.clean_memory)

    @staticmethod
    def clean_memory():
        state._tile_buffer = state._quota_history = state._quota_daily = state._quota_resets = None
        state._tile_dirty = state._quota_daily_dirty = state._quota_resets_dirty = False
        notifications.reset_notifications()


class Cuotas(ConDatosTemporales):
    START = 1_780_000_000

    def run_readings(self, readings, step):
        for i, (used, reset) in enumerate(readings):
            when = None if reset is None else utils.iso(dt.datetime.fromtimestamp(self.START + reset, dt.timezone.utc))
            state.forecast_windows([{"name": "Codex", "key": "codex:x", "status": "ok", "windows": [
                {"label": "5 hours", "windowSeconds": 18000, "usedPercent": used, "resetsAt": when}]}], self.START + i * step)
        return (state._quota_resets or {}).get("codex:x", []) if isinstance(state._quota_resets, dict) else self.closed()

    @staticmethod
    def closed():
        table = state._load_quota_resets_locked()
        return table.get("codex:x", [])

    def test_una_ventana_sin_usar_que_se_desliza_no_es_un_cierre(self):
        self.run_readings([(0, 18000 + i * 130) for i in range(6)], 130)
        self.assertEqual(self.closed(), [])

    def test_empezar_a_usar_una_ventana_no_es_un_cierre(self):
        self.run_readings([(0, None), (3, 18000)], 60)
        self.assertEqual(self.closed(), [])

    def test_el_pico_entre_dos_muestras_cuenta(self):
        self.run_readings([(50, 18000), (100, 18000), (0, 36000)], 30)
        self.assertEqual([item["used"] for item in self.closed()], [100])

    def test_valores_infinitos_guardados_no_tumban_la_lectura(self):
        out = quota.clean_quota_resets({"a": [{"day": "2026-01-01", "window": "w", "used": 1, "windowSeconds": float("inf")}]})
        self.assertEqual(out["a"][0]["windowSeconds"], 0)
        self.assertEqual(quota.clean_quota_history({"a|w": 3, "b|w": {"samples": [[1, 2], "x"]}}),
                         {"b|w": {"resetsAt": None, "samples": [[1, 2]]}})

    def test_avisos_sin_hora_de_reinicio_llevan_ids_distintos(self):
        engine = notifications.NotificationEngine()
        alerts = []
        for used in (10, 95, 0, 95, 0):
            alerts = engine.evaluate([{"name": "A", "key": "a", "status": "ok", "windows": [
                {"label": "5 hours", "usedPercent": used, "resetsAt": None}]}], (), notify_enabled=True, low_percent=20,
                notify_reset=True, quiet_enabled=False, quiet_start="", quiet_end="", now=1)
        self.assertEqual([a["type"] for a in alerts], ["low", "reset", "low", "reset"])
        self.assertEqual(len({a["id"] for a in alerts}), 4)

    def test_ocultar_una_tarjeta_no_guarda_correos(self):
        with self.assertRaises(ValueError):
            state.update_hidden_tiles("hide", "ana@example.com")

    def test_stream_deck_no_ensena_una_cuota_ya_reiniciada(self):
        view = obs.empty("ok")
        view["tools"]["claude"].update(status="ok", short={"remaining": 3.0, "resetsAt": "2020-01-01T00:00:00Z"})
        info = exports.streamdeck_payload(view, obs.DEFAULT_SCOPE)
        self.assertEqual(info["status"], "stale")
        self.assertNotIn("3", str(info.get("text") or info.get("label") or ""))


class Motor(ConDatosTemporales):
    def test_redondeo_en_el_cambio_de_unidad(self):
        self.assertEqual([snapshots.format_bar_compact_tokens(n) for n in (999_949, 999_950, 999_950_000)],
                         ["999.9k", "1.0M", "1.0G"])

    @unittest.skipUnless(hasattr(time, "tzset"), "requiere cambiar la zona horaria del proceso")
    def test_dia_local_con_cambio_de_hora(self):
        before = os.environ.get("TZ")

        def restore():
            os.environ.pop("TZ", None) if before is None else os.environ.__setitem__("TZ", before)
            time.tzset()
            utils._DAY_CACHE.clear()
        self.addCleanup(restore)
        os.environ["TZ"] = "Europe/Madrid"
        time.tzset()
        for start in (dt.datetime(2026, 3, 28, 12), dt.datetime(2026, 10, 24, 12)):
            base = int(start.replace(tzinfo=dt.timezone.utc).timestamp())
            utils._DAY_CACHE.clear()
            for moment in range(base, base + 2 * 86400, 900):
                self.assertEqual(utils.local_day_epoch(moment), dt.datetime.fromtimestamp(moment).strftime("%Y-%m-%d"))

    def test_nombres_de_modelo_de_bedrock_y_con_fecha(self):
        name = profile.model_display("us.anthropic.claude-opus-4-1-20250805-v1:0")
        self.assertNotIn("20250805", name)
        self.assertNotIn("anthropic", name.lower())
        self.assertNotIn("2024", profile.model_display("gpt-4o-2024-08-06"))

    def test_un_perfil_danado_se_aparta_antes_de_guardar(self):
        broken = '{"name":"Ana","plans":'
        profile.PROFILE_FILE.write_text(broken, encoding="utf-8")
        profile.save_profile({"handle": "ana"})
        self.assertEqual((self.data / ".perfil.json.danado").read_text(encoding="utf-8"), broken)
        self.assertEqual(json.loads(profile.PROFILE_FILE.read_text(encoding="utf-8"))["handle"], "ana")

    def test_importar_sin_poder_guardar_no_dice_que_ha_ido_bien(self):
        bundle = {"format": "chostoken-backup", "version": 1, "state": {"prefs": {"currency": "USD"}}}
        with patch.object(state, "update_state_many", return_value=False), self.assertRaises(OSError):
            exports.import_backup(bundle)

    def test_archivos_ajenos_con_forma_rara_no_rompen_la_lectura(self):
        home = self.data / "home"
        (home / ".claude").mkdir(parents=True)
        with patch.object(Path, "home", return_value=home):
            for text in ("[]", "null", '{"oauthAccount":"x"}', "5"):
                (home / ".claude.json").write_text(text, encoding="utf-8")
                claude._claude_profiles()
        chats = self.data / "g/p/chats"
        chats.mkdir(parents=True)
        (chats.parent / ".project_root").write_bytes(b"/tmp/a\xf1o")
        gemini.gemini_project(str(chats / "s.json"))
        store = self.data / "c.json"
        store.write_bytes(b'{"a":"\xf1"}')
        claude_auth.read_claude_store(("file", str(store)))
        for report in (None, [], {"groups": 3}, {"groups": [None, {"buckets": [5]}]}):
            antigravity._agy_groups(report)

    def test_caducidad_de_la_sesion_de_claude(self):
        now = time.time() * 1000
        self.assertTrue(claude_auth._still_valid({"expiresAt": now + 3_600_000}))
        for value in (now - 1, now + 1000, None, "mañana"):
            self.assertFalse(claude_auth._still_valid({"expiresAt": value}))

    def test_exec_de_linux_escapa_la_ruta(self):
        self.assertEqual(exports._desktop_quote("/a b/100%"), '"/a b/100%%"')
        self.assertEqual(exports._desktop_quote('/a"$b'), '"/a\\\\"\\\\$b"')

    def test_linea_de_comandos_rechaza_puertos_imposibles_y_aguanta_el_fin_de_entrada(self):
        with patch.object(sys, "argv", ["x", "--no-open", "--port", "70000"]), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            cli.main()
        self.assertEqual(caught.exception.code, 2)
        with patch.object(sys, "argv", ["x", "--connect", "claude"]), patch("builtins.input", side_effect=EOFError), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                cli.main()
            except SystemExit as error:
                self.assertNotIsInstance(error.code, type(None))


class Servidor(ConDatosTemporales):
    def setUp(self):
        super().setUp()
        saved = dict(server.SNAPSHOT)
        self.addCleanup(lambda: (server.SNAPSHOT.clear(), server.SNAPSHOT.update(saved)))
        self.srv = server.LocalHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        self.addCleanup(lambda: (self.srv.shutdown(), self.srv.server_close()))

    def exchange(self, payload: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.srv.server_port), timeout=5) as conn:
            conn.sendall(payload)
            data = b""
            with contextlib.suppress(OSError):
                while chunk := conn.recv(65536):
                    data += chunk
        return data

    def post(self, path, body, key=True):
        head = f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.srv.server_port}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n"
        if key:
            head += f"X-ChosToken: {self.srv.capability}\r\n"
        head, _, rest = self.exchange(head.encode() + b"\r\n" + body).partition(b"\r\n\r\n")
        return int(head.split()[1]), rest

    def test_el_cuerpo_de_una_peticion_rechazada_no_se_lee_como_otra(self):
        host = f"Host: 127.0.0.1:{self.srv.server_port}\r\n"
        inner = f"GET /api/ping HTTP/1.1\r\n{host}Connection: close\r\n\r\n".encode()
        for method in ("POST", "GET"):
            data = self.exchange(f"{method} /nada HTTP/1.1\r\n{host}Content-Length: {len(inner)}\r\n\r\n".encode() + inner)
            self.assertEqual(data.count(b"HTTP/1.1 "), 1, method)

    def test_json_con_miles_de_niveles_recibe_respuesta(self):
        self.assertEqual(self.post("/api/backup", b"[" * 200_000)[0], 400)

    def test_la_copia_rechazada_dice_el_motivo(self):
        status, body = self.post("/api/backup", b'{"format":"otra"}')
        self.assertEqual(status, 400)
        self.assertIn("copia de seguridad válida", json.loads(body)["message"])

    def test_barra_de_una_cuenta_concreta(self):
        rows = [{"name": "A", "remaining": 10.0, "offline": False, "stale": False},
                {"name": "B", "remaining": 80.0, "offline": False, "stale": False}]
        server.SNAPSHOT.update(compact_values={"bar": rows, "barDisplay": "min"},
                               bar_keys=[dict(rows[0], key="codex:a"), dict(rows[1], key="codex:b")])
        server._apply_pref_to_snapshot("barDisplay", "tile:codex:b")
        self.assertIn("80", server.SNAPSHOT["compact_values"]["barText"])

    def test_abrir_la_terminal_no_espera_a_la_lectura_en_curso(self):
        handler = server.Handler.__new__(server.Handler)
        handler.path, sent = "/api/profiles", []
        handler.send = lambda status, body, kind, **kw: sent.append(status)
        with patch.object(state, "open_tool", return_value="ok"), patch.object(state, "start_profile", return_value="ok") as start:
            with utils._lock:  # como mientras contestan los proveedores
                for mode in ("open", "use"):
                    job = threading.Thread(target=handler._handle_post_payload, daemon=True,
                                           args=({"provider": "claude", "alias": "ana", "mode": mode},))
                    job.start()
                    job.join(5)
                    self.assertFalse(job.is_alive(), mode)
            start.assert_called_once_with("claude", "ana", "use")
        self.assertEqual(sent, [200, 200])

    def test_un_cambio_de_tarjetas_durante_la_lectura_se_conserva(self):
        server.SNAPSHOT.pop("document", None)
        server.SNAPSHOT["meta_edits"] = {}
        server._apply_meta_to_snapshot(tileOrder=["b", "a"])
        self.assertEqual(server.SNAPSHOT["meta_edits"], {"tileOrder": ["b", "a"]})


@unittest.skipUnless(NODE, "requiere Node para ejecutar los módulos del panel")
class Panel(unittest.TestCase):
    SHIM = """
const store = new Map();
const any = new Proxy(function () {}, { get: (_, k) => k === Symbol.toPrimitive ? () => "" : any, apply: () => any, set: () => true });
const def = (k, value) => Object.defineProperty(globalThis, k, { value, configurable: true, writable: true });
def("localStorage", { getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) });
def("sessionStorage", localStorage);
def("location", { hash: "", search: "", pathname: "/", origin: "http://127.0.0.1" });
def("history", any); def("document", any); def("window", globalThis);
def("getComputedStyle", () => ({ getPropertyValue: () => "" }));
def("matchMedia", () => ({ matches: false, addEventListener() {} }));
"""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="chostoken-js-")
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        shutil.copytree(ROOT / "web/js", cls.folder / "js")
        (cls.folder / "package.json").write_text('{"type":"module"}', encoding="utf-8")
        (cls.folder / "shim.js").write_text(cls.SHIM, encoding="utf-8")

    def js(self, code, before=""):
        script = ('import "./shim.js";\n' + before +
                  '\nconst i18n = await import("./js/i18n.js"); const st = await import("./js/state.js");\n' + code)
        path = self.folder / f"{self._testMethodName}.js"
        path.write_text(script, encoding="utf-8")
        run = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=30, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_plurales_y_horas(self):
        out = self.js("""
i18n.setLang("en", { persist: false });
i18n.setDisplayFormats({ timeFormat: "24h", dateFormat: "iso" }, { persist: false });
const day = new Date(2026, 0, 5, 0, 5);
console.log(JSON.stringify({ time: i18n.formatTime(day), day: i18n.pfDayFormat.format(day), tip: i18n.chartTipFormat.format(day),
  many: i18n.t("pf.clockWedgeTitle", { h: 1, hNext: 2, tokens: "1", msgs: "1,000" }),
  one: i18n.t("pf.clockWedgeTitle", { h: 1, hNext: 2, tokens: "1", msgs: "1" }) }));""")
        self.assertEqual(out["time"], "00:05")
        self.assertEqual((out["day"], out["tip"]), ("2026-01-05", "Monday, 2026-01-05"))
        self.assertTrue(out["many"].endswith("messages"))
        self.assertTrue(out["one"].endswith("message"))

    def test_formateadores_en_cache_dan_lo_mismo_que_los_del_navegador(self):
        out = self.js("""
const day = new Date(2026, 0, 5, 0, 5), month = { month: "short", year: "2-digit" }, same = [];
for (const [lang, locale] of [["es", "es-ES"], ["en", "en-US"], ["es", "es-ES"]]) {
  i18n.setLang(lang, { persist: false });
  same.push(i18n.localNumber(1234567.891) === (1234567.891).toLocaleString(locale), i18n.localNumber(1234) === (1234).toLocaleString(locale),
    i18n.localDate(day, month) === day.toLocaleDateString(locale, month),
    i18n.localDate(new Date(NaN), month) === new Date(NaN).toLocaleDateString(locale, month));
}
console.log(JSON.stringify(same));""")
        self.assertEqual(out, [True] * 12)

    def test_los_colores_del_tema_se_leen_de_una_vez(self):
        reads = self.js("""
let reads = 0;
globalThis.getComputedStyle = () => { reads++; return { getPropertyValue: name => name === "--dim" ? " #123456 " : "#000000" }; };
st.clearPalette();
const dim = st.css("--dim"); st.getColors(); st.css("--warn"); st.css("--critical");
console.log(JSON.stringify([dim, reads]));""")
        self.assertEqual(reads, ["#123456", 1])
        names = set(re.findall(r'css\("(--[a-z-]+)"\)', "".join(
            path.read_text(encoding="utf-8") for path in (ROOT / "web/js").glob("*.js"))))
        listed = (ROOT / "web/js/state.js").read_text(encoding="utf-8").split("PALETTE_NAMES = [")[1].split("]")[0]
        self.assertEqual({name for name in names if f'"{name}"' not in listed}, set())

    def test_ocultar_una_tarjeta_se_ve_al_pulsar_y_se_deshace_si_falla(self):
        out = self.js("""
const { changeHiddenTile } = await import("./js/tiles.js");
const seen = [];
globalThis.fetch = async () => ({ ok: true, json: async () => ({ hiddenTiles: ["codex:b"] }) });
st.state.data = { providers: [], hiddenTiles: [] };
let job = changeHiddenTile("hide", "codex:b");
seen.push([...st.state.data.hiddenTiles]);
await job;
globalThis.fetch = async () => ({ ok: false });
job = changeHiddenTile("show", "codex:b");
seen.push([...st.state.data.hiddenTiles]);
await job;
seen.push([...st.state.data.hiddenTiles]);
console.log(JSON.stringify(seen));
process.exit(0);""", before='sessionStorage.setItem("chostoken.localAccess", "ab".repeat(32));')
        self.assertEqual(out, [["codex:b"], [], ["codex:b"]])

    def test_el_nombre_nuevo_llega_a_las_tarjetas_sin_otra_lectura(self):
        out = self.js("""
const tile = { key: "codex:b", name: "Codex · B" }, other = { key: "codex:a", name: "Codex · A" };
const before = [tile, other, { name: "Gemini" }];
st.state.data = { providers: before };
st.renameTiles([{ key: "codex:b", name: "Codex · Trabajo" }, { key: "codex:a", name: "Codex · A" }]);
console.log(JSON.stringify([st.state.data.providers.map(p => p.name), tile.name, st.state.data.providers[1] === other]));""")
        self.assertEqual(out, [["Codex · Trabajo", "Codex · A", "Gemini"], "Codex · B", True])

    def test_el_precio_del_plan_se_detecta_solo(self):
        out = self.js("""
const { pfDetectedPlan } = await import("./js/profile-data.js");
const plans = { a: "Plus", b: "Pro 100", c: "Pro", d: "Max 20x", e: "Enterprise" };
st.state.data = { profile: { plans } };
console.log(JSON.stringify(Object.keys(plans).map(name => {
  const plan = pfDetectedPlan({ name, service: name === "d" ? "claude" : "codex" });
  return [plan.label, plan.price];
})));
process.exit(0);""")
        self.assertEqual(out, [["Plus", 20], ["Pro 100", 100], ["Pro 200", 200], ["Max 20x", 200], ["Enterprise", None]])

    def test_unidades_y_mensajes_del_motor(self):
        out = self.js("""
i18n.setLang("en", { persist: false });
console.log(JSON.stringify({ n: [999940, 999960, 999960000].map(st.compact),
  known: st.engineMessage("Cuenta abierta en la terminal.", "connect.done"),
  other: st.engineMessage("Texto nuevo sin traducir.", "connect.opFailed") }));""")
        self.assertEqual([x.replace("\u00a0", " ") for x in out["n"]], ["999.9 k", "1 M", "1 G"])
        self.assertEqual(out["known"], "Account opened in the terminal.")
        self.assertEqual(out["other"], "Couldn't complete the operation.")

    def test_los_mensajes_traducidos_son_los_del_motor(self):
        texts = self.js("""
console.log(JSON.stringify(Object.entries(i18n.STRINGS.es).filter(([k]) => k.startsWith("srvMsg.")).map(([, v]) => v)));""")
        source = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "chostoken").glob("*.py"))
        self.assertEqual([text for text in texts if text not in source], [])

    def test_mapa_del_perfil_con_un_periodo_propio(self):
        out = self.js("""
const { pfWindow, pfCells } = await import("./js/profile-data.js");
const run = range => { const a = { today: "2026-12-21", days: new Map(), range: { custom: true, ...range } };
  const cells = pfCells(a, pfWindow(a), true); return [cells[0].key, cells.at(-1).key]; };
console.log(JSON.stringify([run({ start: "2026-11-01", end: "2026-11-10" }), run({ start: "2025-01-01", end: "2025-01-31" }),
  run({ start: "2024-01-10", end: "2025-12-31" })]));""")
        self.assertEqual(out, [["2026-11-01", "2026-11-10"], ["2025-01-01", "2025-01-31"], ["2024-01-10", "2025-12-31"]])

    def test_periodo_propio_guardado_con_sus_fechas(self):
        code = "console.log(JSON.stringify([st.state.pfState.period, st.state.pfCustomRange]));"
        save = 'localStorage.setItem("chostoken.perfil", JSON.stringify(%s));'
        self.assertEqual(self.js(code, save % '{period:"custom"}'), ["365", None])
        dates = {"from": "2026-01-01", "to": "2026-01-31"}
        self.assertEqual(self.js(code, save % json.dumps({"period": "custom", "range": dates})), ["custom", dates])

    def test_mover_una_tarjeta_respeta_las_ocultas(self):
        out = self.js("""
const { mergeTileOrder } = await import("./js/tiles.js");
console.log(JSON.stringify(mergeTileOrder(["c", "a"], ["a", "oculta", "c"], ["a", "sin-leer", "c"])));""")
        self.assertEqual(out, ["c", "oculta", "a", "sin-leer"])


class Contratos(unittest.TestCase):
    """Lo que no se puede ejecutar aquí (ventanas nativas, temporizadores) se comprueba en el código."""

    @staticmethod
    def read(name):
        return (ROOT / name).read_text(encoding="utf-8-sig")

    def test_el_motor_no_se_apaga_con_la_ventana_abierta(self):
        app_js = self.read("web/js/app.js")
        timers = app_js.split("function rescheduleTimers()", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("pollMs > KEEP_ALIVE_MS", timers)
        self.assertIn("setInterval(() => pingKeepAlive(), KEEP_ALIVE_MS)", timers)

    def test_el_perfil_no_se_edita_sin_haberlo_leido(self):
        edit = self.read("web/js/profile-edit.js").split("export async function pfOpenEdit", 1)[1]
        self.assertLess(edit.index("!state.pfInfoLoaded"), edit.index('byId("pfNameInput").value'))

    def test_mac_descarga_y_acepta_las_copias(self):
        mac = self.read("macos/AIUsageBar.swift")
        self.assertIn("decisionHandler(.download)", mac)
        self.assertIn("isOwnBlob(url)", mac)
        self.assertIn("decideDestinationUsing", mac)
        self.assertIn(".heic, .json]", mac)

    def test_windows_conserva_la_ventana_maximizada(self):
        win = self.read("windows/ChosToken.cs")
        for method in ("void OpenPanel()", "void OpenFallbackBrowser()"):
            body = win.split(method, 1)[1].split("\n    }", 1)[0]
            self.assertIn("RestoreIfMinimized();", body)
            self.assertNotIn("WindowState = FormWindowState.Normal", body)

    def test_obs_admite_las_monedas_del_panel(self):
        overlay, form, panel = (self.read(n) for n in ("web/obs/overlay.js", "web/obs/index.html", "web/js/state.js"))
        currencies = json.loads(panel.split("SUPPORTED_CURRENCIES = ", 1)[1].split(";", 1)[0])
        for code in currencies:
            self.assertIn(f'"{code}"', overlay)
            self.assertIn(f'value="{code}"', form)


if __name__ == "__main__":
    unittest.main()
