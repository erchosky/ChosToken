"""Agregado del perfil local, gamas de modelos, ahorro de caché y exportación PNG."""

from __future__ import annotations

import base64
import binascii
import collections
import datetime as dt
from functools import lru_cache
from itertools import chain
import json
import math
import os
from pathlib import Path
import re
import threading
import time

from chostoken import impact, pricing, state, utils
from chostoken.prefs import _has_control_chars

ACTIVE_GAP_SECONDS = 30 * 60  # una pausa más larga no cuenta como tiempo activo de la sesión


@lru_cache(maxsize=65536)
def activity_session(source: str) -> str:
    """Identificador anónimo de una sesión: solo sirve para agruparla, nunca sale del motor."""
    return state.profile_key(source)


def activity_meta(moment, session: str, breakdown, subagent: bool = False, messages: int = 1) -> tuple:
    """9.º campo de un registro: (instante epoch | None, sesión, desglose de 4 | None, ¿subagente?) para el perfil.
    Los del historial propio resumen varios mensajes y llevan un quinto dato: cuántos."""
    if breakdown and len(breakdown) >= 4:
        # Claude separa la escritura de caché de 5 min y de 1 h; el perfil las suma.
        breakdown = (breakdown[0], breakdown[1], breakdown[2], sum(breakdown[3:]))
    else:
        breakdown = None
    meta = (int(moment) if isinstance(moment, (int, float)) else None, session, breakdown, bool(subagent))
    return meta if messages == 1 else (*meta, messages)


def service_of(tool: str) -> str:
    if tool.startswith("Claude"):
        return "claude"
    if tool.startswith("Codex"):
        return "codex"
    if tool.startswith("Antigravity"):
        return "antigravity"
    return "gemini"


@lru_cache(maxsize=1024)
def model_display(model: str) -> str:
    """claude-opus-5-5-20261101 → Opus 5.5 · gpt-5.5-codex → GPT-5.5 Codex · gemini-3-pro → Gemini 3 Pro."""
    text = (model or "").strip()
    if not text:
        return "Modelo sin nombre"
    if " " in text or text[:1].isupper():
        return text  # ya es un nombre visible (Antigravity)
    low = text.lower().split("/")[-1]
    # Identificadores de Bedrock («us.anthropic.claude-…-v1:0») y fechas con guiones («-2024-08-06»,
    # «-preview-05-06»): antes sus restos salían como parte del nombre y separaban el mismo modelo en varios.
    low = re.sub(r"^(?:[a-z]{2,6}\.)?anthropic\.", "", low)
    low = re.sub(r"-v\d+(?::\d+)?$", "", low) if low.startswith("claude") else low
    low = re.sub(r"-20\d\d-\d\d-\d\d$|(?<=-preview)-\d\d-(?:\d\d|20\d\d)$|(?<=-exp)-\d\d-(?:\d\d|20\d\d)$", "", low)
    # «claude-opus-4-5» o, en pasarelas como OpenRouter, «claude-opus-4.5».
    found = re.match(r"claude-(?:(\d{1,2})(?:[-.](\d{1,2}))?-)?([a-z]+)(?:-(\d{1,2})(?!\d)(?:[-.](\d{1,2})(?!\d))?)?", low)
    if found:
        major, minor = (found[4], found[5]) if found[4] else (found[1], found[2])
        version = f"{major}.{minor}" if major and minor else major or ""
        return f"{found[3].capitalize()} {version}".strip()
    words = [w for w in low.split("-") if w and not (w.isdigit() and len(w) >= 4)]
    if words and words[0] == "gpt" and len(words) > 1:
        return "GPT-" + words[1] + "".join(" " + w.capitalize() for w in words[2:])
    if re.fullmatch(r"o\d.*", low):
        return low
    from chostoken.providers import antigravity
    return antigravity.pretty_model(low)


AGENT_SLOT_SECONDS = 300  # agentes «a la vez»: con actividad en el mismo intervalo de 5 minutos
LIMIT_EPISODE_SECONDS = 3600  # avisos de límite seguidos cuentan como una sola vez
# Qué mide cada herramienta además de los tokens (Antigravity guarda el resto en un formato cerrado).
PROFILE_MEASURES = {
    "claude": ["prompts", "tools", "mcp", "files", "compactions", "limits", "subagents"],
    "codex": ["prompts", "tools", "mcp", "files", "compactions", "limits", "subagents"],
    "gemini": ["prompts", "tools", "files"],
    "antigravity": [],
}


@lru_cache(maxsize=4096)
def profile_project(folder: str) -> str:
    clean = utils.normalize_project_path(folder or "")
    return utils.project_name(clean) if clean else "Sin carpeta"


# Gama de cada modelo: primero lo que dice su nombre; si no lo dice, su precio de salida real (USD por millón).
TIER_WORDS = (("rápidos", re.compile(r"haiku|flash|lite|(^|[\s-])(mini|nano)\b|spark|gemma")),
              ("avanzados", re.compile(r"opus|\bpro\b|ultra|\bo[134]\b")),
              ("equilibrados", re.compile(r"sonnet")))
TIER_PRICES = ((6.0, "rápidos"), (20.0, "equilibrados"))  # salida < 6 $/M rápidos, < 20 equilibrados, el resto avanzados


def output_price(models) -> float | None:
    for model in models:
        rates = pricing.rates_for(model)
        if rates and rates[1] is not None:
            return rates[1] * 1e6
    return None


def model_tiers(raw_by_name: dict) -> dict:
    """{nombre visible: {"tier", "by": "nombre"|"precio"|"precio de otra versión", "price"}}."""
    tiers, prices = {}, {}
    for name, raws in raw_by_name.items():
        prices[name] = output_price([name, *sorted(raws)])
    # Mismo modelo con otra versión («Gemini Neon» / «Gemini 4 Neon»): comparten el nombre sin números.
    family = {}
    for name, price in prices.items():
        if price is not None:
            family.setdefault(re.sub(r"[\d.]+", " ", name.lower()).split().__str__(), []).append(price)
    for name in raw_by_name:
        low = name.lower()
        word = next((tier for tier, pattern in TIER_WORDS if pattern.search(low)), None)
        price, by = prices[name], "precio"
        if price is None:
            kin = family.get(re.sub(r"[\d.]+", " ", low).split().__str__())
            if kin:
                price, by = max(kin), "precio de otra versión"
        if word:
            tiers[name] = {"tier": word, "by": "nombre", "price": price}
        elif price is not None:
            tier = next((t for limit, t in TIER_PRICES if price < limit), "avanzados")
            tiers[name] = {"tier": tier, "by": by, "price": round(price, 2)}
        else:
            tiers[name] = {"tier": "sin datos", "by": "sin precio ni gama en el nombre", "price": None}
    return tiers


def cache_saving(model: str, cache_read: int) -> float | None:
    """Lo que habría costado leer como entrada normal los tokens que vinieron de caché."""
    rates = pricing.rates_for(model) if cache_read else None
    if not rates or rates[2] is None:
        return None
    saving = cache_read * (rates[0] - rates[2])
    return saving if pricing.valid_rate(saving) and saving >= 0 else None


def profile_summary(sources, activity=()) -> dict:
    """Actividad por cuenta y día para la sección Perfil: el panel filtra por herramienta y periodo.

    Por día: [tokens, mensajes, coste USD, tokens sin precio, Wh, agua directa mL, agua total mL,
    entrada, salida, caché leída, caché escrita, tokens sin desglose, ahorro de caché USD,
    caché leída sin precio]. Solo números, nombres de modelo, de proyecto y de herramienta."""
    return merge_profile_parts([profile_part(chain.from_iterable(sources), activity)])


def merge_profile_parts(parts) -> dict:
    """Une los perfiles de cada fuente. Sus herramientas no se repiten entre fuentes, así que el
    resultado es el mismo que calcularlo todo de una vez (mismo orden incluso con empates)."""
    today = dt.datetime.now().strftime("%Y-%m-%d")
    ranked, raw_by_name = [], {}
    for source, (streams, raws) in enumerate(parts):
        for index, (from_activity, stream) in enumerate(streams):
            ranked.append(((from_activity, source, index), stream))
        for name, models in raws.items():
            raw_by_name.setdefault(name, set()).update(models)
    ranked.sort(key=lambda item: (-item[1]["tokens"], item[0]))
    return {"today": today, "streams": [stream for _, stream in ranked], "modelTiers": model_tiers(raw_by_name)}


def profile_part(rows, activity=()) -> tuple[list, dict]:
    """Perfil de una fuente: ([(¿solo actividad?, herramienta)], {modelo visible: nombres reales})."""
    today = dt.datetime.now().strftime("%Y-%m-%d")
    streams: dict[str, dict] = {}
    raw_by_name: dict[str, set] = {}
    from_records: set = set()
    # Las zonas horarias van por cuartos de hora: la hora y el día locales son los mismos en cada tramo de 15 min.
    local_hours: dict[int, int] = {}
    local_days: dict[int, str] = {}
    savings: dict[str, tuple] = {}
    model_names: dict[str, str] = {}
    project_names: dict[str, str] = {}
    slot_cache: dict[int, tuple[str, int]] = {}
    _localtime = time.localtime
    _strftime = time.strftime
    _impact_of = impact.impact_of

    def hour_of(moment):
        quarter = moment // 900
        hour = local_hours.get(quarter)
        if hour is None:
            local = _localtime(moment)
            hour = local_hours[quarter] = local.tm_hour
            if quarter not in local_days:
                local_days[quarter] = f"{local.tm_year:04d}-{local.tm_mon:02d}-{local.tm_mday:02d}"
        return hour

    def day_of(moment):
        quarter = moment // 900
        day = local_days.get(quarter)
        if day is None:
            local = _localtime(moment)
            day = local_days[quarter] = f"{local.tm_year:04d}-{local.tm_mon:02d}-{local.tm_mday:02d}"
            if quarter not in local_hours:
                local_hours[quarter] = local.tm_hour
        return day

    def saving_of(model, cache_read):
        """cache_saving() con las tarifas de cada modelo buscadas una sola vez."""
        rates = savings.get(model)
        if rates is None:
            found = pricing.rates_for(model)
            rates = savings[model] = (found[0], found[2]) if found and found[2] is not None else ()
        if not cache_read or not rates:
            return None
        saving = cache_read * (rates[0] - rates[1])
        return saving if pricing.valid_rate(saving) and saving >= 0 else None

    def stream_for(tool):
        stream = streams.get(tool)
        if stream is None:
            stream = streams[tool] = {"name": tool, "service": service_of(tool), "days": {}, "models": {},
                                      "hours": {}, "hourTokens": {}, "sessions": {}, "projects": {}, "acts": {}}
        return stream

    for row in rows:
        if len(row) < 9:
            continue
        day = row[0]
        if not day or day > today:
            continue
        _, family, tool, model, tokens, folder, cost, imp, meta = row[:9]
        moment, session, breakdown = meta[:3]
        subagent = bool(meta[3]) if len(meta) > 3 else False
        messages = meta[4] if len(meta) > 4 else 1
        stream = streams.get(tool)
        if stream is None:
            stream = stream_for(tool)
        from_records.add(tool)
        s_days = stream["days"]
        daily = s_days.get(day)
        if daily is None:
            daily = s_days[day] = [0, 0, 0.0, 0, 0.0, 0.0, 0.0, 0, 0, 0, 0, 0, 0.0, 0]
        daily[0] += tokens
        daily[1] += messages
        if cost is None:
            daily[3] += tokens
        else:
            daily[2] += cost
        if imp is None:
            imp = _impact_of(family, model, None, tokens)
        daily[4] += imp[0]
        daily[5] += imp[1]
        daily[6] += imp[2]
        if breakdown:
            b0, b1, b2, b3 = breakdown[0], breakdown[1], breakdown[2], breakdown[3]
            daily[7] += b0
            daily[8] += b1
            daily[9] += b2
            daily[10] += b3
            saving = saving_of(model, b2)
            if saving is None:
                daily[13] += b2
            else:
                daily[12] += saving
        else:
            daily[11] += tokens
        # Por modelo y día: [tokens, entrada, salida, caché leída, caché escrita, coste USD, tokens sin precio]
        s_models = stream["models"]
        models = s_models.get(day)
        if models is None:
            models = s_models[day] = {}
        name = model_names.get(model)
        if name is None:
            name = model_names[model] = model_display(model)
        per_model = models.get(name)
        if per_model is None:
            per_model = models[name] = [0, 0, 0, 0, 0, 0.0, 0]
            rset = raw_by_name.get(name)
            if rset is None:
                rset = raw_by_name[name] = set()
            rset.add(model)
        else:
            rset = raw_by_name.get(name)
            if rset is None:
                rset = raw_by_name[name] = set()
            if model not in rset:
                rset.add(model)
        per_model[0] += tokens
        if breakdown:
            per_model[1] += b0
            per_model[2] += b1
            per_model[3] += b2
            per_model[4] += b3
        if cost is None:
            per_model[6] += tokens
        else:
            per_model[5] += cost
        # Por proyecto y día: [tokens, coste USD, tokens sin precio]
        s_projects = stream["projects"]
        projects = s_projects.get(day)
        if projects is None:
            projects = s_projects[day] = {}
        project = project_names.get(folder)
        if project is None:
            project = project_names[folder] = profile_project(folder)
        per_project = projects.get(project)
        if per_project is None:
            per_project = projects[project] = [0, 0.0, 0]
        per_project[0] += tokens
        if cost is None:
            per_project[2] += tokens
        else:
            per_project[1] += cost
        if moment:
            hour = hour_of(moment)
            s_hours = stream["hours"]
            hours = s_hours.get(day)
            if hours is None:
                hours = s_hours[day] = [0] * 24
                stream["hourTokens"][day] = [0] * 24
            hours[hour] += messages
            stream["hourTokens"][day][hour] += tokens
            s_sessions = stream["sessions"]
            sk = (session, subagent)
            by_day = s_sessions.get(sk)
            if by_day is None:
                by_day = s_sessions[sk] = {}
            entry = by_day.get(day)
            if entry is None:
                entry = by_day[day] = [[], 0, {}, 0]
            entry[0].append(moment)
            entry[1] += tokens
            entry[3] += messages
            em = entry[2]
            prev_t = em.get(name)
            em[name] = tokens if prev_t is None else prev_t + tokens

    # Actividad: prompts, herramientas, MCP, archivos, compactaciones y límites, sin repetir eventos.
    seen = set()
    limit_moments: dict[str, list] = {}
    for tool, kind, epoch, extra, uid, subagent, *repeated in activity:
        if not epoch:
            continue
        event_key = (tool, kind, uid)
        if event_key in seen:
            continue
        seen.add(event_key)
        day = day_of(epoch)
        if day > today:
            continue
        stream = streams.get(tool)
        if stream is None:
            stream = stream_for(tool)
        if kind == "l":
            lm = limit_moments.get(tool)
            if lm is None:
                lm = limit_moments[tool] = []
            lm.append(epoch)
            continue
        if kind == "p" and subagent:
            continue  # lo que un agente le encarga a un subagente no es un prompt de la persona
        s_acts = stream["acts"]
        acts = s_acts.get(day)
        if acts is None:
            acts = s_acts[day] = {"p": 0, "t": 0, "c": 0, "l": 0, "tools": {}, "mcp": {}, "files": []}
        times = repeated[0] if repeated else 1
        if kind in ("p", "c"):
            acts[kind] += times
        elif kind == "t" and extra:
            label, server, targets = extra[:3]  # los MCP llevan además la carpeta del proyecto
            acts["t"] += times
            atools = acts["tools"]
            atools[label] = atools.get(label, 0) + times
            if server:
                amcp = acts["mcp"]
                amcp[server] = amcp.get(server, 0) + times
            if targets:
                acts["files"].extend(targets)
    for tool, moments in limit_moments.items():
        moments.sort()
        last = None
        s_acts = streams[tool]["acts"]
        for epoch in moments:
            if last is None or epoch - last > LIMIT_EPISODE_SECONDS:
                day = day_of(epoch)
                acts = s_acts.get(day)
                if acts is None:
                    acts = s_acts[day] = {"p": 0, "t": 0, "c": 0, "l": 0, "tools": {}, "mcp": {}, "files": []}
                acts["l"] += 1
            last = epoch

    out = []
    for stream in streams.values():
        sessions, slots = [], collections.Counter()
        is_not_ag = stream["service"] != "antigravity"
        for (_, subagent), by_day in stream["sessions"].items():
            # Solo las sesiones de varios días necesitan desglose para recortarlas al periodo.
            parts, used, occupied = [], collections.Counter(), set()
            active = tokens = messages = 0
            last = None
            for day, (moments, count, models, sent) in sorted(by_day.items()):
                moments.sort()
                elapsed = sum(b - a for a, b in zip(moments, moments[1:]) if b - a <= ACTIVE_GAP_SECONDS)
                gap = moments[0] - last if last is not None else 0
                bridge = gap if 0 < gap <= ACTIVE_GAP_SECONDS else 0
                last = moments[-1]
                parts.append([day, moments[0], last, elapsed, bridge, sent, models])
                active += elapsed + bridge
                tokens += count
                messages += sent
                used.update(models)
                if is_not_ag:  # hereda las horas entre pasos
                    occupied.update(moment // AGENT_SLOT_SECONDS for moment in moments)
            slots.update(occupied)
            day, start = parts[0][:2]
            summary = [day, start, active, last - start, tokens, messages, max(used, key=used.get), int(subagent)]
            if len(parts) > 1:
                summary.append(parts)
            sessions.append(summary)
        sessions.sort(key=lambda item: item[1])
        # Agentes activos por intervalo de 5 minutos, agrupados por día local: el panel suma las cuentas elegidas.
        agents: dict[str, list] = {}
        for slot, count in sorted(slots.items()):
            cached_slot = slot_cache.get(slot)
            if cached_slot is None:
                local = _localtime(slot * AGENT_SLOT_SECONDS)
                sday = local_days.get((slot * AGENT_SLOT_SECONDS) // 900)
                if sday is None:
                    sday = f"{local.tm_year:04d}-{local.tm_mon:02d}-{local.tm_mday:02d}"
                cached_slot = slot_cache[slot] = (sday, (local.tm_hour * 60 + local.tm_min) // 5)
            sday, sidx = cached_slot
            alist = agents.get(sday)
            if alist is None:
                alist = agents[sday] = []
            alist.append([sidx, count])
        days = {day: [round(v, 6) if isinstance(v, float) else v for v in values]
                for day, values in sorted(stream["days"].items())}
        models = {day: {name: [round(v, 6) if isinstance(v, float) else v for v in values]
                        for name, values in by_model.items()} for day, by_model in stream["models"].items()}
        projects = {day: {name: [values[0], round(values[1], 6), values[2]] for name, values in by_project.items()}
                    for day, by_project in stream["projects"].items()}
        acts = {day: dict(values, files=sorted(set(values["files"]))) for day, values in sorted(stream["acts"].items())}
        out.append({"name": stream["name"], "service": stream["service"], "days": days,
                    "models": models, "hours": stream["hours"], "hourTokens": stream["hourTokens"],
                    "sessions": sessions, "projects": projects, "acts": acts, "agents": agents,
                    "measures": PROFILE_MEASURES.get(stream["service"], []),
                    "tokens": sum(values[0] for values in days.values())})
    return [(item["name"] not in from_records, item) for item in out], raw_by_name


_profile_memo = {name: utils.LastResult() for name in ("claude", "codex", "antigravity", "gemini")}
PROFILE_FILE = utils.DATA / ".perfil.json"
PROFILE_IMAGE_TYPES = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n",
                       "image/webp": b"RIFF"}
PROFILE_IMAGE_MAX = 400 * 1024
PROFILE_BODY_MAX = 600 * 1024
EXPORT_BODY_MAX = 8 * 1024 * 1024


def clean_profile_text(value, limit: int) -> str:
    """Nombre o alias elegido por quien usa la app. Nunca un correo."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError
    text = " ".join(value.split())
    if len(text) > limit or "@" in text or _has_control_chars(text):
        raise ValueError
    return text


def clean_avatar(value) -> str | None:
    """Foto de perfil como data URL; se valida el tipo real y el tamaño. Solo se guarda en local."""
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError
    found = re.fullmatch(r"data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)", value)
    if not found:
        raise ValueError
    raw = base64.b64decode(found.group(2), validate=True)
    if not raw or len(raw) > PROFILE_IMAGE_MAX or not raw.startswith(PROFILE_IMAGE_TYPES[found.group(1)]):
        raise ValueError
    if found.group(1) == "image/webp" and raw[8:12] != b"WEBP":
        raise ValueError
    return value


PLANS_MAX = 24


def clean_plan(name, plan) -> dict | None:
    """Un plan válido limpio, None si se borra (plan None). ValueError si no es válido."""
    if not isinstance(name, str) or not 0 < len(name) <= 80 or "@" in name:
        raise ValueError
    if plan is None:
        return None
    if not isinstance(plan, dict):
        raise ValueError
    price = plan.get("price")
    if isinstance(price, bool) or not isinstance(price, (int, float)) or not 0 <= price <= 10000 \
            or not math.isfinite(price):
        raise ValueError
    currency = plan.get("currency", "USD")
    if currency not in pricing.SUPPORTED_CURRENCIES:
        raise ValueError
    return {"label": clean_profile_text(plan.get("label") or "", 40), "price": round(float(price), 2),
            "currency": currency}


def clean_plans(value, strict: bool = True) -> dict:
    """Lo que paga cada cuenta al mes: {cuenta: {"label", "price", "currency"}}. Solo números y nombres.

    Al guardar (strict) se rechaza la petición entera si algo no vale. Al leer lo ya guardado se descarta
    solo la entrada que no vale: antes un único plan raro borraba todos los demás."""
    if value is None:
        return {}
    if not isinstance(value, dict) or (strict and len(value) > PLANS_MAX):
        raise ValueError
    out = {}
    for name, plan in value.items():
        if len(out) >= PLANS_MAX:
            break
        try:
            cleaned = clean_plan(name, plan)
        except ValueError:
            if strict:
                raise
            continue
        if cleaned is not None:
            out[name] = cleaned
    return out


def _set_aside_damaged_profile() -> None:
    """Antes de guardar encima de un perfil ilegible se aparta una copia, como con el estado."""
    try:
        if isinstance(json.loads(PROFILE_FILE.read_text(encoding="utf-8")), dict):
            return
    except FileNotFoundError:
        return
    except ValueError:
        pass
    # Un OSError (sin permiso, disco) sube: guardar ahora borraría un perfil que sí existe.
    os.replace(PROFILE_FILE, PROFILE_FILE.with_name(PROFILE_FILE.name + ".danado"))


def read_profile() -> dict:
    try:
        data = json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"name": "", "handle": "", "avatar": None, "plans": {}}
    if not isinstance(data, dict):
        data = {}
    out = {}
    for key, limit in (("name", 40), ("handle", 24)):
        try:
            out[key] = clean_profile_text(data.get(key), limit)
        except ValueError:
            out[key] = ""
    try:
        out["avatar"] = clean_avatar(data.get("avatar"))
    except (ValueError, binascii.Error):
        out["avatar"] = None
    try:
        out["plans"] = clean_plans(data.get("plans"), strict=False)
    except ValueError:
        out["plans"] = {}
    return out


_profile_lock = threading.Lock()


def save_profile(payload: dict) -> dict:
    """Lee, cambia y guarda de una vez: dos guardados seguidos (foto y planes) no se pisan."""
    with _profile_lock:
        return _save_profile(payload)


def rename_plans(mapping: dict) -> bool:
    """Lleva el plan guardado de un nombre de cuenta al nuevo tras renombrarla (si el nuevo no tiene uno)."""
    with _profile_lock:
        current = read_profile()
        plans = dict(current.get("plans") or {})
        # Primero se sacan todos: dos cuentas pueden intercambiar el nombre a la vez.
        taken = [(old, new, plans.pop(old)) for old, new in mapping.items() if old != new and old in plans]
        for old, new, plan in taken:
            plans[old if new in plans else new] = plan
        moved = plans != current.get("plans")
        if moved:
            _save_profile_unlocked(dict(current, plans=plans))
        return moved


def validate_profile_patch(payload: dict) -> dict:
    """Comprueba un cambio de perfil sin guardarlo (ValueError si algo no vale)."""
    return _apply_profile_patch({"name": "", "handle": "", "avatar": None, "plans": {}}, payload)


def _save_profile(payload: dict) -> dict:
    _set_aside_damaged_profile()
    return _save_profile_unlocked(_apply_profile_patch(read_profile(), payload))


def _save_profile_unlocked(current: dict) -> dict:
    PROFILE_FILE.parent.mkdir(parents=True, exist_ok=True)
    utils.atomic_write(PROFILE_FILE, lambda f: f.write(json.dumps(current).encode()))
    try:
        os.chmod(PROFILE_FILE, 0o600)
    except OSError:
        pass
    return current


def _apply_profile_patch(current: dict, payload: dict) -> dict:
    if "name" in payload:
        current["name"] = clean_profile_text(payload["name"], 40)
    if "handle" in payload:
        raw = payload["handle"]
        handle = clean_profile_text(raw.strip().lstrip("@") if isinstance(raw, str) else raw, 24)
        if handle and not re.fullmatch(r"[\w.-]{1,24}", handle):
            raise ValueError
        current["handle"] = handle
    if "avatar" in payload:
        try:
            current["avatar"] = clean_avatar(payload["avatar"])
        except binascii.Error:
            raise ValueError from None
    if "plans" in payload:
        current["plans"] = clean_plans(payload["plans"])
    return current


def export_folder() -> Path:
    for folder in (utils.HOME / "Downloads", utils.HOME / "Descargas", utils.HOME / "Desktop", utils.HOME):
        if folder.is_dir():
            return folder
    return utils.HOME


def save_export(payload: dict) -> tuple[str, str]:
    """Guarda la tarjeta del perfil (PNG generado por el panel) en Descargas con un nombre propio."""
    value = payload.get("image")
    found = re.fullmatch(r"data:image/png;base64,([A-Za-z0-9+/=]+)", value) if isinstance(value, str) else None
    if not found:
        raise ValueError
    try:
        raw = base64.b64decode(found.group(1), validate=True)
    except binascii.Error:
        raise ValueError from None
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError
    folder = export_folder()
    stem = "ChosToken-perfil-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    # Se reserva el nombre al crearlo («xb»): dos exportaciones en el mismo segundo ya no chocan
    # entre la comprobación y la escritura (antes la segunda acababa en error 503).
    for counter in range(1, 1000):
        target = folder / (f"{stem}.png" if counter == 1 else f"{stem}-{counter}.png")
        try:
            handle = open(target, "xb")  # nunca sobrescribe un archivo existente
        except FileExistsError:
            continue
        try:
            with handle:
                handle.write(raw)
        except OSError:
            target.unlink(missing_ok=True)  # disco lleno: no dejar un PNG a medias en Descargas
            raise
        return target.name, folder.name
    raise OSError("No hay un nombre libre para la exportación.")
