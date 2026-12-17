// ChosToken para Windows. La ventana y el área de notificación son de WinForms.
using System;
using System.IO;
using System.Text;
using System.Drawing;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using System.Threading.Tasks;
using System.Net.Http;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Web.WebView2.Core;

[assembly: System.Reflection.AssemblyTitle("ChosToken")]
[assembly: System.Reflection.AssemblyProduct("ChosToken")]
[assembly: System.Reflection.AssemblyVersion("1.0.0.0")]

sealed class ChosToken : Form
{
    const string RunRegistryPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
    const string RunValueName = "ChosToken";
    const long MaxLogBytes = 256 * 1024;
    const int WebRecoveryWindowSeconds = 60;

    readonly string folder = AppDomain.CurrentDomain.BaseDirectory;
    readonly string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "ChosToken");
    readonly object logLock = new object();
    readonly NotifyIcon tray = new NotifyIcon();
    readonly Timer timer = new Timer { Interval = 125000 };
    readonly HttpClient http = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false }) { Timeout = TimeSpan.FromSeconds(15) };
    readonly Label message = new Label { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter, Text = "Abriendo ChosToken…" };
    readonly Button openBrowser = new Button { Dock = DockStyle.Bottom, Height = 42, Text = "Abrir en el navegador", Visible = false };
    readonly IntPtr jobHandle;
    readonly string buildLabel;
    WebView2 web;
    Process engine;
    Uri address;
    bool exiting, refreshing, pending, pendingPoll, browser;
    int failures, pollFailures;
    long lastWebRecovery;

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
        jobHandle = CreateKillOnCloseJob();
        buildLabel = ReadBuildLabel(folder);
        Text = "ChosToken · " + buildLabel;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        var bounds = Screen.PrimaryScreen.WorkingArea;
        Size = new Size(Math.Min(bounds.Width - 40, 1380), Math.Min(bounds.Height - 40, 900));
        BackColor = Color.FromArgb(13, 15, 21);
        ForeColor = Color.White;
        Controls.Add(message);
        Controls.Add(openBrowser);
        openBrowser.Click += (s, e) => OpenFallbackBrowser();
        var menu = new ContextMenuStrip();
        menu.Items.Add("Abrir ChosToken", null, (s, e) => OpenPanel());
        menu.Items.Add("Actualizar ahora", null, (s, e) => RefreshUsage(true));
        menu.Items.Add("Abrir datos locales", null, (s, e) => OpenDataFolder());
        menu.Items.Add("Acerca de ChosToken", null, (s, e) =>
            MessageBox.Show(this, buildLabel, "Acerca de ChosToken", MessageBoxButtons.OK, MessageBoxIcon.Information));
        menu.Items.Add(new ToolStripSeparator());
        var autostart = new ToolStripMenuItem("Abrir al iniciar sesión");
        autostart.CheckOnClick = false;
        autostart.Checked = IsAutoStartEnabled();
        autostart.Click += (s, e) => { ToggleAutoStart(autostart); };
        menu.Items.Add(autostart);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Salir", null, (s, e) => { exiting = true; Close(); });
        tray.Icon = Icon;
        tray.Text = "ChosToken";
        tray.ContextMenuStrip = menu;
        tray.MouseClick += (s, e) => { if (e.Button == MouseButtons.Left) OpenPanel(); };
        tray.Visible = true;
        Shown += (s, e) => StartEngine();
        timer.Tick += (s, e) => RefreshUsage(false);
        timer.Start();
    }

    static void Forget(Task task) { }

    void OpenDataFolder()
    {
        try {
            Directory.CreateDirectory(data);
            Process.Start("explorer.exe", "\"" + data + "\"");
        } catch { }
    }

    static string ReadBuildLabel(string appFolder)
    {
        try {
            var manifest = new FileInfo(Path.Combine(appFolder, "build-info.json"));
            if (manifest.Exists && manifest.Length <= 4096) {
                var info = new JavaScriptSerializer().Deserialize<BuildInfo>(File.ReadAllText(manifest.FullName, Encoding.UTF8));
                if (info != null && Regex.IsMatch(info.version ?? "", @"\A[0-9][A-Za-z0-9.+-]{0,23}\z")) {
                    var revision = Regex.IsMatch(info.revision ?? "", @"\A[0-9a-f]{7,64}\z")
                        ? " · revisión " + info.revision.Substring(0, Math.Min(12, info.revision.Length)) : "";
                    var source = Regex.IsMatch(info.sourceHash ?? "", @"\A[0-9a-f]{64}\z")
                        ? " · fuentes SHA-256 " + info.sourceHash.Substring(0, 12) : "";
                    if (revision.Length != 0 || source.Length != 0)
                        return "v" + info.version + revision + source;
                }
            }
        } catch { }
        try {
            using (var stream = File.OpenRead(Path.Combine(appFolder, "ai_usage.py")))
            using (var sha = SHA256.Create()) {
                var hash = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
                return "compilación sin revisión · motor SHA-256 " + hash.Substring(0, 12);
            }
        } catch { return "compilación sin identificar"; }
    }

    public sealed class BuildInfo
    {
        public string version { get; set; }
        public string revision { get; set; }
        public string sourceHash { get; set; }
    }

    bool TryOpenExternal(Uri url)
    {
        try {
            using (var opened = Process.Start(new ProcessStartInfo(url.AbsoluteUri) { UseShellExecute = true })) { }
            return true;
        } catch {
            return false;
        }
    }

    void OpenFallbackBrowser()
    {
        var url = address;
        if (!browser || url == null || exiting) return;
        if (TryOpenExternal(url)) {
            Hide();
            return;
        }
        // La dirección lleva una capacidad temporal: no mostrarla, copiarla ni registrarla.
        message.Text = "No se pudo abrir el navegador predeterminado. Comprueba su configuración y vuelve a intentarlo.";
        Show();
        WindowState = FormWindowState.Normal;
        Activate();
        message.BringToFront();
        openBrowser.BringToFront();
    }

    bool IsAutoStartEnabled()
    {
        try {
            using (var key = Registry.CurrentUser.OpenSubKey(RunRegistryPath, false)) {
                var value = key == null ? null : key.GetValue(RunValueName) as string;
                if (string.IsNullOrEmpty(value)) return false;
                var expected = "\"" + Application.ExecutablePath + "\"";
                return string.Equals(value.Trim(), expected, StringComparison.OrdinalIgnoreCase)
                    || string.Equals(value.Trim(), Application.ExecutablePath, StringComparison.OrdinalIgnoreCase);
            }
        } catch { return false; }
    }

    void ToggleAutoStart(ToolStripMenuItem item)
    {
        try {
            using (var key = Registry.CurrentUser.OpenSubKey(RunRegistryPath, true)) {
                if (key == null) return;
                if (IsAutoStartEnabled()) {
                    key.DeleteValue(RunValueName, false);
                    item.Checked = false;
                } else {
                    key.SetValue(RunValueName, "\"" + Application.ExecutablePath + "\"");
                    item.Checked = true;
                }
            }
        } catch {
            MessageBox.Show("No se pudo cambiar el inicio automático en Windows.", "ChosToken");
        }
    }

    void LogErrorLine(string line)
    {
        if (string.IsNullOrWhiteSpace(line)) return;
        lock (logLock) {
            try {
                Directory.CreateDirectory(data);
                var logPath = Path.Combine(data, "motor.log");
                if (File.Exists(logPath) && new FileInfo(logPath).Length > MaxLogBytes) {
                    var backup = logPath + ".old";
                    if (File.Exists(backup)) File.Delete(backup);
                    File.Move(logPath, backup);
                }
                File.AppendAllText(logPath, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") + line + Environment.NewLine, Encoding.UTF8);
            } catch { }
        }
    }

    void OpenPanel()
    {
        if (browser && address != null) { OpenFallbackBrowser(); return; }
        Show();
        WindowState = FormWindowState.Normal;
        Activate();
        if (web != null && web.CoreWebView2 != null) {
            web.CoreWebView2.Resume();
            Forget(web.ExecuteScriptAsync("window.setPanelOpen && setPanelOpen(true)"));
        }
    }

    string EngineExecutable()
    {
        // pythonw.exe usa subsistema GUI: nunca parpadea una ventana CMD en Windows.
        var gui = Path.Combine(folder, "motor", "pythonw.exe");
        if (File.Exists(gui)) return gui;
        return Path.Combine(folder, "motor", "python.exe");
    }

    static bool TryReadEngineAddress(string line, out Uri url)
    {
        url = null;
        if (string.IsNullOrWhiteSpace(line)) return false;
        var addressLine = line.Trim();
        return Regex.IsMatch(addressLine, @"\Ahttp://127\.0\.0\.1:[1-9][0-9]{0,4}/#[0-9a-f]{64}\z")
            && Uri.TryCreate(addressLine, UriKind.Absolute, out url) && url.Port > 0;
    }

    async void StartEngine()
    {
        if (exiting || engine != null) return;
        var child = new Process();
        try {
            Directory.CreateDirectory(data);
            var info = new ProcessStartInfo(EngineExecutable(),
                "-B -s -S ai_usage.py --no-open --parent-stdin --port 0") {
                WorkingDirectory = folder,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            info.EnvironmentVariables["CHOSTOKEN_DATA"] = data;
            info.EnvironmentVariables["PYTHONUTF8"] = "1";
            info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            child.StartInfo = info;
            engine = child;
            child.Start();
            AttachToJob(jobHandle, child);
            child.EnableRaisingEvents = true;
            child.Exited += (s, e) => { if (!exiting && IsHandleCreated) BeginInvoke(new Action(() => Recover(child))); };
            // Consumir stderr sin persistir contenido que pueda incluir datos sensibles.
            Forget(DrainReader(child.StandardError, true));
            var read = child.StandardOutput.ReadLineAsync();
            if (await Task.WhenAny(read, Task.Delay(15000)) != read) throw new TimeoutException();
            if (engine != child || exiting) return;
            var line = await read;
            Uri url;
            if (!TryReadEngineAddress(line, out url)) throw new InvalidDataException();
            // Seguir drenando stdout por si algún aviso futuro intenta escribir en el pipe.
            Forget(DrainReader(child.StandardOutput, false));
            address = url;
            pollFailures = 0;
            RefreshUsage(false);
            await Display(url);
        } catch (Exception ex) {
            LogErrorLine("Error al arrancar el motor: " + ex.GetType().Name);
            Recover(child);
        }
    }

    async Task DrainReader(StreamReader reader, bool logToFile)
    {
        try {
            bool reported = false;
            while (await reader.ReadLineAsync().ConfigureAwait(false) != null) {
                if (logToFile && !reported) {
                    reported = true;
                    LogErrorLine("El motor emitió un aviso (detalle reservado).");
                }
            }
        } catch { }
    }

    void DisposeWebView()
    {
        var old = web;
        web = null;
        if (old == null) return;
        Controls.Remove(old);
        try { old.Dispose(); } catch (Exception ex) { LogErrorLine("Error al liberar el panel integrado: " + ex.GetType().Name); }
    }

    void UseBrowserFallback(Uri url, bool launchWhenVisible)
    {
        if (exiting || !ReferenceEquals(address, url)) return;
        browser = true;
        message.Text = "El panel integrado no está disponible. Puedes abrirlo en el navegador.";
        openBrowser.Visible = true;
        message.BringToFront();
        openBrowser.BringToFront();
        if (launchWhenVisible && Visible) OpenFallbackBrowser();
    }

    void OnWebProcessFailed(WebView2 stopped, CoreWebView2ProcessFailedKind kind)
    {
        if (kind != CoreWebView2ProcessFailedKind.BrowserProcessExited &&
            kind != CoreWebView2ProcessFailedKind.RenderProcessExited &&
            kind != CoreWebView2ProcessFailedKind.RenderProcessUnresponsive) return;
        if (exiting || !IsHandleCreated) return;
        try {
            BeginInvoke(new Action(() => {
                if (exiting || web != stopped || address == null) return;
                var url = address;
                var now = Stopwatch.GetTimestamp();
                var repeated = lastWebRecovery != 0 &&
                    now - lastWebRecovery < Stopwatch.Frequency * WebRecoveryWindowSeconds;
                DisposeWebView();
                LogErrorLine("Fallo del panel integrado: " + kind);
                if (repeated) {
                    UseBrowserFallback(url, false);
                } else {
                    lastWebRecovery = now;
                    message.Text = "Recuperando el panel integrado.";
                    message.BringToFront();
                    Forget(Display(url, false));
                }
            }));
        } catch (InvalidOperationException) { }
    }

    async Task Display(Uri url, bool launchBrowserOnFailure = true)
    {
        var current = web;
        try {
            if (current == null) {
                current = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor };
                web = current;
                Controls.Add(current);
                var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(data, "WebView"));
                if (exiting || !ReferenceEquals(address, url) || web != current) return;
                await current.EnsureCoreWebView2Async(env);
                if (exiting || !ReferenceEquals(address, url) || web != current) return;
                current.CoreWebView2.NavigationStarting += (s, e) => {
                    Uri dest;
                    e.Cancel = !Uri.TryCreate(e.Uri, UriKind.Absolute, out dest) || address == null ||
                               dest.GetLeftPart(UriPartial.Authority) != address.GetLeftPart(UriPartial.Authority);
                };
                current.CoreWebView2.NewWindowRequested += (s, e) => { e.Handled = true; };
                current.CoreWebView2.ProcessFailed += (s, e) => OnWebProcessFailed(current, e.ProcessFailedKind);
            }
            if (exiting || !ReferenceEquals(address, url) || web != current) return;
            browser = false;
            openBrowser.Visible = false;
            current.Source = url;
            current.BringToFront();
        } catch (Exception ex) {
            if (exiting || !ReferenceEquals(address, url) || web != current) return;
            LogErrorLine("Error al abrir el panel integrado: " + ex.GetType().Name);
            DisposeWebView();
            UseBrowserFallback(url, launchBrowserOnFailure);
        }
    }

    static void StopChild(Process child, int waitMs)
    {
        if (child == null) return;
        try { child.StandardInput.Close(); } catch { }
        try {
            if (!child.HasExited && !child.WaitForExit(waitMs)) {
                child.Kill();
            }
        } catch { }
        try { child.Dispose(); } catch { }
    }

    async void Recover(Process child)
    {
        if (exiting || child != engine) return;
        address = null;
        engine = null;
        browser = false;
        lastWebRecovery = 0;
        openBrowser.Visible = false;
        DisposeWebView();
        await Task.Run(() => StopChild(child, 1500));
        if (exiting) return;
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
                request.Headers.Add("X-ChosToken", url.Fragment.Substring(1));
                using (var reply = await http.SendAsync(request)) {
                    if (!ReferenceEquals(address, url) || exiting) return;
                    reply.EnsureSuccessStatusCode();
                    bool loading = reply.StatusCode == System.Net.HttpStatusCode.Accepted;
                    if (!loading) {
                        var rows = new JavaScriptSerializer().Deserialize<Quota[]>(await reply.Content.ReadAsStringAsync());
                        Quota lowest = null;
                        if (rows != null) {
                            foreach (var row in rows)
                                if (!row.offline && !row.stale && (lowest == null || row.remaining < lowest.remaining)) lowest = row;
                        }
                        string text = "ChosToken · " + (lowest == null ? "Sin cuotas actuales" :
                            lowest.remaining.ToString("0.#") + "% disponible · " + lowest.name);
                        tray.Text = text.Substring(0, Math.Min(63, text.Length));
                    }
                    failures = 0;
                    pollFailures = 0;
                    if (loading || reply.Headers.Contains("X-ChosToken-Updating")) {
                        await Task.Delay(2000);
                        pendingPoll = true;
                    } else if (Visible && web != null && web.CoreWebView2 != null) {
                        Forget(web.ExecuteScriptAsync("window.load && void load(false)"));
                    }
                }
            }
        } catch {
            bool exited = false;
            try { exited = child == null || child.HasExited; } catch { exited = true; }
            if (exited || ++pollFailures >= 2) {
                pollFailures = 0;
                Recover(child);
            }
        } finally {
            refreshing = false;
            if (pending || pendingPoll) { pendingPoll = false; RefreshUsage(false); }
        }
    }

    public sealed class Quota
    {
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
                Forget(web.ExecuteScriptAsync("window.setPanelOpen && setPanelOpen(false)"));
                Forget(web.CoreWebView2.TrySuspendAsync());
            }
            return;
        }
        exiting = true;
        timer.Dispose();
        tray.Dispose();
        http.Dispose();
        DisposeWebView();
        var child = engine;
        engine = null;
        StopChild(child, 2000);
        if (jobHandle != IntPtr.Zero) CloseHandle(jobHandle);
        base.OnFormClosing(e);
    }

    // ---- Job Object de Windows: asegura que ningún proceso hijo quede huérfano al cerrar.
    const int JobObjectExtendedLimitInformation = 9;
    const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000;

    [StructLayout(LayoutKind.Sequential)]
    struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct IO_COUNTERS
    {
        public ulong ReadOperationCount;
        public ulong WriteOperationCount;
        public ulong OtherOperationCount;
        public ulong ReadTransferCount;
        public ulong WriteTransferCount;
        public ulong OtherTransferCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string lpName);

    [DllImport("kernel32.dll")]
    static extern bool SetInformationJobObject(IntPtr hJob, int infoType, IntPtr lpJobObjectInfo, uint cbJobObjectInfoLength);

    [DllImport("kernel32.dll")]
    static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr hObject);

    static IntPtr CreateKillOnCloseJob()
    {
        try {
            var job = CreateJobObject(IntPtr.Zero, null);
            if (job == IntPtr.Zero) return IntPtr.Zero;
            var info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            int length = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
            IntPtr ptr = Marshal.AllocHGlobal(length);
            try {
                Marshal.StructureToPtr(info, ptr, false);
                if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, ptr, (uint)length)) {
                    CloseHandle(job);
                    return IntPtr.Zero;
                }
            } finally {
                Marshal.FreeHGlobal(ptr);
            }
            return job;
        } catch {
            return IntPtr.Zero;
        }
    }

    static void AttachToJob(IntPtr job, Process child)
    {
        if (job == IntPtr.Zero || child == null) return;
        try { AssignProcessToJobObject(job, child.Handle); } catch { }
    }
}
