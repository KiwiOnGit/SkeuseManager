/* Skeuse Manager - iOS 7.1.2 on the iPhone 6s (N71AP / N71mAP). GPL-2.0-or-later.
 *
 * iOS 7 vibrates by setting properties on an IOKit service named "vibrator" (CoreMedia, FigVibrator*). The 6s has no such
 * service: its Taptic Engine hangs on an audio amplifier ("audio-actuator", CS35L21). In mediaserverd this library answers
 * for "vibrator" and plays the on/off pattern on that amplifier as a sine at the engine's resonance.
 *
 * How the amplifier is driven (IOAudio2DeviceUserClient of the iOS 10 kernel: the calls, the control numbers and writing the
 * samples only after StartIO) is taken from tools/ondevice/skeuse_6s_vibe.c in Skeuse pull request 21, for iOS 6. Going
 * through CoreAudio did not work on iOS 7: it refuses the volume and mute controls, and the engine stays silent.
 *
 * Pattern (IORegistryEntrySetCFProperties): {hertz_millisecs: [on, ms, off, ms, ...], repeat: bool}; "on" is true or
 * {Intensity: 0..65536}, "off" is false or 0. Anything that is not a dictionary stops.
 *
 * Settings, read before each vibration: /private/var/mobile/Media/skeuse_vibe.txt, "strength hertz" (0.5 0; hertz 0 = the
 * phone's own calibration). Strength 0 turns it off; the most is what that pull request uses. Messages go to the system log. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>

typedef const void *Ref;
typedef uint32_t io_t;

extern io_t IOServiceGetMatchingService(io_t, Ref);
extern int IORegistryEntrySetCFProperties(io_t, Ref);
extern Ref IOServiceNameMatching(const char *);
extern Ref IORegistryEntryCreateCFProperty(io_t, Ref, Ref, uint32_t);
extern int IOServiceGetMatchingServices(io_t, Ref, io_t *);
extern io_t IOIteratorNext(io_t);
extern int IOObjectRelease(io_t), IOObjectRetain(io_t);
extern int IORegistryEntryGetChildIterator(io_t, const char *, io_t *);
extern int IOObjectGetClass(io_t, char *);
extern int IOServiceOpen(io_t, uint32_t, uint32_t, io_t *), IOServiceClose(io_t);
extern int IOConnectMapMemory(io_t, uint32_t, uint32_t, uintptr_t *, uintptr_t *, uint32_t);
extern int IOConnectCallScalarMethod(io_t, uint32_t, const uint64_t *, uint32_t, uint64_t *, uint32_t *);
extern uint32_t mach_task_self_;
extern double sin(double);
extern Ref CFStringCreateWithCString(Ref, const char *, uint32_t);
extern unsigned char CFStringGetCString(Ref, char *, long, uint32_t);
extern unsigned long CFGetTypeID(Ref), CFDictionaryGetTypeID(void), CFArrayGetTypeID(void), CFNumberGetTypeID(void),
    CFBooleanGetTypeID(void), CFStringGetTypeID(void), CFDataGetTypeID(void);
extern Ref CFDictionaryGetValue(Ref, Ref), CFArrayGetValueAtIndex(Ref, long);
extern long CFArrayGetCount(Ref), CFDataGetLength(Ref);
extern const uint8_t *CFDataGetBytePtr(Ref);
extern unsigned char CFNumberGetValue(Ref, long, void *), CFBooleanGetValue(Ref);
extern void CFRelease(Ref);
extern void *dispatch_semaphore_create(long);
extern long dispatch_semaphore_signal(void *), dispatch_semaphore_wait(void *, uint64_t);
extern int pthread_create(void *, const void *, void *(*)(void *), void *);
extern void syslog(int, const char *, ...);
extern const char *getprogname(void);

#define SETTINGS "/private/var/mobile/Media/skeuse_vibe.txt"
#define RATE 48000.0
#define MAX_AMP 0.73f
#define DEF_AMP 0.5f
#define MAX_SEG 32
#define MAX_ON_MS 5000        /* FigVibratorGetMinMaxDurations: 20..5000 ms */
#define MAX_TOTAL_MS 60000    /* stop on our own if nobody does */
#define RAMP 160

typedef struct { float level; uint32_t frames; } Seg;   /* frames: milliseconds */
typedef struct { Seg s[MAX_SEG]; uint32_t n; int repeat; } Pattern;

static volatile int g_lock;               /* guards g_next, g_seq */
static Pattern g_next;                    /* n = 0: stop */
static uint32_t g_seq;
static void *g_wake;                      /* semaphore: something for the worker to do */
static float g_amp = DEF_AMP, g_hz = 170.0f, g_cal = 170.0f;
static io_t g_node;                       /* the "audio-actuator" node */
static io_t g_conn;
static int16_t *g_pcm;
static uint32_t g_frames;

static void lock(void) { while (__sync_lock_test_and_set(&g_lock, 1)) usleep(50); }
static void unlock(void) { __sync_lock_release(&g_lock); }
static uint32_t current(void) { lock(); uint32_t s = g_seq; unlock(); return s; }

static void settings(void) {
    float v[2] = {DEF_AMP, 0};
    char b[64];
    int fd = open(SETTINGS, O_RDONLY);
    if (fd >= 0) {
        long n = read(fd, b, sizeof b - 1);
        close(fd);
        b[n > 0 ? n : 0] = 0;
        char *p = b;
        for (int i = 0; i < 2; i++) { char *e; double d = strtod(p, &e); if (e == p) break; v[i] = (float)d; p = e; }
    }
    g_amp = v[0] >= 0 && v[0] <= MAX_AMP ? v[0] : v[0] > MAX_AMP ? MAX_AMP : DEF_AMP;   /* also catches NaN */
    g_hz = v[1] >= 100 && v[1] <= 200 ? v[1] : g_cal;
}

/* The AppleEmbeddedAudioDevice at or below the node; the caller owns the reference. */
static io_t find_device(io_t node, int depth) {
    char cls[128] = "";
    io_t it = 0, x, found = 0;
    if (!IOObjectGetClass(node, cls) && !strcmp(cls, "AppleEmbeddedAudioDevice")) { IOObjectRetain(node); return node; }
    if (depth > 6 || IORegistryEntryGetChildIterator(node, "IOService", &it)) return 0;
    while ((x = IOIteratorNext(it))) { if (!found) found = find_device(x, depth + 1); IOObjectRelease(x); }
    IOObjectRelease(it);
    return found;
}

static int open_device(void) {
    if (g_conn) return 1;
    io_t dev = g_node ? find_device(g_node, 0) : 0, c = 0;
    uintptr_t addr = 0, size = 0;
    int r1 = dev ? IOServiceOpen(dev, mach_task_self_, 0, &c) : -1, r2 = -1;
    if (dev) IOObjectRelease(dev);
    if (!r1 && c) r2 = IOConnectMapMemory(c, 0x100000c8, mach_task_self_, &addr, &size, 1);   /* output stream 200 */
    syslog(5, "skeuse_vibe: amplifier %u, open %#x, buffer %#x, %u bytes", dev, r1, r2, (unsigned)size);
    if (r2 || !addr || size < 4096) { if (!r1 && c) IOServiceClose(c); return 0; }
    g_conn = c; g_pcm = (int16_t *)addr; g_frames = (uint32_t)(size / 2);
    return 1;
}

static int control(uint64_t id, uint64_t value) {
    uint64_t in[2] = {id, value}, out = 0;
    uint32_t n = 1;
    return IOConnectCallScalarMethod(g_conn, 2, in, 2, &out, &n);
}

static int pause_ms(uint32_t seq, uint32_t ms) {   /* 1: there is a new request */
    while (ms) {
        uint32_t t = ms > 10 ? 10 : ms;
        usleep(t * 1000);
        ms -= t;
        if (current() != seq) return 1;
    }
    return 0;
}

static int buzz(uint32_t seq, uint32_t ms, float level, int log) {
    uint64_t on[2] = {200, 1}, off[2] = {200, 0};
    uint32_t cycles = (uint32_t)(g_hz * g_frames / RATE + 0.5);   /* whole cycles: the buffer plays in a loop */
    double w = 6.283185307179586 * cycles / g_frames, a = 32767.0 * g_amp * level;
    int m = control(303, 0), k = control(304, 0), v = control(305, 204);   /* not muted; 204 = 0 dB */
    int e = IOConnectCallScalarMethod(g_conn, 6, on, 2, 0, 0), s = IOConnectCallScalarMethod(g_conn, 0, 0, 0, 0, 0), stop = 0;
    if (log || e || s)
        syslog(5, "skeuse_vibe: %u ms, strength %d%%, %u cycles in %u; mute %#x %#x volume %#x stream %#x start %#x", ms,
               (int)(g_amp * level * 100), cycles, g_frames, m, k, v, e, s);
    if (!e && !s) {   /* StartIO clears the buffer */
        for (uint32_t i = 0; i < g_frames; i++) g_pcm[i] = (int16_t)(a * (i < RAMP ? i / (double)RAMP : 1) * sin(w * i));
        uint32_t first = ms > 100 ? 100 : ms;
        stop = pause_ms(seq, first);
        if (!stop && ms > first) {   /* no soft start when the loop comes round */
            for (uint32_t i = 0; i < RAMP; i++) g_pcm[i] = (int16_t)(a * sin(w * i));
            stop = pause_ms(seq, ms - first);
        }
        memset(g_pcm, 0, g_frames * 2);
        usleep(20000);
    }
    if (!s) IOConnectCallScalarMethod(g_conn, 1, 0, 0, 0, 0);
    if (!e) IOConnectCallScalarMethod(g_conn, 6, off, 2, 0, 0);
    control(303, 1);
    control(305, 0);
    return stop || e || s;
}

static void *worker(void *arg) {
    static Pattern p;
    uint32_t seen = 0, logged = 0;
    (void)arg;
    for (;;) {
        dispatch_semaphore_wait(g_wake, ~0ull);
        lock(); uint32_t seq = g_seq; p = g_next; unlock();
        if (seq == seen) continue;
        seen = seq;
        if (!p.n) continue;
        settings();
        if (g_amp <= 0 || !open_device()) continue;
        uint32_t total = 0;
        int stop = 0;
        do {
            for (uint32_t i = 0; i < p.n && !stop && total < MAX_TOTAL_MS; i++) {
                total += p.s[i].frames;
                stop = p.s[i].level > 0 ? buzz(seq, p.s[i].frames, p.s[i].level, logged++ < 20) : pause_ms(seq, p.s[i].frames);
            }
        } while (p.repeat && !stop && total < MAX_TOTAL_MS);
    }
    return 0;
}

static Ref str(const char *s) { return CFStringCreateWithCString(0, s, 0x08000100); }

/* 0..1 for an "on" part, 0 for "off" */
static float level_of(Ref v) {
    if (!v) return 0;
    unsigned long t = CFGetTypeID(v);
    int32_t n = 0;
    if (t == CFBooleanGetTypeID()) return CFBooleanGetValue(v) ? 1 : 0;
    if (t == CFDictionaryGetTypeID()) {
        static Ref key;
        if (!key) key = str("Intensity");
        Ref x = CFDictionaryGetValue(v, key);
        if (!x || CFGetTypeID(x) != CFNumberGetTypeID() || !CFNumberGetValue(x, 3, &n)) return 1;
        return n <= 0 ? 0 : n >= 65536 ? 1 : n / 65536.0f;
    }
    if (t == CFNumberGetTypeID() && CFNumberGetValue(v, 3, &n)) return n > 0 ? 1 : 0;
    return 0;
}

static void request(Ref props) {
    static Ref kpat, krep;
    static Pattern p;   /* FigVibrator calls under its own mutex */
    if (!kpat) { kpat = str("hertz_millisecs"); krep = str("repeat"); }
    p.n = 0; p.repeat = 0;
    if (props && CFGetTypeID(props) == CFDictionaryGetTypeID()) {
        Ref a = CFDictionaryGetValue(props, kpat), r = CFDictionaryGetValue(props, krep);
        long n = a && CFGetTypeID(a) == CFArrayGetTypeID() ? CFArrayGetCount(a) / 2 : 0;
        for (long i = 0; i < n && p.n < MAX_SEG; i++) {
            Ref t = CFArrayGetValueAtIndex(a, 2 * i + 1);
            int32_t ms = 0;
            if (!t || CFGetTypeID(t) != CFNumberGetTypeID() || !CFNumberGetValue(t, 3, &ms) || ms <= 0) continue;
            float level = level_of(CFArrayGetValueAtIndex(a, 2 * i));
            if (ms > (level > 0 ? MAX_ON_MS : 60000)) ms = level > 0 ? MAX_ON_MS : 60000;
            p.s[p.n].level = level; p.s[p.n++].frames = (uint32_t)ms;
        }
        p.repeat = r && level_of(r) > 0;
    }
    lock(); g_next = p; g_seq++; unlock();
    dispatch_semaphore_signal(g_wake);
}

static int is_vibrator(Ref m) {
    static Ref key;
    char b[32] = "";
    if (!m || CFGetTypeID(m) != CFDictionaryGetTypeID()) return 0;
    if (!key) key = str("IONameMatch");
    Ref v = CFDictionaryGetValue(m, key);
    return v && CFGetTypeID(v) == CFStringGetTypeID() && CFStringGetCString(v, b, sizeof b, 0x08000100) && !strcmp(b, "vibrator");
}

/* The 6s's amplifier node; also reads this phone's resonance (third float of the calibration). */
static io_t actuator(void) {
    io_t it = 0, x, found = 0;
    if (IOServiceGetMatchingServices(0, IOServiceNameMatching("audio-actuator"), &it)) return 0;
    Ref key = str("actuator-calibration");
    while ((x = IOIteratorNext(it))) {
        Ref d = found ? 0 : IORegistryEntryCreateCFProperty(x, key, 0, 0);
        if (d && CFGetTypeID(d) == CFDataGetTypeID() && CFDataGetLength(d) >= 16) {
            uint32_t ver; float hz;
            memcpy(&ver, CFDataGetBytePtr(d), 4); memcpy(&hz, CFDataGetBytePtr(d) + 12, 4);
            if (ver == 5 && hz >= 100 && hz <= 200) g_cal = hz;
            found = x;
        } else IOObjectRelease(x);
        if (d) CFRelease(d);
    }
    IOObjectRelease(it);
    CFRelease(key);
    return found;
}

static io_t g_service;
io_t skeuse_vibe_get(io_t port, Ref matching) {
    int vib = g_wake && is_vibrator(matching);
    io_t s = IOServiceGetMatchingService(port, matching);   /* releases matching */
    if (s || !vib) return s;
    s = actuator();   /* the caller owns this reference */
    if (s) {
        if (!g_service) syslog(5, "skeuse_vibe: the Taptic Engine answers as vibrator, %d Hz", (int)g_cal);
        g_node = g_service = s;
    }
    return s;
}

int skeuse_vibe_set(io_t entry, Ref props) {
    if (!g_service || entry != g_service) return IORegistryEntrySetCFProperties(entry, props);
    request(props);
    return 0;
}

__attribute__((used, section("__DATA,__interpose"))) static struct { void *rep, *orig; } g_interpose[] = {
    {(void *)skeuse_vibe_get, (void *)IOServiceGetMatchingService},
    {(void *)skeuse_vibe_set, (void *)IORegistryEntrySetCFProperties}};

__attribute__((constructor)) static void init(void) {
    static uintptr_t thread;
    const char *p = getprogname();
    if (!p || strcmp(p, "mediaserverd")) return;
    void *w = dispatch_semaphore_create(0);
    g_wake = w;
    if (w && pthread_create(&thread, 0, worker, 0)) g_wake = 0;
}
