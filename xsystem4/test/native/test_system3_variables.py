"""The variable table of System 1-3 holds every variable that a script can name.

The Chinese versions of Rance 4.1 and 4.2 store a setting in VAR999. The table had 768 entries, so the
setting overwrote the string variables behind it, and the battle read a random number.
"""
import re
import unittest
from pathlib import Path

CMAKE = Path(__file__).resolve().parents[3] / "cmake/system3/CMakeLists.txt"


class System3VariablesTest(unittest.TestCase):
    def test_table_covers_the_operand_encoding(self):
        source = CMAKE.read_text(encoding="utf-8")
        start = source.index("set(_nact_h_src")
        patches = source[start:source.index("@ONLY)", start)]
        size = re.search(r"\[=\[#define MAX_VAR 768\]=\]\s*\[=\[#define MAX_VAR (\w+)\]=\]", patches)
        self.assertIsNotNone(size, "MAX_VAR is not patched")
        largest = (0xff & 0x3f) << 8 | 0xff  # first byte 0xc0..0xff, second byte
        self.assertGreater(int(size.group(1), 0), largest)


if __name__ == "__main__":
    unittest.main()
