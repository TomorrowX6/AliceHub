/* Copyright (C) 2019 Nunuhara Cabbage <nunuhara@haniwa.technology>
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

#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <SDL.h>

#include "system4.h"
#include "system4/alk.h"
#include "system4/archive.h"
#include "system4/cg.h"

#include "audio.h"
#include "gfx/gfx.h"
#include "hll.h"
#include "input.h"
#include "vm.h"
#include "xsystem4.h"

#define ALICELOGO_MAX_WAVES 16
#define ALICELOGO_MAX_CHAR_FRAMES 4
#define ALICELOGO_MAX_PARTICLE_TEX 8
#define ALICELOGO_NR_PARTICLES 16
#define ALICELOGO_DURATION_MS 2800u
#define ALICELOGO_FADE_IN_MS 350u
#define ALICELOGO_LOGO_START_MS 400u
#define ALICELOGO_LOGO_FADE_MS 500u
#define ALICELOGO_FADE_OUT_MS 400u
#define ALICELOGO_MAX_DT_MS 100u

static int logo_waves[ALICELOGO_MAX_WAVES];

struct logo_season_spec {
	int bg;
	int bg_alt;
	int char_frames[ALICELOGO_MAX_CHAR_FRAMES];
	int nr_char_frames;
	int particle_ids[ALICELOGO_MAX_PARTICLE_TEX];
	int nr_particles;
	int logo_id;
};

static const struct logo_season_spec logo_seasons[4] = {
	/* 0: Spring (sky + school-uniform Alice + cherry blossom petals) */
	{
		.bg = 17, .bg_alt = -1,
		.char_frames = { 0, 1, 2, 3 }, .nr_char_frames = 4,
		.particle_ids = { 8, 9, 10, 11, 12, 13, 14, 15 }, .nr_particles = 8,
		.logo_id = 45,
	},
	/* 1: Summer (shimmering ocean + swimming Alice) */
	{
		.bg = 30, .bg_alt = 31,
		.char_frames = { 4, 5, 6, 7 }, .nr_char_frames = 4,
		.particle_ids = { 0 }, .nr_particles = 0,
		.logo_id = 45,
	},
	/* 2: Autumn (forest path + shrine-maiden Alice + falling leaves) */
	{
		.bg = 22, .bg_alt = -1,
		.char_frames = { 18, 19, 20, 21 }, .nr_char_frames = 4,
		.particle_ids = { 33, 34, 38, 39, 40, 41 }, .nr_particles = 6,
		.logo_id = 45,
	},
	/* 3: Winter (snowfield + winter-coat Alice + snowflakes) */
	{
		.bg = 28, .bg_alt = -1,
		.char_frames = { 24, 25, 26, 27 }, .nr_char_frames = 4,
		.particle_ids = { 32, 43 }, .nr_particles = 2,
		.logo_id = 45,
	},
};

struct logo_particle {
	float x;
	float y;
	float vx;
	float vy;
	float sway_amp;
	float sway_phase;
	float scale;
	int tex_idx;
};

static int logo_select_season(int type)
{
	if (type >= 1 && type <= 4)
		return type - 1;
	time_t now = time(NULL);
	struct tm *tm_now = localtime(&now);
	if (!tm_now)
		return 0;
	int mon = tm_now->tm_mon + 1; /* 1..12 */
	if (mon >= 3 && mon <= 5) return 0; /* Spring */
	if (mon >= 6 && mon <= 8) return 1; /* Summer */
	if (mon >= 9 && mon <= 11) return 2; /* Autumn */
	return 3; /* Winter */
}

static bool logo_load_tex(struct archive *ar, int no, Texture *dst)
{
	memset(dst, 0, sizeof(*dst));
	if (no < 0)
		return false;
	struct cg *cg = cg_load(ar, no);
	if (!cg || cg->metrics.w <= 0 || cg->metrics.h <= 0 || !cg->pixels) {
		if (cg)
			cg_free(cg);
		return false;
	}
	gfx_init_texture_with_cg(dst, cg);
	gfx_texture_set_backup_priority(dst, GFX_TEX_BACKUP_CACHE);
	cg_free(cg);
	return dst->handle != 0;
}

static bool logo_skip_input_down(void)
{
	return key_is_down(VK_LBUTTON) || key_is_down(VK_RBUTTON) ||
		key_is_down(VK_RETURN) || key_is_down(VK_SPACE) ||
		key_is_down(VK_ESCAPE);
}

static void AliceLogo_Fini(void)
{
	memset(logo_waves, 0, sizeof(logo_waves));
}

static int AliceLogo_Init(possibly_unused void *imainsystem)
{
	AliceLogo_Fini();
	return 1;
}

static void AliceLogo_SetWaveNum(int n, int wave)
{
	if (n >= 0 && n < ALICELOGO_MAX_WAVES)
		logo_waves[n] = wave;
}

static void AliceLogo_Run(int type, int loop_flag)
{
	char *path = gamedir_path_icase("AliceLogo.alk");
	if (!path)
		return;
	int error = ARCHIVE_SUCCESS;
	struct alk_archive *alk = alk_open(path, 0, &error);
	free(path);
	if (!alk || alk->nr_files <= 0) {
		if (alk)
			archive_free(&alk->ar);
		return;
	}

	int season = logo_select_season(type);
	const struct logo_season_spec *spec = &logo_seasons[season];

	Texture bg_tex = {0}, bg_alt_tex = {0}, logo_tex = {0};
	Texture char_tex[ALICELOGO_MAX_CHAR_FRAMES];
	Texture part_tex[ALICELOGO_MAX_PARTICLE_TEX];
	memset(char_tex, 0, sizeof(char_tex));
	memset(part_tex, 0, sizeof(part_tex));

	bool has_bg = logo_load_tex(&alk->ar, spec->bg, &bg_tex);
	bool has_bg_alt = (spec->bg_alt >= 0) && logo_load_tex(&alk->ar, spec->bg_alt, &bg_alt_tex);
	bool has_logo = logo_load_tex(&alk->ar, spec->logo_id, &logo_tex);

	int nr_char = 0;
	for (int i = 0; i < spec->nr_char_frames; i++) {
		if (logo_load_tex(&alk->ar, spec->char_frames[i], &char_tex[nr_char]))
			nr_char++;
	}
	int nr_part_tex = 0;
	for (int i = 0; i < spec->nr_particles; i++) {
		if (logo_load_tex(&alk->ar, spec->particle_ids[i], &part_tex[nr_part_tex]))
			nr_part_tex++;
	}

	/* Fallback for non-standard AliceLogo.alk layouts: find any valid CG frame. */
	if (!has_bg && !has_logo && nr_char == 0) {
		for (int i = alk->nr_files - 1; i >= 0; i--) {
			if (logo_load_tex(&alk->ar, i, &bg_tex)) {
				has_bg = true;
				break;
			}
		}
	}
	archive_free(&alk->ar);

	if (!has_bg && !has_logo && nr_char == 0)
		return;

	struct logo_particle particles[ALICELOGO_NR_PARTICLES];
	if (nr_part_tex > 0) {
		uint32_t rng = 0x5A17C3u ^ ((uint32_t)season * 0x9E3779B9u);
		for (int i = 0; i < ALICELOGO_NR_PARTICLES; i++) {
			rng = rng * 1664525u + 1013904223u;
			float r0 = (float)((rng >> 8) & 0xFFFFu) / 65535.0f;
			rng = rng * 1664525u + 1013904223u;
			float r1 = (float)((rng >> 8) & 0xFFFFu) / 65535.0f;
			rng = rng * 1664525u + 1013904223u;
			float r2 = (float)((rng >> 8) & 0xFFFFu) / 65535.0f;
			particles[i].x = r0 * 640.0f;
			particles[i].y = r1 * 480.0f;
			particles[i].vx = (season == 3) ? (-12.0f + r2 * 24.0f) : (-35.0f - r2 * 30.0f);
			particles[i].vy = (season == 3) ? (45.0f + r2 * 40.0f) : (65.0f + r2 * 55.0f);
			particles[i].sway_amp = 10.0f + r0 * 18.0f;
			particles[i].sway_phase = r1 * 6.283185f;
			particles[i].scale = 0.45f + r2 * 0.45f;
			particles[i].tex_idx = i % nr_part_tex;
		}
	}

	int wav_ch = -1;
	int wave_no = logo_waves[season] > 0 ? logo_waves[season] : logo_waves[0];
	if (wave_no > 0 && wav_exists(wave_no)) {
		int ch = wav_get_unused_channel();
		if (ch >= 0 && wav_prepare(ch, wave_no)) {
			wav_set_loop_count(ch, loop_flag ? 0 : 1);
			if (wav_play(ch))
				wav_ch = ch;
			else
				wav_unprepare(ch);
		}
	}

	handle_events();
	bool skip_armed = !logo_skip_input_down();
	uint64_t elapsed_ms = 0;
	uint32_t last_tick = SDL_GetTicks();

	for (;;) {
		if (!loop_flag && elapsed_ms >= ALICELOGO_DURATION_MS)
			break;

		Texture *screen = gfx_main_surface();
		if (screen && screen->w > 0 && screen->h > 0) {
			float sx = (float)screen->w / 640.0f;
			float sy = (float)screen->h / 480.0f;
			float t_sec = (float)elapsed_ms * 0.001f;

			if (has_bg) {
				gfx_copy_stretch(screen, 0, 0, screen->w, screen->h,
					&bg_tex, 0, 0, bg_tex.w, bg_tex.h);
				if (has_bg_alt) {
					int shimmer = (int)lroundf((0.5f - 0.5f * cosf(t_sec * 3.14159f)) * 180.0f);
					if (shimmer > 0) {
						gfx_copy_stretch_blend(screen, 0, 0, screen->w, screen->h,
							&bg_alt_tex, 0, 0, bg_alt_tex.w, bg_alt_tex.h, shimmer);
					}
				}
			} else {
				gfx_fill(screen, 0, 0, screen->w, screen->h, 0, 0, 0);
			}

			if (nr_part_tex > 0) {
				for (int i = 0; i < ALICELOGO_NR_PARTICLES; i++) {
					struct logo_particle *p = &particles[i];
					Texture *pt = &part_tex[p->tex_idx];
					float px = fmodf(p->x + p->vx * t_sec + sinf(t_sec * 2.2f + p->sway_phase) * p->sway_amp, 720.0f);
					if (px < -80.0f) px += 720.0f;
					float py = fmodf(p->y + p->vy * t_sec, 560.0f) - 40.0f;
					int dw = (int)lroundf((float)pt->w * p->scale * sx);
					int dh = (int)lroundf((float)pt->h * p->scale * sy);
					if (dw > 0 && dh > 0) {
						gfx_copy_stretch_blend_amap_alpha(screen,
							(int)lroundf(px * sx) - dw / 2,
							(int)lroundf(py * sy) - dh / 2,
							dw, dh, pt, 0, 0, pt->w, pt->h, 225);
					}
				}
			}

			if (nr_char > 0) {
				int frame = (int)((elapsed_ms / 160u) % (uint64_t)nr_char);
				int bob_y = (int)lroundf(sinf(t_sec * 4.0f) * 4.0f * sy);
				Texture *ct = &char_tex[frame];
				gfx_copy_stretch_blend_amap_alpha(screen, 0, bob_y, screen->w, screen->h,
					ct, 0, 0, ct->w, ct->h, 255);
			}

			if (has_logo && elapsed_ms >= ALICELOGO_LOGO_START_MS) {
				uint64_t dt_logo = elapsed_ms - ALICELOGO_LOGO_START_MS;
				int la = dt_logo >= ALICELOGO_LOGO_FADE_MS ? 255
					: (int)((dt_logo * 255u) / ALICELOGO_LOGO_FADE_MS);
				if (la > 0) {
					gfx_copy_stretch_blend_amap_alpha(screen, 0, 0, screen->w, screen->h,
						&logo_tex, 0, 0, logo_tex.w, logo_tex.h, la);
				}
			}

			int black_a = 0;
			if (elapsed_ms < ALICELOGO_FADE_IN_MS) {
				black_a = 255 - (int)((elapsed_ms * 255u) / ALICELOGO_FADE_IN_MS);
			} else if (!loop_flag && elapsed_ms > ALICELOGO_DURATION_MS - ALICELOGO_FADE_OUT_MS) {
				uint64_t dt_out = elapsed_ms - (ALICELOGO_DURATION_MS - ALICELOGO_FADE_OUT_MS);
				black_a = (int)((dt_out * 255u) / ALICELOGO_FADE_OUT_MS);
				if (black_a > 255) black_a = 255;
			}
			if (black_a > 0)
				gfx_fill_alpha_color(screen, 0, 0, screen->w, screen->h, 0, 0, 0, black_a);

			gfx_swap();
		}

		audio_update();
		handle_events();
		if (vm_reset_requested() || input_is_force_quit_requested())
			break;

		bool down = logo_skip_input_down();
		if (!skip_armed) {
			if (!down)
				skip_armed = true;
		} else if (down) {
			break;
		}

		vm_sleep(16);
		uint32_t now = SDL_GetTicks();
		uint32_t dt = now - last_tick;
		last_tick = now;
		if (dt > ALICELOGO_MAX_DT_MS)
			dt = ALICELOGO_MAX_DT_MS;
		elapsed_ms += dt;
	}

	if (!vm_reset_requested() && !input_is_force_quit_requested()) {
		Texture *screen = gfx_main_surface();
		if (screen && screen->w > 0 && screen->h > 0) {
			gfx_fill(screen, 0, 0, screen->w, screen->h, 0, 0, 0);
			gfx_swap();
		}
	}
	if (wav_ch >= 0) {
		wav_stop(wav_ch);
		wav_unprepare(wav_ch);
	}
	if (has_bg) gfx_delete_texture(&bg_tex);
	if (has_bg_alt) gfx_delete_texture(&bg_alt_tex);
	if (has_logo) gfx_delete_texture(&logo_tex);
	for (int i = 0; i < nr_char; i++)
		gfx_delete_texture(&char_tex[i]);
	for (int i = 0; i < nr_part_tex; i++)
		gfx_delete_texture(&part_tex[i]);
}

HLL_LIBRARY(AliceLogo,
	    HLL_EXPORT(_ModuleFini, AliceLogo_Fini),
	    HLL_EXPORT(Init, AliceLogo_Init),
	    HLL_EXPORT(SetWaveNum, AliceLogo_SetWaveNum),
	    HLL_EXPORT(Run, AliceLogo_Run));
