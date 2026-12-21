"""Sección Perfil: agregación por cuenta, nombres de modelo, datos locales y exportación."""

import base64
import datetime as dt
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import ai_usage as app

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 32


def data_url(kind, raw):
    return f"data:{kind};base64," + base64.b64encode(raw).decode()


class Perfil(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_nombres_de_modelo_legibles(self):
        cases = {
            "claude-opus-5-5-20261101": "Opus 5.5", "claude-3-5-sonnet-20240620": "Sonnet 3.5",
            "claude-opus-4-20250514": "Opus 4", "claude-fable-5-2": "Fable 5.2",
            "gpt-5.5-codex": "GPT-5.5 Codex", "gemini-3-pro": "Gemini 3 Pro",
            "Gemini 4 Neon": "Gemini 4 Neon", "": "Modelo sin nombre",
        }
        for model, expected in cases.items():
            self.assertEqual(app.model_display(model), expected, model)

    def test_agrega_por_cuenta_sesion_y_hora(self):
        today = dt.date.today()
        day = today.isoformat()
        base = int(time.mktime(dt.datetime(today.year, today.month, today.day, 10, 0).timetuple()))

        def row(tool, offset, session, tokens=100, breakdown=(10, 20, 60, 10)):
            return (day, "anthropic", tool, "claude-opus-5-5", tokens, "", 0.5, (1.0, 2.0, 3.0),
                    app.activity_meta(base + offset, session, breakdown))

        rows = [row("Claude · A", 0, "s1"), row("Claude · A", 600, "s1"),
                row("Claude · A", 600 + 3 * 3600, "s1"),  # pausa larga: no suma tiempo activo
                row("Claude · B", 0, "s2", breakdown=None),
                (day, "openai", "Codex", "gpt-5", 7, "", None, None)]  # sin 9.º campo: no entra
        profile = app.profile_summary([rows])
        streams = {s["name"]: s for s in profile["streams"]}
        self.assertEqual(set(streams), {"Claude · A", "Claude · B"})
        a = streams["Claude · A"]
        self.assertEqual(a["service"], "claude")
        self.assertEqual(a["tokens"], 300)
        values = a["days"][day]
        self.assertEqual(values[:2], [300, 3])
        self.assertAlmostEqual(values[2], 1.5)
        self.assertEqual(values[7:12], [30, 60, 180, 30, 0])
        self.assertEqual(a["models"][day], {"Opus 5.5": [300, 30, 60, 180, 30, 1.5, 0]})
        self.assertEqual(a["hours"][day][10], 2)
        self.assertEqual(a["hourTokens"][day][10], 200)
        [session] = a["sessions"]
        self.assertEqual(session[6], "Opus 5.5")  # modelo principal de la sesión
        self.assertEqual(session[2], 600)          # tiempo activo
        self.assertEqual(session[3], 600 + 3 * 3600)  # de principio a fin
        self.assertEqual(streams["Claude · B"]["days"][day][11], 100)  # sin desglose
        self.assertNotIn("s1", json.dumps(profile))  # solo se agrupan, no se publican

    def test_plugins_de_claude_no_se_leen_como_sesiones(self):
        home = Path(self.tmp.name)
        folder = home / "Library/Application Support/Claude/claude-code-sessions/cuenta/org"
        folder.mkdir(parents=True)
        (folder / "account-plugins-sent.json").write_text('["plugin"]', encoding="utf-8")
        (folder / "sesion.json").write_text('{"cliSessionId":"prueba"}', encoding="utf-8")
        with patch.object(app, "HOME", home), patch.object(app, "SYSTEM", "Darwin"), \
                patch.object(app.desktop_files, "failures", set()), patch.object(app.desktop_files, "entries", {}):
            self.assertEqual(app.desktop_sessions(), {"prueba": "cuenta"})
            self.assertFalse(app.desktop_files.has_failures())
            (folder / "otra.json").write_text("{", encoding="utf-8")
            app.desktop_sessions()
            self.assertTrue(app.desktop_files.has_failures())

    def test_sesion_entre_dias_conserva_el_desglose_sin_duplicar_agentes(self):
        midnight = dt.datetime.combine(dt.date.today(), dt.time())

        def row(offset, tokens, model):
            when = midnight + dt.timedelta(seconds=offset)
            return (when.date().isoformat(), "openai", "Codex", model, tokens, "", None, None,
                    app.activity_meta(when.timestamp(), "sesion-privada", None, True))

        rows = [row(180, 30, "Segundo"), row(-60, 100, "Primero"), row(60, 20, "Segundo")]
        [stream] = app.profile_summary([rows])["streams"]
        [session] = stream["sessions"]
        self.assertEqual(session[2:8], [240, 240, 150, 3, "Primero", 1])
        before, after = session[8]
        self.assertEqual(before[3:], [0, 0, 1, {"Primero": 100}])
        self.assertEqual(after[3:], [120, 120, 2, {"Segundo": 50}])
        self.assertEqual(stream["agents"][after[0]], [[0, 1]])
        self.assertNotIn("sesion-privada", json.dumps(stream))

    def test_claude_escritura_de_cache_suma_5_min_y_1_h(self):
        self.assertEqual(app.activity_meta(5, "s", (1, 2, 3, 4, 5))[2], (1, 2, 3, 9))
        self.assertIsNone(app.activity_meta(None, "s", None)[0])

    def test_perfil_local_valida_y_nunca_guarda_correos(self):
        with patch.object(app, "PROFILE_FILE", self.root / ".perfil.json"):
            self.assertEqual(app.read_profile(), {"name": "", "handle": "", "avatar": None, "plans": {}})
            saved = app.save_profile({"name": "  Ana  López ", "handle": "@ana.dev",
                                      "avatar": data_url("image/jpeg", JPEG)})
            self.assertEqual((saved["name"], saved["handle"]), ("Ana López", "ana.dev"))
            self.assertEqual(app.read_profile(), saved)
            for bad in ({"name": "ana@correo.com"}, {"handle": "a b"}, {"name": "x" * 41},
                        {"avatar": data_url("image/png", JPEG)}, {"avatar": "data:image/png;base64,%%%"},
                        {"avatar": data_url("image/gif", PNG)}, {"name": 5}):
                with self.assertRaises(ValueError, msg=bad):
                    app.save_profile(bad)
            self.assertIsNone(app.save_profile({"avatar": None})["avatar"])
            plans = app.save_profile({"plans": {"Claude · A": {"label": "Max 20x", "price": 216, "currency": "EUR"},
                                                "Codex": None}})["plans"]
            self.assertEqual(plans, {"Claude · A": {"label": "Max 20x", "price": 216.0, "currency": "EUR"}})
            for bad in ({"x": {"price": -1}}, {"x": {"price": True}}, {"a@b": {"price": 1}},
                        {"x": {"price": 1, "currency": "ZZZ"}}, {"x": {"price": float("nan")}}):
                with self.assertRaises(ValueError, msg=bad):
                    app.save_profile({"plans": bad})
            self.assertEqual(app.read_profile()["name"], "Ana López")

    def test_exportar_guarda_en_descargas_sin_sobrescribir(self):
        downloads = self.root / "Downloads"
        downloads.mkdir()
        with patch.object(app, "HOME", self.root):
            first = app.save_export({"image": data_url("image/png", PNG)})
            second = app.save_export({"image": data_url("image/png", PNG)})
            self.assertEqual(first[1], "Downloads")
            self.assertNotEqual(first[0], second[0])
            self.assertEqual((downloads / first[0]).read_bytes(), PNG)
            for bad in ({"image": data_url("image/png", JPEG)}, {"image": data_url("image/jpeg", JPEG)}, {}):
                with self.assertRaises(ValueError):
                    app.save_export(bad)

    def jsonl(self, name, rows):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        return str(path)

    def test_actividad_de_claude_cuenta_lo_real(self):
        t = "2026-12-01T10:00:00Z"
        rows = [
            {"type": "user", "uuid": "u1", "timestamp": t, "sessionId": "s", "message": {"content": "arregla el bug"}},
            {"type": "user", "uuid": "u1", "timestamp": t, "sessionId": "s", "message": {"content": "arregla el bug"}},  # repetido
            {"type": "user", "uuid": "u2", "timestamp": t, "isMeta": True, "message": {"content": "aviso"}},
            {"type": "user", "uuid": "u3", "timestamp": t, "message": {"content": [{"type": "tool_result", "content": "x"}]}},
            {"type": "user", "uuid": "u4", "timestamp": t, "message": {"content": "<local-command-stdout>ok</local-command-stdout>"}},
            {"type": "user", "uuid": "u5", "timestamp": t, "isCompactSummary": True, "message": {"content": "resumen"}},
            {"type": "system", "uuid": "c1", "subtype": "compact_boundary", "timestamp": t},
            {"type": "assistant", "uuid": "a1", "timestamp": t, "message": {"content": [
                {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": "/p/a.py"}},
                {"type": "tool_use", "id": "t2", "name": "mcp__Claude_Browser__navigate", "input": {}},
                {"type": "tool_use", "id": "t3", "name": "Write", "input": {"file_path": "/p/a.py", "content": "secreto"}}]}},
            {"type": "assistant", "uuid": "a2", "timestamp": t, "error": "rate_limit", "isApiErrorMessage": True,
             "message": {"content": [{"type": "text", "text": "You've hit your limit"}]}},
        ]
        session, agent, events = app.parse_claude_activity(self.jsonl("s.jsonl", rows))
        kinds = sorted(k for k, _ in events)
        self.assertEqual(kinds, ["c", "l", "p", "t", "t", "t"])
        self.assertEqual(events[("t", "t2")][1][:2], ("MCP · Claude_Browser", "Claude_Browser"))
        self.assertEqual(events[("t", "t1")][1][2], events[("t", "t3")][1][2])  # el mismo archivo
        self.assertNotIn("a.py", json.dumps([list(v) for v in events.values()]))  # nunca la ruta
        self.assertNotIn("secreto", json.dumps([list(v) for v in events.values()]))

    def test_actividad_de_claude_salta_lineas_solo_con_stop_reason(self):
        t = "2026-12-01T10:00:00Z"
        sep = (",", ":")  # como lo escribe Claude Code

        def assistant(uid, *blocks):
            return {"type": "assistant", "uuid": uid, "timestamp": t,
                    "message": {"stop_reason": "tool_use", "content": list(blocks)}}

        path = self.root / "stop.jsonl"
        rows = [assistant("a1", {"type": "thinking", "thinking": "pienso"}),
                assistant("a2", {"type": "text", "text": "voy"}),
                assistant("a3", {"type": "tool_use", "id": "t1", "name": "Bash", "input": {}})]
        path.write_text("\n".join(json.dumps(r, separators=sep) for r in rows) + "\n"
                        # con espacios el prefiltro no reconoce la forma y descodifica igual
                        + json.dumps(assistant("a4", {"type": "tool_use", "id": "t2", "name": "Read", "input": {}})) + "\n")
        self.assertFalse(app.tool_use_block(json.dumps(rows[0], separators=sep).encode()))
        self.assertTrue(app.tool_use_block(json.dumps(rows[2], separators=sep).encode()))
        with patch.object(app, "json_object", wraps=app.json_object) as decoded:
            _, _, events = app.parse_claude_activity(str(path))
        self.assertEqual(sorted(events), [("t", "t1"), ("t", "t2")])
        self.assertEqual(decoded.call_count, 2)  # las líneas de pensamiento y texto no se descodifican

    def test_claude_descarta_respuestas_de_herramientas_sin_descodificar(self):
        from chostoken.providers.claude import tool_result_line
        t = "2026-12-01T10:00:00Z"
        sep = (",", ":")  # como lo escribe Claude Code

        def line(kind, uid, content, **message):
            return json.dumps({"parentUuid": None, "type": kind, "message": dict(message, content=content),
                               "uuid": uid, "timestamp": t}, separators=sep).encode()

        result = line("user", "u1", [{"tool_use_id": "t1", "type": "tool_result", "content": 'x "usage" "tool_use"'}])
        quoted = line("user", "u2", 'pega esto: "type":"tool_result"')
        # Una herramienta cuya entrada imita una respuesta sigue siendo una fila de asistente.
        tricky = line("assistant", "a1", [{"type": "tool_use", "id": "t2", "name": "Write", "input": {
            "file_path": "/p/a", "x": {"type": "user", "y": {"type": "tool_result"}}}}],
            type="message", id="m1", model="claude-opus-5-5", usage={"input_tokens": 5, "output_tokens": 7})
        self.assertEqual([tool_result_line(raw) for raw in (result, quoted, tricky)], [True, False, False])
        path = self.root / "respuestas.jsonl"
        path.write_bytes(b"\n".join((result, quoted, tricky)) + b"\n")
        with patch.object(app, "json_object", wraps=app.json_object) as decoded:
            seen, (_, _, events) = app.parse_claude_session(str(path))
        self.assertEqual(decoded.call_count, 2)
        self.assertEqual(sorted(events), [("p", "u2"), ("t", "t2")])
        self.assertEqual([row[3] for row in seen.values()], [12])

    def test_antigravity_encuentra_imagenes_en_texto_y_en_bytes(self):
        import sqlite3
        path = self.root / "conv.db"
        made = "ñ generate_image Generated image is saved Created At: 2026-12-01T10:00:00Z gemini-3-pro-image"
        with sqlite3.connect(path) as db:
            for table in ("steps(idx integer primary key, metadata blob, step_payload blob)", "gen_metadata(data)",
                          "trajectory_metadata_blob(data)"):
                db.execute("create table " + table)
            db.executemany("insert into steps values (?,null,?)", [
                (0, made.encode()), (1, made), (2, b"\x00\xff generate_video Generated video veo-3.1"),
                (3, b"generate_text"), (4, None)])
        db.close()
        media = app.parse_antigravity_db(str(path))["media"]
        self.assertEqual([(kind, model) for _, kind, model in media],
                         [("image", "gemini-3-pro-image")] * 2 + [("video", "veo-3.1")])

    def test_actividad_de_codex_subagentes_mcp_y_limites(self):
        t = "2026-12-01T10:00:00Z"

        def item(kind, uid, **extra):
            return {"timestamp": t, "type": "event_msg", "payload": {"type": "item_completed", "item": dict(type=kind, id=uid, **extra)}}

        limit = {"timestamp": t, "type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
            "primary": {"used_percent": 100, "resets_at": 123}}}}
        path = self.jsonl("codex.jsonl", [
            {"timestamp": t, "type": "session_meta", "payload": {"id": "x", "source": {"subagent": {"thread_spawn": {}}}}},
            item("UserMessage", "1"), item("CommandExecution", "2"), item("McpToolCall", "3", server="docs"),
            item("FileChange", "4", changes={"/p/a.py": {}, "/p/b.py": {}}), item("ContextCompaction", "5"),
            item("Reasoning", "6"), limit, limit,
            {"timestamp": t, "type": "compacted", "payload": {}},
        ])
        subagent, events = app.parse_codex_activity(path)
        self.assertTrue(subagent)
        self.assertEqual(sorted(k for k, _ in events), ["c", "l", "p", "t", "t", "t"])  # «compacted» no duplica
        self.assertEqual(len(events[("t", "4")][1][2]), 2)

    def test_perfil_agentes_a_la_vez_limites_y_subagentes(self):
        today = dt.date.today()
        day = today.isoformat()
        base = int(time.mktime(dt.datetime(today.year, today.month, today.day, 9, 0).timetuple()))

        def row(session, offset, subagent=False, folder="/p/uno"):
            return (day, "anthropic", "Claude Code", "claude-opus-5-5", 10, folder, 0.1, (1.0, 1.0, 1.0),
                    app.activity_meta(base + offset, session, (1, 1, 8, 0), subagent))

        rows = [row("a", 0), row("b", 60), row("c", 120, True, "/p/dos"), row("a", 4000)]
        activity = [("Claude Code", "l", base, None, "1", False), ("Claude Code", "l", base + 600, None, "2", False),
                    ("Claude Code", "l", base + 7200, None, "3", False), ("Claude Code", "p", base, None, "4", True),
                    ("Claude Code", "p", base, None, "5", False), ("Claude Code", "p", base, None, "5", False)]
        [stream] = app.profile_summary([rows], activity)["streams"]
        self.assertEqual(max(n for _, n in stream["agents"][day]), 3)
        self.assertEqual(sum(s[7] for s in stream["sessions"]), 1)
        self.assertEqual(stream["acts"][day]["l"], 2)  # dos episodios: avisos a menos de 1 h son uno
        self.assertEqual(stream["acts"][day]["p"], 1)  # ni el encargo al subagente ni el repetido
        self.assertEqual(set(stream["projects"][day]), {"uno", "dos"})
        self.assertIn("subagents", stream["measures"])

    def test_ahorro_de_cache_con_tarifas_reales(self):
        with patch.dict(app.PRICES, table={"modelo-prueba": [3e-6, 15e-6, 0.3e-6, 3.75e-6, None]}), \
                patch.object(app, "_rate_memo", {}):
            self.assertAlmostEqual(app.cache_saving("modelo-prueba", 1_000_000), 2.7)
            self.assertIsNone(app.cache_saving("desconocido", 1_000_000))

    def test_gama_de_modelos_por_nombre_y_si_no_por_precio(self):
        table = {"modelo-caro": [8e-6, 40e-6, None, None, None], "nube 4 x": [3e-6, 15e-6, None, None, None],
                 "barato": [1e-7, 5e-7, None, None, None]}
        with patch.dict(app.PRICES, table=table), patch.object(app, "_rate_memo", {}):
            tiers = app.model_tiers({"Opus 9": {"claude-opus-9"}, "Modelo Caro": {"modelo-caro"},
                                     "Nube 4 X": {"nube 4 x"}, "Nube X": set(), "Barato": {"barato"},
                                     "Gemini 9 Flash": set(), "Misterio": set()})
        self.assertEqual(tiers["Opus 9"]["by"], "nombre")
        self.assertEqual(tiers["Modelo Caro"], {"tier": "avanzados", "by": "precio", "price": 40.0})
        self.assertEqual(tiers["Nube 4 X"]["tier"], "equilibrados")
        self.assertEqual(tiers["Nube X"]["by"], "precio de otra versión")
        self.assertEqual(tiers["Barato"]["tier"], "rápidos")
        self.assertEqual(tiers["Gemini 9 Flash"]["tier"], "rápidos")  # «Gemini» no cuenta como «mini»
        self.assertEqual(tiers["Misterio"]["tier"], "sin datos")

    def test_picos_diarios_de_cuota_se_guardan_y_proyectan_por_nombre(self):
        from chostoken import server, state, utils
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / ".ai-usage-state.json"
            with patch.object(state, "STATE_FILE", state_file), \
                    patch.object(state, "_quota_history", None), \
                    patch.object(state, "_quota_daily", None), \
                    patch.object(state, "_quota_daily_dirty", False), \
                    patch.object(state, "_quota_saved_at", 0.0):
                t0 = 1_770_000_000.0
                day = utils.local_day(dt.datetime.fromtimestamp(t0, dt.timezone.utc))
                tile = {
                    "name": "Claude · Trabajo",
                    "key": "claude:abc123",
                    "status": "ok",
                    "windows": [
                        {"label": "5 hours", "windowSeconds": 18000, "usedPercent": 38.4, "resetsAt": "2026-12-21T20:00:00Z"},
                        {"label": "weekly", "windowSeconds": 604800, "usedPercent": 24.0, "resetsAt": "2026-12-28T00:00:00Z"},
                    ],
                }
                state.forecast_windows([tile], now=t0)
                # Una lectura menor el mismo día no rebaja el pico ya registrado.
                tile_low = dict(tile, windows=[
                    {"label": "5 hours", "windowSeconds": 18000, "usedPercent": 12.0, "resetsAt": "2026-12-21T20:00:00Z"},
                    {"label": "weekly", "windowSeconds": 604800, "usedPercent": 29.5, "resetsAt": "2026-12-28T00:00:00Z"},
                ])
                state.forecast_windows([tile_low], now=t0 + 120)
                state.flush_quota(force=True)
                saved = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["quotaDaily"]["claude:abc123"][day], {"5 hours": 38.4, "weekly": 29.5})
                # Al renombrar la tarjeta, la proyección sigue conservando el historial por clave estable.
                renamed = dict(tile, name="Claude · Alias Nuevo")
                peaks = state.quota_peaks_by_tile([renamed])
                self.assertEqual(peaks["Claude · Alias Nuevo"][day], {"5 hours": 38.4, "weekly": 29.5})
                merged = server.merged_profile([], {"Claude · Alias Nuevo": "Max 20x"}, peaks)
                self.assertEqual(merged["quotaPeaks"]["Claude · Alias Nuevo"][day]["5 hours"], 38.4)
                self.assertNotIn("@", json.dumps(saved))


if __name__ == "__main__":
    unittest.main()
