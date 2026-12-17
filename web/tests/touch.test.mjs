import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import {
  computeDpadDirections,
  createTwoFingerTapRecognizer,
  detectMobileCapabilities,
} from '../js/touch.js';

describe('touch.js — 8-way virtual D-pad math', () => {
  it('stays neutral inside deadzone and maps all 8 cardinal + diagonal directions', () => {
    assert.deepEqual(computeDpadDirections(0, 0, 60), {
      up: false,
      down: false,
      left: false,
      right: false,
    });
    assert.deepEqual(computeDpadDirections(5, -5, 60), {
      up: false,
      down: false,
      left: false,
      right: false,
    });

    // Cardinals
    assert.deepEqual(computeDpadDirections(0, -45, 60), { up: true, down: false, left: false, right: false });
    assert.deepEqual(computeDpadDirections(0, 45, 60), { up: false, down: true, left: false, right: false });
    assert.deepEqual(computeDpadDirections(-45, 0, 60), { up: false, down: false, left: true, right: false });
    assert.deepEqual(computeDpadDirections(45, 0, 60), { up: false, down: false, left: false, right: true });

    // Diagonals
    assert.deepEqual(computeDpadDirections(40, -40, 60), { up: true, down: false, left: false, right: true });
    assert.deepEqual(computeDpadDirections(-40, -40, 60), { up: true, down: false, left: true, right: false });
    assert.deepEqual(computeDpadDirections(40, 40, 60), { up: false, down: true, left: false, right: true });
    assert.deepEqual(computeDpadDirections(-40, 40, 60), { up: false, down: true, left: true, right: false });
  });
});

describe('touch.js — two-finger tap right-click gesture', () => {
  it('fires once with midpoint when two touch pointers tap cleanly', () => {
    let nowMs = 1000;
    const taps = [];
    const rec = createTwoFingerTapRecognizer({
      onTwoFingerTap: (pt) => taps.push(pt),
      now: () => nowMs,
    });

    rec.onPointerDown({ pointerType: 'touch', pointerId: 1, clientX: 100, clientY: 200 });
    nowMs += 40;
    rec.onPointerDown({ pointerType: 'touch', pointerId: 2, clientX: 200, clientY: 260 });
    nowMs += 80;
    rec.onPointerUp({ pointerType: 'touch', pointerId: 1, clientX: 102, clientY: 202 });
    nowMs += 30;
    rec.onPointerUp({ pointerType: 'touch', pointerId: 2, clientX: 198, clientY: 258 });

    assert.equal(taps.length, 1);
    assert.deepEqual(taps[0], { clientX: 150, clientY: 230 });
  });

  it('ignores single-finger taps, slow holds, drags, 3-finger touches, and mouse events', () => {
    let nowMs = 5000;
    const taps = [];
    const rec = createTwoFingerTapRecognizer({
      onTwoFingerTap: (pt) => taps.push(pt),
      maxDurationMs: 300,
      maxMovePx: 20,
      now: () => nowMs,
    });

    // Single finger tap
    rec.onPointerDown({ pointerType: 'touch', pointerId: 1, clientX: 100, clientY: 100 });
    rec.onPointerUp({ pointerType: 'touch', pointerId: 1, clientX: 100, clientY: 100 });

    // Drag beyond movement threshold
    rec.onPointerDown({ pointerType: 'touch', pointerId: 1, clientX: 100, clientY: 100 });
    rec.onPointerDown({ pointerType: 'touch', pointerId: 2, clientX: 200, clientY: 100 });
    rec.onPointerMove({ pointerType: 'touch', pointerId: 2, clientX: 245, clientY: 100 });
    rec.onPointerUp({ pointerType: 'touch', pointerId: 1, clientX: 100, clientY: 100 });
    rec.onPointerUp({ pointerType: 'touch', pointerId: 2, clientX: 245, clientY: 100 });

    // Slow hold beyond maxDurationMs
    rec.onPointerDown({ pointerType: 'touch', pointerId: 3, clientX: 50, clientY: 50 });
    rec.onPointerDown({ pointerType: 'touch', pointerId: 4, clientX: 90, clientY: 50 });
    nowMs += 450;
    rec.onPointerUp({ pointerType: 'touch', pointerId: 3, clientX: 50, clientY: 50 });
    rec.onPointerUp({ pointerType: 'touch', pointerId: 4, clientX: 90, clientY: 50 });

    // Three fingers
    rec.onPointerDown({ pointerType: 'touch', pointerId: 5, clientX: 10, clientY: 10 });
    rec.onPointerDown({ pointerType: 'touch', pointerId: 6, clientX: 20, clientY: 10 });
    rec.onPointerDown({ pointerType: 'touch', pointerId: 7, clientX: 30, clientY: 10 });
    rec.onPointerUp({ pointerType: 'touch', pointerId: 5, clientX: 10, clientY: 10 });
    rec.onPointerUp({ pointerType: 'touch', pointerId: 6, clientX: 20, clientY: 10 });
    rec.onPointerUp({ pointerType: 'touch', pointerId: 7, clientX: 30, clientY: 10 });

    // Non-touch mouse pointers
    rec.onPointerDown({ pointerType: 'mouse', pointerId: 1, clientX: 10, clientY: 10 });
    rec.onPointerDown({ pointerType: 'mouse', pointerId: 2, clientX: 20, clientY: 20 });
    rec.onPointerUp({ pointerType: 'mouse', pointerId: 1, clientX: 10, clientY: 10 });
    rec.onPointerUp({ pointerType: 'mouse', pointerId: 2, clientX: 20, clientY: 20 });

    assert.equal(taps.length, 0);
  });
});

describe('touch.js — mobile viewport & capability detection', () => {
  it('classifies portrait phone, landscape phone, and desktop accurately', () => {
    const iphonePortrait = detectMobileCapabilities(
      { innerWidth: 390, innerHeight: 844, matchMedia: () => ({ matches: true }) },
      { maxTouchPoints: 5 },
      { documentElement: {} },
    );
    assert.equal(iphonePortrait.isTouch, true);
    assert.equal(iphonePortrait.isPortraitMobile, true);
    assert.equal(iphonePortrait.isCompactLandscape, false);
    assert.equal(iphonePortrait.supportsDirectoryPicker, false);
    assert.equal(iphonePortrait.supportsFullscreen, false);

    const iphoneLandscape = detectMobileCapabilities(
      { innerWidth: 932, innerHeight: 430, matchMedia: () => ({ matches: true }) },
      { maxTouchPoints: 5 },
      { fullscreenEnabled: true, documentElement: { requestFullscreen() {} } },
    );
    assert.equal(iphoneLandscape.isTouch, true);
    assert.equal(iphoneLandscape.isPortraitMobile, false);
    assert.equal(iphoneLandscape.isCompactLandscape, true);
    assert.equal(iphoneLandscape.supportsFullscreen, true);

    const desktop = detectMobileCapabilities(
      { innerWidth: 1440, innerHeight: 900, showDirectoryPicker() {}, matchMedia: () => ({ matches: false }) },
      { maxTouchPoints: 0 },
      { fullscreenEnabled: true, documentElement: { requestFullscreen() {} } },
    );
    assert.equal(desktop.isTouch, false);
    assert.equal(desktop.isPortraitMobile, false);
    assert.equal(desktop.isCompactLandscape, false);
    assert.equal(desktop.supportsDirectoryPicker, true);
  });
});
