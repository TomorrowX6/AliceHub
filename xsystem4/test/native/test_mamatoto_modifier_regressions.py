"""Native ASan+UBSan regression tests for Mamatoto ~a record of war~ (System 3.5) modifier.

Verifies engine detection (UTF-8 JP, CP932 JP, EN, CN, env hint), pre-init / unallocated-array
safety, Heart HP + deployed ally healing, Enemy 1 HP (skipping obstacles/objects/scripted 65535
invincible boss), Gold/EXP/Items/Cards/Stats boost actions, live state JSON, and cross-platform
catalog consistency.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
XSYS35 = REPO_ROOT / "xsystem35"


def _compiler() -> str:
    return os.environ.get("CC") or shutil.which("clang") or shutil.which("gcc") or "cc"


class TestMamatotoModifier(unittest.TestCase):
    def test_mamatoto_modifier_native_asan(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            stub_inc = tmp_path / "inc"
            stub_inc.mkdir()
            (stub_inc / "config.h").write_text("#define XSYSTEM35_SDL_VERSION 2\n", encoding="utf-8")

            harness = tmp_path / "harness.c"
            harness.write_text(r'''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "nact.h"
#include "variable.h"
#include "escalayer_modifier.h"

NACTINFO nact_data;
NACTINFO *nact = &nact_data;

void nact_quit(bool restart) { (void)restart; }
void sys_error(char *format, ...) { (void)format; exit(1); }
void sys_message(int level, char *format, ...) { (void)level; (void)format; }
bool ald_exists(DRIFILETYPE type, int no) { (void)type; (void)no; return false; }
dridata *ald_getdata(DRIFILETYPE type, int no) { (void)type; (void)no; return NULL; }
void ald_freedata(dridata *data) { (void)data; }

static void setup_game(const char *sco_name, const char *env_hint) {
    v_reset();
    memset(&nact_data, 0, sizeof(nact_data));
    if (sco_name) {
        nact_data.files.cnt[DRIFILE_SCO] = 1;
        nact_data.files.game_fname[DRIFILE_SCO][0] = (char *)sco_name;
    }
    if (env_hint)
        setenv("XSYSTEM35_MODIFIER_GAME", env_hint, 1);
    else
        unsetenv("XSYSTEM35_MODIFIER_GAME");
    escalayer_modifier_reset(true);
    escalayer_modifier_tick();
}

static void tick_action(const char *act) {
    xsystem35_modifier_apply_action(act);
    escalayer_modifier_tick();
}

static void set_arr(int var, int idx, vmvar_t val) {
    struct VarRef ref;
    vmvar_t *p = v_ref_indexed(var, idx, &ref);
    assert(p != NULL);
    *p = val;
}

static vmvar_t get_arr(int var, int idx) {
    struct VarRef ref;
    vmvar_t *p = v_ref_indexed(var, idx, &ref);
    assert(p != NULL);
    return *p;
}

static void bind_mamatoto_pages(void) {
    sysVar[34] = 5;
    sysVar[35] = 30;
    sysVar[36] = 30;
    sysVar[37] = 80;
    sysVar[38] = 30;

    /* Cards (page 8, size 360) & Items (page 11, size 40) */
    assert(v_allocatePage(8, 360, true));
    assert(v_allocatePage(11, 40, true));
    assert(v_bindArray(52, &sysVar[41], 0, 8));
    assert(v_bindArray(55, &sysVar[41], 0, 11));

    /* Roster pages 50..66 (size 35) bound to V[61..77] */
    for (int p = 50; p <= 66; p++) {
        assert(v_allocatePage(p, 35, true));
        assert(v_bindArray(61 + (p - 50), &sysVar[42], 0, p));
    }

    /* Battlefield pages 100..126 (size 140) bound to V[98..118], V[122..127] */
    for (int p = 100; p <= 120; p++) {
        assert(v_allocatePage(p, 140, true));
        assert(v_bindArray(98 + (p - 100), &sysVar[44], 0, p));
    }
    for (int p = 121; p <= 126; p++) {
        assert(v_allocatePage(p, 140, true));
        assert(v_bindArray(122 + (p - 121), &sysVar[44], 0, p));
    }
}

int main(void) {
    v_init();

    /* ==== 1. Detection checks (JP UTF-8, JP CP932, EN, CN, env hint) ==== */
    setup_game("ママトトSA.ALD", NULL);
    assert(strcmp(xsystem35_modifier_current_game(), "mamatoto") == 0);

    setup_game("\x83\x7d\x83\x7d\x83\x67\x83\x67SA.ALD", NULL);
    assert(strcmp(xsystem35_modifier_current_game(), "mamatoto") == 0);

    setup_game("MAMATOTOSA.ALD", NULL);
    assert(strcmp(xsystem35_modifier_current_game(), "mamatoto") == 0);

    setup_game("妈妈托托SA.ALD", NULL);
    assert(strcmp(xsystem35_modifier_current_game(), "mamatoto") == 0);

    setup_game("UNKNOWN.ALD", "mamatoto");
    assert(strcmp(xsystem35_modifier_current_game(), "mamatoto") == 0);

    /* ==== 2. Pre-init / unallocated-array safety (V[162] == 0) ==== */
    setup_game("ママトトSA.ALD", NULL);
    sysVar[129] = 123;
    sysVar[161] = 0;
    sysVar[162] = 0;
    xsystem35_modifier_set_locks(0x7);
    escalayer_modifier_tick();
    tick_action("mm_gold_add=10000");
    tick_action("mm_gold_max");
    tick_action("mm_heal");
    tick_action("mm_enemy_onehit");
    tick_action("mm_exp_add=5000");
    tick_action("mm_items_max");
    tick_action("mm_cards_max");
    tick_action("mm_stats_boost");
    assert(sysVar[129] == 123);
    assert(sysVar[161] == 0 && sysVar[162] == 0);
    xsystem35_modifier_set_locks(0);
    escalayer_modifier_tick();

    /* ==== 3. Full active battle + roster state ==== */
    setup_game("ママトトSA.ALD", NULL);
    bind_mamatoto_pages();

    sysVar[128] = 4;    /* Chapter 4 */
    sysVar[129] = 2500; /* GOLD */
    sysVar[161] = 40;   /* Heart HP */
    sysVar[162] = 200;  /* Heart Max HP */

    /* Roster: slot 5 recruited general (350), slot 6 Nanas/special (380), slot 7 empty */
    set_arr(61, 5, 350); set_arr(62, 5, 3); set_arr(64, 5, 100); set_arr(71, 5, 50);
    set_arr(61, 6, 380); set_arr(62, 6, 1); set_arr(64, 6, 0);   set_arr(71, 6, 0);
    set_arr(61, 7, 0);   set_arr(62, 7, 0); set_arr(64, 7, 0);   set_arr(71, 7, 0);

    /* Battlefield objects (0..29): must never be touched by enemy 1 HP */
    set_arr(98, 0, 6); set_arr(99, 0, 5); set_arr(101, 0, 50); set_arr(102, 0, 50);
    set_arr(98, 1, 7); set_arr(99, 1, 2); set_arr(101, 1, 1);  set_arr(102, 1, 1);

    /* Battlefield enemies (30..109) */
    set_arr(98, 30, 4); set_arr(99, 30, 505); set_arr(101, 30, 120);   set_arr(102, 30, 120);
    set_arr(98, 31, 3); set_arr(99, 31, 355); set_arr(101, 31, 450);   set_arr(102, 31, 500);
    /* Scripted invincible event boss (MaxHP == 65535): must be skipped */
    set_arr(98, 32, 3); set_arr(99, 32, 369); set_arr(101, 32, 65535); set_arr(102, 32, 65535);
    /* Dead enemy (HP == 0): must stay 0 */
    set_arr(98, 33, 4); set_arr(99, 33, 510); set_arr(101, 33, 0);     set_arr(102, 33, 80);

    /* Battlefield allies (110..139) */
    /* Slot 110: alive named general (physical) */
    set_arr(98, 110, 1); set_arr(99, 110, 350); set_arr(100, 110, 3);
    set_arr(101, 110, 30); set_arr(102, 110, 120); set_arr(103, 110, 100);
    set_arr(105, 110, 25); set_arr(106, 110, 15); set_arr(107, 110, 0); set_arr(108, 110, 10);
    set_arr(127, 110, 40);
    /* Slot 111: alive mage kid */
    set_arr(98, 111, 2); set_arr(99, 111, 305); set_arr(100, 111, 2);
    set_arr(101, 111, 15); set_arr(102, 111, 60); set_arr(103, 111, 0);
    set_arr(105, 111, 0);  set_arr(106, 111, 8);  set_arr(107, 111, 35); set_arr(108, 111, 12);
    set_arr(127, 111, 0);
    /* Slot 112: dead ally (HP == 0) must NOT be revived */
    set_arr(98, 112, 2); set_arr(99, 112, 301); set_arr(100, 112, 1);
    set_arr(101, 112, 0);  set_arr(102, 112, 50);

    /* Live state check before modifications */
    char *js = xsystem35_modifier_live_state();
    assert(js && strstr(js, "\"game\":\"mamatoto\""));
    assert(strstr(js, "\"heartHp\":40") && strstr(js, "\"heartHpMax\":200"));
    assert(strstr(js, "\"hp\":30") && strstr(js, "\"hpMax\":120"));
    assert(strstr(js, "\"gold\":2500") && strstr(js, "\"chapter\":4"));
    assert(strstr(js, "\"enemyHp\":120"));
    free(js);

    /* Test locks: bit 0 (heal), bit 1 (enemy 1 HP), bit 2 (infinite gold) */
    xsystem35_modifier_set_locks((1 << 0) | (1 << 1) | (1 << 2));
    escalayer_modifier_tick();
    assert(sysVar[161] == 200);
    assert(get_arr(101, 110) == 120);
    assert(get_arr(101, 111) == 60);
    assert(get_arr(101, 112) == 0); /* dead ally stays dead */
    assert(get_arr(101, 0) == 50);  /* obstacle untouched */
    assert(get_arr(101, 1) == 1);   /* object untouched */
    assert(get_arr(101, 30) == 1);  /* normal enemy -> 1 HP */
    assert(get_arr(101, 31) == 1);  /* enemy general -> 1 HP */
    assert(get_arr(101, 32) == 65535); /* invincible scripted boss untouched */
    assert(get_arr(101, 33) == 0);  /* dead enemy untouched */
    assert(sysVar[129] == 50000);
    xsystem35_modifier_set_locks(0);
    escalayer_modifier_tick();

    /* Test quick actions */
    sysVar[129] = 1000;
    tick_action("mm_gold_add=10000");
    assert(sysVar[129] == 11000);
    tick_action("mm_gold_max");
    assert(sysVar[129] == 60000);

    sysVar[161] = 25;
    set_arr(101, 110, 10);
    tick_action("mm_heal");
    assert(sysVar[161] == 200 && get_arr(101, 110) == 120);

    set_arr(101, 30, 95);
    tick_action("mm_enemy_onehit");
    assert(get_arr(101, 30) == 1 && get_arr(101, 32) == 65535);

    /* EXP boost updates both roster V[64] and deployed named general V[103] */
    tick_action("mm_exp_add=5000");
    assert(get_arr(64, 5) == 5100);
    assert(get_arr(64, 6) == 0);    /* 380 skipped */
    assert(get_arr(64, 7) == 0);    /* empty skipped */
    assert(get_arr(103, 110) == 5100);
    assert(get_arr(103, 111) == 0); /* kid (utype 2) skipped */

    /* Items & cards max */
    tick_action("mm_items_max");
    assert(get_arr(55, 0) == 99 && get_arr(55, 39) == 99);
    tick_action("mm_cards_max");
    assert(get_arr(52, 0) == 50 && get_arr(52, 359) == 50);

    /* Stats boost */
    tick_action("mm_stats_boost");
    assert(sysVar[162] == 500 && sysVar[161] == 500);
    assert(get_arr(62, 5) == 20 && get_arr(71, 5) == 1799);
    assert(get_arr(62, 6) == 1 && get_arr(71, 6) == 0);
    assert(get_arr(100, 110) == 20);
    assert(get_arr(102, 110) == 500 && get_arr(101, 110) == 500);
    assert(get_arr(105, 110) == 300 && get_arr(106, 110) == 300);
    assert(get_arr(107, 110) == 0); /* pure physical retains 0 MATK */
    assert(get_arr(108, 110) == 300 && get_arr(127, 110) == 400);
    assert(get_arr(100, 111) == 2); /* kid level untouched */
    assert(get_arr(102, 111) == 500 && get_arr(101, 111) == 500);
    assert(get_arr(105, 111) == 0 && get_arr(107, 111) == 300); /* pure mage retains 0 ATK */
    assert(get_arr(127, 111) == 0);
    assert(get_arr(101, 112) == 0); /* dead ally untouched */

    escalayer_modifier_reset(false);
    puts("MAMATOTO_MODIFIER_OK");
    return 0;
}
''', encoding="utf-8")

            sdl_cflags = subprocess.check_output(
                ["pkg-config", "--cflags", "sdl2"], text=True
            ).split()
            sdl_libs = subprocess.check_output(
                ["pkg-config", "--libs", "sdl2"], text=True
            ).split()
            exe = tmp_path / "test_mamatoto_mod"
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
                str(XSYS35 / "src/variable.c"),
                str(XSYS35 / "src/utfsjis.c"),
                str(XSYS35 / "src/cJSON.c"),
                *sdl_libs,
                "-lpthread",
                "-lm",
                "-o",
                str(exe),
            ]
            subprocess.check_call(cmd)
            out = subprocess.check_output([str(exe)], text=True)
            self.assertEqual(out.strip(), "MAMATOTO_MODIFIER_OK")

    def test_cross_platform_catalog_consistency(self):
        linux_cat = json.loads(
            (REPO_ROOT / "linux-desktop/data/modifier-catalog.json").read_text(encoding="utf-8")
        )
        linux_ids = {g["id"]: g for g in linux_cat["games"]}
        self.assertIn("mamatoto", linux_ids)
        entry = linux_ids["mamatoto"]
        self.assertEqual(entry["engine"], "system35")
        self.assertEqual(len(entry["locks"]), 3)
        actions = [a["system35"] for a in entry["actions"]]
        self.assertEqual(
            actions,
            [
                "mm_gold_add=10000",
                "mm_gold_max",
                "mm_heal",
                "mm_enemy_onehit",
                "mm_exp_add=5000",
                "mm_items_max",
                "mm_cards_max",
                "mm_stats_boost",
            ],
        )

        web_js = (REPO_ROOT / "web/js/modifier_catalog.js").read_text(encoding="utf-8")
        self.assertIn('"mamatoto":', web_js)

        ohos_ets = (REPO_ROOT / "ohos/entry/src/main/ets/overlay/ModifierCatalog.ets").read_text(encoding="utf-8")
        self.assertIn("'mamatoto'", ohos_ets)

        win_cs = (REPO_ROOT / "windows/AliceHub.Core/ModifierGameCatalog.cs").read_text(encoding="utf-8")
        self.assertIn('"mamatoto",', win_cs)

        ios_swift = (REPO_ROOT / "ios/App/ModifierGamePanels.swift").read_text(encoding="utf-8")
        self.assertIn('id: "mamatoto"', ios_swift)

        android_kt = (
            REPO_ROOT / "project/app/src/main/java/io/github/kichikuou/xsystem4/GenericModifierRegistry.kt"
        ).read_text(encoding="utf-8")
        self.assertIn("GameCatalog.ID_MAMATOTO", android_kt)


if __name__ == "__main__":
    unittest.main()
