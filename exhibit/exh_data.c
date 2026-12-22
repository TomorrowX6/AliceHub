#include "exh_data.h"
#include <stdlib.h>
#include <string.h>

#define KEYED 0xffc0u   /* only this many bytes after the header are scrambled */
#define FIRST 0x114u

static uint32_t rd32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }

struct block { char links[FIRST - 0x14 + 1]; uint8_t *text; int32_t *ints; const char **strs; exh_cmd *cmd; };

void exh_rld_close(exh_rld *r) {
    struct block *b = r->priv;
    if (b) { free(b->text); free(b->ints); free(b->strs); free(b->cmd); free(b); }
    memset(r, 0, sizeof *r);
}

int exh_rld_open(const uint8_t *file, size_t size, const uint8_t *key, exh_rld *out) {
    memset(out, 0, sizeof *out);
    if (size < FIRST || memcmp(file, "\0DLR", 4)) return -1;
    uint32_t count = rd32(file + 12);
    if (count > size / 4) return -1;
    struct block *b = calloc(1, sizeof *b);
    if (!b) return -4;
    out->priv = b;
    b->text = malloc(size + 1);
    b->cmd = calloc(count + 1, sizeof *b->cmd);
    b->ints = malloc((size / 4 + 1) * sizeof *b->ints);
    b->strs = malloc((size + 1) * sizeof *b->strs);
    if (!b->text || !b->cmd || !b->ints || !b->strs) { exh_rld_close(out); return -4; }
    memcpy(b->text, file, size);
    b->text[size] = 0;
    size_t keyed = size - 16 < KEYED ? (size - 16) & ~(size_t)3 : KEYED;
    for (size_t i = 0; i < keyed; i++) b->text[16 + i] ^= key[i % EXH_KEY_SIZE];

    size_t p = FIRST, ni = 0, ns = 0;
    for (uint32_t k = 0; k < count; k++) {
        if (size - p < 4) goto bad;
        uint32_t h = rd32(b->text + p);
        exh_cmd *c = &b->cmd[k];
        p += 4;
        c->op = h & 0xffff; c->n_int = h >> 16 & 0xff; c->n_str = h >> 24 & 0xf; c->flags = h >> 28;
        if ((size - p) / 4 < c->n_int) goto bad;
        c->i = b->ints + ni;
        for (int j = 0; j < c->n_int; j++, p += 4) b->ints[ni++] = (int32_t)rd32(b->text + p);
        c->s = b->strs + ns;
        for (int j = 0; j < c->n_str; j++) {
            const uint8_t *end = p < size ? memchr(b->text + p, 0, size - p) : NULL;
            if (!end) goto bad;
            b->strs[ns++] = (const char *)b->text + p;
            p = (size_t)(end - b->text) + 1;
        }
    }
    if (p != size) goto bad;
    if (rd32(b->text + 16)) memcpy(b->links, b->text + 0x14, FIRST - 0x14);
    out->links = b->links;
    out->n = (int)count;
    out->cmd = b->cmd;
    return 0;
bad:
    exh_rld_close(out);
    return -2;
}

int exh_voice_find(const uint8_t *x, size_t size, uint32_t id, exh_voice *out) {
    if (size < 16 || memcmp(x, "AiFS", 4)) return -1;
    uint32_t volumes = rd32(x + 12);
    size_t p = 16;
    for (uint32_t v = 0; v < volumes; v++) {
        if (size - p < 20) return -1;
        uint32_t number = rd32(x + p + 4), first = rd32(x + p + 8), count = rd32(x + p + 16);
        p += 20;
        if ((size - p) / 8 < count) return -1;
        if (id >= first && id - first < count) {
            const uint8_t *e = x + p + 8 * (size_t)(id - first);
            out->volume = (int)number; out->offset = rd32(e); out->size = rd32(e + 4);
            return out->size ? 0 : 1;
        }
        p += 8 * (size_t)count;
    }
    return 1;
}

/* Command 195: `kind,?,count,0,0,key0,key1,...`. Kind 0 is for pictures, 1 for music. */
static int key_list(const exh_rld *def, char kind, uint32_t *keys, int max, int *count) {
    for (int k = 0; k < def->n; k++) {
        const exh_cmd *c = &def->cmd[k];
        if (c->op != 195 || !c->n_str || c->s[0][0] != kind || c->s[0][1] != ',') continue;
        const char *s = c->s[0];
        for (int skip = 0; skip < 5; skip++) {
            if (!(s = strchr(s, ','))) return 0;
            s++;
            if (skip == 1 && count) *count = atoi(s);
        }
        int n = 0;
        while (n < max && s && *s) { keys[n++] = (uint32_t)strtoul(s, NULL, 16); s = strchr(s, ','); if (s) s++; }
        return n;
    }
    return 0;
}

int exh_picture_keys(const exh_rld *def, uint32_t *keys, int max) { return key_list(def, '0', keys, max, NULL); }
int exh_music_keys(const exh_rld *def, uint32_t *keys, int max, int *words) { *words = 0; return key_list(def, '1', keys, max, words); }

void exh_music_unlock(uint8_t *ogg, size_t size, uint32_t key, int words) {
    static const uint8_t turn[8] = {2, 15, 7, 11, 1, 15, 23, 3};
    if (!key) return;
    for (int i = 0; i < words && (size_t)i * 4 + 4 <= size; i++) {
        uint8_t *p = ogg + (size_t)i * 4;
        uint32_t v = p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
        v = (v << turn[i & 7] | v >> (32 - turn[i & 7])) ^ key;
        p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
    }
}
