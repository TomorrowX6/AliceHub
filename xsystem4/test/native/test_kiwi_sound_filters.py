#!/usr/bin/env python3
"""Regression tests for KiwiSoundEngine EX sound filters (Evenicle 2 / Night Remaster)."""

import math
import os
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from test_rance03_volume_regressions import (
    LIBSYS4_CORE,
    ROOT,
    _ex_block,
    _ex_pstr,
    build_extf,
    compile_probe,
    run_probe_binary,
)


def _ex_list_int(values: list[int]) -> bytes:
    out = bytearray(struct.pack("<I", len(values)))
    for v in values:
        item = struct.pack("<i", v)
        out += struct.pack("<II", 1, len(item)) + item
    return bytes(out)


def _ex_tree_leaf(name: bytes, val_type: int, payload: bytes) -> bytes:
    body = _ex_pstr(name) + payload
    return _ex_pstr(name) + struct.pack("<III", 1, val_type, len(body)) + body + struct.pack("<I", 0)


def _ex_tree_node(name: bytes, children: list[bytes]) -> bytes:
    return _ex_pstr(name) + struct.pack("<II", 0, len(children)) + b"".join(children)


def _leaf_int(name: str, val: int, enc: str = "cp932") -> bytes:
    return _ex_tree_leaf(name.encode(enc), 1, struct.pack("<i", val))


def _leaf_float(name: str, val: float, enc: str = "cp932") -> bytes:
    return _ex_tree_leaf(name.encode(enc), 2, struct.pack("<f", val))


def _leaf_str(name: str, val: str, enc: str = "cp932") -> bytes:
    return _ex_tree_leaf(name.encode(enc), 3, _ex_pstr(val.encode(enc)))


def _leaf_int_list(name: str, vals: list[int], enc: str = "cp932") -> bytes:
    return _ex_tree_leaf(name.encode(enc), 5, _ex_list_int(vals))


def _build_filter_ex(enc: str = "cp932", root_name: str = "Ｅ＿音声加工") -> bytes:
    type_key = "種類" if enc == "cp932" else "种类"
    presets = [
        _ex_tree_node(
            "戦闘速度_高速_効果音".encode(enc),
            [
                _ex_tree_node(
                    b"0",
                    [
                        _leaf_str(type_key, "タイムストレッチ", enc),
                        _leaf_float("ratio", 0.67, enc),
                        _leaf_int("windowWidth", 2048, enc),
                        _leaf_int("fadeWidth", 1024, enc),
                    ],
                )
            ],
        ),
        _ex_tree_node(
            "戦闘速度_超高速_効果音".encode(enc),
            [
                _ex_tree_node(
                    b"0",
                    [
                        _leaf_str(type_key, "タイムストレッチ", enc),
                        _leaf_float("ratio", 0.5, enc),
                        _leaf_int("windowWidth", 2048, enc),
                        _leaf_int("fadeWidth", 1024, enc),
                    ],
                )
            ],
        ),
        _ex_tree_node(
            b"SpeedDouble",
            [
                _ex_tree_node(
                    b"0",
                    [
                        _leaf_str(type_key, "スピード", enc),
                        _leaf_float("ratio", 2.0, enc),
                    ],
                )
            ],
        ),
        _ex_tree_node(
            "電話".encode(enc),
            [
                _ex_tree_node(
                    b"0",
                    [
                        _leaf_str(type_key, "バンドパスフィルタ", enc),
                        _leaf_float("freq", 1500.0, enc),
                        _leaf_float("bandwidth", 1.0, enc),
                    ],
                ),
                _ex_tree_node(
                    b"1",
                    [
                        _leaf_str(type_key, "ゲイン", enc),
                        _leaf_float("ratio", 1.5, enc),
                    ],
                ),
                _ex_tree_node(
                    b"2",
                    [
                        _leaf_str(type_key, "クリップ", enc),
                        _leaf_float("ratio", 0.75, enc),
                    ],
                ),
            ],
        ),
        _ex_tree_node(
            b"LowHighEqLimit",
            [
                _ex_tree_node(
                    b"0",
                    [
                        _leaf_str(type_key, "ローパスフィルタ", enc),
                        _leaf_float("freq", 800.0, enc),
                        _leaf_float("qFactor", 0.707, enc),
                    ],
                ),
                _ex_tree_node(
                    b"1",
                    [
                        _leaf_str(type_key, "ハイパスフィルタ", enc),
                        _leaf_float("freq", 200.0, enc),
                        _leaf_float("qFactor", 0.707, enc),
                    ],
                ),
                _ex_tree_node(
                    b"2",
                    [
                        _leaf_str(type_key, "イコライザ", enc),
                        _leaf_float("freq", 440.0, enc),
                        _leaf_float("qFactor", 1.0, enc),
                        _leaf_float("ratio", 1.2, enc),
                    ],
                ),
                _ex_tree_node(
                    b"3",
                    [
                        _leaf_str(type_key, "リミット", enc),
                        _leaf_float("ratio", 0.6, enc),
                        _leaf_int("returnTime", 10, enc),
                    ],
                ),
            ],
        ),
        _ex_tree_node(
            "回想".encode(enc),
            [
                _ex_tree_node(
                    b"0",
                    [
                        _leaf_str(type_key, "マルチタップディレイ", enc),
                        _leaf_int_list("tapL", [100], enc),
                        _leaf_int_list("tapR", [120], enc),
                        _leaf_float("inputRatio", 1.0, enc),
                        _leaf_float("delaySignalRatio", 0.5, enc),
                    ],
                )
            ],
        ),
        _ex_tree_node(
            b"HallReverb",
            [
                _ex_tree_node(
                    b"0",
                    [
                        _leaf_str(type_key, "リバーブ", enc),
                        _leaf_int("preDelay", 20, enc),
                        _leaf_float("reverbSignalRatio", 0.35, enc),
                        _ex_tree_node(
                            b"earlyReflection",
                            [
                                _ex_tree_node(
                                    b"0",
                                    [
                                        _leaf_str(type_key, "マルチタップディレイ", enc),
                                        _leaf_int_list("tapL", [15, 31], enc),
                                        _leaf_int_list("tapR", [19, 37], enc),
                                        _leaf_float("inputRatio", 0.0, enc),
                                        _leaf_float("delaySignalRatio", 0.3, enc),
                                    ],
                                )
                            ],
                        ),
                        _ex_tree_node(
                            b"reverb",
                            [
                                _ex_tree_node(
                                    b"0",
                                    [
                                        _leaf_str(type_key, "マルチコムフィルタ", enc),
                                        _leaf_int_list("tapL", [29, 37], enc),
                                        _leaf_int_list("tapR", [31, 41], enc),
                                        _leaf_float("inputRatio", 0.6, enc),
                                        _leaf_float("feedbackRatio", 0.5, enc),
                                    ],
                                ),
                                _ex_tree_node(
                                    b"1",
                                    [
                                        _leaf_str(type_key, "オールパスフィルタ", enc),
                                        _leaf_int("delayTime", 5, enc),
                                        _leaf_float("a", 0.5, enc),
                                    ],
                                ),
                            ],
                        ),
                    ],
                )
            ],
        ),
        _ex_tree_node(
            "怪物".encode(enc),
            [
                _ex_tree_node(
                    b"0",
                    [
                        _leaf_str(type_key, "ピッチデュアル", enc),
                        _leaf_float("ratio", 0.0, enc),
                        _leaf_float("ratio1", 0.7, enc),
                        _leaf_float("ratio2", 0.5, enc),
                        _ex_tree_node(
                            b"pitch1",
                            [
                                _ex_tree_node(
                                    b"0",
                                    [
                                        _leaf_str(type_key, "ピッチシフト", enc),
                                        _leaf_float("stretch", 0.85, enc),
                                        _leaf_int("windowWidth", 2048, enc),
                                        _leaf_int("fadeWidth", 1024, enc),
                                    ],
                                )
                            ],
                        ),
                        _ex_tree_node(
                            b"pitch2",
                            [
                                _ex_tree_node(
                                    b"0",
                                    [
                                        _leaf_str(type_key, "ピッチシフト", enc),
                                        _leaf_float("stretch", 1.15, enc),
                                        _leaf_int("windowWidth", 2048, enc),
                                        _leaf_int("fadeWidth", 1024, enc),
                                    ],
                                )
                            ],
                        ),
                    ],
                )
            ],
        ),
    ]
    root_bytes = root_name.encode(enc)
    tree_payload = _ex_tree_node(root_bytes, presets)
    return build_extf([_ex_block(root_bytes, 6, tree_payload)])


def _write_wav(path: Path, samples_lr: list[tuple[float, float]], sr: int = 44100) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for l, r in samples_lr:
            li = max(-32767, min(32767, int(round(l * 32767.0))))
            ri = max(-32767, min(32767, int(round(r * 32767.0))))
            frames += struct.pack("<hh", li, ri)
        wf.writeframes(bytes(frames))


def _tone_wav(path: Path, freq: float, dur_sec: float = 0.5, amp: float = 0.6, sr: int = 44100) -> None:
    n = int(round(dur_sec * sr))
    samples = []
    for i in range(n):
        v = amp * math.sin(2.0 * math.pi * freq * i / sr)
        samples.append((v, v))
    _write_wav(path, samples, sr)


def _impulse_wav(path: Path, dur_sec: float = 0.25, sr: int = 44100) -> None:
    n = int(round(dur_sec * sr))
    samples = [(0.0, 0.0)] * n
    for i in range(100, 140):
        samples[i] = (0.8, 0.8)
    _write_wav(path, samples, sr)


HARNESS = r'''
#include <assert.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <SDL.h>
#include "xsystem4.h"
#include "asset_manager.h"
#include "audio.h"
#include "id_pool.h"
#include "mixer.h"
#include "system4/archive.h"
#include "system4/file.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "hll/hll.h"

struct config config;
struct ain *ain;
bool game_rance10, game_dohnadohna, game_evenicle2, game_rance03, game_ixseal, game_okusama, game_haharanman, game_night_remaster;
bool game_evenicle_mg;

static const char *dir_path;
static Uint32 ticks;
int SDL_InitSubSystem(Uint32 flags) { return 0; }
SDL_AudioDeviceID SDL_OpenAudioDevice(const char *dev, int cap, const SDL_AudioSpec *want,
                                     SDL_AudioSpec *have, int allowed) {
    *have = *want;
    return 2;
}
void SDL_PauseAudioDevice(SDL_AudioDeviceID dev, int pause) {}
void SDL_CloseAudioDevice(SDL_AudioDeviceID dev) {}
void SDL_LockAudioDevice(SDL_AudioDeviceID dev) {}
void SDL_UnlockAudioDevice(SDL_AudioDeviceID dev) {}
const char *SDL_GetError(void) { return ""; }
Uint32 SDL_GetTicks(void) { return ticks; }
bool asset_exists_by_name(enum asset_type t, const char *name, int *id) { return false; }
bool asset_supports_name(enum asset_type t) { return false; }
struct archive_data *asset_get_by_name(enum asset_type t, const char *name, int *id) { return NULL; }
void asset_foreach_file(enum asset_type t, void (*cb)(struct archive_data*, void*), void *u) {}
const char *display_utf0(const char *s) { return s; }
const char *display_sjis0(const char *s) { return s; }
char *gamedir_path(const char *name) {
    size_t cap = strlen(dir_path) + strlen(name) + 2;
    char *out = malloc(cap);
    snprintf(out, cap, "%s/%s", dir_path, name);
    return out;
}
char *gamedir_path_icase(const char *name) {
    return gamedir_path(name);
}
void static_library_replace(struct static_library *l, const char *name, void *f) {}

#include "audio_mixer.c"
#include "audio.c"
#include "hll/KiwiSoundEngine_v12.c"

static void pcm_stats(const struct audio_pcm_buf *buf, float *rms_out, float *peak_out) {
    double sum_sq = 0.0;
    float peak = 0.0f;
    for (uint_least32_t i = 0; i < buf->frames * 2u; i++) {
        float v = buf->samples[i];
        assert(isfinite(v));
        float av = fabsf(v);
        if (av > peak) peak = av;
        sum_sq += (double)v * (double)v;
    }
    *rms_out = (float)sqrt(sum_sq / (double)(buf->frames * 2u));
    *peak_out = peak;
}

int main(int argc, char **argv) {
    assert(argc >= 3);
    dir_path = argv[1];
    config.ex_path = strdup(argv[2]);
    game_evenicle2 = true;
    kiwi_prelink();
    kiwi_init();

    struct string *s_1500 = cstr_to_string("tone1500.wav");
    struct string *s_100 = cstr_to_string("tone100.wav");
    struct string *s_imp = cstr_to_string("impulse.wav");

    // 1. Baseline unfiltered channel length = 500 ms (22050 frames @ 44100 Hz)
    assert(kiwi_prepare(1, s_1500, NULL, true));
    int base_ms = kiwi_length(1);
    assert(base_ms >= 495 && base_ms <= 505);

    // 2. Time-stretch 0.67x & 0.5x shorten duration cleanly (Evenicle 2 fast battle SE!)
    struct string *f_fast = cstr_to_string("\x90\xed\x93\xac\x91\xac\x93\x78_\x8d\x82\x91\xac_\x8c\xf8\x89\xca\x89\xb9"); // 戦闘速度_高速_効果音
    struct string *f_xfast = cstr_to_string("\x90\xed\x93\xac\x91\xac\x93\x78_\x92\xb4\x8d\x82\x91\xac_\x8c\xf8\x89\xca\x89\xb9"); // 戦闘速度_超高速_効果音
    assert(kiwi_prepare(2, s_1500, f_fast, true));
    int fast_ms = kiwi_length(2);
    assert(fast_ms >= 310 && fast_ms <= 360);
    struct channel *ch2 = id_pool_get(&sounds, 2);
    assert(ch2 && ch2->pcm_buf);
    float rms2 = 0, peak2 = 0;
    pcm_stats(ch2->pcm_buf, &rms2, &peak2);
    assert(rms2 > 0.1f && peak2 <= 1.2f);

    // Cache hit reuses the exact same ref-counted PCM buffer!
    uint64_t clock_before = kiwi_filter_cache_clock;
    assert(kiwi_prepare(3, s_1500, f_fast, true));
    struct channel *ch3 = id_pool_get(&sounds, 3);
    assert(ch3 && ch3->pcm_buf == ch2->pcm_buf);
    assert(kiwi_filter_cache_clock > clock_before);
    assert(kiwi_length(3) == fast_ms);

    assert(kiwi_prepare(4, s_1500, f_xfast, true));
    int xfast_ms = kiwi_length(4);
    assert(xfast_ms >= 230 && xfast_ms <= 270);

    // 3. Speed 2.0x shortens duration cleanly and scales nonzero loop_start even when loop_end == EOF
    struct string *f_spd = cstr_to_string("SpeedDouble");
    assert(kiwi_prepare(5, s_1500, f_spd, true));
    int spd_ms = kiwi_length(5);
    assert(spd_ms >= 245 && spd_ms <= 255);
    {
        struct channel *ch_loop = open_sound(s_1500);
        assert(ch_loop);
        int raw_len = channel_get_sample_length(ch_loop);
        int raw_start = (raw_len * 2) / 5;
        channel_set_loop_start_pos(ch_loop, raw_start);
        channel_set_loop_end_pos(ch_loop, raw_len);
        struct channel *ch5 = id_pool_get(&sounds, 5);
        assert(ch5 && ch5->pcm_buf);
        assert(channel_attach_pcm_buf(ch_loop, ch5->pcm_buf));
        int new_len = channel_get_sample_length(ch_loop);
        int expected_start = (int)(((uint64_t)raw_start * (uint64_t)new_len) / (uint64_t)raw_len);
        assert(channel_get_loop_start_pos(ch_loop) == expected_start);
        assert(channel_get_loop_end_pos(ch_loop) == new_len);
        channel_close(ch_loop);
    }
    // Pitch-shift exceeding KIWI_FILTER_MAX_FRAMES rejects gracefully instead of truncating.
    {
        struct kiwi_pcm huge = { .samples = NULL, .frames = (KIWI_FILTER_MAX_FRAMES * 3u) / 4u, .samplerate = 48000 };
        assert(!kiwi_dsp_pitchshift(&huge, 2.0f, 2048, 1024));
    }

    // 4. Bandpass + Gain + Clip ("電話"): passes 1500 Hz, strongly attenuates 100 Hz, clips <= 0.75
    struct string *f_phone = cstr_to_string("\x93\x64\x98\x62"); // 電話
    assert(kiwi_prepare(6, s_1500, f_phone, true));
    assert(kiwi_prepare(7, s_100, f_phone, true));
    float rms_pass = 0, peak_pass = 0, rms_stop = 0, peak_stop = 0;
    pcm_stats(((struct channel *)id_pool_get(&sounds, 6))->pcm_buf, &rms_pass, &peak_pass);
    pcm_stats(((struct channel *)id_pool_get(&sounds, 7))->pcm_buf, &rms_stop, &peak_stop);
    assert(rms_pass > 0.35f);
    assert(rms_stop < rms_pass * 0.25f);
    assert(peak_pass <= 0.751f);

    // 5. LPF + HPF + EQ + Limiter
    struct string *f_lhl = cstr_to_string("LowHighEqLimit");
    assert(kiwi_prepare(8, s_1500, f_lhl, true));
    float rms8 = 0, peak8 = 0;
    pcm_stats(((struct channel *)id_pool_get(&sounds, 8))->pcm_buf, &rms8, &peak8);
    assert(peak8 <= 0.65f);

    // 6. Multitap delay ("回想"): extends length by ~120ms and produces delayed echo
    struct string *f_echo = cstr_to_string("\x89\xf1\x91\x7a"); // 回想
    assert(kiwi_prepare(9, s_imp, f_echo, true));
    struct channel *ch9 = id_pool_get(&sounds, 9);
    assert(ch9 && ch9->pcm_buf);
    assert(kiwi_length(9) >= 360);
    float echo_l = 0, echo_r = 0;
    for (uint_least32_t i = 4410; i < 4700; i++)
        echo_l = fmaxf(echo_l, fabsf(ch9->pcm_buf->samples[i * 2u]));
    for (uint_least32_t i = 5292; i < 5600; i++)
        echo_r = fmaxf(echo_r, fabsf(ch9->pcm_buf->samples[i * 2u + 1u]));
    assert(echo_l > 0.3f && echo_r > 0.3f);

    // 7. Reverb (earlyReflection + multicomb + allpass): extends tail beyond dry clip
    struct string *f_rev = cstr_to_string("HallReverb");
    assert(kiwi_prepare(10, s_imp, f_rev, true));
    struct channel *ch10 = id_pool_get(&sounds, 10);
    assert(ch10 && ch10->pcm_buf);
    assert(ch10->pcm_buf->frames > 11025u);
    float rms10 = 0, peak10 = 0;
    pcm_stats(ch10->pcm_buf, &rms10, &peak10);
    assert(rms10 > 0.01f);

    // 8. Pitch dual ("怪物"): keeps duration and stays finite & audible
    struct string *f_mon = cstr_to_string("\x89\xf6\x95\xa8"); // 怪物
    assert(kiwi_prepare(11, s_1500, f_mon, true));
    struct channel *ch11 = id_pool_get(&sounds, 11);
    assert(ch11 && ch11->pcm_buf);
    assert(kiwi_length(11) >= 490 && kiwi_length(11) <= 510);
    float rms11 = 0, peak11 = 0;
    pcm_stats(ch11->pcm_buf, &rms11, &peak11);
    assert(rms11 > 0.1f);

    // 9. PlaySe v14 3-arg overload applies filter and renders audible PCM
    assert(kiwi_play_se_v14(0, s_1500, f_fast));
    struct effect *eff0 = id_pool_get(&effects, 0);
    assert(eff0 && eff0->voices && eff0->voices->channel && eff0->voices->channel->pcm_buf == ch2->pcm_buf);
    float out[CHUNK_SIZE * 2];
    float mix_peak = 0.0f;
    for (int chunk = 0; chunk < 3; chunk++) {
        audio_callback(NULL, (Uint8 *)out, sizeof(out));
        for (int i = 0; i < CHUNK_SIZE * 2; i++)
            mix_peak = fmaxf(mix_peak, fabsf(out[i]));
    }
    assert(mix_peak > 0.01f);

    // 10. Unknown preset falls back gracefully to unfiltered audio
    struct string *f_unk = cstr_to_string("NoSuchPreset");
    assert(kiwi_prepare(12, s_1500, f_unk, true));
    struct channel *ch12 = id_pool_get(&sounds, 12);
    assert(ch12 && !ch12->pcm_buf);
    assert(kiwi_length(12) == base_ms);

    // 11. Quicksave v2 roundtrip preserves filtered sound length + filter preset!
    size_t qs_len = 0;
    uint8_t *qs = kiwi_v12_quicksave_sounds(&qs_len);
    assert(qs && qs_len > 8);
    int32_t ver = 0;
    memcpy(&ver, qs, 4);
    assert(ver == 2);
    assert(kiwi_v12_quickload_sounds(qs, qs_len));
    assert(kiwi_length(2) == fast_ms);
    assert(kiwi_length(1) == base_ms);
    free(qs);

    // 12. Unfiltered-only quicksave still emits v1 for backward compatibility!
    for (int id = 2; id <= 12; id++)
        kiwi_unprepare(id);
    uint8_t *qs1 = kiwi_v12_quicksave_sounds(&qs_len);
    assert(qs1 && qs_len > 8);
    memcpy(&ver, qs1, 4);
    assert(ver == 1);
    assert(kiwi_v12_quickload_sounds(qs1, qs_len));
    assert(kiwi_length(1) == base_ms);
    free(qs1);

    // 13. Optional retail Evenicle2EX.ex smoke test (all presets in EX tree)
    if (argc >= 4) {
        free(config.ex_path);
        config.ex_path = strdup(argv[3]);
        kiwi_filter_clear_state();
        kiwi_filter_ensure_loaded();
        assert(kiwi_filter_root && !kiwi_filter_root->is_leaf && kiwi_filter_root->nr_children >= 10);
        for (unsigned i = 0; i < kiwi_filter_root->nr_children; i++) {
            struct ex_tree *child = &kiwi_filter_root->children[i];
            if (!child->name || child->name->size <= 0)
                continue;
            assert(kiwi_prepare(100 + (int)i, s_1500, child->name, true));
            struct channel *ch = id_pool_get(&sounds, 100 + (int)i);
            assert(ch && ch->pcm_buf && ch->pcm_buf->frames > 0);
            float r = 0, p = 0;
            pcm_stats(ch->pcm_buf, &r, &p);
            assert(r > 1e-4f);
        }
        printf("RETAIL_PRESETS_OK:%u\n", kiwi_filter_root->nr_children);
    }

    kiwi_fini();
    free_string(s_1500); free_string(s_100); free_string(s_imp);
    free_string(f_fast); free_string(f_xfast); free_string(f_spd);
    free_string(f_phone); free_string(f_lhl); free_string(f_echo);
    free_string(f_rev); free_string(f_mon); free_string(f_unk);
    free(config.ex_path);
    puts("KIWI_SOUND_FILTERS_OK");
    return 0;
}
'''


class KiwiSoundFilterTest(unittest.TestCase):
    def test_all_sound_filter_primitives_and_cache_and_quicksave(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ex_path = tmp / "filters.ex"
            ex_path.write_bytes(_build_filter_ex(enc="cp932", root_name="Ｅ＿音声加工"))
            _tone_wav(tmp / "tone1500.wav", 1500.0)
            _tone_wav(tmp / "tone100.wav", 100.0)
            _impulse_wav(tmp / "impulse.wav")

            exe = compile_probe(tmp, HARNESS, [*LIBSYS4_CORE, ROOT / "src" / "id_pool.c"], ["-lm", "-lsndfile", "-lz"])
            args = [str(tmp), str(ex_path)]
            retail_ex = Path("/tmp/ah-inspect/evenicle2/Evenicle2EX.ex")
            if retail_ex.is_file():
                args.append(str(retail_ex))
            out = run_probe_binary(exe, args)
            self.assertIn("KIWI_SOUND_FILTERS_OK", out)
            if retail_ex.is_file():
                self.assertIn("RETAIL_PRESETS_OK:15", out)

    def test_gbk_chinese_filter_tree_alias(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ex_path = tmp / "filters_cn.ex"
            ex_path.write_bytes(_build_filter_ex(enc="gbk", root_name="Ｅ＿声音加工"))
            _tone_wav(tmp / "tone1500.wav", 1500.0)

            probe = r'''
#include <assert.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <SDL.h>
#include "xsystem4.h"
#include "asset_manager.h"
#include "audio.h"
#include "id_pool.h"
#include "mixer.h"
#include "system4/archive.h"
#include "system4/file.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "hll/hll.h"
struct config config;
struct ain *ain;
bool game_rance10, game_dohnadohna, game_evenicle2, game_rance03, game_ixseal, game_okusama, game_haharanman, game_night_remaster, game_evenicle_mg;
static const char *dir_path;
int SDL_InitSubSystem(Uint32 flags) { return 0; }
SDL_AudioDeviceID SDL_OpenAudioDevice(const char *d, int c, const SDL_AudioSpec *w, SDL_AudioSpec *h, int a) { *h = *w; return 2; }
void SDL_PauseAudioDevice(SDL_AudioDeviceID d, int p) {}
void SDL_CloseAudioDevice(SDL_AudioDeviceID d) {}
void SDL_LockAudioDevice(SDL_AudioDeviceID d) {}
void SDL_UnlockAudioDevice(SDL_AudioDeviceID d) {}
const char *SDL_GetError(void) { return ""; }
Uint32 SDL_GetTicks(void) { return 0; }
bool asset_exists_by_name(enum asset_type t, const char *n, int *id) { return false; }
bool asset_supports_name(enum asset_type t) { return false; }
struct archive_data *asset_get_by_name(enum asset_type t, const char *n, int *id) { return NULL; }
void asset_foreach_file(enum asset_type t, void (*cb)(struct archive_data*, void*), void *u) {}
const char *display_utf0(const char *s) { return s; }
const char *display_sjis0(const char *s) { return s; }
char *gamedir_path(const char *n) { char *o = malloc(strlen(dir_path)+strlen(n)+2); sprintf(o, "%s/%s", dir_path, n); return o; }
char *gamedir_path_icase(const char *n) { return gamedir_path(n); }
void static_library_replace(struct static_library *l, const char *n, void *f) {}
#include "audio_mixer.c"
#include "audio.c"
#include "hll/KiwiSoundEngine_v12.c"
int main(int argc, char **argv) {
    dir_path = argv[1];
    config.ex_path = strdup(argv[2]);
    game_evenicle2 = true;
    kiwi_prelink();
    kiwi_init();
    struct string *s = cstr_to_string("tone1500.wav");
    struct string *f = cstr_to_string("SpeedDouble");
    assert(kiwi_prepare(1, s, f, true));
    int ms = kiwi_length(1);
    assert(ms >= 245 && ms <= 255);
    kiwi_fini();
    free_string(s); free_string(f); free(config.ex_path);
    puts("GBK_FILTER_OK");
    return 0;
}
'''
            exe = compile_probe(tmp, probe, [*LIBSYS4_CORE, ROOT / "src" / "id_pool.c"], ["-lm", "-lsndfile", "-lz"])
            out = run_probe_binary(exe, [str(tmp), str(ex_path)])
            self.assertIn("GBK_FILTER_OK", out)


if __name__ == "__main__":
    unittest.main()
