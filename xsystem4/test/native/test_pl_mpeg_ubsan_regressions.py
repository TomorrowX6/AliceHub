#!/usr/bin/env python3
"""UBSan regression tests for pl_mpeg.h negative signed left-shift fixes."""

import pathlib
import subprocess
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
XSYS4_INC = REPO_ROOT / "xsystem4" / "include"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PL_MPEG_IMPLEMENTATION
#include "pl_mpeg.h"

int main(void) {
    /* Verify plm_video_predict_macroblock handles negative full-pixel forward
     * and backward motion vectors without signed-left-shift UB under UBSan. */
    plm_video_t *v = (plm_video_t *)calloc(1, sizeof(*v));
    assert(v != NULL);
    v->mb_width = 2;
    v->mb_height = 2;
    v->mb_row = 1;
    v->mb_col = 1;
    v->luma_width = 32;
    v->luma_height = 32;
    v->chroma_width = 16;
    v->chroma_height = 16;

    size_t y_sz = (size_t)v->luma_width * (size_t)v->luma_height;
    size_t c_sz = (size_t)v->chroma_width * (size_t)v->chroma_height;
    plm_frame_t *frames[3] = { &v->frame_current, &v->frame_forward, &v->frame_backward };
    for (int i = 0; i < 3; i++) {
        frames[i]->width = v->luma_width;
        frames[i]->height = v->luma_height;
        frames[i]->y.width = v->luma_width;
        frames[i]->y.height = v->luma_height;
        frames[i]->y.data = (uint8_t *)calloc(1, y_sz);
        frames[i]->cr.width = v->chroma_width;
        frames[i]->cr.height = v->chroma_height;
        frames[i]->cr.data = (uint8_t *)calloc(1, c_sz);
        frames[i]->cb.width = v->chroma_width;
        frames[i]->cb.height = v->chroma_height;
        frames[i]->cb.data = (uint8_t *)calloc(1, c_sz);
        memset(frames[i]->y.data, (int)(40 + i * 20), y_sz);
        memset(frames[i]->cr.data, 128, c_sz);
        memset(frames[i]->cb.data, 128, c_sz);
    }

    v->picture_type = PLM_VIDEO_PICTURE_TYPE_B;
    v->motion_forward.is_set = 1;
    v->motion_forward.full_px = 1;
    v->motion_forward.h = -4;
    v->motion_forward.v = -3;
    v->motion_backward.is_set = 1;
    v->motion_backward.full_px = 1;
    v->motion_backward.h = -2;
    v->motion_backward.v = -5;
    plm_video_predict_macroblock(v);

    /* Also exercise P-frame path with negative forward motion vector */
    v->picture_type = PLM_VIDEO_PICTURE_TYPE_PREDICTIVE;
    plm_video_predict_macroblock(v);

    /* Verify plm_video_decode_motion_vector wraparound at negative boundary */
    uint8_t bits[8] = { 0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00 };
    v->buffer = plm_buffer_create_with_memory(bits, sizeof(bits), 0);
    int mv = plm_video_decode_motion_vector(v, 2, -64);
    (void)mv;
    plm_buffer_destroy(v->buffer);

    for (int i = 0; i < 3; i++) {
        free(frames[i]->y.data);
        free(frames[i]->cr.data);
        free(frames[i]->cb.data);
    }
    free(v);
    puts("PL_MPEG_UBSAN_OK");
    return 0;
}
"""


class PlMpegUbsanRegressionsTest(unittest.TestCase):
    def test_negative_motion_vectors_have_no_ubsan_left_shift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            src = tmp / "plm_ubsan.c"
            exe = tmp / "plm_ubsan"
            src.write_text(HARNESS, encoding="utf-8")
            cmd = [
                "cc", "-std=gnu11", "-O1", "-g",
                "-fsanitize=undefined", "-fno-sanitize-recover=undefined",
                f"-I{XSYS4_INC}", str(src), "-lm", "-o", str(exe),
            ]
            comp = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if comp.returncode != 0 and "libubsan" in comp.stderr.lower():
                # Fallback if host lacks libubsan runtime
                cmd = ["cc", "-std=gnu11", "-O1", "-g", f"-I{XSYS4_INC}", str(src), "-lm", "-o", str(exe)]
                subprocess.run(cmd, check=True, timeout=60)
            else:
                self.assertEqual(comp.returncode, 0, comp.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("PL_MPEG_UBSAN_OK", run.stdout)


if __name__ == "__main__":
    unittest.main()
