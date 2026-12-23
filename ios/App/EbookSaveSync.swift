import CryptoKit
import Foundation

/// ebook server の PC にあるセーブと、この端末のセーブ 1 本分を双方向に同期する。
///
/// 前回そろえたときの SHA-256 を覚えておき、片方だけが変わったファイルをもう片方へ写す。
/// 両方が変わったファイルは触らずに `conflicts` で知らせ、どちらを使うかは呼び出し側が決める (`prefer`)。
/// 書き込みは「最後に見た SHA-256 のまま」のときだけサーバーが受け付ける。
/// 削除は伝えない。消した側に戻すこともしない (もう片方が変わったときだけ写す)。
final class EbookSaveSync {
    enum Mode { case twoWay, uploadOnly }
    enum Side { case local, remote }

    struct Conflict: Codable, Equatable {
        let path: String
        let localModified: Date
        let remoteModified: Date
    }

    struct Outcome {
        var pulled = 0
        var pushed = 0
        var skipped = 0
        var conflicts: [Conflict] = []
        /// PC でゲームが動いているなどで、PC へ書かなかった理由
        var blocked: String?
    }

    struct State: Codable {
        var location = ""
        /// 相対パス → 前回そろえたときの SHA-256
        var files: [String: String] = [:]
        var conflicts: [Conflict] = []
    }

    enum Failure: LocalizedError {
        case cancelled, unreachable(String), refused(Int, String)
        var errorDescription: String? {
            switch self {
            case .cancelled: return "同期を中断しました"
            case .unreachable(let reason): return "ebook server につながりませんでした (\(reason))"
            case .refused(let status, let message): return message.isEmpty ? "ebook server が断りました (HTTP \(status))" : message
            }
        }
    }

    private struct Listing: Decodable {
        struct Entry: Decodable {
            let path: String
            let size: Int
            let modified: Double
            let sha256: String
        }
        let location: String
        let running: Bool
        let only: [String]?
        let exclude: [String]
        let files: [Entry]
    }

    private struct LocalFile {
        let url: URL
        let data: Data
        let hash: String
        let modified: Date
    }

    private static let maxFileBytes = 64 * 1024 * 1024
    private static let temporarySuffixes = [".bak", ".tmp", ".log", ".comment", ".mod.absent"]

    private let base: URL
    private let local: URL
    private let stateURL: URL
    private let timeout: TimeInterval
    private let authorize: (inout URLRequest) -> Void
    private let backup: () throws -> Void
    private let session: URLSession
    private let files = FileManager.default

    /// - base: `<server>/api/games/<shelf>/<game>`
    /// - backup: この端末のファイルを初めて上書きする前に 1 回だけ呼ぶ
    init(base: URL, local: URL, state: URL, timeout: TimeInterval = 30,
         authorize: @escaping (inout URLRequest) -> Void = { _ in }, backup: @escaping () throws -> Void) {
        self.base = base
        self.local = local
        stateURL = state
        self.timeout = timeout
        self.authorize = authorize
        self.backup = backup
        let config = URLSessionConfiguration.ephemeral
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.urlCache = nil
        config.httpMaximumConnectionsPerHost = 4
        session = URLSession(configuration: config)
    }

    deinit { session.invalidateAndCancel() }

    static func loadState(_ url: URL) -> State {
        (try? Data(contentsOf: url)).flatMap { try? JSONDecoder().decode(State.self, from: $0) } ?? State()
    }

    private static func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    // ---- 同期 ----

    /// prefer を渡すと、両方が変わったファイルもその側の内容でそろえる。
    func sync(mode: Mode, prefer: Side? = nil, isCancelled: () -> Bool = { false }) throws -> Outcome {
        let listing = try JSONDecoder().decode(Listing.self, from: try send("GET", ["saves.json"], isCancelled: isCancelled))
        var outcome = Outcome()
        var state = Self.loadState(stateURL)
        if state.location != listing.location { state = State(location: listing.location) }

        let mine = try scan(listing, skipped: &outcome.skipped)
        var theirs: [String: Listing.Entry] = [:]
        for entry in listing.files where Self.isSafe(entry.path) && entry.size <= Self.maxFileBytes {
            theirs[Self.key(entry.path)] = entry
        }
        // 片方がまるごと空なら、消したのではなく入れ直しや初回なので、覚えている版は使わない
        if mine.isEmpty || theirs.isEmpty { state.files = [:] }

        var pulls: [Listing.Entry] = []
        var pushes: [(path: String, file: LocalFile, expected: String?)] = []
        for path in Set(mine.keys).union(theirs.keys).sorted() {
            let known = state.files[path]
            switch (mine[path], theirs[path]) {
            case let (file?, entry?):
                if file.hash == entry.sha256 { state.files[path] = file.hash; continue }
                let localChanged = file.hash != known, remoteChanged = entry.sha256 != known
                if localChanged && remoteChanged && prefer == nil {
                    outcome.conflicts.append(Conflict(path: path, localModified: file.modified,
                                                      remoteModified: Date(timeIntervalSince1970: entry.modified)))
                } else if localChanged && (!remoteChanged || prefer == .local) {
                    pushes.append((entry.path, file, entry.sha256))
                } else {
                    pulls.append(entry)
                }
            case let (file?, nil):
                if file.hash != known { pushes.append((path, file, nil)) }
            case let (nil, entry?):
                if entry.sha256 != known { pulls.append(entry) }
            case (nil, nil):
                break
            }
        }

        defer {
            state.conflicts = outcome.conflicts
            try? save(state)
        }
        if mode == .twoWay && !pulls.isEmpty {
            try pull(pulls, mine: mine, state: &state, outcome: &outcome, isCancelled: isCancelled)
        }
        if listing.running && !pushes.isEmpty {
            outcome.blocked = "PC でこのゲームが動いているので、PC のセーブは書き換えませんでした。"
            outcome.skipped += pushes.count
        } else {
            try push(pushes, state: &state, outcome: &outcome, isCancelled: isCancelled)
        }
        return outcome
    }

    /// 全部ダウンロードできてから置き換える (途中で切れても、古いものと新しいものを混ぜない)。
    private func pull(_ entries: [Listing.Entry], mine: [String: LocalFile], state: inout State,
                      outcome: inout Outcome, isCancelled: () -> Bool) throws {
        let lock = NSLock()
        var downloaded: [String: Data] = [:]
        var failure: Error?
        withoutActuallyEscaping(isCancelled) { isCancelled in
            DispatchQueue.concurrentPerform(iterations: entries.count) { index in
                lock.lock()
                let stop = failure != nil
                lock.unlock()
                if stop { return }
                let entry = entries[index]
                let result = Result { try send("GET", ["saves"] + entry.path.components(separatedBy: "/"), isCancelled: isCancelled) }
                lock.lock()
                defer { lock.unlock() }
                switch result {
                case .success(let data): downloaded[entry.path] = data
                case .failure(let error): failure = failure ?? error
                }
            }
        }
        if let failure { throw failure }
        if isCancelled() { throw Failure.cancelled }

        // 一覧を取ったあとに PC 側が変わったものは次の同期にまわす
        let ready = entries.filter { downloaded[$0.path].map(Self.digest) == $0.sha256 }
        outcome.skipped += entries.count - ready.count
        if ready.contains(where: { mine[Self.key($0.path)] != nil }) { try backup() }
        for entry in ready {
            guard let data = downloaded[entry.path] else { continue }
            let path = Self.key(entry.path)
            let target = try destination(path, existing: mine[path]?.url)
            let current = try? Data(contentsOf: target)
            guard current.map(Self.digest) == mine[path]?.hash else { outcome.skipped += 1; continue }
            try files.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
            try data.write(to: target, options: .atomic)
            try? files.setAttributes([.modificationDate: Date(timeIntervalSince1970: entry.modified)], ofItemAtPath: target.path)
            state.files[path] = entry.sha256
            outcome.pulled += 1
        }
    }

    private func push(_ items: [(path: String, file: LocalFile, expected: String?)], state: inout State,
                      outcome: inout Outcome, isCancelled: () -> Bool) throws {
        for (index, item) in items.enumerated() {
            if isCancelled() { throw Failure.cancelled }
            var headers = ["X-Content-SHA256": item.file.hash,
                           "X-Save-Modified": String(item.file.modified.timeIntervalSince1970)]
            if let expected = item.expected { headers["If-Match"] = "\"\(expected)\"" } else { headers["If-None-Match"] = "*" }
            do {
                _ = try send("PUT", ["saves"] + item.path.components(separatedBy: "/"), body: item.file.data, headers: headers, isCancelled: isCancelled)
                state.files[Self.key(item.path)] = item.file.hash
                outcome.pushed += 1
            } catch Failure.refused(412, _) {
                // 一覧を取ったあとに PC 側が変わった
                outcome.conflicts.append(Conflict(path: Self.key(item.path), localModified: item.file.modified, remoteModified: Date()))
            } catch Failure.refused(409, let message) {
                outcome.blocked = message
                outcome.skipped += items.count - index
                return
            } catch Failure.refused(let status, _) where status == 400 || status == 413 {
                outcome.skipped += 1
            }
        }
    }

    // ---- この端末のファイル ----

    private static func key(_ path: String) -> String { path.precomposedStringWithCanonicalMapping }

    private static func isSafe(_ path: String) -> Bool {
        let parts = path.components(separatedBy: "/")
        return parts.count <= 8 && parts.allSatisfy { !$0.isEmpty && !$0.hasPrefix(".") && !$0.contains("\\") && !$0.contains("\0") }
    }

    private func scan(_ listing: Listing, skipped: inout Int) throws -> [String: LocalFile] {
        guard files.fileExists(atPath: local.path) else { return [:] }
        let only = listing.only.map { Set($0.map(Self.key)) }
        let exclude = listing.exclude.map { $0.lowercased() }
        var result: [String: LocalFile] = [:]
        let keys: Set<URLResourceKey> = [.isDirectoryKey, .isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey, .contentModificationDateKey]
        func visit(_ folder: URL, _ prefix: String) throws {
            for url in try files.contentsOfDirectory(at: folder, includingPropertiesForKeys: Array(keys)) {
                let path = prefix + Self.key(url.lastPathComponent), lower = path.lowercased()
                guard Self.isSafe(path) else { continue }
                let values = try url.resourceValues(forKeys: keys)
                if values.isSymbolicLink == true { continue }
                if values.isDirectory == true {
                    if !exclude.contains(lower + "/") { try visit(url, path + "/") }
                    continue
                }
                guard values.isRegularFile == true, only?.contains(path) ?? true, !exclude.contains(lower),
                      !Self.temporarySuffixes.contains(where: lower.hasSuffix) else { continue }
                guard (values.fileSize ?? 0) <= Self.maxFileBytes, let data = try? Data(contentsOf: url) else { skipped += 1; continue }
                result[path] = LocalFile(url: url, data: data, hash: Self.digest(data), modified: values.contentModificationDate ?? Date())
            }
        }
        try visit(local, "")
        return result
    }

    private func destination(_ path: String, existing: URL?) throws -> URL {
        if let existing { return existing }
        var url = local
        for part in path.components(separatedBy: "/") {
            url.appendPathComponent(part)
            guard (try? files.destinationOfSymbolicLink(atPath: url.path)) == nil else { throw CocoaError(.fileWriteInvalidFileName) }
        }
        return url
    }

    private func save(_ state: State) throws {
        try files.createDirectory(at: stateURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        try JSONEncoder().encode(state).write(to: stateURL, options: .atomic)
    }

    // ---- 通信 (同期の専用キューから呼ぶので、終わるまで待つ) ----

    private final class Reply: @unchecked Sendable {
        var data: Data?
        var response: URLResponse?
        var error: Error?
    }

    private func send(_ method: String, _ path: [String], body: Data? = nil, headers: [String: String] = [:],
                      isCancelled: () -> Bool) throws -> Data {
        if isCancelled() { throw Failure.cancelled }
        var request = URLRequest(url: path.reduce(base) { $0.appendingPathComponent($1) }, timeoutInterval: timeout)
        request.httpMethod = method
        request.httpBody = body
        request.setValue("AliceHub", forHTTPHeaderField: "User-Agent")
        for (name, value) in headers { request.setValue(value, forHTTPHeaderField: name) }
        authorize(&request)
        let reply = Reply(), done = DispatchSemaphore(value: 0)
        let task = session.dataTask(with: request) { data, response, error in
            reply.data = data; reply.response = response; reply.error = error
            done.signal()
        }
        task.resume()
        while done.wait(timeout: .now() + 0.1) == .timedOut {
            if isCancelled() { task.cancel(); done.wait(); throw Failure.cancelled }
        }
        guard let http = reply.response as? HTTPURLResponse, reply.error == nil else {
            throw Failure.unreachable(reply.error?.localizedDescription ?? "no response")
        }
        guard http.statusCode == 200 else {
            let json = reply.data.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
            throw Failure.refused(http.statusCode, json?["error"] as? String ?? "")
        }
        return reply.data ?? Data()
    }
}
