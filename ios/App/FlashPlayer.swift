import QuartzCore
import UIKit

/// Flash (SWF) のゲームを画面いっぱいに開く。動かすのは flash/ の C、絵は FlashRenderer、音は FlashAudio。
///
/// SWF と音楽は WebGameStore から読む。セーブは Flash Player と同じ .sol の形で `Documents/Saves/<ゲーム>/` に置く。
@MainActor
final class FlashPlayer: UIViewController {
    private let store: WebGameStore
    private let marker: WebGameMarker
    private let flash: WebGameMarker.Flash
    private let saves: URL
    private let log: FileHandle?
    private let renderer: FlashRenderer
    private let stage = FlashStageView()
    private var audio: FlashAudio?
    private var player: OpaquePointer?
    private var size = CGSize(width: 800, height: 600)
    private var rate = 24.0
    private var onClose: (() -> Void)?
    private var link: CADisplayLink?
    private var observers: [NSObjectProtocol] = []
    private var previousIdleTimerDisabled = false
    private var closing = false, active = true, wantsQuit = false
    private var last: CFTimeInterval = 0, owed = 0.0
    private var drawn: UInt64?, drawnSize = CGSize.zero
    private var failure: String?
    /// 読み込み中の SWF
    private var loading: [Int32: String] = [:]
    private var loadingSince: CFTimeInterval = 0

    static func present(root: URL, marker: WebGameMarker, saves: URL, log: URL, onClose: @escaping () -> Void) -> Bool {
        let window = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.flatMap(\.windows).first { $0.isKeyWindow }
        guard var host = window?.rootViewController, let flash = marker.flash,
              let device = MTLCreateSystemDefaultDevice(), let renderer = FlashRenderer(device: device) else { return false }
        while let next = host.presentedViewController { host = next }
        let player = FlashPlayer(root: root, marker: marker, flash: flash, renderer: renderer, saves: saves, log: log, onClose: onClose)
        player.modalPresentationStyle = .fullScreen
        host.present(player, animated: false)
        return true
    }

    private init(root: URL, marker: WebGameMarker, flash: WebGameMarker.Flash, renderer: FlashRenderer, saves: URL, log: URL, onClose: @escaping () -> Void) {
        store = WebGameStore(root: root, server: EbookServer.normalizedURL(EbookServer.savedURLString), authorize: { EbookServer.applyCredentials(to: &$0) })
        self.marker = marker
        self.flash = flash
        self.renderer = renderer
        self.saves = saves
        self.onClose = onClose
        FileManager.default.createFile(atPath: log.path, contents: nil)
        self.log = try? FileHandle(forWritingTo: log)
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }

    override var supportedInterfaceOrientations: UIInterfaceOrientationMask { .landscape }
    override var prefersStatusBarHidden: Bool { true }
    override var prefersHomeIndicatorAutoHidden: Bool { true }
    override var preferredScreenEdgesDeferringSystemGestures: UIRectEdge { .all }
    override var canBecomeFirstResponder: Bool { true }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        previousIdleTimerDisabled = HubScreenAwake.beginGame()
        stage.metal.device = renderer.device
        stage.onTouch = { [weak self] in self?.touch($0, $1) }
        view.addSubview(stage)
        addCloseButton()
        let audio = FlashAudio()
        self.audio = audio
        let center = NotificationCenter.default
        func observe(_ name: Notification.Name, _ work: @escaping (FlashPlayer) -> Void) {
            observers.append(center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in MainActor.assumeIsolated { if let self { work(self) } } })
        }
        observe(UIApplication.willResignActiveNotification) { $0.active = false; $0.audio?.pause(); if let p = $0.player { fl_save_all(p) } }
        observe(UIApplication.didBecomeActiveNotification) { $0.active = true; $0.last = 0; $0.audio?.resume() }
        observe(UIApplication.didReceiveMemoryWarningNotification) { $0.renderer.dropCaches() }
        let link = CADisplayLink(target: self, selector: #selector(tick))
        link.preferredFrameRateRange = CAFrameRateRange(minimum: 30, maximum: 60, preferred: 60)
        link.add(to: .main, forMode: .common)
        self.link = link
        #if DEBUG
        readDebugArguments()
        #endif
        boot()
    }

    override func viewDidAppear(_ animated: Bool) { super.viewDidAppear(animated); becomeFirstResponder() }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        let scale = min(view.bounds.width / size.width, view.bounds.height / size.height)
        let fit = CGSize(width: size.width * scale, height: size.height * scale)
        stage.frame = CGRect(x: (view.bounds.width - fit.width) / 2, y: (view.bounds.height - fit.height) / 2, width: fit.width, height: fit.height)
        let pixels = view.window?.screen.nativeScale ?? view.traitCollection.displayScale
        stage.metal.drawableSize = CGSize(width: (fit.width * pixels).rounded(), height: (fit.height * pixels).rounded())
    }

    // ---- C の側とのつなぎ ----

    private func boot() {
        read(flash.swf) { [weak self] data in
            guard let self, !self.closing else { return }
            var host = fl_host()
            host.context = Unmanaged.passUnretained(self).toOpaque()
            // 呼び出しはすべて fl_frame などの中から、つまりメインスレッドで来る
            host.load = { c, id, url in
                let url = String(cString: url!)
                MainActor.assumeIsolated { Unmanaged<FlashPlayer>.fromOpaque(c!).takeUnretainedValue().load(id, url) }
            }
            host.read_save = { c, name, data, size in
                let name = String(cString: name!)
                return MainActor.assumeIsolated {
                    guard let d = Unmanaged<FlashPlayer>.fromOpaque(c!).takeUnretainedValue().readSave(name), let copy = malloc(max(d.count, 1)) else { return 0 }
                    d.withUnsafeBytes { if let base = $0.baseAddress { memcpy(copy, base, d.count) } }
                    data!.pointee = copy.assumingMemoryBound(to: UInt8.self)
                    size!.pointee = d.count
                    return 1
                }
            }
            host.write_save = { c, name, data, size in
                let name = String(cString: name!), bytes = data.map { Data(bytes: $0, count: size) }
                MainActor.assumeIsolated { Unmanaged<FlashPlayer>.fromOpaque(c!).takeUnretainedValue().writeSave(name, size > 0 ? bytes : nil) }
            }
            host.sound_start = { c, voice in
                let v = voice!.pointee, copy = FlashAudio.Voice(v), url = v.url.map { String(cString: $0) }, volume = v.volume
                MainActor.assumeIsolated { Unmanaged<FlashPlayer>.fromOpaque(c!).takeUnretainedValue().startSound(copy, url, volume) }
            }
            host.sound_stop = { c, id in MainActor.assumeIsolated { Unmanaged<FlashPlayer>.fromOpaque(c!).takeUnretainedValue().audio?.stop(id) } }
            host.sound_volume = { c, id, v in MainActor.assumeIsolated { Unmanaged<FlashPlayer>.fromOpaque(c!).takeUnretainedValue().audio?.volume(id, v) } }
            host.command = { c, name, _ in
                let quit = strcasecmp(name!, "quit") == 0
                MainActor.assumeIsolated { if quit { Unmanaged<FlashPlayer>.fromOpaque(c!).takeUnretainedValue().wantsQuit = true } }
            }
            host.log = { c, text in
                let text = String(cString: text!)
                MainActor.assumeIsolated { Unmanaged<FlashPlayer>.fromOpaque(c!).takeUnretainedValue().write("engine: \(text)") }
            }
            let made = data.withUnsafeBytes { fl_open($0.bindMemory(to: UInt8.self).baseAddress, data.count, self.flash.swf, &host) }
            guard let made else { self.stopWithMessage("ゲームのファイルを読めませんでした。"); return }
            for frame in self.flash.hold { fl_hold(made, Int32(frame)) }
            var width: Int32 = 0, height: Int32 = 0, rate: Float = 0
            fl_size(made, &width, &height, &rate)
            self.size = CGSize(width: Int(max(width, 1)), height: Int(max(height, 1)))
            self.rate = rate > 0 ? Double(rate) : 24
            self.player = made
            self.view.setNeedsLayout()
        }
    }

    private func load(_ id: Int32, _ url: String) {
        if loading.isEmpty { loadingSince = CACurrentMediaTime() }
        loading[id] = url
        read(url) { [weak self] data in
            guard let self, let player = self.player else { return }
            self.loading[id] = nil
            data.withUnsafeBytes { fl_loaded(player, id, $0.bindMemory(to: UInt8.self).baseAddress, data.count) }
        }
    }

    /// 読めるまで、やり直すか終わるかを選んでもらう。
    private func read(_ path: String, _ done: @escaping (Data) -> Void) {
        let store = store
        Task { [weak self] in
            do {
                let data = try await Task.detached { try await store.reply(path: path, range: nil).body }.value
                done(data)
            } catch {
                guard let self, !self.closing else { return }
                self.write("error: \(path): \(error.localizedDescription)")
                let alert = UIAlertController(title: "ゲームのファイルを読み込めませんでした", message: error.localizedDescription, preferredStyle: .alert)
                alert.addAction(UIAlertAction(title: "もう一度", style: .default) { [weak self] _ in self?.read(path, done) })
                alert.addAction(UIAlertAction(title: "終了", style: .destructive) { [weak self] _ in self?.saveAndFinish() })
                self.show(alert)
            }
        }
    }

    private func startSound(_ voice: FlashAudio.Voice, _ url: String?, _ volume: Float) {
        guard let audio, let player else { return }
        if let url {
            // 元のゲームにも入っていない曲がある。PC と同じく鳴らさないだけにする
            guard store.localFile(url) != nil || store.index?.files[url] != nil else { write("no sound file: \(url)"); return }
            let store = store
            audio.start(voice, volume: volume, load: { (try await store.reply(path: url, range: nil).body, 0) }) { [weak self] in self?.write("error: \(url): \($0.localizedDescription)") }
        } else {
            var count = 0, skip: Int32 = 0
            guard let bytes = fl_sound_get(player, voice.sound, &count, &skip) else { return }
            let mp3 = Data(bytes: bytes, count: count), drop = Int(max(skip, 0))
            audio.start(voice, volume: volume, load: { (mp3, drop) }) { [weak self] in self?.write("error: sound \(voice.sound): \($0.localizedDescription)") }
        }
    }

    private func saveURL(_ name: String) -> URL? {
        let file = name + ".sol"
        guard marker.saveFiles.contains(file) else { write("error: save not allowed: \(file)"); return nil }
        return saves.appendingPathComponent(file)
    }

    private func readSave(_ name: String) -> Data? { saveURL(name).flatMap { try? Data(contentsOf: $0) } }

    private func writeSave(_ name: String, _ data: Data?) {
        guard let url = saveURL(name) else { return }
        do {
            if let data {
                try FileManager.default.createDirectory(at: saves, withIntermediateDirectories: true)
                try data.write(to: url, options: .atomic)
            } else if FileManager.default.fileExists(atPath: url.path) { try FileManager.default.removeItem(at: url) }
            failure = nil
            savesWritten += 1
        } catch {
            failure = error.localizedDescription
            write("error: save \(name): \(error.localizedDescription)")
        }
    }
    private var savesWritten = 0

    // ---- 1 コマ ----

    @objc private func tick(_ link: CADisplayLink) {
        guard active, !closing, let player else { showLoading(self.player == nil && !closing); return }
        let now = link.timestamp
        owed += last > 0 ? min(now - last, 0.25) * rate * speed : 1
        last = now
        while let id = audio?.finished() { fl_sound_done(player, id) }
        var steps = 0
        while owed >= 1, steps < max(3, Int(speed)) { owed -= 1; steps += 1; fl_frame(player); framesRun += 1; step(player) }
        if owed >= 1 { owed = 0 }
        if wantsQuit { wantsQuit = false; saveAndFinish(); return }
        showLoading(!loading.isEmpty && now - loadingSince > 0.4)
        draw(player)
    }
    private var framesRun = 0, framesDrawn = 0, gpuErrors = 0

    private func draw(_ player: OpaquePointer) {
        let scene = fl_render(player).pointee, pixels = stage.metal.drawableSize
        guard pixels.width >= 1, scene.hash != drawn || pixels != drawnSize, let drawable = stage.metal.nextDrawable() else { return }
        drawn = scene.hash
        drawnSize = pixels
        let region = FlashRenderer.Region(x: 0, y: 0, width: drawable.texture.width, height: drawable.texture.height, scale: Float(drawable.texture.width) / Float(size.width))
        renderer.render(player: player, scene: scene, region: region, stage: size, to: drawable.texture) { commands in
            commands.present(drawable)
            commands.addCompletedHandler { [weak self] done in
                guard done.status == .error else { return }
                let text = done.error?.localizedDescription ?? "unknown"
                DispatchQueue.main.async { self?.gpuErrors += 1; self?.drawn = nil; self?.write("error: gpu: \(text)") }
            }
        }
        framesDrawn += 1
    }

    // ---- 操作 ----

    /// 指の下に何も無いところを触ったら、スペースキーと同じ「次へ」にする。小さいボタンを狙わなくてよいように。
    private var advance = false

    private func touch(_ point: CGPoint, _ phase: FlashStageView.Phase) {
        guard let player, !closing else { return }
        let x = Float(point.x / max(stage.bounds.width, 1) * size.width), y = Float(point.y / max(stage.bounds.height, 1) * size.height)
        switch phase {
        case .down: fl_mouse(player, x, y, 1); advance = fl_over(player) == 0
        case .move: fl_mouse(player, x, y, 1)
        case .hover: fl_mouse(player, x, y, 0)
        case .up:
            fl_mouse(player, x, y, 0)
            fl_mouse(player, -1, -1, 0)
            if advance { _ = fl_key(player, 32) }
        case .cancel: fl_mouse(player, -1, -1, 0)
        }
    }

    override func pressesBegan(_ presses: Set<UIPress>, with event: UIPressesEvent?) {
        var used = false
        for press in presses {
            guard let player, let key = press.key, key.modifierFlags.isDisjoint(with: [.command, .control]) else { continue }
            let code: Int32
            switch key.keyCode {
            case .keyboardReturnOrEnter, .keypadEnter: code = 13
            case .keyboardLeftArrow: code = 1
            case .keyboardRightArrow: code = 2
            case .keyboardUpArrow: code = 14
            case .keyboardDownArrow: code = 15
            default: code = key.charactersIgnoringModifiers.lowercased().unicodeScalars.first.flatMap { (32..<127).contains($0.value) ? Int32($0.value) : nil } ?? 0
            }
            if code > 0, fl_key(player, code) != 0 { used = true }
        }
        if !used { super.pressesBegan(presses, with: event) }
    }

    // ---- 画面の部品 ----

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

    private lazy var loadingLabel: UILabel = {
        let label = UILabel()
        label.text = "読み込み中…"
        label.textColor = .white
        label.font = .preferredFont(forTextStyle: .callout)
        label.isUserInteractionEnabled = false
        label.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(label)
        NSLayoutConstraint.activate([label.centerXAnchor.constraint(equalTo: view.centerXAnchor), label.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor, constant: -24)])
        label.isHidden = true
        return label
    }()

    private func showLoading(_ on: Bool) { if loadingLabel.isHidden == on { loadingLabel.isHidden = !on } }

    private func write(_ line: String) { log?.write(Data((line + "\n").utf8)) }

    private func show(_ alert: UIAlertController) {
        if let current = presentedViewController { current.dismiss(animated: false) { [weak self] in self?.present(alert, animated: true) } } else { present(alert, animated: true) }
    }

    // ---- 終了 ----

    private func stopWithMessage(_ message: String) {
        write("error: \(message)")
        let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "終了", style: .destructive) { [weak self] _ in self?.finish() })
        show(alert)
    }

    private func confirmClose() {
        let alert = UIAlertController(title: "ゲームを終了しますか？", message: nil, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "続ける", style: .cancel))
        alert.addAction(UIAlertAction(title: "終了", style: .destructive) { [weak self] _ in self?.saveAndFinish() })
        show(alert)
    }

    private func saveAndFinish() {
        guard !closing else { return }
        if let player { fl_save_all(player) }
        guard let failure else { finish(); return }
        let alert = UIAlertController(title: "セーブを保存できませんでした", message: failure, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "ゲームに戻る", style: .cancel))
        alert.addAction(UIAlertAction(title: "保存せずに終了", style: .destructive) { [weak self] _ in self?.finish() })
        show(alert)
    }

    private func finish() {
        guard let onClose else { return }
        self.onClose = nil
        closing = true
        link?.invalidate()
        observers.forEach(NotificationCenter.default.removeObserver)
        observers = []
        audio?.close()
        #if DEBUG
        report()
        #endif
        if let player { fl_close(player) }
        player = nil
        HubScreenAwake.restore(previousIdleTimerDisabled)
        write("closed")
        try? log?.close()
        (presentingViewController ?? self).dismiss(animated: false, completion: onClose)
    }

    // ---- 画面を見ずに確かめるため ----

    private var speed = 1.0
    private var script: [String] = [], waiting = 0
    private var autoPace = 0, patience = 0, nextReport = 0, clicks = 0

    private func step(_ player: OpaquePointer) {
        #if DEBUG
        if framesRun >= nextReport, nextReport > 0 { report(); nextReport = framesRun + 72 }
        if waiting > 0 { waiting -= 1; return }
        if !script.isEmpty { runScript(player); return }
        guard autoPace > 0, framesRun % autoPace == 0 else { return }
        // 物語が進むボタンを優先し、無ければしばらく待ってから他を押す
        var xy = [Float](repeating: 0, count: 128)
        let count = Int(fl_buttons(player, &xy, 64))
        let ways = (0..<count).map { fl_way(player, xy[2 * $0], xy[2 * $0 + 1]) }
        patience += 1
        var pick = ways.indices.filter { ways[$0] == 1 }.randomElement()
        if pick == nil, patience > 8 { pick = ways.indices.filter { ways[$0] == 0 }.randomElement() ?? ways.indices.filter { ways[$0] == -1 }.randomElement() }
        guard let pick else { return }
        patience = 0
        clicks += 1
        press(xy[2 * pick], xy[2 * pick + 1])
        #endif
    }

    #if DEBUG
    /// ステージの座標を、指で触ったのと同じ道筋で押す。
    private func press(_ x: Float, _ y: Float) {
        let point = CGPoint(x: CGFloat(x) / size.width * stage.bounds.width, y: CGFloat(y) / size.height * stage.bounds.height)
        touch(point, .down)
        touch(point, .up)
    }

    /// 決めた手順を 1 つずつ: w<コマ> 待つ、c<x>,<y> 押す、n<回> 物語を進める、p 今の場面を記録する (flash/tests/check.c の script と同じ書き方)。
    private func runScript(_ player: OpaquePointer) {
        let step = script[0], value = step.dropFirst()
        switch step.first {
        case "w": waiting = Int(value) ?? 0
        case "c":
            let xy = value.split(separator: ",").compactMap { Float($0) }
            if xy.count == 2 { press(xy[0], xy[1]) }
        case "n":
            var xy = [Float](repeating: 0, count: 128)
            let count = Int(fl_buttons(player, &xy, 64))
            waiting = 3
            guard let i = (0..<count).first(where: { fl_way(player, xy[2 * $0], xy[2 * $0 + 1]) == 1 }) else { return }
            press(xy[2 * i], xy[2 * i + 1])
            if let left = Int(value), left > 1 { script[0] = "n\(left - 1)"; return }
        case "p":
            var s = fl_stats()
            fl_get_stats(player, &s)
            write("script: main \(s.frame) \(String(cString: s.movie)) \(s.movie_frame) saves \(savesWritten) errors \(s.errors)")
        default: break
        }
        script.removeFirst()
        if script.isEmpty { write("script: done") }
    }

    /// `-flash-stats` で 3 秒ごとに記録、`-flash-auto <コマ数>` で自動で進める、`-flash-mute` で音を消す、`-flash-speed <倍>` で早送り、`-flash-script <手順>` で決めた操作。
    private func readDebugArguments() {
        let arguments = ProcessInfo.processInfo.arguments
        if arguments.contains("-flash-stats") { nextReport = 1 }
        if arguments.contains("-flash-mute") { audio?.muted = true }
        if let i = arguments.firstIndex(of: "-flash-auto"), i + 1 < arguments.count { autoPace = Int(arguments[i + 1]) ?? 0 }
        if let i = arguments.firstIndex(of: "-flash-script"), i + 1 < arguments.count { script = arguments[i + 1].split(separator: " ").map(String.init) }
        if let i = arguments.firstIndex(of: "-flash-speed"), i + 1 < arguments.count { speed = min(max(Double(arguments[i + 1]) ?? 1, 1), 20) }
    }

    private func report() {
        guard let player else { return }
        var s = fl_stats()
        fl_get_stats(player, &s)
        var info = task_vm_info_data_t(), count = mach_msg_type_number_t(MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<natural_t>.size)
        _ = withUnsafeMutablePointer(to: &info) { $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) { task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count) } }
        write("stats: t \(String(format: "%.1f", CACurrentMediaTime())) run \(framesRun) drawn \(framesDrawn) main \(s.frame) \(String(cString: s.movie)) \(s.movie_frame)/\(s.movie_total) clicks \(clicks) sounds \(audio?.started ?? 0) soundErrors \(audio?.failed ?? 0) saves \(savesWritten) engineErrors \(s.errors) gpuErrors \(gpuErrors) failures \(renderer.stats.failures) textures \(renderer.stats.textureBytes >> 20)MB memory \(info.phys_footprint >> 20)MB")
    }
    #endif
}

/// ゲームの絵を出す面。指とマウスをステージの座標のまま渡す。
final class FlashStageView: UIView {
    enum Phase { case down, move, up, cancel, hover }
    override class var layerClass: AnyClass { CAMetalLayer.self }
    var metal: CAMetalLayer { layer as! CAMetalLayer }
    var onTouch: ((CGPoint, Phase) -> Void)?
    private var finger: UITouch?

    override init(frame: CGRect) {
        super.init(frame: frame)
        metal.pixelFormat = .bgra8Unorm
        metal.framebufferOnly = true
        metal.isOpaque = true
        metal.backgroundColor = UIColor.black.cgColor
        isMultipleTouchEnabled = false
        addGestureRecognizer(UIHoverGestureRecognizer(target: self, action: #selector(hover)))
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }

    @objc private func hover(_ g: UIHoverGestureRecognizer) {
        guard finger == nil else { return }
        onTouch?(g.state == .ended || g.state == .cancelled ? CGPoint(x: -1e4, y: -1e4) : g.location(in: self), .hover)
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent?) {
        guard finger == nil, let touch = touches.first else { return }
        finger = touch
        onTouch?(touch.location(in: self), .down)
    }
    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent?) { if let finger, touches.contains(finger) { onTouch?(finger.location(in: self), .move) } }
    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent?) { if let touch = finger, touches.contains(touch) { finger = nil; onTouch?(touch.location(in: self), .up) } }
    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent?) { if let touch = finger, touches.contains(touch) { finger = nil; onTouch?(.zero, .cancel) } }
}
