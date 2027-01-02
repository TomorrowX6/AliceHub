#!/usr/bin/env python3
"""A CG motion with an empty name removes the picture, as PE_SetPartsCG does.

The effect helper of the scripts (Oyako Rankan, Rance 09, Shaman's Sanctuary) plays the
frames and then adds such a motion at their end. It hit an assertion in parts_cg_set.
"""
from pathlib import Path
import sys
import unittest

NATIVE = Path(__file__).resolve().parent
if str(NATIVE) not in sys.path:
    sys.path.insert(0, str(NATIVE))

from test_evenicle2_regressions import LIBSYS4_CORE, ROOT, compile_and_run

HARNESS = r"""
#undef NDEBUG
#include <assert.h>
#include <stdio.h>
#include "src/parts/motion.c"

struct ain *ain;
bool parts_began_click = false;
bool parts_v2 = false;
bool parts_multi_controller = false;
bool parts_frame_did_heavy_load = false;
static struct parts_context context;
struct parts_context *parts_current = &context;
parts_motion_save_snapshot_t parts_motion_save_snapshot_fn;
parts_motion_add_global_t parts_motion_add_global_fn;
static struct parts part = { .motion = TAILQ_HEAD_INITIALIZER(part.motion) };
static char shown[64];
static int resets, dirty;

struct parts *parts_get(int no) { assert(no == 5); return &part; }
void parts_dirty(struct parts *p) { assert(p == &part); dirty++; }
struct parts_cg *parts_get_cg(struct parts *p, int state) { return &p->states[state].cg; }
void parts_state_reset(struct parts_state *state, enum parts_type type)
{
    assert(state == &part.states[0] && type == PARTS_CG);
    shown[0] = '\0';
    resets++;
}
bool parts_cg_set(struct parts *p, struct parts_cg *cg, struct string *name)
{
    assert(p == &part && name->text[0]);
    snprintf(shown, sizeof(shown), "%s", name->text);
    return true;
}

static void at(int t) { motion_t = t; parts_update_all_motion(); }

int main(void)
{
    TAILQ_INIT(&context.list);
    TAILQ_INSERT_TAIL(&context.list, &part, parts_list_entry);
    struct string *frames = cstr_to_string("effect/%04d"), *none = cstr_to_string("");
    assert(PE_AddMotionCG_curve(5, frames, 1, 30, 0, 1000, none));
    assert(PE_AddMotionCG_curve(5, none, 0, 1, 1000, 1000, none));

    at(0);
    assert(!strcmp(shown, "effect/0001") && !resets);
    at(500);
    assert(!strncmp(shown, "effect/00", 9) && strcmp(shown, "effect/0001") && !resets);
    at(1000);
    assert(!shown[0] && resets == 1 && dirty);
    free_string(frames);
    free_string(none);
    parts_fini_all_motion();
    puts("OK");
    return 0;
}
"""


class PartsMotionCgTests(unittest.TestCase):
    def test_empty_name_removes_the_picture(self):
        out = compile_and_run(HARNESS, [*LIBSYS4_CORE, ROOT / "src/format.c"], ["-lz", "-lm", f"-I{ROOT}"])
        self.assertEqual(out.strip(), "OK")


if __name__ == "__main__":
    unittest.main()
