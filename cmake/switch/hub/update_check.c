#include "update_check.h"
#include "model.h"
#include "cJSON.h"

#include <ctype.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

static bool preference_path(char path[HUB_PATH_SIZE], const char *root)
{
    int n = snprintf(path, HUB_PATH_SIZE, "%s/update-check-disabled-v1", root);
    return n > 0 && n < HUB_PATH_SIZE;
}

bool hub_update_enabled(const char *root)
{
    char path[HUB_PATH_SIZE];
    return preference_path(path, root) && access(path, F_OK) != 0 && errno == ENOENT;
}

bool hub_update_set_enabled(const char *root, bool enabled)
{
    char path[HUB_PATH_SIZE];
    if (!preference_path(path, root))
        return false;
    if (enabled)
        return unlink(path) == 0 || errno == ENOENT;
    FILE *file = fopen(path, "ab");
    return file && !fclose(file);
}

static bool is_sha(const char *value, size_t min)
{
    if (!value)
        return false;
    size_t size = strlen(value);
    return size >= min && size < HUB_UPDATE_TAG_SIZE &&
           strspn(value, "0123456789abcdefABCDEF") == size;
}

static bool is_sha256_hex(const char *value)
{
    if (!value)
        return false;
    return strlen(value) == 64 && strspn(value, "0123456789abcdefABCDEF") == 64;
}

static bool is_https_url(const char *url)
{
    return url && strncmp(url, "https://", 8) == 0 && strlen(url) < HUB_UPDATE_URL_SIZE;
}

static bool ends_with_ci(const char *str, const char *suffix)
{
    if (!str || !suffix)
        return false;
    size_t slen = strlen(str), flen = strlen(suffix);
    if (flen == 0 || flen > slen)
        return false;
    const char *tail = str + slen - flen;
    for (size_t i = 0; i < flen; ++i) {
        if (tolower((unsigned char)tail[i]) != tolower((unsigned char)suffix[i]))
            return false;
    }
    return true;
}

bool hub_update_valid_commit(const char *commit)
{
    return is_sha(commit, HUB_UPDATE_TAG_SIZE - 1);
}

bool hub_update_release_tag(const char *json, char tag[HUB_UPDATE_TAG_SIZE])
{
    cJSON *release = cJSON_ParseWithOpts(json, NULL, true);
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(release, "tag_name");
    const char *value = cJSON_IsString(item) ? item->valuestring : "";
    bool valid = is_sha(value, 7);
    if (valid)
        strcpy(tag, value);
    cJSON_Delete(release);
    return valid;
}

bool hub_update_compare_url(const char *commit, const char *tag,
                            char url[HUB_UPDATE_COMPARE_URL_SIZE])
{
    if (!hub_update_valid_commit(commit) || !is_sha(tag, 7))
        return false;
    int length = snprintf(url, HUB_UPDATE_COMPARE_URL_SIZE, HUB_UPDATE_API "/compare/%s...%s?per_page=1",
                          tag, commit);
    return length > 0 && length < HUB_UPDATE_COMPARE_URL_SIZE;
}

bool hub_update_is_behind(const char *json)
{
    cJSON *comparison = cJSON_ParseWithOpts(json, NULL, true);
    const cJSON *status = cJSON_GetObjectItemCaseSensitive(comparison, "status");
    bool behind = cJSON_IsString(status) && !strcmp(status->valuestring, "behind");
    cJSON_Delete(comparison);
    return behind;
}

bool hub_update_parse_github_release(const char *json, const char *asset_suffix,
                                     HubUpdateRelease *out)
{
    if (!json || !out)
        return false;
    memset(out, 0, sizeof(*out));
    cJSON *release = cJSON_ParseWithOpts(json, NULL, true);
    if (!release)
        return false;
    const cJSON *tag_item = cJSON_GetObjectItemCaseSensitive(release, "tag_name");
    const char *tag = cJSON_IsString(tag_item) ? tag_item->valuestring : "";
    if (!is_sha(tag, 7)) {
        cJSON_Delete(release);
        return false;
    }
    strcpy(out->tag, tag);

    const cJSON *assets = cJSON_GetObjectItemCaseSensitive(release, "assets");
    if (cJSON_IsArray(assets) && asset_suffix && *asset_suffix) {
        const cJSON *asset = NULL;
        cJSON_ArrayForEach(asset, assets) {
            const cJSON *name_item = cJSON_GetObjectItemCaseSensitive(asset, "name");
            const cJSON *url_item = cJSON_GetObjectItemCaseSensitive(asset, "browser_download_url");
            const cJSON *size_item = cJSON_GetObjectItemCaseSensitive(asset, "size");
            const char *name = cJSON_IsString(name_item) ? name_item->valuestring : "";
            const char *url = cJSON_IsString(url_item) ? url_item->valuestring : "";
            if (ends_with_ci(name, asset_suffix) && is_https_url(url)) {
                snprintf(out->primary_url, sizeof(out->primary_url), "%s", url);
                if (cJSON_IsNumber(size_item) && size_item->valuedouble > 0)
                    out->size = (uint64_t)size_item->valuedouble;
                break;
            }
        }
    }
    cJSON_Delete(release);
    return true;
}

bool hub_update_parse_linux_mirror(const char *json, HubUpdateRelease *out)
{
    if (!json || !out)
        return false;
    memset(out, 0, sizeof(*out));
    cJSON *root = cJSON_ParseWithOpts(json, NULL, true);
    if (!root)
        return false;
    const cJSON *ver = cJSON_GetObjectItemCaseSensitive(root, "version");
    const cJSON *dl = cJSON_GetObjectItemCaseSensitive(root, "downloadUrl");
    const cJSON *gh = cJSON_GetObjectItemCaseSensitive(root, "githubUrl");
    const cJSON *sha = cJSON_GetObjectItemCaseSensitive(root, "sha256");
    const cJSON *sz = cJSON_GetObjectItemCaseSensitive(root, "size");
    const char *tag = cJSON_IsString(ver) ? ver->valuestring : "";
    const char *dl_url = cJSON_IsString(dl) ? dl->valuestring : "";
    if (!is_sha(tag, 7) || !is_https_url(dl_url)) {
        cJSON_Delete(root);
        return false;
    }
    strcpy(out->tag, tag);
    snprintf(out->primary_url, sizeof(out->primary_url), "%s", dl_url);
    if (cJSON_IsString(gh) && is_https_url(gh->valuestring))
        snprintf(out->fallback_url, sizeof(out->fallback_url), "%s", gh->valuestring);
    if (cJSON_IsString(sha) && is_sha256_hex(sha->valuestring))
        strcpy(out->sha256, sha->valuestring);
    if (cJSON_IsNumber(sz) && sz->valuedouble > 0)
        out->size = (uint64_t)sz->valuedouble;
    cJSON_Delete(root);
    return true;
}

bool hub_update_parse_hbas_mirror(const char *json, HubUpdateRelease *out)
{
    if (!json || !out)
        return false;
    memset(out, 0, sizeof(*out));
    cJSON *root = cJSON_ParseWithOpts(json, NULL, true);
    if (!root)
        return false;
    const cJSON *pkgs = cJSON_GetObjectItemCaseSensitive(root, "packages");
    bool ok = false;
    if (cJSON_IsArray(pkgs)) {
        const cJSON *pkg = NULL;
        cJSON_ArrayForEach(pkg, pkgs) {
            const cJSON *name = cJSON_GetObjectItemCaseSensitive(pkg, "name");
            const cJSON *ver = cJSON_GetObjectItemCaseSensitive(pkg, "version");
            if (cJSON_IsString(name) && !strcmp(name->valuestring, "alicehub") &&
                cJSON_IsString(ver) && is_sha(ver->valuestring, 7)) {
                strcpy(out->tag, ver->valuestring);
                snprintf(out->primary_url, sizeof(out->primary_url), "%s", HUB_STORE_HBAS_ZIP_URL);
                snprintf(out->fallback_url, sizeof(out->fallback_url),
                         "https://github.com/TomorrowX6/AliceHub/releases/download/%s/AliceHub-%s-switch.zip",
                         out->tag, out->tag);
                ok = true;
                break;
            }
        }
    }
    cJSON_Delete(root);
    return ok;
}

bool hub_update_valid_elf_header(const uint8_t *buf, size_t len)
{
    return buf && len >= 4 &&
           buf[0] == 0x7f && buf[1] == 'E' && buf[2] == 'L' && buf[3] == 'F';
}

bool hub_update_valid_nro_header(const uint8_t *buf, size_t len)
{
    return buf && len >= 0x14 && memcmp(buf + 0x10, "NRO0", 4) == 0;
}
