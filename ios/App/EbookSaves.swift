import Foundation

/// どのゲームのセーブを ebook server の PC と同期するかと、その実行。
/// ゲームはインストール先のフォルダ名 (= セーブのフォルダ名 = サーバーでのゲームの ID) で見分ける。
enum EbookSaves {
    static let enabledKey = "hub.ebookSaveSync"
    /// サーバーが同期を許可しているゲーム (ID → 棚)。一覧を取るたびに覚え直す
    private static let gamesKey = "hub.ebookSaveSyncGames"
    private static let resultsKey = "hub.ebookSaveSyncResults"

    static var isEnabled: Bool {
        UserDefaults.standard.object(forKey: enabledKey) as? Bool ?? true
    }

    private static var knownGames: [String: String]? {
        UserDefaults.standard.dictionary(forKey: gamesKey) as? [String: String]
    }

    static func remember(_ games: [EbookServer.Game]) {
        let allowed = games.filter { $0.saveSync == true }
        UserDefaults.standard.set(Dictionary(allowed.map { ($0.id, $0.shelf) }, uniquingKeysWith: { first, _ in first }), forKey: gamesKey)
    }

    /// サーバーでの棚と ID。端末のフォルダ名は濁点などが分解されていることがあり、そのまま送ると
    /// Windows では別の名前になるので、サーバーから受け取った ID のほうを返す。
    private static func entry(_ game: String) -> (id: String, shelf: String)? {
        guard let found = knownGames?.first(where: { $0.key == game }) else { return nil }
        return (found.key, found.value)
    }

    static func isActive(_ game: String) -> Bool {
        isEnabled && EbookServer.normalizedURL(EbookServer.savedURLString) != nil && entry(game) != nil
    }

    /// まだ一度も一覧を取っていなければ取る (この機能が入る前にインストールしたゲームのため)。
    static func prepare(timeout: TimeInterval) {
        guard isEnabled, knownGames == nil, let server = EbookServer.normalizedURL(EbookServer.savedURLString) else { return }
        let done = DispatchSemaphore(value: 0)
        let task = Task.detached {
            _ = try? await EbookServer.fetchGames(server: server, prepare: false)
            done.signal()
        }
        if done.wait(timeout: .now() + timeout) == .timedOut { task.cancel() }
    }

    private static func stateURL(shelf: String, game: String) -> URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("save_sync/ebook/\(shelf)/\(game).json")
    }

    static func conflicts(_ game: String) -> [EbookSaveSync.Conflict] {
        guard isActive(game), let entry = entry(game) else { return [] }
        return EbookSaveSync.loadState(stateURL(shelf: entry.shelf, game: entry.id)).conflicts
    }

    static func lastResult(_ game: String) -> String? {
        (UserDefaults.standard.dictionary(forKey: resultsKey) as? [String: String])?[game]
    }

    private static func record(_ text: String, for game: String) {
        var results = UserDefaults.standard.dictionary(forKey: resultsKey) as? [String: String] ?? [:]
        results[game] = Date().formatted(date: .numeric, time: .shortened) + " " + text
        UserDefaults.standard.set(results, forKey: resultsKey)
    }

    /// 同期の対象でなければ nil。SaveSyncFolder のキューから呼ぶ。
    @discardableResult
    static func sync(_ game: String, mode: EbookSaveSync.Mode, prefer: EbookSaveSync.Side? = nil,
                     timeout: TimeInterval = 30, isCancelled: () -> Bool = { false }) throws -> EbookSaveSync.Outcome? {
        guard isActive(game), let entry = entry(game),
              let server = EbookServer.normalizedURL(EbookServer.savedURLString) else { return nil }
        let manager = SaveManager(game: game) { _, _ in }
        let sync = EbookSaveSync(base: EbookServer.gameURL(server: server, shelf: entry.shelf, id: entry.id),
                                 local: manager.directory, state: stateURL(shelf: entry.shelf, game: entry.id), timeout: timeout,
                                 authorize: { EbookServer.applyCredentials(to: &$0) }) { try manager.backup() }
        do {
            let outcome = try sync.sync(mode: mode, prefer: prefer, isCancelled: isCancelled)
            record(summary(outcome), for: game)
            return outcome
        } catch {
            record("同期できませんでした: " + error.localizedDescription, for: game)
            throw error
        }
    }

    static func summary(_ outcome: EbookSaveSync.Outcome) -> String {
        var parts: [String] = []
        if outcome.pulled > 0 { parts.append("PC から \(outcome.pulled) ファイル") }
        if outcome.pushed > 0 { parts.append("PC へ \(outcome.pushed) ファイル") }
        if !outcome.conflicts.isEmpty { parts.append("両方で変わったもの \(outcome.conflicts.count) ファイル (未解決)") }
        if let blocked = outcome.blocked { parts.append(blocked) }
        else if outcome.skipped > 0 { parts.append("見送り \(outcome.skipped) ファイル") }
        return parts.isEmpty ? "同期済み (変更なし)" : "同期: " + parts.joined(separator: "、")
    }

    static func conflictMessage(_ conflicts: [EbookSaveSync.Conflict]) -> String {
        func newest(_ date: (EbookSaveSync.Conflict) -> Date) -> String {
            (conflicts.map(date).max() ?? Date()).formatted(date: .numeric, time: .shortened)
        }
        let names = conflicts.prefix(3).map(\.path).joined(separator: "、") + (conflicts.count > 3 ? " など" : "")
        return "前に同期したあと、PC とこの端末の両方でセーブが変わっています (\(conflicts.count) ファイル: \(names))。\n"
            + "この端末: \(newest(\.localModified))\nPC: \(newest(\.remoteModified))\n"
            + "選ばなかったほうも、上書きの前にバックアップします。"
    }
}
