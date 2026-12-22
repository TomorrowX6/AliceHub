/* Checks the C core against a real game folder without showing any of its content: prints counts only.
 * usage: check <game folder> <scenario key, 1024 bytes> <def.rld key, 1024 bytes> <list of files> <part> */
#include "../exh_data.h"
#include "../exh_image.h"
#include "../exh_vm.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *root;
static uint8_t key[1024], key_def[1024];

static uint8_t *slurp(const char *path, size_t *size) {
    char p[1024];
    snprintf(p, sizeof p, "%s%s%s", *path == '=' ? "" : root, *path == '=' ? "" : "/", *path == '=' ? path + 1 : path);
    FILE *f = fopen(p, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END); long n = ftell(f); rewind(f);
    uint8_t *b = malloc(n + 1);
    *size = fread(b, 1, n, f);
    fclose(f);
    return b;
}

static int ends(const char *s, const char *e) { size_t a = strlen(s), b = strlen(e); return a >= b && !strcmp(s + a - b, e); }

static char names[600][64]; static int seen[600], n_names;
static int name_of(const char *s) {
    for (int k = 0; k < n_names; k++) if (!strcmp(names[k], s)) return k;
    snprintf(names[n_names], 64, "%s", s);
    return n_names++;
}

static int feed(exh_vm *vm) {
    char p[200]; size_t n = 0;
    snprintf(p, sizeof p, "rld/%s.rld", exh_vm_wanted(vm));
    uint8_t *b = slurp(p, &n);
    int r = exh_vm_feed(vm, b, n);
    free(b);
    return r;
}

/* Plays from the top with random answers. Returns 0 when the story came back to the title. */
static int play(uint32_t seed, long *commands, long *messages, long *choices) {
    exh_vm *vm = exh_vm_new(key, seed);
    exh_vm_start(vm, "start");
    int started = 0, result = 1, favourite = (int)(seed >> 8) % 6;   /* a route needs the same person again and again */
    if (favourite < 0) favourite = 0;
    for (long n = 0; n < 3000000; n++) {
        exh_step s = exh_vm_step(vm);
        if (s == EXH_NEED_FILE) {
            if (started && !strcmp(exh_vm_wanted(vm), "title")) { result = 0; break; }
            if (feed(vm)) { printf("seed %u: cannot load %s\n", seed, exh_vm_wanted(vm)); break; }
            seen[name_of(exh_vm_scenario(vm))] = 1;
            continue;
        }
        if (s != EXH_COMMAND) { printf("seed %u: stopped (%d) %s\n", seed, s, exh_vm_error(vm)); break; }
        const exh_cmd *c = exh_vm_command(vm);
        ++*commands;
        seed = seed * 1103515245u + 12345u;
        uint32_t r = seed >> 16;
        if (c->op == 28) ++*messages;
        if (c->op == 21) {          /* a choice: one of the values that has a text */
            int v[9], k = 0; const char *p = c->s[0];
            for (int f = 0; p && f < 12; f++) { if (f > 2 && atoi(p) > 0) v[k++] = atoi(p); p = strchr(p, '\t'); if (p) p++; }
            if (!k) { printf("choice without answers\n"); break; }
            exh_vm_set_reg(vm, atoi(c->s[0]), v[r % k]);
            ++*choices;
        }
        if (c->op == 205) {         /* buttons: "start" on the title, a random place on the map */
            if (!strcmp(exh_vm_scenario(vm), "title_release")) { exh_vm_set_reg(vm, 1300, 12); started = 1; }
            else { static const int place[] = {10, 14, 15, 16, 17, 18}; exh_vm_set_reg(vm, 1300, place[r % 10 ? (unsigned)favourite : r / 10 % 6]); }
            ++*choices;
        }
    }
    exh_vm_free(vm);
    return result;
}

static int same(const exh_cmd *a, const exh_cmd *b) {
    if (a->op != b->op || a->n_int != b->n_int || a->n_str != b->n_str || (a->n_int && memcmp(a->i, b->i, a->n_int * sizeof *a->i))) return 0;
    for (int k = 0; k < a->n_str; k++) if (strcmp(a->s[k], b->s[k])) return 0;
    return 1;
}

static exh_step next(exh_vm *vm) {
    exh_step s;
    while ((s = exh_vm_step(vm)) == EXH_NEED_FILE) if (feed(vm)) return EXH_ERROR;
    return s;
}

/* Plays a while with a second machine that is thrown away and restored from a save again and again: both must agree. */
static int play_saving(uint32_t seed, long steps, long *saves) {
    exh_vm *vm = exh_vm_new(key, seed), *copy = NULL;
    int bad = 0;
    exh_vm_start(vm, "start");
    for (long n = 0; n < steps && !bad; n++) {
        if (next(vm) != EXH_COMMAND) break;
        const exh_cmd *c = exh_vm_command(vm);
        if (copy && (next(copy) != EXH_COMMAND || !same(c, exh_vm_command(copy)) || exh_vm_position(vm) != exh_vm_position(copy))) { bad = 1; break; }
        seed = seed * 1103515245u + 12345u;
        uint32_t r = seed >> 16;
        if (c->op == 28 || c->op == 21 || c->op == 205) if (!copy || r % 40 == 0) {
            size_t size = exh_vm_save(vm, NULL, 0), again;
            uint8_t *data = malloc(size), *data2 = malloc(size);
            exh_vm_save(vm, data, size);
            if (copy) exh_vm_free(copy);
            copy = exh_vm_new(key, 99);
            for (int k = 0; k < EXH_SHARED; k++) exh_vm_set_shared(copy, k, exh_vm_shared(vm, k));
            bad = exh_vm_load(copy, data, size) || next(copy) != EXH_COMMAND || !same(c, exh_vm_command(copy));
            again = exh_vm_save(copy, data2, size);
            bad |= again != size || memcmp(data, data2, size);
            free(data); free(data2);
            ++*saves;
        }
        int n_reg = -1, v = 0;
        if (c->op == 21) {
            int f = 0; const char *p = c->s[0];
            for (n_reg = atoi(p); p && f < 12; f++) { if (f > 2 && atoi(p) > 0 && (!v || r % 2)) v = atoi(p); p = strchr(p, '\t'); if (p) p++; }
        }
        if (c->op == 205) { static const int place[] = {10, 14, 15, 16, 17, 18}; n_reg = 1300; v = strcmp(exh_vm_scenario(vm), "title_release") ? place[r % 6] : 12; }
        if (n_reg >= 0) { exh_vm_set_reg(vm, n_reg, v); if (copy) exh_vm_set_reg(copy, n_reg, v); }
    }
    exh_vm_free(vm);
    if (copy) exh_vm_free(copy);
    return bad;
}

int main(int argc, char **argv) {
    if (argc < 6) return 2;
    root = argv[1];
    FILE *a = fopen(argv[2], "rb"), *b = fopen(argv[3], "rb"), *l = fopen(argv[4], "r");
    if (!a || !b || !l || fread(key, 1, 1024, a) != 1024 || fread(key_def, 1, 1024, b) != 1024) return 2;
    const char *part = argv[5];
    char line[512];
    size_t n;
    long bad = 0, done = 0;

    if (!strcmp(part, "story")) {
        long commands = 0, messages = 0, choices = 0, unresolved = 0, files = 0;
        while (fgets(line, sizeof line, l)) {
            line[strcspn(line, "\r\n")] = 0;
            if (!ends(line, ".rld") || ends(line, "def.rld")) continue;
            exh_vm *vm = exh_vm_new(key, 1);
            line[strlen(line) - 4] = 0;
            exh_vm_start(vm, strrchr(line, '/') + 1);
            exh_step s;
            int broken = 0;
            while ((s = exh_vm_step(vm)) == EXH_NEED_FILE && !(broken = feed(vm))) {}
            if (broken) { bad++; printf("cannot read %s\n", line); }
            unresolved += exh_vm_unresolved(vm);
            files++;
            exh_vm_free(vm);
        }
        int plays = argc > 6 ? atoi(argv[6]) : 200;
        for (int k = 1; k <= plays; k++) bad += play((uint32_t)k * 2654435761u, &commands, &messages, &choices) != 0;
        int story = 0; for (int k = 0; k < n_names; k++) story += names[k][0] >= '0' && names[k][0] <= '9' && seen[k];
        printf("scenarios %ld, jumps without a target %ld\nplayed %d times: bad %ld, commands %ld, messages %ld, choices %ld, story files visited %d\n",
               files, unresolved, plays, bad, commands, messages, choices, story);
        return bad || unresolved;
    }

    if (!strcmp(part, "save")) {
        int plays = argc > 6 ? atoi(argv[6]) : 20;
        long saves = 0;
        for (int k = 1; k <= plays; k++) bad += play_saving((uint32_t)k * 2654435761u, 15000, &saves);
        printf("played %d times while restoring %ld saves: bad %ld\n", plays, saves, bad);
        return bad != 0;
    }

    uint32_t keys[20000]; int nk = 0;
    exh_rld def;
    uint8_t *f = slurp("rld/def.rld", &n);
    if (!f || exh_rld_open(f, n, key_def, &def)) { printf("def.rld\n"); return 1; }
    nk = exh_picture_keys(&def, keys, 20000);
    exh_rld_close(&def); free(f);
    int mod = argc > 6 ? atoi(argv[6]) : 1, rem = argc > 7 ? atoi(argv[7]) : 0, k = 0;
    long frames = 0, blank = 0;
    while (fgets(line, sizeof line, l)) {
        line[strcspn(line, "\r\n")] = 0;
        if (!ends(line, part) || k++ % mod != rem) continue;
        if (!(f = slurp(line, &n))) { bad++; continue; }
        if (!strcmp(part, ".gyu")) {
            exh_gyu_info h;
            int number = atoi(strrchr(line, '/') + 1), r = exh_gyu_info_read(f, n, &h);
            if (!r) {
                uint8_t *px = malloc((size_t)h.w * h.h * 4);
                r = exh_gyu_rgba(f, n, number >= 0 && number < nk ? keys[number] : 0, px);
                if (!r) { size_t clear = 0, all = (size_t)h.w * h.h; for (size_t i = 0; i < all; i++) clear += !px[i * 4 + 3]; blank += clear == all; }
                free(px);
            }
            if (r) { bad++; if (bad < 6) printf("bad %d\n", r); }
        } else {
            exh_dlt *d = exh_dlt_open(f, n);
            if (!d) bad++;
            else {
                uint8_t *px = malloc((size_t)exh_dlt_width(d) * exh_dlt_height(d) * 4);
                for (int i = 0; i < exh_dlt_frames(d); i++, frames++) if (exh_dlt_rgba(d, i, px)) { bad++; break; }
                free(px); exh_dlt_close(d);
            }
        }
        free(f); done++;
    }
    printf("%s: read %ld, bad %ld, frames %ld, fully clear %ld, keys %d\n", part, done, bad, frames, blank, nk);
    return bad != 0;
}
