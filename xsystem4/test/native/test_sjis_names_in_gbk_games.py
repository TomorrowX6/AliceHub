"""Names that a GBK translation left in Shift-JIS in the .ex file."""
import unittest

from test_evenicle2_regressions import LIBSYS4_CORE, ROOT, compile_and_run
from test_vm_reign_regressions import extract_function

FLAGS = [f"-I{ROOT / 'src'}", f"-I{ROOT / 'src/parts'}", "-ffunction-sections", "-fdata-sections",
         "-Wl,--gc-sections", "-lz", "-lm"]


def c_string(text, encoding):
    return '"' + "".join(f"\\x{b:02x}" for b in text.encode(encoding)) + '"'


def sentence(*parts):
    """C string of a sentence whose Japanese names (tuples) are in Shift-JIS."""
    return "".join(c_string(p[0], "cp932") if isinstance(p, tuple) else c_string(p, "gbk") for p in parts)


# What the game has in its .ex file
JAPANESE = ["いずみ", "鏡花", "真言美", "ソード", "新開", "ロングソード", "スピア", "マコト", "ひとつめ",
            "ライトハンター", "かまいたち", "サイレンサー"]
CHINESE = ["镜花", "长剑", "们", "进行了攻击", "真言美丽的", "剑与魔法", "攻击力上升", "回复道具", "这是什么",
           "没有东西", "游戏设定", "声音"]


class SjisNamesInGbkGames(unittest.TestCase):
    def run_harness(self, body):
        compile_and_run(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include "system4.h"
#include "system4/ex.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "xsystem4.h"

struct config config;
bool game_evenicle_rance_cn, game_rance03_mg, game_maman, game_haharanman;
#include "parts/text.c"

/* The modifier reads one string. */
static struct string *modifier_string;
#define string_index_valid(slot) ((slot) == 1)
#define heap_get_string(slot) modifier_string
#define mod_sjis2utf_safe sjis2utf
MODIFIER_READ

static struct ex_block blocks[2];
static struct ex ex = { .blocks = blocks, .nr_blocks = 2 };
static uint64_t generation;
const struct ex *main_ex_get_file(void) { return &ex; }
uint64_t main_ex_get_generation(void) { return generation; }

/* One half of the texts in a table, the other in the leaf of a tree. */
static void set_ex(const char **texts, int n)
{
    static struct ex_value cells[32], *rows[32], leaf;
    static struct ex_table table;
    static struct ex_list list;
    static struct ex_list_item items[32];
    static struct ex_tree root, child;
    table = (struct ex_table){ .nr_columns = 1, .rows = rows };
    list = (struct ex_list){ .items = items };
    for (int i = 0; i < n; i++) {
        struct ex_value v = { .type = EX_STRING, .s = make_string(texts[i], strlen(texts[i])) };
        if (i % 2) {
            items[list.nr_items++].value = v;
        } else {
            cells[i] = v;
            rows[table.nr_rows++] = &cells[i];
        }
    }
    child = (struct ex_tree){ .is_leaf = true, .leaf.value = { .type = EX_LIST, .list = &list } };
    leaf = (struct ex_value){ .type = EX_TREE, .tree = &child };
    root = (struct ex_tree){ .nr_children = 1, ._children = &leaf };
    blocks[0].val = (struct ex_value){ .type = EX_TABLE, .t = &table };
    blocks[1].val = (struct ex_value){ .type = EX_TREE, .tree = &root };
    generation++;
}

static void shows(const char *text, const char *expected)
{
    char *display = parts_prepare_display_text(text);
    assert(!strcmp(display ? display : text, expected));
    free(display);
}

static const char *japanese[] = { JAPANESE };
static const char *chinese[] = { CHINESE };
#define N(a) ((int)(sizeof(a) / sizeof(*a)))

int main(void)
{
    sys4_set_source_utf8(false);
    sys4_set_text_gbk(true);
    parts_set_allow_mixed_display_text(true);
    parts_set_mixed_display_text(true);
""".replace("MODIFIER_READ", extract_function(ROOT / "src/modifier.c", "vm_dd_read_utf8"))
   .replace("JAPANESE", ", ".join(c_string(t, "cp932") for t in JAPANESE))
   .replace("CHINESE", ", ".join(c_string(t, "gbk") for t in CHINESE)) + body + r"""
    return 0;
}
""", LIBSYS4_CORE, FLAGS)

    def test_names_of_the_data_file(self):
        cases = [
            # alone and in a translated sentence, of kana or only of kanji
            (sentence(("鏡花",)), "鏡花"),
            (sentence(("いずみ",), "用", ("ソード",), "对", ("ひとつめ",), "进行了攻击"), "いずみ用ソード对ひとつめ进行了攻击"),
            (sentence(("鏡花",), "用", ("ロングソード",), "对", ("新開",), "进行了攻击"), "鏡花用ロングソード对新開进行了攻击"),
            # Chinese stays as it is
            (sentence("镜花用长剑进行了攻击"), "镜花用长剑进行了攻击"),
            (sentence("時間與關係係數戰鬥"), "時間與關係係數戰鬥"),
        ]
        self.run_harness("    set_ex(japanese, N(japanese));\n" + "".join(
            f"    shows({text}, {c_string(expected, 'gbk')});\n" for text, expected in cases))

    def test_modifier_reads_what_the_game_shows(self):
        self.run_harness(f"""
    set_ex(japanese, N(japanese));
    static const char *const names[][2] = {{
        {{ {sentence(("鏡花",))}, {c_string("鏡花", "utf-8")} }},
        {{ {sentence(("いずみ",))}, {c_string("いずみ", "utf-8")} }},
        {{ {sentence("镜花")}, {c_string("镜花", "utf-8")} }},
    }};
    for (int i = 0; i < N(names); i++) {{
        modifier_string = make_string(names[i][0], strlen(names[i][0]));
        char *name = vm_dd_read_utf8(1);
        assert(!strcmp(name, names[i][1]));
        free(name);
        free_string(modifier_string);
    }}
""")

    def test_translated_data_file_tells_nothing(self):
        kanji = sentence(("鏡花",))
        katakana_in_gbk = sentence("【", ("ランス",), "】")
        katakana_expected = c_string("【ランス】", "gbk")
        self.run_harness(f"""
    const char *both[N(japanese) + N(chinese)];
    memcpy(both, japanese, sizeof(japanese));
    memcpy(both + N(japanese), chinese, sizeof(chinese));
    set_ex(both, N(both));
    shows({kanji}, {kanji});
    /* Katakana-word rule still converts 3+ katakana names even when .ex is translated. */
    shows({katakana_in_gbk}, {katakana_expected});
    set_ex(japanese, N(japanese)); /* e.g. after AddEXText */
    shows({kanji}, {c_string("鏡花", "gbk")});
    shows({katakana_in_gbk}, {katakana_expected});
    set_ex(chinese, N(chinese));
    shows({kanji}, {kanji});
    shows({katakana_in_gbk}, {katakana_expected});
""")


if __name__ == "__main__":
    unittest.main()
