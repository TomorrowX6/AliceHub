import AVFoundation

/// Flash のゲームの音。C のミキサー (flash/fl_mix.c) を AVAudioEngine から呼び、MP3 はここで全部展開してから渡す。
///
/// 展開は裏で行うので、終わる前に止められた音は鳴らさない。
@MainActor
final class FlashAudio {
    private let mixer = Mixer()
    private let engine = AVAudioEngine()
    private var observers: [NSObjectProtocol] = []
    /// 展開を待っている音の、今の音量
    private var waiting: [Int32: Float] = [:]
    private var short: [UInt32: Data] = [:]
    private var shortBytes = 0
    private var closed = false, paused = false
    private(set) var started = 0
    private(set) var failed = 0
    var muted = false { didSet { engine.mainMixerNode.outputVolume = muted ? 0 : 1 } }

    /// 音のスレッドと一緒に使うので、最後に使った方が片付ける。
    private final class Mixer: @unchecked Sendable {
        let raw = fl_mixer_new()!
        deinit { fl_mixer_free(raw) }
    }

    init() {
        try? AVAudioSession.sharedInstance().setCategory(.playback)
        try? AVAudioSession.sharedInstance().setActive(true)
        let format = AVAudioFormat(standardFormatWithSampleRate: 44100, channels: 2)!
        let mixer = mixer
        let source = AVAudioSourceNode(format: format) { _, _, frames, output in
            let list = UnsafeMutableAudioBufferListPointer(output)
            guard list.count == 2, let left = list[0].mData, let right = list[1].mData else { return kAudio_ParamError }
            fl_mixer_render(mixer.raw, left.assumingMemoryBound(to: Float.self), right.assumingMemoryBound(to: Float.self), Int32(frames))
            return noErr
        }
        engine.attach(source)
        engine.connect(source, to: engine.mainMixerNode, format: format)
        run()
        let center = NotificationCenter.default
        for name in [Notification.Name.AVAudioEngineConfigurationChange, AVAudioSession.interruptionNotification, AVAudioSession.mediaServicesWereResetNotification] {
            observers.append(center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in MainActor.assumeIsolated { self?.run() } })
        }
    }

    private func run() {
        guard !closed, !paused, !engine.isRunning else { return }
        try? AVAudioSession.sharedInstance().setActive(true)
        try? engine.start()
    }

    func pause() { paused = true; engine.pause() }
    func resume() { paused = false; run() }

    func close() {
        closed = true
        waiting = [:]
        observers.forEach(NotificationCenter.default.removeObserver)
        observers = []
        engine.stop()
    }

    /// 鳴らし方の写し。C の側の配列は呼び出しの間しか使えない。
    struct Voice: Sendable {
        let id: Int32, sound: UInt32, loops: Int32, from: Int64, to: Int64
        let envelope: [UInt32]
        init(_ v: fl_voice) {
            (id, sound, loops, from, to) = (v.voice, v.sound, v.loops, v.in, v.out)
            envelope = v.env_count > 0 ? Array(UnsafeBufferPointer(start: v.env, count: Int(v.env_count) * 3)) : []
        }
    }

    /// `load` は MP3 と、頭から捨てるサンプル数を返す。
    func start(_ voice: Voice, volume: Float, load: @escaping @Sendable () async throws -> (Data, Int), onError: @escaping (Error) -> Void) {
        if voice.sound != 0, let pcm = short[voice.sound] { play(voice, volume, pcm); return }
        waiting[voice.id] = volume
        Task {
            do {
                let pcm = try await Task.detached(priority: .userInitiated) {
                    let (mp3, skip) = try await load()
                    return try Self.decode(mp3, skip: skip)
                }.value
                if voice.sound != 0, pcm.count < 2 << 20, shortBytes < 32 << 20, short[voice.sound] == nil { short[voice.sound] = pcm; shortBytes += pcm.count }
                guard !closed, let volume = waiting.removeValue(forKey: voice.id) else { return }
                play(voice, volume, pcm)
            } catch {
                waiting[voice.id] = nil
                failed += 1
                onError(error)
            }
        }
    }

    private func play(_ voice: Voice, _ volume: Float, _ pcm: Data) {
        guard let copy = malloc(max(pcm.count, 4))?.assumingMemoryBound(to: Int16.self) else { return }
        pcm.withUnsafeBytes { if let base = $0.baseAddress { memcpy(copy, base, pcm.count) } }
        voice.envelope.withUnsafeBufferPointer { envelope in
            var v = fl_voice(voice: voice.id, sound: voice.sound, url: nil, loops: voice.loops, in: voice.from, out: voice.to,
                             env_count: Int32(envelope.count / 3), env: envelope.baseAddress, volume: volume)
            fl_mixer_start(mixer.raw, &v, copy, Int64(pcm.count / 4))
        }
        started += 1
    }

    func stop(_ id: Int32) { waiting[id] = nil; fl_mixer_stop(mixer.raw, id) }
    func volume(_ id: Int32, _ value: Float) { if waiting[id] != nil { waiting[id] = value } else { fl_mixer_volume(mixer.raw, id, value) } }
    /// 鳴り終わった音の番号。無ければ nil。
    func finished() -> Int32? { let id = fl_mixer_done(mixer.raw); return id > 0 ? id : nil }

    /// MP3 → 44.1kHz ステレオ 16bit。
    nonisolated static func decode(_ mp3: Data, skip: Int) throws -> Data {
        func check(_ status: OSStatus) throws { if status != noErr { throw NSError(domain: NSOSStatusErrorDomain, code: Int(status)) } }
        final class Source { let data: Data; init(_ d: Data) { data = d } }
        let source = Source(mp3)
        var audio: AudioFileID?, file: ExtAudioFileRef?
        defer { if let file { ExtAudioFileDispose(file) }; if let audio { AudioFileClose(audio) }; withExtendedLifetime(source) {} }
        try check(AudioFileOpenWithCallbacks(Unmanaged.passUnretained(source).toOpaque(), { context, at, count, buffer, actual in
            let data = Unmanaged<Source>.fromOpaque(context).takeUnretainedValue().data
            let n = max(0, min(Int(count), data.count - Int(at)))
            if n > 0 { data.withUnsafeBytes { buffer.copyMemory(from: $0.baseAddress! + Int(at), byteCount: n) } }
            actual.pointee = UInt32(n)
            return noErr
        }, nil, { Int64(Unmanaged<Source>.fromOpaque($0).takeUnretainedValue().data.count) }, nil, kAudioFileMP3Type, &audio))
        try check(ExtAudioFileWrapAudioFileID(audio!, false, &file))
        var format = AudioStreamBasicDescription(mSampleRate: 44100, mFormatID: kAudioFormatLinearPCM,
                                                 mFormatFlags: kAudioFormatFlagIsSignedInteger | kAudioFormatFlagIsPacked,
                                                 mBytesPerPacket: 4, mFramesPerPacket: 1, mBytesPerFrame: 4, mChannelsPerFrame: 2, mBitsPerChannel: 16, mReserved: 0)
        try check(ExtAudioFileSetProperty(file!, kExtAudioFileProperty_ClientDataFormat, UInt32(MemoryLayout.size(ofValue: format)), &format))
        var pcm = Data()
        var part = [UInt8](repeating: 0, count: 1 << 18)
        while true {
            var frames = UInt32(part.count / 4)
            try part.withUnsafeMutableBytes { bytes in
                var list = AudioBufferList(mNumberBuffers: 1, mBuffers: AudioBuffer(mNumberChannels: 2, mDataByteSize: UInt32(bytes.count), mData: bytes.baseAddress))
                try check(ExtAudioFileRead(file!, &frames, &list))
            }
            if frames == 0 { break }
            pcm.append(contentsOf: part[0..<Int(frames) * 4])
            guard pcm.count < 400 << 20 else { throw CocoaError(.fileReadTooLarge) }
        }
        return skip > 0 ? pcm.dropFirst(min(skip * 4, pcm.count)).withUnsafeBytes { Data($0) } : pcm
    }
}
