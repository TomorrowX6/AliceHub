// PlayMaker variables and action parameters.
import Foundation

enum Val {
    case null, bool(Bool), num(Double), str(String), v2(V2), v3(V3), v4(V4), obj(UObject), arr([Val])

    var isNull: Bool { if case .null = self { return true }; return false }
    var truthy: Bool {
        switch self {
        case .null: return false
        case .bool(let b): return b
        case .num(let n): return n != 0 && !n.isNaN
        case .str(let s): return !s.isEmpty
        default: return true
        }
    }
    var number: Double {
        switch self {
        case .num(let n): return n
        case .bool(let b): return b ? 1 : 0
        case .str(let s): return Double(s) ?? .nan
        default: return 0
        }
    }
    var string: String { if case .str(let s) = self { return s }; return isNull ? "" : text }
    var object: UObject? { if case .obj(let o) = self { return o }; return nil }
    var array: [Val] { if case .arr(let a) = self { return a }; return [] }
    var vec2: V2 { switch self { case .v2(let v): return v; case .v3(let v): return V2(v.x, v.y); case .v4(let v): return V2(v.x, v.y); default: return .zero } }
    var vec3: V3 { switch self { case .v2(let v): return V3(v.x, v.y, 0); case .v3(let v): return v; case .v4(let v): return V3(v.x, v.y, v.z); default: return .zero } }
    var vec4: V4 { switch self { case .v2(let v): return V4(v.x, v.y, 0, 0); case .v3(let v): return V4(v, 0); case .v4(let v): return v; default: return .zero } }
    /// The same value or the very same object.
    static func same(_ a: Val, _ b: Val) -> Bool {
        switch (a, b) {
        case (.null, .null): return true
        case (.bool(let x), .bool(let y)): return x == y
        case (.num(let x), .num(let y)): return x == y
        case (.str(let x), .str(let y)): return x == y
        case (.v2(let x), .v2(let y)): return x == y
        case (.v3(let x), .v3(let y)): return x == y
        case (.v4(let x), .v4(let y)): return x == y
        case (.obj(let x), .obj(let y)): return x === y
        default: return false
        }
    }
    /// How a script would print it.
    var text: String {
        func n(_ d: Double) -> String { d == d.rounded() && abs(d) < 1e15 ? String(Int64(d)) : String(d) }
        switch self {
        case .null: return "null"
        case .bool(let b): return b ? "true" : "false"
        case .num(let d): return d.isFinite ? n(d) : "\(d)"
        case .str(let s): return s
        case .v2(let v): return "\(n(v.x)),\(n(v.y))"
        case .v3(let v): return "\(n(v.x)),\(n(v.y)),\(n(v.z))"
        case .v4(let v): return "\(n(v.x)),\(n(v.y)),\(n(v.z)),\(n(v.w))"
        case .obj(let o): return "<\(o.type) \(o.name)>"
        case .arr(let a): return a.map(\.text).joined(separator: ",")
        }
    }
    static func ref(_ o: UObject?) -> Val { o.map { .obj($0) } ?? .null }

    static func initial(_ type: String) -> Val {
        switch type {
        case "float", "int", "enum": return .num(0)
        case "bool": return .bool(false)
        case "string": return .str("")
        case "vector2": return .v2(.zero)
        case "vector3": return .v3(.zero)
        case "color", "rect", "quaternion": return .v4(.zero)
        case "array": return .arr([])
        default: return .null
        }
    }
    /// An exported constant of the given variable type.
    static func constant(_ type: String, _ j: J) -> Val {
        switch type {
        case "gameObject":
            let o = resolve(j.string)
            return .ref(o is Prefab ? o : o?.ownerObject ?? o)
        case "object", "material", "texture": return .ref(resolve(j.string))
        case "bool": return .bool(j.truthy)
        case "vector2": return j.v2.map { .v2($0) } ?? initial(type)
        case "vector3": return j.v3.map { .v3($0) } ?? initial(type)
        case "color", "rect", "quaternion": return j.v4.map { .v4($0) } ?? initial(type)
        default:
            switch j {
            case .num(let n): return .num(n)
            case .str(let s): return .str(s)
            case .bool(let b): return .bool(b)
            default: return type == "string" && !j.isNull ? .null : initial(type)
            }
        }
    }
    /// Objects of the scene first, then assets.
    static func resolve(_ id: String?) -> UObject? {
        guard let id, !id.isEmpty else { return nil }
        if let o = engine.world.byId[id] ?? engine.assets.get(id) { return o }
        engine.log.warnOnce("ref:\(id)", "unresolved reference \(id)")
        return nil
    }
    static func list(_ a: J) -> [Val] { a["values"].array?.map { constant(a["type"].string ?? "", $0) } ?? [] }
}

/// FsmFloat, FsmInt and so on: one holder shared by everything that names it. A constant parameter is a holder without a name.
final class Var {
    let name: String, type: String
    var value: Val
    let isNone: Bool
    var elementType = "", objectType: String?
    init(_ name: String, _ type: String, _ value: Val, isNone: Bool = false) { self.name = name; self.type = type; self.value = value; self.isNone = isNone }
    static func none(_ type: String) -> Var { Var("", type, .initial(type), isNone: true) }

    var number: Double { value.number }
    var truthy: Bool { value.truthy }
    var string: String { value.string }
    var gameObject: GameObject? { value.object as? GameObject }

    static func table(_ list: J) -> [String: Var] {
        var out: [String: Var] = [:]
        for e in list.array ?? [] {
            let name = e["name"].string ?? "", type = e["type"].string ?? ""
            let v = Var(name, type, type == "array" ? .arr(.init(Val.list(e["v"]))) : .constant(type, e["v"]))
            v.elementType = e["v"]["type"].string ?? "unknown"
            v.objectType = e["objectType"].string
            out[name] = v
        }
        return out
    }
}

/// "Use the owner" or a GameObject.
final class OwnerDefault {
    let useOwner: Bool, target: Var?
    init(_ p: J, _ fsm: Fsm) {
        useOwner = p["owner"].truthy
        if useOwner { target = nil }
        else if let n = p["var"].string, !n.isEmpty { target = fsm.variable(n, "gameObject") }
        else if p["none"].truthy { target = Var("", "gameObject", .null, isNone: true) }
        else { target = Var("", "gameObject", .constant("gameObject", p["go"])) }
    }
}
final class EventTarget {
    let kind: String, excludeSelf: Var, gameObject: OwnerDefault, fsmName: Var, sendToChildren: Var, component: PlayMakerFSM?
    init(_ p: J, _ fsm: Fsm) {
        kind = p["target"].string ?? "Self"
        excludeSelf = Param.named(p["excludeSelf"], "bool", fsm)
        gameObject = OwnerDefault(p["gameObject"], fsm)
        fsmName = Param.named(p["fsmName"], "string", fsm)
        sendToChildren = Param.named(p["sendToChildren"], "bool", fsm)
        component = Val.resolve(p["fsmComponent"].string) as? PlayMakerFSM
    }
}
final class FsmVarParam {
    let type: String, isNone: Bool, target: Var?
    init(_ p: J, _ fsm: Fsm) {
        type = p["type"].string ?? ""
        if case .obj(let o) = p, o.keys.contains("var") {
            let n = p["var"].string ?? ""
            target = n.isEmpty ? nil : fsm.variable(n, type)
            isNone = n.isEmpty
        } else {
            target = Var("", type, type == "array" ? .arr(Val.list(p["v"])) : .constant(type, p["v"]))
            isNone = false
        }
    }
    var value: Val { get { target?.value ?? .null } set { target?.value = newValue } }
}
/// FsmProperty and FunctionCall.
final class PropertyParam {
    let target: Var?, targetType: String, property: String, function: String, parameterType: String
    private(set) var parameters: [String: Var] = [:]
    init(_ p: J, _ fsm: Fsm) {
        target = p["target"].truthy ? Param.named(p["target"], "object", fsm) : nil
        targetType = p["targetType"].string ?? ""; property = p["property"].string ?? ""
        function = p["function"].string ?? ""; parameterType = p["parameterType"].string ?? ""
        for (k, type) in ["BoolParameter": "bool", "FloatParameter": "float", "IntParameter": "int", "GameObjectParameter": "gameObject",
                          "StringParameter": "string", "Vector2Parameter": "vector2", "Vector3Parameter": "vector3", "RectParamater": "rect",
                          "QuaternionParameter": "quaternion", "ObjectParameter": "object", "MaterialParameter": "material",
                          "TextureParameter": "texture", "ColorParameter": "color", "EnumParameter": "enum", "ArrayParameter": "array"]
            where p[k].truthy { parameters[type] = Param.named(p[k], type, fsm) }
    }
}

enum Param {
    case raw(J), variable(Var), owner(OwnerDefault), target(EventTarget), fsmVar(FsmVarParam), property(PropertyParam), object(UObject?)
    case list([Param]), group([String: Param])

    private static let types = ["FsmFloat": "float", "FsmInt": "int", "FsmBool": "bool", "FsmString": "string", "FsmVector2": "vector2",
        "FsmVector3": "vector3", "FsmColor": "color", "FsmRect": "rect", "FsmQuaternion": "quaternion", "FsmGameObject": "gameObject",
        "FsmObject": "object", "FsmMaterial": "material", "FsmTexture": "texture", "FsmEnum": "enum", "FsmArray": "array"]

    static func wrap(_ p: J, _ fsm: Fsm) -> Param {
        if let a = p.array { return .list(a.map { wrap($0, fsm) }) }
        guard let o = p.object else { return .raw(p) }
        let t = p["t"].string ?? ""
        if let type = types[t] {
            if let n = p["var"].string, !n.isEmpty { return .variable(fsm.variable(n, type)) }
            if type == "array" {
                let v = Var("", type, .arr(Val.list(p["array"])))
                v.elementType = p["array"]["type"].string ?? "unknown"
                return .variable(v)
            }
            if p["none"].truthy { return .variable(.none(type)) }
            let v = Var("", type, .constant(type, p["v"]))
            v.objectType = p["objectType"].string
            return .variable(v)
        }
        switch t {
        case "FsmOwnerDefault": return .owner(OwnerDefault(p, fsm))
        case "ObjectReference": return .object(Val.constant("object", p["ref"]).object)
        case "GameObject": return .object(Val.constant("gameObject", p["ref"]).object)
        case "FsmEventTarget": return .target(EventTarget(p, fsm))
        case "FsmVar": return .fsmVar(FsmVarParam(p, fsm))
        case "FsmProperty", "FunctionCall": return .property(PropertyParam(p, fsm))
        case "Color", "Vector2", "Vector3", "Vector4", "Rect", "Quaternion": return .raw(p)
        default:
            if p["$class"].isNull { return .raw(p) }
            return .group(Dictionary(uniqueKeysWithValues: o.keys.filter { $0 != "$class" }.map { ($0, wrap(o[$0], fsm)) }))
        }
    }
    /// A value inside another structure, where the export leaves the type out.
    static func named(_ p: J, _ type: String, _ fsm: Fsm) -> Var {
        guard p.truthy else { return .none(type) }
        if let n = p["var"].string, !n.isEmpty { return fsm.variable(n, type) }
        if p["none"].truthy { return .none(type) }
        if p["array"].truthy || type == "array" {
            let v = Var("", "array", .arr(Val.list(p["array"])))
            v.elementType = p["array"]["type"].string ?? "unknown"
            return v
        }
        return Var("", type, .constant(type, p["v"]))
    }
}
