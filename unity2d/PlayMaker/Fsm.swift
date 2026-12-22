// A PlayMaker state machine, following HutongGames.PlayMaker.Fsm, FsmState and FsmStateAction: transitions within the frame,
// FINISHED, global transitions, delayed events, the loop guard.
import Foundation

final class PlayMaker {
    var stack: [Fsm] = []
    /// Fsm.EventData: who sent the event being handled.
    weak var sentBy: Fsm?
    /// Enabled PlayMakerFSM components in the order they were enabled.
    var list: [PlayMakerFSM] = []
    var globals: [String: Var] = [:]
    var onEnter: ((Fsm, FsmState) -> Void)?
    private(set) var missing: [String: Int] = [:]
    var executing: Fsm? { stack.last }
    func noteMissing(_ type: String) { missing[type, default: 0] += 1 }

    func broadcast(_ name: String, excluding me: Fsm? = nil, sentBy: Fsm? = nil) {
        for c in list { if let f = c.fsm, me == nil || f !== me { f.process(name, sentBy: sentBy) } }
    }
    func send(_ name: String, to go: GameObject?, children: Bool, excluding me: Fsm?, sentBy: Fsm?) {
        guard let go else { return }
        for f in list.filter({ $0.gameObject === go }).map(\.fsm) where me == nil || f !== me { f?.process(name, sentBy: sentBy) }
        if children { for t in go.transform.children { send(name, to: t.gameObject, children: true, excluding: me, sentBy: sentBy) } }
    }
    func send(_ name: String, to go: GameObject?, fsm: String) {
        guard let go else { return }
        sentBy = executing
        for c in list where c.gameObject === go && (fsm.isEmpty || c.fsm?.name == fsm) {
            c.fsm?.process(name)
            if !fsm.isEmpty { break }
        }
    }
}

class Action {
    unowned let fsm: Fsm, state: FsmState
    let type: String, enabled: Bool
    private let parameters: [String: Param]
    fileprivate(set) var finished = false, entered = false, active = false

    required init(_ fsm: Fsm, _ state: FsmState, _ data: J) {
        self.fsm = fsm; self.state = state
        type = data["type"].string ?? "?"
        enabled = data["enabled"].isNull || data["enabled"].truthy
        parameters = Dictionary(data["p"].entries.map { ($0.0, Param.wrap($0.1, fsm)) }, uniquingKeysWith: { $1 })
    }
    final var owner: GameObject { fsm.gameObject }
    final func finish() { active = false; finished = true; state.finishedActions.append(self) }

    func awake() throws {}
    func enter() throws {}
    func update() throws {}
    func fixedUpdate() throws {}
    func lateUpdate() throws {}
    func exit() throws {}
    func event(_ name: String) throws -> Bool { false }
    func trigger(_ kind: ContactKind, _ other: Collider2D) throws {}
    func collision(_ kind: ContactKind, _ info: Collision2D) throws {}

    // ---- parameters ----

    final func p(_ k: String) -> Param? { parameters[k] }
    /// The holder of a parameter. One that is absent reads as None.
    final func v(_ k: String) -> Var {
        switch parameters[k] {
        case .variable(let v): return v
        case .fsmVar(let v): return v.target ?? .none(v.type)
        case .raw(let j) where !j.isNull:
            switch j { case .num(let n): return Var("", "float", .num(n)); case .str(let s): return Var("", "string", .str(s)); case .bool(let b): return Var("", "bool", .bool(b)); default: break }
        case .object(let o): return Var("", "object", .ref(o))
        default: break
        }
        return .none("object")
    }
    final func has(_ k: String) -> Bool {
        switch parameters[k] { case nil: return false; case .raw(let j): return !j.isNull; default: return true }
    }
    final func flag(_ k: String) -> Bool {
        switch parameters[k] { case .raw(let j): return j.truthy; case .variable(let v): return v.truthy; default: return false }
    }
    final func number(_ k: String, _ other: Double = 0) -> Double {
        switch parameters[k] { case .raw(let j): return j.double ?? other; case .variable(let v): return v.number; default: return other }
    }
    final func string(_ k: String) -> String {
        switch parameters[k] { case .raw(let j): return j.string ?? ""; case .variable(let v): return v.string; default: return "" }
    }
    final func json(_ k: String) -> J { if case .raw(let j) = parameters[k] { return j }; return .null }
    final func list(_ k: String) -> [Param] { if case .list(let l) = parameters[k] { return l }; return [] }
    final func vars(_ k: String) -> [Var] { list(k).map { if case .variable(let v) = $0 { return v }; if case .fsmVar(let f) = $0 { return f.target ?? .none(f.type) }; return .none("object") } }
    final func strings(_ k: String) -> [String] { list(k).map { switch $0 { case .raw(let j): return j.string ?? ""; case .variable(let v): return v.string; default: return "" } } }
    final func fsmVar(_ k: String) -> FsmVarParam? { if case .fsmVar(let v) = parameters[k] { return v }; return nil }
    final func property(_ k: String) -> PropertyParam? { if case .property(let v) = parameters[k] { return v }; return nil }
    final func target(_ k: String) -> EventTarget? { if case .target(let t) = parameters[k] { return t }; return nil }
    /// The object an owner-or-GameObject parameter, or any other reference, stands for.
    final func object(_ k: String = "gameObject") -> UObject? {
        switch parameters[k] {
        case .owner(let o): return o.useOwner ? owner : o.target?.value.object
        case .variable(let v): return v.value.object
        case .fsmVar(let v): return v.value.object
        case .object(let o): return o
        default: return nil
        }
    }
    final func go(_ k: String = "gameObject") -> GameObject? { object(k) as? GameObject }
    final func send(_ event: String) { if !event.isEmpty { fsm.event(event) } }
    final func sendEvent(_ k: String) { send(string(k)) }
}

private final class UnknownAction: Action {
    override func enter() { engine.log.warnOnce("action:\(type)", "[playmaker] no such action: \(type)"); finish() }
}

final class FsmState {
    let name: String
    fileprivate let transitions: [(event: String, to: String)]
    private let isSequence: Bool
    unowned let fsm: Fsm
    fileprivate(set) var actions: [Action] = []
    private var activeActions: [Action] = []
    fileprivate var finishedActions: [Action] = []
    private var active = false, finished = false, index = 0
    fileprivate var loops = 0
    private(set) var time = 0.0
    private let data: J

    init(_ fsm: Fsm, _ d: J) {
        self.fsm = fsm; data = d
        name = d["name"].string ?? ""; isSequence = d["sequence"].truthy
        transitions = Fsm.transitions(d["transitions"])
    }
    fileprivate func load() {
        actions = (data["actions"].array ?? []).map { a in
            let type = a["type"].string ?? "?"
            if engine.actionTypes[type] == nil { engine.playMaker.noteMissing(type) }
            return (engine.actionTypes[type] ?? UnknownAction.self).init(fsm, self, a)
        }
    }
    fileprivate func enter() {
        loops += 1
        active = true; finished = false
        finishedActions.removeAll(); activeActions.removeAll()
        time = 0
        if activate(from: 0) { checkFinished() }
    }
    private func activate(from start: Int) -> Bool {
        var i = start
        while i < actions.count {
            index = i
            let a = actions[i]
            i += 1
            if !a.enabled { a.finished = true; continue }
            activeActions.append(a)
            a.active = true; a.finished = false; a.entered = true
            fsm.run(a, "enter") { try a.enter() }
            if fsm.isSwitching { return false }
            if !a.finished, isSequence { return false }
        }
        return true
    }
    fileprivate func onEvent(_ name: String) -> Bool {
        var result = false
        for a in activeActions { fsm.run(a, "event") { result = try a.event(name) } }
        return fsm.isSwitching || result
    }
    fileprivate func each(_ what: StaticString, _ body: (Action) throws -> Void) -> Bool {
        for a in activeActions { fsm.run(a, what) { try body(a) } }
        removeFinished()
        return fsm.isSwitching
    }
    fileprivate func update() {
        if finished { return }
        time += engine.time.deltaTime
        var i = 0
        while i < activeActions.count { let a = activeActions[i]; fsm.run(a, "update") { try a.update() }; i += 1 }
        checkFinished()
    }
    fileprivate func fixedUpdate() {
        var i = 0
        while i < activeActions.count { let a = activeActions[i]; fsm.run(a, "fixedUpdate") { try a.fixedUpdate() }; i += 1 }
        checkFinished()
    }
    fileprivate func lateUpdate() {
        var i = 0
        while i < activeActions.count { let a = activeActions[i]; fsm.run(a, "lateUpdate") { try a.lateUpdate() }; i += 1 }
        checkFinished()
    }
    private func removeFinished() {
        for a in finishedActions { if let i = activeActions.firstIndex(where: { $0 === a }) { activeActions.remove(at: i) } }
        finishedActions.removeAll()
    }
    private func checkFinished() {
        if finished || !active || fsm.isSwitching { return }
        removeFinished()
        guard activeActions.isEmpty else { return }
        if isSequence {
            index += 1
            if index < actions.count, !activate(from: index) { return }
        }
        finished = true
        fsm.event("FINISHED")
    }
    fileprivate func exit() {
        active = false; finished = false
        for a in actions where a.entered { fsm.run(a, "exit") { try a.exit() } }
    }
}

final class DelayedEvent {
    private unowned let fsm: Fsm
    private let target: EventTarget?, name: String
    private weak var sentBy: Fsm?
    private var timer: Double
    private(set) var fired = false
    fileprivate init(_ fsm: Fsm, _ target: EventTarget?, _ name: String, _ delay: Double) {
        self.fsm = fsm; self.target = target; self.name = name; timer = delay; sentBy = engine.playMaker.executing
    }
    fileprivate func update() {
        timer -= engine.time.deltaTime
        guard timer < 0 else { return }
        let before = engine.playMaker.sentBy
        engine.playMaker.sentBy = sentBy
        if let target { fsm.event(name, to: target) } else { fsm.event(name) }
        fsm.settle()
        fired = true
        engine.playMaker.sentBy = before
    }
}

final class Fsm {
    unowned let component: PlayMakerFSM
    let name: String
    private var variables: [String: Var]
    private(set) var states: [FsmState] = []
    private var byName: [String: FsmState] = [:]
    private let startState: String
    private let globalTransitions: [(event: String, to: String)]
    private let restartOnEnable: Bool, keepsDelayedEvents: Bool, maxLoops: Int
    let manualUpdate: Bool
    var handlesFixedUpdate: Bool
    private var handlers: Set<String>
    fileprivate(set) var started = false
    fileprivate(set) var isFinished = false
    private(set) var activeState: FsmState?
    private(set) var previousState: FsmState?
    private var stateEntered = false
    private var next: FsmState?
    private var delayed: [DelayedEvent] = []
    var eventTarget: EventTarget?
    private(set) var triggerCollider: Collider2D?, collisionInfo: Collision2D?

    init(_ component: PlayMakerFSM, _ d: J) {
        self.component = component
        name = d["name"].string ?? ""
        restartOnEnable = d["restartOnEnable"].truthy; keepsDelayedEvents = d["keepDelayedEventsOnStateExit"].truthy
        let loops = d["maxLoopCount"].int ?? 0
        maxLoops = loops > 0 ? loops : 1000
        manualUpdate = d["manualUpdate"].truthy
        handlers = Set((d["handlers"].array ?? []).compactMap(\.string))
        handlesFixedUpdate = handlers.contains("handleFixedUpdate")
        variables = Var.table(d["variables"])
        startState = d["startState"].string ?? ""
        globalTransitions = Self.transitions(d["globalTransitions"])
        for s in d["states"].array ?? [] {
            let state = FsmState(self, s)
            if byName.updateValue(state, forKey: state.name) == nil { states.append(state) } else if let i = states.firstIndex(where: { $0.name == state.name }) { states[i] = state }
        }
        for s in states { s.load() }
        for s in states { for a in s.actions { run(a, "awake") { try a.awake() } } }
    }
    fileprivate static func transitions(_ j: J) -> [(event: String, to: String)] { (j.array ?? []).map { ($0["event"].string ?? "", $0["to"].string ?? "") } }

    var gameObject: GameObject { component.gameObject }
    var label: String { "\(gameObject.name):\(name)" }
    var isActive: Bool { component.enabled && gameObject.activeInHierarchy && !isFinished && activeState != nil && !component.isDestroyed }
    var isSwitching: Bool { next != nil }
    var stateName: String { activeState?.name ?? "" }
    var allVariables: [String: Var] { variables }

    func lookup(_ name: String) -> Var? { variables[name] ?? engine.playMaker.globals[name] }
    func variable(_ name: String, _ type: String) -> Var {
        if let v = lookup(name) { return v }
        engine.log.warnOnce("var:\(component.id):\(name)", "[playmaker] missing variable \"\(name)\" in \(label)")
        let v = Var(name, type, .initial(type))
        variables[name] = v
        return v
    }
    func handles(_ kind: ContactKind) -> Bool { handlers.contains("handleTrigger\(kind.rawValue)2D") }
    func handlesCollision(_ kind: ContactKind) -> Bool { handlers.contains("handleCollision\(kind.rawValue)2D") }
    func setHandles(_ kind: ContactKind) { handlers.insert("handleTrigger\(kind.rawValue)2D") }

    func onTrigger(_ kind: ContactKind, _ other: Collider2D) {
        engine.playMaker.stack.append(self)
        defer { engine.playMaker.stack.removeLast() }
        triggerCollider = other
        if activeState?.each("trigger", { try $0.trigger(kind, other) }) != true { process("TRIGGER \(kind.rawValue.uppercased()) 2D") }
        settle()
    }
    func onCollision(_ kind: ContactKind, _ info: Collision2D) {
        engine.playMaker.stack.append(self)
        defer { engine.playMaker.stack.removeLast() }
        collisionInfo = info
        if activeState?.each("collision", { try $0.collision(kind, info) }) != true { process("COLLISION \(kind.rawValue.uppercased()) 2D") }
        settle()
    }

    @inline(__always) fileprivate func run(_ a: Action, _ what: StaticString, _ body: () throws -> Void) {
        do { try body() } catch {
            engine.log.warnOnce("action:\(a.type):\(what):\(error)", "[playmaker] \(a.type).\(what) failed in \(label)/\(a.state.name): \(error)")
            if what.description == "enter" { a.finish() }
        }
    }

    fileprivate func onEnable() {
        isFinished = false
        if activeState == nil || restartOnEnable {
            activeState = byName[startState]
            stateEntered = false
            if started { start() }
        }
    }
    fileprivate func start() {
        started = true; isFinished = false
        engine.playMaker.stack.append(self)
        if activeState == nil { activeState = byName[startState]; stateEntered = false }
        next = activeState
        settle()
        engine.playMaker.stack.removeLast()
    }
    fileprivate func update() {
        engine.playMaker.stack.append(self)
        if !stateEntered, let s = activeState { stateEntered = true; enter(s) }
        for d in delayed {
            d.update()
            if d.fired, let i = delayed.firstIndex(where: { $0 === d }) { delayed.remove(at: i) }
        }
        if let s = activeState { s.update(); settle() }
        engine.playMaker.stack.removeLast()
    }
    fileprivate func fixedUpdate() {
        engine.playMaker.stack.append(self)
        if let s = activeState, stateEntered { s.fixedUpdate(); settle() }
        engine.playMaker.stack.removeLast()
    }
    fileprivate func lateUpdate() {
        engine.playMaker.stack.append(self)
        if let s = activeState, stateEntered { s.lateUpdate(); settle() }
        engine.playMaker.stack.removeLast()
    }
    fileprivate func onDisable() {
        if restartOnEnable {
            engine.playMaker.stack.append(self)
            if let s = activeState, stateEntered { exit(s) }
            activeState = nil
            engine.playMaker.stack.removeLast()
        }
        isFinished = true
    }

    // ---- events ----

    func process(_ name: String, sentBy: Fsm? = nil) {
        if !isActive || name.isEmpty { return }
        if !started { start() }
        guard isActive, let state = activeState else { return }
        if let sentBy { engine.playMaker.sentBy = sentBy }
        engine.playMaker.stack.append(self)
        defer { engine.playMaker.stack.removeLast() }
        if state.onEvent(name) { return }
        for t in globalTransitions where t.event == name { if transition(to: t.to) { return } }
        for t in activeState?.transitions ?? [] where t.event == name {
            engine.log.note("event", "\(label) \"\(name)\" in \(stateName)")
            if transition(to: t.to) { return }
        }
    }
    func event(_ name: String) { event(name, to: eventTarget) }
    func event(_ name: String, to target: EventTarget?) {
        if name.isEmpty { return }
        let pm = engine.playMaker
        let sender = pm.executing
        pm.sentBy = sender
        switch target?.kind ?? "Self" {
        case "Self": process(name)
        case "GameObject": pm.send(name, to: resolve(target!.gameObject), children: target!.sendToChildren.truthy, excluding: target!.excludeSelf.truthy ? self : nil, sentBy: sender)
        case "GameObjectFSM": pm.send(name, to: resolve(target!.gameObject), fsm: target!.fsmName.string)
        case "FSMComponent": target!.component?.fsm?.process(name)
        case "BroadcastAll": pm.broadcast(name, excluding: target!.excludeSelf.truthy ? self : nil, sentBy: sender)
        case let kind: engine.log.warnOnce("target:\(kind)", "[playmaker] event target \(kind) is not supported")
        }
        if pm.executing !== self {
            pm.stack.append(self)
            settle()
            pm.stack.removeLast()
        }
    }
    private func resolve(_ o: OwnerDefault) -> GameObject? { o.useOwner ? gameObject : o.target?.gameObject }
    func delay(_ name: String, to target: EventTarget?, _ seconds: Double) -> DelayedEvent {
        let d = DelayedEvent(self, target, name, seconds)
        delayed.append(d)
        return d
    }

    // ---- transitions ----

    /// Goes through the switches that were asked for.
    func settle() {
        while let to = next { switchState(to) }
        for s in states { s.loops = 0 }
    }
    private func transition(to name: String) -> Bool {
        guard let to = byName[name] else { return false }
        next = to
        if engine.playMaker.sentBy !== self { settle() }
        return true
    }
    private func switchState(_ to: FsmState) {
        if let s = activeState, stateEntered { exit(s) }
        activeState = to
        enter(to)
    }
    private func enter(_ state: FsmState) {
        eventTarget = nil
        stateEntered = true
        next = nil
        engine.log.note("state", "\(label) -> \(state.name)")
        engine.playMaker.onEnter?(self, state)
        if state.loops >= maxLoops {
            component.enabled = false
            engine.log.error("[playmaker] \(label): loop count exceeded \(maxLoops)")
        } else { state.enter() }
    }
    private func exit(_ state: FsmState) {
        previousState = state
        activeState = nil
        state.exit()
        if !keepsDelayedEvents { delayed.removeAll() }
    }
}

final class PlayMakerFSM: Component {
    private(set) var fsm: Fsm?
    override class var steps: Steps { [.fixed, .update, .late] }
    var fsmName: String { fsm?.name ?? data["fsmName"].string ?? "" }
    override func awake() throws { fsm = Fsm(self, try need(engine.scenes.fsm(for: self), "no FSM data")) }
    override func onEnable() { engine.playMaker.list.append(self); fsm?.onEnable() }
    override func start() { if let fsm, !fsm.started { fsm.start() } }
    override func update() { if let fsm, !fsm.isFinished, !fsm.manualUpdate { fsm.update() } }
    override func lateUpdate() { if let fsm, !fsm.isFinished { fsm.lateUpdate() } }
    override func fixedUpdate() { if let fsm, fsm.handlesFixedUpdate, fsm.activeState != nil { fsm.fixedUpdate() } }
    override func onDisable() {
        engine.playMaker.list.removeAll { $0 === self }
        if let fsm, !fsm.isFinished { fsm.onDisable() }
    }
    override func onDestroy() { engine.playMaker.list.removeAll { $0 === self } }
    override func receive(_ message: String, _ argument: Val) -> Bool {
        guard message == "SendEvent" else { return false }
        fsm?.event(argument.string)
        return true
    }
}
