"""Regresiones de carga y reposo del panel sobre el motor E2E sintético."""
from urllib.parse import urlsplit


def check_panel_perf(browser, base, token):
    context = browser.new_context(viewport={"width": 920, "height": 720}, reduced_motion="no-preference")
    try:
        page = context.new_page()
        paths = []
        page.on("request", lambda r: paths.append(urlsplit(r.url).path))
        page.add_init_script("""(() => {
            const orig = window.setInterval.bind(window), clear = window.clearInterval.bind(window);
            const rotations = new Set();
            window.__rotations = () => rotations.size;
            window.setInterval = (f, ms, ...args) => {
                const id = orig(f, ms, ...args); if (ms === 12000) rotations.add(id); return id;
            };
            window.clearInterval = id => { rotations.delete(id); clear(id); };
        })()""")
        page.goto(base + "?embed=1#" + token)
        page.wait_for_selector("#tiles .tile")
        assert "/api/usage-profile" not in paths and "/api/perfil" not in paths
        assert "/web/js/profile.js" not in paths and "/web/js/profile-export.js" not in paths
        assert page.evaluate("window.__rotations()") == 0
        assert page.evaluate("""async () => {
            const { state } = await import('/web/js/state.js');
            return Number.isSafeInteger(state.data.profileRevision) && !state.data.profile;
        }""")
        page.locator('nav a[href="#perfil"]').click()
        page.wait_for_function("document.getElementById('pfTotal').textContent.trim().length > 0")
        assert paths.count("/api/usage-profile") == 1
        assert paths.count("/web/js/profile.js") == 1 and paths.count("/web/js/profile-export.js") == 1
        assert page.evaluate("window.__rotations()") == 1
        page.locator("#pfActivityTab").click()
        assert page.evaluate("window.__rotations()") == 0
        page.locator("#pfUsageTab").click()
        assert page.evaluate("window.__rotations()") == 1
        page.evaluate("window.setPanelOpen(false)")
        assert page.evaluate("window.__rotations()") == 0
        count = paths.count("/api/usage")
        assert not page.evaluate("window.load(false)")
        assert not page.evaluate("window.load(true)")
        assert paths.count("/api/usage") == count
        page.evaluate("window.setPanelOpen(true)")
        page.wait_for_function("window.__rotations() === 1")
        page.locator('nav a[href="#resumen"]').click()
        # El clic cambia el fragmento inmediatamente; la vista cambia en el evento
        # hashchange. Esperar la navegación, no el contador que queremos comprobar.
        page.locator('nav a[href="#resumen"][aria-current="page"]').wait_for(state="visible")
        assert page.evaluate("window.__rotations()") == 0

        # Años de histórico: no perder los extremos de familias ni de capas,
        # ni sacrificar la resolución de teclado, la tabla o los totales.
        result = page.evaluate("""async () => {
            const {chartIndices, renderChart, renderChartTable} = await import('/web/js/charts.js');
            const {state, dateKey} = await import('/web/js/state.js');
            const n = 1095, dt = new Date(state.data.refreshedAt);
            dt.setHours(12,0,0,0); dt.setDate(dt.getDate() - n + 1);
            const ds = [];
            for (let i=0; i<n; i++,dt.setDate(dt.getDate()+1)) {
                ds.push({date:dateKey(dt),providers:['a','b','c'].map((provider,j) => ({
                    provider,tokens:100+(i*(j+7)%31) + (i===550 && j===1 ? 99999 : 0)
                }))});
            }
            state.data.spend = {days:ds,providers:[]}; state.period='all';
            renderChart(); renderChartTable();
            const sum = ds.reduce((s,d) => s+d.providers.reduce((s,v)=>s+v.tokens,0),0);
            const indices = chartIndices(state.chart.days,3,200);
            const days = state.chart.days, fam = 3;
            const buckets = Math.floor((200-2)/(2*(2*fam-1)));
            let extrema = true;
            for (let b=0;b<buckets;b++) {
                const start=Math.floor(b*n/buckets), end=Math.floor((b+1)*n/buckets);
                for (let j=0;j<fam;j++) for (const stacked of [false,true]) {
                    const get = d => stacked ? d.values.slice(j).reduce((a,c)=>a+c,0) : d.values[j];
                    const exact=days.slice(start,end).map(get);
                    const sample=indices.filter(i=>i>=start && i<end).map(i=>get(days[i]));
                    extrema &&= Math.max(...exact)===Math.max(...sample) && Math.min(...exact)===Math.min(...sample);
                }
            }
            return [indices[0], indices.at(-1), indices.includes(550), indices.length<=200, extrema,
                state.chart.total===sum, document.querySelectorAll('#graphRows tr').length,
                document.querySelector('#plot').getAttribute('aria-valuemax')];
        }""")
        assert result == [0, 1094, True, True, True, True, 1095, "1095"], result
    finally:
        context.close()
