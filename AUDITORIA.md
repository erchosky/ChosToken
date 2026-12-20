# ChosToken 1.0 · Auditoría técnica (histórica)

> Documento histórico: describe la revisión hecha sobre la versión 1.0. La arquitectura actual (paquete
> `chostoken/`, panel en `web/`) y el estado de cada versión están en [AGENTS.md](AGENTS.md) y en las notas de
> cada release.

Revisión de los 32 puntos recibidos el 13 de diciembre de 2026. La numeración conserva la correspondencia con el informe original. La distribución excluye cifras privadas, cuentas y registros de uso.

## Precisión y datos

| Punto | Cambio | Comprobación o límite |
| --- | --- | --- |
| 1 | Se separan las escrituras de caché de 5 minutos y 1 hora en Claude. Se conserva la quinta tarifa de LiteLLM. | Prueba de mezcla y deduplicación. Cuando falta la tarifa de una hora se estima al doble de la entrada de Claude. |
| 4, 9 | Se recuerdan los perfiles válidos por sesión. La ausencia de UUID se resuelve por origen local. | Pruebas de fallo seguido de plan gratuito y de dos entradas simuladas del Llavero. |
| 5 | Una base bloqueada no queda guardada como conversación vacía. La siguiente lectura reintenta y se conserva la última copia válida disponible. | Bloqueo exclusivo SQLite y posterior desbloqueo sin editar filas. |
| 6 | El proceso revisa cada hora si faltan precios o cambio del día. Ambas descargas pueden fallar independientemente. | Revisado el ciclo de actualización. Falta prueba de varios días. |
| 8 | Las escrituras de estado se serializan y usan un temporal. Si el estado no es legible, se conserva intacto. | Pruebas de estado roto y de escrituras concurrentes. |
| 10, 13 | Se inicializan las categorías ausentes de Gemini y se distinguen eventos del mismo segundo por su orden. | Dos eventos en el mismo segundo y dos lecturas del mismo registro. Solo se puede recuperar lo que sigue en los registros o en el estado. |
| 11, 12 | El cálculo de racha usa el historial completo y los proyectos se agrupan por ruta. | Racha de 50 días y dos carpetas homónimas. |
| 20 | Las ventanas de Codex de duración no estándar se conservan junto a las habituales. | Prueba en navegador con una ventana de 90 minutos. |
| 21 | El cambio de zona invalida las cachés de lectores y agregados. | Se utiliza la zona que comunica el sistema. Las fechas ya agregadas sin hora original no se pueden reconstruir. |
| 22 | Se documenta chatgpt.com como consulta de uso en AGENTS.md. | Revisión del código y de la documentación. |

## Disponibilidad y controles

| Punto | Cambio | Comprobación o límite |
| --- | --- | --- |
| 2 | La barra excluye lecturas antiguas, copias locales y cuentas desconectadas del mínimo. | Pruebas de indicadores de antigüedad y revisión de ambos clientes. |
| 3, 17, 19 | Los clientes vigilan el proceso y muestran el estado de conexión. El servidor escucha el cierre de la entrada del padre. Mac recuerda la apertura solicitada durante el arranque. | Arranque y recuperación del motor en Mac. El cierre normal también detiene Python. |
| 7, 24 | Durante el arranque se responde con HTTP 202. La barra recibe inmediatamente la copia disponible y consulta el resultado al terminar. | Pruebas de primera carga y respuesta durante una actualización pendiente. |
| 14, 18 | Las peticiones manuales durante una lectura normal generan un único refresco adicional. | Diez solicitudes concurrentes producen una lectura normal y otra forzada. Se mantienen los mínimos de los proveedores. |
| 15 | Se comprueban Host, origen y contexto del navegador. Las acciones y el refresco manual exigen cabecera personalizada. El servidor no habilita CORS. | Peticiones sin cabecera y con origen ajeno rechazadas. Las aplicaciones locales del mismo usuario no están aisladas entre sí. |
| 16 | En el cierre ordenado se espera la lectura activa y se guardan las cachés y cuotas pendientes. | Pruebas de escritura diferida. Un cierre forzoso del propio motor puede perder cambios recientes. |

## Rendimiento

| Punto | Cambio | Alcance |
| --- | --- | --- |
| 23 | Hasta seis cuentas por proveedor en paralelo. Las lecturas locales se solapan con la red y se limita a cinco segundos cada operación de red. | No hay un límite global de cinco segundos. Algunas llamadas dependen de otras. |
| 25 | Lectura incremental de archivos JSONL activos de Claude y Codex. Se conservan el estado de los contadores y la deduplicación. | Se comprueban identidad, inicio, antiguo final y salto de línea. Si hay dudas se relee el archivo. Una edición intermedia junto a una ampliación podría pasar inadvertida hasta regenerar la caché. |
| 26 | Antigravity busca creaciones en pasos nuevos y revisa los ocho últimos. Solicita metadatos de pasos por índice. | El historial de gen_metadata aún se recorre si cambia la base. Se presupone que los pasos antiguos se mantienen estables al añadir otros. |
| 27, 31 | Se reutiliza el proyecto de Gemini CLI, por perfil, y la lista de sesiones durante cinco minutos. | Se comprueban los archivos conocidos y se redescubre al actualizar manualmente. Prueba simulada de dos cuotas con una sola consulta de proyecto. |
| 28, 29 | El intervalo automático de agy es de cinco minutos. Los nombres de servicios del Llavero se recuerdan 30 minutos. | Un cambio de perfil o una consulta manual permite redetectar servicios antes. |
| 30 | Las variaciones ordinarias se agrupan en disco durante cinco minutos. Altas y cambios de estado o plan se guardan antes. | Prueba de escritura agrupada y vaciado final. |
| 32 | Se desactivan la actualización de componentes y la red de fondo del navegador en el modo ventana de los scripts. Las aplicaciones usan WebKit o WebView2. | La carpeta de navegador preexistente se conserva. |

## Mediciones y alcance de las pruebas

Microprueba local con diez ampliaciones sucesivas de una línea de unos 4 KB en archivos sintéticos, precalentados y sin registros de consumo. Se midió con perf_counter la mediana de la llamada al lector anterior y al actual. En Codex, con 105,6 MB, se pasó de 54,94 a 0,11 ms. En Claude, con 32,4 MB, de 10,16 a 0,07 ms. El coste real depende del número de registros válidos, el disco y las llamadas a proveedores. Estas cifras no miden el consumo total de CPU, RAM ni batería.

La batería de unittest usa archivos temporales, SQLite y respuestas simuladas. El panel se comprobó en Chromium con teclado, interacción táctil, navegación, filtros, moneda, recuperación de errores y perfiles simulados, desde 320 hasta 1920 píxeles. En el Mac de desarrollo se comprobó el motor incluido y la aplicación de barra. Windows x64 se compiló y se inspeccionó desde macOS. Quedan pendientes Windows real, un Mac Intel físico y el inicio de sesión completo de cuentas nuevas en cada proveedor. El proyecto no incluye dependencias de las pruebas visuales.
