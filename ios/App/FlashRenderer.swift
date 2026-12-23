import CoreGraphics
import CoreText
import Foundation
import ImageIO
import Metal

/// flash/ (C) が作った描き方 (fl_scene) を Metal で描く。
///
/// 塗りは輪郭をそのまま扇形の三角形にしたもので、重なりの偶奇を stencil の最上位ビットに取ってから枠ごと塗る。
/// マスクは残りの 7 ビットを 1 段に 1 つ使う。影やぼかし・乗算は、先に別のテクスチャへ描いてから重ねる。
final class FlashRenderer {
    struct Stats { var draws = 0, groups = 0, groupHits = 0, textures = 0, textureBytes = 0, meshBytes = 0, failures = 0 }
    private(set) var stats = Stats()

    let device: MTLDevice
    private let queue: MTLCommandQueue
    private let stencilOnly, paint, picture, multiply, blur, effect: MTLRenderPipelineState
    private let samplers: [MTLSamplerState]            // [なめらか?][繰り返す?] を 2 ビットで
    private var stencils: [Stencil: MTLDepthStencilState] = [:]
    private static let samples = 4
    private static let coverBit: UInt32 = 0x80

    init?(device: MTLDevice) {
        self.device = device
        guard let queue = device.makeCommandQueue(), let library = try? device.makeLibrary(source: Self.shaders, options: nil) else { return nil }
        self.queue = queue
        func pipeline(_ vertex: String, _ fragment: String?, stage: Bool, write: Bool = true, multiply: Bool = false) -> MTLRenderPipelineState? {
            let d = MTLRenderPipelineDescriptor()
            d.vertexFunction = library.makeFunction(name: vertex)
            d.fragmentFunction = fragment.flatMap(library.makeFunction)
            let color = d.colorAttachments[0]!
            color.pixelFormat = .bgra8Unorm
            if stage {
                d.rasterSampleCount = Self.samples
                d.stencilAttachmentPixelFormat = .stencil8
                color.isBlendingEnabled = write
                color.sourceRGBBlendFactor = multiply ? .destinationColor : .one
                color.destinationRGBBlendFactor = .oneMinusSourceAlpha
                color.sourceAlphaBlendFactor = .one
                color.destinationAlphaBlendFactor = .oneMinusSourceAlpha
            }
            if !write { color.writeMask = [] }
            return try? device.makeRenderPipelineState(descriptor: d)
        }
        guard let a = pipeline("fl_vertex", nil, stage: true, write: false), let b = pipeline("fl_vertex", "fl_paint", stage: true),
              let c = pipeline("fl_vertex", "fl_picture", stage: true), let d = pipeline("fl_vertex", "fl_picture", stage: true, multiply: true),
              let e = pipeline("fl_full", "fl_blur", stage: false), let f = pipeline("fl_full", "fl_effect", stage: false) else { return nil }
        (stencilOnly, paint, picture, multiply, blur, effect) = (a, b, c, d, e, f)
        samplers = (0..<4).compactMap { bits in
            let s = MTLSamplerDescriptor()
            s.minFilter = bits & 1 != 0 ? .linear : .nearest
            s.magFilter = s.minFilter
            s.sAddressMode = bits & 2 != 0 ? .repeat : .clampToEdge
            s.tAddressMode = s.sAddressMode
            return device.makeSamplerState(descriptor: s)
        }
        guard samplers.count == 4 else { return nil }
    }

    // ---- 1 画面 ----

    /// 描く範囲 (ステージの座標) と、1 単位あたりの画素数。
    struct Region: Equatable { var x, y: Float; var width, height: Int; var scale: Float }

    private struct Pass { let commands: MTLCommandBuffer; let player: OpaquePointer; let scene: fl_scene; let stage: SIMD4<Float> }

    /// `target` 全体に `region` を描く。`after` は送る直前に呼ぶ (画面に出す予約など)。
    @discardableResult
    func render(player: OpaquePointer, scene: fl_scene, region: Region, stage: CGSize, to target: MTLTexture, after: (MTLCommandBuffer) -> Void = { _ in }) -> MTLCommandBuffer? {
        guard let commands = queue.makeCommandBuffer() else { return nil }
        stats.draws = 0
        clock += 1
        let pass = Pass(commands: commands, player: player, scene: scene, stage: SIMD4(0, 0, Float(stage.width), Float(stage.height)))
        let back = scene.background
        list(pass, 0..<Int(scene.cmd_count), region, target, clear: MTLClearColor(red: Double(back.0), green: Double(back.1), blue: Double(back.2), alpha: 1))
        after(commands)
        commands.commit()
        trim()
        return commands
    }

    private struct VertexUniforms { var linear: SIMD4<Float>; var move: SIMD4<Float>; var size: SIMD4<Float> }
    private struct PaintUniforms {
        var mul = SIMD4<Float>(repeating: 1), add = SIMD4<Float>(), color = SIMD4<Float>(), inverse = SIMD4<Float>(1, 0, 0, 1), move = SIMD4<Float>(0, 0, 1, 1)
        var info = SIMD4<Int32>()                       // 塗り方, 色の数
        var at = (SIMD4<Float>(), SIMD4<Float>(), SIMD4<Float>(), SIMD4<Float>())
        var colors: (SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>,
                     SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>, SIMD4<Float>)
            = (.zero, .zero, .zero, .zero, .zero, .zero, .zero, .zero, .zero, .zero, .zero, .zero, .zero, .zero, .zero, .zero)
    }
    private struct Stencil: Hashable { var compare: UInt; var pass, fail: UInt; var read, write: UInt32 }
    private struct Layer { let texture: MTLTexture; let region: Region }

    private func command(_ pass: Pass, _ i: Int) -> fl_cmd { pass.scene.cmds[i] }

    private func groupEnd(_ pass: Pass, _ start: Int, _ limit: Int) -> Int {
        var depth = 0
        for i in start..<limit {
            let type = Int(pass.scene.cmds[i].type)
            if type == FL_CMD_GROUP_BEGIN { depth += 1 } else if type == FL_CMD_GROUP_END { depth -= 1; if depth == 0 { return i } }
        }
        return limit
    }

    private func list(_ pass: Pass, _ range: Range<Int>, _ region: Region, _ target: MTLTexture, clear: MTLClearColor) {
        // 別のテクスチャに描くものは、この面を開く前に済ませる
        var layers: [Int: Layer] = [:]
        var i = range.lowerBound
        while i < range.upperBound {
            if Int(pass.scene.cmds[i].type) == FL_CMD_GROUP_BEGIN {
                let end = groupEnd(pass, i, range.upperBound)
                layers[i] = group(pass, i, end, region.scale)
                i = end
            }
            i += 1
        }
        guard let encoder = stageEncoder(pass.commands, target, clear) else { stats.failures += 1; return }
        var level = 0, masking = false, marks: [Bool] = []
        i = range.lowerBound
        while i < range.upperBound {
            let c = command(pass, i)
            switch Int(c.type) {
            case FL_CMD_SHAPE: shape(pass, encoder, c, region, level, masking)
            case FL_CMD_TEXT: if !masking { text(pass, encoder, c, region, level) }
            case FL_CMD_MASK_BEGIN: masking = true
            case FL_CMD_MASK_USE:
                masking = false
                marks.append(level < 7)
                if level < 7 { level += 1 }
            case FL_CMD_MASK_END:
                if marks.popLast() == true {
                    level -= 1
                    encoder.setRenderPipelineState(stencilOnly)
                    set(encoder, Stencil(compare: MTLCompareFunction.always.rawValue, pass: MTLStencilOperation.zero.rawValue, fail: MTLStencilOperation.zero.rawValue, read: 0xFF, write: 1 << UInt32(level)), 0)
                    quad(encoder, box(region), .init(linear: SIMD4(1, 0, 0, 1), move: SIMD4(0, 0, region.x, region.y), size: size(region)))
                }
            case FL_CMD_GROUP_BEGIN:
                if let layer = layers[i] { composite(encoder, layer, c, region, level) }
                i = groupEnd(pass, i, range.upperBound)
            default: break
            }
            i += 1
        }
        encoder.endEncoding()
    }

    private func stageEncoder(_ commands: MTLCommandBuffer, _ target: MTLTexture, _ clear: MTLClearColor) -> MTLRenderCommandEncoder? {
        func attachment(_ format: MTLPixelFormat) -> MTLTexture? {
            let d = MTLTextureDescriptor()
            d.textureType = .type2DMultisample
            d.pixelFormat = format
            d.width = target.width
            d.height = target.height
            d.sampleCount = Self.samples
            d.usage = .renderTarget
            #if os(iOS) && !targetEnvironment(simulator)
            d.storageMode = .memoryless
            #else
            d.storageMode = .private
            #endif
            return device.makeTexture(descriptor: d)
        }
        let key = target.width << 20 | target.height
        if attachments?.key != key {
            guard let color = attachment(.bgra8Unorm), let stencil = attachment(.stencil8) else { return nil }
            attachments = (key, color, stencil)
        }
        guard let attachments else { return nil }
        let d = MTLRenderPassDescriptor()
        d.colorAttachments[0].texture = attachments.color
        d.colorAttachments[0].resolveTexture = target
        d.colorAttachments[0].loadAction = .clear
        d.colorAttachments[0].clearColor = clear
        d.colorAttachments[0].storeAction = .multisampleResolve
        d.stencilAttachment.texture = attachments.stencil
        d.stencilAttachment.loadAction = .clear
        d.stencilAttachment.storeAction = .dontCare
        return commands.makeRenderCommandEncoder(descriptor: d)
    }
    private var attachments: (key: Int, color: MTLTexture, stencil: MTLTexture)?

    // ---- 部品 ----

    private func size(_ r: Region) -> SIMD4<Float> { SIMD4(Float(r.width) / r.scale, Float(r.height) / r.scale, 0, 0) }
    private func box(_ r: Region) -> SIMD4<Float> { SIMD4(r.x, r.y, r.x + Float(r.width) / r.scale, r.y + Float(r.height) / r.scale) }

    private func set(_ encoder: MTLRenderCommandEncoder, _ s: Stencil, _ reference: UInt32) {
        var state = stencils[s]
        if state == nil {
            let face = MTLStencilDescriptor()
            face.stencilCompareFunction = MTLCompareFunction(rawValue: s.compare) ?? .always
            face.depthStencilPassOperation = MTLStencilOperation(rawValue: s.pass) ?? .keep
            face.depthFailureOperation = .keep
            face.stencilFailureOperation = MTLStencilOperation(rawValue: s.fail) ?? .keep
            face.readMask = s.read
            face.writeMask = s.write
            let d = MTLDepthStencilDescriptor()
            d.frontFaceStencil = face
            d.backFaceStencil = face
            state = device.makeDepthStencilState(descriptor: d)
            stencils[s] = state
        }
        encoder.setDepthStencilState(state)
        encoder.setStencilReferenceValue(reference)
    }

    private func quad(_ encoder: MTLRenderCommandEncoder, _ b: SIMD4<Float>, _ uniforms: VertexUniforms) {
        var u = uniforms
        var corners = [SIMD2(b.x, b.y), SIMD2(b.z, b.y), SIMD2(b.x, b.w), SIMD2(b.z, b.w)]
        encoder.setVertexBytes(&corners, length: MemoryLayout<SIMD2<Float>>.stride * 4, index: 0)
        encoder.setVertexBytes(&u, length: MemoryLayout<VertexUniforms>.stride, index: 1)
        encoder.drawPrimitives(type: .triangleStrip, vertexStart: 0, vertexCount: 4)
    }

    private func vertexUniforms(_ m: fl_mat, _ r: Region) -> VertexUniforms {
        VertexUniforms(linear: SIMD4(m.a, m.b, m.c, m.d), move: SIMD4(m.tx, m.ty, r.x, r.y), size: size(r))
    }

    private func shape(_ pass: Pass, _ encoder: MTLRenderCommandEncoder, _ c: fl_cmd, _ region: Region, _ level: Int, _ masking: Bool) {
        guard let mesh = mesh(pass.player, c.mesh) else { return }
        let below: UInt32 = (1 << UInt32(level)) - 1, cover = Self.coverBit
        // 画面の外なら描かない
        let b = mesh.box, m = c.m
        let xs = [m.a * b.x + m.c * b.y, m.a * b.z + m.c * b.y, m.a * b.x + m.c * b.w, m.a * b.z + m.c * b.w].map { $0 + m.tx }
        let ys = [m.b * b.x + m.d * b.y, m.b * b.z + m.d * b.y, m.b * b.x + m.d * b.w, m.b * b.z + m.d * b.w].map { $0 + m.ty }
        let view = box(region)
        guard xs.max()! >= view.x, xs.min()! <= view.z, ys.max()! >= view.y, ys.min()! <= view.w else { return }

        var uniforms = vertexUniforms(m, region)
        for draw in mesh.draws {
            stats.draws += 1
            encoder.setRenderPipelineState(stencilOnly)
            encoder.setVertexBuffer(mesh.buffer, offset: 0, index: 0)
            encoder.setVertexBytes(&uniforms, length: MemoryLayout<VertexUniforms>.stride, index: 1)
            let mark = draw.stroke != 0 ? MTLStencilOperation.replace : .invert
            set(encoder, Stencil(compare: MTLCompareFunction.always.rawValue, pass: mark.rawValue, fail: 0, read: 0xFF, write: cover), cover)
            encoder.drawPrimitives(type: .triangle, vertexStart: Int(draw.first), vertexCount: Int(draw.count))
            let area = SIMD4(draw.box.0, draw.box.1, draw.box.2, draw.box.3)
            if masking {
                guard level < 7 else { continue }
                let bit: UInt32 = 1 << UInt32(level)
                set(encoder, Stencil(compare: MTLCompareFunction.equal.rawValue, pass: MTLStencilOperation.replace.rawValue, fail: 0, read: cover | below, write: bit), cover | below | bit)
                quad(encoder, area, uniforms)
                set(encoder, Stencil(compare: MTLCompareFunction.always.rawValue, pass: MTLStencilOperation.zero.rawValue, fail: 0, read: 0xFF, write: cover), 0)
                quad(encoder, area, uniforms)
                continue
            }
            encoder.setRenderPipelineState(paint)
            set(encoder, Stencil(compare: MTLCompareFunction.equal.rawValue, pass: MTLStencilOperation.zero.rawValue, fail: MTLStencilOperation.zero.rawValue, read: cover | below, write: cover), cover | below)
            var p = PaintUniforms()
            p.mul = vector(c.cx.mul)
            p.add = vector(c.cx.add)
            p.color = vector(draw.color)
            p.inverse = SIMD4(draw.inverse.a, draw.inverse.b, draw.inverse.c, draw.inverse.d)
            p.move = SIMD4(draw.inverse.tx, draw.inverse.ty, 1, 1)
            p.info = SIMD4(draw.paint, draw.stops, 0, 0)
            var source = blank
            if draw.paint == Int32(FL_BITMAP) {
                if let t = texture(pass.player, draw.bitmap) { source = t; p.move.z = Float(t.width); p.move.w = Float(t.height) } else { p.info.x = -1 }
            } else if draw.paint != Int32(FL_SOLID) {
                withUnsafeBytes(of: draw.stop_at) { from in withUnsafeMutableBytes(of: &p.at) { $0.copyMemory(from: from) } }
                withUnsafeBytes(of: draw.stop_color) { from in withUnsafeMutableBytes(of: &p.colors) { $0.copyMemory(from: from) } }
            }
            encoder.setFragmentBytes(&p, length: MemoryLayout<PaintUniforms>.stride, index: 0)
            encoder.setFragmentTexture(source, index: 0)
            encoder.setFragmentSamplerState(samplers[(draw.smooth != 0 ? 1 : 0) | (draw.repeat != 0 ? 2 : 0)], index: 0)
            quad(encoder, area, uniforms)
        }
    }

    private func vector(_ v: (Float, Float, Float, Float)) -> SIMD4<Float> { SIMD4(v.0, v.1, v.2, v.3) }

    private func draw(_ encoder: MTLRenderCommandEncoder, _ texture: MTLTexture, _ area: SIMD4<Float>, _ uniforms: VertexUniforms, _ cx: fl_cx, multiply: Bool, level: Int) {
        let below: UInt32 = (1 << UInt32(level)) - 1
        encoder.setRenderPipelineState(multiply ? self.multiply : picture)
        set(encoder, Stencil(compare: MTLCompareFunction.equal.rawValue, pass: 0, fail: 0, read: below, write: 0), below)
        var p = PaintUniforms()
        p.mul = vector(cx.mul)
        p.add = vector(cx.add)
        // 図形の座標 → 0..1
        p.inverse = SIMD4(1 / (area.z - area.x), 0, 0, 1 / (area.w - area.y))
        p.move = SIMD4(-area.x / (area.z - area.x), -area.y / (area.w - area.y), 1, 1)
        encoder.setFragmentBytes(&p, length: MemoryLayout<PaintUniforms>.stride, index: 0)
        encoder.setFragmentTexture(texture, index: 0)
        encoder.setFragmentSamplerState(samplers[1], index: 0)
        quad(encoder, area, uniforms)
        stats.draws += 1
    }

    // ---- まとめて描いてから重ねるもの ----

    private func composite(_ encoder: MTLRenderCommandEncoder, _ layer: Layer, _ c: fl_cmd, _ region: Region, _ level: Int) {
        draw(encoder, layer.texture, box(layer.region), .init(linear: SIMD4(1, 0, 0, 1), move: SIMD4(0, 0, region.x, region.y), size: size(region)),
             c.cx, multiply: c.blend == 3, level: level)
    }

    private struct Cached { let layer: Layer; let bytes: Int; var used: Int }
    private var groups: [UInt64: Cached] = [:]

    private func group(_ pass: Pass, _ start: Int, _ end: Int, _ scale: Float) -> Layer? {
        let c = command(pass, start)
        let filters = (0..<Int(c.filter_count)).map { pass.scene.filters[Int(c.filter_first) + $0] }
        var marginX: Float = 1, marginY: Float = 1
        for f in filters {
            let rounds = Float(max(f.passes, 1))
            marginX += f.blur_x * rounds / 2 + abs(f.dx)
            marginY += f.blur_y * rounds / 2 + abs(f.dy)
        }
        let s = pass.stage
        let x0 = max(c.box.0, s.x - marginX) - marginX, y0 = max(c.box.1, s.y - marginY) - marginY
        let x1 = min(c.box.2, s.z + marginX) + marginX, y1 = min(c.box.3, s.w + marginY) + marginY
        guard x1 > x0, y1 > y0 else { return nil }
        // 画素の境目にそろえる
        let left = (x0 * scale).rounded(.down), top = (y0 * scale).rounded(.down)
        let region = Region(x: left / scale, y: top / scale, width: min(Int((x1 * scale - left).rounded(.up)), 8192), height: min(Int((y1 * scale - top).rounded(.up)), 8192), scale: scale)

        var key = fl_hash(1, pass.scene.cmds + start + 1, MemoryLayout<fl_cmd>.stride * (end - start - 1))
        for var f in filters { key = fl_hash(key, &f, MemoryLayout<fl_filter>.size) }
        for i in start + 1..<max(end, start + 1) {
            let inner = pass.scene.cmds[i]
            if inner.type == Int32(FL_CMD_TEXT) { let t = pass.scene.texts + Int(inner.text_first); key = fl_hash(key, t, strlen(t)) }
            for k in 0..<Int(inner.filter_count) { var f = pass.scene.filters[Int(inner.filter_first) + k]; key = fl_hash(key, &f, MemoryLayout<fl_filter>.size) }
        }
        var place = [region.x, region.y, Float(region.width), Float(region.height), scale]
        key = fl_hash(key, &place, MemoryLayout<Float>.stride * place.count)
        stats.groups += 1
        if groups[key] != nil { groups[key]!.used = clock; stats.groupHits += 1; return groups[key]!.layer }

        guard let base = offscreen(region.width, region.height) else { stats.failures += 1; return nil }
        list(pass, start + 1..<end, region, base, clear: MTLClearColor(red: 0, green: 0, blue: 0, alpha: 0))
        var result = base
        for f in filters { if let next = apply(f, to: result, scale, pass.commands) { result = next } else { stats.failures += 1 } }
        let layer = Layer(texture: result, region: region)
        groups[key] = Cached(layer: layer, bytes: region.width * region.height * 4, used: clock)
        return layer
    }

    private func offscreen(_ width: Int, _ height: Int) -> MTLTexture? {
        let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .bgra8Unorm, width: width, height: height, mipmapped: false)
        d.usage = [.renderTarget, .shaderRead]
        d.storageMode = .private
        return device.makeTexture(descriptor: d)
    }

    private struct EffectUniforms {
        var color = SIMD4<Float>(), color2 = SIMD4<Float>(), offset = SIMD4<Float>()    // offset: ずらす量 (uv), 強さ
        var info = SIMD4<Int32>()                                                      // 種類, inner, knockout, on_top(bevel) / hide_source
        var matrix = (SIMD4<Float>(), SIMD4<Float>(), SIMD4<Float>(), SIMD4<Float>(), SIMD4<Float>())
    }

    private func full(_ commands: MTLCommandBuffer, _ pipeline: MTLRenderPipelineState, _ inputs: [MTLTexture], _ uniforms: UnsafeRawBufferPointer) -> MTLTexture? {
        guard let output = offscreen(inputs[0].width, inputs[0].height) else { return nil }
        let d = MTLRenderPassDescriptor()
        d.colorAttachments[0].texture = output
        d.colorAttachments[0].loadAction = .dontCare
        d.colorAttachments[0].storeAction = .store
        guard let encoder = commands.makeRenderCommandEncoder(descriptor: d) else { return nil }
        encoder.setRenderPipelineState(pipeline)
        for (i, t) in inputs.enumerated() { encoder.setFragmentTexture(t, index: i) }
        encoder.setFragmentBytes(uniforms.baseAddress!, length: uniforms.count, index: 0)
        encoder.drawPrimitives(type: .triangle, vertexStart: 0, vertexCount: 3)
        encoder.endEncoding()
        return output
    }

    private func blurred(_ source: MTLTexture, _ f: fl_filter, _ scale: Float, _ commands: MTLCommandBuffer) -> MTLTexture? {
        var now = source
        for _ in 0..<max(Int(f.passes), 1) {
            for axis in 0..<2 {
                let width = (axis == 0 ? f.blur_x : f.blur_y) * scale
                guard width > 1 else { continue }
                var u = SIMD4<Float>(axis == 0 ? 1 / Float(source.width) : 0, axis == 1 ? 1 / Float(source.height) : 0, width / 2, 0)
                guard let next = withUnsafeBytes(of: &u, { full(commands, blur, [now], $0) }) else { return nil }
                now = next
            }
        }
        return now
    }

    private func apply(_ f: fl_filter, to source: MTLTexture, _ scale: Float, _ commands: MTLCommandBuffer) -> MTLTexture? {
        if f.kind == Int32(FL_FILTER_BLUR) { return blurred(source, f, scale, commands) }
        var u = EffectUniforms()
        u.info = SIMD4(f.kind, f.inner, f.knockout, f.kind == Int32(FL_FILTER_BEVEL) ? f.on_top : f.hide_source)
        u.color = vector(f.color)
        u.color2 = vector(f.color2)
        u.offset = SIMD4(f.dx * scale / Float(source.width), f.dy * scale / Float(source.height), f.strength, 0)
        var soft = source
        if f.kind == Int32(FL_FILTER_MATRIX) {
            withUnsafeBytes(of: f.matrix) { from in withUnsafeMutableBytes(of: &u.matrix) { $0.copyMemory(from: from) } }
        } else {
            guard let b = blurred(source, f, scale, commands) else { return nil }
            soft = b
        }
        return withUnsafeBytes(of: &u) { full(commands, effect, [source, soft], $0) }
    }

    // ---- 図形と画像 ----

    private struct Mesh { let buffer: MTLBuffer; let draws: [fl_draw]; let box: SIMD4<Float>; var used: Int }
    private struct Texture { let texture: MTLTexture; let bytes: Int; var used: Int }
    private var meshes: [UInt32: Mesh] = [:]
    private var textures: [UInt32: Texture] = [:]
    private var broken: Set<UInt32> = []
    private var clock = 0
    var textureLimit = 256 << 20, meshLimit = 96 << 20, groupLimit = 128 << 20

    private lazy var blank: MTLTexture = {
        let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .bgra8Unorm, width: 1, height: 1, mipmapped: false)
        let t = device.makeTexture(descriptor: d)!
        var zero: UInt32 = 0
        t.replace(region: MTLRegionMake2D(0, 0, 1, 1), mipmapLevel: 0, withBytes: &zero, bytesPerRow: 4)
        return t
    }()

    private func mesh(_ player: OpaquePointer, _ id: UInt32) -> Mesh? {
        if meshes[id] != nil { meshes[id]!.used = clock; return meshes[id] }
        guard let m = fl_mesh_get(player, id)?.pointee, m.vertices > 0,
              let buffer = device.makeBuffer(bytes: m.xy, length: Int(m.vertices) * 8, options: .storageModeShared) else { return nil }
        let new = Mesh(buffer: buffer, draws: Array(UnsafeBufferPointer(start: m.draws, count: Int(m.draw_count))), box: vector(m.box), used: clock)
        meshes[id] = new
        stats.meshBytes += buffer.length
        return new
    }

    private func texture(_ player: OpaquePointer, _ id: UInt32) -> MTLTexture? {
        if textures[id] != nil { textures[id]!.used = clock; return textures[id]!.texture }
        guard !broken.contains(id) else { return nil }
        var b = fl_bitmap()
        guard fl_bitmap_get(player, id, &b) != 0 else { broken.insert(id); stats.failures += 1; return nil }
        defer { fl_bitmap_free(&b) }
        guard let t = Self.upload(b, device) else { broken.insert(id); stats.failures += 1; return nil }
        textures[id] = Texture(texture: t, bytes: t.width * t.height * 4, used: clock)
        stats.textures += 1
        stats.textureBytes += t.width * t.height * 4
        return t
    }

    private static func upload(_ b: fl_bitmap, _ device: MTLDevice) -> MTLTexture? {
        if let pixels = b.bgra { return texture(device, Int(b.width), Int(b.height), pixels, Int(b.width) * 4) }
        guard let jpeg = b.jpeg, let source = CGImageSourceCreateWithData(Data(bytesNoCopy: jpeg, count: b.jpeg_size, deallocator: .none) as CFData, nil),
              let image = CGImageSourceCreateImageAtIndex(source, 0, nil), let context = bitmapContext(image.width, image.height), let data = context.data else { return nil }
        context.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
        let row = context.bytesPerRow
        if let alpha = b.alpha, b.alpha_size == image.width * image.height {
            let p = data.assumingMemoryBound(to: UInt8.self)
            fl_apply_alpha(p, row, alpha, Int32(image.width), Int32(image.height))
        }
        return texture(device, image.width, image.height, data, row)
    }

    private static func bitmapContext(_ width: Int, _ height: Int) -> CGContext? {
        guard width > 0, height > 0, width <= 8192, height <= 8192 else { return nil }
        return CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                         bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)
    }

    private static func texture(_ device: MTLDevice, _ width: Int, _ height: Int, _ pixels: UnsafeRawPointer, _ row: Int) -> MTLTexture? {
        guard width > 0, height > 0, width <= 8192, height <= 8192,
              let t = device.makeTexture(descriptor: .texture2DDescriptor(pixelFormat: .bgra8Unorm, width: width, height: height, mipmapped: false)) else { return nil }
        t.replace(region: MTLRegionMake2D(0, 0, width, height), mipmapLevel: 0, withBytes: pixels, bytesPerRow: row)
        return t
    }

    /// 長く使っていないものを捨てる。
    private func trim() {
        func cut<K, V>(_ items: inout [K: V], _ limit: Int, _ bytes: (V) -> Int, _ used: (V) -> Int) -> Int {
            var total = items.values.reduce(0) { $0 + bytes($1) }
            if total > limit {
                for (key, value) in items.sorted(by: { used($0.value) < used($1.value) }) where total > limit * 3 / 4 && used(value) < clock {
                    items[key] = nil
                    total -= bytes(value)
                }
            }
            return total
        }
        stats.meshBytes = cut(&meshes, meshLimit, { $0.buffer.length }, { $0.used })
        stats.textureBytes = cut(&textures, textureLimit, { $0.bytes }, { $0.used })
        stats.textures = textures.count
        _ = cut(&groups, groupLimit, { $0.bytes }, { $0.used })
        _ = cut(&words, 16 << 20, { $0.bytes }, { $0.used })
    }

    func dropCaches() { meshes = [:]; textures = [:]; groups = [:]; words = [:]; attachments = nil }

    // ---- 文字 (埋め込みでない書体のもの) ----

    private var words: [UInt64: Texture] = [:]

    private func text(_ pass: Pass, _ encoder: MTLRenderCommandEncoder, _ c: fl_cmd, _ region: Region, _ level: Int) {
        let string = String(cString: pass.scene.texts + Int(c.text_first))
        let area = SIMD4(c.box.0, c.box.1, c.box.2, c.box.3)
        let zoom = region.scale * max(hypot(c.m.a, c.m.b), 0.1)
        let width = Int(((area.z - area.x) * zoom).rounded(.up)), height = Int(((area.w - area.y) * zoom).rounded(.up))
        guard width > 0, height > 0 else { return }
        var part = [area.x, area.y, area.z, area.w, zoom, c.font_size, c.color.0, c.color.1, c.color.2, c.color.3, Float(c.bold), Float(c.align)]
        let t = pass.scene.texts + Int(c.text_first)
        let key = fl_hash(fl_hash(3, t, strlen(t)), &part, MemoryLayout<Float>.stride * part.count)
        if words[key] == nil {
            guard let context = Self.bitmapContext(width, height), let data = context.data else { return }
            context.scaleBy(x: CGFloat(zoom), y: CGFloat(zoom))
            var align: CTTextAlignment = c.align == 1 ? .right : c.align == 2 ? .center : .left
            let style = withUnsafeBytes(of: &align) { CTParagraphStyleCreate([CTParagraphStyleSetting(spec: .alignment, valueSize: $0.count, value: $0.baseAddress!)], 1) }
            let attributes: [NSAttributedString.Key: Any] = [
                .init(kCTFontAttributeName as String): CTFontCreateWithName((c.bold != 0 ? "HiraginoSans-W6" : "HiraginoSans-W3") as CFString, CGFloat(c.font_size), nil),
                .init(kCTForegroundColorAttributeName as String): CGColor(red: CGFloat(c.color.0), green: CGFloat(c.color.1), blue: CGFloat(c.color.2), alpha: CGFloat(c.color.3)),
                .init(kCTParagraphStyleAttributeName as String): style,
            ]
            // 枠の内側には 2 ピクセルの余白がある
            let frame = CGRect(x: 2, y: 0, width: CGFloat(area.z - area.x) - 4, height: CGFloat(area.w - area.y) - 2)
            let framesetter = CTFramesetterCreateWithAttributedString(NSAttributedString(string: string.replacingOccurrences(of: "\r", with: "\n"), attributes: attributes))
            CTFrameDraw(CTFramesetterCreateFrame(framesetter, CFRange(), CGPath(rect: frame, transform: nil), nil), context)
            guard let texture = Self.texture(device, width, height, data, context.bytesPerRow) else { return }
            words[key] = Texture(texture: texture, bytes: width * height * 4, used: clock)
        }
        guard words[key] != nil else { return }
        words[key]!.used = clock
        draw(encoder, words[key]!.texture, area, vertexUniforms(c.m, region), c.cx, multiply: false, level: level)
    }

    // ---- シェーダー ----

    private static let shaders = """
    #include <metal_stdlib>
    using namespace metal;
    struct VertexUniforms { float4 linear, move, size; };
    struct PaintUniforms { float4 mul, add, color, inverse, move; int4 info; float4 at[4]; float4 colors[16]; };
    struct EffectUniforms { float4 color, color2, offset; int4 info; float4 matrix[5]; };
    struct Out { float4 position [[position]]; float2 local; };

    vertex Out fl_vertex(uint i [[vertex_id]], const device float2 *v [[buffer(0)]], constant VertexUniforms &u [[buffer(1)]]) {
        float2 p = v[i], q = u.linear.xy * p.x + u.linear.zw * p.y + u.move.xy - u.move.zw;
        return { float4(q.x / u.size.x * 2 - 1, 1 - q.y / u.size.y * 2, 0, 1), p };
    }
    // 透明度を掛けた色に、色の変換 (掛けて足す) を適用する
    static float4 change(float4 c, constant PaintUniforms &u) {
        float3 rgb = c.a > 0 ? c.rgb / c.a : float3(0);
        float4 r = saturate(float4(rgb, c.a) * u.mul + u.add);
        return float4(r.rgb * r.a, r.a);
    }
    fragment float4 fl_paint(Out in [[stage_in]], constant PaintUniforms &u [[buffer(0)]], texture2d<float> t [[texture(0)]], sampler s [[sampler(0)]]) {
        if (u.info.x < 0) return float4(0);
        float2 p = u.inverse.xy * in.local.x + u.inverse.zw * in.local.y + u.move.xy;
        float4 c = u.color;
        if (u.info.x == 3) c = t.sample(s, p / u.move.zw);
        else {
            if (u.info.x != 0) {
                float at = saturate(u.info.x == 1 ? (p.x + 1) / 2 : length(p));
                int n = u.info.y; c = u.colors[0];
                for (int i = 1; i < n; i++) {
                    float a = u.at[(i - 1) / 4][(i - 1) % 4], b = u.at[i / 4][i % 4];
                    if (at >= b) c = u.colors[i];
                    else { if (at > a) c = mix(u.colors[i - 1], u.colors[i], (at - a) / max(b - a, 1e-6)); break; }
                }
            }
            c.rgb *= c.a;
        }
        return change(c, u);
    }
    fragment float4 fl_picture(Out in [[stage_in]], constant PaintUniforms &u [[buffer(0)]], texture2d<float> t [[texture(0)]], sampler s [[sampler(0)]]) {
        return change(t.sample(s, u.inverse.xy * in.local.x + u.inverse.zw * in.local.y + u.move.xy), u);
    }

    struct Full { float4 position [[position]]; float2 uv; };
    vertex Full fl_full(uint i [[vertex_id]]) { float2 p = float2((i << 1) & 2, i & 2); return { float4(p.x * 2 - 1, 1 - p.y * 2, 0, 1), p }; }
    constexpr sampler exact(filter::linear, address::clamp_to_zero);
    fragment float4 fl_blur(Full in [[stage_in]], constant float4 &u [[buffer(0)]], texture2d<float> t [[texture(0)]]) {
        int n = int(ceil(u.z + 0.5)); float4 sum = 0; float total = 0;
        for (int i = -n; i <= n; i++) { float w = saturate(u.z + 0.5 - abs(float(i))); if (w > 0) { sum += t.sample(exact, in.uv + u.xy * float(i)) * w; total += w; } }
        return sum / total;
    }
    static float4 tint(float4 color, float a) { a *= color.a; return float4(color.rgb * a, a); }
    fragment float4 fl_effect(Full in [[stage_in]], constant EffectUniforms &u [[buffer(0)]], texture2d<float> source [[texture(0)]], texture2d<float> soft [[texture(1)]]) {
        float4 c = source.sample(exact, in.uv);
        int kind = u.info.x; bool inner = u.info.y != 0, knockout = u.info.z != 0;
        if (kind == 6) {
            float4 p = float4(c.a > 0 ? c.rgb / c.a : float3(0), c.a), r;
            // 5 列 4 行。最後の列は足す値 (0..255)
            const constant float *m = (const constant float *)u.matrix;
            for (int i = 0; i < 4; i++) r[i] = m[i * 5] * p.r + m[i * 5 + 1] * p.g + m[i * 5 + 2] * p.b + m[i * 5 + 3] * p.a + m[i * 5 + 4] / 255;
            r = saturate(r); return float4(r.rgb * r.a, r.a);
        }
        if (kind == 3) {
            float d = (soft.sample(exact, in.uv + u.offset.xy).a - soft.sample(exact, in.uv - u.offset.xy).a) * u.offset.z;
            float4 g = d > 0 ? tint(u.color2, saturate(d)) : tint(u.color, saturate(-d));
            if (u.info.w != 0) return knockout ? g : g + c * (1 - g.a);
            if (inner) return g * c.a + (knockout ? float4(0) : c * (1 - g.a));
            return g * (1 - c.a) + (knockout ? float4(0) : c);
        }
        float a = soft.sample(exact, in.uv - u.offset.xy).a;
        if (inner) {
            float4 g = tint(u.color, saturate((1 - a) * u.offset.z)) * c.a;
            return knockout || u.info.w != 0 ? g : g + c * (1 - g.a / max(c.a, 1e-6));
        }
        float4 g = tint(u.color, saturate(a * u.offset.z));
        if (knockout) return g * (1 - c.a);
        return u.info.w != 0 ? g : c + g * (1 - c.a);
    }
    """
}
