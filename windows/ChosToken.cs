// ChosToken para Windows. La ventana y el área de notificación son de WinForms.
using System;
using System.IO;
using System.Text;
using System.Drawing;
using System.Diagnostics;
using System.Runtime.InteropServices;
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

    readonly string folder = AppDomain.CurrentDomain.BaseDirectory;
    readonly string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "ChosToken");
    readonly object logLock = new object();
    readonly NotifyIcon tray = new NotifyIcon();
    readonly Timer timer = new Timer { Interval = 125000 };
    readonly HttpClient http = new HttpClient(new HttpClientHandler { UseProxy = false }) { Timeout = TimeSpan.FromSeconds(15) };
    readonly Label message = new Label { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter, Text = "Abriendo ChosToken…" };
    readonly IntPtr jobHandle;
    WebView2 web;
    Process engine;
    Uri address;
    bool exiting, refreshing, pending, pendingPoll, browser;
    int failures, pollFailures;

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
        Text = "ChosToken";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        var bounds = Screen.PrimaryScreen.WorkingArea;
        Size = new Size(Math.Min(bounds.Width - 40, 1380), Math.Min(bounds.Height - 40, 900));
        BackColor = Color.FromArgb(13, 15, 21);
        ForeColor = Color.White;
        Controls.Add(message);
        var menu = new ContextMenuStrip();
        menu.Items.Add("Abrir ChosToken", null, (s, e) => OpenPanel());
        menu.Items.Add("Actualizar ahora", null, (s, e) => RefreshUsage(true));
        menu.Items.Add("Abrir datos locales", null, (s, e) => OpenDataFolder());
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

    void OpenExternal(Uri url)
    {
        try {
            Process.Start(new ProcessStartInfo(url.AbsoluteUri) { UseShellExecute = true });
        } catch {
            message.Text = "Abre esta dirección en tu navegador: " + url.AbsoluteUri;
        }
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
        if (browser && address != null) { OpenExternal(address); return; }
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
            // Drenar stderr de forma continua para evitar bloqueos y diagnosticar fallos.
            Forget(DrainReader(child.StandardError, true));
            var read = child.StandardOutput.ReadLineAsync();
            if (await Task.WhenAny(read, Task.Delay(15000)) != read) throw new TimeoutException();
            if (engine != child || exiting) return;
            var line = await read;
            if (string.IsNullOrWhiteSpace(line)) throw new InvalidDataException();
            var url = new Uri(line.Trim());
            if (url.Scheme != "http" || url.Host != "127.0.0.1") throw new InvalidDataException();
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
            string line;
            while ((line = await reader.ReadLineAsync().ConfigureAwait(false)) != null) {
                if (logToFile) LogErrorLine(line);
            }
        } catch { }
    }

    async Task Display(Uri url)
    {
        try {
            if (web == null) {
                web = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor };
                Controls.Add(web);
                var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(data, "WebView"));
                await web.EnsureCoreWebView2Async(env);
                web.CoreWebView2.NavigationStarting += (s, e) => {
                    Uri dest;
                    e.Cancel = !Uri.TryCreate(e.Uri, UriKind.Absolute, out dest) || address == null ||
                               dest.GetLeftPart(UriPartial.Authority) != address.GetLeftPart(UriPartial.Authority);
                };
                web.CoreWebView2.NewWindowRequested += (s, e) => { e.Handled = true; };
            }
            if (address != url || exiting) return;
            web.Source = url;
            web.BringToFront();
        } catch {
            if (exiting) return;
            browser = true;
            message.Text = "WebView2 no está disponible. Se abrirá el navegador predeterminado.";
            message.BringToFront();
            OpenExternal(url);
            Hide();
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
                request.Headers.Add("X-ChosToken", "1");
                using (var reply = await http.SendAsync(request)) {
                    if (url != address || exiting) return;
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
