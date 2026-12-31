"""Sprite texts of System 3.9 start at the top of the character cell, whatever the font reserves above it.

CJK fallback fonts (HanaMinA, used for the Chinese versions) add room above the glyphs. The line then
sat 3 pixels too low at size 16: below the selection bar, and cut off in a text CG, whose height is the size.
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SACT = ROOT / "xsystem35/modules/SACT"

HARNESS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include "sdl_compat.h"
#include "font.h"

enum { OVERHANG = 3 };
/* A glyph of the size of the text, below the room that the font reserves. */
SDL_Surface *font_render_text(FontSpec spec, const char *text, SDL_Color color, bool antialias) {
	(void)text; (void)color; (void)antialias;
	SDL_Surface *sf = SDL_CreateRGBSurfaceWithFormat(0, 10, spec.size + OVERHANG + 2, 32, SDL_PIXELFORMAT_ARGB8888);
	SDL_FillRect(sf, &(SDL_Rect){0, OVERHANG, 10, spec.size}, 0xffffffff);
	return sf;
}
int font_cell_overhang(FontSpec spec) { (void)spec; return OVERHANG; }
int font_get_user_letter_spacing(void) { return FONT_USER_LETTER_SPACING_DEFAULT; }
void font_measure_text(FontSpec spec, const char *text, int len, bool aa, int *w, int *h) {
	(void)spec; (void)text; (void)len; (void)aa; (void)w; (void)h;
}
static char *toUTF8(const char *s) { return strdup(s); }
static SDL_Surface *ags_drawStringToSurface(const char *s, int r, int g, int b, FontSpec font) {
	(void)r; (void)g; (void)b; return font_render_text(font, s, (SDL_Color){0}, true);
}
@SOURCE@
static bool ink(SDL_Surface *sf, int y) { return ((Uint32 *)((char *)sf->pixels + y * sf->pitch))[1] != 0; }

int main(void) {
	SDL_Surface *line = SDL_CreateRGBSurfaceWithFormat(0, 100, 40, 32, SDL_PIXELFORMAT_ARGB8888);
	dt_setfont(FONT_GOTHIC, 16);
	assert(dt_drawtext_col(line, 0, 10, "x", 255, 255, 255) == 10);
	assert(!ink(line, 9) && ink(line, 10) && ink(line, 25) && !ink(line, 26));

	FontSpec spec = { .type = FONT_GOTHIC, .weight = FONT_WEIGHT_BOLD, .size = 16 };
	SDL_Surface *cg = text_cell(ags_drawStringToSurface("x", 0, 0, 0, spec), spec);
	assert(cg->h == 16 && ink(cg, 0) && ink(cg, 15));
	return 0;
}
"""


class SactTextPositionTest(unittest.TestCase):
    def test_text_starts_at_the_cell_top(self):
        drawtext = (SACT / "drawtext.c").read_text(encoding="utf-8")
        drawtext = re.sub(r'^#include ".*\n', "", drawtext, flags=re.M)
        cg = (SACT / "sactcg.c").read_text(encoding="utf-8")
        cell = re.search(r"^static SDL_Surface \*text_cell\(.*?^}", cg, re.M | re.S).group(0)
        for name in ("scg_create_text", "scg_create_textnum"):
            body = re.search(rf"^void {name}\(.*?^}}", cg, re.M | re.S).group(0)
            self.assertIn("text_cell(glyph, spec)", body)
        sdl = subprocess.check_output(["pkg-config", "--cflags", "--libs", "sdl2"], text=True).split()
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "config.h").write_text("#define XSYSTEM35_SDL_VERSION 2\n")
            Path(tmp, "text.c").write_text(HARNESS.replace("@SOURCE@", drawtext + cell))
            src = ROOT / "xsystem35/src"
            subprocess.run(["cc", "-g", "-Wall", f"-I{tmp}", f"-I{src}", f"{tmp}/text.c", str(src / "sdl_compat.c"),
                            *sdl, "-o", f"{tmp}/text"], check=True)
            subprocess.run([f"{tmp}/text"], check=True, env={"SDL_VIDEODRIVER": "dummy"})


if __name__ == "__main__":
    unittest.main()
