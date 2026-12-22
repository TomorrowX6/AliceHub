/* Finds out by numbers which way up .dlt frames are: compares one frame with the same picture kept as .gyu. */
#include "../exh_image.h"
#include <stdio.h>
#include <stdlib.h>
static uint8_t *slurp(const char *p, size_t *n) { FILE *f = fopen(p, "rb"); if (!f) exit(2); fseek(f, 0, SEEK_END); *n = ftell(f); rewind(f); uint8_t *b = malloc(*n); *n = fread(b, 1, *n, f); fclose(f); return b; }
int main(int c, char **v) {
    if (c < 3) return 2;
    size_t a, b; uint8_t *g = slurp(v[1], &a), *d = slurp(v[2], &b); exh_gyu_info h;
    if (exh_gyu_info_read(g, a, &h)) return 1;
    uint8_t *p = malloc((size_t)h.w * h.h * 4), *q = malloc((size_t)h.w * h.h * 4);
    printf("gyu %d", exh_gyu_rgba(g, a, 0, p));
    exh_dlt *D = exh_dlt_open(d, b); if (!D) return 1;
    printf(" size %ux%u dlt %dx%d frames %d delay %d\n", h.w, h.h, exh_dlt_width(D), exh_dlt_height(D), exh_dlt_frames(D), exh_dlt_delay_ms(D));
    int n = exh_dlt_frames(D), at[] = {0, n / 2, n - 1};
    for (int k = 0, i = 0; i < n; i++) {
        if (exh_dlt_rgba(D, i, q)) { printf("frame %d bad\n", i); return 1; }
        if (k > 2 || i != at[k]) continue;
        k++;
        double same = 0, flip = 0, as = 0, af = 0;
        for (unsigned y = 0; y < h.h; y++) for (unsigned x = 0; x < h.w * 4; x++) {
            int u = p[y * h.w * 4 + x], s = q[y * h.w * 4 + x], t = q[(h.h - 1 - y) * h.w * 4 + x];
            if (x % 4 == 3) { as += abs(u - s); af += abs(u - t); } else { same += abs(u - s); flip += abs(u - t); }
        }
        double m = (double)h.w * h.h; printf("frame %d colour diff: as decoded %.2f, upside down %.2f; alpha %.2f %.2f\n", i, same / m / 3, flip / m / 3, as / m, af / m);
    }
}
