#!/usr/bin/env python3
"""Host C/C++ regression tests for all 8 Section 4 modifier audit fixes.

Covers real extracted/compiled functions across System 4, System 3.5, and System 3:
1. Galzoo Island (galzoo): 100% drop lock writes 101 (> RAND(100)) and restores.
2. Toushin Toshi III (toushin3): consumable lock updates g_anItemCount[1, 4..8],
   never mutating gi[] key/story items or annex equip slots.
3. Pastel Chime 3 (pascha3): AP limit <= 9, money <= 999999, exp <= m_nExpLimit <= 999,
   HP/SP refills & edits bound to m_cCapacity.m_acBase[0/1].m_nTotalValue,
   favorability <= min(m_nFavorabilityLimit, 999).
4. Haharanman (haharanman): AP <= Clamp(5 + lv, 0, 25) + add, lv in 0..15,
   exp <= EX table[lv], mental in 0..100, refresh in 0..3.
5. Pastel Chime Continue / ++ (pastelchime2 / paschacpp): maxItems respects
   global 最大個数, maxAffection skips CHR[2..9] and caps c好感値/c恋愛値 <= 999,
   exCharEdit clamps love/romance to 0..999.
6. Haruka Ninja (harukaninja): A_FIND lookup in ex_hn_indexed_elem, level-scaled
   populate stats outside battle, boostAll caps 99999/9999/18 without nerfing or
   touching inactive battle slots.
7. Tsumamigui 1 (tsumamigui): stamina 50, tech levels 4/3/4/7 (scratch レベル
   untouched), heroine levels 3 + affection >= 30, tech EXP <= 98 (< 99 sentinel).
8. Gakuen KING (gakuenking): gk_stats_boost caps V[67..70]=10, V[58]=100
   (preserving Hidehiko's 1000), V[65..66]=9.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from test_evenicle2_regressions import ROOT, compile_and_run
from test_vm_reign_regressions import extract_function

REPO_ROOT = Path(__file__).resolve().parents[3]
XSYS35_SRC = REPO_ROOT / "xsystem35" / "src"
SYSTEM3_SRC = REPO_ROOT / "cmake" / "system3"
EXTRA_INC = "src/modifier_extra.inc"


def extract_defines(rel_path: str, prefix_regex: str) -> str:
    text = (ROOT / rel_path).read_text(encoding="utf-8")
    return "\n".join(re.findall(rf"^#define (?:{prefix_regex}).*", text, re.M))


def extract_sticky_locks_decl() -> str:
    text = (ROOT / EXTRA_INC).read_text(encoding="utf-8")
    m = re.search(r"static struct \{[^{}]*\} ex_sticky_locks;", text, re.S)
    assert m is not None, "ex_sticky_locks declaration not found"
    return m.group(0)


class Section4System4ModifierAuditTests(unittest.TestCase):
    def test_galzoo_drop_rate_101_and_restore(self):
        defines = extract_defines(EXTRA_INC, r"(?:GZ_|R06_F_ITEM_CNT)")
        sticky = extract_sticky_locks_decl()
        fn = extract_function(EXTRA_INC, "ex_gz_locks")
        compile_and_run(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

""" + defines + r"""

struct page { int dummy; };
static int32_t g_gold = 100, g_drop = 35, g_noenc = 0;

static int32_t ex_get_global_int(const char *n1, const char *n2, int32_t def)
{
    (void)n2;
    if (!strcmp(n1, GZ_G_GOLD_CN)) return g_gold;
    if (!strcmp(n1, GZ_G_DROP_CN)) return g_drop;
    if (!strcmp(n1, GZ_G_NOENC_CN)) return g_noenc;
    return def;
}
static bool ex_set_global_int(const char *n1, const char *n2, int32_t v)
{
    (void)n2;
    if (!strcmp(n1, GZ_G_GOLD_CN)) g_gold = v;
    else if (!strcmp(n1, GZ_G_DROP_CN)) g_drop = v;
    else if (!strcmp(n1, GZ_G_NOENC_CN)) g_noenc = v;
    return true;
}
static struct page *vm_get_global_page(const char *n1, const char *n2) { (void)n1; (void)n2; return NULL; }
static int vm_dd_array_len(struct page *p) { (void)p; return 0; }
static int vm_dd_array_elem_slot(struct page *p, int i) { (void)p; (void)i; return -1; }
static struct page *vm_safe_get_page(int slot) { (void)slot; return NULL; }
static int32_t vm_get_field_int(struct page *p, const char *n1, const char *n2, int32_t def)
{ (void)p; (void)n1; (void)n2; return def; }
static void vm_set_field_int(struct page *p, const char *n1, const char *n2, int32_t v)
{ (void)p; (void)n1; (void)n2; (void)v; }

""" + sticky + "\n" + fn + r"""

int main(void)
{
    /* Enable drop lock: must write 101 so drop > RAND(100) holds even when RAND returns 100. */
    ex_gz_locks(1 << 2, false);
    assert(g_drop == 101);
    /* One-shot call for another bit must NOT restore sticky drop lock. */
    ex_gz_locks(1 << 4, true);
    assert(g_drop == 101);
    /* Clearing bit 2 restores original drop rate 35. */
    ex_gz_locks(0, false);
    assert(g_drop == 35);
    return 0;
}
""", [])

    def test_toushin3_consumables_use_g_anItemCount_not_gi(self):
        defines = extract_defines(EXTRA_INC, r"(?:T3_|R06_F_ITEM_CNT)")
        sticky = extract_sticky_locks_decl()
        funcs = "\n\n".join(extract_function(EXTRA_INC, fn) for fn in (
            "ex_arr_int_get",
            "ex_arr_int_set",
            "ex_t3_param_arr",
            "ex_t3_locks",
        ))
        compile_and_run(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

""" + defines + r"""

enum page_type { STRUCT_PAGE = 1, ARRAY_PAGE = 2 };
union vm_value { int32_t i; float f; };
struct page {
    enum page_type type;
    int nr_vars;
    union vm_value values[64];
};

static struct page g_item_cnt = { .type = ARRAY_PAGE, .nr_vars = 64 };
static struct page g_gi = { .type = ARRAY_PAGE, .nr_vars = 4 };
static struct page g_gi_elems[4];
static int gi_writes = 0;

static int32_t ex_get_global_int(const char *n1, const char *n2, int32_t def)
{ (void)n1; (void)n2; return def; }
static bool ex_set_global_int(const char *n1, const char *n2, int32_t v)
{ (void)n1; (void)n2; (void)v; return true; }
static struct page *vm_get_global_page(const char *n1, const char *n2)
{
    (void)n2;
    if (!strcmp(n1, "g_anItemCount")) return &g_item_cnt;
    if (!strcmp(n1, "gi")) return &g_gi;
    return NULL;
}
static struct page *vm_get_field_page(struct page *p, const char *n1, const char *n2)
{ (void)p; (void)n1; (void)n2; return NULL; }
static int vm_dd_array_len(struct page *p) { return p ? p->nr_vars : 0; }
static int vm_dd_array_elem_slot(struct page *p, int i) { return p == &g_gi ? i : -1; }
static struct page *vm_safe_get_page(int slot)
{ return (slot >= 0 && slot < 4) ? &g_gi_elems[slot] : NULL; }
static int32_t vm_get_field_int(struct page *p, const char *n1, const char *n2, int32_t def)
{ (void)p; (void)n1; (void)n2; return 1; }
static void vm_set_field_int(struct page *p, const char *n1, const char *n2, int32_t v)
{ (void)p; (void)n1; (void)n2; (void)v; gi_writes++; }

""" + sticky + "\n" + funcs + r"""

int main(void)
{
    g_item_cnt.values[0].i = 1;    /* 1001: non-target */
    g_item_cnt.values[1].i = 5;    /* 1002: 世色癌 HP pill -> 999 */
    g_item_cnt.values[2].i = 2;    /* 1003: non-target */
    g_item_cnt.values[4].i = 3;    /* 1005: mushroom -> 99 */
    g_item_cnt.values[5].i = 0;    /* 1006: unowned -> stay 0 */
    g_item_cnt.values[6].i = 1;    /* 1007: -> 99 */
    g_item_cnt.values[7].i = 99;   /* 1008: already 99 */
    g_item_cnt.values[8].i = 7;    /* 1009: haniwa charm -> 99 */
    g_item_cnt.values[9].i = 1;    /* 1010: m_nMax=1 -> stay 1 */
    g_item_cnt.values[50].i = 2;   /* 1051: annex module -> stay 2 */

    ex_t3_locks(1 << 4, false);
    assert(gi_writes == 0);
    assert(g_item_cnt.values[0].i == 1);
    assert(g_item_cnt.values[1].i == 999);
    assert(g_item_cnt.values[2].i == 2);
    assert(g_item_cnt.values[4].i == 99);
    assert(g_item_cnt.values[5].i == 0);
    assert(g_item_cnt.values[6].i == 99);
    assert(g_item_cnt.values[7].i == 99);
    assert(g_item_cnt.values[8].i == 99);
    assert(g_item_cnt.values[9].i == 1);
    assert(g_item_cnt.values[50].i == 2);

    /* Never lowers a pill count already above 999 (e.g. 1200 in normal mode). */
    g_item_cnt.values[1].i = 1200;
    ex_t3_locks(1 << 4, true);
    assert(g_item_cnt.values[1].i == 1200);
    return 0;
}
""", [])

    def test_pascha3_real_caps_and_capacity_limits(self):
        defines = extract_defines(EXTRA_INC, r"EX_KEY_")
        funcs = "\n\n".join(extract_function(EXTRA_INC, fn) for fn in (
            "ex_cint_read",
            "ex_cint_write_xor",
            "ex_field_cint_read",
            "ex_field_cint_write",
            "ex_json_int",
            "ex_json_cheat_is",
            "ex_p3_cap_total",
            "ex_p3_populate",
            "ex_p3_locks",
            "ex_p3_action",
        ))
        compile_and_run(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"

""" + defines + r"""

enum page_type { STRUCT_PAGE = 1, ARRAY_PAGE = 2 };
union vm_value { int32_t i; float f; };
struct page {
    enum page_type type;
    int nr_vars;
    union vm_value values[4];
    const char *name;
    struct page *f_a, *f_b, *f_c, *f_d, *f_e, *f_f, *f_g, *f_h;
};

struct ain { int dummy; };
static struct ain g_ain;
static struct ain *ain = &g_ain;
static int ain_get_library(struct ain *a, const char *name)
{
    (void)a;
    return !strcmp(name, "ValueEncryption") ? 0 : -1;
}
static int32_t vm_dd_clamp(int32_t n, int32_t lo, int32_t hi) { return n < lo ? lo : n > hi ? hi : n; }

static struct page p3_gp, p3_money, p3_ap, p3_aplim;
static struct page p3_units = { .type = ARRAY_PAGE, .nr_vars = 1 };
static struct page p3_u, p3_lv, p3_exp, p3_explim, p3_bp, p3_hp, p3_sp, p3_ten;
static struct page p3_cap, p3_cap_arr = { .type = ARRAY_PAGE, .nr_vars = 2 };
static struct page p3_cap_el[2], p3_cap_tot[2];
static struct page p3_cp, p3_cp_arr = { .type = ARRAY_PAGE, .nr_vars = 2 };
static struct page p3_ch[2], p3_fav[2], p3_favlim[2];

static struct page *ex_p3_unit_list(void) { return &p3_units; }
static struct page *vm_get_global_page(const char *n1, const char *n2)
{
    (void)n2;
    if (!strcmp(n1, "g_cGameParam")) return &p3_gp;
    if (!strcmp(n1, "g_cCharacterParam")) return &p3_cp;
    return NULL;
}
static struct page *vm_get_field_page(struct page *p, const char *n1, const char *n2)
{
    (void)n2;
    if (p == &p3_gp) {
        if (!strcmp(n1, "m_nMoney")) return &p3_money;
        if (!strcmp(n1, "m_nActionPoint")) return &p3_ap;
        if (!strcmp(n1, "m_nActionPointLimit")) return &p3_aplim;
    } else if (p == &p3_u) {
        if (!strcmp(n1, "m_nLevel")) return &p3_lv;
        if (!strcmp(n1, "m_nExp")) return &p3_exp;
        if (!strcmp(n1, "m_nExpLimit")) return &p3_explim;
        if (!strcmp(n1, "m_nBp")) return &p3_bp;
        if (!strcmp(n1, "m_nHp")) return &p3_hp;
        if (!strcmp(n1, "m_nSp")) return &p3_sp;
        if (!strcmp(n1, "m_nTension")) return &p3_ten;
        if (!strcmp(n1, "m_cCapacity")) return &p3_cap;
    } else if (p == &p3_cap && !strcmp(n1, "m_acBase")) {
        return &p3_cap_arr;
    } else if ((p == &p3_cap_el[0] || p == &p3_cap_el[1]) && !strcmp(n1, "m_nTotalValue")) {
        return p->f_a;
    } else if (p == &p3_cp && !strcmp(n1, "m_acBase")) {
        return &p3_cp_arr;
    } else if (p == &p3_ch[0] || p == &p3_ch[1]) {
        if (!strcmp(n1, "m_nFavorability")) return p->f_a;
        if (!strcmp(n1, "m_nFavorabilityLimit")) return p->f_b;
    }
    return NULL;
}
static int vm_dd_array_len(struct page *p) { return p ? p->nr_vars : 0; }
static int vm_dd_array_elem_slot(struct page *p, int i)
{
    if (p == &p3_units) return 1 + i;
    if (p == &p3_cap_arr) return 10 + i;
    if (p == &p3_cp_arr) return 20 + i;
    return -1;
}
static struct page *vm_safe_get_page(int slot)
{
    if (slot == 1) return &p3_u;
    if (slot == 10 || slot == 11) return &p3_cap_el[slot - 10];
    if (slot == 20 || slot == 21) return &p3_ch[slot - 20];
    return NULL;
}
static char *ex_get_cstring_utf8(struct page *p, const char *n)
{
    (void)n;
    return strdup((p && p->name) ? p->name : "");
}

""" + funcs + r"""

static void set_ci(struct page *p, int32_t v)
{
    p->type = STRUCT_PAGE;
    p->nr_vars = 4;
    p->values[0].i = v;
    p->values[1].i = v;
    p->values[2].i = v;
}

static void send(const char *json)
{
    cJSON *act = cJSON_Parse(json);
    assert(act != NULL);
    ex_p3_action(act);
    cJSON_Delete(act);
}

int main(void)
{
    p3_gp.type = STRUCT_PAGE;
    p3_u.type = STRUCT_PAGE; p3_u.name = "Yuki";
    p3_cap.type = STRUCT_PAGE;
    p3_cp.type = STRUCT_PAGE;
    set_ci(&p3_money, 500);
    set_ci(&p3_ap, 1);
    set_ci(&p3_aplim, 4);
    set_ci(&p3_lv, 5);
    set_ci(&p3_exp, 10);
    set_ci(&p3_explim, 250);
    set_ci(&p3_bp, 3);
    set_ci(&p3_hp, 20);
    set_ci(&p3_sp, 5);
    set_ci(&p3_ten, 10);
    set_ci(&p3_cap_tot[0], 320);
    set_ci(&p3_cap_tot[1], 75);
    p3_cap_el[0] = (struct page){ .type = STRUCT_PAGE, .f_a = &p3_cap_tot[0] };
    p3_cap_el[1] = (struct page){ .type = STRUCT_PAGE, .f_a = &p3_cap_tot[1] };
    set_ci(&p3_fav[0], 10); set_ci(&p3_favlim[0], 300);
    set_ci(&p3_fav[1], 10); set_ci(&p3_favlim[1], 1500); /* over 999 cap */
    p3_ch[0] = (struct page){ .type = STRUCT_PAGE, .f_a = &p3_fav[0], .f_b = &p3_favlim[0] };
    p3_ch[1] = (struct page){ .type = STRUCT_PAGE, .f_a = &p3_fav[1], .f_b = &p3_favlim[1] };

    /* 1. populate exports hpMax and spMax from m_cCapacity.m_acBase[0/1]. */
    cJSON *root = cJSON_CreateObject();
    ex_p3_populate(root);
    cJSON *c0 = cJSON_GetArrayItem(cJSON_GetObjectItem(root, "exCharacters"), 0);
    assert(cJSON_GetObjectItem(c0, "hpMax")->valueint == 320);
    assert(cJSON_GetObjectItem(c0, "spMax")->valueint == 75);
    cJSON_Delete(root);

    /* 2. Locks clamp AP to m_nActionPointLimit (4, never 10), HP/SP to capacity, favorability <= 999. */
    ex_p3_locks((1 << 1) | (1 << 2) | (1 << 3));
    assert(p3_ap.values[0].i == 4);
    assert(p3_hp.values[0].i == 320 && p3_sp.values[0].i == 75 && p3_ten.values[0].i == 100);
    assert(p3_fav[0].values[0].i == 300 && p3_fav[1].values[0].i == 999);

    /* AP limit > 9 capped at 9; AP limit == 0 leaves AP untouched. */
    set_ci(&p3_aplim, 20); set_ci(&p3_ap, 1);
    ex_p3_locks(1 << 1);
    assert(p3_ap.values[0].i == 9);
    set_ci(&p3_aplim, 0); set_ci(&p3_ap, 0);
    ex_p3_locks(1 << 1);
    assert(p3_ap.values[0].i == 0);

    /* 3. Actions enforce SetMoney (999999), SetActionPoint (<= apLimit <= 9), GetExpLimit, HP/SP caps. */
    set_ci(&p3_aplim, 6);
    send("{\"gold\":99999999,\"ap\":99}");
    assert(p3_money.values[0].i == 999999);
    assert(p3_ap.values[0].i == 6);
    send("{\"addGold\":500000}");
    assert(p3_money.values[0].i == 999999);
    send("{\"exCharEdit\":{\"target\":0,\"exp\":5000,\"hp\":9999,\"sp\":999}}");
    assert(p3_exp.values[0].i == 250);
    assert(p3_hp.values[0].i == 320);
    assert(p3_sp.values[0].i == 75);
    return 0;
}
""", [ROOT / "src/cJSON.c"], ["-lm"])

    def test_haharanman_real_caps_ap_exp_mental_refresh(self):
        funcs = "\n\n".join(extract_function(EXTRA_INC, fn) for fn in (
            "ex_json_int",
            "ex_json_cheat_is",
            "ex_hhr_ap_limit",
            "ex_hhr_exp_limit",
            "ex_hhr_refill",
            "ex_hhr_action",
        ))
        compile_and_run(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "cJSON.h"

struct page { int32_t ap, lv, exp, add_ap, mental, refresh, days; };
static struct page g_gp, g_hp;
static int assist_mask = 0;

static int32_t vm_dd_clamp(int32_t n, int32_t lo, int32_t hi) { return n < lo ? lo : n > hi ? hi : n; }
static struct page *vm_get_global_page(const char *n1, const char *n2)
{
    (void)n2;
    if (!strcmp(n1, "g_cGameParam")) return &g_gp;
    if (!strcmp(n1, "g_cHeroParam")) return &g_hp;
    return NULL;
}
static int32_t *hhr_ptr(struct page *p, const char *n)
{
    if (!strcmp(n, "m_nActionPoint")) return &p->ap;
    if (!strcmp(n, "m_nLevel")) return &p->lv;
    if (!strcmp(n, "m_nExp")) return &p->exp;
    if (!strcmp(n, "m_nAddActionPointLimit")) return &p->add_ap;
    if (!strcmp(n, "m_nMental")) return &p->mental;
    if (!strcmp(n, "m_nRefreshPoint")) return &p->refresh;
    if (!strcmp(n, "m_nLimitOfDays")) return &p->days;
    return NULL;
}
static int32_t ex_hhr_read(struct page *p, const char *n, int32_t def)
{ int32_t *f = hhr_ptr(p, n); return f ? *f : def; }
static void ex_hhr_write(struct page *p, const char *n, int32_t v)
{ int32_t *f = hhr_ptr(p, n); if (f) *f = v; }
static void ex_hhr_config_assists(int mask, bool one_shot)
{ (void)one_shot; assist_mask = mask; }

""" + funcs + r"""

static void send(const char *json)
{
    cJSON *act = cJSON_Parse(json);
    assert(act != NULL);
    ex_hhr_action(act);
    cJSON_Delete(act);
}

int main(void)
{
    /* Lv 0 start: AP limit = 5, mental = 100, refresh = 3 (never 99!). */
    g_hp = (struct page){ .ap = 1, .lv = 0, .exp = 0, .add_ap = 0 };
    g_gp = (struct page){ .mental = 40, .refresh = 1, .days = 10 };
    ex_hhr_refill((1 << 0) | (1 << 1));
    assert(g_hp.ap == 5 && g_gp.mental == 100 && g_gp.refresh == 3);

    /* Lv 10 + 3 bonus AP limit = 18. */
    g_hp.lv = 10; g_hp.add_ap = 3; g_hp.ap = 2;
    ex_hhr_refill(1 << 0);
    assert(g_hp.ap == 18);

    /* Actions clamp lv to 0..15, ap to 0..apLimit, exp to 0..EX_tbl[lv], mental 0..100, refresh 0..3. */
    g_hp.add_ap = 0;
    send("{\"lv\":0,\"ap\":99,\"exp\":999,\"mental\":500,\"refresh\":99}");
    assert(g_hp.lv == 0 && g_hp.ap == 5 && g_hp.exp == 10 && g_gp.mental == 100 && g_gp.refresh == 3);

    /* Combined lv + ap + exp applies lv first so ap & exp use the new Lv 5 limits (10 & 55). */
    send("{\"lv\":5,\"ap\":99,\"exp\":999}");
    assert(g_hp.lv == 5 && g_hp.ap == 10 && g_hp.exp == 55);

    /* Lv > 15 clamped to 15 (apLimit = 20, expLimit = 100). */
    send("{\"lv\":99,\"ap\":99,\"exp\":999}");
    assert(g_hp.lv == 15 && g_hp.ap == 20 && g_hp.exp == 100);
    return 0;
}
""", [ROOT / "src/cJSON.c"], ["-lm"])

    def test_pastelchime2_maxitems_heroines_only_and_999_cap(self):
        defines = extract_defines(EXTRA_INC, r"PC2_")
        extra_src = (ROOT / EXTRA_INC).read_text(encoding="utf-8")
        m_struct = re.search(r"struct pc2_battle_patch \{[\s\S]*?\};", extra_src)
        assert m_struct is not None
        funcs = "\n\n".join(extract_function(EXTRA_INC, fn) for fn in (
            "ex_json_int",
            "ex_json_cheat_is",
            "ex_arr_int_get",
            "ex_arr_int_set",
            "ex_pc2_heal_all",
            "ex_pc2_onehit_enemies",
            "ex_pc2_sync_battle_ally",
            "ex_pc2_action",
        ))
        compile_and_run(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "cJSON.h"

enum page_type { STRUCT_PAGE = 1, ARRAY_PAGE = 2 };
union vm_value { int32_t i; float f; };
struct page {
    enum page_type type;
    int nr_vars;
    union vm_value values[8];
    int32_t like_lv, like, love, ino, icnt, istack;
    struct page *mx;
};

static int32_t g_max_item = 10;
static struct page chr_arr = { .type = ARRAY_PAGE, .nr_vars = 14 };
static struct page chr_u[14], chr_mx[14];
static struct page item_arr = { .type = ARRAY_PAGE, .nr_vars = 2 };
static struct page item_u[2];

static int32_t vm_dd_clamp(int64_t v, int32_t lo, int32_t hi)
{ return v < lo ? lo : v > hi ? hi : (int32_t)v; }

static int32_t ex_get_global_int(const char *n1, const char *n2, int32_t def)
{
    (void)n2;
    if (!strcmp(n1, "\x8d\xc5\x91\xe5\x8c\xc2\x90\x94")) return g_max_item;
    if (!strcmp(n1, "\x67\x5f\x90\xed\x93\xac\x89\xe6\x96\xca\x83\x5e\x83\x43\x83\x76")) return -1;
    return def;
}
static struct page *vm_get_global_page(const char *n1, const char *n2)
{
    (void)n2;
    if (!strcmp(n1, "CHR")) return &chr_arr;
    if (!strcmp(n1, "ITEM")) return &item_arr;
    return NULL;
}
static int vm_dd_array_len(struct page *p) { return p ? p->nr_vars : 0; }
static int vm_dd_array_elem_slot(struct page *p, int i)
{
    if (p == &chr_arr && i >= 0 && i < 14) return 10 + i;
    if (p == &item_arr && i >= 0 && i < 2) return 40 + i;
    return -1;
}
static struct page *vm_safe_get_page(int slot)
{
    if (slot >= 10 && slot < 24) return &chr_u[slot - 10];
    if (slot >= 40 && slot < 42) return &item_u[slot - 40];
    return NULL;
}
static struct page *vm_get_field_page(struct page *p, const char *n1, const char *n2)
{
    (void)n2;
    if (p && !strcmp(n1, "\x63\x8d\xc5\x91\xe5")) return p->mx;
    return NULL;
}
static int32_t *pc2_f(struct page *p, const char *n)
{
    if (!p || !n) return NULL;
    if (!strcmp(n, "\x63\x8d\x44\x8a\xb4\x83\x8c\x83\x78\x83\x8b")) return &p->like_lv;
    if (!strcmp(n, "\x63\x8d\x44\x8a\xb4\x92\x6c")) return &p->like;
    if (!strcmp(n, "\x63\x97\xf6\x88\xa4\x92\x6c")) return &p->love;
    if (!strcmp(n, "\x69\x94\xd4\x8d\x86")) return &p->ino;
    if (!strcmp(n, "\x69\x8c\xc2\x90\x94")) return &p->icnt;
    if (!strcmp(n, "\x69\x8f\x64\x95\xa1")) return &p->istack;
    return NULL;
}
static int32_t vm_get_field_int(struct page *p, const char *n1, const char *n2, int32_t def)
{ (void)n2; int32_t *f = pc2_f(p, n1); return f ? *f : def; }
static void vm_set_field_int(struct page *p, const char *n1, const char *n2, int32_t v)
{ (void)n2; int32_t *f = pc2_f(p, n1); if (f) *f = v; }

""" + defines + "\n" + m_struct.group(0) + "\n" + funcs + r"""

static void send(const char *json)
{
    cJSON *act = cJSON_Parse(json);
    assert(act != NULL);
    ex_pc2_action(act, false);
    cJSON_Delete(act);
}

int main(void)
{
    for (int i = 1; i < 14; i++) {
        chr_u[i].type = STRUCT_PAGE;
        chr_u[i].mx = &chr_mx[i];
        chr_mx[i].type = ARRAY_PAGE; chr_mx[i].nr_vars = 5;
        chr_mx[i].values[1].i = 100;
    }
    /* Male classmates CHR[2..9] must NOT be modified by maxAffection. */
    chr_u[2].like = 12; chr_u[2].love = 0;
    chr_u[9].like = 34; chr_u[9].love = 0;
    /* Heroines CHR[10..13]: lv 1 -> 500, lv 7 -> 650, valid higher value 700 kept, legacy 2000 repaired. */
    chr_u[10].like_lv = 1; chr_u[10].like = 50;
    chr_u[11].like_lv = 7; chr_u[11].like = 100;
    chr_u[12].like_lv = 1; chr_u[12].like = 700;
    chr_u[13].like_lv = 4; chr_u[13].like = 2000;

    send("{\"cheat\":\"maxAffection\"}");
    assert(chr_u[2].like == 12 && chr_u[2].love == 0);
    assert(chr_u[9].like == 34 && chr_u[9].love == 0);
    assert(chr_u[10].like == 500 && chr_u[10].love == 999);
    assert(chr_u[11].like == 650 && chr_u[11].love == 999);
    assert(chr_u[12].like == 700 && chr_u[12].love == 999);
    assert(chr_u[13].like == 560 && chr_u[13].love == 999);

    /* exCharEdit clamps love/romance to 0..999 (never > 999 warning). */
    send("{\"exCharEdit\":{\"target\":10,\"love\":5000,\"romance\":9999}}");
    assert(chr_u[10].like == 999 && chr_u[10].love == 999);

    /* maxItems respects global 最大個数 (default 10, never hardcoded 99). */
    item_u[0] = (struct page){ .ino = 10, .icnt = 1, .istack = 1 };
    item_u[1] = (struct page){ .ino = 20, .icnt = 1, .istack = 0 };
    send("{\"cheat\":\"maxItems\"}");
    assert(item_u[0].icnt == 10 && item_u[1].icnt == 1);
    g_max_item = 25;
    send("{\"cheat\":\"maxItems\"}");
    assert(item_u[0].icnt == 25 && item_u[1].icnt == 1);
    return 0;
}
""", [ROOT / "src/cJSON.c"], ["-lm"])

    def test_harukaninja_afind_index_lerp_populate_and_boost_caps(self):
        defines = extract_defines(EXTRA_INC, r"EX_KEY_HARUKANINJA")
        funcs = "\n\n".join(extract_function(EXTRA_INC, fn) for fn in (
            "ex_json_int",
            "ex_json_cheat_is",
            "ex_arr_int_get",
            "ex_hn_cint_read",
            "ex_hn_cint_write",
            "ex_hn_field_read",
            "ex_hn_field_write",
            "ex_hn_indexed_elem",
            "ex_hn_lerp_stat",
            "ex_hn_heal_all",
            "ex_hn_onehit_enemies",
            "ex_hn_populate",
            "ex_hn_action",
        ))
        compile_and_run(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"

""" + defines + r"""

enum page_type { STRUCT_PAGE = 1, ARRAY_PAGE = 2 };
union vm_value { int32_t i; float f; };
struct page {
    enum page_type type;
    int nr_vars;
    union vm_value values[8];
    const char *name;
    struct page *base, *idx;
    struct page *lv, *exp, *min_hp, *max_hp, *hp, *min_sp, *max_sp, *sp;
    struct page *min_atk, *max_atk, *atk, *min_def, *max_def, *def, *min_spd, *max_spd, *spd, *space;
};

static int32_t vm_dd_clamp(int64_t v, int32_t lo, int32_t hi)
{ return v < lo ? lo : v > hi ? hi : (int32_t)v; }

static struct page g_pp, g_pp_base = { .type = ARRAY_PAGE, .nr_vars = 2 };
static struct page g_pp_idx  = { .type = ARRAY_PAGE, .nr_vars = 2, .values = { {.i = 2}, {.i = 0} } };
static struct page g_bu, g_bu_base = { .type = ARRAY_PAGE, .nr_vars = 2 };
static struct page g_bu_idx  = { .type = ARRAY_PAGE, .nr_vars = 2, .values = { {.i = 0}, {.i = 2} } };
static struct page p_el[2], u_el[2];
static struct page pf[2][13], uf[2][8];

static struct page *vm_get_global_page(const char *n1, const char *n2)
{
    (void)n2;
    if (!strcmp(n1, "g_cPlayerParam")) return &g_pp;
    if (!strcmp(n1, "g_cBattleUnitParam")) return &g_bu;
    return NULL;
}
static int vm_dd_array_len(struct page *p) { return p ? p->nr_vars : 0; }
static int vm_dd_array_elem_slot(struct page *p, int i)
{
    if (p == &g_pp_base) return 10 + i;
    if (p == &g_bu_base) return 20 + i;
    return -1;
}
static struct page *vm_safe_get_page(int slot)
{
    if (slot == 10 || slot == 11) return &p_el[slot - 10];
    if (slot == 20 || slot == 21) return &u_el[slot - 20];
    return NULL;
}
static struct page *vm_get_field_page(struct page *p, const char *n1, const char *n2)
{
    (void)n2;
    if (!p || !n1) return NULL;
    if (!strcmp(n1, "m_acBase")) return p->base;
    if (!strcmp(n1, "m_acIndex") || !strcmp(n1, "m_anIndex")) return p->idx;
    if (!strcmp(n1, "m_cLevel") || !strcmp(n1, "m_nLevel")) return p->lv;
    if (!strcmp(n1, "m_nExp")) return p->exp;
    if (!strcmp(n1, "m_nMinHitPoint")) return p->min_hp;
    if (!strcmp(n1, "m_nMaxHitPoint")) return p->max_hp;
    if (!strcmp(n1, "m_nHitPoint")) return p->hp;
    if (!strcmp(n1, "m_nMinSkillPoint")) return p->min_sp;
    if (!strcmp(n1, "m_nMaxSkillPoint")) return p->max_sp;
    if (!strcmp(n1, "m_nSkillPoint")) return p->sp;
    if (!strcmp(n1, "m_nMinAttack")) return p->min_atk;
    if (!strcmp(n1, "m_nMaxAttack")) return p->max_atk;
    if (!strcmp(n1, "m_nAttack")) return p->atk;
    if (!strcmp(n1, "m_nMinDefense")) return p->min_def;
    if (!strcmp(n1, "m_nMaxDefense")) return p->max_def;
    if (!strcmp(n1, "m_nDefense")) return p->def;
    if (!strcmp(n1, "m_nMinSpeed")) return p->min_spd;
    if (!strcmp(n1, "m_nMaxSpeed")) return p->max_spd;
    if (!strcmp(n1, "m_nSpeed")) return p->spd;
    if (!strcmp(n1, "m_nSkillSpace")) return p->space;
    return NULL;
}
static char *ex_get_cstring_utf8(struct page *p, const char *n)
{ (void)n; return strdup((p && p->name) ? p->name : ""); }

""" + funcs + r"""

static void init_ci(struct page *p, int32_t v)
{
    p->type = STRUCT_PAGE; p->nr_vars = 2;
    ex_hn_cint_write(p, v);
}

static void send(const char *json)
{
    cJSON *act = cJSON_Parse(json);
    assert(act != NULL);
    ex_hn_action(act);
    cJSON_Delete(act);
}

int main(void)
{
    g_pp.base = &g_pp_base; g_pp.idx = &g_pp_idx;
    g_bu.base = &g_bu_base; g_bu.idx = &g_bu_idx;
    for (int k = 0; k < 2; k++) {
        p_el[k].type = STRUCT_PAGE;
        p_el[k].lv = &pf[k][0]; p_el[k].exp = &pf[k][1];
        p_el[k].min_hp = &pf[k][2]; p_el[k].max_hp = &pf[k][3];
        p_el[k].min_sp = &pf[k][4]; p_el[k].max_sp = &pf[k][5];
        p_el[k].min_atk = &pf[k][6]; p_el[k].max_atk = &pf[k][7];
        p_el[k].min_def = &pf[k][8]; p_el[k].max_def = &pf[k][9];
        p_el[k].min_spd = &pf[k][10]; p_el[k].max_spd = &pf[k][11];
        p_el[k].space = &pf[k][12];
        u_el[k].type = STRUCT_PAGE;
        u_el[k].lv = &uf[k][0]; u_el[k].max_hp = &uf[k][1]; u_el[k].hp = &uf[k][2];
        u_el[k].max_sp = &uf[k][3]; u_el[k].sp = &uf[k][4];
        u_el[k].atk = &uf[k][5]; u_el[k].def = &uf[k][6]; u_el[k].spd = &uf[k][7];
        for (int j = 0; j < 8; j++) init_ci(&uf[k][j], 0);
    }
    /* Permuted m_acIndex = [2, 0]: slot 0 is p_el[1] (Haruka), slot 2 is p_el[0] (Narika). */
    p_el[1].name = "Haruka";
    init_ci(p_el[1].lv, 1); init_ci(p_el[1].exp, 0);
    init_ci(p_el[1].min_hp, 1200); init_ci(p_el[1].max_hp, 85000);
    init_ci(p_el[1].min_sp, 20); init_ci(p_el[1].max_sp, 1200);
    init_ci(p_el[1].min_atk, 200); init_ci(p_el[1].max_atk, 8000);
    init_ci(p_el[1].min_def, 250); init_ci(p_el[1].max_def, 10000);
    init_ci(p_el[1].min_spd, 200); init_ci(p_el[1].max_spd, 7500);
    init_ci(p_el[1].space, 6);

    p_el[0].name = "Narika";
    init_ci(p_el[0].lv, 250); init_ci(p_el[0].exp, 0);
    init_ci(p_el[0].min_hp, 900); init_ci(p_el[0].max_hp, 58000);
    init_ci(p_el[0].min_sp, 30); init_ci(p_el[0].max_sp, 1500);
    init_ci(p_el[0].min_atk, 160); init_ci(p_el[0].max_atk, 6800);
    init_ci(p_el[0].min_def, 140); init_ci(p_el[0].max_def, 6500);
    init_ci(p_el[0].min_spd, 280); init_ci(p_el[0].max_spd, 15000);
    init_ci(p_el[0].space, 8);

    /* 1. A_FIND resolves slot 0 -> p_el[1], slot 2 -> p_el[0], missing slot 1 -> NULL. */
    assert(ex_hn_indexed_elem(&g_pp, "m_acIndex", 0) == &p_el[1]);
    assert(ex_hn_indexed_elem(&g_pp, "m_acIndex", 1) == NULL);
    assert(ex_hn_indexed_elem(&g_pp, "m_acIndex", 2) == &p_el[0]);

    /* 2. Outside battle (u has m_nMaxHitPoint == 0): populate returns non-zero Lv-scaled stats. */
    cJSON *root = cJSON_CreateObject();
    ex_hn_populate(root);
    cJSON *chars = cJSON_GetObjectItem(root, "exCharacters");
    assert(cJSON_GetArraySize(chars) == 2);
    cJSON *c0 = cJSON_GetArrayItem(chars, 0);
    assert(!strcmp(cJSON_GetObjectItem(c0, "name")->valuestring, "Haruka"));
    assert(cJSON_GetObjectItem(c0, "hp")->valueint == 1200);
    assert(cJSON_GetObjectItem(c0, "hpMax")->valueint == 1200);
    assert(cJSON_GetObjectItem(c0, "sp")->valueint == 20);
    assert(cJSON_GetObjectItem(c0, "atk")->valueint == 200);
    assert(cJSON_GetObjectItem(c0, "def")->valueint == 250);
    assert(cJSON_GetObjectItem(c0, "spd")->valueint == 200);
    cJSON_Delete(root);

    /* 3. boostAll writes 99999 / 9999 / skillSpace=18, never downgrades Lv 250, skips inactive u. */
    send("{\"cheat\":\"boostAll\"}");
    assert(ex_hn_field_read(&p_el[1], "m_cLevel", 0) == 99);
    assert(ex_hn_field_read(&p_el[0], "m_cLevel", 0) == 250); /* preserved! */
    assert(ex_hn_field_read(&p_el[1], "m_nMinHitPoint", 0) == 99999);
    assert(ex_hn_field_read(&p_el[1], "m_nMaxHitPoint", 0) == 99999);
    assert(ex_hn_field_read(&p_el[1], "m_nMaxSkillPoint", 0) == 9999);
    assert(ex_hn_field_read(&p_el[1], "m_nMaxAttack", 0) == 9999);
    assert(ex_hn_field_read(&p_el[1], "m_nSkillSpace", 0) == 18);
    assert(ex_hn_field_read(&u_el[0], "m_nMaxHitPoint", 0) == 0); /* inactive battle slot untouched */

    /* 4. exCharEdit clamps skillSpace to 1..18, and updates active battle unit when in battle. */
    init_ci(u_el[0].max_hp, 5000); init_ci(u_el[0].hp, 2500);
    send("{\"exCharEdit\":{\"target\":0,\"skillSpace\":99,\"atk\":7777}}");
    assert(ex_hn_field_read(&p_el[1], "m_nSkillSpace", 0) == 18);
    assert(ex_hn_field_read(&u_el[0], "m_nAttack", 0) == 7777);
    return 0;
}
""", [ROOT / "src/cJSON.c"], ["-lm"])


class Section4System35TsumamiguiAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_system35_modifier_semantics import HARNESS
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        tmp = Path(cls.tmp.name)
        (tmp / "config.h").write_text("#define XSYSTEM35_SDL_VERSION 2\n")
        (tmp / "harness.c").write_text(HARNESS)
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "sdl2"], text=True).split()
        cls.binary = tmp / "harness"
        subprocess.run(
            [os.environ.get("CC", "cc"), "-g", "-Wall", "-Wno-pointer-sign", f"-I{tmp}",
             f"-I{XSYS35_SRC}", str(tmp / "harness.c")]
            + [str(XSYS35_SRC / f) for f in ("escalayer_modifier.c", "variable.c", "utfsjis.c", "cJSON.c")]
            + flags + ["-lpthread", "-lm", "-o", str(cls.binary)],
            check=True,
        )

    def run_tm1(self, setup_vals, ops, reads):
        names = {
            253: "香苗好意度",
            254: "千穂好意度",
            255: "香苗レベル",
            256: "千穂レベル",
            311: "耐久力",
            333: "愛撫",
            334: "パイズリ",
            335: "フェラ",
            336: "本番",
            337: "愛撫レベル",
            338: "パイズリレベル",
            339: "フェラレベル",
            340: "本番レベル",
            341: "レベル",
            355: "EXP",
        }
        lines = [f"name {idx} {nm.encode('cp932').hex()}" for idx, nm in names.items()]
        for idx, val in setup_vals.items():
            lines.append(f"set {idx} 0 {val}")
        lines.extend(ops)
        for r in reads:
            lines.append("state" if r == "state" else f"get {r} 0")
        out = subprocess.run([str(self.binary)], input="\n".join(lines) + "\n",
                             text=True, capture_output=True, check=True)
        rows = out.stdout.splitlines()
        self.assertEqual(len(rows), len(reads))
        return {r: json.loads(row) for r, row in zip(reads, rows)}

    def test_tsumamigui_real_caps_and_tech_exp_sentinel(self):
        # 1. Stamina action & lock enforce 50 (and repair legacy 999 -> 50).
        r = self.run_tm1({311: 12}, ["act tm1_stamina_max"], [311, "state"])
        self.assertEqual(r[311], 50)
        self.assertEqual(r["state"]["stamina"], 50)
        r = self.run_tm1({311: 999}, ["lock 1"], [311])
        self.assertEqual(r[311], 50)

        # 2. Tech max enforces 4/3/4/7, repairs legacy 10, leaves scratch V[341] untouched,
        #    and raises tech EXP V[333..336] to >= 6/4/6/4 while clamping > 98 -> 98.
        r = self.run_tm1(
            {333: 1, 334: 100, 335: 0, 336: 2, 337: 10, 338: 10, 339: 1, 340: 10, 341: 77},
            ["act tm1_tech_max"],
            [333, 334, 335, 336, 337, 338, 339, 340, 341],
        )
        self.assertEqual([r[337], r[338], r[339], r[340]], [4, 3, 4, 7])
        self.assertEqual([r[333], r[334], r[335], r[336]], [6, 98, 6, 4])
        self.assertEqual(r[341], 77)

        # 3. Heroine max sets Kanae/Chiho Lv=3 and raises affection >= 30 (preserving 45).
        r = self.run_tm1({253: 5, 254: 45, 255: 1, 256: 1}, ["act tm1_heroine_max"], [253, 254, 255, 256])
        self.assertEqual([r[253], r[254], r[255], r[256]], [30, 45, 3, 3])

        # 4. tm1_exp_add updates real tech EXP counters clamped <= 98 (< 99 TEACHME sentinel)
        #    and reflects the max in V[355] (EXP) for live state.
        r = self.run_tm1(
            {333: 2, 334: 50, 335: 90, 336: 0, 355: 0},
            ["act tm1_exp_add=20"],
            [333, 334, 335, 336, 355, "state"],
        )
        self.assertEqual([r[333], r[334], r[335], r[336]], [22, 70, 98, 20])
        self.assertEqual(r[355], 98)
        self.assertEqual(r["state"]["exp"], 98)


class Section4System3GakuenKingAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_system3_modifier_semantics import NACT_H
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        path = Path(cls.tmp.name)
        (path / "nact.h").write_text(NACT_H)
        (path / "ags.h").write_text("#pragma once\nclass AGS { public: bool save_screenshot(const char *) { return true; } };\n")
        (path / "main.cpp").write_text(r"""
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "nact.h"
#include "ags.h"
#include "system3_modifier.h"

int main(int, char **argv) {
    static NACT nact;
    nact.game_id.game = GameId::GAKUEN_KING;
    for (char **a = argv + 2; *a; a++)
        if (**a != '?') nact.var[atoi(*a)] = atoi(strchr(*a, '=') + 1);
    system3_modifier_reset(&nact);
    system3_modifier_apply_action(argv[1]);
    system3_modifier_tick(&nact);
    for (char **a = argv + 2; *a; a++)
        if (**a == '?') printf("%d ", nact.var[atoi(*a + 1)]);
}
""")
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "sdl2"], text=True).split()
        cls.binary = path / "gk_mod"
        subprocess.run(
            [os.environ.get("CXX", "c++"), "-std=c++17", "-Wall", f"-I{path}", f"-I{SYSTEM3_SRC}",
             str(path / "main.cpp"), str(SYSTEM3_SRC / "system3_modifier.cpp"), *flags, "-pthread",
             "-o", str(cls.binary)],
            check=True,
        )

    def run_gk(self, action, values, wanted):
        out = subprocess.check_output(
            [str(self.binary), action, *(f"{k}={v}" for k, v in values.items()), *(f"?{v}" for v in wanted)],
            text=True,
        )
        return [int(v) for v in out.split()]

    def test_gakuenking_stats_boost_real_caps(self):
        wanted = (58, 59, 60, 61, 63, 64, 65, 66, 67, 68, 69, 70)
        # Normal follower: loyalty -> 100, subjects -> 10, special uses -> 9.
        res = self.run_gk("gk_stats_boost", {58: 25, 59: 100, 60: 200, 61: 200, 63: 10, 64: 10, 65: 1, 66: 3, 67: 2, 68: 3, 69: 4, 70: 5}, wanted)
        self.assertEqual(res, [100, 9999, 9999, 9999, 99, 99, 9, 9, 10, 10, 10, 10])

        # Hidehiko starts at V[58] = 1000: must be preserved without lowering.
        res_h = self.run_gk("gk_stats_boost", {58: 1000, 60: 500, 61: 500, 65: 0, 66: 9}, (58, 65, 66))
        self.assertEqual(res_h, [1000, 9, 9])


if __name__ == "__main__":
    unittest.main()
