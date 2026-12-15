// ChosToken — icono en la barra de menús de macOS.
//
// Arranca el motor incluido en la aplicación, muestra en la barra
// el porcentaje que menos te queda y, al pulsarlo, despliega el panel en un popover.
// Clic derecho: menú con ventana, actualizar, carpeta de datos, inicio automático y salir.
//
// Se compila con ./crear-app-mac.sh (usa Python 3 y swiftc de Xcode o sus
// herramientas de línea de comandos).

import Cocoa
import ServiceManagement
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate, NSWindowDelegate, WKNavigationDelegate {
    private var statusItem: NSStatusItem!
    private let popover = NSPopover()
    private var webView: WKWebView?
    private var releaseTimer: Timer?
    private var updatingTitle = false
    private var window: NSWindow?
    private var server: Process?
    private var baseURL: URL?
    private var timer: Timer?
    private var eventMonitor: Any?

    private let resources = Bundle.main.resourceURL!
    private let projectFolder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("ChosToken", isDirectory: true)
    private var input: Pipe?
    private var opening = false
    private var wantWindow = false
    private var manual = false
    private var stopping = false
    private var retries = 0
    private let logQueue = DispatchQueue(label: "chostoken.motor-log")
    // El motor es local: nunca debe pasar por el proxy del sistema (VPN o PAC corporativos).
    private lazy var localSession: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:]
        config.urlCache = nil
        return URLSession(configuration: config)
    }()
    private var pollFailures = 0  // como en Windows: un fallo suelto (p. ej. al despertar el Mac) no reinicia el motor

    // MARK: - Arranque

    private var termSource: DispatchSourceSignal?

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Si alguien cierra la app con kill/SIGTERM, apagamos también el servidor.
        signal(SIGTERM, SIG_IGN)
        termSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        termSource?.setEventHandler { NSApp.terminate(nil) }
        termSource?.resume()

        // Sin icono en el Dock la barra de menús no se ve, pero sus atajos (⌘W, ⌘R, ⌘C…)
        // siguen funcionando en la ventana y en el popover.
        let main = NSMenu()
        let appMenu = NSMenu(title: "ChosToken")
        appMenu.addItem(withTitle: "Actualizar ahora", action: #selector(refreshNow), keyEquivalent: "r").target = self
        appMenu.addItem(withTitle: "Cerrar ventana", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Salir de ChosToken", action: #selector(quit), keyEquivalent: "q").target = self
        main.addItem(withTitle: "ChosToken", action: nil, keyEquivalent: "").submenu = appMenu
        let edit = NSMenu(title: "Edición")
        edit.addItem(withTitle: "Deshacer", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Rehacer", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cortar", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copiar", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Pegar", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Seleccionar todo", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        main.addItem(withTitle: "Edición", action: nil, keyEquivalent: "").submenu = edit
        NSApp.mainMenu = main

        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            let logo = NSImage(contentsOf: resources.appendingPathComponent("assets/logo.png"))
            logo?.size = NSSize(width: 19, height: 19)
            button.image = logo
            button.imagePosition = .imageLeading
            button.title = " …"
            button.toolTip = "ChosToken"
            button.target = self
            button.action = #selector(clicked(_:))
            button.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }

        popover.behavior = .transient
        popover.animates = true
        popover.delegate = self

        wantWindow = !UserDefaults.standard.bool(forKey: "vistaInicial")
        startServer()
        // El servidor reutiliza los límites durante al menos dos minutos.
        timer = Timer.scheduledTimer(withTimeInterval: 125, repeats: true) { [weak self] _ in
            self?.updateTitle()
        }
        timer?.tolerance = 10
    }

    func applicationWillTerminate(_ notification: Notification) {
        stopping = true
        input?.fileHandleForWriting.closeFile()
    }

    private func startServer() {
        pollFailures = 0  // un fallo del motor anterior no cuenta para el nuevo
        let process = Process()
        let engine = resources.appendingPathComponent("motor")
        process.executableURL = engine.appendingPathComponent("bin/python3.14")
        process.arguments = ["-B", "-s", "-S", resources.appendingPathComponent("ai_usage.py").path,
                             "--no-open", "--parent-stdin", "--port", "0"]
        var env = ProcessInfo.processInfo.environment
        for key in Array(env.keys) where key.hasPrefix("PYTHON") || key == "__PYVENV_LAUNCHER__" {
            env.removeValue(forKey: key)
        }
        env["CHOSTOKEN_DATA"] = projectFolder.path
        env["PYTHONHOME"] = engine.path
        env["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "/usr/bin:/bin")
        process.environment = env
        process.currentDirectoryURL = resources
        let output = Pipe()
        let errors = Pipe()
        input = Pipe()
        process.standardInput = input
        process.standardOutput = output
        process.standardError = errors
        // Los avisos del motor van a motor.log (como en Windows) para poder diagnosticar en otros equipos.
        errors.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            self?.appendLog(data)
        }
        process.terminationHandler = { [weak self] child in
            DispatchQueue.main.async {
                guard let self, self.server === child, !self.stopping else { return }
                self.server = nil
                self.input = nil
                self.baseURL = nil
                self.updatingTitle = false
                self.retry()
            }
        }
        do {
            try process.run()
            server = process
        } catch {
            retry()
            return
        }
        // El propio motor comunica el puerto asignado por macOS en su primera línea. Se lee hasta el salto
        // de línea y después se sigue vaciando la salida para que el motor nunca se bloquee al escribir.
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) { [weak self] in
            guard let self, self.server === process, self.baseURL == nil, process.isRunning else { return }
            self.appendLog(Data("El motor no anunció su puerto en 20 s. Se reinicia.\n".utf8))
            process.terminate()
        }
        var buffer = Data()
        var announced = false
        output.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            guard !announced else { return }
            buffer.append(data)
            guard let end = buffer.firstIndex(of: 10) else { return }
            announced = true
            let bytes = buffer[buffer.startIndex..<end]
            DispatchQueue.main.async {
                guard self.server === process, process.isRunning else { return }
                guard let line = String(data: bytes, encoding: .utf8),
                      let url = URL(string: line.trimmingCharacters(in: .whitespacesAndNewlines)),
                      url.host == "127.0.0.1", url.scheme == "http" else {
                    process.terminate()
                    return
                }
                self.baseURL = url
                self.webView?.load(URLRequest(url: URL(string: "?embed=1", relativeTo: url)!))
                (self.window?.contentView as? WKWebView)?.load(URLRequest(url: url))
                self.updateTitle()
                if self.wantWindow {
                    self.wantWindow = false
                    UserDefaults.standard.set(true, forKey: "vistaInicial")
                    self.openWindow()
                } else if self.opening, let button = self.statusItem.button {
                    self.opening = false
                    self.togglePopover(button)
                }
            }
        }
    }

    private func appendLog(_ data: Data) {
        logQueue.async {
            let folder = self.projectFolder
            try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            let log = folder.appendingPathComponent("motor.log")
            // Rotación: como mucho 256 KB más la copia anterior (motor.log.old).
            if let size = (try? FileManager.default.attributesOfItem(atPath: log.path))?[.size] as? Int, size > 256 * 1024 {
                let old = folder.appendingPathComponent("motor.log.old")
                try? FileManager.default.removeItem(at: old)
                try? FileManager.default.moveItem(at: log, to: old)
            }
            let stamp = ISO8601DateFormatter.string(from: Date(), timeZone: .current, formatOptions: [.withFullDate, .withTime, .withColonSeparatorInTime, .withSpaceBetweenDateAndTime])
            let text = (String(data: data, encoding: .utf8) ?? "").split(separator: "\n", omittingEmptySubsequences: true)
                .map { "\(stamp) \($0)\n" }.joined()
            if !FileManager.default.fileExists(atPath: log.path) {
                FileManager.default.createFile(atPath: log.path, contents: nil)
            }
            if let file = try? FileHandle(forWritingTo: log) {
                defer { try? file.close() }
                _ = try? file.seekToEnd()
                try? file.write(contentsOf: Data(text.utf8))
            }
        }
    }

    private func retry() {
        retries = min(retries + 1, 6)
        showProblem("Motor desconectado. Reintentando…")
        DispatchQueue.main.asyncAfter(deadline: .now() + Double(min(30, 1 << retries))) {
            if !self.stopping && self.server == nil { self.startServer() }
        }
    }

    private func showProblem(_ message: String) {
        statusItem.button?.title = " !"
        statusItem.button?.toolTip = message
    }

    // MARK: - Texto de la barra

    /// Muestra lo que menos te queda (el límite más ajustado) entre las cuentas conectadas.
    private func updateTitle(force: Bool = false) {
        manual = manual || force
        guard let base = baseURL, !updatingTitle else { return }
        let requested = manual
        manual = false
        let path = "api/usage?bar=1" + (requested ? "&refresh=1" : "")
        var request = URLRequest(url: URL(string: path, relativeTo: base)!, timeoutInterval: 15)
        request.setValue("1", forHTTPHeaderField: "X-ChosToken")
        updatingTitle = true
        localSession.dataTask(with: request) { [weak self] data, response, _ in
            DispatchQueue.main.async {
                guard let self, self.baseURL == base else { return }
                self.updatingTitle = false
                guard let response = response as? HTTPURLResponse else {
                    self.pollFailures += 1
                    if self.pollFailures >= 2 || self.server?.isRunning != true {
                        self.pollFailures = 0
                        self.showProblem("El motor no responde. Reconectando…")
                        self.server?.terminate()
                    } else {
                        self.showProblem("El motor tarda en responder. Reintentando…")
                        DispatchQueue.main.asyncAfter(deadline: .now() + 5) {
                            if self.baseURL == base { self.updateTitle() }
                        }
                    }
                    return
                }
                self.pollFailures = 0
                let pending = response.statusCode == 202 || response.value(forHTTPHeaderField: "X-ChosToken-Updating") == "1"
                if let data, let rows = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] {
                    self.retries = 0
                    self.displayLimits(rows)
                } else if !pending {
                    self.showProblem("No se pudieron leer los límites")
                }
                if self.manual {
                    self.updateTitle()
                } else if pending {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 2) {
                        if self.baseURL == base { self.updateTitle() }
                    }
                } else {
                    let script = "typeof load === 'function' && void load(false)"
                    if self.popover.isShown { self.webView?.evaluateJavaScript(script) }
                    (self.window?.contentView as? WKWebView)?.evaluateJavaScript(script)
                }
            }
        }.resume()
    }

    private func displayLimits(_ rows: [[String: Any]]) {
        guard let button = statusItem.button else { return }
        func percentage(_ left: Double) -> String {
            left > 0 && left < 1 ? "<1" : String(Int(left.rounded()))
        }
        var lines: [String] = []
        var lowest: (Double, String)?
        for row in rows {
            guard let name = row["name"] as? String, let left = row["remaining"] as? Double else { continue }
            let offline = row["offline"] as? Bool == true
            let stale = row["stale"] as? Bool == true
            lines.append("\(name): \(percentage(left)) %" + (offline ? " (sin conectar)" : stale ? " (última lectura)" : ""))
            if !offline && !stale && left < (lowest?.0 ?? .infinity) { lowest = (left, name) }
        }
        guard let (left, name) = lowest else {
            button.title = lines.isEmpty ? "" : " —"
            button.toolTip = (["ChosToken · Sin cuotas actuales"] + lines).joined(separator: "\n")
            return
        }
        let color: NSColor = left.rounded() <= 10 ? .systemRed : left.rounded() <= 30 ? .systemOrange : .labelColor
        let title = NSAttributedString(string: " \(percentage(left))%", attributes: [
            .foregroundColor: color,
            .font: NSFont.monospacedDigitSystemFont(ofSize: NSFont.systemFontSize, weight: .medium),
        ])
        if !button.attributedTitle.isEqual(to: title) { button.attributedTitle = title }
        button.toolTip = "Lo más ajustado: \(name)\n\n" + lines.joined(separator: "\n")
    }

    // MARK: - Clics

    @objc private func clicked(_ sender: NSStatusBarButton) {
        let event = NSApp.currentEvent
        if event?.type == .rightMouseUp || event?.modifierFlags.contains(.control) == true {
            showMenu()
        } else {
            togglePopover(sender)
        }
    }

    private func togglePopover(_ sender: NSStatusBarButton) {
        if popover.isShown {
            popover.performClose(sender)
            return
        }
        guard let baseURL else {
            opening = true
            statusItem.button?.title = " Abriendo…"
            return
        }
        releaseTimer?.invalidate()
        // No arrancar WebKit para quien solo consulta el porcentaje de la barra.
        if webView == nil {
            let frame = sender.window?.screen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1200, height: 820)
            let size = NSSize(width: min(1180, frame.width - 30), height: min(780, frame.height - 44))
            let view = WKWebView(frame: NSRect(origin: .zero, size: size))
            view.navigationDelegate = self
            view.setValue(false, forKey: "drawsBackground")
            let controller = NSViewController()
            controller.view = view
            popover.contentViewController = controller
            popover.contentSize = size
            webView = view
            if let url = URL(string: "?embed=1", relativeTo: baseURL) {
                view.load(URLRequest(url: url))
            }
        } else {
            webView?.evaluateJavaScript("typeof setPanelOpen === 'function' && setPanelOpen(true)")
        }
        popover.show(relativeTo: sender.bounds, of: sender, preferredEdge: .minY)
        popover.contentViewController?.view.window?.makeKey()
        // Cerrar al pulsar fuera, como cualquier menú de la barra.
        eventMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in
            self?.popover.performClose(nil)
        }
    }

    func popoverDidClose(_ notification: Notification) {
        if let monitor = eventMonitor { NSEvent.removeMonitor(monitor) }
        eventMonitor = nil
        webView?.evaluateJavaScript("typeof setPanelOpen === 'function' && setPanelOpen(false)")
        // Conservar la vista en reaperturas rápidas y soltarla si se deja de usar.
        releaseTimer = Timer.scheduledTimer(withTimeInterval: 180, repeats: false) { [weak self] _ in
            guard let self, !self.popover.isShown else { return }
            self.popover.contentViewController = nil
            self.webView = nil
        }
        releaseTimer?.tolerance = 15
    }

    func windowWillClose(_ notification: Notification) {
        if notification.object as? NSWindow === window { window = nil }
    }

    private func showMenu() {
        let menu = NSMenu()
        menu.addItem(withTitle: "Abrir en ventana", action: #selector(openWindow), keyEquivalent: "o").target = self
        menu.addItem(withTitle: "Actualizar ahora", action: #selector(refreshNow), keyEquivalent: "r").target = self
        menu.addItem(withTitle: "Abrir carpeta de datos", action: #selector(openFolder), keyEquivalent: "").target = self
        // El inicio automático necesita macOS 13: en versiones anteriores no se ofrece.
        if #available(macOS 13.0, *) {
            menu.addItem(.separator())
            let login = menu.addItem(withTitle: "Abrir al iniciar sesión", action: #selector(toggleLogin), keyEquivalent: "")
            login.target = self
            login.state = SMAppService.mainApp.status == .enabled ? .on : .off
        }
        menu.addItem(.separator())
        menu.addItem(withTitle: "Salir de ChosToken", action: #selector(quit), keyEquivalent: "q").target = self
        statusItem.menu = menu
        statusItem.button?.performClick(nil)
        statusItem.menu = nil  // el clic izquierdo vuelve a abrir el panel
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        openWindow()
        return true
    }

    @objc private func openWindow() {
        guard let base = baseURL else {
            wantWindow = true
            statusItem.button?.title = " Abriendo…"
            return
        }
        if window == nil {
            let frame = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1450, height: 960)
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: min(1400, frame.width - 50), height: min(900, frame.height - 60)),
                             styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered, defer: false)
            w.title = "ChosToken"
            w.delegate = self
            w.isReleasedWhenClosed = false
            let view = WKWebView(frame: w.contentLayoutRect)
            view.navigationDelegate = self
            view.autoresizingMask = [.width, .height]
            view.load(URLRequest(url: base))
            w.contentView = view
            w.center()
            window = w
        }
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }

    @objc private func refreshNow() {
        updateTitle(force: true)
    }

    @objc private func openFolder() {
        try? FileManager.default.createDirectory(at: projectFolder, withIntermediateDirectories: true)
        NSWorkspace.shared.open(projectFolder)
    }

    @objc private func toggleLogin() {
        guard #available(macOS 13.0, *) else { return }
        do {
            if SMAppService.mainApp.status == .enabled {
                try SMAppService.mainApp.unregister()
            } else {
                try SMAppService.mainApp.register()
            }
        } catch {
            let alert = NSAlert()
            alert.messageText = "No se pudo cambiar el inicio automático"
            alert.informativeText = "Añádela a mano en Ajustes del Sistema → General → Ítems de inicio.\n\n\(error.localizedDescription)"
            alert.runModal()
        }
    }

    @objc private func quit() {
        NSApp.terminate(nil)
    }

    // La ventana de la aplicación solo navega por su propio servidor local.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url, let base = baseURL, url.scheme == base.scheme,
              url.host == base.host, url.port == base.port else {
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)  // solo en la barra de menús, sin icono en el Dock
app.run()
