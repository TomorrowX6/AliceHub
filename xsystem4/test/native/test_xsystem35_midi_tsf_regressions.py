import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
XSYS35 = REPO_ROOT / "xsystem35"


def _compiler():
    for cc in ("cc", "clang", "gcc"):
        if shutil.which(cc):
            return cc
    raise RuntimeError("No C compiler found")


class TestXSystem35MidiTsfRegressions(unittest.TestCase):
    def test_android_uses_midi_tsf_and_bundles_soundfont_and_licenses(self):
        cmake_s35 = (XSYS35 / "src" / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("target_sources(xsystem35 PRIVATE midi.tsf.c midi.android.c)", cmake_s35)

        midi_c = (XSYS35 / "src" / "midi.c").read_text(encoding="utf-8")
        self.assertIn("if (midi_tsf.init(0))", midi_c)
        self.assertIn("defined(__ANDROID__)", midi_c)

        mixer_c = (XSYS35 / "src" / "mixer.sdl2mixer.c").read_text(encoding="utf-8")
        self.assertGreaterEqual(mixer_c.count("defined(__ANDROID__)"), 3)

        root_cmake = (REPO_ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("xsystem35/soundfonts/TimGM6mb.sf2", root_cmake)
        self.assertIn("assets/soundfonts", root_cmake)

        licenses_sh = (REPO_ROOT / "collect-licenses.sh").read_text(encoding="utf-8")
        self.assertIn('"$dest_dir/TinySoundFont"', licenses_sh)
        self.assertIn('"$dest_dir/TimGM6mb"', licenses_sh)
        # Ensure TinySoundFont/TimGM6mb are copied before platform case switch (shared by Android & iOS).
        self.assertLess(licenses_sh.index('"$dest_dir/TinySoundFont"'), licenses_sh.index('case "$platform" in'))

        licenses_kt = (
            REPO_ROOT / "project/app/src/main/java/io/github/kichikuou/xsystem4/LicensesMenuActivity.kt"
        ).read_text(encoding="utf-8")
        self.assertIn('"TinySoundFont"', licenses_kt)
        self.assertIn('"TimGM6mb"', licenses_kt)

    def test_midi_tsf_android_asset_fallback_and_synthesis(self):
        sf2_path = XSYS35 / "soundfonts" / "TimGM6mb.sf2"
        self.assertTrue(sf2_path.is_file(), f"Missing bundled soundfont: {sf2_path}")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            stub_inc = tmp_path / "stubs"
            stub_inc.mkdir()

            # Provide minimal config.h & SDL_mixer.h stubs so the test compiles cleanly standalone
            (stub_inc / "config.h").write_text("#define VERSION \"test\"\n", encoding="utf-8")
            (stub_inc / "SDL_mixer.h").write_text(r'''
#ifndef TEST_SDL_MIXER_H
#define TEST_SDL_MIXER_H
#include <SDL.h>
typedef void (*Mix_PostMixCallback)(void *udata, Uint8 *stream, int len);
int Mix_QuerySpec(int *frequency, Uint16 *format, int *channels);
void Mix_SetPostMix(Mix_PostMixCallback mix_func, void *arg);
#endif
''', encoding="utf-8")

            harness = tmp_path / "harness.c"
            harness.write_text(r'''
#include <assert.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SDL_MAIN_HANDLED 1
#define XSYSTEM35_SDL_VERSION 2
#ifndef __ANDROID__
#define __ANDROID__ 1
#endif

#include <SDL.h>
#include <SDL_mixer.h>
#include "portab.h"
#include "midi.h"
#include "music_private.h"

/* Stubs for xsystem35 globals / SDL_mixer / logging */
struct _musprvdat prv = {0};
static int mock_rate = 44100;
static Uint16 mock_fmt = AUDIO_S16LSB;
static int mock_channels = 2;
static bool mock_audio_open = true;
static Mix_PostMixCallback mock_postmix = NULL;
static void *mock_postmix_udata = NULL;
static const char *mock_sf2_asset_path = NULL;
static int mock_asset_open_count = 0;

void sys_message(int lv, char *format, ...) { (void)lv; (void)format; }

int Mix_QuerySpec(int *frequency, Uint16 *format, int *channels) {
    if (!mock_audio_open) return 0;
    if (frequency) *frequency = mock_rate;
    if (format) *format = mock_fmt;
    if (channels) *channels = mock_channels;
    return 1;
}

void Mix_SetPostMix(Mix_PostMixCallback mix_func, void *arg) {
    mock_postmix = mix_func;
    mock_postmix_udata = arg;
}

/* Intercept SDL_RWFromFile so "soundfonts/TimGM6mb.sf2" resolves like Android AAssetManager */
static SDL_RWops *test_rw_from_file(const char *file, const char *mode) {
    if (file && strcmp(file, "soundfonts/TimGM6mb.sf2") == 0 && mock_sf2_asset_path) {
        mock_asset_open_count++;
        return SDL_RWFromFile(mock_sf2_asset_path, mode);
    }
    return SDL_RWFromFile(file, mode);
}

#include "sdl_compat.h"
#undef SDL_IOFromFile
#define SDL_IOFromFile test_rw_from_file

/* Compile midi.tsf.c directly into test TU */
#include "midi.tsf.c"

/* Build a minimal valid SMF type 0 MIDI file with melodic + drum (ch9 prog 34) events */
static size_t build_test_midi(uint8_t *buf, size_t cap) {
    static const uint8_t track_data[] = {
        /* Tempo 120 BPM (500000 us/quarter) */
        0x00, 0xFF, 0x51, 0x03, 0x07, 0xA1, 0x20,
        /* Ch 0: Program Change 0 (Acoustic Grand Piano), Note On C4 vel 100 */
        0x00, 0xC0, 0x00,
        0x00, 0x90, 0x3C, 0x64,
        /* Ch 9 (drums): Program Change 34 (as in Rance I / Toushin Toshi MIDIs), Bass Drum 36 */
        0x00, 0xC9, 0x22,
        0x00, 0x99, 0x24, 0x64,
        /* Delta 480 ticks (500 ms): Note Off C4 & Bass Drum */
        0x83, 0x60, 0x80, 0x3C, 0x00,
        0x00, 0x89, 0x24, 0x00,
        /* Delta 480 ticks: End of Track */
        0x83, 0x60, 0xFF, 0x2F, 0x00,
    };
    uint32_t tlen = (uint32_t)sizeof(track_data);
    assert(cap >= 14 + 8 + tlen);
    size_t p = 0;
    /* MThd */
    memcpy(buf + p, "MThd", 4); p += 4;
    buf[p++] = 0; buf[p++] = 0; buf[p++] = 0; buf[p++] = 6;
    buf[p++] = 0; buf[p++] = 0; /* format 0 */
    buf[p++] = 0; buf[p++] = 1; /* 1 track */
    buf[p++] = 0x01; buf[p++] = 0xE0; /* 480 ticks/quarter */
    /* MTrk */
    memcpy(buf + p, "MTrk", 4); p += 4;
    buf[p++] = (uint8_t)(tlen >> 24);
    buf[p++] = (uint8_t)(tlen >> 16);
    buf[p++] = (uint8_t)(tlen >> 8);
    buf[p++] = (uint8_t)(tlen & 0xFF);
    memcpy(buf + p, track_data, tlen); p += tlen;
    return p;
}

static double render_rms(int frames) {
    assert(mock_postmix != NULL);
    int bytes = frames * 4;
    Uint8 *pcm = calloc(1, (size_t)bytes);
    assert(pcm != NULL);
    mock_postmix(mock_postmix_udata, pcm, bytes);
    double sum_sq = 0.0;
    for (int i = 0; i < frames * 2; i++) {
        Sint16 s;
        memcpy(&s, pcm + i * 2, 2);
        s = SDL_SwapLE16(s);
        double f = (double)s / 32768.0;
        sum_sq += f * f;
    }
    free(pcm);
    return sqrt(sum_sq / (double)(frames * 2));
}

int main(int argc, char **argv) {
    assert(argc == 2);
    mock_sf2_asset_path = argv[1];
    prv.volval[BGM_VOLVAL_CH] = 100;

    /* 1. Corrupt/missing XSYSTEM35_SOUNDFONT falls back to bundled soundfonts/TimGM6mb.sf2 via SDL_IOFromFile */
    setenv("XSYSTEM35_SOUNDFONT", "/nonexistent/custom.sf2", 1);
    assert(midi_tsf.init(0));
    assert(mock_asset_open_count == 1);
    assert(mock_postmix != NULL);

    uint8_t mid[256];
    size_t mid_len = build_test_midi(mid, sizeof(mid));
    assert(midi_tsf.start(1, 0, mid, (int)mid_len));

    /* 2. Active synthesis produces non-silent audio */
    double rms_playing = render_rms(4096);
    assert(rms_playing > 0.005);

    midiplaystate st = {0};
    assert(midi_tsf.getpos(&st));
    assert(st.in_play);
    assert(st.play_no == 1);
    assert(st.loc_ms > 0);

    /* 3. Background pause silences postmix without losing playback state, then resumes cleanly */
    midi_tsf_pause_all(true);
    double rms_bg = render_rms(2048);
    assert(rms_bg == 0.0);
    midi_tsf_pause_all(false);
    double rms_resumed = render_rms(2048);
    assert(rms_resumed > 0.001);

    /* 4. Reapply volume boost/mute */
    prv.volval[BGM_VOLVAL_CH] = 0;
    midi_tsf.reapply_volume();
    assert(render_rms(1024) == 0.0);
    prv.volval[BGM_VOLVAL_CH] = 100;
    midi_tsf.reapply_volume();

    /* 5. Audio device reopen (e.g. Android BT/headphone route change) updates sample rate cleanly */
    mock_rate = 48000;
    midi_tsf_audio_ready();
    assert(render_rms(2048) > 0.001);

    /* 6. Fade out with stop_after=1 stops playback cleanly */
    assert(midi_tsf.fadestart(100, 0, 1));
    assert(midi_tsf.fading());
    render_rms(8192);
    assert(!midi_tsf.fading());
    assert(midi_tsf.getpos(&st));
    assert(!st.in_play);

    midi_tsf.exit();
    assert(mock_postmix == NULL);

    /* 7. Calling audio_ready / pause_all after shutdown is a safe no-op */
    midi_tsf_audio_ready();
    midi_tsf_pause_all(true);
    midi_tsf_pause_all(false);

    puts("MIDI_TSF_OK");
    return 0;
}
''', encoding="utf-8")

            sdl_cflags = subprocess.check_output(
                ["pkg-config", "--cflags", "sdl2"], text=True
            ).split()
            sdl_libs = subprocess.check_output(
                ["pkg-config", "--libs", "sdl2"], text=True
            ).split()
            exe = tmp_path / "test_midi_tsf"
            cmd = [
                _compiler(),
                "-O1",
                "-g",
                "-Wall",
                "-Wextra",
                "-Wno-unused-parameter",
                "-Wno-sign-compare",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                f"-I{stub_inc}",
                f"-I{XSYS35 / 'src'}",
                *sdl_cflags,
                str(harness),
                *sdl_libs,
                "-lm",
                "-o",
                str(exe),
            ]
            subprocess.check_call(cmd)
            out = subprocess.check_output([str(exe), str(sf2_path)], text=True)
            self.assertEqual(out.strip(), "MIDI_TSF_OK")


if __name__ == "__main__":
    unittest.main()
