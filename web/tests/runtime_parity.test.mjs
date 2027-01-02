import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';
import { ENGINES } from '../js/detect.js';
import { SYS4_FULL_CATALOG } from '../js/modifier_catalog.js';
import { computeStickAxes, transformDpadDelta } from '../js/touch.js';

// Run the production handlers without starting a game or mounting IndexedDB.
const runtime = readFileSync(new URL('../js/runtime.js', import.meta.url), 'utf8');
const app = readFileSync(new URL('../js/app.js', import.meta.url), 'utf8');
function between(source, start, end) {
  const from = source.indexOf(start);
  const to = source.indexOf(end, from);
  assert.ok(from >= 0 && to > from);
  return source.slice(from, to);
}

function controls(engine, wasmModule, extras = {}) {
  const scope = { ENGINES, game: { engine, saveKey: 'game' }, wasmModule, stopped: false, ...extras };
  runInNewContext([
    between(runtime, 'function writeStringToWasm(', 'function readBorrowedWasmString('),
    between(runtime, 'function setUiScale(', 'function getFontAdjustments('),
    between(runtime, 'function setModifierLocks(', 'function readLocalSaveSummary('),
  ].join('\n'), scope);
  return scope;
}

test('font defaults and per-font changes reach the engine as numeric values', () => {
  const values = [];
  const rt = controls('xsystem4', {
    _alicehub_xsystem4_set_letter_spacing: n => values.push(n),
    _alicehub_xsystem4_set_line_spacing: n => values.push(n),
    _alicehub_xsystem4_set_overflow_guard: n => values.push(n),
  });
  const state = { activeRuntime: rt, prefs: { uiScale: {} }, activeFontAdj: {} };
  const scope = { state };
  runInNewContext(between(app, 'function applyUiScalePrefsToRuntime(', 'const HUD_MENU_META'), scope);
  scope.applyUiScalePrefsToRuntime();
  state.activeFontAdj = { letterSpacingPct: 119, lineSpacingPct: 138, overflowGuard: false };
  scope.applyUiScalePrefsToRuntime();
  assert.deepEqual(values, [100, 100, 1, 119, 138, 0]);
});

test('Rance 10 editor selects full paths and retains the selected nested save', () => {
  const paths = [];
  const rt = controls('xsystem4', {}, {
    engine: 'xsystem4',
    FS: {
      readdir: dir => dir === '/save/game' ? ['a.asd', 'sub'] : ['b.asd'],
      stat: path => ({ mode: path.endsWith('/sub') ? 'dir' : 'file' }),
      isDir: mode => mode === 'dir',
    },
    readLocalSaveSummary: path => { paths.push(path); },
  });
  const options = [];
  const els = {
    modSaveFileSelect: { appendChild: opt => options.push(opt.value) },
    modSaveToolsSection: {}, modSaveFields: {}, btnModSaveWrite: {}, btnModSaveExportPc: {},
  };
  const scope = { state: {}, els, document: { createElement: () => ({}) }, formatBytes: String };
  runInNewContext(between(app, 'function renderModifierSaveTools(', 'function stopAiTranslationPoller('), scope);
  scope.renderModifierSaveTools(rt, 'rance10');
  assert.deepEqual(options, ['/save/game/a.asd', '/save/game/sub/b.asd']);
  assert.equal(els.btnModSaveWrite.hidden, false);
  assert.equal(els.btnModSaveExportPc.disabled, false);
  scope.state.modSaveSelectedFile = options[1];
  scope.renderModifierSaveTools(rt, 'rance10');
  assert.deepEqual(paths, options.slice(0, 2));
});

for (const [engine, prefix] of [
  ['xsystem4', '_alicehub_xsystem4_wasm'],
  ['xsystem35', '_xsystem35'],
  ['system3', '_alicehub_s3'],
]) {
  test(engine + ' consumes each capture once and injects the exact dialogue key', async () => {
    const cursors = [], injected = [], translated = [], freed = [];
    const frames = ['5\nL\t 一 \x1eF\t二\n三\x1eL\t四\x1eL\t五\x1eP\t六', '5\nL\told', '6\nL\t七'];
    const rt = controls(engine, {
      [prefix + '_poll_captured_text'](seq) {
        cursors.push(seq);
        return frames.shift() || 0;
      },
      [prefix + '_submit_ai_translation'](src, dst) { injected.push([src, dst]); },
      UTF8ToString: ptr => ptr,
      stringToNewUTF8: text => text,
      _free: ptr => freed.push(ptr),
    });
    const state = {
      activeRuntime: rt, aiSettings: { enabled: true, mode: 'both' }, aiPollTimer: null,
      aiTranslator: { async translate(src) { translated.push(src); return '+' + src; } },
    };
    const els = { aiSubtitleBar: {} };
    const scope = { state, els, setInterval: fn => fn, clearInterval() {} };
    runInNewContext(between(app, 'function stopAiTranslationPoller(', 'function renderAiTab('), scope);
    scope.syncAiTranslationRuntime();
    state.aiPollTimer();
    await Promise.resolve();
    assert.deepEqual(translated, [' 一 ', '二\n三', '四', '五']);
    state.aiPollTimer();
    await Promise.resolve();
    assert.equal(els.aiSubtitleBar.textContent, '+五');
    state.aiPollTimer();
    await Promise.resolve();
    assert.deepEqual(translated, [' 一 ', '二\n三', '四', '五', '六', '七']);
    assert.deepEqual(injected, translated.map(src => [src, '+' + src]));
    assert.deepEqual(cursors.slice(0, 3), [0n, 5n, 5n]);
    assert.equal(cursors.at(-1), 6n);
    assert.equal(freed.length, 3 + 2 * injected.length);
  });
}

test('applyModifierAction serializes catalog object payloads to JSON instead of [object Object]', () => {
  const received = [];
  const freed = [];
  const rt = controls('xsystem4', {
    _alicehub_xsystem4_modifier_apply_action(ptr) {
      received.push(ptr);
    },
    stringToNewUTF8: (text) => text,
    _free: (ptr) => freed.push(ptr),
  });

  // Verify real object payloads from SYS4_FULL_CATALOG (e.g. Rance 10 & Dohna Dohna)
  const r10Action = SYS4_FULL_CATALOG.rance10.actions[0];
  assert.equal(typeof r10Action.payload, 'object');
  assert.equal(rt.applyModifierAction(r10Action.payload), true);
  assert.equal(received[0], JSON.stringify(r10Action.payload));
  assert.notEqual(received[0], '[object Object]');

  // String payloads pass through unchanged
  assert.equal(rt.applyModifierAction('{"srUnlockGallery":true}'), true);
  assert.equal(received[1], '{"srUnlockGallery":true}');
  assert.equal(freed.length, 2);
});

test('writeLocalSaveMod and exportPcSaveFile free first pointer when second WASM allocation fails', async () => {
  for (const kind of ['writeLocalSaveMod', 'exportPcSaveFile']) {
    let allocCount = 0;
    const freed = [];
    const rt = {
      ENGINES,
      game: { engine: 'xsystem4', saveKey: 'game' },
      wasmModule: {
        _alicehub_xsystem4_write_local_save_mod: () => 1,
        _alicehub_xsystem4_export_pc_save_file: () => 1,
        stringToNewUTF8() {
          allocCount += 1;
          return allocCount === 1 ? 0x1234 : 0; // second allocation fails
        },
        _free: (ptr) => freed.push(ptr),
      },
      stopped: false,
      FS: { unlink() {}, readFile: () => new Uint8Array([1]) },
      syncSaves: async () => {},
    };
    runInNewContext([
      between(runtime, 'function writeStringToWasm(', 'function readBorrowedWasmString('),
      between(runtime, 'async function writeLocalSaveMod(', 'function isMoviePlaying('),
    ].join('\n'), rt);

    if (kind === 'writeLocalSaveMod') {
      assert.equal(await rt.writeLocalSaveMod('/save/a.asd', { gold: 99 }), false);
    } else {
      assert.equal(rt.exportPcSaveFile('/save/a.asd'), null);
    }
    assert.deepEqual(freed, [0x1234], `${kind} must free first pointer on second allocation failure`);
  }
});

test('handleWebDavSyncSlot rejects upfront with SAVE_BUSY when syncing the running game slot', async () => {
  const errors = [];
  let syncCalls = 0;
  const scope = {
    state: {
      activeGame: { saveKey: 'xsystem4/rance10' },
      activeRuntime: { syncSaves: async () => {} },
      webDavSettings: null,
    },
    els: {},
    readWebDavFormSettings: () => ({ enabled: true, url: 'https://dav.example.com/dav', remotePath: '/Saves', username: '', password: '' }),
    saveWebDavSettings: (s) => s,
    showSaveError: (err) => errors.push(err),
    showToast: () => {},
    t: (k) => k,
    readSaveSlotFiles: async () => { syncCalls += 1; return []; },
    syncSaveFilesWithWebDav: async () => { syncCalls += 1; return { pushed: 0, pulled: 0, skipped: 0, conflicts: 0 }; },
    writeSaveSlotFile: async () => {},
    refreshSaves: async () => {},
  };
  runInNewContext(between(app, 'async function handleWebDavSyncSlot(', '/* ====='), scope);
  await scope.handleWebDavSyncSlot({ saveKey: 'xsystem4/rance10', gameId: 'rance10' });
  assert.equal(syncCalls, 0, 'must not start WebDAV sync while running game holds save lock');
  assert.equal(errors.length, 1);
  assert.equal(errors[0].code, 'SAVE_BUSY');
});

test('bindStickControl applies transformDpadDelta in 90-degree rotated virtual landscape', () => {
  const sent = [];
  const listeners = new Map();
  const knob = { style: { transform: '' } };
  const el = {
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 100 }),
    addEventListener: (type, fn) => listeners.set(type, fn),
    setPointerCapture: () => {},
  };
  const scope = {
    state: {
      rotatedLandscape: true,
      activeRuntime: {
        unlockAudio() {},
        sendKey(code, _key, _keyCode, active) { sent.push([code, active]); },
      },
    },
    KEY_SPEC_MAP: {
      ArrowUp: { code: 'ArrowUp', key: 'ArrowUp', keyCode: 38 },
      ArrowDown: { code: 'ArrowDown', key: 'ArrowDown', keyCode: 40 },
      ArrowLeft: { code: 'ArrowLeft', key: 'ArrowLeft', keyCode: 37 },
      ArrowRight: { code: 'ArrowRight', key: 'ArrowRight', keyCode: 39 },
    },
    computeStickAxes,
    transformDpadDelta,
  };
  runInNewContext(between(app, 'function bindStickControl(', 'function renderVpadLayout('), scope);
  const ctrl = scope.bindStickControl(el, knob, ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight']);
  // In 90° CW virtual landscape, dragging physically right (+X: clientX=90, clientY=50) maps to visual Up (dy=-40)
  listeners.get('pointerdown')({ pointerId: 1, clientX: 90, clientY: 50, preventDefault() {} });
  assert.deepEqual(sent, [['ArrowUp', true]]);
  ctrl.release();
});
