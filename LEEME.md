# ChosToken 1.0

Monitor local de cuotas de IA, tokens y valor estimado de API. Descomprime el ZIP antes de abrir la aplicación. Los paquetes de escritorio incluyen Python. El código editable está en Proyecto.

## macOS

1. Mueve macOS/ChosToken.app a Aplicaciones y ábrela. Compatible con Apple Silicon e Intel a partir de macOS 12. Para el asistente de cuentas se recomienda 12.3 o posterior.
2. Pulsa el emblema CT de la barra de menús para ver el panel. El porcentaje junto al icono indica la cuota disponible más baja entre las lecturas actuales. Pasa el puntero por encima para consultar el detalle.
3. Con clic derecho: Abrir en ventana, Actualizar ahora, Abrir carpeta de datos, Abrir al iniciar sesión (macOS 13 o posterior) y Salir de ChosToken. En la ventana funcionan ⌘R para actualizar y ⌘W para cerrarla.

La aplicación tiene firma local y carece de notarización de Apple. macOS puede pedir autorización o impedir la apertura según la configuración del equipo.

## Windows

1. Conserva junta toda la carpeta Windows y abre ChosToken.exe. Requiere Windows 10 u 11 x64 con .NET Framework 4.8 y, para el panel integrado, Microsoft Edge WebView2 Runtime.
2. Cerrar la ventana la oculta en el área de notificación. Pulsa el icono para volver al panel. Con clic derecho: Abrir ChosToken, Actualizar ahora, Abrir carpeta de datos, Iniciar con Windows (arranca oculto en el área de notificación) y Salir de ChosToken.
3. El motor se ejecuta en segundo plano con `pythonw.exe` (sin ventanas de consola) y registra avisos en `%LOCALAPPDATA%\ChosToken\motor.log`. Si WebView2 no está disponible, se intenta abrir el panel en el navegador predeterminado.

El ejecutable está compilado para x64 y carece de firma comercial. Windows puede mostrar un aviso.

## Añadir perfiles secundarios

ChosToken detecta sesiones existentes en el ordenador. Para añadir otra cuenta necesitas tener instalada la herramienta oficial correspondiente y poder ejecutarla en una terminal.

1. Abre Cuentas y pulsa Añadir cuenta. Elige Claude Code, Codex o Gemini CLI.
2. Escribe un alias breve como trabajo. Utiliza letras de la a a la z, números, guiones o guiones bajos. No escribas direcciones de correo, contraseñas ni claves.
3. Pulsa Abrir terminal. Completa el acceso en la herramienta oficial con la cuenta secundaria. Para Gemini elige el acceso con Google. Si prefieres ejecutar el comando tú mismo, despliega la configuración manual. En Windows abre una ventana nueva de PowerShell para cada perfil.
4. Vuelve al panel y pulsa Comprobar. Un perfil detectado confirma que hay configuración local. La cuota depende del plan y de que la sesión esté vigente. En Cuentas puedes seleccionar el alias y pulsar Abrir perfil para usar esa cuenta.

Cada tarjeta avisa de tu ritmo: «a este ritmo se agota en ~1 h 40 m» o «llegarás al reinicio con ~30 % libre». Necesita unos minutos de uso con ChosToken abierto. El gráfico de consumo permite ver 7, 30 o 90 días o todo el historial, y compara con el periodo anterior. Puedes vincular varias cuentas de cada herramienta, por ejemplo dos cuentas de Claude Pro y dos de ChatGPT para Codex: cada una sale con sus cuotas y sus tokens por separado. Cada alias utiliza un directorio diferente en la carpeta personal. Las ubicaciones son .claude-trabajo, .codex-trabajo y .chostoken-trabajo/.gemini. Repetir la misma cuenta en dos perfiles no duplica su cuota. La identificación por cuenta de Claude depende de los registros de escritorio, del perfil dedicado o de qué cuenta estaba abierta en cada momento: si cierras sesión y entras con otra cuenta en la misma carpeta, ChosToken reparte los tokens desde que detecta el cambio. Lo anterior a la primera vez que abriste ChosToken se asigna a la primera cuenta que vio.

Las cuentas vinculadas se mantienen sincronizadas aunque no las uses: si la sesión de Claude Code o Codex de una cuenta caduca, ChosToken la renueva y la guarda en el mismo sitio que la herramienta oficial (Llavero o su archivo), sin copiarla a ningún otro lugar. Si la renovación es rechazada, vuelve a iniciar sesión en la herramienta oficial. La compatibilidad con los formatos de inicio de sesión depende de las versiones de las herramientas. Antigravity y la app de Gemini del Mac se detectan automáticamente y no tienen asistente de perfiles. De Antigravity solo se cuentan los modelos de Google: lo que hagas allí con Claude o GPT no aparece. Codex debe guardar la sesión en su archivo, que es lo predeterminado; si configuras cli_auth_credentials_store para usar el Llavero, ChosToken no podrá leer sus cuotas en vivo.

## Leer el panel

- Resumen muestra el porcentaje restante y la hora del siguiente reinicio. El anillo exterior corresponde a la primera fila. El interior corresponde a la segunda. La marca roja indica el ritmo uniforme. Las copias antiguas se identifican con su antigüedad y se excluyen del mínimo de la barra.
- Pasa el puntero por una tarjeta y pulsa el ojo tachado para ocultarla de Resumen; deja de contar para el porcentaje de la barra de menús o del área de notificación. El botón Ocultas las vuelve a mostrar.
- El gráfico permite elegir 7 o 30 días, incluido hoy. Para consultar un día pasa el ratón, toca el gráfico o usa Tab y las flechas. La moneda se guarda localmente.
- Los límites del proveedor pueden incluir uso desde otros dispositivos. Los tokens, proyectos y creaciones proceden de registros de este equipo. El valor de API estima el precio de los tokens y no implica un cargo adicional en tu suscripción.
- Huella ambiental estima la electricidad (Wh / kWh) y el agua (mL / L) de tu consumo y tu media por millón de tokens, diferenciando entrada sin caché, lectura de caché KV, escritura y salida, y permitiendo alternar entre agua total (con red eléctrica) y solo refrigeración directa del centro de datos.
- Proyectos muestra hasta 12 carpetas por consumo de los últimos 30 días. Puedes buscar por nombre, herramienta o modelo y ordenar por uso o valor.
- Cuentas desglosa el historial de Claude Code y Codex. Gemini CLI aparece en Resumen y Herramientas. Antigravity muestra modelos, meses y creaciones. Gemini para macOS permite contar imágenes descargadas, vídeos y música identificables en sus registros locales.
- Para cambiar nombres puedes crear nombres.json en la carpeta de datos con una equivalencia como {"trabajo":"Oficina"}. Usa fragmentos sin correo completo. Los perfiles secundarios utilizan preferentemente su alias de carpeta.

## Datos y privacidad

La aplicación usa el servidor local de este equipo en 127.0.0.1. Las aplicaciones de escritorio le asignan un puerto libre y lo cierran al salir. El panel consulta cada minuto mientras está visible. Cada proveedor conserva un intervalo mínimo de actualización. Se consultan las API de uso y perfil de Anthropic, ChatGPT y Google, la tabla de precios de LiteLLM y el cambio de open.er-api.com. Gemini CLI puede renovar el acceso en memoria; Claude Code y Codex renuevan y guardan solo las sesiones caducadas. Las herramientas oficiales gestionan sus propios inicios de sesión.

- En Mac los datos están en ~/Library/Application Support/ChosToken.
- En Windows están en %LOCALAPPDATA%\ChosToken.
- Al ejecutar el código fuente se usa su propia carpeta o la indicada en CHOSTOKEN_DATA.
- El archivo .ai-usage-state.json contiene historial y preferencias. Antes de cambiar de equipo, cierra ChosToken y guarda una copia privada de este archivo y de nombres.json. La caché se puede regenerar. Los registros de uso originales pertenecen a cada herramienta.

## Desarrollo y compilación

El motor funciona con Python 3.9 o posterior y su biblioteca estándar. El panel HTML no usa frameworks ni CDN. Desde Proyecto puedes ejecutar en macOS, Windows o Linux los siguientes comandos. En Windows sustituye python3 por py -3 si lo necesitas.

    python3 -m unittest -q
    python3 ai_usage.py --no-open

Abre http://127.0.0.1:8787/ o la dirección que indique el programa. Para compilar los paquetes utiliza macOS con las herramientas de Xcode, Swift 5.7 o posterior y el SDK de .NET para la versión de Windows. La compilación descarga CPython 3.14.11 desde Python.org y las referencias de .NET y WebView2 desde NuGet. Verifica los hashes SHA-256 antes de extraerlos. No instala paquetes de pip. Puedes indicar un directorio de compilación privado y de confianza con CHOSTOKEN_SDK para reutilizar esas descargas.

    python3 distribuir.py mac
    python3 distribuir.py windows
    python3 distribuir.py todo

Estos comandos crean ChosToken.app, dist/Windows o ChosToken-1.0.zip, respectivamente. El ZIP se construye con una lista explícita de archivos. Se incluye el logo original en assets/original.png y su adaptación para los iconos. Consulta AGENTS.md y AUDITORIA.md para conocer la arquitectura y las comprobaciones.
