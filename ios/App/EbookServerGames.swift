import Foundation
import Security
import SwiftUI

/// ebook server (自宅 PC の ebookserver) の gameLibraries からゲームを取り込む。
/// サーバーは AliceHub のオンラインインストールと同じ形 (`manifest.json` と `files/<path>`) で配るので、
/// ダウンロードは OnlineGameInstaller をそのまま使う (分割ダウンロード・再開・SHA-256 照合)。
enum EbookServer {
    static let storageKey = "hub.ebookServerURL"

    static var savedURLString: String { UserDefaults.standard.string(forKey: storageKey) ?? "" }

    // ---- 認証 (Keychain に保存) ----
    // ebook server のパスワードでログインして得たトークン (Authorization: Bearer) と、
    // Cloudflare Access のサービストークン (CF-Access-Client-Id / CF-Access-Client-Secret)。

    enum Secret: String {
        case token = "ebookServer.token"
        case cfClientID = "ebookServer.cfAccessClientId"
        case cfClientSecret = "ebookServer.cfAccessClientSecret"
    }

    static func secret(_ key: Secret) -> String {
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                    kSecAttrService as String: "io.github.alicehub.ebookserver",
                                    kSecAttrAccount as String: key.rawValue,
                                    kSecReturnData as String: true,
                                    kSecMatchLimit as String: kSecMatchLimitOne]
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data else { return "" }
        return String(data: data, encoding: .utf8) ?? ""
    }

    static func setSecret(_ key: Secret, _ value: String) {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                   kSecAttrService as String: "io.github.alicehub.ebookserver",
                                   kSecAttrAccount as String: key.rawValue]
        SecItemDelete(base as CFDictionary)
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        var add = base
        add[kSecValueData as String] = Data(trimmed.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
        SecItemAdd(add as CFDictionary, nil)
    }

    /// 保存した ebook server と同じ場所 (スキーム・ホスト・ポート) へのリクエストに認証ヘッダーを付ける。
    static func applyCredentials(to request: inout URLRequest) {
        guard let url = request.url, let server = normalizedURL(savedURLString),
              url.scheme?.lowercased() == server.scheme?.lowercased(),
              url.host?.lowercased() == server.host?.lowercased(),
              (url.port ?? defaultPort(url)) == (server.port ?? defaultPort(server)) else { return }
        let token = secret(.token)
        if !token.isEmpty { request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization") }
        let id = secret(.cfClientID), clientSecret = secret(.cfClientSecret)
        if !id.isEmpty && !clientSecret.isEmpty {
            request.setValue(id, forHTTPHeaderField: "CF-Access-Client-Id")
            request.setValue(clientSecret, forHTTPHeaderField: "CF-Access-Client-Secret")
        }
    }

    private static func defaultPort(_ url: URL) -> Int { url.scheme?.lowercased() == "https" ? 443 : 80 }

    /// パスワードでログインしてトークンを保存する。パスワードが要らないサーバーなら何もしない。
    static func login(server: URL, password: String) async throws {
        var request = URLRequest(url: server.appendingPathComponent("api/auth/login"), cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("AliceHub", forHTTPHeaderField: "User-Agent")
        applyCredentials(to: &request)
        request.setValue(nil, forHTTPHeaderField: "Authorization")
        request.httpBody = try JSONSerialization.data(withJSONObject: ["password": password])
        let (data, response) = try await URLSession(configuration: .ephemeral).data(for: request)
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        guard http.statusCode == 200 else {
            if http.statusCode == 401 || http.statusCode == 403, json == nil {
                throw ModError.message("Cloudflare Access に拒否されました。Client ID / Secret を確認してください。")
            }
            throw ModError.message((json?["error"] as? String) ?? "ログインできませんでした (HTTP \(http.statusCode))")
        }
        if let token = json?["token"] as? String { setSecret(.token, token) }
    }

    /// 入力されたアドレスを `http://host:port` の形にする (スキームが無ければ http)。
    static func normalizedURL(_ raw: String) -> URL? {
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if !text.contains("://") { text = "http://" + text }
        while text.hasSuffix("/") { text.removeLast() }
        guard let url = URL(string: text), let scheme = url.scheme?.lowercased(),
              ["http", "https"].contains(scheme), url.host != nil else { return nil }
        return url
    }

    struct Game: Decodable, Identifiable, Hashable {
        struct Hashing: Decodable, Hashable {
            let done: Int64
            let total: Int64
            let running: Bool
            let error: String?
        }
        let shelf: String
        let id: String
        let title: String
        let files: Int
        let size: Int64
        let ain: [String]
        let hashed: Bool
        let hashing: Hashing?
        /// WebView で動かすゲームなら `web`、ExHIBIT なら `exhibit` (古いサーバーでは nil)
        let kind: String?
        /// 一覧だけを入れて、画像や音は使うときに取るゲーム (WebGameStore)
        var isWeb: Bool { kind == "web" || kind == "exhibit" }
        /// サーバーの PC にあるセーブデータ (無ければ nil、古いサーバーでも nil)
        let saves: Saves?
        /// PC とセーブを双方向に同期できるか (古いサーバーでは nil)
        let saveSync: Bool?
        struct Saves: Decodable, Hashable {
            let folder: String
            let files: Int
            let size: Int64
            let updated: Int64
        }

        var key: String { shelf + "/" + id }

        func baseURL(server: URL) -> URL { EbookServer.gameURL(server: server, shelf: shelf, id: id) }

        /// 同じゲームが AliceHub のカタログにあれば、その項目 (アートワーク・既存のインストールとまとめるため)。
        var catalogMatch: OnlineGame? {
            let names = ain.map { ($0 as NSString).deletingPathExtension.lowercased() }
            for name in names {
                if let game = OnlineGame.all.first(where: { $0.id == name || $0.directory.lowercased() == name }) {
                    return game
                }
            }
            return nil
        }

        /// ダウンロードに使う OnlineGame。カタログに無いゲームは ebook server 用の ID を作る。
        var onlineGame: OnlineGame {
            if let match = catalogMatch { return match }
            let safe = (shelf + "-" + id).unicodeScalars.map { scalar -> String in
                CharacterSet.alphanumerics.contains(scalar) && scalar.isASCII ? String(scalar) : String(format: "%x", scalar.value)
            }.joined()
            return OnlineGame(id: "ebook-" + safe.prefix(80), title: title, directory: id)
        }
    }

    static func gameURL(server: URL, shelf: String, id: String) -> URL {
        server.appendingPathComponent("api", isDirectory: true)
            .appendingPathComponent("games", isDirectory: true)
            .appendingPathComponent(shelf, isDirectory: true)
            .appendingPathComponent(id, isDirectory: true)
    }

    private struct Listing: Decodable { let games: [Game] }

    // ---- ストリーミング ----
    // 大きいファイル (afa / fnl / apeg など) は実際の大きさの空の (スパース) ファイルと
    // `.<名前>.alicehub-stream` だけを置き、エンジン (libsys4 stream.c) が読むときに
    // 必要なブロックだけを HTTP Range で取って埋める。取ったブロックは端末に残る。

    /// これ以上の大きさのファイルをストリーミングにする。
    static let streamMinBytes: Int64 = 8 * 1024 * 1024
    static let streamBlockBytes = 256 * 1024

    static func createStreamPlaceholder(_ entry: OnlineGameManifest.Entry, url: URL, in root: URL) throws {
        guard let output = try ArchiveExtractor.outputPath(entry.path, size: 0, root: root) else {
            throw ArchiveError.invalidPath
        }
        let files = FileManager.default
        try files.createDirectory(at: output.deletingLastPathComponent(), withIntermediateDirectories: true)
        if files.fileExists(atPath: output.path) { try files.removeItem(at: output) }
        guard files.createFile(atPath: output.path, contents: nil) else { throw CocoaError(.fileWriteUnknown) }
        let handle = try FileHandle(forWritingTo: output)
        try handle.truncate(atOffset: UInt64(entry.size))  // スパース: 容量は使わない
        try handle.close()
        let name = output.lastPathComponent
        let sidecar = output.deletingLastPathComponent().appendingPathComponent("." + name + ".alicehub-stream")
        var text = "url=\(url.absoluteString)\nsize=\(entry.size)\nsha256=\(entry.sha256.lowercased())\n"
        // 小さめのブロックで音声 1 本などの取得を軽くする (先読みは複数ブロックをまとめて取る)
        text += "block=\(streamBlockBytes)\n"
        // フォントは文字ごとに飛び飛びで読まれるので、空いた時間に全部取っておく
        if ["fnl", "ttf", "otf"].contains(output.pathExtension.lowercased()) { text += "background=1\n" }
        try Data(text.utf8).write(to: sidecar, options: .atomic)
    }

    /// エンジンが呼ぶ取得関数を登録する (アプリ起動時に 1 回)。
    static func installStreamFetcher() {
        sys4_stream_set_fetcher { url, offset, length, buffer in
            guard let url, let buffer, let target = URL(string: String(cString: url)) else { return 1 }
            return EbookServer.fetchRange(target, offset: offset, length: length, into: buffer) ? 0 : 1
        }
    }

    private static let streamSession: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 30
        config.httpMaximumConnectionsPerHost = 6
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.urlCache = nil
        return URLSession(configuration: config)
    }()

    /// 同期で Range 取得する (エンジンのスレッドから呼ばれる)。
    static func fetchRange(_ url: URL, offset: UInt64, length: UInt64, into buffer: UnsafeMutableRawPointer) -> Bool {
        guard length > 0 else { return true }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        request.setValue("AliceHub", forHTTPHeaderField: "User-Agent")
        applyCredentials(to: &request)
        request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        request.setValue("bytes=\(offset)-\(offset + length - 1)", forHTTPHeaderField: "Range")
        let done = DispatchSemaphore(value: 0)
        var ok = false
        let task = streamSession.dataTask(with: request) { data, response, error in
            defer { done.signal() }
            guard error == nil, let data, let http = response as? HTTPURLResponse else { return }
            if http.statusCode == 206, data.count == Int(length) {
                let range = http.value(forHTTPHeaderField: "Content-Range") ?? ""
                guard range.hasPrefix("bytes \(offset)-") else { return }
            } else if !(http.statusCode == 200 && offset == 0 && data.count == Int(length)) {
                return
            }
            data.copyBytes(to: buffer.assumingMemoryBound(to: UInt8.self), count: Int(length))
            ok = true
        }
        task.resume()
        if done.wait(timeout: .now() + 60) == .timedOut { task.cancel(); return false }
        return ok
    }

    struct HashProgress: Decodable {
        let status: String
        let done: Int64
        let total: Int64
        let error: String?
    }

    /// PC のセーブデータ (saves.zip) を取ってきて Documents/Saves/<saveDirectoryName> に取り込む。
    /// 今あるセーブは SaveManager が先に自動でバックアップする。取り込んだファイル数を返す。
    static func importSaves(base: URL, saveDirectoryName: String, saveFolder: String) async throws -> Int {
        var request = URLRequest(url: base.appendingPathComponent("saves.zip"), cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 60)
        request.setValue("AliceHub", forHTTPHeaderField: "User-Agent")
        applyCredentials(to: &request)
        let (data, response) = try await URLSession(configuration: .ephemeral).data(for: request)
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        if http.statusCode == 404 { throw ModError.message("サーバーの PC にこのゲームのセーブデータがありません") }
        try check(http, data: data)
        let zip = FileManager.default.temporaryDirectory.appendingPathComponent("pc-saves-\(UUID().uuidString).zip")
        try data.write(to: zip)
        defer { try? FileManager.default.removeItem(at: zip) }
        return try await withCheckedThrowingContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                do {
                    let manager = SaveManager(game: saveDirectoryName, saveFolder: saveFolder) { _, _ in }
                    try manager.importURLs([zip])
                    continuation.resume(returning: try manager.list().count)
                } catch { continuation.resume(throwing: error) }
            }
        }
    }

    static func fetchGames(server: URL, prepare: Bool = true) async throws -> [Game] {
        var components = URLComponents(url: server.appendingPathComponent("api/games"), resolvingAgainstBaseURL: false)!
        if prepare { components.queryItems = [URLQueryItem(name: "prepare", value: "1")] }
        let (data, response) = try await AliceHubCDN.fetchData(from: components.url!, timeoutInterval: 30, maxAttempts: 2, acceptJSON: true)
        try check(response, data: data)
        let games = try JSONDecoder().decode(Listing.self, from: data).games
        EbookSaves.remember(games)
        return games
    }

    /// マニフェストを取る。サーバーが SHA-256 を計算中 (202) の間は進み具合を知らせながら待つ。
    static func fetchManifest(base: URL, progress: @escaping @MainActor (HashProgress) -> Void) async throws -> OnlineGameManifest {
        let url = base.appendingPathComponent("manifest.json")
        while true {
            try Task.checkCancellation()
            let (data, response) = try await AliceHubCDN.fetchData(from: url, timeoutInterval: 60, maxAttempts: 3, acceptJSON: true)
            if response.statusCode == 202 {
                let state = try JSONDecoder().decode(HashProgress.self, from: data)
                if let error = state.error { throw ModError.message("サーバーでのハッシュ計算に失敗しました: " + error) }
                await progress(state)
                try await Task.sleep(nanoseconds: 1_000_000_000)
                continue
            }
            try check(response, data: data)
            return try OnlineGameManifest.parse(data)
        }
    }

    private static func check(_ response: HTTPURLResponse, data: Data) throws {
        guard response.statusCode == 200 else {
            if response.statusCode == 401 || response.statusCode == 403 {
                let fromServer = (try? JSONSerialization.jsonObject(with: data)) != nil
                throw ModError.message(fromServer
                    ? "ebook server のログインが必要です。「認証」にパスワードを入れてログインしてください。"
                    : "Cloudflare Access に拒否されました。「認証」の Client ID / Secret を確認してください。")
            }
            let message = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["error"] as? String
            throw ModError.message("ebook server から読み込めませんでした (HTTP \(response.statusCode))" + (message.map { ": " + $0 } ?? ""))
        }
    }
}

struct EbookServerGamesView: View {
    @ObservedObject var library: GameLibrary
    @ObservedObject var download: OnlineGameDownloadModel
    @AppStorage(EbookServer.storageKey) private var serverText = ""
    @State private var games: [EbookServer.Game] = []
    @State private var loading = false
    @State private var failure: String?
    @State private var preparing: String?
    @State private var preparingProgress: EbookServer.HashProgress?
    @State private var confirmGame: EbookServer.Game?
    @State private var confirmSaves: EbookServer.Game?
    @State private var saveMessage: String?
    @State private var importingSaves: String?
    @State private var updating: String?
    @State private var syncing: String?
    @State private var conflictGame: EbookServer.Game?
    @AppStorage(EbookSaves.enabledKey) private var saveSync = true
    @AppStorage("hub.ebookServerStream") private var streamMode = true
    @State private var task: Task<Void, Never>?
    @State private var password = ""
    @State private var cfClientID = EbookServer.secret(.cfClientID)
    @State private var cfClientSecret = EbookServer.secret(.cfClientSecret)
    @State private var hasToken = !EbookServer.secret(.token).isEmpty
    @State private var authMessage: String?
    @State private var showAuth = !EbookServer.secret(.token).isEmpty || !EbookServer.secret(.cfClientID).isEmpty

    private var server: URL? { EbookServer.normalizedURL(serverText) }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                VStack(alignment: .leading, spacing: 10) {
                    Label("サーバーのアドレス", systemImage: "server.rack").font(.headline)
                    TextField("例: 192.168.1.20:8000", text: $serverText)
                        .textFieldStyle(.roundedBorder)
                        .textInputAutocapitalization(.never)
                        .disableAutocorrection(true)
                        .keyboardType(.URL)
                        .submitLabel(.go)
                        .onSubmit { reload() }
                    Text("ebook server の local_config.json の gameLibraries に書いたフォルダのゲームが表示されます。")
                        .font(.footnote).foregroundColor(HubTheme.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    Button { reload() } label: {
                        Label("一覧を読み込む", systemImage: "arrow.clockwise")
                    }.disabled(server == nil || loading)
                }.modifier(HubCard())

                authCard

                VStack(alignment: .leading, spacing: 8) {
                    Toggle("セーブを PC と自動で同期", isOn: $saveSync)
                    Text("ゲームを始めるときに PC の新しいセーブを受け取り、閉じたときや裏に回したときに PC へ送ります。上書きする前に、PC とこの端末の両方でバックアップを残します。音量や画面の設定は同期しません。")
                        .font(.footnote).foregroundColor(HubTheme.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }.modifier(HubCard())

                if download.running {
                    EbookServerDownloadCard(progress: download.progress) { download.cancel() }
                } else if let error = download.failure, download.activeID != nil {
                    Text(error).font(.footnote).foregroundColor(HubTheme.warning)
                        .fixedSize(horizontal: false, vertical: true).modifier(HubCard())
                } else if download.succeeded {
                    Label("インストールしました", systemImage: "checkmark.circle.fill")
                        .foregroundColor(.green).modifier(HubCard())
                }

                if let importingSaves {
                    HStack { ProgressView(); Text("\(importingSaves) の PC のセーブを取り込み中…") }
                        .frame(maxWidth: .infinity).modifier(HubCard())
                } else if let saveMessage {
                    Text(saveMessage).font(.footnote).foregroundColor(HubTheme.text)
                        .fixedSize(horizontal: false, vertical: true).modifier(HubCard())
                }

                if let syncing {
                    HStack { ProgressView(); Text("\(syncing) のセーブを同期中…") }
                        .frame(maxWidth: .infinity).modifier(HubCard())
                }

                if let updating {
                    HStack { ProgressView(); Text("\(updating) を更新中…") }
                        .frame(maxWidth: .infinity).modifier(HubCard())
                }

                if loading {
                    HStack { ProgressView(); Text("読み込み中…") }.frame(maxWidth: .infinity).modifier(HubCard())
                }
                if let failure {
                    Text(failure).font(.footnote).foregroundColor(HubTheme.warning)
                        .fixedSize(horizontal: false, vertical: true).modifier(HubCard())
                }
                if let preparing {
                    VStack(alignment: .leading, spacing: 8) {
                        Label("サーバーでファイルを確認中 (SHA-256)", systemImage: "hourglass").font(.headline)
                        Text(preparing).font(.subheadline)
                        if let p = preparingProgress, p.total > 0 {
                            ProgressView(value: Double(p.done), total: Double(p.total))
                            Text("\(ModCatalog.formatSize(p.done)) / \(ModCatalog.formatSize(p.total))")
                                .font(.footnote.monospacedDigit()).foregroundColor(HubTheme.secondary)
                        } else {
                            ProgressView()
                        }
                        Button("やめる", role: .destructive) { task?.cancel() }
                    }.modifier(HubCard())
                }
                if !games.isEmpty {
                    VStack(spacing: 0) {
                        ForEach(games) { game in
                            row(game)
                            if game.id != games.last?.id { Divider() }
                        }
                    }.modifier(HubCard())
                }
            }.padding(20).frame(maxWidth: 700).frame(maxWidth: .infinity)
        }
        .background(HubTheme.background.ignoresSafeArea())
        .navigationTitle("ebook server").navigationBarTitleDisplayMode(.inline)
        .task { if games.isEmpty && server != nil { reload() } }
        .onDisappear { task?.cancel() }
        .confirmationDialog("ゲームを取り込みますか？", isPresented: Binding(get: { confirmGame != nil }, set: { if !$0 { confirmGame = nil } }),
                            titleVisibility: .visible, presenting: confirmGame) { game in
            Button("ストリーミング (必要な分だけ取得)") { streamMode = true; install(game, stream: true); confirmGame = nil }
            Button("全部ダウンロード (\(ModCatalog.formatSize(game.size)))") { streamMode = false; install(game, stream: false); confirmGame = nil }
            Button("キャンセル", role: .cancel) { confirmGame = nil }
        } message: { game in
            Text("\(game.title)\n" + (game.saves.map { "サーバーの PC のセーブ (\($0.files) ファイル) もいっしょに取り込みます。\n" } ?? "") + (game.isWeb ? "ストリーミングではゲームのプログラムだけを先に入れ、画像・音声などは" : "ストリーミングでは小さいファイルだけを先に入れ、CG・音声・ムービーなどは") + "プレイ中に必要な部分だけ ebook server から取得します (取得した分は端末に残ります)。")
        }
        .alert("どちらのセーブを使いますか？", isPresented: Binding(get: { conflictGame != nil }, set: { if !$0 { conflictGame = nil } }),
               presenting: conflictGame) { game in
            Button("この端末のセーブを使う") { syncSaves(game, prefer: .local) }
            Button("PC のセーブを使う") { syncSaves(game, prefer: .remote) }
            Button("あとで決める", role: .cancel) {}
        } message: { game in
            Text(EbookSaves.conflictMessage(EbookSaves.conflicts(game.id)))
        }
        .confirmationDialog("PC のセーブを取り込みますか？", isPresented: Binding(get: { confirmSaves != nil }, set: { if !$0 { confirmSaves = nil } }),
                            titleVisibility: .visible, presenting: confirmSaves) { game in
            Button("取り込む (同じ名前のセーブは上書き)") { importSaves(game); confirmSaves = nil }
            Button("キャンセル", role: .cancel) { confirmSaves = nil }
        } message: { game in
            Text("\(game.title)\n" + (game.saves.map { savesText($0) } ?? "") + "\n今のセーブは取り込む前に自動でバックアップします (セーブ管理の「恢复备份」で戻せます)。")
        }
    }

    private func syncSaves(_ game: EbookServer.Game, prefer: EbookSaveSync.Side? = nil) {
        guard syncing == nil else { return }
        syncing = game.title; saveMessage = nil
        SaveSyncFolder.enqueue {
            let result = Result { try EbookSaves.sync(game.id, mode: .twoWay, prefer: prefer) }
            DispatchQueue.main.async {
                syncing = nil
                switch result {
                case .success(let outcome?):
                    saveMessage = "\(game.title): " + EbookSaves.summary(outcome)
                    if !outcome.conflicts.isEmpty { conflictGame = game }
                case .success(nil): saveMessage = "このゲームのセーブは同期の対象ではありません。"
                case .failure(let error): saveMessage = "同期できませんでした: " + error.localizedDescription
                }
            }
        }
    }

    private func savesText(_ saves: EbookServer.Game.Saves) -> String {
        let date = Date(timeIntervalSince1970: TimeInterval(saves.updated))
        return "PC のセーブ: \(saves.files) ファイル · \(date.formatted(date: .numeric, time: .shortened)) 更新"
    }

    private func saveDirectory(for gameURL: URL) -> (name: String, folder: String) {
        (library.saveDirectoryName(forGameAt: gameURL), SaveManager.resolveSaveFolder(in: gameURL))
    }

    private func importSaves(_ game: EbookServer.Game, onlyIfEmpty: Bool = false) {
        guard let server, game.saves != nil else { return }
        let gameURL = library.gamesDirectory.appendingPathComponent(game.id, isDirectory: true)
        let target = saveDirectory(for: gameURL)
        if onlyIfEmpty {
            let existing = library.savesDirectory(named: target.name)
            let contents = (try? FileManager.default.contentsOfDirectory(atPath: existing.path)) ?? []
            if contents.contains(where: { !$0.hasPrefix(".") }) {
                saveMessage = "この端末にもう \(game.title) のセーブがあるので、PC のセーブは取り込みませんでした (一覧のセーブのボタンから取り込めます)。"
                return
            }
        }
        importingSaves = game.title; saveMessage = nil
        Task { @MainActor in
            defer { importingSaves = nil }
            do {
                let count = try await EbookServer.importSaves(base: game.baseURL(server: server),
                                                              saveDirectoryName: target.name, saveFolder: target.folder)
                saveMessage = "\(game.title) に PC のセーブを取り込みました (\(count) ファイル)。"
            } catch {
                saveMessage = "PC のセーブを取り込めませんでした: " + error.localizedDescription
            }
        }
    }

    private var authCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            Button { withAnimation { showAuth.toggle() } } label: {
                HStack {
                    Label("認証 (Cloudflare 経由など)", systemImage: "lock").font(.headline)
                    Spacer()
                    Image(systemName: showAuth ? "chevron.up" : "chevron.down").foregroundColor(HubTheme.secondary)
                }
            }.buttonStyle(.plain)
            if showAuth {
                Text("Cloudflare Access").font(.subheadline.weight(.semibold))
                TextField("CF-Access-Client-Id", text: $cfClientID)
                    .textFieldStyle(.roundedBorder).textInputAutocapitalization(.never).disableAutocorrection(true)
                SecureField("CF-Access-Client-Secret", text: $cfClientSecret)
                    .textFieldStyle(.roundedBorder)
                Text("ebook server のパスワード").font(.subheadline.weight(.semibold)).padding(.top, 4)
                SecureField(hasToken ? "ログイン済み (トークン保存済み)" : "パスワード", text: $password)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { saveAuth() }
                Text("パスワードは保存せず、ログインで受け取ったトークンだけを Keychain に保存します。Client ID / Secret も Keychain に保存します。")
                    .font(.footnote).foregroundColor(HubTheme.secondary).fixedSize(horizontal: false, vertical: true)
                HStack {
                    Button { saveAuth() } label: { Label("保存してログイン", systemImage: "key") }
                        .disabled(server == nil)
                    Spacer()
                    if hasToken {
                        Button("ログアウト", role: .destructive) {
                            EbookServer.setSecret(.token, ""); hasToken = false; authMessage = "トークンを削除しました"
                        }
                    }
                }
                if let authMessage {
                    Text(authMessage).font(.footnote).foregroundColor(HubTheme.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }.modifier(HubCard())
    }

    private func saveAuth() {
        guard let server else { authMessage = "アドレスが正しくありません"; return }
        serverText = server.absoluteString
        EbookServer.setSecret(.cfClientID, cfClientID)
        EbookServer.setSecret(.cfClientSecret, cfClientSecret)
        let entered = password
        authMessage = "保存しました"
        guard !entered.isEmpty else { reload(); return }
        authMessage = "ログイン中…"
        Task { @MainActor in
            do {
                try await EbookServer.login(server: server, password: entered)
                password = ""
                hasToken = !EbookServer.secret(.token).isEmpty
                authMessage = hasToken ? "ログインしました" : "このサーバーはパスワード不要です"
                reload()
            } catch {
                authMessage = error.localizedDescription
            }
        }
    }

    private func installed(_ game: EbookServer.Game) -> Bool {
        FileManager.default.fileExists(atPath: library.gamesDirectory.appendingPathComponent(game.id).path)
    }

    @ViewBuilder private func row(_ game: EbookServer.Game) -> some View {
        let isInstalled = installed(game)
        let match = game.catalogMatch
        HStack(spacing: 14) {
            GameArtwork(catalogID: match?.artwork, size: 52)
            VStack(alignment: .leading, spacing: 4) {
                Text(game.title).font(.body.weight(.semibold)).foregroundColor(HubTheme.text)
                    .fixedSize(horizontal: false, vertical: true)
                Text("\(ModCatalog.formatSize(game.size)) · \(game.files) ファイル" + (game.hashed ? "" : " · 確認待ち"))
                    .font(.footnote).foregroundColor(HubTheme.secondary)
                if let saves = game.saves {
                    Text(savesText(saves)).font(.footnote).foregroundColor(HubTheme.secondary)
                }
                if isInstalled, saveSync, game.saveSync == true, let result = EbookSaves.lastResult(game.id) {
                    Text(result).font(.footnote).foregroundColor(HubTheme.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 8)
            if isInstalled {
                if game.isWeb {
                    Button { updateWeb(game) } label: {
                        Image(systemName: "arrow.triangle.2.circlepath").font(.title3)
                    }
                    .disabled(updating != nil || importingSaves != nil || download.running || library.launching)
                    .accessibilityLabel("ゲームを更新")
                }
                if saveSync && game.saveSync == true {
                    Button { syncSaves(game) } label: {
                        Image(systemName: "arrow.left.arrow.right.circle").font(.title3)
                    }
                    .disabled(syncing != nil || importingSaves != nil || download.running || library.launching)
                    .accessibilityLabel("セーブを今すぐ同期")
                }
                if game.saves != nil {
                    Button { confirmSaves = game } label: {
                        Image(systemName: "square.and.arrow.down.on.square").font(.title3)
                    }
                    .disabled(syncing != nil || importingSaves != nil || download.running)
                    .accessibilityLabel("PC のセーブを取り込む")
                }
                HubBadge(title: "已安装", success: true)
            } else {
                Button { confirmGame = game } label: {
                    Image(systemName: "arrow.down.circle.fill").font(.title2)
                }
                .disabled(download.running || preparing != nil || library.importing || library.launching)
                .accessibilityLabel("取り込む")
            }
        }.padding(.vertical, 8)
    }

    private func reload() {
        guard let server else { failure = "アドレスが正しくありません"; return }
        serverText = server.absoluteString
        task?.cancel()
        loading = true; failure = nil
        task = Task { @MainActor in
            defer { loading = false }
            do { games = try await EbookServer.fetchGames(server: server) }
            catch { if !Task.isCancelled { failure = error.localizedDescription } }
        }
    }

    /// サーバーのゲームが新しくなっていれば、変わったファイルだけを入れ替える。
    private func updateWeb(_ game: EbookServer.Game) {
        guard let server, updating == nil else { return }
        let base = game.baseURL(server: server)
        let root = library.gamesDirectory.appendingPathComponent(game.id, isDirectory: true)
        updating = game.title; saveMessage = nil; failure = nil
        Task { @MainActor in
            defer { updating = nil }
            do {
                let manifest = try await EbookServer.fetchManifest(base: base) { _ in }
                let store = WebGameStore(root: root, server: server, authorize: { EbookServer.applyCredentials(to: &$0) })
                let count = try await store.update(to: WebGameIndex(manifest: manifest, baseURL: base))
                saveMessage = count == 0 ? "\(game.title) は最新です。" : "\(game.title) を更新しました (\(count) ファイル)。"
                library.refreshAsync()
            } catch {
                failure = "更新できませんでした: " + error.localizedDescription
            }
        }
    }

    private func install(_ game: EbookServer.Game, stream: Bool) {
        guard let server else { return }
        task?.cancel()
        let base = game.baseURL(server: server)
        preparing = game.title; preparingProgress = nil; failure = nil
        task = Task { @MainActor in
            defer { preparing = nil; preparingProgress = nil }
            do {
                let manifest = try await EbookServer.fetchManifest(base: base) { preparingProgress = $0 }
                try Task.checkCancellation()
                download.start(game.onlineGame, manifest: manifest, library: library, baseURL: base,
                               streamMinBytes: stream ? EbookServer.streamMinBytes : nil) { _ in
                    // PC のセーブがあれば続けて取り込む (この端末にセーブがまだ無いときだけ)
                    importSaves(game, onlyIfEmpty: true)
                }
            } catch {
                if !Task.isCancelled && !(error is CancellationError) { failure = error.localizedDescription }
            }
        }
    }
}

private struct EbookServerDownloadCard: View {
    @ObservedObject var progress: OnlineGameDownloadProgress
    let onCancel: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label("ダウンロード中", systemImage: "arrow.down.circle").font(.headline)
            ProgressView(value: Double(progress.completed), total: Double(max(1, progress.total)))
            Text("\(ModCatalog.formatSize(progress.completed)) / \(ModCatalog.formatSize(progress.total))")
                .font(.subheadline.monospacedDigit())
            Text(progress.progressText).font(.footnote).foregroundColor(HubTheme.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Button("ダウンロードをやめる", role: .destructive, action: onCancel)
        }.modifier(HubCard())
    }
}
