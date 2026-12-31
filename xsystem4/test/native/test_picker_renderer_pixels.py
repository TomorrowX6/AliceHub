#!/usr/bin/env python3
"""The Hub draws with the CPU. Its fast loops have to give the pixels of the plain formula.

On PS Vita a frame of the library took about 0.1 s. Shadows under opaque cards, a square root
per corner pixel and the glow behind the page were most of it.
"""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]

HARNESS = r"""
#include <SDL.h>
#include "picker_renderer.h"
#include <assert.h>
#include <stdio.h>

bool hub_asset_path(char out[HUB_PATH_SIZE], const char *rel) { (void)out; (void)rel; return false; }
uint16_t *picker_art_load(const char *p, int w, int h) { (void)p; (void)w; (void)h; return NULL; }

enum { N = PICKER_WIDTH * PICKER_HEIGHT };
static u16 got[N], want[N];
static unsigned seed = 7;
static int pick(int lo, int hi) { seed = seed * 1103515245u + 12345u; return lo + (int)((seed >> 12) % (unsigned)(hi - lo + 1)); }

typedef struct { int x, y, w, h, r; } Box;
static Box box(int x, int y, int w, int h, int radius)
{
    Box b = { picker_sx(x), picker_sy(y), picker_sx(x + w) - picker_sx(x), picker_sy(y + h) - picker_sy(y),
              radius > 0 ? picker_sdim_x(radius) : 0 };
    if (b.w < 1) b.w = 1;
    if (b.h < 1) b.h = 1;
    int max_r = (b.w < b.h ? b.w : b.h) / 2;
    if (b.r > max_r) b.r = max_r;
    return b;
}
static void put(int x, int y, u16 color, unsigned coverage, unsigned alpha)
{
    if (x < 0 || y < 0 || x >= PICKER_WIDTH || y >= PICKER_HEIGHT || !coverage)
        return;
    u16 *p = &want[y * PICKER_WIDTH + x];
    unsigned a = coverage >= 255u ? alpha : (coverage * alpha + 127u) / 255u;
    *p = a >= 255u ? color : picker_blend_rgb565(*p, color, a);
}
static void plain_panel(Box b, unsigned top, unsigned bottom, bool gradient, unsigned alpha)
{
    for (int y = 0; y < b.h; y++) {
        unsigned rgb = gradient ? picker_mix(top, bottom, (unsigned)(y * 255 / (b.h > 1 ? b.h - 1 : 1))) : top;
        for (int x = 0; x < b.w; x++)
            put(b.x + x, b.y + y, gradient ? picker_rgb_dither(rgb, b.x + x, b.y + y) : picker_rgb(rgb),
                picker_corner_alpha(x, y, b.w, b.h, b.r), alpha);
    }
}
static void plain_stroke(Box b, int t, unsigned color, unsigned alpha)
{
    int iw = b.w - 2 * t, ih = b.h - 2 * t;
    for (int y = 0; y < b.h; y++)
        for (int x = 0; x < b.w; x++) {
            unsigned in = iw > 0 && ih > 0 && x >= t && x < b.w - t && y >= t && y < b.h - t
                ? picker_corner_alpha(x - t, y - t, iw, ih, b.r > t ? b.r - t : 0) : 0;
            unsigned out = picker_corner_alpha(x, y, b.w, b.h, b.r);
            if (out > in)
                put(b.x + x, b.y + y, picker_rgb(color), out - in, alpha);
        }
}
static void same(const char *what, int i)
{
    for (int k = 0; k < N; k++)
        if (got[k] != want[k]) {
            printf("%s %d: pixel %d,%d is %04x, not %04x\n", what, i, k % PICKER_WIDTH, k / PICKER_WIDTH, got[k], want[k]);
            exit(1);
        }
}

int main(void)
{
    static Picker picker;
    picker.pixels = got;
    picker.stride = PICKER_WIDTH;
    for (int i = 0; i < N; i++) got[i] = want[i] = (u16)pick(0, 65535);
    for (int i = 0; i < 150; i++) {
        int x = pick(-60, PICKER_DESIGN_WIDTH), y = pick(-60, PICKER_DESIGN_HEIGHT);
        int w = pick(1, i % 3 ? 90 : 700), h = pick(1, i % 4 ? 80 : 400), r = pick(0, i % 5 ? 30 : 90);
        unsigned alpha = i % 3 == 0 ? 255u : (unsigned)pick(1, 255), a = (unsigned)pick(0, 0xffffff), b = (unsigned)pick(0, 0xffffff);
        picker_panel_alpha(&picker, x, y, w, h, r, a, alpha);
        plain_panel(box(x, y, w, h, r), a, a, false, alpha);
        same("panel", i);
        picker_gradient_panel(&picker, x + 9, y - 7, w, h, r, a, b, alpha);
        plain_panel(box(x + 9, y - 7, w, h, r), a, b, true, alpha);
        same("gradient", i);
        int t = pick(1, 4);
        picker_stroke_aa(&picker, x - 5, y + 3, w, h, r, t, b, alpha);
        plain_stroke(box(x - 5, y + 3, w, h, r), picker_sdim_x(t), b, alpha);
        same("stroke", i);

        /* A shadow may leave out only what the opaque panel on top of it hides. */
        int spread = pick(1, 16), down = pick(0, 14);
        picker_card_shadow(&picker, x, y, w, h, r, spread, down, 160u);
        picker_gradient_panel(&picker, x, y, w, h, r, a, b, 255u);
        picker.pixels = want;
        picker_shadow(&picker, x, y, w, h, r, spread, down, 160u);
        picker_gradient_panel(&picker, x, y, w, h, r, a, b, 255u);
        picker.pixels = got;
        same("shadow", i);
    }

    /* The glow, with the formula for each pixel */
    PickerAmbientBg bg;
    assert(picker_ambient_bg_init(&bg, PICKER_WIDTH, PICKER_HEIGHT));
    for (int i = 0; i < 4; i++) {
        unsigned accent = (unsigned)pick(1, 0xffffff);
        picker_ambient_bg_render(&bg, got, accent, true);
        memcpy(want, bg.bg_base, sizeof(want));
        for (int y = bg.ly0; y < bg.ly1; y++)
            for (int x = bg.lx0; x < bg.lx1; x++) {
                unsigned a = bg.left_alpha[(y - bg.ly0) * (bg.lx1 - bg.lx0) + x - bg.lx0];
                unsigned base = picker_mix(BG_TOP, BG_BOTTOM, (unsigned)(y * 255 / (PICKER_HEIGHT - 1))), c = 0;
                assert(a <= PICKER_LEFT_GLOW_MAX);
                if (!a) continue;
                for (int shift = 0; shift < 24; shift += 8)
                    c |= ((((base >> shift) & 255u) * (255u - a) + ((accent >> shift) & 255u) * a) >> 8) << shift;
                want[y * PICKER_WIDTH + x] = picker_rgb_dither(c, x, y);
            }
        same("glow", i);
    }
    picker_ambient_bg_free(&bg);
    return 0;
}
"""


class PickerRendererPixelTests(unittest.TestCase):
    def test_fast_loops_give_the_pixels_of_the_plain_formula(self):
        packages = ["sdl2", "freetype2", "libpng", "zlib"]
        flags = subprocess.run(["pkg-config", "--cflags", *packages], capture_output=True, text=True)
        libs = subprocess.run(["pkg-config", "--libs", *packages], capture_output=True, text=True)
        if flags.returncode or libs.returncode:
            self.skipTest("SDL2 and FreeType are needed")
        for platform in ([], ["-DALICEHUB_VITA"]):  # 1280x720, and 960x544 with scaled coordinates
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as tmp:
                exe = Path(tmp) / "pixels"
                subprocess.run(["cc", "-std=gnu11", "-O1", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function",
                                "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined",
                                "-DALICEHUB_LINUX", *platform, "-I", str(ROOT / "cmake/switch"),
                                "-I", str(ROOT / "cmake/switch/hub"), *flags.stdout.split(),
                                "-x", "c", "-", "-o", str(exe), *libs.stdout.split()],
                               input=HARNESS, text=True, check=True)
                result = subprocess.run([str(exe)], capture_output=True, text=True, env={"ASAN_OPTIONS": "detect_leaks=0"})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
