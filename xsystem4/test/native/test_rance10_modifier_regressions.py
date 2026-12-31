#!/usr/bin/env python3
"""Rance X modifiers: the real locks on records laid out as in Rance10.ain."""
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
enum { FN_BATTLE, FN_BAR_CHANGE, FN_BAR_RESET, FN_HP_SET, FN_AP_SET, FN_AP_MAX, FN_MEAL, FN_POINT_SET, NR_FUNCTIONS };
struct ain_function { const char *name; int nr_args; };
struct string { const char *text; };
static struct string *strings[2] = { &(struct string){ "a" }, &(struct string){ "whosyourdaddy" } };
static struct ain { struct ain_function functions[NR_FUNCTIONS]; int nr_strings; struct string **strings; } *ain = &(struct ain){ {
    { "SceneBattle@Run", 0 }, { "BattleHpBar@ChangeValue", 1 }, { "BattleHpBar@ResetBaseValue", 0 },
    { "Party@Hp::set", 1 }, { "ActionPoint@Value::set", 1 }, { "PlayerCommonParam@MaxAp::get", 0 },
    { "SceneFoodTicket@Run", 0 }, { "PartyBonusSwitcher@SetPoint", 1 } }, 1, strings };
static int ain_get_function(struct ain *a, char *name)
{
    for (int i = 0; i < NR_FUNCTIONS; i++)
        if (!strcmp(a->functions[i].name, name)) return i;
    assert(!"unknown function");
    return -1;
}
static struct { int fno, struct_page; } call_stack[4];
static int call_stack_ptr;

/* The slots of the records, see vm_safe_get_page. */
enum { S_PARTY = 20, S_PCP, S_AP, S_SCENE, S_BONUS };
static struct page party_status, party, ap, enemy, bonus, bars[2], bar_list = { .len = 2, .elem = bars };
static struct page scene = { .sub = { {"m_hpBar", &bar_list} } }, context = { .sub = { {"<Ap>", &ap} } }, pcp;
static struct page *slot_page(int slot) { return slot == S_SCENE ? &scene : vm_safe_get_page(slot); }
#define vm_safe_get_page slot_page
static bool page_index_valid(int slot) { return slot > 0; }
static int vm_dd_get_field_slot(struct page *p, const char *n, const char *n2) { (void)n2; assert(vm_get_field_page(p, n, NULL) == &ap); return S_AP; }
static const int s_glob_party = 0, s_glob_pcp = 1, s_glob_battle_ctx = 2, s_glob_enemy = 3, s_glob_party_bonus = 4;
static struct page *in_battle;
static struct page *vm_get_global_page_idx(int i) { return i == 4 ? &bonus : i == 0 ? &party : i == 1 ? &pcp : i == 2 ? in_battle : in_battle ? &enemy : NULL; }
union vm_value { int32_t i; float f; void *ref; };
static union vm_value global_get(int i) { return (union vm_value){ .i = i == 4 ? S_BONUS : i == 0 ? S_PARTY : S_PCP }; }
static union vm_value *vm_get_struct_member(struct page *p, const char *n, const char *n2) { (void)p; (void)n; (void)n2; return NULL; }
static void vm_inspect_mod_streamer_ain(void) {}
static void vm_cure_and_boost_leaders(bool a, bool b) { (void)a; (void)b; assert(0); }
static int vm_get_tt(int i, int def) { (void)i; (void)def; assert(0); return 0; }
static void vm_set_tt(int i, int v) { (void)i; (void)v; assert(0); }

/* The functions of the script. */
static int hp_events, ap_events, bar_resets;
static void vm_dd_call_void_1i(int fno, int slot, int32_t v)
{
    if (fno == FN_HP_SET) {
        assert(slot == S_PARTY);
        GET(party, "m_hp") = v;
        hp_events++;
    } else if (fno == FN_POINT_SET) {
        assert(slot == S_BONUS);
        GET(bonus, "m_maxPoint") = v;
    } else {
        assert(fno == FN_AP_SET && slot == S_AP);
        GET(ap, "m_ap") = v < 0 ? 0 : v > 6 ? 6 : v;
        ap_events++;
    }
}
static int32_t vm_dd_call_int_0(int fno, int slot, int32_t def) { (void)def; assert(fno == FN_AP_MAX && slot == S_PCP); return 6; }
static void vm_dd_call_void_0(int fno, int slot)
{
    assert(fno == FN_BAR_RESET);
    struct page *bar = vm_safe_get_page(slot);
    GET(*bar, "m_hp") = GET(*(bar == &bars[0] ? &party : &enemy), "m_hp");
    bar_resets++;
}

static char action[80];
static void vm_execute_pending_action(const char *json) { snprintf(action, sizeof action, "%s", json); }

FUNCS

int main(void)
{
    party_status = (struct page){ .f = { {"m_totalHp", 2125} } };
    party = (struct page){ .f = { {"m_hp", 2125} }, .sub = { {"m_status", &party_status} } };
    pcp = (struct page){ .f = { {"m_foodTicket", 0}, {"m_honor", 999}, {"m_friendPoint", 1} } };
    call_stack[0].fno = FN_BATTLE;
    call_stack[0].struct_page = S_SCENE;
    call_stack_ptr = 1;

    /* Three honors would become a party rank at once, the others end at 3. */
    vm_enforce_locks(LOCK_MAX_RESOURCES);
    assert(GET(pcp, "m_foodTicket") == 3 && GET(pcp, "m_honor") == 2 && GET(pcp, "m_friendPoint") == 3);
    /* The meal goes on as long as there are tickets. */
    call_stack[1].fno = FN_MEAL;
    call_stack_ptr = 2;
    GET(pcp, "m_foodTicket") = 0;
    vm_enforce_locks(LOCK_MAX_RESOURCES);
    assert(GET(pcp, "m_foodTicket") == 0);
    call_stack_ptr = 1;

    /* Outside of battle the setter redraws the HP of the party, but only if they change. */
    GET(party, "m_hp") = 100;
    vm_enforce_locks(LOCK_PARTY_MAX_HP);
    vm_enforce_locks(LOCK_PARTY_MAX_HP);
    assert(GET(party, "m_hp") == 2125 && hp_events == 1 && bar_resets == 0);

    /* In battle both gauges follow, after the one that takes damage has stopped. */
    in_battle = &context;
    ap = (struct page){ .f = { {"m_ap", 2} } };
    enemy = (struct page){ .f = { {"m_hp", 9000} } };
    bars[0] = (struct page){ .f = { {"m_hp", 2007} } };
    bars[1] = (struct page){ .f = { {"m_hp", 9000} } };
    GET(party, "m_hp") = 2007;
    call_stack[1].fno = FN_BAR_CHANGE;
    call_stack_ptr = 2;
    vm_enforce_locks(LOCK_PARTY_MAX_HP | LOCK_ONE_HIT_KILL);
    assert(GET(party, "m_hp") == 2125 && GET(enemy, "m_hp") == 1 && bar_resets == 0);
    call_stack_ptr = 1;
    vm_enforce_locks(LOCK_PARTY_MAX_HP | LOCK_ONE_HIT_KILL);
    vm_enforce_locks(LOCK_PARTY_MAX_HP | LOCK_ONE_HIT_KILL);
    assert(GET(bars[0], "m_hp") == 2125 && GET(bars[1], "m_hp") == 1 && bar_resets == 2);

    /* As many action points as the battle can show. */
    vm_enforce_locks(LOCK_INFINITE_AP);
    vm_enforce_locks(LOCK_INFINITE_AP);
    assert(GET(ap, "m_ap") == 6 && ap_events == 1);

    /* Only a MOD reads cheat codes. The original game does the offered ones itself... */
    bonus = (struct page){ .f = { {"m_maxPoint", 2} } };
    assert(vm_r10_native_cheat("部队点数up10") && GET(bonus, "m_maxPoint") == 12);
    assert(vm_r10_native_cheat("血量全满") && !strcmp(action, "{\"refillPartyHp\":true}"));
    assert(vm_r10_native_cheat("whosyourdaddy") && !strcmp(action, "{\"killEnemy\":true}"));
    action[0] = 0;
    assert(vm_r10_native_cheat("panzer") && !action[0]);
    /* ... and the MOD gets them. */
    ain->nr_strings = 2;
    assert(!vm_r10_native_cheat("部队点数up10") && GET(bonus, "m_maxPoint") == 12);

    /* Edits, also of saves, end at the same limits. */
    cJSON *act = cJSON_Parse("{\"honor\":999,\"foodTicket\":-5,\"friendPoint\":2}");
    json_clamp_int(act, "honor", 0, R10_MAX_HONOR);
    json_clamp_int(act, "foodTicket", 0, R10_MAX_FOOD_TICKET);
    json_clamp_int(act, "friendPoint", 0, R10_MAX_FRIEND_POINT);
    json_clamp_int(act, "missing", 0, 1);
    assert(cJSON_GetObjectItem(act, "honor")->valueint == 2 && cJSON_GetObjectItem(act, "foodTicket")->valueint == 0);
    assert(cJSON_GetObjectItem(act, "friendPoint")->valueint == 2 && cJSON_GetArraySize(act) == 3);
    cJSON_Delete(act);
    return 0;
}
"""


class Rance10ModifierTests(unittest.TestCase):
    def test_locks(self):
        funcs = "\n\n".join(extract_function(MODIFIER_C, name) for name in (
            "vm_r10_call_setter", "vm_r10_fill_party_hp", "vm_r10_refresh_hp_bars", "vm_r10_set_ap",
            "vm_r10_fill_ap", "vm_r10_is_meal_running", "vm_ain_has_string", "vm_r10_native_cheat", "json_clamp_int", "vm_enforce_locks"))
        defines = extract_defines(MODIFIER_C, r"LOCK_|R10_MAX_")
        compile_and_run("#include <stdio.h>\n" + COMMON + defines + HARNESS.replace("FUNCS", funcs), [ROOT / "src/cJSON.c"], ["-lm", "-lpthread"])

    def test_edits_of_saves_and_games_are_limited(self):
        source = (ROOT / MODIFIER_C).read_text(encoding="utf-8")
        for key, limit in (("foodTicket", "FOOD_TICKET"), ("honor", "HONOR"), ("friendPoint", "FRIEND_POINT")):
            for root in ("mod", "act"):
                self.assertIn(f'json_clamp_int({root}, "{key}", 0, R10_MAX_{limit});', source)


if __name__ == "__main__":
    unittest.main()
