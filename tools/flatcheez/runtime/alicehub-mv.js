// RPGツクールMV のゲームを AliceHub の WebView で動かすためのつなぎ。main.js の代わりに読む。
//
// - セーブ: localStorage の代わりに alpsSaveBridge へ書く。名前も中身も PC 版の save/*.rpgsave と同じ
// - 音: いつも .ogg を使う。端末が Ogg を読めなければ、アプリが WAV にしたもの (`?wav`) をもらう
// - ファイル名: Windows は大文字と小文字を区別しないので、一覧 (alicehub-files.json) から本当の名前を探す
(() => {
  'use strict';
  const bridge = globalThis.alpsSaveBridge;
  const params = new URLSearchParams(location.search);
  const saveSlots = Math.max(100, Math.min(999, Number(params.get('slots')) || 100));

  // ---- セーブ ----
  const saved = new Map();      // localStorage の名前 → 文字列
  const failures = [];
  let writing = Promise.resolve();

  /** localStorage の名前から PC 版のファイル名。保存しないもの (書き込み中だけの控えなど) は null。 */
  const fileName = key => {
    if (key === 'RPG Config') return 'config.rpgsave';
    if (key === 'RPG Global') return 'global.rpgsave';
    if (key === 'RPG Common') return 'common.rpgsave';
    const slot = /^RPG File(\d+)$/.exec(key);
    return slot ? `file${slot[1]}.rpgsave` : null;
  };
  const persist = (key, text) => {
    const name = fileName(key);
    if (!name || !bridge) return;
    writing = writing.then(() => bridge.save(name, btoa(text))).catch(error => {
      failures.push(`${name}: ${error}`);
      console.error(`save failed: ${name}: ${error}`);
    });
  };
  const storage = {
    getItem: key => saved.has(String(key)) ? saved.get(String(key)) : null,
    setItem(key, value) { saved.set(String(key), String(value)); persist(String(key), String(value)); },
    // ブリッジには削除が無いので空にする。空のファイルは読むときに「無い」と扱う
    removeItem(key) { if (saved.delete(String(key))) persist(String(key), ''); },
    clear() { for (const key of [...saved.keys()]) storage.removeItem(key); },
    key: index => [...saved.keys()][index] ?? null,
    get length() { return saved.size; },
  };
  Object.defineProperty(window, 'localStorage', { value: storage, configurable: true });

  const loadSaves = async slots => {
    if (!bridge) return;
    const keys = ['RPG Config', 'RPG Global', 'RPG Common', ...Array.from({ length: slots }, (_, i) => `RPG File${i + 1}`)];
    await Promise.all(keys.map(async key => {
      const data = await bridge.load(fileName(key));
      if (data) saved.set(key, atob(data).trim());
    }));
  };
  // アプリが終了と中断の前に呼ぶ
  globalThis.alicehubFlush = async () => { await writing; return failures.length ? failures.splice(0).join('\n') : 'done'; };

  // ---- シーンギャラリー ----
  const gallery = { entries: [], pending: null, seen: new Set() };
  const galleryName = 'alicehub-gallery.json';
  const loadGallery = async () => {
    if (!bridge) return;
    const data = await bridge.load(galleryName);
    if (!data) return;
    try {
      gallery.entries = JSON.parse(decodeURIComponent(escape(atob(data)))).filter(entry => entry && entry.image && entry.key);
      gallery.seen = new Set(gallery.entries.filter(entry => !entry.manual).map(entry => entry.key));
    } catch (error) { console.error(`gallery: ${error}`); }
  };
  const saveGallery = () => {
    if (!bridge) return;
    let utf8 = unescape(encodeURIComponent(JSON.stringify(gallery.entries)));
    while (gallery.entries.length > 1 && utf8.length > 12 * 1024 * 1024) {
      gallery.entries.shift();
      utf8 = unescape(encodeURIComponent(JSON.stringify(gallery.entries)));
    }
    gallery.seen = new Set(gallery.entries.filter(entry => !entry.manual).map(entry => entry.key));
    const data = btoa(utf8);
    writing = writing.then(() => bridge.save(galleryName, data)).catch(error => {
      failures.push(`gallery: ${error}`);
      console.error(`gallery: ${error}`);
    });
  };
  const sceneInfo = (eventId = 0) => {
    const map = globalThis.$gameMap?.mapId?.() || 0;
    const mapName = globalThis.$dataMap?.displayName || `マップ ${map}`;
    const event = eventId && globalThis.$dataMap?.events?.[eventId];
    return { key: `${map}:${eventId}`, title: event?.name || mapName, group: mapName, map, eventId };
  };
  const captureScene = (info, manual = false) => {
    if (!(SceneManager._scene instanceof Scene_Map) || (!manual && gallery.seen.has(info.key))) return;
    const bitmap = SceneManager.snap();
    const source = bitmap?._canvas;
    if (!source) return;
    const canvas = document.createElement('canvas');
    canvas.width = 480;
    canvas.height = Math.max(1, Math.round(480 * source.height / source.width));
    canvas.getContext('2d').drawImage(source, 0, 0, canvas.width, canvas.height);
    const entry = { ...info, image: canvas.toDataURL('image/jpeg', 0.72), date: Date.now(), manual };
    gallery.entries.push(entry);
    if (!manual) gallery.seen.add(info.key);
    if (gallery.entries.length > 240) gallery.entries.splice(0, gallery.entries.length - 240);
    saveGallery();
  };
  const installGallery = () => {
    const setupMap = Game_Map.prototype.setup;
    Game_Map.prototype.setup = function (mapId) {
      setupMap.call(this, mapId);
      gallery.pending = { eventId: 0, frame: Graphics.frameCount + 30 };
    };
    const setupEvent = Game_Interpreter.prototype.setup;
    Game_Interpreter.prototype.setup = function (list, eventId) {
      setupEvent.call(this, list, eventId);
      if (eventId > 0) gallery.pending = { eventId, frame: Graphics.frameCount + 30 };
    };
    const update = SceneManager.updateMain;
    SceneManager.updateMain = function () {
      update.call(this);
      if (gallery.pending && Graphics.frameCount >= gallery.pending.frame && this._scene instanceof Scene_Map) {
        const info = sceneInfo(gallery.pending.eventId);
        gallery.pending = null;
        captureScene(info);
      }
    };

    const button = document.createElement('button');
    button.textContent = 'シーンギャラリー';
    button.setAttribute('aria-label', 'シーンギャラリーを開く');
    button.style.cssText = 'position:fixed;z-index:99998;top:12px;left:12px;padding:8px 12px;background:#20202cdd;color:white;border:1px solid #aaa;border-radius:8px;font:14px sans-serif';
    const panel = document.createElement('div');
    panel.style.cssText = 'display:none;position:fixed;inset:0;z-index:99999;overflow:auto;background:#101018f2;color:white;font:16px sans-serif;padding:24px;box-sizing:border-box';
    for (const event of ['touchstart', 'touchend', 'mousedown', 'mouseup', 'click']) {
      button.addEventListener(event, e => e.stopPropagation());
      panel.addEventListener(event, e => e.stopPropagation());
    }
    const render = () => {
      panel.replaceChildren();
      const bar = document.createElement('div');
      bar.style.cssText = 'display:flex;gap:12px;align-items:center;margin-bottom:16px';
      const title = document.createElement('strong'); title.textContent = `シーンギャラリー (${gallery.entries.length})`;
      const record = document.createElement('button'); record.textContent = '今のシーンを記録';
      record.onclick = () => { captureScene(sceneInfo(), true); render(); };
      const close = document.createElement('button'); close.textContent = '戻る';
      close.onclick = () => { panel.style.display = 'none'; };
      bar.append(title, record, close); panel.append(bar);
      const grid = document.createElement('div');
      grid.style.cssText = 'display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:12px';
      for (const entry of [...gallery.entries].reverse()) {
        const card = document.createElement('button');
        card.style.cssText = 'background:#252535;color:white;border:1px solid #555;border-radius:8px;padding:8px;text-align:left';
        const image = document.createElement('img'); image.src = entry.image; image.style.cssText = 'width:100%;aspect-ratio:4/3;object-fit:contain';
        const label = document.createElement('div'); label.textContent = `${entry.group} · ${entry.title}`;
        card.append(image, label);
        card.onclick = () => {
          panel.replaceChildren();
          const back = document.createElement('button'); back.textContent = '一覧に戻る'; back.onclick = render;
          const full = document.createElement('img'); full.src = entry.image; full.style.cssText = 'display:block;max-width:100%;max-height:80vh;margin:12px auto';
          const caption = document.createElement('div'); caption.textContent = `${entry.group} · ${entry.title}`;
          const remove = document.createElement('button'); remove.textContent = 'この記録を削除';
          remove.onclick = () => { gallery.entries.splice(gallery.entries.indexOf(entry), 1); gallery.seen = new Set(gallery.entries.filter(e => !e.manual).map(e => e.key)); saveGallery(); render(); };
          panel.append(back, full, caption, remove);
        };
        grid.append(card);
      }
      panel.append(grid);
    };
    button.onclick = () => { render(); panel.style.display = 'block'; };
    document.body.append(button, panel);
  };

  // ---- ファイル名 ----
  let names = new Map(), exact = new Set();
  const loadNames = async () => {
    const list = await (await fetch('alicehub-files.json')).json();
    exact = new Set(list);
    names = new Map(list.map(path => [path.toLowerCase(), path]));
  };
  const resolve = url => {
    if (typeof url !== 'string' || /^[a-z][a-z0-9+.-]*:/i.test(url)) return url;
    const [, raw, rest] = /^([^?#]*)(.*)$/s.exec(url);
    let path;
    try { path = decodeURIComponent(raw).replace(/^\.\//, ''); } catch { return url; }
    // 元の動画は VP9 で、再生できない端末がある。同じ名前の mp4 (H.264) があればそちらを使う
    const mp4 = path.replace(/\.webm$/i, '.mp4').toLowerCase();
    const real = (mp4 !== path.toLowerCase() && names.get(mp4)) || (exact.has(path) ? null : names.get(path.toLowerCase()));
    return real ? real.split('/').map(encodeURIComponent).join('/') + rest : url;
  };
  const open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) { return open.call(this, method, resolve(url), ...rest); };
  for (const type of [HTMLMediaElement, HTMLImageElement]) {
    const src = Object.getOwnPropertyDescriptor(type.prototype, 'src');
    Object.defineProperty(type.prototype, 'src', { ...src, set(url) { src.set.call(this, resolve(url)); } });
  }

  // ---- エンジン ----
  const patchCore = () => {
    // 携帯の端末だと判定されると、遅い Canvas の描画と .m4a / .mp4 (入っていない) を使おうとする
    Utils.isMobileDevice = () => false;
    Utils.isMobileSafari = () => false;
    Utils.canReadGameFiles = () => true;
    WebAudio._shouldMuteOnHide = () => true;
    Graphics._defaultStretchMode = () => true;
    AudioManager.audioFileExt = () => '.ogg';
    AudioManager.shouldUseHtml5Audio = () => false;
    SceneManager.preferableRendererType = () => 'webgl';

    let oggFailed = params.has('forcewav');
    const load = WebAudio.prototype._load, decode = WebAudio.prototype._onXhrLoad;
    WebAudio.prototype._load = function (url) { this._alicehubUrl = url; return load.call(this, url); };
    WebAudio.prototype._onXhrLoad = function (xhr) {
      const context = WebAudio._context, url = this._alicehubUrl;
      // 元の処理は decodeAudioData を 1 度呼ぶだけ。失敗したら WAV をもらってやり直す
      const shim = {
        decodeAudioData: (array, done) => {
          const fallback = async () => {
            counts.wav++;
            const reply = await fetch(resolve(url) + '?wav');
            if (!reply.ok) throw new Error(`HTTP ${reply.status}`);
            return context.decodeAudioData(await reply.arrayBuffer());
          };
          // 1 度でも読めなければ、その端末は Ogg を読めないとみなす
          const first = oggFailed ? Promise.reject() : context.decodeAudioData(array);
          first.catch(() => { oggFailed = true; return fallback(); }).then(buffer => { counts.audio++; done(buffer); })
            .catch(error => { counts.audioFailed++; this._hasError = true; console.error(`audio: ${url}: ${error}`); });
        },
      };
      WebAudio._context = shim;
      try { decode.call(this, xhr); } finally { WebAudio._context = context; }
    };
  };

  const patchPlugins = () => {
    // Wataridori_AddFileSystem: 追加ファイルのフォルダを Node.js で探す。AliceHub では使わない
    if (Window_TitleCommand.prototype.checkAddCommandEnable) Window_TitleCommand.prototype.checkAddCommandEnable = () => false;
    if (StorageManager.addFile) StorageManager.addFile = () => false;
    DataManager.maxSavefiles = () => saveSlots;
  };

  // ---- 記録 (画面を見ずに確かめるため) ----
  const counts = { audio: 0, wav: 0, audioFailed: 0 };
  globalThis.alicehubStats = () => ({
    scene: globalThis.SceneManager?._scene?.constructor?.name ?? null,
    stopped: !!globalThis.SceneManager?._stopped,
    frames: globalThis.Graphics?.frameCount ?? 0,
    renderer: globalThis.Graphics?._renderer?.type ?? null,
    map: globalThis.$gameMap?.mapId?.() ?? 0,
    context: globalThis.WebAudio?._context?.state ?? null,
    saves: [...saved.keys()].filter(fileName).length,
    ...counts,
  });

  // ---- 起動 ----
  const pluginsLoaded = () => new Promise((ok, ng) => {
    const waiting = [];
    const loadScript = PluginManager.loadScript;
    PluginManager.loadScript = function (name) {
      const before = document.body.lastChild;
      loadScript.call(this, name);
      const script = document.body.lastChild;
      if (script === before) return;
      waiting.push(new Promise(done => {
        script.addEventListener('load', done);
        script.addEventListener('error', () => ng(new Error(`plugin: ${name}`)));
      }));
    };
    PluginManager.setup($plugins);
    Promise.all(waiting).then(ok);
  });

  (async () => {
    await Promise.all([loadNames(), loadSaves(saveSlots), loadGallery()]);
    patchCore();
    await pluginsLoaded();
    patchPlugins();
    if (document.readyState !== 'complete') await new Promise(done => addEventListener('load', done, { once: true }));
    installGallery();
    SceneManager.run(Scene_Boot);
  })().catch(error => {
    // セーブが読めないまま始めると上書きしてしまうので、ここで止める
    console.error(`boot: ${error?.stack || error}`);
    const text = document.createElement('p');
    text.style.cssText = 'color:#fff;font:18px sans-serif;padding:2em';
    text.textContent = `ゲームを始められませんでした: ${error?.message || error}`;
    document.body.append(text);
  });
})();
