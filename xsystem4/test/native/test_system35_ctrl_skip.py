"""The launcher's "Ctrl skip" switch of the Linux and Windows desktop clients (System 3.5).

It has to act like a held Ctrl key, as in the engine's own runtime menu. It used to turn on "skip read
messages" instead, which stops at the first unread message.
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def c_function(path, name):
    source = (ROOT / path).read_text(encoding="utf-8")
    return re.search(rf"^(?:EMSCRIPTEN_KEEPALIVE\n)?[a-z]+ {name}\(.*?^}}", source, re.M | re.S).group(0)


class CtrlSkipTest(unittest.TestCase):
    def test_switch_reaches_the_input_loop(self):
        menu = "cmake/switch/hub/runtime_menu_system35.c"
        declaration = re.search(r"^static \w+ ctrl_skip;", (ROOT / menu).read_text(encoding="utf-8"), re.M).group(0)
        code = "\n".join([
            "#include <assert.h>", "#include <stdatomic.h>", "#include <stdbool.h>", "#define EMSCRIPTEN_KEEPALIVE",
            "static bool read_messages;",
            "static void msgskip_activate(bool on) { read_messages = on; }",
            "static bool msgskip_isActivated(void) { return read_messages; }",
            declaration,
            c_function(menu, "switch_menu35_ctrl_skip"),
            c_function(menu, "switch_menu35_set_ctrl_skip"),
            c_function("xsystem35/src/xsystem35.c", "xsystem35_set_ctrl_skip"),
            c_function("xsystem35/src/xsystem35.c", "xsystem35_get_ctrl_skip"),
            "static bool key_down(void) { return switch_menu35_ctrl_skip(); } /* event_rawkey_down(KEY_CTRL) */",
            "int main(void) {",
            "  (void)msgskip_activate; (void)msgskip_isActivated;",
            "  assert(!key_down() && !xsystem35_get_ctrl_skip());",
            "  xsystem35_set_ctrl_skip(true);",
            "  assert(key_down() && xsystem35_get_ctrl_skip() && !read_messages);",
            "  xsystem35_set_ctrl_skip(false);",
            "  assert(!key_down() && !xsystem35_get_ctrl_skip());",
            "  return 0;", "}"])
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp, "skip.c")
            source.write_text(code)
            subprocess.run(["cc", "-Wall", "-Werror", "-DALICEHUB_RUNTIME_MENU", str(source), "-o", f"{tmp}/skip"],
                           check=True)
            subprocess.run([f"{tmp}/skip"], check=True)

    def test_input_loop_reads_the_menu_switch(self):
        body = c_function("xsystem35/src/event.c", "event_rawkey_down")
        self.assertIn("code == KEY_CTRL && switch_menu35_ctrl_skip()", body)


if __name__ == "__main__":
    unittest.main()
