# AGENTS.md — guía para IAs que editen este proyecto

ChosToken es un panel local de uso de IA: límites, tokens, valor equivalente en API, huella estimada de electricidad
y agua, proyectos, cuentas, perfil e imágenes. Funciona en macOS (barra de menús), Windows (bandeja) y Linux.
Para el usuario está [LEEME.md](LEEME.md); para quien contribuye, [CONTRIBUTING.md](CONTRIBUTING.md). Este archivo es
para quien programa y manda si algo se contradice.

## Antes de dar algo por terminado

```bash
python3 -B probar_offline.py                   # suite completa: perfiles temporales, sin Internet
python3 -B probar_offline.py --pattern 'test_obs.py'   # un solo archivo
python3 -B -m unittest test_i18n -v            # paridad ES/EN
python3 ai_usage.py --no-open                  # servidor en http://127.0.0.1:8787/ (o el siguiente puerto libre)
python3 ai_usage.py --json | python3 -c 'import json,sys;s=sys.stdin.read();json.loads(s);assert "@" not in s'
./crear-app-mac.sh                             # compila ChosToken.app (macOS, necesita swiftc)
```

- La suite offline no toca datos reales. `--json` y `--no-open` **sí**: leen tus historiales, consultan tus cuentas y
  pueden renovar una sesión caducada. Para probar a mano sin riesgo, usa otra carpeta con `CHOSTOKEN_DATA`, `HOME` y
  `CODEX_HOME` temporales, como hace `tests/e2e/run_e2e.py`.
- La CI prueba Python 3.9 y 3.14 en Windows, macOS y Linux: nada de sintaxis ni funciones posteriores a 3.9.
- Las pruebas de módulos del panel de `test_auditoria.py` necesitan Node; sin él se omiten.
- `tests/e2e/run_e2e.py`, `obs_dom.cjs` y `obs_perf.cjs` necesitan Playwright: solo en CI o en un entorno virtual aparte.

## Reglas

1. **Sin dependencias.** El motor (`ai_usage.py` y `chostoken/`) usa solo la biblioteca estándar. El panel
   (`dashboard.html` y `web/`) es HTML, CSS y módulos ES nativos: sin frameworks, compilación ni CDN.
2. **Privacidad.** Ningún correo sale al panel ni se guarda en disco. Nunca se imprime un token ni se guarda fuera de
   donde lo guarda su CLI. Nunca se guarda el texto de un prompt, una orden ni la ruta de un archivo editado (va como
   hash corto, `file_mark()`). Los identificadores de cuenta y de sesión no salen del motor.
3. **Solo local.** El servidor escucha en 127.0.0.1, comprueba `Host`, `Origin` y `Sec-Fetch-Site`, y exige la clave
   de la instancia en `/api/*` (excepciones en [API local](#api-local)). Las peticiones salientes son las de
   [Red](#red-y-sesiones) y ninguna más.
4. **Español como base, inglés completo.** Comentarios y errores del motor en español. Cada texto visible es una clave
   con `es` y `en` en `web/js/i18n.js`.
5. **Un fallo no tumba el panel.** Cada fuente va en `safe()` dentro de `collect()`, y se conserva su última lectura buena.
   Los archivos ajenos (JSON de las CLI, estado, caché) pueden venir dañados o con otra forma: valida tipos antes de usarlos
   (`quota.is_number()` para los números). Las formas raras se prueban en `test_robustez.py`.
6. **Sin datos inventados.** Lo desconocido se muestra como desconocido: un modelo sin tarifa es `None` («sin precio»),
   nunca 0 €, y no se usan promedios ni referencias de relleno.
7. **Escrituras atómicas.** Usa `atomic_write()` para archivos y `update_state()` / `update_state_many()` para el
   estado; si devuelven `False`, no digas que se ha guardado.

## Si tocas esto, toca también esto

| Cambio | Además |
| --- | --- |
| Lo que devuelve un `parse_*` | Sube `version=` en su `FileCache(...)`, y en todos los que comparten lector (`parse_claude_session` alimenta a `parse_claude_file` y `parse_claude_activity`; igual en Codex). `CACHE_VERSION` solo para cambios del contenedor o de las firmas: invalida todo |
| Un texto visible | `es` y `en` en `web/js/i18n.js`, con los mismos `{parámetros}` |
| Un mensaje del motor que ve el usuario | El panel lo traduce **por texto exacto** en `web/js/state.js`: `SERVER_ERRORS` (tarjetas), `SERVER_WARNINGS` (`dataWarnings`) o una clave `srvMsg.*` en `SERVER_MESSAGES`. `obs.project()` reconoce los avisos por su principio («Lectura incompleta.», «Algunos archivos») |
| Una preferencia | `PREFS` y `PREFS_DEFAULTS` en `chostoken/prefs.py`, `state` en `web/js/state.js`, el control en `dashboard.html` y `web/js/prefs.js`. Si la usa la barra o la bandeja, también `_COMPACT_PREFS` en `server.py` |
| Una moneda | `SUPPORTED_CURRENCIES` y `DEFAULT_FX_RATES` en `pricing.py` y en `web/js/state.js`, `PREFS`, `CURRENCY_SYMBOLS` en `snapshots.py`, el selector del panel y el overlay |
| Una ruta POST | `_ALLOWED_POST_ROUTES` y, si el cuerpo pasa de 512 bytes, `_POST_LIMITS` |
| Un destino de red de un proveedor | `_PROVIDER_ENDPOINTS` en `provider_http.py` (lista cerrada, sin redirecciones) y la sección Red |
| Un archivo en `chostoken/*.py`, `web/js/` o `web/css/` | Nada: `distribuir.py` los descubre. Un `.html` dentro de `web/` hay que añadirlo a `panel_files()` |
| Una prueba, un documento o un script | `PROJECT_FILES` en `distribuir.py`. Si borras o renombras uno de esa lista, quítalo: el empaquetado falla si falta |
| Un módulo nuevo de la biblioteca estándar | Quítalo de `STDLIB_EXCLUDE` / `EXT_EXCLUDE` en `distribuir.py` si está: las apps llevan un Python recortado |
| Un mensaje entre panel y lanzador | `macos/AIUsageBar.swift` y `windows/ChosToken.cs`. `instalar-actualizacion` no puede cambiar entre versiones |

## Mapa

```
ai_usage.py              VERSION (única fuente), punto de entrada y fachada compatible
chostoken/
  cli.py                 argumentos, arranque y cierre ordenado
  runtime.py             un motor por carpeta, ventana en modo app y apagado por inactividad
  server.py              collect(), refresh(), SNAPSHOT y rutas HTTP
  snapshots.py           Document y Block: la publicación inmutable; texto de la barra
  static_assets.py       /web/* con contención, ETag, ?v=<revisión> e importmap
  summary.py             usage_summary(): totales, modelos, costes, huella y proyectos
  profile.py             agregado de Perfil, gamas de modelos, .perfil.json y exportación PNG
  state.py               estado en disco, nombres, tarjetas, historial de cuotas y perfiles secundarios
  prefs.py, aliases.py, quota.py    lógica pura que usa state.py (validación, nombres, previsión)
  profiles_cli.py        detección de las CLI y apertura de terminal
  pricing.py, impact.py  tarifas y cambio; Wh y mL
  notifications.py       avisos de cuota baja, de reinicio y de cuota que se va a perder, y su historial
  obs.py                 overlay de OBS: enlaces con alcance y proyección mínima
  exports.py             CSV/JSON, copia de seguridad, Stream Deck e inicio con el sistema
  updater.py             releases de GitHub: consulta, descarga y verificación
  utils.py               rutas, FileCache, privacidad, fechas; re-exporta los dos siguientes
  fs_scan.py             inventario de archivos sin seguir enlaces
  provider_http.py       TLS compartido, OAuth y detección de CLI abiertas
  parsed_store.py        caché SQLite incremental
  providers/             claude.py, claude_auth.py, codex.py, antigravity.py, gemini.py
dashboard.html           esqueleto del panel y diálogos
web/css/                 tokens.css (temas), base.css, profile.css
web/js/                  app.js (carga y navegación), state.js, api.js, i18n.js, presentation.js, feedback.js,
                         tiles.js, charts.js, projects.js, accounts.js, prefs.js, updater.js,
                         day-detail.js (detalle de un día y barras diarias), alerts.js (historial de avisos),
                         mini.js (vista rápida de la barra de menús),
                         profile.js (fachada) con profile-*.js y plan-fit.js
web/obs/                 index.html (configurador), source.html (fuente de OBS), overlay.js y strings.js
macos/AIUsageBar.swift   barra de menús, popover, ventana y notificaciones
windows/ChosToken.cs     ventana WinForms con WebView2 y bandeja; instalador.iss (Inno Setup)
distribuir.py            empaquetado y verificación de los SDK por SHA-256
tests/                   perf_motor.py y e2e/; las pruebas offline son los test_*.py de la raíz
```

**Fachada.** `import ai_usage as app` reenvía cada nombre a su módulo propietario (`_OWNERS`, según el orden de
`MODULES`), también al asignar: `app.X = …` y los `patch` de las pruebas cambian el módulo real. Un módulo que haya
hecho `from … import X` conserva su copia; por eso `provider_http.py` accede a `utils` con `_utils()`.

## Cómo circulan los datos

1. `collect()` lee los registros y consulta los límites en paralelo, bajo `utils._lock`, y devuelve el JSON completo.
2. `refresh()` evalúa avisos, crea un `Document`, prepara la vista compacta y la de OBS y lo publica todo en `SNAPSHOT`.
3. Las rutas responden con lo publicado y, si tiene más de 45 s, lanzan `refresh_in_background()`.

Reglas que no se ven a simple vista:

- Un bloque publicado no se modifica nunca. Las ventanas de cuota se copian en `collect()` porque `forecast_windows()` las
  cambia y otro hilo puede estar codificándolas.
- Nada de E/S con `_refresh_lock` tomado. `_overlay_changed` es una condición sobre ese mismo bloqueo.
- Un cambio de preferencias o tarjetas se aplica a lo publicado (`_apply_pref_to_snapshot`, `_apply_meta_to_snapshot`) y
  se anota en `pref_edits` / `meta_edits` por si una lectura en curso empezó antes. Si hay que releer, usa
  `refresh_again()`, que repite la lectura al terminar la actual; `refresh_in_background()` se quedaría con ella.
- `update_meta()` sube `metaRevision`. El panel devuelve `X-ChosToken-Since` y recibe 204 si no hay nada nuevo.
- En la primera lectura no se espera a los límites más de `FIRST_LIMITS_WAIT` (0,8 s), o `FIRST_LIMITS_WAIT_SAVED`
  (0,05 s) si ya hay tarjetas guardadas. Lo que falta sale con su última lectura buena («Actualizando…») y se republica
  al llegar. Mientras tanto los avisos solo fijan la línea base (`settling`). `--json` espera a todo.

## Fuentes

| Fuente | Tokens | Límites |
| --- | --- | --- |
| Claude Code | `~/.claude*/projects/**/*.jsonl` → `parse_claude_session` | API `oauth/usage` → `claude_limits`. Token del Llavero o de `.credentials.json`; `keychain_profile` empareja cada entrada con su perfil (8 primeros hex del SHA-256 de la carpeta) |
| Cuenta de cada sesión de Claude | app de escritorio: `claude-code-sessions/<cuenta>/…json` → `desktop_sessions`; si no, la cuenta abierta en ese momento → `account_timeline` | — |
| Codex | `~/.codex*/sessions/**/*.jsonl` → `parse_codex_session` (cuenta: `creator_account_id`) | `wham/usage` → `codex_live_limits`; si falla, el último `rate_limits` de los registros |
| Antigravity | `~/.gemini/antigravity*/conversations/*.db` (SQLite con protobuf) → `parse_antigravity_db`. Solo modelos de Google confirmados (`google_model`) | `agy usage --json` → `antigravity_limits` |
| Gemini CLI | `~/.gemini/tmp/*/chats/session-*.json(l)` → `parse_gemini_session` | `retrieveUserQuota` → `gemini_cli_limits` |
| App de Gemini (macOS) | no guarda tokens | creaciones: registros y `Cache.db` de `com.google.GeminiMacOS` → `gemini_app_data`; se acumulan en el estado |

`parse_claude_file` / `parse_claude_activity`, y sus equivalentes en Codex y Gemini, son vistas del mismo lector de
sesión: tokens por un lado y actividad por otro. La actividad deduplicada queda en `utils._activity`.

### Añadir una herramienta

1. `chostoken/providers/<proveedor>.py` con un `parse_x(path)` envuelto en `FileCache` y con inventario por `fs_scan`.
2. Convierte a registros con `cost_of()` e `impact_of()`; añade la fuente a `collect()` (`sources`, `parts`, avisos de
   lectura) y a `_profile_memo`, `PROFILE_MEASURES` y `service_of()` en `profile.py`.
3. Si tiene límites, devuelve tarjetas con `tile_key()` y lánzalas con `_limits_job()`.
4. Color y marca en `web/js/state.js`, textos en `web/js/i18n.js`, módulo en `MODULES` si debe verse en la fachada.
5. Pruebas con datos ficticios y documentación: `LEEME.md`, `README.md`, `README.en.md` y la tabla de arriba.

## Formatos

**Registro de uso:** `(día "YYYY-MM-DD", familia "anthropic|openai|gemini", herramienta, modelo, tokens, carpeta,
coste USD | None, huella | None, actividad?)`

- Desglose para `cost_of()`: `(entrada sin caché, salida, caché leída, escritura de 5 min, escritura de 1 h opcional)`.
- Huella: `(Wh, agua directa mL, agua total mL)`. Si falta, se estima con `impact_of()`.
- Actividad (`activity_meta()`): `(instante epoch | None, sesión anónima, desglose de 4 | None, ¿subagente?)`.

**Tarjeta de límites** (`providers`): `{name, key?, status: ok|error|paused, windows: [{label, windowSeconds,
usedPercent, resetsAt, forecast?, surplusPercent?, slotLabel?}], plan?, error?, note?, cachedAt?, offline?, stale?,
layout?, open?}`. `open` (`{provider, alias}`, alias vacío = cuenta principal) solo va en tarjetas con un fallo: es lo que
abre su botón «Abrir terminal». El panel destaca la ventana con menos margen (`tightestWindow`), la misma que la barra. `key` es
estable y anónima (`tile_key()`); por ella van ocultas, fijadas, orden y alias. `forecast` es
`{ratePerHour, exhaustsAt | leftAtReset}` y solo existe en ventanas en vivo.

**Periodos.** `spend.days`, `cost.byDay` e `impact.byDay` llevan todo el historial y el panel recorta. `models`, `tools`
y `projects` son de 30 días (`DAYS`, hoy incluido); `projectsIndex` abarca todo el historial. Sus `sessions` van por periodo
(`{"all", "90"?, "30"?, "7"?}`, cada uno contando solo lo de dentro; si falta uno, vale el siguiente más amplio) y `byDayMcp`
sale de los eventos de actividad, que en las llamadas a MCP llevan la carpeta. `daySessions` da por día el número de
sesiones y las de más tokens, con la posición de su proyecto en `projectsIndex`.

**Costes.** `add_cost()` y `finalize_cost()` llevan la cobertura (`pricedTokens`, `unpricedTokens`) para no confundir
cero con desconocido. Los importes van en USD y el panel los convierte con `cost.rates`.

### Perfil

`profile` lleva `streams` (una por herramienta y cuenta, p. ej. «Claude · Trabajo»), `modelTiers`, `plans`,
`quotaPeaks` y `quotaResets`. Cada stream:

- `days`: `[tokens, mensajes, coste USD, tokens sin precio, Wh, agua directa, agua total, entrada, salida, caché leída,
  caché escrita, tokens sin desglose, ahorro de caché USD, caché leída sin precio]`.
- `models`: por día, `[tokens, entrada, salida, caché leída, caché escrita, coste USD, tokens sin precio]`.
- `projects`: por día, `[tokens, coste USD, tokens sin precio]`.
- `sessions`: `[día, inicio, segundos activos, segundos totales, tokens, mensajes, modelo principal, ¿subagente?]` y, si
  dura varios días, el desglose diario.
- `hours` y `hourTokens` (hora local), `agents` (tramos de 5 min; Antigravity no cuenta porque hereda horas), `acts`
  (prompts, herramientas, MCP, archivos, compactaciones y límites) y `measures` (qué mide cada herramienta).

El tiempo activo descarta pausas de más de `ACTIVE_GAP_SECONDS`. `profile_part()` calcula cada fuente por separado y
`merge_profile_parts()` las une; debe dar lo mismo que `profile_summary()`, que usan las pruebas. El resto (ROI, rachas,
récords, «¿Te compensa tu plan?») lo calcula el panel. Nombre, alias, foto y precio de los planes están en
`DATA/.perfil.json`; al renombrar una cuenta, `rename_plans()` mueve su plan.

## API local

La clave de la instancia va en `X-ChosToken`. El panel la recibe en el fragmento de la URL y la retira; los lanzadores
reciben la dirección por una tubería privada (`--parent-stdin`).

| Ruta | Uso |
| --- | --- |
| `GET /api/usage` | JSON completo. `?view=panel` va sin `profile` y con `profileRevision`; `?refresh=1` fuerza la lectura y `?wait=1` la espera hasta 3 s |
| `GET /api/usage?compact=1` | Para los lanzadores: `bar`, `barDisplay`, `barText`, `todayTokens`, `todayCostUsd`, `currency`, `refreshInterval`, `batterySaver`, `notifyEnabled`, `notifyLowPercent`, `lang`, `alerts`. `?bar=1` conserva el array antiguo |
| `GET /api/usage-profile` | Detalle del perfil de la última publicación; nunca provoca otra lectura |
| `GET/POST /api/prefs`, `/api/aliases`, `/api/perfil`, `/api/autostart`, `/api/backup`, `/api/actualizacion` | Leer y guardar. `/api/currency` se conserva por compatibilidad |
| `POST /api/tiles` | `hide`, `show`, `show_all`, `pin`, `unpin`, `reorder` |
| `POST /api/profiles` | Asistente de cuentas: `login`, `use`, `unlink`, `discard`; `open` abre la herramienta de una tarjeta con fallos. Desvincular nunca borra archivos |
| `POST /api/perfil/exportar` | Guarda el PNG en Descargas sin sobrescribir |
| `GET /api/export` | CSV o JSON (`kind=daily\|projects\|models\|all`) |
| `POST /api/overlay-obs/link` | Crea (`ensure`) o revoca (`rotate`) enlaces de OBS |
| `GET /api/ping?keep=1` | Mantiene vivo el motor; el panel visible lo manda cada minuto si el refresco es largo o manual |

Rutas con otra credencial:

- `GET /api/overlay-obs/feed` y `GET /api/streamdeck/feed`, `/api/streamdeck/icon.svg`: clave `X-ChosToken-Overlay`, de
  solo lectura y limitada a las herramientas y métricas elegidas. Stream Deck también la acepta en `?key=`.
- `POST /api/ventana`: sin clave, solo la cabecera `X-ChosToken-Ventana`, que otra web no puede enviar.

Una petición rechazada o con el cuerpo a medias cierra la conexión (`body_pending`): si no, esos bytes se leerían como la
petición siguiente. `/web/<ruta>` sirve solo las extensiones de `WEB_MIME_TYPES`, sin salir de `web/`. Con `?v=` se guarda
en caché como inmutable; sin ella, `no-store`. `versioned_html()` añade la revisión e inserta un importmap para los `.js`
que están directamente en `web/js/` y `web/obs/`.

**OBS.** La vista no contiene cuentas, proyectos ni historial. `model` es el último modelo de cada herramienta en las últimas 6 h
(`lastModels`, sin subagentes) y solo si `public_model()` lo reconoce: un nombre propio o de empresa no sale en un directo.
`limit` marca la pausa cuando están agotadas todas las cuentas visibles de la herramienta y da la hora de la primera que
vuelve; la cuenta atrás la lleva la propia fuente, sin más consultas. Una métrica nueva va al final de `METRICS`, en
`overlay.js` y en la validación de `prefs.js`: la clave de un enlace depende de su lista. El secreto y el puerto preferido están en
`DATA/.overlay-obs.json` y no salen al navegador; las claves se derivan por alcance con HMAC y rotar las invalida todas.
La espera es larga pero acotada (25 s, 8 a la vez) y no añade consultas a proveedores.

## Red y sesiones

Destinos permitidos: `api.anthropic.com`, `chatgpt.com` y `cloudcode-pa.googleapis.com` (uso y cuotas);
`platform.claude.com`, `auth.openai.com` y `oauth2.googleapis.com` (renovación); `raw.githubusercontent.com` (tarifas de
LiteLLM) y `open.er-api.com` (cambio), una vez al día; `api.github.com` y las descargas de GitHub (actualizaciones).
Usa siempre `utils.build_opener()`: comparte un único contexto TLS.

**Renovación** (`renew_claude`, `renew_codex`). Claude y OpenAI rotan el refresh: gastarlo a la vez que la CLI la deja
sin sesión. Por eso:

- solo se renueva una sesión caducada, y nunca con la CLI oficial abierta (`official_cli_running`; ante la duda, abierta);
- se relee lo guardado antes de pedir y antes de guardar: si la CLI ya renovó, manda lo suyo;
- se guarda donde lo guarda la CLI y no se toca nada más (Llavero con `security -i` por la entrada estándar,
  `.credentials.json` o `auth.json`);
- un refresh rechazado no se reintenta. Gemini se renueva solo en memoria.

## Estado y nombres

`.ai-usage-state.json` guarda las preferencias en la raíz y secciones como `tileAliases`, `emailTags`, `hiddenTiles`,
`tileOrder`, `pinnedTiles`, `lastTiles`, `quotaHistory`, `quotaDaily`, `quotaResets`, `alertHistory` y `unlinkedProfiles`. Lo que devuelve
`load_state()` comparte objetos con su caché: copia antes de modificar. Un estado o perfil ilegible se aparta como
`.danado` en vez de sobrescribirse.

- **Nombre de cuenta:** alias del panel (`tileAliases`), si no el nombre del perfil secundario, `nombres.json` o las
  4 a 6 primeras letras del correo (`email_tag`), que se fijan la primera vez con una huella SHA-256 recortada.
- **Alias:** hasta 32 caracteres; se rechazan `@`, dominios y caracteres de control.
- **`private_text()`** sustituye los correos y cambia cualquier otra `@` (modelos de Vertex, paquetes `@scope`) por «＠»:
  el JSON nunca lleva la arroba ASCII.
- **Cuotas:** `quotaHistory` son muestras recientes para la previsión; `quotaDaily`, picos por día (400 días);
  `quotaResets`, cierres de ventana. Que cambie `resetsAt` no implica un cierre: una ventana sin usar se desliza.
- **Copia de seguridad:** nunca incluye credenciales. Al importar se valida el perfil antes de tocar el estado, y picos y
  cierres se unen con los existentes.

## Panel

- `app.js` carga `/api/usage?view=panel` y pinta solo la vista activa. El perfil y su exportador se importan al abrirlo.
- `changed(función, ...entradas)` evita repintar: **toda entrada que afecte al resultado va en esa llamada**, o la vista se
  quedará vieja. Para objetos grandes usa `stableKey()`. `pfCurrent()` memoriza el cálculo del perfil.
- `hooks` evita ciclos de importación entre `app.js` y los módulos. `test_js_imports.py` comprueba que cada nombre
  importado existe.
- Escapa con `esc()` todo dato que entre en `innerHTML`. Las notas de una release se pintan con nodos y `textContent`.
- Los textos usan `t(clave, params)` y `data-i18n*`; el idioma cambia sin recargar, así que no guardes textos traducidos.
  Fechas, horas y semanas pasan por los formateadores de `i18n.js`, que respetan las preferencias.
- Tamaños de letra y radios salen de `tokens.css` (`--fs-*`, `--radius*`): siete tamaños más el de las cifras grandes, y
  cuatro radios. `test_panel_mejoras.py` rechaza valores sueltos. Los interruptores usan `.prefs-toggle` o `.today-filter`.
- Vocabulario: «valor de API»; Claude, Codex y Gemini (no el nombre de la empresa); «cuenta» para las de la terminal y
  «perfil» solo para Mi perfil; «equipo»; «avisos».
- Tema, idioma y algunas preferencias se copian en `localStorage` para arrancar sin parpadeo; manda lo guardado en el motor.

## Avisos

`NotificationEngine` solo mira tarjetas en vivo y visibles. La primera pasada fija la línea base. Avisa al bajar de
`notifyLowPercent` y, con `notifyReset`, cuando una ventana que estaba baja vuelve a tener al menos el 90 % libre.
Con `notifySurplus` avisa de la cuota larga que se va a perder (`surplus_percent()`: último séptimo de la ventana, tres días
como mucho, y al menos un 20 % libre a este ritmo), una vez por ventana aunque se reinicie la app. Deduplica por ventana y
reinicio con margen, guarda los 20 últimos y respeta las horas de silencio. `alertHistory` conserva los 50 últimos de 30 días
para el panel. Los lanzadores
recuerdan los `id` ya mostrados: dos avisos distintos nunca pueden compartirlo.

## Lanzadores nativos

- Arrancan el motor con `--no-open --parent-stdin --port 0`, consultan `?compact=1` y lo apagan al cerrar la entrada estándar.
- Mensajes del panel. Mac: `instalar-actualizacion`, `arrastrar-ventana`, `doble-clic-barra`, `autostart:get|on|off`,
  `vista-rapida:ampliar` y `vista-rapida:alto:<px>` (estos dos, solo desde el popover).
  Windows: `instalar-actualizacion`, `ventana:lista|minimizar|maximizar|cerrar`. Solo se aceptan del origen del motor.
- Mac: el icono abre la vista rápida (`?embed=1&rapida=1`), que pide su altura y con «Ampliar» pasa al panel entero. El color
  del porcentaje sigue `notifyLowPercent`, como las tarjetas.
- Mac: `UNUserNotificationCenter` solo existe dentro de un `.app`; las descargas `blob:` van por `WKDownloadDelegate` a
  Descargas sin sobrescribir; el inicio automático usa `SMAppService`. Mínimo, macOS 12.
- Windows: ningún subproceso puede enseñar una consola (`hidden_subprocess_kwargs()`), y el sistema se detecta con
  `sys.platform`, nunca con `platform.system()`, que puede lanzar `cmd /c ver`. Lo vigila `test_windows_console_startup.py`.
- El asistente de cuentas sí abre una terminal a propósito, solo para `PROFILE_TYPES` (y `agy` desde su tarjeta) y con nombres validados.

**Un motor por carpeta de datos.** `.motor.lock` es el bloqueo y `.motor.json` guarda solo el puerto. Un segundo arranque pide
al primero que abra su ventana; con `--no-open` o `--parent-stdin` sale con código 1. Sin consultas se apaga a los 3 min
con ventana propia y a los 30 min en un navegador normal.

## Actualizaciones

El motor descarga y comprueba; **solo el lanzador instala**, y siempre tras una acción del usuario.

- Una versión nueva se anuncia con una franja (`#updateStrip`), nunca con un diálogo sobre las cuotas.
- `auto` consulta GitHub como mucho cada 6 h; `buscar`, al momento; `descargar` prepara la versión.
- `release_info()` solo acepta archivos de `UPDATE_REPO` con `digest` SHA-256: `-macOS.zip` y `-Windows-Setup.exe`.
  `is_newer_release()` compara la etiqueta `v<versión>-<commit>` con `build-info.json`.
- Se prepara en `actualizacion.nueva/` y solo sustituye a `actualizacion/` si termina bien.
- Mac: se extrae solo la app y se comprueban versión, identificador y `codesign`. `installUpdate()` repite la
  comprobación, espera al cierre y restaura la app anterior si falla.
- Windows: se deja `ChosToken-Setup.exe`; `InstallUpdate()` comprueba su SHA-256 contra `listo.json` justo antes de
  abrirlo. No aceptes la antigua carpeta `actualizacion/ChosToken`: no tenía ninguna comprobación.

## Rendimiento

- `FileCache` relee un archivo solo si cambian su fecha o su tamaño; los `.jsonl` que crecen se retoman donde quedaron
  (`resume_log`). Las líneas de conversación nunca van a la caché.
- Los lectores descartan líneas mirando los bytes, antes de descodificar (`tool_use_block`, `tool_result_line`): es
  lo que más pesa en una lectura en frío. Si los cambias, mide antes y después.
- `LastResult` memoriza por fuente mientras no cambien sus registros, el día, la zona ni las tarifas.
- `.cache/parsed.pickle` es hoy una base SQLite (conserva el nombre) con tope de 96 MiB. Es prescindible.
- Un inventario incompleto (carpeta sin permiso, disco desconectado) no equivale a archivos borrados: se conserva lo
  conocido y se añade un `dataWarnings`.

## Empaquetar y publicar

- `python3 distribuir.py mac|windows|todo`. En Windows solo `windows`; `todo` necesita macOS. Con Inno Setup 6.5.2 o
  posterior (`CHOSTOKEN_ISCC` o su carpeta) crea también el instalador. No cambies su `AppId`.
- Los SDK se descargan solo al empaquetar y se comprueba su SHA-256; `CHOSTOKEN_SDK` guarda esas descargas.
- La versión sale solo de `VERSION` en `ai_usage.py`. No la escribas en C#, Swift ni el instalador.
- Los ZIP salen de listas explícitas, nunca de la carpeta de trabajo. No añadas datos locales, `nombres.json`, SDK ni `dist/`.
- Release: commit limpio y etiqueta `v<VERSION>-<commit>`. Al publicarla, `.github/workflows/release.yml` compila y sube
  los tres archivos. Notas según `.github/plantilla-notas.md`.

## Archivos generados (no editar ni subir)

`.cache/`, `.window-profile/`, `.ai-usage-state.json`, `.ai-usage-state.lock`, `.perfil.json`, sus copias `.danado`,
`.overlay-obs.json`, `.motor.lock`, `.motor.json`, `conectar-*.command`, `actualizacion/`,
`actualizacion.nueva/`, `dist/`, `__pycache__/` y `ChosToken.app`. Las apps instaladas guardan los datos en `CHOSTOKEN_DATA`.
`nombres.json` es personal: tampoco se sube.
