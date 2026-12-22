import Foundation

/// 使い方: checks <base URL> <local> <state> twoWay|uploadOnly none|local|remote <backup marker> [cancel]
@main struct EbookSaveSyncChecks {
    static func main() throws {
        let args = CommandLine.arguments
        let marker = URL(fileURLWithPath: args[6])
        let sync = EbookSaveSync(base: URL(string: args[1])!, local: URL(fileURLWithPath: args[2]), state: URL(fileURLWithPath: args[3]),
                                 timeout: 3, authorize: { $0.setValue("Bearer t", forHTTPHeaderField: "Authorization") }) {
            let old = (try? String(contentsOf: marker, encoding: .utf8)) ?? ""
            try (old + "x").write(to: marker, atomically: true, encoding: .utf8)
        }
        let side: EbookSaveSync.Side? = args[5] == "local" ? .local : args[5] == "remote" ? .remote : nil
        var checks = 0
        let cancelAfter = args.count > 7 ? Int(args[7])! : Int.max
        do {
            let outcome = try sync.sync(mode: args[4] == "twoWay" ? .twoWay : .uploadOnly, prefer: side) {
                checks += 1
                return checks > cancelAfter
            }
            print("\(outcome.pulled) \(outcome.pushed) \(outcome.conflicts.count) \(outcome.skipped) \(outcome.blocked == nil ? "-" : "blocked")")
        } catch { print("error: \(error.localizedDescription)") }
    }
}
