#!/usr/bin/env python3
"""Settings of games whose translation renamed the save group in the script only."""
from pathlib import Path
import sys
import unittest

NATIVE = Path(__file__).resolve().parent
if str(NATIVE) not in sys.path:
    sys.path.insert(0, str(NATIVE))

from test_evenicle2_regressions import compile_and_run
from test_vm_reign_regressions import extract_function


class TranslatedSaveGroupTests(unittest.TestCase):
    def test_translated_name_finds_the_original_group(self):
        """Rance 02 and Waidonyo (Chinese) saved an empty file and forgot all settings."""
        settings_ja = 'const char *ja = "%s";' % "".join(f"\\x{b:02x}" for b in "システム共通データ".encode("cp932"))
        settings_zh = 'const char *zh = "%s";' % "".join(f"\\x{b:02x}" for b in "系统共通数据".encode("gbk"))
        other_zh = 'const char *other = "%s";' % "".join(f"\\x{b:02x}" for b in "共用数据".encode("gbk"))
        compile_and_run(r"""
#include <assert.h>
#include <stdbool.h>
#include <string.h>
struct ain { int nr_global_groups; const char **global_group_names; };
static struct ain the_ain, *ain = &the_ain;
static bool save_symbols_equal(const char *a, const char *b) { return !strcmp(a, b); }
""" + extract_function("src/savedata.c", "static int get_group_index") + r"""
int main(void)
{
    """ + settings_ja + settings_zh + other_zh + r"""
    const char *groups[] = { "SAVE_SYSTEM_DATA", ja };
    the_ain = (struct ain){ 2, groups };
    assert(get_group_index(ja) == 1 && get_group_index(zh) == 1);
    assert(get_group_index(other) == -1);
    /* A game that was translated completely, and one without the group. */
    groups[1] = zh;
    assert(get_group_index(zh) == 1);
    the_ain.nr_global_groups = 1;
    assert(get_group_index(zh) == -1);
    return 0;
}
""", [])


if __name__ == "__main__":
    unittest.main()
