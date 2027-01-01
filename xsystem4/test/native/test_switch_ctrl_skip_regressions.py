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
        fn_joy = extract_c_function("xsystem4/src/input.c", "joy_is_button_down")
        code = f"""
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#define __SWITCH__ 1
#define JOYAXIS_DEADZONE 8000
static atomic_bool touch_ctrl_skip = false;
static bool switch_skip_b_prev = false;
static atomic_bool switch_skip_b_suppress = false;
static int sync_calls = 0;
static void sync_ctrl_key_state(void) {{ sync_calls++; }}

static pthread_mutex_t gp_mutex = PTHREAD_MUTEX_INITIALIZER;
struct pad_device_slot {{ float axes[6]; bool raw_btn[22]; }};
static struct pad_device_slot fake_slot = {{0}};
static struct {{ bool active; float axes[6]; }} android_pad = {{0}};
static bool joy_key_is_down(uint8_t code) {{ (void)code; return false; }}
static bool raw_left_stick_drives_joyaxis_locked(void) {{ return true; }}
static bool raw_buttons_drive_joypad_locked(void) {{ return true; }}
static struct pad_device_slot *get_active_pad_slot_locked(int c) {{ return c == 0 ? &fake_slot : NULL; }}
static int sact_joy_code_to_pad_slot(int code) {{ return code; }}
static bool raw_joy_btn_slot_locked(struct pad_device_slot *s, int slot) {{ return slot >= 0 && slot < 22 ? s->raw_btn[slot] : false; }}
static bool raw_android_pad_btn_locked(int slot) {{ (void)slot; return false; }}

{fn}
{fn_joy}

int main(void)
{{
    bool rbtn = false, ctrl = false;

    /* 1. Momentary ZR hold turns Ctrl on while held and stops immediately on release;
     * raw joypad button 21 (ZR) is never leaked to games via joy_is_button_down(). */
    fake_slot.raw_btn[21] = true;
    assert(!switch_apply_skip_controls(false, false, true, &rbtn, &ctrl));
    assert(!rbtn && ctrl && !atomic_load(&touch_ctrl_skip));
    assert(!joy_is_button_down(0, 21));
    fake_slot.raw_btn[21] = false;
    assert(!switch_apply_skip_controls(false, false, false, &rbtn, &ctrl));
    assert(!rbtn && !ctrl);

    /* 2. Normal B press when persistent skip is OFF passes right-click & joypad B through */
    fake_slot.raw_btn[6] = true;
    assert(!switch_apply_skip_controls(true, false, false, &rbtn, &ctrl));
    assert(rbtn && !ctrl && joy_is_button_down(0, 6));
    fake_slot.raw_btn[6] = false;
    assert(!switch_apply_skip_controls(false, false, false, &rbtn, &ctrl));
    assert(!rbtn && !ctrl);

    /* 3. Persistent menu Ctrl skip ON: holding/releasing ZR does not cancel the menu toggle */
    atomic_store(&touch_ctrl_skip, true);
    assert(!switch_apply_skip_controls(false, false, true, &rbtn, &ctrl));
    assert(!rbtn && ctrl && atomic_load(&touch_ctrl_skip));
    assert(!switch_apply_skip_controls(false, false, false, &rbtn, &ctrl));
    assert(!rbtn && !ctrl && atomic_load(&touch_ctrl_skip));

    /* 4. Pressing B stops persistent skip immediately and swallows both VK_RBUTTON and raw joypad B */
    fake_slot.raw_btn[6] = true;
    assert(switch_apply_skip_controls(true, false, false, &rbtn, &ctrl));
    assert(!atomic_load(&touch_ctrl_skip) && !rbtn && !ctrl && sync_calls == 1);
    assert(!joy_is_button_down(0, 6));
    /* Still holding B on subsequent frames remains suppressed */
    assert(switch_apply_skip_controls(true, false, false, &rbtn, &ctrl));
    assert(!rbtn && !ctrl && !joy_is_button_down(0, 6));
    /* Releasing B clears suppression */
    fake_slot.raw_btn[6] = false;
    assert(!switch_apply_skip_controls(false, false, false, &rbtn, &ctrl));
    assert(!rbtn && !ctrl);
    /* Next fresh B press works normally as right-click and joypad B */
    fake_slot.raw_btn[6] = true;
    assert(!switch_apply_skip_controls(true, false, false, &rbtn, &ctrl));
    assert(rbtn && !ctrl && joy_is_button_down(0, 6));
    fake_slot.raw_btn[6] = false;
    assert(!switch_apply_skip_controls(false, false, false, &rbtn, &ctrl));

    /* 5. Single-frame quick tap of B (down+up in one drain) cancels skip without getting stuck */
    atomic_store(&touch_ctrl_skip, true);
    assert(switch_apply_skip_controls(false, true, false, &rbtn, &ctrl));
    assert(!atomic_load(&touch_ctrl_skip) && !rbtn && sync_calls == 2);
    /* Immediate next B press is not suppressed */
    fake_slot.raw_btn[6] = true;
    assert(!switch_apply_skip_controls(true, false, false, &rbtn, &ctrl));
    assert(rbtn && joy_is_button_down(0, 6));

    return 0;
}}
"""
        compile_and_run(code, [], ["-lpthread"])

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
        fn_poll = extract_c_function("cmake/switch/hub/runtime_menu_system3.cpp", "switch_menu_system3_poll")
        code = f"""
#include <cassert>
#include <cstdint>

constexpr unsigned SYS3_CP_B = 5;
constexpr unsigned SYS3_CP_ZR = 11;
struct MsgSkip {{
    bool active = false;
    bool is_activated() const {{ return active; }}
    void activate(bool v) {{ active = v; }}
}};
struct AGS {{
    int updates = 0;
    void update_screen() {{ updates++; }}
}};
struct Game {{ AGS *ags; MsgSkip *skip; }};
struct SwitchMenu {{ int dummy; }};
static SwitchMenu menu{{0}};
static int fake_renderer = 1;
static void *g_renderer = &fake_renderer;
static bool g_ai3_loaded = true;
static bool g_menu_opened = false;
static bool g_menu_toggles_skip = false;
static bool g_sys3_zr_skip_active = false;
static bool g_sys3_b_prev = false;
static bool g_sys3_b_suppress = false;
static bool switch_menu_poll(const SwitchMenu *, void *ctx) {{
    if (!g_menu_opened) return false;
    if (g_menu_toggles_skip) {{
        MsgSkip *s = static_cast<Game *>(ctx)->skip;
        g_sys3_zr_skip_active = false;
        s->activate(!s->is_activated());
    }}
    return true;
}}
static bool switch_menu_lifecycle_pending() {{ return false; }}
static void ags_request_present() {{}}

{fn}
{fn_poll}

int main()
{{
    MsgSkip skip;
    AGS ags;

    /* 1. Hold ZR -> activates read-text skip temporarily; release ZR -> deactivates */
    assert(!switch_menu_system3_update_skip(&skip, 1u << SYS3_CP_ZR));
    assert(skip.is_activated());
    assert(!switch_menu_system3_update_skip(&skip, 0));
    assert(!skip.is_activated());

    /* 2. Hold ZR -> open L+R menu -> release ZR while menu open -> close menu without toggling:
     * momentary ZR skip must be deactivated rather than leaking into persistent skip. */
    assert(!switch_menu_system3_update_skip(&skip, 1u << SYS3_CP_ZR));
    assert(skip.is_activated() && g_sys3_zr_skip_active);
    g_menu_opened = true;
    g_menu_toggles_skip = false;
    assert(switch_menu_system3_poll(&ags, &skip));
    assert(!skip.is_activated() && !g_sys3_zr_skip_active);
    g_menu_opened = false;

    /* 3. Menu-toggled skip stays active across menu close and ZR press/release */
    g_menu_opened = true;
    g_menu_toggles_skip = true;
    assert(switch_menu_system3_poll(&ags, &skip));
    assert(skip.is_activated() && !g_sys3_zr_skip_active);
    g_menu_opened = false;
    g_menu_toggles_skip = false;
    assert(!switch_menu_system3_update_skip(&skip, 1u << SYS3_CP_ZR));
    assert(skip.is_activated());
    assert(!switch_menu_system3_update_skip(&skip, 0));
    assert(skip.is_activated());

    /* 4. Pressing B stops persistent skip and suppresses B until released */
    assert(switch_menu_system3_update_skip(&skip, 1u << SYS3_CP_B));
    assert(!skip.is_activated());
    assert(switch_menu_system3_update_skip(&skip, 1u << SYS3_CP_B));
    assert(!switch_menu_system3_update_skip(&skip, 0));

    /* 5. Fresh B press with skip OFF is not suppressed */
    assert(!switch_menu_system3_update_skip(&skip, 1u << SYS3_CP_B));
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
        self.assertIn("switch_controls_peek_buttons(switch_joy_buttons)", s35_ev)
        self.assertIn("switch_handle_skip_buttons(mapped)", s35_ev)
        self.assertIn("code == KEY_CTRL && switch_zr_ctrl_down", s35_ev)
        s35_in = (REPO / "xsystem35/src/input.c").read_text(encoding="utf-8")
        self.assertIn("event_switch_hold_ctrl_skip()", s35_in)
        s35_ms = (REPO / "xsystem35/src/msgskip.c").read_text(encoding="utf-8")
        self.assertIn("event_switch_hold_ctrl_skip()", s35_ms)

        s3_cmake = (REPO / "cmake/system3/CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("switch_controls_peek_buttons(sw_phys)", s3_cmake)
        self.assertIn("reconcile_touch_fingers();\\n\\t{\\n\\t\\tuint32_t sw_phys", s3_cmake)
        self.assertIn("switch_menu_system3_update_skip(msgskip, sw_mapped)", s3_cmake)
        self.assertIn("if (switch_sys3_suppress_b)", s3_cmake)


if __name__ == "__main__":
    unittest.main()
