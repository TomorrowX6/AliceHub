// Vectors are doubles, matrices are stored as floats (computed in doubles, rounded when stored). Positions read from a
// matrix are therefore float-precision, like Unity's.
import Foundation

typealias V2 = SIMD2<Double>
typealias V3 = SIMD3<Double>
typealias V4 = SIMD4<Double>   // colour rgba, rect xywh, quaternion xyzw

let deg2Rad = Double.pi / 180
let rad2Deg = 180 / Double.pi

@inline(__always) func clamp(_ v: Double, _ a: Double, _ b: Double) -> Double { v < a ? a : v > b ? b : v }
@inline(__always) func clamp01(_ v: Double) -> Double { v < 0 ? 0 : v > 1 ? 1 : v }
@inline(__always) func lerp(_ a: Double, _ b: Double, _ t: Double) -> Double { a + (b - a) * t }
@inline(__always) func sign(_ v: Double) -> Double { v > 0 ? 1 : v < 0 ? -1 : v }
@inline(__always) func hypot3(_ v: V3) -> Double { (v.x * v.x + v.y * v.y + v.z * v.z).squareRoot() }
@inline(__always) func hypot2(_ x: Double, _ y: Double) -> Double { (x * x + y * y).squareRoot() }
/// Halves go up, also for negative numbers.
@inline(__always) func roundUp(_ v: Double) -> Double { (v + 0.5).rounded(.down) }
/// Mathf.RoundToInt: halves go to the even neighbour.
func roundToInt(_ v: Double) -> Double {
    let r = roundUp(v)
    return abs(fmod(v, 1)) == 0.5 && fmod(r, 2) != 0 ? r - 1 : r
}
func toInt32(_ v: Double) -> Int { v.isFinite ? Int(Int32(truncatingIfNeeded: Int64(exactly: v.rounded(.towardZero)) ?? 0)) : 0 }

struct Mat4 {
    var m: (Float, Float, Float, Float, Float, Float, Float, Float, Float, Float, Float, Float, Float, Float, Float, Float) =
        (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)

    @inline(__always) subscript(i: Int) -> Double {
        get { withUnsafeBytes(of: m) { Double($0.load(fromByteOffset: i * 4, as: Float.self)) } }
        set { withUnsafeMutableBytes(of: &m) { $0.storeBytes(of: Float(newValue), toByteOffset: i * 4, as: Float.self) } }
    }
    var floats: [Float] { (0..<16).map { Float(self[$0]) } }

    static func trs(_ p: V3, _ q: V4, _ s: V3) -> Mat4 {
        let x2 = q.x + q.x, y2 = q.y + q.y, z2 = q.z + q.z
        let xx = q.x * x2, xy = q.x * y2, xz = q.x * z2, yy = q.y * y2, yz = q.y * z2, zz = q.z * z2
        let wx = q.w * x2, wy = q.w * y2, wz = q.w * z2
        var o = Mat4()
        o.m = (Float((1 - (yy + zz)) * s.x), Float((xy + wz) * s.x), Float((xz - wy) * s.x), 0,
               Float((xy - wz) * s.y), Float((1 - (xx + zz)) * s.y), Float((yz + wx) * s.y), 0,
               Float((xz + wy) * s.z), Float((yz - wx) * s.z), Float((1 - (xx + yy)) * s.z), 0,
               Float(p.x), Float(p.y), Float(p.z), 1)
        return o
    }
    static func * (a: Mat4, b: Mat4) -> Mat4 {
        var o = Mat4()
        withUnsafeBytes(of: a.m) { ar in withUnsafeBytes(of: b.m) { br in withUnsafeMutableBytes(of: &o.m) { or in
            let a = ar.bindMemory(to: Float.self), b = br.bindMemory(to: Float.self), o = or.bindMemory(to: Float.self)
            for i in 0..<4 {
                let b0 = Double(b[i * 4]), b1 = Double(b[i * 4 + 1]), b2 = Double(b[i * 4 + 2]), b3 = Double(b[i * 4 + 3])
                for j in 0..<4 { o[i * 4 + j] = Float(b0 * Double(a[j]) + b1 * Double(a[4 + j]) + b2 * Double(a[8 + j]) + b3 * Double(a[12 + j])) }
            }
        } } }
        return o
    }
    @inline(__always) func point(_ x: Double, _ y: Double, _ z: Double = 0) -> V3 {
        V3(Double(m.0) * x + Double(m.4) * y + Double(m.8) * z + Double(m.12),
           Double(m.1) * x + Double(m.5) * y + Double(m.9) * z + Double(m.13),
           Double(m.2) * x + Double(m.6) * y + Double(m.10) * z + Double(m.14))
    }
    @inline(__always) func point(_ p: V3) -> V3 { point(p.x, p.y, p.z) }
    var origin: V3 { V3(Double(m.12), Double(m.13), Double(m.14)) }

    static func ortho(_ l: Double, _ r: Double, _ b: Double, _ t: Double, _ n: Double, _ f: Double) -> Mat4 {
        var o = Mat4()
        o[0] = 2 / (r - l); o[5] = 2 / (t - b); o[10] = -2 / (f - n)
        o[12] = -(r + l) / (r - l); o[13] = -(t + b) / (t - b); o[14] = -(f + n) / (f - n)
        return o
    }
    var inverse: Mat4 {
        let a = (0..<16).map { self[$0] }
        let b00 = a[0] * a[5] - a[1] * a[4], b01 = a[0] * a[6] - a[2] * a[4], b02 = a[0] * a[7] - a[3] * a[4]
        let b03 = a[1] * a[6] - a[2] * a[5], b04 = a[1] * a[7] - a[3] * a[5], b05 = a[2] * a[7] - a[3] * a[6]
        let b06 = a[8] * a[13] - a[9] * a[12], b07 = a[8] * a[14] - a[10] * a[12], b08 = a[8] * a[15] - a[11] * a[12]
        let b09 = a[9] * a[14] - a[10] * a[13], b10 = a[9] * a[15] - a[11] * a[13], b11 = a[10] * a[15] - a[11] * a[14]
        var det = b00 * b11 - b01 * b10
        det = det + b02 * b09 + b03 * b08
        det = det - b04 * b07 + b05 * b06
        var o = Mat4()
        if det == 0 { return o }
        det = 1 / det
        o[0] = (a[5] * b11 - a[6] * b10 + a[7] * b09) * det
        o[1] = (a[2] * b10 - a[1] * b11 - a[3] * b09) * det
        o[2] = (a[13] * b05 - a[14] * b04 + a[15] * b03) * det
        o[3] = (a[10] * b04 - a[9] * b05 - a[11] * b03) * det
        o[4] = (a[6] * b08 - a[4] * b11 - a[7] * b07) * det
        o[5] = (a[0] * b11 - a[2] * b08 + a[3] * b07) * det
        o[6] = (a[14] * b02 - a[12] * b05 - a[15] * b01) * det
        o[7] = (a[8] * b05 - a[10] * b02 + a[11] * b01) * det
        o[8] = (a[4] * b10 - a[5] * b08 + a[7] * b06) * det
        o[9] = (a[1] * b08 - a[0] * b10 - a[3] * b06) * det
        o[10] = (a[12] * b04 - a[13] * b02 + a[15] * b00) * det
        o[11] = (a[9] * b02 - a[8] * b04 - a[11] * b00) * det
        o[12] = (a[5] * b07 - a[4] * b09 - a[6] * b06) * det
        o[13] = (a[0] * b09 - a[1] * b07 + a[2] * b06) * det
        o[14] = (a[13] * b01 - a[12] * b03 - a[14] * b00) * det
        o[15] = (a[8] * b03 - a[9] * b01 + a[10] * b00) * det
        return o
    }
}

func quatMul(_ a: V4, _ b: V4) -> V4 {
    V4(a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y,
       a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
       a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w,
       a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z)
}
func quatInverse(_ q: V4) -> V4 { V4(-q.x, -q.y, -q.z, q.w) }
/// Degrees, applied Z, then X, then Y.
func quatFromEuler(_ e: V3) -> V4 {
    let hx = e.x * deg2Rad / 2, hy = e.y * deg2Rad / 2, hz = e.z * deg2Rad / 2
    return quatMul(quatMul(V4(0, sin(hy), 0, cos(hy)), V4(sin(hx), 0, 0, cos(hx))), V4(0, 0, sin(hz), cos(hz)))
}
func quatToEuler(_ q: V4) -> V3 {
    let (x, y, z, w) = (q.x, q.y, q.z, q.w)
    let sinX = 2 * (w * x - y * z)
    var ex, ey, ez: Double
    if abs(sinX) >= 0.99999 {
        ex = sign(sinX) * Double.pi / 2
        ey = atan2(2 * (x * z - w * y), 1 - 2 * (y * y + z * z)) * -1
        ez = 0
    } else {
        ex = asin(sinX)
        ey = atan2(2 * (x * z + w * y), 1 - 2 * (x * x + y * y))
        ez = atan2(2 * (x * y + w * z), 1 - 2 * (x * x + z * z))
    }
    func n(_ r: Double) -> Double { var d = fmod(r * rad2Deg, 360); if d < 0 { d += 360 }; return d }
    return V3(n(ex), n(ey), n(ez))
}
func rotate(_ q: V4, _ v: V3) -> V3 {
    let (x, y, z, w) = (q.x, q.y, q.z, q.w)
    let ix = w * v.x + y * v.z - z * v.y, iy = w * v.y + z * v.x - x * v.z
    let iz = w * v.z + x * v.y - y * v.x, iw = -x * v.x - y * v.y - z * v.z
    let rx = ix * w + iw * -x + iy * -z - iz * -y
    let ry = iy * w + iw * -y + iz * -x - ix * -z
    let rz = iz * w + iw * -z + ix * -y - iy * -x
    return V3(rx, ry, rz)
}
