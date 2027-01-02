/* skeuse_batt7: real battery level for iOS 7.1.2 on the iPhone 6s (SPDX-License-Identifier: GPL-2.0-or-later)
 *
 * iOS 7's battery reader (UserEventPlugins/AppleHDQGasGauge.plugin) drives the gauge chip by hand through the serial port
 * /dev/cu.gas-gauge. On the iOS 10 kernel its reads end in "select: Operation timed out", so the charger driver never gets a
 * value and keeps what it guessed from the voltage at start (CapacityEstimated): the phone shows 100% until it turns off.
 * iOS 10's reader asks the kernel instead. This daemon does the same and replaces iOS 7's plug-in, which must not be
 * loaded together with it:
 *   AppleHDQGasGaugeControl, method 8: gauge register in, 16-bit value out (as in iOS 10.2.1's 32-bit AppleHDQGasGauge)
 *   AppleARMPMUCharger: the values are set as registry properties, with the names and units both iOS versions use
 */
#include <stdint.h>
#include <stddef.h>
typedef const void *CF; typedef uint32_t io_t; typedef int kr_t;
extern CF kCFAllocatorDefault, kCFBooleanTrue, kCFBooleanFalse;
extern const char kCFTypeDictionaryKeyCallBacks[], kCFTypeDictionaryValueCallBacks[];
extern CF CFStringCreateWithCString(CF, const char *, uint32_t), CFNumberCreate(CF, long, const void *);
extern CF CFDictionaryCreateMutable(CF, long, const void *, const void *);
extern void CFDictionarySetValue(CF, CF, CF), CFRelease(CF);
extern CF IOServiceMatching(const char *), IORegistryEntryCreateCFProperty(io_t, CF, CF, uint32_t);
extern io_t IOServiceGetMatchingService(io_t, CF);
extern kr_t IOServiceOpen(io_t, io_t, uint32_t, io_t *), IOServiceClose(io_t), IOObjectRelease(io_t);
extern kr_t IOConnectCallScalarMethod(io_t, uint32_t, const uint64_t *, uint32_t, uint64_t *, uint32_t *);
extern kr_t IORegistryEntrySetCFProperties(io_t, CF);
extern io_t mach_task_self_;
extern unsigned sleep(unsigned);
#ifdef BATT_LOG      /* test builds: a log that can be read over USB */
extern int open(const char *, int, ...), close(int), snprintf(char *, size_t, const char *, ...); extern long write(int, const void *, size_t), lseek(int, long long, int), time(long *);
#define LOG(...) do { char b_[256]; int n_ = snprintf(b_, sizeof b_, "%ld ", time(0)); n_ += snprintf(b_ + n_, sizeof b_ - n_, __VA_ARGS__); \
    int f_ = open("/private/var/mobile/Media/skeuse_batt.log", 0x209, 0644); if (f_ >= 0) { write(f_, b_, n_); close(f_); } } while (0)
#else
#define LOG(...) do {} while (0)
#endif

enum { TEMP = 0x06, VOLT = 0x08, FLAGS = 0x0a, REMAIN = 0x10, FULL = 0x12, CURRENT = 0x14, TIME = 0x16, CYCLES = 0x2a };
enum { READ16 = 8, PERIOD = 20, TRIES = 3 };
struct batt { int temp, mv, flags, remain, full, ma, minutes, cycles; };

static int rd(io_t c, unsigned reg, int *v) {
    for (int i = 0; i < TRIES; i++) {
        uint64_t in = reg, out = 0; uint32_t n = 1;
        if (IOConnectCallScalarMethod(c, READ16, &in, 1, &out, &n) == 0 && n == 1 && out <= 0xffff) { *v = (int)out; return 0; }
    }
    return -1;
}

/* 0 = every value was read and is possible for this battery; anything else is not published */
int batt_read(io_t c, struct batt *b) {
    if (rd(c, TEMP, &b->temp) || rd(c, VOLT, &b->mv) || rd(c, FLAGS, &b->flags) || rd(c, REMAIN, &b->remain) || rd(c, FULL, &b->full) ||
        rd(c, CURRENT, &b->ma) || rd(c, TIME, &b->minutes) || rd(c, CYCLES, &b->cycles)) return -1;
    b->ma = (int16_t)b->ma; b->minutes = (int16_t)b->minutes;
    if (b->mv < 2500 || b->mv > 4600 || b->full < 300 || b->full > 5000 || b->remain > b->full + b->full / 5) return -2;
    if (b->temp < 2331 || b->temp > 3731 || b->flags == 0xffff || b->cycles > 10000) return -3;      /* 0.1 K: -40..100 C */
    return 0;
}

static void set(CF d, const char *k, CF v) {
    CF s = CFStringCreateWithCString(kCFAllocatorDefault, k, 0x08000100);
    if (s && v) CFDictionarySetValue(d, s, v);
    if (s) CFRelease(s);
}
static void num(CF d, const char *k, int v) {
    CF n = CFNumberCreate(kCFAllocatorDefault, 9 /* int */, &v);
    set(d, k, n); if (n) CFRelease(n);
}

kr_t batt_publish(io_t charger, const struct batt *b, int critical) {
    CF d = CFDictionaryCreateMutable(kCFAllocatorDefault, 0, kCFTypeDictionaryKeyCallBacks, kCFTypeDictionaryValueCallBacks);
    if (!d) return -1;
    num(d, "Temperature", b->temp * 10 - 27320);      /* 0.01 C */
    num(d, "Amperage", b->ma);
    num(d, "Voltage", b->mv);
    num(d, "TimeRemaining", b->minutes);
    num(d, "CurrentCapacity", b->remain);             /* mAh; the driver makes the percentage from these two */
    num(d, "MaxCapacity", b->full);
    num(d, "CycleCount", b->cycles);
    set(d, "AtCriticalLevel", critical ? kCFBooleanTrue : kCFBooleanFalse);
    kr_t r = IORegistryEntrySetCFProperties(charger, d);
    CFRelease(d);
    return r;
}

/* The gauge says "empty" (flag bit 2, the one iOS 10 uses), the voltage agrees and it isn't charging, in two readings in a
 * row: iOS then shuts down properly. One wrong reading can't turn the phone off. */
int batt_critical(const struct batt *b, int *count) {
    *count = (b->flags & 4) && b->mv < 3400 && b->ma < 0 ? *count + 1 : 0;
    return *count >= 2;
}

struct state { io_t gauge, charger; int low, fails, last; };
/* One round. Returns 1 if new values were published. */
int batt_step(struct state *s) {
    if (!s->charger) s->charger = IOServiceGetMatchingService(0, IOServiceMatching("AppleARMPMUCharger"));
    if (!s->gauge) {
        io_t g = IOServiceGetMatchingService(0, IOServiceMatching("AppleHDQGasGaugeControl"));
        if (g) { kr_t r = IOServiceOpen(g, mach_task_self_, 0, &s->gauge); IOObjectRelease(g); if (r) s->gauge = 0; LOG("open gauge %#x\n", r); }
    }
    if (!s->gauge || !s->charger) return 0;
    struct batt b; int r = batt_read(s->gauge, &b);
    if (r) {
        if (++s->fails <= 5 || s->fails % 100 == 0) LOG("read failed %d (%d in a row)\n", r, s->fails);
        if (s->fails % 5 == 0) { IOServiceClose(s->gauge); s->gauge = 0; }      /* start over with a new connection */
        return 0;
    }
    s->fails = 0;
    int crit = batt_critical(&b, &s->low); r = batt_publish(s->charger, &b, crit);
    int pct = b.remain * 100 / b.full;
    if (r || crit || pct != s->last) LOG("%d%% %d/%d mAh %d mV %d mA temp %d flags %#x cycles %d critical %d set %#x\n", pct, b.remain, b.full, b.mv, b.ma, b.temp, b.flags, b.cycles, crit, r);
    s->last = pct;
    return r == 0;
}

#ifndef BATT_TEST
int main(void) {
    static struct state s; s.last = -1;
    LOG("start\n");
    for (;;) sleep(batt_step(&s) ? PERIOD : s.gauge ? 5 : 2);
}
#endif
