/* Scene mode (docs/scenes.md): up to 16 scenes per user patch, each with
 * its own state of the modules and an audio file that plays once, all
 * stored in free gaps of the flash.
 *
 * Runs on the Ampero One's ARM (firmware V3.1), in the space of the first
 * sound of the ARM voice. tools/arm_scenes.py installs it: entry.s has the
 * jumps from the firmware. Build with tools/arm_scenes.py --compile.
 *
 * Main loop: everything except scenes_audio, which runs in the audio
 * interrupt. The decoder (libopus) runs in scenes_tick, on its own stack. */

#include <stdint.h>
#include <string.h>
#include "opus.h"

#define VERSION 40

/* --- Firmware functions and data (docs/scenes.md) --- */
#define FN(addr, ret, ...) ((ret (*)(__VA_ARGS__))((addr) | 1))
#define set_module  FN(0x00004b54, void, uint32_t, uint32_t, uint32_t)
#define set_param   FN(0x0002aeec, void, uint32_t, uint32_t, uint32_t, uint32_t)
#define param_count FN(0x00018954, uint32_t, uint32_t, uint32_t)
#define param_max   FN(0x000168cc, uint32_t, uint32_t, uint32_t, uint32_t)
#define set_ctrl    FN(0x00029bd8, void, uint32_t, uint32_t)
/* 0 if they go well. The read needs a destination aligned to 4 bytes (it
 * hangs the pedal otherwise); the write keeps the rest of the sector. */
#define load_patch  FN(0x00025878, uint32_t, uint32_t, uint32_t, void *)
/* Number in use of the effect with a stored number; 0 if there is one. */
#define effect_of   FN(0x000049e8, uint32_t, uint32_t, uint16_t *, uint32_t)
#define patch_name  FN(0x00015ec8, const char *, uint32_t)
#define draw_name   FN(0x000224dc, void, uint32_t, uint32_t)
#define send_sysex  FN(0x0002c0fc, uint32_t, uint32_t, const void *, uint32_t)

/* Notices for the editor: patch loaded; effect and on/off; a parameter. */
#define tempo_params FN(0x0001b3f8, uint32_t, uint32_t, uint32_t, void *)
#define send_loaded FN(0x00025e80, void, uint32_t)
#define send_order  FN(0x00025dd8, void, const uint16_t *)
#define set_order   FN(0x00029584, void, const uint16_t *)  /* and the DSP */
/* The expression pedals: 0 is the one of the pedal, 1 the external one. */
#define set_exp     FN(0x0002a3e0, void, uint32_t, uint32_t)  /* pressed */
#define move_exp    FN(0x0000be14, void, uint32_t, uint32_t)
#define exp_place   FN(0x000159d0, uint32_t, uint32_t)
#define send_exp    FN(0x000260a0, void, uint32_t, uint32_t)
#define send_exp_to FN(0x00026028, void, uint32_t, uint16_t *, \
                       const uint16_t *, const uint16_t *)
#define send_exp_range FN(0x00025f88, void, uint32_t, uint32_t, \
                          const uint16_t *, const uint16_t *, const uint16_t *)
#define EXP         ((exp_t *)(STATE + 0x49a))
/* Patch Volume, 0-255 (0 to 100 on the screens), its function, which also
 * sends it to the DSP and to the editor, and only the notice. */
#define PATCH_VOLUME (*(volatile uint16_t *)(STATE + 0x2f4))
#define set_volume  FN(0x0002b15c, void, uint32_t)
#define send_volume FN(0x00026250, void, uint32_t)
/* The three parameters at hand on the home screen. */
#define QUICK       ((quick_t *)(STATE + 0x4f6))
#define send_quick  FN(0x0002611c, void, uint32_t, uint32_t, uint32_t, uint32_t)
#define ORDER       ((const uint16_t *)(STATE + 0x2f6))     /* of the chain */
#define send_effect FN(0x00025d7c, void, uint32_t, uint32_t, uint32_t)
#define send_value  FN(0x00026184, void, uint32_t, uint32_t, uint32_t, uint32_t)

#define STATE       0x200091a0u
#define EFFECT(m)   (*(volatile uint16_t *)(STATE + 0x30e + 2 * (m)))
#define IS_ON(m)    (*(volatile uint8_t *)(STATE + 0x48e + (m)))
#define PARAM(m, p) (*(volatile uint16_t *)(STATE + 0x326 + 0x1e * (m) + 2 * (p)))
/* While it attends a message of the PC, the firmware does not tell the
 * editor what changes. When a scene changes, the editor has to know. */
#define MUTED       (*(volatile uint32_t *)0x2000621cu)
#define SLOT        (*(volatile uint16_t *)(STATE + 0x1e6))   /* loaded patch */
#define MILLIS      (*(volatile uint32_t *)(STATE + 0x5a4))
#define SCREEN      (*(volatile uint32_t *)(STATE + 0x538))     /* 1: home */
#define SAVE_SCREEN 3u
#define HOME_EDIT   (*(volatile uint8_t *)(0x200053fc + 3))   /* home screen: value being edited */
/* Number of effects of a module; a larger one stops the pedal. */
#define EFFECTS(m)  (*(const volatile uint16_t *)(0x803655c0 + 2 * (m)))
#define USB_BLOCK   ((int32_t *)0x20016ca0)     /* 64 pairs, 24 bits */
#define CYCLES      (*(volatile uint32_t *)0xe0001004)

#define MODULES 9
#define PARAMS  15
#define USER_PATCHES 99
#define FLASH_SIZE 0x800000u
#define SECTOR  4096u

/* For the audio interrupt: the rest is compiled to be small. */
#define FAST __attribute__((optimize("O2")))

static uint32_t min(uint32_t a, uint32_t b) { return a < b ? a : b; }

static uint32_t crc32(uint32_t crc, const void *data, uint32_t n)
{
    const uint8_t *d = data;
    crc = ~crc;
    while (n--) {
        crc ^= *d++;
        for (int k = 0; k < 8; k++)
            crc = crc >> 1 ^ (0xedb88320u & -(crc & 1));
    }
    return ~crc;
}

/* --- Store: the free gaps seen as one space of 4 KB sectors ---
 * The scene mode writes nothing else. Only the first gap is safe. */
#define DIRECTORY 25            /* the rest of the sectors are for files */
#define COPY 188                /* see "Writes that survive a cut" */
#define MARKS 189
#define FAULTS 190
#define CONFIGS 191             /* scenes, 2 patches per sector */
#define CONFIG_SECTORS 50
#define GAPS 4
static const struct { uint32_t start, sectors; } gaps[GAPS] = {
    { 0x56f000, 241 },
    { 0x70e000, 106 },          /* an update of the firmware may erase it */
    /* Sounds of the ARM voice, which nothing plays, after the space of
     * scenes.bin: every update of the firmware writes them again. */
    { 0x45c000, 244 },
    { 0x786000, 106 },          /* a factory reset erases it */
};
/* Where there can be files: first sector and the one after the last. */
#define FILE_RUNS 5
static const uint16_t file_runs[FILE_RUNS][2] = {
    { 0, DIRECTORY }, { DIRECTORY + 1, COPY }, { 241, 347 }, { 347, 591 },
    { 591, 697 },
};
#define FACTORY_START 0x700000u
#define PATCHES_START 0x778000u
#define PATCHES_END   0x786000u
#define RECORD        0x22cu            /* bytes of a patch */

static uint32_t physical(uint32_t sector)       /* 0: out of the store */
{
    for (uint32_t i = 0; i < GAPS; i++) {
        if (sector < gaps[i].sectors)
            return gaps[i].start + sector * SECTOR;
        sector -= gaps[i].sectors;
    }
    return 0;
}

/* --- Writes that survive a cut ---
 * This replaces FUN_0000f8e4, through which the whole firmware writes. The
 * original waits for the flash for ever and, if the pedal stops between the
 * erase and the writes, the sector is lost: 7 patches. Here what is written
 * is read back, and it is tried again if it is wrong. Besides,
 * the new contents of a sector of patches or scenes go first to the sector
 * COPY, with a note in MARKS; another note tells that it is done. If it is
 * missing at power on, the copy is written again (recover). */
#define BIG __attribute__((section(".big"), aligned(8)))
#define FLEXSPI(o)  (*(volatile uint32_t *)(0x402a8000u + (o)))
#define INTR     FLEXSPI(0x14)
#define STS0     FLEXSPI(0xe0)
/* The firmware's own functions, 0 if they go well. Versions 6 to 9 drove
 * the controller themselves, to have time limits, and hung the pedal. */
#define flash_read    FN(0x00023854, uint32_t, uint32_t, uint32_t, void *)
#define flash_erase   FN(0x00049f40, uint32_t, uint32_t, uint32_t)
#define flash_program FN(0x00049f98, uint32_t, uint32_t, uint32_t, const void *)
#define FLASH_BASE 0x402a8000u
#define DWT_ON() (*(volatile uint32_t *)0xe000edfc |= 1u << 24, \
                  *(volatile uint32_t *)0xe0001fb0 = 0xc5acce55, \
                  *(volatile uint32_t *)0xe0001000 |= 1)
#define TRIES 4
#define MS 600000u              /* cycles */

/* Where a write fails. */
enum { AT_READ = 1, AT_ENABLE, AT_ERASE, AT_ERASE_WAIT, AT_PROGRAM,
       AT_PROGRAM_WAIT, AT_CHECK, AT_CUT };
#define FAULT_MAGIC 0x32464353u         /* "SCF2" */
typedef struct {
    uint32_t magic, addr;
    uint32_t step, tries;       /* tries: 0 = it could not be written */
    uint32_t intr, sts0, status, time;
    uint32_t crc;
} fault_t;
static fault_t fault;           /* the last one, not stored yet if magic */
static fault_t last_fault;      /* for the PC */
static uint32_t faults;         /* since power on */
/* --- Notices of each step ---
 * To find where a write stops the pedal: with op 9, each step sends a
 * message (op 10) and waits for the USB to take it, so the last one that
 * arrives tells the step. It fits in one transfer of 64 bytes. */
#define usb_send    FN(0x00020a78, void, void)
#define USB_BUSY    (*(volatile uint16_t *)(STATE + 0x584))
#define TRACE       1u          /* bits of op 9 */
#define SMALL_READS 2u          /* no read of 4096 bytes at once */
#define NO_STOP     4u          /* does not touch the player */
#define OLD_CHECK   8u          /* the comparison of versions 6 to 14 */
#define TRACE_LOOPS 30u
static uint32_t pack7(uint8_t *out, const uint8_t *in, uint32_t n);
static uint32_t options, tracing;
static volatile uint32_t audio_calls, idle;

static void trace(uint32_t step)
{
    static uint32_t v[9];
    static uint8_t out[48];
    if (!tracing)
        return;
    v[0] = step;
    v[1] = CYCLES;
    v[2] = audio_calls;
    v[3] = *(volatile uint32_t *)0xe000ed04u;           /* ICSR */
    for (uint32_t i = 0; i < 5; i++)                    /* pending ones */
        v[4 + i] = *(volatile uint32_t *)(0xe000e200u + 4 * i);
    send_sysex(0x7e53430au, out, pack7(out, (const uint8_t *)v, sizeof v));
    for (uint32_t k = 0; k < 3; k++) {
        usb_send();
        for (uint32_t i = 0; i < 300000 && USB_BUSY; i++)
            __asm__ volatile("nop");
    }
}

static int started;             /* recover has been called */
static int proven;              /* a sector has been written well */
static int pending;             /* COPY has what could not be written */
static int failed;              /* the last SAVE: shown on the screen */
static uint8_t content[SECTOR] BIG;
static uint8_t page[256] __attribute__((aligned(8)));

/* 1 if n bytes are equal. Not memcmp: see same(). */
static __attribute__((noinline)) int equal(const void *a, const void *b,
                                           uint32_t n)
{
    const uint8_t *x = a, *y = b;
    uint32_t other = 0;
    for (uint32_t i = 0; i < n; i++)
        other |= x[i] ^ y[i];
    return !other;
}
/* 1 if the flash has this data (up to a sector). On the pedal, version 14 stopped
 * in the old way: 16 reads of 256 bytes into page, each with a memcmp. Why is
 * not known; one read of the sector, as here, went well. */
static int same(uint32_t addr, const uint8_t *data, uint32_t n)
{
    static uint8_t again[SECTOR] BIG;
    if (options & OLD_CHECK) {
        for (uint32_t o = 0; o < n; o += 256)
            if (flash_read(addr + o, 256, page) ||
                memcmp(page, data + o, 256))
                return 0;
        return 1;
    }
    if (flash_read(addr, n, again))
        return 0;
    trace(5);
    return equal(again, data, n);
}

static int program(uint32_t addr, const void *data)
{
    return flash_program(FLASH_BASE, addr, data) ? AT_PROGRAM : 0;
}

static int write_once(uint32_t addr, const uint8_t *data)
{
    int e;
    if (flash_erase(FLASH_BASE, addr))
        return AT_ERASE;
    for (uint32_t o = 0; o < SECTOR; o += 256)
        if ((e = program(addr + o, data + o)))
            return e;
    return same(addr, data, SECTOR) ? 0 : AT_CHECK;
}

static void note_fault(uint32_t addr, uint32_t step, uint32_t tries)
{
    fault = (fault_t){ FAULT_MAGIC, addr, step, tries, INTR, STS0,
                       0, MILLIS, 0 };
    last_fault = fault;
    faults++;
}

/* Erases and writes a sector; data aligned to 4. Returns 0 if what is read
 * back is right. */
static int write_sector(uint32_t addr, const uint8_t *data)
{
    for (uint32_t i = 1; i <= TRIES; i++) {
        int e = write_once(addr, data);
        if (!e)
            return 0;
        note_fault(addr, e, i < TRIES ? i : 0);
    }
    return 1;
}

/* Adds 256 bytes to a sector of records, or starts it again. */
static int add_record(uint32_t sector, const void *data, uint32_t n)
{
    static uint8_t record[256] __attribute__((aligned(8)));
    static uint8_t blank[SECTOR] BIG;
    uint32_t addr = physical(sector);
    memset(record, 0xff, sizeof record);
    for (uint32_t o = 0; o < SECTOR; o += 256)
        if (same(addr + o, record, 256)) {
            memcpy(record, data, n);
            if (program(addr + o, record) == 0 && same(addr + o, record, 256))
                return 0;
            break;
        }
    memset(blank, 0xff, sizeof blank);
    memcpy(blank, data, n);
    return write_sector(addr, blank);
}

#define MARK_MAGIC 0x324d4353u          /* "SCM2" */
typedef struct {
    uint32_t magic, addr;       /* sector being written, 0 = none */
    uint32_t content;           /* CRC-32 of COPY */
    uint32_t crc;
} mark_t;

static int add_mark(uint32_t addr, uint32_t content_crc)
{
    mark_t m = { MARK_MAGIC, addr, content_crc, 0 };
    m.crc = crc32(0, &m, sizeof m - 4);
    return add_record(MARKS, &m, sizeof m);
}

static int precious(uint32_t addr)
{
    return (addr >= PATCHES_START && addr < PATCHES_END) ||
        (addr >= physical(CONFIGS) &&
         addr < physical(CONFIGS) + CONFIG_SECTORS * SECTOR) ||
        addr == physical(DIRECTORY);
}

/* Ends the write that was cut, if any. Returns its sector. */
static uint32_t recover(void)
{
    static uint8_t copy[SECTOR] BIG;
    mark_t m, last = { 0 };
    uint32_t addr = physical(MARKS);
    for (uint32_t o = 0; o < SECTOR; o += 256) {
        if (flash_read(addr + o, 256, page))
            return 0;
        memcpy(&m, page, sizeof m);
        if (m.magic == MARK_MAGIC && m.crc == crc32(0, &m, sizeof m - 4))
            last = m;
    }
    addr = last.addr;
    if (!addr || addr % SECTOR || !precious(addr))
        return 0;
    if (flash_read(physical(COPY), SECTOR, copy) ||
        crc32(0, copy, SECTOR) != last.content)
        return 0;
    if (same(addr, copy, SECTOR)) {
        pending = 0;
        add_mark(0, 0);
        return 0;
    }
    note_fault(addr, AT_CUT, 1);
    if (write_sector(addr, copy)) {
        pending = 1;
        return 0;
    }
    pending = 0;
    add_mark(0, 0);
    return addr;
}

/* content goes to addr. The sector is not touched if the copy fails. The
 * first write since power on has one anyway: if these functions could not
 * write, only the copy would be lost. */
static int write_content(uint32_t addr)
{
    int e;
    int keep = precious(addr);
    if ((keep || !proven) && pending) {      /* not over the only good copy */
        recover();
        if (pending)
            return 1;
    }
    trace(6);
    if ((keep || !proven) && write_sector(physical(COPY), content))
        return 1;
    proven = 1;
    trace(7);
    if (keep && add_mark(addr, crc32(0, content, SECTOR)))
        return 1;
    trace(8);
    e = write_sector(addr, content);
    trace(9);
    if (keep && e)
        pending = 1;
    else if (keep)
        add_mark(0, 0);
    return e;
}

/* Instead of FUN_0000f8e4: writes n bytes keeping the rest of the sector.
 * 0 if it goes well. */
static int write_bytes(const uint8_t *from, uint32_t addr, uint32_t n)
{
    while (n) {
        uint32_t in = addr % SECTOR, k = min(n, SECTOR - in);
        int read = 1;
        for (uint32_t i = 0; i < TRIES && read; i++) {
            uint32_t k = options & SMALL_READS ? 256 : SECTOR;
            read = 0;
            for (uint32_t o = 0; o < SECTOR && !read; o += k)
                read = flash_read(addr - in + o, k, content + o);
            trace(3);
            /* Twice the same: a bad read here would be stored. */
            if (!read && !same(addr - in, content, SECTOR))
                read = 1;
            trace(4);
            if (read) {
                note_fault(addr - in, AT_READ, i + 1 < TRIES ? i + 1 : 0);
            }
        }
        if (read)
            return 1;
        if (!equal(content + in, from, k)) {    /* SAVE writes twice */
            memcpy(content + in, from, k);
            if (write_content(addr - in))
                return 1;
        }
        from += k;
        addr += k;
        n -= k;
    }
    return 0;
}

/* --- Where it hangs ---
 * When the main loop has not run for 3 s, the interrupts of the USB, which
 * go on, send what they have interrupted (op 12), a part every 50 ms:
 *   0: return code, pc, lr, xpsr (its low bits: the interrupt it was in,
 *      0 = the main program), r0-r3, r12
 *   1: sp, ICSR, the interrupts that are on, tick, BASEPRI and PRIMASK
 *   2: return addresses found in the stack
 *   3: state of the flash controller (last: reading it might not return) */
#define HANG_LIMIT (3000 * 600u)        /* thousands of cycles */
#define TICK       (*(volatile uint32_t *)0x20004c14u)
#define REG(a)     (*(volatile uint32_t *)(a))
extern uint8_t decoder_stack[32768];

void scenes_usb(const uint32_t *frame, uint32_t code)
{
    static uint32_t before, gap, part, v[10];
    static uint8_t out[48];
    uint32_t now = CYCLES, spent = min(now - before, 600000000u) / 1000, x;
    uint32_t top = 0x20004c00u, n = 0;

    before = now;
    if (!started)
        return;
    idle += spent;
    gap += spent;
    if (idle < HANG_LIMIT)
        return;
    usb_send();                 /* the rest: each part takes two transfers */
    if (gap < 50 * 600)
        return;
    gap = 0;
    memset(v, 0, sizeof v);
    v[0] = part;
    if (part == 0) {
        v[1] = code;
        v[2] = frame[6];
        v[3] = frame[5];
        v[4] = frame[7];
        for (uint32_t i = 0; i < 5; i++)
            v[5 + i] = frame[i];
    } else if (part == 1) {
        v[1] = (uint32_t)frame;
        v[2] = REG(0xe000ed04);
        for (uint32_t i = 0; i < 5; i++)
            v[3 + i] = REG(0xe000e100 + 4 * i);
        v[8] = TICK;
        __asm__ volatile("mrs %0, basepri" : "=r"(x));
        v[9] = x << 1;
        __asm__ volatile("mrs %0, primask" : "=r"(x));
        v[9] |= x;
    } else if (part == 2) {
        if (frame >= (uint32_t *)decoder_stack &&
            frame < (uint32_t *)(decoder_stack + sizeof decoder_stack))
            top = (uint32_t)decoder_stack + sizeof decoder_stack;
        for (const uint32_t *s = frame + 8; (uint32_t)s < top && n < 9; s++)
            if (*s & 1 && ((*s > 0x400 && *s < 0x50000) ||
                           (*s > 0x80370000u && *s < 0x80390000u)))
                v[1 + n++] = *s;
    } else {
        v[1] = INTR;
        v[2] = STS0;
        v[3] = FLEXSPI(0xf0);
        v[4] = FLEXSPI(0xe4);
        v[5] = FLEXSPI(0);
    }
    part = (part + 1) % 4;
    send_sysex(0x7e53430cu, out, pack7(out, (const uint8_t *)v, sizeof v));
    usb_send();
}

/* --- A fault of the processor ---
 * The firmware stays for ever in an empty loop, which also stops the USB.
 * Instead, this one attends the USB itself and sends op 13, a part every
 * 50 ms. It does not go back nor touch the flash.
 *   0: pc, lr, xpsr, r0-r3, r12, the fault (3-6)
 *   1: CFSR, HFSR, MMFAR, BFAR, sp, return code, tick, the code at pc (2)
 *   2: return addresses found in the stack
 *   3: r4-r11, and scene | enabled << 8 | stale << 9 | telling << 16 */
uint8_t fault_stack[8192] __attribute__((section(".big"), aligned(8)));
static uint32_t scene_state(void);

static int readable(uint32_t a, uint32_t n)
{
    return !(a & 3) && ((a >= 0x20000000u && a + n <= 0x20020000u) ||
                        (a >= 0x80000000u && a + n <= 0x82000000u));
}

__attribute__((noreturn))
void scenes_fault(const uint32_t *frame, uint32_t code, const uint32_t *high)
{
    static uint32_t v[4][10];
    static uint8_t out[48];
    uint32_t last, n = 1, sp = (uint32_t)frame, kind;

    __asm__ volatile("mrs %0, ipsr" : "=r"(kind));
    for (uint32_t i = 0; i < 4; i++)
        v[i][0] = i;
    if (readable(sp, 32)) {
        uint32_t pc = frame[6] & ~3u;
        v[0][1] = frame[6];
        v[0][2] = frame[5];
        v[0][3] = frame[7];
        for (uint32_t i = 0; i < 5; i++)
            v[0][4 + i] = frame[i];
        if (pc < 0x7fff8u || readable(pc, 8)) {
            v[1][8] = REG(pc);
            v[1][9] = REG(pc + 4);
        }
        for (uint32_t s = sp + 32; n < 10 && s < sp + 2048 && readable(s, 4);
             s += 4) {
            uint32_t x = REG(s);
            if (x & 1 && ((x > 0x400 && x < 0x50000) ||
                          (x > 0x80370000u && x < 0x80390000u)))
                v[2][n++] = x;
        }
    }
    v[0][9] = kind;
    v[1][1] = REG(0xe000ed28);
    v[1][2] = REG(0xe000ed2c);
    v[1][3] = REG(0xe000ed34);
    v[1][4] = REG(0xe000ed38);
    v[1][5] = sp;
    v[1][6] = code;
    v[1][7] = TICK;
    for (uint32_t i = 0; i < 8; i++)
        v[3][1 + i] = high[i];
    v[3][9] = scene_state();
    DWT_ON();
    last = CYCLES;
    for (uint32_t part = 0;;) {
        uint32_t pending = REG(0xe000e20c) & 3u << 16;  /* 112 and 113 */
        if (pending) {
            REG(0xe000e28c) = pending;
            if (pending & 1u << 16)
                FN(0x000306b8, void, void)();
            if (pending & 1u << 17)
                FN(0x000306ac, void, void)();
        }
        usb_send();             /* each part takes two transfers */
        if (CYCLES - last < 50 * 600000u)
            continue;
        last = CYCLES;
        send_sysex(0x7e53430du, out, pack7(out, (const uint8_t *)v[part],
                                           sizeof v[part]));
        part = (part + 1) % 4;
    }
}

/* Stores the last failure, when the flash works again. */
static void store_fault(void)
{
    static fault_t f;
    if (!fault.magic)
        return;
    f = fault;
    fault.magic = 0;
    f.crc = crc32(0, &f, sizeof f - 4);
    if (add_record(FAULTS, &f, sizeof f))
        fault.magic = 0;                /* not again and again */
}

int flash_write(const void *src, uint32_t addr, uint32_t n)
{
    int e;
    DWT_ON();
    if (!started) {
        started = 1;
        recover();
    }
    e = write_bytes(src, addr, n);
    trace(10);
    if (precious(addr - addr % SECTOR))
        failed = e;
    return e;
}

/* Reads in pieces that do not cross 256 bytes, through an aligned buffer.
 * Returns 1 if it goes well. */
static int flash_bytes(uint32_t addr, void *out, uint32_t n)
{
    static uint8_t piece[256] __attribute__((aligned(8)));
    uint8_t *o = out;
    while (n) {
        uint32_t in = addr % 256, k = min(n, 256 - in);
        if (flash_read(addr - in, 256, piece))
            return 0;
        memcpy(o, piece + in, k);
        o += k;
        addr += k;
        n -= k;
    }
    return 1;
}

/* The same from a position of the store. */
static int store_read(uint32_t pos, void *out, uint32_t n)
{
    uint8_t *o = out;
    while (n) {
        uint32_t sector = physical(pos / SECTOR);
        uint32_t k = min(n, SECTOR - pos % SECTOR);
        if (!sector || !flash_bytes(sector + pos % SECTOR, o, k))
            return 0;
        o += k;
        pos += k;
        n -= k;
    }
    return 1;
}

/* Records (little endian; tools/scene_store.py builds them too). */
#define PIECES 4
typedef struct {
    uint32_t magic;             /* FILE_MAGIC, or OLD_FILE up to version 22 */
    uint32_t check;             /* old: the only sector where it starts */
    uint32_t bytes;             /* packets: 16-bit length and data */
    uint32_t samples;           /* per channel, without the skipped ones */
    uint16_t skip;              /* samples to drop at the start */
    uint8_t channels, pieces;
    struct { uint16_t sector, sectors; } piece[PIECES];
    char name[24];              /* old: 40, from piece on */
    uint32_t crc;               /* of what goes before */
} file_t;
#define FILE_MAGIC 0x47435341u  /* "ASCG" */
#define OLD_FILE   0x46435341u  /* "ASCF" */
#define FILES 64
_Static_assert(sizeof(file_t) == 64, "file_t");

/* NEXT, only in a scene: when its audio ends, the pedal goes to the next
 * number. Scenes that follow one another so are a sequence. */
enum { USED = 1, MONO = 2, LOWPASS = 4, HIGHPASS = 8, NEXT = 16,
       ONE_VOLUME = 32,         /* only of the patch: Patch Volume, GLOBAL */
       TARGETS = 64 };          /* and this: some footswitch has targets */
typedef struct {
    uint8_t flags, file;        /* file: number + 1, 0 = none */
    uint8_t volume;
    uint8_t times;              /* it sounds, + 1; 0: not set, once */
    uint16_t power_mask, power; /* modules with their own state, and it */
    uint16_t bytes;             /* of its values */
} scene_t;
#define SCENES 17               /* 0 is the patch */
#define VALUES 1808             /* 1876 up to version 23, 1844 up to 28 */
typedef struct {
    uint32_t magic;             /* CONFIG_MAGIC */
    uint8_t volume;             /* general volume */
    int8_t balance;             /* -100: only left, 100: only right */
    uint16_t flags;             /* all of them but USED and NEXT */
    scene_t scene[SCENES - 1];
    /* What is not as in the stored patch, scene after scene: a byte with
     * module << 4 | parameter (or THE_EFFECT), and the value, 7 bits per
     * byte from the lowest, with the top bit in all but the last. */
    uint8_t value[VALUES];
    uint16_t all_high, all_low;         /* cutoffs for all, Hz; 0: not set */
    uint16_t high[SCENES - 1];          /* of the high-pass of each scene */
    uint16_t low[SCENES - 1];           /* and of its low-pass */
    uint32_t crc;
} config_t;
#define THE_EFFECT 15
#define CONFIG_MAGIC 0x33435341u
#define CONFIG_SIZE 2048
_Static_assert(sizeof(config_t) == CONFIG_SIZE, "config_t");

#define FULL_VOLUME 100
#define STEP 2

static config_t config;         /* as stored, of the loaded patch */
static int enabled;             /* the loaded patch has scenes */
static int stale = 1;           /* config is to be read again */
static int loaded = 1;          /* and another patch has been loaded */
static uint8_t scene;
/* Volumes in use: general and of each scene. They last until another patch
 * is loaded; any SAVE stores them all. */
static uint8_t general, levels[SCENES];
/* As the patch has it. */
typedef struct {
    uint16_t pressed[2];        /* 0: the volume, 1: what is assigned */
    uint8_t module[8], effect[8], param[8];     /* 4 of each pedal */
    uint8_t low[2], high[2], curve[2];          /* of the volume */
    uint8_t from[8], to[8], shape[8];
} exp_t;
_Static_assert(sizeof(exp_t) == 58, "exp_t");
#define NOTHING 255             /* as the module of an assignment */
typedef struct {
    uint16_t module[3], effect[3], param[3];
} quick_t;
typedef struct {
    uint16_t effect[MODULES], param[MODULES][PARAMS];
    uint16_t order[MODULES];
    uint8_t on[MODULES];
    exp_t exp;
    quick_t quick;
    uint16_t volume;            /* Patch Volume */
} modules_t;
/* After the modules, in the place of a value: the order of the chain, if it
 * is not that of the patch, as a number under 9! (3 bytes). Versions before 26
 * skip it. */
#define THE_ORDER (MODULES << 4)
#define ORDERS    362880u
/* The Patch Volume, if it is not that of the patch. Versions before 38 skip
 * it. */
#define THE_VOLUME (THE_ORDER + 1)
/* And then each byte of exp_t that is not that of the patch. Versions before
 * 27 skip them. */
#define THE_EXP   (THE_ORDER + 16)
#define THE_QUICK (THE_EXP + 64)        /* and each number of quick_t */
#define QUICKS    (sizeof(quick_t) / 2)
/* The scenes are relative to the stored patch, and not to scene 0 as it is
 * now: what is changed in scene 0 does not reach them. Storing the patch
 * rewrites them (keep_scenes). */
static modules_t stored;        /* the patch as it was loaded */
static modules_t zero;          /* scene 0, as it was on leaving it */

static uint32_t config_pos(uint32_t slot)
{
    return CONFIGS * SECTOR + slot * CONFIG_SIZE;
}

/* What the external footswitches 4 and 5 turn on and off in each scene, 0
 * included: a bit for each module, 9 for each footswitch. With TARGETS they
 * are at the end of value, 3 bytes for each scene; without it nobody has any
 * and the values have all the room. */
#define TARGET_BYTES (3 * SCENES)

static uint32_t room(const config_t *c)
{
    return c->flags & TARGETS ? VALUES - TARGET_BYTES : VALUES;
}

static uint32_t targets(const config_t *c, uint32_t s)
{
    const uint8_t *t = c->value + VALUES - TARGET_BYTES + 3 * s;
    return c->flags & TARGETS ? t[0] | t[1] << 8 | (t[2] & 3u) << 16 : 0;
}

static int config_ok(const config_t *c)
{
    return c->magic == CONFIG_MAGIC && c->crc == crc32(0, c, sizeof *c - 4);
}

static int config_write(uint32_t slot, config_t *c)
{
    uint32_t pos = config_pos(slot);
    if (c->magic == CONFIG_MAGIC)
        c->crc = crc32(0, c, sizeof *c - 4);
    return flash_write(c, physical(pos / SECTOR) + pos % SECTOR,
                       sizeof *c) == 0;
}

/* --- Player --- */
#define RING 65536u             /* stereo samples: 1.5 s */
#define FRAME 960u
#define PRIME 7                 /* frames ready, the first already sounding */
#define STATE_SIZE 28672
static int16_t ring[2 * RING] BIG;
static uint8_t decoder[STATE_SIZE] BIG;
static int16_t pcm[2 * FRAME] BIG;
static uint8_t packet[1280] BIG;

static file_t opened;           /* its entry in the directory */
static struct {
    uint32_t pos, end;          /* in the file */
    uint32_t skip, left;        /* samples to drop, and to decode */
    uint32_t channels;
    uint32_t again;             /* times it starts over */
    uint32_t first, samples;    /* skip and left at the start */
    int decoding;
} file;
static uint32_t wanted;         /* file to start, + 1 */
static int wanted_mono;
static uint32_t wanted_times;
#define MOST_TIMES 32u
/* Shared with the interrupt. */
static volatile uint32_t written, read;         /* samples, not wrapped */
static volatile uint32_t last;  /* where it ends; ~0: not known yet */
static volatile int active, stop;
static volatile int complete;   /* decoded to its end: not a damaged file */
static volatile int finished;   /* the audio has sounded all its times */
/* The audio of the next scene of a sequence, behind this one in the ring. */
static volatile int joined;     /* it is there, */
static volatile uint32_t join_at; /* from here, */
static volatile int crossed;    /* and it sounds: the scene has to follow */
static int unjoinable;          /* it cannot be: with the end of this one */
static int muted;               /* with the encoder, all the scenes */
static volatile int32_t target[2];      /* gain, 65536 = 1: left, right */
static int32_t gain[2];
static uint32_t slowest, gaps_heard;            /* measurements */

/* The settings that sound: the stored ones, or those being changed in
 * GLOBAL -> Scenes before STORE (version 33, asked by the user). */
static const config_t *heard = &config;

static volatile int32_t target_after[2];        /* of the joined one */

static void gain_of(uint32_t s, volatile int32_t *to)
{
    /* Squares of both volumes, up to 12 dB: 70 and 70 is about 1. */
    uint32_t g = general * general, l = levels[s] * levels[s];
    uint32_t full = (uint32_t)(((uint64_t)g * l * 4 * 65536) / 100000000u);
    int32_t b = heard->balance;
    /* The balance only lowers the other side, squared as the volumes. */
    for (int c = 0; c < 2; c++) {
        uint32_t less = min(c ? (b < 0 ? -b : 0) : (b > 0 ? b : 0), 100);
        to[c] = muted ? 0 : (int32_t)(
            (uint64_t)full * (100 - less) * (100 - less) / 10000);
    }
}

static void set_gain(void)
{
    gain_of(scene, target);
    gain_of(min(scene + 1, SCENES - 1), target_after);
}

/* --- Filters of the audio file ---
 * A high-pass and a low-pass of the scene, and then those of the patch.
 * Second order, Q 0.707, as the Hi Cut of the CAB block (FUN_129F4C of the
 * SHARC: the same bilinear transform). Only the file goes through them. They
 * are state variable filters because, with whole numbers, the direct form is
 * not exact enough at 20 Hz. No floating point in the audio interrupt. */
#define LOWEST  20
#define HIGHEST 20000
#define EXTRA   12              /* bits under those of the file */
#define FILTERS 4
/* Between filters, twice what the file can have. The worst signal takes a
 * filter at 20000 Hz to 7.6 times its input, and there is room for 8. */
#define MOST    (1 << 28)
#define DAMPING 1518729429      /* 1 / 0.707, 2^30 = 1 */
typedef struct {
    int32_t a1, a2, a3;         /* 2^31 = 1 */
    int high;
    uint32_t from;              /* its place in wanted_filter */
    struct { int32_t s1, s2; uint32_t rest1, rest2; } channel[2];
} filter_t;
static filter_t filter[FILTERS];
static volatile uint32_t filters;       /* in use */
static volatile int mono_all;   /* after them, and before the balance */
static int wanted_mono_all;
static struct { uint32_t on, high, hz; } wanted_filter[FILTERS];

static int32_t q31(double v)
{
    v *= 2147483648.0;
    return v >= 2147483647.0 ? 2147483647 : (int32_t)v;
}

static void set_filter(filter_t *f, int high, uint32_t hz)
{
    double w, s = 0, k = 0, t = 1, d;   /* k: cosine */
    memset(f, 0, sizeof *f);
    f->high = high;
    hz = hz < LOWEST ? LOWEST : min(hz, HIGHEST);
    w = 3.14159265358979324 * hz / 44100;
    for (int i = 0; i < 24; i++) {      /* series of the cosine and sine */
        if (i & 1)
            s += i & 2 ? -t : t;
        else
            k += i & 2 ? -t : t;
        t *= w / (i + 1);
    }
    d = 1 + s * k / 0.707;
    f->a1 = q31(k * k / d);
    f->a2 = q31(s * k / d);
    f->a3 = q31(s * s / d);
}

/* Main loop, with no audio sounding. */
static uint32_t new_filters(filter_t *to)
{
    uint32_t n = 0;
    for (uint32_t i = 0; i < FILTERS; i++)
        if (wanted_filter[i].on && wanted_filter[i].hz) {
            set_filter(&to[n], wanted_filter[i].high, wanted_filter[i].hz);
            to[n++].from = i;
        }
    return n;
}

static void set_filters(void)
{
    filters = 0;
    filters = new_filters(filter);
    mono_all = wanted_mono_all;
}

static struct {                 /* of the joined one */
    filter_t filter[FILTERS];
    uint32_t filters;
    int mono_all;
} after;

/* The same while the audio sounds (version 33, asked by the user: a STORE
 * changed them only when the scene started again). A filter that stays
 * keeps its state, so it does not click; the audio interrupt takes the new
 * ones all at once. */
static void retune(void)
{
    static filter_t next_filter[FILTERS];
    uint32_t n = 0, masked;
    for (uint32_t i = 0; i < FILTERS; i++) {
        filter_t *f = &next_filter[n];
        if (!wanted_filter[i].on || !wanted_filter[i].hz)
            continue;
        set_filter(f, wanted_filter[i].high, wanted_filter[i].hz);
        f->from = i;
        for (uint32_t k = 0; k < filters; k++)
            if (filter[k].from == i)
                memcpy(f->channel, filter[k].channel, sizeof f->channel);
        n++;
    }
    __asm__ volatile("mrs %0, primask\n cpsid i" : "=r"(masked));
    memcpy(filter, next_filter, n * sizeof *filter);
    filters = n;
    mono_all = wanted_mono_all;
    __asm__ volatile("msr primask, %0" : : "r"(masked));
}

/* Sample of a channel, with EXTRA bits more. What each division leaves is
 * added to the next one: without it, low cutoffs would not get to 0. */
FAST static int32_t filtered(filter_t *f, uint32_t channel, int32_t x)
{
    int32_t s1 = f->channel[channel].s1, s2 = f->channel[channel].s2;
    int32_t v = x - s2, v1, v2;
    int64_t a = (int64_t)f->a1 * s1 + (int64_t)f->a2 * v +
        f->channel[channel].rest1;
    int64_t b = (int64_t)f->a2 * s1 + (int64_t)f->a3 * v +
        f->channel[channel].rest2;
    int64_t out;
    f->channel[channel].rest1 = (uint32_t)a & 0x7fffffff;
    f->channel[channel].rest2 = (uint32_t)b & 0x7fffffff;
    v1 = (int32_t)(a >> 31);
    v2 = s2 + (int32_t)(b >> 31);
    f->channel[channel].s1 = (int32_t)(2 * (int64_t)v1 - s1);
    f->channel[channel].s2 = (int32_t)(2 * (int64_t)v2 - s2);
    out = f->high ? (int64_t)x - v2 - ((int64_t)v1 * DAMPING >> 30) : v2;
    return out > MOST ? MOST : out < -MOST ? -MOST : (int32_t)out;
}

static void play(uint32_t f, int mono, uint32_t times)
{
    file.decoding = 0;
    wanted = times ? f : 0;
    wanted_times = min(times, MOST_TIMES);
    wanted_mono = mono;
    stop = 1;                   /* first: then the interrupt cannot set it */
    finished = joined = crossed = 0;
    unjoinable = 0;
}

static int rewind_file(void)
{
    file.pos = 0;
    file.skip = file.first;
    file.left = file.samples;
    return opus_decoder_init((OpusDecoder *)decoder, 48000,
                             file.channels) == 0;
}

/* Reads from a position of the opened file. Returns 1 if it goes well. */
static int file_read(void *out, uint32_t pos, uint32_t n)
{
    uint8_t *o = out;
    for (uint32_t i = 0; i < opened.pieces && n; i++) {
        uint32_t size = opened.piece[i].sectors * SECTOR, k;
        if (pos >= size) {
            pos -= size;
            continue;
        }
        k = min(n, size - pos);
        if (!store_read(opened.piece[i].sector * SECTOR + pos, o, k))
            return 0;
        o += k;
        n -= k;
        pos = 0;
    }
    return n == 0;
}

/* The pieces are where there can be files, hold it all and have not been
 * erased or written by something else: noise would sound. */
static int file_ok(file_t *d)
{
    uint32_t size = 0, check = 0, crc;
    if (d->magic == OLD_FILE) {
        uint32_t sector = d->check;
        if (sector >= 347 || d->bytes > SECTOR * 241)
            return 0;
        d->pieces = 1;
        d->piece[0].sector = sector;
        d->piece[0].sectors = (d->bytes + SECTOR - 1) / SECTOR;
    } else if (d->magic != FILE_MAGIC) {
        return 0;
    }
    if (d->pieces < 1 || d->pieces > PIECES || !d->bytes)
        return 0;
    for (uint32_t i = 0; i < d->pieces; i++) {
        uint32_t from = d->piece[i].sector, n = d->piece[i].sectors, r = 0;
        while (r < FILE_RUNS && !(from >= file_runs[r][0] &&
                                  from + n <= file_runs[r][1]))
            r++;
        if (!n || r == FILE_RUNS)
            return 0;
        size += n * SECTOR;
        if (d->magic == FILE_MAGIC) {
            static uint8_t start[SECTOR] BIG;
            if (!store_read(from * SECTOR, start, SECTOR))
                return 0;
            crc = crc32(0, start, SECTOR);
            check = crc32(check, &crc, sizeof crc);
        }
    }
    return d->bytes <= size && (d->magic == OLD_FILE || check == d->check);
}

static void decode_frame(void)
{
    uint16_t n;
    int got;
    uint32_t from, count, start = CYCLES, spent;

    if (file.pos + 2 > file.end || !file_read(&n, file.pos, 2) ||
        n > sizeof packet || file.pos + 2 + n > file.end ||
        !file_read(packet, file.pos + 2, n))
        goto finish;
    file.pos += 2 + n;
    got = opus_decode((OpusDecoder *)decoder, packet, n, pcm, FRAME, 0);
    if (got <= 0)
        goto finish;
    from = min(file.skip, got);
    file.skip -= from;
    count = min(got - from, file.left);
    file.left -= count;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t w = (written + i) % RING, s = from + i;
        int32_t l, r;
        if (file.channels == 2) {
            l = pcm[2 * s];
            r = pcm[2 * s + 1];
            if (wanted_mono)
                l = r = (l + r) / 2;
        } else {
            l = r = pcm[s];
        }
        ring[2 * w] = l;
        ring[2 * w + 1] = r;
    }
    written += count;
    spent = CYCLES - start;
    if (spent > slowest)
        slowest = spent;
    if (file.left)
        return;
    if (file.again && rewind_file()) {  /* goes on without a gap */
        file.again--;
        return;
    }
finish:
    file.decoding = 0;
    complete = !file.left && !file.again;
    last = written;
}

/* Gets a file ready to be decoded from its start. */
static int find_file(uint32_t f, uint32_t times)
{
    static file_t d;
    if (f >= FILES || !store_read(DIRECTORY * SECTOR + f * sizeof d, &d,
                                  sizeof d) ||
        d.crc != crc32(0, &d, sizeof d - 4) ||
        d.channels < 1 || d.channels > 2 || !d.samples ||
        opus_decoder_get_size(d.channels) > STATE_SIZE || !file_ok(&d))
        return 0;
    opened = d;
    file.end = d.bytes;
    file.first = d.skip;
    file.samples = d.samples;
    file.channels = d.channels;
    file.again = times - 1;
    return rewind_file();
}

/* It sounds with the first frame; scenes_tick decodes the others at once. */
static void open_file(uint32_t f)
{
    if (!find_file(f, wanted_times))
        return;
    set_filters();
    file.decoding = 1;
    written = read = 0;
    last = ~0u;
    while (file.decoding && !written)
        decode_frame();
    gain[0] = target[0];
    gain[1] = target[1];
    if (written) {
        stop = 0;
        active = 1;
    }
}

/* Audio interrupt: adds a block to the stereo USB audio, which then goes
 * to the DSP. out is the block of the mono ARM voice. Returns 0 to let the
 * original voice run. */
/* The joined audio starts to sound. */
FAST static void cross(void)
{
    memcpy(filter, after.filter, sizeof filter);
    filters = after.filters;
    mono_all = after.mono_all;
    for (uint32_t c = 0; c < 2; c++)
        gain[c] = target[c] = target_after[c];
    joined = 0;
    crossed = 1;
}

FAST int scenes_audio(int32_t *out, uint32_t n)
{
    uint32_t many = filters;
    int mono = mono_all;
    int32_t *usb = USB_BLOCK, g[2], goal[2], step[2];
    uint32_t have, count, turn;
    int ending = stop;

    audio_calls++;
    stop = 0;
    if (!active)
        return 0;
    for (uint32_t c = 0; c < 2; c++) {
        g[c] = gain[c];
        goal[c] = ending ? 0 : target[c];
        step[c] = (goal[c] - g[c]) / (int32_t)n;
        gain[c] = goal[c];
    }
    have = min(written, last) - read;
    count = min(have, n);
    turn = joined && !ending ? join_at - read : ~0u;
    for (uint32_t i = 0; i < n; i++) {
        out[i] = 0;
        if (i >= count)
            continue;
        if (i == turn) {
            cross();
            many = filters;
            mono = mono_all;
            for (uint32_t c = 0; c < 2; c++) {
                g[c] = gain[c];
                step[c] = 0;
            }
        }
        int32_t v[2];
        for (uint32_t c = 0; c < 2; c++) {
            v[c] = ring[2 * ((read + i) % RING) + c] * (1 << EXTRA);
            for (uint32_t k = 0; k < many; k++)
                v[c] = filtered(&filter[k], c, v[c]);
        }
        if (mono)               /* each up to 2^28: the sum fits */
            v[0] = v[1] = (v[0] + v[1]) / 2;
        for (uint32_t c = 0; c < 2; c++) {
            g[c] += step[c];
            int64_t sum = usb[2 * i + c] +
                (((int64_t)v[c] * g[c]) >> (8 + EXTRA));
            usb[2 * i + c] = sum > 0x7ffff0 ? 0x7ffff0
                : sum < -0x7ffff0 ? -0x7ffff0 : sum;
        }
    }
    read += count;
    if (turn <= count && joined)        /* right at the end of the block */
        cross();
    if (ending || read == last) {
        active = 0;
        /* A damaged file is cut: a sequence stays there. */
        finished = !ending && complete;
    }
    else if (count < n)
        gaps_heard++;
    return 1;
}

/* --- Scenes --- */
static const scene_t *current(void) { return &config.scene[scene - 1]; }

/* Filters and mono of the scene, for the next file or retune(). */
static void choose_filters(uint32_t s)
{
    const config_t *c = heard;
    wanted_mono_all = (c->flags & MONO) != 0;
    for (uint32_t i = 0; i < FILTERS; i++) {
        uint32_t high = !(i & 1), all = i >= 2;
        wanted_filter[i].high = high;
        wanted_filter[i].on = (all ? c->flags : c->scene[s - 1].flags) &
            (high ? HIGHPASS : LOWPASS);
        wanted_filter[i].hz = all ? (high ? c->all_high : c->all_low) :
            (high ? c->high : c->low)[s - 1];
    }
}

static uint32_t times_of(const scene_t *s)
{
    return s->times ? s->times - 1u : 1u;
}

static void start_audio(void)
{
    if (scene == 0) {
        play(0, 0, 0);
        return;
    }
    set_gain();
    choose_filters(scene);
    play(current()->file, (heard->scene[scene - 1].flags & MONO) != 0,
         times_of(current()));
}

/* The same audio with the settings of the scene as they are now. */
static void sound_again(void)
{
    set_gain();
    if (scene) {
        choose_filters(scene);
        wanted_mono = (heard->scene[scene - 1].flags & MONO) != 0;
        retune();
    }
}

/* Each digit, in base MODULES - i: which of the ones left goes in i. */
static uint32_t order_number(const uint16_t *order)
{
    uint32_t n = 0;
    for (uint32_t i = 0; i < MODULES; i++) {
        uint32_t digit = 0;
        for (uint32_t j = i + 1; j < MODULES; j++)
            digit += order[j] < order[i];
        n = n * (MODULES - i) + digit;
    }
    return n;
}

/* Always a right order: the firmware stops for ever with a wrong one. */
static void number_order(uint32_t n, uint16_t *order)
{
    uint32_t left = (1 << MODULES) - 1, digit[MODULES];
    for (uint32_t i = MODULES; i--; n /= MODULES - i)
        digit[i] = n % (MODULES - i);
    for (uint32_t i = 0; i < MODULES; i++)
        for (uint32_t m = 0; m < MODULES; m++)
            if (left >> m & 1 && !digit[i]--) {
                order[i] = m;
                left &= ~(1u << m);
                break;
            }
}

/* The firmware stops for ever with a wrong one. */
static int exp_ok(const exp_t *e)
{
    for (uint32_t i = 0; i < 2; i++)
        if (e->pressed[i] > 1 || e->low[i] > 100 || e->high[i] > 100 ||
            e->curve[i] > 2)
            return 0;
    for (uint32_t i = 0; i < 8; i++) {
        uint32_t m = e->module[i];
        if (e->from[i] > 100 || e->to[i] > 100 || e->shape[i] > 2)
            return 0;
        if (m != NOTHING && (m >= MODULES || e->effect[i] >= EFFECTS(m) ||
                             e->param[i] >= param_count(m, e->effect[i])))
            return 0;
    }
    return 1;
}

static int quick_ok(const quick_t *q)
{
    for (uint32_t i = 0; i < 3; i++) {
        uint32_t m = q->module[i];
        if (m < MODULES ? q->effect[i] >= EFFECTS(m) ||
                          q->param[i] >= param_count(m, q->effect[i])
                        : m != 12 && m != 13 && m != NOTHING)
            return 0;
    }
    return 1;
}

static void read_modules(modules_t *t)
{
    t->volume = PATCH_VOLUME;
    t->quick = *QUICK;
    t->exp = *EXP;
    memcpy(t->order, ORDER, sizeof t->order);
    for (uint32_t m = 0; m < MODULES; m++) {
        t->effect[m] = EFFECT(m);
        t->on[m] = IS_ON(m);
        for (uint32_t p = 0; p < PARAMS; p++)
            t->param[m][p] = PARAM(m, p);
    }
}

/* Reads the scenes of the loaded patch if needed. */
/* See tell_editor. */
#define AFTER_SCENE 100u        /* ms; several presses are told once */
#define AFTER_SAVE  500u        /* the editor changes its copy after asking */
static void tell_later(uint32_t wait);
static uint32_t telling;
static int one_volume;         /* ONE_VOLUME, as it sounds now */
static int saved;               /* SAVE loads the patch again */

static void refresh(void)
{
    uint32_t slot = SLOT;
    if (!stale)
        return;
    stale = 0;
    scene = 0;
    if (!saved)
        muted = 0;
    play(0, 0, 0);
    if (loaded)
        read_modules(&stored);
    loaded = 0;
    enabled = slot < USER_PATCHES &&
        store_read(config_pos(slot), &config, sizeof config) &&
        config_ok(&config);
    one_volume = enabled && (config.flags & ONE_VOLUME);
    telling = 0;
    if (enabled)
        tell_later(saved ? AFTER_SAVE : AFTER_SCENE);
    saved = 0;
    general = enabled ? min(config.volume, FULL_VOLUME) : 0;
    for (uint32_t s = 1; s < SCENES; s++)
        levels[s] = min(config.scene[s - 1].volume, FULL_VOLUME);
}

static uint32_t params_of(uint32_t m, uint32_t effect)
{
    return min(param_count(m, effect), PARAMS);
}

/* State of the modules in scene s (1-16). */
/* sounding: to play it. A module that the scene does not turn on or off
 * stays as it was in scene 0, not as it is stored: CTRL only changes the
 * scene (version 33, asked by the user: with FX1 turned on and the patch not
 * stored, going to a scene turned it off). */
static void scene_modules(uint32_t s, modules_t *t, int sounding)
{
    const scene_t *c = &config.scene[s - 1];
    uint32_t at = 0, end;
    *t = stored;
    for (uint32_t m = 0; m < MODULES; m++)
        if (c->power_mask >> m & 1)
            t->on[m] = c->power >> m & 1;
        else if (sounding)
            t->on[m] = zero.on[m];
    for (uint32_t i = 1; i < s; i++)
        at += config.scene[i - 1].bytes;
    end = min(at + c->bytes, room(&config));
    while (at < end) {
        uint32_t where = config.value[at++], value = 0, shift = 0;
        uint32_t m = where >> 4, p = where & 15;
        while (at < end) {
            uint8_t b = config.value[at++];
            value |= (b & 0x7f) << shift;
            shift += 7;
            if (b < 0x80 || shift > 14)
                break;
        }
        if (where == THE_ORDER && value < ORDERS)
            number_order(value, t->order);
        if (where == THE_VOLUME && value < 256)
            t->volume = value;
        if (where >= THE_EXP && where - THE_EXP < sizeof t->exp)
            ((uint8_t *)&t->exp)[where - THE_EXP] = value;
        if (where >= THE_QUICK && where - THE_QUICK < QUICKS)
            ((uint16_t *)&t->quick)[where - THE_QUICK] = value;
        if (m >= MODULES)
            continue;
        if (p != THE_EFFECT)
            t->param[m][p] = value;
        else if (value < EFFECTS(m))
            t->effect[m] = value;
    }
    if (memcmp(&t->exp, &stored.exp, sizeof t->exp) && !exp_ok(&t->exp))
        t->exp = stored.exp;
    if (memcmp(&t->quick, &stored.quick, sizeof t->quick) &&
        !quick_ok(&t->quick))
        t->quick = stored.quick;
}

/* Only sends what differs from the current state. */
/* An assignment to an effect that is not in use goes to the same parameter of
 * the one in use, as on loading a patch. The screen of the pedal shows it so
 * even if it is not: without this it seems right and does nothing. */
static void exp_in_use(void)
{
    for (uint32_t i = 0; i < 8; i++) {
        uint32_t m = EXP->module[i];
        if (m < MODULES && EXP->effect[i] != EFFECT(m)) {
            EXP->effect[i] = EFFECT(m);
            if (EXP->param[i] >= param_count(m, EFFECT(m)))
                EXP->param[i] = 0;
        }
    }
}

/* If it moves a parameter, it goes to where the pedal is, as on loading a
 * patch. If it is the volume it waits for the pedal to move: a scene must not
 * start in silence because the pedal was up. */
static void apply_exp(const exp_t *e)
{
    uint32_t was = EXP->pressed[0];
    memcpy(EXP, e, sizeof *e);
    exp_in_use();
    if (e->pressed[0] != was)
        set_exp(0, e->pressed[0]);
    if (e->pressed[0])
        move_exp(exp_place(1), 0);
}

/* If the effect is not the one in use, the first parameter of that one: what
 * the firmware does on drawing them. */
static void quick_in_use(void)
{
    for (uint32_t i = 0; i < 3; i++) {
        uint32_t m = QUICK->module[i];
        if (m < MODULES && QUICK->effect[i] != EFFECT(m)) {
            QUICK->effect[i] = EFFECT(m);
            QUICK->param[i] = 0;
        }
    }
}


static void apply(const modules_t *t)
{
    if (t->volume != PATCH_VOLUME)
        set_volume(t->volume);
    if (memcmp(t->order, ORDER, sizeof t->order))
        set_order(t->order);
    for (uint32_t m = 0; m < MODULES; m++) {
        uint32_t effect = t->effect[m], n = params_of(m, effect);
        if (effect != EFFECT(m))        /* with its default parameters */
            set_module(m, effect, t->on[m]);
        /* Twice: setting a parameter can move another one linked to it. */
        for (uint32_t i = 0; i < 2 * n; i++) {
            uint32_t p = i % n, value = t->param[m][p];
            if (value != PARAM(m, p) && value <= param_max(m, effect, p))
                set_param(m, effect, p, value);
        }
        if (t->on[m] != IS_ON(m))
            set_module(m, effect, t->on[m]);
    }
    apply_exp(&t->exp);
    memcpy(QUICK, &t->quick, sizeof t->quick);
    quick_in_use();
}

/* --- The editor's copy of the patch ---
 *
 * Ampero Editor writes the values it receives in its current copy of the
 * patch. Storing makes it a new copy, but its knobs keep looking at the old
 * one until it is told that a patch has been loaded. And after that notice it
 * shows its own list, without asking. So: that notice and then every value.
 * See docs/scenes.md. */
#define USB_READY   (*(volatile uint16_t *)0x202002eau)
#define USB_WRITTEN (*(volatile uint16_t *)0x202002ecu)     /* output queue */
#define USB_SENT    (*(volatile uint16_t *)0x202002eeu)
static uint32_t tell_from, tell_wait;

static void tell_later(uint32_t wait)
{
    telling = 1;
    tell_from = TICK;
    tell_wait = wait;
}

/* 1 if it is a time that follows the tempo. The firmware sends it multiplied,
 * not as it is in the patch. */
static int follows_tempo(uint32_t m, uint32_t effect, uint32_t p)
{
    uint16_t v[PARAMS][3];      /* switch, time, factor */
    uint32_t n = tempo_params(m, effect, v);
    for (uint32_t i = 0; i < n; i++)
        if (v[i][1] == p && PARAM(m, v[i][0]))
            return 1;
    return 0;
}

/* One module each time, with the queue empty: it drops what does not fit. */
static void widen(const uint8_t *from, uint16_t *to)
{
    for (uint32_t i = 0; i < 4; i++)
        to[i] = from[i];
}

/* Steps 0 and 1 of the pedal 0, and then of the 1. */
static void tell_exp(uint32_t step)
{
    const exp_t *e = EXP;
    uint32_t i = step >> 1, at = i * 4;
    uint16_t a[4], b[4], c[4];
    if (!memcmp(e, &stored.exp, sizeof *e))
        return;         /* the editor has it: it comes with the patch */
    if (step & 1) {
        widen(e->from + at, a);
        widen(e->to + at, b);
        widen(e->shape + at, c);
        send_exp_range(i, 1, a, b, c);
        return;
    }
    widen(e->module + at, a);
    widen(e->effect + at, b);
    widen(e->param + at, c);
    send_exp_to(i, a, b, c);
    if (i == 0) {
        a[0] = e->low[0], b[0] = e->high[0], c[0] = e->curve[0];
        send_exp_range(0, 0, a, b, c);
        send_exp(0, e->pressed[0]);
    }
}

static void tell_quick(void)
{
    const quick_t *q = QUICK;
    if (memcmp(q, &stored.quick, sizeof *q))
        for (uint32_t i = 0; i < 3; i++)
            send_quick(i, q->module[i], q->effect[i], q->param[i]);
}

static void tell_editor(void)
{
    if (!telling || TICK - tell_from < tell_wait || MUTED ||
        USB_READY != 1 || USB_WRITTEN != USB_SENT)
        return;
    tell_wait = 0;
    if (telling == 1) {
        send_loaded(SLOT);
        send_order(ORDER);
    } else if (telling == MODULES + 7) {
        send_volume(PATCH_VOLUME);
    } else if (telling == MODULES + 6) {
        tell_quick();
    } else if (telling > MODULES + 1) {
        tell_exp(telling - MODULES - 2);
    } else {
        uint32_t m = telling - 2, effect = EFFECT(m), n = params_of(m, effect);
        send_effect(m, effect, IS_ON(m));
        for (uint32_t i = 0; i < n; i++)
            if (PARAM(m, i) != stored.param[m][i] ||
                effect != stored.effect[m] || !follows_tempo(m, effect, i))
                send_value(m, effect, i, PARAM(m, i));
        /* The editor has the others right: they come with the patch. */
    }
    telling = telling > MODULES + 6 ? 0 : telling + 1;
}

static uint32_t scene_state(void)
{
    return scene | (uint32_t)enabled << 8 | (uint32_t)stale << 9 |
        telling << 16;
}

static uint8_t automatic;       /* in a sequence, and CTRL has not cut it */

static int goes_on(uint32_t s)
{
    return s && s < SCENES - 1 && (config.scene[s - 1].flags & NEXT) &&
        (config.scene[s].flags & USED);
}

/* With ONE_VOLUME the Patch Volume is that of scene 0 in all of them, and
 * changing it in any changes it for all; SAVE in any stores it. The scenes
 * keep theirs, without using it. */
static void share_volume(void)
{
    if (one_volume && scene)
        zero.volume = PATCH_VOLUME;
}

/* A sequence only runs from its first scene: going to the next one with CTRL
 * leaves the rest to the player. */
static void take_effects(void)
{
    static modules_t t;
    if (scene) {
        scene_modules(scene, &t, 1);
        if (one_volume)
            t.volume = zero.volume;
    }
    apply(scene ? &t : &zero);
    tell_later(AFTER_SCENE);
}

static void go_to(uint32_t s)
{
    share_volume();
    if (scene == 0)
        read_modules(&zero);
    scene = s;
    automatic = goes_on(s) && !goes_on(s - 1);
    start_audio();
    take_effects();
}

/* The joined audio is not to follow: it is dropped from the ring. */
static void unjoin(void)
{
    uint32_t masked;
    __asm__ volatile("mrs %0, primask\n cpsid i" : "=r"(masked));
    if (joined) {
        joined = 0;
        file.decoding = 0;
        complete = 1;
        written = last = join_at;
    }
    __asm__ volatile("msr primask, %0" : : "r"(masked));
}

/* If the next audio has begun to sound, its scene is the current one. */
static void follow_audio(void)
{
    if (!crossed)
        return;
    crossed = unjoinable = 0;
    share_volume();
    scene++;
    sound_again();              /* it could have been changed meanwhile */
    take_effects();
}

/* A sequence: when the audio of a scene is all decoded, up to 1.5 s before
 * its end, that of the next one goes behind it in the ring, and there is no
 * gap. If it cannot be, follow_sequence() starts it at the end. */
static void join_next(void)
{
    const scene_t *c = &config.scene[scene];    /* of the next one */
    uint32_t masked;
    if (!automatic || muted || SCREEN == SAVE_SCREEN || !goes_on(scene)) {
        unjoin();
        return;
    }
    if (joined || crossed || unjoinable || wanted || !active ||
        file.decoding || !complete)
        return;
    if (!c->file || !times_of(c) || !find_file(c->file - 1u, times_of(c))) {
        unjoinable = 1;
        return;
    }
    choose_filters(scene + 1u);
    wanted_mono = (heard->scene[scene].flags & MONO) != 0;
    after.filters = new_filters(after.filter);
    after.mono_all = wanted_mono_all;
    set_gain();
    __asm__ volatile("mrs %0, primask\n cpsid i" : "=r"(masked));
    if (active && !stop) {              /* not ended meanwhile */
        join_at = written;
        last = ~0u;
        complete = 0;
        file.decoding = 1;
        joined = 1;
    }
    __asm__ volatile("msr primask, %0" : : "r"(masked));
}

/* The PC has changed the stored scenes: the pedal stays in the same one.
 * What has been changed in it and not saved is only lost if its stored
 * modules or parameters are others. */
static void reread(void)
{
    static config_t old BIG;
    static modules_t before, t;
    uint32_t s, was = 0;
    int shared = one_volume;
    follow_audio();             /* with the settings it was joined with */
    unjoin();
    share_volume();
    s = scene;
    old = config;
    if (s) {
        scene_modules(s, &before, 1);
        was = one_volume ? zero.volume : before.volume;
    }
    stale = 1;
    if (!enabled) {
        refresh();
        return;
    }
    enabled = store_read(config_pos(SLOT), &config, sizeof config) &&
        config_ok(&config);
    stale = 0;
    if (!enabled || (s && !(config.scene[s - 1].flags & USED))) {
        go_to(0);
        if (!enabled) {
            one_volume = 0;
            return;
        }
    }
    one_volume = (config.flags & ONE_VOLUME) != 0;
    if (config.volume != old.volume)
        general = min(config.volume, FULL_VOLUME);
    for (uint32_t i = 1; i < SCENES; i++)
        if (config.scene[i - 1].volume != old.scene[i - 1].volume)
            levels[i] = min(config.scene[i - 1].volume, FULL_VOLUME);
    if (scene) {
        scene_modules(scene, &t, 1);
        if (one_volume)
            t.volume = zero.volume;
        /* The other changes that are not saved stay; one of the volume too,
         * if INDIVIDUAL or GLOBAL has not been changed. */
        if (t.volume != (shared != one_volume ? PATCH_VOLUME : was)) {
            set_volume(t.volume);
            tell_later(AFTER_SCENE);
        }
        before.volume = t.volume;
        if (memcmp(&t, &before, sizeof t)) {
            apply(&t);
            tell_later(AFTER_SCENE);
        }
        sound_again();              /* filters and mono, while it sounds */
    }
}

static void next_scene(void)
{
    uint32_t s = scene;
    while (++s < SCENES)
        if (config.scene[s - 1].flags & USED)
            break;
    go_to(s < SCENES ? s : 0);
}

/* The audio of a scene has ended. Not on the SAVE screen, which would store
 * the changes in another scene: when it closes. Muted, nobody hears where
 * the changes are: they are left to CTRL. */
static void follow_sequence(void)
{
    follow_audio();
    if (!finished || SCREEN == SAVE_SCREEN)
        return;
    finished = 0;
    if (automatic && !muted && goes_on(scene)) {
        go_to(scene + 1u);
        automatic = 1;
    }
}

/* Scenes being written, in order, and the bytes of values so far. */
static config_t next;
static uint32_t used;

/* Returns 0 if it does not fit. */
static int add_value(uint32_t where, uint32_t value)
{
    uint32_t n = value < 0x80 ? 2 : value < 0x4000 ? 3 : 4;
    if (used + n > room(&next))
        return 0;
    next.value[used++] = where;
    for (; value >= 0x80; value >>= 7)
        next.value[used++] = value | 0x80;
    next.value[used++] = value;
    return 1;
}

/* Makes scene s of next be t, with the given stored patch. */
static int put_scene(uint32_t s, const modules_t *t, const modules_t *patch)
{
    scene_t *d = &next.scene[s - 1];
    uint32_t start = used;
    int fits = 1;
    d->power_mask = (1 << MODULES) - 1;
    d->power = 0;
    for (uint32_t m = 0; m < MODULES; m++) {
        uint32_t effect = t->effect[m], n = params_of(m, effect);
        int other = effect != patch->effect[m];
        d->power |= (t->on[m] != 0) << m;
        if (other)
            fits &= add_value(m << 4 | THE_EFFECT, effect);
        /* All of them with another effect: they do not mean the same. */
        for (uint32_t p = 0; p < n && p != THE_EFFECT; p++)
            if (other || t->param[m][p] != patch->param[m][p])
                fits &= add_value(m << 4 | p, t->param[m][p]);
    }
    if (memcmp(t->order, patch->order, sizeof t->order))
        fits &= add_value(THE_ORDER, order_number(t->order));
    if (t->volume != patch->volume)
        fits &= add_value(THE_VOLUME, t->volume);
    for (uint32_t i = 0; i < sizeof t->exp; i++) {
        uint32_t value = ((const uint8_t *)&t->exp)[i];
        if (value != ((const uint8_t *)&patch->exp)[i])
            fits &= add_value(THE_EXP + i, value);
    }
    for (uint32_t i = 0; i < QUICKS; i++) {
        uint32_t value = ((const uint16_t *)&t->quick)[i];
        if (value != ((const uint16_t *)&patch->quick)[i])
            fits &= add_value(THE_QUICK + i, value);
    }
    d->bytes = used - start;
    return fits;
}

static void start_next(void)
{
    next = config;
    next.volume = general;
    for (uint32_t s = 1; s < SCENES; s++)
        next.scene[s - 1].volume = levels[s];
    memset(next.value, 0, room(&next));         /* the targets stay */
    used = 0;
}

static void store_config(uint32_t slot, config_t *c)
{
    c->crc = crc32(0, c, sizeof *c - 4);
    if (slot == SLOT && memcmp(c, &config, sizeof *c) == 0)
        return;                 /* the pedal's SAVE calls twice */
    if (config_write(slot, c) && slot == SLOT)
        config = *c;
}

static modules_t now, kept;

/* Puts in next the scenes with the current one as it is now, and the
 * volumes. Returns 0 if they do not fit. */
static int with_this_scene(void)
{
    uint32_t at = 0;
    read_modules(&now);
    if (one_volume && scene) {          /* its own one stays */
        scene_modules(scene, &kept, 0);
        now.volume = kept.volume;
    }
    start_next();
    for (uint32_t s = 1; s < SCENES; s++) {
        uint32_t n = config.scene[s - 1].bytes;
        if (s == scene) {
            if (!put_scene(s, &now, &stored))
                return 0;
        } else {
            if (at + n > room(&config) || used + n > room(&next))
                return 0;
            memcpy(next.value + used, config.value + at, n);
            used += n;
        }
        at += n;
    }
    return 1;
}

/* The patch is going to be stored like this, in scene 0: puts in next the
 * scenes so that they stay the same. Returns 0 if they do not fit: if the
 * patch is another one, they have more differences with it. */
static int keep_scenes(const modules_t *patch)
{
    int fits = 1;
    start_next();
    for (uint32_t s = 1; s < SCENES; s++) {
        next.scene[s - 1].bytes = 0;
        if ((config.scene[s - 1].flags & USED) ||
            config.scene[s - 1].power_mask) {
            scene_modules(s, &kept, 0);
            fits &= put_scene(s, &kept, patch);
        }
    }
    return fits;
}

/* --- Entries from the firmware --- */

/* What a footswitch does when pressed (0-2): 8 is CTRL. In a patch, a CTRL
 * can turn modules on and off (0), tap the tempo (1) or be the switch of the
 * pedal (2); as the first, here it goes to the next scene. Holding it makes
 * it tap the tempo, a bit each at STATE + 0x4d4, but not with scenes. */
#define FOOT(n)     (*(volatile uint16_t *)(STATE + 0x1fa + 2 * (n)))
#define FOOT_HELD(n) (*(volatile uint16_t *)(STATE + 0x202 + 2 * (n)))
#define CTRL_USE(n) (*(volatile uint16_t *)(STATE + 0x4d6) >> 2 * (n) & 3)
#define CTRL_TAPS(n) (*(volatile uint16_t *)(STATE + 0x4d4) >> (n) & 1)
#define F_CTRL      8u
#define set_mode    FN(0x00029c64, void, uint32_t, uint32_t)

/* The external footswitches: each press turns on the modules chosen in this
 * scene that are off, and off those that are on, as the CTRL of the patch
 * does. In a patch with scenes the function they have in the settings of the
 * pedal does not count, also if none is chosen. Returns 0 if it does. */
#define FS4 5u                  /* its number in the events; FS5 is the next */

static int targets_foot(uint32_t n, uint32_t what)
{
    int some = config.flags & TARGETS;
    for (uint32_t s = 1; s < SCENES; s++)
        some |= config.scene[s - 1].flags & USED;
    if (!some)
        return 0;
    if (what == 1)
        for (uint32_t m = 0; m < MODULES; m++)
            if (targets(&config, scene) >> (9 * (n - FS4) + m) & 1)
                set_module(m, EFFECT(m), !IS_ON(m));
    return 1;
}

/* Events of the footswitches, on every screen (version 36). Byte 7: 0x40 to
 * 0x42 each one, 0x50 and 0x51 two at once; byte 6: 1 pressed, 0 released, 2
 * held for half a second, 3 still held. The firmware does CTRL when it is
 * released, to know if it is being held; with scenes it goes to the next one
 * when it is pressed, and nothing else. Returns 1 if the firmware must not
 * see the event. */
int scenes_foot(const uint8_t *event)
{
    static uint8_t before, was_automatic;       /* scene + 1; 0: none */
    uint32_t n = event[7] & 15, what = event[6];
    refresh();
    if (!enabled)
        return 0;
    if (event[7] >> 4 == 5) {   /* two at once: it was not a CTRL */
        if (before) {
            go_to(before - 1u);
            automatic = was_automatic;
            set_ctrl(scene != 0, n + 1);
            before = 0;
        }
        return 0;
    }
    if (event[7] >> 4 == 4 && (n == FS4 || n == FS4 + 1))
        return targets_foot(n, what);
    if (event[7] >> 4 != 4 || n > 2 || FOOT(n) != F_CTRL || CTRL_USE(n))
        return 0;
    if (what == 1) {
        before = scene + 1;
        was_automatic = automatic;
        if (CTRL_TAPS(n))       /* held in a patch without scenes */
            set_mode(0, n);
        next_scene();
        set_ctrl(scene != 0, n);
        return 0;               /* it does nothing more than take note */
    }
    before = 0;                 /* released or held: it was a CTRL */
    return what == 0 || FOOT_HELD(n) == F_CTRL;
}

/* Before loading a patch, the firmware cuts its parameters to their range,
 * but FUN_000168cc tells the range with the modules of the last patch, which
 * are still there. With the same effect following the tempo in that one, and
 * not in this, its time was cut to the number of notes. The patch is already
 * in its place, and has not been sent to the DSP. */
static void restore_times(uint32_t slot)
{
    uint32_t start = slot < USER_PATCHES ? PATCHES_START + slot * RECORD :
        FACTORY_START + (slot - USER_PATCHES) * RECORD;
    if (slot >= 2 * USER_PATCHES)
        return;
    for (uint32_t m = 0; m < MODULES; m++) {
        uint16_t v[PARAMS][3], effect, value;   /* switch, time, factor */
        uint32_t n = min(tempo_params(m, EFFECT(m), v), PARAMS);
        for (uint32_t i = 0; i < n; i++) {
            uint32_t p = v[i][1];
            if (PARAM(m, v[i][0]) ||
                !flash_bytes(start + 0x2e + 2 * m, &effect, 2) ||
                !flash_bytes(start + 0x46 + 0x1e * m + 2 * p, &value, 2) ||
                effect_of(m, &effect, effect))
                continue;
            if (effect == EFFECT(m) && value <= param_max(m, effect, p))
                PARAM(m, p) = value;
        }
    }
}

/* A patch is about to be loaded: it is not yet the one in SLOT. */
void scenes_patch(uint32_t slot, uint32_t caller)
{
    scene = 0;
    play(0, 0, 0);
    stale = loaded = 1;
    if ((caller & ~1u) == 0x0002594c)
        restore_times(slot);
}

static void drop_scenes(uint32_t slot)
{
    static config_t old BIG;
    if (store_read(config_pos(slot), &old, sizeof old) &&
        old.magic == CONFIG_MAGIC) {
        memset(&old, 0xff, sizeof old);
        config_write(slot, &old);
    }
}

/* Changes only the Patch Volume of the stored patch, whose last two bytes are
 * the sum of the others. */
static int store_volume(uint32_t slot, uint16_t volume)
{
    static uint8_t patch[RECORD] BIG;
    uint32_t addr = PATCHES_START + slot * RECORD;
    uint16_t sum = 0, was;
    if (!flash_bytes(addr, patch, RECORD))
        return 0;
    memcpy(&was, patch + RECORD - 2, 2);
    for (uint32_t i = 0; i < RECORD - 2; i++)
        sum += patch[i];
    if (sum != was)
        return 0;
    sum -= patch[0x14] + patch[0x15];
    memcpy(patch + 0x14, &volume, 2);
    sum += patch[0x14] + patch[0x15];
    memcpy(patch + RECORD - 2, &sum, 2);
    return flash_write(patch, addr, RECORD) == 0;
}

/* SAVE in a scene, with ONE_VOLUME: next has the scenes with this one as it
 * is now, and the volume of all goes to the patch. The scenes that had that
 * of the patch as their own have it apart from now on. */
static int save_shared_volume(void)
{
    static config_t before BIG;
    static modules_t patch;
    int fits;
    patch = stored;
    patch.volume = zero.volume;
    before = config;
    config = next;
    fits = keep_scenes(&patch);
    config = before;
    if (!fits)
        return 0;
    store_config(SLOT, &next);
    if (memcmp(&config, &next, sizeof next) ||
        !store_volume(SLOT, patch.volume))
        return 0;
    stored.volume = patch.volume;
    return 1;
}

/* The patch is about to be stored in a user position. Returns 1 if the
 * firmware must not do it. */
int scenes_save(uint32_t slot, uint32_t caller)
{
    /* Import from the editor: not the loaded patch, and a .prst file has no
     * scenes, so the ones of the patch it replaces go. FUN_00023b38 ends with
     * a jump here, so the return address is that of its only caller. */
    if ((caller & ~1u) == 0x0002cea2) {
        if (slot < USER_PATCHES)
            drop_scenes(slot);
        return 0;
    }
    refresh();
    if (slot >= USER_PATCHES)
        return 0;
    share_volume();
    if (enabled)
        quick_in_use();
    if (scene && slot == SLOT) {
        if (!with_this_scene())
            failed = 1;
        else if (!one_volume || zero.volume == stored.volume)
            store_config(SLOT, &next);
        else if (!save_shared_volume())
            failed = 1;
        tell_later(AFTER_SAVE);
        return 1;
    }
    if (scene) {        /* to another position: the patch with its scenes, */
        static config_t before;
        before = config;
        if (!with_this_scene()) {       /* this one as it is now */
            failed = 1;
            return 1;
        }
        config = next;          /* not stored in the patch it comes from */
        if (!keep_scenes(&zero)) {
            config = before;
            failed = 1;
            return 1;
        }
        go_to(0);
    }
    if (enabled) {
        exp_in_use();
        read_modules(&now);
        if (!keep_scenes(&now)) {       /* nothing changes: "ERR" */
            failed = 1;
            return 1;
        }
    }
    saved = 1;
    if (enabled) {
        store_config(slot, &next);
    } else if (slot != SLOT) {  /* a patch without scenes takes its place */
        drop_scenes(slot);
    }
    return 0;
}

/* --- The SAVE screen ---
 *
 * Its OK asks first if the patch that is replaced has scenes: they would be
 * lost. A second OK saves; any other button withdraws the question. */
#define save_screen FN(0x00044a04, void, const message_t *)
#define child_of    FN(0x00033204, uint32_t, uint32_t, uint32_t)
#define id_of       FN(0x0003329a, uint32_t, uint32_t)
#define set_text    FN(0x0002d66e, uint32_t, uint32_t, const char *)
#define SAVE_SLOT   (*(volatile uint32_t *)0x200055e8u)     /* chosen */
#define SAVE_OK     0x802u
#define SAVE_TITLE  0x831u
typedef struct {
    uint32_t id, window, from, code;
} message_t;

static int loses_scenes(uint32_t slot)
{
    static config_t old BIG;
    return slot < USER_PATCHES && slot != SLOT &&
        store_read(config_pos(slot), &old, sizeof old) && config_ok(&old);
}

void scenes_save_screen(const message_t *m)
{
    static int asked;
    static uint32_t about;
    if (m->id == 0x1d) {                        /* the screen opens */
        asked = 0;
    } else if (m->id == 0x26 && m->code == 2) { /* a button is released */
        uint32_t slot = SAVE_SLOT, title = child_of(m->window, SAVE_TITLE);
        int ok = id_of(m->from) == SAVE_OK;
        if (ok && !(asked && about == slot) && loses_scenes(slot)) {
            asked = 1;
            about = slot;
            set_text(title, "ERASE ITS SCENES?");
            return;
        }
        if (asked && !ok)
            set_text(title, "SAVE");
        asked = 0;
    }
    save_screen(m);
}

/* Event on the home screen, except while a value chosen on it is being
 * edited. In scenes 1-16 the encoder changes the volume of their audio; in
 * scene 0, which has none, it does what it did (asked by the user, version
 * 31). A click, in any of them, mutes the audio of all the scenes, until
 * another one or another patch (asked by the user, version 36). */
int scenes_home(const uint8_t *event)
{
    uint8_t *v = &levels[scene];
    int pressed = event[7] == 0x44 && event[6] == 0;
    if ((event[7] != 0x30 && !pressed) || HOME_EDIT)
        return 0;
    refresh();
    if (!enabled || (!scene && !pressed))
        return 0;
    if (pressed) {              /* the audio goes on, in silence */
        muted = !muted;
        set_gain();
        return 1;
    }
    if (event[6] == 1)
        *v = min(*v + STEP, FULL_VOLUME);
    else if (event[6] == 0)
        *v = *v > STEP ? *v - STEP : 0;
    set_gain();
    return 1;
}

/* --- Scene on the home screen: "E1 name" ---
 * Only in patches with scenes. "ERR" if the last SAVE could not be done. */
#define HOME       0x200053fcu
#define HOME_WINDOW (*(volatile uint32_t *)(HOME + 0x40))
#define HOME_PATCH (*(volatile uint16_t *)(HOME + 0x18))        /* chosen */
#define HOME_SLOT  (*(volatile uint16_t *)(HOME + 0x1a))        /* loaded */

/* Instead of the name in FUN_000224dc, which draws it. No longer than a
 * name, for which the firmware has room. */
const char *scenes_title(uint32_t slot)
{
    static char title[17];
    const char *name = patch_name(slot);
    uint32_t n = 0;
    if (slot != SLOT || stale || !(enabled || failed))
        return name;
    if (failed) {
        memcpy(title, "ERR", 3);
        n = 3;
    } else {
        title[n++] = muted ? 'M' : 'E';
        if (scene > 9)
            title[n++] = '1';
        title[n++] = '0' + scene % 10;
    }
    title[n++] = ' ';
    while (n < sizeof title - 1 && *name)
        title[n++] = *name++;
    title[n] = 0;
    return title;
}

static void show_scene(void)
{
    static uint32_t shown;
    uint32_t this = (uint32_t)SLOT << 16 | (uint32_t)(muted != 0) << 10 |
        (uint32_t)(failed != 0) << 9 |
        (uint32_t)enabled << 8 | scene;
    if (this == shown || SCREEN != 1 || HOME_PATCH != SLOT ||
        HOME_SLOT != SLOT)
        return;
    shown = this;
    draw_name(HOME_WINDOW, SLOT);
}

/* The USB queue is a ring, and FUN_0002ea3c, which fills a buffer of 64
 * bytes from it, sometimes writes 4 more: those at the start of the ring. If
 * it has gone round, they are still to be sent, and the firmware then opens a
 * window with an error. Empty, it starts again from 0, so it never goes
 * round: what a scene sends is less than a fifth of it. */
static void restart_queue(void)
{
    uint32_t masked;
    __asm__ volatile("mrs %0, primask\n cpsid i" : "=r"(masked));
    if (USB_WRITTEN == USB_SENT)
        USB_WRITTEN = USB_SENT = 0;
    __asm__ volatile("msr primask, %0" : : "r"(masked));
}

/* The MPU of the firmware (FUN_000057d0) lets the processor fetch code from
 * all the space: regions 0 to 3, device memory, have XN = 0. A Cortex-M7
 * fetches ahead, where it guesses a jump goes, and a fetch from where nothing
 * answers could stop the bus for ever. The firmware runs from the ITCM; this
 * code, from the SDRAM, through the bus. Now nothing is fetched from there:
 * the code is in regions 4 (ITCM) and 7 (SDRAM), which have priority. See
 * "Version 25" in docs/scenes.md. */
#define MPU_CTRL REG(0xe000ed94)
#define MPU_RNR  REG(0xe000ed98)
#define MPU_RASR REG(0xe000eda0)
#define XN       (1u << 28)
static volatile uint32_t regions[4];    /* as they are left, for the PC */

static void no_stray_fetches(void)
{
    static int done;
    uint32_t masked;
    if (done)
        return;
    done = 1;
    __asm__ volatile("mrs %0, primask\n cpsid i\n dsb" : "=r"(masked));
    for (uint32_t i = 0; i < 4; i++) {
        MPU_RNR = i;
        if (MPU_CTRL & 1 && MPU_RASR & 1)
            MPU_RASR |= XN;
        regions[i] = MPU_RASR;
    }
    __asm__ volatile("dsb\n isb\n msr primask, %0" : : "r"(masked)
                     : "memory");
}

/* --- MONITOR ON/OFF (docs/direct-monitor.md) ---
 * With it OFF the chain still goes to the PC over USB but not to the outputs:
 * the SHARC base program takes message 0x30010020 (core/monitor.asm). It is
 * sent as the firmware sends its own settings, as FUN_00004298 does for
 * 0x3001002D: both buffers cleared, the value in nibbles from byte 0x11, the
 * header, sent, and the answer waited for. ON at power on, as in the DSP. */
#define dsp_clear   FN(0x00000f28, void, void *, uint32_t)
#define dsp_header  FN(0x00027408, void, void *, uint32_t, uint32_t, uint32_t)
#define dsp_send    FN(0x00027570, void, void *, uint32_t, uint32_t)
#define dsp_wait    FN(0x00027664, void, void *, uint32_t, uint32_t)
#define dsp_answer  FN(0x000274a0, uint32_t, void *, uint32_t, uint32_t)
#define DSP_OUT     ((uint8_t *)0x20014958)
#define MONITOR_ID  0x30010020u
static volatile uint8_t monitor_off, monitor_told;

static void set_monitor(int off)
{
    monitor_off = off != 0;
}

/* Main loop: the DSP messages are not sent from the USB or the GUI. */
static void tell_monitor(void)
{
    uint8_t *out = DSP_OUT, *in = DSP_OUT - 0x60;
    uint8_t off = monitor_off;
    if (off == monitor_told)
        return;
    dsp_clear(out, 0x60);
    dsp_clear(in, 0x60);
    out[0x11] = off;
    dsp_header(out, 0x11, MONITOR_ID, 0x60);
    dsp_send(out, 0x60, 1);
    dsp_wait(in, 0x60, 1);
    dsp_answer(in, MONITOR_ID, 0x60);
    monitor_told = off;
}

/* Each turn of the main loop, on the decoder's stack. */
void scenes_tick(void)
{
    int most = 4;               /* frames each time */
    idle = 0;
    no_stray_fetches();
    if (!started) {
        uint32_t addr;
        started = 1;
        DWT_ON();
        addr = recover();
        if (addr >= PATCHES_START)      /* the loaded patch may be there */
            load_patch(SLOT, 1, (void *)0x20009480);
    }
    trace(20);
    restart_queue();
    store_fault();
    refresh();
    follow_sequence();
    show_scene();
    tell_editor();
    tell_monitor();
    if (wanted && !active && !stop) {
        uint32_t f = wanted - 1;
        wanted = 0;
        open_file(f);
        most = PRIME;
    }
    join_next();
    for (int i = 0; i < most && file.decoding; i++) {
        uint32_t ready = written - read;
        if (ready > RING - FRAME || (i && ready > RING / 2))
            break;
        decode_frame();
    }
    trace(21);
    if (tracing)
        tracing--;
}

/* Stack of scenes_tick: libopus uses up to 16 KB, and the interrupts go on
 * top. The firmware's own has 19 KB in all. */
uint8_t decoder_stack[32768] BIG;

/* --- SysEx --- */
static uint8_t raw[256] __attribute__((aligned(8)));
static uint8_t sector_data[SECTOR] BIG;
static uint8_t reply[320];

/* 8-bit data in 7-bit bytes: each group of up to 7 goes after a byte with
 * their top bits. Returns the size. */
static uint32_t pack7(uint8_t *out, const uint8_t *in, uint32_t n)
{
    uint32_t o = 0;
    for (uint32_t i = 0; i < n; i += 7) {
        uint32_t k = min(7, n - i), top = 0;
        for (uint32_t j = 0; j < k; j++) {
            top |= (uint32_t)(in[i + j] >> 7) << j;
            out[o + 1 + j] = in[i + j] & 0x7f;
        }
        out[o] = top;
        o += 1 + k;
    }
    return o;
}

static uint32_t number(const uint8_t *d, uint32_t n)    /* 7 bits each */
{
    uint32_t v = 0;
    while (n--)
        v = v << 7 | (*d++ & 0x7f);
    return v;
}

static void put32(uint32_t i, uint32_t v) { memcpy(raw + i, &v, 4); }

/* SysEx read (command 0x11) with address 7E 53 43 <op>. Returns 1 if it
 * is ours. Numbers go top bits first. The first byte of the reply is 1 if
 * it went well (op 0: the version); the rest, in packed 8-bit bytes.
 *   0: -> version, scene, scenes on, playing, patch, general volume,
 *         volume, monitor off (7 bits each, not packed)
 *   1: <address, 4> -> CRC-32 and bytes other than 0xFF of a flash sector
 *   2: <address, 4> -> 256 bytes of the flash
 *   3: <scene, 1> goes to a scene of the loaded patch
 *   4: <offset, 2> <packed bytes> fills the sector buffer
 *   5: <sector of the store, 2> <CRC-32, 5> writes the buffer, if its CRC
 *      is right, and checks it
 *      Replies 2 if the CRC is not
 *   8: -> failures since power on and the last one
 *   9: <options, 1> notices of each step, and other ways of writing
 *   11: <address, 5> -> 256 bytes of the SDRAM
 *   6: reads the scenes again, after changing them
 *   7: -> cycles of the slowest frame, blocks without data, cycle counter,
 *         milliseconds (and starts measuring again)
 *   16: <0 or 1, 1> MONITOR ON or OFF (version 34); op 0 tells it after the
 *       volume */
int scenes_sysex(const uint8_t *const *message)
{
    const uint8_t *d = *message;
    uint32_t length = *(const uint16_t *)(message + 1);
    uint32_t op, n = 1;

    if (length < 14 || d[9] != 0x7e || d[10] != 0x53 || d[11] != 0x43)
        return 0;
    op = d[12];
    d += 13;
    length -= 14;               /* of the data */
    reply[0] = 0;
    refresh();
    if (op == 0) {
        reply[0] = VERSION;
        reply[1] = scene;
        reply[2] = enabled;
        reply[3] = active != 0;
        reply[4] = SLOT >> 7;
        reply[5] = SLOT & 0x7f;
        reply[6] = general;
        reply[7] = levels[scene];
        reply[8] = monitor_off;
        n = 9;
    } else if (op == 1 && length >= 4) {
        uint32_t addr = number(d, 4), crc = 0, used = 0;
        if (addr <= FLASH_SIZE - SECTOR) {
            reply[0] = 1;
            for (uint32_t o = 0; o < SECTOR; o += sizeof raw) {
                if (flash_read(addr + o, sizeof raw, raw))
                    reply[0] = 0;
                crc = crc32(crc, raw, sizeof raw);
                for (uint32_t i = 0; i < sizeof raw; i++)
                    used += raw[i] != 0xff;
            }
            put32(0, crc);
            put32(4, used);
            n += pack7(reply + 1, raw, 6);
        }
    } else if (op == 2 && length >= 4) {
        uint32_t addr = number(d, 4);
        if (addr <= FLASH_SIZE - sizeof raw) {
            reply[0] = flash_read(addr, sizeof raw, raw) == 0;
            n += pack7(reply + 1, raw, sizeof raw);
        }
    } else if (op == 3 && length >= 1) {
        if (enabled && (d[0] == 0 || (d[0] < SCENES &&
                        (config.scene[d[0] - 1].flags & USED)))) {
            uint32_t muted = MUTED;
            MUTED = 0;
            go_to(d[0]);
            MUTED = muted;
            reply[0] = 1;
        }
    } else if (op == 4 && length >= 2) {
        uint32_t o = number(d, 2);
        reply[0] = 1;
        for (uint32_t i = 2; i < length; i += 8)
            for (uint32_t j = 1; j < 8 && i + j < length; j++, o++) {
                if (o >= SECTOR) {
                    reply[0] = 0;
                    break;
                }
                sector_data[o] = d[i + j] | (d[i] >> (j - 1) & 1) << 7;
            }
    } else if ((op == 5 || op == 14) && length >= 7) {
        /* 14: a sector of the user patches, for a copy from the PC. They are
         * loaded with 15, when all are in their place. */
        uint32_t sector = number(d, 2);
        uint32_t addr = op == 5 ? physical(sector) :
            sector < (PATCHES_END - PATCHES_START) / SECTOR ?
            PATCHES_START + sector * SECTOR : 0;
        uint32_t crc = number(d + 2, 5);
        if (crc != crc32(0, sector_data, SECTOR))
            reply[0] = 2;
        else if (addr && crc == crc32(0, sector_data, SECTOR)) {
            uint32_t check = 0;
            trace(1);
            if (!(options & NO_STOP))
                play(0, 0, 0);
            trace(2);
            if (flash_write(sector_data, addr, SECTOR) == 0) {
                for (uint32_t o = 0; o < SECTOR; o += sizeof raw) {
                    if (flash_read(addr + o, sizeof raw, raw))
                        break;
                    check = crc32(check, raw, sizeof raw);
                }
                reply[0] = check == crc;
                trace(11);
            }
        }
    } else if (op == 16 && length >= 1) {
        set_monitor(d[0]);
        reply[0] = 1;
    } else if (op == 9 && length >= 1) {
        options = d[0];
        tracing = options & TRACE ? TRACE_LOOPS : 0;
        reply[0] = 1;
    } else if (op == 11 && length >= 5) {
        uint32_t a = number(d, 5);
        if (a >= 0x80000000u && a <= 0x82000000u - sizeof raw) {
            memcpy(raw, (const void *)a, sizeof raw);
            reply[0] = 1;
            n += pack7(reply + 1, raw, sizeof raw);
        }
    } else if (op == 15) {
        load_patch(SLOT, 1, (void *)0x20009480);
        reply[0] = 1;
    } else if (op == 6) {
        uint32_t muted = MUTED;
        MUTED = 0;
        reread();
        MUTED = muted;
        reply[0] = 1;
    } else if (op == 8) {
        put32(0, faults);
        memcpy(raw + 4, &last_fault, sizeof last_fault);
        reply[0] = 1;
        n += pack7(reply + 1, raw, 4 + sizeof last_fault);
    } else if (op == 7) {
        put32(0, slowest);
        put32(4, gaps_heard);
        put32(8, CYCLES);
        put32(12, MILLIS);
        slowest = gaps_heard = 0;
        reply[0] = 1;
        n += pack7(reply + 1, raw, 16);
        /* Cycle counter of the Cortex-M7. */
        *(volatile uint32_t *)0xe000edfc |= 1u << 24;
        *(volatile uint32_t *)0xe0001fb0 = 0xc5acce55;
        *(volatile uint32_t *)0xe0001000 |= 1;
    }
    send_sysex(0x7e534300u | op, reply, n);
    if (op == 5)
        trace(12);
    return 1;
}

#include "ui.c"
