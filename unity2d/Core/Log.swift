import Foundation

final class GameLog {
    /// (level or category, text). The host decides where it goes.
    var sink: ((String, String) -> Void)?
    private var once: Set<String> = []
    private(set) var errors = 0
    /// Categories: scene, state, event, anim, save, audio. Off by default, since composing the text costs time.
    var wants: Set<String> = []

    func note(_ category: String, _ text: @autoclosure () -> String) { if wants.contains(category) { sink?(category, text()) } }
    func info(_ text: String) { sink?("info", text) }
    func warn(_ text: String) { sink?("warn", text) }
    func warnOnce(_ key: String, _ text: @autoclosure () -> String) { if once.insert(key).inserted { warn(text()) } }
    func error(_ text: String) { errors += 1; sink?("error", text) }
}
