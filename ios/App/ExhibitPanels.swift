import AVFoundation
import SwiftUI

enum ExhibitPanel { case save, load, history, settings, extras }

enum ExhibitPanelAction {
    case close(playedMusic: Bool)
    case save(Int), load(ExhibitSave), back(ExhibitLine), replay(ExhibitAssets.Scene)
}

/// ゲームと同じ横向きのまま開く。
final class ExhibitPanelHost: UIHostingController<ExhibitPanelView> {
    override var supportedInterfaceOrientations: UIInterfaceOrientationMask { .landscape }
    override var prefersStatusBarHidden: Bool { true }
}

/// ExHIBIT のゲームの上に開く画面。セーブ・ロード・履歴・設定・おまけ。
struct ExhibitPanelView: View {
    let panel: ExhibitPanel
    let saves: ExhibitSaves
    @State var settings: ExhibitSettings
    let history: [ExhibitLine]
    let assets: ExhibitAssets
    let marker: ExhibitGameMarker
    let profile: ExhibitProfile
    let gameIsRunning: Bool
    let onSettings: (ExhibitSettings) -> Void
    let onVoice: (Int) -> Void
    let onMusic: (Int?) -> Void
    let onAction: (ExhibitPanelAction) -> Void

    @State private var playedMusic = false

    private var title: String {
        switch panel {
        case .save: return "セーブ"
        case .load: return "ロード"
        case .history: return "文章の履歴"
        case .settings: return "設定"
        case .extras: return "おまけ"
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            ZStack {
                Text(title).font(.headline)
                HStack {
                    Spacer()
                    Button { onAction(.close(playedMusic: playedMusic)) } label: {
                        Image(systemName: "xmark").frame(width: 44, height: 44).background(Color.white.opacity(0.12)).clipShape(Circle())
                    }
                    .accessibilityLabel("閉じる")
                }
            }
            .padding(.horizontal, 16).padding(.vertical, 8)
            switch panel {
            case .save, .load:
                ExhibitSlots(saves: saves, saving: panel == .save, gameIsRunning: gameIsRunning, onAction: onAction)
            case .history:
                ExhibitHistory(lines: history, onVoice: onVoice, onBack: { onAction(.back($0)) })
            case .settings:
                ExhibitSettingsForm(settings: $settings)
            case .extras:
                ExhibitExtras(assets: assets, marker: marker, profile: profile,
                              onMusic: { playedMusic = true; onMusic($0) }, onReplay: { onAction(.replay($0)) })
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background((panel == .settings ? Color.black : Color(red: 0.07, green: 0.08, blue: 0.12).opacity(0.96)).ignoresSafeArea())
        .foregroundColor(.white)
        .environment(\.colorScheme, .dark)
        .onChange(of: settings) { onSettings($0) }
    }
}

// ---- セーブとロード ----

private struct ExhibitSlots: View {
    let saves: ExhibitSaves
    let saving: Bool, gameIsRunning: Bool
    let onAction: (ExhibitPanelAction) -> Void

    @State private var found: [Int: ExhibitSave] = [:]
    @State private var asking: Int?
    @State private var deleting: Int?
    @State private var failure: String?

    private static let dates: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "ja_JP")
        formatter.dateFormat = "M月d日 H:mm"
        return formatter
    }()

    var body: some View {
        ScrollView {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 230), spacing: 14)], spacing: 14) {
                ForEach(saving ? Array(1...ExhibitSaves.slots) : [0] + Array(1...ExhibitSaves.slots), id: \.self) { slot in
                    if saving || found[slot] != nil { card(slot) }
                }
            }
            .padding(16)
            if !saving, found.isEmpty { Text("まだセーブデータがありません。").foregroundColor(.secondary).padding(40) }
        }
        .onAppear { found = saves.all() }
        .alert(saving ? "上書きしますか？" : "このデータから始めますか？", isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } })) {
            Button("キャンセル", role: .cancel) {}
            Button(saving ? "上書き" : "ロード") { if let slot = asking { act(slot) } }
        } message: {
            Text(saving ? "\(asking ?? 0) 番のデータは元に戻せません。" : "セーブしていない所は失われます。")
        }
        .alert("このデータを消しますか？", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } })) {
            Button("キャンセル", role: .cancel) {}
            Button("消す", role: .destructive) { if let slot = deleting { saves.delete(slot); found[slot] = nil } }
        } message: { Text("元に戻せません。") }
        .alert("セーブできませんでした", isPresented: Binding(get: { failure != nil }, set: { if !$0 { failure = nil } })) {
            Button("閉じる", role: .cancel) {}
        } message: { Text(failure ?? "") }
    }

    private func act(_ slot: Int) {
        guard saving else {
            if let save = found[slot] { onAction(.load(save)) }
            return
        }
        onAction(.save(slot))
        failure = saves.failure
        found[slot] = saves.load(slot)
    }

    private func card(_ slot: Int) -> some View {
        let save = found[slot]
        return Button {
            // 消えるものがあるときだけ確かめる
            if saving ? save != nil : gameIsRunning { asking = slot } else { act(slot) }
        } label: {
            VStack(alignment: .leading, spacing: 6) {
                ZStack {
                    Color.white.opacity(0.06)
                    if let image = ExhibitPicture.shot(save?.thumbnail) { Image(uiImage: image).resizable().scaledToFill() } else if save == nil { Image(systemName: "plus").foregroundColor(.secondary) }
                }
                .aspectRatio(16 / 9, contentMode: .fit)
                .clipShape(RoundedRectangle(cornerRadius: 8))
                HStack {
                    Text(slot == 0 ? "自動" : "\(slot)").font(.subheadline.bold())
                    Spacer()
                    Text(save.map { Self.dates.string(from: $0.date) } ?? "空き").font(.caption).foregroundColor(.secondary)
                }
                Text(save.map { ExhibitPlayer.shown(($0.name.isEmpty ? "" : $0.name + "  ") + $0.text.replacingOccurrences(of: "\n", with: "")) } ?? " ")
                    .font(.caption).lineLimit(2, reservesSpace15: true).multilineTextAlignment(.leading)
            }
            .padding(10)
            .background(Color.white.opacity(0.08))
            .clipShape(RoundedRectangle(cornerRadius: 12))
        }
        .buttonStyle(.plain)
        .contextMenu { if save != nil { Button("消す", role: .destructive) { deleting = slot } } }
    }
}

private extension View {
    /// 1 行のときも 2 行分の高さを取り、並びをそろえる (iOS 15 には reservesSpace が無い)。
    func lineLimit(_ lines: Int, reservesSpace15: Bool) -> some View {
        lineLimit(lines).frame(maxWidth: .infinity, minHeight: CGFloat(lines) * 16, alignment: .topLeading)
    }
}

// ---- 履歴 ----

private struct ExhibitHistory: View {
    let lines: [ExhibitLine]
    let onVoice: (Int) -> Void
    let onBack: (ExhibitLine) -> Void

    var body: some View {
        ScrollViewReader { reader in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(lines) { line in
                        HStack(alignment: .top, spacing: 16) {
                            VStack(alignment: .leading, spacing: 4) {
                                if !line.name.isEmpty { Text(ExhibitPlayer.shown(line.name)).font(.subheadline.bold()).foregroundColor(Color(red: 1, green: 0.7, blue: 0.8)) }
                                Text(ExhibitPlayer.shown(line.text)).font(.title3).fixedSize(horizontal: false, vertical: true)
                            }
                            Spacer(minLength: 0)
                            if let voice = line.voice {
                                Button { onVoice(voice) } label: { Image(systemName: "speaker.wave.2.fill").frame(width: 44, height: 44) }.accessibilityLabel("声を聞く")
                            }
                            if line.state != nil {
                                Button { onBack(line) } label: { Image(systemName: "arrow.uturn.backward").frame(width: 44, height: 44) }.accessibilityLabel("ここへ戻る")
                            }
                        }
                        .padding(.vertical, 10)
                        .id(line.id)
                        Divider().background(Color.white.opacity(0.15))
                    }
                }
                .padding(.horizontal, 60).padding(.bottom, 24)
            }
            .onAppear { if let last = lines.last { reader.scrollTo(last.id, anchor: .bottom) } }
        }
    }
}

// ---- 設定 ----

private struct ExhibitSettingsForm: View {
    @Binding var settings: ExhibitSettings

    private func slider(_ title: String, _ value: Binding<Double>, _ range: ClosedRange<Double>, _ label: String) -> some View {
        HStack {
            Text(title).frame(width: 190, alignment: .leading)
            Slider(value: value, in: range).accessibilityLabel(title)
            Text(label).font(.callout.monospacedDigit()).foregroundColor(.secondary).frame(width: 90, alignment: .trailing)
        }
    }

    private func percent(_ value: Double) -> String { "\(Int((value * 100).rounded()))%" }

    var body: some View {
        Form {
            Section("音量") {
                slider("音楽・動画", $settings.gains.music, 0...1, percent(settings.gains.music))
                slider("効果音・環境音", $settings.gains.effect, 0...1, percent(settings.gains.effect))
                slider("声", $settings.gains.voice, 0...1, percent(settings.gains.voice))
            }
            Section("文章") {
                // 右ほど速い
                slider("文字の速さ", Binding(get: { 100 - settings.textDelay }, set: { settings.textDelay = 100 - $0 }), 0...100, settings.textDelay < 1 ? "一度に" : "\(Int(1000 / settings.textDelay)) 字/秒")
                slider("自動送りの待ち時間", $settings.autoWait, 0...5, String(format: "%.1f 秒", settings.autoWait))
                Toggle("次の文章に進んでも声を続ける", isOn: $settings.keepsVoice)
                Toggle("早送りは読んだ文章だけ", isOn: $settings.skipsOnlyRead)
            }
            Section("ゲーム") {
                Toggle("断面図を表示する", isOn: Binding(get: { settings.hidesSection != true }, set: { settings.hidesSection = $0 ? nil : true }))
                Toggle("カウントダウンを表示する", isOn: Binding(get: { settings.hidesCount != true }, set: { settings.hidesCount = $0 ? nil : true }))
                Picker("カウントダウンの前の選択", selection: Binding(get: { settings.fixedChoice ?? 0 }, set: { settings.fixedChoice = $0 == 0 ? nil : $0 })) {
                    Text("毎回選ぶ").tag(0); Text("いつも上").tag(1); Text("いつも下").tag(2)
                }
            }
            Section { Button("初めの設定に戻す") { settings = ExhibitSettings() } }
        }
        .frame(maxWidth: 820)
        .tint(Color(red: 1, green: 0.55, blue: 0.7))
    }
}

// ---- おまけ ----

private struct ExhibitExtras: View {
    let assets: ExhibitAssets
    let marker: ExhibitGameMarker
    let profile: ExhibitProfile
    let onMusic: (Int?) -> Void
    let onReplay: (ExhibitAssets.Scene) -> Void

    private enum Tab: String, CaseIterable { case scenes = "回想", pictures = "CG", music = "音楽" }
    @State private var tab = Tab.scenes
    @State private var albums: [ExhibitAssets.Album] = []
    @State private var scenes: [ExhibitAssets.Scene] = []
    @State private var viewing: [ExhibitAssets.Page]?
    @State private var playing: Int?
    @State private var failure: String?

    private var tracks: [Int] { (1...99).filter { assets.exists(ExhibitAssets.musicPath($0)) } }
    private func seen(_ album: ExhibitAssets.Album) -> [ExhibitAssets.Page] { album.pages.filter { profile.pictures.contains($0.number) } }

    var body: some View {
        ZStack {
            VStack(spacing: 8) {
                Picker("", selection: $tab) { ForEach(Tab.allCases, id: \.self) { Text($0.rawValue).tag($0) } }
                    .pickerStyle(.segmented).frame(maxWidth: 420)
                ScrollView {
                    if let failure { Text("一覧を読み込めませんでした。\n\(failure)").foregroundColor(.secondary).padding(40) }
                    switch tab {
                    case .scenes:
                        Text("\(scenes.filter { profile.scenes.contains($0.number) }.count) / \(scenes.count)").font(.caption).foregroundColor(.secondary)
                        grid(scenes.indices) { i in
                            tile(scenes[i].thumbnail, "\(scenes[i].number)", open: profile.scenes.contains(scenes[i].number)) { onReplay(scenes[i]) }
                        }
                    case .pictures:
                        Text("\(albums.map { seen($0).count }.reduce(0, +)) / \(albums.map(\.pages.count).reduce(0, +)) 枚").font(.caption).foregroundColor(.secondary)
                        grid(albums.indices) { i in
                            let pages = seen(albums[i])
                            tile(albums[i].thumbnail, "\(pages.count) / \(albums[i].pages.count)", open: !pages.isEmpty) { viewing = pages }
                        }
                    case .music:
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 12)], spacing: 12) {
                            ForEach(tracks, id: \.self) { n in
                                let open = profile.music.contains(n)
                                Button {
                                    playing = playing == n ? nil : n
                                    onMusic(playing)
                                } label: {
                                    Label(open ? "曲 \(n)" : "まだ", systemImage: !open ? "lock.fill" : playing == n ? "stop.fill" : "play.fill")
                                        .frame(maxWidth: .infinity, minHeight: 48).background(Color.white.opacity(playing == n ? 0.25 : 0.08)).clipShape(RoundedRectangle(cornerRadius: 10))
                                }
                                .buttonStyle(.plain).disabled(!open).opacity(open ? 1 : 0.4)
                            }
                        }
                        .padding(16)
                    }
                }
            }
            if let viewing { ExhibitPages(assets: assets, pages: viewing) { self.viewing = nil } }
        }
        .task {
            do {
                async let a = assets.albums(marker: marker)
                async let b = assets.scenes()
                (albums, scenes) = try await (a, b)
            } catch { failure = error.localizedDescription }
        }
    }

    private func grid<Item: View>(_ range: Range<Int>, @ViewBuilder _ item: @escaping (Int) -> Item) -> some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 190), spacing: 12)], spacing: 12) { ForEach(range, id: \.self) { item($0) } }.padding(16)
    }

    private func tile(_ path: String, _ label: String, open: Bool, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack(spacing: 4) {
                ZStack {
                    Color.white.opacity(0.06)
                    if open { ExhibitPicture(assets: assets, path: path, states: 3) } else { Image(systemName: "lock.fill").foregroundColor(.secondary) }
                }
                .aspectRatio(16 / 9, contentMode: .fit).clipShape(RoundedRectangle(cornerRadius: 8))
                Text(label).font(.caption).foregroundColor(.secondary)
            }
        }
        .buttonStyle(.plain).disabled(!open)
    }
}

/// 見えたときに読み込む絵。
struct ExhibitPicture: View {
    let assets: ExhibitAssets
    let path: String
    /// 一覧の小さな絵は、ボタンと同じく 3 つの状態が横に並ぶ
    var states = 1
    @State private var image: CGImage?

    var body: some View {
        ZStack { if let image { Image(uiImage: UIImage(cgImage: image)).resizable().scaledToFit() } }
            .task(id: path) {
                guard let picture = try? await assets.picture(path) else { image = nil; return }
                image = states == 1 ? picture : picture.cropping(to: CGRect(x: 0, y: 0, width: picture.width / states, height: picture.height))
            }
    }

    static func shot(_ data: Data?) -> UIImage? {
        #if DEBUG
        if ExhibitAssets.blank { return nil }
        #endif
        return data.flatMap(UIImage.init(data:))
    }
}

/// CG を 1 枚ずつ見る。触れると次、最後の次で閉じる。
private struct ExhibitPages: View {
    let assets: ExhibitAssets
    let pages: [ExhibitAssets.Page]
    let onClose: () -> Void
    @State private var index = 0

    var body: some View {
        let page = pages[min(index, pages.count - 1)], path = String(format: "res/g/ev/%02d/%04d.", page.number / 100, page.number)
        ZStack {
            Color.black.ignoresSafeArea()
            if page.isMovie { ExhibitMovieView(assets: assets, path: path + "wmv").id(page.number) } else { ExhibitPicture(assets: assets, path: path + "gyu") }
        }
        .contentShape(Rectangle())
        .onTapGesture { if index + 1 < pages.count { index += 1 } else { onClose() } }
        .gesture(DragGesture(minimumDistance: 40).onEnded { drag in
            if drag.translation.width < 0, index + 1 < pages.count { index += 1 }
            if drag.translation.width > 0, index > 0 { index -= 1 }
        })
    }
}

private struct ExhibitMovieView: UIViewRepresentable {
    let assets: ExhibitAssets
    let path: String

    final class Host: UIView {
        var movie: ExhibitMovie?
        override func layoutSubviews() { super.layoutSubviews(); movie?.layer.frame = bounds }
    }

    func makeUIView(context: Context) -> Host {
        let host = Host()
        Task { [weak host] in
            guard let url = try? await assets.movie(path), let host else { return }
            let movie = ExhibitMovie(url, loops: true)
            movie.player.isMuted = true
            host.movie = movie
            host.layer.addSublayer(movie.layer)
            host.setNeedsLayout()
            movie.player.play()
        }
        return host
    }

    func updateUIView(_ uiView: Host, context: Context) {}
    static func dismantleUIView(_ uiView: Host, coordinator: ()) { uiView.movie?.stop(); uiView.movie = nil }
}
