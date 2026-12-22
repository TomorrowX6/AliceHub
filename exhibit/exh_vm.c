#include "exh_vm.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define REGS 10000
#define SHARED_AT 1000000   /* L15 is written as system register 1000015 */
#define SREGS 64        /* system registers are few and far apart, so they are kept as pairs */
#define FILES 8
#define NAME 64
#define TEXT 8192
#define CALLS 64
#define SPINS 200000    /* flow commands in a row without anything to show: the scenario is stuck */

enum { OP_BLOCK = 5, OP_REG = 6, OP_SREG = 8, OP_SCENARIO = 17, OP_GOTO = 20, OP_CALL = 22, OP_RETURN = 23,
       OP_EXIT = 24, OP_LABEL = 47, OP_EXIT2 = 140 };

struct file { char name[NAME]; exh_rld rld; int used; };
struct call { int pc, block; };

struct exh_vm {
    uint8_t key[EXH_KEY_SIZE];
    uint32_t seed;
    int32_t reg[REGS];
    struct { int n; int32_t v; } sreg[SREGS];
    int n_sreg;
    int32_t shared[EXH_SHARED];
    char name[NAME];                    /* scenario now running */
    char wanted[NAME];
    struct file files[FILES];           /* [0] is the scenario, the rest are linked files, kept for the next scenario */
    int order[FILES], n_order;          /* files whose records make up the program */
    char links[260];
    int loading, broken;
    int pc, last, block;
    struct call calls[CALLS];
    int n_calls;
    char error[160];
    /* the command handed out */
    exh_cmd out;
    int32_t ints[256];
    const char *strs[16];
    char text[TEXT];
};

/* ---- small helpers for CP932 text ---- */

static int lead(char c) { unsigned char u = (unsigned char)c; return (u >= 0x81 && u <= 0x9f) || (u >= 0xe0 && u <= 0xfc); }

/* Next `sep` that is not the second byte of a character, or the end of the text. */
static const char *upto(const char *s, char sep) {
    while (*s && *s != sep) s += lead(*s) && s[1] ? 2 : 1;
    return s;
}

/* Copies field n of "a,b,c" without surrounding spaces. 0 when there is no such field. */
static int field(const char *s, int n, char sep, char *out, size_t size) {
    out[0] = 0;
    for (; n > 0; n--) { s = upto(s, sep); if (!*s) return 0; s++; }
    const char *e = upto(s, sep);
    while (s < e && (*s == ' ' || *s == '\t' || *s == '\r' || *s == '\n')) s++;
    while (e > s && (e[-1] == ' ' || e[-1] == '\t' || e[-1] == '\r' || e[-1] == '\n')) e--;
    size_t len = (size_t)(e - s);
    if (len >= size) len = size - 1;
    memcpy(out, s, len);
    out[len] = 0;
    return 1;
}

static int digits(const char *s) { return *s && strspn(s, "0123456789") == strlen(s); }

/* ---- registers and expressions ---- */

int32_t exh_vm_reg(const exh_vm *vm, int n) { return n >= 0 && n < REGS ? vm->reg[n] : 0; }
void exh_vm_set_reg(exh_vm *vm, int n, int32_t v) { if (n >= 0 && n < REGS) vm->reg[n] = v; }

int32_t exh_vm_shared(const exh_vm *vm, int n) { return n >= 0 && n < EXH_SHARED ? vm->shared[n] : 0; }
void exh_vm_set_shared(exh_vm *vm, int n, int32_t v) { if (n >= 0 && n < EXH_SHARED) vm->shared[n] = v; }

static int32_t sreg(const exh_vm *vm, int n) {
    if (n >= SHARED_AT) return exh_vm_shared(vm, n - SHARED_AT);
    for (int k = 0; k < vm->n_sreg; k++) if (vm->sreg[k].n == n) return vm->sreg[k].v;
    return 0;
}
static void set_sreg(exh_vm *vm, int n, int32_t v) {
    int k = 0;
    if (n >= SHARED_AT) { exh_vm_set_shared(vm, n - SHARED_AT, v); return; }
    while (k < vm->n_sreg && vm->sreg[k].n != n) k++;
    if (k == SREGS) return;
    if (k == vm->n_sreg) vm->n_sreg++;
    vm->sreg[k].n = n; vm->sreg[k].v = v;
}

static uint32_t next_random(exh_vm *vm) {
    uint32_t x = vm->seed ? vm->seed : 0x2545f491u;
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    return vm->seed = x;
}

/* @randomSet(5'10'20'30'40'50): one of the five. */
static int32_t random_set(exh_vm *vm, const char *s) {
    const char *p = strchr(s, '(');
    if (!p) return 0;
    long n = strtol(p + 1, NULL, 10);
    int32_t v[64];
    int have = 0;
    while (have < n && have < 64 && (p = strchr(p, '\''))) v[have++] = (int32_t)strtol(++p, NULL, 10);
    return have ? v[next_random(vm) % (uint32_t)have] : 0;
}

static int32_t value(exh_vm *vm, const char *s) {
    while (*s == ' ') s++;
    switch (*s) {
    case 'R': case 'r': return exh_vm_reg(vm, atoi(s + 1));
    case 'L': case 'l': return exh_vm_shared(vm, atoi(s + 1));
    case 'S': case 's': return sreg(vm, atoi(s + 1));
    case '@': return strncmp(s, "@randomSet", 10) ? 0 : random_set(vm, s);
    case '0': if (s[1] == 'x' || s[1] == 'X') return (int32_t)strtoul(s, NULL, 16);
    }
    return (int32_t)strtol(s, NULL, 10);
}

/* Terms joined by + - * /, the last two binding tighter. */
static int32_t expression(exh_vm *vm, const char *s) {
    if (*s == '@') return value(vm, s);
    int64_t sum = 0, term = 0;
    char op = '+';
    int first = 1;
    while (*s) {
        const char *e = s;
        while (*e == ' ') e++;
        if (*e == '-') e++;
        e += strcspn(e, "+-*/");
        char part[64];
        size_t len = (size_t)(e - s) < sizeof part ? (size_t)(e - s) : sizeof part - 1;
        memcpy(part, s, len); part[len] = 0;
        int64_t v = value(vm, part);
        if (first || op == '+') { sum += term; term = v; }
        else if (op == '-') { sum += term; term = -v; }
        else if (op == '*') term = (int32_t)(term * v);
        else term = v ? term / v : 0;
        first = 0;
        if (!*e) break;
        op = *e; s = e + 1;
    }
    return (int32_t)(sum + term);
}

/* The comparison signs are the full-width ones: 81 81 to 81 86. */
static int compare(exh_vm *vm, const char *c) {
    if (!strcmp(c, "true") || !strcmp(c, "*") || !*c) return 1;
    if (!strcmp(c, "false")) return 0;
    if (*c == '@') return value(vm, c) != 0;
    const char *p = c;
    while (*p && !((unsigned char)p[0] == 0x81 && (unsigned char)p[1] >= 0x81 && (unsigned char)p[1] <= 0x86)) p += lead(*p) && p[1] ? 2 : 1;
    if (!*p) return 1;
    char left[128];
    size_t len = (size_t)(p - c) < sizeof left ? (size_t)(p - c) : sizeof left - 1;
    memcpy(left, c, len); left[len] = 0;
    int32_t a = expression(vm, left), b = expression(vm, p + 2);
    switch ((unsigned char)p[1]) {
    case 0x81: return a == b;
    case 0x82: return a != b;
    case 0x83: return a < b;
    case 0x84: return a > b;
    case 0x85: return a <= b;
    default:   return a >= b;
    }
}

int exh_vm_condition(exh_vm *vm, const char *cond) {
    char any[512], all[256];
    for (int i = 0; field(cond, i, ';', any, sizeof any); i++) {
        int ok = 1;
        for (int j = 0; ok && field(any, j, '&', all, sizeof all); j++) ok = compare(vm, all);
        if (ok) return 1;
    }
    return 0;
}

/* "R1040=960;R1041=0" */
static void set_regs(exh_vm *vm, const char *s) {
    char one[256], to[128], from[128];
    if (!strcmp(s, "*")) return;
    for (int i = 0; field(s, i, ';', one, sizeof one); i++) {
        if (!field(one, 0, '=', to, sizeof to) || !field(one, 1, '=', from, sizeof from)) continue;
        int32_t v = expression(vm, from);
        if (strchr("Rr", to[0]) && digits(to + 1)) exh_vm_set_reg(vm, atoi(to + 1), v);
        else if (strchr("Ll", to[0]) && digits(to + 1)) exh_vm_set_shared(vm, atoi(to + 1), v);
        else if (strchr("Ss", to[0]) && digits(to + 1)) set_sreg(vm, atoi(to + 1), v);
    }
}

/* Commands 6 and 8: "scope,register,operation,value,condition,copy". */
static void set_reg_command(exh_vm *vm, const exh_cmd *c) {
    char f[5][256];
    if (!c->n_str) return;
    for (int i = 0; i < 5; i++) field(c->s[0], i, ',', f[i], sizeof f[i]);
    if (!exh_vm_condition(vm, f[4])) return;
    int n = atoi(f[1]), system = c->op == OP_SREG;
    int32_t old = system ? sreg(vm, n) : exh_vm_reg(vm, n), v = expression(vm, f[3]);
    switch (atoi(f[2]) & 0xff) {
    case 0: break;
    case 1: v = (int32_t)((uint32_t)old + (uint32_t)v); break;
    case 2: v = (int32_t)((uint32_t)old * (uint32_t)v); break;
    case 3: if (!v) return; v = (int32_t)((int64_t)old / v); break;
    case 4: if (v <= 0) return; v = old % v; break;
    case 5: v &= old; break;
    case 6: v |= old; break;
    case 7: v ^= old; break;
    case 10: v = 0; break;
    default: return;
    }
    if (system) set_sreg(vm, n, v); else exh_vm_set_reg(vm, n, v);
}

/* ---- program ---- */

static const exh_cmd *record(const exh_vm *vm, int pc) {
    for (int k = 0; k < vm->n_order; k++) {
        const exh_rld *r = &vm->files[vm->order[k]].rld;
        if (pc < r->n) return &r->cmd[pc];
        pc -= r->n;
    }
    return NULL;
}

/* Block number of a "start of block" command; -1 means "the one after the last". */
static int block_id(const exh_cmd *c) { return c->n_str ? atoi(c->s[0]) : c->n_int ? c->i[0] : -1; }

static int find_block(const exh_vm *vm, int id) {
    int now = 0;
    const exh_cmd *c;
    for (int pc = 0; (c = record(vm, pc)); pc++) {
        if (c->op == OP_BLOCK) {
            int n = block_id(c);
            now = n == -1 ? now + 1 : n;
            if (now == id) return pc;
        } else if (c->op == OP_LABEL && c->n_int && c->i[0] == id) return pc;
    }
    return id == 0 ? 0 : -1;
}

static exh_step fail(exh_vm *vm, const char *what, int n) {
    snprintf(vm->error, sizeof vm->error, "%s: record %d: %s %d", vm->name, vm->last, what, n);
    return EXH_ERROR;
}

static void want(exh_vm *vm, const char *name) { snprintf(vm->wanted, sizeof vm->wanted, "%s", name); }

void exh_vm_start(exh_vm *vm, const char *scenario) {
    snprintf(vm->name, sizeof vm->name, "%s", scenario);
    want(vm, scenario);
    vm->loading = 1; vm->broken = 0;
    vm->pc = vm->last = vm->block = vm->n_calls = vm->n_order = 0;
    vm->error[0] = 0;
}

/* Asks for the linked files that are not here yet; the program is complete when none is left. */
static void link_files(exh_vm *vm) {
    char name[NAME];
    vm->n_order = 1;
    vm->order[0] = 0;
    for (int i = 0; field(vm->links, i, ',', name, sizeof name) && vm->n_order < FILES; i++) {
        if (!name[0]) continue;
        int k = 1;
        while (k < FILES && !(vm->files[k].used && !strcmp(vm->files[k].name, name))) k++;
        if (k == FILES) { want(vm, name); return; }
        vm->order[vm->n_order++] = k;
    }
    vm->loading = 0;
}

int exh_vm_feed(exh_vm *vm, const uint8_t *file, size_t size) {
    if (!vm->loading) return -1;
    int main_file = !vm->n_order, k = 0;
    if (!main_file) for (k = 1; k < FILES - 1 && vm->files[k].used; k++) {}
    struct file *f = &vm->files[k];
    if (f->used) { exh_rld_close(&f->rld); f->used = 0; }
    if (!file || exh_rld_open(file, size, vm->key, &f->rld)) { vm->broken = 1; return -1; }
    snprintf(f->name, sizeof f->name, "%s", vm->wanted);
    f->used = 1;
    if (main_file) snprintf(vm->links, sizeof vm->links, "%s", f->rld.links);
    link_files(vm);
    return 0;
}

/* ---- the command handed to the caller ---- */

static int takes_values(int op) {
    switch (op) { case 50: case 52: case 54: case 56: case 58: case 94: case 95: case 105: case 113: case 116: case 240: return 1; }
    return 0;
}

static void hand_out(exh_vm *vm, const exh_cmd *c) {
    vm->out = *c;
    memcpy(vm->ints, c->i, c->n_int * sizeof *vm->ints);
    vm->out.i = vm->ints;
    if (c->op == 74 && c->n_int > 1 && c->i[1] > 0x7fff) {     /* the picture number is in a register */
        vm->ints[0] = exh_vm_reg(vm, c->i[0]);
        vm->ints[1] -= 0x8010;
    }
    if (!takes_values(c->op)) return;
    size_t used = 0;
    for (int k = 0; k < c->n_str && k < 16; k++) {
        const char *s = c->s[k];
        vm->strs[k] = vm->text + used;
        for (int first = 1;; first = 0) {
            const char *e = upto(s, ',');
            char part[24], number[16];
            size_t len = (size_t)(e - s);
            const char *from = s;
            int is_reg = 0;
            if (len && len < sizeof part) { memcpy(part, s, len); part[len] = 0; is_reg = strchr("RLS", part[0]) && digits(part + 1); }
            int big = first && c->op == 50 && len == 7 && *s == '1' && digits(part);   /* 1001304: register 1304 */
            if (is_reg || big || !strncmp(s, "@randomSet(", 11)) {
                int32_t v = big ? exh_vm_reg(vm, atoi(part) - 1000000) : value(vm, is_reg ? part : s);
                len = (size_t)snprintf(number, sizeof number, "%d", (int)v);
                from = number;
            }
            if (used + len + 2 > TEXT) return;     /* longer than any real command: left as it was */
            memcpy(vm->text + used, from, len);
            used += len;
            vm->text[used++] = *e;
            if (!*e) break;
            s = e + 1;
        }
    }
    vm->out.s = vm->strs;
}

static exh_step to_scenario(exh_vm *vm, const exh_cmd *c, int *changed) {
    char name[NAME], cond[256] = "*", mode[16] = "0", regs[256] = "*";
    *changed = 0;
    if (!c->n_str) return EXH_END;
    if (c->flags < 2) {
        snprintf(name, sizeof name, "%s", c->s[0]);
        if (c->flags == 1 && c->n_str > 1) snprintf(cond, sizeof cond, "%s", c->s[1]);
    } else {
        field(c->s[0], 0, ',', name, sizeof name);
        field(c->s[0], 1, ',', cond, sizeof cond);
        field(c->s[0], 2, ',', mode, sizeof mode);
        if (c->flags > 2) field(c->s[0], 3, ',', regs, sizeof regs);
    }
    if (!exh_vm_condition(vm, cond)) return EXH_COMMAND;
    if (atoi(mode) & 3) return fail(vm, "scenario given by a register is not supported, mode", atoi(mode));
    if (!name[0]) return EXH_END;
    set_regs(vm, regs);
    exh_vm_start(vm, name);
    *changed = 1;
    return EXH_COMMAND;
}

exh_step exh_vm_step(exh_vm *vm) {
    char f[4][256];
    for (int spin = 0; spin < SPINS; spin++) {
        if (vm->broken) {
            snprintf(vm->error, sizeof vm->error, "%s: cannot read %s.rld", vm->name, vm->wanted);
            return EXH_ERROR;
        }
        if (vm->loading) return EXH_NEED_FILE;
        const exh_cmd *c = record(vm, vm->pc);
        if (!c) return EXH_END;
        vm->last = vm->pc++;
        switch (c->op) {
        case OP_BLOCK: {
            for (int k = 0; k < 4; k++) f[k][0] = 0;
            if (c->n_str) for (int k = 0; k < 4; k++) field(c->s[0], k, ',', f[k], sizeof f[k]);
            int id = block_id(c), other = f[2][0] ? atoi(f[2]) : -1, label_only = atoi(f[1]) & 1;
            int now = id == -1 ? vm->block + 1 : id;
            if (exh_vm_condition(vm, f[3])) {
                if (!label_only) vm->block = now;
                if (atoi(f[1]) & 0x30) { hand_out(vm, c); return EXH_COMMAND; }    /* also brings up the message window */
                break;
            }
            /* The numbers of -1 blocks count up in file order, so the next one is found from here, not from vm->block. */
            if (other == -1) {
                const exh_cmd *n;
                int pc = vm->pc;
                while ((n = record(vm, pc)) && n->op != OP_BLOCK) pc++;
                if (!n) return EXH_END;
                if (!label_only) vm->block = now;
                vm->pc = pc;
            } else {
                int pc = find_block(vm, other);
                if (pc < 0) return fail(vm, "no block", other);
                vm->pc = pc;
            }
            break;
        }
        case OP_REG: case OP_SREG: set_reg_command(vm, c); break;
        case OP_LABEL: break;
        case OP_GOTO: {
            if (!c->n_int || (c->flags && c->n_str && !exh_vm_condition(vm, c->s[0]))) break;
            int pc = find_block(vm, c->i[0]);
            if (pc < 0) return fail(vm, "no block", c->i[0]);
            vm->pc = pc;
            break;
        }
        case OP_CALL: {
            if (!c->n_str) break;
            for (int k = 0; k < 3; k++) field(c->s[0], k, ',', f[k], sizeof f[k]);
            if (!exh_vm_condition(vm, f[1])) break;
            int pc = find_block(vm, atoi(f[0]));
            if (pc < 0) return fail(vm, "no block", atoi(f[0]));
            if (vm->n_calls == CALLS) return fail(vm, "too many calls", CALLS);
            vm->calls[vm->n_calls].pc = vm->pc;
            vm->calls[vm->n_calls++].block = vm->block;
            vm->pc = pc;
            if (f[2][0]) set_regs(vm, f[2]);
            break;
        }
        case OP_RETURN:
            if (c->n_str) {
                field(c->s[0], 0, ',', f[0], sizeof f[0]);
                field(c->s[0], 1, ',', f[1], sizeof f[1]);
                if ((atoi(f[0]) & 1) && !exh_vm_condition(vm, f[1])) break;
            }
            if (!vm->n_calls) return fail(vm, "return without a call", 0);
            vm->n_calls--;
            vm->pc = vm->calls[vm->n_calls].pc;
            vm->block = vm->calls[vm->n_calls].block;
            break;
        case OP_SCENARIO: {
            int changed;
            exh_step r = to_scenario(vm, c, &changed);
            if (r != EXH_COMMAND) return r;
            break;
        }
        case OP_EXIT: case OP_EXIT2: return EXH_END;
        default:
            hand_out(vm, c);
            return EXH_COMMAND;
        }
    }
    return fail(vm, "stuck in block", vm->block);
}

/* ---- saving ----
 * "EXVM", version, name[NAME], record, block, seed, then three counted lists: calls (record, block),
 * system registers (number, value), registers that are not 0 (number, value). 32 bit little endian. */

#define SAVE_HEAD (8 + NAME + 12)

static size_t put32(uint8_t *out, size_t max, size_t at, uint32_t v) {
    if (at + 4 <= max) { out[at] = (uint8_t)v; out[at + 1] = (uint8_t)(v >> 8); out[at + 2] = (uint8_t)(v >> 16); out[at + 3] = (uint8_t)(v >> 24); }
    return at + 4;
}
static uint32_t get32(const uint8_t *p) { return p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }

size_t exh_vm_save(const exh_vm *vm, uint8_t *out, size_t max) {
    size_t at = 8, used = 0;
    if (max >= SAVE_HEAD) { memcpy(out, "EXVM\1\0\0\0", 8); memset(out + 8, 0, NAME); memcpy(out + 8, vm->name, strlen(vm->name)); }
    at = put32(out, max, 8 + NAME, (uint32_t)vm->last);
    at = put32(out, max, at, (uint32_t)vm->block);
    at = put32(out, max, at, vm->seed);
    at = put32(out, max, at, (uint32_t)vm->n_calls);
    for (int k = 0; k < vm->n_calls; k++) { at = put32(out, max, at, (uint32_t)vm->calls[k].pc); at = put32(out, max, at, (uint32_t)vm->calls[k].block); }
    at = put32(out, max, at, (uint32_t)vm->n_sreg);
    for (int k = 0; k < vm->n_sreg; k++) { at = put32(out, max, at, (uint32_t)vm->sreg[k].n); at = put32(out, max, at, (uint32_t)vm->sreg[k].v); }
    for (int k = 0; k < REGS; k++) used += vm->reg[k] != 0;
    at = put32(out, max, at, (uint32_t)used);
    for (int k = 0; k < REGS; k++) if (vm->reg[k]) { at = put32(out, max, at, (uint32_t)k); at = put32(out, max, at, (uint32_t)vm->reg[k]); }
    return at;
}

int exh_vm_load(exh_vm *vm, const uint8_t *data, size_t size) {
    static const uint32_t limit[3] = {CALLS, SREGS, REGS};
    const uint8_t *list[3];
    uint32_t count[3];
    char name[NAME];
    if (size < SAVE_HEAD || memcmp(data, "EXVM\1\0\0\0", 8) || !memchr(data + 8, 0, NAME) || !data[8]) return -1;
    size_t at = SAVE_HEAD;
    for (int k = 0; k < 3; k++) {
        if (at + 4 > size) return -1;
        count[k] = get32(data + at); at += 4;
        if (count[k] > limit[k] || count[k] * (size_t)8 > size - at) return -1;
        list[k] = data + at; at += count[k] * (size_t)8;
    }
    uint32_t record = get32(data + 8 + NAME);
    if (at != size || record > INT32_MAX) return -1;
    for (uint32_t k = 0; k < count[2]; k++) if (get32(list[2] + k * 8) >= REGS) return -1;
    for (uint32_t k = 0; k < count[0]; k++) if (get32(list[0] + k * 8) > INT32_MAX) return -1;
    memcpy(name, data + 8, NAME);
    exh_vm_start(vm, name);
    vm->pc = vm->last = (int)record;
    vm->block = (int32_t)get32(data + 8 + NAME + 4);
    vm->seed = get32(data + 8 + NAME + 8);
    vm->n_calls = (int)count[0]; vm->n_sreg = (int)count[1];
    for (uint32_t k = 0; k < count[0]; k++) { vm->calls[k].pc = (int)get32(list[0] + k * 8); vm->calls[k].block = (int32_t)get32(list[0] + k * 8 + 4); }
    for (uint32_t k = 0; k < count[1]; k++) { vm->sreg[k].n = (int)get32(list[1] + k * 8); vm->sreg[k].v = (int32_t)get32(list[1] + k * 8 + 4); }
    memset(vm->reg, 0, sizeof vm->reg);
    for (uint32_t k = 0; k < count[2]; k++) vm->reg[get32(list[2] + k * 8)] = (int32_t)get32(list[2] + k * 8 + 4);
    return 0;
}

int exh_vm_unresolved(exh_vm *vm) {
    int bad = 0;
    const exh_cmd *c;
    for (int pc = 0; (c = record(vm, pc)); pc++) {
        char f[32];
        if (c->op == OP_GOTO && c->n_int) bad += find_block(vm, c->i[0]) < 0;
        if (c->op == OP_CALL && c->n_str) { field(c->s[0], 0, ',', f, sizeof f); bad += find_block(vm, atoi(f)) < 0; }
        if (c->op == OP_BLOCK && c->n_str) { field(c->s[0], 2, ',', f, sizeof f); bad += atoi(f) != -1 && find_block(vm, atoi(f)) < 0; }
    }
    return bad;
}

exh_vm *exh_vm_new(const uint8_t *key, uint32_t seed) {
    exh_vm *vm = calloc(1, sizeof *vm);
    if (!vm) return NULL;
    memcpy(vm->key, key, EXH_KEY_SIZE);
    vm->seed = seed;
    return vm;
}

void exh_vm_free(exh_vm *vm) {
    if (!vm) return;
    for (int k = 0; k < FILES; k++) if (vm->files[k].used) exh_rld_close(&vm->files[k].rld);
    free(vm);
}

const char *exh_vm_wanted(const exh_vm *vm) { return vm->wanted; }
const exh_cmd *exh_vm_command(const exh_vm *vm) { return &vm->out; }
const exh_cmd *exh_vm_peek(const exh_vm *vm, int ahead) { return ahead < 0 || vm->loading || vm->broken ? NULL : record(vm, vm->pc + ahead); }
const char *exh_vm_error(const exh_vm *vm) { return vm->error; }
const char *exh_vm_scenario(const exh_vm *vm) { return vm->name; }
int exh_vm_position(const exh_vm *vm) { return vm->last; }
int exh_vm_block(const exh_vm *vm) { return vm->block; }
