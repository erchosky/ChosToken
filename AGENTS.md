# AGENTS.md — guía para IAs que editen este proyecto

ChosToken es un panel local de uso de IA que muestra límites, tokens, valor en € / $,
huella estimada de electricidad y agua, proyectos, cuentas e imágenes. Funciona en macOS
(con icono en la barra de menús), Windows y Linux. Para el usuario está [LEEME.md](LEEME.md).
Este archivo es para quien programa.

## Reglas del proyecto

1. **Sin dependencias.** `ai_usage.py` usa solo la biblioteca estándar de Python 3.9+. No
   añadas paquetes de pip. El panel es un único `dashboard.html` sin frameworks ni CDN.
2. **Privacidad.** Nunca envíes correos al panel ni los guardes en disco: se muestran
   nombres (`nombres.json`) o, si no hay, las 4 primeras letras del correo (`email_tag`, hasta 6
   para distinguir dos correos que empiezan igual), nunca el correo entero ni el dominio. Nunca imprimas un token ni lo guardes fuera de donde lo guarda su CLI.
   **Sesiones:** solo se renuevan las que ya han caducado (`renew_claude`, `renew_codex`), con el
   cliente público de cada CLI, y se guardan exactamente donde las guarda la CLI (Llavero con
   `security -i` por la entrada estándar, `.credentials.json` o `auth.json`), sin tocar nada más.
   Antes de pedir y antes de guardar se relee lo guardado: si la CLI ya renovó, manda lo suyo. Un
   refresh rechazado no se reintenta. Gemini se renueva **en memoria** y no se guarda.
3. **Solo local.** El servidor escucha en 127.0.0.1 y rechaza otros `Host`. Toda ruta `/api/*` exige la clave temporal de la instancia en la
   cabecera `X-ChosToken`. El panel la recibe en el fragmento y la retira de la URL.
   Los lanzadores nativos reciben la dirección por una tubería privada. Las únicas
   peticiones salientes van a las APIs de uso de Anthropic, ChatGPT (chatgpt.com) y Google, a la renovación
   de sesiones (platform.claude.com, auth.openai.com, oauth2.googleapis.com), a la tabla de precios de
   LiteLLM, al cambio de open.er-api.com y a la última release de GitHub: `api.github.com` al abrir el panel
   (como mucho cada 6 h) o al pulsar «Buscar actualizaciones», y las descargas de `github.com` /
   `*.githubusercontent.com` solo al elegir la descarga en el panel (ver Actualizaciones).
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
| Claude Code | `~/.claude*/projects/**/*.jsonl` → `parse_claude_file` | API `oauth/usage` con el token del Llavero o de `.credentials.json` → `claude_limits`. Cada entrada del Llavero se empareja con su perfil por su nombre (`keychain_profile`: sufijo = 8 primeros hex del SHA-256 de la carpeta) |
| Cuenta de cada sesión de Claude | app de escritorio: `claude-code-sessions/<cuenta>/…json` → `desktop_sessions`; si no, la cuenta abierta en el perfil a esa hora (`account_timeline`, solo ids) | — |
| Codex | `~/.codex*/sessions/**/*.jsonl` → `parse_codex_file` (cuenta = `creator_account_id`) | en vivo `chatgpt.com/backend-api/wham/usage` → `codex_live_limits`; si falla, el último `rate_limits` de los registros |
| App de Gemini (macOS) | — (no guarda tokens) | creaciones: registros `~/Library/Caches/com.google.GeminiMacOS/Logs` + caché `Cache.db` (`gg-dl`) → `gemini_app_data`; se acumulan en el estado |
| Antigravity (solo modelos de Google confirmados por id o nombre visible, `google_model`; Claude, GPT y los dudosos se descartan) | SQLite `~/.gemini/antigravity*/conversations/*.db`, protobuf → `parse_antigravity_db` | `agy usage --json` → `antigravity_limits` |
| Gemini CLI | `~/.gemini/tmp/*/chats/session-*.json(l)` → `parse_gemini_file` | `retrieveUserQuota` → `gemini_cli_limits` |
| Precios | `precios.json` / `.cache/prices.json` (LiteLLM) → `rates_for`, `cost_of` | — |
| Huella ambiental | Factores locales por modelo/proveedor (`IMPACT_CLOUD`, `IMPACT_TIERS`) sobre el mismo desglose de tokens → `impact_of` | — |

### Formato de un registro de uso

`(día "YYYY-MM-DD", familia "anthropic|openai|gemini", herramienta, modelo, tokens, carpeta del proyecto, coste_usd | None, impacto | None, actividad?)`

donde `impacto` es `(electricidad_Wh, agua_directa_mL, agua_total_mL)` y `actividad` (opcional, `activity_meta()`) es
`(instante epoch | None, sesión anónima, desglose de 4 | None)`: lo usa `profile_summary()` para la sección Perfil. Si un registro sintético llega sin el 8.º campo, `usage_summary()` lo estima automáticamente con `impact_of()`.

Los lectores guardan además el desglose `(entrada sin caché, salida, caché leída, escritura de caché de 5 min, escritura de 1 h opcional)`,
que es lo que usa `cost_of()`.

### Tarjetas de límites (`providers` en el JSON)

`{name, key?, status: ok|error|paused, windows: [{label, windowSeconds, usedPercent, resetsAt, forecast?}], plan?,
cachedAt?, offline?, stale?, layout?}`. `key` es un identificador estable y anónimo (`tile_key()`, un hash,
nunca el id de la cuenta ni el correo). `remember_tiles()` guarda la última tarjeta buena de cada cuenta
por su `key` (o por su nombre si no tiene) en `.ai-usage-state.json`. `forecast_windows()` guarda muestras del % usado
(`quotaHistory`, solo números) y añade `forecast: {ratePerHour, exhaustsAt | leftAtReset}` a las ventanas en vivo.
Las tarjetas ocultas (`hiddenTiles`) también van por `key`. `spend.days`, `cost.byDay` e `impact.byDay` llevan todo el
historial (el panel elige 7/30/90 días o todo); los totales y las tablas son de 30 días. Las preferencias del panel
(`currency`, `waterScope`, `period`) se guardan en el motor con `/api/prefs` para seguir mostrándola si cambias de sesión (`offline`) o si falla la
consulta (`stale`).

### Perfil (`profile` en el JSON)

`profile_summary()` agrupa los registros con 9.º campo por herramienta y cuenta (`streams`, una por nombre de
herramienta, p. ej. «Claude · Trabajo»). Cada una lleva por día `[tokens, mensajes, coste USD, tokens sin precio, Wh,
agua directa, agua total, entrada, salida, caché leída, caché escrita, sin desglose]`, los modelos por día
(`model_display()`, cada uno `[tokens, entrada, salida, caché leída, caché escrita, coste USD, tokens sin precio]`), los
mensajes y los tokens por hora local (`hours`, `hourTokens`) y las sesiones `[día, inicio, segundos activos, segundos
totales, tokens, mensajes, modelo principal, ¿subagente?]`, los proyectos por día, los agentes con actividad en cada tramo de
5 minutos (`agents`, para el récord de agentes a la vez; Antigravity no cuenta porque hereda horas entre pasos), la
actividad por día (`acts`: prompts, tool calls por herramienta, servidores MCP, hashes de archivos editados,
compactaciones y episodios de límite) y `measures`, qué registra cada herramienta.

La actividad sale de lectores propios que no tocan los de tokens: `parse_claude_activity` (prompts reales sin
resultados de herramientas ni avisos, `tool_use`, `mcp__servidor__…`, `Edit/Write/…`, `compact_boundary`,
`error: rate_limit`; los subagentes son `<sesión>/subagents/agent-*.jsonl`), `parse_codex_activity` (`item_completed`
de tipo `UserMessage`, `McpToolCall`, `FileChange`, `ContextCompaction`…, `session_meta.source.subagent` y
`rate_limits` al 100 %, una vez por ventana) y `parse_gemini_activity`. Los eventos se deduplican por id y se dejan en
`_activity`. Nunca se guarda el texto de un prompt, una orden ni una ruta: los archivos van como hash corto. `profile.modelTiers` da la gama de cada modelo (`model_tiers()`: por su nombre o, si no la indica, por su precio de salida real; sin ninguno de los dos, «sin datos»). `profile.plans` lleva el plan que muestra la tarjeta de límites de cada
cuenta (Claude Max distingue 5x y 20x por `rateLimitTier`). El tiempo activo no cuenta pausas de más de `ACTIVE_GAP_SECONDS`. Los identificadores de sesión
nunca salen del motor. El panel filtra por herramienta, cuenta y periodo en el navegador.

El nombre, el alias, la foto y lo que paga cada cuenta al mes (`plans`, para el ROI) se guardan en `DATA/.perfil.json`
(`GET/POST /api/perfil`, sin correos, foto como data URL validada). El panel calcula el resto (valor de API, ROI, cache
hit rate, ratio de salida, rachas, constancia, reloj de 24 h, hitos del acumulado, eficiencia por modelo, ahorro de
caché `cache_saving()`, evolución frente al periodo anterior, proyectos y diversidad de modelos) con los
datos reales: no usa promedios ni referencias inventadas. `POST /api/perfil/exportar` recibe el PNG que dibuja el panel y lo guarda en Descargas sin sobrescribir.

### Actualizaciones

Al abrir el panel y cada 30 minutos mientras está visible, el panel pide `auto`: `auto_check_update()` solo
consulta GitHub la primera vez y luego cada `UPDATE_AUTO_SECONDS` (6 h). Con eso se enciende el LED del pie
(`#updateLed`: verde al día, rojo si hay versión nueva) y, si hay una release nueva, se muestra un aviso una vez
por versión («Más tarde» lo cierra). «Buscar actualizaciones» manda `buscar` y consulta GitHub en el momento.
El panel pide `POST /api/actualizacion` con `{"action": "buscar" | "auto" | "descargar"}` y consulta el estado con
`GET /api/actualizacion`. La descarga y el reinicio requieren acciones del usuario. Las notas de la release (`notes`, hasta `UPDATE_NOTES_MAX`) las pinta `renderUpdateNotes()` con nodos y `textContent`, nunca `innerHTML`: párrafos, listas, títulos, citas, negrita y código; los enlaces y el HTML quedan como texto y se omite desde «Descargas». Plantilla: `.github/plantilla-notas.md`. `check_update()` lee
`releases/latest` de `UPDATE_REPO`; `release_info()` solo acepta
archivos de ese repositorio con `digest` SHA-256 (`-macOS.zip` / `-Windows-Setup.exe`). `is_newer_release()` compara la
etiqueta `v<versión>-<commit>` con `build-info.json`. `download_update()` descarga (redirecciones solo HTTPS a GitHub),
comprueba tamaño y SHA-256, extrae solo la carpeta de la app (`update_prefix`, sin enlaces, rutas raras ni restos del
Finder), comprueba la versión del zip contra la etiqueta y, en Mac, el identificador y `codesign --verify`. Deja la
app en `DATA/actualizacion/` con `listo.json`. El motor no instala nada: al pulsar «Reiniciar e instalar», el panel
envía `instalar-actualizacion` al lanzador nativo (`webkit.messageHandlers.chostoken` en Mac,
`chrome.webview.postMessage` en Windows). En Mac, `installUpdate()` lanza un `sh` que espera a que se cierre la app,
la cambia por la nueva (restaura la anterior si falla) y la abre. En Windows la app vive en Archivos de programa: el motor
no extrae nada, comprueba que el instalador es un ejecutable PE (`verify_windows_setup`) y lo deja como
`DATA/actualizacion/ChosToken-Setup.exe`. `InstallUpdate()` lo abre con `/SILENT /CLOSEAPPLICATIONS`; Windows pide
permiso de administrador (si se cancela, la app sigue abierta), el instalador cierra la app, copia y la vuelve a abrir
(`windows/instalador.iss`, entrada de `[Run]` con `WizardSilent`). Las descargas de la 1.1 dejaban la carpeta
`actualizacion/ChosToken`: para esas, `InstallUpdate()` sigue copiando `ChosToken.exe` como `instalador.exe` y lo abre con
`--instalar-actualizacion <pid> <origen> <destino>` (`Actualizador`, sin WebView2), que espera, copia con reintentos
guardando los archivos que sustituye, deshace si falla y abre la app. Al arrancar,
`clean_installed_update()` borra la copia preparada si ya no es más nueva. Ese argumento y el mensaje
`instalar-actualizacion` deben mantenerse entre versiones.

### Rendimiento

- `FileCache` solo vuelve a leer un archivo si cambia su tamaño o su fecha. La caché se guarda en disco.
- `claude_records()` no recalcula nada si no ha cambiado ningún registro.
- Los límites (red y `agy`) se consultan en paralelo dentro de `collect()`.
- El servidor responde con la última instantánea y refresca en segundo plano (`SNAPSHOT`).
- El perfil se calcula por fuente (`profile_part`, memorizada en `_profile_memo` con sus registros y su
  `_activity`) y se une con `merge_profile_parts`: al usar una herramienta solo se recalcula su parte. El
  resultado es idéntico a `profile_summary()`, que hace lo mismo con todo junto (la usan los tests).
- En el panel, `pfCurrent()` memoriza el cálculo del perfil (datos, filtros, periodo, planes y cambio) y
  `stableKey()` evita volver a serializar el perfil o la foto en cada pintado. El gráfico
  (`renderProfilePlotView`) y la mezcla (`renderProfileMix`) se pintan por separado al cambiar su botón.

## Añadir una herramienta nueva

1. Un `parse_x(path)` envuelto en `FileCache` que devuelva registros con su desglose.
2. Una función que convierta esos registros al formato de arriba, con `cost_of(modelo, desglose)`.
3. Si tiene límites, una función que devuelva tarjetas. Llámala desde el `ThreadPoolExecutor` de `collect()`.
4. Añade su color en `toolColor()` / `Brand` (`keyOf`, `colorOf`) de `dashboard.html`.
5. Sube `CACHE_VERSION` y documéntala en `LEEME.md` y en la tabla de arriba.

## Archivos generados (no editar ni subir)

`.cache/`, `.window-profile/`, `.ai-usage-state.json`, `.perfil.json`, `__pycache__/`, `ChosToken.app` (sale de `crear-app-mac.sh`).

La versión sale solo de `VERSION` en `ai_usage.py`: la usan las peticiones (User-Agent) y `distribuir.py`.
Las versiones instaladas usan CHOSTOKEN_DATA y un puerto local asignado por el sistema.
El asistente de perfiles solo acepta las herramientas de PROFILE_TYPES y nombres validados.
En Windows comprueba primero que la herramienta exista antes de crear carpetas, permite reintentar o desvincular perfiles secundarios sin borrar sus archivos (`mode="unlink"`, o `mode="discard"` si está pendiente) y ejecuta el motor con `pythonw.exe` sin ventanas de consola.
Los SDK de compilación se descargan únicamente al empaquetar y se comprueba su SHA-256.
El Python que llevan las apps va recortado (`STDLIB_EXCLUDE`, `EXT_EXCLUDE` en `distribuir.py`) y en Mac la
biblioteca estándar va precompilada en `lib/python314.zip`. Si `ai_usage.py` empieza a usar un módulo de esas
listas, quítalo de ellas: la compilación de Mac carga el motor con el Python recortado y falla si falta algo.
Para distribuir usa `python3 distribuir.py todo` (en macOS) o `python distribuir.py windows` (en macOS o Windows). Con Inno Setup 6.5.2 o posterior
(`CHOSTOKEN_ISCC`, el PATH o su carpeta) también se crea `ChosToken-<versión>-Windows-Setup.exe` desde `windows/instalador.iss`;
no cambies su `AppId`. Las releases públicas las compila `.github/workflows/release.yml` al publicarlas con la etiqueta
`v<VERSION>-<commit>` (lo comprueba `.github/scripts/comprobar_etiqueta.py`) y sube completo, macOS y el instalador. Nunca copies la carpeta de trabajo completa
ni incluyas nombres.json personalizado, .perfil.json, datos locales, SDK, dist/ o sesiones en Proyecto.
