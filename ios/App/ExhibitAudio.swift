import AVFoundation

/// ExHIBIT の音。音楽・環境音・効果音・声を別々の口で鳴らす。
@MainActor
final class ExhibitAudio {
    enum Channel: Hashable { case music, environment, loop, voice, environmentVoice(Int) }

    /// 設定画面の音量 (0–1)
    struct Gains: Codable, Equatable { var music = 0.7, effect = 0.8, voice = 1.0 }

    private struct Playing { let player: AVAudioPlayer; var volume: Int }

    private let assets: ExhibitAssets
    private let onError: (String, Error) -> Void
    private var playing: [Channel: Playing] = [:]
    /// 読み込みの途中で次の指示が来たら、前の分は鳴らさない
    private var turn: [Channel: Int] = [:]
    private var effects: [AVAudioPlayer] = []
    private var closed = false
    private(set) var started = 0
    /// 自動の確認では音を出さない
    var muted = false
    var gains = Gains() { didSet { for (channel, now) in playing { now.player.volume = level(channel, now.volume) } } }

    init(assets: ExhibitAssets, onError: @escaping (String, Error) -> Void) {
        self.assets = assets
        self.onError = onError
        try? AVAudioSession.sharedInstance().setCategory(.playback)
        try? AVAudioSession.sharedInstance().setActive(true)
    }

    /// 音量は 256 が最大。負なら最大とみなす。
    private func level(_ channel: Channel?, _ value: Int) -> Float {
        let gain: Double
        switch channel {
        case .music: gain = gains.music
        case .voice, .environmentVoice: gain = gains.voice
        default: gain = gains.effect
        }
        return muted ? 0 : Float(gain) * (value < 0 ? 1 : Float(min(value, 256)) / 256)
    }

    func play(_ channel: Channel, label: String, volume: Int, loops: Int, fade: Double, _ load: @escaping () async throws -> Data?) {
        let mine = (turn[channel] ?? 0) + 1
        turn[channel] = mine
        if let old = playing.removeValue(forKey: channel) { Self.stop(old.player, fade: fade) }
        Task {
            do {
                guard let data = try await load(), !closed, turn[channel] == mine else { return }
                let player = try AVAudioPlayer(data: data)
                player.numberOfLoops = loops
                player.volume = fade > 0 ? 0 : level(channel, volume)
                player.play()
                if fade > 0 { player.setVolume(level(channel, volume), fadeDuration: fade) }
                playing[channel] = Playing(player: player, volume: volume)
                started += 1
            } catch { onError(label, error) }
        }
    }

    var movieVolume: Float { muted ? 0 : Float(gains.music) }

    func setVolume(_ channel: Channel, _ volume: Int, fade: Double) {
        guard var now = playing[channel] else { return }
        now.volume = volume
        playing[channel] = now
        now.player.setVolume(level(channel, volume), fadeDuration: fade)
    }

    func stop(_ channel: Channel, fade: Double) {
        turn[channel, default: 0] += 1
        if let now = playing.removeValue(forKey: channel) { Self.stop(now.player, fade: fade) }
    }

    func stopEnvironmentVoices(fade: Double) {
        for channel in Set(playing.keys).union(turn.keys) {
            if case .environmentVoice = channel { stop(channel, fade: fade) }
        }
    }

    func stopAll(fade: Double) {
        [Channel.music, .environment, .loop, .voice].forEach { stop($0, fade: fade) }
        stopEnvironmentVoices(fade: fade)
        stopEffects()
    }

    private static func stop(_ player: AVAudioPlayer, fade: Double) {
        guard fade > 0, player.isPlaying else { player.stop(); return }
        player.setVolume(0, fadeDuration: fade)
        DispatchQueue.main.asyncAfter(deadline: .now() + fade) { player.stop() }
    }

    /// 繰り返し鳴らしている音が止まっていたら、続きから鳴らす。
    func resume() {
        guard !closed else { return }
        try? AVAudioSession.sharedInstance().setActive(true)
        for now in playing.values where now.player.numberOfLoops < 0 && !now.player.isPlaying { now.player.play() }
    }

    func isPlaying(_ channel: Channel) -> Bool { playing[channel]?.player.isPlaying ?? false }
    var channelCount: Int { playing.count }

    func effect(_ path: String, volume: Int) {
        Task {
            do {
                let player = try AVAudioPlayer(data: try await assets.sound(path))
                guard !closed else { return }
                effects.removeAll { !$0.isPlaying }
                player.volume = level(nil, volume)
                player.play()
                effects.append(player)
                started += 1
            } catch { onError(path, error) }
        }
    }

    func stopEffects() {
        effects.forEach { Self.stop($0, fade: 0.1) }
        effects.removeAll()
    }

    func close() {
        closed = true
        playing.values.forEach { $0.player.stop() }
        effects.forEach { $0.stop() }
        playing.removeAll()
        effects.removeAll()
    }
}
