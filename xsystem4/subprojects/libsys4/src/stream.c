/* Streamed game files (see system4/stream.h).
 *
 * Every streamed file has one shared `struct stream_file` with a per-block
 * state (missing / present / in flight). Readers fetch the blocks they need
 * themselves, or wait for a block another thread is already fetching.
 * Prefetch requests (sys4_stream_prefetch) go to a small pool of worker
 * threads; a new batch makes older, not yet started requests stale. Files
 * marked `background=1` are filled in completely while the workers are idle.
 */

#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>

#include "system4/stream.h"

#if defined(__APPLE__) || defined(__GLIBC__) || defined(__ANDROID__)
#define SYS4_STREAM_SUPPORTED 1
#include <unistd.h>
#include <time.h>
#endif

#define STREAM_SUFFIX ".alicehub-stream"
#define BLOCKS_SUFFIX ".alicehub-blocks"
/* Older placeholders have no block= line and use this block size. */
#define DEFAULT_BLOCK_SIZE (512u * 1024u)
/* Sequential readers (movies, whole-file reads) fetch this far ahead. */
#define READAHEAD_BYTES (4u * 1024u * 1024u)
#define FETCH_ATTEMPTS 3
/* Largest single request (keeps memory bounded for big reads). */
#define MAX_RUN_BYTES (4u * 1024u * 1024u)
#define NR_WORKERS 4
#define MAX_QUEUE 256
/* Background fill request size. */
#define BACKGROUND_RUN_BYTES (2u * 1024u * 1024u)

static sys4_stream_fetcher stream_fetcher;

void sys4_stream_set_fetcher(sys4_stream_fetcher fetcher)
{
	stream_fetcher = fetcher;
}

/* "<dir>/<name>" -> "<dir>/.<name><suffix>" */
static char *sidecar_path(const char *path, const char *suffix)
{
	const char *slash = strrchr(path, '/');
	size_t dir_len = slash ? (size_t)(slash - path + 1) : 0;
	const char *name = path + dir_len;
	size_t len = dir_len + 1 + strlen(name) + strlen(suffix) + 1;
	char *out = malloc(len);
	if (!out)
		return NULL;
	memcpy(out, path, dir_len);
	out[dir_len] = '.';
	strcpy(out + dir_len + 1, name);
	strcat(out, suffix);
	return out;
}

bool sys4_stream_is_remote(const char *path)
{
	if (!path)
		return false;
	char *side = sidecar_path(path, STREAM_SUFFIX);
	if (!side)
		return false;
	struct stat st;
	bool remote = stat(side, &st) == 0 && S_ISREG(st.st_mode);
	free(side);
	return remote;
}

#ifndef SYS4_STREAM_SUPPORTED

FILE *sys4_stream_open(const char *path, const char *mode, bool *is_stream)
{
	(void)path; (void)mode;
	if (is_stream)
		*is_stream = false;
	return NULL;
}

uint64_t sys4_stream_cached_bytes(const char *path, uint64_t *total)
{
	(void)path;
	if (total)
		*total = 0;
	return 0;
}

void sys4_stream_prefetch_begin(void) {}
void sys4_stream_prefetch(const char *path, uint64_t offset, uint64_t length) { (void)path; (void)offset; (void)length; }

#else

enum { BLOCK_MISSING = 0, BLOCK_PRESENT = 1, BLOCK_IN_FLIGHT = 2 };

/* One per streamed file, shared by every FILE* opened on it. */
struct stream_file {
	struct stream_file *next;
	int refs;
	pthread_mutex_t lock;
	pthread_cond_t changed;
	char *path;
	char *url;
	uint64_t size;
	uint32_t block_size;
	uint32_t nr_blocks;
	uint32_t nr_present;
	uint32_t background_next; /* first block the background fill hasn't looked at */
	bool background;
	uint8_t *blocks;
	int fd;         /* placeholder, read/write */
	int blocks_fd;  /* block map, read/write (one byte per block) */
};

struct stream_handle {
	struct stream_file *file;
	uint64_t pos;
	uint64_t last_end; /* end of the previous read, to spot sequential reads */
};

static pthread_mutex_t registry_lock = PTHREAD_MUTEX_INITIALIZER;
static struct stream_file *registry;

static bool read_sidecar(const char *path, char **url, uint64_t *size, uint32_t *block_size, bool *background)
{
	char *side = sidecar_path(path, STREAM_SUFFIX);
	if (!side)
		return false;
	FILE *f = fopen(side, "rb");
	free(side);
	if (!f)
		return false;
	char line[8192];
	*url = NULL;
	*size = 0;
	*block_size = DEFAULT_BLOCK_SIZE;
	*background = false;
	while (fgets(line, sizeof(line), f)) {
		line[strcspn(line, "\r\n")] = '\0';
		if (!strncmp(line, "url=", 4)) {
			free(*url);
			*url = strdup(line + 4);
		} else if (!strncmp(line, "size=", 5)) {
			*size = strtoull(line + 5, NULL, 10);
		} else if (!strncmp(line, "block=", 6)) {
			unsigned long b = strtoul(line + 6, NULL, 10);
			if (b >= 16 * 1024 && b <= 16 * 1024 * 1024)
				*block_size = (uint32_t)b;
		} else if (!strncmp(line, "background=", 11)) {
			*background = line[11] == '1';
		}
	}
	fclose(f);
	if (!*url || !**url) {
		free(*url);
		*url = NULL;
		return false;
	}
	return true;
}

static void stream_file_free(struct stream_file *sf)
{
	if (sf->fd >= 0)
		close(sf->fd);
	if (sf->blocks_fd >= 0)
		close(sf->blocks_fd);
	pthread_mutex_destroy(&sf->lock);
	pthread_cond_destroy(&sf->changed);
	free(sf->blocks);
	free(sf->url);
	free(sf->path);
	free(sf);
}

static struct stream_file *stream_file_load(const char *path)
{
	char *url;
	uint64_t size;
	uint32_t block_size;
	bool background;
	if (!read_sidecar(path, &url, &size, &block_size, &background))
		return NULL;
	struct stream_file *sf = calloc(1, sizeof(*sf));
	if (!sf) {
		free(url);
		return NULL;
	}
	pthread_mutex_init(&sf->lock, NULL);
	pthread_cond_init(&sf->changed, NULL);
	sf->fd = -1;
	sf->blocks_fd = -1;
	sf->path = strdup(path);
	sf->url = url;
	sf->size = size;
	sf->block_size = block_size;
	sf->background = background;
	sf->nr_blocks = (uint32_t)((size + block_size - 1) / block_size);
	sf->blocks = calloc(sf->nr_blocks ? sf->nr_blocks : 1, 1);
	sf->fd = open(path, O_RDWR);
	char *blocks_path = sidecar_path(path, BLOCKS_SUFFIX);
	if (blocks_path) {
		sf->blocks_fd = open(blocks_path, O_RDWR | O_CREAT, 0644);
		free(blocks_path);
	}
	if (!sf->path || !sf->blocks || sf->fd < 0 || sf->blocks_fd < 0) {
		int err = errno;
		stream_file_free(sf);
		errno = err ? err : EIO;
		return NULL;
	}
	/* The placeholder must have the real size (sparse); fix it if not. */
	struct stat st;
	if (fstat(sf->fd, &st) == 0 && (uint64_t)st.st_size != size)
		(void)ftruncate(sf->fd, (off_t)size);
	ssize_t got = pread(sf->blocks_fd, sf->blocks, sf->nr_blocks, 0);
	if (got < 0)
		got = 0;
	for (uint32_t i = 0; i < sf->nr_blocks; i++) {
		if (i >= (uint32_t)got || sf->blocks[i] != BLOCK_PRESENT)
			sf->blocks[i] = BLOCK_MISSING;
		else
			sf->nr_present++;
	}
	return sf;
}

/* Returns the shared object for `path` with a reference, loading it if needed. */
static struct stream_file *stream_file_get(const char *path)
{
	pthread_mutex_lock(&registry_lock);
	for (struct stream_file *sf = registry; sf; sf = sf->next) {
		if (!strcmp(sf->path, path)) {
			sf->refs++;
			pthread_mutex_unlock(&registry_lock);
			return sf;
		}
	}
	struct stream_file *sf = stream_file_load(path);
	if (sf) {
		/* background files stay loaded so the fill can continue */
		sf->refs = sf->background ? 2 : 1;
		sf->next = registry;
		registry = sf;
	}
	pthread_mutex_unlock(&registry_lock);
	return sf;
}

static void stream_file_put(struct stream_file *sf)
{
	pthread_mutex_lock(&registry_lock);
	if (--sf->refs > 0) {
		pthread_mutex_unlock(&registry_lock);
		return;
	}
	for (struct stream_file **p = &registry; *p; p = &(*p)->next) {
		if (*p == sf) {
			*p = sf->next;
			break;
		}
	}
	pthread_mutex_unlock(&registry_lock);
	stream_file_free(sf);
}

static bool write_all(int fd, const uint8_t *buf, size_t len, off_t off)
{
	while (len > 0) {
		ssize_t n = pwrite(fd, buf, len, off);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			return false;
		}
		buf += n;
		len -= (size_t)n;
		off += n;
	}
	return true;
}

/* Fetches blocks [first, last], which the caller marked in flight.
 * Called WITHOUT the lock; takes it to publish the result. */
static bool fetch_run(struct stream_file *sf, uint32_t first, uint32_t last)
{
	uint64_t off = (uint64_t)first * sf->block_size;
	uint64_t end = (uint64_t)(last + 1) * sf->block_size;
	if (end > sf->size)
		end = sf->size;
	size_t len = end > off ? (size_t)(end - off) : 0;
	uint8_t *buf = len ? malloc(len) : NULL;
	bool ok = len == 0 || buf != NULL;
	if (ok && len) {
		int rc = -1;
		for (int attempt = 0; attempt < FETCH_ATTEMPTS && rc != 0; attempt++)
			rc = stream_fetcher ? stream_fetcher(sf->url, off, len, buf) : -1;
		ok = rc == 0 && write_all(sf->fd, buf, len, (off_t)off);
	}
	free(buf);

	pthread_mutex_lock(&sf->lock);
	for (uint32_t i = first; i <= last; i++) {
		sf->blocks[i] = ok ? BLOCK_PRESENT : BLOCK_MISSING;
	}
	if (ok) {
		sf->nr_present += last - first + 1;
		(void)write_all(sf->blocks_fd, sf->blocks + first, last - first + 1, first);
	}
	pthread_cond_broadcast(&sf->changed);
	pthread_mutex_unlock(&sf->lock);
	if (!ok)
		errno = EIO;
	return ok;
}

static uint32_t max_run_blocks(struct stream_file *sf)
{
	uint32_t n = MAX_RUN_BYTES / sf->block_size;
	return n ? n : 1;
}

/* Claims the run of missing blocks starting at `i` (at most up to `limit`).
 * Lock held. Returns the last claimed block. */
static uint32_t claim_run(struct stream_file *sf, uint32_t i, uint32_t limit)
{
	uint32_t j = i;
	uint32_t max = max_run_blocks(sf);
	while (j + 1 <= limit && sf->blocks[j + 1] == BLOCK_MISSING && j + 1 - i < max)
		j++;
	for (uint32_t k = i; k <= j; k++)
		sf->blocks[k] = BLOCK_IN_FLIGHT;
	return j;
}

/* Makes sure [pos, pos+len) is local, waiting for blocks other threads are
 * fetching. `ahead` extends missing runs past the end (read-ahead). */
static bool ensure_range(struct stream_file *sf, uint64_t pos, uint64_t len, uint64_t ahead)
{
	if (len == 0 || pos >= sf->size)
		return true;
	uint64_t end = pos + len;
	if (end > sf->size)
		end = sf->size;
	uint32_t first = (uint32_t)(pos / sf->block_size);
	uint32_t last = (uint32_t)((end - 1) / sf->block_size);
	uint32_t ahead_last = last;
	if (ahead) {
		uint64_t a_end = end + ahead;
		if (a_end > sf->size)
			a_end = sf->size;
		ahead_last = (uint32_t)((a_end - 1) / sf->block_size);
	}

	pthread_mutex_lock(&sf->lock);
	uint32_t i = first;
	while (i <= last) {
		uint8_t state = sf->blocks[i];
		if (state == BLOCK_PRESENT) {
			i++;
			continue;
		}
		if (state == BLOCK_IN_FLIGHT) {
			pthread_cond_wait(&sf->changed, &sf->lock);
			continue; /* re-check block i (it may have failed) */
		}
		uint32_t j = claim_run(sf, i, ahead_last);
		pthread_mutex_unlock(&sf->lock);
		if (!fetch_run(sf, i, j))
			return false;
		pthread_mutex_lock(&sf->lock);
		i = j + 1;
	}
	pthread_mutex_unlock(&sf->lock);
	return true;
}

/* ---- prefetch workers ---- */

struct prefetch_item {
	struct stream_file *file;
	uint64_t offset;
	uint64_t length;
	uint32_t generation;
};

static pthread_mutex_t queue_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t queue_cond = PTHREAD_COND_INITIALIZER;
static struct prefetch_item queue[MAX_QUEUE];
static unsigned queue_head, queue_len;
static uint32_t queue_generation;
static bool workers_started;
static bool background_busy;

/* Fetches whatever is missing in [offset, offset+length) without waiting for
 * blocks that are already in flight. */
static void prefetch_range(struct stream_file *sf, uint64_t offset, uint64_t length)
{
	if (!length || offset >= sf->size)
		return;
	uint64_t end = offset + length;
	if (end > sf->size)
		end = sf->size;
	uint32_t first = (uint32_t)(offset / sf->block_size);
	uint32_t last = (uint32_t)((end - 1) / sf->block_size);
	pthread_mutex_lock(&sf->lock);
	for (uint32_t i = first; i <= last;) {
		if (sf->blocks[i] != BLOCK_MISSING) {
			i++;
			continue;
		}
		uint32_t j = claim_run(sf, i, last);
		pthread_mutex_unlock(&sf->lock);
		fetch_run(sf, i, j);
		pthread_mutex_lock(&sf->lock);
		i = j + 1;
	}
	pthread_mutex_unlock(&sf->lock);
}

/* One step of background fill; returns false when nothing is left to do. */
static bool background_step(void)
{
	struct stream_file *target = NULL;
	pthread_mutex_lock(&registry_lock);
	for (struct stream_file *sf = registry; sf; sf = sf->next) {
		if (sf->background && sf->nr_present < sf->nr_blocks) {
			target = sf;
			sf->refs++;
			break;
		}
	}
	pthread_mutex_unlock(&registry_lock);
	if (!target)
		return false;

	pthread_mutex_lock(&target->lock);
	uint32_t i = target->background_next;
	while (i < target->nr_blocks && target->blocks[i] != BLOCK_MISSING)
		i++;
	if (i >= target->nr_blocks) {
		/* wrap around once for blocks that failed or were in flight */
		i = 0;
		while (i < target->nr_blocks && target->blocks[i] != BLOCK_MISSING)
			i++;
	}
	bool found = i < target->nr_blocks;
	uint32_t j = i;
	if (found) {
		uint32_t limit = i + BACKGROUND_RUN_BYTES / target->block_size;
		if (limit >= target->nr_blocks)
			limit = target->nr_blocks - 1;
		j = claim_run(target, i, limit);
		target->background_next = j + 1;
	} else {
		/* everything is present or in flight */
		target->background_next = target->nr_blocks;
	}
	pthread_mutex_unlock(&target->lock);
	bool ok = found ? fetch_run(target, i, j) : true;
	stream_file_put(target);
	if (!ok) {
		/* server unreachable: back off a little */
		struct timespec ts = { 2, 0 };
		nanosleep(&ts, NULL);
	}
	return found;
}

static void *prefetch_worker(void *arg)
{
	(void)arg;
	for (;;) {
		pthread_mutex_lock(&queue_lock);
		while (queue_len == 0) {
			if (!background_busy) {
				background_busy = true;
				pthread_mutex_unlock(&queue_lock);
				bool more = background_step();
				pthread_mutex_lock(&queue_lock);
				background_busy = false;
				if (more)
					continue;
			}
			pthread_cond_wait(&queue_cond, &queue_lock);
		}
		struct prefetch_item item = queue[queue_head];
		queue_head = (queue_head + 1) % MAX_QUEUE;
		queue_len--;
		bool stale = item.generation != queue_generation;
		pthread_mutex_unlock(&queue_lock);
		if (!stale)
			prefetch_range(item.file, item.offset, item.length);
		stream_file_put(item.file);
	}
	return NULL;
}

static void start_workers_locked(void)
{
	if (workers_started)
		return;
	workers_started = true;
	for (int i = 0; i < NR_WORKERS; i++) {
		pthread_t thread;
		pthread_attr_t attr;
		pthread_attr_init(&attr);
		pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
		if (pthread_create(&thread, &attr, prefetch_worker, NULL) != 0)
			workers_started = i > 0;
		pthread_attr_destroy(&attr);
	}
}

void sys4_stream_prefetch_begin(void)
{
	pthread_mutex_lock(&queue_lock);
	queue_generation++;
	pthread_mutex_unlock(&queue_lock);
}

void sys4_stream_prefetch(const char *path, uint64_t offset, uint64_t length)
{
	if (!path || !length || !stream_fetcher || !sys4_stream_is_remote(path))
		return;
	struct stream_file *sf = stream_file_get(path);
	if (!sf)
		return;
	/* skip quickly when everything is already here */
	pthread_mutex_lock(&sf->lock);
	bool needed = false;
	if (offset < sf->size) {
		uint64_t end = offset + length > sf->size ? sf->size : offset + length;
		for (uint32_t i = (uint32_t)(offset / sf->block_size); i <= (uint32_t)((end - 1) / sf->block_size); i++) {
			if (sf->blocks[i] == BLOCK_MISSING) {
				needed = true;
				break;
			}
		}
	}
	pthread_mutex_unlock(&sf->lock);
	if (!needed) {
		stream_file_put(sf);
		return;
	}
	pthread_mutex_lock(&queue_lock);
	start_workers_locked();
	if (queue_len == MAX_QUEUE) {
		/* drop the oldest request */
		stream_file_put(queue[queue_head].file);
		queue_head = (queue_head + 1) % MAX_QUEUE;
		queue_len--;
	}
	queue[(queue_head + queue_len) % MAX_QUEUE] = (struct prefetch_item) {
		.file = sf, .offset = offset, .length = length, .generation = queue_generation,
	};
	queue_len++;
	pthread_cond_signal(&queue_cond);
	pthread_mutex_unlock(&queue_lock);
}

/* ---- FILE* interface ---- */

static ssize_t stream_read_at(struct stream_handle *h, char *buf, size_t n)
{
	struct stream_file *sf = h->file;
	if (h->pos >= sf->size || n == 0)
		return 0;
	if (n > sf->size - h->pos)
		n = (size_t)(sf->size - h->pos);
	bool sequential = h->pos == h->last_end && h->pos != 0;
	if (!ensure_range(sf, h->pos, n, sequential ? READAHEAD_BYTES : 0))
		return -1;
	size_t done = 0;
	while (done < n) {
		ssize_t got = pread(sf->fd, buf + done, n - done, (off_t)(h->pos + done));
		if (got < 0) {
			if (errno == EINTR)
				continue;
			return -1;
		}
		if (got == 0)
			break;
		done += (size_t)got;
	}
	h->pos += done;
	h->last_end = h->pos;
	return (ssize_t)done;
}

static int64_t stream_seek_to(struct stream_handle *h, int64_t off, int whence)
{
	int64_t base = whence == SEEK_SET ? 0 : whence == SEEK_CUR ? (int64_t)h->pos : (int64_t)h->file->size;
	int64_t target = base + off;
	if (target < 0) {
		errno = EINVAL;
		return -1;
	}
	h->pos = (uint64_t)target;
	return target;
}

static int stream_close_handle(struct stream_handle *h)
{
	stream_file_put(h->file);
	free(h);
	return 0;
}

#ifdef __APPLE__
static int cookie_read(void *cookie, char *buf, int n)
{
	ssize_t got = stream_read_at(cookie, buf, n < 0 ? 0 : (size_t)n);
	return (int)got;
}

static fpos_t cookie_seek(void *cookie, fpos_t off, int whence)
{
	return (fpos_t)stream_seek_to(cookie, (int64_t)off, whence);
}

static int cookie_close(void *cookie)
{
	return stream_close_handle(cookie);
}
#else
static ssize_t cookie_read(void *cookie, char *buf, size_t n)
{
	return stream_read_at(cookie, buf, n);
}

static int cookie_seek(void *cookie, off64_t *off, int whence)
{
	int64_t r = stream_seek_to(cookie, (int64_t)*off, whence);
	if (r < 0)
		return -1;
	*off = (off64_t)r;
	return 0;
}

static int cookie_close(void *cookie)
{
	return stream_close_handle(cookie);
}
#endif

FILE *sys4_stream_open(const char *path, const char *mode, bool *is_stream)
{
	if (is_stream)
		*is_stream = false;
	if (!path || !mode || mode[0] != 'r' || strchr(mode, '+') || !sys4_stream_is_remote(path))
		return NULL;
	if (is_stream)
		*is_stream = true;
	struct stream_file *sf = stream_file_get(path);
	if (!sf)
		return NULL;
	if (sf->background) {
		/* wake the workers so the background fill starts */
		pthread_mutex_lock(&queue_lock);
		start_workers_locked();
		pthread_cond_broadcast(&queue_cond);
		pthread_mutex_unlock(&queue_lock);
	}
	struct stream_handle *h = calloc(1, sizeof(*h));
	if (!h) {
		stream_file_put(sf);
		errno = ENOMEM;
		return NULL;
	}
	h->file = sf;
#ifdef __APPLE__
	FILE *f = funopen(h, cookie_read, NULL, cookie_seek, cookie_close);
#else
	cookie_io_functions_t io = { .read = cookie_read, .write = NULL, .seek = cookie_seek, .close = cookie_close };
	FILE *f = fopencookie(h, "r", io);
#endif
	if (!f) {
		stream_close_handle(h);
		return NULL;
	}
	/* Moderate stdio buffer: fewer lock round trips for small freads,
	 * without reading far past small archive entries. */
	setvbuf(f, NULL, _IOFBF, 64 * 1024);
	return f;
}

uint64_t sys4_stream_cached_bytes(const char *path, uint64_t *total)
{
	char *url;
	uint64_t size;
	uint32_t block_size;
	bool background;
	if (total)
		*total = 0;
	if (!read_sidecar(path, &url, &size, &block_size, &background))
		return 0;
	free(url);
	if (total)
		*total = size;
	char *blocks_path = sidecar_path(path, BLOCKS_SUFFIX);
	FILE *f = blocks_path ? fopen(blocks_path, "rb") : NULL;
	free(blocks_path);
	if (!f)
		return 0;
	uint64_t cached = 0;
	uint32_t index = 0;
	int c;
	while ((c = fgetc(f)) != EOF) {
		if (c == BLOCK_PRESENT) {
			uint64_t start = (uint64_t)index * block_size;
			uint64_t end = start + block_size;
			if (end > size)
				end = size;
			if (end > start)
				cached += end - start;
		}
		index++;
	}
	fclose(f);
	return cached;
}

#endif /* SYS4_STREAM_SUPPORTED */
