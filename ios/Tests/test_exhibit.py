#!/usr/bin/env python3
"""exhibit/ (C): the parts that can be checked without a game. The rest is in exhibit/tests/check.c."""
from pathlib import Path
import subprocess, tempfile, unittest

ROOT = Path(__file__).resolve().parents[2] / "exhibit"

CHECK = r"""
#include "exh_data.h"
#include "exh_image.h"
#include "exh_vm.h"
#include <assert.h>
#include <string.h>

int main(void) {
    /* music: only the first words are locked, short files and key 0 are left alone */
    static const uint8_t turn[8] = {2, 15, 7, 11, 1, 15, 23, 3};
    uint8_t plain[80], locked[80];
    const uint32_t key = 0x89abcdef;
    for (int i = 0; i < 80; i++) plain[i] = locked[i] = (uint8_t)(i * 37 + 5);
    for (int i = 0; i < 16; i++) {
        uint32_t v = 0;
        for (int k = 3; k >= 0; k--) v = v << 8 | plain[i * 4 + k];
        v ^= key;
        v = v >> turn[i & 7] | v << (32 - turn[i & 7]);
        for (int k = 0; k < 4; k++) locked[i * 4 + k] = (uint8_t)(v >> 8 * k);
    }
    assert(memcmp(plain, locked, 64));
    exh_music_unlock(locked, 80, key, 16);
    assert(!memcmp(plain, locked, 80));
    exh_music_unlock(locked, 3, key, 16);
    exh_music_unlock(locked, 80, 0, 16);
    assert(!memcmp(plain, locked, 80));

    /* pictures */
    uint8_t pixel[8] = {200, 100, 0, 128, 9, 8, 7, 255};
    exh_premultiply(pixel, 2);
    assert(pixel[0] == 100 && pixel[1] == 50 && pixel[3] == 128 && pixel[4] == 9);
    exh_gyu_info info;
    assert(exh_gyu_info_read(plain, sizeof plain, &info));
    assert(!exh_dlt_open(plain, sizeof plain));

    /* the interpreter asks for the file it needs and refuses a broken one */
    uint8_t scenario_key[1024] = {0};
    exh_vm *vm = exh_vm_new(scenario_key, 1);
    exh_vm_start(vm, "start");
    assert(exh_vm_step(vm) == EXH_NEED_FILE && !strcmp(exh_vm_wanted(vm), "start"));
    assert(exh_vm_step(vm) == EXH_NEED_FILE && !exh_vm_peek(vm, 0));
    assert(exh_vm_feed(vm, plain, sizeof plain));
    exh_vm_set_reg(vm, 1300, 12);
    assert(exh_vm_reg(vm, 1300) == 12);

    /* a save brings back the place and the registers; a damaged one is refused and changes nothing */
    exh_vm_set_reg(vm, 7, -5);
    uint8_t save[4096], again[4096];
    size_t size = exh_vm_save(vm, 0, 0);
    assert(size && size < sizeof save && exh_vm_save(vm, save, sizeof save) == size);
    exh_vm *other = exh_vm_new(scenario_key, 2);
    exh_vm_start(other, "elsewhere");
    exh_vm_set_reg(other, 9, 3);
    exh_vm_set_shared(vm, 15, 1);
    exh_vm_set_shared(other, 14, 2);
    for (size_t n = 0; n < size; n++) assert(exh_vm_load(other, save, n));
    save[0] ^= 1; assert(exh_vm_load(other, save, size)); save[0] ^= 1;
    assert(exh_vm_reg(other, 9) == 3 && !strcmp(exh_vm_scenario(other), "elsewhere"));
    assert(!exh_vm_load(other, save, size));
    assert(exh_vm_reg(other, 9) == 0 && exh_vm_reg(other, 7) == -5 && exh_vm_reg(other, 1300) == 12);
    assert(exh_vm_step(other) == EXH_NEED_FILE && !strcmp(exh_vm_wanted(other), "start"));
    /* L registers belong to the whole game, not to a save, and are not the R registers of the same number */
    assert(exh_vm_shared(other, 14) == 2 && exh_vm_shared(other, 15) == 0 && exh_vm_reg(other, 14) == 0);
    assert(exh_vm_condition(other, "L14\x81\x81" "2") && !exh_vm_condition(other, "R14\x81\x81" "2"));
    exh_vm_set_shared(other, EXH_SHARED, 1);
    assert(!exh_vm_shared(other, EXH_SHARED) && !exh_vm_shared(other, -1));
    assert(exh_vm_save(other, again, sizeof again) == size && !memcmp(save, again, size));
    memset(save + size - 8, 0xff, 4);   /* a register that does not exist */
    assert(exh_vm_load(other, save, size));
    exh_vm_free(other);
    exh_vm_free(vm);

    /* a wipe: nothing at the start, everything at the end, the dark side first in between */
    const uint8_t gray[3] = {0, 128, 255};
    uint8_t wipe[12];
    exh_wipe(gray, 3, 0, 48, wipe);
    assert(!wipe[3] && !wipe[7] && !wipe[11]);
    exh_wipe(gray, 3, 128, 48, wipe);
    assert(wipe[3] == 255 && wipe[7] > 0 && wipe[7] < 255 && !wipe[11]);
    exh_wipe(gray, 3, 256, 48, wipe);
    assert(wipe[3] == 255 && wipe[7] == 255 && wipe[11] == 255);
    return 0;
}
"""


class ExhibitTests(unittest.TestCase):
    def test_core(self):
        with tempfile.TemporaryDirectory() as directory:
            source, binary = Path(directory) / "check.c", Path(directory) / "check"
            source.write_text(CHECK)
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", "-I", str(ROOT), str(source),
                            *(str(ROOT / name) for name in ("exh_data.c", "exh_image.c", "exh_vm.c")), "-o", str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
