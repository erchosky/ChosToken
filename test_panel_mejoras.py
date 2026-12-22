"""Sesiones y MCP por proyecto, cuota sobrante, historial de avisos y piezas nuevas del panel."""
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import ai_usage as app
from chostoken import notifications, profiles_cli, quota, server, state, summary, utils
from chostoken.providers import claude, codex

ROOT = Path(__file__).resolve().parent


def iso_in(hours, now):
    return utils.iso(dt.datetime.fromtimestamp(now + hours * 3600, dt.timezone.utc))


def day_ago(days):
    return (dt.date.today() - dt.timedelta(days=days)).isoformat()


def noon(days, minutes=0):
    moment = dt.datetime.combine(dt.date.today() - dt.timedelta(days=days), dt.time(12))
    return int(moment.timestamp()) + minutes * 60


def usage_row(days, session, minutes=0, tokens=100, tool="Claude Code", folder="/x/tienda"):
    return (day_ago(days), "anthropic", tool, "claude-opus-4-5", tokens, folder, None, (0, 0, 0),
            (noon(days, minutes), session, None, False))


class ProjectData(unittest.TestCase):
    def test_un_periodo_corto_no_se_queda_sin_sesiones(self):
        # Diez sesiones largas y antiguas tapaban la única de esta semana.
        rows = [usage_row(60 + n, f"larga{n}", m) for n in range(10) for m in range(0, 100, 5)]
        rows += [usage_row(2, "corta"), usage_row(2, "corta", 3)]
        [project] = summary.usage_summary((rows,))["projectsIndex"]
        self.assertEqual(len(project["sessions"]["all"]), summary.SESSIONS_SHOWN)
        self.assertNotIn(day_ago(2), [s[0] for s in project["sessions"]["all"]])
        week = project["sessions"].get("7") or project["sessions"]["30"]
        self.assertEqual([(s[0], s[2], s[3], s[4]) for s in week], [(day_ago(2), 180, 200, 2)])

    def test_una_sesion_larga_solo_cuenta_lo_de_dentro_del_periodo(self):
        rows = [usage_row(20, "s", tokens=1000), usage_row(1, "s", tokens=5)]
        [project] = summary.usage_summary((rows,))["projectsIndex"]
        self.assertEqual(project["sessions"]["all"][0][3], 1005)
        self.assertEqual([(s[0], s[3]) for s in project["sessions"]["7"]], [(day_ago(1), 5)])

    def test_cada_servicio_conserva_sus_sesiones(self):
        rows = [usage_row(1, f"c{n}", m) for n in range(9) for m in range(0, 60, 5)] + [usage_row(1, "x", tool="Codex")]
        [project] = summary.usage_summary((rows,))["projectsIndex"]
        self.assertIn("Codex", [s[6] for s in project["sessions"]["all"]])

    def test_hoy_es_un_periodo_mas(self):
        rows = [usage_row(3, "larga", m, tokens=9) for m in range(0, 60, 5)] + [usage_row(0, "hoy", tokens=4)]
        [project] = summary.usage_summary((rows,))["projectsIndex"]
        self.assertEqual([(s[0], s[3]) for s in project["sessions"]["1"]], [(day_ago(0), 4)])

    def test_consumo_diario_por_cuenta(self):
        rows = [usage_row(1, "a", tokens=10, tool="Claude · Ana"), usage_row(1, "b", tokens=5, tool="Claude · Trabajo"),
                usage_row(2, "c", tokens=7, tool="Claude · Ana")]
        spend = summary.usage_summary((rows,))["spend"]
        self.assertEqual({tool: {day: v[0] for day, v in days.items()} for tool, days in spend["tools"].items()},
                         {"Claude · Ana": {day_ago(1): 10, day_ago(2): 7}, "Claude · Trabajo": {day_ago(1): 5}})
        self.assertEqual(spend["tools"]["Claude · Ana"][day_ago(1)][2], 10, "sin tarifa conocida, no es un coste de 0")
        for day in spend["days"]:
            self.assertEqual(sum(p["tokens"] for p in day["providers"]),
                             sum(days.get(day["date"], [0])[0] for days in spend["tools"].values()))

    def test_la_cuenta_publica_no_lleva_su_identificador(self):
        out = server._public_account("claude", {"account": "uuid-secreto", "name": "Ana", "stream": "Claude Code"})
        self.assertEqual(out, {"account": True, "name": "Ana", "stream": "Claude Code",
                               "key": state.tile_key("claude", "uuid-secreto")})
        self.assertIsNone(server._public_account("codex", {"account": None, "name": "?"})["key"])

    def test_sesiones_de_un_dia(self):
        rows = [usage_row(1, "a", tokens=10), usage_row(1, "b", tokens=90, folder="/x/otra"), usage_row(3, "a", tokens=7)]
        out = summary.usage_summary((rows,))
        day = out["daySessions"][day_ago(1)]
        self.assertEqual(day["count"], 2)
        self.assertEqual([out["projectsIndex"][s[0]]["name"] for s in day["top"]], ["otra", "tienda"])
        self.assertEqual([s[3] for s in day["top"]], [90, 10])

    def test_mcp_solo_del_proyecto_y_sin_repetir(self):
        rows = [usage_row(1, "a"), usage_row(1, "b", folder="/x/otra")]
        call = ("Claude Code", "t", noon(1), ("MCP · github", "github", (), "/x/tienda"), "uno", False)
        events = [call, call, (*call[:3], ("MCP · figma", "figma", (), "/x/otra"), "dos", False),
                  ("Claude Code", "t", noon(1), ("Edit", None, ("abc",)), "tres", False)]
        found = {p["name"]: p["byDayMcp"] for p in summary.usage_summary((rows,), (events,))["projectsIndex"]}
        self.assertEqual(found["tienda"], {day_ago(1): {"Claude Code": {"github": 1}}})
        self.assertEqual(found["otra"], {day_ago(1): {"Claude Code": {"figma": 1}}})

    def test_los_lectores_anotan_la_carpeta_de_cada_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.jsonl"
            path.write_text(json.dumps({
                "type": "assistant", "uuid": "u", "timestamp": "2026-09-01T10:00:00Z", "sessionId": "s", "cwd": "/x/tienda",
                "message": {"id": "m", "content": [
                    {"type": "tool_use", "id": "t1", "name": "mcp__github__pr", "input": {}},
                    {"type": "tool_use", "id": "t2", "name": "Read", "input": {}}]}}))
            events = claude.parse_claude_activity(str(path))[2]
            self.assertEqual(events[("t", "t1")][1], ("MCP · github", "github", (), "/x/tienda"))
            self.assertEqual(len(events[("t", "t2")][1]), 3)
            path = Path(tmp) / "c.jsonl"
            path.write_text("\n".join(json.dumps(row) for row in (
                {"type": "session_meta", "payload": {"id": "c", "cwd": "/x/otra"}},
                {"type": "event_msg", "timestamp": "2026-09-01T10:00:00Z", "payload": {
                    "type": "item_completed", "item": {"type": "McpToolCall", "id": "i", "server": "figma"}}})))
            self.assertEqual(codex.parse_codex_activity(str(path))[1][("t", "i")][1], ("MCP · figma", "figma", (), "/x/otra"))


class Surplus(unittest.TestCase):
    def setUp(self):
        self.now = time.time()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patcher in (patch.object(state, "STATE_FILE", Path(tmp.name) / "estado.json"),
                        patch.object(state, "_state_cache", None)):
            patcher.start()
            self.addCleanup(patcher.stop)
        notifications.reset_notifications()
        self.addCleanup(notifications.reset_notifications)

    def window(self, hours, used, seconds=604800, **extra):
        return {"label": "weekly", "windowSeconds": seconds, "usedPercent": used, "resetsAt": iso_in(hours, self.now), **extra}

    def test_cuando_sobra_cuota(self):
        percent = lambda *a, **k: quota.surplus_percent(self.window(*a, **k), self.now)
        self.assertEqual(percent(10, 60), 40)
        self.assertEqual(percent(10, 60, forecast={"leftAtReset": 25}), 25)
        for case in (percent(30, 60), percent(-1, 60), percent(10, 85), percent(1, 10, seconds=18000),
                     percent(10, 60, forecast={"exhaustsAt": iso_in(3, self.now)}), percent(10, 60, forecast={"leftAtReset": 5})):
            self.assertIsNone(case)

    def evaluate(self, tile, **options):
        return notifications.evaluate_notifications([tile], (), notify_enabled=True, low_percent=20, notify_reset=True,
                                                    quiet_enabled=False, now=self.now, **options)

    def test_avisa_una_vez_por_ventana_aunque_se_reinicie_la_app(self):
        tile = {"name": "Claude · Demo", "key": "k", "status": "ok", "windows": [self.window(10, 60, surplusPercent=40)]}
        self.assertEqual(self.evaluate(tile), [], "la primera lectura solo fija la línea base")
        for _ in range(2):
            [alert] = self.evaluate(tile)
        self.assertEqual(alert["type"], "surplus")
        self.assertIn("40 %", alert["title"]["es"])
        self.assertIn("10 h", alert["body"]["es"])
        notifications.reset_notifications()  # como al cerrar y volver a abrir
        self.evaluate(tile)
        self.assertEqual(self.evaluate(tile), [])
        self.assertEqual([item["id"] for item in notifications.alert_history()], [alert["id"]])

    def test_se_puede_desactivar(self):
        tile = {"name": "Claude", "key": "k", "status": "ok", "windows": [self.window(10, 60, surplusPercent=40)]}
        self.evaluate(tile, notify_surplus=False)
        self.assertEqual(self.evaluate(tile, notify_surplus=False), [])
        self.assertTrue(state.valid_pref("notifySurplus", False))
        self.assertFalse(state.valid_pref("notifySurplus", 1))

    def test_historial_acotado_y_tolerante(self):
        now = int(self.now)
        alert = lambda n, at: {"id": str(n), "type": "low", "title": {"es": "a", "en": "a"}, "body": {"es": "b", "en": "b"}, "createdAt": at}
        saved = [None, {"id": 3}, alert("viejo", now - 40 * 86400)]
        merged = notifications._merge_history(saved, [alert(n, now - n) for n in range(80)])
        self.assertEqual(len(merged), notifications.MAX_HISTORY)
        self.assertEqual(merged[0]["id"], "0")
        self.assertEqual([i["id"] for i in notifications._merge_history(saved, [alert(1, now)])], ["1"])
        self.assertEqual(notifications.alert_history({"alertHistory": "roto"}), [])


class OpenTool(unittest.TestCase):
    def test_alias_de_cada_carpeta(self):
        with patch.object(utils, "SYSTEM", "Darwin"), patch.object(utils, "HOME", Path("/home/demo")):
            opener = lambda provider, folder: profiles_cli.tool_to_open(provider, folder and Path(folder))
            self.assertEqual(opener("claude", "/home/demo/.claude"), {"provider": "claude", "alias": ""})
            self.assertEqual(opener("claude", "/home/demo/.claude-trabajo"), {"provider": "claude", "alias": "trabajo"})
            self.assertEqual(opener("gemini", "/home/demo/.chostoken-casa"), {"provider": "gemini", "alias": "casa"})
            self.assertIsNone(opener("claude", "/home/demo/.claude-Con Espacios"))
            self.assertIsNone(opener("claude", None))
        with patch.object(utils, "SYSTEM", "Linux"):
            self.assertIsNone(profiles_cli.tool_to_open("claude", Path("/home/demo/.claude")))

    @unittest.skipIf(os.name == "nt", "lanzador de macOS")
    def test_la_cuenta_principal_no_cambia_el_entorno(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(utils, "SYSTEM", "Darwin"), \
                patch.object(utils, "DATA", Path(tmp)), patch.object(profiles_cli.subprocess, "run") as run:
            state.open_tool("claude")
            [script] = Path(tmp).glob("conectar-claude-principal.command")
            text = script.read_text()
            self.assertNotIn("CLAUDE_CONFIG_DIR", text)
            self.assertTrue(text.endswith("\nclaude\n"))
            run.assert_called_once()
            for provider in ("otra", None, ["claude"]):
                with self.assertRaises(ValueError):
                    state.open_tool(provider)
            with self.assertRaises(ValueError):
                state.open_tool("claude", "; rm -rf")

    def test_el_umbral_llega_a_la_barra(self):
        self.assertIn("notifyLowPercent", server._COMPACT_PREFS)
        mac = (ROOT / "macos/AIUsageBar.swift").read_text(encoding="utf-8")
        self.assertIn('payload["notifyLowPercent"]', mac)
        self.assertNotIn("left.rounded() <= 30", mac)


@unittest.skipUnless(shutil.which("node"), "requiere Node")
class PanelPieces(unittest.TestCase):
    def run_js(self, body):
        prelude = """
const element = () => new Proxy(function () {}, { get: (t, k) => k === Symbol.toPrimitive ? () => "" : element(), apply: () => element(), set: () => true });
globalThis.document = element(); globalThis.window = globalThis; globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} }); globalThis.location = { hash: "", search: "", pathname: "/" };
globalThis.history = { replaceState() {} }; globalThis.getComputedStyle = () => ({ getPropertyValue: () => "" });
"""
        script = prelude + f"const base = {json.dumps((ROOT / 'web/js').as_uri())};\n" + body
        run = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr[-1500:])
        return json.loads(run.stdout)

    def test_ventana_mas_ajustada_huecos_y_periodos(self):
        out = self.run_js("""
const tiles = await import(base + "/tiles.js"), day = await import(base + "/day-detail.js"), projects = await import(base + "/projects.js");
const w = (label, usedPercent, resetsAt) => ({ label, usedPercent, resetsAt });
const sessions = { all: [["a", 0, 1, 1, 1, "m", "Claude Code"]], "30": [["b", 0, 1, 1, 1, "m", "Codex"]] };
const markup = day.dailyBars([{ day: "2026-12-15", tokens: 10, cost: 0 }, { day: "2026-12-21", tokens: 20, cost: 0 }], "2026-12-15", "2026-12-21");
console.log(JSON.stringify({
  lead: tiles.tightestWindow([w("weekly", 19), w("5 hours", 34)]).label,
  unknown: tiles.tightestWindow([w("weekly", null), w("5 hours", 1)]).label,
  days: day.dateKeysBetween("2026-12-15", "2026-12-21").length,
  bars: (markup.match(/<g>/g) || []).length,
  xs: [...markup.matchAll(/class="hit" x="([\\d.]+)"/g)].map(m => Number(m[1])),
  max: [day.axisMax(0), day.axisMax(2.2e6), day.axisMax(100)],
  week: projects.sessionsFor(sessions, "7", "")[0][0], quarter: projects.sessionsFor(sessions, "90", "")[0][0],
  filtered: projects.sessionsFor(sessions, "7", "claude").length, none: projects.sessionsFor(undefined, "7", "").length,
}));""")
        self.assertEqual(out["lead"], "5 hours")
        self.assertEqual(out["unknown"], "5 hours")
        self.assertEqual((out["days"], out["bars"]), (7, 2))
        self.assertGreater(out["xs"][1] - out["xs"][0], 800, "el 15 y el 21 salen separados por sus cinco días sin uso")
        self.assertEqual(out["max"], [2, 3e6, 100])
        self.assertEqual((out["week"], out["quarter"], out["filtered"], out["none"]), ("b", "a", 0, 0))


    def test_estado_de_la_cuota_y_columnas(self):
        out = self.run_js("""
const { state } = await import(base + "/state.js"), tiles = await import(base + "/tiles.js");
state.notifyLowPercent = 20;
const w = (...used) => used.map((usedPercent, i) => ({ label: i ? "5 hours" : "weekly", usedPercent }));
console.log(JSON.stringify({
  states: [w(10, 20), w(85, 10), w(95, 10), w(10, 100), []].map(x => tiles.quotaState(x)),
  models: [tiles.quotaState(w(100, 10), "models"), tiles.quotaState(w(100, 100), "models")],
  badges: ["ok", "out"].map(level => tiles.stateBadge(level).includes("<svg")),
}));""")
        self.assertEqual(out["states"], ["ok", "low", "critical", "out", "unknown"])
        self.assertEqual(out["models"], ["partial", "out"], "agotar un modelo no agota los demás")
        self.assertEqual(out["badges"], [False, True], "el aviso no depende solo del color")

    def test_grafico_por_cuentas(self):
        out = self.run_js("""
const { state } = await import(base + "/state.js"), charts = await import(base + "/charts.js");
const day = (tokens, unpriced = 0) => [tokens, tokens / 100, unpriced, 1, 1, 2];
state.data = { refreshedAt: "2026-12-21T12:00:00" };
state.period = 7;
const spend = { providers: [], days: [{ date: "2026-12-20", providers: [{ provider: "anthropic", tokens: 1000 }, { provider: "openai", tokens: 10 }] }],
  tools: { "Codex": { "2026-12-20": day(10) }, "Claude · Ana": { "2026-12-20": day(900) }, "Claude · Trabajo": { "2026-12-20": day(100) } } };
const view = () => { const c = charts.chartData(spend); return [c.series.map(s => s.id), c.total, c.peak, c.filtered, c.days.at(-2).everyone]; };
const all = view();
state.hiddenSeries = new Set(["Claude · Ana", "Claude · Trabajo"]);
const codex = view();
state.hiddenSeries = new Set(Object.keys(spend.tools));
const none = view();
state.hiddenSeries = new Set();
delete spend.tools;
console.log(JSON.stringify({ all, codex, none, families: view() }));""")
        self.assertEqual(out["all"], [["Claude · Ana", "Claude · Trabajo", "Codex"], 1010, 1010, False, 1010])
        self.assertEqual(out["codex"], [["Codex"], 10, 10, True, 1010], "sin la cuenta que domina, el eje se ajusta a las demás")
        self.assertEqual(out["none"], out["all"])
        self.assertEqual(out["families"][0], ["anthropic", "openai"])

    def test_bienvenida_solo_sin_datos(self):
        out = self.run_js("""
const { isNewUser } = await import(base + "/tiles.js");
const login = { name: "Gemini CLI", status: "error", windows: [], error: "Abre «gemini» en la terminal e inicia sesión con Google" };
const used = { days: [{ date: "2026-12-20", providers: [{ provider: "openai", tokens: 5 }] }] };
console.log(JSON.stringify([{}, { providers: [login], spend: { days: [] } }, { providers: [login], spend: used },
  { providers: [{ name: "Claude", windows: [{ usedPercent: 0 }] }] }, { providers: [{ ...login, error: "Actualizando…" }] },
  { providers: [{ name: "Gemini", layout: "app" }] }, { providers: [login], dataWarnings: [{ source: "Codex" }] }].map(isNewUser)));""")
        self.assertEqual(out, [True, True, False, False, False, False, False])

    def test_barras_hasta_un_mes(self):
        out = self.run_js("""
const { state } = await import(base + "/state.js"), { inBars } = await import(base + "/charts.js");
const view = mode => { state.chartMode = mode; return [1, 7, 30, 31, 90].map(inBars); };
console.log(JSON.stringify([view("auto"), view("bars"), view("area")]));""")
        self.assertEqual(out, [[True, True, True, True, False], [True] * 5, [True, False, False, False, False]])

    def test_semana_por_horas(self):
        out = self.run_js("""
const { state } = await import(base + "/state.js"), data = await import(base + "/profile-data.js"), plot = await import(base + "/profile-plot.js");
const hour = (h, n) => Array.from({ length: 24 }, (_, i) => i === h ? n : 0);
state.data = { refreshedAt: "2026-12-21T12:00:00", profile: { today: "2026-12-21", streams: [{ name: "Claude Code", service: "claude", tokens: 0,
  days: { "2026-12-14": Array(14).fill(0), "2026-12-21": Array(14).fill(0) }, models: {}, hours: {}, sessions: [], acts: {}, projects: {}, agents: {}, measures: [],
  hourTokens: { "2026-12-14": hour(9, 5), "2026-12-20": hour(23, 4), "2026-12-21": hour(9, 7), "2026-01-05": hour(3, 99) } }] } };
state.pfState = { services: [], off: [], period: "30", mode: "daily", mix: "all" };
state.pfMemo = { key: null, value: null };
const a = data.pfCurrent();
a.color = "#acacff";
console.log(JSON.stringify([a.weekHours[1][9], a.weekHours[0][23], a.weekHours.flat().reduce((x, y) => x + y, 0), (plot.pfWeekHtml(a).match(/data-slot/g) || []).length]));""")
        self.assertEqual(out, [12, 4, 16, 168], "los lunes se suman, el domingo es el día 0 y lo de fuera del periodo no cuenta")

    def test_filtro_de_proyectos_por_cuenta(self):
        out = self.run_js("""
const { toolOptions } = await import(base + "/projects.js");
const entry = (...tools) => ({ tools: tools.map(tool => ({ tool })) });
console.log(JSON.stringify(toolOptions([entry("Claude · Ana", "Codex"), entry("Claude · Trabajo", "Claude · Ana")]).map(o => o.value)));""")
        self.assertEqual(out, ["claude", "=Claude · Ana", "=Claude · Trabajo", "codex"])

    def test_cuentas_junta_cuota_e_historial(self):
        out = self.run_js("""
const { accountCards } = await import(base + "/accounts.js");
const past = (service, name, key, stream = service + " · " + name) => ({ service, name, key, account: Boolean(key), stream, models: [] });
const cardsWith = codex => accountCards({
  providers: [{ name: "Claude · Ana", key: "claude:1", windows: [] }, { name: "Codex", status: "error", windows: [] }, { name: "Gemini", layout: "app" }],
  claudeAccounts: [past("Claude", "Ana", "claude:1"), past("Claude", "Antigua", "claude:2")], codexAccounts: [codex],
  openers: { "claude:1": { provider: "claude", alias: "ana" } } });
const cards = cardsWith(past("Codex", "Bea", "codex:3", "Codex"));
console.log(JSON.stringify([cards.map(c => [c.name, c.key, Boolean(c.tile), c.past?.name || null, c.open?.alias || null]),
  cardsWith(past("Codex", "Bea", "codex:3"))[1].name]));""")
        self.assertEqual(out[1], "Codex · Bea")  # renombrada: se ve su nombre aunque ahora no tenga sesión
        self.assertEqual(out[0], [["Claude · Ana", "claude:1", True, "Ana", "ana"], ["Codex", "codex:3", True, "Bea", None],
                               ["Claude · Antigua", "claude:2", False, "Antigua", None]])

    def test_el_perfil_no_cuenta_los_dias_anteriores_al_primer_registro(self):
        out = self.run_js("""
const { state } = await import(base + "/state.js"), data = await import(base + "/profile-data.js");
const day = tokens => [tokens, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
const run = (days, period) => {
  state.data = { refreshedAt: "2026-12-21T12:00:00", profile: { today: "2026-12-21", streams: [{ name: "Claude Code", service: "claude",
    tokens: 0, days, models: {}, hours: {}, hourTokens: {}, sessions: [], acts: {}, projects: {}, agents: {}, measures: [] }] } };
  state.pfState = { services: [], off: [], period, mode: "daily", mix: "all" };
  state.pfMemo = { key: null, value: null };
  const a = data.pfCurrent();
  return [a.active, a.span, a.rangeDays, a.previous?.unknown ?? null, data.pfCumulative(a).points.length];
};
console.log(JSON.stringify([run({ "2026-12-12": day(50), "2026-12-21": day(50) }, "365"), run({ "2026-11-01": day(5), "2026-12-21": day(5) }, "7")]));""")
        self.assertEqual(out[0], [2, 10, 365, True, 10])
        self.assertEqual(out[1], [1, 7, 7, False, 7])


class DesignTokens(unittest.TestCase):
    def test_escala_de_letra_y_radios(self):
        import re
        for name in ("base.css", "profile.css"):
            css = (ROOT / "web/css" / name).read_text(encoding="utf-8")
            for value in re.findall(r"font-size:\s*([^;}]+)", css):
                self.assertRegex(value.strip(), r"^(var\(--fs-[\w]+\)|inherit)$", f"{name}: usa la escala de tokens.css")
            for value in re.findall(r"border(?:-[a-z]+)*-radius:\s*([^;}]+)", css):
                for part in value.split():
                    self.assertRegex(part, r"^(var\(--radius(-\w+)?\)|inherit|0)$", f"{name}: usa los radios de tokens.css")
        tokens = (ROOT / "web/css/tokens.css").read_text(encoding="utf-8")
        self.assertGreaterEqual(min(int(n) for n in re.findall(r"--fs-\w+: (\d+)px", tokens)), 12)

    def test_espacios_tiempos_pesos_y_sombras(self):
        import re
        for name in ("base.css", "profile.css"):
            css = (ROOT / "web/css" / name).read_text(encoding="utf-8")
            for value in re.findall(r"(?<![\w-])(?:padding|margin|gap|row-gap|column-gap)(?:-[a-z-]+)?:\s*([^;}]+)", css):
                loose = [int(n) for n in re.findall(r"(?<![\w.-])-?(\d+)px", value) if "clamp(" not in value]
                self.assertFalse([n for n in loose if 1 < n <= 32], f"{name}: «{value}» usa los espacios --sp-* de tokens.css")
            for value in re.findall(r"font-weight:\s*([^;}]+)", css):
                self.assertRegex(value, r"^(var\(--fw-\w+\)|inherit)$", f"{name}: usa los pesos de tokens.css")
            for value in re.findall(r"(?<![\w-])(?:transition|animation):\s*([^;}]+)", css):
                if "infinite" not in value:  # lo que da vueltas o late lleva su propio ritmo
                    self.assertNotRegex(value, r"\d\s*m?s\b", f"{name}: usa los tiempos de tokens.css")
            for value in re.findall(r"box-shadow:\s*([^;}]+)", css):
                self.assertRegex(value, r"^(var\(--[\w-]+\)|none|0 0 0 |0 0 \dpx |inset )", f"{name}: usa las sombras de tokens.css")

    def test_un_solo_tema_claro_y_campos_visibles(self):
        import re
        tokens = (ROOT / "web/css/tokens.css").read_text(encoding="utf-8")
        self.assertNotIn("prefers-color-scheme", re.sub(r"/\*.*?\*/", "", tokens, flags=re.S))
        dark, light = tokens.split(':root[data-scheme="light"]')

        def luminance(color):
            parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in parts)
            return .2126 * r + .7152 * g + .0722 * b

        for theme in (dark, light):
            colors = dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", theme))
            border = luminance(colors["field-border"])
            for back in ("card", "platter", "surface-inset", "bg"):
                high, low = sorted((border, luminance(colors[back])), reverse=True)
                self.assertGreaterEqual((high + .05) / (low + .05), 3, f"borde de campo sobre --{back}")


if __name__ == "__main__":
    unittest.main()
