# chostoken/AGENTS.md — fuentes, formatos y API del motor

Completa el [AGENTS.md](../AGENTS.md) de la raíz, cuyas reglas también valen aquí.

## Fuentes

| Fuente | Tokens | Límites |
| --- | --- | --- |
| Claude Code | `~/.claude*/projects/**/*.jsonl` → `parse_claude_session` | API `oauth/usage` → `claude_limits`. Token del Llavero o de `.credentials.json`; `keychain_profile` empareja cada entrada con su perfil (8 primeros hex del SHA-256 de la carpeta) |
| Cuenta de cada sesión de Claude | app de escritorio: `claude-code-sessions/<cuenta>/…json` → `desktop_sessions`; si no, la cuenta abierta en ese momento → `account_timeline` | — |
| Codex | `~/.codex*/sessions/**/*.jsonl` → `parse_codex_session` (cuenta: `creator_account_id`; un subagente copia la cabecera de su sesión principal detrás de la suya) | `wham/usage` → `codex_live_limits`; si falla, el último `rate_limits` de los registros |
| Antigravity | `~/.gemini/antigravity*/conversations/*.db` (SQLite con protobuf) → `parse_antigravity_db`. Solo modelos de Google confirmados (`google_model`) | `agy usage --json` → `antigravity_limits` |
| Gemini CLI | `~/.gemini/tmp/*/chats/session-*.json(l)` → `parse_gemini_session` | `retrieveUserQuota` → `gemini_cli_limits` |
| App de Gemini (macOS) | no guarda tokens | creaciones: registros y `Cache.db` de `com.google.GeminiMacOS` → `gemini_app_data`; se acumulan en el estado |

`parse_claude_file` / `parse_claude_activity`, y sus equivalentes en Codex y Gemini, son vistas del mismo lector de
sesión: tokens por un lado y actividad por otro. La actividad deduplicada queda en `utils._activity`.

**De quién es cada mensaje de Claude** (`session_spans`). La sesión dice con qué cuenta se abrió (filas `bridge-session`), pero
al cambiar de cuenta la app de escritorio la mueve entera a la carpeta de la nueva. El cambio se fecha con la primera sesión
que se abre después con la nueva, con la primera vez que ChosToken la ve movida (`sessionMoves`) o, si estaba cerrado, con lo
último que hizo la anterior. Sin esas filas mandan `desktop_sessions` y `account_timeline`, como antes.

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
usedPercent, resetsAt, forecast?, surplusPercent?, wasReset?, slotLabel?}], plan?, error?, note?, cachedAt?, offline?, stale?,
layout?, open?}`. `open` (`{provider, alias}`, alias vacío = cuenta principal) solo va en tarjetas con un fallo: es lo que
abre su botón «Abrir terminal». El panel destaca la ventana con menos margen (`tightestWindow`), la misma que la barra. `key` es
estable y anónima (`tile_key()`); por ella van ocultas, fijadas, orden y alias. `wasReset` marca la ventana de una lectura
antigua cuya hora de reinicio ya pasó (`past_reset()`): se enseña libre, no en su último porcentaje. `forecast` es
`{ratePerHour, exhaustsAt | leftAtReset}` y solo existe en ventanas en vivo.

**Periodos.** `spend.days`, `spend.tools`, `cost.byDay` e `impact.byDay` llevan todo el historial y el panel recorta. `spend.tools` es
`{herramienta o cuenta: {día: [tokens, coste USD, tokens sin precio, Wh, agua directa, agua total]}}`: con él se encienden y apagan
cuentas en el gráfico (`state.hiddenSeries`). `models`, `tools`
y `projects` son de 30 días (`DAYS`, hoy incluido); `projectsIndex` abarca todo el historial. Sus `sessions` van por periodo
(`{"all", "90"?, "30"?, "7"?, "1"?}`, cada uno contando solo lo de dentro; si falta uno, vale el siguiente más amplio) y `byDayMcp`
sale de los eventos de actividad, que en las llamadas a MCP llevan la carpeta. `daySessions` da por día el número de
sesiones y las de más tokens, con la posición de su proyecto en `projectsIndex`.

**Cuentas.** `claudeAccounts` y `codexAccounts` llevan `key` (la de su tarjeta) y `stream` (el nombre de su historial, con el que se
guarda el plan). `openers` dice qué carpeta abre cada tarjeta. `accountCards()` junta las tres cosas en la vista Cuentas.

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
`DATA/.perfil.json`; cuando una cuenta cambia de nombre, `rename_plans()` mueve su plan y sube `plansRevision`.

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
