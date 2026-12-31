#!/usr/bin/env python3
"""Evenicle modifiers: the real locks and edits on records laid out as in Evenicle.ain."""
from pathlib import Path
import sys
import unittest

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from test_evenicle2_regressions import compile_and_run, ROOT
from test_modifier_cint_regressions import MODIFIER_C, extract_defines
from test_modifier_own_side_regressions import COMMON
from test_vm_reign_regressions import extract_function

HARNESS = r"""
enum { FN_MAIN_LOOP, FN_FULL_HP, FN_TITLE, NR_FUNCTIONS };
struct ain_function { const char *name; int nr_args; };
static struct ain { struct ain_function functions[NR_FUNCTIONS]; } *ain = &(struct ain){ {
    [FN_MAIN_LOOP] = { "CGame@Run", 2 }, [FN_FULL_HP] = { EV_FN_FINAL_MAX_HP, 1 }, [FN_TITLE] = { "title", 0 } } };
static int ain_get_function(struct ain *a, const char *name)
{
    for (int i = 0; i < NR_FUNCTIONS; i++)
        if (!strcmp(a->functions[i].name, name)) return i;
    return -1;
}
static struct { int fno; } call_stack[4];
static int call_stack_ptr;
static bool dg_callbegin_pending;
static union vm_value { int32_t i; float f; void *ref; } stack[4];
static int stack_ptr;
static void stack_push(int32_t v) { stack[stack_ptr++].i = v; }
static union vm_value stack_pop(void) { return stack[--stack_ptr]; }

/* Characters 1 and 2 are playable, 3 is an enemy with the same kind of record. */
static struct page status[4], refs[4], data[4], enc, game = { .sub = { {"m_clEncountData", &enc} } };
static struct page statuses = { .len = 4, .elem = refs }, datas = { .len = 4, .elem = data };
static const int hp_bonus = 30;
static void vm_call(int fno, int slot)
{
    assert(fno == FN_FULL_HP && slot == -1 && !dg_callbegin_pending);
    int no = stack_pop().i;
    stack_push(*field(&status[no], EV_F_MAX_HP_CN) + (no == 1 ? hp_bonus : 0));
}

static int s_ev_glob_game = 0, s_ev_glob_status = 1, s_ev_glob_chara = 2, s_ev_glob_battle = -1;
static struct page *vm_get_global_page_idx(int i) { return i == 0 ? &game : i == 1 ? &statuses : &datas; }
static union vm_value *vm_get_struct_member(struct page *p, const char *n, const char *n2) { (void)p; (void)n; (void)n2; return NULL; }
static struct page *vm_ev_get_status_param_at(struct page *arr, int i) { return vm_get_field_page(&arr->elem[i], "rf", NULL); }
static void vm_inspect_evenicle_ain(void) {}
static bool vm_ev_is_on_title_screen(void) { return false; }
static void vm_ev_apply_enemy_1hp(struct page *bt) { (void)bt; }
static int32_t money;
static int32_t vm_ev_get_money(void) { return money; }
static void vm_ev_set_money(int32_t v) { money = v; }

FUNCS

/* The level-up of the game: HP, and attack or magic. */
static int32_t level_up_value(int32_t base, int lv, bool hp)
{
    int32_t v = base;
    for (int i = 2; i <= lv; i++) {
        float rate = i >= 51 ? (hp ? 1.01f : 1.03f) : i >= 41 ? (hp ? 1.03f : 1.05f) : i >= 21 ? 1.05f : i >= 11 ? 1.08f : 1.1f;
        v = (int32_t)(v * rate + 0.005f);
        if (hp && (i == 11 || i == 21)) v += 100;
        if (hp && (i == 31 || i == 41)) v += 200;
    }
    return v;
}

static void reset(int lv)
{
    for (int i = 1; i < 4; i++) {
        refs[i] = (struct page){ .sub = { {"rf", &status[i]} } };
        data[i] = (struct page){ .f = { {EV_F_PARTY_SET_CN, i < 3 ? 2 : 0} } };
        status[i] = (struct page){ .f = {
            {"charaNo", i}, {"bIsUse", 1}, {EV_F_LV_CN, lv}, {EV_F_HP_CN, 7},
            {EV_F_MAX_HP_CN, level_up_value(150, lv, true)}, {EV_F_BASE_HP_CN, 150},
            {EV_F_ATK_CN, level_up_value(20, lv, false)}, {EV_F_BASE_ATK_CN, 20},
            {EV_F_SPD_CN, 40}, {EV_F_BASE_SPD_CN, 15}, {EV_F_SKILL_P_CN, 2}, {EV_F_BP_CN, 1} } };
    }
}

static void edit(int no, const char *json)
{
    cJSON *ce = cJSON_Parse(json);
    assert(ce);
    vm_ev_apply_char_edit(&status[no], no, ce);
    cJSON_Delete(ce);
}

int main(void)
{
    call_stack[0].fno = FN_TITLE;
    call_stack_ptr = 1;

    /* Full HP includes what skills and equipment add, and the enemy gets nothing. */
    reset(1);
    vm_enforce_evenicle_locks(LOCK_EV_ALLY_FULL_HP | LOCK_EV_INF_SKILL_P | LOCK_EV_INF_BP);
    assert(GET(status[1], EV_F_HP_CN) == 150 + hp_bonus && GET(status[2], EV_F_HP_CN) == 150);
    assert(GET(status[1], EV_F_SKILL_P_CN) == 99 && GET(status[1], EV_F_BP_CN) == 5);
    assert(GET(status[3], EV_F_HP_CN) == 7 && GET(status[3], EV_F_SKILL_P_CN) == 2 && GET(status[3], EV_F_BP_CN) == 1);
    edit(1, "{\"hp\":99999}");
    assert(GET(status[1], EV_F_HP_CN) == 150 + hp_bonus);

    /* The 999 of older versions did not fit into the two digits of the game. */
    GET(status[1], EV_F_SKILL_P_CN) = 999;
    vm_enforce_evenicle_locks(LOCK_EV_INF_SKILL_P);
    assert(GET(status[1], EV_F_SKILL_P_CN) == 99);

    /* The ranges of the game's own setters. */
    reset(1);
    edit(1, "{\"lv\":500,\"hpMax\":500000,\"atk\":50000,\"spd\":50000,\"skillP\":5000,\"bp\":9}");
    assert(GET(status[1], EV_F_LV_CN) == 99 && GET(status[1], EV_F_MAX_HP_CN) == 9999);
    assert(GET(status[1], EV_F_ATK_CN) == 9999 && GET(status[1], EV_F_SPD_CN) == 999);
    assert(GET(status[1], EV_F_SKILL_P_CN) == 99 && GET(status[1], EV_F_BP_CN) == 5);

    /* An edit survives the next level-up without being multiplied by all the former ones. */
    for (int lv = 1; lv < 99; lv += 7) {
        reset(lv);
        int hp = GET(status[1], EV_F_MAX_HP_CN) + 500, atk = GET(status[1], EV_F_ATK_CN) + 200;
        char json[80];
        snprintf(json, sizeof json, "{\"hpMax\":%d,\"atk\":%d,\"spd\":60}", hp, atk);
        edit(1, json);
        assert(GET(status[1], EV_F_MAX_HP_CN) == hp && GET(status[1], EV_F_ATK_CN) == atk);
        assert(GET(status[1], EV_F_BASE_SPD_CN) == 35);
        int next_hp = level_up_value(GET(status[1], EV_F_BASE_HP_CN), lv + 1, true);
        int next_atk = level_up_value(GET(status[1], EV_F_BASE_ATK_CN), lv + 1, false);
        assert(next_hp >= hp * 0.98 && next_hp <= hp * 1.12 + 200);
        assert(next_atk >= atk * 0.93 && next_atk <= atk * 1.17);
    }

    /* Money waits for the main loop: a new game checks "enough money" while it loads. */
    vm_enforce_evenicle_locks(LOCK_EV_INFINITE_MONEY);
    assert(money == 0);
    call_stack[1].fno = FN_MAIN_LOOP;
    call_stack_ptr = 2;
    vm_enforce_evenicle_locks(LOCK_EV_INFINITE_MONEY);
    assert(money == 9999999);
    assert(stack_ptr == 0);
    return 0;
}
"""


class EvenicleModifierTests(unittest.TestCase):
    def test_locks_and_edits(self):
        funcs = "\n\n".join(extract_function(MODIFIER_C, name) for name in (
            "vm_ev_game_loop_running", "vm_ev_level_growth", "vm_ev_set_stat_with_base", "vm_ev_full_hp",
            "vm_ev_fill_hp", "vm_ev_is_playable_chara", "vm_ev_apply_char_edit",
            "vm_enforce_evenicle_locks"))
        defines = extract_defines(MODIFIER_C, r"(?:LOCK_)?EV_")
        source = COMMON.replace('#include "cJSON.h"', '#include <stdio.h>\n#include "cJSON.h"') + defines
        compile_and_run(source + HARNESS.replace("FUNCS", funcs), [ROOT / "src/cJSON.c"], ["-lm", "-lpthread"])


if __name__ == "__main__":
    unittest.main()
