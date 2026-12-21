"""Datos ajenos con formas inesperadas: ninguno puede dejar sin datos a toda una herramienta ni cortar una respuesta."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request

import ai_usage as app  # noqa: F401  (la fachada deja el paquete enlazado)
from chostoken import aliases, exports, profile, quota, server, state, utils
from chostoken.providers import claude, claude_auth, codex, gemini

WEIRD = (None, True, -1, float("inf"), "", "x", [], [1], [[1]], [["a", "b"]], {}, {"a": [1]}, {"a": [[1]]})
HALF_EMOJI = "Ana \ud83d"


class Respuesta:
    status = 200

    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def read(self, *_):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None


def jwt(claims: dict) -> str:
    return "h." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".f"


class ConCarpeta(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for target, name, value in (
                (utils, "HOME", self.root), (utils, "DATA", self.root), (utils, "CODEX_DIR", self.root / ".codex"),
                (state, "STATE_FILE", self.root / "estado.json"), (state, "_state_cache", None),
                (claude, "_timeline", None), (claude, "_claude_cache", {}), (claude, "_profile_info", {})):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def save_state(self, **sections):
        state.STATE_FILE.write_text(json.dumps(sections), encoding="utf-8")
        state._invalidate_state_cache()


class Lectores(ConCarpeta):
    def test_un_lector_que_falla_solo_pierde_su_archivo(self):
        path = self.root / "a.txt"
        path.write_text("x", encoding="utf-8")

        def broken(_):
            raise AttributeError("forma inesperada")

        with patch.dict(utils.CACHES):
            cache = utils.FileCache(broken)
            self.assertIsNone(cache.get(str(path)))
            self.assertTrue(cache.has_failures())

    def test_json_anidado_en_exceso_se_descarta(self):
        with patch.object(utils.json, "loads", side_effect=RecursionError):
            self.assertIsNone(utils.json_object(b"[]"))

    def test_una_fila_rara_no_pierde_el_consumo_de_la_sesion(self):
        when = "2026-12-20T10:00:00Z"
        rows = [
            {"type": "user", "uuid": "u1", "timestamp": when, "message": {"role": "user", "content": [{"type": []}]}},
            {"type": "assistant", "uuid": "u2", "requestId": "r", "timestamp": when,
             "message": {"id": "m", "type": "message", "model": "claude-opus-5",
                         "content": [{"type": "tool_use", "id": "t", "name": "Edit", "input": {"file_path": HALF_EMOJI}}],
                         "usage": {"input_tokens": 3, "output_tokens": 4}}}]
        path = self.root / "s.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        seen, _ = claude.parse_claude_session(str(path))
        self.assertEqual([row[3] for row in seen.values()], [7])
        path = self.root / "session-g.jsonl"
        path.write_text(json.dumps({"id": "g", "type": "gemini", "timestamp": when, "model": "gemini-3-pro",
                                    "toolCalls": True, "tokens": {"input": 5, "output": 6, "total": 11}}) + "\n",
                        encoding="utf-8")
        seen, _ = gemini.parse_gemini_session(str(path))
        self.assertEqual([row[4] for row in seen.values()], [11])


class Estado(ConCarpeta):
    def test_secciones_con_otra_forma(self):
        session = {"token": "t", "expires": None, "account": "acc", "plan": "max", "tier": None, "store": ("file", "x")}
        for value in WEIRD:
            with self.subTest(value=value):
                self.save_state(claudeTimeline=value, freeAccounts=value, hiddenTiles=value, tileOrder=value,
                                pinnedTiles=value)
                claude._timeline = None
                claude.account_timeline([{"account": "acc", "dir": self.root / ".claude"}])
                with patch.object(claude, "claude_credentials", return_value=[dict(session)]), \
                        patch.object(claude, "claude_profile_info", return_value={}), \
                        patch.object(claude, "fetch_claude_usage", return_value=([], None)):
                    self.assertEqual(len(claude.claude_limits_uncached([], False)), 1)
                exports.export_backup()

    def test_la_linea_de_tiempo_conserva_lo_valido(self):
        key = state.profile_key(self.root / ".claude")
        self.save_state(claudeTimeline={key: [[5, "acc"], [1], "x", [None, "b"]]})
        self.assertEqual(claude.account_timeline([{"account": "acc", "dir": self.root / ".claude"}]), {key: [[5, "acc"]]})


class Cuotas(ConCarpeta):
    def test_ventanas_en_vivo_de_codex(self):
        good = {"used_percent": 7, "limit_window_seconds": 18000, "reset_at": 1797000000}
        for value in WEIRD:
            with self.subTest(value=value):
                body = {"rate_limit": {"primary_window": {"used_percent": value, "limit_window_seconds": 604800},
                                       "secondary_window": good}}
                self.assertIn(("5 hours", 7.0), [(w["label"], w["usedPercent"]) for w in codex.codex_live_windows(body)])
                codex.codex_live_windows({"rate_limit": value})
                codex.codex_live_windows(value)

    def test_codex_usa_el_otro_perfil_si_una_sesion_ha_caducado(self):
        for name, expires in ((".codex", 9e9), (".codex-otra", 1)):
            folder = self.root / name
            folder.mkdir()
            (folder / "auth.json").write_text(json.dumps(
                {"tokens": {"access_token": jwt({"exp": expires}), "account_id": "acc"}}), encoding="utf-8")
        body = {"rate_limit": {"primary_window": {"used_percent": 7, "limit_window_seconds": 18000}}}
        with patch.dict(codex._codex_live_cache, {"at": 0.0, "value": {}, "profiles": None}), \
                patch.object(codex, "renew_codex", return_value=None), \
                patch.object(utils, "open_provider_request", return_value=Respuesta(body)):
            self.assertEqual(list(codex.codex_live_limits(True)), ["acc"])

    def test_cubos_de_gemini(self):
        creds = self.root / "oauth_creds.json"
        creds.write_text(json.dumps({"access_token": "t", "expiry_date": 9e15}), encoding="utf-8")
        good = {"modelId": "gemini-3-pro", "remainingFraction": .4}
        for value in WEIRD:
            with self.subTest(value=value):
                body = {"cloudaicompanionProject": "p", "currentTier": value, "buckets": [value, good]}
                with patch.object(utils, "open_provider_request", side_effect=lambda *_: Respuesta(body)):
                    tile, = gemini.gemini_cli_limits_uncached(None, creds, {}, "Gemini CLI")
                self.assertEqual([w["label"] for w in tile["windows"]], ["Pro"])

    def test_credenciales_de_claude_prefieren_la_sesion_vigente(self):
        profiles = []
        for name, expires in ((".claude", 1), (".claude-b", 9e15)):
            folder = self.root / name
            folder.mkdir()
            (folder / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
                "accessToken": name, "expiresAt": expires, "accountUuid": "acc"}}), encoding="utf-8")
            profiles.append({"dir": folder, "account": None})
        with patch.object(utils, "SYSTEM", "Linux"):
            self.assertEqual([s["token"] for s in claude_auth.claude_credentials(profiles)], [".claude-b"])

    def test_tras_un_429_no_se_insiste(self):
        session = {"token": "t", "expires": None, "account": "acc", "plan": "max", "tier": None, "store": ("file", "x")}
        with patch.object(claude, "claude_credentials", side_effect=lambda _: [dict(session)]), \
                patch.object(claude, "claude_profile_info", return_value={}), \
                patch.object(claude, "fetch_claude_usage", return_value=(None, "429")) as query:
            for _ in range(3):
                tile, = claude.claude_limits_uncached([], False)
                self.assertEqual(tile["status"], "error")
            self.assertEqual(query.call_count, 1)
            account, (_, saved, mark) = next(iter(claude._claude_cache.items()))
            claude._claude_cache[account] = (time.time() - 181, saved, mark)
            claude.claude_limits_uncached([], False)
            self.assertEqual(query.call_count, 2)


class TextoYNombres(ConCarpeta):
    def test_medio_emoji(self):
        with self.assertRaises(aliases.AliasValidationError):
            aliases.validate_alias_name(HALF_EMOJI)
        with self.assertRaises(ValueError):
            profile.clean_profile_text(HALF_EMOJI, 40)
        exports.csv_bytes(["a"], [[HALF_EMOJI]])

    def test_la_copia_responde_aunque_haya_texto_cortado(self):
        self.save_state(hiddenTiles=[HALF_EMOJI])
        srv = server.LocalHTTPServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        request = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/api/backup",
                                         headers={"X-ChosToken": srv.capability})
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(json.loads(response.read())["format"], "chostoken-backup")

    def test_nombre_de_modelo_con_punto(self):
        for name, shown in (("anthropic/claude-opus-4.5", "Opus 4.5"), ("claude-3.5-haiku", "Haiku 3.5"),
                            ("claude-opus-4-5-20251101", "Opus 4.5"), ("claude-opus-4@20250514", "Opus 4")):
            self.assertEqual(profile.model_display(name), shown)

    def test_numeros(self):
        self.assertEqual([v for v in (0, 1.5, True, None, "1", float("nan"), float("inf")) if quota.is_number(v)], [0, 1.5])


if __name__ == "__main__":
    unittest.main()
