"""Exportación CSV/JSON, copias de seguridad, Stream Deck e inicio con el sistema."""

from __future__ import annotations

import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import sys

from chostoken import obs, pricing, profile as profile_mod, state, utils

# La foto (hasta 400 KiB, ~550 KiB en base64) más 400 días de picos y 180 cierres por cuenta pasaban de 1 MiB
# con varias cuentas: la copia exportada no se podía volver a importar. Sigue siendo una petición local.
BACKUP_BODY_MAX = 4 * 1024 * 1024


class BackupError(ValueError):
    """Copia rechazada con un motivo que se puede enseñar en el panel."""


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CSV_DANGEROUS_START = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        text = f"{value:.4f}".rstrip("0").rstrip(".") if math.isfinite(value) else ""
    else:
        text = str(utils.private_text(str(value)))
    if text and text[0] in _CSV_DANGEROUS_START and not re.fullmatch(r"-\d+(?:\.\d+)?", text):
        text = "'" + text
    if any(ch in text for ch in (",", '"', "\n", "\r")):
        return '"' + text.replace('"', '""') + '"'
    return text


def csv_bytes(headers: list[str], rows: list[list]) -> bytes:
    """Codifica CSV RFC-4180 en UTF-8 con BOM para compatibilidad directa con Excel y Sheets."""
    lines = [",".join(_csv_cell(h) for h in headers)]
    for row in rows:
        lines.append(",".join(_csv_cell(v) for v in row))
    return ("\ufeff" + "\r\n".join(lines) + "\r\n").encode("utf-8", "replace")


def _valid_date(value: str | None) -> str | None:
    if not isinstance(value, str) or not _ISO_DATE_RE.fullmatch(value.strip()):
        return None
    try:
        return dt.date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        return None


def _currency_rate(cost: dict, currency: str) -> tuple[str, float]:
    code = currency if currency in pricing.SUPPORTED_CURRENCIES else "EUR"
    rates = cost.get("rates") if isinstance(cost, dict) else None
    if isinstance(rates, dict) and isinstance(rates.get(code), (int, float)) and rates[code] > 0:
        return code, float(rates[code])
    if code == "EUR" and isinstance((cost or {}).get("usdEur"), (int, float)) and cost["usdEur"] > 0:
        return code, float(cost["usdEur"])
    return code, float(pricing.DEFAULT_FX_RATES.get(code, 1.0))


def _daily_rows(data: dict, date_from: str | None, date_to: str | None, rate: float, water_scope: str):
    spend_days = (data.get("spend") or {}).get("days") or []
    cost_by_day = (data.get("cost") or {}).get("byDay") or {}
    imp_by_day = (data.get("impact") or {}).get("byDay") or {}
    water_key = "waterDirectMl" if water_scope == "direct" else "waterTotalMl"
    out = []
    for entry in spend_days:
        day = entry.get("date")
        if not isinstance(day, str):
            continue
        if date_from and day < date_from:
            continue
        if date_to and day > date_to:
            continue
        by_fam = {p.get("provider"): int(p.get("tokens") or 0) for p in (entry.get("providers") or ())}
        total = sum(by_fam.values())
        usd = cost_by_day.get(day)
        amount = round(float(usd) * rate, 2) if isinstance(usd, (int, float)) else None
        imp = imp_by_day.get(day) or {}
        out.append({
            "date": day,
            "tokens": total,
            "anthropicTokens": by_fam.get("anthropic", 0),
            "openaiTokens": by_fam.get("openai", 0),
            "geminiTokens": by_fam.get("gemini", 0),
            "apiUsd": round(float(usd), 4) if isinstance(usd, (int, float)) else None,
            "apiValue": amount,
            "electricityWh": round(float(imp.get("wh") or 0.0), 2),
            "waterMl": round(float(imp.get(water_key) or 0.0), 2),
        })
    return out


def _project_rows(data: dict, date_from: str | None, date_to: str | None, rate: float):
    index = data.get("projectsIndex")
    if isinstance(index, list) and index:
        out = []
        for proj in index:
            by_day = proj.get("byDay") or {}
            tokens = 0
            cost_usd = 0.0
            has_cost = False
            unpriced = 0
            last_day = ""
            for day, vals in by_day.items():
                if date_from and day < date_from:
                    continue
                if date_to and day > date_to:
                    continue
                if not isinstance(vals, list) or len(vals) < 3:
                    continue
                day_tokens, day_unpriced = int(vals[0] or 0), int(vals[2] or 0)
                tokens += day_tokens
                # El coste del día siempre es numérico (0.0 si nada tenía precio): solo cuenta como
                # conocido si hubo tokens con precio. Antes un proyecto sin tarifas salía a 0 €.
                if vals[1] is not None and day_tokens > day_unpriced:
                    cost_usd += float(vals[1] or 0.0)
                    has_cost = True
                unpriced += day_unpriced
                if day > last_day:
                    last_day = day
            if tokens <= 0:
                continue
            out.append({
                "project": proj.get("name") or "",
                "tokens": tokens,
                "apiUsd": round(cost_usd, 4) if has_cost else None,
                "apiValue": round(cost_usd * rate, 2) if has_cost else None,
                "unpricedTokens": unpriced,
                "tools": [t["tool"] for t in (proj.get("tools") or ()) if isinstance(t, dict) and t.get("tool")],
                "models": list(proj.get("models") or ()),
                "lastActive": last_day or proj.get("last") or "",
            })
        out.sort(key=lambda r: -r["tokens"])
        return out
    out = []
    for proj in (data.get("projects") or ()):
        usd = proj.get("cost30")
        out.append({
            "project": proj.get("name") or "",
            "tokens": int(proj.get("tokens") or 0),
            "apiUsd": round(float(usd), 4) if isinstance(usd, (int, float)) else None,
            "apiValue": round(float(usd) * rate, 2) if isinstance(usd, (int, float)) else None,
            "unpricedTokens": int(proj.get("unpricedTokens30") or 0),
            "tools": [t["tool"] for t in (proj.get("tools") or ()) if isinstance(t, dict) and t.get("tool")],
            "models": list(proj.get("models") or ()),
            "lastActive": proj.get("last") or "",
        })
    return out


def _model_rows(data: dict, date_from: str | None, date_to: str | None, rate: float):
    streams = ((data.get("profile") or {}).get("streams")) or []
    if streams:
        agg: dict[str, list] = {}
        for stream in streams:
            for day, by_model in (stream.get("models") or {}).items():
                if date_from and day < date_from:
                    continue
                if date_to and day > date_to:
                    continue
                for name, vals in (by_model or {}).items():
                    if not isinstance(vals, list) or len(vals) < 7:
                        continue
                    slot = agg.setdefault(name, [0, 0, 0, 0, 0, 0.0, 0])
                    for i in range(5):
                        slot[i] += int(vals[i] or 0)
                    slot[5] += float(vals[5] or 0.0)
                    slot[6] += int(vals[6] or 0)
        out = []
        for name, v in sorted(agg.items(), key=lambda kv: -kv[1][0]):
            if v[0] <= 0:
                continue
            out.append({
                "model": name,
                "tokens": v[0],
                "inputTokens": v[1],
                "outputTokens": v[2],
                "cacheReadTokens": v[3],
                "cacheWriteTokens": v[4],
                "apiUsd": round(v[5], 4) if v[6] < v[0] else None,
                "apiValue": round(v[5] * rate, 2) if v[6] < v[0] else None,
                "unpricedTokens": v[6],
            })
        return out
    out = []
    for m in (data.get("models") or ()):
        usd = m.get("cost30")
        out.append({
            "model": profile_mod.model_display(m.get("model") or ""),
            "tokens": int(m.get("tokens") or 0),
            "inputTokens": None,
            "outputTokens": None,
            "cacheReadTokens": None,
            "cacheWriteTokens": None,
            "apiUsd": round(float(usd), 4) if isinstance(usd, (int, float)) else None,
            "apiValue": round(float(usd) * rate, 2) if isinstance(usd, (int, float)) else None,
            "unpricedTokens": int(m.get("unpricedTokens30") or 0),
        })
    return out


def export_data(
    data: dict,
    kind: str = "daily",
    fmt: str = "csv",
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    currency: str | None = None,
    water_scope: str | None = None,
) -> tuple[bytes, str, str]:
    """Genera el archivo CSV o JSON listo para descargar. Devuelve (bytes, mime, filename)."""
    if kind not in ("daily", "projects", "models", "all"):
        raise ValueError("Tipo de exportación no válido.")
    if fmt not in ("csv", "json"):
        raise ValueError("Formato de exportación no válido.")
    d_from = _valid_date(date_from)
    d_to = _valid_date(date_to)
    if d_from and d_to and d_from > d_to:
        d_from, d_to = d_to, d_from
    cur = currency or state.get_pref("currency") or "EUR"
    water = water_scope or state.get_pref("waterScope") or "total"
    code, rate = _currency_rate(data.get("cost") or {}, cur)
    stamp = dt.date.today().isoformat()

    if fmt == "json":
        payload = {
            "format": "chostoken-export",
            "version": utils.VERSION,
            "exportedAt": utils.iso(dt.datetime.now(dt.timezone.utc)),
            "currency": code,
            "range": {"from": d_from, "to": d_to},
        }
        if kind in ("daily", "all"):
            payload["daily"] = _daily_rows(data, d_from, d_to, rate, water)
        if kind in ("projects", "all"):
            payload["projects"] = _project_rows(data, d_from, d_to, rate)
        if kind in ("models", "all"):
            payload["models"] = _model_rows(data, d_from, d_to, rate)
        safe_payload = utils.private_copy(payload)
        body = json.dumps(safe_payload, ensure_ascii=False, indent=2).encode("utf-8", "replace")
        return body, "application/json; charset=utf-8", f"chostoken-{kind}-{stamp}.json"

    if kind == "all":
        kind = "daily"
    if kind == "daily":
        rows = _daily_rows(data, d_from, d_to, rate, water)
        headers = ["date", "tokens", "anthropic_tokens", "openai_tokens", "gemini_tokens",
                   "api_usd", f"api_{code.lower()}", "electricity_wh", "water_ml"]
        table = [[r["date"], r["tokens"], r["anthropicTokens"], r["openaiTokens"], r["geminiTokens"],
                  r["apiUsd"], r["apiValue"], r["electricityWh"], r["waterMl"]] for r in rows]
    elif kind == "projects":
        rows = _project_rows(data, d_from, d_to, rate)
        headers = ["project", "tokens", "api_usd", f"api_{code.lower()}", "unpriced_tokens",
                   "tools", "models", "last_active"]
        table = [[r["project"], r["tokens"], r["apiUsd"], r["apiValue"], r["unpricedTokens"],
                  " | ".join(r["tools"]), " | ".join(r["models"]), r["lastActive"]] for r in rows]
    else:
        rows = _model_rows(data, d_from, d_to, rate)
        headers = ["model", "tokens", "input_tokens", "output_tokens", "cache_read_tokens",
                   "cache_write_tokens", "api_usd", f"api_{code.lower()}", "unpriced_tokens"]
        table = [[r["model"], r["tokens"], r["inputTokens"], r["outputTokens"], r["cacheReadTokens"],
                  r["cacheWriteTokens"], r["apiUsd"], r["apiValue"], r["unpricedTokens"]] for r in rows]
    return csv_bytes(headers, table), "text/csv; charset=utf-8", f"chostoken-{kind}-{stamp}.csv"


# ---------------------------------------------------------------- copia de seguridad

def export_backup() -> dict:
    """Empaqueta preferencias, alias, perfil y estadísticas de cuota sin credenciales ni correos."""
    raw_state = state.load_state()
    safe_state = {
        "prefs": state.get_prefs(raw_state),
        "tileAliases": state.tile_aliases(raw_state),
        "hiddenTiles": sorted(state._clean_hidden(raw_state.get("hiddenTiles"))),
        "tileOrder": state.tile_order(raw_state),
        "pinnedTiles": state.pinned_tiles(raw_state),
        "quotaDaily": state._clean_quota_daily(raw_state.get("quotaDaily")),
        "quotaResets": state._clean_quota_resets(raw_state.get("quotaResets")),
    }
    safe_profile = profile_mod.read_profile()
    bundle = {
        "format": "chostoken-backup",
        "version": 1,
        "appVersion": utils.VERSION,
        "exportedAt": utils.iso(dt.datetime.now(dt.timezone.utc)),
        "state": safe_state,
        "profile": safe_profile,
    }
    return utils.private_copy(bundle)


def import_backup(payload: dict) -> dict:
    """Valida e importa una copia de seguridad generada por ChosToken."""
    if not isinstance(payload, dict) or payload.get("format") != "chostoken-backup" or payload.get("version") != 1:
        raise BackupError("El archivo no es una copia de seguridad válida de ChosToken.")
    if "@" in json.dumps(payload, separators=(",", ":")):
        raise BackupError("Por privacidad, la copia de seguridad no puede contener correos ni el símbolo @.")

    imported = {"prefs": 0, "aliases": 0, "profile": False, "quotaDays": 0}
    # El perfil se valida antes de tocar el estado: una copia rechazada (400) no puede dejar
    # preferencias y alias ya importados a medias.
    prof = payload.get("profile")
    patch = {field: prof[field] for field in ("name", "handle", "avatar", "plans")
             if isinstance(prof, dict) and field in prof}
    if patch:
        profile_mod.validate_profile_patch(patch)
    st = payload.get("state")
    if isinstance(st, dict):
        updates = {}
        transforms = {}
        prefs = st.get("prefs")
        if isinstance(prefs, dict):
            for k, v in prefs.items():
                if state.valid_pref(k, v):
                    updates[k] = v
                    imported["prefs"] += 1
        aliases = st.get("tileAliases")
        if isinstance(aliases, dict):
            clean_aliases = {}
            for k, v in aliases.items():
                try:
                    ck = state.validate_alias_key(k)
                    cv = state.validate_alias_name(v)
                except state.AliasValidationError:
                    continue
                if cv:
                    clean_aliases[ck] = cv
            updates["tileAliases"] = clean_aliases
            imported["aliases"] = len(clean_aliases)
        if isinstance(st.get("hiddenTiles"), list):
            updates["hiddenTiles"] = sorted(state._clean_hidden(st["hiddenTiles"]))
        if isinstance(st.get("tileOrder"), list):
            updates["tileOrder"] = state._clean_key_list(st["tileOrder"])
        if isinstance(st.get("pinnedTiles"), list):
            updates["pinnedTiles"] = state._clean_key_list(st["pinnedTiles"])
        invalidate_daily = False
        invalidate_resets = False
        if isinstance(st.get("quotaDaily"), dict):
            clean_daily = state._clean_quota_daily(st["quotaDaily"])
            if clean_daily:
                def _merge_daily(prev):
                    merged = state._clean_quota_daily(prev)
                    for tkey, days in clean_daily.items():
                        target = merged.setdefault(tkey, {})
                        for day, wins in days.items():
                            cur = target.setdefault(day, {})
                            for win, pct in wins.items():
                                cur[win] = max(cur.get(win, 0.0), pct)
                    return merged
                transforms["quotaDaily"] = _merge_daily
                invalidate_daily = True
                imported["quotaDays"] = sum(len(d) for d in clean_daily.values())
        if isinstance(st.get("quotaResets"), dict):
            clean_resets = state._clean_quota_resets(st["quotaResets"])
            if clean_resets:
                # Se une con lo que ya hay (como quotaDaily): antes la copia sustituía todo el historial de
                # cierres de ventana y se perdía lo registrado desde que se hizo.
                def _merge_resets(prev):
                    merged = state._clean_quota_resets(prev)
                    for tkey, items in clean_resets.items():
                        known = {(i["day"], i["window"], i["used"]) for i in merged.get(tkey, [])}
                        target = merged.setdefault(tkey, [])
                        target.extend(i for i in items if (i["day"], i["window"], i["used"]) not in known)
                        target.sort(key=lambda i: i["day"])
                        del target[:-state.QUOTA_RESETS_MAX]
                    return merged
                transforms["quotaResets"] = _merge_resets
                invalidate_resets = True
        if updates or transforms:
            # Los picos y cierres de los últimos minutos aún están solo en memoria: se guardan antes de unir la
            # copia, porque después se descarta la caché y se perdían.
            state.flush_quota(force=True)
            if not state.update_state_many(updates, transforms):
                raise OSError("Sin acceso al estado")  # antes se anunciaba como importada sin haber guardado nada
        if invalidate_daily or invalidate_resets:
            state.invalidate_quota_cache(daily=invalidate_daily, resets=invalidate_resets)

    if patch:
        profile_mod.save_profile(patch)
        imported["profile"] = True

    return imported


# ---------------------------------------------------------------- Stream Deck (feed + icono SVG)

_SD_COLORS = {
    "claude": "#ff956e",
    "codex": "#52d9b3",
    "antigravity": "#73aaff",
    "all": "#acacff",
}
_SD_NAMES = {
    "claude": "Claude",
    "codex": "Codex",
    "antigravity": "Antigravity",
}


def streamdeck_payload(view: dict, scope, tool: str | None = None, window: str = "short",
                       now: dt.datetime | None = None) -> dict:
    """Proyección ultracompacta para una tecla de Stream Deck usando el mismo token de solo lectura."""
    filtered = obs.filter_scope(view, scope)
    tools_map = filtered.get("tools") or {}
    low_pct = int(filtered.get("lowPercent") or 20)
    win_key = "weekly" if window == "weekly" else "short"

    chosen_tool = None
    chosen_rem = None
    chosen_win = win_key
    chosen_status = filtered.get("status") or "unavailable"
    now = now or dt.datetime.now(dt.timezone.utc)
    expired = False

    candidates = [tool] if (tool in tools_map) else list(tools_map.keys())
    for svc in candidates:
        row = tools_map.get(svc) or {}
        if row.get("status") == "unavailable":
            continue
        q = row.get(win_key) or row.get("short") or row.get("weekly")
        used_win = win_key if row.get(win_key) else ("short" if row.get("short") else "weekly")
        rem = (q or {}).get("remaining")
        # Pasada la hora de reinicio, el porcentaje guardado ya no vale (la fecha está en la vista sin filtrar).
        resets = utils.parse_time((((view.get("tools") or {}).get(svc) or {}).get(used_win) or {}).get("resetsAt"))
        if resets is not None and resets <= now:
            expired = True
            continue
        if isinstance(rem, (int, float)) and math.isfinite(rem):
            if chosen_rem is None or rem < chosen_rem:
                chosen_rem = round(float(rem), 1)
                chosen_tool = svc
                chosen_win = used_win
                chosen_status = row.get("status") or "ok"

    if chosen_rem is None:
        tone = "muted"
        accent = _SD_COLORS.get(tool or "all", "#969db4")
        label = _SD_NAMES.get(tool or "", "ChosToken")
        pct_text = "—"
        if expired and chosen_status == "ok":
            chosen_status = "stale"
    else:
        pct_int = int(round(chosen_rem))
        pct_text = "<1%" if 0 < chosen_rem < 1 else f"{pct_int}%"
        label = _SD_NAMES.get(chosen_tool or "", "ChosToken")
        if chosen_rem <= max(5, low_pct / 2):
            tone, accent = "critical", "#ff727f"
        elif chosen_rem <= low_pct:
            tone, accent = "warn", "#ffc078"
        else:
            tone, accent = "ok", _SD_COLORS.get(chosen_tool or "all", "#52d9b3")

    return {
        "title": pct_text,
        "subtitle": label,
        "tool": chosen_tool or tool,
        "window": chosen_win,
        "remaining": chosen_rem,
        "status": chosen_status,
        "tone": tone,
        "color": accent,
        "lowPercent": low_pct,
        "revision": filtered.get("revision"),
    }


def _xml_esc(text: str) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def streamdeck_svg(info: dict) -> bytes:
    """Genera un icono SVG de 144×144 px con anillo de cuota para teclas de Stream Deck."""
    rem = info.get("remaining")
    pct = max(0.0, min(100.0, float(rem))) if isinstance(rem, (int, float)) else 0.0
    color = info.get("color") or "#acacff"
    title = _xml_esc(info.get("title") or "—")
    subtitle = _xml_esc(info.get("subtitle") or "ChosToken")
    win = "7d" if info.get("window") == "weekly" else "5h"
    radius = 52
    circ = 2 * math.pi * radius
    dash = circ * pct / 100.0 if isinstance(rem, (int, float)) else 0.0
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144">'
        '<rect width="144" height="144" rx="22" fill="#121521"/>'
        f'<circle cx="72" cy="64" r="{radius}" fill="none" stroke="#282e42" stroke-width="10"/>'
        + (f'<circle cx="72" cy="64" r="{radius}" fill="none" stroke="{_xml_esc(color)}" stroke-width="10" '
           f'stroke-linecap="round" stroke-dasharray="{dash:.1f} {circ:.1f}" transform="rotate(-90 72 64)"/>' if dash > 0 else "")
        + f'<text x="72" y="68" text-anchor="middle" fill="#f3f4fa" font-family="-apple-system,Segoe UI,sans-serif" '
          f'font-size="30" font-weight="700">{title}</text>'
        + f'<text x="72" y="88" text-anchor="middle" fill="#969db4" font-family="-apple-system,Segoe UI,sans-serif" '
          f'font-size="12" font-weight="600">{win}</text>'
        + f'<text x="72" y="131" text-anchor="middle" fill="{_xml_esc(color)}" font-family="-apple-system,Segoe UI,sans-serif" '
          f'font-size="14" font-weight="700">{subtitle}</text>'
        '</svg>'
    )
    return svg.encode("utf-8")


# ---------------------------------------------------------------- abrir al iniciar sesión (autostart)

_MAC_AGENT_LABEL = "local.chostoken.desktop"


def _mac_launch_agent_path() -> Path:
    return utils.HOME / "Library" / "LaunchAgents" / f"{_MAC_AGENT_LABEL}.plist"


def _linux_autostart_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (utils.HOME / ".config")
    return base / "autostart" / "chostoken.desktop"


def _desktop_quote(value) -> str:
    """Argumento de Exec= según la norma de los .desktop: una carpeta con «%», «$» o comillas lo dejaba roto."""
    text = re.sub(r'(["`$\\])', r"\\\1", str(value))
    return '"' + text.replace("\\", "\\\\").replace("%", "%%") + '"'


def get_autostart() -> dict:
    """Devuelve si el inicio automático está activo en este sistema."""
    if utils.SYSTEM == "Darwin":
        if str(utils.HERE).endswith(".app/Contents/Resources"):
            return {"supported": True, "enabled": False, "native": True}
        return {"supported": True, "enabled": _mac_launch_agent_path().is_file(), "native": False}
    if utils.SYSTEM == "Windows":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, "ChosToken")
                return {"supported": True, "enabled": bool(val), "native": False}
        except OSError:
            return {"supported": True, "enabled": False, "native": False}
    if utils.SYSTEM == "Linux":
        return {"supported": True, "enabled": _linux_autostart_path().is_file(), "native": False}
    return {"supported": False, "enabled": False, "native": False}


def set_autostart(enabled: bool) -> dict:
    """Activa o desactiva el inicio automático del motor/panel al iniciar sesión."""
    if not isinstance(enabled, bool):
        raise ValueError("Valor booleano requerido.")
    if utils.SYSTEM == "Darwin":
        if str(utils.HERE).endswith(".app/Contents/Resources"):
            return {"supported": True, "enabled": enabled, "native": True}
        plist_path = _mac_launch_agent_path()
        if not enabled:
            plist_path.unlink(missing_ok=True)
            return {"supported": True, "enabled": False, "native": False}
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        app_bundle = utils.HERE / "ChosToken.app"
        if app_bundle.is_dir():
            args_xml = f"<string>/usr/bin/open</string><string>-g</string><string>{_xml_esc(str(app_bundle))}</string>"
        else:
            py = _xml_esc(sys.executable)
            script = _xml_esc(str(utils.HERE / "ai_usage.py"))
            args_xml = f"<string>{py}</string><string>{script}</string><string>--no-open</string>"
        content = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0"><dict>\n'
            f'  <key>Label</key><string>{_MAC_AGENT_LABEL}</string>\n'
            f'  <key>ProgramArguments</key><array>{args_xml}</array>\n'
            '  <key>RunAtLoad</key><true/>\n'
            '</dict></plist>\n'
        )
        utils.atomic_write(plist_path, lambda f: f.write(content.encode("utf-8")))
        return {"supported": True, "enabled": True, "native": False}
    if utils.SYSTEM == "Windows":
        import winreg
        # CreateKeyEx abre la clave o la crea: en una cuenta sin «Run» no se podía activar.
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE) as key:
            if not enabled:
                try:
                    winreg.DeleteValue(key, "ChosToken")
                except FileNotFoundError:
                    pass
                return {"supported": True, "enabled": False, "native": False}
            exe = utils.HERE / "ChosToken.exe"
            # pythonw.exe evita que cada inicio de sesión abra una ventana de consola negra.
            python = Path(sys.executable)
            windowless = python.with_name("pythonw.exe")
            python = windowless if python.name.lower() == "python.exe" and windowless.is_file() else python
            cmd = f'"{exe}" --segundo-plano' if exe.is_file() else f'"{python}" "{utils.HERE / "ai_usage.py"}" --no-open'
            winreg.SetValueEx(key, "ChosToken", 0, winreg.REG_SZ, cmd)
            return {"supported": True, "enabled": True, "native": False}
    if utils.SYSTEM == "Linux":
        desktop = _linux_autostart_path()
        if not enabled:
            desktop.unlink(missing_ok=True)
            return {"supported": True, "enabled": False, "native": False}
        desktop.parent.mkdir(parents=True, exist_ok=True)
        entry = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=ChosToken\n"
            f'Exec={_desktop_quote(sys.executable)} {_desktop_quote(utils.HERE / "ai_usage.py")} --no-open\n'
            "X-GNOME-Autostart-enabled=true\n"
        )
        utils.atomic_write(desktop, lambda f: f.write(entry.encode("utf-8")))
        return {"supported": True, "enabled": True, "native": False}
    return {"supported": False, "enabled": False, "native": False}
