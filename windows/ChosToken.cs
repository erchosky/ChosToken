// ChosToken para Windows. La ventana y el área de notificación son de WinForms.
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Drawing;
using System.Diagnostics;
using System.Runtime.CompilerServices;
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

sealed class ChosToken : Form
{
    const string RunRegistryPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
    const string RunValueName = "ChosToken";
    const long MaxLogBytes = 256 * 1024;
    // Con el inicio de sesión de Windows arranca en el área de notificación, sin abrir WebView2.
    const string BackgroundArgument = "--segundo-plano";
    // Al abrir ChosToken otra vez, la segunda copia avisa a la primera para que muestre su ventana.
    const string ShowEventName = @"Local\ChosToken-Show";
    const int WebRecoveryWindowSeconds = 60;
    internal const string InstallArgument = "--instalar-actualizacion";

    readonly string folder = AppDomain.CurrentDomain.BaseDirectory;
    readonly string data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "ChosToken");
    readonly object logLock = new object();
    readonly NotifyIcon tray = new NotifyIcon();
    readonly Timer timer = new Timer { Interval = 125000 };
    readonly Timer releaseTimer = new Timer { Interval = 180000 };
    readonly HttpClient http = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false }) { Timeout = TimeSpan.FromSeconds(15) };
    readonly Label message = new Label { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter, Text = Idioma.T("Abriendo ChosToken…", "Opening ChosToken…") };
    readonly Button openBrowser = new Button { Dock = DockStyle.Bottom, Height = 42, Text = Idioma.T("Abrir en el navegador", "Open in browser"), Visible = false };
    readonly IntPtr jobHandle;
    readonly string buildLabel;
    readonly HashSet<string> seenAlertIds = new HashSet<string>(StringComparer.Ordinal);
    static readonly Color HeaderColor = Color.FromArgb(19, 21, 29);  // cabecera del panel (#13151d)
    static readonly Color PanelColor = Color.FromArgb(13, 15, 21);   // fondo del panel (#0d0f15)
    Panel nativeBar;  // barra mínima propia mientras el panel aún no tiene controles de ventana
    Button nativeMaximize;
    WebView2 web;
    Process engine;
    Uri address;
    bool exiting, refreshing, pending, pendingPoll, browser, startHidden, creatingWeb;
    System.Threading.EventWaitHandle showSignal;
    System.Threading.RegisteredWaitHandle showWait;
    const int MaxEngineRetries = 5;
    bool retryPaused, verifyingUpdate, wasMinimized, wasMaximized;
    int failures, pollFailures;
    bool PanelPresented { get { return Visible && WindowState != FormWindowState.Minimized; } }
    long lastWebRecovery;

    [MethodImpl(MethodImplOptions.NoInlining)]
    internal static void Run(string[] args)
    {
        bool first;
        using (var single = new System.Threading.Mutex(true, @"Local\ChosToken-Desktop", out first))
        {
            if (!first) {
                try {
                    using (var signal = System.Threading.EventWaitHandle.OpenExisting(ShowEventName)) signal.Set();
                } catch {
                    MessageBox.Show(Idioma.T("ChosToken ya está abierto en el área de notificación.", "ChosToken is already open in the notification area."), "ChosToken");
                }
                return;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new ChosToken(Array.IndexOf(args, BackgroundArgument) >= 0));
        }
    }

    ChosToken(bool background)
    {
        startHidden = background;
        jobHandle = CreateKillOnCloseJob();
        buildLabel = ReadBuildLabel(folder);
        // La versión va en «Acerca de»; la barra de tareas solo muestra el nombre.
        Text = "ChosToken";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        var bounds = Screen.PrimaryScreen.WorkingArea;
        // Con PerMonitorV2 el tamaño va en píxeles físicos: se escala por el DPI (200 % → el doble).
        float scale = DeviceDpi / 96f;
        Size = new Size(Math.Min(bounds.Width - 40, (int)(1380 * scale)), Math.Min(bounds.Height - 40, (int)(900 * scale)));
        MinimumSize = new Size((int)(560 * scale), (int)(420 * scale));
        // El fondo de la ventana es el de la cabecera del panel: la franja superior para redimensionar no se nota.
        BackColor = HeaderColor;
        ForeColor = Color.White;
        message.BackColor = PanelColor;
        Controls.Add(message);
        Controls.Add(openBrowser);
        BuildNativeBar(scale);
        UpdateTopGrip();
        openBrowser.Click += (s, e) => OpenFallbackBrowser();
        var menu = new ContextMenuStrip { AccessibleName = "ChosToken", ShowCheckMargin = true, ShowImageMargin = false };
        // Mismo orden y textos que el menú de la barra de macOS. En negrita, la acción del clic izquierdo.
        var open = menu.Items.Add(Idioma.T("Abrir ChosToken", "Open ChosToken"), null, (s, e) => OpenPanel());
        open.Font = new Font(menu.Font, FontStyle.Bold);
        menu.Items.Add(Idioma.T("Actualizar ahora", "Refresh now"), null, (s, e) => RefreshUsage(true));
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add(Idioma.T("Abrir datos locales", "Open local data"), null, (s, e) => OpenDataFolder());
        menu.Items.Add(Idioma.T("Acerca de ChosToken", "About ChosToken"), null, (s, e) =>
            MessageBox.Show(this, buildLabel, Idioma.T("Acerca de ChosToken", "About ChosToken"), MessageBoxButtons.OK, MessageBoxIcon.Information));
        // Solo aparece con una versión nueva ya descargada y comprobada por el motor.
        var install = new ToolStripMenuItem(Idioma.T("Instalar actualización", "Install update")) { Visible = false };
        install.Click += (s, e) => {
            var answer = MessageBox.Show(Idioma.T("ChosToken se cerrará para instalar la actualización. ¿Continuar?",
                "ChosToken will close to install the update. Continue?"), "ChosToken", MessageBoxButtons.YesNo,
                MessageBoxIcon.Question, MessageBoxDefaultButton.Button2);
            if (answer == DialogResult.Yes) InstallUpdate();
        };
        menu.Items.Add(install);
        menu.Items.Add(new ToolStripSeparator());
        // Arranca en segundo plano, solo en el área de notificación: por eso no dice «Abrir».
        var autostart = new ToolStripMenuItem(Idioma.T("Iniciar con Windows", "Start with Windows"));
        autostart.CheckOnClick = false;
        autostart.Checked = IsAutoStartEnabled();
        if (autostart.Checked) UpgradeAutoStart();
        autostart.Click += (s, e) => { ToggleAutoStart(autostart); };
        menu.Opening += (s, e) => { autostart.Checked = IsAutoStartEnabled(); install.Visible = UpdateReady(); };
        menu.Items.Add(autostart);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add(Idioma.T("Salir de ChosToken", "Quit ChosToken"), null, (s, e) => { exiting = true; Close(); });
        tray.Icon = Icon;
        tray.Text = "ChosToken";
        tray.ContextMenuStrip = menu;
        tray.MouseClick += (s, e) => { if (e.Button == MouseButtons.Left) OpenPanel(); };
        tray.BalloonTipClicked += (s, e) => OpenPanel();
        tray.Visible = true;
        Shown += (s, e) => StartEngine();
        timer.Tick += (s, e) => RefreshUsage(false);
        timer.Start();
        releaseTimer.Tick += (s, e) => ReleaseWebView();
        try {
            showSignal = new System.Threading.EventWaitHandle(false, System.Threading.EventResetMode.AutoReset, ShowEventName);
            showWait = System.Threading.ThreadPool.RegisterWaitForSingleObject(showSignal, (state, timedOut) => {
                try { if (!exiting && !IsDisposed && IsHandleCreated) BeginInvoke(new Action(OpenPanel)); } catch { }
            }, null, -1, false);
        } catch { }
    }

    protected override void SetVisibleCore(bool value)
    {
        if (startHidden) {
            // Arranque en segundo plano: el motor y la bandeja funcionan, la ventana no se muestra.
            startHidden = false;
            if (!IsHandleCreated) CreateHandle();
            value = false;
            BeginInvoke(new Action(StartEngine));
        }
        base.SetVisibleCore(value);
    }

    void ReleaseWebView()
    {
        releaseTimer.Stop();
        if (Visible || web == null || creatingWeb) return;
        DisposeWebView();
        message.Text = Idioma.T("Abriendo ChosToken…", "Opening ChosToken…");
        message.BringToFront();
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
                    // Misma forma que el pie del panel: «ChosToken v1.4 · 6c22fda» (o «ChosToken v1.4» sin commit).
                    var label = "ChosToken v" + info.version;
                    if (Regex.IsMatch(info.revision ?? "", @"\A[0-9a-f]{7,64}\z"))
                        return label + " · " + info.revision.Substring(0, 7);
                    if (Regex.IsMatch(info.sourceHash ?? "", @"\A[0-9a-f]{64}\z"))
                        return label + "\n" + Idioma.T("Fuentes SHA-256: ", "Sources SHA-256: ") + info.sourceHash.Substring(0, 12);
                    return label;
                }
            }
        } catch { }
        try {
            using (var stream = File.OpenRead(Path.Combine(appFolder, "ai_usage.py")))
            using (var sha = SHA256.Create()) {
                var hash = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
                return "ChosToken\n" + Idioma.T("Motor SHA-256: ", "Engine SHA-256: ") + hash.Substring(0, 12);
            }
        } catch { return Idioma.T("compilación sin identificar", "unidentified build"); }
    }

    public sealed class BuildInfo
    {
        public string version { get; set; }
        public string revision { get; set; }
        public string sourceHash { get; set; }
    }

    static bool IsAllowedExternal(Uri url)
    {
        if (url == null || !string.Equals(url.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase) ||
            !string.Equals(url.Host, "github.com", StringComparison.OrdinalIgnoreCase)) return false;
        var path = url.AbsolutePath ?? "";
        return path.Equals("/erchosky/ChosToken", StringComparison.OrdinalIgnoreCase) ||
               path.StartsWith("/erchosky/ChosToken/", StringComparison.OrdinalIgnoreCase);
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
        message.Text = Idioma.T("No se pudo abrir el navegador predeterminado. Comprueba su configuración y vuelve a intentarlo.", "Couldn't open the default browser. Check its settings and try again.");
        Show();
        RestoreIfMinimized();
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
                var current = value.Trim();
                if (current.EndsWith(" " + BackgroundArgument, StringComparison.Ordinal))
                    current = current.Substring(0, current.Length - BackgroundArgument.Length - 1).TrimEnd();
                return string.Equals(current, expected, StringComparison.OrdinalIgnoreCase)
                    || string.Equals(current, Application.ExecutablePath, StringComparison.OrdinalIgnoreCase);
            }
        } catch { return false; }
    }

    // Las versiones anteriores abrían la ventana al iniciar sesión: ahora arranca en segundo plano.
    void UpgradeAutoStart()
    {
        try {
            using (var key = Registry.CurrentUser.OpenSubKey(RunRegistryPath, true)) {
                var value = key == null ? null : key.GetValue(RunValueName) as string;
                if (value != null && value.IndexOf(BackgroundArgument, StringComparison.Ordinal) < 0)
                    key.SetValue(RunValueName, "\"" + Application.ExecutablePath + "\" " + BackgroundArgument);
            }
        } catch { }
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
                    key.SetValue(RunValueName, "\"" + Application.ExecutablePath + "\" " + BackgroundArgument);
                    item.Checked = true;
                }
            }
        } catch {
            MessageBox.Show(Idioma.T("No se pudo cambiar el inicio automático en Windows.", "Couldn't change starting with Windows."), "ChosToken");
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
        releaseTimer.Stop();
        Show();
        RestoreIfMinimized();
        Activate();
        PresentPanel();
    }

    void PresentPanel()
    {
        if (!PanelPresented || creatingWeb || browser || exiting) return;
        if (web == null) {
            if (address != null) Forget(Display(address));
        } else if (web.CoreWebView2 != null) {
            web.CoreWebView2.Resume();
            if (address != null && !SameServer(web.Source, address)) {
                // El motor se reinició con la ventana oculta y ahora usa otro puerto: se carga el nuevo.
                web.Source = address;
                web.BringToFront();
            } else {
                Forget(web.ExecuteScriptAsync("window.setPanelOpen && setPanelOpen(true)"));
            }
        }
    }

    // Solo si está minimizada: abrir el panel ya no quita el tamaño maximizado que eligió el usuario.
    void RestoreIfMinimized()
    {
        if (WindowState == FormWindowState.Minimized)
            WindowState = wasMaximized ? FormWindowState.Maximized : FormWindowState.Normal;
    }

    static bool SameServer(Uri current, Uri server)
    {
        try {
            return current != null && current.IsAbsoluteUri &&
                   current.GetLeftPart(UriPartial.Authority) == server.GetLeftPart(UriPartial.Authority);
        } catch { return false; }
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
        if (exiting || retryPaused || engine != null) return;
        var child = new Process();
        engine = child;  // también dirige los errores de preparación al mismo presupuesto de reintentos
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
            child.Start();
            AttachToJob(jobHandle, child);
            child.EnableRaisingEvents = true;
            child.Exited += (s, e) => {
                try { if (!exiting && !IsDisposed && IsHandleCreated) BeginInvoke(new Action(() => Recover(child))); }
                catch (InvalidOperationException) { }
            };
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
            if (PanelPresented) await Display(url);  // oculta, WebView2 se crea al abrir el panel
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
        if (nativeBar != null) nativeBar.Visible = true;
        if (old == null) return;
        Controls.Remove(old);
        try { old.Dispose(); } catch (Exception ex) { LogErrorLine("Error al liberar el panel integrado: " + ex.GetType().Name); }
    }

    void UseBrowserFallback(Uri url, bool launchWhenVisible)
    {
        if (exiting || !ReferenceEquals(address, url)) return;
        browser = true;
        message.Text = Idioma.T("El panel integrado no está disponible. Puedes abrirlo en el navegador.", "The built-in panel isn't available. You can open it in your browser.");
        openBrowser.Visible = true;
        message.BringToFront();
        openBrowser.BringToFront();
        if (launchWhenVisible && PanelPresented) OpenFallbackBrowser();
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
                    message.Text = Idioma.T("Recuperando el panel integrado.", "Recovering the built-in panel.");
                    message.BringToFront();
                    Forget(Display(url, false));
                }
            }));
        } catch (InvalidOperationException) { }
    }

    async Task Display(Uri url, bool launchBrowserOnFailure = true)
    {
        if (creatingWeb || browser || !PanelPresented) return;
        var current = web;
        creatingWeb = true;
        try {
            if (current == null) {
                current = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = PanelColor };
                web = current;
                Controls.Add(current);
                // Sin control activo, al activar la ventana WinForms hace una selección «dirigida» que
                // WebView2 traduce en un Tab: el foco caía en el primer enlace («Saltar al contenido»).
                // Con el panel como control activo, el foco vuelve sin elegir ningún elemento de la página.
                ActiveControl = current;
                var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(data, "WebView"));
                if (exiting || !ReferenceEquals(address, url) || web != current) return;
                await current.EnsureCoreWebView2Async(env);
                if (exiting || !ReferenceEquals(address, url) || web != current) return;
                // La barra de estado enseñaba abajo a la izquierda la dirección del enlace con foco.
                current.CoreWebView2.Settings.IsStatusBarEnabled = false;
                // En WebView2 antiguo se mantiene la cabecera nativa sin impedir que se cargue el panel.
                try {
                    current.CoreWebView2.Settings.IsNonClientRegionSupportEnabled = true;
                    await current.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync("window.chosTokenVentana=true;");
                } catch (Exception ex) {
                    LogErrorLine("La cabecera integrada no está disponible: " + ex.GetType().Name);
                }
                if (exiting || !ReferenceEquals(address, url) || web != current) return;
                current.CoreWebView2.NavigationStarting += (s, e) => {
                    Uri dest;
                    bool sameOrigin = Uri.TryCreate(e.Uri, UriKind.Absolute, out dest) && address != null &&
                                      dest.GetLeftPart(UriPartial.Authority) == address.GetLeftPart(UriPartial.Authority);
                    e.Cancel = !sameOrigin;
                    if (!sameOrigin && e.IsUserInitiated && IsAllowedExternal(dest)) TryOpenExternal(dest);
                    if (!e.Cancel && web == current) nativeBar.Visible = true;
                };
                current.CoreWebView2.NewWindowRequested += (s, e) => {
                    e.Handled = true;
                    Uri dest;
                    if (e.IsUserInitiated && Uri.TryCreate(e.Uri, UriKind.Absolute, out dest) && IsAllowedExternal(dest)) {
                        TryOpenExternal(dest);
                    }
                };
                current.CoreWebView2.WebMessageReceived += (s, e) => OnPanelMessage(e);
                current.CoreWebView2.ProcessFailed += (s, e) => OnWebProcessFailed(current, e.ProcessFailedKind);
            }
            if (exiting || !ReferenceEquals(address, url) || web != current) return;
            browser = false;
            openBrowser.Visible = false;
            if (!PanelPresented) return;
            current.Source = url;
            current.BringToFront();
        } catch (Exception ex) {
            if (exiting || !ReferenceEquals(address, url) || web != current) return;
            LogErrorLine("Error al abrir el panel integrado: " + ex.GetType().Name);
            DisposeWebView();
            UseBrowserFallback(url, launchBrowserOnFailure);
        } finally {
            creatingWeb = false;
            if (!exiting && PanelPresented && address != null && !ReferenceEquals(address, url)) Forget(Display(address));
        }
    }

    // ---- Actualizaciones. El motor deja en data\actualizacion el instalador nuevo (ChosToken-Setup.exe), ya
    // comprobado con el SHA-256 que publica GitHub. Al instalar, se abre en modo silencioso: Windows pide permiso
    // de administrador (la app está en Archivos de programa), el instalador cierra ChosToken, copia y lo vuelve a abrir.
    // Las descargas de la 1.1 dejaban la carpeta ChosToken: para esas sigue el copiado con Actualizador.
    string UpdateFolder { get { return Path.Combine(data, "actualizacion"); } }
    string UpdateSetup { get { return Path.Combine(UpdateFolder, "ChosToken-Setup.exe"); } }
    const int ErrorCancelled = 1223;  // el usuario dijo «No» al permiso de administrador

    bool UpdateReady()
    {
        // Solo el instalador que prepara el motor: la carpeta «ChosToken» que dejaban las descargas de la 1.1
        // ya no la crea ni la reconoce el motor, y copiarla no tendría ninguna comprobación.
        return File.Exists(Path.Combine(UpdateFolder, "listo.json")) && File.Exists(UpdateSetup);
    }

    // El motor comprobó el SHA-256 al descargar, pero la carpeta de datos la puede escribir cualquier programa
    // del usuario: justo antes de abrirlo con permisos de administrador se vuelve a comparar con listo.json.
    FileStream OpenVerifiedSetup()
    {
        try {
            return VerifiedSetupStream(UpdateSetup, Path.Combine(UpdateFolder, "listo.json"));
        } catch (Exception ex) {
            LogErrorLine("Error al comprobar el instalador: " + ex.GetType().Name);
            return null;
        }
    }

    internal static FileStream VerifiedSetupStream(string setup, string readyPath)
    {
        var ready = new FileInfo(readyPath);
        if (!ready.Exists || ready.Length > 4096) return null;
        var stamp = ready.LastWriteTimeUtc;
        var readyText = File.ReadAllText(readyPath, Encoding.UTF8);
        var expected = Regex.Match(readyText, "\"sha256\"\\s*:\\s*\"([0-9a-f]{64})\"");
        FileStream stream = null;
        try {
            if (expected.Success) {
                stream = File.OpenRead(setup);
                using (var sha = SHA256.Create()) {
                    var hash = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
                    if (hash == expected.Groups[1].Value) {
                        // El instalador conserva denegada la escritura/el borrado hasta arrancarlo.
                        var verified = stream;
                        stream = null;
                        return verified;
                    }
                }
            }
            // Invalida solo este marcador, no el árbol de una descarga nueva que haya llegado.
            if (File.GetLastWriteTimeUtc(readyPath) == stamp && File.ReadAllText(readyPath, Encoding.UTF8) == readyText)
                File.Delete(readyPath);
            return null;
        } finally { if (stream != null) stream.Dispose(); }
    }

    // Devuelve true si el instalador quedó en marcha y la app debe cerrarse.
    bool RunUpdateSetup()
    {
        var info = new ProcessStartInfo(UpdateSetup, "/SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /SP-") {
            UseShellExecute = true, WorkingDirectory = UpdateFolder
        };
        try {
            using (Process.Start(info)) { }
            return true;
        } catch (System.ComponentModel.Win32Exception ex) {
            if (ex.NativeErrorCode == ErrorCancelled) return false;
            LogErrorLine("Error al abrir el instalador: " + ex.NativeErrorCode);
        } catch (Exception ex) {
            LogErrorLine("Error al abrir el instalador: " + ex.GetType().Name);
        }
        MessageBox.Show(this, Idioma.T("No se pudo abrir el instalador de la actualización. Búscala otra vez desde el panel.", "Couldn't open the update installer. Check again from the panel."), "ChosToken");
        return false;
    }

    void OnPanelMessage(CoreWebView2WebMessageReceivedEventArgs e)
    {
        try {
            Uri source;
            // Solo el panel de este motor puede pedir la instalación.
            if (address == null || !Uri.TryCreate(e.Source, UriKind.Absolute, out source) ||
                source.GetLeftPart(UriPartial.Authority) != address.GetLeftPart(UriPartial.Authority)) return;
            var text = e.TryGetWebMessageAsString();
            if (text == "instalar-actualizacion") BeginInvoke(new Action(InstallUpdate));
            else if (text == "ventana:lista") {
                nativeBar.Visible = false;
                SendWindowState();
            }
            else if (text == "ventana:minimizar") BeginInvoke(new Action(() => WindowState = FormWindowState.Minimized));
            else if (text == "ventana:maximizar") BeginInvoke(new Action(ToggleMaximized));
            else if (text == "ventana:cerrar") BeginInvoke(new Action(Close));
        } catch { }
    }

    async void InstallUpdate()
    {
        if (exiting || verifyingUpdate) return;
        verifyingUpdate = true;
        try {
            if (!UpdateReady()) {
                MessageBox.Show(this, Idioma.T("No hay ninguna versión nueva descargada. Búscala otra vez desde el panel.", "No new version has been downloaded. Check again from the panel."), "ChosToken");
                return;
            }
            using (var verified = await Task.Run(new Func<FileStream>(OpenVerifiedSetup))) {
                if (exiting || IsDisposed) return;
                if (verified == null) {
                    MessageBox.Show(this, Idioma.T("No se pudo verificar el instalador. Busca la actualización otra vez desde el panel.",
                        "The installer could not be verified. Check for the update again from the panel."), "ChosToken");
                    return;
                }
                if (!RunUpdateSetup()) return;
            }
            exiting = true;
            Close();
        } finally { verifyingUpdate = false; }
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

    internal static int NextRetryDelay(int failures)
    {
        return failures >= MaxEngineRetries ? 0 : Math.Min(30000, 1000 << (failures + 1));
    }

    async void Recover(Process child)
    {
        try {
            if (exiting || child != engine) return;
            address = null;
            engine = null;
            browser = false;
            lastWebRecovery = 0;
            openBrowser.Visible = false;
            DisposeWebView();
            await Task.Run(() => StopChild(child, 1500));
            if (exiting || IsDisposed) return;
            if (NextRetryDelay(failures) == 0) {
                retryPaused = true;
                tray.Text = Idioma.T("ChosToken · Motor detenido", "ChosToken · Engine stopped");
                message.Text = Idioma.T("El motor no arranca. Elige «Actualizar ahora» en la bandeja para reintentarlo.",
                    "The engine won't start. Choose 'Refresh now' in the tray to retry.");
                message.BringToFront();
                return;
            }
            tray.Text = Idioma.T("ChosToken · Reconectando", "ChosToken · Reconnecting");
            message.Text = Idioma.T("Motor desconectado. Volviendo a intentarlo…", "Engine disconnected. Retrying…");
            message.BringToFront();
            await Task.Delay(NextRetryDelay(failures++));
            if (!exiting && !IsDisposed) StartEngine();
        } catch (Exception ex) {
            LogErrorLine("Error al reconectar el motor: " + ex.GetType().Name);
        }
    }

    async void RefreshUsage(bool force)
    {
        if (retryPaused && force && !exiting) {
            retryPaused = false;
            failures = pollFailures = 0;
            StartEngine();
            return;
        }
        pending |= force;
        if (refreshing || address == null || exiting) return;
        refreshing = true;
        var url = address;
        var child = engine;
        try {
            var path = "api/usage?compact=1&wait=1" + (pending ? "&refresh=1" : "");
            pending = false;
            using (var request = new HttpRequestMessage(HttpMethod.Get, new Uri(url, path))) {
                request.Headers.Add("X-ChosToken", url.Fragment.Substring(1));
                using (var reply = await http.SendAsync(request)) {
                    if (!ReferenceEquals(address, url) || exiting) return;
                    reply.EnsureSuccessStatusCode();
                    bool loading = reply.StatusCode == System.Net.HttpStatusCode.Accepted;
                    if (!loading) {
                        var payloadText = await reply.Content.ReadAsStringAsync();
                        var serializer = new JavaScriptSerializer();
                        Quota[] rows = null;
                        CompactUsage compact = null;
                        var trimmed = payloadText == null ? "" : payloadText.TrimStart();
                        if (trimmed.StartsWith("[", StringComparison.Ordinal)) {
                            rows = serializer.Deserialize<Quota[]>(payloadText);
                        } else if (trimmed.Length > 0) {
                            compact = serializer.Deserialize<CompactUsage>(payloadText);
                            rows = compact != null ? compact.bar : null;
                        }
                        Quota lowest = null;
                        if (rows != null) {
                            foreach (var row in rows)
                                if (!row.offline && !row.stale && (lowest == null || row.remaining < lowest.remaining)) lowest = row;
                        }
                        string text;
                        if (compact != null && !string.IsNullOrEmpty(compact.barText) && !string.IsNullOrEmpty(compact.barDisplay) && compact.barDisplay != "min") {
                            text = "ChosToken · " + compact.barText;
                        } else {
                            text = "ChosToken · " + (lowest == null ? Idioma.T("Sin cuotas actuales", "No current quotas") :
                                lowest.remaining.ToString("0.#") + Idioma.T("% disponible · ", "% left · ") + lowest.name);
                        }
                        string label = text.Substring(0, Math.Min(63, text.Length));
                        if (tray.Text != label) tray.Text = label;
                        if (compact != null) ShowProactiveAlerts(compact);
                    }
                    if (!loading) failures = 0;
                    pollFailures = 0;
                    if (loading || reply.Headers.Contains("X-ChosToken-Updating")) {
                        await Task.Delay(250);
                        pendingPoll = true;
                    } else if (PanelPresented && web != null && web.CoreWebView2 != null) {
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

    static string ResolveAlertLanguage(string lang)
    {
        if (string.Equals(lang, "es", StringComparison.OrdinalIgnoreCase)) return "es";
        if (string.Equals(lang, "en", StringComparison.OrdinalIgnoreCase)) return "en";
        return Idioma.Spanish ? "es" : "en";
    }

    static string LocalizedAlertText(object value, string lang)
    {
        var direct = value as string;
        if (!string.IsNullOrEmpty(direct)) return direct;
        var map = value as IDictionary<string, object>;
        if (map == null) return null;
        string fallback = lang == "es" ? "en" : "es";
        object chosen;
        if (map.TryGetValue(lang, out chosen)) {
            var text = chosen as string;
            if (!string.IsNullOrEmpty(text)) return text;
        }
        if (map.TryGetValue(fallback, out chosen)) {
            var text = chosen as string;
            if (!string.IsNullOrEmpty(text)) return text;
        }
        return null;
    }

    void ShowProactiveAlerts(CompactUsage compact)
    {
        if (exiting || IsDisposed) return;
        if (compact.notifyEnabled == false || compact.alerts == null || compact.alerts.Length == 0) return;
        string lang = ResolveAlertLanguage(compact.lang);
        foreach (var alert in compact.alerts) {
            if (alert == null || string.IsNullOrEmpty(alert.id) || !seenAlertIds.Add(alert.id)) continue;
            string title = LocalizedAlertText(alert.title, lang);
            string body = LocalizedAlertText(alert.body, lang);
            if (string.IsNullOrWhiteSpace(title)) title = "ChosToken";
            if (string.IsNullOrWhiteSpace(body)) {
                if (title == "ChosToken") continue;
                body = title;
            }
            ToolTipIcon icon = string.Equals(alert.type, "low", StringComparison.OrdinalIgnoreCase)
                ? ToolTipIcon.Warning : ToolTipIcon.Info;
            try {
                tray.ShowBalloonTip(7000, title, body, icon);
            } catch (Exception ex) {
                LogErrorLine("Error al mostrar aviso en la bandeja: " + ex.GetType().Name);
            }
        }
        if (seenAlertIds.Count > 500) {
            var currentIds = new HashSet<string>(StringComparer.Ordinal);
            foreach (var alert in compact.alerts)
                if (alert != null && !string.IsNullOrEmpty(alert.id)) currentIds.Add(alert.id);
            seenAlertIds.IntersectWith(currentIds);
        }
    }

    public sealed class Quota
    {
        public string name { get; set; }
        public bool offline { get; set; }
        public bool stale { get; set; }
        public double remaining { get; set; }
    }

    public sealed class CompactUsage
    {
        public Quota[] bar { get; set; }
        public string barDisplay { get; set; }
        public string barText { get; set; }
        public bool? notifyEnabled { get; set; }
        public string lang { get; set; }
        public AlertItem[] alerts { get; set; }
    }

    public sealed class AlertItem
    {
        public string id { get; set; }
        public string type { get; set; }
        public string tileKey { get; set; }
        public string provider { get; set; }
        public string windowLabel { get; set; }
        public double? remainingPercent { get; set; }
        public double? exhaustsInMinutes { get; set; }
        public object title { get; set; }
        public object body { get; set; }
        public long createdAt { get; set; }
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
            releaseTimer.Stop();
            releaseTimer.Start();
            return;
        }
        exiting = true;
        timer.Dispose();
        releaseTimer.Dispose();
        try { if (showWait != null) showWait.Unregister(null); if (showSignal != null) showSignal.Dispose(); } catch { }
        tray.Dispose();
        http.Dispose();
        DisposeWebView();
        var child = engine;
        engine = null;
        StopChild(child, 2000);
        if (jobHandle != IntPtr.Zero) CloseHandle(jobHandle);
        base.OnFormClosing(e);
    }

    // ---- Ventana propia: sin la barra de título de Windows. Se conserva el marco del sistema (redimensionar por
    // los bordes, sombra, esquinas redondeadas de Windows 11, encajar con Win+flechas y animaciones); solo se
    // quita la franja de arriba. La cabecera del panel hace de barra de título y lleva los botones de la ventana.
    const int WM_NCCALCSIZE = 0x0083, WM_NCHITTEST = 0x0084, WM_NCLBUTTONDOWN = 0x00A1;
    const int HTCLIENT = 1, HTCAPTION = 2, HTTOP = 12, HTTOPLEFT = 13, HTTOPRIGHT = 14;
    const int SM_CYFRAME = 33, SM_CXPADDEDBORDER = 92;
    const int DWMWA_USE_IMMERSIVE_DARK_MODE = 20, DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2;
    const uint SWP_FRAMECHANGED = 0x0020, SWP_NOMOVE = 0x0002, SWP_NOSIZE = 0x0001, SWP_NOZORDER = 0x0004,
        SWP_NOACTIVATE = 0x0010;

    int Scaled(int pixels) { return (int)Math.Round(pixels * DeviceDpi / 96f); }

    // Franja superior (sobre el panel) desde la que se redimensiona hacia arriba. Maximizada no hace falta.
    void UpdateTopGrip()
    {
        Padding = WindowState == FormWindowState.Maximized ? Padding.Empty : new Padding(0, Scaled(4), 0, 0);
    }

    void BuildNativeBar(float scale)
    {
        nativeBar = new Panel { Dock = DockStyle.Top, Height = (int)(36 * scale), BackColor = HeaderColor,
            AccessibleRole = AccessibleRole.Grouping, AccessibleName = Idioma.T("Ventana", "Window") };
        var title = new Label { Dock = DockStyle.Fill, Text = "ChosToken", ForeColor = Color.FromArgb(182, 187, 206),
            TextAlign = ContentAlignment.MiddleLeft, Padding = new Padding((int)(14 * scale), 0, 0, 0) };
        title.MouseDown += (s, e) => { if (e.Button == MouseButtons.Left) DragWindow(); };
        title.DoubleClick += (s, e) => ToggleMaximized();
        var minimize = CreateCaptionButton("–", Idioma.T("Minimizar", "Minimize"), 0, Color.FromArgb(49, 47, 65), scale);
        nativeMaximize = CreateCaptionButton("□", Idioma.T("Maximizar", "Maximize"), 1, Color.FromArgb(49, 47, 65), scale);
        var close = CreateCaptionButton("✕", Idioma.T("Cerrar", "Close"), 2, Color.FromArgb(78, 45, 54), scale);
        minimize.Click += (s, e) => WindowState = FormWindowState.Minimized;
        nativeMaximize.Click += (s, e) => ToggleMaximized();
        close.Click += (s, e) => Close();
        nativeBar.Controls.Add(title);
        nativeBar.Controls.Add(minimize);
        nativeBar.Controls.Add(nativeMaximize);
        nativeBar.Controls.Add(close);
        Controls.Add(nativeBar);
        // También se puede arrastrar desde el mensaje de «Abriendo ChosToken…».
        message.MouseDown += (s, e) => { if (e.Button == MouseButtons.Left) DragWindow(); };
    }

    static Button CreateCaptionButton(string text, string name, int order, Color hover, float scale)
    {
        var button = new Button { Dock = DockStyle.Right, Width = (int)(46 * scale), Text = text, FlatStyle = FlatStyle.Flat,
            ForeColor = Color.FromArgb(150, 157, 180), BackColor = HeaderColor, TabIndex = order, AccessibleName = name };
        button.FlatAppearance.BorderSize = 0;
        button.FlatAppearance.MouseOverBackColor = hover;
        return button;
    }

    void DragWindow()
    {
        ReleaseCapture();
        SendMessage(Handle, WM_NCLBUTTONDOWN, (IntPtr)HTCAPTION, IntPtr.Zero);
    }

    void ToggleMaximized()
    {
        WindowState = WindowState == FormWindowState.Maximized ? FormWindowState.Normal : FormWindowState.Maximized;
    }

    void SendWindowState()
    {
        try {
            if (web != null && web.CoreWebView2 != null)
                web.CoreWebView2.PostWebMessageAsString(WindowState == FormWindowState.Maximized
                    ? "ventana:maximizada" : "ventana:normal");
        } catch (Exception ex) { LogErrorLine("Error al avisar del estado de la ventana: " + ex.GetType().Name); }
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        int on = 1, round = DWMWCP_ROUND;
        // Bordes y sombra oscuros, y esquinas redondeadas en Windows 11 (en Windows 10 se ignora).
        try { DwmSetWindowAttribute(Handle, DWMWA_USE_IMMERSIVE_DARK_MODE, ref on, sizeof(int)); } catch { }
        try { DwmSetWindowAttribute(Handle, DWMWA_WINDOW_CORNER_PREFERENCE, ref round, sizeof(int)); } catch { }
        // Recalcula el marco ya sin la barra de título.
        SetWindowPos(Handle, IntPtr.Zero, 0, 0, 0, 0, SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
    }

    protected override void OnResize(EventArgs e)
    {
        base.OnResize(e);
        var minimized = WindowState == FormWindowState.Minimized;
        if (!minimized) wasMaximized = WindowState == FormWindowState.Maximized;
        if (minimized != wasMinimized) {
            wasMinimized = minimized;
            if (minimized) {
                if (web != null && web.CoreWebView2 != null)
                    Forget(web.ExecuteScriptAsync("window.setPanelOpen && setPanelOpen(false)"));
            } else if (PanelPresented) {
                PresentPanel();
            }
        }
        UpdateTopGrip();
        if (nativeMaximize != null) {
            bool maximized = WindowState == FormWindowState.Maximized;
            nativeMaximize.Text = maximized ? "❐" : "□";
            nativeMaximize.AccessibleName = maximized ? Idioma.T("Restaurar", "Restore") : Idioma.T("Maximizar", "Maximize");
        }
        SendWindowState();
    }

    protected override void OnDpiChanged(DpiChangedEventArgs e)
    {
        base.OnDpiChanged(e);
        MinimumSize = new Size(Scaled(560), Scaled(420));
        UpdateTopGrip();
        if (nativeBar != null) {
            nativeBar.Height = Scaled(36);
            foreach (Control control in nativeBar.Controls) {
                if (control is Button) control.Width = Scaled(46);
                else if (control is Label) control.Padding = new Padding(Scaled(14), 0, 0, 0);
            }
        }
    }

    int FrameThickness()
    {
        try {
            uint dpi = (uint)DeviceDpi;
            return GetSystemMetricsForDpi(SM_CYFRAME, dpi) + GetSystemMetricsForDpi(SM_CXPADDEDBORDER, dpi);
        } catch (EntryPointNotFoundException) {
            return GetSystemMetrics(SM_CYFRAME) + GetSystemMetrics(SM_CXPADDEDBORDER);
        }
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == WM_NCCALCSIZE && m.WParam != IntPtr.Zero) {
            // Windows calcula el marco normal y luego se devuelve la franja del título al área del panel.
            // Los bordes de los lados y de abajo siguen siendo del sistema: invisibles, pero redimensionan.
            int top = Marshal.ReadInt32(m.LParam, 4);
            base.WndProc(ref m);
            // Maximizada, Windows saca el marco fuera de la pantalla: sin esto se perdería la parte de arriba.
            Marshal.WriteInt32(m.LParam, 4, top + (IsZoomed(Handle) ? FrameThickness() : 0));
            m.Result = IntPtr.Zero;
            return;
        }
        base.WndProc(ref m);
        if (m.Msg == WM_NCHITTEST && (int)m.Result == HTCLIENT && WindowState == FormWindowState.Normal) {
            // Solo llega aquí en la franja superior que deja libre el panel: redimensionar hacia arriba.
            var point = PointToClient(new Point((short)((long)m.LParam & 0xFFFF), (short)(((long)m.LParam >> 16) & 0xFFFF)));
            int grip = Scaled(4), corner = Scaled(12);
            if (point.Y >= 0 && point.Y < grip)
                m.Result = (IntPtr)(point.X < corner ? HTTOPLEFT : point.X >= ClientSize.Width - corner ? HTTOPRIGHT : HTTOP);
        }
    }

    [DllImport("user32.dll")]
    static extern bool ReleaseCapture();

    [DllImport("user32.dll")]
    static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    static extern bool IsZoomed(IntPtr hWnd);

    [DllImport("user32.dll")]
    static extern int GetSystemMetrics(int index);

    [DllImport("user32.dll")]
    static extern int GetSystemMetricsForDpi(int index, uint dpi);

    [DllImport("user32.dll")]
    static extern bool SetWindowPos(IntPtr hWnd, IntPtr after, int x, int y, int cx, int cy, uint flags);

    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hWnd, int attribute, ref int value, int size);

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

// Idioma de la ventana, del menú de la bandeja y de los avisos: español si Windows está en español, si no inglés.
// El panel elige el suyo con el mismo criterio (navigator.language de WebView2 sigue el idioma de Windows).
static class Idioma
{
    internal static readonly bool Spanish =
        System.Globalization.CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "es";

    internal static string T(string spanish, string english) { return Spanish ? spanish : english; }
}

static class Inicio
{
    [STAThread]
    static void Main(string[] args)
    {
        // El instalador no toca WebView2 ni la ventana: así funciona aunque falten esas bibliotecas.
        if (args.Length == 4 && args[0] == ChosToken.InstallArgument) {
            Actualizador.Run(args);
            return;
        }
        ChosToken.Run(args);
    }
}

static class Actualizador
{
    internal static void Run(string[] args)
    {
        string source, target;
        int pid;
        try {
            if (!int.TryParse(args[1], out pid)) return;
            source = Path.GetFullPath(args[2]).TrimEnd('\\');
            target = Path.GetFullPath(args[3]).TrimEnd('\\');
        } catch { return; }
        // Nunca escribir en una carpeta que no sea de ChosToken.
        if (!File.Exists(Path.Combine(source, "ChosToken.exe")) || !File.Exists(Path.Combine(target, "ChosToken.exe"))) return;
        try {
            using (var app = Process.GetProcessById(pid)) app.WaitForExit(60000);
        } catch (ArgumentException) { } catch (InvalidOperationException) { }
        var backup = Path.Combine(Path.GetDirectoryName(source), "anterior");
        var copied = new List<KeyValuePair<string, bool>>();
        try {
            if (Directory.Exists(backup)) Directory.Delete(backup, true);
            foreach (var file in Directory.GetFiles(source, "*", SearchOption.AllDirectories)) {
                var relative = file.Substring(source.Length + 1);
                var destination = Path.Combine(target, relative);
                Directory.CreateDirectory(Path.GetDirectoryName(destination));
                bool existed = File.Exists(destination);
                if (existed) {
                    var saved = Path.Combine(backup, relative);
                    Directory.CreateDirectory(Path.GetDirectoryName(saved));
                    Retry(() => File.Copy(destination, saved, true));
                }
                copied.Add(new KeyValuePair<string, bool>(relative, existed));
                Retry(() => File.Copy(file, destination, true));
            }
        } catch (Exception ex) {
            // Deshacer: se devuelve cada archivo a como estaba antes de empezar.
            foreach (var entry in copied) {
                try {
                    var destination = Path.Combine(target, entry.Key);
                    if (entry.Value) File.Copy(Path.Combine(backup, entry.Key), destination, true);
                    else File.Delete(destination);
                } catch { }
            }
            MessageBox.Show(Idioma.T("No se pudo instalar la actualización (", "Couldn't install the update (") + ex.GetType().Name +
                Idioma.T("). Se mantiene la versión anterior.", "). The previous version is kept."), "ChosToken");
        }
        try {
            using (Process.Start(new ProcessStartInfo(Path.Combine(target, "ChosToken.exe")) {
                UseShellExecute = false, WorkingDirectory = target })) { }
        } catch { }
    }

    // El motor tarda un momento en soltar sus archivos al cerrarse la app.
    static void Retry(Action action)
    {
        for (int attempt = 0; ; attempt++) {
            try { action(); return; }
            catch (IOException) { if (attempt >= 60) throw; }
            catch (UnauthorizedAccessException) { if (attempt >= 60) throw; }
            System.Threading.Thread.Sleep(250);
        }
    }
}
