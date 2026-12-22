#include "exh_ogg.h"
#include <stdlib.h>
#include <string.h>
#include <vorbis/vorbisfile.h>

#define HEAD 44
#define LIMIT (512u << 20)

struct memory { const uint8_t *p; size_t size, at; };

static size_t read_memory(void *to, size_t unit, size_t count, void *ctx) {
    struct memory *m = ctx;
    size_t left = m->size - m->at, n = unit * count;
    if (n > left) n = left;
    memcpy(to, m->p + m->at, n);
    m->at += n;
    return unit ? n / unit : 0;
}
static int seek_memory(void *ctx, ogg_int64_t offset, int whence) {
    struct memory *m = ctx;
    ogg_int64_t to = offset + (whence == SEEK_CUR ? (ogg_int64_t)m->at : whence == SEEK_END ? (ogg_int64_t)m->size : 0);
    if (to < 0 || to > (ogg_int64_t)m->size) return -1;
    m->at = (size_t)to;
    return 0;
}
static long tell_memory(void *ctx) { return (long)((struct memory *)ctx)->at; }

static void w32(uint8_t *p, uint32_t v) { p[0] = v; p[1] = v >> 8; p[2] = v >> 16; p[3] = v >> 24; }
static void w16(uint8_t *p, uint32_t v) { p[0] = v; p[1] = v >> 8; }

int exh_ogg_to_wav(const uint8_t *ogg, size_t size, uint8_t **wav, size_t *wav_size) {
    struct memory m = {ogg, size, 0};
    ov_callbacks calls = {read_memory, seek_memory, NULL, tell_memory};
    OggVorbis_File f;
    *wav = NULL; *wav_size = 0;
    if (ov_open_callbacks(&m, &f, NULL, 0, calls)) return -1;
    vorbis_info *info = ov_info(&f, -1);
    ogg_int64_t total = ov_pcm_total(&f, -1);
    int result = -2;
    uint8_t *out = NULL;
    if (info && total > 0 && info->channels > 0 && info->channels <= 2 && total < (ogg_int64_t)(LIMIT / 4)) {
        uint32_t frame = 2 * (uint32_t)info->channels, bytes = (uint32_t)total * frame;
        if ((out = malloc(HEAD + (size_t)bytes))) {
            uint32_t done = 0;
            int section;
            while (done < bytes) {
                long n = ov_read(&f, (char *)out + HEAD + done, (int)(bytes - done > 65536 ? 65536 : bytes - done), 0, 2, 1, &section);
                if (n == OV_HOLE) continue;
                if (n <= 0) break;
                done += (uint32_t)n;
            }
            if (done) {
                memcpy(out, "RIFF", 4); w32(out + 4, 36 + done); memcpy(out + 8, "WAVEfmt ", 8);
                w32(out + 16, 16); w16(out + 20, 1); w16(out + 22, (uint32_t)info->channels);
                w32(out + 24, (uint32_t)info->rate); w32(out + 28, (uint32_t)info->rate * frame); w16(out + 32, frame); w16(out + 34, 16);
                memcpy(out + 36, "data", 4); w32(out + 40, done);
                *wav = out; *wav_size = HEAD + (size_t)done; out = NULL; result = 0;
            }
        }
    }
    free(out);
    ov_clear(&f);
    return result;
}
