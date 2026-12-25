#!/usr/bin/env python3
"""Native regression tests for Rance 10 custom card unlocking (自选卡牌解锁未拥有).

Compiles and runs the real vm_r10_* catalog, JSON serialization, unlock, and
remove functions from xsystem4/src/modifier.c against a lightweight VM/EX/AIN
fixture, and verifies cross-platform UI contracts across all 7 frontends.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = ROOT.parent


def extract_function(rel_path: str, signature_prefix: str) -> str:
    source = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
    idx = source.index(signature_prefix)
    start = source.rfind("\n", 0, idx) + 1
    brace = source.index("{", idx)
    depth = 1
    end = brace + 1
    while depth > 0:
        if source[end] == "{":
            depth += 1
        elif source[end] == "}":
            depth -= 1
        end += 1
    return source[start:end]


def extract_block(rel_path: str, start_marker: str, end_marker: str) -> str:
    source = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
    s = source.index(start_marker)
    e = source.index(end_marker, s)
    return source[s:e]


def compile_and_run_c(code: str, extra_sources=(), extra_includes=()) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        c_path = Path(tmp) / "test.c"
        exe_path = Path(tmp) / "test"
        c_path.write_text(code, encoding="utf-8")
        cmd = [
            os.environ.get("CC", "cc"),
            "-std=gnu11",
            "-D_DEFAULT_SOURCE",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(ROOT / "include"),
            "-I",
            str(ROOT / "src"),
            "-I",
            str(ROOT / "subprojects" / "libsys4" / "include"),
        ]
        for inc in extra_includes:
            cmd.extend(["-I", str(inc)])
        cmd.append(str(c_path))
        for src in extra_sources:
            cmd.append(str(src))
        cmd.extend(["-o", str(exe_path)])
        subprocess.run(cmd, check=True)
        res = subprocess.run([str(exe_path)], check=True, capture_output=True, text=True)
        return res.stdout.strip()


class Rance10CardUnlockTests(unittest.TestCase):
    def test_real_c_r10_catalog_unlock_and_remove_roundtrip(self):
        r10_block = extract_block(
            "xsystem4/src/modifier.c",
            "struct r10_card_meta_entry {",
            "\nstatic int vm_process_all_cards(",
        )

        harness = (
            r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"
#include "system4/ex.h"
#include "system4/string.h"

enum ain_data_type {
    AIN_VOID = 0,
    AIN_INT = 10,
    AIN_STRING = 12,
    AIN_STRUCT = 13,
    AIN_REF_STRUCT = 21,
};
struct ain_type { enum ain_data_type data; int struc; int rank; };
struct ain_variable { char *name; struct ain_type type; };
struct ain_struct { char *name; int nr_members; struct ain_variable *members; };
struct ain_function { char *name; int nr_args; struct ain_variable *vars; struct ain_type return_type; };
struct ain {
    int nr_globals;
    struct ain_variable *globals;
    int nr_structures;
    struct ain_struct *structures;
    int nr_functions;
    struct ain_function *functions;
};

enum page_type { GLOBAL_PAGE = 0, ARRAY_PAGE = 1, STRUCT_PAGE = 2 };
union vm_value { int32_t i; float f; };
struct page {
    enum page_type type;
    int index;
    int nr_vars;
    union vm_value *values;
};
struct heap_slot { struct page *page; int ref; };

static struct ain *ain = NULL;
static struct ex *g_test_ex = NULL;
static int call_stack_ptr = 1;
static struct heap_slot heap[256];
static struct string *g_strings[256];
static int g_next_heap_slot = 40;
static int g_next_str_slot = 10;

static int g_char_add_calls = 0;
static char g_last_char_added[128] = {0};
static int g_party_unset_calls = 0;
static char g_last_party_unset[128] = {0};
static int g_party_recalc_calls = 0;
static int g_pcc_add_calls = 0;
static int g_pcc_erase_calls = 0;
static int g_ctor_calls = 0;
static int g_org_override = -1;

static const struct ex *main_ex_get_file(void) { return g_test_ex; }
static bool vm_globals_ready(void) { return ain != NULL && heap[0].page != NULL; }
static bool page_index_valid(int slot) { return slot >= 0 && slot < 256 && heap[slot].page != NULL; }
static struct page *vm_safe_get_page(int slot) { return page_index_valid(slot) ? heap[slot].page : NULL; }
static bool string_index_valid(int idx) { return idx > 0 && idx < 256 && g_strings[idx] != NULL; }
static struct string *heap_get_string(int idx) { return g_strings[idx]; }

static struct string *make_string_local(const char *s) {
    size_t n = strlen(s);
    struct string *st = calloc(1, sizeof(struct string) + n + 1);
    st->size = (int)n;
    memcpy(st->text, s, n + 1);
    return st;
}

static int alloc_str_slot(const char *s) {
    int slot = g_next_str_slot++;
    g_strings[slot] = make_string_local(s);
    return slot;
}

static int vm_find_global_idx(const char *n1, const char *n2) {
    for (int i = 0; i < ain->nr_globals; i++) {
        if (n1 && !strcmp(ain->globals[i].name, n1)) return i;
        if (n2 && !strcmp(ain->globals[i].name, n2)) return i;
    }
    return -1;
}
static struct page *vm_get_global_page(const char *n1, const char *n2) {
    int idx = vm_find_global_idx(n1, n2);
    return idx >= 0 ? vm_safe_get_page(heap[0].page->values[idx].i) : NULL;
}
static struct page *vm_get_field_page(struct page *p, const char *n1, const char *n2) {
    if (!p || p->type != STRUCT_PAGE || p->index < 0 || p->index >= ain->nr_structures)
        return NULL;
    struct ain_struct *st = &ain->structures[p->index];
    for (int i = 0; i < st->nr_members && i < p->nr_vars; i++) {
        if ((n1 && !strcmp(st->members[i].name, n1)) || (n2 && !strcmp(st->members[i].name, n2)))
            return vm_safe_get_page(p->values[i].i);
    }
    return NULL;
}
static int ain_get_struct(struct ain *a, const char *name) {
    for (int i = 0; i < a->nr_structures; i++) {
        if (!strcmp(a->structures[i].name, name)) return i;
    }
    return -1;
}
static char *mod_sjis2utf_safe(const char *src, size_t len) {
    char *out = malloc(len + 1);
    memcpy(out, src, len);
    out[len] = '\0';
    return out;
}
static char *utf2sjis(const char *src, size_t len) {
    return mod_sjis2utf_safe(src, len);
}
static inline int vm_dd_clamp(int val, int lo, int hi) {
    return val < lo ? lo : (val > hi ? hi : val);
}
static int alloc_struct(int struct_no) {
    int slot = g_next_heap_slot++;
    struct page *p = calloc(1, sizeof(*p));
    p->type = STRUCT_PAGE;
    p->index = struct_no;
    p->nr_vars = 13;
    p->values = calloc(13, sizeof(union vm_value));
    p->values[6].i = 1;
    p->values[3].i = 1;
    heap[slot].page = p;
    heap[slot].ref = 1;
    return slot;
}
static void heap_ref(int slot) { if (slot > 0 && slot < 256) heap[slot].ref++; }
static void heap_unref(int slot) {
    if (slot > 0 && slot < 256 && heap[slot].ref > 0) {
        heap[slot].ref--;
        if (heap[slot].ref == 0 && heap[slot].page) {
            free(heap[slot].page->values);
            free(heap[slot].page);
            heap[slot].page = NULL;
        }
    }
}

enum {
    FNO_CARD_VIEW_NAME = 0,
    FNO_CARD_ORG_ID = 1,
    FNO_CARD_TYPE = 2,
    FNO_CARD_CTOR = 3,
    FNO_PCC_ADD = 4,
    FNO_PCC_ERASE = 5,
    FNO_CHAR_ADD = 6,
    FNO_PARTY_UNSET = 7,
    FNO_PARTY_RECALC = 8,
};

static int lookup_ex_org_for_raw_id(const char *raw_id) {
    if (g_org_override >= 0) return g_org_override;
    if (!g_test_ex) return 1;
    struct ex_table *t = g_test_ex->blocks[0].val.t;
    for (unsigned r = 0; r < t->nr_rows; r++) {
        if (t->rows[r][0].s && !strcmp(t->rows[r][0].s->text, raw_id))
            return t->rows[r][3].i;
    }
    return 0;
}

static void vm_dd_call_void_0(int fno, int struct_slot) {
    (void)struct_slot;
    if (fno == FNO_PARTY_RECALC) g_party_recalc_calls++;
}

static int32_t vm_dd_call_int_0(int fno, int struct_slot, int32_t def_val) {
    struct page *cp = vm_safe_get_page(struct_slot);
    if (!cp || !string_index_valid(cp->values[9].i)) return def_val;
    const char *raw = heap_get_string(cp->values[9].i)->text;
    if (fno == FNO_CARD_ORG_ID) return lookup_ex_org_for_raw_id(raw);
    if (fno == FNO_CARD_TYPE) return !strcmp(raw, "CustomModItem") ? 10 : 0;
    return def_val;
}

static char *vm_dd_call_str_0_utf8(int fno, int struct_slot) {
    (void)fno;
    struct page *cp = vm_safe_get_page(struct_slot);
    if (!cp || !string_index_valid(cp->values[9].i)) return strdup("");
    return strdup(heap_get_string(cp->values[9].i)->text);
}

static void vm_dd_call_void_1s_gbk(int fno, int struct_slot, const char *gbk_str) {
    if (fno == FNO_CHAR_ADD) {
        g_char_add_calls++;
        snprintf(g_last_char_added, sizeof(g_last_char_added), "%s", gbk_str);
    } else if (fno == FNO_CARD_CTOR) {
        g_ctor_calls++;
        struct page *cp = vm_safe_get_page(struct_slot);
        cp->values[9].i = alloc_str_slot(gbk_str);
        cp->values[6].i = 1;
        cp->values[3].i = 1;
        cp->values[0].i = 200;
        cp->values[1].i = 300;
    } else if (fno == FNO_PARTY_UNSET) {
        g_party_unset_calls++;
        snprintf(g_last_party_unset, sizeof(g_last_party_unset), "%s", gbk_str);
    } else if (fno == FNO_PCC_ERASE) {
        g_pcc_erase_calls++;
        struct page *pc = vm_safe_get_page(struct_slot);
        struct page *org_arr = vm_get_field_page(pc, "m_org", NULL);
        for (int oi = 0; oi < org_arr->nr_vars; oi++) {
            struct page *op = vm_safe_get_page(org_arr->values[oi].i);
            struct page *ca = vm_get_field_page(op, "m_card", NULL);
            for (int ci = 0; ci < ca->nr_vars; ci++) {
                struct page *cp = vm_safe_get_page(ca->values[ci].i);
                if (cp && string_index_valid(cp->values[9].i) &&
                    !strcmp(heap_get_string(cp->values[9].i)->text, gbk_str)) {
                    assert(cp->values[6].i == 1); /* normalized to 1 before Erase */
                    heap_unref(ca->values[ci].i);
                    for (int k = ci + 1; k < ca->nr_vars; k++)
                        ca->values[k - 1] = ca->values[k];
                    ca->nr_vars--;
                    return;
                }
            }
        }
    }
}

static void vm_dd_call_void_1i(int fno, int struct_slot, int32_t arg0) {
    if (fno == FNO_PCC_ADD) {
        g_pcc_add_calls++;
        struct page *cp = vm_safe_get_page(arg0);
        assert(cp != NULL);
        const char *raw = heap_get_string(cp->values[9].i)->text;
        int org = lookup_ex_org_for_raw_id(raw);
        assert(org >= 1 && org <= 10);
        struct page *pc = vm_safe_get_page(struct_slot);
        struct page *org_arr = vm_get_field_page(pc, "m_org", NULL);
        struct page *op = vm_safe_get_page(org_arr->values[org - 1].i);
        struct page *ca = vm_get_field_page(op, "m_card", NULL);
        ca->values = realloc(ca->values, (size_t)(ca->nr_vars + 1) * sizeof(union vm_value));
        ca->values[ca->nr_vars++].i = arg0;
        heap_ref(arg0);
    }
}

'''
            + r10_block
            + r'''

static struct page *make_array_page(int n) {
    struct page *p = calloc(1, sizeof(*p));
    p->type = ARRAY_PAGE;
    p->nr_vars = n;
    p->values = calloc((size_t)(n > 0 ? n : 1), sizeof(union vm_value));
    return p;
}

static cJSON *find_card_json(cJSON *arr, const char *id) {
    cJSON *el = NULL;
    cJSON_ArrayForEach(el, arr) {
        cJSON *jid = cJSON_GetObjectItem(el, "id");
        if (jid && cJSON_IsString(jid) && !strcmp(jid->valuestring, id))
            return el;
    }
    return NULL;
}

int main(void) {
    /* 1. Build AIN fixture */
    static struct ain_variable pc_members[] = { {"m_org", {AIN_STRUCT, 1, 1}} };
    static struct ain_variable org_members[] = { {"m_card", {AIN_STRUCT, 2, 1}} };
    static struct ain_struct structs[] = {
        {"PlayerCardCollection", 1, pc_members},
        {"OrganizationCardCollection", 1, org_members},
        {"PlayerCard", 0, NULL},
    };
    static struct ain_variable arg_str[] = { {"s", {AIN_STRING, -1, 0}} };
    static struct ain_variable arg_ref_card[] = { {"card", {AIN_REF_STRUCT, 2, 0}} };
    static struct ain_function funcs[] = {
        {"PlayerCard@ViewName::get", 0, NULL, {AIN_STRING, -1, 0}},
        {"PlayerCard@OrganizationId::get", 0, NULL, {AIN_INT, -1, 0}},
        {"PlayerCard@Type::get", 0, NULL, {AIN_INT, -1, 0}},
        {"PlayerCard@0", 1, arg_str, {AIN_VOID, -1, 0}},
        {"PlayerCardCollection@Add", 1, arg_ref_card, {AIN_INT, -1, 0}},
        {"PlayerCardCollection@Erase", 1, arg_str, {AIN_VOID, -1, 0}},
        {"CharacterCollection@Add", 1, arg_str, {AIN_VOID, -1, 0}},
        {"Party@Unset", 1, arg_str, {AIN_VOID, -1, 0}},
        {"Party@RecalcStatus", 0, NULL, {AIN_VOID, -1, 0}},
    };
    static struct ain_variable globals[] = {
        {"g_playerCard", {AIN_STRUCT, 0, 0}},
        {"g_character", {AIN_STRUCT, 0, 0}},
        {"g_party", {AIN_STRUCT, 0, 0}},
    };
    static struct ain a = {3, globals, 3, structs, 9, funcs};
    ain = &a;

    /* 2. Build heap globals: g_playerCard with 10 organizations */
    heap[0].page = calloc(1, sizeof(struct page));
    heap[0].page->type = GLOBAL_PAGE;
    heap[0].page->nr_vars = 3;
    heap[0].page->values = calloc(3, sizeof(union vm_value));
    heap[0].ref = 1;

    heap[1].page = calloc(1, sizeof(struct page));
    heap[1].page->type = STRUCT_PAGE;
    heap[1].page->index = 0;
    heap[1].page->nr_vars = 1;
    heap[1].page->values = calloc(1, sizeof(union vm_value));
    heap[1].page->values[0].i = 4; /* m_org array */
    heap[1].ref = 1;
    heap[0].page->values[0].i = 1;

    heap[2].page = calloc(1, sizeof(struct page)); /* g_character */
    heap[2].page->type = STRUCT_PAGE;
    heap[2].ref = 1;
    heap[0].page->values[1].i = 2;

    heap[3].page = calloc(1, sizeof(struct page)); /* g_party */
    heap[3].page->type = STRUCT_PAGE;
    heap[3].ref = 1;
    heap[0].page->values[2].i = 3;

    heap[4].page = make_array_page(10); /* m_org[0..9] */
    heap[4].ref = 1;
    for (int oi = 0; oi < 10; oi++) {
        int oslot = 10 + oi;
        int cslot = 20 + oi;
        heap[oslot].page = calloc(1, sizeof(struct page));
        heap[oslot].page->type = STRUCT_PAGE;
        heap[oslot].page->index = 1;
        heap[oslot].page->nr_vars = 1;
        heap[oslot].page->values = calloc(1, sizeof(union vm_value));
        heap[oslot].page->values[0].i = cslot;
        heap[oslot].ref = 1;
        heap[cslot].page = make_array_page(0);
        heap[cslot].ref = 1;
        heap[4].page->values[oi].i = oslot;
    }

    /* Seed 1 already-owned card ("Lv42 Rance", m_count = 3) in org 1 + 1 foreign MOD card in org 7 */
    int owned1 = alloc_struct(2);
    heap[owned1].page->values[9].i = alloc_str_slot("Lv42 Rance");
    heap[owned1].page->values[6].i = 3;
    heap[owned1].page->values[3].i = 3;
    heap[owned1].page->values[0].i = 142;
    heap[owned1].page->values[1].i = 250;
    heap[owned1].page->values[12].i = 7;
    heap[20].page->values = realloc(heap[20].page->values, sizeof(union vm_value));
    heap[20].page->values[0].i = owned1;
    heap[20].page->nr_vars = 1;

    int foreign = alloc_struct(2);
    heap[foreign].page->values[9].i = alloc_str_slot("CustomModItem");
    heap[foreign].page->values[6].i = 1;
    heap[foreign].page->values[0].i = 99;
    heap[foreign].page->values[1].i = 88;
    heap[26].page->values = realloc(heap[26].page->values, sizeof(union vm_value));
    heap[26].page->values[0].i = foreign;
    heap[26].page->nr_vars = 1;

    /* 3. Build EX card table ("卡牌数据" GBK) with owned, unowned char, unowned item, mimic(org=0), dup */
    struct ex_field fields[11];
    memset(fields, 0, sizeof(fields));
    fields[0].type = EX_STRING; fields[0].name = make_string_local("Id");
    fields[1].type = EX_STRING;
    fields[2].type = EX_STRING;
    fields[3].type = EX_INT;
    fields[4].type = EX_INT;
    fields[5].type = EX_INT;
    fields[6].type = EX_INT;
    fields[7].type = EX_INT;
    fields[8].type = EX_INT;
    fields[9].type = EX_INT;
    fields[10].type = EX_INT;

    struct ex_value r0[11], r1[11], r2[11], r3[11], r4[11];
    memset(r0, 0, sizeof(r0)); memset(r1, 0, sizeof(r1)); memset(r2, 0, sizeof(r2));
    memset(r3, 0, sizeof(r3)); memset(r4, 0, sizeof(r4));
    r0[0].s = make_string_local("Lv42 Rance");    r0[1].s = make_string_local("Rance");  r0[3].i = 1; r0[8].i = 50;   r0[9].i = 42;   r0[10].i = 0;
    r1[0].s = make_string_local("Demon Rance");   r1[1].s = make_string_local("Rance");  r1[3].i = 8; r1[8].i = 1500; r1[9].i = 2000; r1[10].i = 5;
    r2[0].s = make_string_local("Chaos Sword");   r2[1].s = make_string_local("Chaos Sword"); r2[3].i = 1; r2[8].i = 0; r2[9].i = 300; r2[10].i = 10;
    r3[0].s = make_string_local("Mimic Ticket");  r3[1].s = make_string_local("Mimic");  r3[3].i = 0; r3[8].i = 0;    r3[9].i = 0;    r3[10].i = 88;
    r4[0].s = make_string_local("Demon Rance");   r4[1].s = make_string_local("Rance");  r4[3].i = 8; r4[8].i = 1500; r4[9].i = 2000; r4[10].i = 5; /* dup */
    struct ex_value *rows[5] = { r0, r1, r2, r3, r4 };
    struct ex_table tbl = { .nr_columns = 11, .fields = fields, .nr_rows = 5, .rows = rows };
    struct ex_block blk;
    memset(&blk, 0, sizeof(blk));
    blk.name = make_string_local("\xbf\xa8\xc5\xc6\xca\xfd\xbe\xdd");
    blk.val.type = EX_TABLE;
    blk.val.t = &tbl;
    struct ex ex_file = { .nr_blocks = 1, .blocks = &blk };
    g_test_ex = &ex_file;

    /* 4. Serialize initial state -> must include unowned + owned + foreign, exclude mimic + dup */
    cJSON *root = cJSON_CreateObject();
    vm_r10_populate_card_items(root);
    assert(strcmp(cJSON_GetObjectItem(root, "modItemKind")->valuestring, "card") == 0);
    cJSON *items = cJSON_GetObjectItem(root, "modItems");
    assert(cJSON_GetArraySize(items) == 4); /* 3 EX cards + 1 foreign MOD card */
    assert(find_card_json(items, "Mimic Ticket") == NULL);

    cJSON *j_lv42 = find_card_json(items, "Lv42 Rance");
    assert(j_lv42 != NULL);
    assert(cJSON_GetObjectItem(j_lv42, "count")->valueint == 1);
    assert(cJSON_GetObjectItem(j_lv42, "maxCount")->valueint == 1);
    assert(cJSON_IsFalse(cJSON_GetObjectItem(j_lv42, "stackable")));
    assert(strcmp(cJSON_GetObjectItem(j_lv42, "category")->valuestring, "card_char") == 0);
    assert(cJSON_GetObjectItem(j_lv42, "type")->valueint == 1);
    assert(cJSON_GetObjectItem(j_lv42, "atk")->valueint == 142); /* live atk */

    cJSON *j_demon = find_card_json(items, "Demon Rance");
    assert(j_demon != NULL);
    assert(cJSON_GetObjectItem(j_demon, "count")->valueint == 0); /* unowned! */
    assert(cJSON_IsFalse(cJSON_GetObjectItem(j_demon, "stackable")));
    assert(cJSON_GetObjectItem(j_demon, "type")->valueint == 8);
    assert(cJSON_GetObjectItem(j_demon, "atk")->valueint == 2000);
    assert(strcmp(cJSON_GetObjectItem(j_demon, "desc")->valuestring, "Rance") == 0);

    cJSON *j_sword = find_card_json(items, "Chaos Sword");
    assert(j_sword != NULL);
    assert(cJSON_GetObjectItem(j_sword, "count")->valueint == 0);
    assert(strcmp(cJSON_GetObjectItem(j_sword, "category")->valuestring, "card_item") == 0);
    assert(strcmp(cJSON_GetObjectItem(j_sword, "desc")->valuestring, "") == 0); /* same as id -> no dup */

    cJSON *j_mod = find_card_json(items, "CustomModItem");
    assert(j_mod != NULL);
    assert(cJSON_GetObjectItem(j_mod, "count")->valueint == 1);
    assert(strcmp(cJSON_GetObjectItem(j_mod, "category")->valuestring, "card_item") == 0);
    cJSON_Delete(root);

    /* 5. Unlock unowned card "Demon Rance" */
    cJSON *act1 = cJSON_Parse("{\"modItemEdit\":{\"id\":\"Demon Rance\",\"count\":1}}");
    vm_r10_apply_mod_item_edits(act1);
    cJSON_Delete(act1);
    assert(g_char_add_calls == 1);
    assert(strcmp(g_last_char_added, "Rance") == 0);
    assert(g_ctor_calls == 1);
    assert(g_pcc_add_calls == 1);
    assert(g_party_recalc_calls == 1);
    assert(heap[27].page->nr_vars == 1); /* org 8 -> index 7 -> heap[27] */
    int unlocked_slot = heap[27].page->values[0].i;
    assert(heap[unlocked_slot].ref == 1); /* exact refcount=1, no leak! */

    /* Re-serialize -> Demon Rance is now owned (count == 1) */
    root = cJSON_CreateObject();
    vm_r10_populate_card_items(root);
    assert(cJSON_GetObjectItem(find_card_json(cJSON_GetObjectItem(root, "modItems"), "Demon Rance"), "count")->valueint == 1);
    cJSON_Delete(root);

    /* 6. Unlocking an ALREADY owned card must be idempotent (never stack count or call Add again) */
    cJSON *act2 = cJSON_Parse("{\"modItemEdit\":{\"id\":\"7:Lv42 Rance\",\"count\":99}}");
    vm_r10_apply_mod_item_edits(act2);
    cJSON_Delete(act2);
    assert(g_pcc_add_calls == 1);
    assert(heap[owned1].page->values[6].i == 3); /* unchanged! */

    /* 7. Removing an owned card with m_count=3 unsets party, normalizes count to 1, calls Erase + RecalcStatus */
    cJSON *act3 = cJSON_Parse("{\"modItemEdit\":{\"id\":\"Lv42 Rance\",\"count\":0}}");
    vm_r10_apply_mod_item_edits(act3);
    cJSON_Delete(act3);
    assert(g_party_unset_calls == 1);
    assert(strcmp(g_last_party_unset, "Lv42 Rance") == 0);
    assert(g_pcc_erase_calls == 1);
    assert(g_party_recalc_calls == 2);
    assert(heap[20].page->nr_vars == 0);

    root = cJSON_CreateObject();
    vm_r10_populate_card_items(root);
    assert(cJSON_GetObjectItem(find_card_json(cJSON_GetObjectItem(root, "modItems"), "Lv42 Rance"), "count")->valueint == 0);
    cJSON_Delete(root);

    /* 8. Invalid org_id == 0 guard: never calls PlayerCardCollection@Add out-of-bounds */
    g_org_override = 0;
    cJSON *act4 = cJSON_Parse("{\"modItemEdit\":{\"id\":\"Chaos Sword\",\"count\":1}}");
    vm_r10_apply_mod_item_edits(act4);
    cJSON_Delete(act4);
    assert(g_pcc_add_calls == 1); /* skipped safely! */
    g_org_override = -1;

    vm_r10_free_card_meta();
    printf("ALL_R10_CARD_UNLOCK_TESTS_PASSED\n");
    return 0;
}
'''
        )

        out = compile_and_run_c(
            harness,
            extra_sources=[ROOT / "src" / "cJSON.c"],
        )
        self.assertEqual(out, "ALL_R10_CARD_UNLOCK_TESTS_PASSED")

    def test_cross_platform_card_unlock_ui_contracts(self):
        # None of the 7 platforms should label Rance 10 card picker as "(Owned)" / "（已拥有）" anymore.
        ui_files = [
            "project/app/src/main/java/io/github/kichikuou/xsystem4/FloatingModifierOverlay.kt",
            "ohos/entry/src/main/ets/overlay/ModifierPanel.ets",
            "ios/App/ModifierView.swift",
            "ios/App/zh-Hans.lproj/Localizable.strings",
            "ios/App/en.lproj/Localizable.strings",
            "ios/App/ja.lproj/Localizable.strings",
            "macos/Shared/ModifierView.swift",
            "windows/AliceHub.WinUI/RuntimeControlWindow.xaml.cs",
            "linux-desktop/qml/pages/RuntimePage.qml",
            "cmake/switch/hub/runtime_menu_system4.c",
            "web/js/i18n.js",
            "web/js/app.js",
        ]
        for rel in ui_files:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("自选卡牌（已拥有）", text, f"Stale owned-only label remains in {rel}")
            self.assertNotIn("Card Picker (Owned)", text, f"Stale owned-only label remains in {rel}")
            self.assertNotIn("カード選択（所持済）", text, f"Stale owned-only label remains in {rel}")

        # Verify every UI supports Unowned filter + Unlock action for card mode
        for rel in [
            "project/app/src/main/java/io/github/kichikuou/xsystem4/FloatingModifierOverlay.kt",
            "ohos/entry/src/main/ets/overlay/ModifierPanel.ets",
            "ios/App/ModifierView.swift",
            "macos/Shared/ModifierView.swift",
            "windows/AliceHub.WinUI/RuntimeControlWindow.xaml.cs",
            "linux-desktop/qml/pages/RuntimePage.qml",
            "cmake/switch/hub/runtime_menu_system4.c",
        ]:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("未拥有", text, f"Missing Unowned card filter/status in {rel}")
            self.assertIn("解锁", text, f"Missing Unlock card action in {rel}")

        for rel in [
            "project/app/src/main/java/io/github/kichikuou/xsystem4/FloatingModifierOverlay.kt",
            "ohos/entry/src/main/ets/overlay/ModifierPanel.ets",
            "ios/App/ModifierGamePanels.swift",
            "windows/AliceHub.WinUI/RuntimeControlWindow.xaml.cs",
            "linux-desktop/qml/pages/RuntimePage.qml",
            "cmake/switch/hub/runtime_menu_system4.c",
        ]:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("card_item", text, f"Missing card_item category support in {rel}")

        web_i18n = (REPO_ROOT / "web/js/i18n.js").read_text(encoding="utf-8")
        self.assertIn("'mod.cardUnowned': '未拥有'", web_i18n)
        self.assertIn("'mod.cardUnlock': '解锁'", web_i18n)
        web_app = (REPO_ROOT / "web/js/app.js").read_text(encoding="utf-8")
        self.assertIn("cat:card_item", web_app)
        self.assertIn("'unowned'", web_app)

        # Verify handheld menu supports > 1134 cards
        handheld = (REPO_ROOT / "cmake/switch/hub/runtime_menu_system4.c").read_text(encoding="utf-8")
        self.assertIn("#define SR_MENU_MAX_ITEMS 4096", handheld)


if __name__ == "__main__":
    unittest.main()
