/* flash/ の中だけで使う。SWF の読み込み。 */
#ifndef FL_SWF_H
#define FL_SWF_H
#include "flash.h"

typedef struct { const uint8_t *d; size_t n, o; int bit, bad; } fl_rd;   /* 範囲を越えたら 0 を返し bad を立てる */
unsigned rd_u8(fl_rd *r); unsigned rd_u16(fl_rd *r); uint32_t rd_u32(fl_rd *r);
uint32_t rd_bits(fl_rd *r, int n); int32_t rd_sbits(fl_rd *r, int n);
void rd_align(fl_rd *r); const char *rd_str(fl_rd *r); void rd_skip(fl_rd *r, size_t n);
fl_mat rd_mat(fl_rd *r); fl_cx rd_cx(fl_rd *r, int alpha); void rd_rect(fl_rd *r, float box[4]);
/* 次のタグ。無ければ 0 */
int rd_tag(fl_rd *r, int *code, fl_rd *body);

typedef struct { const char *name; int frame; } fl_label;
typedef struct { const uint8_t *d; size_t n; int frames; size_t *at; fl_label *labels; int label_count; } fl_timeline;

enum { CH_NONE, CH_SHAPE, CH_BITMAP, CH_TEXT, CH_EDIT, CH_BUTTON, CH_SPRITE, CH_SOUND, CH_FONT };
typedef struct {
    int kind, tag; const uint8_t *d; size_t n;      /* d は文字番号の後から */
    uint32_t uid; fl_mesh *mesh; fl_timeline *timeline;
    const uint8_t *button_sound; size_t button_sound_size;
} fl_char;
typedef struct { const char *name; int id; } fl_export;
typedef struct fl_pool { const uint8_t *at; int count; void **str; struct fl_pool *next; } fl_pool;
typedef struct fl_movie {
    uint8_t *data; size_t size; char *url;
    int version; float box[4], rate, background[4];
    fl_char chars[65536];
    fl_export *exports; int export_count;
    const uint8_t *jpeg_tables; size_t jpeg_tables_size;
    fl_timeline root;
    fl_pool *pools[256];
    int mark; struct fl_movie *next;
} fl_movie;
fl_movie *fl_movie_open(const uint8_t *swf, size_t size, const char *url, uint32_t *next_uid);
void fl_movie_free(fl_movie *m);
fl_mesh *fl_char_mesh(fl_movie *m, fl_char *c);
int fl_char_bitmap(fl_movie *m, fl_char *c, fl_bitmap *out);
int fl_mesh_hit(const fl_mesh *mesh, float x, float y);
#endif
