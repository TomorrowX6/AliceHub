"""The variable table of System 1-3 holds every variable that a script can name.

The Chinese versions of Rance 4.1 and 4.2 store a setting in VAR999 (manual battle)
and Rance 4.2 also uses VAR997. Beyond ensuring MAX_VAR covers the full 14-bit operand
range in memory, AliceHub persists non-zero var[512..MAX_VAR-1] in a sparse per-slot
`.xvars` sidecar bound to the 9510-byte ASLEEP_*.DAT FNV-1a hash so PC save format
compatibility stays 100% intact.
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
CMAKE = REPO_ROOT / "cmake/system3/CMakeLists.txt"


def _extract_xvars_helpers(cmake_src: str) -> str:
    m = re.search(
        r"namespace \{\n(uint64_t nact_save_fnv1a\(.*?\n)\} // namespace",
        cmake_src,
        re.DOTALL,
    )
    if not m:
        raise AssertionError("Could not locate nact_save_extended_vars helpers in cmake/system3/CMakeLists.txt")
    return m.group(1)


class System3VariablesTest(unittest.TestCase):
    def test_table_covers_the_operand_encoding(self):
        source = CMAKE.read_text(encoding="utf-8")
        start = source.index("set(_nact_h_src")
        patches = source[start:source.index("@ONLY)", start)]
        size = re.search(r"\[=\[#define MAX_VAR 768\]=\]\s*\[=\[#define MAX_VAR (\w+)\]=\]", patches)
        self.assertIsNotNone(size, "MAX_VAR is not patched")
        largest = (0xff & 0x3f) << 8 | 0xff  # first byte 0xc0..0xff, second byte
        self.assertGreater(int(size.group(1), 0), largest)

    def test_extended_vars_sidecar_roundtrip_and_hash_validation(self):
        cmake_src = CMAKE.read_text(encoding="utf-8")
        helpers = _extract_xvars_helpers(cmake_src)
        harness = f"""
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <memory>
#include <string>
#include <utility>
#include <vector>

typedef uint16_t uint16;
#define FILEIO_READ_BINARY 1
#define FILEIO_WRITE_BINARY 2
#define FILEIO_SAVEDATA 4

class FILEIO {{
    FILE* fp;
public:
    static std::string savedir;
    static bool fail_close;
    FILEIO(FILE* f) : fp(f) {{}}
    ~FILEIO() {{ if (fp) fclose(fp); }}
    bool close() {{
        if (!fp) return !fail_close;
        FILE* f = fp;
        fp = nullptr;
        bool ok = (fclose(f) == 0);
        return ok && !fail_close;
    }}
    bool read(void* buf, size_t sz) {{ return fread(buf, sz, 1, fp) == 1; }}
    bool write(const void* buf, size_t sz) {{ return fwrite(buf, sz, 1, fp) == 1; }}
    int getc() {{ return fgetc(fp); }}
    static std::string slot_name(int idx) {{
        std::string n = "ASLEEP_A.DAT";
        n[7] += idx - 1;
        return n;
    }}
    static std::unique_ptr<FILEIO> open_save_sidecar(int idx, const char* suffix, int mode) {{
        std::string p = savedir + "/" + slot_name(idx) + (suffix ? suffix : "");
        FILE* f = fopen(p.c_str(), (mode & FILEIO_WRITE_BINARY) ? "wb" : "rb");
        return f ? std::unique_ptr<FILEIO>(new FILEIO(f)) : nullptr;
    }}
    static bool remove_save_sidecar(int idx, const char* suffix) {{
        std::string p = savedir + "/" + slot_name(idx) + (suffix ? suffix : "");
        return remove(p.c_str()) == 0 || errno == ENOENT;
    }}
}};
std::string FILEIO::savedir;
bool FILEIO::fail_close = false;

{helpers}

int main(int argc, char** argv) {{
    assert(argc == 2);
    FILEIO::savedir = argv[1];
    constexpr int MAX_VAR = 0x4000;
    uint16 var[MAX_VAR] = {{}};
    std::vector<uint8_t> save_a(9510, 0x11);
    std::vector<uint8_t> save_b(9510, 0x22);
    uint64_t hash_a = nact_save_fnv1a(save_a.data(), save_a.size());
    uint64_t hash_b = nact_save_fnv1a(save_b.data(), save_b.size());

    // 1. Save VAR999=1 and VAR997=42 on slot 1, wipe memory, reload -> restored!
    var[999] = 1;
    var[997] = 42;
    assert(nact_save_extended_vars(1, hash_a, var, MAX_VAR));
    memset(var, 0, sizeof(var));
    nact_load_extended_vars(1, hash_a, var, MAX_VAR);
    assert(var[999] == 1 && var[997] == 42);

    // 2. Loading slot 2 (no sidecar) must clear stale in-memory var[512..]
    nact_load_extended_vars(2, hash_b, var, MAX_VAR);
    assert(var[999] == 0 && var[997] == 0);

    // 3. External modification of ASLEEP_A.DAT changes hash -> stale sidecar ignored!
    save_a[128] ^= 0x55;
    uint64_t hash_a_mod = nact_save_fnv1a(save_a.data(), save_a.size());
    var[999] = 7;
    nact_load_extended_vars(1, hash_a_mod, var, MAX_VAR);
    assert(var[999] == 0 && var[997] == 0);

    // 4. Sidecar commit failure propagates false!
    var[999] = 1;
    FILEIO::fail_close = true;
    assert(!nact_save_extended_vars(1, hash_a_mod, var, MAX_VAR));
    FILEIO::fail_close = false;

    // 5. Re-saving slot 1 with all extended vars zero removes .xvars sidecar and succeeds!
    memset(var, 0, sizeof(var));
    assert(nact_save_extended_vars(1, hash_a_mod, var, MAX_VAR));
    struct stat st;
    std::string sidecar_path = FILEIO::savedir + "/ASLEEP_A.DAT.xvars";
    assert(stat(sidecar_path.c_str(), &st) != 0);
    // Removing an already-absent sidecar also succeeds (ENOENT).
    assert(nact_save_extended_vars(1, hash_a_mod, var, MAX_VAR));

    puts("SYSTEM3_XVARS_OK");
    return 0;
}}
"""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "xvars_test.cpp"
            exe = tmp / "xvars_test"
            save_dir = tmp / "saves"
            save_dir.mkdir()
            src.write_text(harness, encoding="utf-8")
            subprocess.run(
                ["g++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", str(src), "-o", str(exe)],
                check=True,
            )
            res = subprocess.run([str(exe), str(save_dir)], capture_output=True, text=True, check=True)
            self.assertIn("SYSTEM3_XVARS_OK", res.stdout)

    def test_cross_platform_pc_export_excludes_xvars_sidecar(self):
        self.assertIn(".xvars", (REPO_ROOT / "windows/AliceHub.Core/SaveManagementService.cs").read_text(encoding="utf-8"))
        self.assertIn(".xvars", (REPO_ROOT / "project/app/src/main/java/io/github/kichikuou/xsystem4/SaveManagerActivity.kt").read_text(encoding="utf-8"))
        self.assertIn('"xvars"', (REPO_ROOT / "ios/App/SaveManager.swift").read_text(encoding="utf-8"))
        self.assertIn('"xvars"', (REPO_ROOT / "macos/Shared/SaveManager.swift").read_text(encoding="utf-8"))
        self.assertIn(".xvars", (REPO_ROOT / "cmake/switch/hub/save_store.c").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
