/* Flash (SWF 8 まで、ActionScript 1/2) のゲームを動かすための C の部分。画面と音は呼び出し側が出す。
   ファイルの読み書きもすべて呼び出し側が行う。1 つの fl_player は 1 つのスレッドからだけ使うこと。 */
#ifndef FLASH_H
#define FLASH_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

typedef struct { float a, b, c, d, tx, ty; } fl_mat;      /* x' = a x + c y + tx,  y' = b x + d y + ty (ピクセル) */
typedef struct { float mul[4], add[4]; } fl_cx;           /* RGBA。add は 0..1 */

/* ---- 図形 ---- */
enum { FL_SOLID, FL_LINEAR, FL_RADIAL, FL_BITMAP };
typedef struct {
    int first, count;           /* 頂点の範囲 (三角形) */
    int stroke;                 /* 0: 重なりの偶奇で塗る  1: 重なりをすべて塗る */
    int paint;
    float color[4];
    uint32_t bitmap; int smooth, repeat;
    fl_mat inverse;             /* 図形の座標 → グラデーション (-1..1) または画像のピクセル */
    int stops; float stop_at[15]; float stop_color[15][4];
    float box[4];               /* x0 y0 x1 y1 */
} fl_draw;
typedef struct { uint32_t id; float *xy; int vertices; fl_draw *draws; int draw_count; float box[4]; } fl_mesh;

/* ---- 画像 ---- */
typedef struct {
    int width, height;
    uint8_t *bgra;              /* 透明度を掛けた画素。JPEG のときは NULL */
    uint8_t *jpeg; size_t jpeg_size;
    uint8_t *alpha;             /* JPEG に付ける透明度 (alpha_size = 幅 × 高さ)。無ければ NULL */
    size_t alpha_size;
} fl_bitmap;
void fl_bitmap_free(fl_bitmap *bitmap);

/* ---- 1 画面の描き方 ---- */
enum { FL_FILTER_SHADOW, FL_FILTER_BLUR, FL_FILTER_GLOW, FL_FILTER_BEVEL, FL_FILTER_MATRIX = 6 };
typedef struct {
    int kind;
    float color[4], color2[4];  /* color2 はベベルの明るい側 */
    float blur_x, blur_y, dx, dy, strength;
    int inner, knockout, on_top, hide_source, passes;
    float matrix[20];
} fl_filter;
enum { FL_CMD_SHAPE, FL_CMD_TEXT, FL_CMD_MASK_BEGIN, FL_CMD_MASK_USE, FL_CMD_MASK_END, FL_CMD_GROUP_BEGIN, FL_CMD_GROUP_END };
typedef struct {
    int type;
    uint32_t mesh;
    fl_mat m; fl_cx cx;
    int blend;                  /* GROUP_BEGIN: 0 普通 3 乗算 */
    int filter_first, filter_count;
    float box[4];               /* TEXT: 文字の枠 (m を掛ける前)  GROUP_BEGIN: 画面での範囲 */
    int text_first;             /* TEXT: texts の中の位置 (UTF-8, NUL 終端) */
    float font_size, color[4]; int bold, align;
} fl_cmd;
typedef struct { const fl_cmd *cmds; int cmd_count; const fl_filter *filters; const char *texts; uint64_t hash; float background[4]; } fl_scene;

/* ---- 音 ---- */
typedef struct {
    int voice;                  /* 0 より大きい番号 */
    uint32_t sound;             /* 埋め込みの音。外のファイルなら 0 */
    const char *url;
    int loops;                  /* 鳴らす回数 */
    int64_t in, out;            /* 44.1kHz での範囲。out が 0 なら最後まで */
    int env_count; const uint32_t *env;   /* [位置, 左, 右] × env_count。音量は 0..32768 */
    float volume;
} fl_voice;

typedef struct {
    void *context;
    void (*load)(void *context, int request, const char *url);                        /* 後で fl_loaded を呼ぶ */
    int (*read_save)(void *context, const char *name, uint8_t **data, size_t *size);  /* 1: あり (malloc した data)  0: 無い */
    void (*write_save)(void *context, const char *name, const uint8_t *data, size_t size);
    void (*sound_start)(void *context, const fl_voice *voice);
    void (*sound_stop)(void *context, int voice);
    void (*sound_volume)(void *context, int voice, float volume);
    void (*command)(void *context, const char *name, const char *argument);           /* fscommand */
    void (*log)(void *context, const char *text);
} fl_host;

typedef struct fl_player fl_player;
/* swf は写しを取る。読めなければ NULL */
fl_player *fl_open(const uint8_t *swf, size_t size, const char *url, const fl_host *host);
void fl_close(fl_player *p);
void fl_size(fl_player *p, int *width, int *height, float *rate);
void fl_frame(fl_player *p);                            /* 1 コマ進める */
void fl_mouse(fl_player *p, float x, float y, int down);  /* 画面の外は負の値 */
int fl_key(fl_player *p, int code);                       /* 使われたら 1 */
/* 起動した SWF のルートがこのコマにいる間は、押しても何も起きないようにする */
void fl_hold(fl_player *p, int frame);
void fl_loaded(fl_player *p, int request, const uint8_t *data, size_t size);  /* size 0 は失敗 */
void fl_sound_done(fl_player *p, int voice);
void fl_save_all(fl_player *p);                         /* 終わる前に呼ぶ */
const fl_scene *fl_render(fl_player *p);                /* 次の呼び出しまで有効 */
const fl_mesh *fl_mesh_get(fl_player *p, uint32_t id);  /* 図形の id は使い回さない */
int fl_bitmap_get(fl_player *p, uint32_t id, fl_bitmap *out);
const uint8_t *fl_sound_get(fl_player *p, uint32_t id, size_t *size, int *skip);  /* MP3 */

/* 絵の控えを見分けるための計算と、JPEG の画素 (BGRA) に透明度を付ける計算 (色はもう掛けてある。はみ出す分は Flash と同じく切る) */
uint64_t fl_hash(uint64_t seed, const void *data, size_t size);
void fl_apply_alpha(uint8_t *bgra, size_t row, const uint8_t *alpha, int width, int height);
int fl_over(fl_player *p);                              /* 指の下にボタンがあるか */

/* 確かめるため */
typedef struct { int frame, total, clips, objects, loading; int errors; const char *movie; int movie_frame, movie_total, movie_playing; } fl_stats;
void fl_get_stats(fl_player *p, fl_stats *out);
int fl_buttons(fl_player *p, float *xy, int limit);     /* 今押せる場所の中心 */
int fl_way(fl_player *p, float x, float y);
void fl_force_frame(fl_player *p, int frame);           /* 読み込んだ SWF (無ければ本体) を frame へ */

/* ---- 音を混ぜる (どのスレッドからでもよい) ---- */
typedef struct fl_mixer fl_mixer;
fl_mixer *fl_mixer_new(void);
void fl_mixer_free(fl_mixer *m);
/* pcm: 44.1kHz ステレオ 16bit。mixer が free する */
void fl_mixer_start(fl_mixer *m, const fl_voice *voice, int16_t *pcm, int64_t frames);
void fl_mixer_stop(fl_mixer *m, int voice);
void fl_mixer_volume(fl_mixer *m, int voice, float volume);
void fl_mixer_render(fl_mixer *m, float *left, float *right, int frames);
int fl_mixer_done(fl_mixer *m);                         /* 鳴り終わった番号を 1 つずつ。無ければ 0 */
#ifdef __cplusplus
}
#endif
#endif
