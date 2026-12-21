# Auditoría de rendimiento de ChosToken 1.0 (histórica)

> Documento histórico: mediciones de cuando el proyecto se llamaba AI Usage, antes de la 1.0. La arquitectura
> actual está en [AGENTS.md](AGENTS.md).

13 de diciembre de 2026 · macOS · Python 3.15.3 · Chromium

El mayor ahorro de CPU viene de evitar cálculos y lecturas repetidos. En memoria,
la mejora principal viene de leer el paquete de Gemini CLI sin convertirlo entero a
texto. Las mediciones corresponden a este Mac y a sus registros durante la prueba.

## Mediciones

| Prueba | Antes | Después | Reducción aproximada |
| --- | ---: | ---: | ---: |
| CPU de Python por actualización local sin cambios | 56,04 ms | 10,98 ms | 80 % |
| CPU al releer una sesión de Codex de 5,8 MB y recalcular | 62,96 ms | 26,16 ms | 58 % |
| CPU de la primera recopilación con caché ya cargada | 201,3 ms | 44,1 ms | 78 % |
| CPU de una recopilación sin resultados de archivos reutilizables | 1.364 ms | 1.105 ms | 19 % |
| Huella física de Python en la prueba aislada con Gemini CLI | 108,4 MiB | 34,3 MiB | 68 % |
| Actualización del resumen en Chromium con los mismos datos | 3,2 ms | 0,5 ms | 84 % |
| Elementos del documento al abrir el resumen | 1.062 | 572 | 46 % |
| Cuerpo de la respuesta local para la barra del Mac | 18.374 bytes | 261 bytes | 99 % |

**App instalada y en reposo.** Tras arrancar con la caché preparada y el panel cerrado,
`vmmap -summary` indicó 51,6 MiB de huella física para el servidor Python y 14,1 MiB para
la app de la barra. Al abrir el panel se suman los procesos de WebKit.

### Cómo se midió

- Se conservó una copia del código inicial para alternar ambas versiones sobre los mismos
  registros. Se comparó el JSON completo salvo la hora de actualización. Coincidió con
  la caché preparada y también al volver a interpretar los registros originales.
- Se midió el tiempo de CPU del proceso con `time.process_time()`. Se aislaron las consultas
  externas y la escritura de estado. Se usó la mediana de 10 actualizaciones estables y 7
  relecturas. Para simular una sesión cambiada se invalidó en memoria la entrada del
  archivo activo y se forzó su agregado. La primera recopilación es una observación puntual.
  La prueba sin resultados reutilizables es la mediana de tres procesos por versión.
- Para aislar la memoria de Gemini CLI se ejecutó la recopilación en procesos separados
  con la red, el Llavero y el comando externo de Antigravity desactivados. Se leyó la
  huella física con `vmmap` tras la recopilación. Ese escenario es distinto de la app
  instalada. En la lectura local completa sin caché, el pico de memoria residente
  todavía alcanzó unos 171 MiB frente a 182 MiB antes.
- En Chromium se usó una ventana de 1180 × 780, la misma respuesta local y un avance
  simulado de un minuto por ciclo. Se midió el dibujo y el cálculo de geometría con
  `performance.now()` tras cinco repeticiones de calentamiento. Se informa la mediana
  de las 31 siguientes. La barra se midió por tamaño de respuesta sin cabeceras HTTP.
  El número de bytes varía según las cuentas y proyectos presentes.
- Estas medidas no permiten calcular horas de batería. Tampoco incluyen latencias
  externas ni son resultados de Windows o Linux.

## Problemas corregidos

1. **Lecturas repetidas.** El perfil inicial registró 1.317 llamadas a la lectura de
   alias en una actualización estable. Ahora se reutilizan los alias mientras el archivo
   conserve fecha y tamaño, y los nombres se calculan por cuenta.
2. **Recálculo del historial.** Se conserva el último resultado de cada fuente y del
   resumen. Se revisan los archivos, las cuentas, los alias, los precios y la fecha.
   Los límites pueden cambiar sin reconstruir el historial. En SQLite se considera también
   el archivo de cambios pendientes, conocido como WAL.
3. **Memoria temporal.** Gemini CLI se examina mediante un mapa de archivo de solo lectura.
   Los registros de Claude y Codex se filtran antes de decodificar el texto. Antigravity
   procesa las generaciones y los pasos multimedia fila a fila, sin copiar campos grandes
   de protobuf en cada nivel.
4. **Servidor y disco.** Las peticiones que coinciden comparten la recopilación. Las
   escrituras de la caché del servidor se agrupan cada cinco minutos y se publican mediante
   sustitución atómica. Los hilos actualizan su sección del estado bajo un bloqueo.
5. **Ventanas.** Solo se dibuja la sección activa. El panel oculto pausa sus temporizadores
   de consumo. La ventana independiente conserva una señal local para evitar el cierre
   por inactividad. El botón de actualización sigue disponible.
6. **macOS.** El icono pide un resumen compacto cada 125 segundos con 10 segundos de
   tolerancia. WebKit se inicia al abrir el panel. Tras tres minutos cerrado, con hasta
   15 segundos de tolerancia, se libera la vista. Esto puede añadir tiempo a la siguiente
   apertura y devolver la navegación al resumen.

## Verificación y límites

- Compilación de Python, comprobación de tipos de Swift, compilación y verificación
  de la firma local de la app. Se reinició la versión instalada.
- Respuesta de seis proveedores. Se comprobaron los totales diarios, los importes,
  la ausencia de arrobas en el JSON y el rechazo de un Host externo.
- Las pruebas de navegador cubrieron las cuatro secciones a 18 anchos entre 320 y 1920
  píxeles, teclado, interacción táctil simulada, moneda, filtros, datos vacíos, errores,
  pausa y reanudación. La automatización de macOS agotó el tiempo al acceder al icono.
  La apertura y el cierre del desplegable nativo quedaron sin verificación visual.
- El historial aún debe examinarse si cambia un archivo. En particular, una sesión
  JSONL grande que crece se vuelve a leer completa para conservar la deduplicación.
  Una salida antes de guardar la caché puede exigir repetir ese trabajo al arrancar.
- El servidor sigue siendo local. No se añadieron dependencias ni se modificaron las
  credenciales de las cuentas.

Las comprobaciones automáticas con datos ficticios se pueden repetir sin red desde
la carpeta del proyecto.

```bash
python3 -m py_compile ai_usage.py test_ai_usage.py
python3 -m unittest -v
```


## Medición repetible de la rama del overlay (1.5.1)

Las cifras de la tabla anterior son **históricas, no una garantía de consumo de la aplicación actual**. El nuevo banco usa el servidor, proyección y HTML/JS reales, con una colección sintética reproducible (2048 filas históricas y una de hoy). No abre OBS ni la aplicación instalada: no se leen perfiles, cuentas ni historiales y se bloquean los proveedores externos. Cada escenario arranca un motor nuevo y separa arranque y muestra en reposo.

Con Node 20+, Python 3.9+ y Playwright/Chromium **solo de pruebas**:

```bash
export CHOSTOKEN_PLAYWRIGHT_MODULE="$(python -c 'from pathlib import Path; import playwright; print(Path(playwright.__file__).parent / "driver/package")')"
CHOSTOKEN_SAMPLE_MS=10000 node tests/e2e/obs_perf.cjs > medicion.json
```

En PowerShell:

```powershell
$env:CHOSTOKEN_PLAYWRIGHT_MODULE = (python -c "from pathlib import Path; import playwright; print(Path(playwright.__file__).parent / 'driver/package')")
$env:CHOSTOKEN_SAMPLE_MS = '10000'
node tests/e2e/obs_perf.cjs > medicion.json
```

- Escenarios: servidor solo, solicitud compacta de la bandeja, panel visible, configurador cerrado tras haberlo abierto y 1/4/9 fuentes OBS de navegador. Nueve comprueba saturación, no presupone nueve esperas simultáneas. El plazo de pintura en la tabla de salida corresponde a la primera fuente.
- Se publican en JSON CPU y pico de memoria residente **del proceso Python** (Windows/macOS/Linux), tiempo de tareas y de JS de las páginas Chromium (suma por página), consultas de consumo, peticiones locales del feed e intervalo publicación→pintado. No sumar CPU a los tiempos JS ni confundir el máximo residente del proceso con memoria atribuible al overlay. El dato de CPU puede quedar a cero en muestras cortas. El banco no mide GPU, energía, FPS de OBS ni memoria completa de los hosts nativos.
- Para A/B ejecutar **el mismo controlador y fixture** fijando `CHOSTOKEN_TEST_ROOT` a cada checkout. Mismo ordenador, mismo Python/Chromium y periodo. Ejecutar al menos cinco rondas alternando A/B y comparar mediana y dispersión por escenario; usar sesiones largas aparte. `CHOSTOKEN_PYTHON` permite seleccionar el intérprete. `CHOSTOKEN_IDLE_CPU_MS` activa un presupuesto local opcional para la CPU de reposo en el periodo elegido; CI no promete ni fuerza cifras de una máquina particular.
- `node tests/e2e/obs_perf.cjs --check` comprueba en un navegador el valor inicial, cambio aproximadamente un segundo después de publicar (no un sondeo fijo de 20 s), datos antiguos al fallar, recuperación tras perder transporte y revocación sin seguir mostrando cifras. La prueba cuenta las únicas colecciones permitidas; las peticiones del overlay no pueden generar más.
- Para una afirmación sobre batería/consumo final se necesita además comparar las aplicaciones empaquetadas en un Windows y un Mac, con la misma carga y OBS real, midiendo el árbol de procesos y distinguiendo OBS sin fuente frente a OBS con fuente. Los resultados del navegador sintético no sustituyen esa prueba.

### Microprueba del motor y la caché (Windows, sintética)

`python -B tests/perf_motor.py <checkout>` usa el mismo corpus artificial en ambos árboles, sin aplicación instalada, OBS ni proveedores. Comparación local de la base `91b5e8a` frente a la persistencia incremental y la proyección diferida:

- Doce publicaciones solo para bandeja, con Perfil sintético de 9.600 días: 0,483 s → 0,003 s en total. Mide el coste de publicación, no el de leer el historial; la recolección se sustituye por una fuente fija.
- Guardar un único cambio entre 800 archivos artificiales de aproximadamente 4 KiB: 3.346.040 → 41.524 bytes escritos según el contador de proceso de Windows; pico de asignaciones Python durante esa escritura, 4.951.174 → 18.162 bytes (`tracemalloc`, no RSS global).
- Los valores de CPU inferiores a la resolución del reloj no significan «cero CPU». El ahorro con proyectos y discos reales no se deduce de esta microprueba.

### Validación conjunta del candidato local

Base `91b5e8a`; candidato funcional `4c98228`. Se usaron exclusivamente sesiones sintéticas, con perfiles temporales. En Windows, la suite offline del checkout ejecutó 185 casos: 182 pasaron, tres omitidos por falta de privilegio para crear enlaces simbólicos. El ZIP de **Proyecto** verificado y extraído descubre exactamente los mismos 185 identificadores. Se comprobó el contrato del ejecutable Windows compilado sin abrirlo ni instalarlo.

En Chromium de prueba, las siete escenas del banco OBS pasaron. Con 1, 4 y 9 fuentes no aumentaron las consultas del motor; el primer visor mostró el cambio aproximadamente 1,02 s después de publicarlo. En el configurador cerrado las solicitudes del visor por publicación pasaron de una a cero. Nueve fuentes comprueban saturación y recuperación: no se afirma que las nueve reciban simultáneamente. Se mantienen ocho esperas largas como máximo.

Estos escenarios cortos no demuestran una reducción general de CPU, batería o memoria durante un directo largo. Quedan fuera de esta prueba OBS de escritorio, macOS nativo y mediciones largas en hardware real.
