/* Streamed game files: large files that live on a remote server and are
 * fetched on demand with HTTP range requests.
 *
 * A streamed file is a sparse placeholder of the real size at its normal
 * path, plus a sidecar "<dir>/.<name>.alicehub-stream" describing where to
 * fetch it from:
 *
 *     url=<absolute URL of the file>
 *     size=<size in bytes>
 *
 * Fetched blocks are written into the placeholder and remembered in
 * "<dir>/.<name>.alicehub-blocks" (one byte per block), so every block is
 * downloaded at most once. The host application supplies the fetcher.
 */

#ifndef SYSTEM4_STREAM_H
#define SYSTEM4_STREAM_H

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

/* Reads exactly `length` bytes at `offset` of `url` into `buf`.
 * Returns 0 on success, non-zero on failure. Called from engine threads. */
typedef int (*sys4_stream_fetcher)(const char *url, uint64_t offset, uint64_t length, void *buf);

void sys4_stream_set_fetcher(sys4_stream_fetcher fetcher);

/* True when `path` is a streamed placeholder (it has a sidecar). */
bool sys4_stream_is_remote(const char *path);

/* Opens a streamed file for reading. Returns NULL when `path` is not
 * streamed (the caller then opens it normally), or on error with errno set. */
FILE *sys4_stream_open(const char *path, const char *mode, bool *is_stream);

/* Bytes of `path` already cached locally / its total size (0 if not streamed). */
uint64_t sys4_stream_cached_bytes(const char *path, uint64_t *total);

/* Asynchronous prefetch. sys4_stream_prefetch_begin() starts a new batch:
 * requests from older batches that haven't started yet are dropped. */
void sys4_stream_prefetch_begin(void);
void sys4_stream_prefetch(const char *path, uint64_t offset, uint64_t length);

/* Script-driven prefetch (stream_plan.c). The engine passes its loaded ain;
 * afa_load_file reports every entry it loads, and the planner prefetches the
 * assets the script references next. */
struct ain;
struct afa_archive;
void sys4_stream_plan_set_ain(struct ain *ain);
void sys4_stream_plan_entry_loaded(struct afa_archive *ar, uint32_t index);

#endif /* SYSTEM4_STREAM_H */
