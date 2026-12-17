/**
 * AliceHub Web Player — Mobile Touch & Responsive Input Helpers
 * Pure, testable controllers for:
 *  - 8-way thumb-sliding virtual D-pad with pointer capture
 *  - Multi-touch two-finger tap -> right-click gesture on game canvas
 *  - Mobile viewport / capability detection
 */

export const DPAD_KEYS = Object.freeze({
  up: Object.freeze({ code: 'ArrowUp', key: 'ArrowUp', keyCode: 38 }),
  down: Object.freeze({ code: 'ArrowDown', key: 'ArrowDown', keyCode: 40 }),
  left: Object.freeze({ code: 'ArrowLeft', key: 'ArrowLeft', keyCode: 37 }),
  right: Object.freeze({ code: 'ArrowRight', key: 'ArrowRight', keyCode: 39 }),
});

/**
 * Compute active cardinal/diagonal D-pad directions from an offset relative to the D-pad center.
 * Uses 8-way 45° sectors (22.5° cardinal half-angle -> diagonals activate cleanly between 22.5° and 67.5°).
 */
export function computeDpadDirections(dx, dy, radius, deadzoneRatio = 0.22) {
  const result = { up: false, down: false, left: false, right: false };
  const safeRadius = Number(radius) > 0 ? Number(radius) : 1;
  const dist = Math.hypot(dx, dy);
  if (dist < safeRadius * deadzoneRatio) {
    return result;
  }

  // Angle in degrees in [-180, 180], where 0 = right, 90 = down, -90 = up
  const deg = (Math.atan2(dy, dx) * 180) / Math.PI;
  if (deg >= -67.5 && deg <= 67.5) result.right = true;
  if (deg >= 112.5 || deg <= -112.5) result.left = true;
  if (deg >= 22.5 && deg <= 157.5) result.down = true;
  if (deg <= -22.5 && deg >= -157.5) result.up = true;
  return result;
}

/**
 * Detect mobile/touch layout capabilities cleanly (works in Node tests when passed mocks).
 */
export function detectMobileCapabilities(win = globalThis.window, nav = globalThis.navigator, doc = globalThis.document) {
  const width = Number(win?.innerWidth) || 0;
  const height = Number(win?.innerHeight) || 0;
  const coarsePointer = Boolean(win?.matchMedia?.('(pointer: coarse)')?.matches);
  const isTouch = Boolean(
    coarsePointer ||
      (win && 'ontouchstart' in win) ||
      (nav && Number(nav.maxTouchPoints) > 0),
  );
  const supportsDirectoryPicker = typeof win?.showDirectoryPicker === 'function';
  const rootEl = doc?.documentElement;
  const supportsFullscreen = Boolean(
    doc?.fullscreenEnabled ||
      doc?.webkitFullscreenEnabled ||
      typeof rootEl?.requestFullscreen === 'function' ||
      typeof rootEl?.webkitRequestFullscreen === 'function',
  );
  const isCompactLandscape = width > height && height > 0 && height <= 540;
  const isPortraitMobile = width > 0 && width <= 768 && height >= width;
  const isNarrowScreen = width > 0 && width <= 860;

  return {
    width,
    height,
    isTouch,
    coarsePointer,
    supportsDirectoryPicker,
    supportsFullscreen,
    isCompactLandscape,
    isPortraitMobile,
    isNarrowScreen,
  };
}

/**
 * Pure two-finger tap recognizer (e.g. 2-finger tap on canvas -> right-click menu).
 * Fires `onTwoFingerTap({ clientX, clientY })` when exactly 2 touch pointers land within
 * `maxDurationMs`, move less than `maxMovePx`, and both lift cleanly.
 */
export function createTwoFingerTapRecognizer({
  onTwoFingerTap,
  maxDurationMs = 340,
  maxMovePx = 22,
  now = () => Date.now(),
} = {}) {
  const active = new Map(); // pointerId -> { startX, startY, lastX, lastY }
  let gestureStart = 0;
  let sawTwoFingers = false;
  let invalidated = false;
  let midpoint = null;

  function reset() {
    active.clear();
    gestureStart = 0;
    sawTwoFingers = false;
    invalidated = false;
    midpoint = null;
  }

  function updateMidpoint() {
    if (active.size !== 2) return;
    const pts = Array.from(active.values());
    midpoint = {
      clientX: (pts[0].lastX + pts[1].lastX) * 0.5,
      clientY: (pts[0].lastY + pts[1].lastY) * 0.5,
    };
  }

  function onPointerDown(ev) {
    if (ev.pointerType !== 'touch') return;
    if (active.size === 0) {
      gestureStart = now();
      sawTwoFingers = false;
      invalidated = false;
      midpoint = null;
    }
    active.set(ev.pointerId, {
      startX: ev.clientX,
      startY: ev.clientY,
      lastX: ev.clientX,
      lastY: ev.clientY,
    });
    if (active.size === 2) {
      sawTwoFingers = true;
      updateMidpoint();
    } else if (active.size > 2) {
      invalidated = true;
    }
  }

  function onPointerMove(ev) {
    if (ev.pointerType !== 'touch') return;
    const entry = active.get(ev.pointerId);
    if (!entry) return;
    entry.lastX = ev.clientX;
    entry.lastY = ev.clientY;
    if (Math.hypot(entry.lastX - entry.startX, entry.lastY - entry.startY) > maxMovePx) {
      invalidated = true;
    } else if (active.size === 2) {
      updateMidpoint();
    }
  }

  function onPointerUp(ev) {
    if (ev.pointerType !== 'touch') return;
    if (!active.has(ev.pointerId)) return;
    if (active.size === 2) updateMidpoint();
    active.delete(ev.pointerId);
    if (active.size === 0) {
      const elapsed = now() - gestureStart;
      const shouldFire = sawTwoFingers && !invalidated && elapsed <= maxDurationMs && midpoint != null;
      const firePoint = midpoint;
      reset();
      if (shouldFire) {
        onTwoFingerTap?.(firePoint);
      }
    }
  }

  function onPointerCancel(ev) {
    if (ev.pointerType !== 'touch') return;
    active.delete(ev.pointerId);
    invalidated = true;
    if (active.size === 0) {
      reset();
    }
  }

  return {
    onPointerDown,
    onPointerMove,
    onPointerUp,
    onPointerCancel,
    reset,
    attach(target) {
      if (!target) return () => {};
      target.addEventListener('pointerdown', onPointerDown);
      target.addEventListener('pointermove', onPointerMove);
      target.addEventListener('pointerup', onPointerUp);
      target.addEventListener('pointercancel', onPointerCancel);
      return () => {
        target.removeEventListener('pointerdown', onPointerDown);
        target.removeEventListener('pointermove', onPointerMove);
        target.removeEventListener('pointerup', onPointerUp);
        target.removeEventListener('pointercancel', onPointerCancel);
        reset();
      };
    },
  };
}

/**
 * Attach a pointer-captured, thumb-sliding 8-way virtual D-pad controller.
 */
export function attachDpadController({ dpadEl, buttons, onDirectionChange, onInteract }) {
  if (!dpadEl) return { releaseAll() {} };

  const held = { up: false, down: false, left: false, right: false };
  let activePointerId = null;

  function applyDirections(next) {
    for (const dir of ['up', 'down', 'left', 'right']) {
      const want = Boolean(next[dir]);
      if (want !== held[dir]) {
        held[dir] = want;
        buttons?.[dir]?.classList.toggle('is-pressed', want);
        const spec = DPAD_KEYS[dir];
        onDirectionChange?.(dir, spec, want);
      }
    }
  }

  function releaseAll() {
    activePointerId = null;
    applyDirections({ up: false, down: false, left: false, right: false });
  }

  function updateFromPointer(e, directButtonDir = null) {
    if (directButtonDir) {
      const next = { up: false, down: false, left: false, right: false };
      next[directButtonDir] = true;
      applyDirections(next);
      return;
    }
    const rect = dpadEl.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const cx = rect.left + rect.width * 0.5;
    const cy = rect.top + rect.height * 0.5;
    const radius = Math.min(rect.width, rect.height) * 0.5;
    applyDirections(computeDpadDirections(e.clientX - cx, e.clientY - cy, radius));
  }

  function resolveDirectDir(target) {
    if (!target || !buttons) return null;
    for (const dir of ['up', 'down', 'left', 'right']) {
      if (buttons[dir] && (target === buttons[dir] || buttons[dir].contains?.(target))) {
        return dir;
      }
    }
    return null;
  }

  dpadEl.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    onInteract?.();
    if (activePointerId !== null && activePointerId !== e.pointerId) return;
    activePointerId = e.pointerId;
    try {
      dpadEl.setPointerCapture?.(e.pointerId);
    } catch {
      // Ignore synthetic events without active pointer id
    }
    const directDir = resolveDirectDir(e.target);
    updateFromPointer(e, directDir);
  });

  dpadEl.addEventListener('pointermove', (e) => {
    if (activePointerId !== e.pointerId) return;
    e.preventDefault();
    updateFromPointer(e, null);
  });

  const endPointer = (e) => {
    if (activePointerId !== e.pointerId) return;
    e.preventDefault();
    try {
      if (dpadEl.hasPointerCapture?.(e.pointerId)) {
        dpadEl.releasePointerCapture?.(e.pointerId);
      }
    } catch {
      // ignore
    }
    releaseAll();
  };

  dpadEl.addEventListener('pointerup', endPointer);
  dpadEl.addEventListener('pointercancel', endPointer);
  dpadEl.addEventListener('lostpointercapture', () => {
    if (activePointerId !== null) releaseAll();
  });

  return { releaseAll };
}
