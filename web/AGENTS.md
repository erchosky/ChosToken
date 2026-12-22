# web/AGENTS.md — panel

Completa el [AGENTS.md](../AGENTS.md) de la raíz, cuyas reglas también valen aquí. Vale también para `dashboard.html`.
La forma del JSON que recibe el panel está en [chostoken/AGENTS.md](../chostoken/AGENTS.md#formatos).

## Panel

- `app.js` carga `/api/usage?view=panel` y pinta solo la vista activa. El perfil y su exportador se importan al abrirlo.
- `changed(función, ...entradas)` evita repintar: **toda entrada que afecte al resultado va en esa llamada**, o la vista se
  quedará vieja. Para objetos grandes usa `stableKey()`. `pfCurrent()` memoriza el cálculo del perfil.
- Un botón se nota al pulsarlo: pinta el cambio, guarda después y deshazlo si falla (`paintTiles()`). Para recoger algo que el
  motor ya está releyendo usa `hooks.reload()`; `hooks.load(true)` pregunta a los proveedores y tarda segundos.
- Al pintar no midas la página (`getBoundingClientRect()`, `offsetWidth`) entre cambios. Los colores se leen con `css()`, y uno
  nuevo va en `PALETTE_NAMES`. Fechas y números, con `localDate()` y `localNumber()`, nunca con `toLocaleString()`.
- `hooks` evita ciclos de importación entre `app.js` y los módulos. `test_js_imports.py` comprueba que cada nombre
  importado existe.
- Nombres de cuenta o proyecto llevan `.acct-mask` e importes `.money`: es lo que tapa el modo pantalla compartida.
- Escapa con `esc()` todo dato que entre en `innerHTML`. Las notas de una release se pintan con nodos y `textContent`.
- Los textos usan `t(clave, params)` y `data-i18n*`; el idioma cambia sin recargar, así que no guardes textos traducidos.
  Fechas, horas y semanas pasan por los formateadores de `i18n.js`, que respetan las preferencias.
- Tamaños de letra y radios salen de `tokens.css` (`--fs-*`, `--radius*`): siete tamaños más el de las cifras grandes, y
  cuatro radios. También los espacios hasta 32 px (`--sp-*`), los pesos (`--fw-*`), los tiempos (`--dur*`, `--ease`) y las
  sombras. `test_panel_mejoras.py` rechaza valores sueltos. Los interruptores usan `.prefs-toggle` o `.today-filter`.
- El estado de una cuota sale de `quotaState()` y va siempre con texto, no solo con color; la antigüedad de la lectura va aparte
  (`freshness()`). `quotaRow()` es la línea con barra de la vista rápida, las tarjetas compactas y Cuentas.
- `--warn` y `--critical` son para cuotas bajas y fallos; el ritmo uniforme usa `--pace`. Ninguno puede parecerse a `--claude`.
- Mi perfil cuenta los días desde el primer registro (`a.since`, `a.span`): lo anterior no se sabe, no es «sin uso».
- El tema claro está escrito una vez, en `[data-scheme="light"]`. `data-theme` es lo elegido (también «system») y `data-scheme`
  lo que toca: lo ponen `dashboard.html` al arrancar y `syncScheme()` después. No añadas `prefers-color-scheme` al CSS.
- El borde de un campo es `--field-border` (3:1 como mínimo); `--border` es solo decorativo.
- Los datos se mueven con `motion.js`: cuotas desde su nivel anterior y el gráfico cuando lo pide la persona, nunca en cada
  lectura ni en las cifras. Respeta movimiento reducido y ahorro de batería.
- El gráfico usa barras hasta 31 días y áreas con más (`chartMode: "auto"`), salvo que se elija una de las dos.
- La bienvenida depende de `isNewUser()` (ni cuotas ni tokens), no de que haya tarjetas.
- Desde 2200 px (`base.css` y `profile.css`) el ancho de más va a columnas.
- Vocabulario: «valor de API»; Claude, Codex y Gemini (no el nombre de la empresa); «cuenta» para las de la terminal y
  «perfil» solo para Mi perfil; «equipo»; «avisos».
- Tema, idioma y algunas preferencias se copian en `localStorage` para arrancar sin parpadeo; manda lo guardado en el motor.
