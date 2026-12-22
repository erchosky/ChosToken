"""Suite E2E del panel de ChosToken con Playwright y datos sintéticos locales.

Se ejecuta en CI (ubuntu-24.04) o en un entorno virtual local con Playwright instalado.
No forma parte de las dependencias de ejecución ni de `probar_offline.py`.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import queue
import threading
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
URL_RE = re.compile(r"http://127\.0\.0\.1:\d+/#[A-Za-z0-9_-]+")
LEAKED_I18N_RE = re.compile(
    r"\b(?:skip|nav|header|status|win|common|overview|tiles|chart|impact|projects|accounts|"
    r"antigravity|profile|prefs|connect|updater|dialog|help|footer|error)\.[a-z][a-zA-Z0-9_.-]*\b"
)


def create_fixtures(home: Path, data: Path) -> None:
    """Crea perfiles y registros sintéticos de Claude, Codex y Gemini sin correos ni red."""
    (home / "Downloads").mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)

    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    today_iso = now.isoformat().replace("+00:00", "Z")
    yesterday_iso = (now - dt.timedelta(days=1)).isoformat().replace("+00:00", "Z")
    week_ago_iso = (now - dt.timedelta(days=6)).isoformat().replace("+00:00", "Z")
    reset_5h = int((now + dt.timedelta(hours=3)).timestamp())
    reset_7d = int((now + dt.timedelta(days=5)).timestamp())

    proj_alpha = str(home / "projects" / "alpha-app")
    proj_beta = str(home / "projects" / "beta-cli")

    # 1. Claude Code (sin credenciales reales ni correo electrónico)
    claude_dir = home / ".claude" / "projects" / "alpha-app"
    claude_dir.mkdir(parents=True, exist_ok=True)
    (home / ".claude.json").write_text(
        json.dumps({"oauthAccount": {"accountUuid": "acct-claude-demo"}}),
        encoding="utf-8",
    )
    claude_rows = [
        {
            "type": "user",
            "timestamp": week_ago_iso,
            "sessionId": "claude-sess-1",
            "cwd": proj_alpha,
            "uuid": "u-claude-1",
            "message": {"role": "user", "content": "Resume la arquitectura del modulo"},
        },
        {
            "type": "assistant",
            "timestamp": week_ago_iso,
            "sessionId": "claude-sess-1",
            "cwd": proj_alpha,
            "requestId": "req-claude-1",
            "message": {
                "id": "msg-claude-1",
                "model": "claude-sonnet-4-5-20250929",
                "content": [
                    {"type": "tool_use", "id": "tu-1", "name": "Edit", "input": {"file_path": proj_alpha + "/main.py"}}
                ],
                "usage": {
                    "input_tokens": 3200,
                    "output_tokens": 1100,
                    "cache_creation_input_tokens": 500,
                    "cache_read_input_tokens": 8400,
                },
            },
        },
        {
            "type": "user",
            "timestamp": today_iso,
            "sessionId": "claude-sess-2",
            "cwd": proj_alpha,
            "uuid": "u-claude-2",
            "message": {"role": "user", "content": "Añade pruebas unitarias"},
        },
        {
            "type": "assistant",
            "timestamp": today_iso,
            "sessionId": "claude-sess-2",
            "cwd": proj_alpha,
            "requestId": "req-claude-2",
            "message": {
                "id": "msg-claude-2",
                "model": "claude-sonnet-4-5-20250929",
                "content": [
                    {"type": "tool_use", "id": "tu-2", "name": "Read", "input": {"file_path": proj_alpha + "/test.py"}}
                ],
                "usage": {
                    "input_tokens": 4100,
                    "output_tokens": 1650,
                    "cache_creation_input_tokens": 600,
                    "cache_read_input_tokens": 12000,
                },
            },
        },
    ]
    (claude_dir / "session-demo.jsonl").write_text(
        "\n".join(json.dumps(r) for r in claude_rows) + "\n",
        encoding="utf-8",
    )

    # 2. Codex (sesiones JSONL con rate_limits embebidos, sin auth.json)
    codex_sessions = home / ".codex" / "sessions" / now.strftime("%Y") / now.strftime("%m") / now.strftime("%d")
    codex_sessions.mkdir(parents=True, exist_ok=True)
    codex_rows = [
        {
            "type": "session_meta",
            "timestamp": yesterday_iso,
            "payload": {
                "id": "codex-sess-1",
                "creator_account_id": "acct-codex-demo",
                "cwd": proj_beta,
            },
        },
        {
            "type": "turn_context",
            "timestamp": yesterday_iso,
            "payload": {"model": "gpt-5.3-codex", "cwd": proj_beta},
        },
        {
            "type": "event_msg",
            "timestamp": yesterday_iso,
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {
                        "input_tokens": 6000,
                        "cached_input_tokens": 2000,
                        "output_tokens": 1400,
                        "cache_write_input_tokens": 0,
                        "total_tokens": 7400,
                    }
                },
            },
        },
        {
            "type": "event_msg",
            "timestamp": today_iso,
            "payload": {
                "type": "token_count",
                "info": {
                    "total_token_usage": {
                        "input_tokens": 14000,
                        "cached_input_tokens": 5000,
                        "output_tokens": 3600,
                        "cache_write_input_tokens": 0,
                        "total_tokens": 17600,
                    }
                },
                "rate_limits": {
                    "primary": {
                        "window_minutes": 300,
                        "resets_at": reset_5h,
                        "used_percent": 34,
                    },
                    "secondary": {
                        "window_minutes": 10080,
                        "resets_at": reset_7d,
                        "used_percent": 19,
                    },
                },
            },
        },
    ]
    (codex_sessions / "rollout-demo.jsonl").write_text(
        "\n".join(json.dumps(r) for r in codex_rows) + "\n",
        encoding="utf-8",
    )

    # 3. Gemini CLI (sesión JSON local sin credenciales OAuth)
    gemini_proj = home / ".gemini" / "tmp" / "demo-gemini"
    gemini_chats = gemini_proj / "chats"
    gemini_chats.mkdir(parents=True, exist_ok=True)
    (gemini_proj / ".project_root").write_text(proj_alpha, encoding="utf-8")
    gemini_session = {
        "messages": [
            {
                "id": "gem-1",
                "type": "user",
                "timestamp": today_iso,
                "content": "Analiza el consumo diario",
            },
            {
                "id": "gem-2",
                "type": "gemini",
                "timestamp": today_iso,
                "model": "gemini-2.5-pro",
                "tokens": {
                    "input": 4200,
                    "output": 950,
                    "thoughts": 250,
                    "tool": 0,
                    "cached": 1200,
                    "total": 5400,
                },
            },
        ]
    }
    (gemini_chats / "session-demo.json").write_text(json.dumps(gemini_session), encoding="utf-8")

    # 4. Perfil local, nombres sintéticos y caché de precios actualizada para evitar red
    (data / ".perfil.json").write_text(
        json.dumps({"name": "Usuario Demo", "handle": "demo"}),
        encoding="utf-8",
    )
    (data / "nombres.json").write_text(
        json.dumps({"acct-codex-demo": "Codex Demo", "acct-claude-demo": "Claude Demo"}),
        encoding="utf-8",
    )
    cache_dir = data / ".cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    bundled_prices = ROOT / "precios.json"
    if bundled_prices.is_file():
        shutil.copyfile(bundled_prices, cache_dir / "prices.json")


def start_server(home: Path, data: Path):
    """Arranca `ai_usage.py --no-open --port 0` con red externa bloqueada por proxy local inválido."""
    env = os.environ.copy()
    env.update({
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(home / "local"),
        "APPDATA": str(home / "roaming"),
        "CODEX_HOME": str(home / ".codex"),
        "CHOSTOKEN_DATA": str(data),
        "PYTHONUNBUFFERED": "1",
        "NO_PROXY": "127.0.0.1,localhost,::1",
        "no_proxy": "127.0.0.1,localhost,::1",
        # Bloquea cualquier intento accidental de salida HTTP/HTTPS fuera de loopback.
        "HTTP_PROXY": "http://127.0.0.1:1",
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "http_proxy": "http://127.0.0.1:1",
        "https_proxy": "http://127.0.0.1:1",
    })
    proc = subprocess.Popen(
        [sys.executable, "-B", str(ROOT / "ai_usage.py"), "--no-open", "--port", "0"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    return proc, await_server_url(proc)


def await_server_url(proc, timeout=20.0):
    """Una linea incompleta, un stderr lleno o un hijo mudo nunca anulan el plazo."""
    found = queue.Queue(maxsize=1)
    def drain(pipe, announce=False):
        try:
            for line in pipe:
                if announce:
                    match = URL_RE.search(line)
                    if match:
                        found.put_nowait(match.group(0))
                        announce = False
        finally:
            pipe.close()

    threads = [threading.Thread(target=drain, args=(pipe, announce), daemon=True)
               for pipe, announce in ((proc.stdout, True), (proc.stderr, False))]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + timeout
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("El servidor E2E no publico su URL a tiempo.")
            try:
                return found.get(timeout=min(.1, remaining))
            except queue.Empty:
                if proc.poll() is not None:
                    # stdout puede contener ya la URL aunque el hijo acabe de salir;
                    # no sirve devolver una URL de un proceso muerto.
                    raise RuntimeError(f"El servidor E2E termino con codigo {proc.returncode}.")
    except BaseException:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        for thread in threads:
            thread.join(timeout=1)
        raise


def fetch_usage(url: str) -> dict:
    """Espera a que /api/usage?wait=1 responda con datos y verifica ausencia de '@'."""
    base, token = url.split("#", 1)
    req = urllib.request.Request(
        f"{base}api/usage?wait=1",
        headers={"X-ChosToken": token},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        try:
            with opener.open(req, timeout=10) as resp:
                if resp.status == 200:
                    raw = resp.read().decode("utf-8")
                    assert "@" not in raw, "Se detectó '@' en /api/usage (violación de privacidad)"
                    return json.loads(raw)
        except urllib.error.HTTPError as err:
            if err.code != 202:
                raise
        except urllib.error.URLError:
            pass
        time.sleep(0.2)
    raise TimeoutError("El servidor no devolvió datos en /api/usage dentro del tiempo límite")


def run_browser_checks(url: str, home: Path) -> None:
    """Ejecuta las comprobaciones de interfaz con Chromium headless vía Playwright."""
    from playwright.sync_api import sync_playwright

    base, token = url.split("#", 1)
    console_errors: list[str] = []
    page_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(viewport={"width": 1366, "height": 900}, locale="es-ES")
            page = context.new_page()
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            # 1. Cargar panel en español (por defecto con locale es-ES) y comprobar datos
            page.goto(f"{base}#{token}", wait_until="domcontentloaded")
            page.wait_for_selector("#content:not([hidden])", timeout=15000)
            page.wait_for_selector("#tiles .tile", timeout=15000)

            # 2. Navegar por las 4 secciones principales y comprobar contenido real
            for view, check_selector in (
                ("resumen", "#tiles .tile"),
                ("proyectos", "#projRows tr"),
                ("cuentas", "#accts > *"),
                ("perfil", "#pfTotal"),
            ):
                page.click(f'nav a[href="#{view}"]')
                page.wait_for_selector(f'section[data-view="{view}"]:not([hidden])', timeout=10000)
                page.wait_for_selector(check_selector, timeout=10000)

            # 3. Probar pestañas del perfil
            for tab_id, panel_id in (
                ("#pfActivityTab", "#pfActivityPanel"),
                ("#pfProjectsTab", "#pfProjectsPanel"),
                ("#pfModelsTab", "#pfModelsPanel"),
                ("#pfUsageTab", "#pfUsagePanel"),
            ):
                page.click(tab_id)
                page.wait_for_selector(f"{panel_id}:not([hidden])", timeout=10000)

            # 4. Probar exportación PNG del perfil
            downloads_dir = home / "Downloads"
            before_pngs = set(downloads_dir.glob("*.png"))
            with page.expect_response(
                lambda r: r.url.endswith("/api/perfil/exportar") and r.request.method == "POST",
                timeout=15000,
            ) as resp_info:
                page.click("#pfExport")
            assert resp_info.value.status == 200, f"Exportación PNG falló con HTTP {resp_info.value.status}"
            after_pngs = set(downloads_dir.glob("*.png")) - before_pngs
            assert after_pngs, "No se creó ningún archivo PNG en Downloads"
            exported_file = next(iter(after_pngs))
            assert exported_file.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"), (
                "El archivo exportado no es un PNG válido"
            )

            # 5. Volver a Resumen y probar filtros (periodo y moneda € / $)
            page.click('nav a[href="#resumen"]')
            page.wait_for_selector('section[data-view="resumen"]:not([hidden])', timeout=10000)
            for days in ("7", "90", "all", "30"):
                page.click(f'button[data-days="{days}"]')
                assert page.get_attribute(f'button[data-days="{days}"]', "aria-pressed") == "true"

            assert page.locator("#currency").count() == 0, "El cambio de moneda solo está en Preferencias"
            page.click("#prefsOpen")
            page.select_option("#prefCurrency", "USD")
            page.wait_for_function("() => document.getElementById('value').textContent.includes('$')", timeout=5000)
            page.select_option("#prefCurrency", "EUR")
            page.wait_for_function("() => document.getElementById('value').textContent.includes('€')", timeout=5000)
            page.keyboard.press("Escape")

            _verify_responsive_dashboard(page)
            _verify_desktop_feedback(context, base, token)

            # 6. Modal de Preferencias (#prefsDialog): tema, idioma, notificaciones y renombre de cuentas
            _verify_preferences_dialog(page)

            # 7. Modo inglés (?lang=en): comprobar traducción y ausencia de claves crudas i18n
            en_page = context.new_page()
            en_page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            en_page.on("pageerror", lambda err: page_errors.append(str(err)))
            en_page.goto(f"{base}?lang=en#{token}", wait_until="domcontentloaded")
            en_page.wait_for_selector("#content:not([hidden])", timeout=15000)
            en_page.wait_for_selector("#tiles .tile", timeout=15000)
            nav_text = en_page.locator("nav").inner_text()
            for expected in ("Overview", "Projects", "Accounts", "My profile"):
                assert expected in nav_text, f"Falta traducción EN '{expected}' en nav: {nav_text!r}"
            heading_text = en_page.locator('section[data-view="resumen"] h1').inner_text()
            assert "Usage limits" in heading_text or "limits" in heading_text.lower(), (
                f"Cabecera de Resumen no traducida en EN: {heading_text!r}"
            )
            body_text = en_page.locator("body").inner_text()
            leaked_keys = LEAKED_I18N_RE.findall(body_text)
            assert not leaked_keys, f"Se filtraron claves i18n crudas en el DOM: {leaked_keys[:10]}"
            assert "@" not in body_text, "Se detectó '@' en el DOM en modo inglés"
            en_page.close()

            assert not console_errors, f"Errores de consola detectados: {console_errors}"
            assert not page_errors, f"Excepciones de página detectadas: {page_errors}"
            from panel_perf import check_panel_perf
            check_panel_perf(browser, base, token)
        finally:
            browser.close()


def _verify_responsive_dashboard(page) -> None:
    """La vista de barras comparte datos, días y navegación con la de áreas."""
    total = page.inner_text("#total")
    page.click('[data-chartmode="bars"]')
    assert page.get_attribute('[data-chartmode="bars"]', "aria-pressed") == "true"
    assert page.locator("#chart path[fill]").count() > 0
    assert not page.locator("#chart linearGradient").count()
    page.focus("#plot")
    for key, day in (("Home", "1"), ("ArrowRight", "2"), ("End", "30")):
        page.keyboard.press(key)
        assert page.get_attribute("#plot", "aria-valuenow") == day
    page.keyboard.press("Escape")
    assert page.is_hidden("#tooltip")
    page.click('[data-chartmode="area"]')
    assert page.locator("#chart linearGradient").count() > 0
    assert page.inner_text("#total") == total

    original = page.viewport_size
    try:
        for width in (320, 560, 920):
            page.set_viewport_size({"width": width, "height": 720})
            for view in ("resumen", "proyectos", "cuentas", "perfil"):
                page.click(f'nav a[href="#{view}"]')
                page.wait_for_selector(f'section[data-view="{view}"]:not([hidden])')
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (view, width)
                if view == "proyectos" and width == 320:
                    assert page.locator("#projectTable").evaluate("el => el.scrollWidth <= el.clientWidth")
                    page.select_option("#projectTool", "claude")
                    page.fill("#query", "Álpha Claude")
                    # La búsqueda espera a que se deje de escribir (debounce): no se comprueba al instante.
                    page.wait_for_function("document.querySelectorAll('#projRows tr').length === 1")
                    page.click('[data-projperiod="1"]')
                    page.wait_for_selector("#projectTable")
                    page.fill("#query", "sin-resultados-xyz")
                    page.wait_for_selector("#projectTable", state="hidden")
                    page.click("#clearProjects")
                    assert page.is_visible("#projectTable")
                    assert page.input_value("#query") == ""
                    assert page.input_value("#projectTool") == ""
                    assert page.evaluate("document.activeElement.id === 'query'")
                    page.click('[data-projperiod="30"]')
    finally:
        page.set_viewport_size(original)
    page.click('nav a[href="#resumen"]')
    page.wait_for_selector("#tiles .tile")


def _verify_desktop_feedback(context, base, token) -> None:
    """Prueba errores recuperables sin cortar el servidor ni cambiar perfiles."""
    page = context.new_page()
    page.set_default_timeout(10000)
    usage = "**/api/usage?**"
    try:
        page.route(usage, lambda r: r.fulfill(status=202, body="{}"))
        page.goto(base + "#" + token)
        page.wait_for_selector("#loading + .skeleton")
        page.unroute(usage)
        page.route(usage, lambda r: r.fulfill(status=503, body="{}"))
        page.wait_for_selector("#retry")
        assert page.is_hidden("#loading + .skeleton")
        page.unroute(usage)
        page.click("#retry")
        page.wait_for_selector("#tiles .tile")
        assert page.is_hidden("#errorBox")
        page.keyboard.press("/")
        page.wait_for_function("document.activeElement.id === 'query'")
        page.fill("#query", "prueba")
        page.keyboard.press("Escape")
        assert page.input_value("#query") == ""
        page.click("#prefsOpen")
        page.click('[data-jump="names"]')
        page.fill("#aliasSearch", "codex")
        assert page.locator(".pref-alias-row:visible").count() == 1
        page.click('[data-jump="appearance"]')
        page.route("**/api/prefs", lambda r: r.fulfill(status=503, body="{}"))
        page.click('[data-pref-theme="system"]')
        page.wait_for_selector("#prefsDialog .action-notice.failed")
        page.click('[data-jump="streaming"]')
        page.click("#prefOverlayOpen")
        page.click("#prefsOverlayRotate")
        page.wait_for_selector("#confirmation")
        assert page.evaluate("document.activeElement.value === 'cancel'")
        page.keyboard.press("Escape")
        page.wait_for_selector("#confirmation", state="hidden")
        assert page.is_visible("#prefsOverlayDialog")
    finally:
        page.close()


def _verify_preferences_dialog(page) -> None:
    """Verifica el modal #prefsDialog: tema, idioma, notificaciones y renombre de cuentas."""
    with page.expect_response(
        lambda r: r.url.endswith("/api/aliases") and r.request.method == "GET",
        timeout=10000,
    ) as aliases_get:
        page.click("#prefsOpen")
    assert aliases_get.value.status == 200, f"GET /api/aliases falló con HTTP {aliases_get.value.status}"

    dialog = page.locator("#prefsDialog")
    dialog.wait_for(state="visible", timeout=10000)

    # Cambio de tema: light -> dark -> system (y verificación de data-theme)
    for theme_val in ("light", "dark", "system"):
        with page.expect_response(
            lambda r: r.url.endswith("/api/prefs") and r.request.method == "POST",
            timeout=10000,
        ) as pref_resp:
            dialog.locator(f'#prefTheme button[data-pref-theme="{theme_val}"]').click()
        assert pref_resp.value.status == 200, f"Guardar tema '{theme_val}' falló con HTTP {pref_resp.value.status}"
        page.wait_for_function(
            "(t) => document.documentElement.dataset.theme === t",
            arg=theme_val,
            timeout=5000,
        )

    # Cambio de idioma en vivo: en -> es (sin recargar)
    with page.expect_response(
        lambda r: r.url.endswith("/api/prefs") and r.request.method == "POST",
        timeout=10000,
    ) as lang_en_resp:
        dialog.locator('#prefLang button[data-pref-lang="en"]').click()
    assert lang_en_resp.value.status == 200
    page.wait_for_function("() => document.documentElement.lang === 'en'", timeout=5000)
    assert "Overview" in page.locator("nav").inner_text()

    with page.expect_response(
        lambda r: r.url.endswith("/api/prefs") and r.request.method == "POST",
        timeout=10000,
    ) as lang_es_resp:
        dialog.locator('#prefLang button[data-pref-lang="es"]').click()
    assert lang_es_resp.value.status == 200
    page.wait_for_function("() => document.documentElement.lang === 'es'", timeout=5000)
    assert "Resumen" in page.locator("nav").inner_text()

    # Cada pestaña enseña solo su sección
    assert dialog.locator(".prefs-panel:visible").count() == 1
    dialog.locator('[data-jump="notifications"]').click()
    assert dialog.locator(".prefs-panel:visible").get_attribute("id") == "notifications"

    # Umbral de notificaciones
    with page.expect_response(
        lambda r: r.url.endswith("/api/prefs") and r.request.method == "POST",
        timeout=10000,
    ) as notify_resp:
        dialog.locator("#prefNotifyLowPercent").select_option("15")
    assert notify_resp.value.status == 200

    # Renombre de cuenta: primero rechazar correo con '@', luego guardar alias válido
    dialog.locator('[data-jump="names"]').click()
    first_row = dialog.locator("#prefAliasesList .pref-alias-row").first
    first_row.wait_for(state="visible", timeout=10000)
    alias_input = first_row.locator("input[data-alias-input]")
    save_btn = first_row.locator("button[data-alias-save]")

    alias_input.fill("correo@privado.test")
    save_btn.click()
    err_box = dialog.locator("#prefAliasesError")
    err_box.wait_for(state="visible", timeout=5000)
    assert err_box.inner_text().strip(), "Debe mostrarse un mensaje de error al intentar guardar '@'"
    assert "@" not in page.locator("#tiles").inner_text(), "Se filtró '@' en las tarjetas"

    alias_input.fill("Trabajo E2E")
    with page.expect_response(
        lambda r: r.url.endswith("/api/aliases") and r.request.method == "POST",
        timeout=10000,
    ) as alias_resp:
        save_btn.click()
    assert alias_resp.value.status == 200, f"Guardar alias válido falló con HTTP {alias_resp.value.status}"

    # Cerrar diálogo y comprobar que el alias actualizado aparece en las tarjetas
    dialog.locator(".head button.info").click()
    dialog.wait_for(state="hidden", timeout=5000)
    page.wait_for_function(
        "() => document.getElementById('tiles').innerText.includes('Trabajo E2E')",
        timeout=10000,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Pruebas E2E del panel de ChosToken.")
    parser.add_argument(
        "--dry-run-fixtures",
        action="store_true",
        help="Solo arranca el servidor con fixtures sintéticos y valida /api/usage (sin Playwright).",
    )
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="chostoken-e2e-") as tmp:
        root = Path(tmp)
        home = root / "home"
        data = root / "data"
        create_fixtures(home, data)
        proc, url = start_server(home, data)
        try:
            usage = fetch_usage(url)
            assert usage.get("providers"), "No se generaron tarjetas de proveedores en los fixtures"
            assert usage.get("projects"), "No se generaron proyectos en los fixtures"
            assert usage.get("codexAccounts") and usage.get("claudeAccounts"), (
                "No se generaron cuentas de Claude/Codex en los fixtures"
            )
            assert usage.get("profile", {}).get("streams"), "No se generó perfil en los fixtures"
            if args.dry_run_fixtures:
                print(
                    "Fixtures OK:",
                    f"providers={len(usage['providers'])}",
                    f"projects={len(usage['projects'])}",
                    f"codexAccounts={len(usage['codexAccounts'])}",
                    f"claudeAccounts={len(usage['claudeAccounts'])}",
                    f"streams={len(usage['profile']['streams'])}",
                )
                return 0
            run_browser_checks(url, home)
            print("Pruebas E2E completadas correctamente.")
            return 0
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
