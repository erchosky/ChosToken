"""Regresiones de valoración y huella: solo datos ficticios y fuentes simuladas."""

import datetime as dt
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ai_usage as app


class CosteYHuella(unittest.TestCase):
    def setUp(self):
        state = patch.multiple(app, PRICES=dict(app.PRICES, table={}, version=0), _rate_memo={})
        state.start()
        self.addCleanup(state.stop)

    def test_tarifa_ambigua_no_depende_del_orden(self):
        rates = [1, 2, 0.1, 1.25, 2]
        ambiguous = {
            "un-distribuidor/claude-prueba": rates,
            "otro-distribuidor/claude-prueba": [1, 2, None, 1.25, 2],
        }
        for table in (ambiguous, dict(reversed(list(ambiguous.items())))):
            app.PRICES["table"] = table
            app._rate_memo.clear()
            self.assertIsNone(app.cost_of("claude-prueba", (0, 0, 10, 0)))
        app.PRICES["table"]["anthropic/claude-prueba"] = rates
        app._rate_memo.clear()
        self.assertEqual(app.cost_of("Claude prueba", (0, 0, 10, 0)), 1.0)

    def test_tarifa_oficial_cero_y_cache_cero_no_son_falta_de_datos(self):
        app.PRICES["table"] = {"gratis": [0, 0, None, None, None],
                               "gpt-prueba": [1, 2, None, 0, None]}
        self.assertEqual(app.cost_of("gratis", (2, 3, 0, 0)), 0.0)
        self.assertEqual(app.cost_of("gpt-prueba", (0, 0, 0, 0, 5)), 0.0)
        self.assertIsNone(app.cost_of("gpt-prueba", None))

    def test_tabla_guardada_descarta_filas_malformadas_sin_perder_las_validas(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "precios.json").write_text(json.dumps({
                "_fecha": "2026-01-02", "_usd_eur": "inválido",
                "precios": {"válida": [1, 2, 0, None, None],
                            "negativa": [1, -2, 0, None, None],
                            "caché-malformada": [1, 2, [], None, None],
                            "no-finita": [1, 2, float("inf"), None, None],
                            "corta": [1, 2], "booleana": [True, 2, None, None, None]},
            }), encoding="utf-8")
            with patch.multiple(app, HERE=root, DATA=root):
                app.load_prices()
                self.assertEqual(app.PRICES["table"], {"válida": (1, 2, 0, None, None)})
                self.assertGreater(app.PRICES["usd_eur"], 0)

    def test_precurso_malformado_no_impide_actualizar_cambio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def endpoint(request, timeout):
                if request.full_url == app.LITELLM_URL:
                    return io.BytesIO(b"[]")
                self.assertEqual(request.full_url, app.FX_URL)
                return io.BytesIO(b'{"rates":{"EUR":0.95}}')

            with patch.multiple(app, HERE=root, DATA=root), patch.object(
                    app.urllib.request, "urlopen", side_effect=endpoint):
                self.assertTrue(app.refresh_prices_if_old())
                self.assertEqual(app.PRICES["usd_eur"], 0.95)

    def test_coste_cero_desconocido_y_parcial_por_dia_y_fila(self):
        today = dt.date.today()
        dates = [(today - dt.timedelta(days=i)).isoformat() for i in range(3)]
        rows = [
            (dates[0], "openai", "Sin tarifa", "m1", 10, "/p1", None, (1, 2, 3)),
            (dates[1], "openai", "Gratuito", "m2", 20, "/p2", 0.0, (1, 2, 3)),
            (dates[2], "openai", "Mixto", "m3", 30, "/p3", 2.0, (1, 2, 3)),
            (dates[2], "openai", "Mixto", "m4", 40, "/p3", None, (1, 2, 3)),
        ]
        summary = app.usage_summary([rows])
        costs = summary["cost"]
        self.assertEqual(costs["byDay"], dict(zip(dates, (None, 0.0, 2.0))))
        self.assertIsNone(costs["today"])
        self.assertEqual((costs["cost30"], costs["pricedTokens"], costs["unpricedTokens"]), (2, 50, 50))
        self.assertEqual(costs["coverageByDay"][dates[2]], {"pricedTokens": 30, "unpricedTokens": 40})
        models = {row["model"]: row for row in summary["models"]}
        self.assertIsNone(models["m1"]["cost30"])
        self.assertEqual(models["m1"]["unpricedTokensToday"], 10)
        tools = {row["tool"]: row for row in summary["tools"]}
        self.assertEqual((tools["Mixto"]["cost30"], tools["Mixto"]["unpricedTokens30"]), (2, 40))
        self.assertEqual(app.usage_summary([[]])["cost"]["today"], 0)
        self.assertEqual(app.usage_summary([[rows[0]]])["cost"]["cost30"], None)

    def test_antigravity_conserva_cobertura_y_no_confunde_cero_con_sin_precio(self):
        day = dt.date.today().isoformat()
        app.PRICES["table"] = {"gemini-gratis": (0, 0, None, None, None)}
        rows = [
            (day, "gemini", "gemini-gratis", "", 10, "", (10, 0, 0, 0)),
            (day, "gemini", "gemini-desconocido", "", 20, "", (20, 0, 0, 0)),
            (None, "gemini", "gemini-desconocido", "", 30, "", (30, 0, 0, 0)),
            (day, "openai", "gpt-prueba", "", 40, "", (40, 0, 0, 0)),
        ]
        records, summary = app.antigravity_summary(rows, [])
        self.assertEqual(len(records), 2)
        self.assertEqual(summary["unknownDateTokens"], 30)
        self.assertEqual(summary["excludedOtherFamilies"], {"openai": 40})
        self.assertEqual((summary["cost"], summary["pricedTokens"], summary["unpricedTokens"]), (0.0, 10, 50))
        self.assertEqual(summary["unpricedTokens30"], 20)
        month = summary["months"][0]
        self.assertEqual((month["cost"], month["pricedTokens"], month["unpricedTokens"]), (0.0, 10, 20))
        unpriced = next(model for model in summary["models"] if model["unpricedTokens"])
        self.assertIsNone(unpriced["cost"])
        self.assertIsNone(app.antigravity_summary(rows[1:2], [])[1]["cost"])

    def test_la_huella_no_pierde_valores_pequenos_al_agregar(self):
        today = dt.date.today()
        rows = [((today - dt.timedelta(days=i)).isoformat(), "openai", "Codex", "gpt-prueba", 1,
                 "", None, (0.0004, 0.0002, 0.0003)) for i in range(2)]
        impact = app.usage_summary([rows])["impact"]
        self.assertAlmostEqual(impact["wh30"], 0.0008)
        self.assertAlmostEqual(sum(day["wh"] for day in impact["byDay"].values()), 0.0008)
        self.assertAlmostEqual(sum(day[3] for day in impact["byFamily"][0]["byDay"].values()), 0.0006)
