#!/usr/bin/env python3
"""Regression tests for Daiteikoku / Yoru ga Kuru HUD refresh, ReignEngine Fresnel/tex11, and AliceLogo.Run."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_modifier_injected_key_regressions import extract_function

REPO_ROOT = Path(__file__).resolve().parents[3]
XSYS4 = REPO_ROOT / "xsystem4"


def _compile_and_run(c_src: str, extra_sources=None, extra_flags=None, args=None) -> str:
    cc = shutil.which("cc") or shutil.which("gcc")
    assert cc, "C compiler required"
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        src = tmp / "test.c"
        exe = tmp / "test_bin"
        src.write_text(c_src, encoding="utf-8")
        cmd = [
            cc,
            "-std=c11",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror=implicit-function-declaration",
            "-Wno-unused-parameter",
            "-Wno-unused-function",
            "-Wno-sign-compare",
            "-D_DEFAULT_SOURCE",
            f"-I{XSYS4 / 'include'}",
            f"-I{XSYS4 / 'src'}",
            f"-I{XSYS4 / 'subprojects' / 'libsys4' / 'include'}",
            str(src),
            *[str(p) for p in (extra_sources or [])],
            *(extra_flags or []),
            *(["-framework", "CoreFoundation"] if sys.platform == "darwin" else []),
            "-lm",
            "-o",
            str(exe),
        ]
        res_c = subprocess.run(cmd, capture_output=True, text=True)
        if res_c.returncode != 0:
            raise AssertionError(f"Compile failed:\n{res_c.stderr}")
        res_r = subprocess.run([str(exe), *(args or [])], capture_output=True, text=True)
        if res_r.returncode != 0:
            raise AssertionError(f"Run failed ({res_r.returncode}):\nstdout:\n{res_r.stdout}\nstderr:\n{res_r.stderr}")
        return res_r.stdout


class HudReignAliceLogoRegressionsTest(unittest.TestCase):
    def test_daiteikoku_and_yorugakuru_hud_refresh(self):
        dt_refresh = extract_function("src/modifier_extra.inc", "ex_dt_refresh_status_bar")
        dt_locks = extract_function("src/modifier_extra.inc", "ex_dt_locks")
        dt_action = extract_function("src/modifier_extra.inc", "ex_dt_action")
        yk_full_hp = extract_function("src/modifier_extra.inc", "ex_yk_full_hp")
        yk_fill_hp = extract_function("src/modifier_extra.inc", "ex_yk_fill_hp")
        yk_refresh = extract_function("src/modifier_extra.inc", "ex_yk_refresh_hud")
        yk_locks = extract_function("src/modifier_extra.inc", "ex_yk_locks")
        yk_action = extract_function("src/modifier_extra.inc", "ex_yk_action")

        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"

#define YK_MAX_HPMAX 9999
#define YK_MAX_STAT  999
enum { AIN_INT = 10 };
enum { STRUCT_PAGE = 1, ARRAY_PAGE = 2 };
union vm_value { int32_t i; float f; };
struct page { int type; int nr_vars; int struct_id; union vm_value values[16]; };
struct ain_function { const char *name; int nr_args; struct { int data; } return_type; };
struct ain { int nr_functions; struct ain_function functions[16]; };

static struct ain g_ain = {
    .nr_functions = 8,
    .functions = {
        { "StatusBar@countNum", 0 },
        { "Number@countVal", 1 },
        { "L_StatusFace::UpdateAll", 0 },
        { "C_StatusFaceSet@UpdateAll", 0 },
        { "C_StatusFaceCell@UpdateAll", 0 },
        { "C_SceneTrainingView@SetNumMoney", 1 },
        { "Admiral@setLevel", 1 },
        { "dummy", 0 },
    }
};
static struct ain *ain = &g_ain;

enum {
    SLOT_CTX = 1,
    SLOT_APP = 2,
    SLOT_MAP = 3,
    SLOT_SB_MAP = 4,
    SLOT_NUMS = 5,
    SLOT_NUM0 = 6,
    SLOT_NUM1 = 7,
    SLOT_NUM2 = 8,
    SLOT_DEV = 9,
    SLOT_SB_DEV = 10,
    SLOT_YK_ABS = 11,
    SLOT_YK_AB0 = 12,
    SLOT_YK_FACE = 13,
    SLOT_YK_TR = 14,
    SLOT_YK_TRVIEW = 15,
};
static struct page pages[32];
static bool g_app_running = true;
static bool g_yk_face_live = true;
static bool g_yk_tr_running = true;
static int g_blocked_fno = -1;
static int32_t stack_ptr = 10;
static int call_stack_ptr = 1;
static bool dg_callbegin_pending = false;

static int countnum_calls = 0;
static int countnum_slots[8];
static int yk_face_calls = 0;
static int yk_face_dg_was_cleared = 0;
static int yk_money_calls = 0;
static int yk_money_slot = 0;
static int yk_money_val = 0;

static struct {
    bool yk_casual_active;
    int32_t yk_orig_rate, yk_orig_recover, yk_orig_expand;
} ex_sticky_locks;

#define DT_ADMIRAL_OWN 1

static int ain_get_function(struct ain *a, const char *name) {
    for (int i = 0; i < a->nr_functions; i++)
        if (strcmp(a->functions[i].name, name) == 0)
            return i;
    return -1;
}
static bool vm_callstack_has_fno(int fno) { return fno == g_blocked_fno; }
static struct page *vm_safe_get_page(int slot) {
    return (slot > 0 && slot < 32 && pages[slot].type != 0) ? &pages[slot] : NULL;
}
static struct page *vm_get_global_page(const char *name1, const char *name2) {
    if (strcmp(name1, "context") == 0) return &pages[SLOT_CTX];
    if (strcmp(name1, "LAbility::m_pAbilities") == 0) return &pages[SLOT_YK_ABS];
    if (strcmp(name1, "L_StatusFace::m_pStatusFace") == 0) return g_yk_face_live ? &pages[SLOT_YK_FACE] : NULL;
    return NULL;
}
static struct page *ex_running_object(char *method) {
    if (strcmp(method, "App@run") == 0) return g_app_running ? &pages[SLOT_APP] : NULL;
    if (strcmp(method, "C_SceneTraining@Run") == 0) return g_yk_tr_running ? &pages[SLOT_YK_TR] : NULL;
    return NULL;
}
static int field_idx(const struct page *p, const char *name) {
    if (!p || !name) return -1;
    if (p == &pages[SLOT_CTX]) {
        if (!strcmp(name, "resource")) return 0;
        if (!strcmp(name, "technology")) return 1;
        if (!strcmp(name, "admiral")) return 2;
        if (!strcmp(name, "ship")) return 3;
    } else if (p == &pages[SLOT_APP]) {
        if (!strcmp(name, "map_")) return 0;
        if (!strcmp(name, "armament_")) return 1;
        if (!strcmp(name, "develop_")) return 2;
    } else if (p == &pages[SLOT_MAP]) {
        if (!strcmp(name, "statusBar_")) return 0;
    } else if (p == &pages[SLOT_DEV]) {
        if (!strcmp(name, "stb_")) return 0;
    } else if (p == &pages[SLOT_SB_MAP] || p == &pages[SLOT_SB_DEV]) {
        if (!strcmp(name, "num_")) return 0;
    } else if (p == &pages[SLOT_YK_AB0]) {
        if (!strcmp(name, "money")) return 0;
        if (!strcmp(name, "hp")) return 1;
        if (!strcmp(name, "hp_max")) return 2;
        if (!strcmp(name, "level")) return 3;
        if (!strcmp(name, "m_nPoison")) return 4;
        if (!strcmp(name, "m_nDown")) return 5;
        if (!strcmp(name, "m_nParalysis")) return 6;
        if (!strcmp(name, "m_nSleep")) return 7;
        if (!strcmp(name, "m_nBound")) return 8;
        if (!strcmp(name, "m_nConfusion")) return 9;
    } else if (p == &pages[SLOT_YK_TR]) {
        if (!strcmp(name, "m_TraingingView")) return 0;
    }
    return -1;
}
static union vm_value *vm_get_struct_member(struct page *p, const char *n1, const char *n2) {
    int idx = field_idx(p, n1);
    if (idx < 0 && n2) idx = field_idx(p, n2);
    return idx >= 0 ? &p->values[idx] : NULL;
}
static int32_t vm_get_field_int(struct page *p, const char *n1, const char *n2, int32_t def) {
    union vm_value *v = vm_get_struct_member(p, n1, n2);
    return v ? v->i : def;
}
static void vm_set_field_int(struct page *p, const char *n1, const char *n2, int32_t val) {
    union vm_value *v = vm_get_struct_member(p, n1, n2);
    if (v) v->i = val;
}
static struct page *vm_get_field_page(struct page *p, const char *n1, const char *n2) {
    union vm_value *v = vm_get_struct_member(p, n1, n2);
    return v ? vm_safe_get_page(v->i) : NULL;
}
static int vm_dd_array_len(struct page *arr) { return (arr && arr->type == ARRAY_PAGE) ? arr->nr_vars : 0; }
static int vm_dd_array_elem_slot(struct page *arr, int i) { return (arr && i >= 0 && i < arr->nr_vars) ? arr->values[i].i : 0; }
static int vm_dd_clamp(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }
static bool ex_json_int(cJSON *obj, const char *key, int32_t *out) {
    cJSON *it = cJSON_GetObjectItemCaseSensitive(obj, key);
    if (!it || !cJSON_IsNumber(it)) return false;
    *out = (int32_t)it->valuedouble;
    return true;
}
static bool ex_json_cheat_is(cJSON *obj, const char *name) {
    cJSON *it = cJSON_GetObjectItemCaseSensitive(obj, "cheat");
    return it && cJSON_IsString(it) && strcmp(it->valuestring, name) == 0;
}
static int32_t ex_get_global_int(const char *n1, const char *n2, int32_t def) { return def; }
static void ex_set_global_int(const char *n1, const char *n2, int32_t v) {}
static int32_t ex_dt_max_atk(struct page *p) { return 0; }
static void ex_dt_set_level(int slot, int32_t lv) {}
static void ex_dt_fix_peace(struct page *ctx, bool fill) {}
static void ex_arr_int_set(struct page *arr, int idx, int32_t v) {}
static void vm_mod_discard_return(int fno, int32_t saved_sp) { stack_ptr = saved_sp; }
static void vm_call(int fno, int struct_slot) {
    if (fno == 2) {
        yk_face_calls++;
        yk_face_dg_was_cleared = !dg_callbegin_pending;
    }
}
static void vm_dd_call_void_0(int fno, int struct_slot) {
    if (fno == 0 && countnum_calls < 8)
        countnum_slots[countnum_calls++] = struct_slot;
}
static int32_t vm_dd_call_int_0(int fno, int struct_slot, int32_t def) {
    (void)fno;
    (void)struct_slot;
    return def;
}
static void vm_dd_call_void_1i(int fno, int struct_slot, int32_t arg0) {
    if (fno == 5) {
        yk_money_calls++;
        yk_money_slot = struct_slot;
        yk_money_val = arg0;
    }
}

""" + "\n\n".join([dt_refresh, dt_locks, dt_action, yk_full_hp, yk_fill_hp, yk_refresh, yk_locks, yk_action]) + r"""

int main(void) {
    // Set up Daiteikoku pages: App with active map_ (statusBar_) and develop_ (stb_)
    pages[SLOT_CTX] = (struct page){ .type = STRUCT_PAGE, .nr_vars = 4 };
    pages[SLOT_CTX].values[0].i = 100;
    pages[SLOT_CTX].values[1].i = 50;
    pages[SLOT_APP] = (struct page){ .type = STRUCT_PAGE, .nr_vars = 3 };
    pages[SLOT_APP].values[0].i = SLOT_MAP;
    pages[SLOT_APP].values[1].i = 0;
    pages[SLOT_APP].values[2].i = SLOT_DEV;
    pages[SLOT_MAP] = (struct page){ .type = STRUCT_PAGE, .nr_vars = 1, .values = {{ .i = SLOT_SB_MAP }} };
    pages[SLOT_DEV] = (struct page){ .type = STRUCT_PAGE, .nr_vars = 1, .values = {{ .i = SLOT_SB_DEV }} };
    pages[SLOT_SB_MAP] = (struct page){ .type = STRUCT_PAGE, .nr_vars = 1, .values = {{ .i = SLOT_NUMS }} };
    pages[SLOT_SB_DEV] = (struct page){ .type = STRUCT_PAGE, .nr_vars = 1, .values = {{ .i = SLOT_NUMS }} };
    pages[SLOT_NUMS] = (struct page){ .type = ARRAY_PAGE, .nr_vars = 3, .values = {{ .i = SLOT_NUM0 }, { .i = SLOT_NUM1 }, { .i = SLOT_NUM2 }} };
    pages[SLOT_NUM0].type = STRUCT_PAGE;
    pages[SLOT_NUM1].type = STRUCT_PAGE;
    pages[SLOT_NUM2].type = STRUCT_PAGE;

    // 1. Daiteikoku action refreshes both active status bars immediately
    cJSON *a1 = cJSON_Parse("{\"resource\": 5000}");
    ex_dt_action(a1);
    cJSON_Delete(a1);
    assert(pages[SLOT_CTX].values[0].i == 5000);
    assert(countnum_calls == 2 && countnum_slots[0] == SLOT_SB_MAP && countnum_slots[1] == SLOT_SB_DEV);

    // 2. Daiteikoku lock tick refreshes once when raising to 999999, NOT on subsequent no-op tick!
    countnum_calls = 0;
    ex_dt_locks(1 << 0);
    assert(pages[SLOT_CTX].values[0].i == 999999);
    assert(countnum_calls == 2);
    countnum_calls = 0;
    ex_dt_locks(1 << 0);
    assert(countnum_calls == 0);

    // 3. Reentrancy guard prevents recursive StatusBar@countNum call
    g_blocked_fno = 0;
    cJSON *a2 = cJSON_Parse("{\"technology\": 777}");
    ex_dt_action(a2);
    cJSON_Delete(a2);
    assert(countnum_calls == 0);
    g_blocked_fno = -1;

    // 4. Yoru ga Kuru! setup
    pages[SLOT_YK_ABS] = (struct page){ .type = ARRAY_PAGE, .nr_vars = 1, .values = {{ .i = SLOT_YK_AB0 }} };
    pages[SLOT_YK_AB0] = (struct page){ .type = STRUCT_PAGE, .nr_vars = 10 };
    pages[SLOT_YK_AB0].values[0].i = 500;  // money
    pages[SLOT_YK_AB0].values[1].i = 20;   // hp
    pages[SLOT_YK_AB0].values[2].i = 100;  // hp_max
    pages[SLOT_YK_AB0].values[3].i = 5;    // level
    pages[SLOT_YK_AB0].values[4].i = 1;    // m_nPoison
    pages[SLOT_YK_FACE] = (struct page){ .type = STRUCT_PAGE, .nr_vars = 1 };
    pages[SLOT_YK_TR] = (struct page){ .type = STRUCT_PAGE, .nr_vars = 1, .values = {{ .i = SLOT_YK_TRVIEW }} };
    pages[SLOT_YK_TRVIEW] = (struct page){ .type = STRUCT_PAGE, .nr_vars = 1 };

    // Editing HP + gold refreshes sidebar (clearing & restoring dg_callbegin_pending) + training money!
    dg_callbegin_pending = true;
    cJSON *y1 = cJSON_Parse("{\"gold\": 12345, \"exCharEdit\": {\"target\": 0, \"hp\": 88, \"lv\": 12}}");
    ex_yk_action(y1);
    cJSON_Delete(y1);
    assert(dg_callbegin_pending == true);
    assert(yk_face_calls == 1 && yk_face_dg_was_cleared == 1);
    assert(yk_money_calls == 1 && yk_money_slot == SLOT_YK_TRVIEW && yk_money_val == 12345);

    // Locks heal HP + clear poison once, and subsequent no-op lock tick does NOT re-call UpdateAll
    yk_face_calls = 0; yk_money_calls = 0;
    ex_yk_locks((1 << 1) | (1 << 2), false);
    assert(pages[SLOT_YK_AB0].values[1].i == 100 && pages[SLOT_YK_AB0].values[4].i == 0);
    assert(yk_face_calls == 1 && yk_money_calls == 0);
    yk_face_calls = 0;
    ex_yk_locks((1 << 1) | (1 << 2), false);
    assert(yk_face_calls == 0);

    // When m_pStatusFace is NULL, UpdateAll is skipped cleanly
    g_yk_face_live = false;
    cJSON *y2 = cJSON_Parse("{\"exCharEdit\": {\"target\": 0, \"hp\": 50}}");
    ex_yk_action(y2);
    cJSON_Delete(y2);
    assert(yk_face_calls == 0);

    puts("HUD_REFRESH_OK");
    return 0;
}
"""
        out = _compile_and_run(
            harness,
            extra_sources=[XSYS4 / "src" / "cJSON.c"],
        )
        self.assertIn("HUD_REFRESH_OK", out)

    def test_reign_fresnel_and_texture_type_11(self):
        parse_tex = extract_function("src/3d/parser.c", "parse_textures")
        reign_hll = (XSYS4 / "src" / "hll" / "ReignEngine.c").read_text(encoding="utf-8")
        fn_set_spec = extract_function("src/hll/ReignEngine.c", "ReignEngine_SetInstanceSpecularReflectRate")
        fn_set_fres = extract_function("src/hll/ReignEngine.c", "ReignEngine_SetInstanceFresnelReflectRate")
        fn_get_spec = extract_function("src/hll/ReignEngine.c", "ReignEngine_GetInstanceSpecularReflectRate")
        fn_get_fres = extract_function("src/hll/ReignEngine.c", "ReignEngine_GetInstanceFresnelReflectRate")

        # Verify reign.f.glsl declares fresnel_reflect_rate cleanly without pow() on Fresnel
        frag = (XSYS4 / "shaders" / "reign.f.glsl").read_text(encoding="utf-8")
        self.assertIn("uniform float fresnel_reflect_rate;", frag)
        self.assertIn("fresnel_term * fresnel_reflect_rate", frag)
        self.assertIn("HLL_EXPORT(GetInstanceFresnelReflectRate, ReignEngine_GetInstanceFresnelReflectRate)", reign_hll)
        self.assertIn("HLL_EXPORT(GetInstanceSpecularReflectRate, ReignEngine_GetInstanceSpecularReflectRate)", reign_hll)
        save_c = (XSYS4 / "src" / "parts" / "save.c").read_text(encoding="utf-8")
        reign_c = (XSYS4 / "src" / "3d" / "reign.c").read_text(encoding="utf-8")
        self.assertIn("#define CURRENT_SAVE_VERSION 44", save_c)
        self.assertIn("RE_plugin_load(p, r, version);", save_c)
        self.assertIn("iarray_write_float(w, inst->specular_reflect_rate);", reign_c)
        self.assertIn("iarray_write_float(w, inst->fresnel_reflect_rate);", reign_c)
        self.assertIn("float spec_reflect = version >= 44 ? iarray_read_float(r) : 1.0f;", reign_c)
        self.assertIn("float fresnel_reflect = version >= 44 ? iarray_read_float(r) : 0.0f;", reign_c)

        harness = r"""
#include <assert.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "system4/buffer.h"

typedef float vec2[2];
static inline void glm_vec2_one(vec2 v) { v[0] = 1.0f; v[1] = 1.0f; }
static inline void glm_vec2_copy(vec2 a, vec2 dest) { dest[0] = a[0]; dest[1] = a[1]; }

enum pol_texture_type {
    COLOR_MAP = 1,
    SPECULAR_MAP = 4,
    ALPHA_MAP = 6,
    LIGHT_MAP = 7,
    NORMAL_MAP = 8,
    REFLECTION_MAP = 9,
    REFRACTION_MAP = 10,
    DISPLACEMENT_MAP = 11,
    MAX_TEXTURE_TYPE
};
struct pol_material {
    char *name;
    uint32_t flags;
    char *textures[MAX_TEXTURE_TYPE];
    vec2 uv_tiling;
};
struct RE_instance {
    float specular_reflect_rate;
    float fresnel_reflect_rate;
};
static struct RE_instance g_inst = { .specular_reflect_rate = 1.0f, .fresnel_reflect_rate = 0.0f };
static struct RE_instance *get_instance(int plugin, int inst) {
    return (plugin == 1 && inst == 2) ? &g_inst : NULL;
}
static int warning_count = 0;
#define WARNING(...) do { warning_count++; } while (0)
static char *read_cstring(struct buffer *r) {
    const char *s = (const char *)buffer_data(r);
    size_t len = strlen(s);
    buffer_skip(r, len + 1);
    return strdup(s);
}
""" + "\n\n".join([parse_tex, fn_set_spec, fn_set_fres, fn_get_spec, fn_get_fres]) + r"""

int main(void) {
    // 1. Parse POL v3 material with COLOR_MAP(1), REFLECTION_MAP(9), REFRACTION_MAP(10), DISPLACEMENT_MAP(11) -> 0 warnings!
    struct buffer w;
    buffer_init(&w, NULL, 0);
    buffer_write_int32(&w, 4);
    const char *names[4] = { "col.dds", "refl.dds", "refr.dds", "disp.dds" };
    int types[4] = { 1, 9, 10, 11 };
    for (int i = 0; i < 4; i++) {
        buffer_write_bytes(&w, (const uint8_t *)names[i], strlen(names[i]) + 1);
        buffer_write_int32(&w, types[i]);
        buffer_write_float(&w, 2.0f);
        buffer_write_float(&w, 3.0f);
    }
    struct buffer r;
    buffer_init(&r, w.buf, w.index);
    struct pol_material m = {0};
    parse_textures(&r, 3, &m);
    assert(warning_count == 0);
    assert(m.textures[COLOR_MAP] && strcmp(m.textures[COLOR_MAP], "col.dds") == 0);
    assert(m.textures[DISPLACEMENT_MAP] && strcmp(m.textures[DISPLACEMENT_MAP], "disp.dds") == 0);
    assert(fabsf(m.uv_tiling[0] - 2.0f) < 1e-5f && fabsf(m.uv_tiling[1] - 3.0f) < 1e-5f);
    for (int i = 0; i < MAX_TEXTURE_TYPE; i++) free(m.textures[i]);
    free(w.buf);

    // 2. Truly out-of-range texture type (12) still warns
    buffer_init(&w, NULL, 0);
    buffer_write_int32(&w, 1);
    buffer_write_bytes(&w, (const uint8_t *)"bad.dds", 8);
    buffer_write_int32(&w, 12);
    buffer_write_float(&w, 1.0f);
    buffer_write_float(&w, 1.0f);
    buffer_init(&r, w.buf, w.index);
    memset(&m, 0, sizeof(m));
    parse_textures(&r, 3, &m);
    assert(warning_count == 1);
    free(w.buf);

    // 3. Set/Get SpecularReflectRate & FresnelReflectRate
    assert(fabsf(ReignEngine_GetInstanceSpecularReflectRate(1, 2) - 1.0f) < 1e-6f);
    assert(fabsf(ReignEngine_GetInstanceFresnelReflectRate(1, 2) - 0.0f) < 1e-6f);
    assert(ReignEngine_SetInstanceSpecularReflectRate(1, 2, 0.25f));
    assert(ReignEngine_SetInstanceFresnelReflectRate(1, 2, 0.25f));
    assert(fabsf(ReignEngine_GetInstanceSpecularReflectRate(1, 2) - 0.25f) < 1e-6f);
    assert(fabsf(ReignEngine_GetInstanceFresnelReflectRate(1, 2) - 0.25f) < 1e-6f);
    assert(!ReignEngine_SetInstanceFresnelReflectRate(1, 99, 0.5f));
    assert(fabsf(ReignEngine_GetInstanceFresnelReflectRate(1, 99) - 0.0f) < 1e-6f);

    puts("REIGN_FRESNEL_TEX11_OK");
    return 0;
}
"""
        out = _compile_and_run(
            harness,
            extra_sources=[
                XSYS4 / "subprojects" / "libsys4" / "src" / "buffer.c",
                XSYS4 / "subprojects" / "libsys4" / "src" / "file.c",
                XSYS4 / "subprojects" / "libsys4" / "src" / "system.c",
                XSYS4 / "subprojects" / "libsys4" / "src" / "string.c",
                XSYS4 / "subprojects" / "libsys4" / "src" / "utfsjis.c",
            ],
        )
        self.assertIn("REIGN_FRESNEL_TEX11_OK", out)

    def test_alicelogo_run_animation_skip_and_cleanup(self):
        sdl_cflags = subprocess.check_output(["pkg-config", "--cflags", "sdl2"], text=True).split()
        harness = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <SDL.h>
#include "system4.h"
#include "system4/alk.h"
#include "system4/archive.h"
#include "system4/cg.h"
#include "audio.h"
#include "gfx/gfx.h"
#include "input.h"
#include "vm.h"
#include "xsystem4.h"
#include "hll/hll.h"

static bool g_alk_exists = true;
static uint32_t g_ticks = 0;
static int g_swaps = 0;
static int g_fills = 0;
static int g_tex_live = 0;
static int g_tex_created = 0;
static int g_next_tex = 1;
static int g_skip_at_tick = -1;
static bool g_force_quit = false;
static bool g_wav_played = false;
static bool g_wav_stopped = false;
static Texture g_screen = { .handle = 999, .w = 800, .h = 600 };

char *gamedir_path_icase(const char *name) {
    return g_alk_exists ? strdup(name) : NULL;
}
static void mock_ar_free(struct archive *ar) { free(ar); }
static struct archive_ops mock_ar_ops = { .free = mock_ar_free };
struct alk_archive *alk_open(const char *path, int flags, int *error) {
    struct alk_archive *a = calloc(1, sizeof(*a));
    a->ar.ops = &mock_ar_ops;
    a->nr_files = 46;
    return a;
}
struct cg *cg_load(struct archive *ar, int no) {
    if (no < 0 || no >= 46) return NULL;
    struct cg *cg = calloc(1, sizeof(*cg));
    cg->metrics.w = (no >= 8 && no <= 15) ? 80 : 640;
    cg->metrics.h = (no >= 8 && no <= 15) ? 80 : 480;
    cg->pixels = calloc(4, 1);
    return cg;
}
void cg_free(struct cg *cg) { if (cg) { free(cg->pixels); free(cg); } }
void gfx_init_texture_with_cg(Texture *t, struct cg *cg) {
    t->handle = g_next_tex++;
    t->w = cg->metrics.w;
    t->h = cg->metrics.h;
    g_tex_live++;
    g_tex_created++;
}
void gfx_texture_set_backup_priority(Texture *t, enum gfx_texture_backup_priority p) {}
void gfx_delete_texture(Texture *t) {
    if (t && t->handle) {
        t->handle = 0;
        g_tex_live--;
    }
}
Texture *gfx_main_surface(void) { return &g_screen; }
void gfx_copy_stretch(Texture *d, int dx, int dy, int dw, int dh, Texture *s, int sx, int sy, int sw, int sh) {}
void gfx_copy_stretch_blend(Texture *d, int dx, int dy, int dw, int dh, Texture *s, int sx, int sy, int sw, int sh, int a) {}
void gfx_copy_stretch_blend_amap_alpha(Texture *d, int dx, int dy, int dw, int dh, Texture *s, int sx, int sy, int sw, int sh, int a) {}
void gfx_fill(Texture *d, int x, int y, int w, int h, int r, int g, int b) { g_fills++; }
void gfx_fill_alpha_color(Texture *d, int x, int y, int w, int h, int r, int g, int b, int a) {}
void gfx_swap(void) { g_swaps++; }
void audio_update(void) {}
void handle_events(void) {}
bool vm_reset_requested(void) { return false; }
bool input_is_force_quit_requested(void) { return g_force_quit; }
bool key_is_down(enum sact_keycode key) {
    return (g_skip_at_tick >= 0 && g_ticks >= (uint32_t)g_skip_at_tick && key == VK_LBUTTON);
}
void vm_sleep(int ms) { g_ticks += (uint32_t)ms; }
Uint32 SDL_GetTicks(void) { return g_ticks; }
bool wav_exists(int no) { return no == 77; }
int wav_get_unused_channel(void) { return 3; }
int wav_prepare(int id, int no) { return id == 3 && no == 77; }
int wav_set_loop_count(int id, int c) { return 1; }
int wav_play(int id) { g_wav_played = true; return 1; }
int wav_stop(int id) { g_wav_stopped = true; return 1; }
int wav_unprepare(int id) { return 1; }

#include "hll/AliceLogo.c"

int main(void) {
    // 1. Missing AliceLogo.alk -> clean no-op
    g_alk_exists = false;
    assert(AliceLogo_Init(NULL) == 1);
    AliceLogo_Run(0, 0);
    assert(g_swaps == 0 && g_tex_live == 0);

    // 2. Full Spring animation with wave -> runs ~2800ms, plays/stops wave, frees all textures
    g_alk_exists = true;
    AliceLogo_SetWaveNum(0, 77);
    AliceLogo_Run(1, 0);
    assert(g_swaps >= 100);
    assert(g_fills >= 1);
    assert(g_tex_live == 0 && g_tex_created >= 10);
    assert(g_wav_played && g_wav_stopped);

    // 3. Summer / Autumn / Winter seasons all run and free every texture
    for (int s = 2; s <= 4; s++) {
        g_swaps = 0;
        AliceLogo_Run(s, 0);
        assert(g_swaps >= 100 && g_tex_live == 0);
    }

    // 4. Early skip exits promptly and cleans up
    g_swaps = 0; g_ticks = 0; g_skip_at_tick = 160;
    AliceLogo_Run(1, 0);
    assert(g_swaps > 0 && g_swaps < 30 && g_tex_live == 0);

    // 5. loop_flag=1 runs past 2800ms until skipped
    g_swaps = 0; g_ticks = 0; g_skip_at_tick = 3200;
    AliceLogo_Run(1, 1);
    assert(g_ticks >= 3200 && g_tex_live == 0);

    puts("ALICELOGO_OK");
    return 0;
}
"""
        out = _compile_and_run(harness, extra_flags=sdl_cflags)
        self.assertIn("ALICELOGO_OK", out)


if __name__ == "__main__":
    unittest.main()
