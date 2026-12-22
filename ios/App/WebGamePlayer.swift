import UIKit
import WebKit

/// WebView のゲームを画面いっぱいに開く。
///
/// ページは `alicehub-web://game/<パス>` で開き、ファイルは WebGameStore が返す。
/// セーブは `globalThis.alpsSaveBridge` から受け取り、`Documents/Saves/<ゲーム>/` に置く。
@MainActor
final class WebGamePlayer: UIViewController, WKNavigationDelegate {
    static let scheme = "alicehub-web"

    private let store: WebGameStore
    private let marker: WebGameMarker
    private let saves: WebGameSaves
    private let log: FileHandle?
    private var onClose: (() -> Void)?
    private var webView: WKWebView?
    private var previousIdleTimerDisabled = false
    private var observers: [NSObjectProtocol] = []
    private var closing = false
    private var statsTimer: Timer?

    /// 開けたら true。閉じ終わったら `onClose` を呼ぶ。
    static func present(root: URL, marker: WebGameMarker, saves: URL, log: URL, onClose: @escaping () -> Void) -> Bool {
        let window = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            .flatMap(\.windows).first { $0.isKeyWindow }
        guard var host = window?.rootViewController else { return false }
        while let next = host.presentedViewController { host = next }
        let player = WebGamePlayer(root: root, marker: marker, saves: saves, log: log, onClose: onClose)
        player.modalPresentationStyle = .fullScreen
        host.present(player, animated: false)
        return true
    }

    private init(root: URL, marker: WebGameMarker, saves: URL, log: URL, onClose: @escaping () -> Void) {
        store = WebGameStore(root: root, server: EbookServer.normalizedURL(EbookServer.savedURLString),
                             authorize: { EbookServer.applyCredentials(to: &$0) })
        self.marker = marker
        self.saves = WebGameSaves(directory: saves, names: Set(marker.saveFiles))
        self.onClose = onClose
        FileManager.default.createFile(atPath: log.path, contents: nil)
        self.log = try? FileHandle(forWritingTo: log)
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }

    override var supportedInterfaceOrientations: UIInterfaceOrientationMask { .landscape }
    override var prefersStatusBarHidden: Bool { true }
    override var prefersHomeIndicatorAutoHidden: Bool { true }
    // 仮想パッドは画面の端にあるので、端からのシステムのジェスチャーは 2 回目で効くようにする
    override var preferredScreenEdgesDeferringSystemGestures: UIRectEdge { .all }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        previousIdleTimerDisabled = HubScreenAwake.beginGame()
        openWebView()
        addCloseButton()
        let center = NotificationCenter.default
        observers.append(center.addObserver(forName: UIApplication.willResignActiveNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.flushInBackground() }
        })
        #if DEBUG
        if ProcessInfo.processInfo.arguments.contains("-webgame-stats") { startStats() }
        #endif
    }

    // ---- WebView ----

    private func openWebView() {
        let config = WKWebViewConfiguration()
        config.setURLSchemeHandler(WebGameSchemeHandler(store: store) { [weak self] path, error in
            self?.write("error: \(path): \(error.localizedDescription)")
            self?.showNotice("ebook server から読み込めませんでした: \(error.localizedDescription)")
        }, forURLScheme: Self.scheme)
        config.websiteDataStore = .nonPersistent()
        config.mediaTypesRequiringUserActionForPlayback = []
        config.allowsInlineMediaPlayback = true
        let controller = config.userContentController
        controller.addScriptMessageHandler(saves, contentWorld: .page, name: "alpsSave")
        controller.add(WebGameLog { [weak self] in self?.write($0) }, name: "alpsLog")
        controller.addUserScript(WKUserScript(source: Self.bridgeScript, injectionTime: .atDocumentStart, forMainFrameOnly: true))

        #if DEBUG
        // 自動の確認用: `-webgame-script <JavaScript のファイル>` をページの最初に実行する
        let launchArguments = ProcessInfo.processInfo.arguments
        if let i = launchArguments.firstIndex(of: "-webgame-script"), i + 1 < launchArguments.count,
           let source = try? String(contentsOfFile: launchArguments[i + 1], encoding: .utf8) {
            controller.addUserScript(WKUserScript(source: source, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        }
        #endif

        let web = WKWebView(frame: view.bounds, configuration: config)
        web.navigationDelegate = self
        web.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        web.isOpaque = false
        web.backgroundColor = .black
        web.scrollView.isScrollEnabled = false
        web.scrollView.bounces = false
        web.scrollView.contentInsetAdjustmentBehavior = .never
        web.scrollView.pinchGestureRecognizer?.isEnabled = false
        web.allowsLinkPreview = false
        #if DEBUG
        if #available(iOS 16.4, *) { web.isInspectable = true }
        #endif
        view.insertSubview(web, at: 0)
        webView = web

        var components = URLComponents()
        components.scheme = Self.scheme
        components.host = "game"
        components.path = "/" + marker.entry
        var query = marker.query
        #if DEBUG
        let arguments = ProcessInfo.processInfo.arguments
        if let i = arguments.firstIndex(of: "-webgame-scene"), i + 1 < arguments.count { query["scene"] = arguments[i + 1] }
        #endif
        components.queryItems = query.sorted { $0.key < $1.key }.map { URLQueryItem(name: $0.key, value: $0.value) }
        if let url = components.url { web.load(URLRequest(url: url)) }
        web.becomeFirstResponder()
    }

    private func closeWebView() {
        guard let web = webView else { return }
        web.stopLoading()
        web.navigationDelegate = nil
        let controller = web.configuration.userContentController
        controller.removeAllScriptMessageHandlers()
        controller.removeAllUserScripts()
        web.removeFromSuperview()
        webView = nil
    }

    private static let bridgeScript = """
    (() => {
      const save = webkit.messageHandlers.alpsSave, log = webkit.messageHandlers.alpsLog;
      globalThis.alpsSaveBridge = {
        load: name => save.postMessage({ op: 'load', name }),
        save: (name, data) => save.postMessage({ op: 'save', name, data }),
      };
      const text = v => v instanceof Error ? `${v.message}\\n${v.stack || ''}` : String(v);
      for (const level of ['warn', 'error']) {
        const original = console[level].bind(console);
        console[level] = (...args) => { original(...args); log.postMessage(`${level}: ${args.map(text).join(' ')}`); };
      }
      addEventListener('error', e => log.postMessage(`error: ${e.message} (${e.filename}:${e.lineno})`));
      addEventListener('unhandledrejection', e => log.postMessage(`error: ${text(e.reason)}`));
      addEventListener('contextmenu', e => e.preventDefault());
    })();
    """

    private func write(_ line: String) {
        log?.write(Data((line + "\n").utf8))
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(navigationAction.request.url?.scheme == Self.scheme ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        write("error: \(error.localizedDescription)")
        offerReload("ゲームを開けませんでした: \(error.localizedDescription)")
    }

    // メモリが足りないと WebView の側だけが落ちて、黒い画面のまま残る
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        write("error: web content process terminated")
        guard !closing else { return }
        offerReload("ゲームが止まりました。メモリが足りなくなった可能性があります。最後のセーブから開き直せます。")
    }

    private func offerReload(_ message: String) {
        let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "開き直す", style: .default) { [weak self] _ in
            self?.closeWebView()
            self?.openWebView()
        })
        alert.addAction(UIAlertAction(title: "終了", style: .destructive) { [weak self] _ in self?.finish() })
        show(alert)
    }

    private func show(_ alert: UIAlertController) {
        if let current = presentedViewController {
            current.dismiss(animated: false) { [weak self] in self?.present(alert, animated: true) }
        } else {
            present(alert, animated: true)
        }
    }

    // ---- 画面の部品 ----

    // 左上は iPadOS のウィンドウ操作ボタンが重なるので右上に置く
    private func addCloseButton() {
        let button = UIButton(type: .system)
        button.setImage(UIImage(systemName: "xmark"), for: .normal)
        button.tintColor = .white
        button.backgroundColor = UIColor(white: 0.1, alpha: 0.6)
        button.layer.cornerRadius = 22
        button.alpha = 0.5
        button.accessibilityLabel = "ゲームを終了"
        button.addAction(UIAction { [weak self] _ in self?.confirmClose() }, for: .touchUpInside)
        button.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(button)
        NSLayoutConstraint.activate([
            button.widthAnchor.constraint(equalToConstant: 44), button.heightAnchor.constraint(equalToConstant: 44),
            button.trailingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.trailingAnchor, constant: -8),
            button.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor, constant: 8),
        ])
    }

    private weak var notice: UILabel?

    private func showNotice(_ text: String) {
        guard notice == nil else { return }
        let label = UILabel()
        label.text = "  \(text)  "
        label.font = .preferredFont(forTextStyle: .footnote)
        label.textColor = .white
        label.backgroundColor = UIColor(white: 0.1, alpha: 0.85)
        label.layer.cornerRadius = 8
        label.clipsToBounds = true
        label.isUserInteractionEnabled = false
        label.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(label)
        NSLayoutConstraint.activate([
            label.centerXAnchor.constraint(equalTo: view.centerXAnchor),
            label.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor, constant: 12),
            label.heightAnchor.constraint(equalToConstant: 32),
            label.widthAnchor.constraint(lessThanOrEqualTo: view.widthAnchor, constant: -140),
        ])
        notice = label
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { [weak label] in label?.removeFromSuperview() }
    }

    // ---- 終了 ----

    /// ランタイムはセーブを少し遅らせて書くので、閉じる前に書かせて待つ。応答が無ければ 3 秒であきらめる。
    private func flush() async {
        guard let web = webView else { return }
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            var finished = false
            let finish = { if !finished { finished = true; done.resume() } }
            web.callAsyncJavaScript("""
                if (globalThis.alicehubFlush) return await alicehubFlush();
                if (!globalThis.alps?.ES2?.flush) return 'no save system';
                await alps.ES2.flush();
                return 'done';
                """,
                                    arguments: [:], in: nil, in: .page) { [weak self] result in
                switch result {
                case .success(let value): self?.write("flush: \(value)")
                case .failure(let error): self?.write("error: flush failed: \(error.localizedDescription)")
                }
                finish()
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 3, execute: finish)
        }
    }

    private func flushInBackground() {
        var task = UIBackgroundTaskIdentifier.invalid
        let end = { if task != .invalid { UIApplication.shared.endBackgroundTask(task); task = .invalid } }
        task = UIApplication.shared.beginBackgroundTask(expirationHandler: end)
        Task { await flush(); end() }
    }

    private func confirmClose() {
        let alert = UIAlertController(title: "ゲームを終了しますか？", message: nil, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "続ける", style: .cancel))
        alert.addAction(UIAlertAction(title: "終了", style: .destructive) { [weak self] _ in self?.saveAndFinish() })
        show(alert)
    }

    private func saveAndFinish() {
        guard !closing else { return }
        closing = true
        Task {
            await flush()
            guard let failure = saves.failure else { finish(); return }
            closing = false
            let alert = UIAlertController(title: "セーブを保存できませんでした", message: failure, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "ゲームに戻る", style: .cancel))
            alert.addAction(UIAlertAction(title: "保存せずに終了", style: .destructive) { [weak self] _ in self?.finish() })
            show(alert)
        }
    }

    private func finish() {
        guard let onClose else { return }
        self.onClose = nil
        closing = true
        statsTimer?.invalidate()
        observers.forEach(NotificationCenter.default.removeObserver)
        observers.removeAll()
        closeWebView()
        HubScreenAwake.restore(previousIdleTimerDisabled)
        try? log?.close()
        (presentingViewController ?? self).dismiss(animated: false, completion: onClose)
    }

    #if DEBUG
    /// 画面を見ずに確かめるための記録 (起動引数 `-webgame-stats`)。
    private func startStats() {
        statsTimer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.webView?.callAsyncJavaScript("""
                    if (globalThis.alicehubStats) return JSON.stringify(alicehubStats());
                    if (!globalThis.alps?.stats) return 'booting: ' + document.readyState;
                    const s = alps.stats();
                    return JSON.stringify({ ...s, wall: +(performance.now() / 1000).toFixed(1), audioState: alps.Assets.audioContext?.state,
                      pad: !!document.querySelector('.virtual-pad'), core: !!globalThis.Live2DCubismCore,
                      saveTags: alps.ES2?.fileExists('defaultFile.txt') ? alps.ES2.entries('defaultFile.txt').length : 0,
                      errors: alps.log.lines.filter(l => l.level === 'error').length });
                    """, arguments: [:], in: nil, in: .page) { [weak self] result in
                    switch result {
                    case .success(let value): self?.write("stats: \(value)")
                    case .failure(let error): self?.write("stats failed: \(error.localizedDescription)")
                    }
                }
            }
        }
    }
    #endif
}

/// `alicehub-web://game/<パス>` に答える。
@MainActor
private final class WebGameSchemeHandler: NSObject, WKURLSchemeHandler {
    private let store: WebGameStore
    private let onError: (String, Error) -> Void
    // stop の後に呼ぶと例外で落ちるので、生きているものだけを覚えておく
    private var running: [ObjectIdentifier: Task<Void, Never>] = [:]

    init(store: WebGameStore, onError: @escaping (String, Error) -> Void) {
        self.store = store
        self.onError = onError
    }

    func webView(_ webView: WKWebView, start urlSchemeTask: WKURLSchemeTask) {
        guard let url = urlSchemeTask.request.url else { return }
        let id = ObjectIdentifier(urlSchemeTask)
        let path = String(url.path.dropFirst())
        // `音楽.ogg?wav` は WAV にして返す。Ogg を読めない iOS のため
        let asWAV = url.query == "wav" && path.lowercased().hasSuffix(".ogg")
        let range = asWAV ? nil : urlSchemeTask.request.value(forHTTPHeaderField: "Range")
        let store = store
        running[id] = Task { [weak self] in
            var reply: WebGameStore.Reply
            var failure: Error?
            do {
                reply = try await Task.detached {
                    let reply = try await store.reply(path: path, range: range)
                    return asWAV ? try Self.wav(reply, path: path) : reply
                }.value
            } catch {
                var status = 502
                if case WebGameError.notFound = error { status = 404 } else { failure = error }
                reply = .init(status: status, headers: ["Content-Length": "0"], body: Data())
            }
            guard !Task.isCancelled, let self, self.running.removeValue(forKey: id) != nil else { return }
            if let failure { self.onError(path, failure) }
            guard let response = HTTPURLResponse(url: url, statusCode: reply.status, httpVersion: "HTTP/1.1", headerFields: reply.headers) else { return }
            urlSchemeTask.didReceive(response)
            urlSchemeTask.didReceive(reply.body)
            urlSchemeTask.didFinish()
        }
    }

    nonisolated private static func wav(_ ogg: WebGameStore.Reply, path: String) throws -> WebGameStore.Reply {
        var bytes: UnsafeMutablePointer<UInt8>?
        var size = 0
        guard ogg.body.withUnsafeBytes({ exh_ogg_to_wav($0.bindMemory(to: UInt8.self).baseAddress, ogg.body.count, &bytes, &size) }) == 0,
              let bytes else { throw WebGameError.badData(path) }
        let body = Data(bytesNoCopy: bytes, count: size, deallocator: .free)
        return .init(status: 200, headers: ["Content-Type": "audio/wav", "Content-Length": String(size), "Cache-Control": "no-cache"], body: body)
    }

    func webView(_ webView: WKWebView, stop urlSchemeTask: WKURLSchemeTask) {
        running.removeValue(forKey: ObjectIdentifier(urlSchemeTask))?.cancel()
    }
}

/// ランタイムの `alpsSaveBridge` の相手。書き終わってから返事をする。
private final class WebGameSaves: NSObject, WKScriptMessageHandlerWithReply {
    private static let maxBytes = 16 * 1024 * 1024
    private let directory: URL
    private let names: Set<String>
    /// 最後の書き込みが失敗したときの理由。成功すれば消える。
    private(set) var failure: String?

    init(directory: URL, names: Set<String>) {
        self.directory = directory
        self.names = names
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard message.frameInfo.isMainFrame, let body = message.body as? [String: Any],
              let operation = body["op"] as? String, let name = body["name"] as? String, names.contains(name) else {
            replyHandler(nil, "save request not allowed")
            return
        }
        let url = directory.appendingPathComponent(name)
        switch operation {
        case "load":
            guard FileManager.default.fileExists(atPath: url.path) else { replyHandler(NSNull(), nil); return }
            // 読めないセーブを「無い」と答えると、新しいセーブで上書きされてしまう
            do { replyHandler(try Data(contentsOf: url).base64EncodedString(), nil) }
            catch { replyHandler(nil, error.localizedDescription) }
        case "save":
            do {
                guard let text = body["data"] as? String, let data = Data(base64Encoded: text), data.count <= Self.maxBytes else {
                    throw CocoaError(.fileWriteUnknown)
                }
                try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
                try data.write(to: url, options: .atomic)
                failure = nil
                replyHandler(NSNull(), nil)
            } catch {
                failure = error.localizedDescription
                replyHandler(nil, error.localizedDescription)
            }
        default:
            replyHandler(nil, "unknown operation")
        }
    }
}

private final class WebGameLog: NSObject, WKScriptMessageHandler {
    private let write: (String) -> Void
    init(_ write: @escaping (String) -> Void) { self.write = write }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        write(String(describing: message.body))
    }
}
