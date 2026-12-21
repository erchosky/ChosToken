# ChosToken 1.6

Monitor local de cuotas de IA, tokens y valor estimado de API. Descomprime el ZIP antes de abrir la aplicación. Los paquetes de escritorio incluyen Python. El código editable está en Proyecto.

## macOS

1. Mueve macOS/ChosToken.app a Aplicaciones y ábrela. Compatible con Apple Silicon e Intel a partir de macOS 12. Para el asistente de cuentas se recomienda 12.3 o posterior.
2. Pulsa el emblema CT de la barra de menús para ver tus cuotas y sus reinicios en una ventanita. **Ampliar** abre ahí mismo el panel entero. El porcentaje junto al icono indica la cuota disponible más baja entre las lecturas actuales y cambia de color según el umbral de aviso que elijas en Preferencias. Pasa el puntero por encima para consultar el detalle. Cuando los avisos proactivos están activos, macOS muestra una notificación nativa si una cuota baja del umbral elegido o se reinicia; al pulsarla se abre el panel.
3. Con clic derecho: Abrir en ventana, Actualizar ahora, Abrir carpeta de datos, Abrir al iniciar sesión (macOS 13 o posterior) y Salir de ChosToken. En la ventana funcionan ⌘R para actualizar y ⌘W para cerrarla.

La aplicación tiene firma local y carece de notarización de Apple. macOS puede pedir autorización o impedir la apertura según la configuración del equipo.

## Windows

1. Descarga `ChosToken-<versión>-Windows-Setup.exe` y ábrelo. Se instala en Archivos de programa (puedes elegir otra carpeta), pide permiso de administrador y crea el acceso en el menú Inicio y, si lo marcas, en el escritorio. Requiere Windows 10 u 11 x64 con .NET Framework 4.8 y, para el panel integrado, Microsoft Edge WebView2 Runtime: el instalador comprueba ambos. Se desinstala desde «Agregar o quitar programas» y conserva tus datos.
2. Cerrar la ventana la oculta en el área de notificación. Pulsa el icono para volver al panel. Con clic derecho: Abrir ChosToken, Actualizar ahora, Abrir carpeta de datos, Iniciar con Windows (arranca oculto en el área de notificación) y Salir de ChosToken. Cuando los avisos proactivos están activos, el icono muestra notificaciones nativas si una cuota baja del umbral elegido o se reinicia; al pulsarlas se abre la ventana.
3. El motor se ejecuta en segundo plano con `pythonw.exe` (sin ventanas de consola) y registra avisos en `%LOCALAPPDATA%\ChosToken\motor.log`. Si WebView2 no está disponible, se intenta abrir el panel en el navegador predeterminado.

El instalador está compilado para x64 y todavía carece de firma comercial: Windows puede mostrar el aviso de SmartScreen («Más información» → «Ejecutar de todas formas») y el permiso de administrador dirá «Editor desconocido». El ZIP completo sigue incluyendo la carpeta Windows portátil para quien prefiera no instalar.

## Actualizar

Al final del panel, junto a **Buscar actualizaciones**, hay un LED: verde si tienes la última versión y rojo (con el texto «Hay una actualización») si hay una nueva. ChosToken consulta la última release publicada en GitHub (github.com/erchosky/ChosToken) al abrir el panel, como mucho cada 6 horas, y cuando pulsas **Buscar actualizaciones**. Si detecta una versión más reciente, muestra una franja sobre el contenido: **Ver novedades** abre los detalles y la aspa la cierra hasta la siguiente versión.

Para actualizar, elige la descarga en esa ventana. ChosToken baja solo el archivo de tu sistema y lo compara con el SHA-256 que publica GitHub. Si no coincide, no se instala nada. Cuando esté listo, pulsa **Reiniciar e instalar**: ChosToken se cerrará unos segundos, instalará la versión nueva y volverá a abrirse. Tus datos no se tocan, porque están en otra carpeta. Si la instalación falla, se mantiene la versión anterior.

- En Mac, la app debe estar en una carpeta en la que puedas escribir (por ejemplo, Aplicaciones) y abierta desde allí, no desde Descargas.
- En Windows se descarga el instalador nuevo. Al pulsar **Reiniciar e instalar**, Windows pide permiso de administrador; el instalador cierra ChosToken, lo actualiza y lo vuelve a abrir. Si el panel se abre en el navegador, instala desde el menú del icono: **Instalar actualización**. Las copias portátiles de la 1.1 (carpeta del ZIP) no encuentran actualización automática: descarga el instalador desde GitHub.
- Desde el proyecto solo se avisa de la versión nueva: actualízalo con git pull.

## Añadir perfiles secundarios

ChosToken detecta sesiones existentes en el equipo. Para añadir otra cuenta necesitas tener instalada la herramienta oficial correspondiente y poder ejecutarla en una terminal.

1. Abre Cuentas y pulsa Añadir cuenta. Elige Claude Code, Codex o Gemini CLI.
2. Escribe un alias breve como trabajo. Utiliza letras de la a a la z, números, guiones o guiones bajos. No escribas direcciones de correo, contraseñas ni claves.
3. Pulsa Abrir terminal. Completa el acceso en la herramienta oficial con la cuenta secundaria. Para Gemini elige el acceso con Google. Si prefieres ejecutar el comando tú mismo, despliega la configuración manual. En Windows abre una ventana nueva de PowerShell para cada perfil.
4. Vuelve al panel y pulsa Comprobar. Un perfil detectado confirma que hay configuración local. La cuota depende del plan y de que la sesión esté vigente. En Cuentas puedes seleccionar el alias y pulsar Abrir perfil para usar esa cuenta.

El número grande de cada tarjeta es el de la ventana con menos margen, la que antes te puede frenar. La tarjeta también avisa de tu ritmo: «a este ritmo se agota en ~1 h 40 m» o «llegarás al reinicio con ~30 % libre». Necesita unos minutos de uso con ChosToken abierto. Si vas a perder cuota semanal o mensual, lo dice: «te sobra un 40 % y se reinicia en 10 h». El gráfico de consumo permite ver 7, 30 o 90 días o todo el historial, y compara con el periodo anterior. Pulsa un día para ver sus proyectos, modelos y sesiones. Puedes vincular varias cuentas de cada herramienta, por ejemplo dos cuentas de Claude Pro y dos de ChatGPT para Codex: cada una sale con sus cuotas y sus tokens por separado. Cada alias utiliza un directorio diferente en la carpeta personal. Las ubicaciones son .claude-trabajo, .codex-trabajo y .chostoken-trabajo/.gemini. Repetir la misma cuenta en dos carpetas no duplica su cuota. La identificación por cuenta de Claude depende de los registros de escritorio, de su carpeta dedicada o de qué cuenta estaba abierta en cada momento: si cierras sesión y entras con otra cuenta en la misma carpeta, ChosToken reparte los tokens desde que detecta el cambio. Lo anterior a la primera vez que abriste ChosToken se asigna a la primera cuenta que vio.

Las cuentas vinculadas se mantienen sincronizadas aunque no las uses: si la sesión de Claude Code o Codex de una cuenta caduca, ChosToken la renueva y la guarda en el mismo sitio que la herramienta oficial (Llavero o su archivo), sin copiarla a ningún otro lugar. Si la renovación es rechazada, vuelve a iniciar sesión en la herramienta oficial. La compatibilidad con los formatos de inicio de sesión depende de las versiones de las herramientas. Antigravity y la app de Gemini del Mac se detectan automáticamente y no tienen asistente de perfiles. De Antigravity solo se cuentan los modelos de Google: lo que hagas allí con Claude o GPT no aparece. Codex debe guardar la sesión en su archivo, que es lo predeterminado; si configuras cli_auth_credentials_store para usar el Llavero, ChosToken no podrá leer sus cuotas en vivo.

**Desvincular** deja de mostrar y consultar el perfil en ChosToken. **Descartar** hace lo mismo con un perfil pendiente. Ninguna de las dos acciones borra su carpeta, credenciales, configuraciones o historiales. Para volver a vincularlo, elige la misma herramienta y el mismo alias. En macOS, si desvinculas un perfil Claude, ChosToken no consulta entradas secundarias del Llavero cuyo perfil no puede verificar; las cuotas asociadas pueden dejar de mostrarse hasta que lo vuelvas a vincular.

## Atajos y primeras lecturas

Pulsa **?** en la cabecera para abrir la guía rápida. Con el foco fuera de los campos, **Alt + 1–4** cambia de sección y **/** abre el buscador de proyectos. Usa **Ctrl + ,** en Windows y Linux o **⌘ + ,** en Mac para ir a Preferencias. **Esc** cierra el diálogo activo o vacía la búsqueda de proyectos.

Una **lectura anterior** conserva la última cuota conocida. Si aparece **No disponible**, revisa el aviso de la tarjeta y la sesión en tu herramienta. Cuando el motor local vuelve a responder, **Reintentar** recupera los datos. Los sufijos k, M, G, T y P representan potencias sucesivas de mil. La tabla diaria conserva las cantidades exactas.

## Leer el panel

- Resumen muestra el porcentaje restante y la hora del siguiente reinicio. El anillo exterior corresponde a la primera fila. El interior corresponde a la segunda. La marca roja indica el ritmo uniforme. Las copias antiguas se identifican con su antigüedad y se excluyen del mínimo de la barra.
- Pulsa el ojo tachado de una tarjeta para ocultarla de Resumen. Dejará de contar para el porcentaje de la barra de menús o del área de notificación. **Deshacer**, en el propio aviso, o el botón Ocultas la vuelven a mostrar. Con el lápiz le cambias el nombre.
- Si una tarjeta no puede leer su cuota, sale más pequeña y con un botón: **Abrir terminal** para iniciar sesión en su herramienta o **Reintentar**.
- La campana de la cabecera guarda los avisos de los últimos 30 días.
- El gráfico permite elegir 7, 30 o 90 días, o todo el historial. Usa los iconos junto al total para alternar entre áreas y barras apiladas. Para consultar un día, pasa el ratón, toca el gráfico o usa Tab y las flechas. Inicio y Fin saltan a los extremos y Escape cierra el detalle. La moneda se guarda localmente.
- Los límites del proveedor pueden incluir uso desde otros equipos. Los tokens, proyectos y creaciones proceden de registros de este equipo. El valor de API estima el precio de los tokens y no implica un cargo adicional en tu suscripción.
- El valor de API usa el catálogo y el cambio disponibles al consultar; una estimación parcial excluye tokens sin tarifa identificable. «Sin precio» no significa gratis.
- La huella ambiental estima electricidad (Wh / kWh) y agua (mL / L) con factores supuestos de entrada, salida, caché y centro de datos. No mide consumos reales del equipo ni del proveedor. El agua total incluye refrigeración y generación eléctrica; el modo directo solo estima refrigeración en el centro de datos. La media por millón de tokens también es estimada.
- Proyectos muestra las 12 carpetas con más consumo del periodo que elijas y **Ver todos** enseña el resto. Pulsa una para ver su consumo diario, modelos, servidores MCP y sesiones más largas de ese periodo. Puedes combinar palabras del nombre, herramienta o modelo sin distinguir tildes, limitar la lista a proyectos con actividad hoy, ordenar por uso o valor y filtrar por Claude, Codex o Antigravity. Los proyectos usados con varias herramientas aparecen en cada filtro correspondiente y conservan sus totales. **Limpiar filtros** restablece la búsqueda y la herramienta sin cambiar el orden.
- Cuentas desglosa el historial de Claude Code y Codex. Puedes consultar Gemini CLI en Resumen y filtrar el consumo de Gemini CLI y Antigravity en Mi perfil. Gemini para macOS permite contar imágenes descargadas, vídeos y música identificables en sus registros locales.
- En **Mi perfil** puedes combinar herramientas, filtrar cuentas y elegir 7, 30 o 90 días, 12 meses, un año o todo el historial. Pulsa **Todos** para recuperar todas las herramientas y cuentas. Pulsa el nivel para ver tu progreso según el consumo histórico de la selección. Las tres cifras principales corresponden al periodo elegido. En ventanas estrechas, **Ver detalles** despliega el ahorro, las comparaciones y el coste del plan.
  - **Consumo** muestra el uso diario, semanal o acumulado. En la vista diaria verás barras hasta 90 días y un mapa de calor para periodos largos. Con el gráfico seleccionado, usa las flechas para consultar cada dato o Inicio y Fin para ir a los extremos. Puedes abrir la tabla por día y consultar la media, los aciertos de caché, la proporción de salida, los tokens por sesión, el desglose y el reloj de 24 horas.
  - **Actividad** reúne tus rachas, constancia, día pico y sesión más larga por tiempo activo, sin pausas de más de 30 minutos. También incluye los agentes activos en un mismo tramo de 5 minutos, subagentes, horas de trabajo en paralelo, prompts, llamadas a herramientas, archivos modificados, compactaciones y límites alcanzados.
  - **Proyectos y herramientas** muestra los proyectos que más tokens consumen, el de mayor valor de API y las herramientas y servidores MCP más usados. Puedes ordenar los proyectos por tokens, valor de API o nombre.
  - **Modelos** desglosa el consumo por modelo y compara el valor de API por millón de tokens de salida. Pulsa una cabecera de la tabla para ordenar los modelos y vuelve a pulsarla para invertir el orden. Debajo de la tabla aparece la huella estimada de la selección.
  - El detalle de actividad depende de los registros de Claude Code, Codex y Gemini CLI. El panel indica cuándo faltan datos, como ocurre con Antigravity. No guarda el texto de los prompts ni las rutas de archivos en el perfil.
  - En **Editar perfil** puedes cambiar el nombre, alias y foto o ajustar el precio mensual de cada cuenta. El plan se detecta si la herramienta lo indica. Puedes excluir una cuenta del cálculo del rendimiento. Los cambios de foto se guardan al instante. Pulsa **Exportar imagen** para guardar tu tarjeta en PNG en Descargas.
- Si una cuenta no tiene nombre elegido, se muestra con las 4 primeras letras de su correo (por ejemplo «Ana» o «Luis»; alguna más si dos correos empiezan igual). Nunca se muestra el correo entero ni el dominio.
- Pulsa el icono de **Preferencias** (engranaje) en la cabecera del panel. Tiene seis secciones separadas (General, Sistema, Avisos, Datos, Directo y Cuentas) y cada una muestra solo lo suyo. Entre otras cosas, puedes configurar:
  - **Tema:** Sistema, Oscuro o Claro (se aplica al instante y también al exportar la imagen del perfil).
  - **Idioma:** Automático, Español o English, con cambio inmediato sin recargar el panel.
  - **Avisos:** activa o desactiva los avisos proactivos de cuota, elige el umbral de porcentaje restante (5 %, 10 %, 15 %, 20 %, 25 % o 30 %) y decide si avisar cuando una ventana se reinicia o cuando vas a perder cuota.
  - En **Overlay para OBS → Configurar**, elige herramientas, métricas y vista fija o en rotación. Pulsa **Copiar enlace para OBS** y pégalo en una fuente de navegador de OBS **en el mismo equipo**. Muestra agregados reales: tokens y valor de API de hoy, y la menor cuota disponible por ventana entre las cuentas visibles con lectura. Si falta precio o conversión a euros, no se inventa el importe. La tarjeta refleja una lectura nueva aproximadamente un segundo después de publicarla ChosToken, sin pedir lecturas adicionales a los proveedores. Si la lectura se retrasa, aparece como «Datos anteriores». **Modelo en uso** enseña el último modelo que has usado (por ejemplo «Opus 5.5»), sin revelar proyectos ni cuentas; un modelo propio o de empresa no se muestra. Con **Pausa al agotar la cuota**, la tarjeta pasa a «Límite alcanzado · Vuelve en…» con una cuenta atrás cuando se agotan todas las cuentas visibles de esa herramienta. **Ver ejemplo** la enseña en la vista previa. Si ya tenías un enlace en OBS, sigue funcionando, pero para añadirle estas dos opciones hay que copiarlo de nuevo. Cada enlace solo entrega las herramientas y métricas elegidas. Si venías de la vista previa anterior, vuelve a copiar el enlace una vez; el nuevo se conserva entre reinicios en el mismo puerto. «Regenerar enlace» invalida todos los enlaces previos. Puedes cerrar el configurador sin dejarlo consultando. Si OBS informa de que la fuente está oculta, esta también se pausa hasta volver a verse.
  - Deja ChosToken en marcha; minimizarlo funciona. Si lanzas solo el motor por terminal, deja también el panel abierto para que siga recibiendo lecturas nuevas. La URL no da acceso a cuentas ni proyectos: no la compartas. Si cambia el puerto local, copia el enlace actualizado y pégalo en OBS.
  - **Nombres de cuentas:** renombra cualquier cuenta detectada directamente desde el panel (máximo 32 caracteres, sin direcciones de correo ni `@`) o restablece su nombre original. También sigue siendo compatible el archivo `nombres.json` en la carpeta de datos (con una equivalencia como `{"trabajo":"Oficina"}`, usando fragmentos sin correo completo). Los perfiles secundarios utilizan preferentemente su alias de carpeta.

## Datos y privacidad

La aplicación usa el servidor local de este equipo en 127.0.0.1. Las aplicaciones de escritorio le asignan un puerto libre y lo cierran al salir. Cada ejecución genera una clave temporal para acceder a los datos del panel. Si lo abres manualmente, usa la dirección completa que indica el motor y mantenla privada. Si vuelves a abrir ChosToken mientras ya está en marcha, se abre la ventana del que ya funciona en lugar de arrancar otro. El panel consulta cada minuto mientras está visible. Cada proveedor conserva un intervalo mínimo de actualización. Se consultan las API de uso y perfil de Anthropic, ChatGPT y Google, la tabla de precios de LiteLLM y el cambio de open.er-api.com. Para el LED de actualizaciones se consulta la API pública de GitHub (sin cuenta ni token) al abrir el panel, como mucho una vez cada 6 horas, y también al pulsar Buscar actualizaciones. Solo al pulsar Descargar actualización se descarga el archivo de la release. Gemini CLI puede renovar el acceso en memoria; Claude Code y Codex renuevan y guardan solo las sesiones caducadas. Las herramientas oficiales gestionan sus propios inicios de sesión.

- En Mac los datos están en ~/Library/Application Support/ChosToken.
- En Windows están en %LOCALAPPDATA%\ChosToken.
- Al ejecutar el código fuente se usa su propia carpeta o la indicada en CHOSTOKEN_DATA.
- El archivo .perfil.json guarda el nombre, el alias y la foto de la sección Perfil. Nunca sale del equipo y no admite correos.
- El archivo .ai-usage-state.json contiene historial y preferencias. Antes de cambiar de equipo, cierra ChosToken y guarda una copia privada de este archivo y de nombres.json. Las cuotas guardadas caducan tras 45 días sin verse; las preferencias y los recuentos históricos se mantienen. La caché regenerable `.cache/parsed.pickle` puede conservar nombres y rutas locales, referencias de sesiones y contadores hasta que desaparecen las fuentes o se desvincula el perfil y se reescribe la caché. Aunque conserva su nombre histórico, ahora se guarda por entradas en SQLite; no hace falta convertirla a mano. No distribuyas esta caché ni copies la carpeta de datos completa sin revisarla. Los registros de uso originales pertenecen a cada herramienta; desvincular no es un borrado de datos ni de copias anteriores.

## Desarrollo y compilación

El motor (`ai_usage.py` y el paquete `chostoken/`) funciona con Python 3.9 o posterior y su biblioteca estándar. El panel (`dashboard.html` y `web/`) usa CSS y módulos ES nativos sin frameworks, sin paso de compilación ni CDN. Desde Proyecto puedes ejecutar en macOS, Windows o Linux los siguientes comandos. En Windows sustituye python3 por py -3 si lo necesitas.

    python3 -B probar_offline.py
    python3 -B -m unittest test_i18n -v
    python3 ai_usage.py --no-open

La suite usa perfiles ficticios, no empaqueta, no publica y solo permite conexiones Python a loopback. Las pruebas E2E del panel viven en `tests/e2e/run_e2e.py` (con Playwright instalado solo en CI o en un entorno virtual local aparte). Para abrir el panel manualmente, usa la dirección temporal completa que indica el programa, incluido el fragmento final. No la compartas.

Para compilar Mac y el ZIP combinado utiliza macOS con herramientas de Xcode y Swift 5.7 o posterior; para el destino Windows puedes usar macOS con SDK de .NET o Windows con un compilador C# compatible. La compilación obtiene CPython 3.14.11 desde Python.org y las referencias de .NET y WebView2 desde NuGet. No instala paquetes de pip. CHOSTOKEN_SDK permite guardar únicamente las descargas en un directorio privado: cada compilación vuelve a verificar el archivo y lo extrae en una etapa nueva.

    python3 distribuir.py mac
    python3 distribuir.py windows
    python3 distribuir.py todo

Estos comandos crean ChosToken.app, dist/Windows o ChosToken-<versión>-<huella de fuentes o revisión>-<huella del ZIP>.zip, respectivamente. El ZIP usa una lista explícita de archivos, se comprueba después de crearlo e incluye SHA256SUMS; al lado se guarda el SHA-256 del ZIP. build-info.json identifica la versión y los bytes de las fuentes, y la revisión Git cuando el árbol está limpio y puede acreditarse. Una compilación local no publica ni sustituye una descarga ya anunciada. `todo` crea además ChosToken-<versión>-macOS.zip y ChosToken-<versión>-Windows.zip.

Con Inno Setup 6.5.2 o posterior instalado (o su ISCC.exe en CHOSTOKEN_ISCC), `windows` y `todo` crean también el instalador ChosToken-<versión>-Windows-Setup.exe. Sin Inno Setup solo avisan. Para firmarlo cuando haya certificado, define CHOSTOKEN_SIGNTOOL con la orden de firma, poniendo $f en lugar del archivo (por ejemplo, `signtool sign /fd sha256 /tr http://timestamp.digicert.com /td sha256 /a $f`).

Para publicar una versión que las apps puedan instalar solas, sube VERSION en ai_usage.py si hace falta, haz commit y crea la release desde ese commit con la etiqueta `v<versión>-<7 primeros caracteres del commit>` (por ejemplo, v1.2-abc1234). Al publicarla, el flujo «Compilar la release» de GitHub Actions compila en un Mac y en un Windows de GitHub y sube los tres archivos: ChosToken-<versión>-completo.zip, ChosToken-<versión>-macOS.zip y ChosToken-<versión>-Windows-Setup.exe. Antes comprueba que la etiqueta coincide con VERSION y con el commit. La app compara su build-info.json con la etiqueta: se actualiza si sube la versión o si, con la misma versión, la release es de otro commit. Una compilación sin revisión (con cambios sin guardar) solo se actualiza cuando sube la versión.

El texto de la release es lo que la gente lee en el aviso de versión nueva. Parte de `.github/plantilla-notas.md`: frases cortas, listas con «- Etiqueta: texto» y títulos de una línea acabados en «:» («Novedades:», «Cómo actualizar:»). Así se lee bien en GitHub, con formato en el aviso de la 1.3 en adelante y también sin formato en las apps 1.1 y 1.2, que lo enseñan como texto. Evita negritas, comillas invertidas y «##»: en esas apps se ven los símbolos. La sección «Descargas:» va la última, porque el aviso de la app no la enseña.

    gh release create v1.2-abc1234 --target abc1234 --title "ChosToken 1.2" --notes "Novedades"

El logo original está en assets/original.png. Consulta AGENTS.md para conocer la arquitectura y las comprobaciones.
