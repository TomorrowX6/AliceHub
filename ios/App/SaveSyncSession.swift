import UIKit

/// Syncs the running game's saves with the sync folder at launch, when the app
/// moves to the background and when the game ends. Only launch may pull.
/// Failures are logged and never block play.
enum SaveSyncSession {
    @MainActor private static var game: String?
    @MainActor private static var observers: [NSObjectProtocol] = []
    @MainActor private static var backgroundTask: BackgroundTask?

    private final class Cancellation: @unchecked Sendable {
        private let lock = NSLock()
        private var cancelled = false

        var isCancelled: Bool {
            lock.lock()
            defer { lock.unlock() }
            return cancelled
        }

        func cancel() {
            lock.lock()
            cancelled = true
            lock.unlock()
        }
    }

    private final class BackgroundTask: @unchecked Sendable {
        private let lock = NSLock()
        private var id = UIBackgroundTaskIdentifier.invalid
        let cancellation = Cancellation()

        @MainActor
        init() {
            let cancellation = self.cancellation
            let taskID = UIApplication.shared.beginBackgroundTask { [weak self] in
                cancellation.cancel()
                if Thread.isMainThread {
                    MainActor.assumeIsolated { self?.end() }
                } else {
                    DispatchQueue.main.async {
                        MainActor.assumeIsolated { self?.end() }
                    }
                }
            }
            lock.lock()
            id = taskID
            lock.unlock()
        }

        @MainActor
        func cancel() {
            cancellation.cancel()
            end()
        }

        @MainActor
        func end() {
            lock.lock()
            let current = id
            id = .invalid
            lock.unlock()
            guard current != .invalid else { return }
            UIApplication.shared.endBackgroundTask(current)
        }
    }

    static func begin(game: String, ready: @escaping () -> Void) {
        SaveSyncFolder.enqueue {
            // サーバーが落ちていても、長く待たせずに始める
            let deadline = Date().addingTimeInterval(25)
            EbookSaves.prepare(timeout: 5)
            let conflicts = ebook(game, "launch", mode: .twoWay, timeout: 5, isCancelled: { Date() > deadline })?.conflicts ?? []
            run(game, "launch", mode: .twoWay)
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    resolve(conflicts, of: game) {
                        MainActor.assumeIsolated { observe(game) }
                        ready()
                    }
                }
            }
        }
    }

    /// PC とこの端末の両方でセーブが変わっていたら、始める前にどちらを使うか選んでもらう。
    @MainActor
    private static func resolve(_ conflicts: [EbookSaveSync.Conflict], of game: String, then: @escaping () -> Void) {
        let window = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            .flatMap(\.windows).first(where: \.isKeyWindow)
        guard !conflicts.isEmpty, var top = window?.rootViewController else { then(); return }
        while let next = top.presentedViewController, !next.isBeingDismissed { top = next }
        let alert = UIAlertController(title: "どちらのセーブを使いますか？", message: EbookSaves.conflictMessage(conflicts), preferredStyle: .alert)
        func choice(_ title: String, _ side: EbookSaveSync.Side) {
            alert.addAction(UIAlertAction(title: title, style: .default) { _ in
                SaveSyncFolder.enqueue {
                    ebook(game, "choice", mode: .twoWay, prefer: side, timeout: 10, isCancelled: { false })
                    DispatchQueue.main.async(execute: then)
                }
            })
        }
        choice("この端末のセーブを使う", .local)
        choice("PC のセーブを使う", .remote)
        alert.addAction(UIAlertAction(title: "あとで決める (このまま始める)", style: .cancel) { _ in then() })
        top.present(alert, animated: true)
    }

    @discardableResult
    private static func ebook(_ game: String, _ reason: String, mode: EbookSaveSync.Mode, prefer: EbookSaveSync.Side? = nil,
                              timeout: TimeInterval, isCancelled: () -> Bool) -> EbookSaveSync.Outcome? {
        do {
            let outcome = try EbookSaves.sync(game, mode: mode, prefer: prefer, timeout: timeout, isCancelled: isCancelled)
            if let outcome {
                print("Ebook save sync (\(reason)): pulled \(outcome.pulled), pushed \(outcome.pushed), conflicts \(outcome.conflicts.count), skipped \(outcome.skipped)" + (outcome.blocked == nil ? "" : ", blocked"))
            }
            return outcome
        } catch {
            print("Ebook save sync (\(reason)) failed: \(error.localizedDescription)")
            return nil
        }
    }

    @MainActor
    private static func removeObservers() {
        for observer in observers { NotificationCenter.default.removeObserver(observer) }
        observers.removeAll()
    }

    @MainActor
    private static func observe(_ game: String) {
        removeObservers()
        let webdav = WebDavSaveSync.loadConfig()
        guard SaveSyncFolder.isConfigured || EbookSaves.isActive(game) || (webdav.isAutoSyncActive && webdav.shouldSync(game: game)) else { return }
        Self.game = game
        let notifications = NotificationCenter.default
        observers.append(notifications.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { _ in
            MainActor.assumeIsolated {
                backgroundTask?.cancel()
                let task = BackgroundTask()
                backgroundTask = task
                let cancellation = task.cancellation
                SaveSyncFolder.enqueue {
                    // 裏に回るときにゲームが始めた書き込みが終わるのを待つ
                    if EbookSaves.isActive(game) { Thread.sleep(forTimeInterval: 1) }
                    ebook(game, "background", mode: .uploadOnly, timeout: 15, isCancelled: { cancellation.isCancelled })
                    run(game, "background", mode: .uploadOnly, isCancelled: { cancellation.isCancelled })
                    DispatchQueue.main.async {
                        MainActor.assumeIsolated {
                            task.end()
                            if backgroundTask === task { backgroundTask = nil }
                        }
                    }
                }
            }
        })
        for name in [UIApplication.willEnterForegroundNotification, UIApplication.didBecomeActiveNotification] {
            observers.append(notifications.addObserver(forName: name, object: nil, queue: .main) { _ in
                MainActor.assumeIsolated {
                    backgroundTask?.cancel()
                    backgroundTask = nil
                }
            })
        }
    }

    @MainActor
    static func end() {
        removeObservers()
        backgroundTask?.cancel()
        backgroundTask = nil
        guard let game else { return }
        Self.game = nil
        let task = BackgroundTask()
        backgroundTask = task
        let cancellation = task.cancellation
        SaveSyncFolder.enqueue {
            ebook(game, "exit", mode: .uploadOnly, timeout: 15, isCancelled: { cancellation.isCancelled })
            run(game, "exit", mode: .uploadOnly, isCancelled: { cancellation.isCancelled })
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    task.end()
                    if backgroundTask === task { backgroundTask = nil }
                }
            }
        }
    }

    private static func run(_ game: String, _ reason: String, mode: SaveSync.Mode, isCancelled: () -> Bool = { false }) {
        do {
            if let summary = try SaveSyncFolder.sync(game: game, mode: mode, isCancelled: isCancelled) {
                print("Save sync (\(reason)): pulled \(summary.pulled), pushed \(summary.pushed), conflicts \(summary.conflicts), skipped \(summary.skipped)")
            }
        } catch {
            print("Save sync (\(reason)) failed: \(error.localizedDescription)")
        }
        let webdav = WebDavSaveSync.loadConfig()
        if webdav.isAutoSyncActive && webdav.shouldSync(game: game) && !isCancelled() {
            do {
                let summary = try WebDavSaveSync.sync(game: game, mode: mode, configOverride: webdav, isCancelled: isCancelled)
                print("WebDAV sync (\(reason)): pulled \(summary.pulled), pushed \(summary.pushed), conflicts \(summary.conflicts), skipped \(summary.skipped)")
            } catch {
                print("WebDAV sync (\(reason)) failed: \(error.localizedDescription)")
            }
        }
    }
}
