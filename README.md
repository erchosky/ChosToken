# ChosToken

Hice ChosToken para ver de un vistazo cuánto me queda de Codex, Claude Code y Gemini sin tener que ir mirando herramienta por herramienta. También te dice cuándo se reinicia el límite y en qué proyectos se te van más tokens.

[Descargar ChosToken 1.0 para Mac y Windows](../../releases/tag/v1.0)

## Qué puedes ver

- Cuota que te queda y cuándo se reinicia, según lo que informe cada herramienta.
- Tokens de los últimos 7 o 30 días, con desglose por herramienta, modelo y proyecto.
- Cuánto costarían esos tokens por API en euros o dólares. Es una estimación del precio de API.
- Varias cuentas de Codex, Claude Code y Gemini CLI desde el mismo panel. También recoge datos de Antigravity y de la app de Gemini en Mac cuando los encuentra en el equipo.

## Cómo lo abro

Descarga `ChosToken-1.0.zip` y descomprímelo entero. Las dos apps traen Python incluido.

- **Mac.** Mueve `macOS/ChosToken.app` a Aplicaciones, ábrela y pulsa el icono **CT** de la barra de menús. El paquete es para macOS 12 o superior y lleva firma local sin notarizar.
- **Windows.** Abre `Windows/ChosToken.exe` y deja los demás archivos en esa misma carpeta. El paquete es para Windows 10 y 11 de 64 bits, con .NET Framework 4.8 y WebView2 para el panel integrado. El ejecutable va sin firma comercial y queda pendiente probarlo en un Windows real.

Si quieres lanzarlo desde el código, sirve en Mac, Windows y Linux con Python 3.9 o superior.

```bash
python3 ai_usage.py --no-open
```

Abre `http://127.0.0.1:8787/` o el enlace que te diga la terminal. Si quieres meter otra cuenta, entra en **Cuentas → Añadir cuenta** y termina el inicio de sesión en la herramienta oficial.

El panel va en local. ChosToken lee los registros que ya tienes en el equipo y consulta a los proveedores para actualizar las cuotas. Los pasos de instalación, perfiles y compilación están en el [LEEME](LEEME.md).
