import CryptoKit
import Foundation

/// WebView (Flash なら FlashPlayer) で動かすゲーム。ルートの `alicehub-web.json` が目印。
///
/// ゲーム本体 (JavaScript のランタイム) もデータと一緒に配られるので、ランタイムを直しても AliceHub は作り直さなくてよい。
struct WebGameMarker: Decodable {
    static let fileName = "alicehub-web.json"

    let title: String?
    /// 最初に開くページ (ゲームのフォルダからの相対パス)
    let entry: String
    /// ゲームが読み書きしてよいセーブのファイル名
    let saveFiles: [String]
    /// 起動するページに付けるパラメーター
    let query: [String: String]
    /// Flash のゲームなら、WebView ではなく FlashPlayer で開く。entry は、この項目を知らない古い AliceHub のための案内のページ
    let flash: Flash?

    struct Flash: Decodable {
        /// 最初に開く SWF
        let swf: String
        /// 最初の SWF のルートがこのコマにいる間は、押しても何も起きないようにする
        let hold: [Int]
        /// 初期状態で見られるイベントギャラリーの一覧
        let gallery: String?

        private enum CodingKeys: String, CodingKey { case swf, hold, gallery }

        init(from decoder: Decoder) throws {
            let values = try decoder.container(keyedBy: CodingKeys.self)
            swf = try values.decode(String.self, forKey: .swf)
            hold = try values.decodeIfPresent([Int].self, forKey: .hold) ?? []
            gallery = try values.decodeIfPresent(String.self, forKey: .gallery)
            guard WebGamePath.isSafe(swf), swf.lowercased().hasSuffix(".swf"), hold.count <= 8, hold.allSatisfy({ (1...65535).contains($0) }) else {
                throw DecodingError.dataCorruptedError(forKey: .swf, in: values, debugDescription: "bad flash settings")
            }
            if let gallery, !WebGamePath.isSafe(gallery) || !gallery.lowercased().hasSuffix(".json") {
                throw DecodingError.dataCorruptedError(forKey: .gallery, in: values, debugDescription: "bad gallery path")
            }
        }
    }

    private enum CodingKeys: String, CodingKey { case title, entry, saveFiles, query, flash }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        title = try values.decodeIfPresent(String.self, forKey: .title)
        entry = try values.decode(String.self, forKey: .entry)
        saveFiles = (try values.decodeIfPresent([String].self, forKey: .saveFiles) ?? []).filter {
            WebGamePath.isSafe($0) && !$0.contains("/")
        }
        query = try values.decodeIfPresent([String: String].self, forKey: .query) ?? [:]
        flash = try values.decodeIfPresent(Flash.self, forKey: .flash)
    }

    /// 目印が正しく、最初のページもあるときだけ返す。
    static func read(in root: URL) -> WebGameMarker? {
        let file = root.appendingPathComponent(fileName)
        guard let size = try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize, size <= 64 * 1024,
              let data = try? Data(contentsOf: file),
              let marker = try? JSONDecoder().decode(Self.self, from: data),
              WebGamePath.isSafe(marker.entry), marker.entry.lowercased().hasSuffix(".html"),
              FileManager.default.fileExists(atPath: root.appendingPathComponent(marker.entry).path) else { return nil }
        return marker
    }
}

/// ExHIBIT エンジンのゲーム。ルートの `alicehub-exhibit.json` が目印 (PC の package_exhibit.py が作る)。
struct ExhibitGameMarker: Decodable {
    static let fileName = "alicehub-exhibit.json"

    struct Keys: Decodable {
        /// シナリオの鍵 (16 進)
        let scenario: String
        /// 定義 (def.rld) だけの鍵
        let def: String
    }

    let title: String?
    let version: Int
    let width: Int
    let height: Int
    /// 最初に実行するシナリオ
    let entry: String
    let keys: Keys

    static func read(in root: URL) -> ExhibitGameMarker? {
        let file = root.appendingPathComponent(fileName)
        guard let size = try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize, size <= 64 * 1024,
              let data = try? Data(contentsOf: file),
              let marker = try? JSONDecoder().decode(Self.self, from: data),
              marker.version == 1, (320...4096).contains(marker.width), (200...4096).contains(marker.height),
              WebGamePath.isSafe(marker.entry), key(marker.keys.scenario) != nil, key(marker.keys.def) != nil else { return nil }
        return marker
    }

    static func key(_ hex: String) -> [UInt8]? {
        let digits = hex.utf8.compactMap { Character(UnicodeScalar($0)).hexDigitValue }
        guard digits.count == 2048, digits.count == hex.utf8.count else { return nil }
        return stride(from: 0, to: 2048, by: 2).map { UInt8(digits[$0] << 4 | digits[$0 + 1]) }
    }
}

enum WebGamePath {
    /// `..` や隠しファイル (AliceHub が置く索引など) を含まない相対パスだけを通す。
    static func isSafe(_ path: String) -> Bool {
        !path.isEmpty && !path.contains("\\") && !path.contains(":") &&
            !path.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) &&
            path.split(separator: "/", omittingEmptySubsequences: false).allSatisfy { !$0.isEmpty && !$0.hasPrefix(".") }
    }

    /// 遊ぶときに取ればよいファイル (画像・音・フォント・モデル)。
    static func isMedia(_ path: String) -> Bool {
        ["png", "jpg", "jpeg", "webp", "wav", "m4a", "mp3", "ogg", "mp4", "ttf", "otf", "woff", "woff2", "moc3",
         "gyu", "dlt", "grp", "wmv", "webm", "rpgmvp", "rpgmvm", "rpgmvo", "swf"]
            .contains((path as NSString).pathExtension.lowercased())
    }

    static func contentType(_ path: String) -> String {
        switch (path as NSString).pathExtension.lowercased() {
        case "html": return "text/html; charset=utf-8"
        case "js", "mjs": return "text/javascript; charset=utf-8"
        case "json": return "application/json; charset=utf-8"
        case "css": return "text/css; charset=utf-8"
        case "txt": return "text/plain; charset=utf-8"
        case "png": return "image/png"
        case "jpg", "jpeg": return "image/jpeg"
        case "webp": return "image/webp"
        case "wav": return "audio/wav"
        case "m4a": return "audio/mp4"
        case "mp3": return "audio/mpeg"
        case "ogg": return "audio/ogg"
        case "mp4": return "video/mp4"
        case "webm": return "video/webm"
        case "swf": return "application/x-shockwave-flash"
        case "ttf": return "font/ttf"
        case "otf": return "font/otf"
        case "woff": return "font/woff"
        case "woff2": return "font/woff2"
        case "wasm": return "application/wasm"
        default: return "application/octet-stream"
        }
    }
}

/// ebook server から入れたゲームの全ファイルの一覧。まだ端末に無いファイルを取るときと、更新を調べるときに使う。
struct WebGameIndex: Codable {
    struct File: Codable, Equatable {
        let size: Int64
        let sha256: String
    }

    static let fileName = ".alicehub-web-index.json"
    static let cacheFolder = ".alicehub-web-cache"

    /// `<サーバー>/api/games/<棚>/<ゲーム>/files`
    let filesURL: URL
    let files: [String: File]

    static func read(in root: URL) -> WebGameIndex? {
        guard let data = try? Data(contentsOf: root.appendingPathComponent(fileName)) else { return nil }
        return try? JSONDecoder().decode(Self.self, from: data)
    }

    func write(in root: URL) throws {
        try JSONEncoder().encode(self).write(to: root.appendingPathComponent(Self.fileName), options: .atomic)
    }
}

enum WebGameError: LocalizedError {
    case notFound(String)
    case http(Int)
    case badData(String)

    var errorDescription: String? {
        switch self {
        case .notFound(let path): return "not found: \(path)"
        case .http(let status): return "HTTP \(status)"
        case .badData(let path): return "size or SHA-256 mismatch: \(path)"
        }
    }
}

/// ゲームのファイルを読む。端末に無いファイルは ebook server から取り、確かめてからゲームのフォルダに残す。
final class WebGameStore {
    struct Reply {
        let status: Int
        let headers: [String: String]
        let body: Data
    }

    /// これ以下のファイルは、一部だけ頼まれても全体を取る。
    static let wholeFileBytes: Int64 = 1024 * 1024

    private actor Transfers {
        private var running: [String: Task<Data, Error>] = [:]
        /// 同じものを同時に何度も取らない。
        func data(_ key: String, _ load: @escaping @Sendable () async throws -> Data) async throws -> Data {
            if let task = running[key] { return try await task.value }
            let task = Task { try await load() }
            running[key] = task
            defer { running[key] = nil }
            return try await task.value
        }
    }

    let root: URL
    let index: WebGameIndex?
    private let filesURL: URL?
    private let authorize: (inout URLRequest) -> Void
    private let session: URLSession
    private let transfers = Transfers()

    /// `server` は今の設定にある ebook server。入れたときとアドレスが変わっていても、そちらから取る。
    init(root: URL, server: URL? = nil, session: URLSession? = nil, authorize: @escaping (inout URLRequest) -> Void = { _ in }) {
        self.root = root.standardizedFileURL
        index = WebGameIndex.read(in: root)
        filesURL = index.map { Self.rebase($0.filesURL, to: server) }
        self.authorize = authorize
        if let session { self.session = session } else {
            let config = URLSessionConfiguration.ephemeral
            config.timeoutIntervalForRequest = 30
            config.httpMaximumConnectionsPerHost = 6
            config.requestCachePolicy = .reloadIgnoringLocalCacheData
            config.urlCache = nil
            self.session = URLSession(configuration: config)
        }
    }

    static func rebase(_ url: URL, to server: URL?) -> URL {
        guard let server, var parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let target = URLComponents(url: server, resolvingAgainstBaseURL: false) else { return url }
        (parts.scheme, parts.host, parts.port) = (target.scheme, target.host, target.port)
        return parts.url ?? url
    }

    /// 端末にある完全なファイル。
    func localFile(_ path: String) -> URL? {
        guard WebGamePath.isSafe(path) else { return nil }
        let url = root.appendingPathComponent(path)
        guard let values = try? url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey]),
              values.isRegularFile == true, values.isSymbolicLink != true, let size = values.fileSize else { return nil }
        if let expected = index?.files[path], expected.size != Int64(size) { return nil }
        return url
    }

    func reply(path: String, range header: String?) async throws -> Reply {
        guard WebGamePath.isSafe(path) else { throw WebGameError.notFound(path) }
        var headers = ["Content-Type": WebGamePath.contentType(path), "Accept-Ranges": "bytes", "Cache-Control": "no-cache"]
        func finish(_ status: Int, _ body: Data) -> Reply {
            headers["Content-Length"] = String(body.count)
            return Reply(status: status, headers: headers, body: body)
        }
        let local = localFile(path)
        let size: Int64
        if let local {
            size = Int64((try local.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0)
        } else if let file = index?.files[path] {
            size = file.size
        } else { throw WebGameError.notFound(path) }

        guard let header, let requested = Self.parseRange(header, size: size) else {
            if let local { return finish(200, try Data(contentsOf: local, options: .mappedIfSafe)) }
            return finish(200, try await fetchWhole(path))
        }
        guard let range = requested else {
            headers["Content-Range"] = "bytes */\(size)"
            return finish(416, Data())
        }
        headers["Content-Range"] = "bytes \(range.lowerBound)-\(range.upperBound)/\(size)"
        if let local {
            let handle = try FileHandle(forReadingFrom: local)
            defer { try? handle.close() }
            try handle.seek(toOffset: UInt64(range.lowerBound))
            let data = try handle.read(upToCount: Int(range.count)) ?? Data()
            guard data.count == range.count else { throw WebGameError.badData(path) }
            return finish(206, data)
        }
        if size <= Self.wholeFileBytes {
            let whole = try await fetchWhole(path)
            return finish(206, whole.subdata(in: Int(range.lowerBound)..<Int(range.upperBound) + 1))
        }
        return finish(206, try await fetchRange(path, range))
    }

    /// `bytes=a-b` を 1 つだけ読む。読めない書き方なら nil (全体を返す)、範囲外なら `.some(nil)` (416)。
    static func parseRange(_ header: String, size: Int64) -> ClosedRange<Int64>?? {
        guard header.hasPrefix("bytes=") else { return nil }
        let parts = header.dropFirst(6).split(separator: "-", maxSplits: 1, omittingEmptySubsequences: false)
        guard parts.count == 2, let start = Int64(parts[0]), start >= 0 else { return nil }
        guard parts[1].isEmpty || Int64(parts[1]) != nil else { return nil }
        let end = min(Int64(parts[1]) ?? size - 1, size - 1)
        guard start < size, end >= start else { return .some(nil) }
        return .some(start...end)
    }

    // ---- 取得 ----

    private func fetchWhole(_ path: String) async throws -> Data {
        guard let file = index?.files[path] else { throw WebGameError.notFound(path) }
        return try await transfers.data(path) { [self] in
            let data = try await download(path, range: nil, size: file.size)
            guard Self.sha256(data) == file.sha256.lowercased() else { throw WebGameError.badData(path) }
            // 残せなくても (容量不足など) 今回の分は渡す
            store(data, at: root.appendingPathComponent(path))
            return data
        }
    }

    /// 長い音声は鳴らすところだけ取る。ランタイムは毎回同じ区切りで頼むので、区切りごとに残す。
    private func fetchRange(_ path: String, _ range: ClosedRange<Int64>) async throws -> Data {
        guard let file = index?.files[path] else { throw WebGameError.notFound(path) }
        let name = "\(file.sha256.lowercased())-\(range.lowerBound)-\(range.upperBound)"
        let cached = root.appendingPathComponent(WebGameIndex.cacheFolder).appendingPathComponent(name)
        if let data = try? Data(contentsOf: cached), data.count == range.count { return data }
        return try await transfers.data(name) { [self] in
            let data = try await download(path, range: range, size: file.size)
            store(data, at: cached)
            return data
        }
    }

    private func store(_ data: Data, at url: URL) {
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: url, options: .atomic)
    }

    private func download(_ path: String, range: ClosedRange<Int64>?, size: Int64) async throws -> Data {
        guard var url = filesURL else { throw WebGameError.notFound(path) }
        for component in path.split(separator: "/") { url.appendPathComponent(String(component)) }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        request.setValue("AliceHub", forHTTPHeaderField: "User-Agent")
        request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        if let range { request.setValue("bytes=\(range.lowerBound)-\(range.upperBound)", forHTTPHeaderField: "Range") }
        authorize(&request)
        var attempt = 0
        while true {
            do {
                let (data, response) = try await session.data(for: request)
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                guard status == (range == nil ? 200 : 206) else { throw WebGameError.http(status) }
                if let range {
                    let returned = (response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Range") ?? ""
                    // 全体の大きさが違えば、サーバーのファイルが入れ替わっている
                    guard returned == "bytes \(range.lowerBound)-\(range.upperBound)/\(size)" else { throw WebGameError.badData(path) }
                }
                guard data.count == (range.map { Int($0.count) } ?? Int(size)) else { throw WebGameError.badData(path) }
                return data
            } catch {
                attempt += 1
                if case WebGameError.http(let status) = error, status < 500 { throw error }
                if case WebGameError.badData = error { throw error }
                if attempt >= 3 || Task.isCancelled { throw error }
                try await Task.sleep(nanoseconds: UInt64(attempt) * 500_000_000)
            }
        }
    }

    static func sha256(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    // ---- 更新 ----

    /// サーバーの一覧と比べ、変わったファイルだけを入れ替える。変わったファイルの数を返す。
    /// 画像や音は消すだけにして、次に使うときに取る。全部入れてあったゲームは、画像や音もその場で取る。
    @discardableResult
    func update(to new: WebGameIndex, progress: @escaping (Int, Int) -> Void = { _, _ in }) async throws -> Int {
        let files = FileManager.default
        let old = index?.files ?? [:]
        let complete = !old.isEmpty && old.keys.allSatisfy { localFile($0) != nil }
        let changed = new.files.filter { path, file in old[path] != file || (localFile(path) == nil && !WebGamePath.isMedia(path)) }
        let removed = old.keys.filter { new.files[$0] == nil }
        guard changed.keys.allSatisfy(WebGamePath.isSafe) else { throw WebGameError.badData("manifest") }
        let staging = root.appendingPathComponent(".alicehub-web-update", isDirectory: true)
        try? files.removeItem(at: staging)
        defer { try? files.removeItem(at: staging) }
        let source = WebGameStore(root: staging, index: new, filesURL: new.filesURL, authorize: authorize, session: session)
        let wanted = changed.keys.filter { complete || !WebGamePath.isMedia($0) }.sorted()
        // 全部そろえてから入れ替える。途中で失敗しても今のゲームはそのまま遊べる
        for (count, path) in wanted.enumerated() {
            progress(count, wanted.count)
            try Task.checkCancellation()
            _ = try await source.fetchWhole(path)
            guard source.localFile(path) != nil else { throw CocoaError(.fileWriteUnknown) }
        }
        for path in Array(changed.keys) + removed where WebGamePath.isSafe(path) {
            let target = root.appendingPathComponent(path)
            if files.fileExists(atPath: target.path) { try files.removeItem(at: target) }
            guard let ready = source.localFile(path) else { continue }
            try files.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
            try files.moveItem(at: ready, to: target)
        }
        try new.write(in: root)
        let cache = root.appendingPathComponent(WebGameIndex.cacheFolder)
        let alive = Set(new.files.values.map { $0.sha256.lowercased() })
        for name in (try? files.contentsOfDirectory(atPath: cache.path)) ?? [] where !alive.contains(String(name.prefix(64))) {
            try? files.removeItem(at: cache.appendingPathComponent(name))
        }
        return changed.count + removed.count
    }

    private init(root: URL, index: WebGameIndex, filesURL: URL, authorize: @escaping (inout URLRequest) -> Void, session: URLSession) {
        self.root = root; self.index = index; self.filesURL = filesURL; self.authorize = authorize; self.session = session
    }
}
