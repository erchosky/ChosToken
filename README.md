**Español** | [English](README.en.md)

# ChosToken

**Controla el consumo de tus IA desde un mismo sitio.**

Creé ChosToken porque utilizo varias herramientas de inteligencia artificial para desarrollar mis proyectos y quería saber cuánto estaba consumiendo sin tener que entrar en cada una por separado.

La idea es sencilla: abrir una aplicación y ver cuánto uso me queda, cuántos tokens he gastado, cuándo se reinician los límites y en qué proyectos estoy consumiendo más. También quería hacerme una idea de cuánto dinero equivaldría todo ese consumo si utilizara las API.

[**Descargar la versión publicada ChosToken 1.5 para Mac y Windows**](../../releases/latest)

El código actual incluye mejoras locales que aún no forman parte de esa descarga. Las notas siguientes describen el código de esta revisión.

## Así se ve ChosToken

**Resumen y límites de uso**

![Panel de resumen con límites de uso de las distintas IA](assets/screenshots/resumen.webp)

**Consumo por modelos y herramientas**

![Desglose de tokens y valor estimado de API por modelos y herramientas](assets/screenshots/consumo.webp)

*Capturas reales con los nombres de las cuentas anonimizados. Los importes representan el valor estimado de API, no cargos de suscripción.*

## ¿Qué puedes hacer con ChosToken?

- **Consultar tus límites:** ver el porcentaje de uso que te queda, el ritmo de consumo estimado y cuándo se reinicia cada ventana, según los datos que proporciona cada herramienta.
- **Recibir avisos proactivos:** notificaciones nativas en macOS y Windows cuando una cuota baja del umbral configurado o cuando una ventana vuelve a reiniciarse.
- **Personalizar tus preferencias:** elegir tema **Claro**, **Oscuro** o del **Sistema**, cambiar entre **Español**, **English** o idioma automático, configurar los avisos y renombrar tus cuentas directamente desde el panel.
- **Controlar tus tokens:** consultar el consumo de los últimos 7, 30 o 90 días (o todo el historial) y ver cómo se reparte entre herramientas, modelos y proyectos.
- **Calcular el valor de tu consumo:** saber cuánto costarían los tokens utilizados a precio de API, tanto en euros como en dólares.
- **Gestionar varias cuentas:** tener tus cuentas de Codex, Claude Code y Gemini CLI en un mismo panel, con nombres personalizados sin exponer nunca direcciones de correo.
- **Comparar proyectos:** descubrir cuáles consumen más tokens y cuáles tendrían un mayor coste de API.
- **Presumir de perfil:** una tarjeta con tus tokens, rachas, sesión más larga, modelos y huella, filtrable por herramienta, cuenta y periodo, que puedes exportar como imagen PNG.
- **Estimar electricidad y agua:** consultar estimaciones orientativas, no mediciones, y distinguir refrigeración directa de consumo total de agua.

El valor en dinero es una estimación, no un cargo adicional ni lo que estás pagando realmente por tu suscripción. Si faltan tarifas, las cifras se marcan como parciales o sin precio conocido.

## Herramientas compatibles

| Herramienta | Qué puedes consultar |
| --- | --- |
| Codex | Cuotas, tokens, modelos, proyectos y varias cuentas. |
| Claude Code | Cuotas, tokens, modelos, proyectos y varias cuentas. |
| Gemini CLI | Cuotas, consumo y perfiles de distintas cuentas. |
| Antigravity | Datos de uso, modelos y creaciones que se puedan identificar en el equipo. |
| Gemini para macOS | Creaciones identificables, como imágenes descargadas, vídeos y música. |

Antigravity y la aplicación de Gemini para Mac se detectan automáticamente cuando hay registros compatibles en el equipo. Los datos disponibles dependen de cada herramienta y de sus registros.

## Descarga e instalación

Descarga [la última versión](../../releases/latest): `ChosToken-<versión>-Windows-Setup.exe` en Windows, `ChosToken-<versión>-macOS.zip` en Mac o el ZIP completo, que trae ambas y el código. La app avisa sola cuando hay una versión nueva y se actualiza desde el propio panel. Las versiones de escritorio ya incluyen Python, por lo que no necesitas instalarlo por separado.

### macOS

1. Mueve `macOS/ChosToken.app` a la carpeta Aplicaciones.
2. Abre ChosToken.
3. Pulsa el icono **CT** que aparece en la barra de menús para consultar el panel.

Compatible con Mac Intel y Apple Silicon a partir de macOS 12. La aplicación tiene firma local, pero no está notarizada por Apple, por lo que macOS puede mostrar un aviso o bloquear su apertura según la configuración del equipo.

### Windows

1. Descarga y abre `ChosToken-<versión>-Windows-Setup.exe`.
2. Sigue el asistente: se instala en Archivos de programa (puedes elegir otra carpeta) y crea el acceso en el menú Inicio y en el escritorio.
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

Necesitas tener instalada la herramienta correspondiente. Puedes ponerle un nombre a cada perfil —y renombrar cualquier cuenta en cualquier momento desde **Preferencias**— para distinguir tus cuentas personales o de trabajo sin mezclar sus datos. Desvincular una cuenta la oculta de ChosToken sin borrar los archivos o las credenciales de su herramienta.

## ¿Dónde se guardan mis datos?

ChosToken funciona en local. Lee los registros de uso que ya existen en tu ordenador y consulta a los proveedores por Internet para actualizar las cuotas. También realiza consultas para obtener precios de API y tipos de cambio.

Los límites de uso pueden incluir lo que hayas consumido desde otros dispositivos, pero las estadísticas de tokens y proyectos se basan en los registros de este equipo.

Los inicios de sesión se gestionan desde las herramientas oficiales. ChosToken no guarda las credenciales de los proveedores ni muestra ni almacena direcciones de correo electrónico.

## Sobre el proyecto y cómo contribuir

ChosToken nació de una necesidad real al trabajar cada día con distintas IA y sigue creciendo con el mismo objetivo: ser ligero, privado, local y sin dependencias externas.

Si encuentras algún fallo, tienes una idea para mejorarlo o quieres aportar código, puedes abrir un aviso en [Issues](../../issues) o consultar la guía de contribución en [CONTRIBUTING.md](CONTRIBUTING.md).

Para consultar los requisitos, la configuración de cuentas y los pasos de compilación con más detalle, tienes toda la información en el [LEEME](LEEME.md).
