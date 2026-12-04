/* Native PC AliceSoft PartsEngine binary save format loader (Rance 03 / System 4.2-4.3).
 *
 * Included by save.c. Supports zlib-compressed binary PartsScene (Load / LoadBackScene)
 * and single-part (LoadParts) buffers written by Windows PartsEngine.dll / Rance03.exe
 * (versions 1..7), converting them into xsystem4's live parts_current context.
 */

#include <limits.h>
#include <math.h>
#include <stdint.h>
#include "system4/cg.h"
#include "system4/little_endian.h"

#define NATIVE_PE_MAX_UNCOMP_SIZE (64u * 1024u * 1024u)
#define NATIVE_PE_MAX_VERSION 7
#define NATIVE_PE_MAX_COUNT 1000000

struct native_pe_reader {
	const uint8_t *data;
	size_t size;
	size_t pos;
	int version;
	bool error;
};

static uint8_t npe_read_u8(struct native_pe_reader *r)
{
	if (r->error || r->pos >= r->size) {
		r->error = true;
		return 0;
	}
	return r->data[r->pos++];
}

static bool npe_read_bool(struct native_pe_reader *r)
{
	return npe_read_u8(r) == 1;
}

static int32_t npe_read_i32(struct native_pe_reader *r)
{
	if (r->error || r->size - r->pos < 4) {
		r->error = true;
		return 0;
	}
	int32_t v = (int32_t)LittleEndian_getDW(r->data, r->pos);
	r->pos += 4;
	return v;
}

static float npe_read_f32(struct native_pe_reader *r)
{
	union { int32_t i; float f; } u = { .i = npe_read_i32(r) };
	return u.f;
}

static struct string *npe_read_cstr(struct native_pe_reader *r)
{
	if (r->error || r->pos >= r->size) {
		r->error = true;
		return string_ref(&EMPTY_STRING);
	}
	const uint8_t *start = r->data + r->pos;
	const uint8_t *end = memchr(start, 0, r->size - r->pos);
	if (!end) {
		r->error = true;
		return string_ref(&EMPTY_STRING);
	}
	size_t len = (size_t)(end - start);
	r->pos += len + 1;
	if (!len)
		return string_ref(&EMPTY_STRING);
	return make_string((const char *)start, len);
}

static struct string *npe_read_sound_name(struct native_pe_reader *r)
{
	if (r->version >= 3)
		return npe_read_cstr(r);
	int32_t no = npe_read_i32(r);
	if (r->error || no == 0)
		return string_ref(&EMPTY_STRING);
	char buf[32];
	int len = snprintf(buf, sizeof(buf), "%05d", no);
	return make_string(buf, len > 0 ? (size_t)len : 0);
}

static bool npe_skip_i32_vec(struct native_pe_reader *r)
{
	int32_t count = npe_read_i32(r);
	if (r->error || count < 0 || count > NATIVE_PE_MAX_COUNT
			|| (size_t)count > (r->size - r->pos) / 4) {
		r->error = true;
		return false;
	}
	r->pos += (size_t)count * 4;
	return true;
}

enum npe_motion_val_kind {
	NPE_MVAL_INT,
	NPE_MVAL_FLOAT,
	NPE_MVAL_SOUND,
};

struct npe_motion_item {
	struct string *extra;
	struct string *curve;
	int32_t bi, ei;
	float bf, ef;
	int32_t begin_time;
	int32_t end_time;
};

struct npe_motion_vec {
	struct npe_motion_item *items;
	int count;
};

static void npe_motion_vec_free(struct npe_motion_vec *v)
{
	if (!v || !v->items)
		return;
	for (int i = 0; i < v->count; i++) {
		free_string(v->items[i].extra);
		free_string(v->items[i].curve);
	}
	free(v->items);
	v->items = NULL;
	v->count = 0;
}

static bool npe_read_motion_list(struct native_pe_reader *r, enum npe_motion_val_kind kind,
		struct npe_motion_vec *out_cur)
{
	if (out_cur) {
		out_cur->items = NULL;
		out_cur->count = 0;
	}
	int32_t cur_cnt = npe_read_i32(r);
	if (r->error || cur_cnt < 0 || cur_cnt > NATIVE_PE_MAX_COUNT
			|| (size_t)cur_cnt > (r->size - r->pos) / 12) {
		r->error = true;
		return false;
	}
	if (out_cur && cur_cnt > 0) {
		out_cur->items = xcalloc((size_t)cur_cnt, sizeof(*out_cur->items));
		out_cur->count = cur_cnt;
	}
	for (int32_t i = 0; i < cur_cnt; i++) {
		struct string *extra = npe_read_cstr(r);
		struct string *curve = npe_read_cstr(r);
		int32_t bi = 0, ei = 0;
		float bf = 0.0f, ef = 0.0f;
		if (kind == NPE_MVAL_INT) {
			bi = npe_read_i32(r);
			ei = npe_read_i32(r);
		} else if (kind == NPE_MVAL_FLOAT) {
			bf = npe_read_f32(r);
			ef = npe_read_f32(r);
		} else {
			struct string *bs = npe_read_sound_name(r);
			struct string *es = npe_read_sound_name(r);
			free_string(bs);
			free_string(es);
		}
		int32_t bt = npe_read_i32(r);
		int32_t et = npe_read_i32(r);
		if (r->error) {
			free_string(extra);
			free_string(curve);
			npe_motion_vec_free(out_cur);
			return false;
		}
		if (out_cur) {
			out_cur->items[i] = (struct npe_motion_item) {
				.extra = extra,
				.curve = curve,
				.bi = bi, .ei = ei,
				.bf = bf, .ef = ef,
				.begin_time = bt,
				.end_time = et,
			};
		} else {
			free_string(extra);
			free_string(curve);
		}
	}

	int32_t paused_depth = npe_read_i32(r);
	if (r->error || paused_depth < 0 || paused_depth > 10000) {
		r->error = true;
		npe_motion_vec_free(out_cur);
		return false;
	}
	for (int32_t d = 0; d < paused_depth; d++) {
		int32_t cnt = npe_read_i32(r);
		if (r->error || cnt < 0 || cnt > NATIVE_PE_MAX_COUNT) {
			r->error = true;
			npe_motion_vec_free(out_cur);
			return false;
		}
		for (int32_t i = 0; i < cnt; i++) {
			struct string *extra = npe_read_cstr(r);
			struct string *curve = npe_read_cstr(r);
			free_string(extra);
			free_string(curve);
			if (kind == NPE_MVAL_INT) {
				(void)npe_read_i32(r);
				(void)npe_read_i32(r);
			} else if (kind == NPE_MVAL_FLOAT) {
				(void)npe_read_f32(r);
				(void)npe_read_f32(r);
			} else {
				struct string *bs = npe_read_sound_name(r);
				struct string *es = npe_read_sound_name(r);
				free_string(bs);
				free_string(es);
			}
			(void)npe_read_i32(r);
			(void)npe_read_i32(r);
			if (r->error) {
				npe_motion_vec_free(out_cur);
				return false;
			}
		}
	}
	return true;
}

static uint8_t npe_clamp_u8(int32_t v)
{
	if (v < 0) return 0;
	if (v > 255) return 255;
	return (uint8_t)v;
}

static int npe_float_to_int(float f)
{
	if (!isfinite(f))
		return 0;
	if (f < -1000000.0f)
		return -1000000;
	if (f > 1000000.0f)
		return 1000000;
	return (int)f;
}

/* Native CCharSpriteProperty writes B, G, R and puts edge_weight BEFORE edge_B, edge_G, edge_R. */
static bool npe_read_char_prop_bgr(struct native_pe_reader *r, struct text_style *ts)
{
	int32_t face = npe_read_i32(r);
	int32_t size = npe_read_i32(r);
	int32_t b = npe_read_i32(r);
	int32_t g = npe_read_i32(r);
	int32_t red = npe_read_i32(r);
	float bold = npe_read_f32(r);
	float edge = npe_read_f32(r);
	int32_t eb = npe_read_i32(r);
	int32_t eg = npe_read_i32(r);
	int32_t er = npe_read_i32(r);
	if (r->error)
		return false;
	if (ts) {
		memset(ts, 0, sizeof(*ts));
		ts->face = (unsigned)max(0, face);
		ts->size = (float)size;
		ts->bold_width = isfinite(bold) ? bold : 0.0f;
		ts->weight = (isfinite(bold) && bold > 0.0f)
			? (unsigned)(min(bold, 1000.0f) * 1000.0f) : 0u;
		ts->color = (SDL_Color) { npe_clamp_u8(red), npe_clamp_u8(g), npe_clamp_u8(b), 255 };
		ts->edge_color = (SDL_Color) { npe_clamp_u8(er), npe_clamp_u8(eg), npe_clamp_u8(eb), 255 };
		text_style_set_edge_width(ts, edge);
		ts->scale_x = 1.0f;
		ts->space_scale_x = 1.0f;
	}
	return true;
}

static bool npe_read_text_deco_bgr(struct native_pe_reader *r, struct text_style *ts,
		int *char_space_out, int *line_space_out)
{
	if (!npe_read_char_prop_bgr(r, ts))
		return false;
	int32_t char_space = npe_read_i32(r);
	int32_t line_space = npe_read_i32(r);
	if (r->error)
		return false;
	if (ts)
		ts->font_spacing = (float)char_space;
	if (char_space_out)
		*char_space_out = char_space;
	if (line_space_out)
		*line_space_out = line_space;
	return true;
}

static bool npe_read_surface_area(struct native_pe_reader *r, Rectangle *out)
{
	int32_t x = npe_read_i32(r);
	int32_t y = npe_read_i32(r);
	int32_t w = npe_read_i32(r);
	int32_t h = npe_read_i32(r);
	if (r->error)
		return false;
	if (out)
		*out = (Rectangle) { x, y, w, h };
	return true;
}

static void npe_apply_surface_area(struct parts *parts, struct parts_common *common, Rectangle area)
{
	if (area.x || area.y || area.w || area.h)
		parts_set_surface_area(parts, common, area.x, area.y, area.w, area.h);
}

static void npe_cp_op_free(struct parts_cp_op *op)
{
	if (!op)
		return;
	switch (op->type) {
	case PARTS_CP_CG:
	case PARTS_CP_BLEND_CG:
		if (op->cg.name)
			free_string(op->cg.name);
		break;
	case PARTS_CP_DRAW_CUT_CG:
	case PARTS_CP_COPY_CUT_CG:
	case PARTS_CP_ALPHA_BLEND_CUT_CG:
	case PARTS_CP_ONLY_ALPHA_CUT_CG:
		if (op->cut_cg.cg_name)
			free_string(op->cut_cg.cg_name);
		break;
	case PARTS_CP_DRAW_TEXT:
	case PARTS_CP_COPY_TEXT:
	case PARTS_CP_ALPHA_BLEND_TEXT:
	case PARTS_CP_ONLY_ALPHA_TEXT:
		if (op->text.text)
			free_string(op->text.text);
		break;
	default:
		break;
	}
}

static bool npe_read_cproc(struct native_pe_reader *r, struct parts *parts,
		struct parts_state *state, bool apply)
{
	int32_t op_cnt = npe_read_i32(r);
	if (r->error || op_cnt < 0 || op_cnt > NATIVE_PE_MAX_COUNT) {
		r->error = true;
		return false;
	}
	struct parts_construction_process *cproc = NULL;
	if (apply) {
		parts_state_reset(state, PARTS_CONSTRUCTION_PROCESS);
		cproc = &state->cproc;
	}
	for (int32_t i = 0; i < op_cnt; i++) {
		int32_t op_id = npe_read_i32(r);
		if (r->error)
			return false;
		struct parts_cp_op *op = apply ? xcalloc(1, sizeof(*op)) : NULL;
		switch (op_id) {
		case 0: /* Create */
		case 1: /* CreatePixelOnly */ {
			int32_t w = npe_read_i32(r);
			int32_t h = npe_read_i32(r);
			if (op) {
				op->type = op_id == 0 ? PARTS_CP_CREATE : PARTS_CP_CREATE_PIXEL_ONLY;
				op->create = (struct parts_cp_create) { .w = w, .h = h };
			}
			break;
		}
		case 2: /* CreateCG */ {
			struct string *cg = npe_read_cstr(r);
			if (op) {
				op->type = PARTS_CP_CG;
				op->cg = (struct parts_cp_cg) { .name = cg, .x = 0, .y = 0 };
			} else {
				free_string(cg);
			}
			break;
		}
		case 3:  /* Fill */
		case 10: /* DrawRect */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
			if (op) {
				op->type = op_id == 3 ? PARTS_CP_FILL : PARTS_CP_DRAW_RECT;
				op->fill = (struct parts_cp_fill) {
					.x = x, .y = y, .w = w, .h = h,
					.r = cr, .g = cg, .b = cb, .a = 255
				};
			}
			break;
		}
		case 4: /* FillAlphaColor */
		case 6: /* FillWithAlpha */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
			int32_t ca = npe_read_i32(r);
			if (op) {
				op->type = op_id == 4 ? PARTS_CP_FILL_ALPHA_COLOR : PARTS_CP_FILL_WITH_ALPHA;
				op->fill = (struct parts_cp_fill) {
					.x = x, .y = y, .w = w, .h = h,
					.r = cr, .g = cg, .b = cb, .a = ca
				};
			}
			break;
		}
		case 5: /* FillAMap */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			int32_t ca = npe_read_i32(r);
			if (op) {
				op->type = PARTS_CP_FILL_AMAP;
				op->fill = (struct parts_cp_fill) { .x = x, .y = y, .w = w, .h = h, .a = ca };
			}
			break;
		}
		case 7: /* DrawText */
		case 8: /* CopyText */ {
			/* ConstructionProcess text ops store RGB and edge_weight AFTER edge_RGB. */
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			struct string *txt = npe_read_cstr(r);
			int32_t face = npe_read_i32(r), size = npe_read_i32(r);
			int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
			float bold = npe_read_f32(r);
			int32_t er = npe_read_i32(r), eg = npe_read_i32(r), eb = npe_read_i32(r);
			float edge = npe_read_f32(r);
			int32_t char_sp = npe_read_i32(r), line_sp = npe_read_i32(r);
			if (op) {
				op->type = op_id == 7 ? PARTS_CP_DRAW_TEXT : PARTS_CP_COPY_TEXT;
				op->text = (struct parts_cp_text) {
					.text = txt,
					.x = x,
					.y = y,
					.line_space = line_sp,
					.style = {
						.face = (unsigned)max(0, face),
						.size = (float)size,
						.bold_width = bold,
						.weight = 0,
						.edge_left = edge,
						.edge_up = edge,
						.edge_right = edge,
						.edge_down = edge,
						.color = { npe_clamp_u8(cr), npe_clamp_u8(cg), npe_clamp_u8(cb), 255 },
						.edge_color = { npe_clamp_u8(er), npe_clamp_u8(eg), npe_clamp_u8(eb), 255 },
						.scale_x = 1.0f,
						.space_scale_x = 1.0f,
						.font_spacing = (float)char_sp,
					}
				};
			} else {
				free_string(txt);
			}
			break;
		}
		case 9: /* FillGradationHorizon */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			int32_t tr = npe_read_i32(r), tg = npe_read_i32(r), tb = npe_read_i32(r);
			int32_t br = npe_read_i32(r), bg = npe_read_i32(r), bb = npe_read_i32(r);
			if (op) {
				op->type = PARTS_CP_FILL_GRADATION_HORIZON;
				op->fill = (struct parts_cp_fill) {
					.x = x, .y = y, .w = w, .h = h,
					.r = tr, .g = tg, .b = tb, .a = 255,
					.r2 = br, .g2 = bg, .b2 = bb, .a2 = 255,
				};
			}
			break;
		}
		case 11: /* DrawCutCG */
		case 12: /* CopyCutCG */
		case 13: /* StretchDrawCutCG */
		case 14: /* StretchCopyCutCG */
		case 19: /* AlphaBlendCutCG */
		case 20: /* StretchAlphaBlendCutCG */
		case 21: /* OnlyAlphaCutCG */
		case 22: /* StretchOnlyAlphaCutCG */ {
			/* Wire order has SRC rect before DEST rect (opposite of HLL args). */
			struct string *cg = npe_read_cstr(r);
			int32_t sx = npe_read_i32(r), sy = npe_read_i32(r);
			int32_t sw = npe_read_i32(r), sh = npe_read_i32(r);
			int32_t dx = npe_read_i32(r), dy = npe_read_i32(r);
			int32_t dw = npe_read_i32(r), dh = npe_read_i32(r);
			int32_t interp = npe_read_i32(r);
			if (op) {
				bool scale = (op_id == 13 || op_id == 14 || op_id == 20 || op_id == 22);
				enum parts_cp_op_type t = PARTS_CP_DRAW_CUT_CG;
				if (op_id == 12 || op_id == 14) t = PARTS_CP_COPY_CUT_CG;
				else if (op_id == 19 || op_id == 20) t = PARTS_CP_ALPHA_BLEND_CUT_CG;
				else if (op_id == 21 || op_id == 22) t = PARTS_CP_ONLY_ALPHA_CUT_CG;
				op->type = t;
				op->cut_cg = (struct parts_cp_cut_cg) {
					.cg_name = cg,
					.dx = dx, .dy = dy, .dw = dw, .dh = dh,
					.sx = sx, .sy = sy, .sw = sw, .sh = sh,
					.interp_type = interp,
					.scale = scale,
				};
			} else {
				free_string(cg);
			}
			break;
		}
		case 15: /* GrayFilter */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			bool full = npe_read_bool(r);
			if (op) {
				op->type = PARTS_CP_GRAY_FILTER;
				op->filter = (struct parts_cp_filter) { .x = x, .y = y, .w = w, .h = h, .full_size = full };
			}
			break;
		}
		case 16: /* AddFilter */
		case 17: /* MulFilter */ {
			int32_t x = npe_read_i32(r), y = npe_read_i32(r);
			int32_t w = npe_read_i32(r), h = npe_read_i32(r);
			int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
			bool full = npe_read_bool(r);
			if (op) {
				op->type = op_id == 16 ? PARTS_CP_ADD_FILTER : PARTS_CP_MUL_FILTER;
				op->filter = (struct parts_cp_filter) {
					.x = x, .y = y, .w = w, .h = h,
					.r = cr, .g = cg, .b = cb, .full_size = full
				};
			}
			break;
		}
		case 18: /* DrawLine */ {
			int32_t x0 = npe_read_i32(r), y0 = npe_read_i32(r);
			int32_t x1 = npe_read_i32(r), y1 = npe_read_i32(r);
			int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
			int32_t ca = npe_read_i32(r);
			if (op) {
				op->type = PARTS_CP_DRAW_LINE;
				op->line = (struct parts_cp_line) {
					.x0 = x0, .y0 = y0, .x1 = x1, .y1 = y1,
					.r = cr, .g = cg, .b = cb, .a = ca
				};
			}
			break;
		}
		default:
			free(op);
			r->error = true;
			return false;
		}
		if (r->error) {
			if (op) {
				npe_cp_op_free(op);
				free(op);
			}
			return false;
		}
		if (op)
			parts_add_cp_op(cproc, op);
	}

	Rectangle area;
	if (!npe_read_surface_area(r, &area))
		return false;
	if (apply && cproc) {
		parts_build_construction_process(parts, cproc);
		npe_apply_surface_area(parts, &cproc->common, area);
	}
	return true;
}

static bool npe_read_ll_sprite(struct native_pe_reader *r, struct parts *parts,
		struct parts_state *state, bool apply)
{
	int32_t stype = npe_read_i32(r);
	if (r->error)
		return false;

	switch (stype) {
	case 12: /* CLoopCGSprite */ {
		struct string *cg_name = npe_read_cstr(r);
		int32_t start_no = npe_read_i32(r);
		int32_t nr_frames = npe_read_i32(r);
		int32_t frame_time = npe_read_i32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(cg_name);
			return false;
		}
		if (apply) {
			parts_state_reset(state, PARTS_ANIMATION);
			if (cg_name->size > 0)
				parts_animation_set_cg(parts, &state->anim, cg_name, start_no, nr_frames, frame_time);
			npe_apply_surface_area(parts, &state->anim.common, area);
		}
		free_string(cg_name);
		return true;
	}
	case 13: /* CTextSprite */ {
		struct text_style ts, ruby_ts;
		int char_space = 0, line_space = 0, ruby_char_space = 0, ruby_line_space = 0;
		if (!npe_read_text_deco_bgr(r, &ts, &char_space, &line_space)
				|| !npe_read_text_deco_bgr(r, &ruby_ts, &ruby_char_space, &ruby_line_space))
			return false;
		(void)char_space;
		(void)ruby_line_space;
		bool count_return = npe_read_bool(r);
		(void)npe_read_i32(r); /* elapsed_time */
		int32_t show_time = npe_read_i32(r);
		int32_t text_pos = npe_read_i32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area))
			return false;
		int32_t hl_cnt = npe_read_i32(r);
		if (r->error || hl_cnt < 0 || hl_cnt > NATIVE_PE_MAX_COUNT
				|| (size_t)hl_cnt > (r->size - r->pos) / 20) {
			r->error = true;
			return false;
		}
		r->pos += (size_t)hl_cnt * 20;
		struct string *txt = npe_read_cstr(r);
		bool enable_tag = npe_read_bool(r);
		(void)npe_read_bool(r); /* enable_dash_join */
		if (r->error) {
			free_string(txt);
			return false;
		}
		if (apply) {
			parts_state_reset(state, PARTS_TEXT);
			state->text.ts = ts;
			state->text.ruby_ts = ruby_ts;
			state->text.line_space = line_space;
			state->text.ruby_char_space = ruby_char_space;
			state->text.count_return = count_return;
			state->text.show_time = show_time;
			state->text.text_pos = text_pos;
			state->text.enable_tag = enable_tag;
			if (txt->size > 0)
				parts_text_append(parts, &state->text, txt);
			npe_apply_surface_area(parts, &state->text.common, area);
		}
		free_string(txt);
		return true;
	}
	case 14: /* CHGaugeSprite */
	case 15: /* CVGaugeSprite */ {
		struct string *cg_name = npe_read_cstr(r);
		float num = npe_read_f32(r);
		float den = npe_read_f32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(cg_name);
			return false;
		}
		if (apply) {
			parts_state_reset(state, stype == 14 ? PARTS_HGAUGE : PARTS_VGAUGE);
			if (cg_name->size > 0)
				parts_gauge_set_cg(parts, &state->gauge, cg_name);
			state->gauge.numerator = num;
			state->gauge.denominator = den;
			float rate = den != 0.0f ? num / den : 0.0f;
			if (stype == 14)
				parts_hgauge_set_rate(parts, &state->gauge, rate);
			else
				parts_vgauge_set_rate(parts, &state->gauge, rate);
			npe_apply_surface_area(parts, &state->gauge.common, area);
		}
		free_string(cg_name);
		return true;
	}
	case 16: /* CNumeralSprite */ {
		struct string *cg_name = npe_read_cstr(r);
		int32_t show_type = npe_read_i32(r);
		if (r->error || show_type < 0 || show_type > 2) {
			free_string(cg_name);
			r->error = true;
			return false;
		}
		int32_t wcnt = npe_read_i32(r);
		if (r->error || wcnt < 0 || wcnt > 1024 || (size_t)wcnt > (r->size - r->pos) / 4) {
			free_string(cg_name);
			r->error = true;
			return false;
		}
		int widths[12] = {0};
		for (int32_t i = 0; i < wcnt; i++) {
			int32_t w = npe_read_i32(r);
			if (i < 12)
				widths[i] = w;
		}
		int32_t number = npe_read_i32(r);
		bool show_comma = npe_read_bool(r);
		int32_t space = npe_read_i32(r);
		struct text_style ts;
		if (!npe_read_char_prop_bgr(r, &ts)) {
			free_string(cg_name);
			return false;
		}
		bool full_pitch = npe_read_bool(r);
		int32_t length = npe_read_i32(r);
		bool show_padding = npe_read_bool(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(cg_name);
			return false;
		}
		if (apply) {
			parts_state_reset(state, PARTS_NUMERAL);
			struct parts_numeral *n = &state->num;
			n->show_type = show_type;
			n->show_comma = show_comma;
			n->space = space;
			n->ts = ts;
			n->full_pitch = full_pitch;
			n->length = max(0, length);
			n->show_padding = show_padding;
			if (n->cg_name)
				free_string(n->cg_name);
			n->cg_name = string_dup(cg_name);
			if (show_type == 1 && cg_name->size > 0) {
				n->font_no = parts_load_numeral_font_combined_by_name(cg_name, widths);
			} else if (show_type == 0 && cg_name->size > 0) {
				n->font_no = parts_load_numeral_font_separate_string(cg_name);
			} else {
				n->font_no = -1;
			}
			parts_numeral_set_number(parts, n, number);
			npe_apply_surface_area(parts, &n->common, area);
		}
		free_string(cg_name);
		return true;
	}
	case 17: /* CRectangleDetectionSprite */ {
		bool custom = npe_read_bool(r);
		float pts[8];
		for (int i = 0; i < 8; i++)
			pts[i] = npe_read_f32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area))
			return false;
		if (apply) {
			parts_state_reset(state, PARTS_RECT_DETECTION);
			state->rect.custom = custom;
			state->rect.is_cg_detection = false;
			int min_x = 0, max_x = 0, min_y = 0, max_y = 0;
			for (int i = 0; i < 4; i++) {
				int px = npe_float_to_int(pts[i * 2 + 0]);
				int py = npe_float_to_int(pts[i * 2 + 1]);
				state->rect.points[i] = (Point) { px, py };
				if (i == 0) {
					min_x = max_x = px;
					min_y = max_y = py;
				} else {
					if (px < min_x) min_x = px;
					if (px > max_x) max_x = px;
					if (py < min_y) min_y = py;
					if (py > max_y) max_y = py;
				}
			}
			parts_set_dims(parts, &state->rect.common, max_x - min_x, max_y - min_y);
			npe_apply_surface_area(parts, &state->rect.common, area);
		}
		return true;
	}
	case 18: /* CConstructionSprite */
		return npe_read_cproc(r, parts, state, apply);
	case 19: /* CCGDetectionSprite */ {
		struct string *cg_name = npe_read_cstr(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(cg_name);
			return false;
		}
		if (apply) {
			parts_state_reset(state, PARTS_RECT_DETECTION);
			state->rect.custom = false;
			state->rect.is_cg_detection = true;
			if (state->rect.cg_name)
				free_string(state->rect.cg_name);
			state->rect.cg_name = string_dup(cg_name);
			if (cg_name->size > 0) {
				int cg_no = 0;
				struct cg *cg = asset_cg_load_by_name(cg_name->text, &cg_no);
				if (cg) {
					parts_common_set_alpha_from_cg(&state->rect.common, cg);
					parts_set_dims(parts, &state->rect.common, cg->metrics.w, cg->metrics.h);
					cg_free(cg);
				}
			}
			npe_apply_surface_area(parts, &state->rect.common, area);
		}
		free_string(cg_name);
		return true;
	}
	case 20: /* CFlatSprite */ {
		struct string *flat_name = npe_read_cstr(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(flat_name);
			return false;
		}
		int32_t cg_rep_cnt = npe_read_i32(r);
		if (r->error || cg_rep_cnt < 0 || cg_rep_cnt > NATIVE_PE_MAX_COUNT
				|| (size_t)cg_rep_cnt > (r->size - r->pos) / 2) {
			free_string(flat_name);
			r->error = true;
			return false;
		}
		struct string **old_cgs = NULL;
		struct string **new_cgs = NULL;
		if (apply && cg_rep_cnt > 0) {
			old_cgs = xcalloc((size_t)cg_rep_cnt, sizeof(*old_cgs));
			new_cgs = xcalloc((size_t)cg_rep_cnt, sizeof(*new_cgs));
		}
		for (int32_t i = 0; i < cg_rep_cnt; i++) {
			struct string *oc = npe_read_cstr(r);
			struct string *nc = npe_read_cstr(r);
			if (r->error) {
				free_string(oc);
				free_string(nc);
				if (old_cgs) {
					for (int32_t j = 0; j < i; j++) {
						free_string(old_cgs[j]);
						free_string(new_cgs[j]);
					}
					free(old_cgs);
					free(new_cgs);
				}
				free_string(flat_name);
				return false;
			}
			if (old_cgs) {
				old_cgs[i] = oc;
				new_cgs[i] = nc;
			} else {
				free_string(oc);
				free_string(nc);
			}
		}
		int32_t snd_rep_cnt = npe_read_i32(r);
		if (r->error || snd_rep_cnt < 0 || snd_rep_cnt > NATIVE_PE_MAX_COUNT) {
			if (old_cgs) {
				for (int32_t j = 0; j < cg_rep_cnt; j++) {
					free_string(old_cgs[j]);
					free_string(new_cgs[j]);
				}
				free(old_cgs);
				free(new_cgs);
			}
			free_string(flat_name);
			r->error = true;
			return false;
		}
		for (int32_t i = 0; i < snd_rep_cnt; i++) {
			struct string *os = npe_read_cstr(r);
			struct string *ns = npe_read_sound_name(r);
			free_string(os);
			free_string(ns);
			if (r->error) {
				if (old_cgs) {
					for (int32_t j = 0; j < cg_rep_cnt; j++) {
						free_string(old_cgs[j]);
						free_string(new_cgs[j]);
					}
					free(old_cgs);
					free(new_cgs);
				}
				free_string(flat_name);
				return false;
			}
		}
		float fps_rate = npe_read_f32(r);
		if (r->error) {
			if (old_cgs) {
				for (int32_t j = 0; j < cg_rep_cnt; j++) {
					free_string(old_cgs[j]);
					free_string(new_cgs[j]);
				}
				free(old_cgs);
				free(new_cgs);
			}
			free_string(flat_name);
			return false;
		}
		if (apply) {
			parts_state_reset(state, PARTS_FLAT);
			if (flat_name->size > 0)
				parts_flat_load(parts, &state->flat, flat_name);
			state->flat.fps_rate = fps_rate > 0.0f ? fps_rate : 1.0f;
			state->flat.needs_advance = true;
			if (old_cgs && state->flat.flat && state->flat.textures) {
				for (int32_t i = 0; i < cg_rep_cnt; i++) {
					if (old_cgs[i]->size == 0 || new_cgs[i]->size == 0)
						continue;
					int lib_idx = parts_flat_find_library(state->flat.flat, old_cgs[i]->text);
					if (lib_idx >= 0 && (size_t)lib_idx < state->flat.nr_libraries) {
						int cg_no = 0;
						struct cg *cg = asset_cg_load_by_name(new_cgs[i]->text, &cg_no);
						if (cg) {
							if (state->flat.owns_texture && state->flat.owns_texture[lib_idx])
								gfx_delete_texture(&state->flat.textures[lib_idx]);
							gfx_init_texture_with_cg(&state->flat.textures[lib_idx], cg);
							if (state->flat.owns_texture)
								state->flat.owns_texture[lib_idx] = true;
							cg_free(cg);
						}
					}
				}
			}
			npe_apply_surface_area(parts, &state->flat.common, area);
		}
		if (old_cgs) {
			for (int32_t j = 0; j < cg_rep_cnt; j++) {
				free_string(old_cgs[j]);
				free_string(new_cgs[j]);
			}
			free(old_cgs);
			free(new_cgs);
		}
		free_string(flat_name);
		return true;
	}
	case 21: /* C3DLayerSprite */ {
		bool has_3d = npe_read_bool(r);
		if (r->error)
			return false;
		if (has_3d) {
			/* Embedded SealEngine 3D scene blob is not yet parsed. */
			r->error = true;
			return false;
		}
		if (apply)
			parts_state_reset(state, PARTS_3DLAYER);
		return true;
	}
	case 22: /* CMovieSprite */ {
		(void)npe_read_bool(r); /* is_playing */
		struct string *fname = npe_read_cstr(r);
		free_string(fname);
		(void)npe_read_i32(r); /* sound_id */
		(void)npe_read_i32(r); /* sound_group */
		(void)npe_read_i32(r); /* r */
		(void)npe_read_i32(r); /* g */
		(void)npe_read_i32(r); /* b */
		(void)npe_read_i32(r); /* play_pos */
		if (r->error)
			return false;
		if (apply)
			parts_state_reset(state, PARTS_MOVIE);
		return true;
	}
	case 11: /* CCGSprite */
	default: {
		struct string *cg_name = npe_read_cstr(r);
		int32_t sprite_deform = npe_read_i32(r);
		Rectangle area;
		if (!npe_read_surface_area(r, &area)) {
			free_string(cg_name);
			return false;
		}
		if (apply) {
			if (cg_name->size > 0) {
				parts_state_reset(state, PARTS_CG);
				parts->sprite_deform = sprite_deform;
				parts_cg_set(parts, &state->cg, cg_name);
				npe_apply_surface_area(parts, &state->cg.common, area);
			} else {
				parts_state_reset(state, PARTS_UNINITIALIZED);
				npe_apply_surface_area(parts, &state->common, area);
			}
		}
		free_string(cg_name);
		return true;
	}
	}
}

struct npe_child_list {
	int parent_no;
	int *children;
	int count;
};

static bool npe_read_single_part(struct native_pe_reader *r, int parts_no, bool apply,
		struct npe_child_list *child_list_out)
{
	if (child_list_out)
		memset(child_list_out, 0, sizeof(*child_list_out));

	/* 1. CGUIModel::Load */
	int32_t delegate_index = npe_read_i32(r);
	bool want_save = npe_read_bool(r);
	bool lock_input_state = npe_read_bool(r);
	float pos_x = npe_read_f32(r);
	float pos_y = npe_read_f32(r);
	int32_t pos_z = npe_read_i32(r);
	int32_t origin_mode = npe_read_i32(r);
	bool show = npe_read_bool(r);
	bool message_window = npe_read_bool(r);
	int32_t alpha = npe_read_i32(r);
	int32_t add_r = npe_read_i32(r), add_g = npe_read_i32(r), add_b = npe_read_i32(r);
	int32_t mul_r = npe_read_i32(r), mul_g = npe_read_i32(r), mul_b = npe_read_i32(r);
	int32_t draw_filter = npe_read_i32(r);
	float mag_x = npe_read_f32(r), mag_y = npe_read_f32(r);
	float rot_x = npe_read_f32(r), rot_y = npe_read_f32(r), rot_z = npe_read_f32(r);
	int32_t margin_top = npe_read_i32(r), margin_bottom = npe_read_i32(r);
	int32_t margin_left = npe_read_i32(r), margin_right = npe_read_i32(r);
	int32_t alpha_clipper = npe_read_i32(r);
	int32_t on_cursor_link = npe_read_i32(r);
	int32_t scroll_x = npe_read_i32(r), scroll_y = npe_read_i32(r), scroll_a = npe_read_i32(r);
	int32_t checkbox_link = npe_read_i32(r);
	int32_t tex_filter = npe_read_i32(r);
	bool mipmap = npe_read_bool(r);
	int32_t speedup_rate = npe_read_i32(r);
	int32_t parent_no = npe_read_i32(r);
	if (r->error)
		return false;

	int32_t nr_children = npe_read_i32(r);
	if (r->error || nr_children < 0 || nr_children > NATIVE_PE_MAX_COUNT
			|| (size_t)nr_children > (r->size - r->pos) / 4) {
		r->error = true;
		return false;
	}
	int *children_arr = NULL;
	if (apply && child_list_out && nr_children > 0) {
		children_arr = xmalloc((size_t)nr_children * sizeof(int));
		for (int32_t i = 0; i < nr_children; i++)
			children_arr[i] = npe_read_i32(r);
		child_list_out->parent_no = parts_no;
		child_list_out->children = children_arr;
		child_list_out->count = nr_children;
	} else {
		r->pos += (size_t)nr_children * 4;
	}

	(void)npe_read_i32(r); /* motion_time */
	(void)npe_read_i32(r); /* motion_end_time */

	struct npe_motion_vec m_pos_x = {0}, m_pos_y = {0}, m_alpha = {0};
	struct npe_motion_vec m_add_r = {0}, m_add_g = {0}, m_add_b = {0};
	struct npe_motion_vec m_mul_r = {0}, m_mul_g = {0}, m_mul_b = {0};
	struct npe_motion_vec m_vib_w = {0}, m_vib_h = {0};
	struct npe_motion_vec m_mag_x = {0}, m_mag_y = {0};
	struct npe_motion_vec m_rot_x = {0}, m_rot_y = {0}, m_rot_z = {0};
	struct npe_motion_vec m_cg = {0};
	struct npe_motion_vec m_hg_n = {0}, m_hg_d = {0}, m_vg_n = {0}, m_vg_d = {0};
	struct npe_motion_vec m_num = {0};
	int32_t vib_off_x = 0, vib_off_y = 0;

	bool mok = npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_pos_x : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_pos_y : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_alpha : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_add_r : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_add_g : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_add_b : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_mul_r : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_mul_g : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_mul_b : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_vib_w : NULL)
		&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_vib_h : NULL);
	if (mok) {
		vib_off_x = npe_read_i32(r);
		vib_off_y = npe_read_i32(r);
		mok = !r->error
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_mag_x : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_mag_y : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_rot_x : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_rot_y : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_rot_z : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_cg : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_hg_n : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_hg_d : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_vg_n : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_FLOAT, apply ? &m_vg_d : NULL)
			&& npe_read_motion_list(r, NPE_MVAL_INT, apply ? &m_num : NULL)
			&& npe_skip_i32_vec(r)
			&& npe_skip_i32_vec(r);
	}

	bool clickable = false, pass_cursor = false, draggable = false, pixel_decide = false;
	bool pos_for_rate = false;
	struct string *sound_names[4] = {0};
	if (mok) {
		clickable = npe_read_bool(r);
		pass_cursor = npe_read_bool(r);
		draggable = npe_read_bool(r);
		pixel_decide = npe_read_bool(r);
		if (r->version >= 4)
			pos_for_rate = npe_read_bool(r);
		for (int i = 0; i < 4; i++)
			sound_names[i] = npe_read_sound_name(r);
		for (int i = 0; i < 4; i++)
			(void)npe_read_i32(r); /* reset_timer_by_change_input_status */
		if (r->error)
			mok = false;
	}

	if (!mok) {
		for (int i = 0; i < 4; i++)
			if (sound_names[i]) free_string(sound_names[i]);
		npe_motion_vec_free(&m_pos_x); npe_motion_vec_free(&m_pos_y);
		npe_motion_vec_free(&m_alpha);
		npe_motion_vec_free(&m_add_r); npe_motion_vec_free(&m_add_g); npe_motion_vec_free(&m_add_b);
		npe_motion_vec_free(&m_mul_r); npe_motion_vec_free(&m_mul_g); npe_motion_vec_free(&m_mul_b);
		npe_motion_vec_free(&m_vib_w); npe_motion_vec_free(&m_vib_h);
		npe_motion_vec_free(&m_mag_x); npe_motion_vec_free(&m_mag_y);
		npe_motion_vec_free(&m_rot_x); npe_motion_vec_free(&m_rot_y); npe_motion_vec_free(&m_rot_z);
		npe_motion_vec_free(&m_cg);
		npe_motion_vec_free(&m_hg_n); npe_motion_vec_free(&m_hg_d);
		npe_motion_vec_free(&m_vg_n); npe_motion_vec_free(&m_vg_d);
		npe_motion_vec_free(&m_num);
		return false;
	}

	struct parts *parts = NULL;
	if (apply) {
		parts = parts_get(parts_no);
		parts_widget_free(parts);
		parts_scrollbar_free(parts);
		if (parts->parent) {
			TAILQ_REMOVE(&parts->parent->children, parts, child_list_entry);
			parts->parent = NULL;
		}
		parts->state = PARTS_STATE_DEFAULT;
		parts->delegate_index = delegate_index;
		parts->want_save = want_save;
		parts->lock_input_state = lock_input_state;
		parts->local.pos = (SDL_FPoint) { pos_x + (float)vib_off_x, pos_y + (float)vib_off_y };
		parts->local.z = pos_z;
		parts->origin_mode = origin_mode;
		parts->local.show = show;
		parts->message_window = message_window;
		parts->local.alpha = npe_clamp_u8(alpha);
		parts->local.add_color = (SDL_Color) {
			npe_clamp_u8(add_r), npe_clamp_u8(add_g), npe_clamp_u8(add_b), 0
		};
		parts->local.multiply_color = (SDL_Color) {
			npe_clamp_u8(mul_r), npe_clamp_u8(mul_g), npe_clamp_u8(mul_b), 255
		};
		parts->draw_filter = draw_filter;
		parts->local.scale.x = mag_x;
		parts->local.scale.y = mag_y;
		parts->local.rotation.x = rot_x;
		parts->local.rotation.y = rot_y;
		parts->local.rotation.z = rot_z;
		parts->global = parts->local;
		parts->margin_top = margin_top;
		parts->margin_bottom = margin_bottom;
		parts->margin_left = margin_left;
		parts->margin_right = margin_right;
		parts->alpha_clipper_parts_no = alpha_clipper > 0 ? alpha_clipper : 0;
		parts->linked_to = on_cursor_link > 0 ? on_cursor_link : -1;
		parts->scroll_links[0] = scroll_x > 0 ? scroll_x : 0;
		parts->scroll_links[1] = scroll_y > 0 ? scroll_y : 0;
		parts->scroll_links[2] = scroll_a > 0 ? scroll_a : 0;
		parts->checkbox_show_link = checkbox_link > 0 ? checkbox_link : 0;
		parts->texture_filter_type = tex_filter;
		parts->mipmap = mipmap;
		parts->enable_speed_up = speedup_rate != 0;
		parts->pending_parent = parent_no > 0 ? parent_no : -1;
		parts->clickable = clickable;
		parts->pass_cursor = pass_cursor;
		parts->draggable = draggable;
		parts->pixel_decide = pixel_decide;
		parts->position_is_ratio = pos_for_rate;
		/* 1-based sound_names[1..3] -> xsystem4 sound_names[0..2] */
		for (int i = 0; i < PARTS_NR_STATES; i++) {
			free_string(parts->sound_names[i]);
			parts->sound_names[i] = sound_names[i + 1];
			sound_names[i + 1] = NULL;
		}

		/* Attach active motions if any were present */
		int npos = min(m_pos_x.count, m_pos_y.count);
		for (int i = 0; i < npos; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_POS;
			m->begin.x = npe_float_to_int(m_pos_x.items[i].bf);
			m->begin.y = npe_float_to_int(m_pos_y.items[i].bf);
			m->end.x = npe_float_to_int(m_pos_x.items[i].ef);
			m->end.y = npe_float_to_int(m_pos_y.items[i].ef);
			m->begin_time = m_pos_x.items[i].begin_time;
			m->end_time = m_pos_x.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_alpha.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_ALPHA;
			m->begin.i = m_alpha.items[i].bi;
			m->end.i = m_alpha.items[i].ei;
			m->begin_time = m_alpha.items[i].begin_time;
			m->end_time = m_alpha.items[i].end_time;
			parts_add_motion(parts, m);
		}
		int nadd = min(m_add_r.count, min(m_add_g.count, m_add_b.count));
		for (int i = 0; i < nadd; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_ADD_COLOR;
			m->begin.color = (SDL_Color) { npe_clamp_u8(m_add_r.items[i].bi), npe_clamp_u8(m_add_g.items[i].bi), npe_clamp_u8(m_add_b.items[i].bi), 0 };
			m->end.color = (SDL_Color) { npe_clamp_u8(m_add_r.items[i].ei), npe_clamp_u8(m_add_g.items[i].ei), npe_clamp_u8(m_add_b.items[i].ei), 0 };
			m->begin_time = m_add_r.items[i].begin_time;
			m->end_time = m_add_r.items[i].end_time;
			parts_add_motion(parts, m);
		}
		int nmul = min(m_mul_r.count, min(m_mul_g.count, m_mul_b.count));
		for (int i = 0; i < nmul; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_MUL_COLOR;
			m->begin.color = (SDL_Color) { npe_clamp_u8(m_mul_r.items[i].bi), npe_clamp_u8(m_mul_g.items[i].bi), npe_clamp_u8(m_mul_b.items[i].bi), 255 };
			m->end.color = (SDL_Color) { npe_clamp_u8(m_mul_r.items[i].ei), npe_clamp_u8(m_mul_g.items[i].ei), npe_clamp_u8(m_mul_b.items[i].ei), 255 };
			m->begin_time = m_mul_r.items[i].begin_time;
			m->end_time = m_mul_r.items[i].end_time;
			parts_add_motion(parts, m);
		}
		int nvib = min(m_vib_w.count, m_vib_h.count);
		for (int i = 0; i < nvib; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_VIBRATION_SIZE;
			m->begin.x = m_vib_w.items[i].bi;
			m->begin.y = m_vib_h.items[i].bi;
			m->end.x = m_vib_w.items[i].ei;
			m->end.y = m_vib_h.items[i].ei;
			m->begin_time = m_vib_w.items[i].begin_time;
			m->end_time = m_vib_w.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_mag_x.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_MAG_X;
			m->begin.f = m_mag_x.items[i].bf;
			m->end.f = m_mag_x.items[i].ef;
			m->begin_time = m_mag_x.items[i].begin_time;
			m->end_time = m_mag_x.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_mag_y.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_MAG_Y;
			m->begin.f = m_mag_y.items[i].bf;
			m->end.f = m_mag_y.items[i].ef;
			m->begin_time = m_mag_y.items[i].begin_time;
			m->end_time = m_mag_y.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_rot_x.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_ROTATE_X;
			m->begin.f = m_rot_x.items[i].bf;
			m->end.f = m_rot_x.items[i].ef;
			m->begin_time = m_rot_x.items[i].begin_time;
			m->end_time = m_rot_x.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_rot_y.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_ROTATE_Y;
			m->begin.f = m_rot_y.items[i].bf;
			m->end.f = m_rot_y.items[i].ef;
			m->begin_time = m_rot_y.items[i].begin_time;
			m->end_time = m_rot_y.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_rot_z.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_ROTATE_Z;
			m->begin.f = m_rot_z.items[i].bf;
			m->end.f = m_rot_z.items[i].ef;
			m->begin_time = m_rot_z.items[i].begin_time;
			m->end_time = m_rot_z.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_cg.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_CG_NAME;
			m->cg_name = string_dup(m_cg.items[i].extra);
			m->begin.i = m_cg.items[i].bi;
			m->end.i = m_cg.items[i].ei;
			m->begin_time = m_cg.items[i].begin_time;
			m->end_time = m_cg.items[i].end_time;
			parts_add_motion(parts, m);
		}
		int nhg = min(m_hg_n.count, m_hg_d.count);
		for (int i = 0; i < nhg; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_HGAUGE_RATE;
			m->begin.f = m_hg_d.items[i].bf != 0.0f ? m_hg_n.items[i].bf / m_hg_d.items[i].bf : 0.0f;
			m->end.f = m_hg_d.items[i].ef != 0.0f ? m_hg_n.items[i].ef / m_hg_d.items[i].ef : 0.0f;
			m->begin_time = m_hg_n.items[i].begin_time;
			m->end_time = m_hg_n.items[i].end_time;
			parts_add_motion(parts, m);
		}
		int nvg = min(m_vg_n.count, m_vg_d.count);
		for (int i = 0; i < nvg; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_VGAUGE_RATE;
			m->begin.f = m_vg_d.items[i].bf != 0.0f ? m_vg_n.items[i].bf / m_vg_d.items[i].bf : 0.0f;
			m->end.f = m_vg_d.items[i].ef != 0.0f ? m_vg_n.items[i].ef / m_vg_d.items[i].ef : 0.0f;
			m->begin_time = m_vg_n.items[i].begin_time;
			m->end_time = m_vg_n.items[i].end_time;
			parts_add_motion(parts, m);
		}
		for (int i = 0; i < m_num.count; i++) {
			struct parts_motion *m = xcalloc(1, sizeof(*m));
			m->type = PARTS_MOTION_NUMERAL_NUMBER;
			m->begin.i = m_num.items[i].bi;
			m->end.i = m_num.items[i].ei;
			m->begin_time = m_num.items[i].begin_time;
			m->end_time = m_num.items[i].end_time;
			parts_add_motion(parts, m);
		}
	}

	for (int i = 0; i < 4; i++)
		if (sound_names[i]) free_string(sound_names[i]);
	npe_motion_vec_free(&m_pos_x); npe_motion_vec_free(&m_pos_y);
	npe_motion_vec_free(&m_alpha);
	npe_motion_vec_free(&m_add_r); npe_motion_vec_free(&m_add_g); npe_motion_vec_free(&m_add_b);
	npe_motion_vec_free(&m_mul_r); npe_motion_vec_free(&m_mul_g); npe_motion_vec_free(&m_mul_b);
	npe_motion_vec_free(&m_vib_w); npe_motion_vec_free(&m_vib_h);
	npe_motion_vec_free(&m_mag_x); npe_motion_vec_free(&m_mag_y);
	npe_motion_vec_free(&m_rot_x); npe_motion_vec_free(&m_rot_y); npe_motion_vec_free(&m_rot_z);
	npe_motion_vec_free(&m_cg);
	npe_motion_vec_free(&m_hg_n); npe_motion_vec_free(&m_hg_d);
	npe_motion_vec_free(&m_vg_n); npe_motion_vec_free(&m_vg_d);
	npe_motion_vec_free(&m_num);

	/* 2. Component type (0..10) */
	int32_t ctype = npe_read_i32(r);
	if (r->error)
		return false;
	if (apply)
		parts->component_type = (ctype == 8 || ctype == 10) ? 0 : ctype;

	switch (ctype) {
	case 0: /* CGUIButtonView */
	case 1: /* CGUICheckBoxView */ {
		int32_t w = npe_read_i32(r), h = npe_read_i32(r);
		bool flag = npe_read_bool(r); /* enable (0) or checked (1) */
		int32_t cr = npe_read_i32(r), cg = npe_read_i32(r), cb = npe_read_i32(r);
		struct text_style ts;
		if (!npe_read_char_prop_bgr(r, &ts))
			return false;
		struct string *cg_name = npe_read_cstr(r);
		struct string *flat_name = r->version >= 2 ? npe_read_cstr(r) : string_ref(&EMPTY_STRING);
		struct string *text = npe_read_cstr(r);
		int32_t text_origin = npe_read_i32(r);
		bool button_mode = ctype == 1 ? npe_read_bool(r) : false;
		int32_t char_space = npe_read_i32(r), line_space = npe_read_i32(r);
		if (r->error) {
			free_string(cg_name); free_string(flat_name); free_string(text);
			return false;
		}
		if (apply) {
			struct parts_widget *wg = parts->widget = xcalloc(1, sizeof(*wg));
			wg->enabled = ctype == 0 ? flag : true;
			wg->checked = ctype == 1 ? flag : false;
			wg->button_mode = button_mode;
			wg->width = w; wg->height = h;
			wg->color[0] = cr; wg->color[1] = cg; wg->color[2] = cb;
			wg->text_origin = text_origin;
			wg->cg_name = cg_name;
			wg->flat_name = flat_name;
			wg->text = text;
			parts_state_reset(&wg->label, PARTS_TEXT);
			ts.font_spacing = (float)char_space;
			wg->label.text.ts = ts;
			wg->label.text.line_space = line_space;
			for (int i = 0; i < 2; i++) {
				wg->override_cg[i] = string_ref(&EMPTY_STRING);
				wg->override_flat[i] = string_ref(&EMPTY_STRING);
			}
			parts_widget_rebuild(parts);
		} else {
			free_string(cg_name); free_string(flat_name); free_string(text);
		}
		break;
	}
	case 2: /* VScrollbar */
	case 3: /* HScrollbar */ {
		int32_t w = npe_read_i32(r), h = npe_read_i32(r);
		int32_t before = npe_read_i32(r), after = npe_read_i32(r);
		int32_t total = npe_read_i32(r), view = npe_read_i32(r);
		int32_t scroll_pos = npe_read_i32(r);
		float scroll_rate = npe_read_f32(r);
		int32_t move_step = npe_read_i32(r);
		struct string *cg_name = npe_read_cstr(r);
		struct string *flat_name = r->version >= 2 ? npe_read_cstr(r) : string_ref(&EMPTY_STRING);
		if (r->error) {
			free_string(cg_name); free_string(flat_name);
			return false;
		}
		if (apply) {
			struct parts_scrollbar *s = parts->scrollbar = xcalloc(1, sizeof(*s));
			s->horizontal = (ctype == 3);
			s->width = w; s->height = h;
			s->before = before; s->after = after;
			s->total = total; s->view = view;
			s->pos = scroll_pos; s->rate = scroll_rate;
			s->step = move_step;
			s->hovered = s->pressed = -1;
			s->names[0][0] = cg_name;
			s->names[1][0] = flat_name;
			for (int res = 0; res < 2; res++)
				for (int p = 1; p < 5; p++)
					s->names[res][p] = string_ref(&EMPTY_STRING);
			parts_scrollbar_rebuild(parts);
		} else {
			free_string(cg_name); free_string(flat_name);
		}
		break;
	}
	case 4: /* CGUITextBoxView */
	case 7: /* CGUIMultiTextBoxView */ {
		(void)npe_read_i32(r); /* w */
		(void)npe_read_i32(r); /* h */
		if (!npe_read_char_prop_bgr(r, NULL))
			return false;
		bool read_only = npe_read_bool(r);
		struct string *text = npe_read_cstr(r);
		int32_t max_len = npe_read_i32(r);
		for (int i = 0; i < 12; i++) (void)npe_read_i32(r); /* 4 RGB colors */
		if (ctype == 7) {
			(void)npe_read_i32(r); /* scroll_pos_x */
			(void)npe_read_i32(r); /* scroll_pos_y */
		}
		struct string *cg_name = npe_read_cstr(r);
		free_string(cg_name);
		(void)npe_read_i32(r); /* char_space */
		if (ctype == 7)
			(void)npe_read_i32(r); /* line_space */
		else if (r->version >= 5)
			(void)npe_read_bool(r); /* open_ime */
		if (r->error) {
			free_string(text);
			return false;
		}
		if (apply) {
			if (parts->text_box_text)
				free_string(parts->text_box_text);
			parts->text_box_text = text;
			parts->text_box_read_only = read_only;
			parts->text_box_max_length = max_len;
		} else {
			free_string(text);
		}
		break;
	}
	case 5: /* CGUIListBoxView */ {
		for (int i = 0; i < 5; i++) (void)npe_read_i32(r);
		struct string *cg_name = npe_read_cstr(r);
		free_string(cg_name);
		(void)npe_read_i32(r); /* scroll_pos */
		if (!npe_read_char_prop_bgr(r, NULL))
			return false;
		int32_t nitems = npe_read_i32(r);
		if (r->error || nitems < 0 || nitems > NATIVE_PE_MAX_COUNT) {
			r->error = true;
			return false;
		}
		for (int32_t i = 0; i < nitems; i++) {
			struct string *it = npe_read_cstr(r);
			free_string(it);
			if (r->error) return false;
		}
		(void)npe_read_i32(r); /* select_index */
		(void)npe_read_i32(r); /* char_space */
		if (r->error) return false;
		break;
	}
	case 6: /* CGUIComboBoxView */ {
		for (int i = 0; i < 4; i++) (void)npe_read_i32(r);
		struct string *cg_name = npe_read_cstr(r);
		struct string *text = npe_read_cstr(r);
		free_string(cg_name);
		free_string(text);
		if (!npe_read_char_prop_bgr(r, NULL))
			return false;
		(void)npe_read_i32(r); /* char_space */
		if (r->error) return false;
		break;
	}
	case 8: /* CGUILayoutBoxView */ {
		int32_t layout_type = npe_read_i32(r);
		bool is_return = npe_read_bool(r);
		float return_size = 0.0f;
		bool return_for_rate = false;
		if (r->version >= 4) {
			return_size = npe_read_f32(r);
			return_for_rate = npe_read_bool(r);
		} else {
			return_size = (float)npe_read_i32(r);
		}
		int32_t align = npe_read_i32(r);
		int32_t pt = npe_read_i32(r), pb = npe_read_i32(r);
		int32_t pl = npe_read_i32(r), pr = npe_read_i32(r);
		if (r->error) return false;
		if (apply) {
			parts_state_reset(&parts->states[0], PARTS_LAYOUT_BOX);
			parts->states[0].layout_box.layout_type = layout_type;
			parts->states[0].layout_box.wrap = is_return;
			parts->states[0].layout_box.wrap_size = return_size;
			parts->states[0].layout_box.wrap_size_is_rate = return_for_rate;
			parts->states[0].layout_box.align = align;
			parts->states[0].layout_box.padding_top = pt;
			parts->states[0].layout_box.padding_bottom = pb;
			parts->states[0].layout_box.padding_left = pl;
			parts->states[0].layout_box.padding_right = pr;
		}
		break;
	}
	case 9: /* CGUIRadioButtonBoxView */ {
		int32_t nch = npe_read_i32(r);
		if (r->error || nch < 0 || nch > NATIVE_PE_MAX_COUNT
				|| (size_t)nch > (r->size - r->pos) / 4) {
			r->error = true;
			return false;
		}
		if (apply) {
			free(parts->radio_children);
			parts->nr_radio_children = nch;
			parts->radio_children = nch > 0 ? xmalloc((size_t)nch * sizeof(int)) : NULL;
			for (int32_t i = 0; i < nch; i++)
				parts->radio_children[i] = npe_read_i32(r);
		} else {
			r->pos += (size_t)nch * 4;
		}
		break;
	}
	case 10: /* CGUIPartsView (CLLParts) */ {
		(void)npe_read_bool(r); /* fallback_to_default_state */
		int32_t state_count = npe_read_i32(r);
		if (r->error || state_count < 0 || state_count > 16) {
			r->error = true;
			return false;
		}
		/* Native CLLParts uses 1-based state indexing: states[0] is an unused sentinel,
		 * states[1..3] map to xsystem4 parts->states[0..2] (DEFAULT / HOVERED / CLICKED). */
		for (int32_t i = 0; i < state_count; i++) {
			bool map_state = apply && i >= 1 && i <= PARTS_NR_STATES;
			struct parts_state *dst = map_state ? &parts->states[i - 1] : NULL;
			if (!npe_read_ll_sprite(r, parts, dst, map_state))
				return false;
		}
		break;
	}
	default:
		r->error = true;
		return false;
	}

	if (apply && !r->error)
		parts_list_resort(parts);

	return !r->error;
}

static bool npe_skip_message_queue(struct native_pe_reader *r)
{
	int32_t cnt = npe_read_i32(r);
	if (r->error || cnt < 0 || cnt > NATIVE_PE_MAX_COUNT) {
		r->error = true;
		return false;
	}
	for (int32_t i = 0; i < cnt; i++) {
		(void)npe_read_i32(r); /* parts_no */
		(void)npe_read_i32(r); /* delegate_index */
		(void)npe_read_i32(r); /* msg_type */
		int32_t nvars = npe_read_i32(r);
		if (r->error || nvars < 0 || nvars > 1024) {
			r->error = true;
			return false;
		}
		for (int32_t j = 0; j < nvars; j++) {
			int32_t vtype = npe_read_i32(r);
			if (r->error) return false;
			if (vtype == 1) (void)npe_read_i32(r);
			else if (vtype == 2) (void)npe_read_f32(r);
			else if (vtype == 3) (void)npe_read_bool(r);
			else if (vtype == 4) {
				struct string *s = npe_read_cstr(r);
				free_string(s);
			}
			if (r->error) return false;
		}
	}
	return true;
}

static bool npe_read_controller(struct native_pe_reader *r, int32_t *input_root_out, int32_t *ctrl_id_out)
{
	int32_t input_root = npe_read_i32(r);
	int32_t ctrl_id = npe_read_i32(r);
	(void)npe_read_bool(r); /* is_input_active */
	(void)npe_read_bool(r); /* prev_cursor_in_window */
	(void)npe_read_i32(r);  /* prev_mouse_x */
	(void)npe_read_i32(r);  /* prev_mouse_y */
	if (r->error)
		return false;
	if (input_root_out) *input_root_out = input_root;
	if (ctrl_id_out) *ctrl_id_out = ctrl_id;
	return true;
}

static uint8_t *npe_decompress_buffer(struct page *buf_page, size_t *uncomp_len_out, int *version_out)
{
	if (!buf_page || buf_page->type != ARRAY_PAGE || buf_page->array.rank != 1)
		return NULL;
	if (buf_page->a_type != AIN_ARRAY_INT
			&& (buf_page->a_type != AIN_ARRAY || buf_page->array.element_type.data != AIN_INT))
		return NULL;
	if (buf_page->nr_vars < 3 || buf_page->nr_vars > INT_MAX / 4)
		return NULL;

	uint32_t expected_len = (uint32_t)buf_page->values[0].i;
	if (expected_len < 16 || expected_len > NATIVE_PE_MAX_UNCOMP_SIZE)
		return NULL;
	/* Check zlib header magic byte (0x78) in second int32 */
	uint32_t w1 = (uint32_t)buf_page->values[1].i;
	if ((w1 & 0xffu) != 0x78u)
		return NULL;

	size_t comp_len = (size_t)(buf_page->nr_vars - 1) * 4;
	uint8_t *comp = malloc(comp_len);
	uint8_t *raw = malloc(expected_len);
	if (!comp || !raw) {
		free(comp);
		free(raw);
		return NULL;
	}
	for (int i = 1; i < buf_page->nr_vars; i++)
		LittleEndian_putDW(comp, (size_t)(i - 1) * 4, (uint32_t)buf_page->values[i].i);

	uLongf dest_len = (uLongf)expected_len;
	int zrc = uncompress(raw, &dest_len, comp, (uLong)comp_len);
	free(comp);
	if (zrc != Z_OK || dest_len != (uLongf)expected_len) {
		free(raw);
		return NULL;
	}

	int32_t ver = (int32_t)LittleEndian_getDW(raw, 0);
	if (ver < 1 || ver > NATIVE_PE_MAX_VERSION) {
		free(raw);
		return NULL;
	}
	*uncomp_len_out = expected_len;
	*version_out = ver;
	return raw;
}

static void npe_propagate_controller(struct parts *parts, int controller_no)
{
	if (!parts)
		return;
	parts->controller_no = controller_no;
	struct parts *child;
	PARTS_FOREACH_CHILD(child, parts)
		npe_propagate_controller(child, controller_no);
}

static bool npe_would_create_cycle(struct parts *parent, struct parts *child)
{
	for (struct parts *anc = parent; anc; anc = anc->parent) {
		if (anc == child)
			return true;
	}
	return false;
}

static bool npe_parse_scene_pass(const uint8_t *raw, size_t raw_len, int version, bool apply)
{
	struct native_pe_reader r = {
		.data = raw,
		.size = raw_len,
		.pos = 4, /* version already read */
		.version = version,
		.error = false,
	};

	/* PartsScene::Load header */
	bool is_motion = npe_read_bool(&r);
	int32_t motion_time = npe_read_i32(&r);
	int32_t motion_end_time = npe_read_i32(&r);
	if (!npe_read_motion_list(&r, NPE_MVAL_INT, NULL)
			|| !npe_read_motion_list(&r, NPE_MVAL_INT, NULL)
			|| !npe_read_motion_list(&r, NPE_MVAL_SOUND, NULL))
		return false;
	if (version >= 7 && !npe_skip_i32_vec(&r))
		return false;
	if (!npe_skip_i32_vec(&r) || !npe_skip_i32_vec(&r))
		return false;

	/* CGUIControllerStack */
	struct string *click_miss = npe_read_sound_name(&r);
	if (r.error) {
		free_string(click_miss);
		return false;
	}
	if (apply) {
		if (!parts_current->background) {
			PE_ReleaseMessage();
			parts_motion_restore_state(false, 0, 0);
		}
		parts_release_all();
		if (!parts_current->background)
			PE_SetClickMissSoundName(click_miss);
	}
	free_string(click_miss);

	/* CAlphaClipperManager: count * (clipper_parts_no, refcount) */
	int32_t clipper_cnt = npe_read_i32(&r);
	if (r.error || clipper_cnt < 0 || clipper_cnt > NATIVE_PE_MAX_COUNT
			|| (size_t)clipper_cnt > (r.size - r.pos) / 8)
		return false;
	r.pos += (size_t)clipper_cnt * 8;

	/* CGUIComponentList */
	int32_t slot_cnt = npe_read_i32(&r);
	if (r.error || slot_cnt < 0 || slot_cnt > NATIVE_PE_MAX_COUNT
			|| (size_t)slot_cnt > (r.size - r.pos) / 4)
		return false;

	struct npe_child_list *child_lists = NULL;
	int nr_child_lists = 0;
	int cap_child_lists = 0;
	if (apply && slot_cnt > 0) {
		cap_child_lists = slot_cnt;
		child_lists = xcalloc((size_t)cap_child_lists, sizeof(*child_lists));
	}

	bool ok = true;
	for (int32_t i = 0; i < slot_cnt; i++) {
		int32_t exists = npe_read_i32(&r);
		if (r.error) { ok = false; break; }
		if (!exists)
			continue;
		int32_t pno = npe_read_i32(&r);
		if (r.error) { ok = false; break; }
		struct npe_child_list cl = {0};
		if (!npe_read_single_part(&r, pno, apply, apply ? &cl : NULL)) {
			free(cl.children);
			ok = false;
			break;
		}
		if (apply && cl.count > 0)
			child_lists[nr_child_lists++] = cl;
		else
			free(cl.children);
	}

	int32_t active_ctrl_id = 0;
	int32_t overlay_input_root = 0, overlay_id = 0;
	int32_t ctrl_cnt = 0;
	int32_t *ctrl_ids = NULL;
	int32_t *ctrl_input_roots = NULL;

	if (ok) {
		active_ctrl_id = npe_read_i32(&r);
		ok = !r.error && npe_read_controller(&r, &overlay_input_root, &overlay_id);
	}
	if (ok) {
		ctrl_cnt = npe_read_i32(&r);
		if (r.error || ctrl_cnt <= 0 || ctrl_cnt > PARTS_CONTROLLER_STACK_MAX
				|| (size_t)ctrl_cnt > (r.size - r.pos) / 18)
			ok = false;
	}
	if (ok) {
		if (apply) {
			ctrl_ids = xcalloc((size_t)ctrl_cnt, sizeof(int32_t));
			ctrl_input_roots = xcalloc((size_t)ctrl_cnt, sizeof(int32_t));
		}
		for (int32_t i = 0; i < ctrl_cnt; i++) {
			int32_t ir = 0, cid = 0;
			if (!npe_read_controller(&r, &ir, &cid)) {
				ok = false;
				break;
			}
			if (apply) {
				ctrl_input_roots[i] = ir;
				ctrl_ids[i] = cid;
			}
		}
	}

	/* CGUIMessageList */
	if (ok)
		ok = npe_skip_message_queue(&r);
	if (ok && version >= 6)
		ok = npe_skip_message_queue(&r);

	/* CActivityDataList */
	if (ok) {
		int32_t act_cnt = npe_read_i32(&r);
		if (r.error || act_cnt < 0 || act_cnt > NATIVE_PE_MAX_COUNT) {
			ok = false;
		} else {
			for (int32_t i = 0; i < act_cnt; i++) {
				struct string *aname = npe_read_cstr(&r);
				free_string(aname);
				if (r.error) { ok = false; break; }
			}
		}
	}

	if (ok && r.pos != r.size)
		ok = false;

	if (ok && apply) {
		/* Configure controller stack */
		ctrl_stack.nr_controllers = ctrl_cnt;
		ctrl_stack.overlay_id = overlay_id;
		ctrl_stack.active = ctrl_cnt - 1;
		for (int32_t i = 0; i < ctrl_cnt; i++) {
			ctrl_stack.ids[i] = ctrl_ids[i];
			if (ctrl_ids[i] == active_ctrl_id)
				ctrl_stack.active = i;
		}
		if (active_ctrl_id == overlay_id)
			ctrl_stack.active = PARTS_CONTROLLER_SYSTEM_OVERLAY;

		/* Build ordered parent->child hierarchy */
		for (int i = 0; i < nr_child_lists; i++) {
			struct parts *parent = parts_try_get(child_lists[i].parent_no);
			if (!parent)
				continue;
			for (int j = 0; j < child_lists[i].count; j++) {
				struct parts *child = parts_try_get(child_lists[i].children[j]);
				if (!child || child->parent || npe_would_create_cycle(parent, child))
					continue;
				child->parent = parent;
				TAILQ_INSERT_TAIL(&parent->children, child, child_list_entry);
				child->pending_parent = -1;
			}
		}
		struct parts *parts;
		PARTS_LIST_FOREACH(parts) {
			if (!parts->parent && parts->pending_parent > 0) {
				struct parts *parent = parts_try_get(parts->pending_parent);
				if (parent && !npe_would_create_cycle(parent, parts)) {
					parts->parent = parent;
					TAILQ_INSERT_TAIL(&parent->children, parts, child_list_entry);
				}
			}
			parts->pending_parent = -1;
			if (parts->linked_to > 0) {
				struct parts *target = parts_try_get(parts->linked_to);
				if (target)
					target->linked_from = parts->no;
			}
		}

		/* Propagate controller ownership from controller roots and input roots */
		npe_propagate_controller(parts_try_get(overlay_id), PARTS_CONTROLLER_SYSTEM_OVERLAY);
		npe_propagate_controller(parts_try_get(overlay_input_root), PARTS_CONTROLLER_SYSTEM_OVERLAY);
		for (int32_t i = 0; i < ctrl_cnt; i++) {
			npe_propagate_controller(parts_try_get(ctrl_ids[i]), i);
			npe_propagate_controller(parts_try_get(ctrl_input_roots[i]), i);
		}

		/* Mark dirty & recalculate hitboxes; PE_UpdateComponent updates global transforms & Z-order */
		PARTS_LIST_FOREACH(parts) {
			parts_component_dirty(parts);
			parts_recalculate_hitbox(parts);
		}
		PE_UpdateComponent(0);
		if (parts_v2) {
			parts_render_gen++;
			PARTS_LIST_FOREACH(parts) {
				parts_world_matrix(parts, parts->committed_matrix);
			}
		}
		if (!parts_current->background) {
			parts_motion_restore_state(is_motion, motion_time, motion_end_time);
			parts_activities_reconcile_legacy();
			parts_input_load_legacy_state();
		}
		parts_engine_clean();
	}

	if (child_lists) {
		for (int i = 0; i < nr_child_lists; i++)
			free(child_lists[i].children);
		free(child_lists);
	}
	free(ctrl_ids);
	free(ctrl_input_roots);
	return ok;
}

static bool load_native_parts_scene(struct page *buffer)
{
	size_t raw_len = 0;
	int version = 0;
	uint8_t *raw = npe_decompress_buffer(buffer, &raw_len, &version);
	if (!raw)
		return false;

	/* Two-pass load: validate the full native stream BEFORE mutating live parts state! */
	bool valid = npe_parse_scene_pass(raw, raw_len, version, false);
	if (valid)
		valid = npe_parse_scene_pass(raw, raw_len, version, true);
	free(raw);
	return valid;
}

bool PE_LoadPartsNative(int parts_no, struct page **buffer)
{
	if (parts_no <= 0 || !buffer || !*buffer)
		return false;
	size_t raw_len = 0;
	int version = 0;
	uint8_t *raw = npe_decompress_buffer(*buffer, &raw_len, &version);
	if (!raw)
		return false;

	/* Validate first before releasing existing part */
	struct native_pe_reader r_val = {
		.data = raw, .size = raw_len, .pos = 4, .version = version, .error = false
	};
	bool valid = npe_read_single_part(&r_val, parts_no, false, NULL) && r_val.pos == r_val.size;
	if (!valid) {
		free(raw);
		return false;
	}

	parts_release(parts_no);
	struct native_pe_reader r = {
		.data = raw, .size = raw_len, .pos = 4, .version = version, .error = false
	};
	valid = npe_read_single_part(&r, parts_no, true, NULL) && r.pos == r.size;
	free(raw);
	if (!valid) {
		parts_release(parts_no);
		return false;
	}

	struct parts *parts = parts_get(parts_no);
	parts->pending_parent = -1;
	parts->global = parts->local;
	parts_set_posf(parts, parts->local.pos);
	PE_UpdateComponent(0);
	parts_list_resort(parts);
	parts_recalculate_hitbox(parts);
	return true;
}
