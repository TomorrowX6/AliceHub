"""The System 3 modifier against the variables of Rance 4.1 and 4.2 (names from the scenario pages)."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SYSTEM3 = ROOT / "cmake/system3"

NACT_H = """
#pragma once
#include <cstdint>
class AGS;
constexpr int MAX_VAR = 0x4000;
constexpr int NACT_RESTART = -2;
struct GameId {
    enum Id { UNKNOWN, RANCE41, RANCE42, GAKUEN_KING };
    Id game = UNKNOWN;
    bool is(Id id) const { return game == id; }
};
class NACT {
public:
    GameId game_id;
    AGS *ags = nullptr;
    uint16_t var[MAX_VAR] = {};
    int page = 0;
    uint16_t get_var(int index) const { return var[index]; }
    void set_var(int index, uint16_t value) { var[index] = value; }
    int get_scenario_page() const { return page; }
    void quit(int) {}
};
"""

HARNESS = """
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "nact.h"
#include "ags.h"
#include "system3_modifier.h"
// game page lock|- action|- var=value... then prints the variables given as "?var"
int main(int, char **argv) {
    static NACT nact;
    bool r41 = !strcmp(argv[1], "rance41");
    nact.game_id.game = r41 ? GameId::RANCE41 : GameId::RANCE42;
    nact.page = atoi(argv[2]);
    for (char **a = argv + 5; *a; a++)
        if (**a != '?') nact.var[atoi(*a)] = atoi(strchr(*a, '=') + 1);
    system3_modifier_reset(&nact);
    if (*argv[3] != '-') system3_modifier_set_game_locks(argv[1], atoi(argv[3]));
    if (*argv[4] != '-') system3_modifier_apply_action(argv[4]);
    system3_modifier_tick(&nact);
    for (char **a = argv + 5; *a; a++)
        if (**a == '?') printf("%d ", nact.var[atoi(*a + 1)]);
}
"""

# game: (page of the battle, Rance: active, life, max life, HP, max HP, spirit; first enemy: active, life, HP)
GAMES = {"rance41": (6, (316, 317, 318, 320, 321, 125), (172, 173, 175)),
         "rance42": (7, (244, 245, 246, 248, 249, 328), (100, 101, 103))}


class Rance4xModifierTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        path = Path(tmp.name)
        (path / "nact.h").write_text(NACT_H)
        (path / "ags.h").write_text("#pragma once\nclass AGS { public: bool save_screenshot(const char *) { return true; } };\n")
        (path / "main.cpp").write_text(HARNESS)
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "sdl2"], text=True).split()
        cls.binary = path / "modifier"
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-Wall", f"-I{path}", f"-I{SYSTEM3}",
                        str(path / "main.cpp"), str(SYSTEM3 / "system3_modifier.cpp"), *flags, "-pthread",
                        "-o", str(cls.binary)], check=True)

    def run_game(self, game, page, values, wanted, lock=None, action=None):
        out = subprocess.check_output(
            [str(self.binary), game, str(page), str(lock or "-"), action or "-",
             *(f"{k}={v}" for k, v in values.items()), *(f"?{v}" for v in wanted)], text=True)
        return [int(v) for v in out.split()]

    def test_boost_keeps_the_life_within_what_the_battle_screen_draws(self):
        for game, (page, (active, life, max_life, hp, max_hp, spirit), _) in GAMES.items():
            for before in (10, 99):  # 99: a save made with the old boost
                with self.subTest(game, before=before):
                    values = {active: 1, life: before, max_life: before, hp: 50, max_hp: 100}
                    wanted = (life, max_life, hp, max_hp, spirit)
                    boosted = self.run_game(game, 0, values, wanted, action=f"r{game[5:]}_stats_boost")
                    self.assertEqual(boosted, [13, 13, 999, 999, 99])

    def test_locks_in_battle(self):
        for game, (page, (active, life, max_life, hp, max_hp, spirit), enemy) in GAMES.items():
            with self.subTest(game):
                values = {active: 1, life: 3, max_life: 10, hp: 5, max_hp: 100, enemy[0]: 1, enemy[1]: 6, enemy[2]: 55}
                wanted = (life, max_life, hp, max_hp, *enemy)
                self.assertEqual(self.run_game(game, page, values, wanted, lock=3), [10, 10, 100, 100, 1, 1, 1])
                self.assertEqual(self.run_game(game, 0, values, wanted, lock=3)[4:], [1, 6, 55], "not in a battle")

    def test_heal_repairs_a_life_beyond_the_screen(self):
        for game, (page, (active, life, max_life, hp, max_hp, spirit), _) in GAMES.items():
            with self.subTest(game):
                values = {active: 1, life: 99, max_life: 99, hp: 999, max_hp: 999}
                self.assertEqual(self.run_game(game, page, values, (life, max_life), lock=1), [13, 13])


if __name__ == "__main__":
    unittest.main()
