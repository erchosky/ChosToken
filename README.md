**Español** | [English](README.en.md)

# ChosToken

**Toda la caña que les das a tus IA, en un solo panel.**

![Resumen de ChosToken con las cuotas, el consumo del mes y la actividad de hoy](assets/screenshots/resumen.webp)

| Estado | Dónde funciona | Hecho con |
| --- | --- | --- |
| 👌🏼 Hecho y funcionando | macOS 12 o posterior y Windows 10 y 11 | Python, JavaScript, Swift y C# |

Hice ChosToken porque uso Codex, Claude y Gemini para mis proyectos y acababa mirando cada herramienta por separado para ver cuánto me quedaba. Ahora abro el panel y veo de un vistazo qué cuota me queda, cuándo se reinicia y en qué proyectos se me han ido más tokens. También puedo ver cuánto habría costado ese uso si lo hubiera pagado a precio de API.

[**Descargar ChosToken para Mac y Windows**](../../releases/latest)

[Así se ve](#así-se-ve) · [Qué puedes hacer](#qué-puedes-hacer) · [Herramientas compatibles](#herramientas-compatibles) · [Descarga e instalación](#descarga-e-instalación) · [Añadir otra cuenta](#cómo-añado-otra-cuenta) · [Tus datos](#dónde-se-guardan-mis-datos)

## Así se ve

**Proyectos**

![Proyectos ordenados por tokens con su valor de API y las cuentas usadas](assets/screenshots/proyectos.webp)

**Cuentas**

![Tarjetas de cada cuenta con cuota, uso y modelos](assets/screenshots/cuentas.webp)

**Mi perfil y consumo por modelo**

![Vista de modelos de Mi perfil con tokens, caché y valor de API](assets/screenshots/consumo.webp)

**Preferencias**

![Preferencias de ChosToken con el tema, el idioma, la moneda y los formatos](assets/screenshots/preferencias.webp)

**Tema claro**

![El resumen de ChosToken en el tema claro](assets/screenshots/resumen-claro.webp)

*Capturas de la versión 1.7 con datos de ejemplo.*

<details>
<summary>Ver una tarjeta de perfil exportada</summary>

<img src="assets/screenshots/perfil-exportado.webp" alt="Tarjeta de Mi perfil exportada desde ChosToken en Mac" width="460">

</details>

## Qué puedes hacer

- **Resumen.** Mira el porcentaje que te queda y cuándo se reinicia cada ventana. Con suficientes lecturas, el panel te da una idea de cuándo se agotará la cuota o cuánto te quedará al reinicio, y te avisa si vas a perder cuota. Puedes renombrar las tarjetas y ocultar las que no quieras ver.
- **Consumo y proyectos.** Revisa los tokens de 7, 30 o 90 días o de todo el historial y pulsa un día para ver sus proyectos, modelos y sesiones. En **Proyectos** puedes buscar y ordenar tus carpetas por tokens o valor de API en el periodo que elijas.
- **Mi perfil.** Filtra por herramienta, cuenta y periodo. Puedes ver tus rachas, sesiones activas, herramientas y servidores MCP más usados, compactaciones, caché y modelos, según lo que registre cada herramienta. Si metes lo que pagas al mes, puedes compararlo con el valor estimado de API. También puedes exportar tu tarjeta en PNG.
- **Cuentas.** Vincula varias sesiones de Codex, Claude Code o Gemini CLI y ponles nombres como «Trabajo» o «Personal» desde el panel. Puedes volver a abrir un perfil desde ahí.
- **Preferencias.** Ponlo en español o inglés y elige tema claro, oscuro o del sistema. En Mac y Windows puedes activar avisos cuando te queda poca cuota y al recuperarla tras el reinicio.
- **Overlay para OBS.** En **Preferencias → Overlay para OBS → Configurar**, elige las herramientas y métricas y copia el enlace a una fuente de navegador de OBS en el mismo equipo. Muestra agregados reales de cuotas, tokens y valor de API de hoy, el modelo en uso y una cuenta atrás si llegas al límite, mientras ChosToken está en marcha. El overlay muestra lecturas nuevas aproximadamente un segundo después de que la app las publique, sin consultas adicionales a proveedores. El enlace es local, privado y limitado a las herramientas y métricas seleccionadas. Al actualizar desde la vista previa antigua, cópialo otra vez en OBS (solo una vez). Conserva su validez al reiniciar en el mismo puerto; regenerarlo invalida los enlaces anteriores. Cerrar el configurador detiene su actividad.

Los euros y dólares son una estimación a precio de API. Si faltan tarifas, el panel marca el total como parcial. La electricidad y el agua también son estimaciones, con opción de ver solo refrigeración directa o el agua total.

## Herramientas compatibles

| Herramienta | Qué recoge ChosToken |
| --- | --- |
| Codex | Cuotas, tokens, modelos, proyectos y varias cuentas. |
| Claude Code | Cuotas, tokens, modelos, proyectos y varias cuentas. |
| Gemini CLI | Cuotas, tokens, modelos y perfiles de varias cuentas. |
| Antigravity | Cuotas cuando la herramienta las facilita y consumo local de los modelos de Google. |
| Gemini para macOS | Creaciones identificables en los registros del Mac, como imágenes descargadas, vídeos y música. |

Antigravity y Gemini para Mac se detectan automáticamente si hay datos compatibles en el equipo.

## Descarga e instalación

Esta rama contiene el código de la **1.7**. Para instalar la última versión publicada, abre [Descargas](../../releases/latest). Allí tienes el instalador de Windows, el ZIP de Mac y el ZIP completo con ambas y el código editable. Las apps de escritorio ya traen Python. Cuando sale una versión nueva, ChosToken te avisa y tú decides cuándo descargarla y pulsar **Reiniciar e instalar**.

### macOS

1. Mueve `macOS/ChosToken.app` a la carpeta Aplicaciones.
2. Abre ChosToken.
3. Pulsa el icono **CT** que aparece en la barra de menús para consultar tus cuotas; **Ampliar** abre el panel.

Compatible con Mac Intel y Apple Silicon a partir de macOS 12. La aplicación tiene firma local, pero no está notarizada por Apple, por lo que macOS puede mostrar un aviso o bloquear su apertura según la configuración del equipo.

### Windows

1. Descarga y abre `ChosToken-<versión>-Windows-Setup.exe`.
2. Sigue el asistente: se instala en Archivos de programa (puedes elegir otra carpeta) y crea el acceso en el menú Inicio y, si lo marcas, en el escritorio.
3. Abre ChosToken desde el acceso. El icono del área de notificación vuelve a abrir el panel.

Compatible con Windows 10 y 11 de 64 bits. Requiere .NET Framework 4.8 y, para el panel integrado, Microsoft Edge WebView2 Runtime; el instalador comprueba ambos. Se desinstala desde «Agregar o quitar programas».

**Importante:** el instalador todavía no tiene firma comercial, así que Windows puede mostrar el aviso de SmartScreen («Más información» → «Ejecutar de todas formas») y el permiso de administrador dirá «Editor desconocido».

### Ejecutar desde el código

Si prefieres utilizar directamente el código fuente, puedes hacerlo desde macOS, Windows o Linux con Python 3.9 o superior y sin instalar ninguna dependencia externa.

Desde la carpeta que contiene `ai_usage.py`, ejecuta:

```bash
python3 ai_usage.py --no-open
```

En Windows puedes utilizar `py -3 ai_usage.py --no-open` si lo necesitas.

Abre solo la dirección temporal completa que aparece en la terminal. No la compartas; su fragmento final permite que esta instancia del panel consulte el motor local.

## ¿Cómo añado otra cuenta?

Desde el propio panel, entra en **Cuentas → Añadir cuenta**, selecciona la herramienta que quieres conectar y sigue los pasos para iniciar sesión desde su herramienta oficial.

Necesitas tener instalada la herramienta correspondiente. Puedes ponerle un nombre a cada cuenta —y cambiarlo en cualquier momento desde su tarjeta o en **Preferencias**— para distinguir tus cuentas personales o de trabajo sin mezclar sus datos. Desvincular una cuenta la oculta de ChosToken sin borrar los archivos o las credenciales de su herramienta.

## ¿Dónde se guardan mis datos?

ChosToken funciona en local. Lee los registros de uso que ya existen en tu equipo y consulta a los proveedores por Internet para actualizar las cuotas. También realiza consultas para obtener precios de API y tipos de cambio.

Los límites de uso pueden incluir lo que hayas consumido desde otros equipos, pero las estadísticas de tokens y proyectos se basan en los registros de este equipo.

Entras con la herramienta oficial. Si caduca una sesión de Claude Code o Codex y su CLI está cerrada, ChosToken puede renovarla en el mismo sitio donde la guarda la CLI. Mientras la CLI se encarga, el panel puede mostrar la última lectura disponible. Los correos completos quedan fuera del panel y de sus archivos de datos.

## Sobre el proyecto y cómo contribuir

Por dentro, el motor está en `chostoken/` y el panel en `web/`, con HTML, CSS y JavaScript a pelo. Para ejecutar el proyecto basta Python 3.9 o posterior. Las pruebas offline se lanzan con `python3 -B probar_offline.py`.

Si ves algo raro o se te ocurre alguna mejora, cuéntamelo en [Issues](../../issues). Si quieres meter mano al código, tienes la guía en [CONTRIBUTING.md](CONTRIBUTING.md).

Para consultar los requisitos, la configuración de cuentas y los pasos de compilación con más detalle, tienes toda la información en el [LEEME](LEEME.md).
