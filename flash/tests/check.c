/* 実際のゲームに対する検査。中身は表示せず、件数だけを出す。
     check <フォルダ> <swf> play <種> <コマ数>    ボタンを無作為に押して進める
     check <フォルダ> <swf> decode                全部の図形・画像・音を展開する
     check <フォルダ> <swf> seek <種> <回数>      無作為なコマへ飛び、順に進めたときと同じ絵になるか比べる */
#include "../flash.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *dir; static fl_player *P;
static struct { int id; char url[256]; } want[16]; static int wants;
static struct { char name[64]; uint8_t *d; size_t n; } save[16]; static int saves, writes;
static struct { int id, at; } snd[256]; static int snds, started, loads, missing, quit, now;
static uint8_t *slurp(const char *name, size_t *n) { char p[1024]; snprintf(p, sizeof p, "%s/%s", dir, name); FILE *f = fopen(p, "rb"); if (!f) return NULL; fseek(f, 0, SEEK_END); *n = (size_t)ftell(f); rewind(f); uint8_t *d = malloc(*n + 1); *n = fread(d, 1, *n, f); fclose(f); return d; }
static void h_load(void *c, int id, const char *u) { (void)c; if (wants < 16) { want[wants].id = id; snprintf(want[wants++].url, 256, "%s", u); } }
static int h_read(void *c, const char *name, uint8_t **d, size_t *n) { (void)c; for (int i = 0; i < saves; i++) if (!strcmp(save[i].name, name) && save[i].n) { *d = malloc(save[i].n); memcpy(*d, save[i].d, save[i].n); *n = save[i].n; return 1; } return 0; }
static void h_write(void *c, const char *name, const uint8_t *d, size_t n) { (void)c; writes++; int i = 0; while (i < saves && strcmp(save[i].name, name)) i++; if (i == 16) return; if (i == saves) { saves++; snprintf(save[i].name, 64, "%s", name); } free(save[i].d); save[i].d = malloc(n + 1); if (n) memcpy(save[i].d, d, n); save[i].n = n; }
static void h_start(void *c, const fl_voice *v) { (void)c; started++; if (v->url) { size_t n; uint8_t *d = slurp(v->url, &n); if (!d) { missing++; printf("missing sound %s\n", v->url); } free(d); } if (snds < 256) { snd[snds].id = v->voice; snd[snds++].at = now + 240; } }
static void h_stop(void *c, int id) { (void)c; for (int i = 0; i < snds; i++) if (snd[i].id == id) { snd[i] = snd[--snds]; return; } }
static void h_volume(void *c, int id, float v) { (void)c; (void)id; (void)v; }
static void h_command(void *c, const char *n, const char *a) { (void)c; (void)a; if (!strcmp(n, "quit")) quit++; }
/* 元のゲームの打ち間違い (PC でも何も起きない) */
static int faults; static void h_log(void *c, const char *t) { (void)c; if (!strcmp(t, "no label 2-史入浴-魔,") || !strcmp(t, "no label A~Bへ")) return; faults++; printf("log: %s\n", t); }
static fl_host host = { NULL, h_load, h_read, h_write, h_start, h_stop, h_volume, h_command, h_log };
static void tick(void) {
    now++;
    for (int i = 0; i < wants; i++) { size_t n = 0; uint8_t *d = slurp(want[i].url, &n); loads++; if (!d) { missing++; printf("missing %s\n", want[i].url); } fl_loaded(P, want[i].id, d, d ? n : 0); free(d); }
    wants = 0; fl_frame(P);
    for (int i = snds - 1; i >= 0; i--) if (i < snds && snd[i].at <= now) { int id = snd[i].id; snd[i] = snd[--snds]; fl_sound_done(P, id); }
}
static unsigned R; static unsigned rnd(void) { return R = R * 1103515245u + 12345u, R >> 8; }
int main(int c, char **v) {
    if (c < 4) return 2;
    dir = v[1]; size_t n; uint8_t *d = slurp(v[2], &n); if (!d || !(P = fl_open(d, n, v[2], &host))) { puts("cannot open"); return 1; }
    fl_hold(P, 5); int w, h; float rate; fl_size(P, &w, &h, &rate); printf("%s %dx%d %.0ffps\n", v[2], w, h, rate);
    if (!strcmp(v[3], "decode")) {
        int meshes = 0, verts = 0, images = 0, bad = 0, sounds = 0; size_t px = 0;
        uint32_t last = 0; for (uint32_t id = 1; id < 60000 && id < last + 3000; id++) {
            const fl_mesh *m = fl_mesh_get(P, id); if (m) { last = id; meshes++; verts += m->vertices; continue; }
            fl_bitmap b; if (fl_bitmap_get(P, id, &b)) { last = id; images++; px += (size_t)b.width * (size_t)b.height; if (!b.bgra && !b.jpeg) bad++; fl_bitmap_free(&b); continue; }
            size_t k; int s; const uint8_t *q = fl_sound_get(P, id, &k, &s); if (q) { last = id; sounds++; if (q[0] != 0xFF || (q[1] & 0xE0) != 0xE0) bad++; }
        }
        printf("meshes %d vertices %d images %d Mpx %.0f sounds %d bad %d\n", meshes, verts, images, (double)px / 1e6, sounds, bad); fl_close(P); free(d); return bad != 0;
    }
    if (!strcmp(v[3], "script")) {
        /* 決めた手順: w<コマ> 待つ  c<x>,<y> 押す  k<番号> キー  n<回> 物語を進める  r 開き直す  p 今の様子を出す */
        for (int i = 4; i < c; i++) {
            char *a = v[i] + 1; float x, y, xy[128]; int b;
            if (*v[i] == 'w') for (int k = atoi(a); k > 0; k--) tick();
            else if (*v[i] == 'c' && sscanf(a, "%f,%f", &x, &y) == 2) { fl_mouse(P, x, y, 1); fl_mouse(P, x, y, 0); fl_mouse(P, -1, -1, 0); tick(); }
            else if (*v[i] == 'k') fl_key(P, atoi(a));
            else if (*v[i] == 'n') for (int k = atoi(a), t = 0; k > 0 && t < 20000; t++) { tick(); if (t % 4) continue; b = fl_buttons(P, xy, 64); for (int j = 0; j < b; j++) if (fl_way(P, xy[2 * j], xy[2 * j + 1]) == 1) { fl_mouse(P, xy[2 * j], xy[2 * j + 1], 1); fl_mouse(P, xy[2 * j], xy[2 * j + 1], 0); fl_mouse(P, -1, -1, 0); k--; break; } }
            else if (*v[i] == 'r') { fl_save_all(P); fl_close(P); P = fl_open(d, n, v[2], &host); fl_hold(P, 5); wants = snds = quit = 0; }
            else if (*v[i] == 'p') { fl_stats s; fl_get_stats(P, &s); b = fl_buttons(P, xy, 64); printf("main %d %s %d hash %016llx writes %d saves %d quit %d buttons", s.frame, s.movie, s.movie_frame, (unsigned long long)fl_render(P)->hash, writes, saves, quit); for (int j = 0; j < b; j++) printf(" (%.0f,%.0f %d)", xy[2 * j], xy[2 * j + 1], fl_way(P, xy[2 * j], xy[2 * j + 1])); puts(""); }
        }
        fl_save_all(P); if (getenv("SOL_OUT")) for (int i = 0; i < saves; i++) { char q[512]; snprintf(q, 512, "%s/%s.sol", getenv("SOL_OUT"), save[i].name); FILE *f = fopen(q, "wb"); if (f) { fwrite(save[i].d, 1, save[i].n, f); fclose(f); } }
        fl_close(P); free(d); return missing != 0;
    }
    R = (unsigned)atoi(v[4]); int turns = atoi(v[5]);
    if (!strcmp(v[3], "seek")) {
        /* 順に進めた絵 (スクリプトの影響を除くため、押さずに 1 コマずつ飛ぶ) と、いきなり飛んだ絵を比べる */
        fl_stats s; fl_get_stats(P, &s); int same = 0, diff = 0; tick();
        for (int i = 0; i < turns; i++) {
            int to = 2 + (int)(rnd() % (unsigned)(s.total - 2)); fl_force_frame(P, to > 6 ? to - 5 : 1); for (int k = to > 6 ? to - 4 : 2; k <= to; k++) fl_force_frame(P, k); uint64_t a = fl_render(P)->hash; int ca = fl_render(P)->cmd_count;
            fl_force_frame(P, to > s.total / 2 ? 1 : s.total); fl_force_frame(P, to); int cb = fl_render(P)->cmd_count; if (a == fl_render(P)->hash) same++; else { diff++; if (diff < 6) printf("frame %d: %d / %d commands\n", to, ca, cb); }
        }
        printf("seek same %d different %d\n", same, diff); fl_close(P); return 0;
    }
    if (!strcmp(v[3], "trace")) {
        /* 場面が変わるたびに 1 行。待っている理由を調べるため */
        char prev[128] = ""; int shown = 0;
        for (int i = 0; i < turns && shown < 120; i++) {
            tick(); fl_stats s; fl_get_stats(P, &s); float xy[128]; int b = fl_buttons(P, xy, 64); const fl_scene *sc = fl_render(P); char t[128];
            snprintf(t, sizeof t, "main %d %s %d buttons %d", s.frame, s.movie, s.movie_frame, b);
            if (strcmp(t, prev)) { printf("%6d %s | cmds %d voices %d clips %d\n", i, t, sc->cmd_count, snds, s.clips); strcpy(prev, t); shown++; for (int k = 0; k < b && k < 12; k++) printf("  (%.0f,%.0f)", xy[2 * k], xy[2 * k + 1]); if (b) puts(""); }
            if (b && i % (c > 6 ? atoi(v[6]) : 24) == 0) { int q = (int)(rnd() % (unsigned)b); printf("  click %.0f,%.0f\n", xy[2 * q], xy[2 * q + 1]); fl_mouse(P, xy[2 * q], xy[2 * q + 1], 1); fl_mouse(P, xy[2 * q], xy[2 * q + 1], 0); fl_mouse(P, -1, -1, 0); }
        }
        fl_close(P); return 0;
    }
    /* 広く回る: その場面で一番押していないボタンを選ぶ。終了したら開き直す (セーブは残る) */
    enum { NM = 24, NA = 1 << 16 }; struct { char name[32]; int total, seen; unsigned char *hit; } mv[NM]; int nm = 0, clicks = 0, stuck = 0, most = 0, keys = 0, idle = 0, opens = 0, errors = 0; uint64_t last = 0; size_t cmds = 0;
    /* 物語を奥へ進むため、押した結果 (進む・変わらない・戻る) を場面ごとと、ボタンの位置ごとに覚える */
    static unsigned acts[NA], used[NA]; static signed char way[NA]; static struct { int fwd, same, back; } pos[NA]; unsigned from = 0, where = 0; int since = 0, was = 0, waited = 0; char wasin[32] = ""; int pace = c > 6 ? atoi(v[6]) : 4; static struct { char at[64]; int n; } held[64]; int nheld = 0;
    for (int i = 0; i < turns; i++) {
        tick(); fl_stats s; fl_get_stats(P, &s); const char *name = *s.movie ? s.movie : "(main)"; int cur = *s.movie ? s.movie_frame : s.frame, total = *s.movie ? s.movie_total : s.total, k = 0;
        while (k < nm && strcmp(mv[k].name, name)) k++;
        if (k == nm && nm < NM) { nm++; snprintf(mv[k].name, 32, "%s", name); mv[k].total = total; mv[k].seen = 0; mv[k].hit = calloc((size_t)total + 2, 1); }
        if (k < NM && cur <= mv[k].total && !mv[k].hit[cur]) { mv[k].hit[cur] = 1; mv[k].seen++; }
        const fl_scene *sc = fl_render(P); cmds += (size_t)sc->cmd_count; if (sc->cmd_count > most) most = sc->cmd_count;
        idle = sc->hash == last ? idle + 1 : 0; last = sc->hash; float xy[128]; int b = i % pace == 0 || idle > 300 ? fl_buttons(P, xy, 64) : 0;
        if (quit || (idle > 300 && !b)) {
            if (from) { way[from] = -1; pos[where].back++; from = 0; }
            if (!quit) { char at[64]; snprintf(at, 64, "main %d %s %d", s.frame, s.movie, s.movie_frame); int j = 0; while (j < nheld && strcmp(held[j].at, at)) j++; if (j < 64) { if (j == nheld) { nheld++; strcpy(held[j].at, at); } held[j].n++; } stuck++; }
            errors += s.errors; fl_save_all(P); fl_close(P); P = fl_open(d, n, v[2], &host); fl_hold(P, 5); opens++; quit = wants = snds = idle = 0; continue;
        }
        if (from && ++since == pace) {
            int w = strcmp(wasin, name) ? (*s.movie ? 1 : -1) : cur > was && cur < was + 60 ? 1 : cur == was ? 0 : cur > was ? 1 : -1;
            way[from] = (signed char)w; if (w > 0) pos[where].fwd++; else if (w < 0) pos[where].back++; else pos[where].same++; from = 0;
        }
        if (i % pace) continue;
        if (c > 7 && i > atoi(v[7]) && i < atoi(v[7]) + 400) { printf("%d %s %d buttons", i, name, cur); for (int j = 0; j < b; j++) printf(" (%.0f,%.0f %d)", xy[2 * j], xy[2 * j + 1], fl_way(P, xy[2 * j], xy[2 * j + 1])); puts(""); }
        if (b) {
            int q = 0; unsigned best = ~0u, slot = 0, spot = 0;
            for (int j = 0; j < b; j++) { char t[96]; snprintf(t, 96, "%s %d %d %.0f %.0f", name, s.frame, cur, xy[2 * j], xy[2 * j + 1]); unsigned h = 2166136261u; for (char *z = t; *z; z++) h = (h ^ (unsigned char)*z) * 16777619u; h |= 1; unsigned a = h % NA; while (used[a] && used[a] != h) a = (a + 1) % NA; used[a] = h; snprintf(t, 96, "%s %.0f %.0f", name, xy[2 * j], xy[2 * j + 1]); unsigned g = 2166136261u; for (char *z = t; *z; z++) g = (g ^ (unsigned char)*z) * 16777619u; g %= NA;
                int hint = fl_way(P, xy[2 * j], xy[2 * j + 1]), kind = hint ? hint : acts[a] ? way[a] : pos[g].back > pos[g].fwd ? -1 : pos[g].same > pos[g].fwd ? 0 : 1; if (kind > 0 && acts[a] > 3 && way[a] < 1) kind = 0; if (hint == -2) continue; unsigned w = (kind > 0 ? acts[a] * 2 : kind ? 60 + acts[a] * 10 : 12 + acts[a] * 6) + rnd() % 3; if (w < best) { best = w; q = j; slot = a; spot = g; } }
            /* 「次へ」は文字が出終わってから現れる。戻るボタンしかない間は待つ */
            if (best == ~0u) continue;
            if (best >= 12 && ++waited * pace < 32) continue;
            waited = 0; acts[slot]++; from = slot; where = spot; since = 0; if (c > 7 && i > atoi(v[7]) && i < atoi(v[7]) + 400) printf("   -> %.0f,%.0f way %d n %u cost %u\n", xy[2 * q], xy[2 * q + 1], way[slot], acts[slot], best); was = cur; snprintf(wasin, 32, "%s", name); fl_mouse(P, xy[2 * q], xy[2 * q + 1], 1); fl_mouse(P, xy[2 * q], xy[2 * q + 1], 0); fl_mouse(P, -1, -1, 0); clicks++;
        }
        if (rnd() % 6 == 0) keys += fl_key(P, 32);
    }
    fl_stats s; fl_get_stats(P, &s); fl_save_all(P); errors += s.errors;
    printf("clicks %d keys %d loads %d sounds %d writes %d saves %d missing %d reopened %d errors %d stuck %d | clips %d objects %d commands avg %zu max %d\n", clicks, keys, loads, started, writes, saves, missing, opens, errors, stuck, s.clips, s.objects, cmds / (size_t)(turns ? turns : 1), most);
    for (int k = 0; k < nm; k++) { printf("  %-20s %d / %d frames\n", mv[k].name, mv[k].seen, mv[k].total); free(mv[k].hit); }
    for (int k = 0; k < nheld; k++) printf("  stuck at %s: %d\n", held[k].at, held[k].n);
    for (int i = 0; i < saves; i++) free(save[i].d);
    fl_close(P); free(d); return missing || faults;
}
