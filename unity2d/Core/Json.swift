// JSON as exported by the converter. A missing key and null read the same.
import Foundation

final class JObject {
    fileprivate(set) var keys: [String] = []
    fileprivate(set) var map: [String: J] = [:]
    subscript(k: String) -> J {
        get { map[k] ?? .null }
        set { if map.updateValue(newValue, forKey: k) == nil { keys.append(k) } }
    }
}

enum J {
    case null, bool(Bool), num(Double), str(String), arr([J]), obj(JObject)

    subscript(k: String) -> J { if case .obj(let o) = self { return o[k] }; return .null }
    subscript(i: Int) -> J { if case .arr(let a) = self, a.indices.contains(i) { return a[i] }; return .null }
    var isNull: Bool { if case .null = self { return true }; return false }
    var double: Double? { switch self { case .num(let n): return n; case .bool(let b): return b ? 1 : 0; default: return nil } }
    var int: Int? { double.map(toInt32) }
    var string: String? { if case .str(let s) = self { return s }; return nil }
    var array: [J]? { if case .arr(let a) = self { return a }; return nil }
    var object: JObject? { if case .obj(let o) = self { return o }; return nil }
    /// true, a number but 0, a string but "", any object
    var truthy: Bool {
        switch self {
        case .null: return false
        case .bool(let b): return b
        case .num(let n): return n != 0 && !n.isNaN
        case .str(let s): return !s.isEmpty
        default: return true
        }
    }
    var doubles: [Double]? { array?.map { $0.double ?? 0 } }
    var v2: V2? {
        if let a = doubles, a.count >= 2 { return V2(a[0], a[1]) }
        if object != nil, let x = self["x"].double, let y = self["y"].double { return V2(x, y) }
        return nil
    }
    var v3: V3? {
        if let a = doubles, a.count >= 3 { return V3(a[0], a[1], a[2]) }
        if object != nil, let x = self["x"].double, let y = self["y"].double { return V3(x, y, self["z"].double ?? 0) }
        return nil
    }
    var v4: V4? {
        if let a = doubles, a.count >= 4 { return V4(a[0], a[1], a[2], a[3]) }
        if object != nil {
            if let r = self["r"].double { return V4(r, self["g"].double ?? 0, self["b"].double ?? 0, self["a"].double ?? 1) }
            if let x = self["x"].double { return V4(x, self["y"].double ?? 0, self["z"].double ?? 0, self["w"].double ?? 0) }
        }
        return nil
    }
    /// (key, value) in file order.
    var entries: [(String, J)] { object.map { o in o.keys.map { ($0, o[$0]) } } ?? [] }

    static func parse(_ data: Data) throws -> J { try data.withUnsafeBytes { try JParser($0.bindMemory(to: UInt8.self)).run() } }
}

struct JsonError: Error, LocalizedError { let at: Int; var errorDescription: String? { "broken JSON at byte \(at)" } }

private struct JParser {
    let b: UnsafeBufferPointer<UInt8>
    var i = 0
    init(_ b: UnsafeBufferPointer<UInt8>) { self.b = b }
    mutating func run() throws -> J {
        let v = try value(0)
        space()
        if i != b.count { throw JsonError(at: i) }
        return v
    }
    mutating func space() { while i < b.count, b[i] == 32 || b[i] == 10 || b[i] == 13 || b[i] == 9 { i += 1 } }
    mutating func word(_ s: StaticString) throws {
        guard i + s.utf8CodeUnitCount <= b.count, memcmp(b.baseAddress! + i, s.utf8Start, s.utf8CodeUnitCount) == 0 else { throw JsonError(at: i) }
        i += s.utf8CodeUnitCount
    }
    mutating func value(_ depth: Int) throws -> J {
        space()
        guard i < b.count, depth < 500 else { throw JsonError(at: i) }
        switch b[i] {
        case UInt8(ascii: "{"):
            i += 1
            let o = JObject()
            space()
            if i < b.count, b[i] == UInt8(ascii: "}") { i += 1; return .obj(o) }
            while true {
                space()
                let k = try string()
                space()
                guard i < b.count, b[i] == UInt8(ascii: ":") else { throw JsonError(at: i) }
                i += 1
                o[k] = try value(depth + 1)
                space()
                guard i < b.count else { throw JsonError(at: i) }
                i += 1
                if b[i - 1] == UInt8(ascii: "}") { return .obj(o) }
                if b[i - 1] != UInt8(ascii: ",") { throw JsonError(at: i) }
            }
        case UInt8(ascii: "["):
            i += 1
            var a: [J] = []
            space()
            if i < b.count, b[i] == UInt8(ascii: "]") { i += 1; return .arr(a) }
            while true {
                a.append(try value(depth + 1))
                space()
                guard i < b.count else { throw JsonError(at: i) }
                i += 1
                if b[i - 1] == UInt8(ascii: "]") { return .arr(a) }
                if b[i - 1] != UInt8(ascii: ",") { throw JsonError(at: i) }
            }
        case UInt8(ascii: "\""): return .str(try string())
        case UInt8(ascii: "t"): try word("true"); return .bool(true)
        case UInt8(ascii: "f"): try word("false"); return .bool(false)
        case UInt8(ascii: "n"): try word("null"); return .null
        default:
            let from = i
            while i < b.count, (b[i] >= 48 && b[i] <= 57) || b[i] == 45 || b[i] == 43 || b[i] == 46 || b[i] == 69 || b[i] == 101 { i += 1 }
            guard i > from, i - from < 64 else { throw JsonError(at: i) }
            return try withUnsafeTemporaryAllocation(of: CChar.self, capacity: i - from + 1) { t in
                for k in 0..<(i - from) { t[k] = CChar(bitPattern: b[from + k]) }
                t[i - from] = 0
                var end: UnsafeMutablePointer<CChar>?
                let n = strtod(t.baseAddress!, &end)
                guard end == t.baseAddress! + (i - from) else { throw JsonError(at: from) }
                return .num(n)
            }
        }
    }
    mutating func string() throws -> String {
        guard i < b.count, b[i] == UInt8(ascii: "\"") else { throw JsonError(at: i) }
        i += 1
        let from = i
        while i < b.count, b[i] != 34, b[i] != 92 { i += 1 }
        guard i < b.count else { throw JsonError(at: i) }
        if b[i] == 34 { i += 1; return String(decoding: b[from..<(i - 1)], as: UTF8.self) }
        var out = Array(b[from..<i]), units: [UInt16] = []
        func flush() { if !units.isEmpty { out += Array(String(decoding: units, as: UTF16.self).utf8); units.removeAll() } }
        while i < b.count {
            let c = b[i]; i += 1
            if c == 34 { flush(); return String(decoding: out, as: UTF8.self) }
            if c != 92 { flush(); out.append(c); continue }
            guard i < b.count else { break }
            let e = b[i]; i += 1
            if e == UInt8(ascii: "u") {
                guard i + 4 <= b.count, let u = UInt16(String(decoding: b[i..<(i + 4)], as: UTF8.self), radix: 16) else { break }
                units.append(u); i += 4
                continue
            }
            flush()
            switch e {
            case UInt8(ascii: "n"): out.append(10)
            case UInt8(ascii: "t"): out.append(9)
            case UInt8(ascii: "r"): out.append(13)
            case UInt8(ascii: "b"): out.append(8)
            case UInt8(ascii: "f"): out.append(12)
            default: out.append(e)
            }
        }
        throw JsonError(at: i)
    }
}
