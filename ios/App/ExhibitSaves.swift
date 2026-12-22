import Foundation

/// 今の画面を作り直すのに要るもの。画素は持たず、出したときの命令を覚えておいて、もう一度行う。
struct ExhibitState: Codable {
    /// 進行 (exh_vm_save)
    var vm = Data()
    var base: ExhibitCommand?
    var view: ExhibitCommand?
    var movie: ExhibitCommand?
    var people: [ExhibitCommand] = []
    var boards: [Int: ExhibitCommand] = [:]
    var animations: [Int: ExhibitCommand] = [:]
    var music: ExhibitCommand?
    var environment: ExhibitCommand?
    var loop: ExhibitCommand?
    var voices: [Int: ExhibitCommand] = [:]
    var buttons: String?
    var camera: [Double]?
    var clipper: ExhibitCommand?
    var places: [Int: [Double]] = [:]
}

struct ExhibitSave: Codable {
    var version = 1
    let date: Date
    let scenario: String
    let name: String
    let text: String
    let thumbnail: Data?
    let state: ExhibitState
}

/// 文章の履歴の 1 行。`state` があれば、そこへ戻れる。
struct ExhibitLine: Identifiable {
    let id: Int
    let name: String, text: String
    let voice: Int?
    let state: ExhibitState?
}

struct ExhibitSettings: Codable, Equatable {
    var gains = ExhibitAudio.Gains()
    /// 1 文字を出す時間 (ミリ秒)。0 なら一度に出す
    var textDelay = 30.0
    /// 自動送りで、文章が終わってから次へ進むまで (秒)
    var autoWait = 1.0
    /// 早送りを、読んだことのある文章だけにする
    var skipsOnlyRead = true
    /// 次の文章に進んでも、声を最後まで鳴らす
    var keepsVoice = false
    // ゲーム自身の設定。初めのうちは記録に無いので、無ければ元の初期値にする
    var hidesSection: Bool?
    var hidesCount: Bool?
    /// 0 毎回選ぶ、1 いつも上、2 いつも下
    var fixedChoice: Int?
}

/// どのデータにも共通の記録。読んだ文章、見た CG、聴いた曲、見た場面、設定。
struct ExhibitProfile: Codable {
    var settings = ExhibitSettings()
    private(set) var read: [String: Data] = [:]
    var pictures: Set<Int> = []
    var music: Set<Int> = []
    var scenes: Set<Int> = []
    /// ゲームの共通の変数 (L)。説明を見たか、終わりまで進んだかなど
    var shared: [Int: Int]?

    func hasRead(_ scenario: String, _ record: Int) -> Bool {
        guard let bits = read[scenario], record >= 0, record / 8 < bits.count else { return false }
        return bits[record / 8] >> (record % 8) & 1 == 1
    }

    mutating func markRead(_ scenario: String, _ record: Int) {
        guard record >= 0, record < 1_000_000 else { return }
        var bits = read[scenario] ?? Data()
        if bits.count <= record / 8 { bits.append(Data(count: record / 8 + 1 - bits.count)) }
        bits[record / 8] |= 1 << (record % 8)
        read[scenario] = bits
    }
}

/// セーブデータの置き場所。1 つのデータを 1 つのファイルにする。
final class ExhibitSaves {
    static let slots = 60
    let directory: URL
    private(set) var failure: String?

    init(directory: URL) {
        self.directory = directory
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    }

    /// 0 は自動、1 からは画面で選ぶ番号。
    private func file(_ slot: Int) -> URL { directory.appendingPathComponent(slot == 0 ? "auto.json" : String(format: "save%02d.json", slot)) }
    private var profileFile: URL { directory.appendingPathComponent("system.json") }

    func load(_ slot: Int) -> ExhibitSave? {
        guard let data = try? Data(contentsOf: file(slot)), let save = try? JSONDecoder().decode(ExhibitSave.self, from: data), save.version == 1 else { return nil }
        return save
    }

    @discardableResult
    func write(_ save: ExhibitSave, to slot: Int) -> Bool { write(save, at: file(slot)) }

    func delete(_ slot: Int) { try? FileManager.default.removeItem(at: file(slot)) }

    func all() -> [Int: ExhibitSave] {
        var result: [Int: ExhibitSave] = [:]
        for slot in 0...Self.slots { if let save = load(slot) { result[slot] = save } }
        return result
    }

    /// いちばん新しいデータ。
    func latest() -> ExhibitSave? { all().values.max { $0.date < $1.date } }

    var hasAny: Bool { (0...Self.slots).contains { FileManager.default.fileExists(atPath: file($0).path) } }

    func loadProfile() -> ExhibitProfile {
        guard let data = try? Data(contentsOf: profileFile) else { return ExhibitProfile() }
        if let profile = try? JSONDecoder().decode(ExhibitProfile.self, from: data) { return profile }
        // 壊れた記録を上書きして消さないように、脇へ残す
        try? FileManager.default.moveItem(at: profileFile, to: directory.appendingPathComponent("system.broken-\(Int(Date().timeIntervalSince1970)).json"))
        return ExhibitProfile()
    }

    @discardableResult
    func write(_ profile: ExhibitProfile) -> Bool { write(profile, at: profileFile) }

    private func write<T: Encodable>(_ value: T, at url: URL) -> Bool {
        do {
            try JSONEncoder().encode(value).write(to: url, options: .atomic)
            failure = nil
            return true
        } catch {
            failure = error.localizedDescription
            return false
        }
    }
}
