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
