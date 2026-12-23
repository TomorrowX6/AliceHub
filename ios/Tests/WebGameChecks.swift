import Foundation

private func file(_ data: Data) -> WebGameIndex.File { .init(size: Int64(data.count), sha256: WebGameStore.sha256(data)) }

private func expect(_ ok: Bool, _ message: String = "", line: Int = #line) {
    if !ok { fatalError("line \(line): \(message)") }
}

private func fails(_ work: () async throws -> Void) async -> Bool {
    do { try await work(); return false } catch { return true }
}

@main
struct WebGameChecks {
    static func main() async throws {
        let files = FileManager.default
        let server = URL(string: CommandLine.arguments[1])!
        let published = URL(fileURLWithPath: CommandLine.arguments[2])   // サーバーが配るフォルダ
        let root = files.temporaryDirectory.appendingPathComponent("web-game-\(UUID().uuidString)")
        defer { try? files.removeItem(at: root) }
        func publish(_ path: String, _ data: Data) throws {
            let url = published.appendingPathComponent(path)
            try files.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try data.write(to: url)
        }
        func put(_ path: String, _ data: Data) throws {
            let url = root.appendingPathComponent(path)
            try files.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try data.write(to: url)
        }
        func hits() async throws -> [String] {
            let (data, _) = try await URLSession.shared.data(from: server.appendingPathComponent("hits"))
            return String(decoding: data, as: UTF8.self).split(separator: "\n").map(String.init)
        }

        // パスと Range
        for good in ["a.json", "runtime/index.html", "work/export/media/a b.png"] { expect(WebGamePath.isSafe(good)) }
        for bad in ["", "/a", "a//b", "../a", "a/../b", "a/.hidden", ".alicehub-web-index.json", "a\\b", "c:a", "a/"] {
            expect(!WebGamePath.isSafe(bad), bad)
        }
        expect(WebGameStore.parseRange("bytes=0-9", size: 100) == .some(.some(0...9)))
        expect(WebGameStore.parseRange("bytes=90-", size: 100) == .some(.some(90...99)))
        expect(WebGameStore.parseRange("bytes=90-500", size: 100) == .some(.some(90...99)))
        expect(WebGameStore.parseRange("bytes=100-", size: 100) == .some(.none))
        expect(WebGameStore.parseRange("bytes=-5", size: 100) == .none)
        expect(WebGameStore.parseRange("bytes=1-2,4-5", size: 100) == .none)

        // 目印
        let html = Data("<html>".utf8)
        try put("runtime/index.html", html)
        try put(WebGameMarker.fileName, Data(#"{"title":"T","entry":"runtime/index.html","saveFiles":["a.txt","../b","c/d",".x"],"query":{"save":"native"}}"#.utf8))
        let marker = WebGameMarker.read(in: root)!
        expect(marker.saveFiles == ["a.txt"] && marker.query == ["save": "native"])
        try put(WebGameMarker.fileName, Data(#"{"entry":"runtime/none.html"}"#.utf8))
        expect(WebGameMarker.read(in: root) == nil)

        // ExHIBIT の目印。鍵は 1024 バイトちょうどの 16 進だけを通す
        let key = String(repeating: "0f", count: 1024)
        func exhibit(entry: String = "start", key: String) throws -> ExhibitGameMarker? {
            try put(ExhibitGameMarker.fileName, Data("{\"title\":\"E\",\"version\":1,\"width\":1280,\"height\":720,\"entry\":\"\(entry)\",\"keys\":{\"scenario\":\"\(key)\",\"def\":\"\(key)\"}}".utf8))
            return ExhibitGameMarker.read(in: root)
        }
        expect(try exhibit(key: key)?.entry == "start" && ExhibitGameMarker.key(key) == [UInt8](repeating: 15, count: 1024))
        expect(try exhibit(key: String(key.dropLast(2))) == nil)
        expect(try exhibit(entry: "../start", key: key) == nil)
        try FileManager.default.removeItem(at: root.appendingPathComponent(ExhibitGameMarker.fileName))
        expect(["res/a.gyu", "res/a.dlt", "res/a.grp", "res/a.wmv", "res/a.ogg"].allSatisfy(WebGamePath.isMedia) && !WebGamePath.isMedia("rld/start.rld"))
        // ツクールMV と Flash。絵と動画は遊ぶときに取り、データとスクリプトは先に入れる
        expect(["img/a.rpgmvp", "movies/a.webm", "data/a.swf"].allSatisfy(WebGamePath.isMedia))
        expect(!["data/Map001.json", "js/main.js", "a.wasm"].contains(where: WebGamePath.isMedia))
        expect(WebGamePath.contentType("movies/A.WEBM") == "video/webm")

        // Flash の設定。項目が無ければ WebView、壊れた設定は目印ごと無効
        func flash(_ json: String) -> WebGameMarker? {
            try? JSONDecoder().decode(WebGameMarker.self, from: Data(#"{"title":"T","entry":"index.html"\#(json)}"#.utf8))
        }
        expect(flash("") != nil && flash("")?.flash == nil)
        expect(flash(#","flash":{"swf":"boot.swf"}"#)?.flash?.hold == [])
        expect(flash(#","flash":{"swf":"boot.swf","hold":[5]}"#)?.flash?.hold == [5])
        expect(flash(#","flash":{"swf":"boot.swf","gallery":"gallery/events.json"}"#)?.flash?.gallery == "gallery/events.json")
        for bad in [#"{}"#, #"{"swf":"../boot.swf"}"#, #"{"swf":"boot.exe"}"#, #"{"swf":"boot.swf","hold":[0]}"#, #"{"swf":"boot.swf","hold":[70000]}"#, #"{"swf":"boot.swf","gallery":"../events.json"}"#] {
            expect(flash(#","flash":\#(bad)"#) == nil)
        }

        // 取得
        let small = Data((0..<5000).map { UInt8($0 % 251) }), wav = Data((0..<3_000_000).map { UInt8($0 % 253) })
        let wrong = Data("published".utf8), json = Data("{}".utf8)
        for (path, data) in [("m/s.png", small), ("m/l.wav", wav), ("m/wrong.png", wrong), ("m/secret.png", small), ("d.json", json)] { try publish(path, data) }
        var index = WebGameIndex(filesURL: URL(string: "http://127.0.0.1:1/files")!, files: [
            "runtime/index.html": file(html), "d.json": file(json), "m/s.png": file(small), "m/l.wav": file(wav),
            "m/wrong.png": .init(size: Int64(wrong.count), sha256: String(repeating: "0", count: 64)),
        ])
        try put("d.json", json)
        try index.write(in: root)
        // 入れたときのアドレス (ポート 1) ではなく、今のサーバーから取る
        var store = WebGameStore(root: root, server: server, authorize: { $0.setValue("Bearer t", forHTTPHeaderField: "Authorization") })

        let page = try await store.reply(path: "runtime/index.html", range: nil)
        expect(page.status == 200 && page.body == html && page.headers["Content-Type"]!.hasPrefix("text/html"))
        expect(try await hits().isEmpty)

        let current = store
        try await withThrowingTaskGroup(of: Data.self) { group in
            for _ in 0..<8 { group.addTask { try await current.reply(path: "m/s.png", range: nil).body } }
            for try await body in group { expect(body == small) }
        }
        _ = try await store.reply(path: "m/s.png", range: nil)
        expect(try await hits() == ["m/s.png"], "the same file was fetched more than once")
        expect(try Data(contentsOf: root.appendingPathComponent("m/s.png")) == small)

        for _ in 0..<2 {
            let part = try await store.reply(path: "m/l.wav", range: "bytes=1000000-1000999")
            expect(part.status == 206 && part.body == wav.subdata(in: 1_000_000..<1_001_000))
            expect(part.headers["Content-Range"] == "bytes 1000000-1000999/3000000" && part.headers["Content-Length"] == "1000")
        }
        expect(try await hits() == ["m/s.png", "m/l.wav 1000000-1000999"])
        expect(!files.fileExists(atPath: root.appendingPathComponent("m/l.wav").path))
        let past = try await store.reply(path: "m/l.wav", range: "bytes=3000000-")
        expect(past.status == 416 && past.headers["Content-Range"] == "bytes */3000000")
        let local = try await store.reply(path: "m/s.png", range: "bytes=10-19")
        expect(local.status == 206 && local.body == small.subdata(in: 10..<20))

        // 中身が違うファイルは残さない。一覧に無いファイルと隠しファイルは返さない
        expect(await fails { _ = try await current.reply(path: "m/wrong.png", range: nil) })
        expect(!files.fileExists(atPath: root.appendingPathComponent("m/wrong.png").path))
        for path in ["m/secret.png", WebGameIndex.fileName, "../x"] {
            expect(await fails { _ = try await current.reply(path: path, range: nil) }, path)
        }

        // 更新: 変わったものだけを取り、使わない音声の一部は消す
        let newHTML = Data("<html>2".utf8), newSmall = Data(small.reversed()), added = Data("[1]".utf8)
        for (path, data) in [("runtime/index.html", newHTML), ("m/s.png", newSmall), ("n.json", added)] { try publish(path, data) }
        let before = try await hits().count
        var newFiles = index.files
        newFiles["runtime/index.html"] = file(newHTML); newFiles["m/s.png"] = file(newSmall); newFiles["n.json"] = file(added)
        newFiles["m/l.wav"] = nil; newFiles["d.json"] = nil; newFiles["m/wrong.png"] = nil
        index = WebGameIndex(filesURL: server.appendingPathComponent("files"), files: newFiles)
        var changed = try await store.update(to: index)
        expect(changed == 6, "\(changed)")
        expect(Array(try await hits().dropFirst(before)) == ["n.json", "runtime/index.html"])
        store = WebGameStore(root: root, server: server, authorize: { $0.setValue("Bearer t", forHTTPHeaderField: "Authorization") })
        expect(try Data(contentsOf: root.appendingPathComponent("runtime/index.html")) == newHTML)
        expect(!files.fileExists(atPath: root.appendingPathComponent("d.json").path))
        expect(try files.contentsOfDirectory(atPath: root.appendingPathComponent(WebGameIndex.cacheFolder).path).isEmpty)
        expect(try await store.reply(path: "m/s.png", range: nil).body == newSmall)
        changed = try await store.update(to: index)
        expect(changed == 0)

        // 途中で失敗した更新は今のゲームを変えない
        var broken = index.files
        broken["runtime/index.html"] = file(html); broken["gone.json"] = .init(size: 3, sha256: String(repeating: "1", count: 64))
        let failing = store
        expect(await fails { _ = try await failing.update(to: WebGameIndex(filesURL: server.appendingPathComponent("files"), files: broken)) })
        expect(try Data(contentsOf: root.appendingPathComponent("runtime/index.html")) == newHTML)
        expect(WebGameIndex.read(in: root)!.files == index.files)

        // 全部入っているゲームは、更新のあとも全部入っている
        let final = Data("final".utf8)
        try publish("m/s.png", final)
        var full = index.files; full["m/s.png"] = file(final)
        _ = try await store.update(to: WebGameIndex(filesURL: server.appendingPathComponent("files"), files: full))
        expect(try Data(contentsOf: root.appendingPathComponent("m/s.png")) == final)
        print("Web game checks passed")
    }
}
