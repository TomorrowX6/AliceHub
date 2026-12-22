// Unity coroutines: stepped once per frame after Update, stopped with their GameObject (not with the component's enabled).
import Foundation

final class Coroutine {
    enum Yield { case frame, seconds(Double), until(Coroutine), done }
    fileprivate let owner: Component?
    fileprivate let step: () throws -> Yield
    fileprivate var wait = Yield.frame
    fileprivate(set) var done = false
    fileprivate var until = 0.0
    fileprivate init(_ owner: Component?, _ step: @escaping () throws -> Yield) { self.owner = owner; self.step = step }
    func stop() { done = true }
    fileprivate func run() {
        do {
            wait = try step()
            if case .done = wait { done = true }
            if case .seconds(let s) = wait { until = engine.time.time + s }
        } catch {
            done = true
            engine.log.error("coroutine of \(owner?.type ?? "?") failed: \(error)")
        }
    }
}

final class Coroutines {
    private var running: [Coroutine] = []
    /// `step` is called again and again, the first time right now, until it returns `.done`.
    @discardableResult
    func start(_ owner: Component?, _ step: @escaping () throws -> Coroutine.Yield) -> Coroutine {
        let co = Coroutine(owner, step)
        co.run()
        if !co.done { running.append(co) }
        return co
    }
    func stopAll(_ owner: Component) { for co in running where co.owner === owner { co.done = true } }
    func run() {
        let list = running
        running = []
        for co in list where !co.done {
            if let o = co.owner, o.isDestroyed || !o.gameObject.activeInHierarchy { co.done = true; continue }
            if case .seconds = co.wait, engine.time.time < co.until { running.append(co); continue }
            if case .until(let other) = co.wait, !other.done { running.append(co); continue }
            co.run()
            if !co.done { running.append(co) }
        }
    }
}
