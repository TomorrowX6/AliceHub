#include "fl_swf.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>

/* ---- 読み取り ---- */
unsigned rd_u8(fl_rd *r) { r->bit = 0; if (r->o >= r->n) { r->bad = 1; return 0; } return r->d[r->o++]; }
unsigned rd_u16(fl_rd *r) { unsigned a = rd_u8(r); return a | rd_u8(r) << 8; }
uint32_t rd_u32(fl_rd *r) { uint32_t a = rd_u16(r); return a | (uint32_t)rd_u16(r) << 16; }
void rd_align(fl_rd *r) { if (r->bit) { r->bit = 0; r->o++; } }
void rd_skip(fl_rd *r, size_t n) { rd_align(r); if (n > r->n - (r->o < r->n ? r->o : r->n)) { r->bad = 1; r->o = r->n; } else r->o += n; }
uint32_t rd_bits(fl_rd *r, int n) {
    uint32_t v = 0;
    while (n-- > 0) {
        if (r->o >= r->n) { r->bad = 1; return 0; }
        v = v << 1 | (r->d[r->o] >> (7 - r->bit) & 1);
        if (++r->bit == 8) { r->bit = 0; r->o++; }
    }
    return v;
}
int32_t rd_sbits(fl_rd *r, int n) { if (!n) return 0; uint32_t v = rd_bits(r, n); if (n < 32 && v >> (n - 1) & 1) v |= ~0u << n; return (int32_t)v; }
const char *rd_str(fl_rd *r) {
    rd_align(r);
    const uint8_t *s = r->d + r->o, *e = r->o < r->n ? memchr(s, 0, r->n - r->o) : NULL;
    if (!e) { r->bad = 1; r->o = r->n; return ""; }
    r->o += (size_t)(e - s) + 1; return (const char *)s;
}
fl_mat rd_mat(fl_rd *r) {
    fl_mat m = { 1, 0, 0, 1, 0, 0 }; rd_align(r);
    if (rd_bits(r, 1)) { int n = (int)rd_bits(r, 5); m.a = rd_sbits(r, n) / 65536.f; m.d = rd_sbits(r, n) / 65536.f; }
    if (rd_bits(r, 1)) { int n = (int)rd_bits(r, 5); m.b = rd_sbits(r, n) / 65536.f; m.c = rd_sbits(r, n) / 65536.f; }
    int n = (int)rd_bits(r, 5); m.tx = rd_sbits(r, n) / 20.f; m.ty = rd_sbits(r, n) / 20.f;
    rd_align(r); return m;
}
fl_cx rd_cx(fl_rd *r, int alpha) {
    fl_cx c = { { 1, 1, 1, 1 }, { 0, 0, 0, 0 } }; rd_align(r);
    int add = (int)rd_bits(r, 1), mul = (int)rd_bits(r, 1), n = (int)rd_bits(r, 4);
    if (mul) for (int i = 0; i < 3 + alpha; i++) c.mul[i] = rd_sbits(r, n) / 256.f;
    if (add) for (int i = 0; i < 3 + alpha; i++) c.add[i] = rd_sbits(r, n) / 255.f;
    rd_align(r); return c;
}
void rd_rect(fl_rd *r, float box[4]) {
    rd_align(r); int n = (int)rd_bits(r, 5);
    box[0] = rd_sbits(r, n) / 20.f; box[2] = rd_sbits(r, n) / 20.f; box[1] = rd_sbits(r, n) / 20.f; box[3] = rd_sbits(r, n) / 20.f; rd_align(r);
}
int rd_tag(fl_rd *r, int *code, fl_rd *body) {
    if (r->o + 2 > r->n) return 0;
    unsigned h = rd_u16(r); uint32_t len = h & 63; *code = (int)(h >> 6);
    if (len == 63) len = rd_u32(r);
    if (r->bad) return 0;
    if (len > r->n - r->o) len = (uint32_t)(r->n - r->o);
    *body = (fl_rd){ r->d + r->o, len, 0, 0, 0 }; r->o += len; return 1;
}

/* ---- 図形 ---- */
typedef struct { float *v; int n, cap; } vbuf;
typedef struct { fl_draw d; vbuf v; float px, py; float width; int used; } style;
typedef struct { style *s; int n, cap; } styles;
typedef struct { float *xy; int n, cap; fl_draw *draws; int dn, dcap; } build;

static void vpush(vbuf *b, float x, float y) {
    if (b->n + 2 > b->cap) { b->cap = b->cap ? b->cap * 2 : 48; b->v = realloc(b->v, sizeof(float) * (size_t)b->cap); }
    b->v[b->n++] = x; b->v[b->n++] = y;
}
static style *spush(styles *a) {
    if (a->n == a->cap) { a->cap = a->cap ? a->cap * 2 : 8; a->s = realloc(a->s, sizeof(style) * (size_t)a->cap); }
    style *s = &a->s[a->n++]; memset(s, 0, sizeof *s); return s;
}
static void rd_color(fl_rd *r, int alpha, float c[4]) { for (int i = 0; i < 3; i++) c[i] = rd_u8(r) / 255.f; c[3] = alpha ? rd_u8(r) / 255.f : 1; }
static fl_mat invert(fl_mat m) {
    float det = m.a * m.d - m.b * m.c; fl_mat r = { 0, 0, 0, 0, 0, 0 };
    if (fabsf(det) < 1e-12f) return r;
    r.a = m.d / det; r.b = -m.b / det; r.c = -m.c / det; r.d = m.a / det;
    r.tx = -(m.tx * r.a + m.ty * r.c); r.ty = -(m.tx * r.b + m.ty * r.d); return r;
}
static void rd_fill(fl_movie *m, fl_rd *r, int tag, fl_draw *d) {
    int alpha = tag >= 32, k = (int)rd_u8(r); d->color[3] = 1;
    if (k == 0) { d->paint = FL_SOLID; rd_color(r, alpha, d->color); }
    else if (k == 0x10 || k == 0x12 || k == 0x13) {
        d->paint = k == 0x10 ? FL_LINEAR : FL_RADIAL; fl_mat x = rd_mat(r);
        /* グラデーションの四角は ±16384 twip = ±819.2 ピクセル */
        x.a *= 819.2f; x.b *= 819.2f; x.c *= 819.2f; x.d *= 819.2f; d->inverse = invert(x);
        int n = (int)(rd_u8(r) & 15);
        for (int i = 0; i < n; i++) { float at = rd_u8(r) / 255.f, c[4]; rd_color(r, alpha, c); if (i < 15) { d->stop_at[i] = at; memcpy(d->stop_color[i], c, sizeof c); d->stops = i + 1; } }
        if (k == 0x13) rd_u16(r);
    } else if (k >= 0x40 && k <= 0x43) {
        unsigned id = rd_u16(r); fl_mat x = rd_mat(r);
        x.a /= 20; x.b /= 20; x.c /= 20; x.d /= 20; d->inverse = invert(x);
        d->paint = FL_BITMAP; d->repeat = !(k & 1); d->smooth = k < 0x42;
        if (m->chars[id].kind == CH_BITMAP) d->bitmap = m->chars[id].uid; else { d->paint = FL_SOLID; d->color[3] = 0; }
    } else r->bad = 1;
}
static void rd_styles(fl_movie *m, fl_rd *r, int tag, styles *fills, styles *lines) {
    unsigned n = rd_u8(r); if (n == 255) n = rd_u16(r);
    for (unsigned i = 0; i < n && !r->bad; i++) rd_fill(m, r, tag, &spush(fills)->d);
    n = rd_u8(r); if (n == 255) n = rd_u16(r);
    for (unsigned i = 0; i < n && !r->bad; i++) {
        style *s = spush(lines); s->width = rd_u16(r) / 20.f; s->d.stroke = 1; s->d.color[3] = 1;
        if (tag == 83) {
            unsigned a = rd_u8(r); rd_u8(r);
            if ((a >> 4 & 3) == 2) rd_u16(r);
            if (a & 8) rd_fill(m, r, tag, &s->d); else rd_color(r, 1, s->d.color);
        } else rd_color(r, tag >= 32, s->d.color);
        s->d.stroke = 1;
        if (s->width < 1) s->width = 1;
    }
}
static void fill_edge(style *s, float x0, float y0, float x1, float y1) {
    if (!s->used) { s->used = 1; s->px = x0; s->py = y0; }
    vpush(&s->v, s->px, s->py); vpush(&s->v, x0, y0); vpush(&s->v, x1, y1);
}
static void line_edge(style *s, float x0, float y0, float x1, float y1) {
    float w = s->width / 2, dx = x1 - x0, dy = y1 - y0, l = hypotf(dx, dy); s->used = 1;
    if (l > 1e-6f) {
        float nx = -dy / l * w, ny = dx / l * w;
        vpush(&s->v, x0 + nx, y0 + ny); vpush(&s->v, x0 - nx, y0 - ny); vpush(&s->v, x1 + nx, y1 + ny);
        vpush(&s->v, x1 + nx, y1 + ny); vpush(&s->v, x0 - nx, y0 - ny); vpush(&s->v, x1 - nx, y1 - ny);
    }
    int k = w < 1 ? 8 : w < 6 ? 16 : 32;     /* 角と端は丸 */
    for (int e = 0; e < 2; e++) {
        float cx = e ? x1 : x0, cy = e ? y1 : y0;
        for (int i = 0; i < k; i++) {
            float a = (float)(2 * M_PI * i / k), b = (float)(2 * M_PI * (i + 1) / k);
            vpush(&s->v, cx, cy); vpush(&s->v, cx + cosf(a) * w, cy + sinf(a) * w); vpush(&s->v, cx + cosf(b) * w, cy + sinf(b) * w);
        }
    }
}
static void flush(build *b, styles *a) {
    for (int i = 0; i < a->n; i++) {
        style *s = &a->s[i];
        if (s->v.n) {
            if (b->dn == b->dcap) { b->dcap = b->dcap ? b->dcap * 2 : 4; b->draws = realloc(b->draws, sizeof(fl_draw) * (size_t)b->dcap); }
            while (b->n + s->v.n > b->cap) { b->cap = b->cap ? b->cap * 2 : 256; b->xy = realloc(b->xy, sizeof(float) * (size_t)b->cap); }
            memcpy(b->xy + b->n, s->v.v, sizeof(float) * (size_t)s->v.n);
            fl_draw *d = &b->draws[b->dn++]; *d = s->d; d->first = b->n / 2; d->count = s->v.n / 2; b->n += s->v.n;
            d->box[0] = d->box[1] = 1e9f; d->box[2] = d->box[3] = -1e9f;
            for (int k = 0; k < s->v.n; k += 2) {
                float x = s->v.v[k], y = s->v.v[k + 1];
                if (x < d->box[0]) d->box[0] = x; if (x > d->box[2]) d->box[2] = x;
                if (y < d->box[1]) d->box[1] = y; if (y > d->box[3]) d->box[3] = y;
            }
        }
        free(s->v.v);
    }
    a->n = 0;
}
typedef struct { float sx, sy, tx, ty, tol; } place;
/* 塗りごとに「片側だけがその塗り」の辺を集める。辺の順番は問わないので、輪郭をつなぎ直さなくてよい */
static void rd_edges(fl_movie *m, fl_rd *r, int tag, styles *fills, styles *lines, build *b, place at) {
    int nf = (int)rd_bits(r, 4), nl = (int)rd_bits(r, 4); int32_t x = 0, y = 0; unsigned f0 = 0, f1 = 0, ln = 0;
    while (!r->bad) {
        int32_t x0 = x, y0 = y, cx = 0, cy = 0; int curve = 0;
        if (rd_bits(r, 1)) {
            int straight = (int)rd_bits(r, 1), n = (int)rd_bits(r, 4) + 2;
            if (straight) {
                if (rd_bits(r, 1)) { x += rd_sbits(r, n); y += rd_sbits(r, n); }
                else if (rd_bits(r, 1)) y += rd_sbits(r, n); else x += rd_sbits(r, n);
            } else { curve = 1; cx = x + rd_sbits(r, n); cy = y + rd_sbits(r, n); x = cx + rd_sbits(r, n); y = cy + rd_sbits(r, n); }
        } else {
            unsigned f = rd_bits(r, 5); if (!f) break;
            if (f & 1) { int n = (int)rd_bits(r, 5); x = rd_sbits(r, n); y = rd_sbits(r, n); }
            if (f & 2) f0 = rd_bits(r, nf);
            if (f & 4) f1 = rd_bits(r, nf);
            if (f & 8) ln = rd_bits(r, nl);
            if (f & 16 && b) {
                rd_align(r); flush(b, fills); flush(b, lines); rd_styles(m, r, tag, fills, lines);
                nf = (int)rd_bits(r, 4); nl = (int)rd_bits(r, 4);
            }
            continue;
        }
        style *a = f0 && f0 <= (unsigned)fills->n ? &fills->s[f0 - 1] : NULL, *c = f1 && f1 <= (unsigned)fills->n ? &fills->s[f1 - 1] : NULL;
        style *l = lines && ln && ln <= (unsigned)lines->n ? &lines->s[ln - 1] : NULL;
        if (a == c) a = c = NULL;
        if (!a && !c && !l) continue;
        int steps = 1;
        if (curve) { float dd = hypotf((float)(x0 - 2 * cx + x), (float)(y0 - 2 * cy + y)); steps = (int)ceilf(sqrtf(dd / (4 * at.tol))); if (steps < 1) steps = 1; if (steps > 48) steps = 48; }
        float px = x0 * at.sx + at.tx, py = y0 * at.sy + at.ty;
        for (int i = 1; i <= steps; i++) {
            float qx, qy;
            if (i == steps) { qx = (float)x; qy = (float)y; }
            else { float t = (float)i / steps, u = 1 - t; qx = u * u * x0 + 2 * u * t * cx + t * t * x; qy = u * u * y0 + 2 * u * t * cy + t * t * y; }
            qx = qx * at.sx + at.tx; qy = qy * at.sy + at.ty;
            if (a) fill_edge(a, px, py, qx, qy);
            if (c) fill_edge(c, px, py, qx, qy);
            if (l) line_edge(l, px, py, qx, qy);
            px = qx; py = qy;
        }
    }
}
static fl_mesh *finish(build *b, uint32_t uid) {
    fl_mesh *m = calloc(1, sizeof *m); m->id = uid; m->xy = b->xy; m->vertices = b->n / 2; m->draws = b->draws; m->draw_count = b->dn;
    if (b->dn) memcpy(m->box, b->draws[0].box, sizeof m->box);
    for (int i = 1; i < b->dn; i++) for (int k = 0; k < 4; k++) if (k < 2 ? b->draws[i].box[k] < m->box[k] : b->draws[i].box[k] > m->box[k]) m->box[k] = b->draws[i].box[k];
    return m;
}
static fl_mesh *shape_mesh(fl_movie *m, fl_char *c) {
    fl_rd r = { c->d, c->n, 0, 0, 0 }; float box[4]; rd_rect(&r, box);
    if (c->tag == 83) { rd_rect(&r, box); rd_u8(&r); }
    styles f = { 0 }, l = { 0 }; build b = { 0 }; rd_styles(m, &r, c->tag, &f, &l);
    rd_edges(m, &r, c->tag, &f, &l, &b, (place){ .05f, .05f, 0, 0, .5f });
    flush(&b, &f); flush(&b, &l); free(f.s); free(l.s); return finish(&b, c->uid);
}
/* フォントの字形の始まり。無ければ 0 */
static int glyph(fl_char *font, unsigned index, fl_rd *out) {
    if (font->kind != CH_FONT || font->n < 5) return 0;
    fl_rd r = { font->d, font->n, 0, 0, 0 }; unsigned flags = rd_u8(&r); rd_u8(&r); rd_skip(&r, rd_u8(&r));
    unsigned n = rd_u16(&r); if (index >= n || r.bad) return 0;
    size_t base = r.o; int wide = flags & 8; rd_skip(&r, index * (wide ? 4u : 2u)); size_t at = wide ? rd_u32(&r) : rd_u16(&r);
    if (r.bad || base + at >= font->n) return 0;
    *out = (fl_rd){ font->d + base + at, font->n - base - at, 0, 0, 0 }; return 1;
}
static fl_mesh *text_mesh(fl_movie *m, fl_char *c) {
    fl_rd r = { c->d, c->n, 0, 0, 0 }; float box[4]; rd_rect(&r, box); fl_mat t = rd_mat(&r);
    int gb = (int)rd_u8(&r), ab = (int)rd_u8(&r); build b = { 0 }; fl_char *font = NULL; float color[4] = { 0, 0, 0, 1 }, x = 0, y = 0, h = 0;
    while (!r.bad) {
        unsigned f = rd_u8(&r); if (!f) break;
        if (f & 8) font = &m->chars[rd_u16(&r)];
        if (f & 4) rd_color(&r, c->tag == 33, color);
        if (f & 1) x = (int16_t)rd_u16(&r) / 20.f;
        if (f & 2) y = (int16_t)rd_u16(&r) / 20.f;
        if (f & 8) h = rd_u16(&r) / 20.f;
        unsigned n = rd_u8(&r); styles s = { 0 }; memcpy(spush(&s)->d.color, color, sizeof color);
        for (unsigned i = 0; i < n && !r.bad; i++) {
            unsigned g = rd_bits(&r, gb); float adv = rd_sbits(&r, ab) / 20.f; fl_rd q;
            if (font && h > 0 && glyph(font, g, &q)) {
                float k = h / (font->tag == 75 ? 20480.f : 1024.f); rd_edges(m, &q, 2, &s, NULL, NULL, (place){ k, k, x, y, .04f / k });
            }
            x += adv;
        }
        rd_align(&r); flush(&b, &s); free(s.s);
    }
    for (int i = 0; i + 1 < b.n; i += 2) { float px = b.xy[i], py = b.xy[i + 1]; b.xy[i] = px * t.a + py * t.c + t.tx; b.xy[i + 1] = px * t.b + py * t.d + t.ty; }
    for (int i = 0; i < b.dn; i++) {
        fl_draw *d = &b.draws[i]; d->box[0] = d->box[1] = 1e9f; d->box[2] = d->box[3] = -1e9f;
        for (int k = d->first; k < d->first + d->count; k++) { float *p = b.xy + 2 * k; if (p[0] < d->box[0]) d->box[0] = p[0]; if (p[0] > d->box[2]) d->box[2] = p[0]; if (p[1] < d->box[1]) d->box[1] = p[1]; if (p[1] > d->box[3]) d->box[3] = p[1]; }
    }
    return finish(&b, c->uid);
}
fl_mesh *fl_char_mesh(fl_movie *m, fl_char *c) {
    if (!c->mesh) c->mesh = c->kind == CH_SHAPE ? shape_mesh(m, c) : c->kind == CH_TEXT ? text_mesh(m, c) : NULL;
    return c->mesh;
}
int fl_mesh_hit(const fl_mesh *mesh, float x, float y) {
    if (!mesh || x < mesh->box[0] || y < mesh->box[1] || x > mesh->box[2] || y > mesh->box[3]) return 0;
    for (int i = 0; i < mesh->draw_count; i++) {
        const fl_draw *d = &mesh->draws[i]; int in = 0;
        for (int k = 0; k + 3 <= d->count; k += 3) {
            const float *t = mesh->xy + 2 * (d->first + k);
            if (d->stroke) {
                float e0 = (t[2] - t[0]) * (y - t[1]) - (t[3] - t[1]) * (x - t[0]), e1 = (t[4] - t[2]) * (y - t[3]) - (t[5] - t[3]) * (x - t[2]), e2 = (t[0] - t[4]) * (y - t[5]) - (t[1] - t[5]) * (x - t[4]);
                if ((e0 >= 0 && e1 >= 0 && e2 >= 0) || (e0 <= 0 && e1 <= 0 && e2 <= 0)) return 1;
            } else if ((t[3] > y) != (t[5] > y) && x < (t[4] - t[2]) * (y - t[3]) / (t[5] - t[3]) + t[2]) in = !in;
        }
        if (in) return 1;
    }
    return 0;
}

/* ---- 画像 ---- */
void fl_bitmap_free(fl_bitmap *b) { free(b->bgra); free(b->jpeg); free(b->alpha); memset(b, 0, sizeof *b); }
static uint8_t *inflate_all(const uint8_t *d, size_t n, size_t want) {
    uint8_t *o = calloc(1, want ? want : 1); uLongf got = (uLongf)want; z_stream z = { 0 };
    if (!o || inflateInit(&z) != Z_OK) { free(o); return NULL; }
    z.next_in = (Bytef *)d; z.avail_in = (uInt)n; z.next_out = o; z.avail_out = (uInt)want; int e = inflate(&z, Z_FINISH); got = z.total_out; inflateEnd(&z);
    if (e != Z_STREAM_END && got < want) { free(o); return NULL; }
    return o;
}
/* JPEG の表と本体が別々の SOI/EOI を持つことがあるので、1 つの JPEG につなぎ直す */
static size_t join_jpeg(uint8_t *out, const uint8_t *d, size_t n) {
    size_t w = 0; out[w++] = 0xFF; out[w++] = 0xD8; size_t i = 0;
    while (i + 4 <= n) {
        if (d[i] != 0xFF) { i++; continue; }
        uint8_t t = d[i + 1];
        if (t == 0xFF) { i++; continue; }
        if (t == 0xD8 || t == 0xD9) { i += 2; continue; }
        if (t == 0xDA) { memcpy(out + w, d + i, n - i); return w + n - i; }
        size_t l = 2 + ((size_t)d[i + 2] << 8 | d[i + 3]); if (l > n - i) break;
        memcpy(out + w, d + i, l); w += l; i += l;
    }
    return w;
}
int fl_char_bitmap(fl_movie *m, fl_char *c, fl_bitmap *out) {
    memset(out, 0, sizeof *out); if (c->kind != CH_BITMAP) return 0;
    if (c->tag == 20 || c->tag == 36) {
        if (c->n < 6) return 0;
        int f = c->d[0], w = c->d[1] | c->d[2] << 8, h = c->d[3] | c->d[4] << 8, a = c->tag == 36; size_t px = (size_t)w * (size_t)h;
        if (!px || px > 1u << 26) return 0;
        out->width = w; out->height = h;
        if (f == 5) {
            uint8_t *s = inflate_all(c->d + 5, c->n - 5, px * 4); if (!s) return 0;
            for (size_t i = 0; i < px; i++) { uint8_t *p = s + 4 * i, t0 = p[0], t1 = p[1]; p[0] = p[3]; p[3] = a ? t0 : 255; p[1] = p[2]; p[2] = t1; }
            out->bgra = s; return 1;
        }
        if (f == 3) {
            int n = c->d[5] + 1, e = a ? 4 : 3; size_t row = ((size_t)w + 3) & ~(size_t)3; uint8_t *s = inflate_all(c->d + 6, c->n - 6, (size_t)(n * e) + row * (size_t)h);
            if (!s) return 0;
            out->bgra = malloc(px * 4);
            for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
                int i = s[(size_t)(n * e) + row * (size_t)y + (size_t)x]; const uint8_t *q = s + (i < n ? i : 0) * e; uint8_t *p = out->bgra + 4 * ((size_t)y * (size_t)w + (size_t)x);
                p[0] = q[2]; p[1] = q[1]; p[2] = q[0]; p[3] = a ? q[3] : 255;
            }
            free(s); return 1;
        }
        return 0;
    }
    const uint8_t *d = c->d; size_t n = c->n, alpha = 0, an = 0;
    if (c->tag == 35) { if (n < 4) return 0; size_t j = d[0] | d[1] << 8 | d[2] << 16 | (size_t)d[3] << 24; d += 4; n -= 4; if (j > n) return 0; alpha = j; an = n - j; n = j; }
    size_t tn = c->tag == 6 ? m->jpeg_tables_size : 0; uint8_t *all = malloc(tn + n + 1);
    if (tn) memcpy(all, m->jpeg_tables, tn);
    memcpy(all + tn, d, n); out->jpeg = malloc(tn + n + 4); out->jpeg_size = join_jpeg(out->jpeg, all, tn + n); free(all);
    for (size_t i = 2; i + 9 < out->jpeg_size;) {      /* 大きさは SOF にある */
        uint8_t *p = out->jpeg + i; if (p[0] != 0xFF || p[1] == 0xDA) break;
        if (p[1] >= 0xC0 && p[1] <= 0xCF && p[1] != 0xC4 && p[1] != 0xC8 && p[1] != 0xCC) { out->height = p[5] << 8 | p[6]; out->width = p[7] << 8 | p[8]; break; }
        i += 2 + ((size_t)p[2] << 8 | p[3]);
    }
    if (!out->width || !out->height) { fl_bitmap_free(out); return 0; }
    if (an) { out->alpha_size = (size_t)out->width * (size_t)out->height; out->alpha = inflate_all(d + alpha, an, out->alpha_size); }
    return 1;
}

/* ---- 映像全体 ---- */
static void rd_timeline(fl_timeline *t, const uint8_t *d, size_t n, int frames) {
    t->d = d; t->n = n; t->at = calloc((size_t)frames + 2, sizeof(size_t)); int f = 0, code; fl_rd r = { d, n, 0, 0, 0 }, b;
    while (rd_tag(&r, &code, &b)) {
        if (code == 0) break;
        if (code == 1) { if (f < frames) t->at[++f] = r.o; }
        else if (code == 43) {
            const char *s = rd_str(&b); if (t->label_count % 32 == 0) t->labels = realloc(t->labels, sizeof(fl_label) * (size_t)(t->label_count + 32));
            t->labels[t->label_count++] = (fl_label){ s, f + 1 };
        }
    }
    t->frames = f > 0 ? f : 1; if (!f) t->at[1] = r.o;
}
fl_movie *fl_movie_open(const uint8_t *swf, size_t size, const char *url, uint32_t *uid) {
    if (size < 21 || swf[1] != 'W' || swf[2] != 'S' || (swf[0] != 'F' && swf[0] != 'C')) return NULL;
    size_t full = swf[4] | swf[5] << 8 | swf[6] << 16 | (size_t)swf[7] << 24; if (full < 21 || full > 1u << 30) return NULL;
    uint8_t *data;
    if (swf[0] == 'C') data = inflate_all(swf + 8, size - 8, full - 8);
    else { if (full > size) full = size; data = malloc(full - 8); if (data) memcpy(data, swf + 8, full - 8); }
    if (!data) return NULL;
    fl_movie *m = calloc(1, sizeof *m); m->data = data; m->size = full - 8; m->version = swf[3]; m->url = strdup(url ? url : "");
    m->background[0] = m->background[1] = m->background[2] = m->background[3] = 1;
    fl_rd r = { data, m->size, 0, 0, 0 }, b; rd_rect(&r, m->box); unsigned lo = rd_u8(&r); m->rate = rd_u8(&r) + lo / 256.f; int frames = (int)rd_u16(&r), code; size_t start = r.o;
    while (rd_tag(&r, &code, &b)) {
        if (code == 0) break;
        int kind = CH_NONE;
        switch (code) {
            case 2: case 22: case 32: case 83: kind = CH_SHAPE; break;
            case 6: case 20: case 21: case 35: case 36: kind = CH_BITMAP; break;
            case 11: case 33: kind = CH_TEXT; break;
            case 37: kind = CH_EDIT; break;
            case 34: kind = CH_BUTTON; break;
            case 39: kind = CH_SPRITE; break;
            case 14: kind = CH_SOUND; break;
            case 48: case 75: kind = CH_FONT; break;
            case 8: m->jpeg_tables = b.d; m->jpeg_tables_size = b.n; break;
            case 9: rd_color(&b, 0, m->background); break;
            case 17: { fl_char *c = &m->chars[rd_u16(&b)]; c->button_sound = b.d + b.o; c->button_sound_size = b.n - b.o; break; }
            case 56: {
                unsigned n = rd_u16(&b);
                for (unsigned i = 0; i < n && !b.bad; i++) { int id = (int)rd_u16(&b); const char *s = rd_str(&b); m->exports = realloc(m->exports, sizeof(fl_export) * (size_t)(m->export_count + 1)); m->exports[m->export_count++] = (fl_export){ s, id }; }
            }
        }
        if (kind && b.n >= 2) {
            fl_char *c = &m->chars[rd_u16(&b)]; c->kind = kind; c->tag = code; c->d = b.d + 2; c->n = b.n - 2; c->uid = (*uid)++;
            if (kind == CH_SPRITE) { int f = (int)rd_u16(&b); c->timeline = calloc(1, sizeof(fl_timeline)); rd_timeline(c->timeline, b.d + b.o, b.n - b.o, f); }
        }
    }
    rd_timeline(&m->root, data + start, m->size - start, frames); return m;
}
static void free_timeline(fl_timeline *t) { free(t->at); free(t->labels); }
void fl_movie_free(fl_movie *m) {
    for (int i = 0; i < 65536; i++) {
        fl_char *c = &m->chars[i]; if (c->timeline) { free_timeline(c->timeline); free(c->timeline); }
        if (c->mesh) { free(c->mesh->xy); free(c->mesh->draws); free(c->mesh); }
    }
    for (int i = 0; i < 256; i++) for (fl_pool *p = m->pools[i], *n; p; p = n) { n = p->next; free(p->str); free(p); }
    free_timeline(&m->root); free(m->exports); free(m->url); free(m->data); free(m);
}
