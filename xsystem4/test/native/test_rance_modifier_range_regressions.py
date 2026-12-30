#!/usr/bin/env python3
"""Rance series modifiers must stay within what the games' screens and scripts handle.

Runs the real functions of modifier.c on heap pages laid out as in the games' .ain files.
"""
from pathlib import Path
import sys
import unittest

NATIVE = Path(__file__).resolve().parent
if str(NATIVE) not in sys.path:
    sys.path.insert(0, str(NATIVE))

from test_evenicle2_regressions import compile_and_run
from test_modifier_cint_regressions import MODIFIER_C, extract_defines
from test_vm_reign_regressions import extract_function

HEAP = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { GLOBAL_PAGE, LOCAL_PAGE, STRUCT_PAGE, ARRAY_PAGE };
enum { AIN_ARRAY_INT = 14, AIN_ARRAY_STRUCT = 17 };
union vm_value { int32_t i; float f; };
struct page { int type; int index; int nr_vars; union vm_value values[128]; };
static struct { struct page *page; } heap[64];
static bool vm_globals_ready(void) { return true; }

static struct page *r03_checked_page(int slot, int type, int index, int members)
{
    if (slot <= 0 || slot >= 64) return NULL;
    struct page *p = heap[slot].page;
    return p && p->type == type && (index < 0 || p->index == index) && p->nr_vars >= members ? p : NULL;
}

static struct page *new_page(int slot, int type, int index, int nr_vars)
{
    struct page *p = calloc(1, sizeof(*p));
    p->type = type; p->index = index; p->nr_vars = nr_vars;
    return heap[slot].page = p;
}
"""


def functions(*names):
    return "\n\n".join(extract_function(MODIFIER_C, name) for name in names)


class RanceModifierRangeTests(unittest.TestCase):
    def test_rance01_chip_capacity_fits_the_page_markers(self):
        """The tray has frames for five pages of seven chips; 99 pushed the first off the screen."""
        compile_and_run(HEAP + r"""
static int s_r01_chipdep_glob = 0, s_r01_chipdep_type = 5;
static int s_r01_fn_set_max_chip = 100, s_r01_fn_set_max_dep = 101;

/* Player@setMaxChipCount and Player@setMaxChipCountDepository call ChipDepository@setSize. */
static void vm_call_method_1(int fno, int self, int32_t n)
{
    assert(self == 9);
    struct page *d = heap[heap[1].page->values[fno - 100].i].page;
    if (heap[d->values[1].i].page->nr_vars <= n) d->values[2].i = n;
}
""" + extract_defines(MODIFIER_C, "R01_CHIPS_MAX") + "\n" + functions(
            "r01_get_chip_depository", "r01_chip_count", "r01_max_chip_cap") + r"""
int main(void)
{
    new_page(0, GLOBAL_PAGE, 0, 1)->values[0].i = 1;
    struct page *deps = new_page(1, ARRAY_PAGE, AIN_ARRAY_STRUCT, 2);
    for (int i = 0; i < 2; i++) {
        deps->values[i].i = 2 + i;
        struct page *d = new_page(2 + i, STRUCT_PAGE, 5, 3);
        d->values[1].i = 4 + i;
        d->values[2].i = i ? 14 : 5;
        new_page(4 + i, ARRAY_PAGE, AIN_ARRAY_STRUCT, 3);
    }
    r01_max_chip_cap(9);
    assert(heap[2].page->values[2].i == 35 && heap[3].page->values[2].i == 35);

    /* Saves from older versions are repaired, but no chip gets lost. */
    heap[2].page->values[2].i = 99;
    heap[3].page->values[2].i = 999;
    heap[5].page->nr_vars = 50;
    r01_max_chip_cap(9);
    assert(heap[2].page->values[2].i == 35 && heap[3].page->values[2].i == 50);
    return 0;
}
""", [])


if __name__ == "__main__":
    unittest.main()
