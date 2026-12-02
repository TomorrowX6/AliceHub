#!/usr/bin/env python3
"""Native & cross-platform regression tests for per-game text encoding override
(Auto / Shift-JIS / GBK) across xsystem4, xsystem35, Switch/Linux Hub, and iOS."""

from pathlib import Path
import os
import subprocess
import tempfile
import unittest

from test_evenicle2_regressions import LIBSYS4_CORE, ROOT, compile_and_run

REPO_ROOT = ROOT.parent
XSYS4_DIR = ROOT
XSYS35_DIR = REPO_ROOT / "xsystem35"
SWITCH_DIR = REPO_ROOT / "cmake" / "switch"
HUB_DIR = SWITCH_DIR / "hub"
IOS_APP = REPO_ROOT / "ios" / "App"


def _compile_and_run(source: str, extra_sources=(), extra_cflags=(), extra_ldflags=()):
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        c_file = tmp_path / "harness.c"
        exe = tmp_path / "harness"
        c_file.write_text(source, encoding="utf-8")
        cmd = [
            os.environ.get("CC", "cc"),
            "-Wall",
            "-Wextra",
            "-Wno-unused-function",
            "-Wno-unused-parameter",
            *extra_cflags,
            str(c_file),
            *(str(s) for s in extra_sources),
            *extra_ldflags,
            "-o",
            str(exe),
        ]
        subprocess.run(cmd, check=True)
        subprocess.run([str(exe)], cwd=tmp_path, check=True)


class TextEncodingOverrideRegressions(unittest.TestCase):
    def test_xsystem4_hacks_respects_config_text_encoding_override_real_c(self):
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "system4.h"
#include "system4/ain.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "xsystem4.h"

struct config config;
int current_ain_version = 14;

void apply_game_specific_hacks(struct ain *ain);
void *message_layout_init_rance03(struct ain *ain) { (void)ain; return NULL; }
void *message_layout_init_rance10(struct ain *ain) { (void)ain; return NULL; }

static void add_msgs(struct ain *ain, const char *txt, int n) {
	int old = ain->nr_messages;
	ain->messages = realloc(ain->messages, sizeof(struct string *) * (size_t)(old + n));
	for (int i = 0; i < n; i++)
		ain->messages[old + i] = make_string(txt, strlen(txt));
	ain->nr_messages = old + n;
}

int main(void) {
	/* 1. Clearly GBK script ("开始游戏、读取进度。") */
	const char *gbk_line = "\xbf\xaa\xca\xbc\xd3\xce\xcf\xb7\xa1\xa2\xb6\xc1\xc8\xa1\xbd\xf8\xb6\xc8\xa1\xa3";
	struct ain *gbk_ain = ain_new(6, 0);
	add_msgs(gbk_ain, gbk_line, 80);

	memset(&config, 0, sizeof(config));
	config.text_encoding = TEXT_ENCODING_AUTO;
	sys4_set_text_gbk(false);
	apply_game_specific_hacks(gbk_ain);
	assert(sys4_text_is_gbk == true);

	config.text_encoding = TEXT_ENCODING_SJIS;
	apply_game_specific_hacks(gbk_ain);
	assert(sys4_text_is_gbk == false);
	assert(game_has_mixed_gbk_sjis_text == false);

	config.text_encoding = TEXT_ENCODING_GBK;
	apply_game_specific_hacks(gbk_ain);
	assert(sys4_text_is_gbk == true);
	ain_free(gbk_ain);

	/* 2. Clearly Shift-JIS script ("おはようございます。") */
	const char *sjis_line = "\x82\xa8\x82\xcd\x82\xe6\x82\xa4\x82\xb2\x82\xb4\x82\xa2\x82\xdc\x82\xb7\x81\x42";
	struct ain *sjis_ain = ain_new(6, 0);
	add_msgs(sjis_ain, sjis_line, 80);

	memset(&config, 0, sizeof(config));
	config.text_encoding = TEXT_ENCODING_AUTO;
	sys4_set_text_gbk(true);
	apply_game_specific_hacks(sjis_ain);
	assert(sys4_text_is_gbk == false);

	config.text_encoding = TEXT_ENCODING_GBK;
	apply_game_specific_hacks(sjis_ain);
	assert(sys4_text_is_gbk == true);

	config.text_encoding = TEXT_ENCODING_SJIS;
	apply_game_specific_hacks(sjis_ain);
	assert(sys4_text_is_gbk == false);
	ain_free(sjis_ain);

	/* 3. Partially translated GBK+SJIS forced to SJIS clears mixed flag */
	struct ain *partial = ain_new(6, 0);
	add_msgs(partial, gbk_line, 12);
	add_msgs(partial, sjis_line, 8);
	memset(&config, 0, sizeof(config));
	config.text_encoding = TEXT_ENCODING_AUTO;
	apply_game_specific_hacks(partial);
	assert(sys4_text_is_gbk == true);
	assert(game_has_mixed_gbk_sjis_text == true);
	config.text_encoding = TEXT_ENCODING_SJIS;
	apply_game_specific_hacks(partial);
	assert(sys4_text_is_gbk == false);
	assert(game_has_mixed_gbk_sjis_text == false);
	ain_free(partial);

	puts("OK");
	return 0;
}
"""
        out = compile_and_run(
            harness,
            [ROOT / "src/hacks.c", ROOT / "src/escalayer_reboot_cn_ui.c", *LIBSYS4_CORE],
            ["-lz", "-lm"],
        )
        self.assertEqual(out.strip(), "OK")

    def test_switch_linux_hub_encoding_storage_clone_isolation_and_cli_real_c(self):
        harness = r"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "model.h"

int main(void) {
	assert(mkdir("GameA", 0755) == 0);
	assert(mkdir("GameB", 0755) == 0);

	/* 1. Default is AUTO */
	assert(hub_game_encoding_get("GameA") == HUB_ENCODING_AUTO);
	assert(hub_text_encoding_cli(HUB_ENCODING_AUTO) == NULL);
	assert(strcmp(hub_text_encoding_cli(HUB_ENCODING_SJIS), "sjis") == 0);
	assert(strcmp(hub_text_encoding_cli(HUB_ENCODING_GBK), "gbk") == 0);

	/* 2. Persist GBK, SJIS, and reset back to AUTO */
	assert(hub_game_encoding_set("GameA", HUB_ENCODING_GBK));
	assert(hub_game_encoding_get("GameA") == HUB_ENCODING_GBK);
	assert(hub_game_encoding_get("GameB") == HUB_ENCODING_AUTO);

	assert(hub_game_encoding_set("GameA", HUB_ENCODING_SJIS));
	assert(hub_game_encoding_get("GameA") == HUB_ENCODING_SJIS);

	assert(hub_game_encoding_set("GameA", HUB_ENCODING_AUTO));
	assert(hub_game_encoding_get("GameA") == HUB_ENCODING_AUTO);

	/* Invalid enum value rejected */
	assert(!hub_game_encoding_set("GameA", HUB_ENCODING_COUNT));

	/* 3. .bak recovery if primary file is missing */
	assert(hub_game_encoding_set("GameB", HUB_ENCODING_GBK));
	assert(rename("GameB/" HUB_ENCODING_SETTING, "GameB/" HUB_ENCODING_SETTING ".bak") == 0);
	assert(hub_game_encoding_get("GameB") == HUB_ENCODING_GBK);

	/* 4. Symlinked setting file is ignored safely */
	assert(mkdir("SymGame", 0755) == 0);
	FILE *f = fopen("outside.txt", "wb");
	assert(f);
	fputs("gbk\n", f);
	fclose(f);
	assert(symlink("../outside.txt", "SymGame/" HUB_ENCODING_SETTING) == 0);
	assert(hub_game_encoding_get("SymGame") == HUB_ENCODING_AUTO);

	/* 5. Corrupt setting falls back to AUTO */
	assert(mkdir("BadGame", 0755) == 0);
	f = fopen("BadGame/" HUB_ENCODING_SETTING, "wb");
	assert(f);
	fputs("bogus\n", f);
	fclose(f);
	assert(hub_game_encoding_get("BadGame") == HUB_ENCODING_AUTO);

	return 0;
}
"""
        _compile_and_run(
            harness,
            extra_sources=[HUB_DIR / "model.c"],
            extra_cflags=[f"-I{HUB_DIR}", "-D_GNU_SOURCE"],
        )

    def test_cross_platform_wiring_guards(self):
        sys4_c = (XSYS4_DIR / "src" / "system4.c").read_text(encoding="utf-8")
        self.assertIn('{ "encoding",', sys4_c)
        self.assertIn("config.text_encoding == TEXT_ENCODING_AUTO", sys4_c)
        self.assertIn("config.text_encoding != TEXT_ENCODING_SJIS && !sys4_source_is_utf8 && ain_content_is_utf8(ain)", sys4_c)

        sys35_c = (XSYS35_DIR / "src" / "xsystem35.c").read_text(encoding="utf-8")
        self.assertIn('if (0 == strcasecmp(enc_arg, "auto"))', sys35_c)
        self.assertIn("chs_tbl_reset();", sys35_c)

        launcher_c = (SWITCH_DIR / "launcher.c").read_text(encoding="utf-8")
        self.assertIn("hub_game_encoding_get(game)", launcher_c)
        self.assertIn('args[argc++] = "--encoding";', launcher_c)
        self.assertIn('args[argc++] = "-encoding";', launcher_c)

        linux_c = (HUB_DIR / "platform_linux.c").read_text(encoding="utf-8")
        self.assertIn("hub_game_encoding_get(game_dir)", linux_c)
        self.assertIn('argv_buf[argc_out++] = "--encoding";', linux_c)
        self.assertIn('argv_buf[argc_out++] = "-encoding";', linux_c)

        instances_c = (HUB_DIR / "instances.c").read_text(encoding="utf-8")
        self.assertIn("HUB_ENCODING_SETTING", instances_c)

        details_c = (HUB_DIR / "details.c").read_text(encoding="utf-8")
        self.assertIn('"details.encoding"', details_c)
        self.assertIn("hub_game_encoding_set(dir, next)", details_c)

        ios_lib = (IOS_APP / "GameLibrary.swift").read_text(encoding="utf-8")
        self.assertIn("enum GameTextEncoding", ios_lib)
        self.assertIn('args += ["--encoding", enc]', ios_lib)
        self.assertIn('args += ["-encoding", enc]', ios_lib)
        ios_detail = (IOS_APP / "GameDetailView.swift").read_text(encoding="utf-8")
        self.assertIn("textEncodingPicker(for: active)", ios_detail)


if __name__ == "__main__":
    unittest.main()
