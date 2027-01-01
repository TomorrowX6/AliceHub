#!/usr/bin/env python3
"""Modifiers of games that keep both sides in one table must only help the player's.

Runs the real locks and actions on records laid out as in the games' .ain files.
"""
from pathlib import Path
import sys
import unittest

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from test_evenicle2_regressions import compile_and_run, ROOT
from test_modifier_cint_regressions import EXTRA_INC, MODIFIER_C, extract_defines
from test_vm_reign_regressions import extract_function

COMMON = r"""
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"

/* A record is a list of named integers and a list of named pages. */
struct page {
    int len;
    struct page *elem;
    struct { const char *name; int32_t v; } f[12];
    struct { const char *name; struct page *p; } sub[3];
    const char *text;
};

static struct page *slots[16];
static int32_t vm_dd_clamp(int32_t n, int32_t lo, int32_t hi) { return n < lo ? lo : n > hi ? hi : n; }
static struct page globals;
static struct page *vm_get_field_page(struct page *p, const char *n, const char *n2);
static struct page *vm_get_global_page(const char *n, const char *n2) { return vm_get_field_page(&globals, n, n2); }
static struct page *vm_get_field_page(struct page *p, const char *n, const char *n2)
{
    (void)n2;
    for (int i = 0; p && i < 3; i++)
        if (p->sub[i].name && !strcmp(p->sub[i].name, n)) return p->sub[i].p;
    return NULL;
}
static int vm_dd_array_len(struct page *p) { return p ? p->len : 0; }
static int vm_dd_array_elem_slot(struct page *p, int i)
{
    static int next;
    next = (next + 1) & 15;
    slots[next] = &p->elem[i];
    return next;
}
static struct page *vm_safe_get_page(int slot) { return slots[slot]; }
static int32_t *field(struct page *p, const char *n)
{
    for (int i = 0; p && i < 12; i++)
        if (p->f[i].name && !strcmp(p->f[i].name, n)) return &p->f[i].v;
    return NULL;
}
static int32_t vm_get_field_int(struct page *p, const char *n, const char *n2, int32_t def)
{
    (void)n2;
    int32_t *f = field(p, n);
    return f ? *f : def;
}
static void vm_set_field_int(struct page *p, const char *n, const char *n2, int32_t v)
{
    (void)n2;
    int32_t *f = field(p, n);
    assert(f);
    *f = v;
}
static char *vm_dd_get_field_utf8(struct page *p, const char *n, const char *n2) { (void)n; (void)n2; return strdup(p->text); }
static int32_t ex_get_global_int(const char *n, const char *n2, int32_t def) { return vm_get_field_int(&globals, n, n2, def); }
static bool ex_set_global_int(const char *n, const char *n2, int32_t v) { vm_set_field_int(&globals, n, n2, v); return true; }
static int32_t ex_arr_int_get(struct page *p, int i, int32_t def) { return p ? p->f[i].v : def; }
static bool ex_arr_int_set(struct page *p, int i, int32_t v) { if (p) p->f[i].v = v; return p != NULL; }

#define GET(p, name) (*field(&(p), name))
"""

DAITEIKOKU = r"""
static struct page star[6], admiral[5], ship[3], atk[1];
static struct page stars = { .len = 6, .elem = star }, admirals = { .len = 5, .elem = admiral };
static struct page ships = { .len = 3, .elem = ship };
static struct page context = {
    .f = { {"myNation", 2}, {"resource", 5}, {"technology", 5}, {"turn", 1}, {"japanize", 0}, {"admiralMaxLevel", 10} },
    .sub = { {"star", &stars}, {"admiral", &admirals}, {"ship", &ships} },
};

static pthread_mutex_t g_mod_mutex = PTHREAD_MUTEX_INITIALIZER;
static int lock_mask;
static int ex_get_lock_mask_locked(const char *id) { assert(!strcmp(id, "daiteikoku")); return lock_mask; }

/* Admiral@setLevel, which calculates the values of the fleet anew. */
static struct ain *ain;
static int ain_get_function(struct ain *a, const char *n) { (void)a; return strcmp(n, "Admiral@setLevel") ? -1 : 77; }
static int level_calls;
static void vm_dd_call_void_1i(int fno, int slot, int32_t level)
{
    assert(fno == 77);
    struct page *a = vm_safe_get_page(slot);
    vm_set_field_int(a, "level_", NULL, level);
    vm_set_field_int(a, "maxHp_", NULL, 90 + level);
    if (atk[0].len == 4) atk[0].f[2].v = 100 + level;
    level_calls++;
}
static void ex_dt_refresh_status_bar(void) {}

FUNCS

static void reset(int japanize)
{
    static const int peace[6] = { 3, 0, 100, 5, 100, 9 }, nation[6] = { 2, 2, 2, 1, 1, 2 };
    context.f[4].v = japanize;
    for (int i = 0; i < 6; i++)
        star[i] = (struct page){ .f = { {"manageNationIndex_", nation[i]}, {"peace_", peace[i]} } };
    /* ours, an enemy, a captive, one who left, and an unused entry */
    static const int state[5] = { 0, 1, 2, 3, -1 };
    for (int i = 0; i < 5; i++)
        admiral[i] = (struct page){
            .f = { {"state_", state[i]}, {"hp_", 10}, {"maxHp_", 90}, {"movedCount_", 1}, {"level_", 2}, {"exp_", 7}, {"scout_", 1}, {"direction_", 40} },
            .sub = { {"atk_", atk} }, .text = i == 0 ? "ours" : "other",
        };
}

static void send(const char *json)
{
    cJSON *act = cJSON_Parse(json);
    assert(act);
    ex_dt_action(act);
    cJSON_Delete(act);
}

int main(void)
{
    globals.sub[0].name = "context"; globals.sub[0].p = &context;
    atk[0].len = 1;

    /* The HP and move locks help our admirals and nobody else. */
    reset(0);
    ex_dt_locks((1 << 2) | (1 << 3));
    assert(GET(admiral[0], "hp_") == 90 && GET(admiral[0], "movedCount_") == 0);
    for (int i = 1; i < 5; i++)
        assert(GET(admiral[i], "hp_") == 10 && GET(admiral[i], "movedCount_") == 1);

    /* Public order: 8 is the most a star has, 9 after the japanization. */
    reset(0);
    ex_dt_locks(1 << 4);
    assert(GET(star[0], "peace_") == 8 && GET(star[1], "peace_") == 8 && GET(star[2], "peace_") == 8);
    assert(GET(star[3], "peace_") == 5 && GET(star[4], "peace_") == 8 && GET(star[5], "peace_") == 9);
    reset(1);
    ex_dt_locks(1 << 4);
    assert(GET(star[0], "peace_") == 9 && GET(star[2], "peace_") == 9 && GET(star[3], "peace_") == 5);

    /* Saves with the old value of 100 recover without that lock, too. */
    for (int k = 0; k < 2; k++) {
        reset(0);
        cJSON *root = cJSON_CreateObject();
        if (k) ex_dt_locks(1); else ex_dt_populate(root);
        assert(GET(star[0], "peace_") == 3 && GET(star[1], "peace_") == 0 && GET(star[2], "peace_") == 8);
        assert(GET(star[3], "peace_") == 5 && GET(star[4], "peace_") == 8);
        if (!k) {
            /* The editor offers our admirals. */
            cJSON *chars = cJSON_GetObjectItem(root, "exCharacters");
            assert(cJSON_GetArraySize(chars) == 1);
            assert(!strcmp(cJSON_GetObjectItem(cJSON_GetArrayItem(chars, 0), "name")->valuestring, "ours"));
        }
        cJSON_Delete(root);
    }

    /* Editing everyone means everyone on our side; levels end at 10. */
    reset(0);
    send("{\"exCharEdit\":{\"target\":-1,\"lv\":99,\"exp\":5000,\"fullHeal\":true}}");
    assert(GET(admiral[0], "level_") == 10 && GET(admiral[0], "exp_") == 999
           && GET(admiral[0], "hp_") == GET(admiral[0], "maxHp_"));
    for (int i = 1; i < 5; i++)
        assert(GET(admiral[i], "level_") == 2 && GET(admiral[i], "hp_") == 10);
    reset(0);
    send("{\"cheat\":\"fullHeal\"}");
    assert(GET(admiral[0], "hp_") == 90 && GET(admiral[1], "hp_") == 10);

    /* The editors send back every value that they show. Only the changed ones count: a fleet
     * whose first attack value is 0 lost the others when anything was edited. */
    reset(0);
    atk[0] = (struct page){ .len = 4 };
    atk[0].f[2].v = 60;
    cJSON *root = cJSON_CreateObject();
    ex_dt_populate(root);
    cJSON *shown = cJSON_GetArrayItem(cJSON_GetObjectItem(root, "exCharacters"), 0);
    assert(cJSON_GetObjectItem(shown, "atk")->valueint == 60 && cJSON_GetObjectItem(shown, "direction")->valueint == 40);
    cJSON_Delete(root);
    level_calls = 0;
    send("{\"exCharEdit\":{\"target\":0,\"lv\":2,\"exp\":7,\"hp\":10,\"hpMax\":90,\"atk\":60,\"scout\":1,\"direction\":2000}}");
    assert(!level_calls && atk[0].f[0].v == 0 && atk[0].f[2].v == 60 && GET(admiral[0], "direction_") == 999);
    send("{\"exCharEdit\":{\"target\":0,\"lv\":3,\"exp\":7,\"hp\":10,\"hpMax\":90,\"atk\":60,\"scout\":1}}");
    assert(level_calls == 1 && GET(admiral[0], "maxHp_") == 93 && atk[0].f[0].v == 0 && atk[0].f[2].v == 103);
    send("{\"exCharEdit\":{\"target\":0,\"lv\":0,\"atk\":500}}");
    assert(GET(admiral[0], "level_") == 0 && atk[0].f[0].v == 500 && atk[0].f[3].v == 500);

    /* Unlocked ships are developed ones: buildable, off the development list, and with a turn,
     * without which the equipment lists leave them out. Unused entries stay unused. */
    static const int id[3] = { 7, 8, -1 }, turn[3] = { -1, 0, -1 };
    for (int i = 0; i < 3; i++)
        ship[i] = (struct page){ .f = { {"id_", id[i]}, {"count_", i ? 120 : 0}, {"isMakable_", 0}, {"isDevelopEnable_", 1}, {"getTurn_", turn[i]} } };
    send("{\"cheat\":\"unlockShips\"}");
    for (int i = 0; i < 2; i++)
        assert(GET(ship[i], "isMakable_") == 1 && GET(ship[i], "isDevelopEnable_") == 0);
    assert(GET(ship[0], "count_") == 99 && GET(ship[0], "getTurn_") == 1);
    assert(GET(ship[1], "count_") == 120 && GET(ship[1], "getTurn_") == 0);
    assert(GET(ship[2], "isMakable_") == 0 && GET(ship[2], "getTurn_") == -1);

    /* A fleet shot down in one attack is restored before the script looks for survivors. */
    reset(0);
    GET(admiral[0], "hp_") = 0;
    lock_mask = 1 << 3;
    ex_dt_on_battle_damage();
    assert(GET(admiral[0], "hp_") == 0);
    lock_mask = 1 << 2;
    ex_dt_on_battle_damage();
    assert(GET(admiral[0], "hp_") == 90 && GET(admiral[0], "movedCount_") == 1 && GET(admiral[1], "hp_") == 10);
    return 0;
}
"""


SANBIKI = r"""
static struct page chr[104], place, item[1];
static struct page chrs = { .len = 104, .elem = chr }, items = { .len = 1, .elem = item };

FUNCS

static void reset(void)
{
    for (int i = 0; i < 104; i++)
        chr[i] = (struct page){ .f = { {SB_F_HP_CN, 10}, {SB_F_HPMAX_CN, i ? 90 : 0}, {SB_F_ATK_CN, 5}, {SB_F_CATK_CN, 5} }, .text = "x" };
    /* The third hero is replaced by 101, 20 is hired and 40 an enemy on the field. */
    place = (struct page){ .f = { {"", 1}, {"", 2}, {"", 101}, {"", 0}, {"", 40}, {"", 41} } };
}

static bool own(int i) { return (i >= 1 && i <= 3) || i == 20 || i == 101; }

int main(void)
{
    globals = (struct page){
        .f = { {SB_G_GOLD_CN, 0}, {SB_G_LUCK_CN, 0}, {SB_G_BAD_CN, 0}, {SB_G_MERC_CN, 20} },
        .sub = { {SB_G_CHR_CN, &chrs}, {SB_G_PLACE_CN, &place}, {SB_G_ITEM_CN, &items} },
    };
    reset();
    ex_sb_locks(1 << 1);
    for (int i = 0; i < 104; i++)
        assert(GET(chr[i], SB_F_HP_CN) == (own(i) ? 90 : 10));

    reset();
    cJSON *act = cJSON_Parse("{\"exCharEdit\":{\"target\":-1,\"atk\":999}}");
    ex_sb_action(act);
    cJSON_Delete(act);
    for (int i = 0; i < 104; i++)
        assert(GET(chr[i], SB_F_ATK_CN) == (own(i) ? 999 : 5));

    cJSON *root = cJSON_CreateObject();
    ex_sb_populate(root);
    cJSON *list = cJSON_GetObjectItem(root, "exCharacters"), *c;
    assert(cJSON_GetArraySize(list) == 5);
    cJSON_ArrayForEach(c, list) assert(own(cJSON_GetObjectItem(c, "index")->valueint));
    cJSON_Delete(root);
    return 0;
}
"""

HARUURARE = r"""
static struct page members, enable;

FUNCS

static struct page context;
static void reset(int level, int point)
{
    context = (struct page){
        .f = { {"money", 5}, {"creditLevel", level}, {"creditPoint", point}, {"jounou", 1} },
        .sub = { {"member", &members}, {"itemEnableBuy", &enable} },
    };
}

int main(void)
{
    globals.sub[0].name = "g_gameContext"; globals.sub[0].p = &context;

    /* The credit has icons from -3 to 3. */
    reset(-2, 1);
    ex_hu_locks(1 << 2);
    assert(GET(context, "creditLevel") == 3 && GET(context, "creditPoint") == 1);
    ex_hu_action(cJSON_Parse("{\"credit\":99999}"));
    assert(GET(context, "creditLevel") == 3 && GET(context, "creditPoint") == 1);

    /* What the lock used to write is repaired without it, valid values stay. */
    reset(10, 9999);
    ex_hu_locks(1 << 0);
    assert(GET(context, "creditLevel") == 3 && GET(context, "creditPoint") == 0);
    reset(-3, -1);
    ex_hu_locks(1 << 0);
    assert(GET(context, "creditLevel") == -3 && GET(context, "creditPoint") == -1);
    return 0;
}
"""

YORUGAKURU = r"""
enum { AIN_INT = 10 };
enum { FN_MAX_HP, NR_FUNCTIONS };
static struct ain { struct { const char *name; int nr_args; struct { int data; } return_type; } functions[NR_FUNCTIONS]; } *ain =
    &(struct ain){ { { "C_Ability@GetMaxHPRevised", 0, { AIN_INT } } } };
static int ain_get_function(struct ain *a, const char *name) { return strcmp(a->functions[0].name, name) ? -1 : 0; }
static int call_stack_ptr = 1;
static bool in_get_max_hp_revised;
static bool vm_callstack_has_fno(int fno) { return fno == FN_MAX_HP && in_get_max_hp_revised; }
static int max_hp_calls;
static struct page chr[2], abilities = { .len = 2, .elem = chr };

/* A skill of the second character adds 10 % to her HP. */
static int32_t vm_dd_call_int_0(int fno, int slot, int32_t def)
{
    (void)def;
    assert(fno == FN_MAX_HP);
    max_hp_calls++;
    struct page *a = vm_safe_get_page(slot);
    return GET(*a, "hp_max") * (a == &chr[1] ? 110 : 100) / 100;
}
static struct {
    bool yk_casual_active;
    int32_t yk_orig_rate, yk_orig_recover, yk_orig_expand;
} ex_sticky_locks;
static void ex_yk_refresh_hud(bool face_changed, bool money_changed, int32_t money_val)
{
    (void)face_changed;
    (void)money_changed;
    (void)money_val;
}

FUNCS

static void reset(int hp_max)
{
    for (int i = 0; i < 2; i++)
        chr[i] = (struct page){ .f = { {"hp", 0}, {"hp_max", hp_max}, {"m_nDown", 100}, {"m_nPoison", 0}, {"m_nParalysis", 0},
            {"m_nSleep", 9}, {"m_nBound", 0}, {"m_nConfusion", 0}, {"money", 5}, {"STR", 20}, {"strength", 3} } };
}

static void send(const char *json)
{
    cJSON *act = cJSON_Parse(json);
    assert(act);
    ex_yk_action(act);
    cJSON_Delete(act);
}

int main(void)
{
    globals.sub[0].name = "LAbility::m_pAbilities"; globals.sub[0].p = &abilities;

    /* Who was knocked out in one blow gets up again, with all her HP. */
    reset(100);
    max_hp_calls = 0;
    ex_yk_locks(1 << 1, false);
    assert(GET(chr[0], "hp") == 100 && GET(chr[1], "hp") == 110);
    assert(max_hp_calls == 2);
    for (int i = 0; i < 2; i++)
        assert(GET(chr[i], "m_nDown") == 0 && GET(chr[i], "m_nSleep") == 9);

    /* Steady-state frames at full HP skip redundant VM calls until damaged. */
    ex_yk_locks(1 << 1, false);
    assert(max_hp_calls == 2);
    GET(chr[1], "hp") = 105;
    ex_yk_locks(1 << 1, false);
    assert(GET(chr[1], "hp") == 110 && max_hp_calls == 3);

    /* Re-entrancy guard: if already inside GetMaxHPRevised, fall back to hp_max. */
    GET(chr[1], "hp") = 50;
    in_get_max_hp_revised = true;
    ex_yk_locks(1 << 1, false);
    assert(GET(chr[1], "hp") == 100 && max_hp_calls == 3);
    in_get_max_hp_revised = false;

    reset(100);
    ex_yk_locks(1 << 0, false);
    assert(GET(chr[0], "hp") == 0 && GET(chr[0], "m_nDown") == 100 && GET(chr[0], "money") == 999999);

    /* An edit keeps to the limits of the game and leaves the training alone. */
    reset(100);
    send("{\"exCharEdit\":{\"target\":1,\"hp\":99999,\"atk\":9999}}");
    assert(GET(chr[1], "hp") == 110 && GET(chr[1], "STR") == 999 && GET(chr[1], "strength") == 3);
    assert(GET(chr[0], "STR") == 20);
    send("{\"exCharEdit\":{\"target\":-1,\"hpMax\":99999,\"fullHeal\":true}}");
    assert(GET(chr[0], "hp_max") == 9999 && GET(chr[0], "hp") == 9999);

    /* No maximum, no healing and no VM call. */
    reset(0);
    GET(chr[0], "hp") = 42;
    int before_zero = max_hp_calls;
    send("{\"exCharEdit\":{\"target\":0,\"fullHeal\":true}}");
    assert(GET(chr[0], "hp") == 42 && max_hp_calls == before_zero);

    /* The ids of the abilities are the numbers of the characters, which begin with 1. */
    struct page data[2] = {
        { .text = "1", .f = { {"<Id>", 0}, {"<CharaNo>", 1} } },
        { .text = "2", .f = { {"<Id>", 1}, {"<CharaNo>", 2} } },
    };
    struct page characters = { .len = 2, .elem = data };
    static const char *const names[] = { "", "1", "2", "" };
    for (int id = 0; id < 4; id++) {
        char *name = ex_yk_find_name(&characters, id);
        assert(!strcmp(name, names[id]));
        free(name);
    }
    return 0;
}
"""


DAIBANCHOU = r"""
struct ain { int dummy; };
static struct ain test_ain, *ain = &test_ain;
static struct { int fno, struct_page; } call_stack[3] = { { 10, -1 }, { 20, 100 }, { 21, 100 } };
static int call_stack_ptr;
static int ain_get_function(struct ain *a, const char *n)
{
    (void)a;
    return !strcmp(n, "StructBattle@Go") ? 20 : !strcmp(n, "StructBattle@CopyViewChrHelthVit") ? 21
        : !strcmp(n, "StructBattle@SetAttackResultData") ? 22 : -1;
}
static pthread_mutex_t g_mod_mutex = PTHREAD_MUTEX_INITIALIZER;
static int lock_mask;
static int ex_get_lock_mask_locked(const char *id) { assert(!strcmp(id, "daibanchou")); return lock_mask; }

/* The player's roster is organization 1; 2 is an enemy. aMyChr are copies of the player's. */
static struct page names[4] = { { .text = "ours" }, { .text = "recruit A" }, { .text = "recruit B" }, { .text = "theirs" } };
static struct page unused[1], ours[3], theirs[1], my[3], my_view[3], en[3];
static struct page rosters[3] = { { .len = 0, .elem = unused }, { .len = 3, .elem = ours }, { .len = 1, .elem = theirs } };
static struct page mgrs[3], orgs_[3], orgs = { .len = 3, .elem = orgs_ }, gv;
static struct page l_my = { .len = 3, .elem = my }, l_view = { .len = 3, .elem = my_view }, l_en = { .len = 3, .elem = en };
static struct page battle_page = { .sub = { {"aMyChr", &l_my}, {"aMyChrView", &l_view}, {"aEnChr", &l_en} } };
/* The arguments of SetAttackResultData: two indices, then the fighters. Slots 102 and 103 */
static struct page locals, fighter, enemy_fighter;
static struct page *vm_db_page(int slot)
{
    return slot == 100 ? &battle_page : slot == 101 ? &locals : slot == 102 ? &fighter
        : slot == 103 ? &enemy_fighter : vm_safe_get_page(slot);
}
static int32_t ex_local_int_get(struct page *p, int i, int32_t def) { return p == &locals ? p->f[i].v : def; }
#define vm_safe_get_page vm_db_page

FUNCS

static struct page chr(int nr, int name)
{
    return (struct page){ .f = { {"nChr", nr}, {"nNowHelth", 5}, {"nMaxHelth", 90}, {"nNowVit", 1}, {"nMaxVit", 6}, {"nAlive", 1},
        {"nLoyalty", 40}, {"nLv", 1}, {"nExp", 0}, {"nAttack", 10}, {"nHit", 10}, {"nAvoid", 10} }, .sub = { {"m_sName", &names[name]} } };
}
static void reset(void)
{
    /* The nameless recruits share a number. */
    ours[0] = chr(1, 0); ours[1] = chr(500, 1); ours[2] = chr(500, 2);
    theirs[0] = en[0] = chr(7, 3);
    my[0] = my_view[0] = ours[0]; my[1] = my_view[1] = ours[2];
    my[2] = my_view[2] = en[1] = en[2] = chr(0, 0);
}
static void send(const char *json)
{
    cJSON *act = cJSON_Parse(json);
    assert(act);
    ex_db_action(act);
    cJSON_Delete(act);
}

int main(void)
{
    globals.sub[0].name = "aOrganization"; globals.sub[0].p = &orgs;
    globals.sub[1].name = "GlobalVar"; globals.sub[1].p = &gv;
    gv = (struct page){ .f = { {"nGold", 0}, {"nGoldDammy", 0}, {"nGoldCrc1", 0}, {"nGoldCrc2", 0}, {"nTurnCount", 5} } };
    for (int i = 0; i < 3; i++) {
        mgrs[i].sub[0].name = "aServant"; mgrs[i].sub[0].p = &rosters[i];
        orgs_[i].sub[0].name = "Servant"; orgs_[i].sub[0].p = &mgrs[i];
    }

    /* The locks work on the player's organization. */
    reset();
    ex_db_locks((1 << 1) | (1 << 2));
    for (int i = 0; i < 3; i++)
        assert(GET(ours[i], "nNowHelth") == 90 && GET(ours[i], "nNowVit") == 6 && GET(ours[i], "nLoyalty") == 99);
    assert(GET(theirs[0], "nNowHelth") == 5 && GET(theirs[0], "nLoyalty") == 40);
    assert(GET(my[0], "nNowHelth") == 5); /* old data: there is no battle */

    /* In a battle the copies count, and only those of our side. */
    call_stack_ptr = 3;
    GET(my[1], "nAlive") = 0; GET(my[1], "nNowHelth") = 0;
    ex_db_locks(1 << 1);
    assert(GET(my[0], "nNowHelth") == 90 && GET(my_view[0], "nNowHelth") == 90 && GET(my[0], "nNowVit") == 6);
    assert(GET(my[1], "nNowHelth") == 0 && GET(my[2], "nNowHelth") == 5 && GET(en[0], "nNowHelth") == 5);

    /* A blow takes all HP: the script marks the fighter as dead and stores that, all in one frame. */
    locals = (struct page){ .f = { {"nMyChr", 0}, {"nEnChr", 0}, {"sMyChr", 102}, {"sEnChr", 103} } };
    fighter = my[0]; enemy_fighter = en[0];
    GET(fighter, "nNowHelth") = GET(fighter, "nAlive") = GET(enemy_fighter, "nNowHelth") = GET(enemy_fighter, "nAlive") = 0;
    ex_db_before_method(22, 100, 101);
    assert(GET(fighter, "nAlive") == 0); /* the lock is off */
    lock_mask = 1 << 1;
    ex_db_before_method(22, 100, 101);
    assert(GET(fighter, "nAlive") == 1 && GET(fighter, "nNowHelth") == 90 && GET(fighter, "nNowVit") == 6);
    assert(GET(enemy_fighter, "nAlive") == 0 && GET(enemy_fighter, "nNowHelth") == 0);

    /* Some skills hit the whole party. */
    GET(my[0], "nNowHelth") = 0;
    ex_db_before_method(20, 100, 101);
    assert(GET(my[0], "nNowHelth") == 0);
    ex_db_before_method(21, 100, 101);
    assert(GET(my[0], "nNowHelth") == 90 && GET(en[0], "nNowHelth") == 5);

    /* An edit reaches the copy of the same character, also among those with the same number. */
    reset();
    send("{\"exCharEdit\":{\"target\":2,\"hpMax\":2000,\"hp\":2000,\"vitMax\":99,\"vit\":99,\"atk\":50}}");
    assert(GET(ours[2], "nNowHelth") == 999 && GET(ours[2], "nMaxVit") == 10 && GET(ours[2], "nAttack") == 50);
    assert(GET(my[1], "nNowHelth") == 999 && GET(my[1], "nNowVit") == 10 && GET(my_view[1], "nAttack") == 50);
    assert(GET(ours[1], "nNowHelth") == 5 && GET(my[0], "nNowHelth") == 5 && GET(en[0], "nAttack") == 10);
    send("{\"exCharEdit\":{\"target\":0,\"hp\":0}}"); /* 0 would delete the character */
    assert(GET(ours[0], "nNowHelth") == 1 && GET(my[0], "nNowHelth") == 1);
    return 0;
}
"""


TSUMASHIBORI = r"""
FUNCS

static void send(const char *json)
{
    cJSON *act = cJSON_Parse(json);
    assert(act);
    ex_ts_action(act);
    cJSON_Delete(act);
}

int main(void)
{
    /* ITEM_DATA.nCOUNT is the stock of the shop, ITEM_PLAYER our bag. nTYPE 2 is equipment. */
    static struct page item[5], hero;
    for (int i = 0; i < 5; i++)
        item[i] = (struct page){ .f = { {"nCOUNT", 3}, {"nTYPE", i < 2 ? 1 : i} } };
    static struct page data = { .len = 5, .elem = item };
    static struct page own = { .len = 5, .f = { {"0", 2}, {"1", 0}, {"2", 1}, {"3", 1}, {"4", 1} } };
    hero = (struct page){ .f = { {TS_F_HP, 5}, {TS_F_HPMAX, 80}, {TS_F_SP, 5}, {TS_F_SPMAX, 60}, {TS_F_GOLD, 0}, {TS_F_LV, 1}, {TS_F_EXP, 0} } };
    globals.sub[0].name = "ITEM_DATA"; globals.sub[0].p = &data;
    globals.sub[1].name = "ITEM_PLAYER"; globals.sub[1].p = &own;
    globals.sub[2].name = TS_G_HERO; globals.sub[2].p = &hero;

    send("{\"cheat\":\"maxItems\"}");
    static const int bag[5] = { 9, 0, 1, 9, 1 };
    for (int i = 0; i < 5; i++)
        assert(own.f[i].v == bag[i] && GET(item[i], "nCOUNT") == 3);

    /* The shop adds one before it closes the entry, and there is no picture for 10. */
    own.f[0].v = 10;
    ex_ts_locks(1 << 4);
    assert(own.f[0].v == 9);

    send("{\"hp\":500}");
    assert(GET(hero, TS_F_HP) == 80);
    send("{\"hp\":5000,\"hpMax\":5000,\"sp\":70,\"spMax\":5000}");
    assert(GET(hero, TS_F_HPMAX) == 999 && GET(hero, TS_F_HP) == 999 && GET(hero, TS_F_SPMAX) == 999 && GET(hero, TS_F_SP) == 70);
    return 0;
}
"""


def run_harness(harness, prefix, functions):
    funcs = extract_defines(EXTRA_INC, prefix) + "\n\n" + "\n\n".join(
        extract_function(EXTRA_INC, name) for name in ("ex_json_int", "ex_json_cheat_is", *functions))
    compile_and_run(COMMON + harness.replace("FUNCS", funcs), [ROOT / "src/cJSON.c"], ["-lm", "-lpthread"])


class ModifierOwnSideTests(unittest.TestCase):
    def test_daiteikoku(self):
        run_harness(DAITEIKOKU, "DT_", ("ex_dt_fix_peace", "ex_dt_max_atk", "ex_dt_set_level", "ex_dt_populate", "ex_dt_locks",
                                        "ex_dt_on_battle_damage", "ex_dt_action"))

    def test_daibanchou(self):
        run_harness(DAIBANCHOU, "DB_|R06_F_NAME", ("ex_db_get_gold", "ex_db_set_gold", "ex_db_player_servants",
                    "ex_running_object", "ex_db_battle", "ex_db_refill", "ex_db_refill_battle", "ex_db_before_method",
                    "ex_db_battle_copies", "ex_db_locks", "ex_db_edit", "ex_db_action"))

    def test_tsumashibori(self):
        run_harness(TSUMASHIBORI, "TS_", ("ex_ts_locks", "ex_ts_action"))

    def test_sanbiki(self):
        run_harness(SANBIKI, "SB_", ("ex_sb_is_own", "ex_sb_populate", "ex_sb_locks", "ex_sb_action"))

    def test_haruurare_credit(self):
        run_harness(HARUURARE, "HU_", ("ex_hu_fix_credit", "ex_hu_locks", "ex_hu_action"))

    def test_yorugakuru(self):
        run_harness(YORUGAKURU, "YK_", ("ex_yk_find_name", "ex_yk_full_hp", "ex_yk_fill_hp", "ex_yk_locks", "ex_yk_action"))

    def test_battle_damage_hook(self):
        source = (ROOT / MODIFIER_C).read_text(encoding="utf-8")
        self.assertIn('ain_get_function(ain, "SceneBattle@calcResult")', source)
        body = extract_function(MODIFIER_C, "modifier_after_method_return")
        self.assertRegex(body, r"fno == s_dt_fn_calc_result\)\s+ex_dt_on_battle_damage\(\);")


if __name__ == "__main__":
    unittest.main()
