#!/usr/bin/env python3
"""Rance Quest modifier: edited stats have to outlive the script's own calculation.

Ｃ再計算 computes the stats of a character again at the start of every battle.
"""
from pathlib import Path
import sys
import unittest

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from test_evenicle2_regressions import compile_and_run, ROOT
from test_modifier_cint_regressions import MODIFIER_C
from test_vm_reign_regressions import extract_function

HARNESS = r"""
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"

enum page_type { GLOBAL_PAGE, LOCAL_PAGE, STRUCT_PAGE, ARRAY_PAGE };
enum { AIN_ARRAY_INT = 14, AIN_ARRAY_STRUCT = 17, AIN_ARRAY_LONG_INT = 58 };
union vm_value { int32_t i; float f; void *ref; };
struct page { enum page_type type; int index, nr_vars; struct { int rank, struct_type; } array; union vm_value values[120]; };
struct function_call { int fno, page_slot; };
static struct { struct page *page; } heap[8];
static struct page globals = { .type = GLOBAL_PAGE, .nr_vars = 8 };
static struct page characters = { .type = ARRAY_PAGE, .index = AIN_ARRAY_STRUCT, .nr_vars = 3, .array = { 1, 100 } };
static struct page rance = { .type = STRUCT_PAGE, .index = 100, .nr_vars = 83 };
static struct page flags = { .type = ARRAY_PAGE, .index = AIN_ARRAY_LONG_INT, .nr_vars = 101 };
static struct page args = { .type = LOCAL_PAGE, .index = 32, .nr_vars = 2 };

static bool s_r08_compatible = true, s_r08_applying;
static int s_r08_sc_type = 100, s_r08_c_glob = 1, s_r08_mag_glob = 2, s_r08_magmax_glob = 3;
static int s_r08_gold_glob = 4, s_r08_fame_glob = -1, s_r08_famemax_glob = -1;
static pthread_mutex_t g_mod_mutex = PTHREAD_MUTEX_INITIALIZER;
static int g_r08_lock_mask, g_live_lock_mask;
static bool g_has_r08_lock_mask_init, recalculating;
static bool vm_globals_ready(void) { return true; }
static bool vm_callstack_has_fno(int fno) { assert(fno == 50); return recalculating; }
static void vm_apply_ui_scale_from_json(cJSON *a, bool *p, int *m) { (void)a; (void)p; (void)m; }
static void persist_modifier_config_from_native(int m) { (void)m; }
static int32_t vm_dd_clamp(int32_t n, int32_t lo, int32_t hi) { return n < lo ? lo : n > hi ? hi : n; }
static int vm_dd_clamp_double(double n, int32_t lo, int32_t hi) { return n < lo ? lo : n > hi ? hi : (int)n; }
static struct page *r03_checked_page(int slot, enum page_type kind, int type, int min_vars)
{
    struct page *p = slot > 0 && slot < 8 ? heap[slot].page : NULL;
    return p && p->type == kind && p->index == type && p->nr_vars >= min_vars ? p : NULL;
}
static bool r08_is_ally_c(int i) { return i == 1; }
static void r08_replenish_chara_skills(struct page *c) { (void)c; }

FUNCS

static void send(const char *json) { vm_execute_r08_action(json); }

/* Ｃ攻撃力(1, -1) and so on, as the scripts read a stat */
static int32_t get(int stat)
{
    args.index = s_r08_fn_stat[stat];
    args.values[0].i = 1;
    args.values[1].i = -1;
    struct function_call f = { s_r08_fn_stat[stat], 5 };
    assert(r08_before_stat_accessor(&f));
    return rance.values[r08_stats[stat].member].i;
}
static void recalculate(void)
{
    recalculating = true;
    for (int i = 0; i < R08_NR_STATS; i++) {
        rance.values[r08_stats[i].member].i = 0;
        assert(get(i) == 0); /* the script adds up the unfinished value */
        rance.values[r08_stats[i].member].i = 100 + i;
    }
    recalculating = false;
}

int main(void)
{
    heap[0].page = &globals; heap[2].page = &characters; heap[3].page = &rance; heap[4].page = &flags; heap[5].page = &args;
    globals.values[1].i = 2;
    characters.values[1].i = 3;
    rance.values[48].i = 4;
    s_r08_fn_recalc = 50;
    for (int i = 0; i < R08_NR_STATS; i++) s_r08_fn_stat[i] = 30 + i;

    recalculate();
    for (int i = 0; i < R08_NR_STATS; i++) assert(get(i) == 100 + i);

    /* The form sends all fields. Only the changed ones are fixed: hpMax, atk (2) and res (8). */
    send("{\"r08CharEdit\":{\"target\":1,\"hpMax\":9999,\"hp\":99999,\"spd\":101,\"atk\":999,\"def\":103,\"mag\":107,\"res\":0}}");
    assert(rance.values[19].i == 9999);
    recalculate();
    assert(get(0) == 9999 && get(2) == 999 && get(8) == 0);
    for (int i = 0; i < R08_NR_STATS; i++) if (i != 0 && i != 2 && i != 8) assert(get(i) == 100 + i);

    /* The edits are in the character's own flags, above the ones that the scripts use (0 to 70). */
    for (int i = 0; i < 101; i++) assert(flags.values[i].i == (i == 85 ? 10000 : i == 87 ? 1000 : i == 93 ? 1 : 0));

    /* Writing a stat and other functions are left alone. */
    args.values[1].i = 5;
    args.index = 32;
    rance.values[22].i = 7;
    struct function_call write = { 32, 5 }, other = { 77, 5 };
    assert(r08_before_stat_accessor(&write) && rance.values[22].i == 7);
    assert(!r08_before_stat_accessor(&other));

    /* The Magnum gauge exists only in quests that have a maximum for it. */
    send("{\"r08MagnumMax\":true}");
    assert(globals.values[2].i == 0);
    globals.values[3].i = 15;
    send("{\"r08MagnumMax\":true}");
    assert(globals.values[2].i == 15);
    return 0;
}
"""


class Rance08ModifierTests(unittest.TestCase):
    def test_edited_stats_outlive_the_calculation(self):
        source = (ROOT / MODIFIER_C).read_text(encoding="utf-8")
        start = source.index("#define R08_M_FA 48")
        table = source[start:source.index("static union vm_value *r08_stat_edits(", start)]
        functions = table + "\n".join(extract_function(MODIFIER_C, fn) for fn in (
            "r08_stat_edits", "r08_apply_stat_edit", "r08_get_c_array", "r08_before_stat_accessor",
            "vm_execute_r08_action"))
        compile_and_run(HARNESS.replace("FUNCS", functions), [ROOT / "src/cJSON.c"], ["-lm", "-lpthread"])


if __name__ == "__main__":
    unittest.main()
