#include "support_text.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <system4/utfsjis.h>

enum { TEXT_LIMIT = 256 * 1024, LINE_WIDTH = 50 };

void support_text_free(SupportText *doc)
{
    free(doc->text);
    free(doc->lines);
    *doc = (SupportText){0};
}

static bool is_ascii_alpha(unsigned char c)
{
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z');
}

static bool is_ascii_alnum(unsigned char c)
{
    return is_ascii_alpha(c) || (c >= '0' && c <= '9');
}

static bool is_ascii_space(unsigned char c)
{
    return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' || c == '\v';
}

static unsigned char ascii_lower(unsigned char c)
{
    return (c >= 'A' && c <= 'Z') ? (unsigned char)(c - 'A' + 'a') : c;
}

static bool name_ieq(const char *a, size_t a_len, const char *lit)
{
    size_t i = 0;
    for (; i < a_len && lit[i]; ++i) {
        if (ascii_lower((unsigned char)a[i]) != (unsigned char)lit[i])
            return false;
    }
    return i == a_len && lit[i] == '\0';
}

static bool is_block_tag(const char *name, size_t len)
{
    static const char *const tags[] = {
        "p", "br", "div", "li", "tr", "td", "th", "hr", "pre",
        "h1", "h2", "h3", "h4", "h5", "h6", "section"
    };
    for (size_t i = 0; i < sizeof(tags) / sizeof(*tags); ++i) {
        if (name_ieq(name, len, tags[i]))
            return true;
    }
    return false;
}

static bool is_ignored_tag(const char *name, size_t len)
{
    return name_ieq(name, len, "head") ||
           name_ieq(name, len, "script") ||
           name_ieq(name, len, "style");
}

static size_t encode_utf8(uint32_t cp, char out[4])
{
    if (cp == 0 || cp > 0x10FFFFu || (cp >= 0xD800u && cp <= 0xDFFFu))
        return 0;
    if (cp < 0x80u) {
        out[0] = (char)cp;
        return 1;
    }
    if (cp < 0x800u) {
        out[0] = (char)(0xC0u | (cp >> 6));
        out[1] = (char)(0x80u | (cp & 0x3Fu));
        return 2;
    }
    if (cp < 0x10000u) {
        out[0] = (char)(0xE0u | (cp >> 12));
        out[1] = (char)(0x80u | ((cp >> 6) & 0x3Fu));
        out[2] = (char)(0x80u | (cp & 0x3Fu));
        return 3;
    }
    out[0] = (char)(0xF0u | (cp >> 18));
    out[1] = (char)(0x80u | ((cp >> 12) & 0x3Fu));
    out[2] = (char)(0x80u | ((cp >> 6) & 0x3Fu));
    out[3] = (char)(0x80u | (cp & 0x3Fu));
    return 4;
}

static bool is_valid_utf8(const unsigned char *s, size_t len)
{
    size_t i = 0;
    while (i < len) {
        unsigned char c = s[i];
        if (c < 0x80u) {
            ++i;
        } else if (c >= 0xC2u && c <= 0xDFu) {
            if (i + 1 >= len || (s[i + 1] & 0xC0u) != 0x80u)
                return false;
            i += 2;
        } else if (c >= 0xE0u && c <= 0xEFu) {
            if (i + 2 >= len ||
                (s[i + 1] & 0xC0u) != 0x80u || (s[i + 2] & 0xC0u) != 0x80u ||
                (c == 0xE0u && s[i + 1] < 0xA0u) || (c == 0xEDu && s[i + 1] >= 0xA0u))
                return false;
            i += 3;
        } else if (c >= 0xF0u && c <= 0xF4u) {
            if (i + 3 >= len ||
                (s[i + 1] & 0xC0u) != 0x80u || (s[i + 2] & 0xC0u) != 0x80u ||
                (s[i + 3] & 0xC0u) != 0x80u ||
                (c == 0xF0u && s[i + 1] < 0x90u) || (c == 0xF4u && s[i + 1] >= 0x90u))
                return false;
            i += 4;
        } else {
            return false;
        }
    }
    return true;
}

static char *decode_utf16_to_utf8(const unsigned char *src, size_t n, bool big_endian, size_t *out_len)
{
    size_t units = n >= 2 ? (n - 2) / 2 : 0;
    char *dst = malloc(units * 3 + 1);
    if (!dst)
        return NULL;
    size_t pos = 0;
    for (size_t i = 0; i < units; ++i) {
        size_t off = 2 + i * 2;
        uint32_t u = big_endian
            ? (((uint32_t)src[off] << 8) | (uint32_t)src[off + 1])
            : (((uint32_t)src[off + 1] << 8) | (uint32_t)src[off]);
        if (u == 0)
            continue;
        uint32_t cp = u;
        if (u >= 0xD800u && u <= 0xDBFFu) {
            if (i + 1 < units) {
                size_t next_off = 2 + (i + 1) * 2;
                uint32_t u2 = big_endian
                    ? (((uint32_t)src[next_off] << 8) | (uint32_t)src[next_off + 1])
                    : (((uint32_t)src[next_off + 1] << 8) | (uint32_t)src[next_off]);
                if (u2 >= 0xDC00u && u2 <= 0xDFFFu) {
                    cp = 0x10000u + (((u - 0xD800u) << 10) | (u2 - 0xDC00u));
                    ++i;
                } else {
                    cp = 0xFFFDu;
                }
            } else {
                cp = 0xFFFDu;
            }
        } else if (u >= 0xDC00u && u <= 0xDFFFu) {
            cp = 0xFFFDu;
        }
        char buf[4];
        size_t bytes = encode_utf8(cp, buf);
        if (bytes) {
            memcpy(dst + pos, buf, bytes);
            pos += bytes;
        }
    }
    dst[pos] = '\0';
    *out_len = pos;
    return dst;
}

static void paragraph(char *out, size_t *pos)
{
    if (*pos && out[*pos - 1] == ' ')
        --*pos;
    if (*pos && out[*pos - 1] != '\n' && *pos < TEXT_LIMIT)
        out[(*pos)++] = '\n';
}

static void emit_byte(char *out, size_t *pos, unsigned char ch)
{
    if (ch == '\0')
        return;
    if (ch == '\n' || ch == '\r' || ch == '\t' || ch == ' ') {
        if (*pos && out[*pos - 1] != ' ' && out[*pos - 1] != '\n' && *pos < TEXT_LIMIT)
            out[(*pos)++] = ' ';
    } else if (*pos < TEXT_LIMIT) {
        out[(*pos)++] = (char)ch;
    }
}

static void emit_utf8(char *out, size_t *pos, const char *bytes, size_t len)
{
    if (len == 1) {
        emit_byte(out, pos, (unsigned char)bytes[0]);
    } else if (len > 1 && *pos + len <= TEXT_LIMIT) {
        memcpy(out + *pos, bytes, len);
        *pos += len;
    }
}

static size_t decode_entity(const char *p, const char *end, uint32_t *cp_out)
{
    if (end - p < 3 || *p != '&')
        return 0;
    const char *s = p + 1;
    if (*s == '#') {
        ++s;
        if (s >= end)
            return 0;
        bool hex = false;
        if (*s == 'x' || *s == 'X') {
            hex = true;
            ++s;
        }
        const char *digits_start = s;
        uint32_t val = 0;
        bool overflow = false;
        while (s < end && *s != ';') {
            unsigned char c = (unsigned char)*s;
            uint32_t d;
            if (c >= '0' && c <= '9') {
                d = (uint32_t)(c - '0');
            } else if (hex && c >= 'a' && c <= 'f') {
                d = (uint32_t)(10 + (c - 'a'));
            } else if (hex && c >= 'A' && c <= 'F') {
                d = (uint32_t)(10 + (c - 'A'));
            } else {
                return 0;
            }
            if (val > 0x10FFFFu) {
                overflow = true;
            } else {
                val = val * (hex ? 16u : 10u) + d;
                if (val > 0x10FFFFu)
                    overflow = true;
            }
            ++s;
        }
        if (s == digits_start || s >= end || *s != ';' || overflow)
            return 0;
        if (val == 0 || val > 0x10FFFFu || (val >= 0xD800u && val <= 0xDFFFu))
            return 0;
        *cp_out = val;
        return (size_t)((s + 1) - p);
    }

    const char *name_start = s;
    while (s < end && is_ascii_alnum((unsigned char)*s) && (size_t)(s - name_start) < 16)
        ++s;
    if (s == name_start || s >= end || *s != ';')
        return 0;
    size_t name_len = (size_t)(s - name_start);
    static const struct { const char *name; uint32_t cp; } entities[] = {
        {"amp", '&'},
        {"lt", '<'},
        {"gt", '>'},
        {"quot", '"'},
        {"apos", '\''},
        {"nbsp", 0x00A0u},
        {"copy", 0x00A9u},
        {"reg", 0x00AEu},
        {"trade", 0x2122u},
        {"mdash", 0x2014u},
        {"ndash", 0x2013u},
        {"hellip", 0x2026u},
        {"lsquo", 0x2018u},
        {"rsquo", 0x2019u},
        {"ldquo", 0x201Cu},
        {"rdquo", 0x201Du},
        {"bull", 0x2022u},
        {"middot", 0x00B7u},
        {"yen", 0x00A5u},
        {"times", 0x00D7u},
    };
    for (size_t i = 0; i < sizeof(entities) / sizeof(*entities); ++i) {
        if (name_ieq(name_start, name_len, entities[i].name)) {
            *cp_out = entities[i].cp;
            return (size_t)((s + 1) - p);
        }
    }
    return 0;
}

static bool tag_boundary(const char *p, const char *end)
{
    return p >= end || is_ascii_space((unsigned char)*p) || *p == '>' || *p == '/';
}

static const char *skip_comment(const char *p, const char *end)
{
    /* p points right after "<!--" */
    while (end - p >= 3) {
        if (p[0] == '-' && p[1] == '-' && p[2] == '>')
            return p + 3;
        ++p;
    }
    return end;
}

static const char *skip_tag_end(const char *p, const char *end, bool *self_closing)
{
    const char *scan = p;
    char quote = 0;
    char last_non_ws = 0;
    while (scan < end) {
        char c = *scan;
        if (quote) {
            if (c == quote)
                quote = 0;
        } else {
            if (c == '"' || c == '\'') {
                quote = c;
                last_non_ws = c;
            } else if (c == '>') {
                if (self_closing)
                    *self_closing = (last_non_ws == '/');
                return scan + 1;
            } else if (!is_ascii_space((unsigned char)c)) {
                last_non_ws = c;
            }
        }
        ++scan;
    }
    /* Unclosed quote fallback: recover at first '>' if present so malformed HTML stays readable. */
    if (quote) {
        for (const char *fb = p; fb < end; ++fb) {
            if (*fb == '>') {
                if (self_closing)
                    *self_closing = (fb > p && fb[-1] == '/');
                return fb + 1;
            }
        }
    }
    if (self_closing)
        *self_closing = false;
    return end;
}

static const char *skip_ignored_element(const char *p, const char *end, const char *tag, size_t tag_len)
{
    bool is_head = name_ieq(tag, tag_len, "head");
    while (p < end) {
        if (is_head && end - p >= 4 && memcmp(p, "<!--", 4) == 0) {
            p = skip_comment(p + 4, end);
            continue;
        }
        if (*p == '<') {
            if (p + 2 < end && p[1] == '/') {
                const char *name = p + 2;
                if ((size_t)(end - name) >= tag_len) {
                    bool match = true;
                    for (size_t i = 0; i < tag_len; ++i) {
                        if (ascii_lower((unsigned char)name[i]) != ascii_lower((unsigned char)tag[i])) {
                            match = false;
                            break;
                        }
                    }
                    if (match && tag_boundary(name + tag_len, end))
                        return skip_tag_end(name + tag_len, end, NULL);
                }
            } else if (is_head && end - p >= 5 && name_ieq(p + 1, 4, "body") && tag_boundary(p + 5, end)) {
                /* Unclosed <head> implicitly closes before <body>. */
                return p;
            }
        }
        ++p;
    }
    return end;
}

static size_t utf8_chars(const unsigned char *p)
{
    if (*p < 0x80)
        return 1;
    size_t n = *p >= 0xF0 ? 4 : *p >= 0xE0 ? 3 : *p >= 0xC2 ? 2 : 1;
    for (size_t i = 1; i < n; i++)
        if ((p[i] & 0xC0) != 0x80)
            return 1;
    return n;
}

static size_t utf8_chars_bounded(const unsigned char *p, const unsigned char *end)
{
    if (p >= end)
        return 0;
    if (*p < 0x80)
        return 1;
    size_t n = *p >= 0xF0 ? 4 : *p >= 0xE0 ? 3 : *p >= 0xC2 ? 2 : 1;
    if ((size_t)(end - p) < n)
        return 1;
    for (size_t i = 1; i < n; i++)
        if ((p[i] & 0xC0) != 0x80)
            return 1;
    return n;
}

static void flatten_html_text(const char *in, size_t in_len, char *out, size_t *pos)
{
    const char *p = in;
    const char *end = in + in_len;

    while (p < end && *pos < TEXT_LIMIT) {
        if (*p == '<') {
            if (end - p >= 4 && memcmp(p, "<!--", 4) == 0) {
                p = skip_comment(p + 4, end);
                continue;
            }
            if (end - p >= 9 && name_ieq(p, 9, "<![cdata[")) {
                p += 9;
                while (p < end && *pos < TEXT_LIMIT) {
                    if (end - p >= 3 && p[0] == ']' && p[1] == ']' && p[2] == '>') {
                        p += 3;
                        break;
                    }
                    size_t clen = utf8_chars_bounded((const unsigned char *)p, (const unsigned char *)end);
                    emit_utf8(out, pos, p, clen);
                    p += clen;
                }
                continue;
            }
            if (p + 1 < end && (p[1] == '!' || p[1] == '?')) {
                p = skip_tag_end(p + 2, end, NULL);
                continue;
            }
            const char *t = p + 1;
            bool closing = false;
            if (t < end && *t == '/') {
                closing = true;
                ++t;
            }
            if (t < end && is_ascii_alpha((unsigned char)*t)) {
                const char *name_start = t;
                while (t < end && (is_ascii_alnum((unsigned char)*t) || *t == '-' || *t == ':'))
                    ++t;
                size_t name_len = (size_t)(t - name_start);
                bool self_closing = false;
                p = skip_tag_end(t, end, &self_closing);
                if (is_block_tag(name_start, name_len)) {
                    paragraph(out, pos);
                } else if (!closing && !self_closing && is_ignored_tag(name_start, name_len)) {
                    p = skip_ignored_element(p, end, name_start, name_len);
                }
                continue;
            }
            emit_byte(out, pos, '<');
            ++p;
            continue;
        }
        if (*p == '&') {
            uint32_t cp = 0;
            size_t consumed = decode_entity(p, end, &cp);
            if (consumed > 0) {
                char buf[4];
                size_t bytes = encode_utf8(cp, buf);
                if (bytes)
                    emit_utf8(out, pos, buf, bytes);
                p += consumed;
                continue;
            }
            emit_byte(out, pos, '&');
            ++p;
            continue;
        }
        size_t clen = utf8_chars_bounded((const unsigned char *)p, (const unsigned char *)end);
        emit_utf8(out, pos, p, clen);
        p += clen;
    }
}

static bool build_lines(SupportText *doc, const char *source)
{
    size_t length = strlen(source);
    doc->text = malloc(2 * length + 1);
    doc->lines = malloc((length + 1) * sizeof(*doc->lines));
    if (!doc->text || !doc->lines)
        return false;
    char *out = doc->text;
    while (*source) {
        const char *end = source, *space = NULL;
        size_t width = 0;
        while (*end && *end != '\n') {
            size_t n = utf8_chars((const unsigned char *)end);
            size_t cells = n >= 3 || *end == 'W' || *end == 'M' ? 2 : 1;
            if (width + cells > LINE_WIDTH)
                break;
            width += cells;
            if (*end == ' ' && end != source)
                space = end;
            end += n;
        }
        if (*end && *end != '\n' && *end != ' ' && space)
            end = space;
        doc->lines[doc->count++] = out;
        for (const char *p = source; p < end; ) {
            size_t n = utf8_chars((const unsigned char *)p);
            if (n == 1 && ((unsigned char)*p < 0x20 || (unsigned char)*p >= 0x80))
                *out++ = ' ';
            else {
                memcpy(out, p, n);
                out += n;
            }
            p += n;
        }
        *out++ = '\0';
        source = end;
        if (*source == '\n')
            ++source;
        else
            while (*source == ' ')
                ++source;
    }
    return doc->count > 0;
}

bool support_text_load(SupportText *doc, const char *path, bool html)
{
    support_text_free(doc);
    FILE *in = fopen(path, "rb");
    if (!in)
        return false;
    char *source = malloc(TEXT_LIMIT + 1);
    size_t n = source ? fread(source, 1, TEXT_LIMIT, in) : 0;
    bool ok = n && !ferror(in);
    fclose(in);
    if (ok) {
        source[n] = '\0';
        if (html) {
            char *decoded = NULL;
            const char *html_in = source;
            size_t html_len = n;
            if (n >= 2 && (unsigned char)source[0] == 0xFF && (unsigned char)source[1] == 0xFE) {
                decoded = decode_utf16_to_utf8((const unsigned char *)source, n, false, &html_len);
                html_in = decoded;
                ok = decoded != NULL;
            } else if (n >= 2 && (unsigned char)source[0] == 0xFE && (unsigned char)source[1] == 0xFF) {
                decoded = decode_utf16_to_utf8((const unsigned char *)source, n, true, &html_len);
                html_in = decoded;
                ok = decoded != NULL;
            } else if (n >= 3 && (unsigned char)source[0] == 0xEF && (unsigned char)source[1] == 0xBB &&
                       (unsigned char)source[2] == 0xBF &&
                       is_valid_utf8((const unsigned char *)source + 3, n - 3)) {
                html_in = source + 3;
                html_len = n - 3;
            } else if (!is_valid_utf8((const unsigned char *)source, n)) {
                decoded = cjk2utf(source, n, false);
                html_in = decoded;
                html_len = decoded ? strlen(decoded) : 0;
                ok = decoded != NULL;
            }
            char *flat = ok ? malloc(TEXT_LIMIT + 1) : NULL;
            ok = ok && flat != NULL;
            if (ok) {
                size_t pos = 0;
                flatten_html_text(html_in, html_len, flat, &pos);
                flat[pos] = '\0';
                ok = build_lines(doc, flat);
            }
            free(flat);
            free(decoded);
        } else {
            ok = build_lines(doc, source);
        }
    }
    free(source);
    if (!ok)
        support_text_free(doc);
    return ok;
}
