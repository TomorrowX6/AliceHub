#include "flash.h"
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

typedef struct { int id; int16_t *pcm; int64_t n, in, out, at; int loops; float volume, now; uint32_t *env; int env_n, env_at; int64_t played; } track;
struct fl_mixer { pthread_mutex_t lock; track t[64]; int n; int done[256]; int nd; };
fl_mixer *fl_mixer_new(void) { fl_mixer *m = calloc(1, sizeof *m); pthread_mutex_init(&m->lock, NULL); return m; }
static void finish(fl_mixer *m, int i, int tell) { track *t = &m->t[i]; if (tell && m->nd < 256) m->done[m->nd++] = t->id; free(t->pcm); free(t->env); memmove(t, t + 1, (size_t)(m->n - i - 1) * sizeof *t); m->n--; }
void fl_mixer_free(fl_mixer *m) { if (!m) return; while (m->n) finish(m, 0, 0); pthread_mutex_destroy(&m->lock); free(m); }
void fl_mixer_start(fl_mixer *m, const fl_voice *v, int16_t *pcm, int64_t n) {
    pthread_mutex_lock(&m->lock);
    int64_t out = v->out > 0 && v->out < n ? v->out : n;
    if (!pcm || v->in >= out || m->n == 64) { free(pcm); if (m->nd < 256) m->done[m->nd++] = v->voice; }
    else {
        track t = { .id = v->voice, .pcm = pcm, .n = n, .in = v->in, .out = out, .at = v->in, .loops = v->loops, .volume = v->volume, .now = v->volume };
        if (v->env_count) { t.env_n = v->env_count; t.env = malloc(sizeof(uint32_t) * 3 * (size_t)v->env_count); memcpy(t.env, v->env, sizeof(uint32_t) * 3 * (size_t)v->env_count); }
        m->t[m->n++] = t;
    }
    pthread_mutex_unlock(&m->lock);
}
void fl_mixer_stop(fl_mixer *m, int id) { pthread_mutex_lock(&m->lock); for (int i = m->n - 1; i >= 0; i--) if (m->t[i].id == id) finish(m, i, 0); pthread_mutex_unlock(&m->lock); }
void fl_mixer_volume(fl_mixer *m, int id, float v) { pthread_mutex_lock(&m->lock); for (int i = 0; i < m->n; i++) if (m->t[i].id == id) m->t[i].volume = v; pthread_mutex_unlock(&m->lock); }
static void envelope(track *t, float *l, float *r) {
    uint32_t *e = t->env; while (t->env_at + 1 < t->env_n && (int64_t)e[3 * (t->env_at + 1)] <= t->played) t->env_at++;
    int i = t->env_at; float a = e[3 * i + 1], b = e[3 * i + 2];
    if (i + 1 < t->env_n && t->played > (int64_t)e[3 * i]) { float k = (float)(t->played - e[3 * i]) / (float)(e[3 * i + 3] - e[3 * i]); a += (e[3 * i + 4] - a) * k; b += (e[3 * i + 5] - b) * k; }
    *l = a / 32768; *r = b / 32768;
}
void fl_mixer_render(fl_mixer *m, float *left, float *right, int frames) {
    memset(left, 0, sizeof(float) * (size_t)frames); memset(right, 0, sizeof(float) * (size_t)frames); pthread_mutex_lock(&m->lock);
    for (int i = m->n - 1; i >= 0; i--) {
        track *t = &m->t[i]; float step = (t->volume - t->now) / (float)(frames ? frames : 1); int over = 0;
        for (int k = 0; k < frames; k++) {
            if (t->at >= t->out) { if (--t->loops <= 0) { over = 1; break; } t->at = t->in; }
            float l = 1, r = 1; if (t->env_n) envelope(t, &l, &r);
            t->now += step; left[k] += t->pcm[2 * t->at] / 32768.f * l * t->now; right[k] += t->pcm[2 * t->at + 1] / 32768.f * r * t->now; t->at++; t->played++;
        }
        t->now = t->volume; if (over) finish(m, i, 1);
    }
    pthread_mutex_unlock(&m->lock);
    for (int k = 0; k < frames; k++) { if (left[k] > 1) left[k] = 1; if (left[k] < -1) left[k] = -1; if (right[k] > 1) right[k] = 1; if (right[k] < -1) right[k] = -1; }
}
int fl_mixer_done(fl_mixer *m) { pthread_mutex_lock(&m->lock); int r = 0; if (m->nd) { r = m->done[0]; memmove(m->done, m->done + 1, (size_t)(--m->nd) * sizeof(int)); } pthread_mutex_unlock(&m->lock); return r; }
