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

    def test_party_status_exp_override_persistence_and_uncap(self):
        """Rance X party edits (e.g. perExpUp) survive Party@RecalcStatus, post-battle reset, and >100% clamp."""
        src_text = (ROOT / MODIFIER_C).read_text(encoding="utf-8")
        # Extract the Rance 10 party override declarations + functions directly from modifier.c.
        decl_start = src_text.index("enum r10_cs_field {")
        decl_end = src_text.index("static void vm_r10_apply_party_overrides(void)")
        decls = src_text[decl_start:decl_end]

        funcs = "\n\n".join(extract_function(MODIFIER_C, name) for name in (
            "modifier_on_r10_party_loaded",
            "vm_r10_apply_party_overrides",
            "vm_r10_refresh_party_param_view",
            "vm_r10_on_bp_total_status_return",
            "vm_r10_after_method_return",
        ))
        defines = extract_defines(MODIFIER_C, r"LOCK_TREASURE_100")

        party_harness = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stdbool.h>
#include <assert.h>

enum { STRUCT_PAGE = 1, LOCAL_PAGE = 2, ARRAY_PAGE = 3 };
struct field { const char *name; int32_t value; };
struct subpage { const char *name; struct page *page; };
union vm_value { int32_t i; float f; void *ref; };
struct page {
    int type;
    struct field f[24];
    struct subpage sub[8];
    union vm_value hp_ratio;
    int view_slot;
};

static int32_t *find_field_ptr(struct page *p, const char *n)
{
    if (!p || !n) return NULL;
    for (int i = 0; i < 24 && p->f[i].name; i++)
        if (!strcmp(p->f[i].name, n)) return &p->f[i].value;
    return NULL;
}
static int32_t vm_get_field_int(struct page *p, const char *n1, const char *n2, int32_t def)
{
    int32_t *v = find_field_ptr(p, n1);
    if (!v && n2) v = find_field_ptr(p, n2);
    return v ? *v : def;
}
static void vm_set_field_int(struct page *p, const char *n1, const char *n2, int32_t val)
{
    int32_t *v = find_field_ptr(p, n1);
    if (!v && n2) v = find_field_ptr(p, n2);
    if (v) *v = val;
}
static struct page *vm_get_field_page(struct page *p, const char *n1, const char *n2)
{
    if (!p || !n1) return NULL;
    for (int i = 0; i < 8 && p->sub[i].name; i++)
        if (!strcmp(p->sub[i].name, n1) || (n2 && !strcmp(p->sub[i].name, n2)))
            return p->sub[i].page;
    return NULL;
}
static union vm_value *vm_get_struct_member(struct page *p, const char *n1, const char *n2)
{
    (void)n2;
    if (p && n1 && !strcmp(n1, "m_hpRatio"))
        return &p->hp_ratio;
    return NULL;
}

static bool game_rance10 = true;
static struct ain { int dummy; } g_ain_obj, *ain = &g_ain_obj;
static bool vm_globals_ready(void) { return true; }
static void vm_inspect_mod_streamer_ain(void) {}
static int vm_find_global_idx(const char *a, const char *b) { (void)a; (void)b; return 0; }
static int s_glob_party = 0;
static int s_r10_fno_party_recalc = 100;
static int s_r10_fno_party_post_battle = 101;
static int s_r10_fno_bp_total_status[4] = { 102, 103, -1, -1 };
static int s_r10_nr_bp_total_status = 2;
static int s_r10_fno_scene_party_run = 104;
static int s_r10_fno_party_param_view_update = 105;
static void vm_r10_ensure_card_fns(void) {}

static struct { int r10_lock_mask; } s_mod_snap = { 0 };

enum {
    SLOT_PARTY = 10,
    SLOT_PARTY_2 = 11,
    SLOT_SCENE_PARTY = 12,
    SLOT_PARAM_VIEW = 13,
    SLOT_BP_PLAYER = 14,
    SLOT_BP_ENEMY = 15,
    SLOT_TOTAL_CS = 16,
};

static struct page g_cs, g_ps, g_party, g_scene_party, g_bp_player, g_bp_enemy, g_total_cs;
static int32_t g_party_slot = SLOT_PARTY;
static struct page *vm_get_global_page_idx(int idx) { assert(idx == 0); return &g_party; }
static struct page *vm_get_global_page(const char *a, const char *b) { (void)a; (void)b; return &g_party; }
static union vm_value global_get(int idx) { assert(idx == 0); return (union vm_value){ .i = g_party_slot }; }
static bool page_index_valid(int slot) { return slot > 0; }
static struct page *vm_safe_get_page(int slot)
{
    switch (slot) {
    case SLOT_PARTY: case SLOT_PARTY_2: return &g_party;
    case SLOT_SCENE_PARTY: return &g_scene_party;
    case SLOT_BP_PLAYER: return &g_bp_player;
    case SLOT_BP_ENEMY: return &g_bp_enemy;
    case SLOT_TOTAL_CS: return &g_total_cs;
    default: return NULL;
    }
}
static int vm_dd_get_field_slot(struct page *p, const char *n1, const char *n2)
{
    (void)n2;
    assert(p == &g_scene_party && !strcmp(n1, "m_commonParamView"));
    return p->view_slot;
}
static struct { int fno, struct_page; } call_stack[8];
static int call_stack_ptr = 0;
static union vm_value vm_stack[8];
static int stack_ptr = 0;
static union vm_value stack_peek(int off) { return vm_stack[stack_ptr - 1 - off]; }

static int param_view_updates = 0;
static void vm_dd_call_void_0(int fno, int slot)
{
    assert(fno == s_r10_fno_party_param_view_update && slot == SLOT_PARAM_VIEW);
    param_view_updates++;
}

DEFINES
DECLS
FUNCS

static void init_common_status(struct page *p, int atk, int phys, int exp_up, int treasure, int max_per)
{
    *p = (struct page){
        .type = STRUCT_PAGE,
        .f = {
            { "<Atk>", atk },
            { "m_AtkPerPhysical", phys },
            { "m_AtkPerMagical", 0 },
            { "m_DefPerPhysical", 0 },
            { "m_DefPerMagical", 0 },
            { "m_PerAvoidance", 0 },
            { "m_DecPerBadCondition", 0 },
            { "m_perAutoBattleAtk", 0 },
            { "m_PerCritical", 0 },
            { "m_PerMultiAttack", 0 },
            { "m_PerExpUp", exp_up },
            { "m_PerHpUp", 0 },
            { "m_PerAutoHeal", 0 },
            { "m_PerFindTreasure", treasure },
            { "m_PerInjection", 0 },
            { "m_AddPerHit", 0 },
            { "StatusMaxPer", max_per },
        },
    };
}

static void simulate_party_recalc(int natural_atk, int natural_phys, int natural_exp, int natural_hp)
{
    if (vm_get_field_int(&g_party, "<IsFixStatus>", NULL, 0) != 0)
        return;
    init_common_status(&g_cs, natural_atk, natural_phys, natural_exp, 10, 49);
    vm_set_field_int(&g_ps, "m_totalHp", NULL, natural_hp);
    vm_set_field_int(&g_party, "m_hp", NULL, (int32_t)(g_party.hp_ratio.f * (float)natural_hp));
    vm_r10_after_method_return(s_r10_fno_party_recalc, g_party_slot);
}

int main(void)
{
    init_common_status(&g_cs, 500, 15, 10, 5, 49);
    g_ps = (struct page){ .type = STRUCT_PAGE, .f = { { "m_totalHp", 2000 } }, .sub = { { "m_status", &g_cs } } };
    g_party = (struct page){
        .type = STRUCT_PAGE,
        .f = { { "m_hp", 2000 }, { "m_availableCount", 4 }, { "<IsFixStatus>", 0 } },
        .sub = { { "m_status", &g_ps } },
        .hp_ratio = { .f = 1.0f },
    };
    g_scene_party = (struct page){ .type = STRUCT_PAGE, .view_slot = SLOT_PARAM_VIEW };
    g_bp_player = (struct page){ .type = STRUCT_PAGE, .f = { { "m_side", 0 } } };
    g_bp_enemy = (struct page){ .type = STRUCT_PAGE, .f = { { "m_side", 1 } } };

    /* 1. User edits only perExpUp = 500 (partyIsFixStatus remains 0). */
    vm_r10_clear_party_overrides();
    s_r10_party_ov.cs_mask = 1u << R10_CS_PER_EXP_UP;
    s_r10_party_ov.cs_val[R10_CS_PER_EXP_UP] = 500;
    vm_r10_apply_party_overrides();
    assert(vm_get_field_int(&g_cs, "m_PerExpUp", NULL, 0) == 500);
    assert(vm_get_field_int(&g_cs, "StatusMaxPer", NULL, 0) == 500);

    /* Card swap triggers Party@RecalcStatus: ATK/Phys/HP recalculate naturally, perExpUp stays 500! */
    simulate_party_recalc(880, 35, 10, 3400);
    assert(vm_get_field_int(&g_cs, "<Atk>", NULL, 0) == 880);
    assert(vm_get_field_int(&g_cs, "m_AtkPerPhysical", NULL, 0) == 35);
    assert(vm_get_field_int(&g_ps, "m_totalHp", NULL, 0) == 3400);
    assert(vm_get_field_int(&g_cs, "m_PerExpUp", NULL, 0) == 500);
    assert(vm_get_field_int(&g_cs, "StatusMaxPer", NULL, 0) == 500);

    /* 2. BattlePlayer@TotalStatus::get clamps new CommonStatus to 100%; return hook uncamps player only! */
    init_common_status(&g_total_cs, 880, 35, 100, 10, 100);
    vm_stack[0].i = SLOT_TOTAL_CS;
    stack_ptr = 1;
    vm_r10_after_method_return(s_r10_fno_bp_total_status[0], SLOT_BP_PLAYER);
    assert(vm_get_field_int(&g_total_cs, "m_PerExpUp", NULL, 0) == 500);
    assert(vm_get_field_int(&g_total_cs, "StatusMaxPer", NULL, 0) == 500);

    /* Second overload (const getter) + LOCK_TREASURE_100 also uncamps treasure drop to 999% */
    init_common_status(&g_total_cs, 880, 35, 100, 100, 100);
    s_mod_snap.r10_lock_mask = LOCK_TREASURE_100;
    vm_r10_after_method_return(s_r10_fno_bp_total_status[1], SLOT_BP_PLAYER);
    assert(vm_get_field_int(&g_total_cs, "m_PerExpUp", NULL, 0) == 500);
    assert(vm_get_field_int(&g_total_cs, "m_PerFindTreasure", NULL, 0) == 999);
    assert(vm_get_field_int(&g_total_cs, "StatusMaxPer", NULL, 0) == 999);
    s_mod_snap.r10_lock_mask = 0;

    /* In-battle buff above a smaller override (50% override + 20% skill buff = 70%) is preserved */
    s_r10_party_ov.cs_val[R10_CS_PER_EXP_UP] = 50;
    init_common_status(&g_total_cs, 880, 35, 70, 10, 100);
    vm_r10_after_method_return(s_r10_fno_bp_total_status[0], SLOT_BP_PLAYER);
    assert(vm_get_field_int(&g_total_cs, "m_PerExpUp", NULL, 0) == 70);

    /* Enemy side (m_side == 1) is never modified */
    s_r10_party_ov.cs_val[R10_CS_PER_EXP_UP] = 500;
    init_common_status(&g_total_cs, 999, 10, 0, 0, 100);
    vm_r10_after_method_return(s_r10_fno_bp_total_status[0], SLOT_BP_ENEMY);
    assert(vm_get_field_int(&g_total_cs, "m_PerExpUp", NULL, 0) == 0);
    assert(vm_get_field_int(&g_total_cs, "StatusMaxPer", NULL, 0) == 100);

    /* 3. Party@ProcessPostBattle unconditionally clears <IsFixStatus>=0; pin_fix_status restores it! */
    s_r10_party_ov.pin_fix_status = true;
    s_r10_party_ov.has_max_hp = true;
    s_r10_party_ov.max_hp = 999999;
    vm_r10_apply_party_overrides();
    assert(vm_get_field_int(&g_party, "<IsFixStatus>", NULL, 0) == 1);
    assert(vm_get_field_int(&g_ps, "m_totalHp", NULL, 0) == 999999);
    assert(vm_get_field_int(&g_party, "m_hp", NULL, 0) == 999999);
    /* Simulate ProcessPostBattle setting <IsFixStatus> = 0, then return hook, then RecalcStatus */
    vm_set_field_int(&g_party, "<IsFixStatus>", NULL, 0);
    vm_r10_after_method_return(s_r10_fno_party_post_battle, SLOT_PARTY);
    assert(vm_get_field_int(&g_party, "<IsFixStatus>", NULL, 0) == 1);
    simulate_party_recalc(400, 5, 0, 1500);
    assert(vm_get_field_int(&g_ps, "m_totalHp", NULL, 0) == 999999);
    assert(vm_get_field_int(&g_cs, "m_PerExpUp", NULL, 0) == 500);

    /* 4. Defeated party (hp_ratio == 0) stays at 0 HP; INT32_MAX max HP at full ratio avoids float UB */
    g_party.hp_ratio.f = 0.0f;
    vm_set_field_int(&g_ps, "m_totalHp", NULL, 1000);
    s_r10_party_ov.has_max_hp = true;
    s_r10_party_ov.max_hp = 50000;
    vm_r10_apply_party_overrides();
    assert(vm_get_field_int(&g_ps, "m_totalHp", NULL, 0) == 50000);
    assert(vm_get_field_int(&g_party, "m_hp", NULL, -1) == 0);

    g_party.hp_ratio.f = 1.0f;
    s_r10_party_ov.max_hp = INT32_MAX;
    vm_r10_apply_party_overrides();
    assert(vm_get_field_int(&g_ps, "m_totalHp", NULL, 0) == INT32_MAX);
    assert(vm_get_field_int(&g_party, "m_hp", NULL, 0) == INT32_MAX);

    /* 5. Live PartyCommonParamView refresh triggers only when SceneParty@Run is on call_stack */
    call_stack_ptr = 0;
    vm_r10_refresh_party_param_view();
    assert(param_view_updates == 0);
    call_stack[0].fno = s_r10_fno_scene_party_run;
    call_stack[0].struct_page = SLOT_SCENE_PARTY;
    call_stack_ptr = 1;
    vm_r10_refresh_party_param_view();
    assert(param_view_updates == 1);

    /* 6. Loading g_party clears overrides even when move_into_live_struct reuses the same slot. */
    assert(vm_r10_has_party_overrides());
    modifier_on_r10_party_loaded();
    assert(!vm_r10_has_party_overrides());

    return 0;
}
"""
        code = (
            party_harness
            .replace("DEFINES", defines)
            .replace("DECLS", decls)
            .replace("FUNCS", funcs)
        )
        compile_and_run(code, [], ["-lm"])

    def test_r10_vm_return_hook_and_android_diff_only_dialogs(self):
        repo = ROOT.parent
        vm_c = (ROOT / "src/vm.c").read_text(encoding="utf-8")
        self.assertIn("game_rance10 || game_daiteikoku", vm_c)

        savedata_c = (ROOT / "src/savedata.c").read_text(encoding="utf-8")
        self.assertIn('!strcmp(ain->globals[index].name, "g_party")', savedata_c)
        self.assertIn("modifier_on_r10_party_loaded();", savedata_c)
        resume_c = (ROOT / "src/resume.c").read_text(encoding="utf-8")
        self.assertGreaterEqual(resume_c.count("modifier_on_r10_party_loaded();"), 2)

        overlay = (repo / "project/app/src/main/java/io/github/kichikuou/xsystem4/FloatingModifierOverlay.kt").read_text(encoding="utf-8")
        self.assertIn('JSONObject().put("resetPartyOverrides", true)', overlay)
        self.assertIn('neutralAction = resetAction', overlay)
        self.assertIn("if (v != null && (!onlyChanged || v != defVal)) act.put(key, v)", overlay)

        mod_c = (ROOT / MODIFIER_C).read_text(encoding="utf-8")
        self.assertIn('cJSON_AddBoolToObject(root, "hasPartyOverrides", vm_r10_has_party_overrides());', mod_c)
        self.assertIn('cJSON_IsTrue(cJSON_GetObjectItem(act, "resetPartyOverrides"))', mod_c)

        mod_act = (repo / "project/app/src/main/java/io/github/kichikuou/xsystem4/GameModifierActivity.kt").read_text(encoding="utf-8")
        self.assertIn('showNumberEditDialog("${entry.file.name} - ${tr("部队与属性", "部隊・ステータス", "Party & Stats")}", fields, onlyChanged = true)', mod_act)
        self.assertIn("if (v != null && (!onlyChanged || v != defVal)) mod.put(key, v)", mod_act)

    def test_party_rank_syncs_bonus_points_and_refreshes_scene_party_view(self):
        """Raising partyRank grants matching party bonus points, direct partyBonusMaxPoint works up/down,
        and active SceneParty.m_bonusGroup refreshes buttons and labels immediately."""
        defines = extract_defines(MODIFIER_C, r"R10_MAX_")
        funcs = "\n\n".join(extract_function(MODIFIER_C, name) for name in (
            "r10_clamp_num",
            "r10_resolve_rank_and_bonus_points",
            "vm_r10_refresh_party_bonus_view",
        ))
        code = r"""
#include <assert.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"

""" + defines + r"""

enum { STRUCT_PAGE = 1, ARRAY_PAGE = 2 };
struct subpage { const char *name; struct page *page; };
struct page {
    int type;
    int len;
    int elem_slots[4];
    int bonus_group_slot;
    struct subpage sub[4];
};

static bool game_rance10 = true;
static bool s_r10_in_party_hook = false;
static struct ain { int dummy; } g_ain, *ain = &g_ain;
static int s_r10_fno_scene_party_run = 200;
static int s_r10_fno_party_bonus_group_update_param = 201;
static int s_r10_fno_party_bonus_btn_update_state = 202;
static void vm_r10_ensure_card_fns(void) {}

enum {
    S_SCENE = 10,
    S_BG = 11,
    S_BTN0 = 12,
    S_BTN1 = 13,
    S_BTN_UNINIT = 14,
};

static struct page g_act_pg = { .type = STRUCT_PAGE };
static struct page g_bonus_pg = { .type = STRUCT_PAGE };
static struct page g_btn0 = { .type = STRUCT_PAGE, .sub = { { "m_bonus", &g_bonus_pg }, { "m_act", &g_act_pg } } };
static struct page g_btn1 = { .type = STRUCT_PAGE, .sub = { { "m_bonus", &g_bonus_pg }, { "m_act", &g_act_pg } } };
static struct page g_btn_uninit = { .type = STRUCT_PAGE, .sub = { { "m_bonus", &g_bonus_pg }, { "m_act", NULL } } };
static struct page g_btn_arr = { .type = ARRAY_PAGE, .len = 3, .elem_slots = { S_BTN0, S_BTN1, S_BTN_UNINIT } };
static struct page g_bg = { .type = STRUCT_PAGE, .sub = { { "m_act", &g_act_pg }, { "m_btn", &g_btn_arr } } };
static struct page g_scene = { .type = STRUCT_PAGE, .bonus_group_slot = S_BG };

static struct { int fno, struct_page; } call_stack[4];
static int call_stack_ptr = 0;

static bool page_index_valid(int slot) { return slot > 0; }
static struct page *vm_safe_get_page(int slot)
{
    switch (slot) {
    case S_SCENE: return &g_scene;
    case S_BG: return &g_bg;
    case S_BTN0: return &g_btn0;
    case S_BTN1: return &g_btn1;
    case S_BTN_UNINIT: return &g_btn_uninit;
    default: return NULL;
    }
}
static int vm_dd_get_field_slot(struct page *p, const char *n1, const char *n2)
{
    (void)n2;
    assert(p == &g_scene && !strcmp(n1, "m_bonusGroup"));
    return p->bonus_group_slot;
}
static struct page *vm_get_field_page(struct page *p, const char *n1, const char *n2)
{
    (void)n2;
    if (!p || !n1) return NULL;
    for (int i = 0; i < 4 && p->sub[i].name; i++)
        if (!strcmp(p->sub[i].name, n1)) return p->sub[i].page;
    return NULL;
}
static int vm_dd_array_len(struct page *p) { return (p && p->type == ARRAY_PAGE) ? p->len : 0; }
static int vm_dd_array_elem_slot(struct page *p, int i)
{ return (p && p->type == ARRAY_PAGE && i >= 0 && i < p->len) ? p->elem_slots[i] : -1; }

static int btn_updates = 0, param_updates = 0;
static void vm_dd_call_void_0(int fno, int slot)
{
    assert(s_r10_in_party_hook);
    if (fno == s_r10_fno_party_bonus_btn_update_state) {
        assert(slot == S_BTN0 || slot == S_BTN1);
        btn_updates++;
    } else {
        assert(fno == s_r10_fno_party_bonus_group_update_param && slot == S_BG);
        param_updates++;
    }
}

""" + funcs + r"""

static void check_resolve(
    const char *json, int32_t old_rank, int32_t old_pt,
    bool exp_wr, int32_t exp_r, bool exp_wp, int32_t exp_p)
{
    cJSON *root = cJSON_Parse(json);
    assert(root != NULL);
    bool wr = false, wp = false;
    int32_t nr = -1, np = -1;
    r10_resolve_rank_and_bonus_points(root, old_rank, old_pt, &wr, &nr, &wp, &np);
    assert(wr == exp_wr && nr == exp_r);
    assert(wp == exp_wp && np == exp_p);
    cJSON_Delete(root);
}

int main(void)
{
    /* 1. Raising partyRank alone grants +delta party bonus points (mirrors AddHonor). */
    check_resolve("{\"partyRank\":20}", 1, 0, true, 20, true, 19);
    check_resolve("{\"partyRank\":20}", 1, 5, true, 20, true, 24);
    check_resolve("{\"partyRank\":30}", 20, 20, true, 30, true, 30);

    /* 2. Lowering partyRank never subtracts bonus points. */
    check_resolve("{\"partyRank\":5}", 20, 15, true, 5, false, 15);

    /* 3. Direct partyBonusMaxPoint edit works both up and down and clamps 0..999. */
    check_resolve("{\"partyBonusMaxPoint\":20}", 20, 0, false, 20, true, 20);
    check_resolve("{\"partyBonusMaxPoint\":5}", 20, 20, false, 20, true, 5);
    check_resolve("{\"partyBonusMaxPoint\":5000}", 20, 0, false, 20, true, 999);
    check_resolve("{\"partyBonusMaxPoint\":-10}", 20, 5, false, 20, true, 0);

    /* 4. Simultaneous partyRank + explicit partyBonusMaxPoint does NOT double-add. */
    check_resolve("{\"partyRank\":20,\"partyBonusMaxPoint\":50}", 1, 0, true, 20, true, 50);

    /* 5. Explicit partyBonusMaxPoint (including presets or explicit 0) is always honored verbatim. */
    check_resolve("{\"partyRank\":20,\"partyBonusMaxPoint\":0}", 1, 0, true, 20, true, 0);
    check_resolve("{\"partyRank\":999,\"partyBonusMaxPoint\":99}", 10, 99, true, 999, true, 99);
    /* Raising partyRank alone above 20 points still grants full +delta points. */
    check_resolve("{\"partyRank\":50}", 20, 25, true, 50, true, 55);

    /* 6. Relative addPartyBonusPoint delta works and clamps 0..999. */
    check_resolve("{\"addPartyBonusPoint\":10}", 20, 0, false, 20, true, 10);
    check_resolve("{\"addPartyBonusPoint\":1000}", 20, 50, false, 20, true, 999);
    check_resolve("{\"addPartyBonusPoint\":-100}", 20, 5, false, 20, true, 0);

    /* 7. Extreme / NaN doubles clamp safely without UB. */
    assert(r10_clamp_num(1e30, 0, 999) == 999);
    assert(r10_clamp_num(-1e30, 0, 999) == 0);
    assert(r10_clamp_num(NAN, 0, 999) == 0);

    /* 8. SceneParty bonus UI refresh only runs when SceneParty@Run is active and m_act is loaded. */
    call_stack_ptr = 0;
    vm_r10_refresh_party_bonus_view();
    assert(btn_updates == 0 && param_updates == 0);

    call_stack[0].fno = s_r10_fno_scene_party_run;
    call_stack[0].struct_page = S_SCENE;
    call_stack_ptr = 1;
    vm_r10_refresh_party_bonus_view();
    assert(btn_updates == 2 && param_updates == 1 && !s_r10_in_party_hook);

    /* Unloaded m_act skips refresh safely. */
    g_bg.sub[0].page = NULL;
    vm_r10_refresh_party_bonus_view();
    assert(btn_updates == 2 && param_updates == 1);
    return 0;
}
"""
        compile_and_run(code, [ROOT / "src/cJSON.c"], ["-lm"])

    def test_cross_platform_party_bonus_points_ui_coverage(self):
        """All platforms expose partyBonusMaxPoint alongside partyRank and include Apple translations."""
        repo = ROOT.parent
        checks = [
            ("project/app/src/main/java/io/github/kichikuou/xsystem4/FloatingModifierOverlay.kt", 'Triple("partyBonusMaxPoint"'),
            ("project/app/src/main/java/io/github/kichikuou/xsystem4/GameModifierActivity.kt", 'Triple("partyBonusMaxPoint"'),
            ("ios/App/ModifierView.swift", '.init("partyBonusMaxPoint", "部队点数")'),
            ("macos/Shared/ModifierView.swift", '.init("partyBonusMaxPoint", "部队点数")'),
            ("ios/App/en.lproj/Localizable.strings", '"部队点数" = "Army Points";'),
            ("ios/App/ja.lproj/Localizable.strings", '"部队点数" = "部隊ポイント";'),
            ("ios/App/zh-Hans.lproj/Localizable.strings", '"部队点数" = "部队点数";'),
            ("macos/Resources/zh-Hant.lproj/Localizable.strings", "<key>部队点数</key>"),
            ("cmake/switch/hub/runtime_menu_system4.c", '{"rance10", "partyBonusMaxPoint", "partyBonusMaxPoint"'),
            ("cmake/switch/hub/save_editor.c", 'NUMBER(partyBonusMaxPoint, "Party points", LOCAL)'),
            ("windows/AliceHub.Core/ModifierGameCatalog.cs", 'F("partyBonusMaxPoint"'),
            ("windows/AliceHub.WinUI/Pages/SavesPage.Editor.cs", 'Field("partyBonusMaxPoint"'),
            ("linux-desktop/data/modifier-catalog.json", '"key": "partyBonusMaxPoint"'),
            ("linux-desktop/src/gamefeatures.cpp", '{"partyBonusMaxPoint"'),
            ("web/js/modifier_catalog.js", '"key": "partyBonusMaxPoint"'),
            ("web/js/app.js", "['partyBonusMaxPoint', 'Party Points']"),
            ("ohos/entry/src/main/ets/overlay/ModifierPanel.ets", "new NumericFieldSpec('partyBonusMaxPoint'"),
            ("ohos/entry/src/main/ets/components/Rance10SaveEditorSheet.ets", "new SaveFieldSpec('partyBonusMaxPoint'"),
            ("ohos/entry/src/main/ets/components/Rance10SaveEditorSheet.ets", "if (orig.length > 0 && raw === orig)"),
            ("web/js/app.js", "parsed === Math.trunc(Number(beforeVal))"),
        ]
        for rel, needle in checks:
            text = (repo / rel).read_text(encoding="utf-8")
            self.assertIn(needle, text, f"Missing {needle!r} in {rel}")


if __name__ == "__main__":
    unittest.main()
