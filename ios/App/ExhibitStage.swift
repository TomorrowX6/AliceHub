import AVFoundation
import UIKit

/// 切り替えの形を決める白黒の絵。暗い所から先に変わる。
struct ExhibitMask {
    let width: Int, height: Int, gray: [UInt8]

    /// 動かすあいだ毎回作り直すので、半分の大きさで持つ。
    init?(_ image: CGImage) {
        guard let data = image.dataProvider?.data, let bytes = CFDataGetBytePtr(data), image.bitsPerPixel == 32 else { return nil }
        width = max(1, image.width / 2); height = max(1, image.height / 2)
        var gray = [UInt8](repeating: 0, count: width * height)
        for y in 0..<height { for x in 0..<width { gray[y * width + x] = bytes[y * 2 * image.bytesPerRow + x * 8] } }
        self.gray = gray
    }

    /// 左から右への形 (検査用)
    init(ramp width: Int, _ height: Int) {
        (self.width, self.height) = (width, height)
        gray = (0..<width * height).map { UInt8($0 % width * 255 / width) }
    }

    /// 白い所だけを残す形。
    func cutout() -> CGImage? {
        ExhibitAssets.image(width: width, height: height, raw: true) { pixels in
            for (i, value) in gray.enumerated() { for k in 0..<4 { pixels[i * 4 + k] = value } }
            return true
        }
    }

    init(inverting other: ExhibitMask) { (width, height, gray) = (other.width, other.height, other.gray.map { 255 - $0 }) }

    func image(_ progress: Double) -> CGImage? {
        ExhibitAssets.image(width: width, height: height, raw: true) { exh_wipe(gray, gray.count, Int32(progress * 256), 48, $0); return true }
    }
}

/// 繰り返し流す動画。
@MainActor
final class ExhibitMovie {
    let layer: AVPlayerLayer
    let player = AVQueuePlayer()
    private let looper: AVPlayerLooper?
    private let asset: AVAsset

    init(_ url: URL, loops: Bool) {
        asset = AVURLAsset(url: url)
        let item = AVPlayerItem(asset: asset)
        if loops { looper = AVPlayerLooper(player: player, templateItem: item) } else { looper = nil; player.insert(item, after: nil) }
        player.preventsDisplaySleepDuringVideoPlayback = false
        layer = AVPlayerLayer(player: player)
        layer.videoGravity = .resizeAspect
        #if DEBUG
        if ExhibitAssets.blank {
            let box = CALayer()
            box.frame = CGRect(x: 0, y: 0, width: 4000, height: 4000)
            box.backgroundColor = UIColor.brown.cgColor
            box.zPosition = 1
            layer.addSublayer(box)
            layer.masksToBounds = true
        }
        #endif
    }

    /// 最初の絵が出せるまで待つ。
    func start(limit: Double) async {
        player.play()
        let end = Date(timeIntervalSinceNow: limit)
        while !layer.isReadyForDisplay, Date() < end { try? await Task.sleep(nanoseconds: 10_000_000) }
    }

    /// 動画の面は写し取れないので、今の時刻の絵を別に作る。
    func still() -> CGImage? {
        #if DEBUG
        if ExhibitAssets.blank { return nil }
        #endif
        let generator = AVAssetImageGenerator(asset: asset)
        generator.requestedTimeToleranceBefore = CMTime(value: 1, timescale: 30)
        generator.requestedTimeToleranceAfter = CMTime(value: 1, timescale: 30)
        return try? generator.copyCGImage(at: player.currentTime(), actualTime: nil)
    }

    func stop() { player.pause(); looper?.disableLooping(); player.removeAllItems(); layer.removeFromSuperlayer() }
}

/// ExHIBIT の画面。背景・立ち絵・重ね絵を 1280×720 の座標で並べる。
///
/// 重なりの順はシナリオの面の番号をそのまま使う (大きいほど手前)。立ち絵は 5xx と 600 の間に入る。
@MainActor
final class ExhibitStage {
    /// シナリオで「今のまま」を表す数
    static let keep = -12345
    static let center = 0x0101_0000
    private static let peopleDepth: CGFloat = 560
    private static let coverDepth: CGFloat = 5000

    private struct Person {
        let layer: CALayer, body: CALayer, face: CALayer
        var spec: ExhibitBody
        var position: Int
    }

    let root = CALayer()
    /// 番号が 608 より小さい面。寄り・引きや揺れは、ここをまとめて動かす。
    private var world = CALayer()
    private static let worldTop: CGFloat = 608
    private var movie: ExhibitMovie?
    private var movieLeaving = false
    private var marks: [String: CALayer] = [:]
    private(set) var camera: CGRect?
    private var wipes: [ObjectIdentifier: (task: Task<Void, Never>, finish: () -> Void)] = [:]
    let size: CGSize
    private var base: CALayer
    private var people: [Int: Person] = [:]
    private var boards: [Int: CALayer] = [:]
    private var animations: [Int: (layer: CALayer, task: Task<Void, Never>)] = [:]
    /// 始まったが終わっていない、消える・現れる動き。`settle` で最後の形にする。
    private var fading: [ObjectIdentifier: CALayer] = [:]
    private var order: CGFloat = 0
    /// この番号の面に出す動く絵を、絵の形で切り抜く。
    var clipper: (layers: ClosedRange<Int>, shape: CGImage)?

    init(size: CGSize) {
        self.size = size
        base = CALayer()
        root.bounds = CGRect(origin: .zero, size: size)
        root.anchorPoint = .zero
        root.masksToBounds = true
        root.backgroundColor = UIColor.black.cgColor
        quietly { makeWorld(); prepare(base, frame: root.bounds, depth: 0); base.backgroundColor = UIColor.black.cgColor }
    }

    var peopleCount: Int { people.count }
    var boardCount: Int { boards.count }
    var animationCount: Int { animations.count }

    /// 0x00BBGGRR
    static func color(_ value: Int) -> UIColor {
        UIColor(red: CGFloat(value & 255) / 255, green: CGFloat(value >> 8 & 255) / 255, blue: CGFloat(value >> 16 & 255) / 255, alpha: 1)
    }

    private func quietly(_ body: () -> Void) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        body()
        CATransaction.commit()
    }

    private func prepare(_ layer: CALayer, frame: CGRect, depth: CGFloat) {
        layer.anchorPoint = .zero
        layer.frame = frame
        layer.zPosition = depth
        // 画面を写す render(in:) は zPosition を見ず、足した順に描く。両方の順を同じにしておく
        let parent = depth < Self.worldTop ? world : root
        let others = parent.sublayers ?? []
        parent.insertSublayer(layer, at: UInt32(others.firstIndex { $0.zPosition > depth } ?? others.count))
    }

    private func makeWorld() {
        world.removeFromSuperlayer()
        world = CALayer()
        world.frame = root.bounds
        root.addSublayer(world)
        camera = nil
    }

    // ---- 濃さの変化 ----

    private func fade(_ layer: CALayer, from: Float? = nil, to: Float, seconds: Double, delay: Double = 0, then: (() -> Void)? = nil) {
        let start = from ?? layer.presentation()?.opacity ?? layer.opacity
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        let id = ObjectIdentifier(layer)
        CATransaction.setCompletionBlock { [weak self] in
            self?.fading[id] = nil
            then?()
        }
        layer.opacity = to
        if seconds > 0 {
            let animation = CABasicAnimation(keyPath: "opacity")
            animation.fromValue = start
            animation.toValue = to
            animation.duration = seconds
            if delay > 0 { animation.beginTime = layer.convertTime(CACurrentMediaTime(), from: nil) + delay }
            animation.fillMode = .backwards
            layer.add(animation, forKey: "fade")
            fading[id] = layer
        }
        CATransaction.commit()
    }

    /// 変化の途中のものを、すぐに最後の形にする。
    func settle() {
        fading.values.forEach { $0.removeAnimation(forKey: "fade") }
        base.removeAnimation(forKey: "clip")
        world.removeAnimation(forKey: "camera")
        Array(wipes.keys).forEach(finishWipe)
    }

    // ---- 絵の形に沿った切り替え ----

    /// `mask` の暗い所から現れる (`reveal`)、または消える。
    private func wipe(_ layer: CALayer, _ mask: ExhibitMask, reveal: Bool, seconds: Double, then: @escaping () -> Void) {
        let cover = CALayer(), id = ObjectIdentifier(layer)
        finishWipe(id)
        // 消えるときは残っている所を見せるので、白黒を逆にした絵を逆向きに進める
        let shape = reveal ? mask : ExhibitMask(inverting: mask)
        quietly {
            cover.frame = CGRect(origin: CGPoint(x: -layer.frame.minX, y: -layer.frame.minY), size: size)
            cover.contents = shape.image(reveal ? 0 : 1)
            layer.mask = cover
            if reveal { layer.opacity = 1 }
        }
        let task = Task { [weak self] in
            let began = CACurrentMediaTime()
            while true {
                try? await Task.sleep(nanoseconds: 33_000_000)
                let at = (CACurrentMediaTime() - began) / seconds
                guard !Task.isCancelled, let self else { return }
                if at >= 1 { break }
                self.quietly { cover.contents = shape.image(reveal ? at : 1 - at) }
            }
            self?.finishWipe(id)
        }
        wipes[id] = (task, { [weak self] in
            self?.quietly { layer.mask = nil; if !reveal { layer.opacity = 0 } }
            then()
        })
    }

    private func finishWipe(_ id: ObjectIdentifier) {
        guard let wipe = wipes.removeValue(forKey: id) else { return }
        wipe.task.cancel()
        wipe.finish()
    }

    // ---- 背景 ----

    /// 画像の `view` の範囲を画面いっぱいに出す。`image` が無ければ `color` で塗る。
    func draw(_ image: CGImage?, color: UIColor, view: CGRect?, mask: ExhibitMask? = nil, seconds: Double) {
        let layer = CALayer(), old = base, ending = movie
        movie = nil
        movieLeaving = false
        order += 0.0001
        quietly {
            prepare(layer, frame: root.bounds, depth: order)
            layer.backgroundColor = color.cgColor
            guard let image else { return }
            layer.contents = image
            let picture = CGSize(width: image.width, height: image.height)
            if let view, view.width > 0, view.height > 0 {
                layer.contentsRect = Self.unit(view, in: picture)
            } else if picture.width >= size.width, picture.height >= size.height {
                layer.contentsRect = Self.unit(CGRect(origin: view?.origin ?? .zero, size: size), in: picture)
            } else {
                layer.contentsGravity = .center
            }
        }
        base = layer
        let done = { old.removeFromSuperlayer(); ending?.stop() }
        if let mask, seconds > 0 { wipe(layer, mask, reveal: true, seconds: seconds, then: done) } else { fade(layer, from: 0, to: 1, seconds: seconds, then: done) }
    }

    /// 背景の代わりに動画を流す。最初の絵が出るまで、前の画面を残す。
    func play(_ next: ExhibitMovie, frame: CGRect, limit: Double) async {
        order += 0.0001
        quietly { next.layer.opacity = 0; prepare(next.layer, frame: frame, depth: order) }
        await next.start(limit: limit)
        quietly { next.layer.opacity = 1 }
        let old = movie
        movie = next
        movieLeaving = false
        old?.stop()
    }

    /// 次の背景か動画が来るまで最後の絵を残し、来なければ `endMovie` で片付ける。
    func leaveMovie() { movieLeaving = movie != nil }
    func endMovie() { if movieLeaving { movie?.stop(); movie = nil; movieLeaving = false } }
    var hasMovie: Bool { movie != nil && !movieLeaving }
    func resumeMovie() { movie?.player.play() }

    /// 画面全体で 1 回だけ流す動画を、いちばん手前に置く。
    func cover(_ movie: ExhibitMovie) { quietly { prepare(movie.layer, frame: root.bounds, depth: Self.coverDepth + 1) } }

    // ---- 寄り・引きと揺れ ----

    /// `rect` の範囲が画面いっぱいになるように、608 より奥の面をまとめて動かす。nil なら元に戻す。
    func look(at rect: CGRect?, easing: Int, seconds: Double) {
        let view = rect ?? root.bounds
        guard view.width > 0, view.height > 0 else { return }
        let sx = size.width / view.width, sy = size.height / view.height
        // 中心を基準に拡大されるので、その分を戻す
        let to = CATransform3DTranslate(CATransform3DMakeScale(sx, sy, 1), size.width / 2 - view.midX, size.height / 2 - view.midY, 0)
        let from = world.presentation()?.transform ?? world.transform
        camera = view == root.bounds ? nil : view
        quietly {
            world.transform = to
            world.removeAnimation(forKey: "camera")
            guard seconds > 0 else { return }
            let animation = CABasicAnimation(keyPath: "transform")
            animation.fromValue = from
            animation.toValue = to
            animation.duration = seconds
            animation.timingFunction = CAMediaTimingFunction(name: [.linear, .easeOut, .easeIn, .easeInEaseOut][max(0, min(easing, 3))])
            world.add(animation, forKey: "camera")
        }
    }

    func shake(_ x: Double, _ y: Double, times: Int, each: Double) {
        guard each > 0, times > 0 else { return }
        let animation = CAKeyframeAnimation(keyPath: "position")
        animation.values = [CGPoint.zero, CGPoint(x: x, y: y), CGPoint.zero, CGPoint(x: -x, y: -y), CGPoint.zero]
        animation.isAdditive = true
        animation.duration = each
        animation.repeatCount = Float(min(times, 20))
        world.add(animation, forKey: "shake")
    }

    private static func unit(_ rect: CGRect, in size: CGSize) -> CGRect {
        CGRect(x: rect.minX / size.width, y: rect.minY / size.height, width: rect.width / size.width, height: rect.height / size.height)
    }

    /// 背景の見える範囲を変える (寄り・引き)。nil なら全体に戻す。
    func clip(_ rect: CGRect?, seconds: Double) {
        guard let contents = base.contents else { return }
        let image = contents as! CGImage
        let picture = CGSize(width: image.width, height: image.height)
        let to = Self.unit(rect ?? CGRect(origin: .zero, size: size), in: picture)
        let from = base.presentation()?.contentsRect ?? base.contentsRect
        quietly {
            base.contentsRect = to
            base.removeAnimation(forKey: "clip")
            guard seconds > 0 else { return }
            let animation = CABasicAnimation(keyPath: "contentsRect")
            animation.fromValue = from
            animation.toValue = to
            animation.duration = seconds
            animation.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
            base.add(animation, forKey: "clip")
        }
    }

    // ---- 立ち絵 ----

    /// 位置の数を左上の座標にする。上位 16 ビットが基準、下位 16 ビットが横のずれ。
    private func origin(_ position: Int, _ image: CGSize, _ spec: ExhibitBody) -> CGPoint {
        let high = position >> 16 & 0xffff, low = CGFloat(Int16(truncatingIfNeeded: position))
        var x = size.width / 2 + low
        if high != 0, high != 0xffff {
            switch high & 0xc {
            case 0x8: x = low
            case 0x4: x = size.width + low
            case 0xc: x = size.width / 2 + low * size.width / [4, 8, 16, 32, 64][min(high >> 8 & 0xf, 4)]
            default: break
            }
        }
        return CGPoint(x: (x - image.width / 2).rounded() + CGFloat(spec.offsetX), y: size.height - image.height + CGFloat(spec.offsetY))
    }

    func isPresent(_ character: Int) -> Bool { people[character] != nil }

    /// `from` があれば、そこから今の位置まで滑り込む。
    func enter(_ spec: ExhibitBody, body: CGImage, face: CGImage?, position: Int, from: Int? = nil, seconds: Double) {
        let character = spec.character, old = people[character]
        let place = position == Self.keep ? old?.position ?? Self.center : position
        let bounds = CGSize(width: body.width, height: body.height), at = origin(place, bounds, spec)

        if var person = old, person.spec.dress == spec.dress {
            quietly { person.face.contents = face }
            person.position = place
            people[character] = person
            move(person.layer, to: at, seconds: seconds)
            if person.layer.opacity < 1 { fade(person.layer, to: 1, seconds: seconds) }
            return
        }
        let layer = CALayer(), bodyLayer = CALayer(), faceLayer = CALayer()
        order += 0.0001
        quietly {
            prepare(layer, frame: CGRect(origin: from.map { origin($0, bounds, spec) } ?? at, size: bounds),
                    depth: old?.layer.zPosition ?? Self.peopleDepth + CGFloat(people.count) + order)
            layer.allowsGroupOpacity = true
            bodyLayer.frame = CGRect(origin: .zero, size: bounds)
            bodyLayer.contents = body
            layer.addSublayer(bodyLayer)
            faceLayer.contents = face
            if let face { faceLayer.frame = CGRect(x: spec.faceX, y: spec.faceY, width: face.width, height: face.height) }
            layer.addSublayer(faceLayer)
        }
        people[character] = Person(layer: layer, body: bodyLayer, face: faceLayer, spec: spec, position: place)
        fade(layer, from: 0, to: 1, seconds: seconds)
        if from != nil { move(layer, to: at, seconds: seconds) }
        if let old { fade(old.layer, to: 0, seconds: seconds) { old.layer.removeFromSuperlayer() } }
    }

    func place(_ character: Int, at position: Int, seconds: Double) {
        guard var person = people[character], position != Self.keep else { return }
        person.position = position
        people[character] = person
        move(person.layer, to: origin(position, person.layer.bounds.size, person.spec), seconds: seconds)
    }

    /// nil なら全員。
    func leave(_ characters: [Int]?, seconds: Double) {
        for character in characters ?? Array(people.keys) {
            guard let person = people.removeValue(forKey: character) else { continue }
            clearMarks(character)
            fade(person.layer, to: 0, seconds: seconds) { person.layer.removeFromSuperlayer() }
        }
    }

    // ---- 重ね絵 ----

    private func layer(_ number: Int) -> CALayer? {
        (1000..<2000).contains(number) ? people[number - 1000]?.layer : boards[number]
    }

    func board(_ number: Int, image: CGImage?, color: UIColor?, frame: CGRect, view: CGRect? = nil, mask: ExhibitMask? = nil, opacity: Float, seconds: Double) {
        let layer = CALayer(), old = boards[number]
        order += 0.0001
        quietly {
            prepare(layer, frame: frame, depth: CGFloat(number) + order)
            layer.backgroundColor = color?.cgColor
            layer.contents = image
            if let image, let view { layer.contentsRect = Self.unit(view, in: CGSize(width: image.width, height: image.height)) }
        }
        boards[number] = layer
        if let mask, seconds > 0 { wipe(layer, mask, reveal: true, seconds: seconds) { old?.removeFromSuperlayer() } } else {
            fade(layer, from: 0, to: opacity, seconds: seconds) { old?.removeFromSuperlayer() }
        }
    }

    /// 面を引き伸ばしながら動かす。`vanish` なら同時に消す。
    func stretch(_ number: Int, to frame: CGRect, vanish: Bool, seconds: Double) {
        guard let layer = boards[number] else { return }
        let group = CAAnimationGroup()
        let position = CABasicAnimation(keyPath: "position"), bounds = CABasicAnimation(keyPath: "bounds")
        position.fromValue = layer.position; position.toValue = frame.origin
        bounds.fromValue = layer.bounds; bounds.toValue = CGRect(origin: .zero, size: frame.size)
        group.animations = [position, bounds]
        group.duration = seconds
        quietly { layer.frame = frame; if seconds > 0 { layer.add(group, forKey: "stretch") } }
        if vanish { fade(layer, to: 0, seconds: seconds) }
    }

    func removeBoard(_ number: Int, mask: ExhibitMask? = nil, seconds: Double) {
        if (1000..<2000).contains(number) { leave([number - 1000], seconds: seconds); return }
        guard let layer = boards.removeValue(forKey: number) else { return }
        if let mask, seconds > 0 { wipe(layer, mask, reveal: false, seconds: seconds) { layer.removeFromSuperlayer() } } else {
            fade(layer, to: 0, seconds: seconds) { layer.removeFromSuperlayer() }
        }
    }

    func fade(_ number: Int, to opacity: Float, seconds: Double, delay: Double) {
        guard let layer = layer(number) else { return }
        fade(layer, to: opacity, seconds: seconds, delay: delay)
    }

    /// 今の画面のうち、番号が `top` までの面を 1 枚の絵にする。`number` はその絵を置く面。
    func snapshot(upTo top: Int, into number: Int) -> CGImage? {
        settle()
        // 寄っている面の中に置く絵は、置いたあとで寄るので、寄る前の形で写す
        let zoom = world.transform, plain = CGFloat(number) < Self.worldTop
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        format.opaque = true
        let hidden = ((root.sublayers ?? []) + (world.sublayers ?? [])).filter { $0.zPosition >= CGFloat(top + 1) && !$0.isHidden }
        var still: CALayer?
        quietly {
            hidden.forEach { $0.isHidden = true }
            if plain { world.transform = CATransform3DIdentity }
            if let movie, let image = movie.still() {
                let layer = CALayer()
                prepare(layer, frame: movie.layer.frame, depth: movie.layer.zPosition)
                layer.contents = image
                still = layer
            }
        }
        defer { quietly { hidden.forEach { $0.isHidden = false }; world.transform = zoom; still?.removeFromSuperlayer() } }
        return UIGraphicsImageRenderer(size: size, format: format).image { root.render(in: $0.cgContext) }.cgImage
    }

    // ---- 動き ----

    private func move(_ layer: CALayer, to point: CGPoint, seconds: Double) {
        let from = layer.presentation()?.position ?? layer.position
        quietly {
            layer.removeAnimation(forKey: "move")
            layer.position = point
            guard seconds > 0, from != point else { return }
            let animation = CABasicAnimation(keyPath: "position")
            animation.fromValue = from
            animation.toValue = point
            animation.duration = seconds
            animation.timingFunction = CAMediaTimingFunction(name: .easeOut)
            layer.add(animation, forKey: "move")
        }
    }

    /// 動きの 1 区切り。`relative` なら今いる所からのずれ。
    struct Step { var x: Double, y: Double, seconds: Double, relative: Bool, easing: Int }

    /// `2.x.y.3.時間.x.y.緩急.5.…6.回数` の並びを区切りの列にする。
    static func steps(_ sequence: String) -> [Step] {
        var n = sequence.split(separator: ".").map { Int($0) ?? 0 }[...]
        func next() -> Double { Double(n.popFirst() ?? 0) }
        var result: [Step] = [], loop = 0
        while let kind = n.popFirst() {
            switch kind {
            case 1: return result
            case 2:
                let x = next(), y = next()
                if Int(x) != keep || Int(y) != keep { result.append(Step(x: x, y: y, seconds: 0, relative: false, easing: 0)) }
            case 3, 4:
                let time = next() / 1000, x = next(), y = next(), easing = Int(next())
                result.append(Step(x: x, y: y, seconds: time, relative: kind == 3, easing: easing))
            case 5: loop = result.count
            case 6:
                // 終わりの無い繰り返しも、次の指示で止まるまで続けば足りる
                let times = n.popFirst() ?? 0, part = result[min(loop, result.count)...]
                for _ in 0..<(times > 0 ? min(times, 50) : 50) where result.count < 2000 { result += part }
            case 7: _ = next(); _ = next()
            case 8: result.append(Step(x: 0, y: 0, seconds: next() / 1000, relative: true, easing: 0))
            case 9: _ = next(); _ = next(); _ = next(); _ = next()
            default: return result
            }
        }
        return result
    }

    /// 終わるまでの時間を返す。
    @discardableResult
    func run(_ number: Int, _ steps: [Step], instant: Bool) -> Double {
        guard let layer = layer(number), !steps.isEmpty else { return 0 }
        var point = layer.position, points = [point], times = [0.0], total = 0.0, curves: [CAMediaTimingFunction] = []
        for step in steps {
            if step.relative { point.x += step.x; point.y += step.y } else {
                if Int(step.x) != Self.keep { point.x = step.x }
                if Int(step.y) != Self.keep { point.y = step.y }
            }
            total += step.seconds
            points.append(point)
            times.append(total)
            curves.append(CAMediaTimingFunction(name: step.easing == 0 ? .linear : step.easing == 2 ? .easeIn : .easeOut))
        }
        quietly {
            layer.removeAnimation(forKey: "move")
            layer.position = point
            guard !instant, total > 0 else { return }
            let animation = CAKeyframeAnimation(keyPath: "position")
            animation.values = points
            animation.keyTimes = times.map { NSNumber(value: $0 / total) }
            animation.timingFunctions = curves
            animation.duration = total
            layer.add(animation, forKey: "move")
        }
        return instant ? 0 : total
    }

    func stopMoves() { (people.values.map(\.layer) + boards.values).forEach { $0.removeAnimation(forKey: "move") } }

    // ---- 動く絵 ----

    func startAnimation(_ id: Int, _ source: ExhibitAnimation, layer number: Int, at point: CGPoint, opacity: Float, seconds: Double) {
        stopAnimation(id, seconds: 0)
        let layer = CALayer(), frame = CGRect(x: point.x, y: point.y, width: CGFloat(source.width), height: CGFloat(source.height))
        order += 0.0001
        if let board = boards[number] {
            // 面があれば、その中に、面の絵の形で切り抜いて出す
            quietly {
                layer.anchorPoint = .zero
                layer.frame = frame
                if let shape = board.contents {
                    let cut = CALayer()
                    cut.frame = CGRect(origin: CGPoint(x: -point.x, y: -point.y), size: board.bounds.size)
                    cut.contents = shape
                    layer.mask = cut
                }
                board.addSublayer(layer)
            }
        } else { quietly { prepare(layer, frame: frame, depth: CGFloat(number) + order) } }
        if boards[number] == nil, let clipper, clipper.layers.contains(number) {
            quietly {
                let cut = CALayer()
                cut.frame = CGRect(origin: CGPoint(x: -point.x, y: -point.y), size: size)
                cut.contents = clipper.shape
                layer.mask = cut
            }
        }
        fade(layer, from: 0, to: opacity, seconds: seconds)
        let task = Task { [weak self, weak layer] in
            var n = 0
            while !Task.isCancelled {
                let index = n, began = CACurrentMediaTime()
                let image = await Task.detached { source.frame(index) }.value
                guard !Task.isCancelled, let self, let layer else { return }
                if let image { self.quietly { layer.contents = image } }
                n = (n + 1) % source.frames
                if source.frames == 1 { return }
                let rest = max(0.005, source.delay - (CACurrentMediaTime() - began))
                try? await Task.sleep(nanoseconds: UInt64(rest * 1_000_000_000))
            }
        }
        animations[id] = (layer, task)
    }

    func stopAnimation(_ id: Int, seconds: Double) {
        guard let (layer, task) = animations.removeValue(forKey: id) else { return }
        fade(layer, to: 0, seconds: seconds) { task.cancel(); layer.removeFromSuperlayer() }
    }

    // ---- 漫符 (人の上に出る小さな絵) ----

    /// 1 こま分の動き。
    struct Beat: Equatable { var alpha: Double, x: Double, y: Double }

    /// `A.#1(15){4,-10}.3[..]` の並びを、こまごとの濃さと位置にする。`.` で 1 こま進む。
    static func beats(_ script: String) -> [Beat] {
        let s = Array(script)
        func number(_ i: inout Int) -> Int? {
            let start = i
            if i < s.count, s[i] == "-" { i += 1 }
            while i < s.count, s[i].isNumber { i += 1 }
            return Int(String(s[start..<i]))
        }
        var now = Beat(alpha: 1, x: 0, y: 0), result: [Beat] = []
        func run(_ i: inout Int, until end: Int) {
            while i < end, result.count < 3000 {
                switch s[i] {
                case ".": result.append(now); i += 1
                case "#":
                    i += 1
                    let kind = number(&i) ?? 0
                    if i < end, s[i] == "(" { i += 1 }
                    let value = number(&i) ?? 0
                    if i < end, s[i] == ")" { i += 1 }
                    if kind == 1 { now.alpha = Double(max(0, min(value, 15))) / 15 }
                    if kind == 9 { now.alpha = 0 }
                case "{":
                    i += 1
                    now.x += Double(number(&i) ?? 0)
                    if i < end, s[i] == "," { i += 1 }
                    now.y += Double(number(&i) ?? 0)
                    if i < end, s[i] == "}" { i += 1 }
                case "0"..."9", "[":
                    let times = s[i] == "[" ? 1 : number(&i) ?? 1
                    guard i < end, s[i] == "[" else { continue }
                    var depth = 0, close = i
                    while close < end { if s[close] == "[" { depth += 1 }; if s[close] == "]" { depth -= 1; if depth == 0 { break } }; close += 1 }
                    let start = i + 1
                    for _ in 0..<max(0, min(times, 100)) { var j = start; run(&j, until: close) }
                    i = close + 1
                default: i += 1
                }
            }
        }
        var i = 0
        run(&i, until: s.count)
        return result
    }

    func mark(_ character: Int, slot: Int, image: CGImage, at point: CGPoint, opacity: Float, beats: [Beat], each: Double) {
        guard let person = people[character] else { return }
        let layer = CALayer(), key = "\(character)-\(slot)"
        quietly {
            marks[key]?.removeFromSuperlayer()
            layer.anchorPoint = .zero
            layer.frame = CGRect(x: point.x, y: point.y, width: CGFloat(image.width), height: CGFloat(image.height))
            layer.contents = image
            person.layer.addSublayer(layer)
            marks[key] = layer
            guard !beats.isEmpty else { layer.opacity = opacity; return }
            layer.opacity = 0
            let fade = CAKeyframeAnimation(keyPath: "opacity"), move = CAKeyframeAnimation(keyPath: "position"), group = CAAnimationGroup()
            fade.values = beats.map { Float($0.alpha) * opacity }
            move.values = beats.map { CGPoint(x: point.x + $0.x, y: point.y + $0.y) }
            group.animations = [fade, move]
            group.duration = each * Double(beats.count)
            layer.add(group, forKey: "beats")
        }
    }

    /// 動く絵の漫符。
    func mark(_ character: Int, slot: Int, animation: ExhibitAnimation, at point: CGPoint, opacity: Float) {
        guard let person = people[character] else { return }
        let layer = CALayer(), key = "\(character)-\(slot)"
        quietly {
            marks[key]?.removeFromSuperlayer()
            layer.anchorPoint = .zero
            layer.frame = CGRect(x: point.x, y: point.y, width: CGFloat(animation.width), height: CGFloat(animation.height))
            layer.opacity = opacity
            person.layer.addSublayer(layer)
            marks[key] = layer
        }
        Task { [weak self, weak layer] in
            var n = 0
            while let layer, layer.superlayer != nil {
                let index = n, image = await Task.detached { animation.frame(index) }.value
                self?.quietly { layer.contents = image }
                n = (n + 1) % animation.frames
                try? await Task.sleep(nanoseconds: UInt64(animation.delay * 1_000_000_000))
            }
        }
    }

    func clearMarks(_ character: Int?, slot: Int? = nil) {
        for (key, layer) in marks {
            let part = key.split(separator: "-").map { Int($0) }
            guard character == nil || part.first == character, slot == nil || part.last == slot else { continue }
            layer.removeFromSuperlayer()
            marks[key] = nil
        }
    }
    var markCount: Int { marks.count }

    // ---- 保存と復元 ----

    /// 今いる人と、その服と位置。奥から順。
    var standing: [(character: Int, dress: Int, position: Int)] {
        people.sorted { $0.value.layer.zPosition < $1.value.layer.zPosition }.map { ($0.key, $0.value.spec.dress, $0.value.position) }
    }
    #if DEBUG
    /// 検査用: 奥から順の面の一覧。
    var layout: String {
        func text(_ layer: CALayer) -> String {
            let f = layer.frame, c = layer.contentsRect
            return "\(String(format: "%.4f", layer.zPosition)) \(Int(f.minX)),\(Int(f.minY)),\(Int(f.width)),\(Int(f.height)) a\(layer.opacity)\(layer.isHidden ? " hidden" : "")\(layer.contents == nil ? "" : " picture \(String(format: "%.3f,%.3f,%.3f,%.3f", c.minX, c.minY, c.width, c.height))")\(layer.mask == nil ? "" : " mask")"
        }
        return ((world.sublayers ?? []) + (root.sublayers ?? []).filter { $0 !== world }).sorted { $0.zPosition < $1.zPosition }.map(text).joined(separator: " / ")
    }
    #endif
    func hasBoard(_ number: Int) -> Bool { boards[number] != nil }
    func hasAnimation(_ id: Int) -> Bool { animations[id] != nil }

    /// 動いたり濃さが変わったりした面の、行き着く先。
    var places: [Int: [Double]] {
        var result: [Int: [Double]] = [:]
        for (number, layer) in boards { result[number] = [layer.position.x, layer.position.y, Double(layer.opacity)] }
        for (character, person) in people { result[1000 + character] = [person.layer.position.x, person.layer.position.y, Double(person.layer.opacity)] }
        return result
    }

    func restore(_ places: [Int: [Double]]) {
        settle()
        quietly {
            for (number, value) in places where value.count == 3 {
                guard let layer = layer(number) else { continue }
                layer.position = CGPoint(x: value[0], y: value[1])
                layer.opacity = Float(value[2])
            }
        }
    }

    // ---- 場面の切り替え ----

    /// 全体を 1 色に沈める。終わったら `clear` を呼ぶ。
    func cover(_ color: UIColor, seconds: Double) {
        let layer = CALayer()
        quietly { prepare(layer, frame: root.bounds, depth: Self.coverDepth); layer.backgroundColor = color.cgColor }
        boards[Int(Self.coverDepth)] = layer
        fade(layer, from: 0, to: 1, seconds: seconds)
    }

    func clear(_ color: UIColor) {
        settle()
        for (_, animation) in animations { animation.task.cancel() }
        movie?.stop()
        movie = nil
        movieLeaving = false
        clipper = nil
        quietly {
            root.sublayers?.forEach { $0.removeFromSuperlayer() }
            animations.removeAll(); people.removeAll(); boards.removeAll(); fading.removeAll(); marks.removeAll()
            makeWorld()
            base = CALayer()
            order = 0
            prepare(base, frame: root.bounds, depth: 0)
            base.backgroundColor = color.cgColor
        }
    }
}
