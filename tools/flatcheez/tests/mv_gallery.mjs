import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const files = new Map([['file100.rpgsave', Buffer.from('existing').toString('base64')]]);
const elements = [];
class Element {
  constructor(tag) { this.tag = tag; this.style = {}; this.children = []; this._canvas = null; }
  addEventListener() {}
  setAttribute() {}
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  getContext() { return { drawImage() {} }; }
  toDataURL() { return 'data:image/jpeg;base64,AAAA'; }
}
class Media { set src(value) { this._src = value; } get src() { return this._src; } }
class MapScene {}
class GameMap {
  setup(id) { this.id = id; }
  mapId() { return this.id; }
}
class Interpreter { setup() {} }
class WebAudio { _load() {} _onXhrLoad() {} }
WebAudio._context = {};

const context = {
  console, URLSearchParams, TextEncoder, atob, btoa, escape, unescape,
  location: { search: '?slots=100' },
  alpsSaveBridge: {
    load: async name => files.get(name) ?? null,
    save: async (name, data) => { files.set(name, data); },
  },
  document: {
    readyState: 'complete',
    body: { append: (...items) => elements.push(...items), lastChild: null },
    createElement: tag => new Element(tag),
  },
  XMLHttpRequest: class { open() {} }, HTMLMediaElement: Media, HTMLImageElement: Media,
  Utils: {}, WebAudio, Graphics: { frameCount: 0 }, AudioManager: {},
  SceneManager: {
    _scene: new MapScene(),
    updateMain() { context.Graphics.frameCount++; },
    snap() { return { _canvas: { width: 800, height: 600 } }; },
    run() { context.started = true; },
  },
  Scene_Map: MapScene, Scene_Boot: class {}, Game_Map: GameMap, Game_Interpreter: Interpreter,
  PluginManager: { loadScript() {}, setup() {} }, $plugins: [],
  Window_TitleCommand: class {}, StorageManager: {}, DataManager: { maxSavefiles: () => 20 },
  fetch: async () => ({ json: async () => [] }),
  $dataMap: { displayName: '第1章', events: { 7: { name: '出会い' } } },
};
context.window = context;
context.$gameMap = new GameMap();
vm.runInNewContext(fs.readFileSync(new URL('../runtime/alicehub-mv.js', import.meta.url), 'utf8'), context);
for (let i = 0; i < 20 && !context.started; i++) await new Promise(resolve => setImmediate(resolve));
assert.equal(context.started, true);
assert.equal(context.DataManager.maxSavefiles(), 100);
assert.equal(elements[0].textContent, 'シーンギャラリー');

context.$gameMap.setup(3);
for (let i = 0; i < 35; i++) context.SceneManager.updateMain();
new context.Game_Interpreter().setup([], 7);
for (let i = 0; i < 35; i++) context.SceneManager.updateMain();
await context.alicehubFlush();
const entries = JSON.parse(decodeURIComponent(escape(atob(files.get('alicehub-gallery.json')))));
assert.deepEqual(entries.map(entry => entry.title), ['第1章', '出会い']);
assert.ok(entries.every(entry => entry.image.startsWith('data:image/jpeg')));
assert.equal(files.get('file100.rpgsave'), Buffer.from('existing').toString('base64'));
elements[0].onclick();
const panel = elements[1];
assert.equal(panel.style.display, 'block');
assert.equal(panel.children[1].children.length, 2);
panel.children[1].children[0].onclick();
assert.equal(panel.children[1].tag, 'img');
assert.ok(panel.children[1].src.startsWith('data:image/jpeg'));
panel.children[3].onclick();
await context.alicehubFlush();
assert.equal(JSON.parse(decodeURIComponent(escape(atob(files.get('alicehub-gallery.json'))))).length, 1);
console.log('MV gallery and 100 save slots: OK');
