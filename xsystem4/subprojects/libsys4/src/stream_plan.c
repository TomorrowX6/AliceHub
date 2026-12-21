/* Script-driven prefetch for streamed archives.
 *
 * Scenario code pushes asset names as string constants right before using
 * them (voice numbers before VOICE, "character/pose/face" before the
 * standing-picture call, background and BGM names...). Walking the bytecode
 * once gives, for every streamed archive, the list of entries referenced in
 * code order. While the game runs, each loaded entry moves a cursor to where
 * it is referenced (entries referenced only once, like voices, pin it down
 * exactly), and the entries referenced in the code right after the cursor are
 * prefetched. Entries the script builds names for at runtime (effect frames,
 * numbered sprites) are covered by prefetching the rest of their folder.
 */

#if defined(__APPLE__) || defined(__GLIBC__) || defined(__ANDROID__)
#define _GNU_SOURCE /* memmem */
#endif

#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "system4.h"
#include "system4/afa.h"
#include "system4/ain.h"
#include "system4/hashtable.h"
#include "system4/instructions.h"
#include "system4/stream.h"
#include "system4/string.h"

#if !(defined(__APPLE__) || defined(__GLIBC__) || defined(__ANDROID__))

void sys4_stream_plan_set_ain(struct ain *ain) { (void)ain; }
void sys4_stream_plan_entry_loaded(struct afa_archive *ar, uint32_t index) { (void)ar; (void)index; }

#else

#include <pthread.h>

/* How far ahead to prefetch, per archive. */
#define AHEAD_ENTRIES 24
#define AHEAD_BYTES (8u * 1024u * 1024u)
/* Code distance (bytes of bytecode) the lookahead may cover. */
#define AHEAD_CODE 64000u
/* A repeated entry only moves the cursor if referenced this close ahead. */
#define SYNC_WINDOW 20000u
#define SIBLING_ENTRIES 12
#define SIBLING_BYTES (3u * 1024u * 1024u)
#define MAX_PLANS 16

struct push {
	uint32_t ip;
	int32_t str;
};

struct plan {
	struct afa_archive *ar;
	char *filename;
	bool remote;
	bool ready;
	bool building;
	bool failed;
	uint32_t nr_refs;
	uint32_t *ref_ip;      /* code order */
	uint32_t *ref_entry;
	uint32_t *occ_start;   /* per entry: range in occ_ip, nr_files + 1 */
	uint32_t *occ_ip;
};

static pthread_mutex_t plan_lock = PTHREAD_MUTEX_INITIALIZER;
static struct ain *plan_ain;
static struct push *pushes;
static uint32_t nr_pushes;
static bool pushes_built;
static struct plan plans[MAX_PLANS];
static int nr_plans;
static uint32_t cursor_ip;
static bool cursor_valid;

void sys4_stream_plan_set_ain(struct ain *ain)
{
	pthread_mutex_lock(&plan_lock);
	plan_ain = ain;
	pthread_mutex_unlock(&plan_lock);
}

/* Lock NOT held: reads only the immutable ain. */
static void build_pushes(struct ain *ain, struct push **out, uint32_t *nr_out)
{
	uint32_t cap = 4096, n = 0;
	struct push *list = malloc(cap * sizeof(*list));
	size_t ip = 0;
	while (list && ip + 2 <= ain->code_size) {
		uint16_t op = (uint16_t)(ain->code[ip] | (ain->code[ip + 1] << 8));
		if (op >= NR_OPCODES)
			break;
		size_t width = (size_t)instruction_width(op);
		if (ip + width > ain->code_size)
			break;
		if (op == S_PUSH) {
			int32_t s = (int32_t)((uint32_t)ain->code[ip + 2] | ((uint32_t)ain->code[ip + 3] << 8)
				| ((uint32_t)ain->code[ip + 4] << 16) | ((uint32_t)ain->code[ip + 5] << 24));
			if (s >= 0 && s < ain->nr_strings && ain->strings[s] && ain->strings[s]->size > 0) {
				if (n == cap) {
					cap *= 2;
					struct push *grown = realloc(list, cap * sizeof(*list));
					if (!grown)
						break;
					list = grown;
				}
				list[n++] = (struct push) { .ip = (uint32_t)ip, .str = s };
			}
		}
		ip += width;
	}
	*out = list;
	*nr_out = list ? n : 0;
}

static bool sjis_lead(unsigned char c)
{
	return (c >= 0x81 && c <= 0x9f) || (c >= 0xe0 && c <= 0xfc);
}

/* Finds the first (or last) path separator in `name`: '/', '\\', or a
 * full-width slash in UTF-8 or Shift-JIS. Returns the offset just past it,
 * or 0. */
static size_t find_sep(const char *name, size_t len, bool last)
{
	size_t found = 0;
	bool utf8 = memmem(name, len, "\xef\xbc\x8f", 3) != NULL;
	for (size_t i = 0; i < len;) {
		unsigned char c = (unsigned char)name[i];
		size_t w = 1, sep = 0;
		if (c == '/' || c == '\\') {
			sep = 1;
		} else if (utf8) {
			if (i + 3 <= len && !memcmp(name + i, "\xef\xbc\x8f", 3))
				sep = w = 3;
		} else if (sjis_lead(c) && i + 1 < len) {
			w = 2;
			if (c == 0x81 && (unsigned char)name[i + 1] == 0x5e)
				sep = 2;
		}
		if (sep) {
			found = i + sep;
			if (!last)
				return found;
		}
		i += w;
	}
	return found;
}

static size_t folder_len(const char *name, size_t len)
{
	return find_sep(name, len, true);
}

static size_t stem_len(const char *name, size_t len)
{
	for (size_t i = len; i > 0; i--) {
		if (name[i - 1] == '.')
			return i - 1;
		if (name[i - 1] == '/' || name[i - 1] == '\\')
			break;
	}
	return len;
}

static void put_key(struct hash_table *ht, const char *s, size_t len, uint32_t index)
{
	if (len == 0 || len > 1024)
		return;
	char key[1025];
	memcpy(key, s, len);
	key[len] = '\0';
	struct ht_slot *slot = ht_put(ht, key, NULL);
	if (slot && !slot->value)
		slot->value = (void *)(uintptr_t)(index + 1);
}

struct build_job {
	int plan;
	struct afa_archive *ar;
};

static void *build_plan(void *arg)
{
	struct build_job *job = arg;
	struct afa_archive *ar = job->ar;
	int index = job->plan;
	free(job);

	pthread_mutex_lock(&plan_lock);
	struct ain *ain = plan_ain;
	bool need_pushes = !pushes_built;
	pthread_mutex_unlock(&plan_lock);
	if (!ain)
		goto fail;
	if (need_pushes) {
		struct push *list;
		uint32_t n;
		build_pushes(ain, &list, &n);
		pthread_mutex_lock(&plan_lock);
		if (!pushes_built) {
			pushes = list;
			nr_pushes = n;
			pushes_built = true;
		} else {
			free(list);
		}
		pthread_mutex_unlock(&plan_lock);
	}

	/* name keys: full stem, and the stem without its first folder
	 * ("立ち絵／メディコ／基本／哀" is referenced as "メディコ／基本／哀") */
	struct hash_table *ht = ht_create(ar->nr_files * 2 + 64);
	for (uint32_t i = 0; i < ar->nr_files; i++) {
		struct string *name = ar->files[i].name;
		if (!name)
			continue;
		size_t len = stem_len(name->text, (size_t)name->size);
		put_key(ht, name->text, len, i);
		put_key(ht, name->text, (size_t)name->size, i);
		size_t first = find_sep(name->text, len, false);
		if (first && first < len)
			put_key(ht, name->text + first, len - first, i);
	}

	uint32_t cap = 1024, n = 0;
	uint32_t *ips = malloc(cap * sizeof(uint32_t));
	uint32_t *ents = malloc(cap * sizeof(uint32_t));
	for (uint32_t p = 0; ips && ents && p < nr_pushes; p++) {
		struct string *s = ain->strings[pushes[p].str];
		uintptr_t hit = (uintptr_t)ht_get(ht, s->text, NULL);
		if (!hit)
			continue;
		if (n == cap) {
			cap *= 2;
			uint32_t *a = realloc(ips, cap * sizeof(uint32_t));
			if (a) ips = a;
			uint32_t *b = realloc(ents, cap * sizeof(uint32_t));
			if (b) ents = b;
			if (!a || !b)
				break;
		}
		ips[n] = pushes[p].ip;
		ents[n] = (uint32_t)(hit - 1);
		n++;
	}
	ht_free(ht);

	uint32_t *occ_start = calloc((size_t)ar->nr_files + 1, sizeof(uint32_t));
	uint32_t *occ_ip = malloc((n ? n : 1) * sizeof(uint32_t));
	if (!ips || !ents || !occ_start || !occ_ip) {
		free(ips); free(ents); free(occ_start); free(occ_ip);
		goto fail;
	}
	for (uint32_t r = 0; r < n; r++)
		occ_start[ents[r] + 1]++;
	for (uint32_t e = 0; e < ar->nr_files; e++)
		occ_start[e + 1] += occ_start[e];
	uint32_t *fill = calloc((size_t)ar->nr_files + 1, sizeof(uint32_t));
	if (!fill) {
		free(ips); free(ents); free(occ_start); free(occ_ip);
		goto fail;
	}
	for (uint32_t r = 0; r < n; r++) {
		uint32_t e = ents[r];
		occ_ip[occ_start[e] + fill[e]++] = ips[r];
	}
	free(fill);

	pthread_mutex_lock(&plan_lock);
	struct plan *pl = &plans[index];
	if (pl->ar == ar) {
		pl->nr_refs = n;
		pl->ref_ip = ips;
		pl->ref_entry = ents;
		pl->occ_start = occ_start;
		pl->occ_ip = occ_ip;
		pl->ready = true;
		pl->building = false;
		NOTICE("stream prefetch: %u script references into %s", n, pl->filename);
	} else {
		free(ips); free(ents); free(occ_start); free(occ_ip);
	}
	pthread_mutex_unlock(&plan_lock);
	return NULL;
fail:
	pthread_mutex_lock(&plan_lock);
	if (plans[index].ar == ar) {
		plans[index].building = false;
		plans[index].failed = true;
	}
	pthread_mutex_unlock(&plan_lock);
	return NULL;
}

/* Lock held. */
static void start_build(struct plan *pl, int index)
{
	if (!pl->remote || pl->ready || pl->building || pl->failed || !plan_ain)
		return;
	struct build_job *job = malloc(sizeof(*job));
	if (!job)
		return;
	job->plan = index;
	job->ar = pl->ar;
	pthread_t thread;
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
	pl->building = pthread_create(&thread, &attr, build_plan, job) == 0;
	pthread_attr_destroy(&attr);
	if (!pl->building)
		free(job);
}

/* Lock held. */
static struct plan *plan_for(struct afa_archive *ar)
{
	struct plan *pl = NULL;
	int index = 0;
	for (int i = 0; i < nr_plans; i++) {
		if (plans[i].ar == ar && plans[i].filename && ar->filename && !strcmp(plans[i].filename, ar->filename)) {
			pl = &plans[i];
			index = i;
			break;
		}
	}
	if (!pl) {
		if (nr_plans == MAX_PLANS || !ar->filename)
			return NULL;
		index = nr_plans++;
		pl = &plans[index];
		memset(pl, 0, sizeof(*pl));
		pl->ar = ar;
		pl->filename = strdup(ar->filename);
		pl->remote = sys4_stream_is_remote(ar->filename);
	}
	start_build(pl, index);
	return pl;
}

static void prefetch_entry(struct afa_archive *ar, uint32_t e)
{
	struct afa_entry *entry = &ar->files[e];
	if (entry->size)
		sys4_stream_prefetch(ar->filename, (uint64_t)ar->data_start + entry->off, entry->size);
}

/* Rest of the folder `e` is in (contiguous in the archive). */
static void prefetch_siblings(struct afa_archive *ar, uint32_t e)
{
	struct string *name = ar->files[e].name;
	if (!name)
		return;
	size_t folder = folder_len(name->text, (size_t)name->size);
	if (!folder)
		return;
	uint64_t start = (uint64_t)ar->data_start + ar->files[e].off + ar->files[e].size;
	uint64_t end = start;
	for (uint32_t i = e + 1; i < ar->nr_files && i <= e + SIBLING_ENTRIES; i++) {
		struct string *other = ar->files[i].name;
		if (!other || (size_t)other->size < folder || memcmp(other->text, name->text, folder))
			break;
		uint64_t entry_end = (uint64_t)ar->data_start + ar->files[i].off + ar->files[i].size;
		if (entry_end < end || entry_end - start > SIBLING_BYTES)
			break;
		end = entry_end;
	}
	if (end > start)
		sys4_stream_prefetch(ar->filename, start, end - start);
}

/* Lock held. Lower bound of `ip` in a sorted array. */
static uint32_t lower_bound(const uint32_t *a, uint32_t n, uint32_t ip)
{
	uint32_t lo = 0, hi = n;
	while (lo < hi) {
		uint32_t mid = lo + (hi - lo) / 2;
		if (a[mid] < ip)
			lo = mid + 1;
		else
			hi = mid;
	}
	return lo;
}

void sys4_stream_plan_entry_loaded(struct afa_archive *ar, uint32_t index)
{
	if (!ar || index >= ar->nr_files)
		return;
	pthread_mutex_lock(&plan_lock);
	struct plan *pl = plan_for(ar);
	if (!pl || !pl->remote) {
		pthread_mutex_unlock(&plan_lock);
		return;
	}

	bool moved = false;
	if (pl->ready) {
		uint32_t from = pl->occ_start[index], to = pl->occ_start[index + 1];
		if (to - from == 1) {
			/* referenced exactly once (voices): exact position */
			moved = !cursor_valid || cursor_ip != pl->occ_ip[from];
			cursor_ip = pl->occ_ip[from];
			cursor_valid = true;
		} else if (to > from && cursor_valid) {
			uint32_t k = from + lower_bound(pl->occ_ip + from, to - from, cursor_ip);
			if (k < to && pl->occ_ip[k] - cursor_ip <= SYNC_WINDOW) {
				moved = pl->occ_ip[k] != cursor_ip;
				cursor_ip = pl->occ_ip[k];
			}
		} else if (to > from && !cursor_valid && to - from <= 4) {
			cursor_ip = pl->occ_ip[from];
			cursor_valid = true;
			moved = true;
		}
	}

	struct {
		struct afa_archive *ar;
		uint32_t entries[AHEAD_ENTRIES];
		int n;
	} batch[MAX_PLANS];
	int nr_batch = 0;
	if (moved) {
		for (int i = 0; i < nr_plans; i++) {
			struct plan *p = &plans[i];
			if (!p->ready || !p->remote || !p->nr_refs)
				continue;
			batch[nr_batch].ar = p->ar;
			batch[nr_batch].n = 0;
			uint64_t bytes = 0;
			for (uint32_t r = lower_bound(p->ref_ip, p->nr_refs, cursor_ip + 1);
			     r < p->nr_refs && batch[nr_batch].n < AHEAD_ENTRIES; r++) {
				if (p->ref_ip[r] - cursor_ip > AHEAD_CODE)
					break;
				uint32_t e = p->ref_entry[r];
				bool dup = false;
				for (int d = 0; d < batch[nr_batch].n; d++)
					dup = dup || batch[nr_batch].entries[d] == e;
				if (dup)
					continue;
				bytes += p->ar->files[e].size;
				if (bytes > AHEAD_BYTES)
					break;
				batch[nr_batch].entries[batch[nr_batch].n++] = e;
			}
			if (batch[nr_batch].n)
				nr_batch++;
		}
	}
	pthread_mutex_unlock(&plan_lock);

	if (moved)
		sys4_stream_prefetch_begin();
	/* nearest first: the queue is FIFO and these are in code order */
	for (int b = 0; b < nr_batch; b++) {
		for (int k = 0; k < batch[b].n; k++)
			prefetch_entry(batch[b].ar, batch[b].entries[k]);
	}
	prefetch_siblings(ar, index);
}

#endif
