// Render the unlocked Flash gallery manifest without modifying the source SWFs.
// Build with flash/fl_*.c, FlashRenderer.swift and flash/tests/bridge.h.
import Foundation
import Metal
import CoreImage

struct Entry: Codable {
    let title: String
    let group: String
    let swf: String
    let frame: Int
    let image: String
}

let args = CommandLine.arguments
guard args.count == 4 else { fatalError("Usage: gallery_render <SWF directory> <events.json> <output root>") }
let source = URL(fileURLWithPath: args[1], isDirectory: true)
let entries = try JSONDecoder().decode([Entry].self, from: Data(contentsOf: URL(fileURLWithPath: args[2])))
let output = URL(fileURLWithPath: args[3], isDirectory: true)
let device = MTLCreateSystemDefaultDevice()!
let renderer = FlashRenderer(device: device)!
let context = CIContext(mtlDevice: device)
var opened: OpaquePointer?
var current = ""
var size = CGSize(width: 800, height: 600)
var blank = 0
var valid: [Entry] = []

func visiblePixels(_ texture: MTLTexture) -> Int {
    let row = texture.width * 4
    var pixels = [UInt8](repeating: 0, count: row * texture.height)
    texture.getBytes(&pixels, bytesPerRow: row, from: MTLRegionMake2D(0, 0, texture.width, texture.height), mipmapLevel: 0)
    var score = 0
    for y in stride(from: texture.height / 8, to: texture.height * 7 / 8, by: 12) {
        for x in stride(from: texture.width / 8, to: texture.width * 7 / 8, by: 12) {
            let at = y * row + x * 4
            if Int(pixels[at]) + Int(pixels[at + 1]) + Int(pixels[at + 2]) > 90 { score += 1 }
        }
    }
    return score
}

for (index, entry) in entries.enumerated() {
    if entry.swf != current {
        if let opened { fl_close(opened) }
        renderer.dropCaches()
        current = entry.swf
        let data = try Data(contentsOf: source.appendingPathComponent(current))
        var host = fl_host()
        opened = data.withUnsafeBytes { fl_open($0.bindMemory(to: UInt8.self).baseAddress, data.count, current, &host) }
        guard let opened else { fatalError("Could not open \(current)") }
        var w: Int32 = 0, h: Int32 = 0
        var rate: Float = 0
        fl_size(opened, &w, &h, &rate)
        size = CGSize(width: Int(w), height: Int(h))
        fl_frame(opened)
    }
    guard let opened else { fatalError("Missing player") }
    let width = 640, height = max(1, Int(640 * size.height / size.width))
    let descriptor = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .bgra8Unorm, width: width, height: height, mipmapped: false)
    descriptor.usage = [.renderTarget, .shaderRead]
    descriptor.storageMode = .shared
    let texture = device.makeTexture(descriptor: descriptor)!
    let region = FlashRenderer.Region(x: 0, y: 0, width: width, height: height, scale: Float(width) / Float(size.width))
    let next = index + 1 < entries.count && entries[index + 1].swf == entry.swf ? entries[index + 1].frame : entry.frame + 49
    let limit = min(entry.frame + 48, next - 1)
    var bestScore = -1, bestJPEG: Data?
    for offset in [0, 1, 2, 4, 8, 12, 20, 32, 48] where entry.frame + offset <= limit {
        fl_force_frame(opened, Int32(entry.frame + offset))
        let scene = fl_render(opened).pointee
        guard let commands = renderer.render(player: opened, scene: scene, region: region, stage: size, to: texture) else { fatalError("No commands") }
        commands.waitUntilCompleted()
        if let error = commands.error { fatalError("Render \(entry.swf) \(entry.frame + offset): \(error)") }
        let score = visiblePixels(texture)
        if score > bestScore {
            bestScore = score
            guard let image = CIImage(mtlTexture: texture, options: [.colorSpace: CGColorSpaceCreateDeviceRGB()]) else { fatalError("CIImage") }
            let upright = image.transformed(by: CGAffineTransform(translationX: 0, y: CGFloat(height)).scaledBy(x: 1, y: -1))
            bestJPEG = context.jpegRepresentation(of: upright, colorSpace: CGColorSpaceCreateDeviceRGB(), options: [:])
        }
    }
    guard let jpeg = bestJPEG else { fatalError("JPEG \(entry.swf) \(entry.frame)") }
    let path = output.appendingPathComponent(entry.image)
    try FileManager.default.createDirectory(at: path.deletingLastPathComponent(), withIntermediateDirectories: true)
    if bestScore < 5 {
        blank += 1
        try? FileManager.default.removeItem(at: path)
        print("dark: \(entry.swf) \(entry.frame) \(entry.title)")
    } else {
        try jpeg.write(to: path, options: .atomic)
        valid.append(entry)
    }
    if (index + 1) % 25 == 0 { print("rendered \(index + 1)/\(entries.count)") }
}
if let opened { fl_close(opened) }
let manifest = output.appendingPathComponent("gallery/events.json")
let encoder = JSONEncoder()
encoder.outputFormatting = [.prettyPrinted, .withoutEscapingSlashes]
try encoder.encode(valid).write(to: manifest, options: .atomic)
print("rendered \(entries.count), valid \(valid.count), empty \(blank)")
