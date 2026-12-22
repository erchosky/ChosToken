"""Regresiones de rendimiento y exactitud, exclusivamente con datos sintéticos."""
import collections
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from chostoken import pricing, state, utils
from chostoken.providers import antigravity, codex, gemini


class MotorIncremental(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.root = Path(tmp.name)
        self.addCleanup(tmp.cleanup)
        for obj, attr, value in ((utils, "_inventory_previous", collections.OrderedDict()),
                                 (utils, "_tails", collections.OrderedDict()),
                                 (utils, "_ag_steps", collections.OrderedDict()),
                                 (utils, "_activity", {}), (codex, "_codex_scores", {}),
                                 (codex, "_codex_parts", {})):
            ctx = patch.object(obj, attr, value)
            ctx.start()
            self.addCleanup(ctx.stop)
        utils.begin_inventory_cycle()
        self.addCleanup(utils.begin_inventory_cycle)

    def test_arbol_ilegible_no_baja_a_cero_ni_esconde_bajas_reales(self):
        files = self.root / "sessions"
        a, b = files / "a", files / "b"
        a.mkdir(parents=True)
        b.mkdir()
        old = a / "old.jsonl"
        sibling = b / "sibling.jsonl"
        old.write_text("1")
        sibling.write_text("2")
        def parser(path):
            return Path(path).read_text()
        with patch.object(utils, "CACHES", {}):
            cache = utils.FileCache(parser)
        def cycle():
            utils.begin_inventory_cycle()
            return {p: cache.get(p, stamp) for p, stamp in utils.tree_files(files, source="Codex")}
        self.assertEqual(cycle(), {str(old):"1", str(sibling):"2"})
        original = os.scandir
        def deny(path):
            if Path(path) == a:
                raise PermissionError("fixture")
            return original(path)
        # Aunque cambie físicamente el archivo bloqueado, no se abre hasta recuperar acceso.
        old.write_text("10")
        sibling.unlink()
        fresh = b / "added.jsonl"
        fresh.write_text("3")
        with patch.object(utils.os, "scandir", side_effect=deny):
            self.assertEqual(cycle(), {str(old):"1", str(fresh):"3"})
            self.assertEqual(utils.incomplete_inventories(), {"Codex"})
        self.assertEqual(cycle(), {str(old):"10", str(fresh):"3"})
        self.assertEqual(utils.incomplete_inventories(), set())
        old.unlink()
        self.assertEqual(cycle(), {str(fresh):"3"})

    def test_codex_perfil_bloqueado_no_resucita_si_lo_desvinculas(self):
        profile = self.root / ".codex-trabajo"
        sessions = profile / "sessions"
        sessions.mkdir(parents=True)
        event = {"timestamp": "2026-04-04T10:00:00Z", "payload": {
            "type": "token_count", "info": {"total_token_usage": {"total_tokens": 9}}}}
        (sessions / "session.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")
        detached = set()
        original = Path.lstat
        def deny(path, *args, **kwargs):
            if path == profile:
                raise PermissionError("fixture")
            return original(path, *args, **kwargs)
        def collect():
            utils.begin_inventory_cycle()
            return sum(row[4] for row in codex.codex_data()[0])
        with patch.object(utils, "HOME", self.root), patch.object(utils, "CODEX_DIR", profile), \
                patch.object(state, "unlinked_profiles", side_effect=lambda: detached), \
                patch.object(state, "tile_aliases", return_value={}), \
                patch.object(state, "account_aliases", return_value={}), \
                patch.object(codex, "_codex_memo", utils.LastResult()):
            self.assertEqual(collect(), 9)
            with patch.object(Path, "lstat", deny):
                self.assertEqual(collect(), 9)
                self.assertIn("Codex", utils.incomplete_inventories())
                detached.add("codex/trabajo")
                self.assertEqual(collect(), 0)

    @staticmethod
    def msg(i):
        return {"type":"gemini", "id":str(i), "timestamp":"2026-12-01T10:00:00Z",
                "model":"gemini-pro", "tokens":{"input":100,"output":20,"total":120},
                "content":[{"text":"x"*120}], "toolCalls":[{"name":"read_file","id":f"t{i}"}]}

    def test_gemini_una_linea_nueva_no_redecodifica_3000(self):
        p = self.root / "session-incremental.jsonl"
        with p.open("wb") as stream:
            for i in range(3000):
                stream.write((json.dumps(self.msg(i))+"\n").encode())
        def decode():
            with patch.object(utils, "json_object", wraps=utils.json_object) as spy:
                parsed = gemini.parse_gemini_session(str(p))
                return parsed, spy.call_count
        first, calls = decode()
        self.assertEqual((len(first[0]), len(first[1]), calls), (3000,3000,3000))
        with p.open("ab") as stream:
            stream.write((json.dumps(self.msg(3000))+"\n").encode())
        result, calls = decode()
        self.assertEqual((len(result[0]),len(result[1]),calls), (3001,3001,1))
        self.assertEqual(len(first[0]),3000)  # no muta las instantáneas anteriores
        utils._tails.clear()
        baseline, calls = decode()
        self.assertEqual(calls,3001)
        self.assertEqual(result, baseline)

    def test_gemini_parcial_rotacion_truncado_cambio_proyecto(self):
        root = self.root / "p"
        chats = root / "chats"
        chats.mkdir(parents=True)
        marker = root / ".project_root"
        p = chats / "session-1.jsonl"
        marker.write_text("primero")
        def append(b):
            with p.open("ab") as f:
                f.write(b)
        row=lambda i:(json.dumps(self.msg(i))+"\n").encode()
        # Lee una escritura incompleta y luego exactamente los eventos al completarse.
        p.write_bytes(row(1))
        self.assertEqual(len(gemini.parse_gemini_session(p)[0]),1)
        line=row(2)
        append(line[:15])
        self.assertEqual(len(gemini.parse_gemini_session(p)[0]),1)
        append(line[15:])
        result=gemini.parse_gemini_session(p)
        self.assertEqual(set(result[0]),{"1","2"})
        marker.write_text("segundo")
        self.assertTrue(all(r[5]=="segundo" for r in gemini.parse_gemini_session(p)[0].values()))
        p.write_bytes(row(3))
        self.assertEqual(set(gemini.parse_gemini_session(p)[0]),{"3"})
        replacement = chats / "replacement"
        replacement.write_bytes(row(8)+row(9))
        os.replace(replacement,p)
        self.assertEqual(set(gemini.parse_gemini_session(p)[0]),{"8","9"})

    def test_codex_una_fila_no_recalcula_las_4800_previas(self):
        d = dt.date.today().isoformat()
        def row(n):
            return (d, "openai", "Codex", "test",n,"", (n,0,0,0), 1700000000)
        data = {str(i):([row(7) for _ in range(60)],None,None,str(i)) for i in range(80)}
        def history():
            return codex.codex_history([],[(None, [(p,(0,len(v[0]))) for p,v in data.items()])],[])
        with patch.object(codex.codex_files,"get",side_effect=lambda p,s:data[p]), \
                patch.object(codex.codex_activity_files,"get",return_value=None), \
                patch.object(state,"tile_aliases",return_value={}), \
                patch.object(pricing,"cost_of",return_value=None) as cost, \
                patch.object(codex.impact,"impact_of",return_value=(0,0,0)) as impact:
            before=history()
            self.assertEqual((len(before[0]),cost.call_count, impact.call_count),(4800,4800,4800))
            cost.reset_mock(); impact.reset_mock()
            data["79"]=(data["79"][0]+[row(8)],None,None,"79")
            after=history()
            self.assertEqual((len(after[0]),cost.call_count,impact.call_count),(4801,1,1))
            self.assertEqual(after[1][0]["total"],4800*7+8)
            codex._codex_scores.clear(); codex._codex_parts.clear()
            self.assertEqual(after,history())  # salida completa idéntica en frío
            with patch.dict(pricing.PRICES, version=pricing.PRICES["version"]+1):
                cost.reset_mock()
                history()
                self.assertEqual(cost.call_count,4801)
            # Sustitución y baja confirmada: descartar contribuciones viejas.
            data["79"]=([row(9)],None,None,"79"); del data["0"]
            result=history()
            self.assertEqual(result[1][0]["total"],78*60*7+9)
            self.assertNotIn("0",codex._codex_parts)

    def test_antigravity_fecha_desconocida_no_es_fecha_del_archivo(self):
        # Codificación mínima protobuf (usa solo números/fichas inventados).
        from test_ai_usage import pb
        path = self.root/"fixture.db"
        con=sqlite3.connect(path)
        try:
            for table in ("steps(idx integer primary key, metadata, step_payload)","gen_metadata(data)",
                          "trajectory_metadata_blob(data)"):
                con.execute("CREATE TABLE "+table)
            fields=pb(4,pb(2,100)+pb(3,10))+pb(19,"gemini-fixture")
            con.execute("INSERT INTO gen_metadata VALUES (?)",(pb(1,fields),))
            con.commit()
        finally:
            con.close()
        for stamp in (1700000000, dt.datetime.now().timestamp()):
            os.utime(path, (stamp, stamp))
            parsed=antigravity.parse_antigravity_db(str(path))["tokens"]
            self.assertIsNone(parsed[0][0])
            self.assertIsNone(parsed[0][7])
            with patch.object(state,"custom_alias",return_value=None):
                rows,stats=antigravity.antigravity_summary(parsed,[])
            self.assertEqual(rows,[])
            self.assertEqual((stats["total"],stats["unknownDateTokens"],stats["models"][0]["today"]),(110,110,0))

    def test_version_cache_por_lector_invalida_solo_ese_lector(self):
        from chostoken import parsed_store
        store = self.root / "parsed.pickle"
        p_a = self.root / "a.jsonl"
        p_b = self.root / "b.jsonl"
        p_a.write_text("a\n", encoding="utf-8")
        p_b.write_text("b\n", encoding="utf-8")

        def reader_a(path):
            return {"reader": "a"}

        def reader_b(path):
            return {"reader": "b"}

        with patch.dict(utils.CACHES, {}, clear=True), patch.object(utils, "DATA", self.root):
            ca = utils.FileCache(reader_a, version=1)
            cb = utils.FileCache(reader_b, version=1)
            sa = utils.file_stamp(str(p_a))
            sb = utils.file_stamp(str(p_b))
            ca.entries[str(p_a)] = (sa, {"reader": "a"})
            ca.pending.add(str(p_a))
            ca.dirty = True
            cb.entries[str(p_b)] = (sb, {"reader": "b"})
            cb.pending.add(str(p_b))
            cb.dirty = True
            self.assertTrue(parsed_store.save(store, ()))

        # Subir solo la versión de reader_a: reader_b debe seguir cargando sin invalidarse.
        with patch.dict(utils.CACHES, {}, clear=True), patch.object(utils, "DATA", self.root):
            ca2 = utils.FileCache(reader_a, version=2)
            cb2 = utils.FileCache(reader_b, version=1)
            parsed_store.read(store, ())
            self.assertEqual(ca2.entries, {})
            self.assertTrue(ca2.reset_pending)
            self.assertIn(str(p_b), cb2.entries)
            self.assertFalse(cb2.reset_pending)

    def test_parse_time_fast_path_y_local_day_epoch(self):
        utils._PARSE_TIME_CACHE.clear()
        utils._DAY_CACHE.clear()
        for text in ("2026-12-21T16:52:03Z", "2026-12-21T16:52:03.123Z", "2026-12-21T16:52:03.123456Z"):
            m1 = utils.parse_time(text)
            m2 = utils.parse_time(text)
            self.assertIsNotNone(m1)
            self.assertEqual(m1, m2)
            self.assertEqual(utils.local_day_epoch(int(m1.timestamp())), utils.local_day(m1))
        self.assertIsNone(utils.parse_time("not-a-timestamp"))
        self.assertIsNone(utils.parse_time(True))

    def test_pasada_unica_claude_y_codex_con_resume_log(self):
        from chostoken.providers import claude
        cpath = self.root / "claude.jsonl"
        rows = [
            {"type": "user", "uuid": "u1", "sessionId": "s1", "timestamp": "2026-12-01T10:00:00Z",
             "message": {"content": "Hola"}},
            {"type": "assistant", "uuid": "a1", "requestId": "r1", "sessionId": "s1",
             "timestamp": "2026-12-01T10:00:05Z",
             "message": {"id": "m1", "model": "claude-sonnet-4", "usage": {
                 "input_tokens": 10, "output_tokens": 5, "cache_creation_input_tokens": 0,
                 "cache_read_input_tokens": 0},
                 "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]}},
        ]
        cpath.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        usage1, (sess1, _, ev1) = claude.parse_claude_session(str(cpath))
        self.assertEqual(len(usage1), 1)
        self.assertEqual(sess1, "s1")
        self.assertIn(("p", "u1"), ev1)
        self.assertIn(("t", "t1"), ev1)
        # Anexar un turno y verificar lectura incremental.
        with cpath.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "uuid": "u2", "sessionId": "s1",
                                "timestamp": "2026-12-01T10:01:00Z", "message": {"content": "Sigue"}}) + "\n")
        usage2, (_, _, ev2) = claude.parse_claude_session(str(cpath))
        self.assertEqual(len(usage2), 1)
        self.assertIn(("p", "u1"), ev2)
        self.assertIn(("p", "u2"), ev2)
        # timeline_owner con times precomputados coincide con llamada normal.
        entries = [[100, "a"], [200, "b"], [300, "c"]]
        times = [t for t, _ in entries]
        for moment in (50, 100, 150, 200, 299, 400):
            self.assertEqual(claude.timeline_owner(entries, moment), claude.timeline_owner(entries, moment, times))

        xpath = self.root / "codex.jsonl"
        xrows = [
            {"type": "session_meta", "timestamp": "2026-12-01T10:00:00Z",
             "payload": {"id": "xs1", "creator_account_id": "acc1"}},
            {"type": "event_msg", "timestamp": "2026-12-01T10:00:01Z",
             "payload": {"type": "token_count", "info": {"total_token_usage": {
                 "input_tokens": 20, "cached_input_tokens": 0, "output_tokens": 5,
                 "cache_write_input_tokens": 0, "total_tokens": 25}},
                 "rate_limits": {"primary": {"window_minutes": 300, "used_percent": 100, "resets_at": 1800000000}}}},
        ]
        xpath.write_text("\n".join(json.dumps(r) for r in xrows) + "\n", encoding="utf-8")
        (xrecs, xlim, xacc, xsid), (_, xev), _ = codex.parse_codex_session(str(xpath))
        self.assertEqual((len(xrecs), xacc, xsid), (1, "acc1", "xs1"))
        self.assertIsNotNone(xlim)
        self.assertTrue(any(k[0] == "l" for k in xev))

    def test_antigravity_pb_fields_view_equivalencia(self):
        from test_ai_usage import pb
        blob = pb(1, pb(4, pb(1, 5) + pb(2, 100) + pb(3, 10)) + pb(19, "gemini-test"))
        f_copy = antigravity.pb_fields(blob)
        f_view = antigravity.pb_fields_view(blob)
        self.assertEqual(set(f_copy), set(f_view))
        self.assertEqual(bytes(f_view[1][0]), f_copy[1][0])

    def test_gemini_messages_streaming_y_ttl(self):
        jpath = self.root / "s.json"
        jpath.write_text(json.dumps({"messages": [{"id": "1", "type": "user", "content": "hi"}]}), encoding="utf-8")
        self.assertEqual(len(gemini.gemini_messages(str(jpath))), 1)
        jlpath = self.root / "s.jsonl"
        jlpath.write_text(
            json.dumps({"$set": {"messages": [{"id": "1", "type": "user"}]}}) + "\n"
            + json.dumps({"id": "2", "type": "gemini"}) + "\n", encoding="utf-8")
        self.assertEqual(len(gemini.gemini_messages(str(jlpath))), 2)
        with patch.object(gemini, "_gemini_cli_cache", {"at": 0.0, "checked": False, "path": None}), \
                patch.object(gemini, "_find_gemini_cli_package", return_value="/fake/pkg") as find:
            self.assertEqual(gemini.gemini_cli_installed(), "/fake/pkg")
            self.assertEqual(gemini.gemini_cli_installed(), "/fake/pkg")
            self.assertEqual(find.call_count, 1)
