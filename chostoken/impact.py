"""Huella ambiental estimada (electricidad en Wh y agua directa/total en mL)."""

from __future__ import annotations

from functools import lru_cache

from chostoken import utils

# Estimación operativa por millón de tokens combinando telemetría de proveedores y literatura
# 2025–2026: Google Cloud (Elsworth et al., arXiv:2508.15734), OpenAI (Chun et al., dic. 2026),
# Jegham et al. («How Hungry is AI?», arXiv:2505.09598), Epoch AI (2025), Microsoft FY25 y AWS 2026.
# Relación física de inferencia: entrada sin caché 1x, lectura de caché KV 0,1x, escritura 1,25x,
# salida/razonamiento 5x. El agua separa refrigeración directa in situ de la huella total con red.

IMPACT_CLOUD = {
    "gemini": {"pue": 1.09, "wue_direct": 1.15, "wue_indirect": 1.96},      # Google Cloud (L/kWh)
    "openai": {"pue": 1.12, "wue_direct": 0.27, "wue_indirect": 2.50},      # OpenAI / Azure (L/kWh)
    "anthropic": {"pue": 1.12, "wue_direct": 0.12, "wue_indirect": 2.50},   # Anthropic / AWS (L/kWh)
    "other": {"pue": 1.12, "wue_direct": 0.30, "wue_indirect": 2.50},
}

# Energía base IT en Wh por 1 millón de tokens de entrada sin caché (antes de aplicar PUE).
IMPACT_TIERS = {
    "gemini": (
        ("flash-lite", "Gemini Flash Lite", 60.0),
        ("flash", "Gemini Flash", 120.0),
        ("hydrogen", "Gemini Flash / Hydrogen", 120.0),
        ("gemma", "Gemma / ligero", 60.0),
        ("default", "Gemini Pro / Frontier", 260.0),
    ),
    "openai": (
        ("nano", "GPT Nano / Mini", 100.0),
        ("mini", "GPT Nano / Mini", 100.0),
        ("spark", "GPT Nano / Mini", 100.0),
        ("o3", "OpenAI Razonamiento (o3/o4)", 420.0),
        ("o4", "OpenAI Razonamiento (o3/o4)", 420.0),
        ("o1", "OpenAI Razonamiento (o3/o4)", 420.0),
        ("pro", "OpenAI Razonamiento / Pro", 420.0),
        ("default", "GPT / Codex estándar", 280.0),
    ),
    "anthropic": (
        ("haiku", "Claude Haiku", 100.0),
        ("opus", "Claude Opus", 480.0),
        ("default", "Claude Sonnet", 300.0),
    ),
}

IMPACT_REFERENCE = [
    {"family": "gemini", "tier": "Gemini Flash Lite", "inWhPerM": round(60.0 * 1.09, 1),
     "outWhPerM": round(60.0 * 5.0 * 1.09, 1), "cacheWhPerM": round(60.0 * 0.1 * 1.09, 1),
     "waterDirectMlPerKwh": 1150, "waterTotalMlPerKwh": 3110},
    {"family": "gemini", "tier": "Gemini Flash", "inWhPerM": round(120.0 * 1.09, 1),
     "outWhPerM": round(120.0 * 5.0 * 1.09, 1), "cacheWhPerM": round(120.0 * 0.1 * 1.09, 1),
     "waterDirectMlPerKwh": 1150, "waterTotalMlPerKwh": 3110},
    {"family": "gemini", "tier": "Gemini Pro / Frontier", "inWhPerM": round(260.0 * 1.09, 1),
     "outWhPerM": round(260.0 * 5.0 * 1.09, 1), "cacheWhPerM": round(260.0 * 0.1 * 1.09, 1),
     "waterDirectMlPerKwh": 1150, "waterTotalMlPerKwh": 3110},
    {"family": "openai", "tier": "GPT Mini / Nano", "inWhPerM": round(100.0 * 1.12, 1),
     "outWhPerM": round(100.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(100.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 270, "waterTotalMlPerKwh": 2770},
    {"family": "openai", "tier": "GPT / Codex estándar", "inWhPerM": round(280.0 * 1.12, 1),
     "outWhPerM": round(280.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(280.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 270, "waterTotalMlPerKwh": 2770},
    {"family": "openai", "tier": "OpenAI Razonamiento (o3/o4)", "inWhPerM": round(420.0 * 1.12, 1),
     "outWhPerM": round(420.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(420.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 270, "waterTotalMlPerKwh": 2770},
    {"family": "anthropic", "tier": "Claude Haiku", "inWhPerM": round(100.0 * 1.12, 1),
     "outWhPerM": round(100.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(100.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 120, "waterTotalMlPerKwh": 2620},
    {"family": "anthropic", "tier": "Claude Sonnet", "inWhPerM": round(300.0 * 1.12, 1),
     "outWhPerM": round(300.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(300.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 120, "waterTotalMlPerKwh": 2620},
    {"family": "anthropic", "tier": "Claude Opus", "inWhPerM": round(480.0 * 1.12, 1),
     "outWhPerM": round(480.0 * 5.0 * 1.12, 1), "cacheWhPerM": round(480.0 * 0.1 * 1.12, 1),
     "waterDirectMlPerKwh": 120, "waterTotalMlPerKwh": 2620},
]


_PROFILE_CACHE: dict[tuple[str, str], tuple[float, float, float, float]] = {}


@lru_cache(maxsize=256)
def impact_profile(family: str, model: str) -> tuple[float, float, float, float]:
    """Devuelve (wh_entrada_por_M_con_PUE, wue_directo_ml_por_Wh, wue_total_ml_por_Wh, pue)."""
    fam = family if family in IMPACT_CLOUD else utils.family_of(model, "other")
    cloud = IMPACT_CLOUD.get(fam, IMPACT_CLOUD["other"])
    m = (model or "").lower()
    base_in = 250.0
    for token, _, wh in IMPACT_TIERS.get(fam, ()):
        if token == "default" or token in m:
            base_in = wh
            break
    # L/kWh equivale numéricamente a mL/Wh.
    direct_ml_per_wh = cloud["wue_direct"]
    total_ml_per_wh = cloud["wue_direct"] + cloud["wue_indirect"]
    return base_in * cloud["pue"], direct_ml_per_wh, total_ml_per_wh, cloud["pue"]


def impact_of(family: str, model: str, breakdown, total_tokens: int = 0) -> tuple[float, float, float]:
    """Devuelve (electricidad_Wh, agua_directa_mL, agua_total_mL) de un registro."""
    key = (family, model)
    profile = _PROFILE_CACHE.get(key)
    if profile is None:
        profile = impact_profile(family, model)
        if len(_PROFILE_CACHE) >= 512:
            _PROFILE_CACHE.clear()
        _PROFILE_CACHE[key] = profile
    wh_in_m, direct_ml_wh, total_ml_wh, _ = profile
    if breakdown:
        n = len(breakdown)
        inp = breakdown[0]
        out = breakdown[1]
        cr = breakdown[2]
        cw = breakdown[3]
        if n > 4:
            cw += breakdown[4]
        equiv_in = inp + 5.0 * out + 0.1 * cr + 1.25 * cw
    else:
        # Si llega un registro sin desglose (ej. pruebas sintéticas): mezcla conservadora 70% entrada / 30% salida.
        equiv_in = total_tokens * 2.2
    wh = equiv_in * (wh_in_m * 1e-6)
    return wh, wh * direct_ml_wh, wh * total_ml_wh
