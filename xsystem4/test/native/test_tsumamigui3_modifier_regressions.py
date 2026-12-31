#!/usr/bin/env python3
"""Tsumamigui 3 modifier: feelings are a choice between persons, and levels end where the pictures end."""
from pathlib import Path
import sys
import unittest

NATIVE = Path(__file__).resolve().parent
if str(NATIVE) not in sys.path:
    sys.path.insert(0, str(NATIVE))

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

#define EX_KEY_TSUMAMIGUI3 0
struct page { const char *key; int32_t m_nLevel, m_nSeed, m_nEnemySemen, m_nRelation, m_nMoney, m_nEnergy; };
static struct page game, heroine_param, heroines, h[4] = { { .key = "海夕里" }, { .key = "砂夜子" }, { .key = "藍" }, { .key = "菫" } };

static int32_t vm_dd_clamp(int32_t n, int32_t lo, int32_t hi) { return n < lo ? lo : n > hi ? hi : n; }
static struct page *vm_get_global_page(const char *n, const char *m)
{
    (void)m;
    return !strcmp(n, "g_cGameParam") ? &game : !strcmp(n, "g_cHeroineParam") ? &heroine_param : NULL;
}
static struct page *vm_get_field_page(struct page *p, const char *n, const char *m)
{
    (void)m;
    return p == &heroine_param && !strcmp(n, "m_acBase") ? &heroines : NULL;
}
static int vm_dd_array_len(struct page *p) { return p == &heroines ? 4 : 0; }
static int vm_dd_array_elem_slot(struct page *p, int i) { (void)p; return i; }
static struct page *vm_safe_get_page(int slot) { return &h[slot]; }
static char *vm_dd_get_field_utf8(struct page *p, const char *n, const char *m) { (void)m; assert(!strcmp(n, "m_szKey")); return strdup(p->key); }
static int32_t *field(struct page *p, const char *n)
{
#define X(f) if (!strcmp(n, #f)) return &p->f;
    X(m_nLevel) X(m_nSeed) X(m_nEnemySemen) X(m_nRelation) X(m_nMoney) X(m_nEnergy)
    abort();
}
static int32_t ex_field_cint_read(struct page *p, const char *n, int32_t def) { (void)def; return *field(p, n); }
static void ex_field_cint_write(struct page *p, const char *n, int32_t v, int key) { (void)key; *field(p, n) = v; }
static int32_t ex_cint_read(struct page *p, int32_t def) { (void)p; return def; }
static void ex_cint_write_xor(struct page *p, int32_t v, int key, int k) { (void)p; (void)v; (void)key; (void)k; }

FUNCS

static void send(const char *json) { cJSON *act = cJSON_Parse(json); assert(act); ex_t3g_action(act); cJSON_Delete(act); }

int main(void)
{
    /* "Boost all": older clients send 999, which is no person. */
    send("{\"exCharEdit\":{\"target\":-1,\"lv\":10,\"love\":999,\"seed\":999,\"rival\":0}}");
    static const int top[] = { 10, 10, 7, 6 };
    for (int i = 0; i < 4; i++)
        assert(h[i].m_nLevel == top[i] && h[i].m_nRelation == 2 && h[i].m_nSeed == (i < 2));
    send("{\"exCharEdit\":{\"target\":0,\"love\":1,\"seed\":0}}");
    assert(h[0].m_nRelation == 1 && h[0].m_nSeed == 0 && h[1].m_nRelation == 2);
    send("{\"exCharEdit\":{\"target\":0,\"love\":7}}");
    assert(h[0].m_nRelation == 2);

    /* Saves that hold 999 become readable again; the values of the story stay. */
    h[0].m_nRelation = 999; h[1].m_nRelation = 8; h[2].m_nRelation = 0; h[2].m_nLevel = 10; h[3].m_nLevel = 5;
    ex_t3g_locks(1 << 1);
    assert(h[0].m_nRelation == 2 && h[1].m_nRelation == 8 && h[2].m_nRelation == 0 && game.m_nEnergy == 20);
    assert(h[0].m_nLevel == 10 && h[2].m_nLevel == 7 && h[3].m_nLevel == 5);
    return 0;
}
"""


class Tsumamigui3ModifierTests(unittest.TestCase):
    def test_feelings_and_shield_stay_in_the_range_of_the_script(self):
        funcs = "\n\n".join(extract_function(EXTRA_INC, name) for name in (
            "ex_json_int", "ex_json_cheat_is", "ex_t3g_feelings", "ex_t3g_limits", "ex_t3g_repair", "ex_t3g_locks", "ex_t3g_action"))
        compile_and_run(HARNESS.replace("FUNCS", funcs), [ROOT / "src/cJSON.c"], ["-lm"])


if __name__ == "__main__":
    unittest.main()
