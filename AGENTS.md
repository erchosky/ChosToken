# AGENTS.md — guía para IAs que editen este proyecto

ChosToken es un panel local de uso de IA que muestra límites, tokens, valor en € / $,
huella estimada de electricidad y agua, proyectos, cuentas e imágenes. Funciona en macOS
(con icono en la barra de menús), Windows y Linux. Para el usuario está [LEEME.md](LEEME.md).
Este archivo es para quien programa.

## Reglas del proyecto

1. **Sin dependencias.** `ai_usage.py` usa solo la biblioteca estándar de Python 3.9+. No
   añadas paquetes de pip. El panel es un único `dashboard.html` sin frameworks ni CDN.
2. **Privacidad.** Nunca envíes correos al panel ni los guardes en disco: se muestran
   nombres (`nombres.json`). Los tokens de sesión solo se **leen**. Nunca los renueves ni
   los escribas, salvo Gemini, que se renueva **en memoria**. Nunca imprimas un token.
3. **Solo local.** El servidor escucha en 127.0.0.1 y rechaza otros `Host`. Cada proceso genera una clave de acceso local; toda `/api/*` exige la cabecera `X-ChosToken`. La interfaz recibe la clave en el fragmento y la quita de la URL; los lanzadores la reciben por el canal stdout dedicado. No registrarla. Las únicas
   peticiones salientes van a las APIs de uso de Anthropic, ChatGPT (chatgpt.com) y Google, a la tabla de precios de
   LiteLLM y al cambio de open.er-api.com.
4. **Todo en español:** textos del panel, comentarios y mensajes de error.
5. **Un fallo no tumba el panel.** Cada fuente va envuelta en `safe()` dentro de `collect()`.
6. Si cambias lo que devuelve un lector (`parse_*`), **sube `CACHE_VERSION`**. Si no, se usará
   la caché vieja de `.cache/parsed.pickle`.

## Cómo probar

```bash
python3 -m py_compile ai_usage.py              # sintaxis
python3 -m unittest -q
python3 ai_usage.py --json | python3 -c 'import json,sys;s=sys.stdin.read();json.loads(s);assert "@" not in s' 
python3 ai_usage.py --no-open                   # servidor en http://127.0.0.1:8787/
./crear-app-mac.sh                              # recompila "ChosToken.app" (macOS, necesita swiftc)
```

Comprueba siempre que la salida de `--json` no contiene `@`, es decir, ningún correo.

## Arquitectura

```
ai_usage.py   lectores de datos → collect() → JSON en /api/usage (+ servidor HTTP)
dashboard.html  pinta el JSON (anillos, gráfico, tablas, botón € / $)
windows/ChosToken.cs  ventana WinForms con WebView2 y bandeja del sistema
distribuir.py  empaquetado con lista de archivos permitidos y hashes de los SDK
macos/AIUsageBar.swift  app de la barra de menús: arranca ai_usage.py y lo muestra en un popover
```

### Fuentes de datos (en `ai_usage.py`)

| Fuente | Tokens | Límites |
| --- | --- | --- |
| Claude Code | `~/.claude*/projects/**/*.jsonl` → `parse_claude_file` | API `oauth/usage` con el token del Llavero o de `.credentials.json` → `claude_limits` |
| Cuenta de cada sesión de Claude | app de escritorio: `claude-code-sessions/<cuenta>/…json` → `desktop_sessions` | — |
| Codex | `~/.codex*/sessions/**/*.jsonl` → `parse_codex_file` (cuenta = `creator_account_id`) | en vivo `chatgpt.com/backend-api/wham/usage` → `codex_live_limits`; si falla, el último `rate_limits` de los registros |
| App de Gemini (macOS) | — (no guarda tokens) | creaciones: registros `~/Library/Caches/com.google.GeminiMacOS/Logs` + caché `Cache.db` (`gg-dl`) → `gemini_app_data`; se acumulan en el estado |
| Antigravity | SQLite `~/.gemini/antigravity*/conversations/*.db`, protobuf → `parse_antigravity_db` | `agy usage --json` → `antigravity_limits` |
| Gemini CLI | `~/.gemini/tmp/*/chats/session-*.json(l)` → `parse_gemini_file` | `retrieveUserQuota` → `gemini_cli_limits` |
| Precios | `precios.json` / `.cache/prices.json` (LiteLLM) → `rates_for`, `cost_of` | — |
| Huella ambiental | Factores locales por modelo/proveedor (`IMPACT_CLOUD`, `IMPACT_TIERS`) sobre el mismo desglose de tokens → `impact_of` | — |

### Formato de un registro de uso

`(día "YYYY-MM-DD", familia "anthropic|openai|gemini", herramienta, modelo, tokens, carpeta del proyecto, coste_usd | None, impacto | None)`

donde `impacto` es `(electricidad_Wh, agua_directa_mL, agua_total_mL)`. Si un registro sintético llega sin el 8.º campo, `usage_summary()` lo estima automáticamente con `impact_of()`.

Los lectores guardan además el desglose `(entrada sin caché, salida, caché leída, escritura de caché de 5 min, escritura de 1 h opcional)`,
que es lo que usa `cost_of()`.

### Tarjetas de límites (`providers` en el JSON)

`{name, status: ok|error|paused, windows: [{label, windowSeconds, usedPercent, resetsAt}], plan?,
cachedAt?, offline?, stale?, layout?}`. `remember_tiles()` guarda la última tarjeta buena de cada cuenta
en `.ai-usage-state.json` para seguir mostrándola si cambias de sesión (`offline`) o si falla la
consulta (`stale`).

### Rendimiento

- `FileCache` solo vuelve a leer un archivo si cambia su tamaño o su fecha. La caché se guarda en disco.
- `claude_records()` no recalcula nada si no ha cambiado ningún registro.
- Los límites (red y `agy`) se consultan en paralelo dentro de `collect()`.
- El servidor responde con la última instantánea y refresca en segundo plano (`SNAPSHOT`).

## Añadir una herramienta nueva

1. Un `parse_x(path)` envuelto en `FileCache` que devuelva registros con su desglose.
2. Una función que convierta esos registros al formato de arriba, con `cost_of(modelo, desglose)`.
3. Si tiene límites, una función que devuelva tarjetas. Llámala desde el `ThreadPoolExecutor` de `collect()`.
4. Añade su color en `toolColor()` / `Brand` (`keyOf`, `colorOf`) de `dashboard.html`.
5. Sube `CACHE_VERSION` y documéntala en `LEEME.md` y en la tabla de arriba.

## Archivos generados (no editar ni subir)

`.cache/`, `.window-profile/`, `.ai-usage-state.json`, `__pycache__/`, `ChosToken.app` (sale de `crear-app-mac.sh`).

Las versiones instaladas usan CHOSTOKEN_DATA y un puerto local asignado por el sistema.
El asistente de perfiles solo acepta las herramientas de PROFILE_TYPES y nombres validados.
En Windows comprueba primero que la herramienta exista antes de crear carpetas, permite reintentar o desvincular perfiles secundarios sin borrar sus archivos (`mode="unlink"`, o `mode="discard"` si está pendiente) y ejecuta el motor con `pythonw.exe` sin ventanas de consola.
Los SDK de compilación se descargan únicamente al empaquetar y se comprueba su SHA-256.
Para distribuir usa `python3 distribuir.py todo` (en macOS) o `python distribuir.py windows` (en macOS o Windows). Nunca copies la carpeta de trabajo completa
ni incluyas nombres.json personalizado, datos locales, SDK, dist/ o sesiones en Proyecto.
