/* ExHIBIT scenario: runs the flow commands (jumps, calls, registers, conditions) and hands every
 * other command to the caller, one at a time. No I/O: the caller feeds the .rld files. */
#ifndef EXH_VM_H
#define EXH_VM_H
#include "exh_data.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct exh_vm exh_vm;

typedef enum {
    EXH_NEED_FILE,  /* load exh_vm_wanted() + ".rld" and pass it to exh_vm_feed() */
    EXH_COMMAND,    /* exh_vm_command() is to be shown; call exh_vm_step() again to go on */
    EXH_END,        /* the scenario asked to quit */
    EXH_ERROR       /* exh_vm_error() */
} exh_step;

exh_vm *exh_vm_new(const uint8_t *scenario_key, uint32_t seed);
void exh_vm_free(exh_vm *vm);
/* Starts from the top of a scenario; registers are kept. */
void exh_vm_start(exh_vm *vm, const char *scenario);
exh_step exh_vm_step(exh_vm *vm);

/* Name (without ".rld") of the file wanted after EXH_NEED_FILE. */
const char *exh_vm_wanted(const exh_vm *vm);
/* 0 when the file was good. A NULL or broken file makes the next step an EXH_ERROR. */
int exh_vm_feed(exh_vm *vm, const uint8_t *file, size_t size);

/* Valid until the next step. Register references and @randomSet are already replaced by numbers. */
const exh_cmd *exh_vm_command(const exh_vm *vm);
const char *exh_vm_error(const exh_vm *vm);

/* The record `ahead` places further on in file order (0 is the next one), as stored; NULL past the end.
 * For fetching pictures and voices before they are needed. */
const exh_cmd *exh_vm_peek(const exh_vm *vm, int ahead);

/* Scenario now running, the record of the last command, and the current block. */
const char *exh_vm_scenario(const exh_vm *vm);
int exh_vm_position(const exh_vm *vm);
int exh_vm_block(const exh_vm *vm);

int32_t exh_vm_reg(const exh_vm *vm, int n);
void exh_vm_set_reg(exh_vm *vm, int n, int32_t value);
/* L0, L1, ...: not part of one play but of the whole game (what was already explained, the player's choices).
 * exh_vm_save() leaves them out and exh_vm_load() leaves them alone: the caller keeps them. */
#define EXH_SHARED 64
int32_t exh_vm_shared(const exh_vm *vm, int n);
void exh_vm_set_shared(exh_vm *vm, int n, int32_t value);
/* "R1001＝2 & L3＝0;R5＝1" (CP932). 1 when true. */
int exh_vm_condition(exh_vm *vm, const char *cond);

/* The whole state but the shared registers, taken while a command is out. After exh_vm_load() the next steps ask for the files again and
 * then hand out that same command. exh_vm_save() returns the size needed and writes only when it fits in `max`.
 * exh_vm_load() returns 0 when good and changes nothing otherwise. */
size_t exh_vm_save(const exh_vm *vm, uint8_t *out, size_t max);
int exh_vm_load(exh_vm *vm, const uint8_t *data, size_t size);

/* Checking aid: every jump and call of the loaded scenario that has no target. */
int exh_vm_unresolved(exh_vm *vm);

#ifdef __cplusplus
}
#endif
#endif
