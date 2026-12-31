#!/usr/bin/env python3
"""Shifts that UBSan reported in real games: the opening of Sengoku Rance and the pictures of Daibanchou."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from test_vm_reign_regressions import ROOT, extract_function

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>

typedef struct { int *buffer; } plm_video_t;
#define PLM_VIDEO_MOTION 0
static int vlc, bits;
static int plm_buffer_read_vlc(int *b, int table) { (void)b; (void)table; return vlc; }
static int plm_buffer_read(int *b, int n) { (void)b; (void)n; return bits; }

FUNCS

int main(void)
{
    plm_video_t v = { 0 };
    /* A vector below -16 * 2^r_size wraps around, as one above the range does. */
    vlc = -3;
    assert(plm_video_decode_motion_vector(&v, 0, -15) == 14);
    assert(plm_video_decode_motion_vector(&v, 0, -5) == -8);
    vlc = -2; bits = 1;
    assert(plm_video_decode_motion_vector(&v, 1, -31) == 29);
    vlc = 3;
    assert(plm_video_decode_motion_vector(&v, 0, 15) == -14);

    /* An alpha of 128 and more reaches the sign bit. */
    assert(RGB565to8888(0xffff, 159) == 0x9fffffffu);
    assert(RGB565to8888(0xf800, 255) == 0xff0000ffu);
    return 0;
}
"""


def definition(path, head):
    """extract_function would find the declaration, which comes first in this header."""
    source = (ROOT / path).read_text(encoding="utf-8")
    start = source.index(head)
    return source[start:source.index("\n}\n", start) + 3]


class UndefinedShiftTests(unittest.TestCase):
    def test_motion_vectors_and_alpha(self):
        functions = "\n".join((
            definition("include/pl_mpeg.h", "int plm_video_decode_motion_vector(plm_video_t *self, int r_size, int motion) {"),
            extract_function("subprojects/libsys4/src/pms.c", "RGB565to8888")))
        with tempfile.TemporaryDirectory() as tmp:
            source, binary = Path(tmp) / "shift.c", Path(tmp) / "shift"
            source.write_text(HARNESS.replace("FUNCS", functions), encoding="utf-8")
            subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-fsanitize=undefined", "-fno-sanitize-recover=all",
                            str(source), "-o", str(binary)], check=True)
            subprocess.run([str(binary)], check=True)


if __name__ == "__main__":
    unittest.main()
