"""The System 3.5 modifier against the variable layout of the real games.

Each game class rebuilds the variables that the scripts of the game use (names, DS bindings and
ranges taken from the scenario files) and checks that a lock or an action does what its label says.
"""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
XSYS35_SRC = REPO_ROOT / "xsystem35" / "src"

HARNESS = r"""
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "nact.h"
#include "variable.h"
#include "escalayer_modifier.h"

NACTINFO nact_data;
NACTINFO *nact = &nact_data;
void nact_quit(bool restart) { (void)restart; }
void sys_error(char *format, ...) { (void)format; exit(1); }
void sys_message(int level, char *format, ...) { (void)level; (void)format; }
bool ald_exists(DRIFILETYPE type, int no) { (void)type; (void)no; return false; }
dridata *ald_getdata(DRIFILETYPE type, int no) { (void)type; (void)no; return NULL; }
void ald_freedata(dridata *data) { (void)data; }

/* Commands, one per line: name <var> <hex>, page <no> <size>, bind <var> <pointer> <offset> <page>,
 * set <var> <i> <value>, get <var> <i>, act <spec>, lock <mask>, state. */
int main(void)
{
	static char *names[4096];
	char line[256], text[200];
	int a, b, c, d;
	for (int i = 0; i < 4096; i++)
		names[i] = "";
	v_init();
	escalayer_modifier_reset(true);
	while (fgets(line, sizeof line, stdin)) {
		if (sscanf(line, "name %d %199s", &a, text) == 2) {
			char *s = calloc(1, strlen(text) / 2 + 1);
			for (size_t i = 0; text[i]; i += 2) {
				sscanf(text + i, "%2x", &b);
				s[i / 2] = b;
			}
			names[a] = s;
			if (a >= nact->ain.varnum)
				nact->ain.varnum = a + 1;
			nact->ain.var = names;
			v_set_names(nact->ain.varnum, names);
		} else if (sscanf(line, "sco %199s", text) == 1) {
			nact->files.cnt[DRIFILE_SCO] = 1;
			nact->files.game_fname[DRIFILE_SCO][0] = strdup(text);
		} else if (sscanf(line, "page %d %d", &a, &b) == 2) {
			if (!v_allocatePage(a, b, true)) return 2;
		} else if (sscanf(line, "bind %d %d %d %d", &a, &b, &c, &d) == 4) {
			if (!v_bindArray(a, &sysVar[b], c, d)) return 3;
		} else if (sscanf(line, "set %d %d %d", &a, &b, &c) == 3) {
			struct VarRef r;
			*v_ref_indexed(a, b, &r) = c;
		} else if (sscanf(line, "get %d %d", &a, &b) == 2) {
			struct VarRef r;
			printf("%d\n", *v_ref_indexed(a, b, &r));
		} else if (sscanf(line, "act %199s", text) == 1) {
			xsystem35_modifier_apply_action(text);
			escalayer_modifier_tick();
		} else if (sscanf(line, "lock %d", &a) == 1) {
			xsystem35_modifier_set_locks(a);
			escalayer_modifier_tick();
			escalayer_modifier_tick();
		} else if (!strncmp(line, "state", 5)) {
			char *json = xsystem35_modifier_live_state();
			puts(json);
			free(json);
		}
	}
	return 0;
}
"""


class Game:
    """Records a scenario, runs it, and hands back what was read."""

    binary: Path

    def __init__(self):
        self.lines = []
        self.vars = {}
        self.reads = []

    def var(self, name, index, page=0, offset=0, pointer=1):
        self.vars[name] = index
        self.lines.append(f"name {index} {name.encode('cp932').hex()}")
        if page:
            self.lines.append(f"bind {index} {pointer} {offset} {page}")

    def page(self, number, size):
        self.lines.append(f"page {number} {size}")

    def __setitem__(self, key, value):
        name, i = key if isinstance(key, tuple) else (key, 0)
        self.lines.append(f"set {self.vars.get(name, name)} {i} {value}")

    def read(self, name, i=0):
        self.lines.append(f"get {self.vars.get(name, name)} {i}")
        self.reads.append((name, i))

    def act(self, spec):
        self.lines.append(f"act {spec}")

    def lock(self, mask):
        self.lines.append(f"lock {mask}")

    def state(self):
        self.lines.append("state")
        self.reads.append("state")

    def run(self):
        out = subprocess.run([str(self.binary)], input="\n".join(self.lines) + "\n", text=True,
                             capture_output=True, check=True, env={**os.environ, **getattr(self, "env", {})})
        rows = out.stdout.splitlines()
        assert len(rows) == len(self.reads), (rows, self.reads)
        result = {}
        for key, row in zip(self.reads, rows):
            result.setdefault(key, []).append(json.loads(row))
        self.reads = []
        return {key: rows[-1] for key, rows in result.items()}


class System35ModifierTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        tmp = Path(cls.tmp.name)
        (tmp / "config.h").write_text("#define XSYSTEM35_SDL_VERSION 2\n")
        (tmp / "harness.c").write_text(HARNESS)
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "sdl2"], text=True).split()
        Game.binary = tmp / "harness"
        subprocess.run([os.environ.get("CC", "cc"), "-g", "-Wall", "-Wno-pointer-sign", f"-I{tmp}",
                        f"-I{XSYS35_SRC}", str(tmp / "harness.c")]
                       + [str(XSYS35_SRC / f) for f in ("escalayer_modifier.c", "variable.c", "utfsjis.c", "cJSON.c")]
                       + flags + ["-lpthread", "-lm", "-o", str(Game.binary)], check=True)


class Rance5DTest(System35ModifierTest):
    RANCE, SILL, CAPTIVE = 1, 2, 11
    STATS = "体力", "攻撃力", "防御力", "魔法力", "魔抵力", "回避力"

    def game(self):
        g = Game()
        g.page(1, 500)    # 変数.ADV
        g.page(2, 4000)
        g.page(101, 10000)  # R5_MOO_INIT.ADV
        g.page(102, 1000)
        g.var("☆迷宮行動回数", 96)
        g.var("☆ＴＩＭＥ", 126)
        g.var("☆海苔子／愛Ｐ", 180)
        g.var("☆Ｋ金塊", 233)
        g.var("☆Ｋ超経験玉", 258)
        g.var("☆持ち物数", 291)
        for i, (name, offset) in enumerate({"☆持ち物": 50, "☆持ち物／耐久度": 340, "☆持ち物／種類": 370,
                                            "☆持ち物／属性": 400}.items()):
            g.var(name, 300 + i, page=1, offset=offset)
        g.var("☆現体力", 310, page=2)
        for n in range(3):
            for i, stat in enumerate(self.STATS):
                g.var(f"☆{stat}{'０１２'[n]}", 320 + 6 * n + i, page=2, offset=50 + 300 * n + 50 * i)
        g.var("☆ＬＶＡ", 340, page=2, offset=950)
        g.var("☆ＬＶＢ", 341, page=2, offset=1150)
        g.var("☆装備Ａ／耐久度", 342, page=2, offset=1750)
        g.var("☆装備Ｂ／耐久度", 343, page=2, offset=2250)
        g.var("POS_HP", 350, page=101, offset=4200)
        for i, name in enumerate(("B_MHP", "B_HP")):
            g.var(name, 351 + i, page=102, offset=20 * i)
        g.var("B_POS", 353, page=102, offset=120)
        # The start of the game: a level 10 Rance, a level 10 Sill, a monster that can be captured.
        for i, hp in ((self.RANCE, 144), (self.SILL, 124), (self.CAPTIVE, 100)):
            g["☆現体力", i] = g["☆体力１", i] = g["☆体力２", i] = hp
            g["☆攻撃力２", i] = 93
        g["☆攻撃力０", self.RANCE] = 2
        for i in (self.RANCE, self.SILL):
            g["☆ＬＶＡ", i] = 10
        g["☆体力０", self.CAPTIVE] = 100
        g["☆持ち物数"] = 1
        g["☆持ち物", 1], g["☆持ち物／種類", 1] = 3100, 2  # a key
        g["☆ＴＩＭＥ"] = 110
        return g

    def battle(self, g):
        for i, hp in ((1, 144), (2, 124), (4, 100), (5, 100)):
            g["B_MHP", i] = hp
        for i, (hp, pos) in {1: (20, 2), 2: (0, 1), 4: (30, 11), 5: (100, 12)}.items():
            g["B_HP", i], g["B_POS", i], g["POS_HP", pos] = hp, pos, hp

    def test_heal_fills_hp_up_to_the_maximum(self):
        for spec in ("act", "lock"):
            with self.subTest(spec):
                g = self.game()
                g["☆現体力", self.RANCE] = 5
                g["☆現体力", self.CAPTIVE] = 1
                g.act("r5d_heal") if spec == "act" else g.lock(1)
                g.read("☆現体力", self.RANCE), g.read("☆現体力", self.CAPTIVE), g.state()
                r = g.run()
                self.assertEqual((r["☆現体力", self.RANCE], r["☆現体力", self.CAPTIVE]), (144, 100))
                self.assertEqual((r["state"]["hp"], r["state"]["hpMax"]), (144, 144))

    def test_heal_in_battle_is_for_the_party_only(self):
        g = self.game()
        self.battle(g)
        g.lock(1)
        for i in (1, 2, 4, 5):
            g.read("B_HP", i)
        for pos in (1, 2, 11, 12):
            g.read("POS_HP", pos)
        r = g.run()
        self.assertEqual([r["B_HP", i] for i in (1, 2, 4, 5)], [144, 0, 30, 100], "fallen allies and enemies stay")
        self.assertEqual([r["POS_HP", p] for p in (1, 2, 11, 12)], [0, 144, 30, 100])

    def test_dungeon_time_does_not_run_out(self):
        g = self.game()
        g["☆ＴＩＭＥ"] = 3
        g.lock(2)
        g.read("☆ＴＩＭＥ"), g.read("☆迷宮行動回数")
        r = g.run()
        self.assertEqual(r["☆ＴＩＭＥ", 0], 99)
        self.assertEqual(r["☆迷宮行動回数", 0], 0, "the counter of the actions so far is no limit")
        g = self.game()
        g["☆ＴＩＭＥ"] = 0  # title screen, or time is up
        g.lock(2)
        g.read("☆ＴＩＭＥ")
        self.assertEqual(g.run()["☆ＴＩＭＥ", 0], 0)

    def test_durability_is_for_equipment(self):
        for spec in ("act", "lock"):
            with self.subTest(spec):
                g = self.game()
                g["☆持ち物", 2], g["☆持ち物／種類", 2], g["☆持ち物／耐久度", 2] = 3300, 11, 5
                g["☆装備Ａ／耐久度", self.RANCE], g["☆装備Ｂ／耐久度", self.SILL] = 1, 7
                g.act("r5d_durability") if spec == "act" else g.lock(4)
                wanted = {("☆持ち物／耐久度", 1): 0, ("☆持ち物／耐久度", 2): 99, ("☆装備Ａ／耐久度", self.RANCE): 99,
                          ("☆装備Ｂ／耐久度", self.SILL): 99, ("☆装備Ａ／耐久度", 3): 0,
                          ("☆持ち物／種類", 1): 2, ("☆持ち物／種類", 2): 11, ("☆持ち物／属性", 2): 0}
                for key in wanted:
                    g.read(*key)
                self.assertEqual(g.run(), wanted)

    def test_gold_and_exp_orb_are_items(self):
        """☆Ｋ金塊 and ☆Ｋ超経験玉 only record that an event ate the item: it is never offered again."""
        g = self.game()
        g.act("r5d_gold_exp")
        g.act("r5d_gold_exp")
        for i in range(1, 5):
            g.read("☆持ち物", i), g.read("☆持ち物／種類", i)
        g.read("☆持ち物数"), g.read("☆Ｋ金塊"), g.read("☆Ｋ超経験玉")
        g.state()
        r = g.run()
        self.assertEqual([(r["☆持ち物", i], r["☆持ち物／種類", i]) for i in range(1, 5)],
                         [(3100, 2), (3070, 9), (3150, 2), (0, 0)])
        self.assertEqual((r["☆持ち物数", 0], r["☆Ｋ金塊", 0], r["☆Ｋ超経験玉", 0]), (3, 0, 0))
        self.assertEqual((r["state"]["gold"], r["state"]["expOrb"]), (1, 1))

    def test_items_leave_room_in_the_bag(self):
        g = self.game()
        for i in range(1, 22):
            g["☆持ち物", i] = 3100
        g["☆持ち物数"] = 21
        g.lock(8)
        g.read("☆持ち物", 22), g.read("☆持ち物数")
        self.assertEqual(list(g.run().values()), [0, 21])

    def test_boost_raises_growth_and_current_values(self):
        g = self.game()
        g.act("r5d_stats_boost")
        g.act("r5d_stats_boost")
        for name in ("☆体力０", "☆体力１", "☆体力２", "☆現体力", "☆攻撃力０", "☆攻撃力２", "☆回避力０", "☆回避力２"):
            g.read(name, self.RANCE)
        g.read("☆体力０", 7), g.read("☆現体力", self.CAPTIVE)
        r = g.run()
        # 体力１ = level * (7 + 体力０) + 44, plus what the class adds
        self.assertEqual([r[n, self.RANCE] for n in ("☆体力０", "☆体力１", "☆体力２", "☆現体力")], [10, 244, 244, 244])
        self.assertEqual([r[n, self.RANCE] for n in ("☆攻撃力０", "☆攻撃力２", "☆回避力０", "☆回避力２")], [15, 223, 5, 5])
        self.assertEqual(r["☆体力０", 7], 0, "no such character")
        self.assertEqual(r["☆現体力", self.CAPTIVE], 999)


class DaiakujiTest(System35ModifierTest):
    def heal(self, prologue, act=None):
        g = Game()
        for page in (54, 55, 64, 74, 75):
            g.page(page, 471)
        g.var("GOLD", 238)
        g.var("☆借金", 334)
        g.var("プロローグ", 296)
        for name, index, page in (("G部下数", 155, 54), ("G部下最大数", 156, 55), ("B制御", 160, 64),
                                  ("B体力", 170, 74), ("B最大体力", 171, 75)):
            g.var(name, index, page=page)
        g["G部下数", 1], g["G部下最大数", 1] = 1, 60
        for unit, hp in ((1, 12), (61, 40)):  # Akuji and an enemy
            g["B制御", unit], g["B体力", unit], g["B最大体力", unit] = 1, hp, 65
        g["プロローグ"] = prologue
        g.act(act) if act else g.lock(4)
        g.read("B体力", 1), g.read("B体力", 61)
        return list(g.run().values())

    def test_high_hp(self):
        self.assertEqual(self.heal(prologue=0), [65, 40])
        self.assertEqual(self.heal(prologue=0, act="da_hp_boost"), [999, 40])

    def test_prologue_fight_can_end(self):
        self.assertEqual(self.heal(prologue=1), [12, 40])
        self.assertEqual(self.heal(prologue=1, act="da_hp_boost"), [12, 40])


class Toushin1Test(System35ModifierTest):
    HP, HP_MAX, VT, VT_MAX, GOLD, REGISTERED, ENEMY, IN_BATTLE, ENEMY_HP = 26, 27, 28, 29, 30, 90, 163, 200, 202

    def battle(self, enemy, registered):
        g = Game()
        g.lines.append("sco TOUSHINSA.ALD")
        for var, value in {self.HP: 7, self.HP_MAX: 20, self.VT: 60, self.VT_MAX: 100, self.IN_BATTLE: 1,
                           self.ENEMY_HP: 100, self.ENEMY: enemy, self.REGISTERED: registered}.items():
            g[var] = value
        return g

    def check(self, g, expected):
        for var in (self.HP, self.VT, self.ENEMY_HP):
            g.read(var)
        self.assertEqual(list(g.run().values()), expected)

    def test_locks_in_battle(self):
        g = self.battle(enemy=1, registered=2)  # Custom again, in the tournament
        g.lock(3)
        self.check(g, [20, 100, 1])

    def test_prologue_can_be_lost(self):
        for spec in ("t1_heal", "t1_enemy_onehit", "t1_stats_boost", None):
            with self.subTest(spec):
                g = self.battle(enemy=1, registered=0)
                g.act(spec) if spec else g.lock(3)
                self.check(g, [7, 60, 100])


class Toushin2Test(System35ModifierTest):
    ENEMY_HP, ENEMY_HP_MAX, HELPERS, LAST_BOSS = 552, 599, (41, 42, 43), 741

    def battle(self, last_boss):
        g = Game()
        g.lines.append("sco tt2SA.ALD")
        g[171], g[172] = 10, 50
        g[self.ENEMY_HP] = g[self.ENEMY_HP_MAX] = 3000
        g[self.LAST_BOSS] = last_boss
        for var in self.HELPERS:
            g[var] = 2000 if last_boss else 3
        g.lock(2)
        for var in (self.ENEMY_HP, *self.HELPERS):
            g.read(var)
        return list(g.run().values())

    def test_enemy_hp(self):
        self.assertEqual(self.battle(last_boss=1), [1, 1, 1, 1])
        self.assertEqual(self.battle(last_boss=0), [1, 3, 3, 3], "general flags of the scripts")


class AppleLabelTest(unittest.TestCase):
    def test_labels_of_the_panels_are_translated(self):
        """A label is the key of its translations: a new wording needs new entries in every table.

        (macOS shows the same panels; its zh-Hant table is generated from the zh-Hans one.)"""
        source = (REPO_ROOT / "ios/App/ModifierGamePanels.swift").read_text(encoding="utf-8")
        panels = source[source.index("static let escalayer = "):]
        labels = {t for t in re.findall(r'"([^"\\\n]*)"', panels) if re.search("[\u4e00-\u9fff]", t)}
        self.assertIn("无限迷宫时间", labels)
        tables = [REPO_ROOT / f"ios/App/{language}.lproj/Localizable.strings" for language in ("en", "ja", "zh-Hans")]
        for table in tables:
            keys = set(re.findall(r'^"(.*)" = ".*";$', table.read_text(encoding="utf-8"), re.M))
            self.assertEqual(sorted(labels - keys), [], table.parent.name)


if __name__ == "__main__":
    unittest.main()
