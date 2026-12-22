/* 表示リスト・タイムライン・ActionScript 1/2。
   メモリは全部 cell として持ち、fl_frame の最初 (スクリプトが動いていないとき) にだけ使わないものを捨てる。 */
#include "fl_swf.h"
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <time.h>

typedef struct cell { struct cell *next; uint8_t is_str, mark; } cell;
typedef struct str { cell c; uint32_t hash; int len; char s[]; } str;
typedef struct obj obj; typedef struct node node;
enum { V_UNDEF, V_NULL, V_BOOL, V_NUM, V_STR, V_OBJ };
typedef struct { uint8_t t; union { double n; int b; str *s; obj *o; }; } val;
typedef struct { str *k; val v; } prop;
enum { O_PLAIN, O_FUNC, O_SOUND, O_SHARED, O_NODE, O_CLASS_SOUND, O_CLASS_OBJECT, O_CLASS_SHARED, O_MATH };
struct obj {
    cell c; uint8_t cls; prop *p; int n, cap;
    obj *link;                                      /* 関数と局所変数: 外側の変数  SharedObject: data */
    /* 関数 */
    fl_movie *movie; const uint8_t *code, *params; size_t code_n; int nparams, v2, nregs, flags; fl_pool *pool; node *base;
    /* Sound */
    node *owner; float volume; uint32_t sound; char *url;
    /* SharedObject */
    str *name; int dirty;
};
typedef struct { const uint8_t *d; size_t n; uint32_t events; } clip_event;
enum { N_SHAPE, N_EDIT, N_BUTTON, N_CLIP };
struct node {
    obj o; int kind; node *parent; node **kids; int nkids, ckids;
    int depth, clip_depth, place_frame, removed, scripted, visible, enabled; str *name;
    fl_movie *movie; fl_char *ch; fl_mat m; fl_cx cx; int alpha;       /* alpha: 256 で等倍 */
    int blend; fl_filter *filters; int nfilters;
    /* クリップ */
    fl_timeline *tl; int cur, playing, inited, lockroot, loading; clip_event *ev; int nev; node *enext, *eprev; int listed;
    /* ボタン */
    int state, record;
    /* 文字 */
    char *text, *var; float fsize, fcolor[4]; int bold, align; float fbox[4];
};
typedef struct { node *clip; fl_movie *m; const uint8_t *d; size_t n; obj *fn; } action;
typedef struct { int id; uint32_t sound; node *owner; obj *so; } voice;
typedef struct { int id; node *clip; char *url; } request;
struct fl_player {
    fl_host h; cell *cells; int ncells, gc_at; fl_movie *movies, *boot; node *root, *exec; obj *globals; fl_timeline empty;
    uint32_t uid; int next_voice, next_request, depth, errors, over; double time; unsigned seed;
    action *q; int qh, qt, qc; val stack[1024]; int sp; val regs[4]; int steps;
    voice *voices; int nv; request *reqs; int nr; obj **saves; int nsaves;
    node *hover, *press; float mx, my; int down; int hold[8], nhold;
    fl_scene scene; fl_cmd *cmds; int nc, cc; fl_filter *fs; int nf, cf; char *tx; int nt, ct;
    char said[64][48]; int nsaid;
};
#define UNDEF ((val){ .t = V_UNDEF })
static val vnum(double n) { return (val){ .t = V_NUM, .n = n }; }
static val vbool(int b) { return (val){ .t = V_BOOL, .b = !!b }; }
static val vobj(void *o) { return o ? (val){ .t = V_OBJ, .o = o } : UNDEF; }
static val vstr(str *s) { return (val){ .t = V_STR, .s = s }; }

/* 同じことは 1 度だけ知らせる */
static void complain(fl_player *p, const char *f, ...) {
    char b[160]; va_list a; va_start(a, f); vsnprintf(b, sizeof b, f, a); va_end(a); p->errors++;
    for (int i = 0; i < p->nsaid; i++) if (!strncmp(p->said[i], b, 47)) return;
    if (p->nsaid < 64) snprintf(p->said[p->nsaid++], 48, "%s", b);
    if (p->h.log) p->h.log(p->h.context, b);
}

/* ---- 文字列とオブジェクト ---- */
static uint32_t hash(const char *s, int n) { uint32_t h = 2166136261u; for (int i = 0; i < n; i++) h = (h ^ (uint8_t)s[i]) * 16777619u; return h; }
static void *cell_new(fl_player *p, size_t n, int is_str) { cell *c = calloc(1, n); c->is_str = (uint8_t)is_str; c->next = p->cells; p->cells = c; p->ncells++; return c; }
static str *str_n(fl_player *p, const char *s, int n) { str *r = cell_new(p, sizeof(str) + (size_t)n + 1, 1); memcpy(r->s, s, (size_t)n); r->len = n; r->hash = hash(s, n); return r; }
static str *str_c(fl_player *p, const char *s) { return str_n(p, s, (int)strlen(s)); }
static obj *obj_new(fl_player *p, int cls) { obj *o = cell_new(p, cls == O_NODE ? sizeof(node) : sizeof(obj), 0); o->cls = (uint8_t)cls; return o; }
static prop *find_n(obj *o, const char *s, int n) { uint32_t h = hash(s, n); for (int i = 0; i < o->n; i++) if (o->p[i].k->hash == h && o->p[i].k->len == n && !memcmp(o->p[i].k->s, s, (size_t)n)) return &o->p[i]; return NULL; }
static prop *find(obj *o, const char *s) { return find_n(o, s, (int)strlen(s)); }
static void put(obj *o, str *k, val v) {
    prop *f = find_n(o, k->s, k->len); if (f) { f->v = v; return; }
    if (o->n == o->cap) { o->cap = o->cap ? o->cap * 2 : 8; o->p = realloc(o->p, sizeof(prop) * (size_t)o->cap); }
    o->p[o->n++] = (prop){ k, v };
}
static int drop(obj *o, const char *s) { prop *f = find(o, s); if (!f) return 0; memmove(f, f + 1, (size_t)(o->p + o->n - f - 1) * sizeof(prop)); o->n--; return 1; }

/* ---- 変換 ---- */
static double to_num(val v) {
    switch (v.t) {
        case V_NUM: return v.n; case V_BOOL: return v.b;
        case V_STR: { char *e; if (!v.s->len) return NAN; double d = strtod(v.s->s, &e); while (*e == ' ') e++; return *e ? NAN : d; }
        default: return NAN;
    }
}
static int to_bool(val v) { return v.t == V_BOOL ? v.b : v.t == V_NUM ? v.n == v.n && v.n != 0 : v.t == V_STR ? v.s->len > 0 : v.t == V_OBJ; }
static int32_t to_int(val v) { double d = to_num(v); if (!isfinite(d)) return 0; d = fmod(trunc(d), 4294967296.0); if (d < 0) d += 4294967296.0; return (int32_t)(uint32_t)d; }
static int path_of(node *n, char *b, int cap) { if (!n->parent) return snprintf(b, (size_t)cap, "_level0"); int k = path_of(n->parent, b, cap); return k < cap ? k + snprintf(b + k, (size_t)(cap - k), ".%s", n->name ? n->name->s : "") : k; }
static str *to_str(fl_player *p, val v) {
    char b[512];
    switch (v.t) {
        case V_STR: return v.s; case V_UNDEF: return str_c(p, "undefined"); case V_NULL: return str_c(p, "null"); case V_BOOL: return str_c(p, v.b ? "true" : "false");
        case V_NUM:
            if (v.n != v.n) return str_c(p, "NaN");
            if (isinf(v.n)) return str_c(p, v.n < 0 ? "-Infinity" : "Infinity");
            if (v.n == trunc(v.n) && fabs(v.n) < 1e15) snprintf(b, sizeof b, "%.0f", v.n == 0 ? 0.0 : v.n); else snprintf(b, sizeof b, "%.15g", v.n);
            return str_c(p, b);
        default: if (v.o->cls == O_NODE) { path_of((node *)v.o, b, sizeof b); return str_c(p, b); } return str_c(p, v.o->cls == O_FUNC ? "[type Function]" : "[object Object]");
    }
}
static int str_eq(str *a, str *b) { return a == b || (a->len == b->len && a->hash == b->hash && !memcmp(a->s, b->s, (size_t)a->len)); }
static int strict_eq(val a, val b) {
    if (a.t != b.t) return 0;
    return a.t == V_NUM ? a.n == b.n : a.t == V_BOOL ? a.b == b.b : a.t == V_STR ? str_eq(a.s, b.s) : a.t == V_OBJ ? a.o == b.o : 1;
}
static int loose_eq(val a, val b) {
    if (a.t == b.t) return strict_eq(a, b);
    if (a.t <= V_NULL && b.t <= V_NULL) return 1;
    if (a.t <= V_NULL || b.t <= V_NULL || a.t == V_OBJ || b.t == V_OBJ) return 0;
    return to_num(a) == to_num(b);
}
static val less(fl_player *p, val a, val b) {
    (void)p; if (a.t == V_STR && b.t == V_STR) return vbool(strcmp(a.s->s, b.s->s) < 0);
    double x = to_num(a), y = to_num(b); return x != x || y != y ? UNDEF : vbool(x < y);
}

/* ---- 行列 ---- */
static fl_mat mat_mul(fl_mat o, fl_mat i) {      /* 内側 i を先に掛ける */
    return (fl_mat){ o.a * i.a + o.c * i.b, o.b * i.a + o.d * i.b, o.a * i.c + o.c * i.d, o.b * i.c + o.d * i.d, o.a * i.tx + o.c * i.ty + o.tx, o.b * i.tx + o.d * i.ty + o.ty };
}
static int mat_inv(fl_mat m, float x, float y, float *ox, float *oy) {
    float det = m.a * m.d - m.b * m.c; if (fabsf(det) < 1e-12f) return 0;
    x -= m.tx; y -= m.ty; *ox = (m.d * x - m.c * y) / det; *oy = (m.a * y - m.b * x) / det; return 1;
}
static const fl_mat MAT1 = { 1, 0, 0, 1, 0, 0 }; static const fl_cx CX1 = { { 1, 1, 1, 1 }, { 0, 0, 0, 0 } };
static fl_cx cx_mul(fl_cx o, fl_cx i) { fl_cx r = { { 0 }, { 0 } }; for (int k = 0; k < 4; k++) { r.mul[k] = o.mul[k] * i.mul[k]; r.add[k] = o.mul[k] * i.add[k] + o.add[k]; } return r; }
static void set_cx(node *n, fl_cx c) { n->cx = c; n->alpha = (int)lroundf(c.mul[3] * 256); }
static void box_add(float b[4], const float s[4], fl_mat m) {
    for (int i = 0; i < 4; i++) {
        float x = s[i & 1 ? 2 : 0], y = s[i & 2 ? 3 : 1], X = m.a * x + m.c * y + m.tx, Y = m.b * x + m.d * y + m.ty;
        if (X < b[0]) b[0] = X; if (Y < b[1]) b[1] = Y; if (X > b[2]) b[2] = X; if (Y > b[3]) b[3] = Y;
    }
}
static void bounds(node *n, fl_mat m, float b[4]) {
    if (n->kind == N_SHAPE) { fl_mesh *q = fl_char_mesh(n->movie, n->ch); if (q && q->draw_count) box_add(b, q->box, m); }
    else if (n->kind == N_EDIT) box_add(b, n->fbox, m);
    for (int i = 0; i < n->nkids; i++) bounds(n->kids[i], mat_mul(m, n->kids[i]->m), b);
}

/* ---- 音 ---- */
static void voice_drop(fl_player *p, int i) { memmove(p->voices + i, p->voices + i + 1, (size_t)(p->nv - i - 1) * sizeof(voice)); p->nv--; }
static void voices_stop(fl_player *p, node *owner, uint32_t sound, int all) {
    for (int i = p->nv - 1; i >= 0; i--) {
        voice *v = &p->voices[i];
        if (all || (owner && v->owner == owner) || (sound && v->sound == sound)) { int id = v->id; voice_drop(p, i); if (p->h.sound_stop) p->h.sound_stop(p->h.context, id); }
    }
}
static void voice_start(fl_player *p, fl_voice v, node *owner, obj *so) {
    v.voice = ++p->next_voice; p->voices = realloc(p->voices, sizeof(voice) * (size_t)(p->nv + 1)); p->voices[p->nv++] = (voice){ v.voice, v.sound, owner, so };
    if (p->h.sound_start) p->h.sound_start(p->h.context, &v);
}
static void sound_info(fl_player *p, uint32_t sound, fl_rd *r) {
    unsigned f = rd_u8(r); fl_voice v = { .sound = sound, .loops = 1, .volume = 1 }; uint32_t env[255 * 3];
    if (f & 1) v.in = rd_u32(r);
    if (f & 2) v.out = rd_u32(r);
    if (f & 4) { v.loops = (int)rd_u16(r); if (v.loops < 1) v.loops = 1; }
    if (f & 8) { v.env_count = (int)rd_u8(r); for (int i = 0; i < v.env_count; i++) { env[3 * i] = rd_u32(r); env[3 * i + 1] = rd_u16(r); env[3 * i + 2] = rd_u16(r); } v.env = env; }
    if (f & 32) { voices_stop(p, NULL, sound, 0); return; }
    if (f & 16) for (int i = 0; i < p->nv; i++) if (p->voices[i].sound == sound) return;
    voice_start(p, v, NULL, NULL);
}
static void sound_tag(fl_player *p, fl_movie *m, fl_rd r) { fl_char *c = &m->chars[rd_u16(&r)]; if (c->kind == CH_SOUND) sound_info(p, c->uid, &r); }

/* ---- 表示リスト ---- */
static void clip_run(fl_player *p, node *n);
static void queue(fl_player *p, action a) { if (p->qt == p->qc) { p->qc = p->qc ? p->qc * 2 : 64; p->q = realloc(p->q, sizeof(action) * (size_t)p->qc); } p->q[p->qt++] = a; }
static int kid_at(node *n, int depth, int *at) { int i = 0; while (i < n->nkids && n->kids[i]->depth < depth) i++; *at = i; return i < n->nkids && n->kids[i]->depth == depth; }
static void unlist(fl_player *p, node *n) { if (!n->listed) return; if (n->eprev) n->eprev->enext = n->enext; else p->exec = n->enext; if (n->enext) n->enext->eprev = n->eprev; n->listed = 0; n->enext = n->eprev = NULL; }
static void enlist(fl_player *p, node *n) { n->eprev = NULL; n->enext = p->exec; if (p->exec) p->exec->eprev = n; p->exec = n; n->listed = 1; }
static void retire(fl_player *p, node *n) {
    for (int i = 0; i < n->nkids; i++) retire(p, n->kids[i]);
    n->removed = 1; unlist(p, n); voices_stop(p, n, 0, 0);
    if (p->hover == n) p->hover = NULL;
    if (p->press == n) p->press = NULL;
}
static void remove_kid(fl_player *p, node *n, int i) { node *k = n->kids[i]; memmove(n->kids + i, n->kids + i + 1, (size_t)(n->nkids - i - 1) * sizeof(node *)); n->nkids--; retire(p, k); }
static void remove_kids(fl_player *p, node *n) { while (n->nkids) remove_kid(p, n, n->nkids - 1); }
static void add_kid(fl_player *p, node *n, node *k) {
    int at; if (kid_at(n, k->depth, &at)) remove_kid(p, n, at);
    if (n->nkids == n->ckids) { n->ckids = n->ckids ? n->ckids * 2 : 8; n->kids = realloc(n->kids, sizeof(node *) * (size_t)n->ckids); }
    memmove(n->kids + at + 1, n->kids + at, (size_t)(n->nkids - at) * sizeof(node *)); n->kids[at] = k; n->nkids++; k->parent = n;
}
static node *node_new(fl_player *p, int kind) { node *n = (node *)obj_new(p, O_NODE); n->kind = kind; n->m = MAT1; n->cx = CX1; n->alpha = 256; n->visible = n->enabled = 1; n->cur = 0; n->playing = 1; return n; }

static float fixed(fl_rd *r) { return (int32_t)rd_u32(r) / 65536.f; }
static void rgba(fl_rd *r, float c[4]) { for (int i = 0; i < 4; i++) c[i] = rd_u8(r) / 255.f; }
static fl_filter *rd_filters(fl_rd *r, int *count) {
    int n = (int)rd_u8(r), k = 0; fl_filter *a = calloc((size_t)n + 1, sizeof *a);
    for (int i = 0; i < n && !r->bad; i++) {
        fl_filter f = { .kind = (int)rd_u8(r), .strength = 1, .passes = 1 }; unsigned g;
        switch (f.kind) {
            case FL_FILTER_SHADOW: case FL_FILTER_GLOW: case FL_FILTER_BEVEL: {
                if (f.kind == FL_FILTER_BEVEL) rgba(r, f.color2);      /* 仕様書と逆で、明るい側が先 */
                rgba(r, f.color); f.blur_x = fixed(r); f.blur_y = fixed(r);
                if (f.kind != FL_FILTER_GLOW) { float a2 = fixed(r), d = fixed(r); f.dx = cosf(a2) * d; f.dy = sinf(a2) * d; }
                f.strength = rd_u16(r) / 256.f; g = rd_u8(r); f.inner = g >> 7; f.knockout = g >> 6 & 1; f.hide_source = !(g >> 5 & 1);
                if (f.kind == FL_FILTER_BEVEL) { f.on_top = g >> 4 & 1; f.passes = (int)(g & 15); } else f.passes = (int)(g & 31);
                break;
            }
            case FL_FILTER_BLUR: f.blur_x = fixed(r); f.blur_y = fixed(r); f.passes = (int)(rd_u8(r) >> 3); break;
            case FL_FILTER_MATRIX: for (int j = 0; j < 20; j++) { union { uint32_t u; float f; } u = { rd_u32(r) }; f.matrix[j] = u.f; } break;
            default: r->bad = 1; continue;
        }
        if (f.passes < 1) f.passes = 1;
        a[k++] = f;
    }
    *count = k; return a;
}

typedef struct {
    int depth, move, has_id, id, has_m, has_cx, has_name, has_clip, has_blend, clip_depth, blend, frame, live; fl_mat m; fl_cx cx; const char *name;
    fl_rd filters; int has_filters; fl_rd events; int has_events;
} place;
static place rd_place(fl_rd r, int code) {
    place a = { 0 }; unsigned f = rd_u8(&r), g = code == 70 ? rd_u8(&r) : 0; a.depth = (int)rd_u16(&r); a.move = f & 1;
    if ((g & 8) || ((g & 16) && (f & 2))) rd_str(&r);
    if (f & 2) { a.has_id = 1; a.id = (int)rd_u16(&r); }
    if (f & 4) { a.has_m = 1; a.m = rd_mat(&r); }
    if (f & 8) { a.has_cx = 1; a.cx = rd_cx(&r, 1); }
    if (f & 16) rd_u16(&r);
    if (f & 32) { a.has_name = 1; a.name = rd_str(&r); }
    if (f & 64) { a.has_clip = 1; a.clip_depth = (int)rd_u16(&r); }
    if (g & 1) { a.has_filters = 1; a.filters = r; int n; free(rd_filters(&r, &n)); }
    if (g & 2) { a.has_blend = 1; a.blend = (int)rd_u8(&r); }
    if (g & 4) rd_u8(&r);
    if (f & 128) { a.has_events = 1; a.events = r; }
    return a;
}
static void apply_place(node *n, const place *a) {
    if (n->scripted) return;       /* スクリプトが動かしたものは、もうタイムラインに従わない */
    if (a->has_m) n->m = a->m;
    if (a->has_cx) set_cx(n, a->cx);
    if (a->has_blend) n->blend = a->blend;
    if (a->has_filters) { fl_rd r = a->filters; free(n->filters); n->filters = rd_filters(&r, &n->nfilters); }
}
static void button_state(fl_player *p, node *n, int state);
/* 文字欄の初めの HTML から、文字と最初の書式だけを取り出す */
static void html_text(node *n, const char *s) {
    char *o = n->text = malloc(strlen(s) + 1); int first = 1;
    while (*s) {
        if (*s == '<') {
            const char *e = strchr(s, '>'); if (!e) break;
            if (first && !strncasecmp(s, "<font", 5)) {
                const char *q = strstr(s, "size=\""); if (q && q < e) n->fsize = strtof(q + 6, NULL);
                q = strstr(s, "color=\"#"); if (q && q < e) { long c = strtol(q + 8, NULL, 16); n->fcolor[0] = (c >> 16 & 255) / 255.f; n->fcolor[1] = (c >> 8 & 255) / 255.f; n->fcolor[2] = (c & 255) / 255.f; }
            }
            if (first && !strncasecmp(s, "<b>", 3)) n->bold = 1;
            if (!strncasecmp(s, "</p>", 4) && e[1]) *o++ = '\n';
            s = e + 1; continue;
        }
        first = 0;
        if (*s == '&') {
            static const char *const k[] = { "&lt;", "<", "&gt;", ">", "&quot;", "\"", "&apos;", "'", "&nbsp;", " ", "&amp;", "&" }; int hit = 0;
            for (int i = 0; i < 12; i += 2) if (!strncmp(s, k[i], strlen(k[i]))) { *o++ = k[i + 1][0]; s += strlen(k[i]); hit = 1; break; }
            if (hit) continue;
        }
        *o++ = *s++;
    }
    *o = 0;
}
static void edit_init(node *n) {
    fl_rd r = { n->ch->d, n->ch->n, 0, 0, 0 }; rd_rect(&r, n->fbox); unsigned a = rd_u8(&r), b = rd_u8(&r); n->fsize = 12; n->fcolor[3] = 1;
    if (a & 1) { fl_char *f = &n->movie->chars[rd_u16(&r)]; n->fsize = rd_u16(&r) / 20.f; if (f->kind == CH_FONT && f->n) n->bold = f->d[0] & 1; }
    if (b & 128) rd_str(&r);
    if (a & 4) rgba(&r, n->fcolor);
    if (a & 2) rd_u16(&r);
    if (b & 32) { n->align = (int)rd_u8(&r); rd_skip(&r, 8); }
    n->var = strdup(rd_str(&r)); const char *t = a & 128 ? rd_str(&r) : "";
    if (b & 2) html_text(n, t); else n->text = strdup(t);
}
static node *char_node(fl_player *p, fl_movie *m, int id) {
    fl_char *c = &m->chars[id & 65535]; int kind = c->kind == CH_SPRITE ? N_CLIP : c->kind == CH_BUTTON ? N_BUTTON : c->kind == CH_EDIT ? N_EDIT : c->kind == CH_SHAPE || c->kind == CH_TEXT ? N_SHAPE : -1;
    if (kind < 0) return NULL;
    node *n = node_new(p, kind); n->movie = m; n->ch = c;
    if (kind == N_CLIP) n->tl = c->timeline;
    if (kind == N_EDIT) edit_init(n);
    return n;
}
static void born(fl_player *p, node *n) {
    if (n->kind == N_CLIP) { enlist(p, n); clip_run(p, n); }
    else if (n->kind == N_BUTTON) { n->state = 0; button_state(p, n, 1); }
}
static node *instantiate(fl_player *p, node *n, const place *a, int frame) {
    node *k = char_node(p, n->movie, a->id); int at, had = kid_at(n, a->depth, &at);
    if (!k) { if (had && !a->move) remove_kid(p, n, at); return NULL; }
    k->depth = a->depth; k->place_frame = frame;
    if (had && a->move) { node *o = n->kids[at]; k->m = o->m; k->cx = o->cx; k->alpha = o->alpha; k->clip_depth = o->clip_depth; k->name = o->name; k->blend = o->blend; if (o->nfilters) { k->nfilters = o->nfilters; k->filters = malloc(sizeof(fl_filter) * (size_t)o->nfilters); memcpy(k->filters, o->filters, sizeof(fl_filter) * (size_t)o->nfilters); } }
    apply_place(k, a);
    if (a->has_clip) k->clip_depth = a->clip_depth;
    if (a->has_name && a->name[0]) k->name = str_c(p, a->name);
    if (a->has_events && k->kind == N_CLIP) {
        fl_rd r = a->events; int wide = n->movie->version > 5; rd_u16(&r); if (wide) rd_u32(&r); else rd_u16(&r);
        while (!r.bad) {
            uint32_t e = wide ? rd_u32(&r) : rd_u16(&r); if (!e) break;
            uint32_t len = rd_u32(&r); size_t o = r.o, skip = 0; if (len > r.n - r.o) break;
            if (e & 0x20000 && len) { e = (e & ~0xFF000000u) | (uint32_t)r.d[o] << 24; skip = 1; } else e &= 0x00FFFFFF;
            k->ev = realloc(k->ev, sizeof(clip_event) * (size_t)(k->nev + 1)); k->ev[k->nev++] = (clip_event){ r.d + o + skip, len - skip, e }; r.o = o + len;
        }
    }
    add_kid(p, n, k); born(p, k); return k;
}

/* ---- タイムライン ---- */
/* frame (1 から) のタグ。kinds: 1 表示  2 スクリプト  4 音 */
static void run_tags(fl_player *p, node *n, int frame, int kinds) {
    fl_timeline *t = n->tl; if (!t || frame < 1 || frame > t->frames) return;
    fl_rd r = { t->d, t->at[frame], t->at[frame - 1], 0, 0 }, b; int code; fl_movie *m = n->movie;
    while (rd_tag(&r, &code, &b)) {
        if (code == 26 || code == 70) {
            if (!(kinds & 1)) continue;
            place a = rd_place(b, code); int at;
            if (a.has_id) instantiate(p, n, &a, frame); else if (kid_at(n, a.depth, &at)) apply_place(n->kids[at], &a);
        } else if (code == 28 || code == 5) { if (!(kinds & 1)) continue; if (code == 5) rd_u16(&b); int at; if (kid_at(n, (int)rd_u16(&b), &at)) remove_kid(p, n, at); }
        else if (code == 12) { if (kinds & 2) queue(p, (action){ n, m, b.d, b.n, NULL }); }
        else if (code == 15) { if (kinds & 4) sound_tag(p, m, b); }
    }
}
static void go(fl_player *p, node *n, int frame) {
    fl_timeline *t = n->tl; if (!t) return;
    if (frame > t->frames) frame = t->frames;
    if (frame < 1) frame = 1;
    int back = frame <= n->cur, from = n->cur + 1, at;
    if (back) { from = 1; for (int i = n->nkids - 1; i >= 0; i--) if (n->kids[i]->place_frame > frame) remove_kid(p, n, i); }
    /* 途中のコマは作っては消すことになるので、最後にどうなるかだけをまとめてから反映する */
    place *a = NULL; int na = 0, ca = 0;
    for (int f = from; f <= frame; f++) {
        fl_rd r = { t->d, t->at[f], t->at[f - 1], 0, 0 }, b; int code;
        while (rd_tag(&r, &code, &b)) {
            if (code == 26 || code == 70) {
                place q = rd_place(b, code); q.frame = f; int i = 0; while (i < na && a[i].depth != q.depth) i++;
                if (q.has_id && back) {         /* 巻き戻しでは、残っている部品も置かれたときの姿に戻す */
                    if (!q.has_m && !q.move) { q.has_m = 1; q.m = MAT1; }
                    if (!q.has_cx && !q.move) { q.has_cx = 1; q.cx = CX1; }
                    if (!q.has_blend && !q.move) { q.has_blend = 1; q.blend = 0; }
                }
                if (i == na) { if (na == ca) { ca = ca ? ca * 2 : 32; a = realloc(a, sizeof(place) * (size_t)ca); } a[na++] = q; continue; }
                place *o = &a[i];
                if (q.has_id) { o->has_id = 1; o->id = q.id; o->frame = f; if (!q.move) { *o = q; continue; } if (q.has_events) { o->has_events = 1; o->events = q.events; } else o->has_events = 0; }
                if (q.has_m) { o->has_m = 1; o->m = q.m; } if (q.has_cx) { o->has_cx = 1; o->cx = q.cx; } if (q.has_name) { o->has_name = 1; o->name = q.name; }
                if (q.has_clip) { o->has_clip = 1; o->clip_depth = q.clip_depth; } if (q.has_blend) { o->has_blend = 1; o->blend = q.blend; } if (q.has_filters) { o->has_filters = 1; o->filters = q.filters; }
            } else if (code == 28 || code == 5) {
                if (code == 5) rd_u16(&b);
                int d = (int)rd_u16(&b), i = 0; while (i < na && a[i].depth != d) i++;
                if (i < na) { memmove(a + i, a + i + 1, (size_t)(na - i - 1) * sizeof(place)); na--; }
                if (!back && kid_at(n, d, &at)) remove_kid(p, n, at);
            }
        }
    }
    n->cur = frame;
    if (back) for (int i = n->nkids - 1; i >= 0; i--) {     /* 目的のコマには無い部品 */
        node *k = n->kids[i]; int j = 0; if (k->depth >= 16384) continue;
        while (j < na && a[j].depth != k->depth) j++;
        if (j == na) remove_kid(p, n, i);
    }
    for (int i = 0; i < na && !n->removed; i++) {
        int had = kid_at(n, a[i].depth, &at); node *k = had ? n->kids[at] : NULL;
        if (!a[i].has_id) { if (k) apply_place(k, &a[i]); }
        else if (back && k && k->ch == &n->movie->chars[a[i].id] && k->place_frame == a[i].frame) apply_place(k, &a[i]);
        else instantiate(p, n, &a[i], a[i].frame);
    }
    free(a); run_tags(p, n, frame, 2 | 4);
}
static void go_frame(fl_player *p, node *n, int frame, int stop) { if (n->kind != N_CLIP || frame < 1) return; n->playing = !stop; if (n->tl && frame > n->tl->frames) frame = n->tl->frames; if (frame != n->cur) go(p, n, frame); }
static void clip_event_queue(fl_player *p, node *n, uint32_t e) { for (int i = 0; i < n->nev; i++) if (n->ev[i].events & e) queue(p, (action){ n, n->parent ? n->parent->movie : n->movie, n->ev[i].d, n->ev[i].n, NULL }); }
static void method_queue(fl_player *p, node *n, const char *name) { prop *f = n->o.n ? find(&n->o, name) : NULL; if (f && f->v.t == V_OBJ && f->v.o->cls == O_FUNC) queue(p, (action){ n, NULL, NULL, 0, f->v.o }); }
static void clip_run(fl_player *p, node *n) {
    if (n->loading) return;
    if (!n->inited) { n->inited = 1; clip_event_queue(p, n, 1); } else { clip_event_queue(p, n, 2); method_queue(p, n, "onEnterFrame"); }
    if (!n->playing || !n->tl) return;
    if (n->cur < n->tl->frames) { n->cur++; run_tags(p, n, n->cur, 7); } else if (n->tl->frames > 1) go(p, n, 1);
}
static int label_frame(fl_timeline *t, const char *s) {
    if (!t) return 0;
    for (int i = 0; i < t->label_count; i++) if (!strcmp(t->labels[i].name, s)) return t->labels[i].frame;
    for (int i = 0; i < t->label_count; i++) if (!strcasecmp(t->labels[i].name, s)) return t->labels[i].frame;
    return 0;
}
static void go_value(fl_player *p, node *n, val v, int stop, int bias) {
    if (v.t == V_NUM && v.n == trunc(v.n)) { go_frame(p, n, to_int(v) + bias, stop); return; }
    str *s = to_str(p, v); char *e; double d = strtod(s->s, &e); int f = s->len && !*e ? (int)d + bias : label_frame(n->tl, s->s);
    if (f > 0) go_frame(p, n, f, stop); else if (v.t == V_STR) complain(p, "no frame label %s", s->s);
}

/* ---- ボタン ---- */
enum { B_UP = 1, B_OVER = 2, B_DOWN = 4, B_HIT = 8 };
typedef struct { int states, id, depth, index; place a; fl_rd next; } brec;
static int button_rec(node *n, fl_rd *r, brec *b) {
    unsigned f = rd_u8(r); if (!f || r->bad) return 0;
    memset(&b->a, 0, sizeof b->a); b->states = (int)(f & 15); b->id = (int)rd_u16(r); b->depth = (int)rd_u16(r); b->a.has_m = 1; b->a.m = rd_mat(r);
    if (n->ch->tag == 34) { b->a.has_cx = 1; b->a.cx = rd_cx(r, 1); if (f & 16) { b->a.has_filters = 1; b->a.filters = *r; int k; free(rd_filters(r, &k)); } if (f & 32) { b->a.has_blend = 1; b->a.blend = (int)rd_u8(r); } }
    b->a.has_id = 1; b->a.id = b->id; b->a.depth = b->depth; return 1;
}
static fl_rd button_rd(node *n) { fl_rd r = { n->ch->d, n->ch->n, 0, 0, 0 }; if (n->ch->tag == 34) { rd_u8(&r); rd_u16(&r); } return r; }
static void button_state(fl_player *p, node *n, int state) {
    if (n->state == state) return;
    n->state = state; fl_rd r = button_rd(n); brec b; int i, keep[256]; memset(keep, 0, sizeof keep);
    for (i = 0; button_rec(n, &r, &b) && i < 256; i++) keep[i] = b.states & state;
    for (int k = n->nkids - 1; k >= 0; k--) if (!keep[n->kids[k]->record]) remove_kid(p, n, k);
    r = button_rd(n);
    for (i = 0; button_rec(n, &r, &b) && i < 256; i++) {
        int at; if (!keep[i] || (kid_at(n, b.depth, &at) && n->kids[at]->record == i)) continue;
        node *k = char_node(p, n->movie, b.id); if (!k) continue;
        k->record = i; k->depth = b.depth; apply_place(k, &b.a); add_kid(p, n, k); born(p, k);
    }
}
static int char_hit(fl_movie *m, int id, float x, float y, int deep) {
    fl_char *c = &m->chars[id]; if (deep > 8) return 0;
    if (c->kind == CH_SHAPE) return fl_mesh_hit(fl_char_mesh(m, c), x, y);
    if (c->kind == CH_TEXT) { fl_mesh *q = fl_char_mesh(m, c); return q && q->draw_count && x >= q->box[0] && y >= q->box[1] && x <= q->box[2] && y <= q->box[3]; }
    if (c->kind == CH_SPRITE) {
        fl_rd r = { c->timeline->d, c->timeline->at[1], 0, 0, 0 }, b; int code;
        while (rd_tag(&r, &code, &b)) if (code == 26 || code == 70) { place a = rd_place(b, code); float u, v; if (a.has_id && mat_inv(a.has_m ? a.m : MAT1, x, y, &u, &v) && char_hit(m, a.id, u, v, deep + 1)) return 1; }
    }
    return 0;
}
static int button_hit(node *n, float x, float y) { fl_rd r = button_rd(n); brec b; float u, v; while (button_rec(n, &r, &b)) if (b.states & B_HIT && mat_inv(b.a.m, x, y, &u, &v) && char_hit(n->movie, b.id, u, v, 0)) return 1; return 0; }
static int node_hit(node *n, float x, float y) {
    if (n->kind == N_SHAPE) return char_hit(n->movie, (int)(n->ch - n->movie->chars), x, y, 0);
    if (n->kind == N_EDIT) return x >= n->fbox[0] && y >= n->fbox[1] && x <= n->fbox[2] && y <= n->fbox[3];
    if (n->kind == N_BUTTON) return button_hit(n, x, y);
    for (int i = 0; i < n->nkids; i++) { float u, v; if (!n->kids[i]->clip_depth && n->kids[i]->visible && mat_inv(n->kids[i]->m, x, y, &u, &v) && node_hit(n->kids[i], u, v)) return 1; }
    return 0;
}
static int node_enabled(node *n) { prop *e = find(&n->o, "enabled"); return e ? to_bool(e->v) : 1; }
static int is_button(node *n) {
    if (n->kind != N_CLIP) return 0;
    for (int i = 0; i < n->nev; i++) if (n->ev[i].events & 0x1FC00) return 1;
    return n->o.n && (find(&n->o, "onRelease") || find(&n->o, "onPress"));
}
static node *pick(node *n, float x, float y) {
    if (!n->visible) return NULL;
    /* 無効 (enabled = false) でも、下にあるものへの操作はさえぎる */
    if (n->kind == N_BUTTON) return button_hit(n, x, y) ? n : NULL;
    if (is_button(n)) return node_hit(n, x, y) ? n : NULL;
    if (n->kind != N_CLIP) return NULL;
    for (int i = n->nkids - 1; i >= 0; i--) {
        node *k = n->kids[i]; float u, v; if (k->clip_depth || !mat_inv(k->m, x, y, &u, &v)) continue;
        int hidden = 0;
        for (int j = 0; j < i && !hidden; j++) { node *c = n->kids[j]; float s, t; if (c->clip_depth >= k->depth && (!mat_inv(c->m, x, y, &s, &t) || !node_hit(c, s, t))) hidden = 1; }
        node *r = hidden ? NULL : pick(k, u, v); if (r) return r;
    }
    return NULL;
}
static int button_event(fl_player *p, node *n, int cond, int key) {
    if (n->ch->tag != 34 || n->ch->n < 3) return 0;
    size_t off = n->ch->d[1] | n->ch->d[2] << 8; int hit = 0; if (!off) return 0;
    fl_rd r = { n->ch->d, n->ch->n, 1 + off, 0, 0 };
    while (!r.bad) {
        size_t at = r.o; unsigned len = rd_u16(&r), c = rd_u16(&r); if (r.bad) break;
        size_t end = len ? at + len : r.n; if (end > r.n || end < r.o) break;
        if ((cond && (int)(c & 511 & (unsigned)cond)) || (key && (int)(c >> 9) == key)) { hit = 1; if (n->parent) queue(p, (action){ n->parent, n->movie, r.d + r.o, end - r.o, NULL }); }
        if (!len) break;
        r.o = end;
    }
    return hit;
}
static void button_sound(fl_player *p, node *n, int index) {
    if (!n->ch->button_sound) return;
    fl_rd r = { n->ch->button_sound, n->ch->button_sound_size, 0, 0, 0 };
    for (int i = 0; i < 4 && !r.bad; i++) {
        unsigned id = rd_u16(&r); if (!id) continue;
        if (i == index) { fl_char *c = &n->movie->chars[id]; if (c->kind == CH_SOUND) sound_info(p, c->uid, &r); return; }
        unsigned f = rd_u8(&r); if (f & 1) rd_u32(&r); if (f & 2) rd_u32(&r); if (f & 4) rd_u16(&r); if (f & 8) { unsigned k = rd_u8(&r); rd_skip(&r, 8 * k); }
    }
}
enum { M_OVER, M_OUT, M_PRESS, M_RELEASE, M_CANCEL };
static void mouse_event(fl_player *p, node *n, int e) {
    static const int cond[] = { 1, 2, 4, 8, 64 }, state[] = { B_OVER, B_UP, B_DOWN, B_OVER, B_UP }, sound[] = { 1, 0, 2, 3, -1 };
    static const uint32_t ev[] = { 0x2000, 0x4000, 0x400, 0x800, 0x1000 }; static const char *const name[] = { "onRollOver", "onRollOut", "onPress", "onRelease", "onReleaseOutside" };
    if (!n || n->removed || !node_enabled(n)) return;
    if (n->kind == N_BUTTON) { button_state(p, n, state[e]); if (sound[e] >= 0) button_sound(p, n, sound[e]); button_event(p, n, cond[e], 0); }
    else clip_event_queue(p, n, ev[e]);
    method_queue(p, n, name[e]);
}
static int key_event(fl_player *p, node *n, int code) {
    for (int i = n->nkids - 1; i >= 0; i--) if (n->kids[i]->visible && key_event(p, n->kids[i], code)) return 1;
    if (n->kind == N_BUTTON) return node_enabled(n) && button_event(p, n, 0, code);
    for (int i = 0; i < n->nev; i++) if (n->ev[i].events & 0x20000 && (int)(n->ev[i].events >> 24) == code) { queue(p, (action){ n, n->parent ? n->parent->movie : n->movie, n->ev[i].d, n->ev[i].n, NULL }); return 1; }
    return 0;
}

/* ---- セーブ (.sol)。Flash Player の SharedObject と同じ形 ---- */
static void wr(uint8_t **b, size_t *n, const void *d, size_t k) { *b = realloc(*b, *n + k + 1); memcpy(*b + *n, d, k); *n += k; }
static void wr16(uint8_t **b, size_t *n, unsigned v) { uint8_t c[2] = { (uint8_t)(v >> 8), (uint8_t)v }; wr(b, n, c, 2); }
static void wr_num(uint8_t **b, size_t *n, double v) { union { double d; uint64_t u; } u = { v }; uint8_t c[8]; for (int i = 0; i < 8; i++) c[i] = (uint8_t)(u.u >> (56 - 8 * i)); wr(b, n, c, 8); }
static void save_write(fl_player *p, obj *s) {
    uint8_t *b = NULL; size_t n = 0; s->dirty = 0; if (!p->h.write_save) return;
    if (!s->link->n) { p->h.write_save(p->h.context, s->name->s, NULL, 0); return; }
    wr(&b, &n, "\0\xBF\0\0\0\0TCSO\0\4\0\0\0\0", 16); wr16(&b, &n, (unsigned)s->name->len); wr(&b, &n, s->name->s, (size_t)s->name->len); wr(&b, &n, "\0\0\0\0", 4);
    for (int i = 0; i < s->link->n; i++) {
        prop *q = &s->link->p[i]; uint8_t t;
        if (q->v.t == V_OBJ) { complain(p, "object in save data: %s", q->k->s); continue; }
        wr16(&b, &n, (unsigned)q->k->len); wr(&b, &n, q->k->s, (size_t)q->k->len);
        switch (q->v.t) {
            case V_NUM: t = 0; wr(&b, &n, &t, 1); wr_num(&b, &n, q->v.n); break;
            case V_BOOL: t = 1; wr(&b, &n, &t, 1); t = (uint8_t)q->v.b; wr(&b, &n, &t, 1); break;
            case V_STR: t = 2; wr(&b, &n, &t, 1); wr16(&b, &n, (unsigned)q->v.s->len); wr(&b, &n, q->v.s->s, (size_t)q->v.s->len); break;
            default: t = q->v.t == V_NULL ? 5 : 6; wr(&b, &n, &t, 1);
        }
        wr(&b, &n, "", 1);
    }
    uint32_t len = (uint32_t)(n - 6); b[2] = (uint8_t)(len >> 24); b[3] = (uint8_t)(len >> 16); b[4] = (uint8_t)(len >> 8); b[5] = (uint8_t)len;
    p->h.write_save(p->h.context, s->name->s, b, n); free(b);
}
static unsigned be16(fl_rd *r) { unsigned a = rd_u8(r); return a << 8 | rd_u8(r); }
static void save_read(fl_player *p, obj *s) {
    uint8_t *d = NULL; size_t n = 0; if (!p->h.read_save || !p->h.read_save(p->h.context, s->name->s, &d, &n)) return;
    fl_rd r = { d, n, 6, 0, 0 };
    if (n < 18 || d[0] != 0 || d[1] != 0xBF || memcmp(d + 6, "TCSO", 4)) { complain(p, "bad save file"); free(d); return; }
    r.o = 16; rd_skip(&r, be16(&r)); if (rd_u32(&r)) { complain(p, "save file is not AMF0"); free(d); return; }
    while (r.o < n && !r.bad) {
        unsigned k = be16(&r); if (r.bad || k > n - r.o) break;
        str *key = str_n(p, (const char *)d + r.o, (int)k); r.o += k; unsigned t = rd_u8(&r); val v = UNDEF;
        if (t == 0) { union { uint64_t u; double d; } u = { 0 }; for (int i = 0; i < 8; i++) u.u = u.u << 8 | rd_u8(&r); v = vnum(u.d); }
        else if (t == 1) v = vbool((int)rd_u8(&r));
        else if (t == 2) { unsigned l = be16(&r); if (l > n - r.o) break; v = vstr(str_n(p, (const char *)d + r.o, (int)l)); r.o += l; }
        else if (t == 5) v.t = V_NULL;
        else if (t != 6) { complain(p, "save value type %u", t); break; }
        if (r.bad) break;
        rd_u8(&r); put(s->link, key, v);
    }
    free(d);
}

/* ---- ActionScript ---- */
typedef struct { node *base, *target; obj *scope; val self; fl_movie *m; fl_pool *pool; val *regs; int nregs; } ctx;
static val run(fl_player *p, ctx *c, const uint8_t *d, size_t n);
static val call(fl_player *p, obj *f, val self, val *args, int n);
static node *root_of(node *n) { while (n->parent && !n->lockroot) n = n->parent; return n; }
static node *as_clip(val v) { return v.t == V_OBJ && v.o->cls == O_NODE ? (node *)v.o : NULL; }
static const char *const PROPS[] = { "_x", "_y", "_xscale", "_yscale", "_currentframe", "_totalframes", "_alpha", "_visible", "_width", "_height", "_rotation", "_target", "_framesloaded", "_name", "_droptarget", "_url", "_highquality", "_focusrect", "_soundbuftime", "_quality", "_xmouse", "_ymouse" };
static int prop_index(const char *s) { if (*s == '_') for (int i = 0; i < 22; i++) if (!strcasecmp(s, PROPS[i])) return i; return -1; }
static val get_prop(fl_player *p, node *n, int i) {
    float b[4] = { 1e9f, 1e9f, -1e9f, -1e9f };
    switch (i) {
        case 0: return vnum(n->m.tx); case 1: return vnum(n->m.ty);
        case 2: return vnum(hypotf(n->m.a, n->m.b) * 100.0); case 3: return vnum(hypotf(n->m.c, n->m.d) * 100.0);
        case 4: return vnum(n->cur); case 5: case 12: return vnum(n->loading ? 0 : n->tl ? n->tl->frames : 1);
        case 6: return vnum(n->alpha * 100 / 256.0); case 7: return vbool(n->visible);
        case 8: bounds(n, n->m, b); return vnum(b[2] < b[0] ? 0 : b[2] - b[0]); case 9: bounds(n, n->m, b); return vnum(b[3] < b[1] ? 0 : b[3] - b[1]);
        case 10: return vnum(atan2(n->m.b, n->m.a) * 180 / M_PI);
        case 13: return vstr(n->name ? n->name : str_c(p, "")); case 15: return vstr(str_c(p, n->movie ? n->movie->url : ""));
        case 20: return vnum(p->mx); case 21: return vnum(p->my);
        default: return UNDEF;
    }
}
static void set_prop(fl_player *p, node *n, int i, val v) {
    double d = to_num(v); (void)p; if (i != 7 && d != d) return;
    float sx = hypotf(n->m.a, n->m.b), sy = hypotf(n->m.c, n->m.d), r = atan2f(n->m.b, n->m.a); n->scripted = 1;
    switch (i) {
        case 0: n->m.tx = (float)d; break; case 1: n->m.ty = (float)d; break;
        case 2: sx = (float)d / 100; n->m.a = cosf(r) * sx; n->m.b = sinf(r) * sx; break;
        case 3: { float k = sy > 1e-9f ? (float)d / 100 / sy : 0; n->m.c *= k; n->m.d *= k; if (sy <= 1e-9f) n->m.d = (float)d / 100; break; }
        case 6: n->alpha = (int)(d * 256 / 100); if (n->alpha > 32767) n->alpha = 32767; if (n->alpha < -32768) n->alpha = -32768; n->cx.mul[3] = n->alpha / 256.f; break;
        case 7: n->visible = v.t == V_STR ? to_num(v) != 0 : to_bool(v); break;
        case 10: { float a = (float)(d * M_PI / 180); n->m = (fl_mat){ cosf(a) * sx, sinf(a) * sx, -sinf(a) * sy, cosf(a) * sy, n->m.tx, n->m.ty }; break; }
        default: complain(p, "set property %s", PROPS[i < 22 && i >= 0 ? i : 0]);
    }
}
static int get_member(fl_player *p, obj *o, const char *s, int len, val *out) {
    prop *f = find_n(o, s, len); if (f) { *out = f->v; return 1; }
    if (o->cls == O_SHARED && !strcmp(s, "data")) { *out = vobj(o->link); return 1; }
    if (o->cls != O_NODE) return 0;
    node *n = (node *)o;
    for (int i = 0; i < n->nkids; i++) if (n->kids[i]->name && n->kids[i]->name->len == len && !strcmp(n->kids[i]->name->s, s)) { *out = vobj(n->kids[i]); return 1; }
    if (!strcmp(s, "_parent")) { *out = vobj(n->parent); return 1; }
    if (!strcmp(s, "_root")) { *out = vobj(root_of(n)); return 1; }
    if (!strcmp(s, "_lockroot")) { *out = vbool(n->lockroot); return 1; }
    if (!strcmp(s, "enabled")) { *out = vbool(1); return 1; }
    int i = prop_index(s); if (i >= 0) { *out = get_prop(p, n, i); return 1; }
    return 0;
}
static void set_member(fl_player *p, val t, str *k, val v) {
    if (t.t != V_OBJ) return;
    if (t.o->cls == O_NODE) {
        node *n = (node *)t.o; int i = prop_index(k->s);
        if (i >= 0) { set_prop(p, n, i, v); return; }
        if (!strcmp(k->s, "_lockroot")) { n->lockroot = to_bool(v); return; }
    }
    put(t.o, k, v);
    for (int i = 0; i < p->nsaves; i++) if (p->saves[i]->link == t.o) p->saves[i]->dirty = 1;
}
static val get_var(fl_player *p, ctx *c, str *k) {
    val v; const char *s = k->s;
    if (!strcmp(s, "this")) return c->self;
    node *t = c->target ? c->target : c->base;
    if (!strcmp(s, "_root") || !strcmp(s, "_level0")) return vobj(root_of(t));
    if (!strcmp(s, "_global")) return vobj(p->globals);
    for (obj *o = c->scope; o; o = o->link) { if (o->cls == O_NODE && c->target && o == &c->base->o) o = &c->target->o; if (get_member(p, o, s, k->len, &v)) return v; if (o->cls == O_NODE) break; }
    if (get_member(p, p->globals, s, k->len, &v)) return v;
    const char *dot = strrchr(s, '.');
    if (dot && dot > s) { val o = get_var(p, c, str_n(p, s, (int)(dot - s))); if (o.t == V_OBJ && get_member(p, o.o, dot + 1, (int)strlen(dot + 1), &v)) return v; }
    return UNDEF;
}
static void set_var(fl_player *p, ctx *c, str *k, val v) {
    const char *dot = strrchr(k->s, '.');
    if (dot && dot > k->s) { set_member(p, get_var(p, c, str_n(p, k->s, (int)(dot - k->s))), str_c(p, dot + 1), v); return; }
    for (obj *o = c->scope; o && o->cls != O_NODE; o = o->link) if (find_n(o, k->s, k->len)) { put(o, k, v); return; }
    node *t = c->target ? c->target : c->base; if (t) set_member(p, vobj(t), k, v);
}
static val pop(fl_player *p) { return p->sp > 0 ? p->stack[--p->sp] : UNDEF; }
static void push(fl_player *p, val v) { if (p->sp < 1024) p->stack[p->sp++] = v; else complain(p, "stack overflow"); }

static void movie_clear(fl_player *p, node *n) {
    remove_kids(p, n); n->tl = &p->empty; n->cur = 0; n->playing = 1; n->o.n = 0; n->loading = 0;
    for (int i = 0; i < p->nr; i++) if (p->reqs[i].clip == n) p->reqs[i].clip = NULL;
}
static void sound_play(fl_player *p, obj *s, double offset, int loops) {
    if (!s->sound && !s->url) return;
    voice_start(p, (fl_voice){ .sound = s->sound, .url = s->sound ? NULL : s->url, .loops = loops < 1 ? 1 : loops, .in = offset > 0 ? (int64_t)(offset * 44100) : 0, .volume = s->volume / 100 }, s->owner, s);
}
static obj *shared(fl_player *p, str *name) {
    for (int i = 0; i < p->nsaves; i++) if (str_eq(p->saves[i]->name, name)) return p->saves[i];
    obj *s = obj_new(p, O_SHARED); s->name = name; s->link = obj_new(p, O_PLAIN); p->saves = realloc(p->saves, sizeof(obj *) * (size_t)(p->nsaves + 1)); p->saves[p->nsaves++] = s; save_read(p, s); return s;
}
static val method(fl_player *p, val self, str *k, val *a, int n) {
    const char *s = k->s; val a0 = n > 0 ? a[0] : UNDEF, a1 = n > 1 ? a[1] : UNDEF;
    if (self.t != V_OBJ) { if (self.t > V_NULL) complain(p, "method %s on a value", s); return UNDEF; }
    obj *o = self.o; prop *f = find_n(o, s, k->len);
    if (f && f->v.t == V_OBJ && f->v.o->cls == O_FUNC) return call(p, f->v.o, self, a, n);
#define IS(x) (!strcmp(s, x))
    if (o->cls == O_NODE) {
        node *t = (node *)o; if (t->removed) return UNDEF;
        if (IS("nextFrame")) { if (t->tl && t->cur < t->tl->frames) go_frame(p, t, t->cur + 1, 1); else t->playing = 0; return UNDEF; }
        if (IS("prevFrame")) { if (t->cur > 1) go_frame(p, t, t->cur - 1, 1); else t->playing = 0; return UNDEF; }
        if (IS("gotoAndStop")) { go_value(p, t, a0, 1, 0); return UNDEF; }
        if (IS("gotoAndPlay")) { go_value(p, t, a0, 0, 0); return UNDEF; }
        if (IS("play")) { t->playing = 1; return UNDEF; }
        if (IS("stop")) { t->playing = 0; return UNDEF; }
        if (IS("unloadMovie")) { movie_clear(p, t); return UNDEF; }
        if (IS("loadMovie")) {
            movie_clear(p, t); t->loading = 1; request q = { ++p->next_request, t, strdup(to_str(p, a0)->s) }; p->reqs = realloc(p->reqs, sizeof(request) * (size_t)(p->nr + 1)); p->reqs[p->nr++] = q;
            if (p->h.load) p->h.load(p->h.context, q.id, q.url);
            return UNDEF;
        }
        if (IS("createEmptyMovieClip")) { node *q = node_new(p, N_CLIP); q->movie = t->movie; q->tl = &p->empty; q->name = to_str(p, a0); q->depth = to_int(a1) + 16384; q->inited = 1; q->cur = 1; add_kid(p, t, q); enlist(p, q); return vobj(q); }
        if (IS("removeMovieClip")) { int at; if (t->parent && kid_at(t->parent, t->depth, &at) && t->depth >= 16384) remove_kid(p, t->parent, at); return UNDEF; }
        if (IS("getBytesLoaded") || IS("getBytesTotal")) return vnum(t->loading ? 0 : t->movie ? (double)t->movie->size : 0);
    } else if (o->cls == O_SOUND) {
        if (IS("attachSound")) {
            fl_movie *m = o->owner && o->owner->parent ? o->owner->movie : p->boot; str *id = to_str(p, a0); int found = 0;
            for (int i = 0; m && i < m->export_count; i++) if (!strcmp(m->exports[i].name, id->s) && m->chars[m->exports[i].id].kind == CH_SOUND) { o->sound = m->chars[m->exports[i].id].uid; found = 1; break; }
            if (!found) complain(p, "no sound %s", id->s);
            return UNDEF;
        }
        if (IS("loadSound")) {      /* 流しながら鳴らす指定なら、読めしだい鳴り始める */
            voices_stop(p, o->owner, 0, 0); free(o->url); o->url = strdup(to_str(p, a0)->s); o->sound = 0; if (to_bool(a1)) sound_play(p, o, 0, 1); return UNDEF;
        }
        if (IS("start")) { if (!o->sound) voices_stop(p, o->owner, 0, 0); sound_play(p, o, n > 0 ? to_num(a0) : 0, n > 1 ? to_int(a1) : 1); return UNDEF; }
        if (IS("stop")) { voices_stop(p, o->owner, 0, !o->owner); return UNDEF; }
        if (IS("setVolume")) { double v = to_num(a0); if (v == v) { o->volume = (float)v; for (int i = 0; i < p->nv; i++) if (p->voices[i].so && p->voices[i].owner == o->owner && p->h.sound_volume) p->h.sound_volume(p->h.context, p->voices[i].id, o->volume / 100); } return UNDEF; }
        if (IS("getVolume")) return vnum(o->volume);
    } else if (o->cls == O_SHARED) {
        if (IS("flush")) { save_write(p, o); return vbool(1); }
        if (IS("clear")) { o->link->n = 0; save_write(p, o); return UNDEF; }
    } else if (o->cls == O_CLASS_SHARED) { if (IS("getLocal")) return vobj(shared(p, to_str(p, a0))); }
    else if (o->cls == O_MATH) {
        double x = to_num(a0), y = to_num(a1);
        if (IS("random")) return vnum(((p->seed = p->seed * 1103515245u + 12345u) >> 1 & 0x3FFFFFFF) / 1073741824.0);
        if (IS("floor")) return vnum(floor(x)); if (IS("ceil")) return vnum(ceil(x)); if (IS("round")) return vnum(floor(x + .5)); if (IS("abs")) return vnum(fabs(x));
        if (IS("min")) return vnum(fmin(x, y)); if (IS("max")) return vnum(fmax(x, y)); if (IS("sqrt")) return vnum(sqrt(x)); if (IS("sin")) return vnum(sin(x)); if (IS("cos")) return vnum(cos(x));
    } else if (IS("hideBuiltInItems")) return UNDEF;
#undef IS
    complain(p, "method %s on class %d", s, o->cls); return UNDEF;
}
static val construct(fl_player *p, val c, const char *name, val *a, int n) {
    if (c.t == V_OBJ && c.o->cls == O_CLASS_SOUND) { obj *s = obj_new(p, O_SOUND); s->owner = n ? as_clip(a[0]) : NULL; s->volume = 100; return vobj(s); }
    if (c.t == V_OBJ && c.o->cls == O_CLASS_OBJECT) { obj *o = obj_new(p, O_PLAIN); put(o, str_c(p, "builtInItems"), vobj(obj_new(p, O_PLAIN))); return vobj(o); }
    if (c.t == V_OBJ && c.o->cls == O_FUNC) { val o = vobj(obj_new(p, O_PLAIN)); call(p, c.o, o, a, n); return o; }
    complain(p, "new %s", name); return UNDEF;
}
static val call(fl_player *p, obj *f, val self, val *a, int n) {
    if (f->base->removed || p->depth > 60) return UNDEF;
    obj *l = obj_new(p, O_PLAIN); l->link = f->link; val regs[256]; int nr = f->v2 ? f->nregs : 0; for (int i = 0; i < nr; i++) regs[i] = UNDEF;
    ctx c = { .base = f->base, .target = f->base, .scope = l, .self = self, .m = f->movie, .pool = f->pool, .regs = f->v2 ? regs : p->regs, .nregs = f->v2 ? nr : 4 };
    if (f->v2) {
        int r = 1; val sup = UNDEF, pre[6] = { self, UNDEF, sup, vobj(root_of(f->base)), vobj(f->base->parent), vobj(p->globals) };
        for (int i = 0; i < 6; i++) { static const int bit[] = { 1, 4, 16, 64, 128, 256 }; if (f->flags & bit[i]) { if (r < nr) regs[r] = pre[i]; r++; } }
    }
    fl_rd q = { f->params, (size_t)(f->code - f->params), 0, 0, 0 };
    for (int i = 0; i < f->nparams; i++) { int reg = f->v2 ? (int)rd_u8(&q) : 0; const char *s = rd_str(&q); val v = i < n ? a[i] : UNDEF; if (reg && reg < nr) regs[reg] = v; else put(l, str_c(p, s), v); }
    int sp = p->sp; val r = run(p, &c, f->code, f->code_n); p->sp = sp; return r;
}
static fl_pool *pool_at(fl_player *p, fl_movie *m, const uint8_t *d, size_t n) {
    unsigned h = (unsigned)((uintptr_t)d >> 2) & 255; for (fl_pool *q = m->pools[h]; q; q = q->next) if (q->at == d) return q;
    fl_rd r = { d, n, 0, 0, 0 }; fl_pool *q = calloc(1, sizeof *q); q->at = d; q->count = (int)rd_u16(&r); q->str = calloc((size_t)q->count + 1, sizeof(void *));
    for (int i = 0; i < q->count; i++) q->str[i] = str_c(p, rd_str(&r));
    q->next = m->pools[h]; m->pools[h] = q; return q;
}
static val pooled(fl_player *p, ctx *c, unsigned i) { return c->pool && i < (unsigned)c->pool->count ? vstr(c->pool->str[i]) : (complain(p, "constant %u", i), UNDEF); }
static void command(fl_player *p, const char *url, const char *arg) { if (!strncasecmp(url, "FSCommand:", 10)) { if (p->h.command) p->h.command(p->h.context, url + 10, arg); } else complain(p, "getURL"); }
static int take_args(fl_player *p, val *a) { int n = to_int(pop(p)); if (n < 0) n = 0; for (int i = 0; i < n; i++) { val v = pop(p); if (i < 16) a[i] = v; } return n > 16 ? 16 : n; }

static val run(fl_player *p, ctx *c, const uint8_t *d, size_t n) {
    fl_rd r = { d, n, 0, 0, 0 }; p->depth++; val ret = UNDEF, a[16]; node *t;
#define T (c->target)
    while (r.o < n) {
        if (++p->steps > 4000000) { complain(p, "script runs too long"); break; }
        if (c->base->removed && c->base->parent == NULL && c->base != p->root) break;
        unsigned op = rd_u8(&r); if (!op) break;
        size_t len = op >= 0x80 ? rd_u16(&r) : 0; if (len > n - r.o) break;
        fl_rd b = { d + r.o, len, 0, 0, 0 }; r.o += len; val x, y; t = T;
        switch (op) {
            case 0x04: if (t) { if (t->tl && t->cur < t->tl->frames) go_frame(p, t, t->cur + 1, 1); else t->playing = 0; } break;
            case 0x05: if (t) { if (t->cur > 1) go_frame(p, t, t->cur - 1, 1); else t->playing = 0; } break;
            case 0x06: if (t) t->playing = 1; break;
            case 0x07: if (t) t->playing = 0; break;
            case 0x08: case 0x8A: break;
            case 0x09: voices_stop(p, NULL, 0, 1); break;
            case 0x0A: y = pop(p); x = pop(p); push(p, vnum(to_num(x) + to_num(y))); break;
            case 0x0B: y = pop(p); x = pop(p); push(p, vnum(to_num(x) - to_num(y))); break;
            case 0x0C: y = pop(p); x = pop(p); push(p, vnum(to_num(x) * to_num(y))); break;
            case 0x0D: y = pop(p); x = pop(p); push(p, vnum(to_num(x) / to_num(y))); break;
            case 0x0E: y = pop(p); x = pop(p); push(p, vbool(to_num(x) == to_num(y))); break;
            case 0x0F: y = pop(p); x = pop(p); push(p, vbool(to_num(x) < to_num(y))); break;
            case 0x10: y = pop(p); x = pop(p); push(p, vbool(to_bool(x) && to_bool(y))); break;
            case 0x11: y = pop(p); x = pop(p); push(p, vbool(to_bool(x) || to_bool(y))); break;
            case 0x12: push(p, vbool(!to_bool(pop(p)))); break;
            case 0x13: y = pop(p); x = pop(p); push(p, vbool(str_eq(to_str(p, x), to_str(p, y)))); break;
            case 0x17: pop(p); break;
            case 0x18: push(p, vnum(to_int(pop(p)))); break;
            case 0x1C: push(p, get_var(p, c, to_str(p, pop(p)))); break;
            case 0x1D: x = pop(p); y = pop(p); set_var(p, c, to_str(p, y), x); break;
            case 0x20: case 0x8B: {
                x = op == 0x20 ? pop(p) : vstr(str_c(p, rd_str(&b)));
                if (x.t == V_STR && !x.s->len) c->target = c->base; else { if (x.t == V_STR) { c->target = c->base; x = get_var(p, c, x.s); } c->target = as_clip(x); if (!c->target) complain(p, "setTarget"); }
                break;
            }
            case 0x21: y = pop(p); x = pop(p); { str *u = to_str(p, x), *w = to_str(p, y), *z = str_n(p, u->s, u->len + 0); z = cell_new(p, sizeof(str) + (size_t)(u->len + w->len) + 1, 1); memcpy(z->s, u->s, (size_t)u->len); memcpy(z->s + u->len, w->s, (size_t)w->len); z->len = u->len + w->len; z->hash = hash(z->s, z->len); push(p, vstr(z)); } break;
            case 0x22: { int i = to_int(pop(p)); x = pop(p); node *q = x.t == V_STR ? x.s->len ? as_clip(get_var(p, c, x.s)) : t : as_clip(x); push(p, q ? get_prop(p, q, i) : UNDEF); break; }
            case 0x23: { y = pop(p); int i = to_int(pop(p)); x = pop(p); node *q = x.t == V_STR ? x.s->len ? as_clip(get_var(p, c, x.s)) : t : as_clip(x); if (q) set_prop(p, q, i, y); break; }
            case 0x26: pop(p); break;
            case 0x30: { int m = to_int(pop(p)); p->seed = p->seed * 1103515245u + 12345u; push(p, vnum(m > 0 ? (int)((p->seed >> 8) % (unsigned)m) : 0)); break; }
            case 0x34: push(p, vnum(floor(p->time))); break;
            case 0x3A: { str *k = to_str(p, pop(p)); x = pop(p); push(p, vbool(x.t == V_OBJ && drop(x.o, k->s))); break; }
            case 0x3B: { str *k = to_str(p, pop(p)); push(p, vbool(t && drop(&t->o, k->s))); break; }
            case 0x3C: case 0x41: { x = op == 0x3C ? pop(p) : UNDEF; str *k = to_str(p, pop(p)); if (c->scope->cls == O_NODE) set_member(p, vobj(c->scope), k, x); else put(c->scope, k, x); break; }
            case 0x3D: { str *k = to_str(p, pop(p)); int m = take_args(p, a); x = get_var(p, c, k); if (x.t == V_OBJ && x.o->cls == O_FUNC) push(p, call(p, x.o, vobj(c->base), a, m)); else { complain(p, "function %s", k->s); push(p, UNDEF); } break; }
            case 0x3E: ret = pop(p); goto out;
            case 0x3F: y = pop(p); x = pop(p); push(p, vnum(fmod(to_num(x), to_num(y)))); break;
            case 0x40: { str *k = to_str(p, pop(p)); int m = take_args(p, a); push(p, construct(p, get_var(p, c, k), k->s, a, m)); break; }
            case 0x43: { int m = to_int(pop(p)); obj *o = obj_new(p, O_PLAIN); while (m-- > 0) { y = pop(p); x = pop(p); put(o, to_str(p, x), y); } push(p, vobj(o)); break; }
            case 0x44: { x = pop(p); static const char *const k[] = { "undefined", "null", "boolean", "number", "string", "object" }; push(p, vstr(str_c(p, x.t == V_OBJ && x.o->cls == O_NODE ? "movieclip" : x.t == V_OBJ && x.o->cls == O_FUNC ? "function" : k[x.t]))); break; }
            case 0x47: y = pop(p); x = pop(p); if (x.t == V_STR || y.t == V_STR) { push(p, x); push(p, y); r.o -= 0; str *u = to_str(p, x), *w = to_str(p, y); pop(p); pop(p); str *z = cell_new(p, sizeof(str) + (size_t)(u->len + w->len) + 1, 1); memcpy(z->s, u->s, (size_t)u->len); memcpy(z->s + u->len, w->s, (size_t)w->len); z->len = u->len + w->len; z->hash = hash(z->s, z->len); push(p, vstr(z)); } else push(p, vnum(to_num(x) + to_num(y))); break;
            case 0x48: y = pop(p); x = pop(p); push(p, less(p, x, y)); break;
            case 0x49: y = pop(p); x = pop(p); push(p, vbool(loose_eq(x, y))); break;
            case 0x4A: push(p, vnum(to_num(pop(p)))); break;
            case 0x4B: push(p, vstr(to_str(p, pop(p)))); break;
            case 0x4C: x = pop(p); push(p, x); push(p, x); break;
            case 0x4D: x = pop(p); y = pop(p); push(p, x); push(p, y); break;
            case 0x4E: { str *k = to_str(p, pop(p)); x = pop(p); y = UNDEF; if (x.t == V_OBJ) get_member(p, x.o, k->s, k->len, &y); push(p, y); break; }
            case 0x4F: { x = pop(p); str *k = to_str(p, pop(p)); y = pop(p); set_member(p, y, k, x); break; }
            case 0x50: push(p, vnum(to_num(pop(p)) + 1)); break;
            case 0x51: push(p, vnum(to_num(pop(p)) - 1)); break;
            case 0x52: { y = pop(p); str *k = to_str(p, y); x = pop(p); int m = take_args(p, a); if (y.t == V_UNDEF || !k->len) push(p, x.t == V_OBJ && x.o->cls == O_FUNC ? call(p, x.o, UNDEF, a, m) : UNDEF); else push(p, method(p, x, k, a, m)); break; }
            case 0x53: { str *k = to_str(p, pop(p)); x = pop(p); int m = take_args(p, a); y = UNDEF; if (x.t == V_OBJ) get_member(p, x.o, k->s, k->len, &y); push(p, construct(p, y, k->s, a, m)); break; }
            case 0x60: y = pop(p); x = pop(p); push(p, vnum(to_int(x) & to_int(y))); break;
            case 0x61: y = pop(p); x = pop(p); push(p, vnum(to_int(x) | to_int(y))); break;
            case 0x66: y = pop(p); x = pop(p); push(p, vbool(strict_eq(x, y))); break;
            case 0x67: y = pop(p); x = pop(p); push(p, less(p, y, x)); break;
            case 0x81: { int f = (int)rd_u16(&b); if (t) go_frame(p, t, f + 1, 1); break; }
            case 0x83: { const char *u = rd_str(&b); command(p, u, rd_str(&b)); break; }
            case 0x9A: { x = pop(p); y = pop(p); command(p, to_str(p, y)->s, to_str(p, x)->s); break; }
            case 0x87: { unsigned i = rd_u8(&b); x = pop(p); push(p, x); if ((int)i < c->nregs) c->regs[i] = x; break; }
            case 0x88: c->pool = pool_at(p, c->m, b.d, b.n); break;
            case 0x8C: if (t) { const char *s = rd_str(&b); int f = label_frame(t->tl, s); if (f) go_frame(p, t, f, 1); else complain(p, "no label %s", s); } break;
            case 0x9B: case 0x8E: {
                obj *f = obj_new(p, O_FUNC); const char *name = rd_str(&b); f->nparams = (int)rd_u16(&b); if (op == 0x8E) { f->v2 = 1; f->nregs = (int)rd_u8(&b); f->flags = (int)rd_u16(&b); }
                f->params = b.d + b.o; for (int i = 0; i < f->nparams; i++) { if (f->v2) rd_u8(&b); rd_str(&b); }
                size_t k = rd_u16(&b); f->code = d + r.o; f->code_n = k > n - r.o ? n - r.o : k; r.o += f->code_n; f->movie = c->m; f->pool = c->pool; f->base = c->base; f->link = c->scope;
                if (*name) set_var(p, c, str_c(p, name), vobj(f)); else push(p, vobj(f));
                break;
            }
            case 0x96:
                while (b.o < b.n && !b.bad) switch (rd_u8(&b)) {
                    case 0: push(p, vstr(str_c(p, rd_str(&b)))); break;
                    case 1: { union { uint32_t u; float f; } u = { rd_u32(&b) }; push(p, vnum(u.f)); break; }
                    case 2: push(p, (val){ .t = V_NULL }); break;
                    case 3: push(p, UNDEF); break;
                    case 4: { unsigned i = rd_u8(&b); push(p, (int)i < c->nregs ? c->regs[i] : UNDEF); break; }
                    case 5: push(p, vbool((int)rd_u8(&b))); break;
                    case 6: { uint64_t h = rd_u32(&b); union { uint64_t u; double d; } u = { h << 32 | rd_u32(&b) }; push(p, vnum(u.d)); break; }
                    case 7: push(p, vnum((int32_t)rd_u32(&b))); break;
                    case 8: push(p, pooled(p, c, rd_u8(&b))); break;
                    case 9: push(p, pooled(p, c, rd_u16(&b))); break;
                    default: b.bad = 1; complain(p, "push type");
                }
                break;
            case 0x99: case 0x9D: {
                int16_t j = (int16_t)rd_u16(&b); if (op == 0x9D && !to_bool(pop(p))) break;
                if ((j < 0 && (size_t)-j > r.o) || (j > 0 && (size_t)j > n - r.o)) goto out;
                r.o = (size_t)((ptrdiff_t)r.o + j); break;
            }
            case 0x9F: { unsigned f = rd_u8(&b); int bias = f & 2 ? (int)rd_u16(&b) : 0; x = pop(p); if (t) go_value(p, t, x, !(f & 1), bias); break; }
            default: complain(p, "action 0x%02X", op);
        }
        if (r.bad) break;
    }
out:
#undef T
    p->depth--; return ret;
}
static void drain(fl_player *p) {
    int guard = 0;
    while (p->qh < p->qt && guard++ < 100000) {
        action a = p->q[p->qh++]; if (a.clip->removed) continue;
        p->sp = 0; p->steps = 0;
        if (a.fn) { call(p, a.fn, vobj(a.clip), NULL, 0); continue; }
        ctx c = { .base = a.clip, .target = a.clip, .scope = &a.clip->o, .self = vobj(a.clip), .m = a.m, .regs = p->regs, .nregs = 4 }; run(p, &c, a.d, a.n);
    }
    p->qh = p->qt = 0;
}

/* ---- 不要なものを捨てる ---- */
typedef struct { cell **s; int n, cap; } marks;
static void mark(marks *k, void *v) { cell *c = v; if (!c || c->mark) return; c->mark = 1; if (c->is_str) return; if (k->n == k->cap) { k->cap = k->cap ? k->cap * 2 : 256; k->s = realloc(k->s, sizeof(cell *) * (size_t)k->cap); } k->s[k->n++] = c; }
static void mark_val(marks *k, val v) { if (v.t == V_STR) mark(k, v.s); else if (v.t == V_OBJ) mark(k, v.o); }
static void gc(fl_player *p) {
    marks k = { 0 }; for (fl_movie *m = p->movies; m; m = m->next) m->mark = 0;
    p->boot->mark = 1; mark(&k, p->root); mark(&k, p->globals); mark(&k, p->hover); mark(&k, p->press);
    for (int i = 0; i < 4; i++) mark_val(&k, p->regs[i]);
    for (int i = 0; i < p->nsaves; i++) mark(&k, p->saves[i]);
    for (int i = 0; i < p->nv; i++) { mark(&k, p->voices[i].so); mark(&k, p->voices[i].owner); }
    for (int i = 0; i < p->nr; i++) mark(&k, p->reqs[i].clip);
    while (k.n) {
        obj *o = (obj *)k.s[--k.n]; for (int i = 0; i < o->n; i++) { mark(&k, o->p[i].k); mark_val(&k, o->p[i].v); }
        mark(&k, o->link); mark(&k, o->base); mark(&k, o->owner); mark(&k, o->name); if (o->movie) o->movie->mark = 1;
        if (o->cls == O_NODE) { node *n = (node *)o; mark(&k, n->parent); mark(&k, n->name); if (n->movie) n->movie->mark = 1; for (int i = 0; i < n->nkids; i++) mark(&k, n->kids[i]); }
    }
    free(k.s);
    for (fl_movie *m = p->movies; m; m = m->next) if (m->mark) for (int i = 0; i < 256; i++) for (fl_pool *q = m->pools[i]; q; q = q->next) for (int j = 0; j < q->count; j++) ((cell *)q->str[j])->mark = 1;
    int alive = 0;
    for (cell **c = &p->cells; *c;) {
        cell *x = *c; if (x->mark) { x->mark = 0; alive++; c = &x->next; continue; }
        *c = x->next;
        if (!x->is_str) { obj *o = (obj *)x; free(o->p); free(o->url); if (o->cls == O_NODE) { node *n = (node *)o; free(n->kids); free(n->filters); free(n->ev); free(n->text); free(n->var); } }
        free(x);
    }
    for (fl_movie **m = &p->movies; *m;) { fl_movie *x = *m; if (x->mark) { m = &x->next; continue; } *m = x->next; fl_movie_free(x); }
    p->ncells = alive; p->gc_at = alive * 2 + 20000;
}

/* ---- 描く順番 ---- */
static fl_cmd *emit(fl_player *p, int type) { if (p->nc == p->cc) { p->cc = p->cc ? p->cc * 2 : 256; p->cmds = realloc(p->cmds, sizeof(fl_cmd) * (size_t)p->cc); } fl_cmd *c = &p->cmds[p->nc++]; memset(c, 0, sizeof *c); c->type = type; c->m = MAT1; c->cx = CX1; return c; }
static void draw(fl_player *p, node *n, fl_mat m, fl_cx cx, int masking);
static void draw_kids(fl_player *p, node *n, fl_mat m, fl_cx cx, int masking) {
    int until[32], top = 0;
    for (int i = 0; i < n->nkids; i++) {
        node *k = n->kids[i]; while (top && k->depth > until[top - 1]) { emit(p, FL_CMD_MASK_END); top--; }
        if (k->clip_depth && !masking) { if (top == 32) continue; emit(p, FL_CMD_MASK_BEGIN); draw(p, k, m, CX1, 1); emit(p, FL_CMD_MASK_USE); until[top++] = k->clip_depth; }
        else if (!k->clip_depth) draw(p, k, m, cx, masking);
    }
    while (top--) emit(p, FL_CMD_MASK_END);
}
static void draw(fl_player *p, node *n, fl_mat m, fl_cx cx, int masking) {
    if (!n->visible) return;
    m = mat_mul(m, n->m); cx = cx_mul(cx, n->cx); if (!masking && cx.mul[3] <= 0 && cx.add[3] <= 0) return;
    int group = !masking && (n->nfilters || n->blend == 3 || (n->blend >= 2 && cx.mul[3] < 1));
    if (n->blend > 3 && !masking) complain(p, "blend mode %d", n->blend);
    if (group) {
        float b[4] = { 1e9f, 1e9f, -1e9f, -1e9f }; bounds(n, m, b); if (b[2] <= b[0] || b[3] <= b[1]) return;
        fl_cmd *c = emit(p, FL_CMD_GROUP_BEGIN); c->cx = cx; c->blend = n->blend == 3 ? 3 : 0; c->filter_first = p->nf; c->filter_count = n->nfilters; memcpy(c->box, b, sizeof b);
        while (p->nf + n->nfilters > p->cf) { p->cf = p->cf ? p->cf * 2 : 32; p->fs = realloc(p->fs, sizeof(fl_filter) * (size_t)p->cf); }
        if (n->nfilters) { memcpy(p->fs + p->nf, n->filters, sizeof(fl_filter) * (size_t)n->nfilters); p->nf += n->nfilters; }
        cx = CX1;
    }
    if (n->kind == N_SHAPE) { fl_mesh *q = fl_char_mesh(n->movie, n->ch); if (q && q->draw_count) { fl_cmd *c = emit(p, FL_CMD_SHAPE); c->mesh = q->id; c->m = m; c->cx = cx; } }
    else if (n->kind == N_EDIT) {
        const char *s = n->text ? n->text : "";
        if (n->var && *n->var && n->parent) { ctx c = { .base = n->parent, .target = n->parent, .scope = &n->parent->o, .self = vobj(n->parent), .m = n->movie, .regs = p->regs, .nregs = 4 }; val v = get_var(p, &c, str_c(p, n->var)); if (v.t != V_UNDEF) s = to_str(p, v)->s; }
        int k = (int)strlen(s) + 1; if (k > 1) {
            fl_cmd *c = emit(p, FL_CMD_TEXT); c->m = m; c->cx = cx; memcpy(c->box, n->fbox, sizeof c->box); c->font_size = n->fsize; memcpy(c->color, n->fcolor, sizeof c->color); c->bold = n->bold; c->align = n->align; c->text_first = p->nt;
            while (p->nt + k > p->ct) { p->ct = p->ct ? p->ct * 2 : 256; p->tx = realloc(p->tx, (size_t)p->ct); }
            memcpy(p->tx + p->nt, s, (size_t)k); p->nt += k;
        }
    } else draw_kids(p, n, m, cx, masking);
    if (group) emit(p, FL_CMD_GROUP_END);
}
uint64_t fl_hash(uint64_t h, const void *d, size_t n) { const uint8_t *s = d; h ^= 14695981039346656037ull; for (size_t i = 0; i < n; i++) h = (h ^ s[i]) * 1099511628211ull; return h; }
void fl_apply_alpha(uint8_t *d, size_t row, const uint8_t *a, int w, int h) {
    for (int y = 0; y < h; y++, d += row, a += w) for (int x = 0; x < w; x++) { uint8_t *q = d + 4 * x, k = a[x]; for (int i = 0; i < 3; i++) if (q[i] > k) q[i] = k; q[3] = k; }
}
int fl_over(fl_player *p) { return p->hover != NULL; }
static uint64_t mix(uint64_t h, const void *d, size_t n) { const uint8_t *s = d; for (size_t i = 0; i < n; i++) h = (h ^ s[i]) * 1099511628211ull; return h; }
const fl_scene *fl_render(fl_player *p) {
    p->nc = p->nf = p->nt = 0; draw(p, p->root, MAT1, CX1, 0);
    fl_scene *s = &p->scene; s->cmds = p->cmds; s->cmd_count = p->nc; s->filters = p->fs; s->texts = p->tx ? p->tx : ""; memcpy(s->background, p->boot->background, sizeof s->background);
    s->hash = mix(mix(mix(14695981039346656037ull, p->cmds, sizeof(fl_cmd) * (size_t)p->nc), p->fs, sizeof(fl_filter) * (size_t)p->nf), p->tx, (size_t)p->nt); return s;
}

/* ---- 入口 ---- */
static fl_movie *movie_add(fl_player *p, const uint8_t *d, size_t n, const char *url) { fl_movie *m = fl_movie_open(d, n, url, &p->uid); if (m) { m->next = p->movies; p->movies = m; } return m; }
fl_player *fl_open(const uint8_t *swf, size_t size, const char *url, const fl_host *host) {
    fl_player *p = calloc(1, sizeof *p); if (host) p->h = *host;
    p->uid = 1; p->seed = (unsigned)time(NULL); p->gc_at = 20000; p->mx = p->my = -1;
    static size_t none[2]; p->empty = (fl_timeline){ (const uint8_t *)"", 0, 1, none, NULL, 0 };
    if (!(p->boot = movie_add(p, swf, size, url))) { free(p); return NULL; }
    p->globals = obj_new(p, O_PLAIN); static const struct { const char *n; int c; } k[] = { { "Sound", O_CLASS_SOUND }, { "ContextMenu", O_CLASS_OBJECT }, { "Object", O_CLASS_OBJECT }, { "SharedObject", O_CLASS_SHARED }, { "Math", O_MATH } };
    for (int i = 0; i < 5; i++) put(p->globals, str_c(p, k[i].n), vobj(obj_new(p, k[i].c)));
    p->root = node_new(p, N_CLIP); p->root->movie = p->boot; p->root->tl = &p->boot->root; enlist(p, p->root); return p;
}
void fl_close(fl_player *p) {
    if (!p) return;
    for (cell *c = p->cells, *n; c; c = n) { n = c->next; if (!c->is_str) { obj *o = (obj *)c; free(o->p); free(o->url); if (o->cls == O_NODE) { node *q = (node *)o; free(q->kids); free(q->filters); free(q->ev); free(q->text); free(q->var); } } free(c); }
    for (fl_movie *m = p->movies, *n; m; m = n) { n = m->next; fl_movie_free(m); }
    for (int i = 0; i < p->nr; i++) free(p->reqs[i].url);
    free(p->q); free(p->voices); free(p->reqs); free(p->saves); free(p->cmds); free(p->fs); free(p->tx); free(p);
}
void fl_size(fl_player *p, int *w, int *h, float *rate) { *w = (int)(p->boot->box[2] - p->boot->box[0]); *h = (int)(p->boot->box[3] - p->boot->box[1]); *rate = p->boot->rate; }
void fl_frame(fl_player *p) {
    if (p->ncells > p->gc_at) gc(p);
    p->time += 1000.0 / (p->boot->rate > 0 ? p->boot->rate : 24);
    int n = 0; for (node *e = p->exec; e; e = e->enext) n++;
    node **l = malloc(sizeof(node *) * (size_t)(n + 1)); n = 0; for (node *e = p->exec; e; e = e->enext) l[n++] = e;
    for (int i = 0; i < n; i++) if (!l[i]->removed) clip_run(p, l[i]);
    free(l); drain(p);
    /* 絵が変わると、動かさなくても指の下のボタンが変わる */
    if (!p->down) fl_mouse(p, p->mx, p->my, 0);
}
void fl_hold(fl_player *p, int frame) { if (p->nhold < 8) p->hold[p->nhold++] = frame; }
static int held(fl_player *p) { for (int i = 0; i < p->nhold; i++) if (p->hold[i] == p->root->cur) return 1; return 0; }
void fl_mouse(fl_player *p, float x, float y, int down) {
    if (held(p)) { x = y = -1; down = 0; }
    p->mx = x; p->my = y; node *h = x >= 0 && y >= 0 ? pick(p->root, x, y) : NULL;
    if (h != p->hover) { node *o = p->hover; p->hover = h; if (!p->press && !p->down) { if (o) mouse_event(p, o, M_OUT); if (h) mouse_event(p, h, M_OVER); } else if (p->press && p->press->kind == N_BUTTON) button_state(p, p->press, h == p->press ? B_DOWN : B_OVER); }
    if (down && !p->down) { p->down = 1; p->press = h; if (h) mouse_event(p, h, M_PRESS); }
    else if (!down && p->down) {
        node *o = p->press; p->down = 0; p->press = NULL;
        if (o) mouse_event(p, o, o == h ? M_RELEASE : M_CANCEL);
        drain(p); if (h && !h->removed && h != o) mouse_event(p, h, M_OVER);
    }
    drain(p);
}
int fl_key(fl_player *p, int code) { if (held(p)) return 0; int r = key_event(p, p->root, code); drain(p); return r; }
void fl_loaded(fl_player *p, int id, const uint8_t *d, size_t n) {
    for (int i = 0; i < p->nr; i++) if (p->reqs[i].id == id) {
        request q = p->reqs[i]; memmove(p->reqs + i, p->reqs + i + 1, (size_t)(p->nr - i - 1) * sizeof(request)); p->nr--;
        if (q.clip && !q.clip->removed) {
            q.clip->loading = 0; fl_movie *m = n ? movie_add(p, d, n, q.url) : NULL;
            if (m) { q.clip->movie = m; q.clip->tl = &m->root; q.clip->cur = 0; q.clip->playing = 1; q.clip->inited = 0; } else complain(p, "could not load %s", q.url);
        }
        free(q.url); return;
    }
}
void fl_sound_done(fl_player *p, int id) {
    for (int i = 0; i < p->nv; i++) if (p->voices[i].id == id) {
        obj *s = p->voices[i].so; voice_drop(p, i); prop *f = s ? find(s, "onSoundComplete") : NULL;
        if (f && f->v.t == V_OBJ && f->v.o->cls == O_FUNC) { p->sp = 0; p->steps = 0; call(p, f->v.o, vobj(s), NULL, 0); drain(p); }
        return;
    }
}
void fl_save_all(fl_player *p) { for (int i = 0; i < p->nsaves; i++) if (p->saves[i]->dirty) save_write(p, p->saves[i]); }

static fl_char *by_uid(fl_player *p, uint32_t id, fl_movie **mv) { for (fl_movie *m = p->movies; m; m = m->next) for (int i = 0; i < 65536; i++) if (m->chars[i].uid == id && m->chars[i].kind) { *mv = m; return &m->chars[i]; } return NULL; }
const fl_mesh *fl_mesh_get(fl_player *p, uint32_t id) { fl_movie *m; fl_char *c = by_uid(p, id, &m); return c ? fl_char_mesh(m, c) : NULL; }
int fl_bitmap_get(fl_player *p, uint32_t id, fl_bitmap *out) { fl_movie *m; fl_char *c = by_uid(p, id, &m); if (!c) { memset(out, 0, sizeof *out); return 0; } return fl_char_bitmap(m, c, out); }
const uint8_t *fl_sound_get(fl_player *p, uint32_t id, size_t *size, int *skip) {
    fl_movie *m; fl_char *c = by_uid(p, id, &m); if (!c || c->kind != CH_SOUND || c->n < 7 || c->d[0] >> 4 != 2) return NULL;
    *skip = (int16_t)(c->d[5] | c->d[6] << 8); *size = c->n - 7; return c->d + 7;
}
static node *loaded_clip(node *n, fl_movie *boot) { if (n->movie && n->movie != boot && n->tl == &n->movie->root) return n; for (int i = 0; i < n->nkids; i++) { node *r = loaded_clip(n->kids[i], boot); if (r) return r; } return NULL; }
void fl_get_stats(fl_player *p, fl_stats *s) {
    memset(s, 0, sizeof *s); s->frame = p->root->cur; s->total = p->root->tl->frames; for (node *e = p->exec; e; e = e->enext) s->clips++;
    s->objects = p->ncells; s->loading = p->nr; s->errors = p->errors; node *n = loaded_clip(p->root, p->boot); s->movie = n ? n->movie->url : ""; s->movie_frame = n ? n->cur : 0; s->movie_total = n ? n->tl->frames : 0; s->movie_playing = n ? n->playing : 0;
}
static int seek_buttons(fl_player *p, node *n, fl_mat m, float *xy, int limit, int k) {
    if (!n->visible || k >= limit) return k;
    m = mat_mul(m, n->m);
    if ((n->kind == N_BUTTON || is_button(n)) && node_enabled(n)) {
        float b[4] = { 1e9f, 1e9f, -1e9f, -1e9f };
        if (n->kind == N_BUTTON) { fl_rd r = button_rd(n); brec q; while (button_rec(n, &r, &q)) if (q.states & B_HIT) { node *t = char_node(p, n->movie, q.id); if (t) { fl_mat z = mat_mul(m, q.a.m); if (t->kind == N_CLIP) run_tags(p, t, 1, 1); bounds(t, z, b); retire(p, t); } } } else bounds(n, m, b);
        for (int i = 0; i < 25 && b[2] > b[0]; i++) { static const float o[] = { .5f, .3f, .7f, .15f, .85f }; float x = b[0] + (b[2] - b[0]) * o[i % 5], y = b[1] + (b[3] - b[1]) * o[i / 5]; if (x >= 0 && y >= 0 && x < 800 && y < 600 && pick(p->root, x, y) == n) { xy[2 * k] = x; xy[2 * k + 1] = y; return k + 1; } }
        return k;
    }
    for (int i = 0; i < n->nkids; i++) k = seek_buttons(p, n->kids[i], m, xy, limit, k);
    return k;
}
int fl_buttons(fl_player *p, float *xy, int limit) { if (held(p)) return 0; int k = seek_buttons(p, p->root, MAT1, xy, limit, 0); p->qh = p->qt = 0; return k; }
/* そこを押したら物語が進みそうか (1: 進む -1: 戻る・終わる 0: 分からない -2: 何も起きない)。確かめるときに奥まで行くため */
int fl_way(fl_player *p, float x, float y) {
    node *n = pick(p->root, x, y), *t; if (!n || n->kind != N_BUTTON || !(t = n->parent)) return 0;
    int from = p->qt, way = 0; if (!button_event(p, n, 4 | 8, 0)) return -2;
    node *top = loaded_clip(p->root, p->boot); if (!top) top = p->root;
    for (int i = from; i < p->qt; i++) {
        fl_rd r = { p->q[i].d, p->q[i].n, 0, 0, 0 };
        while (r.o < r.n && !r.bad) {
            unsigned c = rd_u8(&r), l = c & 128 ? rd_u16(&r) : 0; const char *a = (const char *)r.d + r.o; if (r.bad || l > r.n - r.o) break;
            int f = 0; if (c == 4) f = t->cur + 1; else if (c == 5) f = t->cur - 1; else if (c == 0x81 && l > 1) f = (r.d[r.o] | r.d[r.o + 1] << 8) + 1;
            else if (c == 0x8C && l) { f = strcasestr(a, "menu") || strcasestr(a, "top") || strcasestr(a, "save") || strcasestr(a, "quit") || strcasestr(a, "load") || !strcmp(a, "episode_tree") || !strcmp(a, "shojihin") ? 0 : label_frame(t->tl, a); if (!f) way = -1; }
            else if ((c == 0x96 || c == 0x88) && l >= 9) { for (unsigned k = 0; k + 9 <= l; k++) if (!memcmp(a + k, "nextFrame", 9)) f = t->cur + 1; }
            if (f > t->cur && (t == top || c == 0x96 || c == 0x88)) way = 1; else if (f && f <= t->cur && t == top && !way) way = -1;
            r.o += l;
        }
    }
    p->qt = from; return way;
}
void fl_force_frame(fl_player *p, int frame) { node *n = loaded_clip(p->root, p->boot); if (!n) n = p->root; go_frame(p, n, frame, n->playing ? 0 : 1); drain(p); }
