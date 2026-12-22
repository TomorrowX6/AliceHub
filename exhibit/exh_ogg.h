/* Ogg Vorbis to a WAV file in memory (16 bit). The only part of exhibit/ that needs a library (libvorbisfile). */
#ifndef EXH_OGG_H
#define EXH_OGG_H
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* 0 when good; *wav is to be released with free(). */
int exh_ogg_to_wav(const uint8_t *ogg, size_t size, uint8_t **wav, size_t *wav_size);

#ifdef __cplusplus
}
#endif
#endif
