/* The scene settings on the pedal's own screen (docs/pedal-scene-menu.md),
 * included at the end of scenes.c. The same as "Store in the pedal",
 * "Copy from" and "Remove the scenes" on the side: what is chosen here
 * is written as the side writes it (config_t), and then read again as after
 * op 6.
 *
 * GLOBAL gets a ninth button, "Scenes" (widget 0x80A, which the firmware
 * hid: tools/arm_scenes.py, SHOWN), that opens screen 12, empty in the firmware. The screen is one
 * window (emWin) that draws everything itself; touches are read as GLOBAL
 * reads them, and the MENU/VALUE encoder changes the chosen value.
 *
 * In the emulator: tools/tests/test_arm_scenes.py, class PedalMenu. */

#pragma GCC optimize("Os")

#include "icon.h"

/* emWin, as the firmware has it (found by its use, and tried in the
 * emulator). */
typedef struct { int16_t x0, y0, x1, y1; } box_t;
#define gui_color   FN(0x00013b26, uint32_t, uint32_t)      /* 0x00BBGGRR */
#define gui_fill    FN(0x00012648, void, int, int, int, int)
#define gui_round   FN(0x000126a0, void, int, int, int, int, int)
#define gui_font    FN(0x00013b60, uint32_t, uint32_t)
#define gui_trans   FN(0x00013dbc, int, int)
#define gui_text    FN(0x00011f50, void, const char *, const box_t *, int)
#define gui_exec    FN(0x000125b8, int, void)
#define invalidate  FN(0x000338d0, void, uint32_t)
/* WM_InvalidateRect: only that part is painted again (FUN_000338d0 is it
 * with no rectangle: the whole window). */
typedef struct { int16_t x0, y0, x1, y1; } gui_rect_t;
#define invalidate_rect FN(0x00033850, void, uint32_t, const gui_rect_t *)
#define default_proc FN(0x00032f5c, void, const message_t *)
#define make_dialog FN(0x00011a64, uint32_t, const void *, int, \
                       void (*)(const message_t *), uint32_t, int, int)
#define end_dialog  FN(0x00012594, void, uint32_t, int)
#define button_bitmap FN(0x00006254, void, uint32_t, uint32_t, const void *)
#define button_text FN(0x00006338, void, uint32_t, const char *)
#define button_skin FN(0x000062ec, void, uint32_t, uint32_t)
#define LEFT 0
#define RIGHT 1
#define CENTRE 14               /* horizontally and vertically */
#define VCENTRE 12
/* The firmware. */
#define theme       FN(0x0002b844, uint32_t, uint32_t)      /* colour */
#define go_screen   FN(0x0002b92c, uint32_t, uint32_t)
#define touch_in    FN(0x0002dc60, void, const uint8_t *, void *)
#define exp_event   FN(0x0000266e, uint32_t, const uint8_t *)
#define common_event FN(0x0000c62e, void, const uint8_t *)
#define footswitch_event FN(0x0000ed28, void, const uint8_t *)
#define global_screen FN(0x00046fac, void, const message_t *)
#define global_update FN(0x00019258, void, void)
#define icon_skin   0x0003a899u
typedef struct { int32_t x, y; uint8_t pressed, layer; } touch_t;
#define TOUCH       ((volatile touch_t *)0x20013eccu)
#define GLOBAL      8u
#define OURS        12u
#define SCENES_BUTTON 0x80au
#define MONITOR_BUTTON 0x80bu

#define F20 0x8048a48cu
#define F24 0x8048622cu
#define F30 0x80272bb8u
#define F34 0x8029b5fcu
#define F42 0x80139fc4u

typedef struct {
    uint16_t width, height, bytes_per_line, bits;
    const uint8_t *data;
    const void *palette;
    uint32_t methods;
} bitmap_t;
/* The icons of icon.h, made the firmware's runs of RGB 565 the first time
 * GLOBAL opens: between the colours of the other icons (make_icon.py). */
enum { I_SCENES, I_MONITOR_ON, I_MONITOR_OFF, ICONS };
static const uint8_t *const packed_icons[ICONS] = {
    icon_scenes, icon_monitor_on, icon_monitor_off};
static const uint16_t packed_sizes[ICONS] = {
    sizeof icon_scenes, sizeof icon_monitor_on, sizeof icon_monitor_off};
static uint8_t icon_runs[ICONS][ICON_RUNS] BIG;
static bitmap_t icons[ICONS] BIG;
static uint8_t icons_made;
#define ICON_BG 0x1062u
#define ICON_INK 0xffffu
#define LEVELS 15u

static uint32_t mix_level(uint32_t a)
{
    static const uint8_t shift[3] = {11, 5, 0}, bits[3] = {5, 6, 5};
    uint32_t out = 0;
    for (uint32_t f = 0; f < 3; f++) {
        uint32_t m = (1u << bits[f]) - 1, lo = ICON_BG >> shift[f] & m,
            hi = ICON_INK >> shift[f] & m;
        out |= (lo + ((hi - lo) * a * 2 + LEVELS) / (2 * LEVELS)) << shift[f];
    }
    return out;
}

static void unpack(const uint8_t *in, uint32_t n, uint8_t *out)
{
    for (uint32_t i = 0; i < n;) {
        uint32_t colour = mix_level(in[i] >> 4), length = (in[i] & 15) + 1;
        if (length == 16)
            length += in[++i];
        i++;
        while (length) {
            uint32_t c = length > 255 ? 255 : length;
            *out++ = c;
            *out++ = colour & 0xff;
            *out++ = colour >> 8;
            length -= c;
        }
    }
}

static void make_icons(void)
{
    if (icons_made)
        return;
    for (uint32_t k = 0; k < ICONS; k++) {
        unpack(packed_icons[k], packed_sizes[k], icon_runs[k]);
        icons[k] = (bitmap_t){ICON_W, ICON_H, 2 * ICON_W, 16, icon_runs[k],
                              0, 0x80488a34u};
    }
    icons_made = 1;
}

/* --- GLOBAL --- */

static uint8_t open_ours;       /* asked in GLOBAL, done in its update */

/* The tenth button: MONITOR ON or OFF, with its icon and text. */
static void show_monitor(uint32_t window)
{
    uint32_t b = child_of(window, MONITOR_BUTTON);
    const bitmap_t *i = &icons[monitor_off ? I_MONITOR_OFF : I_MONITOR_ON];
    button_bitmap(b, 0, i);
    button_bitmap(b, 1, i);
    button_text(b, monitor_off ? "Monitor OFF" : "Monitor ON");
}

void scenes_global(const message_t *m)
{
    if (m->id == 0x26 && id_of(m->from) == SCENES_BUTTON) {
        if (m->code == 2)       /* released */
            open_ours = 1;
        return;
    }
    if (m->id == 0x26 && id_of(m->from) == MONITOR_BUTTON) {
        if (m->code == 2) {
            set_monitor(!monitor_off);
            show_monitor(m->window);
        }
        return;
    }
    global_screen(m);
    if (m->id == 0x1d) {        /* the screen opens */
        uint32_t b = child_of(m->window, SCENES_BUTTON);
        make_icons();
        button_bitmap(b, 0, &icons[I_SCENES]);
        button_bitmap(b, 1, &icons[I_SCENES]);
        button_text(b, "Scenes");
        button_skin(b, icon_skin);
        b = child_of(m->window, MONITOR_BUTTON);
        button_skin(b, icon_skin);
        show_monitor(m->window);
    }
}

void scenes_global_update(void)
{
    if (open_ours) {
        open_ours = 0;
        go_screen(OURS);
        return;
    }
    global_update();
}

/* --- What the screens change --- */

enum { V_LIST, V_SCENE, V_COPY_FROM, V_FACTORY, V_SEQUENCES,
       V_PICK, V_TARGETS };     /* FS TARGET: the scenes, and one of them */
enum { NO_QUESTION, ASK_REMOVE, ASK_COPY, ASK_BACK, TOLD_FULL, ASK_OFF,
       ASK_SAME };
#define NONE 0xffu

static config_t edit BIG;       /* what is shown, not stored yet */
static char names[FILES][25] BIG;
static uint8_t have_file[FILES];
static uint32_t window, edit_slot;
static uint8_t view, side, chosen, question, source, focus, dirty, redraw;
/* A value changed (version 35): only its places are painted again, as the
 * home screen does with its parameters; the whole screen was too slow for
 * the knob and the finger. Bit 0 the row below, bits 1-6 the six boxes of
 * a scene, bit 7 STORE. */
static uint8_t changed;
static uint8_t held = NONE, was_pressed, leave, shown_scene;
static uint8_t first, picked;   /* of the new sequence; of the chosen one */

static void default_config(config_t *c)
{
    memset(c, 0, sizeof *c);
    c->magic = CONFIG_MAGIC;
    c->volume = 70;
    for (uint32_t s = 0; s < SCENES - 1; s++)
        c->scene[s].volume = 70;
}

static void read_files(void)
{
    static file_t d;
    for (uint32_t f = 0; f < FILES; f++) {
        const char *name = d.name;
        have_file[f] = 0;
        if (!store_read(DIRECTORY * SECTOR + f * sizeof d, &d, sizeof d) ||
            d.crc != crc32(0, &d, sizeof d - 4))
            continue;
        if (d.magic == OLD_FILE)            /* its name is where piece is */
            name = (const char *)d.piece;
        else if (d.magic != FILE_MAGIC)
            continue;
        have_file[f] = 1;
        memcpy(names[f], name, 24);
        names[f][24] = 0;
    }
}

static void load_edit(void)
{
    edit_slot = SLOT;
    if (edit_slot >= USER_PATCHES)
        return;
    if (!store_read(config_pos(edit_slot), &edit, sizeof edit) ||
        !config_ok(&edit))
        default_config(&edit);
    dirty = first = picked = 0;
}

/* As tools/scene_store.py reads and packs a config, so that both write the
 * same bytes: cutoffs out of range or not chosen, and the end of the
 * values. */
static uint16_t cutoff(uint16_t hz, uint32_t on, uint16_t usual)
{
    uint16_t c = hz >= LOWEST && hz <= HIGHEST ? hz : usual;
    return !on && c == usual ? 0 : c;
}

#define USUAL_HIGH 100
#define USUAL_LOW 5000

/* Bytes of the whole values at the start of v (n bytes): a value ends below
 * 0x80, and its first byte is not the end (whole_values of the side). */
static uint32_t whole(const uint8_t *v, uint32_t n)
{
    uint32_t out = 0, start = 1;
    for (uint32_t i = 0; i < n; i++) {
        if (start)
            start = 0;
        else if (v[i] < 0x80)
            start = 1, out = i + 1;
    }
    return out;
}

/* As unpack_config and then pack on the side. */
static void tidy(config_t *c)
{
    static uint8_t values[VALUES] BIG;
    uint32_t sum = 0, at = 0, n = 0;
    for (uint32_t s = 0; s < SCENES - 1; s++)
        sum += c->scene[s].bytes;
    if (sum > room(c)) {        /* versions 24 to 28 */
        c->all_high = c->all_low = 0;
        memset(c->high, 0, sizeof c->high);
    }
    for (uint32_t s = 0; s < SCENES - 1; s++) {
        uint32_t len = c->scene[s].bytes;
        if (len > room(c) - at)
            len = room(c) - at;
        c->scene[s].bytes = whole(c->value + at, len);
        memcpy(values + n, c->value + at, c->scene[s].bytes);
        n += c->scene[s].bytes;
        at += len;
    }
    memset(values + n, 0, VALUES - n);
    memcpy(c->value, values, room(c));
    c->all_high = cutoff(c->all_high, c->flags & HIGHPASS, USUAL_HIGH);
    c->all_low = cutoff(c->all_low, c->flags & LOWPASS, USUAL_LOW);
    for (uint32_t s = 0; s < SCENES - 1; s++) {
        uint32_t f = c->scene[s].flags;
        c->high[s] = cutoff(c->high[s], f & HIGHPASS, USUAL_HIGH);
        c->low[s] = cutoff(c->low[s], f & LOWPASS, USUAL_LOW);
    }
}

/* Writes it, and the pedal reads it again as after op 6 of the side. */
/* --- Heard before STORE ---
 * While a value changes, the audio that sounds takes the volumes, balance,
 * mono and filters of the screen. Leaving without STORE puts back what was
 * sounding; STORE makes them the stored ones. Audio, times and effects only
 * change with STORE. */
static int listening;
static uint8_t kept_general, kept_levels[SCENES];

static void hear(void)
{
    if (!enabled || edit_slot != SLOT || view == V_FACTORY)
        return;
    if (!listening) {
        listening = 1;
        kept_general = general;
        memcpy(kept_levels, levels, sizeof levels);
        heard = &edit;
    }
    general = min(edit.volume, FULL_VOLUME);
    for (uint32_t s = 1; s < SCENES; s++)
        levels[s] = min(edit.scene[s - 1].volume, FULL_VOLUME);
    unjoin();                   /* it was with the other values */
    sound_again();
}

static void stop_hearing(int put_back)
{
    if (!listening)
        return;
    listening = 0;
    heard = &config;
    if (put_back) {
        general = kept_general;
        memcpy(levels, kept_levels, sizeof levels);
        unjoin();                   /* it was with the other values */
        sound_again();
    }                               /* else reread() does it */
}

static int put_config(config_t *c)
{
    int ok;
    if (c->magic == CONFIG_MAGIC)
        tidy(c);
    ok = config_write(edit_slot, c);
    stop_hearing(!ok);
    reread();
    load_edit();
    return ok;
}

static void remove_all(void)
{
    memset(&edit, 0xff, sizeof edit);
    put_config(&edit);
}

/* Returns 0 if the values of the scenes leave no room for the targets. */
static int set_targets(uint32_t s, uint32_t v)
{
    uint8_t *all = edit.value + VALUES - TARGET_BYTES;
    uint32_t some = 0;
    if (!(edit.flags & TARGETS)) {
        uint32_t sum = 0;
        for (uint32_t i = 0; i < SCENES - 1; i++)
            sum += edit.scene[i].bytes;
        if (!v)
            return 1;
        if (sum > VALUES - TARGET_BYTES)
            return 0;
        memset(all, 0, TARGET_BYTES);
        edit.flags |= TARGETS;
    }
    for (uint32_t k = 0; k < 3; k++)
        all[3 * s + k] = v >> 8 * k;
    for (uint32_t i = 0; i < TARGET_BYTES; i++)
        some |= all[i];
    if (!some)
        edit.flags &= ~TARGETS;
    return 1;
}

/* Gives scene `to` the effects stored in `from` (0: the patch), as
 * "Copy from" (copy_effects of the side). 0 if they do not fit. */
static int copy_effects(uint32_t to, uint32_t from)
{
    static uint8_t values[VALUES] BIG;
    uint32_t at[SCENES], n = 0;
    scene_t *t = &edit.scene[to - 1];
    tidy(&edit);                /* the values one after the other, whole */
    at[1] = 0;
    for (uint32_t s = 2; s < SCENES; s++)
        at[s] = at[s - 1] + edit.scene[s - 2].bytes;
    for (uint32_t s = 1; s < SCENES; s++) {
        uint32_t k = s == to ? from : s;
        uint32_t len = k ? edit.scene[k - 1].bytes : 0;
        if (n + len > room(&edit))
            return 0;
        memcpy(values + n, edit.value + at[k ? k : 1], len);
        n += len;
    }
    t->power_mask = from ? edit.scene[from - 1].power_mask : 0;
    t->power = from ? edit.scene[from - 1].power : 0;
    t->bytes = from ? edit.scene[from - 1].bytes : 0;
    memset(edit.value, 0, room(&edit));
    memcpy(edit.value, values, n);
    set_targets(to, targets(&edit, from));
    return put_config(&edit);
}

static scene_t *this_scene(void) { return &edit.scene[chosen - 1]; }

/* --- Sequences: scenes in a row, on and with audio, each with NEXT but the
 * last one. As check_sequences of tools/scene_store.py. --- */

static int linked(uint32_t s)           /* s goes on to s + 1 */
{
    return s && s < SCENES - 1 && (edit.scene[s - 1].flags & NEXT);
}

static int in_sequence(uint32_t s) { return linked(s) || linked(s - 1); }

static uint32_t start_of(uint32_t s)
{
    while (linked(s - 1))
        s--;
    return s;
}

static uint32_t end_of(uint32_t s)
{
    while (linked(s))
        s++;
    return s;
}

static uint32_t sequence_number(uint32_t s)
{
    uint32_t n = 0;
    for (uint32_t i = 1; i <= s; i++)
        n += linked(i) && !linked(i - 1);
    return n;
}

static void remove_sequence(uint32_t s)
{
    for (uint32_t end = end_of(s), i = start_of(s); i < end; i++)
        edit.scene[i - 1].flags &= ~NEXT;
    first = picked = 0;
    dirty = 1;
}

static int can_join(uint32_t s)
{
    const scene_t *c = &edit.scene[s - 1];
    return s < SCENES && (c->flags & USED) && c->file &&
        have_file[c->file - 1] && times_of(c) && !in_sequence(s);
}

/* Can be touched now: the first scene of a new one, with another after it,
 * or, once it is chosen, the last one. */
static int can_choose(uint32_t s)
{
    if (!first)
        return can_join(s) && (can_join(s + 1) || can_join(s - 1));
    for (uint32_t i = first; i <= s; i++)
        if (!can_join(i))
            return 0;
    return s >= first;
}

static void touch_sequence(uint32_t s)
{
    uint32_t from = first;
    if (from && s > from && can_choose(s)) {
        for (uint32_t i = from; i < s; i++)
            edit.scene[i - 1].flags |= NEXT;
        dirty = 1;
        first = 0;
        picked = from;
        return;
    }
    first = picked = 0;
    if (from)                           /* any other place: not now */
        return;
    if (in_sequence(s))
        picked = start_of(s);
    else if (can_join(s) && can_join(s + 1))
        first = s;
}

/* --- Values: the row of three below, as in GLOBAL --- */

static int step_hz(uint32_t hz, int dir)
{
    /* About a twelfth of an octave, and at least 1 Hz. */
    uint32_t next = dir > 0 ? hz + (hz * 595 + 5000) / 10000 :
        hz - (hz * 561 + 5000) / 10000;
    if (next == hz)
        next = hz + dir;
    return (int)next;
}

/* High-pass: OFF below 20 Hz; low-pass: OFF above 20000 Hz. */
static void turn_filter(uint16_t *flags, uint16_t bit, uint16_t *hz,
                        uint16_t usual, int high, int dir)
{
    uint32_t now = *hz >= LOWEST && *hz <= HIGHEST ? *hz : usual;
    if (!(*flags & bit)) {
        if (high ? dir > 0 : dir < 0) {
            *flags |= bit;
            *hz = now;
        }
        return;
    }
    int next = step_hz(now, dir);
    if (next < LOWEST || next > HIGHEST) {
        if (high ? next < LOWEST : next > HIGHEST)
            *flags &= ~bit;
        return;
    }
    *hz = next;
}

static int clamp(int v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : v; }

static int has_value(uint32_t k)
{
    return k < 3;
}

/* What the value k of the row is: its bar and how far the finger slides
 * for each step of the knob. */
enum { K_NONE, K_TOGGLE, K_FILE, K_LEVEL, K_BALANCE, K_TIMES, K_HPF, K_LPF };

static uint32_t kind(uint32_t k)
{
    static const uint8_t list[2][3] = {{K_LEVEL, K_BALANCE, K_TOGGLE},
                                       {K_HPF, K_LPF, K_TOGGLE}};
    static const uint8_t one[2][3] = {{K_FILE, K_TIMES, K_LEVEL},
                                      {K_TOGGLE, K_HPF, K_LPF}};
    if (k > 2 || side > 1)
        return K_NONE;
    if (view == V_LIST)
        return list[side][k];
    return view == V_SCENE ? one[side][k] : K_NONE;
}

static const uint8_t slide_px[] = {0, 0, 24, 4, 5, 6, 2, 2};

static void turn(uint32_t k, int dir)
{
    if (view == V_LIST && side == 0) {
        if (k == 0)
            edit.volume = clamp(edit.volume + 2 * dir, 0, 100);
        else if (k == 1)
            edit.balance = clamp(edit.balance + 5 * dir, -100, 100);
        else
            edit.flags ^= MONO;
    } else if (view == V_LIST) {
        if (k == 0)
            turn_filter(&edit.flags, HIGHPASS, &edit.all_high, USUAL_HIGH,
                        1, dir);
        else if (k == 1)
            turn_filter(&edit.flags, LOWPASS, &edit.all_low, USUAL_LOW, 0,
                        dir);
        else if (edit.flags & ONE_VOLUME)
            edit.flags &= ~ONE_VOLUME;
        else {
            question = ASK_SAME;
            redraw = 1;             /* GLOBAL only if answered so */
            return;
        }
    } else if (view == V_SCENE) {
        scene_t *s = this_scene();
        uint16_t flags = s->flags;
        if (side == 0 && k == 0) {      /* the files there are, and none */
            int f = s->file, must = in_sequence(chosen);
            for (uint32_t i = 0; i <= FILES; i++) {
                f = (f + dir + FILES + 1) % (FILES + 1);
                if (f ? have_file[f - 1] : !must) {
                    s->file = f;        /* in a sequence, never none */
                    break;
                }
            }
        } else if (side == 0 && k == 1) {
            uint32_t t = clamp((int)times_of(s) + dir,
                               in_sequence(chosen), MOST_TIMES);
            s->times = t == 1 ? 0 : t + 1;
        } else if (side == 0) {
            s->volume = clamp(s->volume + 2 * dir, 0, 100);
        } else if (k == 0) {
            flags ^= MONO;
        } else if (k == 1) {
            turn_filter(&flags, HIGHPASS, &edit.high[chosen - 1],
                        USUAL_HIGH, 1, dir);
        } else {
            turn_filter(&flags, LOWPASS, &edit.low[chosen - 1], USUAL_LOW,
                        0, dir);
        }
        s->flags = flags;
        changed |= 2u << (side * 3 + k);
    } else {
        return;
    }
    if (!dirty)
        changed |= 0x80;
    dirty = 1;
    changed |= 1;
    hear();
}

/* --- Drawing (the preview: work/preview/screens.py) --- */

static char *num(char *out, int v)
{
    char tmp[12];
    uint32_t n = 0, u = v < 0 ? -v : v;
    if (v < 0)
        *out++ = '-';
    do
        tmp[n++] = '0' + u % 10;
    while (u /= 10);
    while (n)
        *out++ = tmp[--n];
    *out = 0;
    return out;
}

static char *join(char *out, const char *s)
{
    while (*s)
        *out++ = *s++;
    *out = 0;
    return out;
}

static void hz_text(char *out, uint32_t on, uint32_t hz, uint16_t usual)
{
    if (!on) {
        join(out, "OFF");
        return;
    }
    if (hz < LOWEST || hz > HIGHEST)
        hz = usual;
    if (hz < 1000) {
        join(num(out, hz), " Hz");
    } else {
        out = num(out, hz / 1000);
        *out++ = '.';
        join(num(out, hz % 1000 / 100), " kHz");
    }
}

static void value_text(char *out, uint32_t k)
{
    *out = 0;
    if (view == V_LIST && side == 0) {
        if (k == 0)
            num(out, edit.volume);
        else if (k == 1)
            edit.balance ? num(join(out, edit.balance < 0 ? "L " : "R "),
                                  edit.balance < 0 ? -edit.balance :
                                  edit.balance) : join(out, "CENTER");
        else
            join(out, edit.flags & MONO ? "ON" : "OFF");
    } else if (view == V_LIST) {
        if (k == 0)
            hz_text(out, edit.flags & HIGHPASS, edit.all_high, USUAL_HIGH);
        else if (k == 1)
            hz_text(out, edit.flags & LOWPASS, edit.all_low, USUAL_LOW);
        else
            join(out, edit.flags & ONE_VOLUME ? "GLOBAL" : "INDIVIDUAL");
    } else {
        const scene_t *s = this_scene();
        uint32_t row = k / 3, col = k % 3;
        if (row == 0 && col == 0)
            join(out, s->file && have_file[s->file - 1] ?
                 names[s->file - 1] : "(no audio)");
        else if (row == 0 && col == 1)
            times_of(s) ? num(out, times_of(s)) : join(out, "0 (silent)");
        else if (row == 0)
            num(out, s->volume);
        else if (col == 0)
            join(out, s->flags & MONO ? "ON" : "OFF");
        else if (col == 1)
            hz_text(out, s->flags & HIGHPASS, edit.high[chosen - 1],
                    USUAL_HIGH);
        else
            hz_text(out, s->flags & LOWPASS, edit.low[chosen - 1],
                    USUAL_LOW);
    }
}

static uint32_t BG, WHITE, GREY, PANEL, DIM, MAIN, EDGE;

static void text(int x, int y, int w, int h, const char *s, uint32_t font,
                 uint32_t colour, int align)
{
    box_t b = {x, y, x + w - 1, y + h - 1};
    gui_font(font);
    gui_color(colour);
    gui_text(s, &b, align);
}

/* Short enough for its place, with a dot at the end if it was cut. */
static const char *fit(const char *s, uint32_t most)
{
    static char out[32];
    uint32_t n = strlen(s);
    if (n <= most)
        return s;
    memcpy(out, s, most - 1);
    out[most - 1] = '.';
    out[most] = 0;
    return out;
}

static void box(int x, int y, int w, int h, uint32_t fill, uint32_t edge,
                int t)
{
    gui_color(edge);
    gui_round(x, y, x + w - 1, y + h - 1, 6);
    gui_color(fill);
    gui_round(x + t, y + t, x + w - 1 - t, y + h - 1 - t, 6 - t);
}

static void button(int x, int y, int w, int h, const char *label, int lit,
                   int off, int held_now)
{
    if (lit || held_now)
        box(x, y, w, h, MAIN, MAIN, 0);
    else
        box(x, y, w, h, PANEL, EDGE, 2);
    text(x, y, w, h, label, F30, lit || held_now ? 0 : off ? DIM : WHITE,
         CENTRE);
}

/* Places that can be touched. */
enum {
    T_BACK = 1, T_STORE, T_REMOVE, T_REMOVE_ONE, T_TAB0, T_TAB1, T_TAB2,
    T_LEFT, T_RIGHT, T_ON_OFF, T_COPY, T_TEST,
    T_VALUE0, T_VALUE1, T_VALUE2,         /* the row below */
    T_SETTING0 = 16,                  /* 6 boxes of a scene */
    T_TILE0 = 32,                     /* E0 is T_TILE0, E1-E16 after it; or
                                       * 9 blocks of FS4 and 9 of FS5 */
    T_ANSWER0 = 64                    /* buttons of a question */
};

static uint32_t answers(void)
{
    return question == ASK_BACK ? 3 : question == TOLD_FULL ? 1 :
        question ? 2 : 0;
}

static int answer_x(uint32_t i)
{
    static const int16_t x[3][3] = {{330}, {200, 460}, {110, 330, 550}};
    return x[answers() - 1][i];
}

static int inside(int x, int y, int bx, int by, int w, int h)
{
    return x >= bx && x < bx + w && y >= by && y < by + h;
}

static void tile_place(uint32_t i, int *x, int *y)
{
    *x = 114 + (i - 1) % 4 * 170;
    *y = 92 + (i - 1) / 4 * 66;
}

/* TEST, as "Test" on the page: the scene is stored, on, and of the patch
 * that sounds; with changes not stored it would not be what is heard. */
static int can_test(void)
{
    return !dirty && enabled && edit_slot == SLOT &&
        (config.scene[chosen - 1].flags & USED);
}

static int usable_source(uint32_t i)
{
    return i == 0 || (i != chosen && (edit.scene[i - 1].flags & USED));
}

static int has_tabs(void)
{
    return view == V_LIST || view == V_SEQUENCES || view == V_PICK;
}

/* Higher than tile_place: each scene has two more lines. */
static int pick_y(uint32_t i) { return 92 + (i - 1) / 4 * 96; }

/* The blocks of FS4, 0-8, and of FS5. */
static int block_x(uint32_t i) { return 114 + i % MODULES * 75; }
static int block_y(uint32_t i) { return 98 + i / MODULES * 128; }

static uint32_t hit(int x, int y)
{
    if (question) {
        for (uint32_t i = 0; i < answers(); i++)
            if (inside(x, y, answer_x(i), 300, 140, 60))
                return T_ANSWER0 + i;
        return NONE;
    }
    if (inside(x, y, 20, 4, 146, 70))
        return T_BACK;
    if (view == V_FACTORY)
        return NONE;
    if (view != V_COPY_FROM && inside(x, y, 633, 4, 146, 70))
        return T_STORE;
    if (has_tabs() && inside(x, y, 174, 0, 456, 82))
        return T_TAB0 + (x - 174) / 152;
    if (view == V_PICK) {
        if (inside(x, y, 10, 92, 96, 378))
            return T_TILE0;
        for (uint32_t i = 1; i < SCENES; i++)
            if (inside(x, y, 114 + (i - 1) % 4 * 170, pick_y(i), 164, 90))
                return T_TILE0 + i;
        return NONE;
    }
    if (view == V_TARGETS) {
        for (uint32_t i = 0; i < 2 * MODULES; i++)
            if (inside(x, y, block_x(i), block_y(i), 72, 116))
                return T_TILE0 + i;
        return NONE;
    }
    if ((view == V_LIST || view == V_SEQUENCES) &&
        inside(x, y, 10, 228, 96, 126))
        return T_REMOVE;
    if (view == V_SEQUENCES && inside(x, y, 10, 92, 96, 126))
        return T_REMOVE_ONE;
    if (view == V_COPY_FROM && inside(x, y, 10, 92, 96, 262))
        return T_TILE0;
    if (view != V_SCENE) {
        for (uint32_t i = 1; i < SCENES; i++) {
            int tx, ty;
            tile_place(i, &tx, &ty);
            if (inside(x, y, tx, ty, 164, 60))
                return T_TILE0 + i;
        }
    } else {
        for (uint32_t k = 0; k < 6; k++)
            if (inside(x, y, 98 + k % 3 * 202, 92 + k / 3 * 92, 200, 84))
                return T_SETTING0 + k;
        if (inside(x, y, 98, 282, 200, 70))
            return T_ON_OFF;
        if (inside(x, y, 300, 282, 200, 70))
            return T_TEST;
        if (inside(x, y, 502, 282, 200, 70))
            return T_COPY;
    }
    if (view == V_COPY_FROM || view == V_SEQUENCES)
        return NONE;
    if (inside(x, y, 11, 372, 86, 100))
        return T_LEFT;
    if (inside(x, y, 703, 372, 86, 100))
        return T_RIGHT;
    for (uint32_t k = 0; k < 3; k++)
        if (inside(x, y, 98 + 202 * k, 366, 200, 110))
            return T_VALUE0 + k;
    return NONE;
}

/* Without a title, the two tabs of the scenes. */
static void header(const char *title, const char *sub, int store)
{
    char line[40];
    if (!title) {
        static const char *const tabs[] = {"SCENES", "SEQUENCES",
                                           "FS TARGET"};
        for (int i = 0; i < 3; i++) {
            int on = i == (view == V_PICK ? 2 : view == V_SEQUENCES);
            int x = 174 + 152 * i;
            text(x, 4, 148, 38, tabs[i], F24, on ? WHITE : GREY, CENTRE);
            gui_color(on ? MAIN : DIM);
            gui_fill(x + 6, 42, x + 141, on ? 45 : 42);
        }
        title = "";
    }
    button(20, 4, 146, 70, "< BACK", 0, 0, held == T_BACK);
    if (store)
        button(633, 4, 146, 70, "STORE", dirty, !dirty, held == T_STORE);
    text(167, sub ? 8 : 20, 465, 40, title, F34, WHITE, CENTRE);
    if (sub) {
        if (!*sub)
            sub = join(num(line, edit_slot + 1), " "), sub = line;
        if (sub == line)
            join(line + strlen(line), fit(patch_name(edit_slot), 16));
        text(167, 48, 465, 30, sub, F24, MAIN, CENTRE);
    }
    gui_color(EDGE);
    gui_fill(0, 82, 799, 83);
}

static const uint8_t x_of_text[] = {30, 12};

static void tiles(void)
{
    int tab = view == V_SEQUENCES;
    for (uint32_t i = 1; i < SCENES; i++) {
        const scene_t *s = &edit.scene[i - 1];
        int x, y, used = s->flags & USED;
        uint32_t in = tab && in_sequence(i) ? start_of(i) : 0;
        int off = tab ? !(can_choose(i) || (in && !first)) : !used ||
            (view == V_COPY_FROM && !usable_source(i));
        int lit = tab ? i == first || (in && in == picked) :
            view == V_COPY_FROM ? held == T_TILE0 + i : i == scene &&
            edit_slot == SLOT;
        int left = x_of_text[tab];
        char label[8];
        tile_place(i, &x, &y);
        box(x, y, 164, 60, off ? BG : PANEL, lit || held == T_TILE0 + i ?
            MAIN : EDGE, lit ? 3 : 2);
        gui_color(off ? DIM : MAIN);
        if (!tab)
            gui_fill(x + 10, y + 22, x + 23, y + 35);
        join(num(join(label, "E"), i), "");
        text(x + left, y + 4, 60, 30, label, F30, off ? DIM : WHITE, LEFT |
             VCENTRE);
        if (!used || (off && !tab))
            continue;
        if (in) {
            gui_color(off ? DIM : MAIN);
            gui_fill(x + 104, y + 8, x + 153, y + 31);
            join(num(join(label, "S"), sequence_number(i)), "");
            text(x + 104, y + 8, 50, 24, label, F20, BG, CENTRE);
            gui_color(off ? DIM : WHITE);
            for (int d = 0; linked(i) && d < 9; d++)
                gui_fill(x + 142 + d, y + 36 + d, x + 142 + d, y + 53 - d);
        }
        if (s->file && have_file[s->file - 1]) {
            text(x + left, y + 32, 128, 24, fit(names[s->file - 1], 13), F20,
                 off ? DIM : MAIN, LEFT | VCENTRE);
            join(num(join(label, "x"), times_of(s)), "");
            if (!tab)
                text(x + 104, y + 4, 54, 30, label, F24, GREY,
                     RIGHT | VCENTRE);
        } else {
            text(x + left, y + 32, 128, 24, tab ? "no audio" :
                 "only effects", F20, off ? DIM : GREY, LEFT | VCENTRE);
        }
    }
}

/* Steps of the knob from 20 Hz: the bars of the filters go as it does, as
 * the ear hears (an octave is always as wide). */
static uint32_t hz_steps(uint32_t hz)
{
    uint32_t n = 0;
    for (uint32_t f = LOWEST; f < hz && f < HIGHEST; f = step_hz(f, 1))
        n++;
    return n;
}

static uint32_t filter_part(uint32_t hz, uint16_t usual)
{
    return 1000 * hz_steps(hz >= LOWEST && hz <= HIGHEST ? hz : usual) /
        hz_steps(HIGHEST);
}

/* Thousandths of the bar of value k, NO_BAR if it has none; the balance
 * from -1000 (all left) to 1000. An HPF that is OFF is empty, an LPF that
 * is OFF full: the end the knob turns them off at. */
#define NO_BAR (-2000)

static int bar_part(uint32_t k)
{
    const scene_t *s = view == V_SCENE ? this_scene() : 0;
    uint16_t flags = s ? s->flags : edit.flags;
    switch (kind(k)) {
    case K_LEVEL:
        return 10 * (s ? s->volume : edit.volume);
    case K_BALANCE:
        return 10 * edit.balance;
    case K_TIMES:
        return 1000 * times_of(s) / MOST_TIMES;
    case K_HPF:
        return flags & HIGHPASS ? (int)filter_part(
            s ? edit.high[chosen - 1] : edit.all_high, USUAL_HIGH) : 0;
    case K_LPF:
        return flags & LOWPASS ? (int)filter_part(
            s ? edit.low[chosen - 1] : edit.all_low, USUAL_LOW) : 1000;
    }
    return NO_BAR;
}

/* As the parameters of the effects on the home screen: dark, filled with
 * the colour of the theme, the value in the middle (work/preview). The one
 * the knob turns has a white edge. */
static void bar(int x, int y, int w, int h, int part, int balance, int lit)
{
    box(x, y, w, h, PANEL, lit ? WHITE : PANEL, 2);
    gui_color(MAIN);
    if (balance) {
        int c = x + w / 2, n = (w / 2 - 3) * (part < 0 ? -part : part) / 1000;
        if (n)
            gui_fill(part < 0 ? c - n : c, y + 3, part < 0 ? c - 1 :
                     c + n - 1, y + h - 4);
        gui_color(GREY);
        gui_fill(c - 1, y + 3, c, y + h - 4);
    } else if (part > 0) {
        gui_fill(x + 3, y + 3, x + 2 + (w - 6) * part / 1000, y + h - 4);
    }
}

static void values_row(const char *const *labels)
{
    char v[32];
    gui_color(EDGE);
    gui_fill(0, 362, 799, 363);
    for (uint32_t k = 0; k < 3; k++) {
        int x = 108 + 202 * k;
        if (!has_value(k))
            continue;
        value_text(v, view == V_SCENE ? side * 3 + k : k);
        text(x - 10, 370, 200, 44, labels[side * 3 + k], F24,
             focus == k ? MAIN : GREY, CENTRE);
        int part = bar_part(k);
        if (part != NO_BAR) {
            bar(x, 418, 180, 50, part, kind(k) == K_BALANCE, focus == k);
            text(x, 418, 180, 50, fit(v, 14), F30, WHITE, CENTRE);
        } else {
            box(x, 418, 180, 50, focus == k ? MAIN : PANEL, MAIN, 2);
            text(x, 418, 180, 50, fit(v, 14), F30, focus == k ? 0 : WHITE,
                 CENTRE);
        }
    }
    for (uint32_t a = 0; a < 2; a++) {
        int on = a ? side == 0 : side == 1, x = a ? 703 : 11;
        box(x, 372, 86, 100, on ? PANEL : BG, held == T_LEFT + a ?
            MAIN : EDGE, 2);
        text(x, 372, 86, 100, a ? ">" : "<", F42, on ? WHITE : DIM, CENTRE);
    }
}

/* "S1: E2 to E4". Returns where it ends. */
static char *sequence_text(char *p, uint32_t s, const char *between)
{
    p = join(num(join(p, "S"), sequence_number(s)), between);
    return num(join(num(p, start_of(s)), " to E"), end_of(s));
}

static void draw_question(void)
{
    static const char *const title[] = {
        "", "REMOVE ALL SCENES?", "", "UNSAVED CHANGES", "IT DOES NOT FIT",
        "", "SWITCH TO GLOBAL VOLUME?"};
    static const char *const lines[][2] = {
        {"", ""},
        {"The 16 scenes of this patch are removed.",
         "Its effects and the audio files stay."},
        {"The effects of this scene are replaced by those",
         "saved in the other one. Its audio does not change."},
        {"There are changes that are not stored.", ""},
        {"There are too many different effects",
         "in the scenes of this patch."},
        {"", "That sequence will be removed."},
        {"All scenes will use the Patch Volume of E0.",
         "To restore their own volumes, go back to INDIVIDUAL."}};
    static const char *const labels[][3] = {
        {""}, {"CANCEL", "REMOVE"}, {"CANCEL", "COPY"},
        {"STORE", "DISCARD", "CANCEL"}, {"OK"}, {"CANCEL", "TURN OFF"},
        {"CANCEL", "SWITCH"}};
    char t[40], why[40];
    const char *first_line = lines[question][0];
    box(60, 60, 680, 330, BG, MAIN, 3);
    if (question == ASK_COPY) {
        char *p = join(t, "COPY ");
        p = source ? num(join(p, "SCENE "), source) : join(p, "PATCH");
        num(join(p, " TO SCENE "), chosen);
    } else if (question == ASK_OFF) {
        join(num(join(t, "TURN SCENE "), chosen), " OFF?");
        join(sequence_text(join(why, "It is in "), chosen, " (E"), ").");
        first_line = why;
    } else {
        join(t, title[question]);
    }
    text(100, 80, 600, 44, t, F34, MAIN, CENTRE);
    for (uint32_t k = 0; k < 2; k++)
        text(80, 150 + 40 * k, 640, 36, k ? lines[question][1] : first_line,
             F24, WHITE, CENTRE);
    for (uint32_t i = 0; i < answers(); i++)
        button(answer_x(i), 300, 140, 60, labels[question][i],
               i == (question == ASK_BACK ? 0 : 1) && question != TOLD_FULL,
               0, held == T_ANSWER0 + i);
}

/* The boxes at the left of the tiles: two lines. */
static void remove_box(int y, uint32_t what, const char *line, int on)
{
    int now = held == what && on;
    uint32_t c = now ? 0 : on ? WHITE : DIM;
    box(10, y, 96, 126, now ? MAIN : PANEL, now ? MAIN : EDGE, 2);
    text(10, y + 22, 96, 40, "REMOVE", F20, c, CENTRE);
    text(10, y + 56, 96, 40, line, F20, c, CENTRE);
}

static void paint_sequences(void)
{
    char t[48], after[48];
    int some = 0;
    for (uint32_t i = 1; i < SCENES; i++)
        some |= linked(i);
    header(0, "", 1);
    join(num(join(t, "S"), sequence_number(picked)), "");
    remove_box(92, T_REMOVE_ONE, picked ? t : "ONE", picked);
    remove_box(228, T_REMOVE, "ALL", some);
    tiles();
    gui_color(EDGE);
    gui_fill(0, 362, 799, 363);
    if (picked) {
        uint32_t end = end_of(picked), next = end + 1;
        sequence_text(t, picked, ": E");
        while (next < SCENES && !(edit.scene[next - 1].flags & USED))
            next++;
        join(num(join(num(join(after, "It stays in E"), end),
                      ". CTRL then goes to E"), next % SCENES), ".");
    }
    text(20, 376, 760, 44, picked ? t : first ? "Now touch the last one" :
         "Touch the first scene of a sequence", F30, WHITE, CENTRE);
    text(20, 422, 760, 40, picked ? after :
         "Scenes in a row, on and with audio.", F24, GREY, CENTRE);
}

/* --- FS TARGET --- */

static const char *const block_names[MODULES] = {
    "FX1", "FX2", "AMP", "NR", "CAB", "EQ", "FX3", "DLY", "RVB"};

/* The modules of FS4 (f 0) or FS5 (1) in a scene, and how many. */
static uint32_t blocks_of(uint32_t s, uint32_t f, uint32_t *n)
{
    uint32_t v = targets(&edit, s) >> 9 * f & 0x1ff;
    *n = 0;
    for (uint32_t m = 0; m < MODULES; m++)
        *n += v >> m & 1;
    return v;
}

static const char *how_many(char *t, uint32_t n)
{
    join(num(t, n), n == 1 ? " block" : " blocks");
    return !n ? "none" : n == MODULES ? "ALL" : t;
}

/* Up to 3 by their names; dx, dy: from one to the next. */
static void write_blocks(uint32_t s, uint32_t f, int x, int y, int w, int dx,
                         int dy, int align)
{
    char t[16];
    uint32_t n, v = blocks_of(s, f, &n);
    if (!n || n > 3)
        text(x, y, w + 2 * dx, 24, how_many(t, n), F20, n ? MAIN : GREY,
             align);
    else
        for (uint32_t m = 0; m < MODULES; m++)
            if (v >> m & 1) {
                text(x, y, w, 24, block_names[m], F20, MAIN, align);
                x += dx, y += dy;
            }
}

static void paint_pick(void)
{
    char t[8];
    header(0, "", 1);
    for (uint32_t i = 0; i < SCENES; i++) {
        int on = !i || edit.scene[i - 1].flags & USED;
        int lit = (i == scene && edit_slot == SLOT) ||
            (on && held == T_TILE0 + i);
        int x = i ? 114 + (i - 1) % 4 * 170 : 10, y = i ? pick_y(i) : 92;
        box(x, y, i ? 164 : 96, i ? 90 : 378, on ? PANEL : BG, lit ? MAIN :
            EDGE, 2);
        num(join(t, "E"), i);
        if (i)
            text(x + 7, y + 3, 60, 32, t, F30, on ? WHITE : DIM,
                 LEFT | VCENTRE);
        for (uint32_t f = 0; on && f < 2; f++) {
            const char *fs = f ? "FS5" : "FS4";
            if (i) {
                text(x + 7, y + 36 + 25 * f, 36, 24, fs, F20, WHITE,
                     LEFT | VCENTRE);
                write_blocks(i, f, x + 43, y + 36 + 25 * f, 38, 39, 0,
                             LEFT | VCENTRE);
            } else {
                text(10, 190 + 138 * f, 96, 30, fs, F24, WHITE, CENTRE);
                write_blocks(0, f, 10, 222 + 138 * f, 96, 0, 28, CENTRE);
            }
        }
    }
    text(10, 100, 96, 50, "E0", F42, WHITE, CENTRE);
    text(10, 146, 96, 28, "patch", F20, GREY, CENTRE);
}

static void paint_targets(void)
{
    char t[24];
    num(join(t, "FS TARGET E"), chosen);
    header(t, "", 1);
    for (uint32_t i = 0; i < 2 * MODULES; i++) {
        uint32_t f = i / MODULES, m = i % MODULES, n;
        int on = blocks_of(chosen, f, &n) >> m & 1;
        int x = block_x(i), y = block_y(i);
        if (!m) {
            box(10, y, 96, 116, PANEL, n ? MAIN : EDGE, 2);
            text(10, y + 12, 96, 50, f ? "FS5" : "FS4", F34, WHITE, CENTRE);
            text(10, y + 66, 96, 34, how_many(t, n), F20, n ? MAIN : GREY,
                 CENTRE);
        }
        box(x, y, 72, 116, on ? MAIN : PANEL, on || held == T_TILE0 + i ?
            MAIN : EDGE, 2);
        text(x, y, 72, 116, block_names[m], F24, on ? 0 : WHITE, CENTRE);
    }
    gui_color(EDGE);
    gui_fill(0, 362, 799, 363);
    text(20, 376, 760, 44, "Each press turns its blocks on or off", F30,
         WHITE, CENTRE);
    text(20, 422, 760, 40,
         "One that is on goes off, and one that is off goes on.", F24, GREY,
         CENTRE);
}

static void paint(void)
{
    static const char *const list_labels[] = {
        "VOLUME", "BALANCE", "MONO", "HPF", "LPF", "PATCH VOLUME"};
    static const char *const scene_labels[] = {
        "AUDIO", "TIMES", "VOLUME", "MONO", "HPF", "LPF"};
    static const char *const setting_names[] = {
        "Audio", "Times", "Volume", "Mono", "HPF", "LPF"};
    char t[40], v[32];
    BG = theme(0), WHITE = theme(1), GREY = theme(2), PANEL = theme(4);
    DIM = theme(5), MAIN = theme(6), EDGE = theme(10);
    gui_trans(2);
    gui_color(BG);
    gui_fill(0, 0, 799, 479);
    if (view == V_FACTORY) {
        header("SCENES", "Factory patch", 0);
        text(60, 170, 680, 50, "Factory patches cannot have scenes.", F30,
             WHITE, CENTRE);
        text(60, 230, 680, 50, "Save it in one of your patches first.", F30,
             GREY, CENTRE);
        return;
    }
    if (view == V_LIST) {
        header(0, "", 1);
        box(10, 92, 96, 126, PANEL, edit_slot == SLOT && scene == 0 ? MAIN :
            EDGE, 2);
        text(10, 106, 96, 50, "E0", F42, WHITE, CENTRE);
        text(10, 162, 96, 40, "patch", F20, GREY, CENTRE);
        remove_box(228, T_REMOVE, "ALL", 1);
        tiles();
        values_row(list_labels);
    } else if (view == V_PICK) {
        paint_pick();
    } else if (view == V_TARGETS) {
        paint_targets();
    } else if (view == V_SEQUENCES) {
        paint_sequences();
    } else if (view == V_SCENE) {
        num(join(t, "SCENE "), chosen);
        header(t, "", 1);
        for (uint32_t k = 0; k < 6; k++) {
            int x = 98 + k % 3 * 202, y = 92 + k / 3 * 92;
            int on = k / 3 == side;
            value_text(v, k);
            box(x, y, 200, 84, PANEL, on ? MAIN : EDGE, on ? 3 : 2);
            text(x, y + 4, 200, 34, setting_names[k], F24, on ? MAIN : GREY,
                 CENTRE);
            text(x + 6, y + 38, 188, 40, fit(v, 14), F30, on ? WHITE : GREY,
                 CENTRE);
        }
        button(98, 282, 200, 70, this_scene()->flags & USED ? "SCENE ON" :
               "SCENE OFF", this_scene()->flags & USED, 0, held == T_ON_OFF);
        button(300, 282, 200, 70, "TEST", 0, !can_test(),
               held == T_TEST && can_test());
        button(502, 282, 200, 70, "COPY FROM...", 0, 0, held == T_COPY);
        values_row(scene_labels);
    } else {
        num(join(t, "COPY TO SCENE "), chosen);
        header(t, "Effects saved with SAVE in:", 0);
        box(10, 92, 96, 262, PANEL, held == T_TILE0 ? MAIN : EDGE, 2);
        text(10, 160, 96, 60, "E0", F42, WHITE, CENTRE);
        text(10, 220, 96, 40, "patch", F20, GREY, CENTRE);
        tiles();
        gui_color(EDGE);
        gui_fill(0, 362, 799, 363);
        text(40, 380, 720, 80, "The audio and its settings do not change.",
             F24, GREY, CENTRE);
    }
    if (question)
        draw_question();
}

/* --- Touches and the encoder --- */

static uint8_t slid;            /* the finger has changed a value sliding */

static void act(uint32_t what)
{
    redraw = 1;
    if (what >= T_ANSWER0) {
        uint32_t q = question, i = what - T_ANSWER0;
        question = NO_QUESTION;
        if (q == ASK_REMOVE && i == 1) {
            remove_all();
        } else if (q == ASK_COPY && i == 1) {
            if (dirty)
                put_config(&edit);
            if (!copy_effects(chosen, source)) {
                load_edit();
                question = TOLD_FULL;
                return;
            }
            view = V_SCENE;
        } else if (q == ASK_OFF && i == 1) {
            remove_sequence(chosen);
            this_scene()->flags &= ~USED;
        } else if (q == ASK_SAME && i == 1) {
            edit.flags |= ONE_VOLUME;
            dirty = 1;
        } else if (q == ASK_BACK && i < 2) {
            if (i == 0)
                put_config(&edit);
            leave = 1;
        }
        return;
    }
    switch (what) {
    case T_BACK:
        if (view == V_SCENE)
            view = V_LIST, side = 0, focus = 0;
        else if (view == V_TARGETS)
            view = V_PICK;
        else if (view == V_COPY_FROM)
            view = V_SCENE;
        else if (dirty)
            question = ASK_BACK;
        else
            leave = 1;
        break;
    case T_STORE:
        if (dirty)
            put_config(&edit);
        break;
    case T_REMOVE:
        if (view == V_LIST)
            question = ASK_REMOVE;
        else                            /* until STORE they can come back */
            for (uint32_t s = 1; s < SCENES; s++)
                if (linked(s))
                    remove_sequence(s);
        break;
    case T_REMOVE_ONE:
        if (picked)
            remove_sequence(picked);
        break;
    case T_TAB0:
    case T_TAB1:
    case T_TAB2:
        view = what == T_TAB0 ? V_LIST : what == T_TAB1 ? V_SEQUENCES :
            V_PICK;
        first = picked = 0;
        break;
    case T_LEFT:
    case T_RIGHT:
        side = what == T_RIGHT;
        if (!has_value(focus))
            focus = 0;
        break;
    case T_ON_OFF:
        if (in_sequence(chosen)) {
            question = ASK_OFF;
            break;
        }
        this_scene()->flags ^= USED;
        dirty = 1;
        break;
    case T_COPY:
        view = V_COPY_FROM;
        break;
    case T_TEST:                    /* as "Test" on the page (op 3) */
        if (can_test())
            go_to(chosen);
        break;
    case T_VALUE0:
    case T_VALUE1:
    case T_VALUE2:
        if (has_value(what - T_VALUE0)) {
            focus = what - T_VALUE0;
            if (kind(focus) == K_TOGGLE && !slid)
                turn(focus, 1);
        }
        break;
    default:
        if (what >= T_TILE0 && view == V_PICK) {
            uint32_t s = what - T_TILE0;
            if (!s || edit.scene[s - 1].flags & USED)
                chosen = s, view = V_TARGETS;
        } else if (what >= T_TILE0 && view == V_TARGETS) {
            if (set_targets(chosen, targets(&edit, chosen) ^
                            1u << (what - T_TILE0)))
                dirty = 1;
            else
                question = TOLD_FULL;
        } else if (what > T_TILE0 && view == V_SEQUENCES) {
            touch_sequence(what - T_TILE0);
        } else if (what >= T_TILE0 && view == V_COPY_FROM) {
            if (usable_source(what - T_TILE0)) {
                source = what - T_TILE0;
                question = ASK_COPY;
            }
        } else if (what >= T_TILE0 + 1) {
            chosen = what - T_TILE0;
            view = V_SCENE, side = 0, focus = 0;
        } else if (what >= T_SETTING0 && what < T_SETTING0 + 6) {
            side = (what - T_SETTING0) / 3;
            focus = (what - T_SETTING0) % 3;
        }
    }
}

/* A finger on a value slides it sideways as the knob turns it: a step each
 * slide_px pixels, to the right up (the finger may leave the box). A switch
 * changes with a touch; sliding, on to the right and off to the left, once. */
#define SWITCH_PX 24
static int slide_from;

static int is_on(void)
{
    return view == V_SCENE ? this_scene()->flags & MONO :
        edit.flags & (side ? ONE_VOLUME : MONO);
}

static void slide(int x)
{
    uint32_t k = held - T_VALUE0;
    int px = slide_px[kind(k)];
    if (kind(k) == K_TOGGLE && !slid &&
        (x - slide_from >= SWITCH_PX || slide_from - x >= SWITCH_PX)) {
        int right = x > slide_from;
        slid = 1;
        focus = k;
        redraw = 1;
        if (right != (is_on() != 0))
            turn(k, right ? 1 : -1);
    }
    if (!px)
        return;
    while (x - slide_from >= px || slide_from - x >= px) {
        int dir = x > slide_from ? 1 : -1;
        slid = 1;
        focus = k;
        turn(k, dir);
        slide_from += dir * px;
    }
}

static void read_touch(void)
{
    uint32_t pressed = TOUCH->pressed != 0;
    uint32_t at = hit(TOUCH->x, TOUCH->y);
    if (pressed && !was_pressed) {
        held = at;
        slid = 0;
        slide_from = TOUCH->x;
        redraw = 1;
    } else if (pressed && !question && held >= T_VALUE0 &&
               held <= T_VALUE2 && has_value(held - T_VALUE0)) {
        slide(TOUCH->x);
    } else if (!pressed && was_pressed) {
        uint32_t h = held;
        held = NONE;
        redraw = 1;
        if (h != NONE && (h == at || slid))
            act(h);
    }
    was_pressed = pressed;
}

/* Screen 12: the four functions of the firmware's table of screens. */
static const struct {
    uint32_t create;
    const char *name;
    uint16_t id, x, y, width, height, flags;
    int32_t extra;
    uint32_t bytes;
} widgets[1] = {{0x00032b17, "Window", 0x800, 0, 0, 800, 480, 0, 0, 0}};

static void on_window(const message_t *m)
{
    if (m->id == 0xf)               /* paint */
        paint();
    else
        default_proc(m);
}

void scenes_ui_enter(void)
{
    refresh();
    read_files();
    load_edit();
    view = edit_slot < USER_PATCHES ? V_LIST : V_FACTORY;
    side = focus = question = leave = 0;
    held = NONE;
    shown_scene = scene;
    was_pressed = TOUCH->pressed != 0;
    window = make_dialog(widgets, 1, on_window, 0, 0, 0);
    gui_exec();
}

void scenes_ui_exit(void)
{
    /* The dialog goes away at the next painting; until then it would take
     * the first touch of the next screen. */
    end_dialog(window, 0);
    gui_exec();
    window = 0;
    stop_hearing(1);                /* not stored: as it was */
}

void scenes_ui_update(void)
{
    if (leave) {
        leave = 0;
        go_screen(GLOBAL);
        return;
    }
    read_touch();
    if (SLOT != edit_slot) {        /* another patch, from outside */
        stop_hearing(0);
        load_edit();
        view = edit_slot < USER_PATCHES ? V_LIST : V_FACTORY;
        question = 0;
        redraw = 1;
    }
    if (scene != shown_scene) {     /* CTRL: the screen follows */
        shown_scene = scene;
        if (view == V_SCENE && !question) {
            if (scene)
                chosen = scene;
            else
                view = V_LIST, side = 0, focus = 0;
        } else if (view == V_TARGETS && !question) {
            chosen = scene;
        }
        redraw = 1;
    }
    if (redraw) {
        redraw = changed = 0;
        invalidate(window);
        gui_exec();
    } else if (changed) {
        static const gui_rect_t row = {0, 364, 799, 479},
            store = {633, 4, 778, 73};
        uint32_t c = changed;
        changed = 0;
        if (c & 1)
            invalidate_rect(window, &row);
        if (c & 0x80)
            invalidate_rect(window, &store);
        for (uint32_t k = 0; k < 6; k++)
            if (c & 2u << k) {
                int x = 98 + k % 3 * 202, y = 92 + k / 3 * 92;
                gui_rect_t r = {x, y, x + 199, y + 83};
                invalidate_rect(window, &r);
            }
        gui_exec();
    }
}

/* Events of the pedal, as GLOBAL takes them (FUN_0001a1ac): touches to the
 * GUI, the expression pedals to FUN_0000266e, and everything else, after
 * what this screen does with it, to the two functions every screen ends
 * with: the footswitches go there, CTRL included (FUN_0000ed28 calls
 * FUN_00009344). Here the encoder changes the chosen value, and a click goes
 * to the next one. */
uint32_t scenes_ui_event(const uint8_t *e)
{
    uint32_t kind = e[7] >> 4;
    if (kind == 1)
        return exp_event(e);
    if (kind == 2) {
        touch_in(e, (void *)TOUCH);
    } else if (!question && (view == V_LIST || view == V_SCENE)) {
        if (e[7] == 0x30 && e[6] <= 1) {
            turn(focus, e[6] ? 1 : -1);
        } else if (e[7] == 0x44 && e[6] == 0) {
            do
                focus = (focus + 1) % 3;
            while (!has_value(focus));
            redraw = 1;
        }
    }
    common_event(e);
    footswitch_event(e);
    return 0;
}
