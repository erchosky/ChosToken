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
   de la instancia en `/api/*` (excepciones en [API local](chostoken/AGENTS.md#api-local)). Las peticiones salientes son las de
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
| El precio o el nombre de un plan | `PF_PLANS` en `profile-constants.js`, `PLAN_LADDERS` en `plan-fit.js` y, en Codex, `CODEX_PLANS` en `codex.py` |
| Una moneda | `SUPPORTED_CURRENCIES` y `DEFAULT_FX_RATES` en `pricing.py` y en `web/js/state.js`, `PREFS`, `CURRENCY_SYMBOLS` en `snapshots.py`, el selector del panel y el overlay |
| Una ruta POST | `_ALLOWED_POST_ROUTES` y, si el cuerpo pasa de 512 bytes, `_POST_LIMITS` |
| Un destino de red de un proveedor | `_PROVIDER_ENDPOINTS` en `provider_http.py` (lista cerrada, sin redirecciones) y la sección Red |
| Un archivo en `chostoken/*.py`, `web/js/` o `web/css/` | Nada: `distribuir.py` los descubre. Un `.html` dentro de `web/` hay que añadirlo a `panel_files()` |
| Una prueba, un documento o un script | `PROJECT_FILES` en `distribuir.py`. Si borras o renombras uno de esa lista, quítalo: el empaquetado falla si falta |
| Un módulo nuevo de la biblioteca estándar | Quítalo de `STDLIB_EXCLUDE` / `EXT_EXCLUDE` en `distribuir.py` si está: las apps llevan un Python recortado |
| Un mensaje entre panel y lanzador | `macos/AIUsageBar.swift` y `windows/ChosToken.cs`. `instalar-actualizacion` no puede cambiar entre versiones |

## Mapa

**Lee antes de tocar nada en cada carpeta** (algunas herramientas no lo cargan solas):

- `chostoken/`: [chostoken/AGENTS.md](chostoken/AGENTS.md), con las fuentes, los formatos, el perfil y la API local.
- `web/` y `dashboard.html`: [web/AGENTS.md](web/AGENTS.md), con las reglas del panel.

Casi todos los módulos dicen en su primera línea qué hacen. `utils.py` re-exporta `fs_scan.py` y `provider_http.py`.

**Fachada.** `import ai_usage as app` reenvía cada nombre a su módulo propietario (`_OWNERS`, según el orden de
`MODULES`), también al asignar: `app.X = …` y los `patch` de las pruebas cambian el módulo real. Un módulo que haya
hecho `from … import X` conserva su copia; por eso `provider_http.py` accede a `utils` con `_utils()`.

## Cómo circulan los datos

1. `collect()` lee los registros y consulta los límites en paralelo, bajo `utils._lock`, y devuelve el JSON completo.
2. `refresh()` evalúa avisos, crea un `Document`, prepara la vista compacta y la de OBS y lo publica todo en `SNAPSHOT`.
3. Las rutas responden con lo publicado y, si tiene más de 45 s (25 con el refresco en 30 s, `snapshot_max_age()`), lanzan
   `refresh_in_background()`.

Reglas que no se ven a simple vista:

- Un bloque publicado no se modifica nunca. Las ventanas de cuota se copian en `collect()` porque `forecast_windows()` las
  cambia y otro hilo puede estar codificándolas.
- `utils._lock` se retiene mientras contestan los proveedores: una ruta que solo abre una terminal no debe pedirlo.
- Nada de E/S con `_refresh_lock` tomado. `_overlay_changed` es una condición sobre ese mismo bloqueo.
- Un cambio de preferencias o tarjetas se aplica a lo publicado (`_apply_pref_to_snapshot`, `_apply_meta_to_snapshot`) y
  se anota en `pref_edits` / `meta_edits` por si una lectura en curso empezó antes. Si hay que releer, usa
  `refresh_again()`, que repite la lectura al terminar la actual; `refresh_in_background()` se quedaría con ella.
- `update_meta()` sube `metaRevision`. El panel devuelve `X-ChosToken-Since` y recibe 204 si no hay nada nuevo.
- En la primera lectura no se espera a los límites más de `FIRST_LIMITS_WAIT` (0,8 s), o `FIRST_LIMITS_WAIT_SAVED`
  (0,05 s) si ya hay tarjetas guardadas. Lo que falta sale con su última lectura buena («Actualizando…») y se republica
  al llegar. Mientras tanto los avisos solo fijan la línea base (`settling`). `--json` espera a todo.

## Historial propio

Claude Code borra las conversaciones de más de 30 días. `.historial.db` (al lado del estado) guarda un resumen por tramos de
5 minutos, nunca textos ni rutas de archivos editados. Una respuesta puede estar en dos registros, así que los datos van en
grupos según qué registros los contienen: `save()` rehace los de registros vivos y no toca los demás, y `absent()` solo
devuelve los grupos sin ningún registro vivo. No lo cambies por «guardar por archivo»: contaría dos veces. Se guarda cada
10 minutos y al salir, fuera de la lectura; la primera vez, al minuto de arrancar, para no competir con el primer pintado. Sus filas llevan cuántos mensajes resumen (`activity_meta(..., messages)`).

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
`tileOrder`, `pinnedTiles`, `lastTiles`, `quotaHistory`, `quotaDaily`, `quotaResets`, `alertHistory`, `accountNames`, `streamNames`, `sessionMoves` y `unlinkedProfiles`. Lo que devuelve
`load_state()` comparte objetos con su caché: copia antes de modificar. Un estado o perfil ilegible se aparta como
`.danado` en vez de sobrescribirse.

- **Nombre de cuenta:** alias del panel (`tileAliases`), si no el nombre del perfil secundario, `nombres.json` o las
  4 a 6 primeras letras del correo (`email_tag`), que se fijan la primera vez con una huella SHA-256 recortada.
- **Cambio de cuenta en la misma carpeta:** la anterior conserva su nombre (`accountNames`) y el plan que se le puso
  (`streamNames`: el nombre de su historial, por clave anónima; `follow_streams()` mueve el plan cuando cambia). Su tarjeta
  no caduca; las de cuentas sin historial, a los 45 días.
- **Alias:** hasta 32 caracteres; se rechazan `@`, dominios y caracteres de control.
- **`private_text()`** sustituye los correos y cambia cualquier otra `@` (modelos de Vertex, paquetes `@scope`) por «＠»:
  el JSON nunca lleva la arroba ASCII.
- **Cuotas:** `quotaHistory` son muestras recientes para la previsión; `quotaDaily`, picos por día (400 días);
  `quotaResets`, cierres de ventana. Que cambie `resetsAt` no implica un cierre: una ventana sin usar se desliza.
- **Copia de seguridad:** nunca incluye credenciales. Al importar se valida el perfil antes de tocar el estado, y picos y
  cierres se unen con los existentes.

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
- Mac: con la ventana abierta la app pasa a `.regular` (icono en el Dock y barra de menús visible) y al cerrarla vuelve a
  `.accessory`. El zoom (`pageZoom`, en `UserDefaults`) es solo de la ventana; `syncWindowChrome()` lo descuenta.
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
- El motor va precompilado (`COMPILE_ENGINE`), con el hash de cada fuente: se arranca con `-B` y si no se recompilaría siempre.
- La versión sale solo de `VERSION` en `ai_usage.py`. No la escribas en C#, Swift ni el instalador.
- Los ZIP salen de listas explícitas, nunca de la carpeta de trabajo. No añadas datos locales, `nombres.json`, SDK ni `dist/`.
- Release: commit limpio y etiqueta `v<VERSION>-<commit>`. Al publicarla, `.github/workflows/release.yml` compila y sube
  los tres archivos. Notas según `.github/plantilla-notas.md`.

## Archivos generados (no editar ni subir)

`.cache/`, `.window-profile/`, `.ai-usage-state.json`, `.ai-usage-state.lock`, `.perfil.json`, sus copias `.danado`,
`.overlay-obs.json`, `.historial.db`, `.motor.lock`, `.motor.json`, `conectar-*.command`, `actualizacion/`,
`actualizacion.nueva/`, `dist/`, `__pycache__/` y `ChosToken.app`. Las apps instaladas guardan los datos en `CHOSTOKEN_DATA`.
`nombres.json` es personal: tampoco se sube.
