/* ExHIBIT data files: .rld (scenario) and the voice archive (res2000.grp + res2001.grp...). */
#ifndef EXH_DATA_H
#define EXH_DATA_H
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    uint16_t op;
    uint8_t flags;      /* top 4 bits of the record header */
    uint8_t n_int, n_str;
    const int32_t *i;
    const char *const *s; /* CP932, NUL terminated */
} exh_cmd;

typedef struct {
    int n;
    const exh_cmd *cmd;
    const char *links;  /* "library,common": files whose records follow this one's. May be empty */
    void *priv;
} exh_rld;

#define EXH_KEY_SIZE 1024
/* key: EXH_KEY_SIZE bytes. 0 when every record was read and nothing is left over. */
int exh_rld_open(const uint8_t *file, size_t size, const uint8_t *key, exh_rld *out);
void exh_rld_close(exh_rld *r);

typedef struct { int volume; uint32_t offset, size; } exh_voice;
/* index: the whole res2000.grp. volume is 1, 2, 3... (res2001.grp, res2002.grp...). 0 when found. */
int exh_voice_find(const uint8_t *index, size_t size, uint32_t id, exh_voice *out);

/* The picture keys kept in def.rld (command 195, table 0): fills up to max keys, returns how many. */
int exh_picture_keys(const exh_rld *def, uint32_t *keys, int max);

/* Keys of the music files (`m07.ogg` uses keys[7]). Only the first `words` 32 bit words of a file are locked. */
int exh_music_keys(const exh_rld *def, uint32_t *keys, int max, int *words);
void exh_music_unlock(uint8_t *ogg, size_t size, uint32_t key, int words);

#ifdef __cplusplus
}
#endif
#endif
