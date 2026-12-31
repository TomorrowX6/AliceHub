#!/usr/bin/env python3
"""Oyako Rankan modifier: the gauge exists on both sides, and only some fields decide a fight."""
from pathlib import Path
import json
import sys
import unittest

NATIVE = Path(__file__).resolve().parent
if str(NATIVE) not in sys.path:
    sys.path.insert(0, str(NATIVE))

from test_evenicle2_regressions import compile_and_run, ROOT
from test_modifier_cint_regressions import EXTRA_INC, extract_defines
from test_vm_reign_regressions import extract_function

REPO = ROOT.parent

HARNESS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"

DEFINES

struct page { int32_t guard, gmax, love, fert, fmax, count; };
static struct page cdata, edata, carr, earr;
static struct page heroine[2] = {{ 1, 3, 4, 120, 300, -1 }, { 0, 0, 0, 0, 100, -1 }};
static struct page enemy[2] = {{ -1, -1, -1, 80, 300, 9 }, { -1, -1, -1, 0, 100, 0 }};

static int32_t vm_dd_clamp(int32_t n, int32_t lo, int32_t hi) { return n < lo ? lo : n > hi ? hi : n; }
static struct page *vm_get_global_page(const char *n, const char *m)
{
    (void)m;
    return !strcmp(n, OY_G_CDATA) ? &cdata : !strcmp(n, OY_G_EDATA) ? &edata : NULL;
}
static struct page *vm_get_field_page(struct page *p, const char *n, const char *m)
{
    (void)m;
    assert(!strcmp(n, "m_acBase"));
    return p == &cdata ? &carr : p == &edata ? &earr : NULL;
}
static int vm_dd_array_len(struct page *p) { return p ? 2 : 0; }
static int vm_dd_array_elem_slot(struct page *p, int i) { return (p == &earr ? 2 : 0) + i; }
static struct page *vm_safe_get_page(int slot) { return slot < 2 ? &heroine[slot] : &enemy[slot - 2]; }
static int32_t *field(struct page *p, const char *n)
{
    if (!strcmp(n, OY_F_GUARD)) return &p->guard;
    if (!strcmp(n, OY_F_GMAX)) return &p->gmax;
    if (!strcmp(n, OY_F_LOVE)) return &p->love;
    if (!strcmp(n, OY_F_FERT)) return &p->fert;
    if (!strcmp(n, OY_F_FMAX)) return &p->fmax;
    if (!strcmp(n, OY_F_ECOUNT)) return &p->count;
    fprintf(stderr, "a field that the script does not use\n");
    abort();
}
static int vm_get_field_int(struct page *p, const char *n, const char *m, int def) { (void)m; (void)def; return *field(p, n); }
static void vm_set_field_int(struct page *p, const char *n, const char *m, int32_t v) { (void)m; *field(p, n) = v; }

FUNCS

static void send(const char *json) { cJSON *act = cJSON_Parse(json); assert(act); ex_oy_action(act); cJSON_Delete(act); }

int main(void)
{
    /* Clearing the gauges is for the opponents. The hero needs his own. */
    ex_oy_locks(1 << 2);
    assert(heroine[0].fert == 120 && enemy[0].fert == 0 && enemy[0].count == 9);

    /* A fight ends when the count reaches 0 after a blow, so it must start with 1 at least.
     * The entry that never attacks stays as it is. */
    ex_oy_locks(1 << 3);
    assert(enemy[0].count == 1 && enemy[1].count == 0 && heroine[0].fert == 120);

    /* The love level goes to 9; the helpers, who have none, get none. */
    ex_oy_locks(1 << 1);
    assert(heroine[0].love == 9 && heroine[1].love == 0 && heroine[0].guard == 1);
    ex_oy_locks(1 << 0);
    assert(heroine[0].guard == 3 && heroine[1].guard == 0);

    /* The editor keeps to the limits: the script tests a full gauge with "equal". */
    send("{\"exCharEdit\":{\"target\":0,\"hp\":999,\"love\":99,\"fert\":999}}");
    assert(heroine[0].guard == 3 && heroine[0].love == 9 && heroine[0].fert == 300);
    send("{\"exCharEdit\":{\"target\":-1,\"love\":0}}");
    assert(heroine[0].love == 1 && heroine[1].love == 0 && heroine[0].fert == 300);

    enemy[0].fert = 50; enemy[0].count = 6;
    send("{\"cheat\":\"fullHeal\"}");
    assert(heroine[0].love == 9 && heroine[0].fert == 300 && enemy[0].fert == 0 && enemy[0].count == 6);
    send("{\"cheat\":\"weakenEnemy\"}");
    assert(enemy[0].count == 1);
    return 0;
}
"""


class OyakorankanModifierTests(unittest.TestCase):
    def test_locks_work_on_the_right_side_and_on_fields_in_use(self):
        funcs = "\n\n".join(extract_function(EXTRA_INC, name) for name in (
            "ex_json_int", "ex_json_cheat_is", "ex_oy_locks", "ex_oy_action"))
        code = HARNESS.replace("DEFINES", extract_defines(EXTRA_INC, "OY_")).replace("FUNCS", funcs)
        compile_and_run(code, [ROOT / "src/cJSON.c"], ["-lm"])

    def test_boost_does_not_clear_the_gauge_of_the_hero(self):
        catalog = json.loads((REPO / "linux-desktop/data/modifier-catalog.json").read_text(encoding="utf-8"))
        game = next(g for g in catalog["games"] if g["id"] == "oyakorankan")
        self.assertEqual(game["charBoost"], {"hp": 999, "love": 9})
        for path in ("project/app/src/main/java/io/github/kichikuou/xsystem4/GenericModifierRegistry.kt",
                     "windows/AliceHub.Core/ModifierGameCatalog.cs", "ios/App/ModifierGamePanels.swift",
                     "ohos/entry/src/main/ets/overlay/ModifierCatalog.ets"):
            text = (REPO / path).read_text(encoding="utf-8")
            for old in ("满星级评价", '"fert" to 0', '["fert"] = 0', '"fert": 0', '"fert":0'):
                self.assertNotIn(old, text, path)


if __name__ == "__main__":
    unittest.main()
