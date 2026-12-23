// Mac の Metal で FlashRenderer を確かめる。中身の絵は出さず、数だけを出す。
//   render_check pixels <swf> <答え>
//   render_check game <フォルダ> <swf> <間隔> <枚数> <最初>
import Foundation
import Metal

setvbuf(stdout, nil, _IOLBF, 0)
let arguments = CommandLine.arguments
guard let device = MTLCreateSystemDefaultDevice(), let renderer = FlashRenderer(device: device) else { print("no renderer"); exit(1) }

func target(_ w: Int, _ h: Int) -> MTLTexture {
    let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .bgra8Unorm, width: w, height: h, mipmapped: false)
    d.usage = [.renderTarget, .shaderRead]
    d.storageMode = device.hasUnifiedMemory ? .shared : .managed
    return device.makeTexture(descriptor: d)!
}
func read(_ t: MTLTexture) -> [UInt8] {
    var b = [UInt8](repeating: 0, count: t.width * t.height * 4)
    t.getBytes(&b, bytesPerRow: t.width * 4, from: MTLRegionMake2D(0, 0, t.width, t.height), mipmapLevel: 0)
    return b
}
func open(_ path: String) -> OpaquePointer {
    let data = try! Data(contentsOf: URL(fileURLWithPath: path))
    var host = fl_host()
    host.log = { _, text in print("log:", String(cString: text!)) }
    return data.withUnsafeBytes { fl_open($0.bindMemory(to: UInt8.self).baseAddress, data.count, "test.swf", &host) }!
}
func draw(_ player: OpaquePointer, _ t: MTLTexture, _ scale: Float, _ stage: CGSize) -> Bool {
    let c = renderer.render(player: player, scene: fl_render(player).pointee, region: .init(x: 0, y: 0, width: t.width, height: t.height, scale: scale), stage: stage, to: t)
    c?.waitUntilCompleted()
    if let e = c?.error { print("gpu error:", e); return false }
    return c != nil
}

if arguments[1] == "pixels" {
    var bad = 0, count = 0
    for scale in [1, 2, 3] {
        let player = open(arguments[2]), t = target(200 * scale, 200 * scale)
        fl_frame(player)
        guard draw(player, t, Float(scale), CGSize(width: 200, height: 200)) else { exit(1) }
        let p = read(t)
        for line in try! String(contentsOfFile: arguments[3], encoding: .utf8).split(separator: "\n") {
            let v = line.split(separator: "#")[0].split(separator: " ").compactMap { Double($0) }
            let i = (Int(v[1] * Double(scale)) * t.width + Int(v[0] * Double(scale))) * 4
            let got = [Int(p[i + 2]), Int(p[i + 1]), Int(p[i])]
            count += 1
            if zip(got, v[2...4]).contains(where: { abs($0 - Int($1)) > Int(v[5]) }) { bad += 1; print("x\(scale) got \(got) want \(line)") }
        }
        fl_close(player)
    }
    print("pixels \(count) wrong \(bad) failures \(renderer.stats.failures)")
    exit(bad == 0 && renderer.stats.failures == 0 ? 0 : 1)
}

let player = open(arguments[2] + "/" + arguments[3])
let step = Int(arguments[4])!, shots = Int(arguments[5])!, first = Int(arguments[6])!
var stats = fl_stats()
let t = target(1600, 1200)
var blank = 0, times: [Double] = [], colors: [Int] = [], draws = 0
for i in 0..<shots {
    fl_get_stats(player, &stats)
    let frame = first + i * step
    if frame > stats.total { break }
    fl_force_frame(player, Int32(frame))
    let start = CFAbsoluteTimeGetCurrent()
    guard draw(player, t, 2, CGSize(width: 800, height: 600)) else { exit(1) }
    times.append((CFAbsoluteTimeGetCurrent() - start) * 1000)
    draws = max(draws, renderer.stats.draws)
    let p = read(t)
    var seen = Set<UInt32>()
    p.withUnsafeBytes { let w = $0.bindMemory(to: UInt32.self); for k in stride(from: 0, to: w.count, by: 97) { seen.insert(w[k]) } }
    colors.append(seen.count)
    if seen.count < 2 { blank += 1 }
}
times.sort()
colors.sort()
let s = renderer.stats
print("\(arguments[3]) shots \(times.count) one-color \(blank) colors median \(colors[colors.count / 2]) | ms median \(Int(times[times.count / 2])) p95 \(Int(times[times.count * 95 / 100])) max \(Int(times.last!)) | draws max \(draws) groups \(s.groups) hits \(s.groupHits) textures \(s.textureBytes >> 20)MB meshes \(s.meshBytes >> 20)MB failures \(s.failures)")
fl_close(player)
exit(s.failures == 0 ? 0 : 1)
