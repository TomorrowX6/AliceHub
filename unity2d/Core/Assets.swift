// The exported databases and the media a scene needs. An asset is addressed by its export id ("sharedassets0.assets:145").
import Foundation

final class Texture: UObject {
    let meta: J
    let file: String?
    var width: Double, height: Double
    /// What the renderer made of it. Nil while it is not loaded.
    var image: AnyObject?
    init(_ id: String, _ meta: J) {
        self.meta = meta
        file = meta["error"].truthy ? nil : meta["file"].string
        width = meta["width"].double ?? 0; height = meta["height"].double ?? 0
        super.init(id: id, type: "Texture2D")
    }
    override var name: String { get { meta["name"].string ?? "" } set {} }
}
final class Sprite: UObject {
    let meta: J, texture: Texture?
    let rect: V4, textureRect: V4, offset: V2, pivot: V2, border: V4, pixelsPerUnit: Double
    init(_ id: String, _ meta: J, _ texture: Texture?) {
        self.meta = meta; self.texture = texture
        rect = meta["rect"].v4 ?? .zero; textureRect = meta["textureRect"].v4 ?? .zero
        offset = meta["textureRectOffset"].v2 ?? .zero; pivot = meta["pivot"].v2 ?? .zero; border = meta["border"].v4 ?? .zero
        pixelsPerUnit = meta["pixelsToUnits"].double ?? 0
        super.init(id: id, type: "Sprite")
    }
    override var name: String { get { meta["name"].string ?? "" } set {} }
}
final class AudioClip: UObject {
    let meta: J, file: String?, length: Double
    /// What the audio back end made of it. Nil while it is not loaded.
    var sound: AnyObject?
    init(_ id: String, _ meta: J) {
        self.meta = meta; file = meta["file"].string; length = meta["length"].double ?? 0
        super.init(id: id, type: "AudioClip")
    }
    override var name: String { get { meta["name"].string ?? "" } set {} }
}
final class Shader: UObject {
    let meta: J, blend: [Int]
    private let shown: String
    init(_ id: String, _ meta: J) {
        self.meta = meta; blend = meta["blend"].array?.map { $0.int ?? 0 } ?? []; shown = meta["name"].string ?? ""
        super.init(id: id, type: "Shader")
    }
    override var name: String { get { shown } set {} }
}
final class Material: UObject {
    let meta: J, mainTexture: Texture?, shader: Shader?, renderQueue: Int
    init(_ id: String, _ meta: J, _ texture: Texture?, _ shader: Shader?) {
        self.meta = meta; mainTexture = texture; self.shader = shader
        let queue = meta["renderQueue"].int ?? -1
        renderQueue = queue > 0 ? queue : 3000
        super.init(id: id, type: "Material")
    }
    override var name: String { get { meta["name"].string ?? "" } set {} }
    func color(_ name: String) -> V4? { meta["colors"][name].v4 }
}
final class Font: UObject {
    let meta: J, file: String?
    /// PostScript name once registered with the system.
    var face: String?
    init(_ id: String, _ meta: J) { self.meta = meta; file = meta["file"].string; super.init(id: id, type: "Font") }
    override var name: String { get { meta["name"].string ?? "" } set {} }
}
final class Prefab: UObject {
    let tree: J, fsm: J
    init(_ id: String, _ d: J) { tree = d["tree"]; fsm = d["fsm"]; super.init(id: id, type: "Prefab") }
    override var name: String { get { tree["name"].string ?? "" } set {} }
}
/// A ScriptableObject, a text, and whatever else is only data.
final class DataAsset: UObject {
    let meta: J, file: String?
    var text: String?, bytes: Data?
    /// What was made from the data (a skeleton, for example).
    var cache: AnyObject?
    init(_ id: String, _ meta: J) { self.meta = meta; file = meta["file"].string; super.init(id: id, type: meta["type"].string ?? "") }
    override var name: String { get { meta["name"].string ?? "" } set {} }
}

/// Where the files come from.
protocol GameFiles: AnyObject {
    func data(_ path: String) async throws -> Data
}
/// Turns media files into things that can be drawn and played.
protocol MediaLoader: AnyObject {
    func texture(_ t: Texture, _ files: GameFiles) async throws -> AnyObject
    func sound(_ a: AudioClip, _ files: GameFiles) async throws -> AnyObject
    func font(_ f: Font, _ files: GameFiles) async throws -> String
}

final class Assets {
    let files: GameFiles, media: MediaLoader
    private(set) var globals = J.null
    private var db: [String: JObject] = [:]
    private(set) var prefabs: [String: Prefab] = [:]
    private var objects: [String: UObject] = [:]
    private var layerOrder: [Int: Int] = [:]
    /// Called with the ids that stay.
    var onUnload: [(Set<String>) -> Void] = []

    init(files: GameFiles, media: MediaLoader) { self.files = files; self.media = media }

    func json(_ path: String) async throws -> J { try J.parse(try await files.data(path)) }

    func load() async throws {
        for name in ["sprites", "textures", "materials", "shaders", "audio", "fonts", "spine", "assets", "anim"] {
            db[name] = (try? await json("\(name).json"))?.object ?? JObject()
        }
        globals = try await json("globals.json")
        let paths = (try await json("manifest.json"))["files"].array?.compactMap { $0["path"].string } ?? []
        for path in paths where path.hasPrefix("prefabs/") && path.hasSuffix(".json") {
            for (id, d) in try await json(path).entries where id != "$alias" { prefabs[id] = Prefab(id, d) }
        }
        for (i, l) in (globals["sortingLayers"].array ?? []).enumerated() { layerOrder[l["uniqueID"].int ?? l["id"].int ?? i] = i }
    }
    /// Unity sorts by the place in the Tags & Layers list, not by the id.
    func sortingLayer(_ id: Int) -> Int { layerOrder[id] ?? 0 }

    func get(_ id: String?) -> UObject? {
        guard let id, !id.isEmpty else { return nil }
        if let p = prefabs[id] { return p }
        if let o = objects[id] { return o }
        func entry(_ table: String) -> J? { db[table].flatMap { let j = $0[id]; return j.isNull ? nil : j } }
        let o: UObject
        if let m = entry("textures") { o = Texture(id, m) }
        else if let m = entry("sprites") { o = Sprite(id, m, get(m["texture"].string) as? Texture) }
        else if let m = entry("audio") { o = AudioClip(id, m) }
        else if let m = entry("materials") { o = Material(id, m, get(m["textures"]["_MainTex"]["texture"].string) as? Texture, get(m["shader"].string) as? Shader) }
        else if let m = entry("fonts") { o = Font(id, m) }
        else if let m = entry("shaders") { o = Shader(id, m) }
        else if let m = entry("anim") { o = m["type"].string == "AnimatorController" ? AnimatorController(id, m) : AnimationClip(id, m) }
        else if let m = entry("spine") ?? entry("assets") { o = DataAsset(id, m) }
        else { return nil }
        objects[id] = o
        return o
    }
    func get<T: UObject>(_ id: String?, as type: T.Type) -> T? { get(id) as? T }

    /// Every asset the given exports refer to, with what those need in turn. `skip`: prefabs left out with all that only they need.
    func dependencies(of roots: [J], skip: Set<String> = []) -> Set<String> {
        func known(_ s: String) -> Bool {
            if prefabs[s] != nil { return !skip.contains(s) }
            return ["textures", "sprites", "audio", "materials", "fonts", "spine", "assets"].contains { db[$0]?[s].isNull == false }
        }
        var out: Set<String> = [], open: [String] = [], seen: Set<String> = []
        func walk(_ v: J) {
            switch v {
            case .str(let s): if s.utf8.contains(58), seen.insert(s).inserted, known(s) { open.append(s) }
            case .arr(let a): a.forEach(walk)
            case .obj(let o): o.keys.forEach { walk(o[$0]) }
            default: break
            }
        }
        roots.forEach(walk)
        while let id = open.popLast() {
            guard out.insert(id).inserted else { continue }
            if let t = db["sprites"]?[id]["texture"].string { walk(.str(t)) }
            if let m = db["materials"]?[id], !m.isNull { for (_, t) in m["textures"].entries { walk(t["texture"]) } }
            if let s = db["spine"]?[id] { walk(s) }
            if let a = db["assets"]?[id] { walk(a) }
            if let p = prefabs[id] { walk(p.tree); walk(p.fsm) }
        }
        return out
    }

    /// Media files among these that are not in memory yet.
    func missing(_ ids: Set<String>) -> [String] {
        ids.filter { id in
            switch get(id) {
            case let t as Texture: return t.file != nil && t.image == nil
            case let a as AudioClip: return a.file != nil && a.sound == nil
            case let d as DataAsset: return d.file != nil && d.text == nil && d.bytes == nil
            case let f as Font: return f.file != nil && f.face == nil
            default: return false
            }
        }.sorted()
    }
    /// Decoding holds a file, its picture and the upload at once, so only a few run at the same time.
    @MainActor func preload(_ ids: Set<String>, progress: ((Int, Int) -> Void)? = nil) async {
        var queue = missing(ids)[...]
        let total = queue.count
        var done = 0
        await withTaskGroup(of: Void.self) { group in
            func next() {
                guard let id = queue.popFirst() else { return }
                group.addTask { @MainActor in
                    do { try await self.load(id) } catch is CancellationError {} catch { engine?.log.error("asset \(id): \(error.localizedDescription)") }
                }
            }
            for _ in 0..<6 { next() }
            while await group.next() != nil { done += 1; progress?(done, total); next() }
        }
    }
    @MainActor private func load(_ id: String) async throws {
        switch get(id) {
        case let t as Texture: t.image = try await media.texture(t, files)
        case let a as AudioClip: a.sound = try await media.sound(a, files)
        case let f as Font: f.face = try await media.font(f, files)
        case let d as DataAsset:
            let data = try await files.data(d.file ?? "")
            if d.type == "CubismMoc" { d.bytes = data } else { d.text = String(decoding: data, as: UTF8.self) }
        default: break
        }
    }
    /// Frees pictures, sound and text of everything not in `keep`. The objects stay and load again when needed. Fonts stay.
    func unload(except keep: Set<String>) {
        for (id, o) in objects where !keep.contains(id) {
            switch o {
            case let t as Texture: t.image = nil
            case let a as AudioClip: a.sound = nil
            case let d as DataAsset where d.file != nil: d.text = nil; d.bytes = nil; d.cache = nil
            default: break
            }
        }
        onUnload.forEach { $0(keep) }
    }
}
