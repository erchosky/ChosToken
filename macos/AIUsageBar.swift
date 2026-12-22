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
import UniformTypeIdentifiers
import UserNotifications
import WebKit

private final class LocalRequestDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

// WKUserContentController retiene a quien recibe sus mensajes: este intermediario evita el ciclo.
private final class PanelMessages: NSObject, WKScriptMessageHandler {
    weak var owner: AppDelegate?
    init(owner: AppDelegate) { self.owner = owner }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        owner?.panelMessage(message)
    }
}

// Conserva el último clic izquierdo para iniciar el arrastre nativo de la ventana desde la barra integrada.
private final class PanelWebView: WKWebView {
    private(set) var lastMouseDown: NSEvent?

    override func mouseDown(with event: NSEvent) {
        lastMouseDown = event
        super.mouseDown(with: event)
    }
}

/// Textos propios de la app (menús y avisos): español o, con macOS en otro idioma, inglés. Igual que en Windows.
private let systemInSpanish = (Locale.preferredLanguages.first ?? "es").lowercased().hasPrefix("es")
private func tr(_ spanish: String, _ english: String) -> String { systemInSpanish ? spanish : english }

private struct PendingAlert {
    let id: String
    let title: String
    let body: String
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate, NSWindowDelegate, WKNavigationDelegate, NSMenuItemValidation {
    private var statusItem: NSStatusItem!
    private let popover = NSPopover()
    private var popoverExpanded = false
    private let quickWidth: CGFloat = 350
    private var webView: WKWebView?
    private var releaseTimer: Timer?
    private var updatingTitle = false
    private var window: NSWindow?
    private var lastChromeState: String?
    private var lastWindowPresentation: Bool?
    private var reloadWindowOnPresent = false
    private var reloadPopoverOnPresent = false
    private var verifyingUpdate = false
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
    private var pollFailures = 0
    private let startupTimeoutSeconds: TimeInterval = 12
    private let maxStartupLineBytes = 512
    private let retryLimit = 5
    private var startupBytes = Data()
    private var startupDeadline: DispatchWorkItem?
    private var retryWork: DispatchWorkItem?
    private var engineOutput: FileHandle?
    private var engineProblem: String?
    private var seenAlertIds = Set<String>()
    private var downloadTargets: [ObjectIdentifier: URL] = [:]
    private var notificationsAuthRequested = false
    private var pendingAlerts: [PendingAlert] = []
    private lazy var localSession: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [
            "HTTPEnable": false, "HTTPSEnable": false, "SOCKSEnable": false,
            "ProxyAutoConfigEnable": false, "ProxyAutoDiscoveryEnable": false,
        ]
        config.httpShouldSetCookies = false
        return URLSession(configuration: config, delegate: LocalRequestDelegate(), delegateQueue: nil)
    }()

    // MARK: - Arranque

    private var termSource: DispatchSourceSignal?

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Si alguien cierra la app con kill/SIGTERM, apagamos también el servidor.
        signal(SIGTERM, SIG_IGN)
        termSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        termSource?.setEventHandler { NSApp.terminate(nil) }
        termSource?.resume()

        // La barra de menús solo se ve con la ventana abierta (entonces la app sale también en el Dock);
        // en el popover sus atajos (⌘R, ⌘C…) funcionan igual.
        let main = NSMenu()
        let appMenu = NSMenu(title: "ChosToken")
        appMenu.addItem(withTitle: tr("Actualizar ahora", "Refresh now"), action: #selector(refreshNow), keyEquivalent: "r").target = self
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: tr("Preferencias…", "Settings…"), action: #selector(openPreferences), keyEquivalent: ",").target = self
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: tr("Salir de ChosToken", "Quit ChosToken"), action: #selector(quit), keyEquivalent: "q").target = self
        main.addItem(withTitle: "ChosToken", action: nil, keyEquivalent: "").submenu = appMenu
        let edit = NSMenu(title: tr("Edición", "Edit"))
        edit.addItem(withTitle: tr("Deshacer", "Undo"), action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: tr("Rehacer", "Redo"), action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: tr("Cortar", "Cut"), action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: tr("Copiar", "Copy"), action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: tr("Pegar", "Paste"), action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: tr("Seleccionar todo", "Select All"), action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        main.addItem(withTitle: tr("Edición", "Edit"), action: nil, keyEquivalent: "").submenu = edit
        let view = NSMenu(title: tr("Visualización", "View"))
        view.addItem(withTitle: tr("Tamaño real", "Actual Size"), action: #selector(zoomReset), keyEquivalent: "0").target = self
        view.addItem(withTitle: tr("Ampliar", "Zoom In"), action: #selector(zoomIn), keyEquivalent: "+").target = self
        // En los teclados donde «+» va con Mayús, ⌘= también amplía.
        let plus = view.addItem(withTitle: tr("Ampliar", "Zoom In"), action: #selector(zoomIn), keyEquivalent: "=")
        plus.target = self
        plus.isHidden = true
        plus.allowsKeyEquivalentWhenHidden = true
        view.addItem(withTitle: tr("Reducir", "Zoom Out"), action: #selector(zoomOut), keyEquivalent: "-").target = self
        view.addItem(.separator())
        let full = view.addItem(withTitle: tr("Pantalla completa", "Full Screen"), action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        full.keyEquivalentModifierMask = [.command, .control]
        main.addItem(withTitle: tr("Visualización", "View"), action: nil, keyEquivalent: "").submenu = view
        let windows = NSMenu(title: tr("Ventana", "Window"))
        windows.addItem(withTitle: tr("Minimizar", "Minimize"), action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: tr("Zoom", "Zoom"), action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windows.addItem(.separator())
        windows.addItem(withTitle: tr("Cerrar ventana", "Close Window"), action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        main.addItem(withTitle: tr("Ventana", "Window"), action: nil, keyEquivalent: "").submenu = windows
        NSApp.windowsMenu = windows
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

        if let center = notificationCenter() {
            center.delegate = self
        }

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
        retryWork?.cancel()
        clearStartup()
        localSession.invalidateAndCancel()
        let child = server
        closeEngineInput()
        if let child, child.isRunning {
            let deadline = Date().addingTimeInterval(2.0)
            while child.isRunning && Date() < deadline {
                Thread.sleep(forTimeInterval: 0.05)
            }
            if child.isRunning {
                child.terminate()
                let grace = Date().addingTimeInterval(0.5)
                while child.isRunning && Date() < grace {
                    Thread.sleep(forTimeInterval: 0.05)
                }
            }
        }
    }

    private func startServer() {
        guard !stopping, server == nil else { return }
        pollFailures = 0
        engineProblem = nil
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
        input = Pipe()
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        process.terminationHandler = { [weak self] child in
            DispatchQueue.main.async {
                guard let self, self.server === child, !self.stopping else { return }
                self.clearStartup()
                self.closeEngineInput()
                self.server = nil
                self.baseURL = nil
                self.updatingTitle = false
                self.retry(self.engineProblem ?? tr("El motor se ha cerrado.", "The engine has closed."))
            }
        }
        do {
            try process.run()
            server = process
        } catch {
            closeEngineInput()
            retry(tr("No se pudo iniciar el motor incluido.", "Couldn't start the bundled engine."))
            return
        }

        // La primera línea llega por la tubería privada del proceso, nunca por un registro.
        engineOutput = output.fileHandleForReading
        engineOutput?.readabilityHandler = { [weak self, weak process] reader in
            let bytes = reader.availableData
            if bytes.isEmpty { reader.readabilityHandler = nil }
            DispatchQueue.main.async {
                guard let self, let process, self.server === process, self.baseURL == nil,
                      self.engineProblem == nil, !self.stopping else { return }
                self.readStartup(bytes, from: process)
            }
        }
        let deadline = DispatchWorkItem { [weak self, weak process] in
            guard let self, let process, self.server === process, self.baseURL == nil,
                  !self.stopping else { return }
            self.stopEngine(process, message: tr("El motor no anunció su puerto a tiempo.", "The engine didn't announce its port in time."))
        }
        startupDeadline = deadline
        DispatchQueue.main.asyncAfter(deadline: .now() + startupTimeoutSeconds, execute: deadline)
    }

    private func readStartup(_ bytes: Data, from process: Process) {
        guard !bytes.isEmpty else {
            stopEngine(process, message: tr("El motor cerró la conexión de arranque.", "The engine closed the startup connection."))
            return
        }
        startupBytes.append(bytes.prefix(maxStartupLineBytes + 1 - startupBytes.count))
        guard let end = startupBytes.firstIndex(of: 10) else {
            if startupBytes.count > maxStartupLineBytes {
                stopEngine(process, message: tr("La respuesta de arranque no es válida.", "The startup response isn't valid."))
            }
            return
        }
        guard end <= maxStartupLineBytes,
              let line = String(data: startupBytes[..<end], encoding: .utf8),
              let url = startupURL(from: line) else {
            stopEngine(process, message: tr("La respuesta de arranque no es válida.", "The startup response isn't valid."))
            return
        }
        startupDeadline?.cancel()
        startupDeadline = nil
        startupBytes.removeAll()
        baseURL = url
        // Un motor nuevo cambia la dirección/clave. No recargues WebKit hasta que vaya a verse.
        reloadWindowOnPresent = window?.contentView is WKWebView
        reloadPopoverOnPresent = webView != nil
        if reloadPopoverOnPresent && popover.isShown, let embedded = embedURL(from: url) {
            reloadPopoverOnPresent = false
            popoverExpanded = false  // la página nueva vuelve a ser la vista rápida
            webView?.load(URLRequest(url: embedded))
        }
        if reloadWindowOnPresent { syncPresentation(force: true) }
        updateTitle()
        if wantWindow {
            wantWindow = false
            UserDefaults.standard.set(true, forKey: "vistaInicial")
            openWindow()
        } else if opening, let button = statusItem.button {
            opening = false
            togglePopover(button)
        }
    }

    private func startupURL(from line: String) -> URL? {
        guard let parts = URLComponents(string: line.trimmingCharacters(in: .newlines)),
              parts.scheme == "http", parts.host == "127.0.0.1",
              let port = parts.port, (1...65535).contains(port),
              parts.percentEncodedPath == "/", parts.query == nil,
              parts.user == nil, parts.password == nil, let capability = parts.fragment,
              parts.percentEncodedFragment == capability, capability.utf8.count == 64,
              capability.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else {
            return nil
        }
        return parts.url
    }

    private func embedURL(from url: URL) -> URL? {
        var parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
        parts?.queryItems = [URLQueryItem(name: "embed", value: "1"), URLQueryItem(name: "rapida", value: "1")]
        return parts?.url
    }

    private func windowURL(from url: URL) -> URL? {
        var parts = URLComponents(url: url, resolvingAgainstBaseURL: false)
        parts?.queryItems = [URLQueryItem(name: "mac", value: "1")]
        return parts?.url
    }

    private func clearStartup() {
        startupDeadline?.cancel()
        startupDeadline = nil
        engineOutput?.readabilityHandler = nil
        engineOutput = nil
        startupBytes.removeAll()
    }

    private func closeEngineInput() {
        try? input?.fileHandleForWriting.close()
        input = nil
    }

    private func stopEngine(_ process: Process, message: String) {
        engineProblem = message
        baseURL = nil
        clearStartup()
        closeEngineInput()
        showProblem(message)
        guard process.isRunning else { return }
        process.terminate()
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self, weak process] in
            guard let self, let process, self.server === process, process.isRunning else { return }
            kill(process.processIdentifier, SIGKILL)
        }
    }

    private func retry(_ reason: String) {
        guard retries < retryLimit else {
            showProblem(reason + tr(" Usa «Actualizar ahora» para reintentar.", " Use “Refresh now” to try again."))
            return
        }
        retries += 1
        showProblem(reason + " Reintentando.")
        let task = DispatchWorkItem { [weak self] in
            guard let self else { return }
            self.retryWork = nil
            self.startServer()
        }
        retryWork = task
        DispatchQueue.main.asyncAfter(deadline: .now() + Double(min(30, 1 << retries)), execute: task)
    }

    private func showProblem(_ message: String) {
        statusItem.button?.title = " !"
        statusItem.button?.toolTip = message
    }

    // MARK: - Texto de la barra

    /// Muestra lo que menos te queda (el límite más ajustado) entre las cuentas conectadas.
    private func updateTitle(force: Bool = false) {
        manual = manual || force
        guard let base = baseURL, let capability = base.fragment, !updatingTitle else { return }
        let requested = manual
        manual = false
        let path = "api/usage?compact=1&wait=1" + (requested ? "&refresh=1" : "")
        var request = URLRequest(url: URL(string: path, relativeTo: base)!, timeoutInterval: 6)
        request.setValue(capability, forHTTPHeaderField: "X-ChosToken")
        updatingTitle = true
        localSession.dataTask(with: request) { [weak self] data, response, _ in
            DispatchQueue.main.async {
                guard let self, self.baseURL == base else { return }
                self.updatingTitle = false
                guard let response = response as? HTTPURLResponse else {
                    self.pollFailures += 1
                    if self.pollFailures >= 2 || self.server?.isRunning != true {
                        self.pollFailures = 0
                        if let process = self.server {
                            self.stopEngine(process, message: tr("El motor no responde.", "The engine isn't responding."))
                        }
                    } else {
                        self.showProblem(tr("El motor tarda en responder. Reintentando…", "The engine is taking a while to respond. Retrying…"))
                        DispatchQueue.main.asyncAfter(deadline: .now() + 5) {
                            if self.baseURL == base { self.updateTitle() }
                        }
                    }
                    return
                }
                self.pollFailures = 0
                let pending = response.statusCode == 202 || response.value(forHTTPHeaderField: "X-ChosToken-Updating") == "1"
                if let data, let json = try? JSONSerialization.jsonObject(with: data) {
                    if let payload = json as? [String: Any], let rows = payload["bar"] as? [[String: Any]] {
                        self.retries = 0
                        if let low = payload["notifyLowPercent"] as? Double { self.lowPercent = low }
                        self.displayLimits(rows, barText: payload["barText"] as? String, barDisplay: payload["barDisplay"] as? String)
                        self.handleAlerts(from: payload)
                    } else if let rows = json as? [[String: Any]] {
                        self.retries = 0
                        self.displayLimits(rows)
                    } else if !pending {
                        self.showProblem(tr("No se pudieron leer los límites", "Couldn't read the limits"))
                    }
                } else if !pending {
                    self.showProblem(tr("No se pudieron leer los límites", "Couldn't read the limits"))
                }
                if self.manual {
                    self.updateTitle()
                } else if pending {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                        if self.baseURL == base { self.updateTitle() }
                    }
                } else {
                    let script = "typeof load === 'function' && void load(false)"
                    if self.popover.isShown { self.webView?.evaluateJavaScript(script) }
                    if self.windowPresented {
                        (self.window?.contentView as? WKWebView)?.evaluateJavaScript(script)
                    }
                }
            }
        }.resume()
    }

    /// Umbral de aviso de Preferencias: con él se colorean también las tarjetas, OBS y Stream Deck.
    private var lowPercent = 20.0

    private func limitColor(_ left: Double) -> NSColor {
        if left.rounded() <= max(5, lowPercent / 2) { return .systemRed }
        return left.rounded() <= lowPercent ? .systemOrange : .labelColor
    }

    private func displayLimits(_ rows: [[String: Any]], barText: String? = nil, barDisplay: String? = nil) {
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
            lines.append("\(name): \(percentage(left)) %" + (offline ? tr(" (sin conectar)", " (offline)") : stale ? tr(" (última lectura)", " (last reading)") : ""))
            if !offline && !stale && left < (lowest?.0 ?? .infinity) { lowest = (left, name) }
        }
        if let custom = barText, !custom.isEmpty, let mode = barDisplay, mode != "min" {
            let title = NSAttributedString(string: " \(custom)", attributes: [
                .foregroundColor: NSColor.labelColor,
                .font: NSFont.monospacedDigitSystemFont(ofSize: NSFont.systemFontSize, weight: .medium),
            ])
            if !button.attributedTitle.isEqual(to: title) { button.attributedTitle = title }
            let header = lowest.map { tr("Lo más ajustado: \($0.1)", "Tightest: \($0.1)") } ?? "ChosToken"
            button.toolTip = ([header, ""] + lines).joined(separator: "\n")
            return
        }
        guard let (left, name) = lowest else {
            button.title = lines.isEmpty ? "" : " —"
            button.toolTip = ([tr("ChosToken · Sin cuotas actuales", "ChosToken · No current quotas")] + lines).joined(separator: "\n")
            return
        }
        let title = NSAttributedString(string: " \(percentage(left))%", attributes: [
            .foregroundColor: limitColor(left),
            .font: NSFont.monospacedDigitSystemFont(ofSize: NSFont.systemFontSize, weight: .medium),
        ])
        if !button.attributedTitle.isEqual(to: title) { button.attributedTitle = title }
        button.toolTip = tr("Lo más ajustado: ", "Tightest: ") + "\(name)\n\n" + lines.joined(separator: "\n")
    }

    // MARK: - Notificaciones

    /// Solo toca UNUserNotificationCenter dentro de un paquete .app válido; fuera de él macOS lanza una excepción.
    private func notificationCenter() -> UNUserNotificationCenter? {
        guard Bundle.main.bundleIdentifier != nil,
              Bundle.main.bundleURL.pathExtension == "app" else {
            return nil
        }
        return UNUserNotificationCenter.current()
    }

    private func resolvedAlertLanguage(_ lang: String?) -> String {
        switch lang?.lowercased() {
        case "es": return "es"
        case "en": return "en"
        default:
            let preferred = Locale.preferredLanguages.first?.lowercased() ?? "es"
            return preferred.hasPrefix("es") ? "es" : "en"
        }
    }

    private func localizedAlertText(_ value: Any?, lang: String) -> String? {
        if let direct = (value as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) {
            return direct.isEmpty ? nil : direct
        }
        guard let dict = value as? [String: Any] else { return nil }
        let fallback = lang == "es" ? "en" : "es"
        if let primary = (dict[lang] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines), !primary.isEmpty {
            return primary
        }
        if let secondary = (dict[fallback] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines), !secondary.isEmpty {
            return secondary
        }
        return nil
    }

    private func handleAlerts(from payload: [String: Any]) {
        let enabled = (payload["notifyEnabled"] as? Bool) ?? true
        guard enabled,
              let alerts = payload["alerts"] as? [[String: Any]],
              !alerts.isEmpty,
              let center = notificationCenter() else {
            return
        }
        let lang = resolvedAlertLanguage(payload["lang"] as? String)
        var fresh: [PendingAlert] = []
        for alert in alerts {
            guard let id = alert["id"] as? String, !id.isEmpty, !seenAlertIds.contains(id) else {
                continue
            }
            seenAlertIds.insert(id)
            let title = localizedAlertText(alert["title"], lang: lang) ?? "ChosToken"
            let body = localizedAlertText(alert["body"], lang: lang) ?? ""
            if body.isEmpty && title == "ChosToken" { continue }
            fresh.append(PendingAlert(id: id, title: title, body: body))
        }
        if seenAlertIds.count > 500 {
            let currentIds = Set(alerts.compactMap { $0["id"] as? String })
            seenAlertIds.formIntersection(currentIds)
        }
        guard !fresh.isEmpty else { return }

        pendingAlerts.append(contentsOf: fresh)
        center.delegate = self
        // El permiso se consulta cada vez: puede cambiar en Ajustes del Sistema con ChosToken abierto.
        center.getNotificationSettings { [weak self] settings in
            let status = settings.authorizationStatus
            DispatchQueue.main.async {
                guard let self else { return }
                if status == .notDetermined {
                    self.requestNotifications(center)
                } else {
                    self.flushPendingAlerts(granted: status != .denied, center: center)
                }
            }
        }
    }

    private func requestNotifications(_ center: UNUserNotificationCenter) {
        guard !notificationsAuthRequested else { return }  // los avisos pendientes esperan a la respuesta
        notificationsAuthRequested = true
        center.requestAuthorization(options: [.alert, .sound]) { [weak self] granted, _ in
            DispatchQueue.main.async {
                guard let self else { return }
                self.notificationsAuthRequested = false
                self.flushPendingAlerts(granted: granted, center: center)
            }
        }
    }

    private func flushPendingAlerts(granted: Bool, center: UNUserNotificationCenter) {
        let queued = pendingAlerts
        pendingAlerts.removeAll()
        guard granted else { return }
        for alert in queued { deliverNotification(alert, center: center) }
    }

    private func deliverNotification(_ alert: PendingAlert, center: UNUserNotificationCenter) {
        let content = UNMutableNotificationContent()
        content.title = alert.title
        content.body = alert.body
        content.sound = .default
        let request = UNNotificationRequest(identifier: "chostoken.alert.\(alert.id)", content: content, trigger: nil)
        center.add(request) { _ in }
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
            if server == nil && retryWork == nil {
                retries = 0
                startServer()
            }
            return
        }
        releaseTimer?.invalidate()
        // No arrancar WebKit para quien solo consulta el porcentaje de la barra.
        if webView == nil {
            let size = NSSize(width: quickWidth, height: 320)
            let view = makeWebView(frame: NSRect(origin: .zero, size: size))
            view.navigationDelegate = self
            view.uiDelegate = self
            view.setValue(false, forKey: "drawsBackground")
            let controller = NSViewController()
            controller.view = view
            popover.contentViewController = controller
            popover.contentSize = size
            webView = view
            reloadPopoverOnPresent = false
            if let url = embedURL(from: baseURL) {
                view.load(URLRequest(url: url))
            }
        } else if reloadPopoverOnPresent, let url = embedURL(from: baseURL) {
            reloadPopoverOnPresent = false
            webView?.load(URLRequest(url: url))
        } else {
            webView?.evaluateJavaScript("typeof setMiniView === 'function' && setMiniView(true);"
                + "typeof setPanelOpen === 'function' && setPanelOpen(true)")
        }
        popoverExpanded = false
        popover.show(relativeTo: sender.bounds, of: sender, preferredEdge: .minY)
        popover.contentViewController?.view.window?.makeKey()
        // Cerrar al pulsar fuera, como cualquier menú de la barra.
        eventMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in
            self?.popover.performClose(nil)
        }
    }

    private func screenLimit() -> NSSize {
        let frame = statusItem.button?.window?.screen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1200, height: 820)
        return NSSize(width: min(1180, frame.width - 30), height: min(780, frame.height - 44))
    }

    /// La vista rápida pide su altura según las cuentas que haya; ampliada ocupa lo que ocupaba el panel.
    private func resizePopover(quickHeight: CGFloat? = nil) {
        let limit = screenLimit()
        if let height = quickHeight {
            guard !popoverExpanded else { return }
            popover.contentSize = NSSize(width: quickWidth, height: min(max(140, height), limit.height))
        } else {
            popoverExpanded = true
            popover.contentSize = limit
        }
    }

    func popoverDidClose(_ notification: Notification) {
        if popoverExpanded {
            // Al volver a abrirla empieza otra vez en pequeño.
            popoverExpanded = false
            popover.contentSize = NSSize(width: quickWidth, height: 320)
        }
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
        if notification.object as? NSWindow === window {
            window = nil
            lastChromeState = nil
            lastWindowPresentation = nil
            reloadWindowOnPresent = false
            wantPreferences = false
            // Sin ventana vuelve a vivir solo en la barra de menús, sin icono en el Dock.
            DispatchQueue.main.async { [weak self] in
                if self?.window == nil { NSApp.setActivationPolicy(.accessory) }
            }
        }
    }

    private var windowPresented: Bool {
        guard let w = window else { return false }
        return !NSApp.isHidden && w.isVisible && !w.isMiniaturized && w.occlusionState.contains(.visible)
    }

    private func syncPresentation(force: Bool = false) {
        guard let view = window?.contentView as? WKWebView else { return }
        let visible = windowPresented
        if visible && reloadWindowOnPresent, let base = baseURL, let url = windowURL(from: base) {
            reloadWindowOnPresent = false
            lastWindowPresentation = true
            view.load(URLRequest(url: url))
            return
        }
        guard force || visible != lastWindowPresentation else { return }
        lastWindowPresentation = visible
        view.evaluateJavaScript("typeof setPanelOpen === 'function' && setPanelOpen(\(visible))")
    }

    func windowDidMiniaturize(_ notification: Notification) { syncPresentation() }
    func windowDidDeminiaturize(_ notification: Notification) { syncPresentation() }
    func windowDidChangeOcclusionState(_ notification: Notification) { syncPresentation() }
    func applicationDidHide(_ notification: Notification) { syncPresentation() }
    func applicationDidUnhide(_ notification: Notification) { syncPresentation() }

    func windowDidResize(_ notification: Notification) {
        if notification.object as? NSWindow === window { syncWindowChrome() }
    }

    func windowDidBecomeKey(_ notification: Notification) {
        if notification.object as? NSWindow === window { syncWindowChrome() }
    }

    func windowDidResignKey(_ notification: Notification) {
        if notification.object as? NSWindow === window { syncWindowChrome() }
    }

    func windowWillEnterFullScreen(_ notification: Notification) {
        if notification.object as? NSWindow === window { syncWindowChrome(fullScreenOverride: true) }
    }

    func windowDidEnterFullScreen(_ notification: Notification) {
        if notification.object as? NSWindow === window {
            syncWindowChrome(fullScreenOverride: true)
            DispatchQueue.main.async { [weak self] in self?.syncWindowChrome(fullScreenOverride: true) }
        }
    }

    func windowWillExitFullScreen(_ notification: Notification) {
        if notification.object as? NSWindow === window { syncWindowChrome(fullScreenOverride: false) }
    }

    func windowDidExitFullScreen(_ notification: Notification) {
        if notification.object as? NSWindow === window {
            syncWindowChrome(fullScreenOverride: false)
            DispatchQueue.main.async { [weak self] in self?.syncWindowChrome(fullScreenOverride: false) }
        }
    }

    /// Mide los semáforos de macOS para alinear la barra integrada en cualquier versión del sistema.
    private func syncWindowChrome(fullScreenOverride: Bool? = nil, force: Bool = false) {
        guard let w = window, let view = w.contentView as? WKWebView else { return }
        let fullScreen = fullScreenOverride ?? w.styleMask.contains(.fullScreen)
        let active = w.isKeyWindow
        var left = 18
        var height = 52
        if !fullScreen,
           let close = w.standardWindowButton(.closeButton),
           let zoom = w.standardWindowButton(.zoomButton) {
            let closeRect = close.convert(close.bounds, to: nil)
            let zoomRect = zoom.convert(zoom.bounds, to: nil)
            let centerY = w.frame.height - closeRect.midY
            if centerY > 10 && centerY < 60 {
                height = max(48, Int(round(centerY * 2)))
            }
            if zoomRect.maxX > 20 && zoomRect.maxX < 200 {
                left = max(84, Int(ceil(zoomRect.maxX)) + 18)
            } else {
                left = 96
            }
        }
        // La página mide en sus píxeles: con zoom, el hueco de los semáforos ocupa menos (o más) de ellos.
        left = Int((CGFloat(left) / view.pageZoom).rounded(.up))
        height = Int((CGFloat(height) / view.pageZoom).rounded(.up))
        let state = "\(left),\(height),\(fullScreen),\(active)"
        if !force && state == lastChromeState { return }
        lastChromeState = state
        view.evaluateJavaScript(
            "typeof setMacChrome === 'function' && setMacChrome(\(left), \(height), \(fullScreen), \(active))"
        )
    }

    private func showMenu() {
        let menu = NSMenu()
        menu.addItem(withTitle: tr("Abrir en ventana", "Open in window"), action: #selector(openWindow), keyEquivalent: "o").target = self
        menu.addItem(withTitle: tr("Actualizar ahora", "Refresh now"), action: #selector(refreshNow), keyEquivalent: "r").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: tr("Abrir carpeta de datos", "Open data folder"), action: #selector(openFolder), keyEquivalent: "").target = self
        if updateReady() {
            menu.addItem(withTitle: tr("Instalar actualización…", "Install update…"), action: #selector(confirmMenuUpdate), keyEquivalent: "").target = self
        }
        // El inicio automático necesita macOS 13: en versiones anteriores no se ofrece.
        if #available(macOS 13.0, *) {
            menu.addItem(.separator())
            let login = menu.addItem(withTitle: tr("Abrir al iniciar sesión", "Open at login"), action: #selector(toggleLogin), keyEquivalent: "")
            login.target = self
            login.state = SMAppService.mainApp.status == .enabled ? .on : .off
        }
        menu.addItem(.separator())
        menu.addItem(withTitle: tr("Salir de ChosToken", "Quit ChosToken"), action: #selector(quit), keyEquivalent: "q").target = self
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
            if server == nil && retryWork == nil {
                retries = 0
                startServer()
            }
            return
        }
        if window == nil {
            let frame = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1450, height: 960)
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: min(1400, frame.width - 50), height: min(900, frame.height - 60)),
                             styleMask: [.titled, .closable, .resizable, .miniaturizable, .fullSizeContentView], backing: .buffered, defer: false)
            w.title = "ChosToken"
            w.titleVisibility = .hidden
            w.titlebarAppearsTransparent = true
            w.titlebarSeparatorStyle = .none
            w.appearance = NSAppearance(named: .darkAqua)
            w.backgroundColor = NSColor(srgbRed: 19 / 255, green: 21 / 255, blue: 29 / 255, alpha: 1)
            w.minSize = NSSize(width: 680, height: 480)
            // Barra de herramientas vacía en estilo unificado para centrar los semáforos con las esquinas modernas de macOS.
            let toolbar = NSToolbar(identifier: "ChosToken.Barra")
            toolbar.displayMode = .iconOnly
            toolbar.allowsUserCustomization = false
            w.toolbar = toolbar
            w.toolbarStyle = .unified
            w.delegate = self
            w.isReleasedWhenClosed = false
            let view = makeWebView(frame: w.contentView?.bounds ?? w.contentLayoutRect)
            view.navigationDelegate = self
            view.uiDelegate = self
            view.setValue(false, forKey: "drawsBackground")
            view.autoresizingMask = [.width, .height]
            view.pageZoom = savedZoom
            view.load(URLRequest(url: windowURL(from: base) ?? base))
            w.contentView = view
            w.center()
            window = w
        }
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
        syncWindowChrome()
    }

    // MARK: - Preferencias y zoom de la ventana

    /// Se piden antes de que la página esté lista: `didFinish` las abre.
    private var wantPreferences = false

    @objc private func openPreferences() {
        let ready = (window?.contentView as? WKWebView).map { !$0.isLoading } ?? false
        wantPreferences = !ready
        openWindow()
        if ready { showPreferences() }
    }

    private func showPreferences() {
        (window?.contentView as? WKWebView)?.evaluateJavaScript(
            "document.querySelector('dialog[open]') || document.getElementById('prefsOpen')?.click()")
    }

    private static let zoomSteps: [CGFloat] = [0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2]

    private var savedZoom: CGFloat {
        let value = CGFloat(UserDefaults.standard.double(forKey: "panelZoom"))
        return Self.zoomSteps.contains(value) ? value : 1
    }

    @objc private func zoomIn() { setZoom(Self.zoomSteps.first { $0 > savedZoom + 0.01 }) }
    @objc private func zoomOut() { setZoom(Self.zoomSteps.last { $0 < savedZoom - 0.01 }) }
    @objc private func zoomReset() { setZoom(1) }

    private func setZoom(_ value: CGFloat?) {
        guard let value, let view = window?.contentView as? WKWebView else { return }
        UserDefaults.standard.set(Double(value), forKey: "panelZoom")
        view.pageZoom = value
        syncWindowChrome(force: true)
    }

    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        switch item.action {
        case #selector(zoomIn): return window != nil && savedZoom < Self.zoomSteps.last!
        case #selector(zoomOut): return window != nil && savedZoom > Self.zoomSteps.first!
        case #selector(zoomReset): return window != nil && savedZoom != 1
        default: return true
        }
    }

    @objc private func refreshNow() {
        if server == nil {
            retryWork?.cancel()
            retryWork = nil
            retries = 0
            startServer()
        } else {
            updateTitle(force: true)
        }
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
            alert.messageText = tr("No se pudo cambiar el inicio automático", "Couldn't change automatic startup")
            alert.informativeText = tr("Añádela a mano en Ajustes del Sistema → General → Ítems de inicio.\n\n\(error.localizedDescription)", "Add it manually in System Settings → General → Login Items.\n\n\(error.localizedDescription)")
            alert.runModal()
        }
    }

    @objc private func quit() {
        NSApp.terminate(nil)
    }

    // MARK: - Actualizaciones

    // El motor descarga y comprueba la versión nueva en la carpeta de datos. Aquí solo se sustituye la app:
    // un proceso aparte espera a que se cierre, la cambia (conservando la anterior si algo falla) y la abre.
    private var updateFolder: URL { projectFolder.appendingPathComponent("actualizacion", isDirectory: true) }

    private func makeWebView(frame: NSRect) -> PanelWebView {
        let config = WKWebViewConfiguration()
        config.userContentController.add(PanelMessages(owner: self), name: "chostoken")
        return PanelWebView(frame: frame, configuration: config)
    }

    fileprivate func panelMessage(_ message: WKScriptMessage) {
        // Solo el panel de este motor, en su marco principal, puede enviar órdenes a la app.
        guard message.frameInfo.isMainFrame, let base = baseURL,
              message.frameInfo.securityOrigin.host == base.host,
              message.frameInfo.securityOrigin.port == base.port ?? 0,
              let action = message.body as? String else { return }
        switch action {
        case "instalar-actualizacion":
            installUpdate()
        case "arrastrar-ventana":
            guard let w = window, message.webView === w.contentView,
                  let web = message.webView as? PanelWebView,
                  let event = web.lastMouseDown,
                  ProcessInfo.processInfo.systemUptime - event.timestamp < 0.35,
                  (NSEvent.pressedMouseButtons & 1) != 0 else { return }
            w.performDrag(with: event)
        case "doble-clic-barra":
            guard let w = window, message.webView === w.contentView else { return }
            let pref = UserDefaults.standard.string(forKey: "AppleActionOnDoubleClick") ?? "Maximize"
            if pref == "Minimize" {
                w.miniaturize(nil)
            } else if pref != "None" {
                w.performZoom(nil)
            }
        case "autostart:get":
            if #available(macOS 13.0, *) {
                let on = SMAppService.mainApp.status == .enabled
                message.webView?.evaluateJavaScript("typeof setAutostartState === 'function' && setAutostartState(\(on ? "true" : "false"))")
            }
        case "autostart:on", "autostart:off":
            if #available(macOS 13.0, *) {
                do {
                    if action == "autostart:on" { try SMAppService.mainApp.register() }
                    else { try SMAppService.mainApp.unregister() }
                } catch { }
                let on = SMAppService.mainApp.status == .enabled
                message.webView?.evaluateJavaScript("typeof setAutostartState === 'function' && setAutostartState(\(on ? "true" : "false"))")
            }
        case "vista-rapida:ampliar":
            guard message.webView === webView else { return }
            resizePopover()
        default:
            let prefix = "vista-rapida:alto:"
            guard message.webView === webView, action.hasPrefix(prefix),
                  let height = Double(action.dropFirst(prefix.count)), height.isFinite else { return }
            resizePopover(quickHeight: CGFloat(height))
        }
    }

    private func updateReady() -> Bool {
        let staged = updateFolder.appendingPathComponent("ChosToken.app")
        return FileManager.default.fileExists(atPath: updateFolder.appendingPathComponent("listo.json").path)
            && FileManager.default.isExecutableFile(atPath: staged.appendingPathComponent("Contents/MacOS/ChosToken").path)
            && Bundle(url: staged)?.bundleIdentifier == Bundle.main.bundleIdentifier
    }

    /// El motor ya comprobó la descarga, pero la carpeta de datos la puede escribir cualquier programa del usuario.
    /// Justo antes de sustituir la app (como hace Windows con el SHA-256 del instalador) se vuelve a comprobar
    /// que su versión es la de listo.json y que su firma sigue siendo válida.
    private nonisolated static func stagedIntact(in updateFolder: URL) -> Bool {
        let staged = updateFolder.appendingPathComponent("ChosToken.app")
        guard let readyData = try? Data(contentsOf: updateFolder.appendingPathComponent("listo.json")),
              let ready = (try? JSONSerialization.jsonObject(with: readyData)) as? [String: Any],
              let version = ready["version"] as? String,
              let infoData = try? Data(contentsOf: staged.appendingPathComponent("Contents/Resources/build-info.json")),
              let info = (try? JSONSerialization.jsonObject(with: infoData)) as? [String: Any],
              info["version"] as? String == version else { return false }
        let check = Process()
        check.executableURL = URL(fileURLWithPath: "/usr/bin/codesign")
        check.arguments = ["--verify", "--deep", "--strict", staged.path]
        check.standardInput = FileHandle.nullDevice
        check.standardOutput = FileHandle.nullDevice
        check.standardError = FileHandle.nullDevice
        do { try check.run() } catch { return false }
        check.waitUntilExit()
        return check.terminationStatus == 0
    }

    private func updateProblem(_ text: String) {
        let alert = NSAlert()
        alert.messageText = tr("No se puede instalar la actualización", "The update can't be installed")
        alert.informativeText = text
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }

    @objc private func confirmMenuUpdate() {
        let alert = NSAlert()
        alert.messageText = tr("¿Reiniciar e instalar la actualización?", "Restart and install the update?")
        alert.informativeText = tr("ChosToken se cerrará. Guarda los cambios pendientes antes de continuar.", "ChosToken will close. Save pending changes before continuing.")
        alert.addButton(withTitle: tr("Cancelar", "Cancel"))
        alert.addButton(withTitle: tr("Reiniciar e instalar", "Restart and install"))
        NSApp.activate(ignoringOtherApps: true)
        if alert.runModal() == .alertSecondButtonReturn { installUpdate() }
    }

    @objc private func installUpdate() {
        guard !verifyingUpdate && !stopping else { return }
        let app = Bundle.main.bundleURL.standardizedFileURL
        let parent = app.deletingLastPathComponent()
        guard updateReady() else {
            updateProblem(tr("No hay ninguna versión nueva descargada. Búscala otra vez desde el panel.", "There is no new version downloaded. Check for it again from the panel."))
            return
        }
        // macOS abre las apps recién descargadas desde una copia temporal de solo lectura.
        guard app.pathExtension == "app", !app.path.contains("/AppTranslocation/") else {
            updateProblem(tr("Mueve ChosToken a la carpeta Aplicaciones, ábrelo desde allí y vuelve a intentarlo.", "Move ChosToken to the Applications folder, open it from there and try again."))
            return
        }
        guard FileManager.default.isWritableFile(atPath: parent.path) else {
            updateProblem(tr("No tienes permiso para cambiar ChosToken en \(parent.path). Muévelo a una carpeta tuya o a Aplicaciones.", "You don't have permission to replace ChosToken in \(parent.path). Move it to a folder you own or to Applications."))
            return
        }
        verifyingUpdate = true
        let folder = updateFolder
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let marker = folder.appendingPathComponent("listo.json")
            let before = try? marker.resourceValues(forKeys: [.fileResourceIdentifierKey, .contentModificationDateKey])
            let valid = AppDelegate.stagedIntact(in: folder)
            if !valid, let before, let after = try? marker.resourceValues(forKeys: [.fileResourceIdentifierKey, .contentModificationDateKey]),
               let first = before.fileResourceIdentifier as? NSObject, let last = after.fileResourceIdentifier as? NSObject,
               first.isEqual(last), before.contentModificationDate == after.contentModificationDate {
                // Invalida el marcador de esta entrega; no borra el árbol de una descarga posterior.
                try? FileManager.default.removeItem(at: marker)
            }
            DispatchQueue.main.async {
                guard let self, !self.stopping else { return }
                defer { self.verifyingUpdate = false }
                guard valid && self.updateReady() else {
                    self.updateProblem(tr("No se pudo verificar la actualización. Busca la actualización otra vez desde el panel.", "The update couldn't be verified. Check for updates again from the panel."))
                    return
                }
                self.launchVerifiedUpdate(app: app, parent: parent)
            }
        }
    }

    private func launchVerifiedUpdate(app: URL, parent: URL) {
        // Si la app o su motor no se han cerrado en 2 minutos, no se toca nada: mover una app abierta la puede dejar rota.
        let script = """
        pid="$1"; app="$2"; new="$3"; old="$4"; engine="$5"
        i=0
        while [ "$i" -lt 1200 ]; do
          app_up=0; eng_up=0
          kill -0 "$pid" 2>/dev/null && app_up=1
          [ "$engine" -gt 0 ] 2>/dev/null && kill -0 "$engine" 2>/dev/null && eng_up=1
          [ "$app_up" -eq 0 ] && [ "$eng_up" -eq 0 ] && break
          sleep 0.1; i=$((i + 1))
        done
        if kill -0 "$pid" 2>/dev/null; then exit 1; fi
        if [ "$engine" -gt 0 ] 2>/dev/null && kill -0 "$engine" 2>/dev/null; then exit 1; fi
        rm -rf "$old"
        if [ -e "$old" ]; then exit 1; fi
        if mv "$app" "$old"; then
          if mv "$new" "$app"; then rm -rf "$old"; else rm -rf "$app"; mv "$old" "$app"; fi
        fi
        /usr/bin/open "$app"
        """
        let enginePid = (server?.isRunning == true) ? Int(server?.processIdentifier ?? 0) : 0
        let helper = Process()
        helper.executableURL = URL(fileURLWithPath: "/bin/sh")
        helper.arguments = ["-c", script, "chostoken-actualizar", String(getpid()), app.path,
                            updateFolder.appendingPathComponent("ChosToken.app").path,
                            parent.appendingPathComponent(".ChosToken-anterior.app").path,
                            String(enginePid)]
        helper.standardInput = FileHandle.nullDevice
        helper.standardOutput = FileHandle.nullDevice
        helper.standardError = FileHandle.nullDevice
        do {
            try helper.run()
        } catch {
            updateProblem(tr("No se pudo iniciar el instalador: \(error.localizedDescription)", "Couldn't start the installer: \(error.localizedDescription)"))
            return
        }
        NSApp.terminate(nil)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if webView === window?.contentView {
            syncPresentation(force: true)
            syncWindowChrome(force: true)
            if wantPreferences {
                wantPreferences = false
                showPreferences()
            }
        }
    }

    fileprivate func isAllowedExternalURL(_ url: URL) -> Bool {
        guard url.scheme?.lowercased() == "https",
              url.host?.lowercased() == "github.com" else { return false }
        let path = url.path.lowercased()
        return path == "/erchosky/chostoken" || path.hasPrefix("/erchosky/chostoken/")
    }

    // La ventana de la aplicación solo navega por su propio servidor local.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, let base = baseURL,
           url.scheme == base.scheme, url.host == base.host, url.port == base.port {
            decisionHandler(.allow)
            return
        }
        // Exportaciones CSV/JSON y copia de seguridad: el panel las crea como blob: de su propio origen.
        if action.shouldPerformDownload, let url = action.request.url, isOwnBlob(url) {
            decisionHandler(.download)
            return
        }
        if action.navigationType == .linkActivated, let url = action.request.url, isAllowedExternalURL(url) {
            NSWorkspace.shared.open(url)
        }
        decisionHandler(.cancel)
    }

    private func isOwnBlob(_ url: URL) -> Bool {
        guard let base = baseURL, let scheme = base.scheme, let host = base.host, let port = base.port else { return false }
        return url.absoluteString.hasPrefix("blob:\(scheme)://\(host):\(port)/")
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }
}

// Las descargas del panel van a Descargas sin sobrescribir nada y se enseñan en el Finder.
extension AppDelegate: WKDownloadDelegate {
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let files = FileManager.default
        guard let folder = files.urls(for: .downloadsDirectory, in: .userDomainMask).first else {
            completionHandler(nil)
            return
        }
        let name = (suggestedFilename as NSString).lastPathComponent
        let base = (name as NSString).deletingPathExtension, ext = (name as NSString).pathExtension
        var target = folder.appendingPathComponent(name)
        var copy = 2
        while files.fileExists(atPath: target.path) {
            target = folder.appendingPathComponent("\(base) (\(copy))" + (ext.isEmpty ? "" : ".\(ext)"))
            copy += 1
        }
        downloadTargets[ObjectIdentifier(download)] = target
        completionHandler(target)
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let target = downloadTargets.removeValue(forKey: ObjectIdentifier(download)) else { return }
        NSWorkspace.shared.activateFileViewerSelecting([target])
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloadTargets.removeValue(forKey: ObjectIdentifier(download))
        let alert = NSAlert()
        alert.messageText = tr("No se pudo guardar el archivo", "Couldn't save the file")
        alert.informativeText = error.localizedDescription
        alert.runModal()
    }
}

// El panel solo abre selectores de imágenes o copias .json y enlaces permitidos del repositorio.
extension AppDelegate: WKUIDelegate {
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url, isAllowedExternalURL(url) {
            NSWorkspace.shared.open(url)
        }
        return nil
    }
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        // WebKit no dice qué campo lo pide: vale para la foto del perfil y para importar una copia (.json).
        panel.allowedContentTypes = [.jpeg, .png, .webP, .heic, .json]
        panel.message = tr("Elige una foto o una copia de seguridad (.json)", "Choose a photo or a backup (.json)")
        NSApp.activate(ignoringOtherApps: true)
        panel.begin { result in completionHandler(result == .OK ? panel.urls : nil) }
    }
}

// Notificaciones nativas: muestra el aviso aunque la app esté activa y abre la ventana al pulsarlo.
extension AppDelegate: UNUserNotificationCenterDelegate {
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .list, .sound])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        if response.actionIdentifier == UNNotificationDefaultActionIdentifier {
            DispatchQueue.main.async { [weak self] in
                self?.openWindow()
            }
        }
        completionHandler()
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)  // en el Dock solo mientras hay ventana: openWindow() y windowWillClose()
app.run()
