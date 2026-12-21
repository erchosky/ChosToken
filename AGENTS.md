# AGENTS.md — guía para IAs que editen este proyecto

ChosToken es un panel local de uso de IA que muestra límites, tokens, valor en € / $,
huella estimada de electricidad y agua, proyectos, cuentas e imágenes. Funciona en macOS
(con icono en la barra de menús), Windows y Linux. Para el usuario está [LEEME.md](LEEME.md).
Este archivo es para quien programa.

## Reglas del proyecto

1. **Sin dependencias.** `ai_usage.py` y el paquete `chostoken/` usan solo la biblioteca estándar de Python 3.9+. No
   añadas paquetes de pip en tiempo de ejecución. El panel (`dashboard.html` y `web/`) usa HTML, CSS y módulos ES nativos sin frameworks, sin paso de build ni CDN. Playwright se instala únicamente en CI (o en un entorno virtual local aparte) para `tests/e2e/run_e2e.py`.
2. **Privacidad.** Nunca envíes correos al panel ni los guardes en disco: se muestran
   nombres (`nombres.json`) o, si no hay, las 4 primeras letras del correo (`email_tag`, hasta 6
   para distinguir dos correos que empiezan igual), nunca el correo entero ni el dominio. Nunca imprimas un token ni lo guardes fuera de donde lo guarda su CLI.
   **Sesiones:** solo se renuevan las que ya han caducado (`renew_claude`, `renew_codex`), con el
   cliente público de cada CLI, y se guardan exactamente donde las guarda la CLI (Llavero con
   `security -i` por la entrada estándar, `.credentials.json` o `auth.json`), sin tocar nada más.
   Antes de pedir y antes de guardar se relee lo guardado: si la CLI ya renovó, manda lo suyo. Un
   refresh rechazado no se reintenta. Gemini se renueva **en memoria** y no se guarda. Si la CLI oficial está
   abierta (`official_cli_running`), ChosToken no renueva: Claude y OpenAI rotan el refresh y gastarlo a la vez
   que la CLI la dejaría sin sesión. Mientras tanto se enseña la última lectura buena.
   **Nombres de cuenta:** el nombre corto de un correo (`email_tag`) se fija la primera vez y se guarda en
   `emailTags` del estado con una huella SHA-256 recortada (nunca el correo), para que no cambie al añadir otra
   cuenta que empiece igual. `private_text()` solo sustituye los correos (algo@dominio con letras); cualquier otra
   «@» (modelos de Vertex, paquetes `@scope`) se cambia por «＠» para que el JSON nunca lleve la arroba ASCII.
3. **Solo local.** El servidor escucha en 127.0.0.1 y rechaza otros `Host`. Toda ruta `/api/*` exige la clave temporal de la instancia en la
   cabecera `X-ChosToken`. El panel la recibe en el fragmento y la retira de la URL.
   La excepción de solo lectura es /api/overlay-obs/feed: exige una clave separada X-ChosToken-Overlay, revocable desde Preferencias. Su instantánea no contiene IDs, nombres de cuentas, proyectos ni historial; lee lo ya calculado sin forzar refrescos. Cada publicación del motor despierta las esperas activas; OBS aplica los datos nuevos aproximadamente un segundo después. La espera HTTP es acotada y no añade consultas a proveedores. El configurador pide al panel claves de lectura limitadas al preset (herramientas y métricas); el servidor filtra sus campos. El secreto que las deriva y el puerto preferido se guardan solo en DATA/.overlay-obs.json: no se entregan al navegador ni se incluyen en logs o paquetes. Rotar invalida todos los presets. Los enlaces anteriores sin alcance deben copiarse de nuevo una vez. Cerrar el configurador descarga su iframe; una fuente oculta que notifica su visibilidad suspende la espera y al volver solicita una instantánea vigente.
   Los activos estáticos del panel se sirven bajo `/web/<ruta>` solo para extensiones permitidas (`.css`, `.js`, `.png`, `.svg`, `.json`) con contención estricta dentro de `web/` (sin recorrido de directorios) y `Cache-Control: no-store`.
   Los lanzadores nativos reciben la dirección por una tubería privada. Las únicas
   peticiones salientes van a las APIs de uso de Anthropic, ChatGPT (chatgpt.com) y Google, a la renovación
   de sesiones (platform.claude.com, auth.openai.com, oauth2.googleapis.com), a la tabla de precios de
   LiteLLM, al cambio de open.er-api.com y a la última release de GitHub: `api.github.com` al abrir el panel
   (como mucho cada 6 h) o al pulsar «Buscar actualizaciones», y las descargas de `github.com` /
   `*.githubusercontent.com` solo al elegir la descarga en el panel (ver Actualizaciones).
4. **Español como idioma base.** Comentarios, mensajes de error y textos del panel se escriben en español. El panel
   también está en inglés: cada texto visible es una clave con su versión `es` y `en` en `web/js/i18n.js`
   (`test_i18n.py` exige las dos).
5. **Un fallo no tumba el panel.** Cada fuente va envuelta en `safe()` dentro de `collect()`.
6. Si cambias lo que devuelve un lector (`parse_*`), **sube su `version=` en `FileCache(...)`**: solo se
   vuelven a leer los archivos de ese lector. `CACHE_VERSION` invalida toda la caché de `.cache/parsed.pickle`
   y queda para cambios del contenedor o de las firmas.

## Cómo probar

```bash
python3 -m py_compile ai_usage.py              # sintaxis
python3 -B probar_offline.py                   # suite offline (incluye test_i18n.py y test_backend_features.py)
python3 -B -m unittest test_i18n -v            # paridad ES/EN de web/js/i18n.js
python3 ai_usage.py --json | python3 -c 'import json,sys;s=sys.stdin.read();json.loads(s);assert "@" not in s'
python3 ai_usage.py --no-open                  # servidor en http://127.0.0.1:8787/
./crear-app-mac.sh                             # recompila "ChosToken.app" (macOS, necesita swiftc)
python3 -B tests/e2e/run_e2e.py                # suite E2E con Playwright (solo en CI o venv aparte)
node tests/e2e/obs_dom.cjs                     # solo desarrollo: Chromium/Playwright Core; feed sintético
```

Comprueba siempre que la salida de `--json` no contiene `@`, es decir, ningún correo.

## Arquitectura

```
ai_usage.py                 fachada compatible hacia atrás y punto de entrada CLI (re-exporta chostoken)
chostoken/                  paquete del motor en Python 3.9+ (solo stdlib)
  __init__.py               punto de entrada del paquete
  utils.py                  rutas, FileCache, caché en disco, privacidad, HTTP y renovación OAuth
  state.py                  estado en disco, PREFS, tileAliases (+ nombres.json), tarjetas, previsión y perfiles
  pricing.py                tarifas LiteLLM y tipos de cambio
  impact.py                 huella ambiental estimada (Wh y mL)
  providers/
    __init__.py
    claude.py               Claude Code (registros JSONL, actividad y cuotas)
    codex.py                Codex (registros JSONL, actividad y cuotas)
    antigravity.py          Antigravity (SQLite protobuf y agy usage)
    gemini.py               Gemini CLI y app de Gemini para macOS
  parsed_store.py           persistencia SQLite incremental y transaccional de FileCache
  snapshots.py              proyecciones y bloques JSON inmutables compartidos entre vistas
  profile.py                agregación de Perfil, gamas de modelos, ahorro de caché y exportación PNG
  notifications.py          motor de avisos proactivos bilingües (cuota baja y reinicio)
  updater.py                comprobación, verificación SHA-256 y preparación de releases
  server.py                 collect(), usage_summary(), servidor HTTP local (/api/* y /web/*) y main()
dashboard.html              esqueleto HTML del panel (sin frameworks ni build)
web/
  css/                      tokens.css (temas claro/oscuro/sistema), base.css, profile.css
  js/                       i18n.js (claves ES/EN), api.js, state.js, tiles.js, charts.js, projects.js,
                            accounts.js, profile.js, profile-export.js, prefs.js, updater.js, app.js
windows/ChosToken.cs        ventana WinForms sin marco con WebView2, bandeja del sistema y avisos nativos
distribuir.py               empaquetado de chostoken/, web/ y lanzadores con verificación SHA-256 de SDK
macos/AIUsageBar.swift      app de la barra de menús: arranca ai_usage.py, popover y notificaciones nativas
macos/AppIcon.swift         generador de icono cuadrado desde el logo
tests/e2e/run_e2e.py        pruebas E2E con Playwright y fixtures sintéticos locales
```

### Fuentes de datos (en `chostoken/providers/` y re-exportadas en `ai_usage.py`)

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
(`currency`, `waterScope`, `period`, `profilePeriod`, `lang`, `theme`, `notifyEnabled`, `notifyLowPercent`, `notifyReset`)
se guardan en el motor con `GET/POST /api/prefs` (con validación estricta `bool` frente a `int`).

### Preferencias, alias de cuentas e i18n

- **Alias desde el panel (`GET/POST /api/aliases`):** exige `X-ChosToken`. `GET` devuelve `{"aliases": {<key>: <nombre>}, "accounts": [{"key", "name", "defaultName", "customName", "service"}]}`. `POST` recibe `{"key", "name"}` (vacío o `null` borra el alias), rechaza `@`, dominios/correos, caracteres de control y longitudes > 32 con HTTP 400, persiste en `tileAliases` del estado (manteniendo compatibilidad con `nombres.json`) y lanza refresco de instantánea.
- **Diálogo de Preferencias (`#prefsDialog` en `web/js/prefs.js`):** botón `#prefsOpen` en la cabecera con tema (`#prefTheme`: `system|dark|light`, persistido en `localStorage` para arranque sin parpadeo y en `/api/prefs`), idioma en vivo (`#prefLang`: `auto|es|en`), avisos proactivos (`#prefNotifyEnabled`, `#prefNotifyLowPercent`, `#prefNotifyReset`) y renombre de cuentas (`#prefAliasesList`).
- **i18n por claves (`web/js/i18n.js`):** `STRINGS = { es, en }` con `t(key, params)` y `applyI18n(root)` sobre `data-i18n`, `data-i18n-aria`, `data-i18n-title` y `data-i18n-placeholder`, con cambio de idioma en vivo sin recarga y soporte de `?lang=es`/`?lang=en`. `test_i18n.py` exige 100 % de paridad de claves, parámetros y referencias.

### Notificaciones proactivas (`chostoken/notifications.py`)

Evalúa las tarjetas en vivo (excluyendo ocultas, antiguas, sin conexión y en pausa) tras cada recolección, solo después de establecer la línea base de la sesión para no disparar avisos al arrancar:
- `type: "low"`: porcentaje restante (`100 - usedPercent`) ≤ `notifyLowPercent` (incluye `exhaustsInMinutes` si hay previsión).
- `type: "reset"`: cuando `notifyReset` está activo y una ventana previamente en cuota baja recupera ≥ 90 % libre.
- Deduplicación por ventana con cubo de reinicio de 120 s y tope de 20 alertas recientes en sesión.
- Cada alerta lleva título y cuerpo bilingües (`{"es": ..., "en": ...}`) y se expone junto a `notifyEnabled` y `lang` tanto en `GET /api/usage` como en `GET /api/usage?compact=1` (`{"bar": [...], "notifyEnabled", "lang", "alerts"}`; `?bar=1` conserva el array heredado).
- Los lanzadores nativos consumen `/api/usage?compact=1`: `macos/AIUsageBar.swift` usa `UNUserNotificationCenter` solo dentro de un paquete `.app` y `windows/ChosToken.cs` usa `NotifyIcon.ShowBalloonTip`.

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
`actualizacion/ChosToken`: desde la 1.5 esa carpeta ya no se instala (no tenía ninguna comprobación); `UpdateReady()`
solo acepta `ChosToken-Setup.exe` y `InstallUpdate()` comprueba su SHA-256 contra `listo.json` justo antes de abrirlo.
El argumento `--instalar-actualizacion` (`Actualizador`) se conserva por compatibilidad. En Mac, `installUpdate()`
vuelve a comprobar la versión y `codesign --verify` de la app preparada antes de sustituirla, y el `sh` no toca
nada si la app no se ha cerrado en 2 minutos. Las descargas se preparan en `actualizacion.nueva/` y solo sustituyen
a `actualizacion/` al terminar bien. Al arrancar, `clean_installed_update()` borra la copia preparada si ya no es
más nueva. El mensaje `instalar-actualizacion` debe mantenerse entre versiones.

### Rendimiento

- `FileCache` solo vuelve a leer un archivo si cambia su tamaño o su fecha. La caché se guarda en disco.
- `claude_records()` no recalcula nada si no ha cambiado ningún registro.
- **Primera publicación sin esperar a los lentos.** En la primera lectura de la sesión, `refresh()` no espera a los
  límites más de `FIRST_LIMITS_WAIT` (0,8 s; `agy usage` tarda segundos), o `FIRST_LIMITS_WAIT_SAVED` (0,05 s) si ya hay
  tarjetas guardadas que enseñar: lo que falte se muestra con su última tarjeta buena (`stale`, nota «Actualizando…») y
  se republica al llegar (`refresh_again`). Cada republicación lleva también el plazo corto, para no retener lo que ya
  ha llegado, y `_limits_job()` reutiliza las consultas en curso en vez de repetirlas. Mientras tanto, `GET /api/usage?wait=1`
  espera a esa republicación sin sondeos y los avisos solo fijan la línea base (`settling`). `--json` y las demás
  lecturas esperan a todo. `antigravity_limits` y `gemini_cli_limits` sirven una sola consulta a la vez por perfil.
- Los límites (red y `agy`) se consultan en paralelo dentro de `collect()`. Mientras llegan, también se leen las
  sesiones de Claude (`claude_inventory` + `warm_claude_files`): solo se agrupan después, con el correo de cada cuenta.
- `parse_claude_activity` no descodifica las líneas cuyo único `"tool_use"` es `"stop_reason":"tool_use"` (`tool_use_block`).
- `parse_claude_session` descarta las respuestas de herramientas (`tool_result_line`) mirando solo el principio de la
  línea: son la mitad de los bytes y no traen consumo ni actividad. En Antigravity, `instr` busca con bytes y un
  prefijo común: con texto, SQLite convertía cada paso antes de buscar.
- Los clientes HTTPS del motor se crean con `utils.build_opener()`, que comparte un único contexto TLS.
- El servidor responde con la última instantánea y refresca en segundo plano (`SNAPSHOT`). La bandeja compacta no relee preferencias en cada consulta. `GET /api/usage?view=panel` no incluye `profile`; `GET /api/usage-profile` lee el detalle con `profileRevision` de la última publicación y nunca provoca otra recogida. La ruta histórica sin `view` conserva la respuesta completa. Los bloques JSON se forman al pedirlos; los datos mutables se congelan antes de publicar.
- La caché regenerable sigue en `.cache/parsed.pickle` por compatibilidad de rutas. El contenido nuevo es SQLite, con transacciones y tope de 96 MiB. El lector entiende el formato antiguo y lo migra en una sustitución atómica al guardar si conserva la misma versión de parsers y zona; si no, los valores se reconstruyen. No distribuir bases de caché, ni sus temporales o diarios.
- El perfil se calcula por fuente (`profile_part`, memorizada en `_profile_memo` con sus registros y su
  `_activity`) y se une con `merge_profile_parts`: al usar una herramienta solo se recalcula su parte. El
  resultado es idéntico a `profile_summary()`, que hace lo mismo con todo junto (la usan los tests).
- En el panel, `pfCurrent()` memoriza el cálculo del perfil (datos, filtros, periodo, planes y cambio) y
  `stableKey()` evita volver a serializar el perfil o la foto en cada pintado. El gráfico
  (`renderProfilePlotView`) y la mezcla (`renderProfileMix`) se pintan por separado al cambiar su botón.

## Añadir una herramienta nueva

1. Crea `chostoken/providers/<proveedor>.py` con un `parse_x(path)` envuelto en `FileCache` que devuelva registros con su desglose.
2. Convierte esos registros al formato de arriba con `cost_of(modelo, desglose)` e `impact_of(...)` y re-expórtalo en `ai_usage.py` si forma parte de la fachada pública.
3. Si tiene límites, devuelve tarjetas con `tile_key()` anónimo y llámalo desde el `ThreadPoolExecutor` de `collect()` en `chostoken/server.py`.
4. Añade su color/marca en `web/js/state.js` y sus textos en español e inglés en `web/js/i18n.js` (verifica con `test_i18n.py`).
5. Sube `CACHE_VERSION`, comprueba que `distribuir.py` empaqueta el nuevo archivo y documéntala en `LEEME.md`, `README.md`, `README.en.md` y en la tabla de arriba.

## Archivos generados (no editar ni subir)

`.cache/`, `.window-profile/`, `.ai-usage-state.json` (y `.ai-usage-state.json.danado`, copia apartada si el estado
era ilegible), `.perfil.json`, `.motor.lock`, `.motor.json`, `actualizacion/`,
`__pycache__/`, `ChosToken.app` (sale de `crear-app-mac.sh`).

**Un motor por carpeta de datos.** `main()` toma `.motor.lock` (bloqueo exclusivo) y deja en `.motor.json` solo el
puerto. Un segundo arranque con la misma carpeta pide al primero que abra su ventana (`POST /api/ventana`, sin clave,
solo con la cabecera `X-ChosToken-Ventana` que un navegador no puede enviar desde otra web) y sale; con `--no-open`
o `--parent-stdin` simplemente sale con código 1. Con la ventana propia (Chrome/Edge/Brave en modo app) el motor se
apaga a los 3 minutos sin consultas; si el panel se abrió en un navegador normal, a los 30 minutos.

La versión sale solo de `VERSION` en `ai_usage.py`: la usan las peticiones (User-Agent) y `distribuir.py`. El empaquetador genera las versiones de ensamblado, archivo y producto del ejecutable Windows a partir de ese mismo valor; no las fijes en el lanzador C#.
Las versiones instaladas usan CHOSTOKEN_DATA y un puerto local asignado por el sistema.
El asistente de perfiles solo acepta las herramientas de PROFILE_TYPES y nombres validados.
En Windows comprueba primero que la herramienta exista antes de crear carpetas, permite reintentar o desvincular perfiles secundarios sin borrar sus archivos (`mode="unlink"`, o `mode="discard"` si está pendiente) y ejecuta el motor con `pythonw.exe` sin ventanas de consola.
La detección de Windows, macOS y Linux usa `sys.platform`, sin consultar WMI ni invocar `cmd /c ver`.
La regresión `test_windows_console_startup.py` importa el motor con rutas temporales y bloquea lanzamientos de
procesos; esta prueba no atribuye a ChosToken cualquier ventana que pueda aparecer en el equipo.
El asistente de perfiles sí abre una terminal cuando se le pide iniciar sesión o usar un perfil.
Los SDK de compilación se descargan únicamente al empaquetar y se comprueba su SHA-256.
El Python que llevan las apps va recortado (`STDLIB_EXCLUDE`, `EXT_EXCLUDE` en `distribuir.py`) y en Mac la
biblioteca estándar va precompilada en `lib/python314.zip`. Si `ai_usage.py` empieza a usar un módulo de esas
listas, quítalo de ellas: la compilación de Mac carga el motor con el Python recortado y falla si falta algo.
Para distribuir usa `python3 distribuir.py todo` (en macOS) o `python distribuir.py windows` (en macOS o Windows). Con Inno Setup 6.5.2 o posterior
(`CHOSTOKEN_ISCC`, el PATH o su carpeta) también se crea `ChosToken-<versión>-Windows-Setup.exe` desde `windows/instalador.iss`;
no cambies su `AppId`. Las releases públicas las compila `.github/workflows/release.yml` al publicarlas con la etiqueta
`v<VERSION>-<commit>` (lo comprueba `.github/scripts/comprobar_etiqueta.py`) y sube completo, macOS y el instalador. Nunca copies la carpeta de trabajo completa
ni incluyas nombres.json personalizado, .perfil.json, datos locales, SDK, dist/ o sesiones en Proyecto.
