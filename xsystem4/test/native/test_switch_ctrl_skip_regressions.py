#!/usr/bin/env python3
"""Switch Ctrl skip ergonomics: momentary ZR hold + B-to-stop persistent skip across all 3 engines."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from test_evenicle2_regressions import compile_and_run, ROOT

REPO = ROOT.parent


def extract_c_function(rel_path: str, name: str) -> str:
    text = (REPO / rel_path).read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.search(rf"^(?:static\s+)?(?:bool|void|int)\s+{re.escape(name)}\(.*?^\}}", text, re.M | re.S)
    if not m:
        raise AssertionError(f"Function {name} not found in {rel_path}")
    return m.group(0)


class SwitchCtrlSkipRegressionsTest(unittest.TestCase):
    def test_system4_switch_hold_zr_and_b_stops_persistent_skip(self):
        fn = extract_c_function("xsystem4/src/input.c", "switch_apply_skip_controls")
        code = f"""
#include <assert.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

static atomic_bool touch_ctrl_skip = false;
static bool switch_skip_b_prev = false;
static bool switch_skip_b_suppress = false;
static int sync_calls = 0;
static void sync_ctrl_key_state(void) {{ sync_calls++; }}

{fn}

int main(void)
{{
    bool rbtn = false, ctrl = false;

    /* 1. Momentary ZR hold turns Ctrl on while held and stops immediately on release */
    assert(!switch_apply_skip_controls(false, false, true, &rbtn, &ctrl));
    assert(!rbtn && ctrl && !atomic_load(&touch_ctrl_skip));
    assert(!switch_apply_skip_controls(false, false, false, &rbtn, &ctrl));
    assert(!rbtn && !ctrl);

    /* 2. Normal B press when persistent skip is OFF passes right-click straight through */
    assert(!switch_apply_skip_controls(true, false, false, &rbtn, &ctrl));
    assert(rbtn && !ctrl);
    assert(!switch_apply_skip_controls(false, false, false, &rbtn, &ctrl));
    assert(!rbtn && !ctrl);

    /* 3. Persistent menu Ctrl skip ON: holding/releasing ZR does not cancel the menu toggle */
    atomic_store(&touch_ctrl_skip, true);
    assert(!switch_apply_skip_controls(false, false, true, &rbtn, &ctrl));
    assert(!rbtn && ctrl && atomic_load(&touch_ctrl_skip));
    assert(!switch_apply_skip_controls(false, false, false, &rbtn, &ctrl));
    assert(!rbtn && !ctrl && atomic_load(&touch_ctrl_skip));

    /* 4. Pressing B stops persistent skip immediately and swallows B until released */
    assert(switch_apply_skip_controls(true, false, false, &rbtn, &ctrl));
    assert(!atomic_load(&touch_ctrl_skip) && !rbtn && !ctrl && sync_calls == 1);
    /* Still holding B on subsequent frames remains suppressed */
    assert(switch_apply_skip_controls(true, false, false, &rbtn, &ctrl));
    assert(!rbtn && !ctrl);
    /* Releasing B clears suppression */
    assert(!switch_apply_skip_controls(false, false, false, &rbtn, &ctrl));
    assert(!rbtn && !ctrl);
    /* Next fresh B press works normally as right-click */
    assert(!switch_apply_skip_controls(true, false, false, &rbtn, &ctrl));
    assert(rbtn && !ctrl);
    assert(!switch_apply_skip_controls(false, false, false, &rbtn, &ctrl));

    /* 5. Single-frame quick tap of B (down+up in one drain) cancels skip without getting stuck */
    atomic_store(&touch_ctrl_skip, true);
    assert(switch_apply_skip_controls(false, true, false, &rbtn, &ctrl));
    assert(!atomic_load(&touch_ctrl_skip) && !rbtn && sync_calls == 2);
    /* Immediate next B press is not suppressed */
    assert(!switch_apply_skip_controls(true, false, false, &rbtn, &ctrl));
    assert(rbtn);

    return 0;
}}
"""
        compile_and_run(code, [], [])

    def test_system35_switch_hold_zr_and_b_stops_persistent_skip(self):
        fn_hold = extract_c_function("xsystem35/src/event.c", "event_switch_hold_ctrl_skip")
        fn_handle = extract_c_function("xsystem35/src/event.c", "switch_handle_skip_buttons")
        code = f"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>

enum {{ CP_B = 5, CP_ZR = 11 }};
static bool menu_ctrl_skip = false;
static bool switch_menu35_ctrl_skip(void) {{ return menu_ctrl_skip; }}
static void switch_menu35_release_skip(void) {{ menu_ctrl_skip = false; }}

static bool switch_zr_ctrl_down = false;
static bool switch_skip_b_prev = false;
static bool switch_skip_b_suppress = false;

{fn_hold}
{fn_handle}

int main(void)
{{
    /* Hold ZR -> momentary skip on, release ZR -> off */
    assert(!switch_handle_skip_buttons(1u << CP_ZR));
    assert(event_switch_hold_ctrl_skip());
    assert(!switch_handle_skip_buttons(0));
    assert(!event_switch_hold_ctrl_skip());

    /* Persistent menu skip ON -> B stops it and suppresses B until released */
    menu_ctrl_skip = true;
    assert(switch_handle_skip_buttons(1u << CP_B));
    assert(!menu_ctrl_skip);
    assert(switch_handle_skip_buttons(1u << CP_B));
    assert(!switch_handle_skip_buttons(0));

    /* Normal B press when menu skip is OFF is not suppressed */
    assert(!switch_handle_skip_buttons(1u << CP_B));
    assert(!switch_handle_skip_buttons(0));
    return 0;
}}
"""
        compile_and_run(code, [], [])

    def test_system3_switch_hold_zr_and_b_stops_persistent_skip(self):
        fn = extract_c_function("cmake/switch/hub/runtime_menu_system3.cpp", "switch_menu_system3_update_skip")
        code = f"""
#include <cassert>
#include <cstdint>

enum {{ CP_B = 5, CP_ZR = 11 }};
struct MsgSkip {{
    bool active = false;
    bool is_activated() const {{ return active; }}
    void activate(bool v) {{ active = v; }}
}};

static bool g_sys3_zr_skip_active = false;
static bool g_sys3_b_prev = false;
static bool g_sys3_b_suppress = false;

{fn}

int main()
{{
    MsgSkip skip;

    /* 1. Hold ZR -> activates read-text skip temporarily; release ZR -> deactivates */
    assert(!switch_menu_system3_update_skip(&skip, 1u << CP_ZR));
    assert(skip.is_activated());
    assert(!switch_menu_system3_update_skip(&skip, 0));
    assert(!skip.is_activated());

    /* 2. Menu-toggled skip stays active across ZR press/release */
    skip.activate(true);
    assert(!switch_menu_system3_update_skip(&skip, 1u << CP_ZR));
    assert(skip.is_activated());
    assert(!switch_menu_system3_update_skip(&skip, 0));
    assert(skip.is_activated());

    /* 3. Pressing B stops persistent skip and suppresses B until released */
    assert(switch_menu_system3_update_skip(&skip, 1u << CP_B));
    assert(!skip.is_activated());
    assert(switch_menu_system3_update_skip(&skip, 1u << CP_B));
    assert(!switch_menu_system3_update_skip(&skip, 0));

    /* 4. Fresh B press with skip OFF is not suppressed */
    assert(!switch_menu_system3_update_skip(&skip, 1u << CP_B));
    assert(!switch_menu_system3_update_skip(&skip, 0));
    return 0;
}}
"""
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp, "sys3_skip.cpp")
            exe = Path(tmp, "sys3_skip")
            src.write_text(code, encoding="utf-8")
            subprocess.run(
                ["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", str(src), "-o", str(exe)],
                check=True,
            )
            subprocess.run([str(exe)], check=True)

    def test_wiring_across_all_three_switch_engines(self):
        s4_input = (REPO / "xsystem4/src/input.c").read_text(encoding="utf-8")
        self.assertIn("switch_apply_skip_controls(", s4_input)
        self.assertIn("pad_slots[i].trigger_latched[0] = false;", s4_input)

        s35_ev = (REPO / "xsystem35/src/event.c").read_text(encoding="utf-8")
        self.assertIn("switch_handle_skip_buttons(mapped)", s35_ev)
        self.assertIn("code == KEY_CTRL && switch_zr_ctrl_down", s35_ev)
        s35_in = (REPO / "xsystem35/src/input.c").read_text(encoding="utf-8")
        self.assertIn("event_switch_hold_ctrl_skip()", s35_in)
        s35_ms = (REPO / "xsystem35/src/msgskip.c").read_text(encoding="utf-8")
        self.assertIn("event_switch_hold_ctrl_skip()", s35_ms)

        s3_cmake = (REPO / "cmake/system3/CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("switch_menu_system3_update_skip(msgskip, sw_mapped)", s3_cmake)
        self.assertIn("if (switch_sys3_suppress_b)", s3_cmake)


if __name__ == "__main__":
    unittest.main()
