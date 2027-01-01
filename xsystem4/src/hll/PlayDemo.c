/* Copyright (C) 2021 kichikuou <KichikuouChrome@gmail.com>
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, see <http://gnu.org/licenses/>.
 */

#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <SDL.h>

#include "system4.h"
#include "system4/alk.h"
#include "system4/archive.h"
#include "system4/cg.h"
#include "system4/file.h"
#include "system4/string.h"
#include "system4/utfsjis.h"

#include "audio.h"
#include "gfx/gfx.h"
#include "hll.h"
#include "input.h"
#include "vm.h"
#include "xsystem4.h"

#define PLAYDEMO_FPS 30u
#define PLAYDEMO_MAX_STEP_MS 250u
#define PLAYDEMO_BGM_STALL_MS 500u
#define PLAYDEMO_BGM_INTERP_LEAD_MS 100u

struct playdemo_state {
	struct alk_archive *alk;
	int bgm_ch;
	int bgm_no;
	bool check_click;
};

static struct playdemo_state pd = {
	.alk = NULL,
	.bgm_ch = -1,
	.bgm_no = 0,
	.check_click = false,
};

static void playdemo_unload(void)
{
	if (pd.alk) {
		archive_free(&pd.alk->ar);
		pd.alk = NULL;
	}
	pd.bgm_ch = -1;
	pd.bgm_no = 0;
}

static void PlayDemo_Release(void)
{
	playdemo_unload();
	pd.check_click = false;
}

static char *playdemo_replace_substr(const char *src, const char *from, const char *to)
{
	const char *hit = strstr(src, from);
	if (!hit)
		return NULL;
	size_t prefix_len = (size_t)(hit - src);
	size_t from_len = strlen(from);
	size_t to_len = strlen(to);
	size_t suffix_len = strlen(hit + from_len);
	char *out = xmalloc(prefix_len + to_len + suffix_len + 1);
	memcpy(out, src, prefix_len);
	memcpy(out + prefix_len, to, to_len);
	memcpy(out + prefix_len + to_len, hit + from_len, suffix_len + 1);
	return out;
}

static char *playdemo_try_gamedir_utf8(const char *utf8_rel)
{
	if (!utf8_rel || !utf8_rel[0] || !config.game_dir)
		return NULL;
	char *joined = path_join(config.game_dir, utf8_rel);
	if (file_exists(joined))
		return joined;
	char *icase = path_get_icase(joined);
	free(joined);
	return icase;
}

static char *playdemo_resolve_alk_path(const char *raw_name)
{
	if (!raw_name || !raw_name[0])
		return NULL;

	char *path = gamedir_path_icase(raw_name);
	if (path)
		return path;

	if (!config.game_dir)
		return NULL;

	/* Fall back to raw UTF-8 name and Simplified/Traditional 大番長 <-> 大番长 variants
	 * so GBK-patched .ain files still resolve UTF-8 大番長OP.alk / 大番長ED.alk on disk. */
	path = playdemo_try_gamedir_utf8(raw_name);
	if (path)
		return path;

	char *utf_name = unix_path(raw_name);
	if (!utf_name)
		return NULL;

	static const char trad_title[] = "\xe5\xa4\xa7\xe7\x95\xaa\xe9\x95\xb7"; /* 大番長 */
	static const char simp_title[] = "\xe5\xa4\xa7\xe7\x95\xaa\xe9\x95\xbf"; /* 大番长 */

	char *alt = playdemo_replace_substr(utf_name, simp_title, trad_title);
	if (!alt)
		alt = playdemo_replace_substr(utf_name, trad_title, simp_title);
	free(utf_name);

	if (alt) {
		path = playdemo_try_gamedir_utf8(alt);
		free(alt);
	}
	return path;
}

static bool playdemo_skip_input_down(void)
{
	return key_is_down(VK_LBUTTON) || key_is_down(VK_RBUTTON) ||
		key_is_down(VK_RETURN) || key_is_down(VK_SPACE) ||
		key_is_down(VK_ESCAPE);
}

static int PlayDemo_Init(possibly_unused void *imainsystem)
{
	PlayDemo_Release();
	return 1;
}

static int PlayDemo_Load(struct string *filename, int ch, int bgm)
{
	playdemo_unload();
	if (!filename || !filename->text[0])
		return 1;

	char *path = playdemo_resolve_alk_path(filename->text);
	if (!path) {
		/* Gracefully succeed when OP/ED .alk files are absent (e.g. stripped rips):
		 * returning 0 triggers blocking system.MsgBox error dialogs in Daibanchou. */
		WARNING("PlayDemo.Load: movie file not found: %s", display_sjis0(filename->text));
		return 1;
	}

	int error = ARCHIVE_SUCCESS;
	/* Stream one JPEG frame at a time instead of mmapping ~284 MB into virtual memory. */
	struct alk_archive *alk = alk_open(path, 0, &error);
	if (!alk || alk->nr_files <= 0) {
		if (error == ARCHIVE_FILE_ERROR) {
			WARNING("PlayDemo.Load: failed to open '%s': %s",
				display_utf0(path), strerror(errno));
		} else {
			WARNING("PlayDemo.Load: invalid or empty .alk '%s'", display_utf0(path));
		}
		if (alk)
			archive_free(&alk->ar);
		free(path);
		return 1;
	}

	free(path);
	pd.alk = alk;
	pd.bgm_ch = ch;
	pd.bgm_no = bgm;
	return 1;
}

static void PlayDemo_SetCheckClick(int flag)
{
	pd.check_click = (flag != 0);
}

static int PlayDemo_Play(void)
{
	if (!pd.alk || pd.alk->nr_files <= 0)
		return 1;

	int nr_frames = pd.alk->nr_files;
	bool bgm_prepared = false;
	bool bgm_started = false;
	if (pd.bgm_ch >= 0 && pd.bgm_no > 0 && bgm_prepare(pd.bgm_ch, pd.bgm_no)) {
		bgm_prepared = true;
		bgm_set_loop_count(pd.bgm_ch, 1);
		bgm_started = bgm_play(pd.bgm_ch) != 0;
	}

	Texture frame_tex = {0};
	handle_events();
	bool skip_armed = !playdemo_skip_input_down();
	bool skip_pressed = false;

	uint64_t elapsed_ms = 0;
	uint32_t last_tick = SDL_GetTicks();
	int last_bgm_pos = -1;
	bool bgm_clock_active = false;
	uint32_t bgm_stall_ms = 0;
	int drawn_frame = -1;

	for (;;) {
		int target_frame = (int)((elapsed_ms * PLAYDEMO_FPS) / 1000u);
		if (target_frame >= nr_frames)
			break;

		if (target_frame > drawn_frame) {
			struct archive_data *dfile = archive_get(&pd.alk->ar, target_frame);
			if (dfile) {
				struct cg *cg = cg_load_data(dfile);
				archive_free_data(dfile);
				if (cg && cg->metrics.w > 0 && cg->metrics.h > 0 && cg->pixels) {
					if (!frame_tex.handle ||
					    frame_tex.w != cg->metrics.w ||
					    frame_tex.h != cg->metrics.h) {
						if (frame_tex.handle)
							gfx_delete_texture(&frame_tex);
						gfx_init_texture_with_cg(&frame_tex, cg);
						gfx_texture_set_backup_priority(&frame_tex, GFX_TEX_BACKUP_CACHE);
					} else {
						gfx_update_texture_with_pixels(&frame_tex, cg->pixels);
					}
					Texture *screen = gfx_main_surface();
					if (screen && screen->w > 0 && screen->h > 0 &&
					    frame_tex.w > 0 && frame_tex.h > 0) {
						gfx_copy_stretch(screen, 0, 0, screen->w, screen->h,
							&frame_tex, 0, 0, frame_tex.w, frame_tex.h);
						gfx_swap();
					}
				}
				if (cg)
					cg_free(cg);
			}
			drawn_frame = target_frame;
		}

		audio_update();
		handle_events();

		if (vm_reset_requested() || input_is_force_quit_requested())
			break;

		if (pd.check_click) {
			bool down = playdemo_skip_input_down();
			if (!skip_armed) {
				if (!down)
					skip_armed = true;
			} else if (down) {
				skip_pressed = true;
			} else if (skip_pressed) {
				break;
			}
		}

		uint64_t next_frame_ms = ((uint64_t)(drawn_frame + 1) * 1000u + PLAYDEMO_FPS - 1u) / PLAYDEMO_FPS;
		int sleep_ms = (next_frame_ms > elapsed_ms) ? (int)(next_frame_ms - elapsed_ms) : 1;
		if (sleep_ms > 16)
			sleep_ms = 16;
		if (sleep_ms > 0)
			vm_sleep(sleep_ms);

		uint32_t now = SDL_GetTicks();
		uint32_t dt = now - last_tick;
		last_tick = now;
		if (dt > PLAYDEMO_MAX_STEP_MS)
			dt = PLAYDEMO_MAX_STEP_MS;

		if (bgm_started && bgm_is_playing(pd.bgm_ch)) {
			int pos = bgm_get_pos(pd.bgm_ch);
			if (pos > last_bgm_pos) {
				bgm_clock_active = true;
				last_bgm_pos = pos;
				bgm_stall_ms = 0;
				if ((uint64_t)pos > elapsed_ms)
					elapsed_ms = (uint64_t)pos;
			} else if (!bgm_is_paused(pd.bgm_ch)) {
				bgm_stall_ms += dt;
				if (!bgm_clock_active || bgm_stall_ms > PLAYDEMO_BGM_STALL_MS) {
					elapsed_ms += dt;
				} else {
					uint64_t cap = (uint64_t)last_bgm_pos + PLAYDEMO_BGM_INTERP_LEAD_MS;
					if (elapsed_ms + dt <= cap)
						elapsed_ms += dt;
					else if (elapsed_ms < cap)
						elapsed_ms = cap;
				}
			}
		} else {
			elapsed_ms += dt;
		}
	}

	gfx_delete_texture(&frame_tex);
	if (bgm_prepared) {
		bgm_stop(pd.bgm_ch);
		bgm_unprepare(pd.bgm_ch);
	}
	return 1;
}

HLL_LIBRARY(PlayDemo,
	    HLL_EXPORT(_ModuleFini, PlayDemo_Release),
	    HLL_EXPORT(Init, PlayDemo_Init),
	    HLL_EXPORT(Load, PlayDemo_Load),
	    HLL_EXPORT(Play, PlayDemo_Play),
	    HLL_EXPORT(SetCheckClick, PlayDemo_SetCheckClick)
	    );
