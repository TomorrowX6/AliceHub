#include <jni.h>
#include <limits.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "sync_transport.h"

typedef struct {
    AliceSyncSession *sess;
    atomic_bool cancelled;
} JniSyncHandle;

static bool clear_pending_jni_exception(JNIEnv *env)
{
    if ((*env)->ExceptionCheck(env)) {
        (*env)->ExceptionClear(env);
        return true;
    }
    return false;
}

static bool jni_cancel_cb(void *ctx)
{
    JniSyncHandle *h = (JniSyncHandle *)ctx;
    return h ? atomic_load(&h->cancelled) : false;
}

/* JNI's *UTF functions speak Modified UTF-8. Servers, passwords and file names use
   standard UTF-8 (which encodes characters beyond the BMP differently), and text sent
   by a server may not be valid UTF-8 at all, so convert through UTF-16 instead. */
static bool copy_jstring(JNIEnv *env, jstring jstr, char *dst, size_t dst_cap)
{
    if (!dst || dst_cap == 0)
        return false;
    dst[0] = '\0';
    if (!jstr)
        return true;
    if ((*env)->ExceptionCheck(env)) {
        clear_pending_jni_exception(env);
        return false;
    }
    const jchar *src = (*env)->GetStringChars(env, jstr, NULL);
    if (!src) {
        clear_pending_jni_exception(env);
        return false;
    }
    jsize len = (*env)->GetStringLength(env, jstr);
    size_t pos = 0;
    for (jsize i = 0; i < len && src[i]; ++i) {
        uint32_t cp = src[i];
        if (cp >= 0xD800 && cp <= 0xDBFF && i + 1 < len && src[i + 1] >= 0xDC00 && src[i + 1] <= 0xDFFF)
            cp = 0x10000 + ((cp - 0xD800) << 10) + (src[++i] - 0xDC00u);
        else if (cp >= 0xD800 && cp <= 0xDFFF)
            cp = 0xFFFD;
        unsigned char enc[4];
        size_t n;
        if (cp < 0x80) {
            enc[0] = (unsigned char)cp;
            n = 1;
        } else if (cp < 0x800) {
            enc[0] = (unsigned char)(0xC0 | (cp >> 6));
            enc[1] = (unsigned char)(0x80 | (cp & 0x3F));
            n = 2;
        } else if (cp < 0x10000) {
            enc[0] = (unsigned char)(0xE0 | (cp >> 12));
            enc[1] = (unsigned char)(0x80 | ((cp >> 6) & 0x3F));
            enc[2] = (unsigned char)(0x80 | (cp & 0x3F));
            n = 3;
        } else {
            enc[0] = (unsigned char)(0xF0 | (cp >> 18));
            enc[1] = (unsigned char)(0x80 | ((cp >> 12) & 0x3F));
            enc[2] = (unsigned char)(0x80 | ((cp >> 6) & 0x3F));
            enc[3] = (unsigned char)(0x80 | (cp & 0x3F));
            n = 4;
        }
        if (n >= dst_cap - pos)
            break;
        memcpy(dst + pos, enc, n);
        pos += n;
    }
    dst[pos] = '\0';
    (*env)->ReleaseStringChars(env, jstr, src);
    return true;
}

/* Like NewStringUTF() for standard UTF-8; malformed bytes become U+FFFD. */
static jstring new_jstring(JNIEnv *env, const char *text)
{
    size_t len = strlen(text);
    jchar *out = malloc((len + 1) * sizeof(*out));
    if (!out)
        return NULL;
    const unsigned char *s = (const unsigned char *)text;
    jsize n = 0;
    for (size_t i = 0; i < len;) {
        static const uint32_t min_cp[] = {0, 0, 0x80, 0x800, 0x10000};
        unsigned char lead = s[i];
        size_t size = lead < 0x80 ? 1 : (lead >> 5) == 0x6 ? 2 : (lead >> 4) == 0xE ? 3 : (lead >> 3) == 0x1E ? 4 : 0;
        uint32_t cp = size == 1 ? lead : size ? lead & (0x7Fu >> size) : 0;
        size_t used = 1;
        while (used < size && (s[i + used] & 0xC0) == 0x80) /* The final NUL ends a cut-off sequence. */
            cp = cp << 6 | (s[i + used++] & 0x3F);
        if (!size || used < size || cp < min_cp[size] || cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) {
            cp = 0xFFFD;
            used = 1;
        }
        if (cp >= 0x10000) {
            out[n++] = (jchar)(0xD800 + ((cp - 0x10000) >> 10));
            out[n++] = (jchar)(0xDC00 + ((cp - 0x10000) & 0x3FF));
        } else {
            out[n++] = (jchar)cp;
        }
        i += used;
    }
    jstring result = (*env)->NewString(env, out, n);
    free(out);
    return result;
}

static bool set_out_string(JNIEnv *env, jobjectArray arr, jsize index, const char *text)
{
    if (!arr || !text)
        return true;
    if ((*env)->ExceptionCheck(env))
        return false;
    if ((*env)->GetArrayLength(env, arr) <= index)
        return false;
    jstring js = new_jstring(env, text);
    if (!js) {
        clear_pending_jni_exception(env);
        return false;
    }
    (*env)->SetObjectArrayElement(env, arr, index, js);
    bool threw = clear_pending_jni_exception(env);
    (*env)->DeleteLocalRef(env, js);
    return !threw;
}

static void set_err_code_msg(JNIEnv *env, jobjectArray err_out, AliceSyncResult code, const char *err_msg)
{
    clear_pending_jni_exception(env);
    char formatted[ALICE_SYNC_ERR_SIZE + 32];
    snprintf(formatted, sizeof(formatted), "%d:%s", (int)code,
             (err_msg && err_msg[0]) ? err_msg : "Sync operation failed");
    (void)set_out_string(env, err_out, 0, formatted);
}

static jstring format_err_jstring(JNIEnv *env, AliceSyncResult code, const char *err_msg)
{
    clear_pending_jni_exception(env);
    char formatted[ALICE_SYNC_ERR_SIZE + 32];
    snprintf(formatted, sizeof(formatted), "%d:%s", (int)code,
             (err_msg && err_msg[0]) ? err_msg : "Sync operation failed");
    return new_jstring(env, formatted);
}

static bool fill_endpoint(JNIEnv *env,
                          jint protocol,
                          jstring server_url,
                          jstring username,
                          jstring password,
                          jstring remote_path,
                          jstring smb_domain,
                          jstring ssh_key,
                          jboolean tls_insecure,
                          jint timeout_ms,
                          AliceSyncEndpoint *ep)
{
    memset(ep, 0, sizeof(*ep));
    ep->protocol = (AliceSyncProtocol)protocol;
    if (!copy_jstring(env, server_url, ep->server_url, sizeof(ep->server_url)) ||
        !copy_jstring(env, username, ep->username, sizeof(ep->username)) ||
        !copy_jstring(env, password, ep->password, sizeof(ep->password)) ||
        !copy_jstring(env, remote_path, ep->remote_path, sizeof(ep->remote_path)) ||
        !copy_jstring(env, smb_domain, ep->smb_domain, sizeof(ep->smb_domain)) ||
        !copy_jstring(env, ssh_key, ep->ssh_private_key, sizeof(ep->ssh_private_key))) {
        memset(ep, 0, sizeof(*ep));
        return false;
    }
    ep->tls_insecure = (tls_insecure == JNI_TRUE);
    ep->timeout_ms = timeout_ms > 0 ? (int)timeout_ms : ALICE_SYNC_DEFAULT_TIMEOUT_MS;
    return true;
}

JNIEXPORT jboolean JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeIsProtocolSupported(
    JNIEnv *env, jclass clazz, jint protocol)
{
    (void)env;
    (void)clazz;
    return alice_sync_protocol_is_supported((AliceSyncProtocol)protocol) ? JNI_TRUE : JNI_FALSE;
}

JNIEXPORT jstring JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeNormalizeUrl(
    JNIEnv *env, jclass clazz, jint protocol, jstring raw_url)
{
    (void)clazz;
    char raw[ALICE_SYNC_URL_SIZE];
    char norm[ALICE_SYNC_URL_SIZE];
    if (!copy_jstring(env, raw_url, raw, sizeof(raw)))
        return NULL;
    if (!alice_sync_normalize_url((AliceSyncProtocol)protocol, raw, norm, sizeof(norm)))
        return NULL;
    return new_jstring(env, norm);
}

JNIEXPORT void JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeSetKnownHostsFile(JNIEnv *env, jclass clazz, jstring path)
{
    (void)clazz;
    char file[4096];
    if (!copy_jstring(env, path, file, sizeof(file)))
        return;
    alice_sync_set_known_hosts_file(file);
}

JNIEXPORT jstring JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeTestConnection(
    JNIEnv *env, jclass clazz,
    jint protocol,
    jstring server_url,
    jstring username,
    jstring password,
    jstring remote_path,
    jstring smb_domain,
    jstring ssh_key,
    jboolean tls_insecure,
    jint timeout_ms)
{
    (void)clazz;
    AliceSyncEndpoint ep;
    if (!fill_endpoint(env, protocol, server_url, username, password, remote_path,
                       smb_domain, ssh_key, tls_insecure, timeout_ms, &ep))
        return format_err_jstring(env, ALICE_SYNC_ERR_IO, "Out of memory reading sync parameters");
    char err[ALICE_SYNC_ERR_SIZE] = {0};
    AliceSyncResult rc = alice_sync_test(&ep, NULL, NULL, err, sizeof(err));
    memset(&ep, 0, sizeof(ep));
    if (rc == ALICE_SYNC_OK)
        return NULL;
    return format_err_jstring(env, rc, err[0] ? err : "Connection failed");
}

JNIEXPORT jlong JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeOpenSession(
    JNIEnv *env, jclass clazz,
    jint protocol,
    jstring server_url,
    jstring username,
    jstring password,
    jstring remote_path,
    jstring smb_domain,
    jstring ssh_key,
    jboolean tls_insecure,
    jint timeout_ms,
    jobjectArray err_out)
{
    (void)clazz;
    AliceSyncEndpoint ep;
    if (!fill_endpoint(env, protocol, server_url, username, password, remote_path,
                       smb_domain, ssh_key, tls_insecure, timeout_ms, &ep)) {
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_IO, "Out of memory reading sync parameters");
        return 0;
    }

    JniSyncHandle *h = (JniSyncHandle *)calloc(1, sizeof(*h));
    if (!h) {
        memset(&ep, 0, sizeof(ep));
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_IO, "Out of memory");
        return 0;
    }
    atomic_init(&h->cancelled, false);

    char err[ALICE_SYNC_ERR_SIZE] = {0};
    int out_rc = (int)ALICE_SYNC_ERR_IO;
    h->sess = alice_sync_session_open_params(
        ep.protocol,
        ep.server_url,
        ep.username,
        ep.password,
        ep.remote_path,
        ep.smb_domain,
        ep.ssh_private_key,
        ep.tls_insecure,
        ep.timeout_ms,
        jni_cancel_cb,
        h,
        &out_rc,
        err,
        sizeof(err));
    memset(&ep, 0, sizeof(ep));
    if (!h->sess) {
        AliceSyncResult code = (out_rc != (int)ALICE_SYNC_OK)
            ? (AliceSyncResult)out_rc
            : ALICE_SYNC_ERR_IO;
        set_err_code_msg(env, err_out, code, err[0] ? err : "Failed to connect to sync server");
        free(h);
        return 0;
    }
    return (jlong)(uintptr_t)h;
}

JNIEXPORT void JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeCancelSession(
    JNIEnv *env, jclass clazz, jlong handle)
{
    (void)env;
    (void)clazz;
    JniSyncHandle *h = (JniSyncHandle *)(uintptr_t)handle;
    if (h)
        atomic_store(&h->cancelled, true);
}

JNIEXPORT void JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeCloseSession(
    JNIEnv *env, jclass clazz, jlong handle)
{
    (void)env;
    (void)clazz;
    JniSyncHandle *h = (JniSyncHandle *)(uintptr_t)handle;
    if (!h)
        return;
    if (h->sess) {
        alice_sync_session_close(h->sess);
        h->sess = NULL;
    }
    free(h);
}

JNIEXPORT jstring JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeEnsureDir(
    JNIEnv *env, jclass clazz, jlong handle, jstring rel_dir)
{
    (void)clazz;
    JniSyncHandle *h = (JniSyncHandle *)(uintptr_t)handle;
    if (!h || !h->sess)
        return (*env)->NewStringUTF(env, "-1:Session closed");
    char dir[ALICE_SYNC_REL_SIZE];
    if (!copy_jstring(env, rel_dir, dir, sizeof(dir)))
        return format_err_jstring(env, ALICE_SYNC_ERR_IO, "Out of memory reading directory path");
    char err[ALICE_SYNC_ERR_SIZE] = {0};
    AliceSyncResult rc = alice_sync_ensure_dir(h->sess, dir, jni_cancel_cb, h, err, sizeof(err));
    if (rc == ALICE_SYNC_OK)
        return NULL;
    return format_err_jstring(env, rc, err[0] ? err : "Failed to create remote directory");
}

JNIEXPORT jobjectArray JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeListDir(
    JNIEnv *env, jclass clazz, jlong handle, jstring rel_dir, jstring parent_rel, jobjectArray err_out)
{
    (void)clazz;
    JniSyncHandle *h = (JniSyncHandle *)(uintptr_t)handle;
    if (!h || !h->sess) {
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_INVALID, "Session closed");
        return NULL;
    }
    char dir[ALICE_SYNC_REL_SIZE];
    char parent[ALICE_SYNC_REL_SIZE];
    if (!copy_jstring(env, rel_dir, dir, sizeof(dir)) ||
        !copy_jstring(env, parent_rel, parent, sizeof(parent))) {
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_IO, "Out of memory reading directory path");
        return NULL;
    }

    AliceSyncEntryList list;
    memset(&list, 0, sizeof(list));
    char err[ALICE_SYNC_ERR_SIZE] = {0};
    AliceSyncResult rc = alice_sync_list_dir(h->sess, dir, parent, &list, jni_cancel_cb, h, err, sizeof(err));
    if (rc == ALICE_SYNC_ERR_NOT_FOUND) {
        alice_sync_entry_list_free(&list);
        return NULL;
    }
    if (rc != ALICE_SYNC_OK) {
        alice_sync_entry_list_free(&list);
        set_err_code_msg(env, err_out, rc, err);
        return NULL;
    }

    if (list.count > (size_t)INT32_MAX / 6u) {
        alice_sync_entry_list_free(&list);
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_IO, "Directory listing too large");
        return NULL;
    }

    jclass str_cls = (*env)->FindClass(env, "java/lang/String");
    if (!str_cls) {
        clear_pending_jni_exception(env);
        alice_sync_entry_list_free(&list);
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_IO, "String class lookup failed");
        return NULL;
    }

    jsize total = (jsize)(list.count * 6u);
    jobjectArray arr = (*env)->NewObjectArray(env, total, str_cls, NULL);
    (*env)->DeleteLocalRef(env, str_cls);
    if (!arr) {
        clear_pending_jni_exception(env);
        alice_sync_entry_list_free(&list);
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_IO, "Failed to allocate directory listing");
        return NULL;
    }

    char num_buf[64];
    for (size_t i = 0; i < list.count; ++i) {
        const AliceSyncEntry *e = &list.items[i];
        jsize base = (jsize)(i * 6u);
        bool ok = set_out_string(env, arr, base + 0, e->name) &&
                  set_out_string(env, arr, base + 1, e->rel_path) &&
                  set_out_string(env, arr, base + 2, e->is_dir ? "1" : "0");
        if (ok) {
            snprintf(num_buf, sizeof(num_buf), "%lld", (long long)e->size);
            ok = set_out_string(env, arr, base + 3, num_buf) &&
                 set_out_string(env, arr, base + 4, e->meta_tag);
        }
        if (ok) {
            if (e->mtime_sec > 0)
                snprintf(num_buf, sizeof(num_buf), "%lld", (long long)e->mtime_sec);
            else
                num_buf[0] = '\0';
            ok = set_out_string(env, arr, base + 5, num_buf);
        }
        if (!ok) {
            (*env)->DeleteLocalRef(env, arr);
            alice_sync_entry_list_free(&list);
            set_err_code_msg(env, err_out, ALICE_SYNC_ERR_IO, "Out of memory building directory listing");
            return NULL;
        }
    }

    alice_sync_entry_list_free(&list);
    return arr;
}

JNIEXPORT jbyteArray JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeDownload(
    JNIEnv *env, jclass clazz, jlong handle, jstring rel_path, jobjectArray err_out)
{
    (void)clazz;
    JniSyncHandle *h = (JniSyncHandle *)(uintptr_t)handle;
    if (!h || !h->sess) {
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_INVALID, "Session closed");
        return NULL;
    }
    char path[ALICE_SYNC_REL_SIZE];
    if (!copy_jstring(env, rel_path, path, sizeof(path))) {
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_IO, "Out of memory reading download path");
        return NULL;
    }

    unsigned char *data = NULL;
    size_t len = 0;
    char err[ALICE_SYNC_ERR_SIZE] = {0};
    AliceSyncResult rc = alice_sync_download(h->sess, path, ALICE_SYNC_MAX_FILE_BYTES,
                                             &data, &len, jni_cancel_cb, h, err, sizeof(err));
    if (rc != ALICE_SYNC_OK) {
        alice_sync_free(data);
        set_err_code_msg(env, err_out, rc, err);
        return NULL;
    }
    if (len > (size_t)INT32_MAX) {
        alice_sync_free(data);
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_TOO_LARGE, "Downloaded file exceeds array size limit");
        return NULL;
    }
    jbyteArray out = (*env)->NewByteArray(env, (jsize)len);
    if (!out) {
        clear_pending_jni_exception(env);
        alice_sync_free(data);
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_IO, "Out of memory allocating download buffer");
        return NULL;
    }
    if (len > 0 && data)
        (*env)->SetByteArrayRegion(env, out, 0, (jsize)len, (const jbyte *)data);
    alice_sync_free(data);
    return out;
}

JNIEXPORT jint JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeUpload(
    JNIEnv *env, jclass clazz,
    jlong handle,
    jstring rel_path,
    jbyteArray data,
    jstring expected_meta_tag,
    jboolean create_only,
    jobjectArray out_meta,
    jobjectArray err_out)
{
    (void)clazz;
    JniSyncHandle *h = (JniSyncHandle *)(uintptr_t)handle;
    if (!h || !h->sess) {
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_INVALID, "Session closed");
        return (jint)ALICE_SYNC_ERR_INVALID;
    }
    char path[ALICE_SYNC_REL_SIZE];
    char expected[ALICE_SYNC_META_SIZE];
    if (!copy_jstring(env, rel_path, path, sizeof(path)) ||
        !copy_jstring(env, expected_meta_tag, expected, sizeof(expected))) {
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_IO, "Out of memory reading upload parameters");
        return (jint)ALICE_SYNC_ERR_IO;
    }

    jsize len = data ? (*env)->GetArrayLength(env, data) : 0;
    jbyte *bytes = (data && len > 0) ? (*env)->GetByteArrayElements(env, data, NULL) : NULL;
    if (data && len > 0 && !bytes) {
        clear_pending_jni_exception(env);
        set_err_code_msg(env, err_out, ALICE_SYNC_ERR_IO, "Failed to read upload buffer");
        return (jint)ALICE_SYNC_ERR_IO;
    }

    AliceSyncEntry entry;
    memset(&entry, 0, sizeof(entry));
    char err[ALICE_SYNC_ERR_SIZE] = {0};
    AliceSyncResult rc = alice_sync_upload(
        h->sess,
        path,
        (const unsigned char *)bytes,
        (size_t)len,
        expected[0] ? expected : NULL,
        create_only == JNI_TRUE,
        &entry,
        jni_cancel_cb,
        h,
        err,
        sizeof(err));

    if (bytes)
        (*env)->ReleaseByteArrayElements(env, data, bytes, JNI_ABORT);

    if (rc != ALICE_SYNC_OK) {
        set_err_code_msg(env, err_out, rc, err);
        return (jint)rc;
    }

    if (out_meta) {
        set_out_string(env, out_meta, 0, entry.meta_tag);
        char mtime_buf[32] = {0};
        if (entry.mtime_sec > 0)
            snprintf(mtime_buf, sizeof(mtime_buf), "%lld", (long long)entry.mtime_sec);
        set_out_string(env, out_meta, 1, mtime_buf);
    }
    return (jint)ALICE_SYNC_OK;
}

JNIEXPORT jstring JNICALL
Java_io_github_kichikuou_xsystem4_NativeSyncClient_nativeDelete(
    JNIEnv *env, jclass clazz, jlong handle, jstring rel_path)
{
    (void)clazz;
    JniSyncHandle *h = (JniSyncHandle *)(uintptr_t)handle;
    if (!h || !h->sess)
        return (*env)->NewStringUTF(env, "-1:Session closed");
    char path[ALICE_SYNC_REL_SIZE];
    if (!copy_jstring(env, rel_path, path, sizeof(path)))
        return format_err_jstring(env, ALICE_SYNC_ERR_IO, "Out of memory reading delete path");
    char err[ALICE_SYNC_ERR_SIZE] = {0};
    AliceSyncResult rc = alice_sync_delete(h->sess, path, jni_cancel_cb, h, err, sizeof(err));
    if (rc == ALICE_SYNC_OK)
        return NULL;
    return format_err_jstring(env, rc, err[0] ? err : "Failed to delete remote file");
}
