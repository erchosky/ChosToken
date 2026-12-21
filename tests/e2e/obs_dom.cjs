// Solo desarrollo/CI. Chromium intercepta todas las rutas; ningún proceso instalado ni dato personal.
async function main(){
  const {chromium}=require(process.env.CHOSTOKEN_PLAYWRIGHT_MODULE || "playwright-core");
  const path=require("node:path"), fs=require("node:fs/promises"), assert=require("node:assert/strict");
  const root=path.resolve(process.env.CHOSTOKEN_TEST_ROOT || path.join(__dirname,"../.."));
  const origin="http://127.0.0.1:18088";
  const assets=new Map([["/overlay-obs","web/obs/source.html"],["/web/obs/overlay.css","web/obs/overlay.css"],
    ["/web/obs/overlay.js","web/obs/overlay.js"],["/web/obs/strings.js","web/obs/strings.js"],
    ["/web/js/presentation.js","web/js/presentation.js"]]);
  const browser=await chromium.launch({headless:true,...(process.env.CHOSTOKEN_CHROMIUM?{executablePath:process.env.CHOSTOKEN_CHROMIUM}:{})});
  try {
    const page=await browser.newPage({reducedMotion:"no-preference"}),errors=[];
    page.on("pageerror",err=>errors.push(err.message));
    await page.route("**/*",async route=>{
      const url=new URL(route.request().url()), name=assets.get(url.pathname);
      if(url.origin!==origin || !name){errors.push("Recurso ajeno a la fuente: "+url.pathname);return route.abort();}
      let source=await fs.readFile(path.join(root,name),"utf8");
      // Instrumentación exclusivamente del test: sin modificar el módulo en disco o en el paquete real.
      if(name==="web/obs/overlay.js")source+="\nwindow.entregarInstantaneaSintetica=applySnapshot;";
      return route.fulfill({contentType:name.endsWith(".js")?"text/javascript":name.endsWith(".css")?"text/css":"text/html",body:source});
    });
    await page.addInitScript(()=>{
      let revision=1, value=42;const pending=new Set();window.lecturasPrueba=0;
      const view=()=>({revision:String(revision),status:"ok",tools:{codex:{status:"ok",tokens:value}}});
      window.publicarPrueba=n=>{value=n;revision++;for(const reply of [...pending])reply();};
      window.fetch=(input,init)=>{
        const u=new URL(input,location.href);
        if(u.pathname!=="/api/overlay-obs/feed")throw Error("La fuente pidió una ruta inesperada");
        window.lecturasPrueba++;
        if(u.searchParams.get("after")!==String(revision))return Promise.resolve(Response.json(view()));
        return new Promise((ok,no)=>{
          const finish=()=>{pending.delete(finish);init.signal.removeEventListener("abort",stop);ok(Response.json(view()));};
          const stop=()=>{pending.delete(finish);no(new DOMException("Aborted","AbortError"));};
          pending.add(finish);init.signal.addEventListener("abort",stop,{once:true});
        });
      };
    });
    await page.goto(origin+"/overlay-obs?vista=obs&modo=fijo&herramientas=codex&metricas=tokens&lang=en#"+"d".repeat(64));
    const number=page.locator("[data-count=tokens] strong");
    await number.filter({hasText:"42"}).waitFor();
    assert.deepEqual(await page.evaluate(()=>{
      const old=document.querySelector(".overlay-card"),obs=new MutationObserver(()=>{});
      obs.observe(old.parentNode,{childList:true,attributes:true,characterData:true,subtree:true});
      for(let i=0;i<100;i++)window.entregarInstantaneaSintetica({status:"ok",revision:String(i+20),tools:{codex:{status:"ok",tokens:42},claude:{tokens:i}}});
      const result=[old===document.querySelector(".overlay-card"),obs.takeRecords().length];obs.disconnect();return result;
    }),[true,0]);
    await page.waitForFunction(()=>window.lecturasPrueba>=2);
    const lag=await page.evaluate(()=>new Promise((resolve,reject)=>{
      const node=document.querySelector("[data-count=tokens] strong"),start=performance.now();
      const timer=setTimeout(()=>{ob.disconnect();reject(Error("No ha llegado el valor nuevo"));},5000);
      const ob=new MutationObserver(()=>{if(node.textContent==="53"){clearTimeout(timer);ob.disconnect();resolve(performance.now()-start);}});
      ob.observe(node,{subtree:true,characterData:true,childList:true});
      window.publicarPrueba(53);
    }));
    assert.ok(lag>=850 && lag<5000,"El pintado debe seguir a una publicación real, no a un reloj ciego.");
    const hidden=await page.evaluate(()=>{
      window.dispatchEvent(new CustomEvent("obsSourceVisibleChanged",{detail:{visible:false}}));
      const n=window.lecturasPrueba;
      window.publicarPrueba(71);
      return n;
    });
    await page.waitForTimeout(1250);
    assert.deepEqual(await page.evaluate(()=>[window.lecturasPrueba,document.querySelectorAll(".overlay-card").length]),[hidden,0]);
    await page.evaluate(()=>window.dispatchEvent(new CustomEvent("obsSourceVisibleChanged",{detail:{visible:true}})));
    await number.filter({hasText:"71"}).waitFor();
    await page.goto(origin+"/overlay-obs?vista=obs&herramientas=claude,codex&metricas=tokens&segundos=5&lang=en#"+"d".repeat(64));
    const transition=await page.evaluate(()=>new Promise((resolve,reject)=>{
      const host=document.querySelector("#obs-output"),timer=setTimeout(()=>{obs.disconnect();reject(Error("No hubo transición"));},8500);
      const obs=new MutationObserver(()=>{
        const incoming=host.querySelector(".is-entering:not(.is-leaving)"),old=host.querySelector(".is-leaving");
        if(!old||incoming?.dataset.tool!=="codex")return;
        obs.disconnect();clearTimeout(timer);
        window.entregarInstantaneaSintetica({status:"ok",tools:{codex:{tokens:129,status:"ok"}}});
        const kept=old.isConnected&&incoming.isConnected&&incoming.querySelector("[data-count=tokens] strong").textContent==="129";
        setTimeout(()=>resolve([kept,!old.isConnected,host.children.length]),600);
      });obs.observe(host,{childList:true});
    }));
    assert.deepEqual(transition,[true,true,1]);
    // Con la medida que recomienda el configurador, ninguna tarjeta se corta ni se monta sobre otra.
    const strings=await fs.readFile(path.join(root,"web/obs/strings.js"),"utf8");
    const advised=key=>{const m=strings.match(new RegExp(`"${key}": "[^"]*?(\\d+) × (\\d+) px"`));assert.ok(m,key);return {width:+m[1],height:+m[2]};};
    for(const [mode,key] of [["fijo","obs.sourceSize"],["fila","obs.rowSize"]])for(const scale of ["sm","md","lg"])for(const compact of ["0","1"]){
      const size=advised(key+(scale==="lg"?"Large":""));
      await page.setViewportSize(size);
      await page.goto(`${origin}/overlay-obs?vista=obs&modo=${mode}&herramientas=claude,codex,antigravity&metricas=short,weekly,tokens,api,reset,model,limit&moneda=USD&escala=${scale}&compacto=${compact}&lang=es#${"d".repeat(64)}`);
      const boxes=await page.evaluate(()=>{
        const q=n=>({remaining:n,resetsAt:new Date(Date.now()+3e8).toISOString()});
        const tool={status:"ok",tokens:1234567890,apiUsd:1234.56,short:q(38),weekly:q(17),model:"GPT-5.5 Codex",limit:{reached:false}};
        window.entregarInstantaneaSintetica({status:"ok",revision:"medidas",tools:{claude:tool,codex:tool,antigravity:tool}});
        // El recorte puede hacerlo la ventana o la propia fila.
        const row=document.querySelector(".overlay-row")?.getBoundingClientRect();
        return [...document.querySelectorAll(".overlay-card")].map(c=>{const r=c.getBoundingClientRect();
          return {left:r.left,right:r.right,bottom:r.bottom,maxRight:Math.min(innerWidth,row?.right??Infinity),maxBottom:Math.min(innerHeight,row?.bottom??Infinity)};});
      });
      const label=`${mode} ${scale} compacto=${compact} ${JSON.stringify(boxes)}`;
      assert.equal(boxes.length,mode==="fila"?3:1,label);
      boxes.forEach((b,i)=>assert.ok(b.right<=b.maxRight+1&&b.bottom<=b.maxBottom+1&&(!i||b.left>=boxes[i-1].right),label));
    }
    assert.deepEqual(errors,[]);
    console.log(`OBS DOM OK: 100 publicaciones sin repintado, actualización ${Math.round(lag)} ms, cero lecturas oculta, relevo intacto, medidas recomendadas sin cortes.`);
  } finally {await browser.close();}
}
main().catch(error=>{console.error(error.message);process.exitCode=1;});
