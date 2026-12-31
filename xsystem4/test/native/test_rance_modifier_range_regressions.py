#!/usr/bin/env python3
"""Rance series modifiers must stay within what the games' screens and scripts handle.

Runs the real functions of modifier.c on heap pages laid out as in the games' .ain files.
"""
import json
from pathlib import Path
import re
import sys
import unittest

NATIVE = Path(__file__).resolve().parent
if str(NATIVE) not in sys.path:
    sys.path.insert(0, str(NATIVE))

from test_evenicle2_regressions import compile_and_run, ROOT
from test_modifier_cint_regressions import MODIFIER_C, extract_defines
from test_vm_reign_regressions import extract_function

HEAP = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { GLOBAL_PAGE, LOCAL_PAGE, STRUCT_PAGE, ARRAY_PAGE };
enum { AIN_ARRAY_INT = 14, AIN_ARRAY_STRUCT = 17 };
union vm_value { int32_t i; float f; void *ref; };
struct page { int type; int index; int nr_vars; struct { int rank, struct_type; } array; union vm_value values[128]; };
static struct { struct page *page; } heap[64];
static bool vm_globals_ready(void) { return true; }

static struct page *r03_checked_page(int slot, int type, int index, int members)
{
    if (slot <= 0 || slot >= 64) return NULL;
    struct page *p = heap[slot].page;
    return p && p->type == type && (index < 0 || p->index == index) && p->nr_vars >= members ? p : NULL;
}

static struct page *new_page(int slot, int type, int index, int nr_vars)
{
    struct page *p = calloc(1, sizeof(*p));
    p->type = type; p->index = index; p->nr_vars = nr_vars;
    return heap[slot].page = p;
}
"""


def functions(*names):
    return "\n\n".join(extract_function(MODIFIER_C, name) for name in names)


class RanceModifierRangeTests(unittest.TestCase):
    def test_rance01_chip_capacity_fits_the_page_markers(self):
        """The tray has frames for five pages of seven chips; 99 pushed the first off the screen."""
        compile_and_run(HEAP + r"""
static int s_r01_chipdep_glob = 0, s_r01_chipdep_type = 5;
static int s_r01_fn_set_max_chip = 100, s_r01_fn_set_max_dep = 101;

/* Player@setMaxChipCount and Player@setMaxChipCountDepository call ChipDepository@setSize. */
static void vm_call_method_1(int fno, int self, int32_t n)
{
    assert(self == 9);
    struct page *d = heap[heap[1].page->values[fno - 100].i].page;
    if (heap[d->values[1].i].page->nr_vars <= n) d->values[2].i = n;
}
""" + extract_defines(MODIFIER_C, "R01_CHIPS_MAX") + "\n" + functions(
            "r01_get_chip_depository", "r01_chip_count", "r01_max_chip_cap") + r"""
int main(void)
{
    new_page(0, GLOBAL_PAGE, 0, 1)->values[0].i = 1;
    struct page *deps = new_page(1, ARRAY_PAGE, AIN_ARRAY_STRUCT, 2);
    for (int i = 0; i < 2; i++) {
        deps->values[i].i = 2 + i;
        struct page *d = new_page(2 + i, STRUCT_PAGE, 5, 3);
        d->values[1].i = 4 + i;
        d->values[2].i = i ? 14 : 5;
        new_page(4 + i, ARRAY_PAGE, AIN_ARRAY_STRUCT, 3);
    }
    r01_max_chip_cap(9);
    assert(heap[2].page->values[2].i == 35 && heap[3].page->values[2].i == 35);

    /* Saves from older versions are repaired, but no chip gets lost. */
    heap[2].page->values[2].i = 99;
    heap[3].page->values[2].i = 999;
    heap[5].page->nr_vars = 50;
    r01_max_chip_cap(9);
    assert(heap[2].page->values[2].i == 35 && heap[3].page->values[2].i == 50);
    return 0;
}
""", [])

    def test_rance02_item_lock_leaves_the_light_and_the_rope_alone(self):
        """Both are 0 or 1; the scripts offer them only at 1, and the lock wrote 9."""
        compile_and_run(HEAP + r"""
static bool s_r02_compatible = true, s_r02_applying, s_r02_encount_trigger_once;
static int s_r02_chara_type = 7, s_r02_held_frg1, s_r02_encount_accum;
static int s_r02_cd_glob = 0, s_r02_gold_glob = 1, s_r02_item_world = 2, s_r02_item_tree = 3;
static int s_r02_item_potion = 4, s_r02_item_candy = 5, s_r02_item_light = 6, s_r02_item_rope = 7, s_r02_frg_glob = 8;
static int s_r02_stage_glob = 9, s_r02_gold2_glob = 10;
""" + extract_defines(MODIFIER_C, "LOCK_R02_") + "\n" + functions(
            "static struct page *r02_get_cd_array", "static struct page *r02_get_frg_page", "static bool r02_is_in_game",
            "static void r02_repair_tools", "static int32_t *r02_purse", "static bool vm_enforce_r02_locks") + r"""
int main(void)
{
    struct page *g = new_page(0, GLOBAL_PAGE, 0, 11);
    struct page *cd = new_page(1, ARRAY_PAGE, AIN_ARRAY_STRUCT, 7);
    cd->array.rank = 1; cd->array.struct_type = 7;
    g->values[0].i = 1;
    for (int i = 1; i <= 2; i++) {          /* Rance and Sill */
        cd->values[i].i = 10 + i;
        struct page *c = new_page(10 + i, STRUCT_PAGE, 7, 15);
        c->values[4].i = 1;
        c->values[5].i = 20 + i; c->values[6].i = 30 + i;
        struct page *hp = new_page(20 + i, ARRAY_PAGE, AIN_ARRAY_INT, 3), *st = new_page(30 + i, ARRAY_PAGE, AIN_ARRAY_INT, 3);
        hp->values[1].i = 3; hp->values[2].i = 60;
        st->values[1].i = 4; st->values[2].i = 40;
    }

    vm_enforce_r02_locks(LOCK_R02_INF_ITEMS);
    for (int i = 2; i <= 5; i++) assert(g->values[i].i == 99);
    assert(g->values[6].i == 0 && g->values[7].i == 0);

    /* Bought in the meantime, or spoiled by an older version. */
    g->values[6].i = 1; g->values[7].i = 9;
    vm_enforce_r02_locks(LOCK_R02_INF_ITEMS);
    assert(g->values[6].i == 1 && g->values[7].i == 1);

    assert(vm_enforce_r02_locks(LOCK_R02_ALLY_FULL_HP_SP));
    assert(heap[21].page->values[1].i == 60 && heap[32].page->values[1].i == 40);
    assert(!vm_enforce_r02_locks(LOCK_R02_ALLY_FULL_HP_SP));

    /* Stages 3 and 5 have a purse of their own. */
    vm_enforce_r02_locks(LOCK_R02_INF_GOLD);
    assert(g->values[1].i == 999999 && g->values[10].i == 0);
    g->values[1].i = 5; g->values[9].i = 3;
    vm_enforce_r02_locks(LOCK_R02_INF_GOLD);
    assert(g->values[1].i == 5 && g->values[10].i == 999999);

    /* Some stages are played without Rance; on the title screen nobody is there. */
    heap[11].page->values[4].i = 0;
    heap[22].page->values[1].i = 1;
    assert(vm_enforce_r02_locks(LOCK_R02_ALLY_FULL_HP_SP) && heap[22].page->values[1].i == 60);
    heap[12].page->values[4].i = 0;
    g->values[2].i = 0;
    vm_enforce_r02_locks(LOCK_R02_INF_ITEMS);
    assert(g->values[2].i == 0);
    return 0;
}
""", [])

    def test_rance02_finds_its_globals_before_the_vm_starts(self):
        """The lookup ran on the empty heap: items, karma and the redraw of the HP never worked."""
        compile_and_run(r"""
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>

struct ain_struct { const char *name; int nr_members; };
struct ain_global { const char *name; };
struct ain { struct ain_struct *structures; int nr_structures; struct ain_global *globals; int nr_globals; };
static struct ain_struct structs[] = { { "\x83\x4c\x83\x83\x83\x89\x83\x66\x81[\x83\x5e", 15 },
                                       { "\x93\x47\x83\x66\x81[\x83\x5e", 16 } };
/* CD, GOLD, karma, world drug, return tree, potion, candy, light, rope, in battle, HP sprites */
static struct ain_global globals[] = { { "CD" }, { "GOLD" }, { "\xb6\xd9\xcf" }, { "\x90\xa2\x90\x46\x8a\xe0" },
    { "\x8b\x41\x82\xe8\x96\xd8" }, { "\x8c\xb3\x8b\x43\x96\xf2" }, { "\x82\xa8\x89\xd9\x8e\x71" }, { "\xd7\xb2\xc4" },
    { "\xdb\xb0\xcc\xdf" }, { "\x90\xed\x93\xac\x92\x86" }, { "sp\x82\x6d" } };
static struct ain the_ain = { structs, 2, globals, 11 }, *ain = &the_ain;
static bool game_rance02 = true;
static pthread_mutex_t g_mod_mutex = PTHREAD_MUTEX_INITIALIZER;
static int g_r02_encount_rate;

static int ain_get_struct(struct ain *a, const char *n) { for (int i = 0; i < a->nr_structures; i++) if (!strcmp(a->structures[i].name, n)) return i; return -1; }
static int ain_get_global(struct ain *a, const char *n) { for (int i = 0; i < a->nr_globals; i++) if (!strcmp(a->globals[i].name, n)) return i; return -1; }
static int ain_get_function(struct ain *a, const char *n) { (void)a; (void)n; return -1; }
static int vm_find_hud_setter(const char *n) { (void)n; return -1; }
/* The engine's own lookup needs the page of the globals, which is allocated later. */
static inline int vm_find_global_idx(const char *a, const char *b) { (void)a; (void)b; return -1; }
""" + self.rance02_statics() + functions("static int r02_find_global", "static void r02_on_ain_init") + r"""
int main(void)
{
    r02_on_ain_init();
    assert(s_r02_compatible && s_r02_cd_glob == 0 && s_r02_gold_glob == 1 && s_r02_karma_glob == 2);
    assert(s_r02_item_world == 3 && s_r02_item_tree == 4 && s_r02_item_potion == 5 && s_r02_item_candy == 6);
    assert(s_r02_item_light == 7 && s_r02_item_rope == 8 && s_r02_battle_glob == 9 && s_r02_stat_sprites_glob == 10);
    return 0;
}
""", [], ["-lpthread"])

    def test_rance03_level_edit_learns_the_skills_on_the_way(self):
        """Jumping to level 99 skipped the skills of all levels in between, and stood above the limit."""
        compile_and_run(HEAP + r"""
static bool s_r03_compatible = true;
static int s_r03_players_glob = 0, s_r03_player_type = 7, s_r03_fn_open_skill = 50;
static int32_t vm_dd_clamp(int32_t n, int32_t lo, int32_t hi) { return n < lo ? lo : n > hi ? hi : n; }
static int opened[1000], calls;
static void vm_call_method_1(int fno, int self, int32_t level) { assert(fno == 50 && self == 2); opened[level]++; calls++; }
""" + functions("static struct page *r03_get_players_array", "static struct page *r03_set_level") + r"""
int main(void)
{
    new_page(0, GLOBAL_PAGE, 0, 1)->values[0].i = 1;
    struct page *players = new_page(1, ARRAY_PAGE, AIN_ARRAY_STRUCT, 1);
    players->array.rank = 1; players->array.struct_type = 7;
    players->values[0].i = 2;
    struct page *p = new_page(2, STRUCT_PAGE, 7, 31);
    p->values[12].i = 12; p->values[13].i = 40;

    assert(r03_set_level(0, 28) == p && p->values[12].i == 28 && p->values[13].i == 40);
    assert(calls == 16 && !opened[12]);
    for (int i = 13; i <= 28; i++) assert(opened[i] == 1);

    r03_set_level(0, 99);
    assert(p->values[12].i == 99 && p->values[13].i == 99 && opened[29] == 1 && opened[99] == 1);

    calls = 0;
    r03_set_level(0, 5);
    assert(p->values[12].i == 5 && p->values[13].i == 99 && !calls);
    r03_set_level(0, 100000);
    assert(p->values[12].i == 999 && p->values[13].i == 999);
    assert(!r03_set_level(3, 1));
    return 0;
}
""", [])

    def test_rance09_skill_maximum_stays_in_the_script_range(self):
        """The bonus stage ends at 4; 9999 gave some characters a special attack that costs -1."""
        compile_and_run(HEAP + r"""
static int s_r09_chara_type = 7, s_r09_arrval_type = 8, s_r09_param_type = 9, s_r09_fn_calc_param = 60, s_r09_fn_is_wizard = 61;
static bool dg_callbegin_pending;
static int32_t stack[16], stack_ptr;
static void stack_push(int32_t v) { stack[stack_ptr++] = v; }
static int calculated[64];
static void vm_call(int fno, int self)
{
    assert(fno == 60 && stack_ptr == 3 && stack[0] == 1 && stack[1] == -1 && stack[2] == -1);
    stack_ptr = 0;
    stack_push(1);
    calculated[self]++;
}
static void vm_mod_discard_return(int fno, int32_t saved_sp) { (void)fno; stack_ptr = saved_sp; }
static int32_t vm_dd_call_int_0(int fno, int self, int32_t def) { (void)def; assert(fno == 61); return self == 3; }
""" + extract_defines(MODIFIER_C, "R09_SKILL_") + "\n" + functions(
            "static struct page *r09_unwrap_arr_int", "static struct page *r09_get_chara_params", "static bool r09_fill_gauges",
            "static void r09_calc_param", "static bool r09_max_skills") + r"""
static struct page *new_chara(int slot, int no)
{
    new_page(slot, STRUCT_PAGE, 7, 12)->values[3].i = slot + 10;
    new_page(slot + 10, STRUCT_PAGE, 8, 1)->values[0].i = slot + 20;
    struct page *sp = new_page(slot + 20, ARRAY_PAGE, AIN_ARRAY_INT, 20);
    sp->values[0].i = no;
    return sp;
}

int main(void)
{
    struct page *fighter = new_chara(2, 5), *wizard = new_chara(3, 6), *unused = new_chara(4, 0);
    fighter->values[10].i = 120;     /* trained further by the player */
    fighter->values[19].i = 9999;    /* from an older version */
    assert(r09_max_skills(2) && r09_max_skills(3) && !r09_max_skills(4));
    assert(fighter->values[10].i == 120 && fighter->values[16].i == 99 && fighter->values[17].i == 99);
    assert(fighter->values[18].i == 0 && fighter->values[19].i == 4);
    assert(wizard->values[15].i == 99 && wizard->values[16].i == 0 && wizard->values[19].i == 4);
    assert(unused->values[10].i == 0 && unused->values[19].i == 0);
    assert(calculated[2] == 1 && calculated[3] == 1 && !calculated[4] && !stack_ptr);
    return 0;
}
""", [])

    def test_rance09_unlimited_actions_use_the_act_again_skill(self):
        """The lock cleared the "pass" flag: characters acted once, and waiting cost them their turn."""
        compile_and_run(HEAP + r"""
static int s_r09_chara_type = 7, s_r09_arrval_type = 8;
static struct page *carr;
static struct page *r09_get_chara_array(void) { return carr; }
""" + functions("static struct page *r09_unwrap_arr_int", "static void r09_allow_acting_again") + r"""
int main(void)
{
    carr = new_page(1, ARRAY_PAGE, AIN_ARRAY_STRUCT, 2);
    struct page *battle[2];
    for (int i = 0; i < 2; i++) {
        carr->values[i].i = 2 + i;
        struct page *c = new_page(2 + i, STRUCT_PAGE, 7, 12);
        c->values[3].i = 10 + i; c->values[5].i = 20 + i;
        new_page(10 + i, STRUCT_PAGE, 8, 1)->values[0].i = 30 + i;
        new_page(20 + i, STRUCT_PAGE, 8, 1)->values[0].i = 40 + i;
        new_page(30 + i, ARRAY_PAGE, AIN_ARRAY_INT, 20)->values[0].i = 5 + i;
        battle[i] = new_page(40 + i, ARRAY_PAGE, AIN_ARRAY_INT, 10);
        battle[i]->values[1].i = 2;
    }
    r09_allow_acting_again(6);
    assert(battle[0]->values[1].i == 2 && battle[1]->values[1].i == 0);
    battle[1]->values[1].i = 1;          /* granted by a special attack */
    r09_allow_acting_again(6);
    assert(battle[1]->values[1].i == 1);
    return 0;
}
""", [])
        # The rate is answered after the script's own function, and nothing touches the pass flag.
        after = extract_function(MODIFIER_C, "void modifier_after_method_return")
        self.assertRegex(after, r"s_r09_fn_again_rate && \(enabled & LOCK_R09_INF_ACTION\)[^;]*\)\s*stack_set\(0, 100\);")
        self.assertNotIn("setPass", (ROOT / MODIFIER_C).read_text(encoding="utf-8"))

    def test_desktop_and_web_edit_values_that_the_engine_reads(self):
        """Fields that no code reads looked like a broken editor (Rance 02, 03 and 09)."""
        source = (ROOT / MODIFIER_C).read_text(encoding="utf-8")
        catalog = json.loads((ROOT.parent / "linux-desktop/data/modifier-catalog.json").read_text(encoding="utf-8"))
        web = (ROOT.parent / "web/js/modifier_catalog.js").read_text(encoding="utf-8")
        windows = (ROOT.parent / "windows/AliceHub.Core/ModifierGameCatalog.cs").read_text(encoding="utf-8")
        for number in ("02", "03", "08", "09"):
            with self.subTest(game=number):
                action = extract_function(MODIFIER_C, f"vm_execute_r{number}_action")
                known = set(re.findall(r'GetObjectItem\(ce, "(\w+)"\)', action))
                if f"r{number}_stats[" in action:  # a table of the plain values
                    table = source.split(f"}} r{number}_stats[", 1)[1].split("};", 1)[0]
                    known |= set(re.findall(r'^\s*\{ "(\w+)",', table, re.M))
                game = next(g for g in catalog["games"] if g["id"] == f"rance{number}")
                (group,) = game["charGroups"]
                keys = [f["key"] for f in group["fields"]]
                self.assertEqual([k for k in keys if k not in known], [])
                block = web.split(f'"listKey": "r{number}Characters"', 1)[1].split('"charGroups"', 1)[0]
                block = block.split('"fields": [', 1)[1].split("]", 1)[0]
                self.assertEqual(re.findall(r'"key": "(\w+)"', block), keys)
                block = windows.split(f'"r{number}Characters",', 1)[1].split("[", 1)[1].split("]", 1)[0]
                self.assertEqual(len(re.findall(r'\bF[A-Z]\w*\b|\bF\(', block)), len(keys))
                self.assertEqual(re.findall(r'\bF\("(\w+)"', block),
                                 [k for k in keys if f'F("{k}"' in block])

    def test_harmonyos_reads_the_character_lists_that_the_engine_writes(self):
        """25 games asked for "characters", which no engine sends: their character editor was empty."""
        catalog = (ROOT.parent / "ohos/entry/src/main/ets/overlay/ModifierCatalog.ets").read_text(encoding="utf-8")
        engine = "".join((ROOT / path).read_text(encoding="utf-8") for path in (MODIFIER_C, "src/modifier_extra.inc"))
        groups = set(re.findall(r"CatalogCharGroupSpec\('[^']*', '[^']*', '([^']*)', '([^']*)', '([^']*)', '([^']*)'", catalog))
        self.assertIn("exCharEdit", {edit for _, edit, _, _ in groups})
        for keys in groups:
            for key in keys:
                self.assertIn(f'"{key}"', engine, keys)

    def test_rance_resources_show_the_value_that_the_engine_reports(self):
        """The level cap of Rance 01 was read from a key that does not exist."""
        catalog = json.loads((ROOT.parent / "linux-desktop/data/modifier-catalog.json").read_text(encoding="utf-8"))
        windows = (ROOT.parent / "windows/AliceHub.Core/ModifierGameCatalog.cs").read_text(encoding="utf-8")
        for number in ("01", "02", "03", "08", "09"):
            state = extract_function(MODIFIER_C, f"vm_r{number}_populate_live_state_json")
            for resource in next(g for g in catalog["games"] if g["id"] == f"rance{number}")["resources"]:
                self.assertIn(f'"{resource["stateKey"]}"', state)
                self.assertRegex(windows, rf'F\("{resource["key"]}", [^)]*stateKey: "{resource["stateKey"]}"')

    @staticmethod
    def rance02_statics():
        source = (ROOT / MODIFIER_C).read_text(encoding="utf-8")
        return "\n".join(re.findall(r"^static (?:int|bool) s_r02_.*;$", source, re.M)) + "\n"


if __name__ == "__main__":
    unittest.main()
