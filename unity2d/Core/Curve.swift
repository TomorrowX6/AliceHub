// UnityEngine.AnimationCurve: cubic Hermite between keys, an infinite slope is a step.
import Foundation

struct AnimationCurve {
    struct Key { var time, value, inSlope, outSlope: Double }
    var keys: [Key]
    var pre = 0, post = 0   // 2 loop, 4 ping-pong, anything else holds the end value

    init(keys: [Key]) { self.keys = keys }
    init?(_ j: J) {
        guard let list = j["m_Curve"].array ?? j["keys"].array ?? j.array else { return nil }
        keys = list.map { Key(time: $0["time"].double ?? 0, value: $0["value"].double ?? 0, inSlope: $0["inSlope"].double ?? 0, outSlope: $0["outSlope"].double ?? 0) }
        pre = j["m_PreInfinity"].int ?? 0; post = j["m_PostInfinity"].int ?? 0
    }

    func evaluate(_ at: Double) -> Double {
        guard let first = keys.first, let last = keys.last else { return 0 }
        if keys.count == 1 { return first.value }
        var t = at
        let t0 = first.time, t1 = last.time, len = t1 - t0
        if len > 0, t < t0 || t > t1 {
            let mode = t < t0 ? pre : post
            if mode == 2 { t = t0 + fmod(fmod(t - t0, len) + len, len) }
            else if mode == 4 { let c = fmod(fmod(t - t0, 2 * len) + 2 * len, 2 * len); t = t0 + (c > len ? 2 * len - c : c) }
        }
        if t <= t0 { return first.value }
        if t >= t1 { return last.value }
        var i = 0
        while i < keys.count - 2, t > keys[i + 1].time { i += 1 }
        let a = keys[i], b = keys[i + 1], dt = b.time - a.time
        if dt <= 0 { return b.value }
        if !a.outSlope.isFinite || !b.inSlope.isFinite || abs(a.outSlope) > 1e29 || abs(b.inSlope) > 1e29 { return a.value }
        let s = (t - a.time) / dt, s2 = s * s, s3 = s2 * s, m0 = a.outSlope * dt, m1 = b.inSlope * dt
        let p = (2 * s3 - 3 * s2 + 1) * a.value + (s3 - 2 * s2 + s) * m0
        return p + (-2 * s3 + 3 * s2) * b.value + (s3 - s2) * m1
    }
}
