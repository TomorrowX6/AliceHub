import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIBSYS4 = ROOT / "subprojects" / "libsys4"


def _compiler():
    for cc in ("cc", "clang", "gcc"):
        if shutil.which(cc):
            return cc
    raise RuntimeError("No C compiler found")


def _make_alk(frames):
    """Build a valid ALK0 archive from a list of byte payloads."""
    nr = len(frames)
    header_size = 8 + nr * 8
    out = bytearray()
    out += b"ALK0"
    out += struct.pack("<I", nr)
    off = header_size
    for frame in frames:
        out += struct.pack("<II", off, len(frame))
        off += len(frame)
    for frame in frames:
        out += frame
    return bytes(out)


def _make_tiny_bmp(r, g, b):
    """Build a tiny 2x2 uncompressed 24-bit BMP payload (zero external encoder deps)."""
    w, h = 2, 2
    row_stride = ((w * 3 + 3) // 4) * 4
    pixel_size = row_stride * h
    file_size = 54 + pixel_size
    hdr = struct.pack(
        "<2sIHHI IIIHHIIIIII",
        b"BM", file_size, 0, 0, 54,
        40, w, h, 1, 24, 0, pixel_size, 2835, 2835, 0, 0,
    )
    row = bytes([b, g, r] * w) + b"\x00" * (row_stride - w * 3)
    return hdr + row * h


class TestDaibanchouPlayDemoRegressions(unittest.TestCase):
    def test_playdemo_streaming_sync_skip_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            game_dir = tmp_path / "game"
            game_dir.mkdir()

            # Real ALK0 archive with 6 frames under Traditional Chinese filename 大番長OP.alk
            frames = [
                _make_tiny_bmp(255, 0, 0),
                _make_tiny_bmp(0, 255, 0),
                _make_tiny_bmp(0, 0, 255),
                _make_tiny_bmp(255, 255, 0),
                _make_tiny_bmp(255, 0, 255),
                _make_tiny_bmp(0, 255, 255),
            ]
            (game_dir / "大番長OP.alk").write_bytes(_make_alk(frames))
            # Corrupt ALK file to verify graceful skip without error return
            (game_dir / "bad.alk").write_bytes(b"NOT_ALK")

            harness = tmp_path / "harness.c"
            harness.write_text(r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <SDL.h>

#include "system4.h"
#include "system4/alk.h"
#include "system4/archive.h"
#include "system4/cg.h"
#include "system4/file.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "audio.h"
#include "gfx/gfx.h"
#include "hll.h"
#include "input.h"
#include "vm.h"
#include "xsystem4.h"

struct config config = {0};

/* ---- Mock SDL / VM / GFX / Audio / Input state ---- */
static uint32_t mock_ticks = 0;
static int mock_bgm_prepare_calls = 0;
static int mock_bgm_play_calls = 0;
static int mock_bgm_stop_calls = 0;
static int mock_bgm_unprepare_calls = 0;
static int mock_bgm_loop_count = -1;
static int mock_bgm_pos_ms = 0;
static bool mock_bgm_playing = false;
static bool mock_bgm_paused = false;
static bool mock_bgm_use_clock = false;

static int mock_tex_init_calls = 0;
static int mock_tex_update_calls = 0;
static int mock_tex_delete_calls = 0;
static int mock_swap_calls = 0;
static int mock_stretch_calls = 0;
static uint32_t mock_last_pixel0 = 0;
static Texture mock_screen = { .handle = 99, .w = 640, .h = 480, .opaque = true };

static bool mock_key_lbutton = false;
static bool mock_key_escape = false;
static int mock_event_step = 0;
static int mock_skip_script = 0; /* 0=none, 1=click after release latch, 2=esc press+release */

static int mock_bgm_end_at_ms = -1;
static int mock_bgm_pause_window_start = -1;
static int mock_bgm_pause_window_end = -1;
static int mock_sleep_calls = 0;

Uint32 SDL_GetTicks(void) { return mock_ticks; }

static bool mock_vm_reset = false;
static bool mock_force_quit = false;

bool vm_reset_requested(void) { return mock_vm_reset; }
bool input_is_force_quit_requested(void) { return mock_force_quit; }

void vm_sleep(int ms) {
    mock_sleep_calls++;
    mock_ticks += (uint32_t)(ms > 0 ? ms : 1);
    if (mock_bgm_pause_window_start >= 0) {
        mock_bgm_paused = (mock_sleep_calls >= mock_bgm_pause_window_start &&
                           mock_sleep_calls < mock_bgm_pause_window_end);
    }
    if (mock_bgm_use_clock && mock_bgm_playing && !mock_bgm_paused) {
        mock_bgm_pos_ms += ms > 0 ? ms : 1;
        if (mock_bgm_end_at_ms >= 0 && mock_bgm_pos_ms >= mock_bgm_end_at_ms) {
            mock_bgm_playing = false;
        }
    }
}

void audio_update(void) {}

void handle_events(void) {
    mock_event_step++;
    if (mock_skip_script == 1) {
        /* Held at entry (steps 1..2), released at step 3, fresh click at step 4, released at step 5 */
        if (mock_event_step <= 2) mock_key_lbutton = true;
        else if (mock_event_step == 3) mock_key_lbutton = false;
        else if (mock_event_step == 4) mock_key_lbutton = true;
        else mock_key_lbutton = false;
    } else if (mock_skip_script == 2) {
        if (mock_event_step == 2) mock_key_escape = true;
        else mock_key_escape = false;
    }
}

bool key_is_down(enum sact_keycode code) {
    if (code == VK_LBUTTON) return mock_key_lbutton;
    if (code == VK_ESCAPE) return mock_key_escape;
    return false;
}

int bgm_prepare(int id, int no) {
    mock_bgm_prepare_calls++;
    return (id >= 0 && no > 0) ? 1 : 0;
}
int bgm_set_loop_count(int id, int count) { (void)id; mock_bgm_loop_count = count; return 1; }
int bgm_play(int id) { (void)id; mock_bgm_play_calls++; mock_bgm_playing = true; return 1; }
int bgm_stop(int id) { (void)id; mock_bgm_stop_calls++; mock_bgm_playing = false; return 1; }
int bgm_unprepare(int id) { (void)id; mock_bgm_unprepare_calls++; mock_bgm_playing = false; return 1; }
bool bgm_is_playing(int id) { (void)id; return mock_bgm_playing; }
bool bgm_is_paused(int id) { (void)id; return mock_bgm_paused; }
int bgm_get_pos(int id) { (void)id; return mock_bgm_pos_ms; }

struct cg *cg_load_data(struct archive_data *dfile) {
    /* Minimal BMP decoder matching our 2x2 24-bit test BMPs */
    if (!dfile || !dfile->data || dfile->size < 54) return NULL;
    if (dfile->data[0] != 'B' || dfile->data[1] != 'M') return NULL;
    struct cg *cg = xcalloc(1, sizeof(struct cg));
    cg->metrics.w = 2;
    cg->metrics.h = 2;
    cg->metrics.bpp = 32;
    cg->metrics.has_pixel = true;
    uint8_t *px = xcalloc(2 * 2, 4);
    px[0] = dfile->data[54 + 2]; /* R */
    px[1] = dfile->data[54 + 1]; /* G */
    px[2] = dfile->data[54 + 0]; /* B */
    px[3] = 255;
    cg->pixels = px;
    return cg;
}

void cg_free(struct cg *cg) {
    if (!cg) return;
    free(cg->pixels);
    free(cg);
}

Texture *gfx_main_surface(void) { return &mock_screen; }

void gfx_init_texture_with_cg(struct texture *t, struct cg *cg) {
    mock_tex_init_calls++;
    t->handle = (GLuint)mock_tex_init_calls;
    t->w = cg->metrics.w;
    t->h = cg->metrics.h;
    memcpy(&mock_last_pixel0, cg->pixels, 4);
}

void gfx_texture_set_backup_priority(struct texture *t, enum gfx_texture_backup_priority p) {
    (void)t; (void)p;
}

void gfx_update_texture_with_pixels(struct texture *t, void *pixels) {
    (void)t;
    mock_tex_update_calls++;
    memcpy(&mock_last_pixel0, pixels, 4);
}

void gfx_delete_texture(struct texture *t) {
    if (t && t->handle) {
        mock_tex_delete_calls++;
        t->handle = 0;
        t->w = 0;
        t->h = 0;
    }
}

void gfx_copy_stretch(struct texture *dst, int dx, int dy, int dw, int dh,
                      struct texture *src, int sx, int sy, int sw, int sh) {
    (void)dst; (void)dx; (void)dy; (void)dw; (void)dh;
    (void)src; (void)sx; (void)sy; (void)sw; (void)sh;
    mock_stretch_calls++;
}

void gfx_swap(void) { mock_swap_calls++; }

const char *display_sjis0(const char *s) { return s ? s : ""; }
const char *display_utf0(const char *s) { return s ? s : ""; }

char *unix_path(const char *path) {
    if (!path) return NULL;
    return cjk2utf(path, strlen(path), sys4_text_is_gbk);
}

char *gamedir_path_icase(const char *path) {
    if (!path || !config.game_dir) return NULL;
    char *utf = unix_path(path);
    char *joined = path_join(config.game_dir, utf);
    free(utf);
    if (file_exists(joined))
        return joined;
    char *ic = path_get_icase(joined);
    free(joined);
    return ic;
}

/* Pull PlayDemo.c directly into test TU to inspect & invoke its exact HLL functions */
#include "hll/PlayDemo.c"

static void reset_mocks(void) {
    mock_ticks = 0;
    mock_bgm_prepare_calls = 0;
    mock_bgm_play_calls = 0;
    mock_bgm_stop_calls = 0;
    mock_bgm_unprepare_calls = 0;
    mock_bgm_loop_count = -1;
    mock_bgm_pos_ms = 0;
    mock_bgm_playing = false;
    mock_bgm_paused = false;
    mock_bgm_use_clock = false;
    mock_bgm_end_at_ms = -1;
    mock_bgm_pause_window_start = -1;
    mock_bgm_pause_window_end = -1;
    mock_sleep_calls = 0;
    mock_vm_reset = false;
    mock_force_quit = false;
    mock_tex_init_calls = 0;
    mock_tex_update_calls = 0;
    mock_tex_delete_calls = 0;
    mock_swap_calls = 0;
    mock_stretch_calls = 0;
    mock_last_pixel0 = 0;
    mock_key_lbutton = false;
    mock_key_escape = false;
    mock_event_step = 0;
    mock_skip_script = 0;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    config.game_dir = argv[1];

    /* 1. Missing file and corrupt ALK gracefully succeed (no blocking MsgBox in Daibanchou) */
    reset_mocks();
    assert(PlayDemo_Init(NULL) == 1);
    struct string *s_missing = make_string("missing_op.alk", 14);
    assert(PlayDemo_Load(s_missing, 1, 1) == 1);
    assert(PlayDemo_Play() == 1);
    assert(mock_swap_calls == 0);
    assert(mock_bgm_prepare_calls == 0);
    free_string(s_missing);

    struct string *s_bad = make_string("bad.alk", 7);
    assert(PlayDemo_Load(s_bad, 1, 1) == 1);
    assert(PlayDemo_Play() == 1);
    assert(mock_swap_calls == 0);
    free_string(s_bad);

    /* 2. Full playback with GBK-encoded filename matching UTF-8 大番長OP.alk (exact CN .ain bytes) */
    reset_mocks();
    sys4_set_text_gbk(true);
    mock_bgm_use_clock = true;
    const char gbk_trad[] = "\xb4\xf3\xb7\xac\xe9\x4c" "OP.alk";
    struct string *s_gbk_trad = make_string(gbk_trad, sizeof(gbk_trad) - 1);
    assert(PlayDemo_Init(NULL) == 1);
    assert(PlayDemo_Load(s_gbk_trad, 1, 1) == 1);
    PlayDemo_SetCheckClick(0);
    assert(PlayDemo_Play() == 1);
    assert(mock_bgm_prepare_calls == 1);
    assert(mock_bgm_loop_count == 1);
    assert(mock_bgm_play_calls == 1);
    assert(mock_bgm_stop_calls == 1);
    assert(mock_bgm_unprepare_calls == 1);
    /* Single reused GL texture across all 6 frames: 1 init + 5 updates + 1 delete */
    assert(mock_tex_init_calls == 1);
    assert(mock_tex_update_calls == 5);
    assert(mock_tex_delete_calls == 1);
    assert(mock_swap_calls == 6);
    assert(mock_stretch_calls == 6);
    /* Last frame pixel0 is cyan (0, 255, 255, 255) */
    uint8_t last_rgba[4];
    memcpy(last_rgba, &mock_last_pixel0, 4);
    assert(last_rgba[0] == 0 && last_rgba[1] == 255 && last_rgba[2] == 255 && last_rgba[3] == 255);
    free_string(s_gbk_trad);

    /* 3. Simplified Chinese GBK filename 大番长OP.alk falls back to 大番長OP.alk on disk */
    reset_mocks();
    sys4_set_text_gbk(true);
    const char gbk_simp[] = "\xb4\xf3\xb7\xac\xb3\xa4" "OP.alk";
    struct string *s_gbk_simp = make_string(gbk_simp, sizeof(gbk_simp) - 1);
    assert(PlayDemo_Load(s_gbk_simp, 1, 1) == 1);
    PlayDemo_SetCheckClick(0);
    assert(PlayDemo_Play() == 1);
    assert(mock_swap_calls == 6);
    free_string(s_gbk_simp);

    /* 4. Shift-JIS filename 大番長OP.alk (JP / ENG Daibanchou .ain bytes) */
    reset_mocks();
    sys4_set_text_gbk(false);
    const char sjis_trad[] = "\x91\xe5\x94\xd4\x92\xb7" "OP.alk";
    struct string *s_sjis = make_string(sjis_trad, sizeof(sjis_trad) - 1);
    assert(PlayDemo_Load(s_sjis, 1, 2) == 1);

    /* 5. SetCheckClick(1) ignores already-held click at entry, skips cleanly on fresh click+release */
    mock_skip_script = 1;
    mock_key_lbutton = true;
    PlayDemo_SetCheckClick(1);
    assert(PlayDemo_Play() == 1);
    assert(mock_swap_calls >= 1 && mock_swap_calls < 6);
    assert(mock_tex_delete_calls == 1);
    assert(mock_bgm_stop_calls == 1 && mock_bgm_unprepare_calls == 1);

    /* 6. SetCheckClick(0) does NOT skip even when Escape is pressed */
    reset_mocks();
    mock_skip_script = 2;
    PlayDemo_SetCheckClick(0);
    assert(PlayDemo_Play() == 1);
    assert(mock_swap_calls == 6);

    /* 7. Audio ends early (e.g. Daibanchou OP trailing fade frames) and pauses briefly mid-play */
    reset_mocks();
    mock_bgm_use_clock = true;
    mock_bgm_pause_window_start = 2;
    mock_bgm_pause_window_end = 5;
    mock_bgm_end_at_ms = 90; /* stops before frame 3 of 6; monotonic fallback finishes remaining frames */
    PlayDemo_SetCheckClick(0);
    assert(PlayDemo_Play() == 1);
    assert(mock_swap_calls == 6);
    assert(mock_bgm_stop_calls == 1 && mock_bgm_unprepare_calls == 1);

    /* 8. vm_reset_requested() / force-quit aborts PlayDemo_Play immediately even with SetCheckClick(0) */
    reset_mocks();
    mock_vm_reset = true;
    PlayDemo_SetCheckClick(0);
    assert(PlayDemo_Play() == 1);
    assert(mock_swap_calls == 1);
    assert(mock_bgm_stop_calls == 1 && mock_bgm_unprepare_calls == 1);

    /* 9. _ModuleFini cleans up loaded ALK cleanly */
    PlayDemo_Release();
    assert(pd.alk == NULL);
    free_string(s_sjis);

    puts("PLAYDEMO_OK");
    return 0;
}
''', encoding="utf-8")

            sdl_cflags = subprocess.check_output(
                ["pkg-config", "--cflags", "sdl2"], text=True
            ).split()
            exe = tmp_path / "test_playdemo"
            cmd = [
                _compiler(),
                "-O1",
                "-g",
                "-Wall",
                "-Wextra",
                "-Wno-unused-parameter",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                f"-I{ROOT / 'include'}",
                f"-I{ROOT / 'src'}",
                f"-I{ROOT / 'src/hll'}",
                f"-I{LIBSYS4 / 'include'}",
                *sdl_cflags,
                str(harness),
                str(LIBSYS4 / "src/alk.c"),
                str(LIBSYS4 / "src/file.c"),
                str(LIBSYS4 / "src/string.c"),
                str(LIBSYS4 / "src/system.c"),
                str(LIBSYS4 / "src/utfsjis.c"),
                "-lm",
                "-o",
                str(exe),
            ]
            subprocess.check_call(cmd)
            out = subprocess.check_output([str(exe), str(game_dir)], text=True)
            self.assertEqual(out.strip(), "PLAYDEMO_OK")


if __name__ == "__main__":
    unittest.main()
