"""A choice of a System 3.5 menu keeps its whole text in UTF-8.

The limit of 100 bytes holds 50 Shift-JIS characters but only 33 in the Unicode translations: the save list of
Kichikuou Rance ended in the middle of a character.
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[3] / "xsystem35/src/selection.c"


class SelectionTextTest(unittest.TestCase):
    def test_save_list_line_is_kept(self):
        source = SOURCE.read_text(encoding="utf-8")
        parts = [re.search(pattern, source, re.M | re.S).group(0) for pattern in (
            r"^#define ELEMENT_MAX .*?$", r"^#define ELEMENT_LENGTH .*?$", r"^static char elm\[.*?;$",
            r"^static int elmv\[.*?;$", r"^static int regnum;$",
            r"^void sel_addElement\(.*?^}", r"^void sel_addRetValue\(.*?^}", r"^char \*sel_gettext\(.*?^}")]
        line = ["　自动存档", "　" * 17 + "【ＬＰ：", "　　　３", "年", "　３", "月", "　２", "周】", "【", "１９９７", "年",
                "　１", "月", "　１", "日　", "１２", "：", "　０", "】", "　　　　　　　　【周　初】"]
        calls = "".join(f'sel_addElement("{part}");' for part in line)
        code = "\n".join(["#include <assert.h>", "#include <string.h>", *parts,
                          f'int main(void) {{ sel_addRetValue(7); {calls} regnum++;',
                          f'assert(!strcmp(sel_gettext(1), "{"".join(line)}")); return 0; }}'])
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "sel.c").write_text(code, encoding="utf-8")
            subprocess.run(["cc", "-Wall", f"{tmp}/sel.c", "-o", f"{tmp}/sel"], check=True)
            subprocess.run([f"{tmp}/sel"], check=True)


if __name__ == "__main__":
    unittest.main()
