import json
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


class TestRance123ClassicModifierRegressions(unittest.TestCase):
    def test_rance123_classic_modifier_c_behavior(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            stub_inc = tmp_path / "stubs"
            stub_inc.mkdir()
            (stub_inc / "config.h").write_text('#define VERSION "test"\n', encoding="utf-8")

            harness = tmp_path / "harness.c"
            harness.write_text(r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define XSYSTEM35_SDL_VERSION 2
#include <SDL.h>

#include "portab.h"
#include "ald_manager.h"
#include "nact.h"
#include "variable.h"
#include "cJSON.h"
#include "escalayer_modifier.h"

/* Minimal xsystem35 runtime stubs */
NACTINFO nact_storage;
NACTINFO *nact = &nact_storage;
vmvar_t sysVar[SYSVAR_MAX];
struct VarPage varPage[256];

bool ald_exists(DRIFILETYPE type, int no) { (void)type; (void)no; return false; }
dridata *ald_getdata(DRIFILETYPE type, int no) { (void)type; (void)no; return NULL; }
void ald_freedata(dridata *data) { (void)data; }

void sys_message(int lv, char *format, ...) { (void)lv; (void)format; }
void nact_quit(bool restart) { (void)restart; }
void gfx_android_wake_idle(void) {}
void xsystem35_set_letter_spacing(int pct) { (void)pct; }
void xsystem35_set_line_spacing(int pct) { (void)pct; }
void xsystem35_set_overflow_guard(bool enabled) { (void)enabled; }
void xsystem35_set_ai_enabled(bool enabled, bool prefetch) { (void)enabled; (void)prefetch; }
void xsystem35_set_text_capture_enabled(bool enabled) { (void)enabled; }

const char *v_name(int no) { (void)no; return NULL; }
vmvar_t *v_ref_indexed(int var, int index, struct VarRef *ref) { (void)var; (void)index; (void)ref; return NULL; }
int v_boundPage(int var) { (void)var; return 0; }
int v_boundSliceSize(const struct VarRef *ref) { (void)ref; return 0; }
uint8_t *gbk2utf(const uint8_t *src) { (void)src; return NULL; }
uint8_t *sjis2utf(const uint8_t *src) { (void)src; return NULL; }
uint8_t *utf2gbk(const uint8_t *src) { (void)src; return NULL; }

static void setup_game(const char *sco_name, const char *env_game) {
    escalayer_modifier_reset(false);
    memset(&nact_storage, 0, sizeof(nact_storage));
    memset(sysVar, 0, sizeof(sysVar));
    memset(varPage, 0, sizeof(varPage));
    if (sco_name) {
        nact->files.cnt[DRIFILE_SCO] = 1;
        nact->files.game_fname[DRIFILE_SCO][0] = (char *)sco_name;
    }
    if (env_game)
        setenv("XSYSTEM35_MODIFIER_GAME", env_game, 1);
    else
        unsetenv("XSYSTEM35_MODIFIER_GAME");
    unsetenv("XSYSTEM35_MODIFIER_LOCKS");
    escalayer_modifier_reset(true);
}

static void tick_action(const char *action) {
    xsystem35_modifier_apply_action(action);
    escalayer_modifier_tick();
}

static int json_int(const char *json, const char *key) {
    cJSON *root = cJSON_Parse(json);
    assert(root != NULL);
    cJSON *item = cJSON_GetObjectItemCaseSensitive(root, key);
    assert(item != NULL && cJSON_IsNumber(item));
    int val = item->valueint;
    cJSON_Delete(root);
    return val;
}

int main(void) {
    /* ==== 1. Rance I Classic (RANCESA.ALD) ==== */
    setup_game("RANCESA.ALD", NULL);
    assert(strcmp(xsystem35_modifier_current_game(), "rance1classic") == 0);

    /* Title screen guard: MaxHP == 0 prevents modifying uninitialized state */
    xsystem35_modifier_set_locks(0x7);
    escalayer_modifier_tick();
    tick_action("r1c_gold_add=10000");
    assert(sysVar[29] == 0);
    assert(sysVar[21] == 0);
    xsystem35_modifier_set_locks(0);
    escalayer_modifier_tick();

    /* In-game state (matches RANCESA.ALD p000 init) */
    sysVar[21] = 8;   /* HP */
    sysVar[22] = 20;  /* MaxHP */
    sysVar[23] = 1;   /* MP */
    sysVar[24] = 5;   /* MaxMP */
    sysVar[25] = 13;  /* Hit */
    sysVar[26] = 13;  /* Eva */
    sysVar[27] = 3;   /* Lv = 3 + 10 = 13 */
    sysVar[28] = 50;  /* EXP */
    sysVar[29] = 120; /* GOLD */
    sysVar[36] = 45;  /* Enemy HP */

    tick_action("r1c_heal");
    assert(sysVar[21] == 20 && sysVar[23] == 5);
    tick_action("r1c_gold_add=10000");
    assert(sysVar[29] == 10120);
    tick_action("r1c_enemy_onehit");
    assert(sysVar[36] == 1);
    tick_action("r1c_exp_add=5000");
    assert(sysVar[28] == 5050);

    char *st1 = xsystem35_modifier_live_state();
    assert(json_int(st1, "hp") == 20);
    assert(json_int(st1, "hpMax") == 20);
    assert(json_int(st1, "mp") == 5);
    assert(json_int(st1, "gold") == 10120);
    assert(json_int(st1, "lv") == 13);
    assert(json_int(st1, "enemyHp") == 1);
    free(st1);

    /* Locks: HP/MP full, enemy 1 HP, infinite gold */
    sysVar[21] = 3; sysVar[23] = 0; sysVar[36] = 90; sysVar[29] = 100;
    xsystem35_modifier_set_locks(0x7);
    escalayer_modifier_tick();
    assert(sysVar[21] == 20 && sysVar[23] == 5 && sysVar[36] == 1 && sysVar[29] == 50000);
    xsystem35_modifier_set_locks(0);

    tick_action("r1c_gold_max");
    assert(sysVar[29] == 60000);
    tick_action("r1c_stats_boost");
    assert(sysVar[22] == 999 && sysVar[21] == 999 && sysVar[24] == 99 && sysVar[23] == 99);
    assert(sysVar[25] == 250 && sysVar[26] == 250);

    /* ==== 2. Rance II Classic (RANCE2SA.ALD) ==== */
    setup_game("RANCE2SA.ALD", NULL);
    assert(strcmp(xsystem35_modifier_current_game(), "rance2classic") == 0);

    /* Initialize Rance (97), Sill (115), Maria (133), Milli (151), Bard (169) */
    sysVar[20] = 1; /* Rance/Sill stage */
    sysVar[94] = 200;  /* Rance party GOLD */
    sysVar[198] = 50;  /* Maria/Milli party GOLD */
    sysVar[97] = 10; sysVar[98] = 28; sysVar[99] = 20; sysVar[100] = 100; sysVar[107] = 0; sysVar[108] = 10;
    sysVar[115] = 5; sysVar[116] = 15; sysVar[117] = 10; sysVar[118] = 80; sysVar[125] = 0; sysVar[126] = 10;
    sysVar[133] = 12; sysVar[134] = 40; sysVar[135] = 15; sysVar[136] = 90; sysVar[143] = 0;
    sysVar[151] = 20; sysVar[152] = 45; sysVar[153] = 30; sysVar[154] = 100; sysVar[161] = 0;
    sysVar[169] = 25; sysVar[170] = 50; sysVar[171] = 40; sysVar[172] = 110; sysVar[179] = 0;
    sysVar[221] = 300; /* Enemy HP */

    tick_action("r2c_heal");
    assert(sysVar[97] == 28 && sysVar[99] == 100);
    assert(sysVar[115] == 15 && sysVar[117] == 80);
    assert(sysVar[133] == 40 && sysVar[135] == 90);
    assert(sysVar[151] == 45 && sysVar[153] == 100);
    assert(sysVar[169] == 50 && sysVar[171] == 110);

    tick_action("r2c_gold_add=10000");
    assert(sysVar[94] == 10200 && sysVar[198] == 10050);

    /* Verify live state switches reported gold for Maria/Milli stage (V[20]==2) */
    char *st2a = xsystem35_modifier_live_state();
    assert(json_int(st2a, "gold") == 10200);
    free(st2a);
    sysVar[20] = 2;
    char *st2b = xsystem35_modifier_live_state();
    assert(json_int(st2b, "gold") == 10050);
    free(st2b);

    tick_action("r2c_enemy_onehit");
    assert(sysVar[221] == 1);
    tick_action("r2c_exp_add=5000");
    assert(sysVar[107] == 5000 && sysVar[125] == 5000 && sysVar[143] == 5000 &&
           sysVar[161] == 5000 && sysVar[179] == 5000);
    tick_action("r2c_stats_boost");
    assert(sysVar[98] == 999 && sysVar[101] == 250 && sysVar[106] == 250);

    /* ==== 3. Rance III Classic (RANCE3SA.ALD) ==== */
    setup_game("RANCE3SA.ALD", NULL);
    assert(strcmp(xsystem35_modifier_current_game(), "rance3classic") == 0);

    sysVar[93] = 256; /* GOLD */
    sysVar[94] = 1;   /* Sill in party */
    sysVar[95] = 20; sysVar[96] = 70; sysVar[97] = 10; sysVar[98] = 90; sysVar[99] = 0; sysVar[100] = 10;
    sysVar[107] = 5; sysVar[108] = 34; sysVar[109] = 5; sysVar[110] = 90; sysVar[111] = 0; sysVar[112] = 10;
    /* Kanami joined (V[117]==1, LV=25 -> MaxHP=25*3+20=95, MaxSP=25*15+50=425) */
    sysVar[117] = 1; sysVar[119] = 10; sysVar[120] = 50; sysVar[121] = 0; sysVar[122] = 25;
    /* Shizuka NOT joined (V[132]==0) must remain untouched! */
    sysVar[132] = 0; sysVar[134] = 10; sysVar[135] = 20; sysVar[136] = 0; sysVar[137] = 35;
    /* Active enemy HP=800, MaxHP=1000 */
    sysVar[270] = 800; sysVar[271] = 1000;

    tick_action("r3c_heal");
    assert(sysVar[95] == 70 && sysVar[97] == 90);
    assert(sysVar[107] == 34 && sysVar[109] == 90);
    assert(sysVar[119] == 95 && sysVar[120] == 425);
    assert(sysVar[134] == 10 && sysVar[135] == 20); /* Unjoined Shizuka untouched */

    tick_action("r3c_gold_add=10000");
    assert(sysVar[93] == 10256);
    tick_action("r3c_enemy_onehit");
    assert(sysVar[270] == 1);
    tick_action("r3c_exp_add=5000");
    assert(sysVar[99] == 5000 && sysVar[111] == 5000 && sysVar[121] == 5000 && sysVar[136] == 0);

    /* Enemy onehit guard: if V[270] > V[271] (not a valid battle), do not touch */
    sysVar[270] = 500; sysVar[271] = 100;
    tick_action("r3c_enemy_onehit");
    assert(sysVar[270] == 500);

    /* Stats boost raises active party LVs and refills formula-based HP/SP */
    tick_action("r3c_stats_boost");
    assert(sysVar[96] == 999 && sysVar[95] == 999 && sysVar[100] == 50);
    assert(sysVar[108] == 999 && sysVar[107] == 999 && sysVar[112] == 50);
    assert(sysVar[122] == 50 && sysVar[119] == 50 * 3 + 20 && sysVar[120] == 50 * 15 + 50);
    assert(sysVar[137] == 35); /* Unjoined Shizuka untouched */

    /* ==== 4. Negative / env-hint detection checks ==== */
    setup_game("UNKNOWN.ALD", "rance1classic");
    assert(strcmp(xsystem35_modifier_current_game(), "rance1classic") == 0);
    setup_game("RANCE4SA.ALD", NULL);
    assert(strcmp(xsystem35_modifier_current_game(), "rance04") == 0);

    escalayer_modifier_reset(false);
    puts("RANCE123_MODIFIER_OK");
    return 0;
}
''', encoding="utf-8")

            sdl_cflags = subprocess.check_output(
                ["pkg-config", "--cflags", "sdl2"], text=True
            ).split()
            sdl_libs = subprocess.check_output(
                ["pkg-config", "--libs", "sdl2"], text=True
            ).split()
            exe = tmp_path / "test_r123_mod"
            cmd = [
                _compiler(),
                "-O1",
                "-g",
                "-Wall",
                "-Wextra",
                "-Wno-unused-parameter",
                "-Wno-pointer-sign",
                "-DXSYSTEM35_SDL_VERSION=2",
                "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer",
                f"-I{stub_inc}",
                f"-I{XSYS35 / 'src'}",
                *sdl_cflags,
                str(harness),
                str(XSYS35 / "src/escalayer_modifier.c"),
                str(XSYS35 / "src/cJSON.c"),
                *sdl_libs,
                "-lpthread",
                "-lm",
                "-o",
                str(exe),
            ]
            subprocess.check_call(cmd)
            out = subprocess.check_output([str(exe)], text=True)
            self.assertEqual(out.strip(), "RANCE123_MODIFIER_OK")

    def test_cross_platform_catalog_consistency(self):
        linux_cat = json.loads(
            (REPO_ROOT / "linux-desktop/data/modifier-catalog.json").read_text(encoding="utf-8")
        )
        linux_ids = {g["id"]: g for g in linux_cat["games"]}
        for gid, prefix in (("rance1classic", "r1c"), ("rance2classic", "r2c"), ("rance3classic", "r3c")):
            self.assertIn(gid, linux_ids)
            entry = linux_ids[gid]
            self.assertEqual(entry["engine"], "system35")
            actions = [a["system35"] for a in entry["actions"]]
            self.assertIn(f"{prefix}_heal", actions)
            self.assertIn(f"{prefix}_gold_add=10000", actions)

        web_js = (REPO_ROOT / "web/js/modifier_catalog.js").read_text(encoding="utf-8")
        for gid in ("rance1classic", "rance2classic", "rance3classic"):
            self.assertIn(f'"{gid}":', web_js)

        ohos_ets = (REPO_ROOT / "ohos/entry/src/main/ets/overlay/ModifierCatalog.ets").read_text(encoding="utf-8")
        for gid in ("rance1classic", "rance2classic", "rance3classic"):
            self.assertIn(f"'{gid}'", ohos_ets)


if __name__ == "__main__":
    unittest.main()
