import CoreGraphics
import Foundation

/// ExHIBIT の命令 1 つ。C の領域は次の命令で書き換わるので、写しを持つ。
struct ExhibitCommand: Codable, Equatable {
    let op: Int
    let flags: Int
    let ints: [Int]
    let texts: [String]

    init(op: Int, flags: Int = 0, ints: [Int] = [], texts: [String] = []) {
        (self.op, self.flags, self.ints, self.texts) = (op, flags, ints, texts)
    }

    init(_ source: exh_cmd) {
        op = Int(source.op)
        flags = Int(source.flags)
        ints = (0..<Int(source.n_int)).map { Int(source.i[$0]) }
        texts = (0..<Int(source.n_str)).map { source.s[$0].map(ExhibitText.decode) ?? "" }
    }

    /// 引数。数の並びで持つ命令と、1 つの文字列にコンマで並べる命令があるので、同じ形にそろえる。
    var arguments: ExhibitArguments {
        ints.isEmpty ? ExhibitArguments((texts.first ?? "").components(separatedBy: ",")) : ExhibitArguments(ints.map(String.init))
    }
}

struct ExhibitArguments {
    let fields: [String]
    init(_ fields: [String]) { self.fields = fields.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) } }
    var count: Int { fields.count }
    func text(_ i: Int) -> String { fields.indices.contains(i) ? fields[i] : "" }
    subscript(i: Int, default other: Int = 0) -> Int {
        let s = text(i)
        if s.hasPrefix("0x") || s.hasPrefix("0X") { return Int(s.dropFirst(2), radix: 16) ?? other }
        return Int(s) ?? other
    }
}

enum ExhibitText {
    private static let shiftJIS = String.Encoding(rawValue: CFStringConvertEncodingToNSStringEncoding(CFStringEncoding(CFStringEncodings.dosJapanese.rawValue)))

    static func encode(_ text: String) -> [CChar] { (text.data(using: shiftJIS) ?? Data()).map { CChar(bitPattern: $0) } + [0] }

    /// CP932。エンジンの外字 (F0–F9 区) は、ゲームのフォントにしか無い記号なので近い文字に替える。
    static func decode(_ source: UnsafePointer<CChar>) -> String {
        var result = "", plain: [UInt8] = []
        func flush() {
            result += String(bytes: plain, encoding: shiftJIS) ?? String(repeating: "〓", count: max(1, plain.count / 2))
            plain.removeAll(keepingCapacity: true)
        }
        let bytes = UnsafeBufferPointer(start: UnsafeRawPointer(source).assumingMemoryBound(to: UInt8.self), count: strlen(source))
        var i = 0
        while i < bytes.count {
            let lead = (0x81...0x9f).contains(bytes[i]) || (0xe0...0xfc).contains(bytes[i])
            guard lead, i + 1 < bytes.count else { plain.append(bytes[i]); i += 1; continue }
            if (0xf0...0xf9).contains(bytes[i]) {
                flush()
                result += bytes[i] == 0xf0 && bytes[i + 1] == 0x4a ? "♥" : "〓"
            } else {
                plain.append(bytes[i]); plain.append(bytes[i + 1])
            }
            i += 2
        }
        flush()
        return result
    }
}

/// 立ち絵の体と、顔の差分を重ねる位置。
struct ExhibitBody {
    let character: Int, dress: Int
    let faces: Int, faceX: Int, faceY: Int
    let offsetX: Int, offsetY: Int

    /// `res/g/ch/00040070/00040071P000.gyu`
    private var folder: String { String(format: "res/g/ch/%04d%04d/%04d%04d", character, dress / 10 * 10, character, dress) }
    var bodyPath: String { folder + "P000.gyu" }
    var facePath: String { folder + "F.gyu" }
}

enum ExhibitError: LocalizedError {
    case broken(String)
    var errorDescription: String? {
        switch self { case .broken(let path): return "読めないデータです: \(path)" }
    }
}

/// 動く絵 (`.dlt`)。前の絵との差で入っているので、順に取り出す。
final class ExhibitAnimation: @unchecked Sendable {
    private let handle: OpaquePointer
    private let lock = NSLock()
    let width: Int, height: Int, frames: Int, delay: Double

    init?(_ data: Data) {
        guard let handle = data.withUnsafeBytes({ exh_dlt_open($0.bindMemory(to: UInt8.self).baseAddress, data.count) }) else { return nil }
        self.handle = handle
        width = Int(exh_dlt_width(handle)); height = Int(exh_dlt_height(handle)); frames = Int(exh_dlt_frames(handle))
        delay = Double(max(16, exh_dlt_delay_ms(handle))) / 1000
    }
    deinit { exh_dlt_close(handle) }

    func frame(_ n: Int) -> CGImage? {
        lock.lock(); defer { lock.unlock() }
        return ExhibitAssets.image(width: width, height: height) { exh_dlt_rgba(handle, Int32(n), $0) == 0 }
    }
}

/// ゲームのファイルを取り、展開して返す。端末に無いものは WebGameStore が ebook server から取る。
final class ExhibitAssets: @unchecked Sendable {
    private actor Running {
        private var tasks: [String: Task<Any, Error>] = [:]
        func value(_ key: String, _ load: @escaping @Sendable () async throws -> Any) async throws -> Any {
            if let task = tasks[key] { return try await task.value }
            let task = Task.detached { try await load() }
            tasks[key] = task
            defer { tasks[key] = nil }
            return try await task.value
        }
    }

    let store: WebGameStore
    private let running = Running()
    private let pictures = NSCache<NSString, CGImage>()
    private let sounds = NSCache<NSString, NSData>()
    private var pictureKeys: [UInt32] = []
    private var musicKeys: [UInt32] = []
    private var musicWords: Int32 = 0
    private var voiceIndex = Data()
    private(set) var bodies: [Int: ExhibitBody] = [:]
    private(set) var names: [Int: String] = [:]

    init(store: WebGameStore) {
        self.store = store
        pictures.totalCostLimit = 192 * 1024 * 1024
        sounds.totalCostLimit = 24 * 1024 * 1024
    }

    func data(_ path: String) async throws -> Data { try await store.reply(path: path, range: nil).body }

    func exists(_ path: String) -> Bool { store.index?.files[path] != nil || store.localFile(path) != nil }

    /// 画像の鍵・声の目次・立ち絵の定義。ゲームの始めに 1 回だけ読む。
    func prepare(marker: ExhibitGameMarker) async throws {
        guard let scenario = ExhibitGameMarker.key(marker.keys.scenario), let own = ExhibitGameMarker.key(marker.keys.def) else {
            throw ExhibitError.broken(ExhibitGameMarker.fileName)
        }
        async let definitions = data("rld/def.rld")
        async let characters = data("rld/defChara.rld")
        async let index = data("res/res2000.grp")
        var keys = [UInt32](repeating: 0, count: 20000), tunes = [UInt32](repeating: 0, count: 100)
        try await Self.withScenario(definitions, key: own, name: "def.rld") { file in
            let pictures = Int(exh_picture_keys(&file, &keys, Int32(keys.count))), music = Int(exh_music_keys(&file, &tunes, Int32(tunes.count), &musicWords))
            keys.removeLast(keys.count - pictures)
            tunes.removeLast(tunes.count - music)
        }
        pictureKeys = keys
        musicKeys = tunes
        try await Self.withScenario(characters, key: scenario, name: "defChara.rld") { file in
            for n in 0..<Int(file.n) {
                let command = ExhibitCommand(file.cmd[n]), a = command.arguments
                if command.op == 48, names[a[0]] == nil { names[a[0]] = a.text(3) }
                if command.op == 49, a.count > 22 {
                    bodies[a[0] * 10000 + a[1]] = ExhibitBody(character: a[0], dress: a[1], faces: max(1, a[20]), faceX: a[21], faceY: a[22],
                                                              offsetX: a[4], offsetY: a[5])
                }
            }
        }
        voiceIndex = try await index
    }

    private static func withScenario(_ data: Data, key: [UInt8], name: String, _ body: (inout exh_rld) -> Void) throws {
        var file = exh_rld()
        guard data.withUnsafeBytes({ exh_rld_open($0.bindMemory(to: UInt8.self).baseAddress, data.count, key, &file) }) == 0 else {
            throw ExhibitError.broken(name)
        }
        defer { exh_rld_close(&file) }
        body(&file)
    }

    func body(_ character: Int, _ dress: Int) -> ExhibitBody? { bodies[character * 10000 + dress] }

    // ---- 画像 ----

    #if DEBUG
    /// 配置の確認用: 絵の中身を出さず、大きさごとに色の違う無地の箱にする (起動引数 `-exhibit-blank`)
    static let blank = ProcessInfo.processInfo.arguments.contains("-exhibit-blank")

    private static func paintBox(_ pixels: UnsafeMutablePointer<UInt8>, _ width: Int, _ height: Int) {
        let shade = [90 + width * 7 % 120, 90 + height * 11 % 120, 90 + (width + height) * 5 % 120].map(UInt8.init)
        for y in 0..<height {
            for x in 0..<width {
                let edge = x < 4 || y < 4 || x >= width - 4 || y >= height - 4, p = pixels + (y * width + x) * 4
                for k in 0..<3 { p[k] = edge ? 255 : shade[k] }
                p[3] = 255
            }
        }
    }
    #endif

    /// RGBA の領域を用意して `fill` に描かせ、そのまま画像にする。
    /// `raw` は切り替えの形など、すでに仕上がっている画素。
    static func image(width: Int, height: Int, raw: Bool = false, _ fill: (UnsafeMutablePointer<UInt8>) -> Bool) -> CGImage? {
        guard width > 0, height > 0, width <= 16384, height <= 16384, let memory = malloc(width * height * 4) else { return nil }
        let pixels = memory.assumingMemoryBound(to: UInt8.self)
        guard fill(pixels) else { free(memory); return nil }
        if !raw { exh_premultiply(pixels, width * height) }
        #if DEBUG
        if blank, !raw { paintBox(pixels, width, height) }
        #endif
        let data = Data(bytesNoCopy: memory, count: width * height * 4, deallocator: .free)
        guard let provider = CGDataProvider(data: data as CFData) else { return nil }
        return CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: width * 4,
                       space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
                       provider: provider, decode: nil, shouldInterpolate: true, intent: .defaultIntent)
    }

    func picture(_ path: String) async throws -> CGImage {
        if let image = pictures.object(forKey: path as NSString) { return image }
        let result = try await running.value(path) { [self] in
            let file = try await data(path)
            let image = file.withUnsafeBytes { raw -> CGImage? in
                let bytes = raw.bindMemory(to: UInt8.self).baseAddress
                var info = exh_gyu_info()
                guard exh_gyu_info_read(bytes, file.count, &info) == 0 else { return nil }
                let name = ((path as NSString).lastPathComponent as NSString)
                let number = Int(name.integerValue)
                let key = pictureKeys.indices.contains(number) ? pictureKeys[number] : 0
                return Self.image(width: Int(info.w), height: Int(info.h)) { exh_gyu_rgba(bytes, file.count, key, $0) == 0 }
            }
            guard let image else { throw ExhibitError.broken(path) }
            pictures.setObject(image, forKey: path as NSString, cost: image.bytesPerRow * image.height)
            return image
        }
        return result as! CGImage
    }

    /// 横に並んだ顔から 1 つを切り出す。並び全体は大きいので、使う分だけ写して持つ。
    func face(_ body: ExhibitBody, _ n: Int) async throws -> CGImage? {
        guard n >= 0, n < body.faces else { return nil }
        let key = "\(body.facePath)#\(n)"
        if let image = pictures.object(forKey: key as NSString) { return image }
        let strip = try await picture(body.facePath)
        let part = try await running.value(key) { [self] in
            let width = strip.width / body.faces, height = strip.height, from = strip.bytesPerRow
            guard let source = strip.dataProvider?.data, let bytes = CFDataGetBytePtr(source) else { throw ExhibitError.broken(body.facePath) }
            let image = Self.image(width: width, height: height) { to in
                for y in 0..<height { memcpy(to + y * width * 4, bytes + y * from + n * width * 4, width * 4) }
                return true
            }
            guard let image else { throw ExhibitError.broken(body.facePath) }
            pictures.setObject(image, forKey: key as NSString, cost: image.bytesPerRow * height)
            return image
        }
        return (part as! CGImage)
    }

    /// 切り替えの形。検査用の無地の表示でも、形そのものは要る。
    func mask(_ path: String) async -> ExhibitMask? {
        #if DEBUG
        if Self.blank { return ExhibitMask(ramp: 320, 180) }
        #endif
        guard let image = try? await picture(path) else { return nil }
        return await Task.detached { ExhibitMask(image) }.value
    }

    /// 動画。サーバーでは `.wmv` の隣に、iPad で再生できる `.mp4` を置いてある。
    func movie(_ path: String) async throws -> URL {
        let path = (path as NSString).deletingPathExtension + ".mp4"
        if let url = store.localFile(path) { return url }
        _ = try await data(path)
        guard let url = store.localFile(path) else { throw ExhibitError.broken(path) }
        return url
    }

    // ---- おまけの一覧 ----

    struct Album: Equatable { let thumbnail: String, pages: [Page] }
    struct Page: Equatable { let number: Int, isMovie: Bool }
    struct Scene: Equatable { let number: Int, thumbnail: String, scenario: String }

    static func thumbnail(_ number: Int) -> String { String(format: "res/g/sy/tn/%04d.gyu", number) }

    /// CG の組。cgMode.rld の命令 132 に `番号 @ 種類,絵の番号,…` の形で並ぶ (種類 3 は動画)。
    func albums(marker: ExhibitGameMarker) async throws -> [Album] {
        guard let key = ExhibitGameMarker.key(marker.keys.scenario) else { return [] }
        var result: [Album] = []
        try Self.withScenario(try await data("rld/cgMode.rld"), key: key, name: "cgMode.rld") { file in
            for n in 0..<Int(file.n) where file.cmd[n].op == 132 && result.isEmpty {
                let text = ExhibitCommand(file.cmd[n]).texts.first ?? ""
                for group in text.components(separatedBy: "@").dropFirst() {
                    let f = group.components(separatedBy: "\t")
                    guard let index = Int(f[0]) else { continue }
                    let pages = stride(from: 1, to: f.count - 1, by: 5).compactMap { i in Int(f[i + 1]).map { Page(number: $0, isMovie: f[i] == "3") } }
                    if !pages.isEmpty { result.append(Album(thumbnail: Self.thumbnail(index), pages: pages)) }
                }
            }
        }
        return result
    }

    /// 回想の一覧 (`res/c/replay.rnf`)。`tn0003=0,33,0,164,絵,4.1,シナリオ`
    func scenes() async throws -> [Scene] {
        let text = String(decoding: try await data("res/c/replay.rnf"), as: UTF8.self)
        return text.components(separatedBy: .newlines).compactMap { line in
            guard line.hasPrefix("tn"), let equal = line.firstIndex(of: "=") else { return nil }
            let a = ExhibitArguments(line[line.index(after: equal)...].components(separatedBy: ","))
            guard a.count > 6, let number = Int(a.text(5).split(separator: ".").first ?? "") else { return nil }
            return Scene(number: number, thumbnail: a.text(4).replacingOccurrences(of: "\\", with: "/"), scenario: a.text(6))
        }
    }

    func animation(_ path: String) async throws -> ExhibitAnimation {
        guard let animation = ExhibitAnimation(try await data(path)) else { throw ExhibitError.broken(path) }
        return animation
    }

    // ---- 音 ----

    /// 音声書庫の目次にある声なら true。
    func hasVoice(_ id: Int) -> Bool { voicePlace(id) != nil }

    private func voicePlace(_ id: Int) -> exh_voice? {
        guard id > 0, id < Int(UInt32.max) else { return nil }
        var place = exh_voice()
        let found = voiceIndex.withUnsafeBytes { exh_voice_find($0.bindMemory(to: UInt8.self).baseAddress, voiceIndex.count, UInt32(id), &place) }
        return found == 0 ? place : nil
    }

    func voice(_ id: Int) async throws -> Data? {
        guard let place = voicePlace(id) else { return nil }
        let first = Int(place.offset), last = first + Int(place.size) - 1
        return try await sound("voice \(id)") { [self] in
            try await store.reply(path: String(format: "res/res%d.grp", 2000 + place.volume), range: "bytes=\(first)-\(last)").body
        }
    }

    static func musicPath(_ number: Int) -> String { String(format: "res/s/m/m%02d.ogg", number) }

    func music(_ number: Int) async throws -> Data {
        let path = Self.musicPath(number)
        return try await sound(path) { [self] in
            // 端末にあるファイルは読み取り専用で割り当てられているので、書き換える前に写す
            var file = Data([UInt8](try await data(path)))
            if musicKeys.indices.contains(number) {
                let size = file.count
                file.withUnsafeMutableBytes { exh_music_unlock($0.bindMemory(to: UInt8.self).baseAddress, size, musicKeys[number], musicWords) }
            }
            return file
        }
    }

    /// AVAudioPlayer が読める WAV にして返す。
    func sound(_ path: String) async throws -> Data { try await sound(path) { [self] in try await data(path) } }

    private func sound(_ key: String, _ load: @escaping @Sendable () async throws -> Data) async throws -> Data {
        if let data = sounds.object(forKey: key as NSString) { return data as Data }
        return try await running.value(key) { [self] in
            let file = try await load()
            guard file.starts(with: Array("OggS".utf8)) else {
                sounds.setObject(file as NSData, forKey: key as NSString, cost: file.count)
                return file
            }
            var wav: UnsafeMutablePointer<UInt8>?, size = 0
            guard file.withUnsafeBytes({ exh_ogg_to_wav($0.bindMemory(to: UInt8.self).baseAddress, file.count, &wav, &size) }) == 0, let wav else {
                throw ExhibitError.broken(key)
            }
            let data = Data(bytesNoCopy: wav, count: size, deallocator: .free)
            sounds.setObject(data as NSData, forKey: key as NSString, cost: size)
            return data
        } as! Data
    }

    func dropCaches() { pictures.removeAllObjects(); sounds.removeAllObjects() }
}
