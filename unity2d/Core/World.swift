// The scene graph: GameObject, Transform, Component, with Unity's life cycle
// (Awake, OnEnable, Start, FixedUpdate, Update, LateUpdate, OnDisable, OnDestroy).
import Foundation

final class Time {
    var time = 0.0, deltaTime = 0.0, unscaledDeltaTime = 0.0, realtimeSinceStartup = 0.0, fixedTime = 0.0
    var fixedDeltaTime = 0.01666, timeScale = 1.0, maximumDeltaTime = 1.0 / 3
    var frameCount = 0, inFixedStep = false
}

/// Anything with an id from the export ("level0:41") or made while running ("rt:7").
class UObject {
    let id: String
    let type: String
    init(id: String, type: String) { self.id = id; self.type = type }
    /// The name shown by Unity (Object.name).
    var name: String { get { "" } set {} }
    /// The GameObject this belongs to, if it lives in the scene.
    var ownerObject: GameObject? { nil }
}

/// What a script would report as an exception. The call it happened in ends, the game goes on.
struct ScriptError: Error, CustomStringConvertible {
    let description: String
    init(_ text: String) { description = text }
}
func need<T>(_ v: T?, _ what: @autoclosure () -> String = "null reference") throws -> T {
    guard let v else { throw ScriptError(what()) }
    return v
}

final class World {
    var byId: [String: UObject] = [:]
    var objects: [GameObject] = []
    /// Every live component in the order of creation, which is the order of Update.
    var behaviours: [Component] = []
    var startQueue: [Component] = []
    var destroyQueue: [UObject] = []
    var dontDestroy: Set<ObjectIdentifier> = []
    private(set) var serial = 1
    private var timers: [(at: Double, run: () -> Void)] = []
    private var errors: Set<String> = []
    private(set) var missing: [String: Int] = [:]

    func nextId() -> String { defer { serial += 1 }; return "rt:\(serial)" }
    func nextSerial() -> Int { defer { serial += 1 }; return serial }
    func noteMissing(_ type: String) { missing[type, default: 0] += 1 }

    func after(_ seconds: Double, _ run: @escaping () -> Void) { timers.append((engine.time.time + seconds, run)) }
    func runTimers() {
        for i in timers.indices.reversed() where i < timers.count && timers[i].at <= engine.time.time { timers.remove(at: i).run() }
    }

    @inline(__always) func safely(_ c: Component, _ what: StaticString, _ body: () throws -> Void) {
        do { try body() } catch {
            if errors.insert("\(c.type).\(what):\(error)").inserted { engine.log.error("\(what) failed in \(c.type) on \(c.gameObject.path): \(error)") }
        }
    }

    // ---- queries ----

    /// GameObject.Find: active objects only; "a/b" starts at a root.
    func find(_ path: String) -> GameObject? {
        let parts = (path.hasPrefix("/") ? String(path.dropFirst()) : path).components(separatedBy: "/")
        for go in objects where go.activeInHierarchy && !go.isDestroyed {
            if parts.count == 1 { if go.name == parts[0] { return go }; continue }
            if go.transform.parent != nil || go.name != parts[0] { continue }
            if let t = go.transform.find(parts.dropFirst().joined(separator: "/")), t.gameObject.activeInHierarchy { return t.gameObject }
        }
        return nil
    }
    func find(tag: String) -> GameObject? { objects.first { $0.activeInHierarchy && !$0.isDestroyed && $0.tag == tag } }
    func findAll(tag: String) -> [GameObject] { objects.filter { $0.activeInHierarchy && !$0.isDestroyed && $0.tag == tag } }
    var roots: [GameObject] { objects.filter { $0.transform.parent == nil && !$0.isDestroyed } }

    // ---- destroy ----

    func destroy(_ o: UObject?, delay: Double = 0) {
        guard let o else { return }
        if delay > 0 { after(delay) { [weak self] in self?.destroy(o) } } else { destroyQueue.append(o) }
    }
    func flushDestroyed() { while !destroyQueue.isEmpty { destroyNow(destroyQueue.removeFirst()) } }

    func destroyNow(_ o: UObject) {
        if let c = o as? Component { destroy(component: c); return }
        guard let go = o as? GameObject, !go.isDestroyed else { return }
        for child in go.transform.children { destroyNow(child.gameObject) }
        for c in go.components { destroy(component: c) }
        go.activeInHierarchy = false
        go.isDestroyed = true
        if let p = go.transform.parent { p.children.removeAll { $0 === go.transform }; go.transform.parent = nil }
        byId[go.id] = nil
        if let id = go.transform.exportId { byId[id] = nil }
        if let i = objects.firstIndex(where: { $0 === go }) { objects.remove(at: i) }
        dontDestroy.remove(ObjectIdentifier(go))
    }
    private func destroy(component c: Component) {
        guard !c.isDestroyed else { return }
        c.disableNow()
        if c.awoken { safely(c, "OnDestroy") { try c.onDestroy() } }
        c.isDestroyed = true
        c.gameObject.components.removeAll { $0 === c }
        if let i = behaviours.firstIndex(where: { $0 === c }) { behaviours.remove(at: i) }
        byId[c.id] = nil
    }

    // ---- building from the export ----

    /// Builds the objects of one exported tree. Nothing runs before `finish`.
    func build(_ node: J, parent: GameObject?, scene: String) -> GameObject {
        let go = GameObject(node["name"].string ?? "", id: node["id"].string)
        go.building = true
        go.activeSelf = node["active"].truthy
        go.layer = node["layer"].int ?? 0
        go.tag = node["tag"].string ?? "Untagged"
        go.scene = scene
        let t = node["t"].doubles ?? []
        if t.count >= 10 {
            go.transform.localPosition = V3(t[0], t[1], t[2])
            go.transform.localRotation = V4(t[3], t[4], t[5], t[6])
            go.transform.localScale = V3(t[7], t[8], t[9])
        }
        if let id = node["transform"].string { go.transform.exportId = id; byId[id] = go.transform }
        if let parent { go.transform.parent = parent.transform; parent.transform.children.append(go.transform) }
        for c in node["components"].array ?? [] { go.addComponent(c["type"].string ?? "?", c) }
        for child in node["children"].array ?? [] { _ = build(child, parent: go, scene: scene) }
        return go
    }
    /// Once whole trees exist, so that references can be found: resolve, then Awake and OnEnable.
    func finish(_ roots: [GameObject]) {
        var all: [GameObject] = []
        func walk(_ go: GameObject) { all.append(go); go.transform.children.forEach { walk($0.gameObject) } }
        roots.forEach(walk)
        for go in all { for c in go.components { safely(c, "resolve") { try c.resolve() } } }
        for go in all { go.building = false }
        for r in roots { r.updateActive() }
    }
}

final class Transform: UObject {
    unowned let gameObject: GameObject
    fileprivate(set) var parent: Transform?
    fileprivate(set) var children: [Transform] = []
    var localPosition = V3(0, 0, 0)
    var localRotation = V4(0, 0, 0, 1)
    var localScale = V3(1, 1, 1)
    fileprivate(set) var exportId: String?
    private var world = Mat4()
    private var dirty = true
    /// Goes up whenever the world matrix was made again.
    private(set) var version = 0

    init(_ go: GameObject) { gameObject = go; super.init(id: "", type: "Transform") }
    override var name: String { get { gameObject.name } set { gameObject.name = newValue } }
    override var ownerObject: GameObject? { gameObject }

    private func markDirty() {
        if dirty { return }
        dirty = true
        for c in children { c.markDirty() }
    }
    func changed() { dirty = true; for c in children { c.markDirty() } }
    func setLocal(position p: V3? = nil, rotation r: V4? = nil, scale s: V3? = nil) {
        if let p { localPosition = p }
        if let r { localRotation = r }
        if let s { localScale = s }
        changed()
    }
    var worldMatrix: Mat4 {
        if dirty {
            let local = Mat4.trs(localPosition, localRotation, localScale)
            world = parent.map { $0.worldMatrix * local } ?? local
            dirty = false
            version += 1
        }
        return world
    }
    var position: V3 {
        get { worldMatrix.origin }
        set { localPosition = parent?.inversePoint(newValue) ?? newValue; changed() }
    }
    var rotation: V4 {
        get {
            var q = localRotation, t = parent
            while let p = t { q = quatMul(p.localRotation, q); t = p.parent }
            return q
        }
        set { localRotation = parent.map { quatMul(quatInverse($0.rotation), newValue) } ?? newValue; changed() }
    }
    var lossyScale: V3 {
        var s = localScale, t = parent
        while let p = t { s *= p.localScale; t = p.parent }
        return s
    }
    func setParent(_ p: Transform?, worldPositionStays: Bool = true) {
        let at = worldPositionStays ? position : nil
        parent?.children.removeAll { $0 === self }
        parent = p
        p?.children.append(self)
        if let at { position = at } else { changed() }
        gameObject.updateActive()
    }
    func find(_ path: String) -> Transform? {
        var t = self
        for part in path.components(separatedBy: "/") {
            guard let next = t.children.first(where: { $0.gameObject.name == part }) else { return nil }
            t = next
        }
        return t
    }
    func point(_ p: V3) -> V3 { worldMatrix.point(p) }
    /// Undoes each level from the root down; a scale of 0 inverts to 0 (bones with a flat z exist, and the matrix as a
    /// whole cannot be inverted there).
    func inversePoint(_ p: V3) -> V3 {
        let v = rotate(quatInverse(localRotation), (parent?.inversePoint(p) ?? p) - localPosition), s = localScale
        return V3(abs(s.x) < 1e-15 ? 0 : v.x / s.x, abs(s.y) < 1e-15 ? 0 : v.y / s.y, abs(s.z) < 1e-15 ? 0 : v.z / s.z)
    }
    func direction(_ v: V3) -> V3 { rotate(rotation, v) }
    var root: Transform { var t = self; while let p = t.parent { t = p }; return t }
    func isChild(of p: Transform) -> Bool {
        var t: Transform? = self
        while let x = t { if x === p { return true }; t = x.parent }
        return false
    }
    var siblingIndex: Int { parent?.children.firstIndex { $0 === self } ?? 0 }
}

class Component: UObject {
    unowned let gameObject: GameObject
    let data: J
    fileprivate(set) var awoken = false
    fileprivate(set) var started = false
    /// OnEnable was called and OnDisable was not yet.
    fileprivate(set) var live = false
    fileprivate(set) var isDestroyed = false
    fileprivate var queued = false
    private var isOn: Bool

    required init(_ go: GameObject, _ type: String, _ data: J) {
        gameObject = go
        self.data = data
        isOn = data["enabled"].isNull ? true : data["enabled"].truthy
        super.init(id: data["id"].string ?? engine.world.nextId(), type: type)
    }
    /// Other names getComponent finds this by (base classes).
    class var aliases: [String] { [] }
    override var name: String { get { gameObject.name } set { gameObject.name = newValue } }
    override var ownerObject: GameObject? { gameObject }
    final var transform: Transform { gameObject.transform }

    var enabled: Bool {
        get { isOn }
        set {
            if newValue == isOn { return }
            isOn = newValue
            if !gameObject.activeInHierarchy { return }
            if newValue { enableNow() } else { disableNow() }
        }
    }
    final var isActiveAndEnabled: Bool { isOn && gameObject.activeInHierarchy }

    // What a component may do. References are looked up in resolve(), before any Awake.
    func resolve() throws {}
    func awake() throws {}
    func onEnable() throws {}
    func start() throws {}
    func fixedUpdate() throws {}
    func update() throws {}
    func lateUpdate() throws {}
    func onDisable() throws {}
    func onDestroy() throws {}
    /// An AnimationEvent or SendMessage. False when there is no such method.
    func receive(_ message: String, _ argument: Val) throws -> Bool { false }
    /// Properties by name, for scripts that read and write them by reflection. Nil or false: no such property.
    func property(_ name: String) -> Val? { name == "enabled" ? .bool(enabled) : nil }
    func setProperty(_ name: String, _ value: Val) -> Bool {
        if name == "enabled" { enabled = value.truthy; return true }
        return false
    }
    /// Which of the per-frame methods this class has; the others are not called.
    class var steps: Steps { [] }

    final func awakeNow() {
        if awoken { return }
        awoken = true
        engine.world.safely(self, "Awake") { try awake() }
    }
    final func enableNow() {
        if live || isDestroyed { return }
        live = true
        engine.world.safely(self, "OnEnable") { try onEnable() }
        if !started, !queued { queued = true; engine.world.startQueue.append(self) }
    }
    final func disableNow() {
        if !live { return }
        live = false
        engine.world.safely(self, "OnDisable") { try onDisable() }
    }
    final func startNow() {
        queued = false
        if started || !live { return }
        started = true
        engine.world.safely(self, "Start") { try start() }
    }
}

struct Steps: OptionSet {
    let rawValue: Int
    static let fixed = Steps(rawValue: 1), update = Steps(rawValue: 2), late = Steps(rawValue: 4)
}

/// A component nothing was written for: its data stays, nothing runs.
final class MissingComponent: Component {}

final class GameObject: UObject {
    private var ownName: String
    var layer = 0
    var tag = "Untagged"
    var scene: String?
    private(set) var transform: Transform!
    fileprivate(set) var components: [Component] = []
    fileprivate(set) var activeSelf = true
    fileprivate(set) var activeInHierarchy = false
    fileprivate(set) var isDestroyed = false
    fileprivate var building = false

    init(_ name: String = "GameObject", id: String? = nil) {
        ownName = name
        super.init(id: id ?? engine.world.nextId(), type: "GameObject")
        transform = Transform(self)
        engine.world.byId[self.id] = self
        engine.world.objects.append(self)
    }
    override var name: String { get { ownName } set { ownName = newValue } }
    override var ownerObject: GameObject? { self }
    var path: String {
        var parts: [String] = [], t: Transform? = transform
        while let x = t { parts.append(x.gameObject.name); t = x.parent }
        return parts.reversed().joined(separator: "/")
    }

    @discardableResult
    func addComponent(_ type: String, _ data: J = .null) -> Component {
        let c: Component
        if let make = engine.componentTypes[type] { c = make.init(self, type, data) } else {
            engine.world.noteMissing(type)
            c = MissingComponent(self, type, data)
        }
        components.append(c)
        engine.world.byId[c.id] = c
        engine.world.behaviours.append(c)
        if activeInHierarchy, !building {
            c.awakeNow()
            if c.enabled { c.enableNow() }
        }
        return c
    }
    private static func matches(_ c: Component, _ type: String) -> Bool { c.type == type || Swift.type(of: c).aliases.contains(type) }
    func component(_ type: String) -> Component? { components.first { Self.matches($0, type) } }
    func components(_ type: String) -> [Component] { components.filter { Self.matches($0, type) } }
    func component<T>(_ type: T.Type) -> T? { for c in components { if let x = c as? T { return x } }; return nil }
    func componentInChildren(_ type: String, includeInactive: Bool = false) -> Component? {
        if includeInactive || activeInHierarchy, let c = component(type) { return c }
        for t in transform.children { if let c = t.gameObject.componentInChildren(type, includeInactive: includeInactive) { return c } }
        return nil
    }
    func componentsInChildren(_ type: String, includeInactive: Bool = false) -> [Component] {
        var out = includeInactive || activeInHierarchy ? components(type) : []
        for t in transform.children { out += t.gameObject.componentsInChildren(type, includeInactive: includeInactive) }
        return out
    }
    func componentInParent(_ type: String) -> Component? {
        var t: Transform? = transform
        while let x = t { if let c = x.gameObject.component(type) { return c }; t = x.parent }
        return nil
    }
    func setActive(_ v: Bool) {
        if v == activeSelf { return }
        activeSelf = v
        updateActive()
    }
    /// Works out activeInHierarchy for this subtree and runs Awake, OnEnable and OnDisable for what changed.
    fileprivate func updateActive() {
        let now = activeSelf && (transform.parent?.gameObject.activeInHierarchy ?? true) && !isDestroyed
        if now == activeInHierarchy { return }
        activeInHierarchy = now
        if now {
            for c in components { c.awakeNow(); if c.enabled, activeInHierarchy { c.enableNow() } }
        } else {
            for c in components { c.disableNow() }
        }
        for t in transform.children { t.gameObject.updateActive() }
    }
}
