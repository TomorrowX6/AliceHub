#!/usr/bin/env python3
"""Heartful Maman modifier: help the hero and not his rivals, and keep level and value together."""
from pathlib import Path
import sys
import unittest

NATIVE = Path(__file__).resolve().parent
if str(NATIVE) not in sys.path:
    sys.path.insert(0, str(NATIVE))

from test_evenicle2_regressions import compile_and_run, ROOT
from test_modifier_cint_regressions import EXTRA_INC, extract_defines
from test_vm_reign_regressions import extract_function

HARNESS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"

#define EX_KEY_MAMAN 0
struct page { int32_t v; int32_t m_nCondom, m_nWild, m_nWildLimit, m_nMotherComplex, m_nMotherComplexLevel, m_nHumor; };
static struct page game, fondness, values, love[4];

static int32_t vm_dd_clamp(int32_t n, int32_t lo, int32_t hi) { return n < lo ? lo : n > hi ? hi : n; }
static struct page *vm_get_global_page(const char *n, const char *m)
{
    (void)m;
    return !strcmp(n, "g_cGameParam") ? &game : !strcmp(n, "g_cFondnessParam") ? &fondness : NULL;
}
static struct page *vm_get_field_page(struct page *p, const char *n, const char *m)
{
    (void)m;
    return p == &fondness && !strcmp(n, "m_anValue") ? &values : NULL;
}
static int vm_dd_array_len(struct page *p) { return p == &values ? 4 : 0; }
static int vm_dd_array_elem_slot(struct page *p, int i) { (void)p; return i; }
static struct page *vm_safe_get_page(int slot) { return &love[slot]; }
static int32_t *field(struct page *p, const char *n)
{
#define X(f) if (!strcmp(n, #f)) return &p->f;
    X(m_nCondom) X(m_nWild) X(m_nWildLimit) X(m_nMotherComplex) X(m_nMotherComplexLevel) X(m_nHumor)
    abort();
}
static int32_t ex_field_cint_read(struct page *p, const char *n, int32_t def) { (void)def; return *field(p, n); }
static void ex_field_cint_write(struct page *p, const char *n, int32_t v, int key) { (void)key; *field(p, n) = v; }
static int32_t ex_cint_read(struct page *p, int32_t def) { (void)def; return p->v; }
static void ex_cint_write_xor(struct page *p, int32_t v, int key, int k) { (void)key; (void)k; p->v = v; }

FUNCS

static void send(const char *json) { cJSON *act = cJSON_Parse(json); assert(act); ex_mm_action(act); cJSON_Delete(act); }

int main(void)
{
    /* The love for the hero reaches the maximum. His rivals, who follow in the list, get nothing. */
    love[0].v = 30; love[1].v = 40; love[2].v = 0; love[3].v = 250;
    ex_mm_locks(1 << 2);
    assert(love[0].v == 1000 && love[1].v == 40 && love[2].v == 0 && love[3].v == 250);

    /* Level and limit follow the value, 20 per level. */
    game = (struct page){ .m_nWildLimit = 20 };
    send("{\"mcon\":65,\"wild\":100}");
    assert(game.m_nMotherComplex == 65 && game.m_nMotherComplexLevel == 3 && game.m_nWildLimit == 80 && game.m_nWild == 80);
    send("{\"mcon\":500}");
    assert(game.m_nMotherComplex == 100 && game.m_nMotherComplexLevel == 5 && game.m_nWildLimit == 100);

    /* A value that the editor only sends back changes nothing. */
    game.m_nMotherComplexLevel = 4;
    send("{\"mcon\":100,\"humor\":9}");
    assert(game.m_nMotherComplexLevel == 4 && game.m_nHumor == 5);
    return 0;
}
"""


class MamanModifierTests(unittest.TestCase):
    def test_lock_helps_the_hero_and_levels_follow_the_values(self):
        funcs = extract_defines(EXTRA_INC, "MM_") + "\n\n" + "\n\n".join(extract_function(EXTRA_INC, name) for name in (
            "ex_json_int", "ex_json_cheat_is", "ex_mm_locks", "ex_mm_action"))
        compile_and_run(HARNESS.replace("FUNCS", funcs), [ROOT / "src/cJSON.c"], ["-lm"])


if __name__ == "__main__":
    unittest.main()
