#!/usr/bin/env python3
"""system.GroupLoad() has to load into the objects that the program already has.

Rance X listens for characters that the story takes away, and removes them from the party.
It registers the listener once, at startup, and the listener is bound to a global object.
GroupLoad replaced that object: after a load nobody left the party any more.
"""
import tempfile
import unittest

from native_harness import LINK_STUBS
from test_maman_and_bfyy_regressions import LIBSYS4_CORE, ROOT, compile_and_run

HARNESS = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "system4/ain.h"
#include "system4/string.h"
#include "savedata.h"
#include "xsystem4.h"
#include "vm.h"
#include "vm/heap.h"
#include "vm/page.h"

struct config config;
struct page *v12_array_new(const struct ain_type *type, int size, bool init);
struct ain *ain;
union vm_value *stack;
int32_t stack_ptr;
union vm_value global_get(int i) { return heap[0].page->values[i]; }
void global_set(int i, union vm_value val, bool dtors)
{
    variable_fini(heap[0].page->values[i], ain->globals[i].type.data, dtors);
    heap[0].page->values[i] = val;
}
void vm_delegate_on_remove(struct page *page, int index) { (void)page; (void)index; }
int vm_capture_environment(int fno) { (void)fno; return -1; }
void modifier_on_config_loaded(void) {}
void modifier_on_globals_loaded(void) {}
static int r10_party_loaded_count = 0;
void modifier_on_r10_party_loaded(void) { r10_party_loaded_count++; }

enum { CONTEXT, MANAGER, CONDITION };
enum { TURN, MGR, NAME, NR_CONTEXT };
enum { CONDITIONS, ON_CHANGE, NR_MANAGER };

static int *value(int slot, int i) { return &heap_get_page(slot)->values[i].i; }
static void set_name(int slot, const char *s)
{
    heap_unref(*value(slot, NAME));
    *value(slot, NAME) = heap_alloc_string(cstr_to_string(s));
}
static int live_slots(void) { int n = 0; for (size_t i = 0; i < heap_size; i++) n += heap[i].ref > 0; return n; }

int main(int argc, char **argv)
{
    assert(argc == 2);
    struct ain_type element = { .data = AIN_STRUCT, .struc = CONDITION };
    struct ain_variable context[NR_CONTEXT] = {
        [TURN] = { .name = "m_turn", .type = { .data = AIN_INT, .struc = -1 } },
        [MGR] = { .name = "m_ng", .type = { .data = AIN_STRUCT, .struc = MANAGER } },
        [NAME] = { .name = "m_name", .type = { .data = AIN_STRING, .struc = -1 } },
    };
    struct ain_variable manager[NR_MANAGER] = {
        [CONDITIONS] = { .name = "m_cond", .type = { .data = AIN_ARRAY, .struc = -1, .rank = 1, .array_type = &element } },
        [ON_CHANGE] = { .name = "OnChangeEvent", .type = { .data = AIN_DELEGATE, .struc = 0 } },
    };
    struct ain_variable condition = { .name = "IntParam", .type = { .data = AIN_INT, .struc = -1 } };
    struct ain_struct structures[] = {
        [CONTEXT] = { .name = "GameContext", .constructor = -1, .destructor = -1, .nr_members = NR_CONTEXT, .members = context },
        [MANAGER] = { .name = "NgManager", .constructor = -1, .destructor = -1, .nr_members = NR_MANAGER, .members = manager },
        [CONDITION] = { .name = "NgCondition", .constructor = -1, .destructor = -1, .nr_members = 1, .members = &condition },
    };
    char *groups[] = { "SAVE" };
    struct ain_variable global = { .name = "g_context", .group_index = 0, .type = { .data = AIN_STRUCT, .struc = CONTEXT } };
    struct ain_function functions[] = { { .name = "NULL" }, { .name = "GameContext@EraseNgCard" } };
    struct ain_function_type delegate = { .name = "DG_Event" };
    struct ain program = {
        .version = 12, .nr_globals = 1, .globals = &global, .nr_global_groups = 1, .global_group_names = groups,
        .nr_structures = 3, .structures = structures, .nr_functions = 2, .functions = functions,
        .nr_delegates = 1, .delegates = &delegate,
    };
    ain = &program;
    config.save_dir = argv[1];
    heap_init();
    heap[0].ref = 1;
    heap_set_page(0, alloc_page(GLOBAL_PAGE, 0, 1));

    int ctx = alloc_struct(CONTEXT), mgr = *value(ctx, MGR);
    heap[0].page->values[0].i = ctx;
    *value(ctx, TURN) = 7;
    set_name(ctx, "saved");
    int conditions = *value(mgr, CONDITIONS);
    heap_set_page(conditions, v12_array_new(&element, 2, false));
    *value(*value(conditions, 1), 0) = 42;

    /* registered at startup, bound to the context */
    int event = *value(mgr, ON_CHANGE);
    heap_set_page(event, delegate_new_from_method(ctx, 1));

    int n = 0;
    assert(save_globals("KEY", "group.asd", "SAVE", &n) && n == 1);
    for (int round = 0; round < 3; round++) {
        *value(ctx, TURN) = 99;
        set_name(ctx, "changed");
        heap_set_page(conditions, NULL);
        int slots = 0;
        if (round)
            slots = live_slots();
        assert(load_globals("KEY", "group.asd", "SAVE", &n) && n == 1);
        assert(global_get(0).i == ctx && *value(ctx, MGR) == mgr);
        conditions = *value(mgr, CONDITIONS);
        assert(*value(ctx, TURN) == 7);
        assert(!strcmp(heap[*value(ctx, NAME)].s->text, "saved"));
        assert(heap_get_page(conditions)->nr_vars == 2 && *value(*value(conditions, 1), 0) == 42);
        struct page *listeners = heap_get_page(*value(mgr, ON_CHANGE));
        assert(delegate_numof(listeners) == 1 && listeners->values[0].i == ctx && listeners->values[1].i == 1);
        /* two array elements came back, nothing else */
        if (round)
            assert(live_slots() == slots + 2);
    }
    /* Loading g_context must NOT trigger modifier_on_r10_party_loaded(). */
    assert(r10_party_loaded_count == 0);

    /* Loading g_party via move_into_live_struct (reusing the exact same slot) MUST trigger it. */
    global.name = "g_party";
    assert(save_globals("KEY", "party.asd", "SAVE", &n) && n == 1);
    assert(load_globals("KEY", "party.asd", "SAVE", &n) && n == 1);
    assert(global_get(0).i == ctx);
    assert(r10_party_loaded_count == 1);
    puts("OK");
    return 0;
}
"""


class GroupLoadListenerTests(unittest.TestCase):
    def test_listeners_and_objects_survive_a_load(self):
        with tempfile.TemporaryDirectory() as saves:
            out = compile_and_run(
                HARNESS,
                [ROOT / "src/savedata.c", ROOT / "src/util.c", ROOT / "src/heap.c", ROOT / "src/page.c", ROOT / "src/vm_v12.c",
                 ROOT / "subprojects/libsys4/src/savefile.c", *LIBSYS4_CORE],
                ["-DRELEASE", "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections", *LINK_STUBS, "-lz", "-lm"],
                [saves],
            )
        self.assertEqual(out.strip().splitlines()[-1], "OK")


if __name__ == "__main__":
    unittest.main()
