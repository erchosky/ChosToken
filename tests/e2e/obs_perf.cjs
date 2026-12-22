// Solo desarrollo/CI: misma tarjeta y mismo servidor que la app; el historial y los perfiles son ficticios.
const assert = require("node:assert/strict");
const path = require("node:path");
const {spawn} = require("node:child_process");
const readline = require("node:readline");
const {once} = require("node:events");
const {performance} = require("node:perf_hooks");
const {chromium} = require(process.env.CHOSTOKEN_PLAYWRIGHT_MODULE || "playwright-core");
const root = path.resolve(process.env.CHOSTOKEN_TEST_ROOT || path.join(__dirname, "../.."));
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const numeric = (name, fallback) => {
  const x = Number(process.env[name] ?? fallback);
  if (!Number.isFinite(x) || x < 0) throw new Error("Valor no válido: " + name);
  return x;
};
const windowMs = numeric("CHOSTOKEN_SAMPLE_MS", 2500);
const tools = ["codex"], metrics = ["tokens"];
const scope = {tools, metrics};
const srcQuery = new URLSearchParams({vista:"obs", modo:"fijo", herramientas:"codex", metricas:"tokens", lang:"en"});

async function fixture(fn) {
  const child = spawn(process.env.CHOSTOKEN_PYTHON || "python", ["-B", path.join(__dirname,"obs_fixture.py"), root],
    {stdio:["pipe","pipe","pipe"], windowsHide:true});
  // No volcar URLs con clave ni stderr del motor en los logs de CI.
  child.stderr.resume(); child.stdin.on("error", () => {});
  const closed = once(child, "close"); closed.catch(() => {});
  const stream = readline.createInterface({input:child.stdout})[Symbol.asyncIterator]();
  async function response() {
    let alarm;
    try {
      const row = await Promise.race([stream.next(),new Promise((_,no) => {
        alarm=setTimeout(()=>no(Error("Sin respuesta del motor sintético")),10000);
      })]);
      if (row.done) throw Error("El motor sintético se cerró antes de tiempo");
      return JSON.parse(row.value);
    } finally {clearTimeout(alarm);}
  }
  try {
    const {port,key} = await response(), origin = "http://127.0.0.1:"+port;
    const cmd = async val => { child.stdin.write(JSON.stringify(val)+"\n"); return response(); };
    async function issue(action) {
      const res = await fetch(origin+"/api/overlay-obs/link", {
        method:"POST", headers:{"X-ChosToken":key,"Content-Type":"application/json"},
        body:JSON.stringify({action,...scope}), signal:AbortSignal.timeout(6000),
      });
      assert.equal(res.status,200,"Emisión de enlace");
      return (await res.json()).capability;
    }
    await fn({origin, key, cmd, issue});
  } finally {
    child.stdin.end('"stop"\n');
    const kill = setTimeout(()=>child.kill(),2000);
    try {await closed;} finally {clearTimeout(kill);}
  }
}
async function runCase(browser, mode, n, check) {
  let result;
  await fixture(async ({origin,key,cmd,issue})=>{
    const contexts=[],pages=[],sessions=[],errors=[];
    try {
      const cap = await issue("ensure");
      const source = origin+"/overlay-obs?"+srcQuery+"#"+cap;
      async function pageAt(url) {
        const c = await browser.newContext({locale:"en-US", viewport:{width:980,height:800}});
        contexts.push(c);
        await c.route("**/*",route => new URL(route.request().url()).origin === origin
          ? route.continue() : route.abort());
        const p=await c.newPage(); pages.push(p);
        p.on("pageerror",err=>errors.push(err.name)); // nunca imprimir contenido o enlaces privados
        const s = await c.newCDPSession(p); sessions.push(s); await s.send("Performance.enable");
        await p.goto(url,{waitUntil:"domcontentloaded",timeout:10000});
        return p;
      }
      const card = "#obs-output .overlay-card:not(.is-leaving)";
      async function number(p,value) {
        await p.waitForFunction(({sel,value})=>{
          const el=document.querySelector(sel);
          return el && Number(el.querySelector(".overlay-count strong")?.textContent.replace(/\D/g,""))===value;
        },{sel:card,value},{timeout:13000});
      }
      if(mode.startsWith("obs")) {
        // Contextos separados: simulan fuentes, no el límite de conexiones de pestañas del mismo origen.
        for(let i=0;i<n;++i) {
          const p=await pageAt(source);
          await number(p,123);
        }
      } else if(mode==="panel" || mode==="preview-cerrada") {
        const p=await pageAt(origin+"/#"+key);
        await p.locator("#content:not([hidden])").waitFor();
        if(mode==="preview-cerrada") {
          await p.locator("#prefsOpen").click();
          await p.locator('[data-jump="streaming"]').click();
          await p.locator("#prefOverlayOpen").click();
          await p.frameLocator("#prefsOverlayFrame").locator(".overlay-card").first().waitFor();
          await p.locator("#prefsOverlayBack").click();
        }
      }
      // Dejar que terminen la carga y la primera petición de espera.
      await sleep(250);
      async function metricsNow() {
        let task=0, script=0;
        for(const s of sessions) {
          const rows=(await s.send("Performance.getMetrics")).metrics;
          for(const row of rows) {
            if(row.name==="TaskDuration") task+=row.value;
            if(row.name==="ScriptDuration") script+=row.value;
          }
        }
        return {task,script};
      }
      const a = await cmd("stats"), c0=await metricsNow(), t0=performance.now();
      if(mode==="bandeja") {
        const r=await fetch(origin+"/api/usage?compact=1",{headers:{"X-ChosToken":key},signal:AbortSignal.timeout(6000)});
        assert.equal(r.status,200); assert.ok(Array.isArray((await r.json()).bar));
      }
      await sleep(windowMs);
      const b=await cmd("stats"), c1=await metricsNow(), wall=performance.now()-t0;
      const before=performance.now();
      await cmd(567);
      let latency=null;
      if(mode.startsWith("obs")) {
        // La primera fuente debe recibir la publicación aunque haya más clientes que plazas.
        // Las otras pueden recibir 429/reintentar: medimos saturación aparte y no exigimos simultaneidad.
        await number(pages[0],567); latency=Math.round(performance.now()-before);
        // No confundir "antes de 5 s" con un retardo de 1 s: no se acepta un cambio inmediato.
        if(check && n===1) {
          assert.ok(latency>=800, "La tarjeta se pintó sin el retardo solicitado");
          // La espera number() sí tiene plazo: detecta una regresión al temporizador anterior
          // de 20 s sin hacer fallar un CI cargado por superar un percentil de producción.
          await cmd("stale");
          await pages[0].locator(card+'[data-status="stale"]').waitFor({timeout:5000});
          await cmd(789); await number(pages[0],789);
          await pages[0].locator(card+'[data-status="ok"]').waitFor({timeout:5000});
          // Un fallo de transporte conserva el último dato como antiguo y se recupera.
          let disconnected = false;
          const p = pages[0], matches = "**/api/overlay-obs/feed*";
          await p.route(matches, route => {
            if (disconnected) return route.continue();
            disconnected = true; return route.fulfill({status:503,body:"no disponible"});
          });
          await cmd(793);
          await p.locator(card+'[data-status="stale"]').waitFor({timeout:5000});
          await number(p,793);
          await p.locator(card+'[data-status="ok"]').waitFor({timeout:5000});
          assert.ok(disconnected);
          await issue("rotate");
          await pages[0].locator(card+'[data-status="noLink"]').waitFor({timeout:5000});
          assert.ok(!(await pages[0].locator(card).innerText()).includes("793"));
        }
      }
      // Despertar una espera que haya quedado colgada en una preview cerrada.
      if(mode==="preview-cerrada") await sleep(1400);
      const end=await cmd("stats");
      const scheduled=1+(check && mode.startsWith("obs") && n===1 ? 2:0);
      // En un muestreo corto (< cadencia 45/60 s) está prohibido iniciar recolecciones extra.
      if(windowMs<15000 && (mode.startsWith("obs") || mode==="reposo"))
        assert.equal(end.collect-a.collect,scheduled,"La fuente generó recolecciones adicionales");
      assert.deepEqual(errors,[]);
      result={escenario:mode,fuentes:n,python:b.python,muestraMs:Math.round(wall),
        cpuMotorMs:+(b.cpuMs-a.cpuMs).toFixed(2),picoRSSMotorMiB:b.peakRssBytes===null?null:+(b.peakRssBytes/1048576).toFixed(2),
        tareaRendererMs:+((c1.task-c0.task)*1000).toFixed(2),jsRendererMs:+((c1.script-c0.script)*1000).toFixed(2),
        hilosMotor:b.threads,lecturasMotor:end.collect-a.collect,solicitudesFeedEnReposo:b.feed-a.feed,
        solicitudesFeedTrasPublicar:end.feed-b.feed,latenciaMs:latency};
      const budget=process.env.CHOSTOKEN_IDLE_CPU_MS;
      if(budget && mode==="reposo") assert.ok(result.cpuMotorMs<=numeric("CHOSTOKEN_IDLE_CPU_MS",0),"Se superó el presupuesto de CPU acordado");
    } finally {await Promise.all(contexts.map(c=>c.close()));}
  });
  return result;
}
(async()=>{
  const check=process.argv.includes("--check");
  const browser=await chromium.launch({headless:true,
    ...(process.env.CHOSTOKEN_CHROMIUM ? {executablePath:process.env.CHOSTOKEN_CHROMIUM}:{}),
    args:["--disable-background-networking","--disable-component-update","--no-proxy-server",
          "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost"]});
  try {
    const scenarios = check ? [["obs",1]] :
      [["reposo",0],["bandeja",0],["panel",0],["preview-cerrada",0],["obs",1],["obs",4],["obs",9]];
    const results=[];
    for(const [mode,n] of scenarios) results.push(await runCase(browser,mode,n,check));
    console.log(JSON.stringify({os:process.platform,arch:process.arch,chromium:browser.version(),
      historial:"2048 filas históricas + 1 de hoy, sin proveedores ni procesos nativos",resultados:results},null,2));
  } finally {await browser.close();}
})().catch(err=>{
  // Playwright incluye URL y fragmento en algunos errores de navegación.
  console.error(String(err.stack||err).replace(/(?:#[\w-]{20,}|[0-9a-f]{64})/gi,"[omitido]"));process.exitCode=1;
});
