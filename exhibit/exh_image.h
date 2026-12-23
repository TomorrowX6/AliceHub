/* ExHIBIT pictures: .gyu (still) and .dlt (frame animation). No platform dependencies. */
#ifndef EXH_IMAGE_H
#define EXH_IMAGE_H
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct { uint32_t flags, mode, key, bpp, w, h, data, alpha, colors, stride, alpha_stride; } exh_gyu_info;

int exh_gyu_info_read(const uint8_t *file, size_t size, exh_gyu_info *info);
/* rgba: w*h*4 bytes, top row first, not premultiplied. table_key is used when the file has no key of its own.
 * Returns 0, or a negative number when the file is broken. */
int exh_gyu_rgba(const uint8_t *file, size_t size, uint32_t table_key, uint8_t *rgba);

typedef struct exh_dlt exh_dlt;
/* Keeps its own copy of the file. NULL when the file is broken. */
exh_dlt *exh_dlt_open(const uint8_t *file, size_t size);
void exh_dlt_close(exh_dlt *d);
int exh_dlt_width(const exh_dlt *d);
int exh_dlt_height(const exh_dlt *d);
int exh_dlt_frames(const exh_dlt *d);
int exh_dlt_delay_ms(const exh_dlt *d);
/* Draws frame n (0-based). Frames are differences, so going forward one by one is the cheap order. */
int exh_dlt_rgba(exh_dlt *d, int n, uint8_t *rgba);

/* Colours multiplied by their own alpha, as Core Graphics wants them. */
void exh_premultiply(uint8_t *rgba, size_t pixels);

/* One moment of a wipe: white pixels whose alpha says how far each place has come. `gray` 0 comes first,
 * `at` goes from 0 to 256, `soft` (1 to 255) is the width of the edge. */
void exh_wipe(const uint8_t *gray, size_t pixels, int at, int soft, uint8_t *rgba);

/* Shared LZSS (also used for the transparency part of .gyu). 0 when exactly `out_size` bytes came out. */
int exh_lzss(const uint8_t *in, size_t in_size, uint8_t *out, size_t out_size, size_t *used);

#ifdef __cplusplus
}
#endif
#endif
