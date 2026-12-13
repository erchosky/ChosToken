// ChosToken para Windows. La ventana y el área de notificación son de WinForms.
using System;
using System.IO;
using System.Drawing;
using System.Diagnostics;
using System.Windows.Forms;
using System.Threading.Tasks;
using System.Net.Http;
using System.Web.Script.Serialization;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Web.WebView2.Core;

[assembly: System.Reflection.AssemblyTitle("ChosToken")]
[assembly: System.Reflection.AssemblyProduct("ChosToken")]
[assembly: System.Reflection.AssemblyVersion("1.0.0.0")]

sealed class ChosToken : Form
{
    readonly string folder = AppDomain.CurrentDomain.BaseDirectory;
    readonly string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "ChosToken");
    readonly NotifyIcon tray = new NotifyIcon();
    readonly Timer timer = new Timer { Interval = 125000 };
    readonly HttpClient http = new HttpClient(new HttpClientHandler { UseProxy = false }) { Timeout = TimeSpan.FromSeconds(6) };
    readonly Label message = new Label { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter, Text = "Abriendo ChosToken…" };
    WebView2 web;
    Process engine;
    Uri address;
    bool exiting, refreshing, pending, browser;
    int failures;

    [STAThread]
    static void Main()
    {
        bool first;
        using (var single = new System.Threading.Mutex(true, @"Local\ChosToken-Desktop", out first))
        {
            if (!first) { MessageBox.Show("ChosToken ya está abierto en el área de notificación.", "ChosToken"); return; }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new ChosToken());
        }
    }

    ChosToken()
    {
        Text = "ChosToken";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        var bounds = Screen.PrimaryScreen.WorkingArea;
        Size = new Size(Math.Min(bounds.Width - 40, 1380), Math.Min(bounds.Height - 40, 900));
        BackColor = Color.FromArgb(13, 15, 21);
        ForeColor = Color.White;
        Controls.Add(message);
        var menu = new ContextMenuStrip();
        menu.Items.Add("Abrir ChosToken", null, (s,e) => OpenPanel());
        menu.Items.Add("Actualizar ahora", null, (s,e) => RefreshUsage(true));
        menu.Items.Add("Abrir datos locales", null, (s,e) => { if (Directory.Exists(data)) Process.Start("explorer.exe", "\"" + data + "\""); });
        menu.Items.Add("Salir", null, (s,e) => { exiting = true; Close(); });
        tray.Icon = Icon;
        tray.Text = "ChosToken";
        tray.ContextMenuStrip = menu;
        tray.MouseClick += (s,e) => { if (e.Button == MouseButtons.Left) OpenPanel(); };
        tray.Visible = true;
        Shown += (s,e) => StartEngine();
        timer.Tick += (s,e) => RefreshUsage(false);
        timer.Start();
    }

    void OpenPanel()
    {
        if (browser && address != null) { Process.Start(address.AbsoluteUri); return; }
        Show();
        WindowState = FormWindowState.Normal;
        Activate();
        if (web != null && web.CoreWebView2 != null) {
            web.CoreWebView2.Resume();
            web.ExecuteScriptAsync("window.setPanelOpen && setPanelOpen(true)");
        }
    }

    async void StartEngine()
    {
        if (exiting || engine != null) return;
        var child = new Process();
        try {
            Directory.CreateDirectory(data);
            var info = new ProcessStartInfo(Path.Combine(folder, "motor", "python.exe"),
                "-B -s -S ai_usage.py --no-open --parent-stdin --port 0") {
                WorkingDirectory = folder, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true
            };
            info.EnvironmentVariables["CHOSTOKEN_DATA"] = data;
            child.StartInfo = info;
            engine = child;
            child.Start();
            child.EnableRaisingEvents = true;
            child.Exited += (s,e) => { if (!exiting && IsHandleCreated) BeginInvoke(new Action(() => Recover(child))); };
            var read = child.StandardOutput.ReadLineAsync();
            if (await Task.WhenAny(read, Task.Delay(15000)) != read) throw new TimeoutException();
            if (engine != child || exiting) return;
            var url = new Uri(await read);
            if (url.Scheme != "http" || url.Host != "127.0.0.1") throw new InvalidDataException();
            address = url;
            RefreshUsage(false);
            await Display(url);
        } catch { Recover(child); }
    }

    async Task Display(Uri url)
    {
        try {
            if (web == null) {
                web = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor };
                Controls.Add(web);
                var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(data, "WebView"));
                await web.EnsureCoreWebView2Async(env);
                web.CoreWebView2.NavigationStarting += (s,e) => {
                    Uri dest;
                    e.Cancel = !Uri.TryCreate(e.Uri, UriKind.Absolute, out dest) || address == null ||
                               dest.GetLeftPart(UriPartial.Authority) != address.GetLeftPart(UriPartial.Authority);
                };
                web.CoreWebView2.NewWindowRequested += (s,e) => { e.Handled = true; };
            }
            if (address != url || exiting) return;
            web.Source = url;
            web.BringToFront();
        } catch {
            if (exiting) return;
            browser = true;
            message.Text = "WebView2 no está disponible. Se abrirá el navegador predeterminado.";
            message.BringToFront();
            Process.Start(url.AbsoluteUri);
            Hide();
        }
    }

    async void Recover(Process child)
    {
        if (exiting || child != engine) return;
        address = null;
        engine = null;
        try { child.StandardInput.Close(); } catch { }
        child.Dispose();
        tray.Text = "ChosToken · Reconectando";
        message.Text = "Motor desconectado. Volviendo a intentarlo…";
        message.BringToFront();
        await Task.Delay(Math.Min(30000, 1000 << Math.Min(++failures, 5)));
        StartEngine();
    }

    async void RefreshUsage(bool force)
    {
        pending |= force;
        if (refreshing || address == null || exiting) return;
        refreshing = true;
        var url = address;
        var child = engine;
        try {
            var path = "api/usage?bar=1" + (pending ? "&refresh=1" : "");
            pending = false;
            using (var request = new HttpRequestMessage(HttpMethod.Get, new Uri(url, path))) {
                request.Headers.Add("X-ChosToken", "1");
                using (var reply = await http.SendAsync(request)) {
                    if (url != address || exiting) return;
                    reply.EnsureSuccessStatusCode();
                    bool loading = reply.StatusCode == System.Net.HttpStatusCode.Accepted;
                    if (!loading) {
                        var rows = new JavaScriptSerializer().Deserialize<Quota[]>(await reply.Content.ReadAsStringAsync());
                        Quota lowest = null;
                        foreach (var row in rows)
                            if (!row.offline && !row.stale && (lowest == null || row.remaining < lowest.remaining)) lowest = row;
                        string text = "ChosToken · " + (lowest == null ? "Sin cuotas actuales" :
                            lowest.remaining.ToString("0.#") + "% disponible · " + lowest.name);
                        tray.Text = text.Substring(0, Math.Min(63, text.Length));
                    }
                    failures = 0;
                    if (loading || reply.Headers.Contains("X-ChosToken-Updating")) {
                        await Task.Delay(2000);
                        pendingPoll = true;
                    } else if (Visible && web != null && web.CoreWebView2 != null) {
                        _ = web.ExecuteScriptAsync("window.load && void load(false)");
                    }
                }
            }
        } catch { Recover(child); }
        finally {
            refreshing = false;
            if (pending || pendingPoll) { pendingPoll = false; RefreshUsage(false); }
        }
    }

    bool pendingPoll;
    public sealed class Quota {
        public string name { get; set; }
        public bool offline { get; set; }
        public bool stale { get; set; }
        public double remaining { get; set; }
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (!exiting && e.CloseReason == CloseReason.UserClosing) {
            e.Cancel = true;
            Hide();
            if (web != null && web.CoreWebView2 != null) {
                web.ExecuteScriptAsync("window.setPanelOpen && setPanelOpen(false)");
                web.CoreWebView2.TrySuspendAsync();
            }
            return;
        }
        exiting = true;
        timer.Dispose();
        tray.Dispose();
        http.Dispose();
        if (engine != null) {
            try { engine.StandardInput.Close(); } catch { }
            engine.Dispose();
        }
        base.OnFormClosing(e);
    }
}
