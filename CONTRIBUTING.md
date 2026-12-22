# Guía de contribución / Contributing Guide

¡Gracias por tu interés en contribuir a **ChosToken**! Esta guía resume las reglas técnicas del proyecto, su estructura modular y cómo ejecutar las pruebas antes de abrir un Pull Request. *(English summary at the bottom.)*

---

## Principios irrenunciables

1. **Cero dependencias externas en tiempo de ejecución.**
   - El motor en Python (`ai_usage.py` y el paquete `chostoken/`) usa **únicamente la biblioteca estándar de Python 3.9+**. No añadas paquetes de `pip` ni archivos `requirements.txt` de producción.
   - El panel (`dashboard.html` y `web/`) usa HTML, CSS y módulos ES nativos del navegador, sin frameworks, sin paso de build y sin CDN.
   - Si el motor importa un módulo de la biblioteca estándar que estaba recortado en `STDLIB_EXCLUDE` o `EXT_EXCLUDE` dentro de `distribuir.py`, retíralo de esa lista para que la compilación de escritorio no falle.
2. **Privacidad estricta.**
   - **Nunca** incluyas direcciones de correo electrónico (ni el carácter `@`) en el JSON servido por el panel, en `.ai-usage-state.json`, en `.perfil.json` ni en capturas o fixtures de prueba.
   - Las cuentas se muestran por su alias personalizado, por `nombres.json` o por un prefijo anónimo de 4 a 6 letras (`email_tag`).
   - Nunca imprimas tokens ni copies credenciales fuera del almacén oficial de cada CLI.
   - Nunca guardes texto de prompts, comandos ni rutas de archivos editados en la actividad del perfil.
3. **Solo local.**
   - El servidor HTTP escucha únicamente en `127.0.0.1`, valida estrictamente la cabecera `Host` y exige la clave temporal de instancia `X-ChosToken` en todas las rutas `/api/*`.
   - Toda ruta estática bajo `/web/` debe permanecer estrictamente dentro de `web/` (sin recorrido de directorios).
4. **Tolerancia a fallos y caché.**
   - Cada fuente de datos va envuelta en `safe()` dentro de `collect()` para que un fallo parcial nunca tumbe el panel.
   - Si cambias el formato devuelto por cualquier lector (`parse_*`), **sube el `version=` de su `FileCache(...)`** y el de todos los que comparten lector. `CACHE_VERSION` solo se sube si cambia el contenedor o las firmas, porque invalida toda la caché.
5. **Idioma y paridad i18n.**
   - Los comentarios del código, mensajes internos y errores del motor van en español.
   - Todas las cadenas visibles del panel se gestionan por clave en `web/js/i18n.js` con paridad exacta entre español (`es`) e inglés (`en`), verificada por `test_i18n.py`.

---

## Estructura del proyecto

- `ai_usage.py` — Punto de entrada CLI y fachada compatible hacia atrás del motor local.
- `chostoken/` — Paquete modular del motor en Python 3.9+ (solo biblioteca estándar):
  - `utils.py`, `state.py`, `pricing.py`, `impact.py`, `profile.py`, `notifications.py`, `updater.py`, `server.py`
  - `providers/`: `claude.py`, `codex.py`, `antigravity.py`, `gemini.py`
- `dashboard.html` y `web/` — Panel web modular sin frameworks ni paso de build:
  - `web/css/`: `tokens.css` (temas claro/oscuro/sistema), `base.css`, `profile.css`
  - `web/js/`: `i18n.js`, `api.js`, `state.js`, `tiles.js`, `charts.js`, `projects.js`, `accounts.js`, `profile.js`, `profile-export.js`, `prefs.js`, `updater.js`, `app.js`
- `macos/AIUsageBar.swift` y `macos/AppIcon.swift` — Lanzador nativo de la barra de menús (con notificaciones nativas) y utilidad de icono en macOS.
- `windows/ChosToken.cs`, `windows/app.manifest` y `windows/instalador.iss` — Ventana nativa WinForms sin marco + WebView2, bandeja del sistema con notificaciones nativas y script de Inno Setup en Windows.
- `distribuir.py` — Empaquetador portátil y verificador de SDK (por SHA-256) y entregas.
- `probar_offline.py` y `test_*.py` — Suite de pruebas unitarias, backend e i18n (`test_i18n.py`) totalmente offline (solo loopback).
- `tests/e2e/run_e2e.py` — Suite E2E del panel con Playwright y fixtures sintéticos (instalado únicamente en CI o entornos virtuales locales aparte, nunca como dependencia de ejecución).

Consulta [AGENTS.md](AGENTS.md) para las reglas detalladas, [chostoken/AGENTS.md](chostoken/AGENTS.md) para los formatos y la API local, y [web/AGENTS.md](web/AGENTS.md) para el panel.

---

## Cómo ejecutar las pruebas

### 1. Comprobación de sintaxis y pruebas offline (obligatorio)

```bash
python3 -m py_compile ai_usage.py
python3 -B probar_offline.py
python3 -B -m unittest test_i18n -v
```

`probar_offline.py` crea perfiles temporales y bloquea cualquier conexión fuera de `127.0.0.1` / `localhost`.

### 2. Comprobar que el JSON no filtra correos

```bash
python3 ai_usage.py --json | python3 -c 'import json,sys; s=sys.stdin.read(); json.loads(s); assert "@" not in s'
```

### 3. Pruebas E2E del panel (Playwright, opcional en local / automático en CI)

Si quieres ejecutar la suite E2E localmente en un entorno virtual aparte:

```bash
python3 -m venv .venv-e2e
.venv-e2e/bin/pip install playwright
.venv-e2e/bin/playwright install chromium
.venv-e2e/bin/python -B tests/e2e/run_e2e.py
```

### 4. Compilación de lanzadores nativos

- **macOS:** `./crear-app-mac.sh` o comprobación rápida con `swiftc`:
  ```bash
  swiftc -O -target arm64-apple-macosx12.0 -o /tmp/chostoken-arm64 macos/AIUsageBar.swift
  swiftc -typecheck macos/AppIcon.swift
  ```
- **Windows:** `python -B distribuir.py windows`

---

## Cómo añadir un nuevo proveedor de IA

1. **Lector de registros:** crea un módulo en `chostoken/providers/<proveedor>.py` con una función `parse_<proveedor>(path)` envuelta en `FileCache` que devuelva registros con su desglose de tokens `(entrada, salida, caché leída, escritura 5 min[, escritura 1 h])`.
2. **Conversión al formato común:** convierte los registros al formato estándar de uso `(día, familia, herramienta, modelo, tokens, proyecto, coste_usd, impacto, actividad)` usando `cost_of()` e `impact_of()`.
3. **Límites y recolección:** si el proveedor expone cuotas, añade su lector de límites envuelto en `safe()` dentro del `ThreadPoolExecutor` de `collect()`. No olvides el soporte de `tile_key()` anónimo.
4. **Integración en el panel:** añade el color y nombre de marca en `web/js/` y las claves de traducción en `es` y `en` dentro de `web/js/i18n.js`.
5. **Empaquetado, caché y pruebas:**
   - Si cambias un `parse_*` que ya existe, sube el `version=` de su `FileCache(...)`, no `CACHE_VERSION`.
   - Asegúrate de que `distribuir.py` incluya cualquier archivo nuevo.
   - Añade pruebas unitarias con fixtures ficticios (sin `@` ni datos reales) y actualiza [AGENTS.md](AGENTS.md), [LEEME.md](LEEME.md), [README.md](README.md) y [README.en.md](README.en.md).

---

## English Summary

Welcome! Before opening a Pull Request, please keep these core rules in mind:

- **Zero runtime dependencies:** Python 3.9+ stdlib only for `ai_usage.py` / `chostoken/`; vanilla HTML/CSS/ES modules for `dashboard.html` / `web/` (no pip runtime deps, no bundlers, no CDNs).
- **Strict privacy:** never emit or persist email addresses (`@`), tokens, raw prompts, or edited file paths. Verify `python3 ai_usage.py --json` contains zero `@`.
- **Local-only security:** bind to `127.0.0.1`, enforce strict `Host` validation, require `X-ChosToken` on all `/api/*` endpoints, and prevent path traversal under `/web/`.
- **Bilingual UI parity:** add every new UI string to both `es` and `en` in `web/js/i18n.js` and run `python3 -B -m unittest test_i18n -v`.
- **Required checks:** run `python3 -B probar_offline.py` and bump the `version=` of the matching `FileCache(...)` whenever a `parse_*` format changes (`CACHE_VERSION` only for container or signature changes). See [AGENTS.md](AGENTS.md) for architecture details and `tests/e2e/run_e2e.py` for end-to-end Playwright verification.
