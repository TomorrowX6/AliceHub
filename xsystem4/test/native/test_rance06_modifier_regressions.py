#!/usr/bin/env python3
"""Rance VI modifier: edits have to survive the game's own stat calculation.

The script computes the stats of a character again from base values after every
battle, and ◆戦闘／開運 is a flag that it compares with 0 and 1.
"""
from pathlib import Path
import re
import sys
import unittest

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from test_evenicle2_regressions import compile_and_run, ROOT
from test_modifier_cint_regressions import EXTRA_INC
from test_vm_reign_regressions import extract_function

HARNESS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"
DEFINES

union vm_value { int32_t i; };
struct ain { struct { int nr_args; } *functions; };
static struct { int nr_args; } recalc_fn[1] = { { 1 } };
static struct ain test_ain = { (void *)recalc_fn }, *ain = &test_ain;

struct page { int len; struct page *elem; struct { const char *name; int32_t v; } f[24]; };
static struct page chars[60], gc = { .len = 60, .elem = chars };
static int32_t gold, luck, recalc_calls, have_recalc = 1;

static int32_t *field(struct page *p, const char *n)
{
    for (int i = 0; i < 24; i++) {
        if (!p->f[i].name) p->f[i].name = n;
        if (!strcmp(p->f[i].name, n)) return &p->f[i].v;
    }
    abort();
}
#define F(p, n) (*field(p, n))
static int32_t vm_get_field_int(struct page *p, const char *n, const char *a, int32_t def) { (void)a; (void)def; return F(p, n); }
static void vm_set_field_int(struct page *p, const char *n, const char *a, int32_t v) { (void)a; F(p, n) = v; }
static struct page *vm_get_field_page(struct page *p, const char *n, const char *a) { (void)p; (void)n; (void)a; return NULL; }
static struct page *vm_get_global_page(const char *n, const char *a) { (void)a; return strcmp(n, "gc") ? NULL : &gc; }
static int vm_dd_array_len(struct page *p) { return p ? p->len : 0; }
static int vm_dd_array_elem_slot(struct page *p, int i) { return p ? i : -1; }
static struct page *vm_safe_get_page(int slot) { return slot >= 0 && slot < 60 ? &chars[slot] : NULL; }
static union vm_value *vm_get_struct_member(struct page *p, const char *n, const char *a) { (void)p; (void)n; (void)a; return NULL; }
static int32_t ex_arr_int_get(struct page *p, int i, int32_t def) { (void)p; (void)i; return def; }
static int32_t vm_dd_clamp(int32_t n, int32_t lo, int32_t hi) { return n < lo ? lo : n > hi ? hi : n; }
static int32_t *global_int(const char *n) { return !strcmp(n, R06_G_GOLD) ? &gold : !strcmp(n, R06_G_LUCK) ? &luck : NULL; }
static int32_t ex_get_global_int(const char *n, const char *a, int32_t def) { (void)a; int32_t *g = global_int(n); return g ? *g : def; }
static bool ex_set_global_int(const char *n, const char *a, int32_t v) { (void)a; *global_int(n) = v; return true; }
static int vm_find_global_idx(const char *n, const char *a) { (void)a; return have_recalc && !strcmp(n, "T") ? 7 : -1; }
static union vm_value global_get(int i) { assert(i == 7); return (union vm_value){ 59 }; }
static int ain_get_function(struct ain *a, const char *n) { (void)a; assert(!strcmp(n, R06_FN_RECALC)); return 0; }
static bool vm_callstack_has_fno(int fno) { (void)fno; return false; }

/* Ｔ@キャラ／ステータス再計算単独: a weapon with 3, armour with 12, +5 from events */
static void recalc(int chr)
{
    struct page *c = &chars[chr];
    const char *grow[3][2] = { { R06_F_HP_MAX, R06_F_HP_BASE }, { R06_F_PATK, R06_F_PATK_BASE }, { R06_F_MATK, R06_F_MATK_BASE } };
    for (int i = 0; i < 3; i++) {
        int32_t v = (F(c, grow[i][1]) + (i == 1 ? 3 : 0)) * 10;
        for (int l = 1; l < F(c, R06_F_LV) + 4; l++)
            v = (int32_t)((float)v * (l < 40 ? 1.1f : 1.05f));
        v /= 10;
        F(c, grow[i][0]) = (v > 99999 || v < 0 ? 99999 : v) + (i == 0 ? 10 : 5);
    }
    F(c, R06_F_AP_MAX) = F(c, R06_F_AP_BASE);
    F(c, R06_F_PDEF) = F(c, R06_F_PDEF_BASE) + 12;
    F(c, R06_F_MDEF) = F(c, R06_F_MDEF_BASE);
    F(c, R06_F_EVA) = F(c, R06_F_EVA_BASE) + 20;
    F(c, R06_F_HIT) = 20;
}
static void vm_dd_call_void_1i(int fno, int slot, int32_t chr) { assert(fno == 0 && slot == 59); recalc_calls++; recalc(chr); }

FUNCS

static void send(const char *json)
{
    cJSON *act = cJSON_Parse(json);
    assert(act);
    ex_r06_action(act);
    cJSON_Delete(act);
}
static void reset(void)
{
    memset(chars, 0, sizeof(chars));
    for (int i = 1; i <= 2; i++) {
        struct page *c = &chars[i];
        F(c, R06_F_LV) = 20; F(c, R06_F_HP_BASE) = 9; F(c, R06_F_AP_BASE) = 30; F(c, R06_F_PATK_BASE) = 4;
        F(c, R06_F_PDEF_BASE) = 10; F(c, R06_F_EVA_BASE) = 5;
        recalc(i);
        F(c, R06_F_HP) = 1;
    }
}
static bool near(int32_t v, int32_t want) { return v >= want * 9 / 10 && v <= want * 11 / 10; }

int main(void)
{
    struct page *c = &chars[1], *other = &chars[2];

    /* 開運 is 0 or 1. Any other value fails both tests of the script. */
    ex_r06_locks(1 << 4);
    assert(luck == 1);
    luck = 999; /* from an older version */
    ex_r06_locks(1 << 4);
    assert(luck == 1);
    send("{\"luck\":999}");
    assert(luck == 1);

    /* Edits last when the game computes the stats again after the battle. */
    reset();
    int32_t other_hp = F(other, R06_F_HP_MAX), old_mag = F(c, R06_F_MATK);
    send("{\"exCharEdit\":{\"target\":1,\"hpMax\":5000,\"atk\":900,\"apMax\":99,\"def\":80,\"res\":70,\"eva\":60,\"hit\":50,\"hp\":99999}}");
    for (int i = 0; i < 2; i++) {
        assert(near(F(c, R06_F_HP_MAX), 5000) && near(F(c, R06_F_PATK), 900) && F(c, R06_F_MATK) == old_mag);
        assert(F(c, R06_F_AP_MAX) == 99 && F(c, R06_F_PDEF) == 80 && F(c, R06_F_MDEF) == 70 && F(c, R06_F_EVA) == 60);
        assert(F(c, R06_F_HIT) + F(c, R06_F_HIT_BASE) == 50);
        assert(F(c, R06_F_HP) == F(c, R06_F_HP_MAX));
        recalc(1);
    }
    assert(F(other, R06_F_HP_MAX) == other_hp && F(other, R06_F_HP) == 1);

    /* A form sends every field: the unchanged ones must not hold back a new level. */
    reset();
    int32_t base = F(c, R06_F_HP_BASE), hp = F(c, R06_F_HP_MAX);
    char json[200];
    strcpy(json, "{\"exCharEdit\":{\"target\":1,\"lv\":50,\"hpMax\":");
    char num[16]; int k = 15; num[15] = 0;
    for (int32_t v = hp; v; v /= 10) num[--k] = (char)('0' + v % 10);
    strcat(strcat(json, num + k), "}}");
    send(json);
    assert(F(c, R06_F_LV) == 50 && F(c, R06_F_HP_BASE) == base && F(c, R06_F_HP_MAX) > 4 * hp);

    /* "Boost all" at level 99, where one base point is worth hundreds. */
    reset();
    send("{\"exCharEdit\":{\"target\":-1,\"lv\":99,\"lvMax\":99,\"hp\":9999,\"hpMax\":9999,\"ap\":99,\"apMax\":99,\"atk\":999,"
         "\"def\":999,\"mag\":999,\"res\":999,\"hit\":200,\"eva\":100,\"fullHeal\":true}}");
    recalc(1); recalc(2);
    assert(near(F(c, R06_F_HP_MAX), 9999) && near(F(other, R06_F_HP_MAX), 9999));
    assert(F(c, R06_F_PATK) >= 500 && F(c, R06_F_MATK) >= 500 && F(c, R06_F_PDEF) == 999 && F(c, R06_F_EVA) == 100);

    /* Without the script's function the values are written as they are. */
    reset();
    have_recalc = 0; recalc_calls = 0;
    send("{\"exCharEdit\":{\"target\":1,\"atk\":321}}");
    assert(F(c, R06_F_PATK) == 321 && recalc_calls == 0);
    return 0;
}
"""


def stat_table() -> str:
    source = (ROOT / EXTRA_INC).read_text(encoding="utf-8")
    start = source.index("enum { R06_HP,")
    return source[start:source.index("static bool ex_r06_recalc(", start)]


class Rance06ModifierTests(unittest.TestCase):
    def test_edits_survive_the_stat_calculation_and_luck_is_a_flag(self):
        source = (ROOT / EXTRA_INC).read_text(encoding="utf-8")
        defines = "\n".join(re.findall(r"^#define R06_.*", source, re.M))
        functions = stat_table() + "\n".join(extract_function(EXTRA_INC, fn) for fn in (
            "ex_json_int", "ex_json_cheat_is", "ex_r06_is_consumable", "ex_r06_recalc", "ex_r06_set_stats",
            "ex_r06_locks", "ex_r06_action"))
        compile_and_run(HARNESS.replace("DEFINES", defines).replace("FUNCS", functions),
                        [ROOT / "src/cJSON.c"], ["-lm"])


if __name__ == "__main__":
    unittest.main()
