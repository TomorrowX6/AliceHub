import AVFoundation
import SwiftUI
import UIKit

/// ExHIBIT のゲームを画面いっぱいに開く。
///
/// 進行は C (`exhibit/exh_vm`)、絵は ExhibitStage、音は ExhibitAudio が受け持ち、ここは命令を順に渡す。
@MainActor
final class ExhibitPlayer: UIViewController {
    private let marker: ExhibitGameMarker
    private let assets: ExhibitAssets
    private let vm: OpaquePointer
    private let stage: ExhibitStage
    private let window: ExhibitWindow
    private var audio: ExhibitAudio!
    private let canvas = UIView()
    private let size: CGSize
    private let log: FileHandle?
    private var onClose: (() -> Void)?
    private var previousIdleTimerDisabled = false
    private var closing = false
    private var story: Task<Void, Never>?
    private var statsTimer: Timer?

    /// 待っているところ。触れるか、時間が来るか、閉じると進む。
    private var waiting: (id: Int, resume: CheckedContinuation<Void, Never>)?
    private var waitCount = 0
    private var choosing: CheckedContinuation<Int, Never>?
    private var timed: [Task<Void, Never>] = []
    private var movesEnd: [Int: Date] = [:]
    private var buttons: [ExhibitButton] = []
    private var prefetch: Task<Void, Never>?
    private var counts: [String: Int] = [:]
    private var unsupported: Set<Int> = []

    // 保存と復元
    private enum Jump { case state(ExhibitState), scenario(String, replay: ExhibitAssets.Scene?) }
    private let saves: ExhibitSaves
    private var profile: ExhibitProfile { didSet { profileChanged = true } }
    private var profileChanged = false
    /// 今の画面を作った命令
    private var live = ExhibitState()
    /// 最後に止まった所 (文章・選択・ボタン)。セーブはここを書く。
    private var stop: ExhibitSave?
    private var autoSaved = ""
    private var history: [ExhibitLine] = []
    private var jump: Jump?
    private var restoring = false
    private var replay: ExhibitAssets.Scene?
    private var returnsToExtras = false
    private var clock = Date()
    private var faces: [Int: Int] = [:]
    private var shot: Data?
    /// 閉じるときや別の所へ移るときは、待ちを全部抜ける
    private var leaving: Bool { closing || jump != nil }
    private var inStory: Bool { replay == nil && scenario.first?.isNumber == true }
    private var scenario: String { String(cString: exh_vm_scenario(vm)) }

    private var fast = false { didSet { fastButton.isSelected = fast; if fast { automatic = false; proceed() } } }
    private var automatic = false { didSet { autoButton.isSelected = automatic; if automatic { fast = false; proceed() } } }
    private let fastButton = ExhibitPlayer.toggle("早送り")
    private let autoButton = ExhibitPlayer.toggle("自動")
    /// 自動の確認用: 触らなくても最後まで進む (起動引数 `-exhibit-auto`)
    private var unattended = false
    private var windowReturns = false
    /// 自動の確認用: 動きの時間を全部 0 にする (起動引数 `-exhibit-rush`)
    private var rush = false
    private var favorite: Int?
    #if DEBUG
    private var tripEvery = 0
    private var trips: (state: ExhibitState, pixels: [UInt8], layout: String)?
    #endif

    static func present(root: URL, marker: ExhibitGameMarker, saves: URL, log: URL, onClose: @escaping () -> Void) -> Bool {
        let window = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            .flatMap(\.windows).first { $0.isKeyWindow }
        guard var host = window?.rootViewController else { return false }
        while let next = host.presentedViewController { host = next }
        guard let player = ExhibitPlayer(root: root, marker: marker, saves: saves, log: log, onClose: onClose) else { return false }
        player.modalPresentationStyle = .fullScreen
        host.present(player, animated: false)
        return true
    }

    private init?(root: URL, marker: ExhibitGameMarker, saves: URL, log: URL, onClose: @escaping () -> Void) {
        guard let key = ExhibitGameMarker.key(marker.keys.scenario),
              let vm = exh_vm_new(key, UInt32.random(in: 1...UInt32.max)) else { return nil }
        self.vm = vm
        self.marker = marker
        self.onClose = onClose
        self.saves = ExhibitSaves(directory: saves)
        profile = self.saves.loadProfile()
        size = CGSize(width: marker.width, height: marker.height)
        assets = ExhibitAssets(store: WebGameStore(root: root, server: EbookServer.normalizedURL(EbookServer.savedURLString),
                                                   authorize: { EbookServer.applyCredentials(to: &$0) }))
        stage = ExhibitStage(size: size)
        window = ExhibitWindow(size: size)
        FileManager.default.createFile(atPath: log.path, contents: nil)
        self.log = try? FileHandle(forWritingTo: log)
        super.init(nibName: nil, bundle: nil)
        audio = ExhibitAudio(assets: assets) { [weak self] name, error in self?.report(name, error) }
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }

    deinit { exh_vm_free(vm) }

    override var supportedInterfaceOrientations: UIInterfaceOrientationMask { .landscape }
    override var prefersStatusBarHidden: Bool { true }
    override var prefersHomeIndicatorAutoHidden: Bool { true }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        previousIdleTimerDisabled = HubScreenAwake.beginGame()
        canvas.bounds = CGRect(origin: .zero, size: size)
        canvas.clipsToBounds = true
        canvas.layer.addSublayer(stage.root)
        canvas.addSubview(window)
        view.addSubview(canvas)
        let tap = UITapGestureRecognizer(target: self, action: #selector(tapped))
        tap.cancelsTouchesInView = false
        tap.delegate = self
        view.addGestureRecognizer(tap)
        let up = UISwipeGestureRecognizer(target: self, action: #selector(swipedUp))
        up.direction = .up
        view.addGestureRecognizer(up)
        addControls()
        applySettings()
        #if DEBUG
        let arguments = ProcessInfo.processInfo.arguments
        if let i = arguments.firstIndex(of: "-exhibit-favorite"), i + 1 < arguments.count { favorite = Int(arguments[i + 1]) }
        unattended = arguments.contains("-exhibit-auto")
        rush = arguments.contains("-exhibit-rush")
        audio.muted = arguments.contains("-exhibit-silent")
        if arguments.contains("-exhibit-stats") { startStats() }
        #endif
        // 電話などで止まった音楽を、戻ってきたときに続ける
        NotificationCenter.default.addObserver(self, selector: #selector(returned), name: UIApplication.didBecomeActiveNotification, object: nil)
        NotificationCenter.default.addObserver(self, selector: #selector(left), name: UIApplication.didEnterBackgroundNotification, object: nil)
        begin()
    }

    @objc private func returned() { audio.resume(); stage.resumeMovie() }
    @objc private func left() { autoSave(); saveProfile() }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        let scale = min(view.bounds.width / size.width, view.bounds.height / size.height)
        canvas.transform = CGAffineTransform(scaleX: scale, y: scale)
        canvas.center = CGPoint(x: view.bounds.midX, y: view.bounds.midY)
        window.sharpness = scale * (view.window?.screen.scale ?? UIScreen.main.scale)
    }

    override func didReceiveMemoryWarning() {
        super.didReceiveMemoryWarning()
        assets.dropCaches()
        write("memory warning")
    }

    // ---- 進行 ----

    private func begin() {
        story = Task { [weak self] in
            guard let self else { return }
            do {
                try await assets.prepare(marker: marker)
                window.frameImage = try? await assets.picture("res/g/sy/01/01_001.gyu")
                write("ready: characters \(assets.bodies.count), names \(assets.names.count)")
                var entry = marker.entry
                #if DEBUG
                let arguments = ProcessInfo.processInfo.arguments
                if let i = arguments.firstIndex(of: "-exhibit-scene"), i + 1 < arguments.count { entry = arguments[i + 1] }
                #endif
                #if DEBUG
                if let i = arguments.firstIndex(of: "-exhibit-roundtrip"), i + 1 < arguments.count { tripEvery = Int(arguments[i + 1]) ?? 0 }
                #endif
                for (n, value) in profile.shared ?? [:] { exh_vm_set_shared(vm, Int32(clamping: n), Int32(clamping: value)) }
                applySettings()
                exh_vm_start(vm, entry)
                try await play()
            } catch is CancellationError {
            } catch {
                guard !closing else { return }
                write("error: \(error.localizedDescription)")
                offerRetry(error.localizedDescription)
            }
        }
    }

    private func play() async throws {
        while !closing {
            if let target = jump {
                jump = nil
                await go(target)
                continue
            }
            switch exh_vm_step(vm) {
            case EXH_NEED_FILE:
                let name = String(cString: exh_vm_wanted(vm))
                let file = try await assets.data("rld/\(name).rld")
                guard file.withUnsafeBytes({ exh_vm_feed(vm, $0.bindMemory(to: UInt8.self).baseAddress, file.count) }) == 0 else {
                    throw ExhibitError.broken(name)
                }
                count("files")
                if name == scenario {
                    write("scenario \(name)")
                    // 回想は 1 つのシナリオで終わる。物語の外に出たら、続きにできる所は無い
                    if let replay, name != replay.scenario { returnsToExtras = true; jump = .scenario("title", replay: nil); continue }
                    if !inStory { stop = nil; autoSaved = ""; history.removeAll() }
                }
                fetchAhead()
            case EXH_COMMAND:
                count("commands")
                await perform(ExhibitCommand(exh_vm_command(vm).pointee), blocking: true)
                // 絵も待ちも無い命令が続いても、画面の更新と操作を止めない
                await Task.yield()
            case EXH_END:
                write("end")
                finish()
                return
            default:
                throw ExhibitError.broken(String(cString: exh_vm_error(vm)))
            }
        }
    }

    private func count(_ name: String) { counts[name, default: 0] += 1 }

    private func seconds(_ milliseconds: Int) -> Double { fast || rush || restoring ? 0 : Double(max(0, min(milliseconds, 20_000))) / 1000 }

    /// `seconds` が nil なら触れるまで待つ。
    private func pause(_ seconds: Double?) async {
        if leaving { return }
        if let seconds, seconds <= 0 { return }
        waitCount += 1
        let id = waitCount
        await withCheckedContinuation { continuation in
            waiting = (id, continuation)
            guard let seconds else { return }
            DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { [weak self] in
                MainActor.assumeIsolated { if self?.waiting?.id == id { self?.proceed() } }
            }
        }
    }

    private func proceed() {
        let now = waiting
        waiting = nil
        now?.resume.resume()
    }

    private func reg(_ n: Int, _ value: Int) { exh_vm_set_reg(vm, Int32(n), Int32(clamping: value)) }

    // ---- 命令 ----

    /// `blocking` でなければ、動きの終わりを待たずに戻る (文章の途中で起きる動き)。
    private func perform(_ command: ExhibitCommand, blocking: Bool) async {
        do { try await run(command, blocking: blocking) } catch {
            guard !closing, !(error is CancellationError) else { return }
            report("command \(command.op)", error)
        }
    }

    private func run(_ command: ExhibitCommand, blocking: Bool) async throws {
        let a = command.arguments
        func transition(_ seconds: Double) async {
            guard blocking, seconds > 0 else { return }
            await pause(seconds)
            stage.settle()
        }
        switch command.op {
        // 文章と選択
        case 28:
            stage.endMovie()
            await message(command)
        case 21:
            stage.endMovie()
            await question(command)
        case 5, 18:
            // 5 は旗 0x10 で文章の枠を出す。18 は枠だけの出し入れ
            let show = command.op == 5 ? a[1] & 0x10 != 0 : a[0] != 0
            if command.op == 18 || show { window.show(show, seconds: seconds(command.op == 18 ? a[1] : 200)) }
        case 13:
            // 10 分は「押すまで待つ」。自動送りなら、読める間だけ待つ
            if blocking { await pause(fast ? 0 : a[0] < 600_000 ? seconds(a[0]) : unattended ? 0.5 : automatic ? 10 : nil) }
        case 223:
            windowReturns = window.isShown
            window.show(false, seconds: seconds(a[1]))
        case 224: if windowReturns { windowReturns = false; window.show(true, seconds: seconds(200)) }

        // 背景
        case 74:
            let time = [1, 255].contains(a[1]) ? 0 : seconds(a[3])
            let view = a[9] > 0 ? CGRect(x: a[7], y: a[8], width: a[9], height: a[10]) : CGRect(x: a[5], y: a[6], width: 0, height: 0)
            let image = try await background(a[0])
            let mask = a[1] == -1 && time > 0 ? await assets.mask(Self.maskPath(a[14])) : nil
            stage.draw(image, color: Self.fill(a[0]), view: view, mask: mask, seconds: time)
            drew(a[0], view)
            await transition(time)
        case 76:
            stage.draw(try await background(a[0]), color: .black, view: nil, seconds: seconds(a[1]))
            drew(a[0], .zero)
            await transition(seconds(a[1]))
        case 80, 81:
            let time = seconds(a[4])
            stage.clip(CGRect(x: a[0], y: a[1], width: a[2], height: a[3]), seconds: time)
            live.view = ExhibitCommand(op: 81, ints: [a[0], a[1], a[2], a[3], 0])
            if command.op == 80 { await transition(time) }
        case 82: if a[1] != 0 { stage.clip(nil, seconds: seconds(a[6])); live.view = command }

        // 立ち絵
        case 37: try await enter(command, a)
        case 32: try await enterTogether(a)
        case 33:
            let all = a[0] & 0x100_0000 != 0, time = a[0] & 1 != 0 ? 0 : seconds(300)
            stage.leave(all ? nil : (1...5).map { a[$0] }.filter { $0 >= 0 }, seconds: time)
            if a[0] & 1 == 0 { await transition(time) }
        case 38: stage.leave([a[0]], seconds: seconds(300))
        case 39: stage.place(a[0], at: a[6, default: ExhibitStage.keep], seconds: seconds(a[1]))
        case 35:
            // 4 人までまとめて動かす
            for i in stride(from: 1, through: 13, by: 4) where a[i, default: -1] >= 0 { stage.place(a[i], at: a[i + 1], seconds: seconds(a[i + 3])) }
        case 257: try await mark(command, a)
        case 258:
            let character = a[1] >= 1000 ? a[1] - 1000 : a[1]
            stage.clearMarks(character < 0 ? nil : character, slot: a[2] < 0 ? nil : a[2])
        case 243:
            let time = try await changeScene(command, a)
            await transition(time)

        // 重ね絵
        case 94:
            let time = try await board(a)
            await transition(time)
        case 95:
            let time = seconds(a[1])
            let layers = a[2] & 0x80_0000 != 0 ? a.text(0).split(separator: ".").compactMap { Int($0) } : [a[0]]
            let mask = time > 0 && a.count > 3 && a.text(3) != "*" ? await assets.mask(Self.path(a.text(3))) : nil
            for number in layers { stage.removeBoard(number, mask: mask, seconds: time); live.boards[number] = nil }
            await transition(time)
        case 242:
            // 絵を 1 枚、形に沿って手前に出す
            let named = Int(a.text(18)) == nil, path = named ? Self.path(a.text(18)) : Self.picturePath(a[18], "gyu"), time = seconds(a[24])
            let picture = try await assets.picture(path), mask = time > 0 ? await assets.mask(Self.path(a.text(25))) : nil
            stage.board(a[12], image: picture, color: nil, frame: CGRect(x: 0, y: 0, width: picture.width, height: picture.height), mask: mask, opacity: Self.level(a[17]), seconds: time)
            live.boards[a[12]] = ExhibitCommand(op: 94, flags: 6, texts: ["2,\(a[12]),0,0,0,0,1280,720,0,1,\(a[17]),0,-2,0,0,0,0,-1,0,0,\(path),0,0,-1,-1"])
            await transition(time)
        case 216: stage.stretch(a[1], to: CGRect(x: a[18], y: a[19], width: a[20], height: a[21]), vanish: false, seconds: seconds(a[2]))
        case 217: break   // 216 の終わり。面そのものは、あとの 95 で消える

        // 視点と揺れ
        case 134:
            let rect = CGRect(x: a[5], y: a[6], width: a[7], height: a[8])
            stage.look(at: rect == CGRect(origin: .zero, size: size) ? nil : rect, easing: a[4], seconds: seconds(a[1]))
        case 136: if !fast, !rush, !restoring { stage.shake(Double(a[4]), Double(a[5]), times: a[3], each: seconds(a[2])) }

        case 160:
            guard let shape = await assets.mask(Self.path(a.text(4)))?.cutout() else { return }
            stage.clipper = (min(a[2], a[3])...max(a[2], a[3]), shape)
            live.clipper = command
        case 162:
            stage.clipper = nil
            live.clipper = nil

        // 動画
        case 113:
            let movie = ExhibitMovie(try await assets.movie(Self.picturePath(a[1], "wmv")), loops: true)
            movie.player.volume = audio.movieVolume
            count("movies")
            profile.pictures.insert(a[1])
            await stage.play(movie, frame: CGRect(x: a[5], y: a[6], width: a[7], height: a[8]), limit: fast || rush ? 0.3 : 1.5)
            live.movie = command
        case 114:
            stage.leaveMovie()
            live.movie = nil
        case 112: await playFullScreen(a)
        case 238: break   // 繰り返す区切り。全体を繰り返しているので要らない
        case 105:
            for i in stride(from: 2, to: a.count - 3, by: 4) where a[i] >= 0 {
                stage.fade(a[i], to: Self.level(a[i + 1]), seconds: seconds(a[i + 2]), delay: seconds(a[i + 3]))
            }
            if fast { stage.settle() }
        case 106: if a[1] == 0 { stage.settle() } else { await transition(seconds(300)) }
        case 100: startMoves(command, a)
        case 101:
            let rest = (movesEnd.removeValue(forKey: a[0]) ?? Date()).timeIntervalSinceNow
            if a[1] != 0, blocking, rest > 0, !fast { await pause(min(rest, 1.5)) }
            stage.stopMoves()
        case 116:
            let path = a[1] == 0 ? Self.picturePath(a[2], "dlt") : Self.path(a.text(2))
            let animation = try await assets.animation(path)
            count("animations")
            live.animations[a[0]] = command
            stage.startAnimation(a[0], animation, layer: a[3], at: CGPoint(x: a[6], y: a[7]), opacity: Self.level(a[4]), seconds: seconds(a[5]))
        case 117:
            stage.stopAnimation(a[0], seconds: seconds(a[1]))
            live.animations[a[0]] = nil
        case 78:
            let time = seconds(a[2]), color = ExhibitStage.color(a[4])
            window.show(false, seconds: 0)
            for channel in [ExhibitAudio.Channel.music, .environment, .loop, .voice] { audio.stop(channel, fade: max(time, 0.2)) }
            audio.stopEnvironmentVoices(fade: max(time, 0.2))
            stage.cover(color, seconds: time)
            await transition(time)
            stage.clear(color)
            live = ExhibitState()
            drew((a[4] & 0xff_ffff) - 0x100_0000, .zero)

        // 音
        case 50:
            let path = ExhibitAssets.musicPath(a[0]), number = a[0]
            guard assets.exists(path) else { report(path, WebGameError.notFound(path)); return }
            count("music")
            live.music = command
            profile.music.insert(number)
            audio.play(.music, label: path, volume: a[2], loops: a[4] != 0 ? -1 : 0, fade: seconds(a[1])) { [assets] in try await assets.music(number) }
        case 51: audio.stop(.music, fade: seconds(a[0])); live.music = nil
        case 52:
            let path = ExhibitAssets.musicPath(a[0]), number = a[0]
            guard assets.exists(path) else { return }
            live.environment = command
            audio.play(.environment, label: path, volume: a[2], loops: -1, fade: seconds(a[1])) { [assets] in try await assets.music(number) }
        case 53: audio.stop(.environment, fade: seconds(a[0])); live.environment = nil
        case 54:
            let path = Self.effectPath(a[0])
            guard assets.exists(path) else { report(path, WebGameError.notFound(path)); return }
            live.loop = command
            audio.play(.loop, label: path, volume: a[2], loops: -1, fade: seconds(a[1])) { [assets] in try await assets.sound(path) }
        case 55: audio.stop(.loop, fade: seconds(a[0])); live.loop = nil
        case 56, 58:
            let path = Self.effectPath(a[0])
            guard assets.exists(path) else { report(path, WebGameError.notFound(path)); return }
            count("effects")
            if !fast { audio.effect(path, volume: a[1]) }
        case 57: audio.stopEffects()
        case 240:
            let id = a[1]
            live.voices[a[0]] = command
            audio.play(.environmentVoice(a[0]), label: "voice \(id)", volume: a[3], loops: -1, fade: seconds(a[2])) { [assets] in try await assets.voice(id) }
        case 241: audio.stop(.environmentVoice(a[0]), fade: seconds(a[1])); live.voices[a[0]] = nil
        case 59:
            let channel: ExhibitAudio.Channel = [.music, .environment, .loop, .voice][max(0, min(a[0], 3))]
            audio.setVolume(channel, a[1], fade: seconds(a[3]))

        // 画面のボタン
        case 203:
            try await prepareButtons(command.texts.first ?? "")
            live.buttons = command.texts.first
        case 204: buttons.forEach { $0.isHidden = false }
        case 205: await select(a)
        case 206, 207:
            buttons.forEach { $0.removeFromSuperview() }
            buttons.removeAll()
            live.buttons = nil

        // 記録
        case 189: note(kind: a[0], seen: a[1] != 0, list: a.fields.dropFirst(2).joined(separator: ","))
        case 192: clock = Date()
        case 193:
            // 音楽に合わせて場面を進める。触れて飛ばしたら、続きも同じだけ早める
            let due = clock.addingTimeInterval(seconds(a[1]))
            if !fast, blocking, due > Date() {
                await pause(due.timeIntervalSinceNow)
                clock.addTimeInterval(-max(0, due.timeIntervalSinceNow))
            }
        case 11:
            // 新しく始める前に、変数をまとめて 0 に戻す
            if a[0] == 46, let from = Int(a.text(3).drop { $0 == "R" }), let to = Int(a.text(4).drop { $0 == "R" }), from >= 0, from <= to, to < 10_000 {
                for n in from...to { reg(n, a[6]) }
            }
            // 条件が合えば、置いてある面の絵を替える
            if a[0] == 51, exh_vm_condition(vm, ExhibitText.encode(a.text(3))) != 0, let old = live.boards[a[5]] {
                var fields = old.arguments.fields
                guard fields.count > 24 else { return }
                fields[0] = "2"
                fields[20] = a.text(10)
                _ = try await board(ExhibitArguments(fields))
            }
        case 191:
            // 設定で隠すことにした面
            if a[0] == 273, a[6] != 0 { stage.fade(a[2], to: 0, seconds: 0, delay: 0) }

        // 画面に出ないもの: 操作パネル (19)、しおり (12)、色合いを元に戻す (167)、入力の切り替え (139)、面を指で動かす (138) など
        default:
            if unsupported.insert(command.op).inserted { write("not supported: command \(command.op)") }
        }
    }

    // ---- 絵の名前 ----

    private static func path(_ name: String) -> String { name.replacingOccurrences(of: "\\", with: "/") }
    private static func picturePath(_ number: Int, _ type: String) -> String { String(format: "res/g/ev/%02d/%04d.%@", number / 100, number, type) }
    private static func effectPath(_ number: Int) -> String { String(format: "res/s/e/%03d.wav", number) }
    private static func level(_ value: Int) -> Float { Float(max(0, min(value, 16))) / 16 }
    /// 負の番号は塗りつぶしの色
    private static func fill(_ number: Int) -> UIColor { number < 0 ? ExhibitStage.color(number & 0xff_ffff) : .black }

    private static func maskPath(_ number: Int) -> String { String(format: "res/g/gn/m/%04d.gyu", number) }

    private func drew(_ number: Int, _ view: CGRect) {
        let r = [view.minX, view.minY, view.width, view.height].map { Int($0) }
        live.base = ExhibitCommand(op: 74, ints: [number, 1, 0, 0, 0, r[0], r[1]] + r)
        live.view = nil
        live.movie = nil
    }

    private func background(_ number: Int) async throws -> CGImage? {
        guard number >= 0 else { return nil }
        count("backgrounds")
        profile.pictures.insert(number)
        return try await assets.picture(Self.picturePath(number, "gyu"))
    }

    // ---- 立ち絵 ----

    private func parts(_ character: Int, _ dress: Int, _ face: Int) async throws -> (ExhibitBody, CGImage, CGImage?)? {
        guard let spec = assets.body(character, dress) else {
            report("character \(character)-\(dress)", WebGameError.notFound("body"))
            return nil
        }
        async let body = assets.picture(spec.bodyPath)
        async let head = assets.face(spec, face)
        count("characters")
        faces[character] = face
        return try await (spec, body, head)
    }

    private func enter(_ command: ExhibitCommand, _ a: ExhibitArguments) async throws {
        guard let (spec, body, face) = try await parts(a[0], a[1], a[2]) else { return }
        var position = a[3], from: Int?, time = seconds(300)
        // 上位 16 ビットの相手 (今いる人) と入れ替わる指定
        if position >> 16 & 0xffff != 0, position >> 16 & 0xffff != 0xffff, position >> 16 & 2 != 0, (1..<256).contains(position & 0xffff) {
            position = ExhibitStage.keep
        }
        switch a[4] & 0xffff {
        case 0xfc: from = a[6]; time = seconds(a[4] >> 16)      // a[6] から滑り込む
        case 0xfb, 9, 31: break
        case 1, 0xfd, 0xff: time = 0
        default: break
        }
        stage.enter(spec, body: body, face: face, position: position, from: from, seconds: time)
    }

    private func enterTogether(_ a: ExhibitArguments) async throws {
        for i in stride(from: 1, through: 41, by: 8) where a[i, default: -1] >= 0 {
            guard let (spec, body, face) = try await parts(a[i], a[i + 1], a[i + 2]) else { continue }
            stage.enter(spec, body: body, face: face, position: a[i + 3], seconds: seconds(300))
        }
    }

    /// 今の画面を 1 枚の絵にして手前に残し、その裏で背景と立ち絵を入れ替え、手前の絵を消す。
    private func changeScene(_ command: ExhibitCommand, _ a: ExhibitArguments) async throws -> Double {
        let flags = a[0], number = a[1], first = command.flags >= 3 ? 12 : 10
        let image = flags & 0x2000_0000 != 0 ? try await background(a[5]) : nil
        var arriving: [(ExhibitBody, CGImage, CGImage?, Int)] = []
        if flags & 0x4000_0000 != 0 {
            for i in stride(from: first, to: first + 42, by: 7) where a[i, default: -1] >= 0 && a[i + 1] >= 0 {
                if let (spec, body, face) = try await parts(a[i], a[i + 1], a[i + 2]) { arriving.append((spec, body, face, a[i + 3])) }
            }
        }
        let before = stage.snapshot(upTo: Int(a.text(2).split(separator: "-").last ?? "") ?? number, into: number)
        live.boards[number] = nil
        stage.board(number, image: before, color: nil, frame: CGRect(origin: .zero, size: size), opacity: 1, seconds: 0)
        if flags & 0x2000_0000 != 0 {
            let view = CGRect(x: a[6], y: a[7], width: a[8], height: a[9])
            stage.draw(image, color: Self.fill(a[5]), view: view, seconds: 0)
            drew(a[5], view)
        }
        if flags & 0x80_0000 != 0 { stage.leave(nil, seconds: 0) }
        for (spec, body, face, position) in arriving { stage.enter(spec, body: body, face: face, position: position, seconds: 0) }
        guard a[3] >= 0 else { return 0 }   // 手前の絵は、後の 95 で消す
        let time = seconds(a[3])
        stage.removeBoard(number, seconds: time)
        return time
    }

    // ---- 重ね絵 ----

    private func board(_ a: ExhibitArguments) async throws -> Double {
        let kind = a[0], number = a[1], way = a[9]
        var image: CGImage?, color: UIColor?, view: CGRect?
        var frame = CGRect(x: a[4], y: a[5], width: a[6], height: a[7])
        switch kind {
        case 1: color = ExhibitStage.color(a[3])
        case 3: image = stage.snapshot(upTo: Int(a.text(20).split(separator: "-").last?.split(separator: ".").first ?? "") ?? number - 1, into: number)
        case 0, 2:
            if kind == 0 { profile.pictures.insert(a[2]) }
            let picture = try await assets.picture(kind == 0 ? Self.picturePath(a[2], "gyu") : Self.path(a.text(20)))
            image = picture
            if a[23] > 0, a[24] > 0 {
                view = CGRect(x: a[21], y: a[22], width: a[23], height: a[24])
                frame.size = view!.size
            } else if a[18] & 0x800 == 0 {
                frame.size = CGSize(width: picture.width, height: picture.height)
            }
        default: return 0
        }
        count("boards")
        // 0x200 の付くものは隠して置き、105 で濃くする
        let hidden = way & 0x200 != 0, time = way == 9 ? seconds(a[8]) : 0
        stage.board(number, image: image, color: color, frame: frame, view: view, opacity: hidden ? 0 : Self.level(a[10]), seconds: hidden ? 0 : time)
        // 今の画面を写した絵は、もう一度作れないので覚えない
        live.boards[number] = kind == 3 ? nil : ExhibitCommand(op: 94, flags: 6, texts: [a.fields.joined(separator: ",")])
        return hidden ? 0 : time
    }

    /// 汗や音符など。`旗, 相手, (服), 枠, 番号, 種類, x, y, 1 こまの時間, 動き`
    private func mark(_ command: ExhibitCommand, _ a: ExhibitArguments) async throws {
        let k = command.flags >= 3 ? 3 : 2, character = a[1] - 1000
        guard !fast, !restoring, character >= 0, stage.isPresent(character) else { return }
        let name = String(format: "res/g/ch/mp/%x%03x.", a[k + 2], a[k + 1]), at = CGPoint(x: a[k + 3], y: a[k + 4])
        count("marks")
        if a[0] & 0x80 != 0 {
            stage.mark(character, slot: a[k], animation: try await assets.animation(name + "dlt"), at: at, opacity: 1)
        } else {
            let script = a.fields.dropFirst(k + 6).joined(separator: ",")
            let image = try await assets.picture(name + "gyu")
            stage.mark(character, slot: a[k], image: image, at: at, opacity: 1, beats: ExhibitStage.beats(script == "*" ? "" : script), each: Double(max(1, a[k + 5])) / 1000)
        }
    }

    /// 開始の動画。触れるか、終わりまで流れると次へ進む。
    private func playFullScreen(_ a: ExhibitArguments) async {
        guard !fast, !rush, !restoring else { return }
        let path = Self.path(a.text(9))
        guard assets.exists((path as NSString).deletingPathExtension + ".mp4") else { return }
        let load = Task { [assets] in try await assets.movie(path) }
        var file: URL?
        Task { [weak self] in
            file = try? await load.value
            self?.proceed()
        }
        await pause(nil)
        guard let file, !leaving else { return }
        let movie = ExhibitMovie(file, loops: false)
        movie.player.volume = audio.movieVolume
        stage.cover(movie)
        await movie.start(limit: 3)
        count("movies")
        let ended = NotificationCenter.default.addObserver(forName: .AVPlayerItemDidPlayToEndTime, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.proceed() }
        }
        await pause(unattended ? 2 : nil)
        NotificationCenter.default.removeObserver(ended)
        movie.stop()
    }

    /// 見たものの記録。`1.5.(20,24)` のように、数と範囲が並ぶ。
    private func note(kind: Int, seen: Bool, list: String) {
        guard seen, let pattern = try? NSRegularExpression(pattern: #"\((\d+),(\d+)\)|(\d+)"#) else { return }
        let text = list as NSString
        for match in pattern.matches(in: list, range: NSRange(location: 0, length: text.length)) {
            func number(_ n: Int) -> Int? { match.range(at: n).location == NSNotFound ? nil : Int(text.substring(with: match.range(at: n))) }
            guard let from = number(3) ?? number(1) else { continue }
            let range = from...max(from, min(number(2) ?? from, from + 10_000))
            switch kind {
            case 0: profile.pictures.formUnion(range)
            case 1: profile.music.formUnion(range)
            case 2: profile.scenes.formUnion(range)
            default: break
            }
        }
    }

    private func startMoves(_ command: ExhibitCommand, _ a: ExhibitArguments) {
        var longest = 0.0
        if command.flags == 0 {
            // id, 時間, ?, 絶対か相対か, (面, x, y, 緩急) …
            for i in stride(from: 4, to: a.count - 3, by: 4) where a[i] >= 0 {
                let step = ExhibitStage.Step(x: Double(a[i + 1]), y: Double(a[i + 2]), seconds: seconds(a[1]), relative: a[3] != 0, easing: a[i + 3])
                longest = max(longest, stage.run(a[i], [step], instant: fast))
            }
        } else {
            for i in stride(from: 2, to: min(a.count - 1, 14), by: 2) where a[i, default: -3] >= 0 {
                longest = max(longest, stage.run(a[i], ExhibitStage.steps(a.text(i + 1)), instant: fast))
            }
        }
        movesEnd[a[0]] = Date(timeIntervalSinceNow: longest)
    }

    // ---- 文章 ----

    private func message(_ command: ExhibitCommand) async {
        guard command.ints.count > 1 else { return }
        count("messages")
        let speaker = command.ints[0], id = command.ints[1]
        let name = command.texts.first.flatMap { $0 == "*" || $0.isEmpty ? nil : $0 } ?? (speaker > 2 ? assets.names[speaker] : nil) ?? ""
        let text = command.texts.count > 1 ? command.texts[1] : ""
        let voiced = speaker > 3 && assets.hasVoice(id), record = Int(exh_vm_position(vm)), place = scenario
        checkpoint(name: name, text: text)
        remember(ExhibitLine(id: (history.last?.id ?? 0) + 1, name: name, text: text, voice: voiced ? id : nil, state: stop?.state))
        if fast, !unattended, profile.settings.skipsOnlyRead, !profile.hasRead(place, record) {
            fast = false
            notice("ここから先はまだ読んでいません")
        }
        fetchAhead()
        window.show(true, seconds: 0)
        window.say(name: Self.shown(name), text: Self.shown(text), instantly: fast || unattended)
        if voiced { count("voices") }
        if voiced, !fast {
            audio.play(.voice, label: "voice \(id)", volume: 256, loops: 0, fade: 0) { [assets] in try await assets.voice(id) }
        } else if !profile.settings.keepsVoice || fast { audio.stop(.voice, fade: 0.05) }
        var rest = command.texts.count > 2 ? Self.timedCommands(command.texts[2]) : []
        let began = Date()

        if unattended || fast {
            await pause(rush ? 0.002 : fast ? 0.03 : 0.08)
        } else {
            // 文章の途中で起きる動きを、決まった時刻に起こす
            let actions = rest
            rest = []
            var next = 0, over = false
            let mover = Task { [weak self] in
                for (at, action) in actions {
                    let left = at - Date().timeIntervalSince(began)
                    if left > 0 { try? await Task.sleep(nanoseconds: UInt64(left * 1_000_000_000)) }
                    guard !over, let self else { return }
                    next += 1
                    // 途中で次へ進まれても、始めた動きは最後まで行う
                    await Task { await self.perform(action, blocking: false) }.value
                }
            }
            if automatic {
                while !leaving, automatic, !fast, !window.isComplete || audio.isPlaying(.voice) || Date().timeIntervalSince(began) < profile.settings.autoWait + 0.2 + Double(text.count) * (voiced ? 0.02 : 0.05) {
                    await pause(0.2)
                }
            }
            if !automatic, !fast {
                await pause(nil)
                if !window.isComplete, !leaving {
                    window.complete()
                    if !fast { await pause(nil) }
                }
            }
            over = true
            mover.cancel()
            await mover.value
            rest = Array(actions.dropFirst(next))
        }
        if leaving { return }
        profile.markRead(place, record)
        // 先に送られても、表情などの行き着く先は同じにする
        for (_, action) in rest where action.op != 100 && action.op != 101 { await perform(action, blocking: false) }
    }

    /// `2,命令,数の個数,文字列の個数,形,時刻,?,?,引数…` が改ページ文字で並ぶ。
    private static func timedCommands(_ text: String) -> [(Double, ExhibitCommand)] {
        text.components(separatedBy: "\u{c}").compactMap { line in
            let f = ExhibitArguments(line.components(separatedBy: ","))
            guard f[0] >= 2, f.count > 8 else { return nil }
            let command = f[2] > 0
                ? ExhibitCommand(op: f[1], flags: f[4], ints: (0..<f[2]).map { f[8 + $0] })
                : ExhibitCommand(op: f[1], flags: f[4], texts: [f.fields.dropFirst(8).joined(separator: ",")])
            return (Double(max(0, f[5])) / 1000, command)
        }.sorted { $0.0 < $1.0 }
    }

    /// 配置の確認 (`-exhibit-blank`) では、文字数だけが分かる形にする。
    static func shown(_ text: String) -> String {
        #if DEBUG
        if ExhibitAssets.blank { return String(repeating: "■", count: text.count) }
        #endif
        return text
    }

    // ---- 選択 ----

    /// 選ばれた値を変数に入れる。閉じるときは 0 を返して抜ける。
    private func choose(_ show: (@escaping (Int) -> Void) -> Void) async -> Int {
        fast = false
        if leaving { return 0 }
        return await withCheckedContinuation { continuation in
            choosing = continuation
            show { [weak self] value in self?.answer(value) }
        }
    }

    private func answer(_ value: Int) {
        let now = choosing
        choosing = nil
        now?.resume(returning: value)
    }

    private func question(_ command: ExhibitCommand) async {
        let f = (command.texts.first ?? "").components(separatedBy: "\t")
        let options = (0..<9).compactMap { i -> (Int, String)? in
            guard f.count > 14 + i, let value = Int(f[3 + i]), value > 0 else { return nil }
            return (value, f[14 + i])
        }
        guard !options.isEmpty, let register = Int(f[0]) else { return }
        count("questions")
        checkpoint(name: "", text: "選択: " + options.map(\.1).joined(separator: " / "))
        let list = ExhibitChoices(size: size, texts: options.map { Self.shown($0.1) }, sharpness: window.sharpness)
        canvas.addSubview(list)
        let picked = await choose { done in
            list.onPick = { done(options[$0].0) }
            if unattended { done(options.randomElement()!.0) }
        }
        list.removeFromSuperview()
        if leaving { return }
        reg(register, picked)
        write("question: \(options.count) options")
    }

    /// `layer.310.item.12.create=…` の並びから、画像のボタンを作る。
    private func prepareButtons(_ text: String) async throws {
        buttons.forEach { $0.removeFromSuperview() }
        buttons.removeAll()
        var origins: [Int: CGPoint] = [:], actions: [Int: Int] = [:], items: [(layer: Int, a: ExhibitArguments)] = []
        for line in text.components(separatedBy: "\n") {
            guard let equal = line.firstIndex(of: "=") else { continue }
            let key = line[..<equal].split(separator: "."), a = ExhibitArguments(line[line.index(after: equal)...].components(separatedBy: ","))
            guard key.count > 2, key[0] == "layer", let layer = Int(key[1]) else { continue }
            if key.count == 3, key[2] == "create" { origins[layer] = CGPoint(x: a[1], y: a[2]) }
            if key.count == 5, key[2] == "item", let item = Int(key[3]) {
                if key[4] == "create" { items.append((layer, a)) }
                if key[4] == "action" { actions[item] = a[0] }
            }
        }
        // 題名の画面: 12 はじめから、13 続きから、14 ロード、15 設定、18 やめる、19 おまけ。ほかは外部のページなど
        let title = scenario == "title_release", saved = title && saves.hasAny
        let titles = [12: "はじめから", 13: "続きから", 14: "ロード", 15: "設定", 18: "ゲームをやめる", 19: "おまけ"]
        for (layer, a) in items {
            let origin = origins[layer] ?? .zero, id = a[3], action = actions[id]
            let button = ExhibitButton(strip: try await assets.picture(Self.path(a.text(6))), id: id)
            button.frame.origin = CGPoint(x: origin.x + CGFloat(a[4]), y: origin.y + CGFloat(a[5]))
            button.isEnabled = title ? titles[id] != nil && (saved || ![13, 14].contains(id)) : action == 51
            button.alpha = button.isEnabled || (title && id == 10) ? 1 : 0.35
            button.isHidden = true
            button.accessibilityLabel = title ? titles[id] ?? "ボタン \(id)" : "ボタン \(id)"
            canvas.addSubview(button)
            buttons.append(button)
        }
        count("views")
    }

    private func select(_ a: ExhibitArguments) async {
        let usable = buttons.filter(\.isEnabled)
        write("select: \(usable.count) of \(buttons.count) buttons")
        #if DEBUG
        if statsTimer != nil { write("places in \(view.bounds.size): " + usable.map { "\($0.id) \($0.superview!.convert($0.center, to: view))" }.joined(separator: ", ")) }
        #endif
        guard !usable.isEmpty else { return }
        let title = scenario == "title_release"
        checkpoint(name: "", text: "行き先を選ぶ")
        if title, returnsToExtras { returnsToExtras = false; open(.extras) }
        while true {
            let picked = await choose { done in
                for button in usable { button.onTap = { done(button.id) } }
                guard unattended else { return }
                // 同じ相手を選び続けないと個別の話に入らないので、最初に決めた 1 つを優先する
                if !title, favorite == nil { favorite = usable.randomElement()!.id }
                done(title ? 12 : usable.first { $0.id == favorite }?.id ?? usable.randomElement()!.id)
            }
            usable.forEach { $0.onTap = nil }
            if leaving { return }
            switch title ? picked : 0 {
            case 13: if let save = saves.latest() { go(to: .state(save.state)) }
            case 14: open(.load)
            case 15: open(.settings)
            case 19: open(.extras)
            default:
                reg(a[3, default: 1300], picked)
                return
            }
        }
    }

    // ---- 先読み ----

    /// 少し先に出てくる絵と声を、先に取っておく。
    private func fetchAhead() {
        guard prefetch == nil else { return }
        var pictures: [String] = [], voices: [Int] = [], movies: [String] = [], faces: [(ExhibitBody, Int)] = []
        func character(_ a: ExhibitArguments, _ i: Int) {
            guard a[i, default: -1] >= 0, let body = self.assets.body(a[i], a[i + 1]) else { return }
            pictures.append(body.bodyPath)
            faces.append((body, a[i + 2]))
        }
        for ahead in 0..<120 where voices.count < 5 {
            guard let record = exh_vm_peek(vm, Int32(ahead)) else { break }
            let op = Int(record.pointee.op)
            guard [28, 32, 37, 74, 94, 113, 243].contains(op) else { continue }
            let command = ExhibitCommand(record.pointee), a = command.arguments
            switch op {
            case 28: if a[0] > 3, self.assets.hasVoice(a[1]) { voices.append(a[1]) }
            case 32: stride(from: 1, through: 41, by: 8).forEach { character(a, $0) }
            case 37: character(a, 0)
            case 74: if a[0] >= 0, a[1] < 0x8000 { pictures.append(Self.picturePath(a[0], "gyu")) }
            case 113: movies.append(Self.picturePath(a[1], "wmv"))
            case 94: if a[0] == 2 { pictures.append(Self.path(a.text(20))) }
            default:
                if a[0] & 0x2000_0000 != 0, a[5] >= 0 { pictures.append(Self.picturePath(a[5], "gyu")) }
                let first = command.flags >= 3 ? 12 : 10
                if a[0] & 0x4000_0000 != 0 { stride(from: first, to: first + 42, by: 7).forEach { character(a, $0) } }
            }
        }
        let assets = self.assets
        let wanted = pictures.filter { assets.exists($0) }
        prefetch = Task { [weak self] in
            await withTaskGroup(of: Void.self) { group in
                group.addTask { for id in voices { _ = try? await assets.voice(id) } }
                group.addTask { for path in movies { _ = try? await assets.movie(path) } }
                group.addTask {
                    for path in wanted { _ = try? await assets.picture(path) }
                    for (body, face) in faces { _ = try? await assets.face(body, face) }
                }
            }
            self?.prefetch = nil
        }
    }

    // ---- セーブと場面の復元 ----

    private func checkpoint(name: String, text: String) {
        guard inStory else { stop = nil; return }
        var state = live
        var bytes = Data(count: exh_vm_save(vm, nil, 0))
        let size = bytes.count
        bytes.withUnsafeMutableBytes { _ = exh_vm_save(vm, $0.bindMemory(to: UInt8.self).baseAddress, size) }
        state.vm = bytes
        state.people = stage.standing.map { ExhibitCommand(op: 37, ints: [$0.character, $0.dress, faces[$0.character] ?? 0, $0.position, 1, -1]) }
        state.boards = live.boards.filter { stage.hasBoard($0.key) }
        state.animations = live.animations.filter { stage.hasAnimation($0.key) }
        if !stage.hasMovie { state.movie = nil }
        state.camera = stage.camera.map { [$0.minX, $0.minY, $0.width, $0.height].map(Double.init) }
        state.places = stage.places.filter { $0.key >= 1000 || state.boards[$0.key] != nil }
        stop = ExhibitSave(date: Date(), scenario: scenario, name: name, text: text, thumbnail: nil, state: state)
        // 強制終了に備えて、場面が変わるごとに残す
        if autoSaved != scenario { autoSaved = scenario; autoSave() }
        #if DEBUG
        checkRoundTrip(state)
        #endif
    }

    /// 今の画面の小さな絵。
    private func takeShot() -> Data? {
        guard let image = stage.snapshot(upTo: 4000, into: 4000) else { return nil }
        let small = CGSize(width: 320, height: 180), format = UIGraphicsImageRendererFormat()
        format.scale = 1
        format.opaque = true
        return UIGraphicsImageRenderer(size: small, format: format).jpegData(withCompressionQuality: 0.7) { _ in UIImage(cgImage: image).draw(in: CGRect(origin: .zero, size: small)) }
    }

    private func current(_ thumbnail: Data?) -> ExhibitSave? {
        stop.map { ExhibitSave(date: Date(), scenario: $0.scenario, name: $0.name, text: $0.text, thumbnail: thumbnail, state: $0.state) }
    }

    private func autoSave() {
        guard let save = current(takeShot()) else { return }
        if saves.write(save, to: 0) { count("autosaves") } else { write("error: autosave: \(saves.failure ?? "")") }
        saveProfile()
    }

    private func saveProfile() {
        var shared: [Int: Int] = [:]
        for n in 0..<EXH_SHARED where !(12...14).contains(n) && exh_vm_shared(vm, n) != 0 { shared[Int(n)] = Int(exh_vm_shared(vm, n)) }
        if shared != profile.shared ?? [:] { profile.shared = shared }
        guard profileChanged else { return }
        if saves.write(profile) { profileChanged = false } else { write("error: profile: \(saves.failure ?? "")") }
    }

    private func remember(_ line: ExhibitLine) {
        history.append(line)
        if history.count > 200 { history.removeFirst(history.count - 200) }
    }

    /// 今の待ちを抜けて、別の所から続ける。
    private func go(to target: Jump) {
        jump = target
        proceed()
        answer(0)
    }

    private func go(_ target: Jump) async {
        fast = false
        automatic = false
        window.isHidden = false
        window.show(false, seconds: 0)
        buttons.forEach { $0.removeFromSuperview() }
        buttons.removeAll()
        movesEnd.removeAll()
        stage.clear(.black)
        let before = live
        live = ExhibitState()
        stop = nil
        switch target {
        case .scenario(let name, let scene):
            audio.stopAll(fade: 0.3)
            replay = scene
            autoSaved = ""
            history.removeAll()
            exh_vm_start(vm, name)
            write("go: \(name)\(scene == nil ? "" : " (replay)")")
        case .state(let state):
            replay = nil
            guard state.vm.withUnsafeBytes({ exh_vm_load(vm, $0.bindMemory(to: UInt8.self).baseAddress, state.vm.count) }) == 0 else {
                write("error: this save cannot be read")
                return await go(.scenario("title", replay: nil))
            }
            autoSaved = scenario
            await restore(state, keepsMusic: state.music != nil && state.music == before.music && audio.isPlaying(.music))
            write("go: \(scenario) record \(exh_vm_position(vm))")
        }
    }

    private func restore(_ state: ExhibitState, keepsMusic: Bool) async {
        restoring = true
        defer { restoring = false }
        audio.stop(.environment, fade: 0.2)
        audio.stop(.loop, fade: 0.2)
        audio.stop(.voice, fade: 0.1)
        audio.stopEnvironmentVoices(fade: 0.2)
        audio.stopEffects()
        if keepsMusic { live.music = state.music } else { audio.stop(.music, fade: 0.2) }
        func order(_ commands: [Int: ExhibitCommand]) -> [ExhibitCommand] { commands.sorted { $0.key < $1.key }.map(\.value) }
        var commands = [state.base, state.view, state.movie, state.clipper].compactMap { $0 } + state.people + order(state.boards) + order(state.animations)
        commands += [keepsMusic ? nil : state.music, state.environment, state.loop].compactMap { $0 } + order(state.voices)
        for command in commands { await perform(command, blocking: false) }
        if let c = state.camera, c.count == 4 { stage.look(at: CGRect(x: c[0], y: c[1], width: c[2], height: c[3]), easing: 0, seconds: 0) }
        stage.restore(state.places)
        if let text = state.buttons {
            await perform(ExhibitCommand(op: 203, texts: [text]), blocking: false)
            await perform(ExhibitCommand(op: 204), blocking: false)
        }
    }

    #if DEBUG
    /// 検査: ときどき今の所を書き出して読み直し、同じ画面に戻るかを画素で比べる (起動引数 `-exhibit-roundtrip`)。
    private func checkRoundTrip(_ state: ExhibitState) {
        guard tripEvery > 0 else { return }
        func text<T: Encodable>(_ value: T) -> String {
            let encoder = JSONEncoder()
            encoder.outputFormatting = .sortedKeys
            return (try? encoder.encode(value)).map { String(decoding: $0, as: UTF8.self) } ?? "?"
        }
        if let old = trips {
            trips = nil
            count("roundtrips")
            let parts: [(String, String, String)] = [
                ("vm", text(old.state.vm), text(state.vm)), ("base", text(old.state.base), text(state.base)), ("view", text(old.state.view), text(state.view)),
                ("movie", text(old.state.movie), text(state.movie)), ("people", text(old.state.people), text(state.people)),
                ("boards", text(old.state.boards), text(state.boards)), ("animations", text(old.state.animations), text(state.animations)),
                ("music", text([old.state.music, old.state.environment, old.state.loop]), text([state.music, state.environment, state.loop])),
                ("voices", text(old.state.voices), text(state.voices)), ("camera", text(old.state.camera), text(state.camera)),
                ("places", text(old.state.places), text(state.places)), ("buttons", text(old.state.buttons), text(state.buttons)),
            ]
            for part in parts where part.1 != part.2 { count("roundtrip differences"); write("roundtrip: \(part.0) differs: \(part.1.prefix(300)) | \(part.2.prefix(300))") }
            if state.animations.isEmpty, state.movie == nil {
                let now = pixels(), different = zip(old.pixels, now).filter { abs(Int($0) - Int($1)) > 12 }.count
                count("roundtrip pictures")
                if different > now.count / 200 { count("roundtrip pictures different"); write("roundtrip: picture differs in \(different * 100 / max(now.count, 1))% at \(scenario) record \(exh_vm_position(vm)), boards \(stage.boardCount), marks \(stage.markCount)\n  before: \(old.layout)\n  after: \(stage.layout)") }
            }
            return
        }
        guard counts["messages", default: 0] % tripEvery == 0, let data = try? JSONEncoder().encode(state), let copy = try? JSONDecoder().decode(ExhibitState.self, from: data) else { return }
        trips = (state, pixels(), stage.layout)
        go(to: .state(copy))
    }

    private func pixels() -> [UInt8] {
        let width = 160, height = 90
        var bytes = [UInt8](repeating: 0, count: width * height * 4)
        guard let image = stage.snapshot(upTo: 4000, into: 4000), let context = CGContext(data: &bytes, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
            space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return [] }
        context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        return bytes
    }
    #endif

    // ---- 画面の上に開くもの ----

    private func applySettings() {
        audio.gains = profile.settings.gains
        window.textDelay = profile.settings.textDelay
        exh_vm_set_shared(vm, 12, profile.settings.hidesCount == true ? 1 : 0)
        exh_vm_set_shared(vm, 13, profile.settings.hidesSection == true ? 1 : 0)
        exh_vm_set_shared(vm, 14, Int32(clamping: profile.settings.fixedChoice ?? 0))
    }

    private func open(_ panel: ExhibitPanel) {
        guard presentedViewController == nil, !closing else { return }
        fast = false
        automatic = false
        if panel == .save { shot = takeShot() }
        let view = ExhibitPanelView(
            panel: panel, saves: saves, settings: profile.settings, history: history, assets: assets, marker: marker, profile: profile,
            gameIsRunning: stop != nil,
            onSettings: { [weak self] in self?.profile.settings = $0; self?.applySettings() },
            onVoice: { [weak self] id in
                guard let self else { return }
                audio.play(.voice, label: "voice \(id)", volume: 256, loops: 0, fade: 0) { [assets] in try await assets.voice(id) }
            },
            onMusic: { [weak self] number in
                guard let self else { return }
                guard let number else { audio.stop(.music, fade: 0.3); return }
                audio.play(.music, label: "music \(number)", volume: 256, loops: -1, fade: 0) { [assets] in try await assets.music(number) }
            },
            onAction: { [weak self] in self?.panelDid($0) })
        let host = ExhibitPanelHost(rootView: view)
        host.modalPresentationStyle = .overFullScreen
        host.modalTransitionStyle = .crossDissolve
        host.view.backgroundColor = .clear
        present(host, animated: true)
        write("panel: \(panel)")
    }

    private func panelDid(_ action: ExhibitPanelAction) {
        func shut(_ then: (() -> Void)? = nil) { dismiss(animated: true, completion: then) }
        switch action {
        case .close(let playedMusic):
            saveProfile()
            shut()
            if playedMusic {
                audio.stop(.music, fade: 0.2)
                if let music = live.music { Task { await perform(music, blocking: false) } }
            }
        case .save(let slot):
            guard let save = current(shot) else { return }
            let good = saves.write(save, to: slot)
            write(good ? "saved: slot \(slot)" : "error: save: \(saves.failure ?? "")")
        case .load(let save): shut { [weak self] in self?.history.removeAll(); self?.go(to: .state(save.state)) }
        case .back(let line):
            guard let state = line.state else { return }
            shut { [weak self] in
                guard let self else { return }
                history.removeAll { $0.id >= line.id }
                go(to: .state(state))
            }
        case .replay(let scene): shut { [weak self] in self?.go(to: .scenario(scene.scenario, replay: scene)) }
        }
    }

    // ---- 操作 ----

    @objc private func swipedUp() { if stop != nil, choosing == nil { open(.history) } }

    @objc private func tapped() {
        if window.isHidden { window.isHidden = false; return }
        guard choosing == nil else { return }
        if fast { fast = false; return }
        if automatic { automatic = false; return }
        proceed()
    }

    private static func toggle(_ title: String) -> UIButton {
        let button = UIButton(type: .custom)
        button.setTitle(title, for: .normal)
        button.setTitleColor(.white, for: .normal)
        button.setTitleColor(.systemYellow, for: .selected)
        button.titleLabel?.font = .systemFont(ofSize: 13, weight: .semibold)
        button.backgroundColor = UIColor(white: 0.1, alpha: 0.6)
        button.layer.cornerRadius = 22
        button.alpha = 0.6
        return button
    }

    private func addControls() {
        let close = Self.toggle("")
        close.setImage(UIImage(systemName: "xmark"), for: .normal)
        close.tintColor = .white
        close.accessibilityLabel = "ゲームを終了"
        close.addAction(UIAction { [weak self] _ in self?.confirmClose() }, for: .touchUpInside)
        fastButton.addAction(UIAction { [weak self] _ in self?.fast.toggle() }, for: .touchUpInside)
        autoButton.addAction(UIAction { [weak self] _ in self?.automatic.toggle() }, for: .touchUpInside)
        close.widthAnchor.constraint(equalToConstant: 44).isActive = true
        let menu = Self.toggle("")
        menu.setImage(UIImage(systemName: "line.3.horizontal"), for: .normal)
        menu.tintColor = .white
        menu.accessibilityLabel = "メニュー"
        menu.showsMenuAsPrimaryAction = true
        menu.menu = UIMenu(children: [UIDeferredMenuElement.uncached { [weak self] done in done(self?.menuItems() ?? []) }])
        menu.widthAnchor.constraint(equalToConstant: 44).isActive = true
        // 左上は iPadOS のウィンドウ操作ボタンが重なるので右上に置く
        let row = UIStackView(arrangedSubviews: [autoButton, fastButton, menu, close])
        row.spacing = 8
        row.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(row)
        NSLayoutConstraint.activate([
            autoButton.widthAnchor.constraint(equalToConstant: 64), fastButton.widthAnchor.constraint(equalToConstant: 64),
            row.heightAnchor.constraint(equalToConstant: 44),
            row.trailingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.trailingAnchor, constant: -8),
            row.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor, constant: 8),
        ])
    }

    /// 上に短い知らせを出す。
    private func notice(_ text: String) {
        let label = UILabel()
        label.text = "  \(text)  "
        label.font = .systemFont(ofSize: 15, weight: .medium)
        label.textColor = .white
        label.backgroundColor = UIColor(white: 0, alpha: 0.7)
        label.layer.cornerRadius = 16
        label.clipsToBounds = true
        label.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(label)
        NSLayoutConstraint.activate([
            label.heightAnchor.constraint(equalToConstant: 32),
            label.centerXAnchor.constraint(equalTo: view.centerXAnchor),
            label.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor, constant: 14),
        ])
        UIView.animate(withDuration: 0.4, delay: 1.6, options: []) { label.alpha = 0 } completion: { _ in label.removeFromSuperview() }
    }

    private func menuItems() -> [UIMenuElement] {
        func item(_ title: String, _ image: String, _ enabled: Bool = true, _ action: @escaping () -> Void) -> UIAction {
            UIAction(title: title, image: UIImage(systemName: image), attributes: enabled ? [] : .disabled) { _ in action() }
        }
        let playing = stop != nil
        return [
            item("セーブ", "square.and.arrow.down", playing) { [weak self] in self?.open(.save) },
            item("ロード", "square.and.arrow.up", saves.hasAny) { [weak self] in self?.open(.load) },
            item("文章の履歴", "text.bubble", !history.isEmpty) { [weak self] in self?.open(.history) },
            item("文章の枠を隠す", "eye.slash", window.alpha > 0 && choosing == nil) { [weak self] in self?.fast = false; self?.automatic = false; self?.window.isHidden = true },
            item("設定", "slider.horizontal.3") { [weak self] in self?.open(.settings) },
            item(replay == nil ? "タイトルへ戻る" : "回想を終える", "house", playing || replay != nil) { [weak self] in self?.goToTitle() },
        ]
    }

    private func goToTitle() {
        if replay != nil { returnsToExtras = true } else { autoSave() }
        go(to: .scenario("title", replay: nil))
    }

    // ---- 記録と知らせ ----

    private func write(_ line: String) { log?.write(Data((line + "\n").utf8)) }

    private func report(_ name: String, _ error: Error) {
        count("errors")
        write("error: \(name): \(error.localizedDescription)")
    }

    private func offerRetry(_ message: String) {
        let alert = UIAlertController(title: "読み込めませんでした", message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "もう一度", style: .default) { [weak self] _ in
            guard let self else { return }
            story = Task { [weak self] in
                guard let self else { return }
                do {
                    if assets.bodies.isEmpty { begin(); return }
                    try await play()
                } catch { if !closing { write("error: \(error.localizedDescription)"); offerRetry(error.localizedDescription) } }
            }
        })
        alert.addAction(UIAlertAction(title: "終了", style: .destructive) { [weak self] _ in self?.finish() })
        present(alert, animated: true)
    }

    private func confirmClose() {
        let alert = UIAlertController(title: "ゲームを終了しますか？", message: stop == nil ? nil : "今の所は自動でセーブされ、次は「続きから」で始められます。", preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "続ける", style: .cancel))
        alert.addAction(UIAlertAction(title: "終了", style: .destructive) { [weak self] _ in self?.finish() })
        present(alert, animated: true)
    }

    private func finish() {
        guard let onClose else { return }
        self.onClose = nil
        autoSave()
        saveProfile()
        closing = true
        statsTimer?.invalidate()
        audio.close()
        prefetch?.cancel()
        story?.cancel()
        proceed()
        answer(0)
        stage.clear(.black)
        write("closed: \(summary())")
        HubScreenAwake.restore(previousIdleTimerDisabled)
        try? log?.close()
        (presentingViewController ?? self).dismiss(animated: false, completion: onClose)
    }

    private func summary() -> String { counts.sorted { $0.key < $1.key }.map { "\($0.key) \($0.value)" }.joined(separator: ", ") }

    #if DEBUG
    /// 画面を見ずに確かめるための記録 (起動引数 `-exhibit-stats`)。
    private func startStats() {
        statsTimer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self else { return }
                var usage = task_vm_info_data_t(), size = mach_msg_type_number_t(MemoryLayout<task_vm_info_data_t>.size / 4)
                _ = withUnsafeMutablePointer(to: &usage) { $0.withMemoryRebound(to: integer_t.self, capacity: Int(size)) { task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &size) } }
                self.write("stats: \(String(cString: exh_vm_scenario(self.vm))) record \(exh_vm_position(self.vm)), \(self.summary()), now people \(self.stage.peopleCount) boards \(self.stage.boardCount) animations \(self.stage.animationCount), sounds \(self.audio.started), memory \(usage.phys_footprint >> 20) MB")
            }
        }
    }
    #endif
}

extension ExhibitPlayer: UIGestureRecognizerDelegate {
    func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool { !(touch.view is UIControl) }
}

// ---- 画面の部品 (1280×720 の座標) ----

/// 文章の枠。位置と大きさは def.rld の命令 73 のとおり。
@MainActor
final class ExhibitWindow: UIView {
    private let frameView = UIImageView()
    private let nameLabel = UILabel()
    private let textLabel = UILabel()
    private var text = NSMutableAttributedString()
    private var typing: Timer?
    private var visibleCount = 0

    var frameImage: CGImage? { didSet { frameView.image = frameImage.map { UIImage(cgImage: $0) } } }
    /// 画面の実際の細かさ。拡大しても文字をにじませない。
    var sharpness: CGFloat = 2 { didSet { nameLabel.contentScaleFactor = sharpness; textLabel.contentScaleFactor = sharpness } }
    var isComplete: Bool { typing == nil }
    /// 1 文字を出す時間 (ミリ秒)
    var textDelay = 30.0

    init(size: CGSize) {
        super.init(frame: CGRect(x: 0, y: 518, width: size.width, height: 202))
        isUserInteractionEnabled = false
        alpha = 0
        frameView.frame = CGRect(x: 0, y: 0, width: size.width, height: 202)
        nameLabel.frame = CGRect(x: 236, y: 2, width: 400, height: 34)
        nameLabel.font = .systemFont(ofSize: 24, weight: .semibold)
        nameLabel.textColor = .white
        textLabel.frame = CGRect(x: 216, y: 40, width: 880, height: 150)
        textLabel.numberOfLines = 0
        for label in [nameLabel, textLabel] {
            label.layer.shadowColor = UIColor.black.cgColor
            label.layer.shadowOpacity = 0.9
            label.layer.shadowRadius = 2
            label.layer.shadowOffset = CGSize(width: 1, height: 1)
        }
        [frameView, nameLabel, textLabel].forEach(addSubview)
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }

    var isShown: Bool { alpha > 0 }

    func show(_ visible: Bool, seconds: Double) {
        let target: CGFloat = visible ? 1 : 0
        guard alpha != target else { return }
        if !visible { say(name: "", text: "", instantly: true) }
        UIView.animate(withDuration: seconds) { self.alpha = target }
    }

    func say(name: String, text string: String, instantly: Bool) {
        typing?.invalidate()
        typing = nil
        nameLabel.text = name
        let style = NSMutableParagraphStyle()
        style.minimumLineHeight = 42
        style.maximumLineHeight = 42
        text = NSMutableAttributedString(string: string, attributes: [
            .font: UIFont.systemFont(ofSize: 28, weight: .medium), .paragraphStyle: style, .foregroundColor: UIColor.clear,
        ])
        visibleCount = 0
        guard !instantly, textDelay >= 1, text.length > 0 else { complete(); return }
        textLabel.attributedText = text
        alignTop()
        typing = Timer.scheduledTimer(withTimeInterval: textDelay / 1000, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.typeOne() } }
    }

    private func typeOne() {
        visibleCount += 1
        text.addAttribute(.foregroundColor, value: UIColor.white, range: NSRange(location: 0, length: min(visibleCount, text.length)))
        textLabel.attributedText = text
        if visibleCount >= text.length { complete() }
    }

    func complete() {
        typing?.invalidate()
        typing = nil
        text.addAttribute(.foregroundColor, value: UIColor.white, range: NSRange(location: 0, length: text.length))
        textLabel.attributedText = text
        alignTop()
    }

    // UILabel は縦の中央にそろえるので、高さを文章に合わせる
    private func alignTop() { textLabel.frame.size.height = min(162, textLabel.sizeThatFits(CGSize(width: 880, height: 400)).height) }
}

/// 3 つの状態が横に並んだ画像のボタン。
@MainActor
final class ExhibitButton: UIButton {
    let id: Int
    var onTap: (() -> Void)?

    init(strip: CGImage, id: Int) {
        self.id = id
        let width = strip.width / 3
        super.init(frame: CGRect(x: 0, y: 0, width: width, height: strip.height))
        func part(_ n: Int) -> UIImage? { strip.cropping(to: CGRect(x: n * width, y: 0, width: width, height: strip.height)).map { UIImage(cgImage: $0) } }
        setBackgroundImage(part(0), for: .normal)
        setBackgroundImage(part(1), for: .highlighted)
        setBackgroundImage(part(0), for: .disabled)
        addAction(UIAction { [weak self] _ in self?.onTap?() }, for: .touchUpInside)
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }
}

@MainActor
final class ExhibitChoices: UIView {
    var onPick: ((Int) -> Void)?

    init(size: CGSize, texts: [String], sharpness: CGFloat) {
        super.init(frame: CGRect(origin: .zero, size: size))
        backgroundColor = UIColor(white: 0, alpha: 0.35)
        let height: CGFloat = 64, gap: CGFloat = 20, total = CGFloat(texts.count) * (height + gap) - gap
        for (i, text) in texts.enumerated() {
            let button = UIButton(type: .system)
            button.frame = CGRect(x: 240, y: (size.height - 160 - total) / 2 + CGFloat(i) * (height + gap), width: size.width - 480, height: height)
            button.setTitle(text, for: .normal)
            button.setTitleColor(.white, for: .normal)
            button.titleLabel?.font = .systemFont(ofSize: 26, weight: .semibold)
            button.titleLabel?.adjustsFontSizeToFitWidth = true
            button.titleLabel?.contentScaleFactor = sharpness
            button.backgroundColor = UIColor(red: 0.12, green: 0.14, blue: 0.22, alpha: 0.9)
            button.layer.cornerRadius = 14
            button.layer.borderWidth = 1
            button.layer.borderColor = UIColor(white: 1, alpha: 0.5).cgColor
            button.addAction(UIAction { [weak self] _ in self?.onPick?(i) }, for: .touchUpInside)
            addSubview(button)
        }
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }
}
