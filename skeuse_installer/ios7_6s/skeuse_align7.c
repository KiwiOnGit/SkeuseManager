/* Skeuse Manager - iOS 7.1.2 on the iPhone 6s (N71AP / N71mAP). GPL-2.0-or-later.
 *
 * The A9 Metal driver only takes an IOSurface texture whose first pixel is 16-byte aligned; Metal aborts the process
 * otherwise (validateStrideTextureParameters, "offset must be aligned"). QuartzCore hands over pictures that start in the
 * middle of a buffer. This gives the renderer an aligned copy of such a picture. Loaded only into backboardd.
 *
 * Idea and hook point: skeuse_iosurface_align.c for iOS 6 by Pavel Bibichenko (Skeuse, GPL-2.0-or-later).
 * Different here: installed when the renderer creates its device, so before the first texture (the iOS 6 one waits a
 * second); no private IOSurface layout, the rows are read with vm_read_overwrite, which fails instead of crashing;
 * any single-plane pixel format; a picture that can't be copied is left out instead of aborting.
 *
 * Off switch (restart backboardd): /private/var/tmp/skeuse_no_align7   Log: /private/var/tmp/skeuse_align7.log */
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <dlfcn.h>

struct mach_header { uint32_t magic; int32_t cpu, sub; uint32_t type, ncmds, sizeofcmds, flags; };
extern uint32_t _dyld_image_count(void);
extern const struct mach_header *_dyld_get_image_header(uint32_t);
extern const char *_dyld_get_image_name(uint32_t);
extern void _dyld_register_func_for_add_image(void (*)(const struct mach_header *, intptr_t));
extern const char *getprogname(void);
extern unsigned mach_task_self_;
extern int vm_read_overwrite(unsigned task, uint32_t addr, uint32_t size, uint32_t data, uint32_t *out);

#define OFF_PATH "/private/var/tmp/skeuse_no_align7"
#define RENDERER "/System/Library/Extensions/AppleMetalGLRenderer.bundle/AppleMetalGLRenderer"
#define CREATE_SLOT 0x1f060u   /* __la_symbol_ptr -> __MTLCreateGLMetalDevice, from the renderer's header */
#define BIND_RETURN 0x79e8u    /* return address of newTextureWithDescriptor:iosurface:plane: in getIOSurfaceResource */
#define ALIGN 16u
static const uint8_t RENDERER_UUID[16] = {0x31,0x7f,0x2f,0x84,0xbd,0x34,0x3d,0xe1,0xac,0xa4,0xf4,0x2f,0xeb,0x61,0x40,0xd5};

typedef const void *Ref;
typedef void *(*create_fn)(void *, void *, void *, void *);
typedef void *(*bind_fn)(void *, void *, void *, Ref, unsigned);

static struct {
    Ref (*create)(Ref);
    void *(*base)(Ref);
    uint32_t (*width)(Ref), (*height)(Ref), (*stride)(Ref), (*element)(Ref), (*planes)(Ref), (*alloc)(Ref), (*format)(Ref);
    int (*lock)(Ref, uint32_t, uint32_t *), (*unlock)(Ref, uint32_t, uint32_t *);
    Ref (*dict)(Ref, const Ref *, const Ref *, long, const void *, const void *);
    Ref (*number)(Ref, long, const void *);
    void (*release)(Ref);
    const void *kcb, *vcb;
    Ref key[6];
} F;
static create_fn g_create;
static bind_fn g_bind;
static uintptr_t g_base;
static volatile int g_logged;

static void alog(const char *s) {
    int fd = open("/private/var/tmp/skeuse_align7.log", O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd >= 0) { (void)write(fd, s, strlen(s)); close(fd); }
}

static int load_api(void) {
    void *s = dlopen("/System/Library/PrivateFrameworks/IOSurface.framework/IOSurface", RTLD_NOW);
    void *c = dlopen("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation", RTLD_NOW);
    if (!s || !c) return 0;
    const struct { void *lib; void **fn; const char *name; } t[] = {
        {s, (void **)&F.create, "IOSurfaceCreate"}, {s, (void **)&F.base, "IOSurfaceGetBaseAddress"},
        {s, (void **)&F.width, "IOSurfaceGetWidth"}, {s, (void **)&F.height, "IOSurfaceGetHeight"},
        {s, (void **)&F.stride, "IOSurfaceGetBytesPerRow"}, {s, (void **)&F.element, "IOSurfaceGetBytesPerElement"},
        {s, (void **)&F.planes, "IOSurfaceGetPlaneCount"}, {s, (void **)&F.alloc, "IOSurfaceGetAllocSize"},
        {s, (void **)&F.format, "IOSurfaceGetPixelFormat"}, {s, (void **)&F.lock, "IOSurfaceLock"},
        {s, (void **)&F.unlock, "IOSurfaceUnlock"}, {c, (void **)&F.dict, "CFDictionaryCreate"},
        {c, (void **)&F.number, "CFNumberCreate"}, {c, (void **)&F.release, "CFRelease"},
        {c, (void **)&F.kcb, "kCFTypeDictionaryKeyCallBacks"}, {c, (void **)&F.vcb, "kCFTypeDictionaryValueCallBacks"},
    };
    for (unsigned i = 0; i < sizeof t / sizeof *t; i++) if (!(*t[i].fn = dlsym(t[i].lib, t[i].name))) return 0;
    static const char *const k[6] = {"kIOSurfaceWidth", "kIOSurfaceHeight", "kIOSurfaceBytesPerElement",
                                     "kIOSurfaceBytesPerRow", "kIOSurfaceAllocSize", "kIOSurfacePixelFormat"};
    for (unsigned i = 0; i < 6; i++) {
        const Ref *p = dlsym(s, k[i]);
        if (!p || !*p) return 0;
        F.key[i] = *p;
    }
    return 1;
}

static Ref new_surface(uint32_t w, uint32_t h, uint32_t el, uint32_t stride, uint32_t fmt) {
    int32_t v[6] = {(int32_t)w, (int32_t)h, (int32_t)el, (int32_t)stride, (int32_t)(stride * h), (int32_t)fmt};
    Ref num[6], out = 0;
    unsigned n = 0, want = fmt ? 6 : 5;
    while (n < want && (num[n] = F.number(0, 3 /* SInt32 */, &v[n]))) n++;
    if (n == want) {
        Ref d = F.dict(0, F.key, num, (long)n, F.kcb, F.vcb);
        if (d) { out = F.create(d); F.release(d); }
    }
    while (n) F.release(num[--n]);
    return out;
}

static Ref aligned_copy(Ref src) {
    if (F.planes(src)) return 0;
    uint32_t w = F.width(src), h = F.height(src), el = F.element(src), stride = F.stride(src);
    if (!w || !h || !el || el > 16 || w > stride / el || stride > (64u << 20) / h) return 0;
    uint32_t row = w * el;
    Ref dst = new_surface(w, h, el, stride, F.format(src));
    if (!dst) return 0;
    int ok = 0;
    if (!F.lock(src, 1 /* read only */, 0)) {
        if (!F.lock(dst, 0, 0)) {
            uint32_t from = (uint32_t)(uintptr_t)F.base(src), to = (uint32_t)(uintptr_t)F.base(dst), ds = F.stride(dst);
            ok = from && to && !(to & (ALIGN - 1)) && ds >= row && (uint64_t)ds * (h - 1) + row <= F.alloc(dst);
            for (uint32_t y = 0, got; ok && y < h; y++)
                ok = !vm_read_overwrite(mach_task_self_, from + y * stride, row, to + y * ds, &got) && got == row;
            if (F.unlock(dst, 0, 0)) ok = 0;
        }
        F.unlock(src, 1, 0);
    }
    if (ok) return dst;
    F.release(dst);
    return 0;
}

void *skeuse_align_bind(void *dev, void *sel, void *desc, Ref surf, unsigned plane) {
    uintptr_t lr = (uintptr_t)__builtin_return_address(0) & ~(uintptr_t)1;
    if (!surf || plane || lr - g_base != BIND_RETURN || F.planes(surf) || !((uintptr_t)F.base(surf) & (ALIGN - 1)))
        return g_bind(dev, sel, desc, surf, plane);
    Ref copy = aligned_copy(surf);
    if (g_logged < 24) {
        char b[160];
        g_logged++;
        snprintf(b, sizeof b, "picture %ux%u row %u element %u format %#x at %#x: %s\n", (unsigned)F.width(surf),
                 (unsigned)F.height(surf), (unsigned)F.stride(surf), (unsigned)F.element(surf), (unsigned)F.format(surf),
                 (unsigned)(uintptr_t)F.base(surf), copy ? "aligned copy" : "left out");
        alog(b);
    }
    if (!copy) return 0;   /* the renderer handles a missing texture */
    void *tex = g_bind(dev, sel, desc, copy, plane);   /* the texture keeps its surface */
    F.release(copy);
    return tex;
}

static void hook_device(void *dev) {
    void *(*cls)(void *) = dlsym(RTLD_DEFAULT, "object_getClass");
    void *(*reg)(const char *) = dlsym(RTLD_DEFAULT, "sel_registerName");
    void *(*method)(void *, void *) = dlsym(RTLD_DEFAULT, "class_getInstanceMethod");
    bind_fn (*imp)(void *) = dlsym(RTLD_DEFAULT, "method_getImplementation");
    const char *(*enc)(void *) = dlsym(RTLD_DEFAULT, "method_getTypeEncoding");
    bind_fn (*replace)(void *, void *, bind_fn, const char *) = dlsym(RTLD_DEFAULT, "class_replaceMethod");
    if (!cls || !reg || !method || !imp || !enc || !replace || !load_api()) { alog("missing functions: not aligning\n"); return; }
    void *c = cls(dev), *s = reg("newTextureWithDescriptor:iosurface:plane:"), *m = method(c, s);
    if (!m || imp(m) == skeuse_align_bind) return;
    g_bind = imp(m);
    replace(c, s, skeuse_align_bind, enc(m));
    alog("aligning pictures\n");
}

void *skeuse_align_create(void *a, void *b, void *c, void *d) {
    void *dev = g_create(a, b, c, d);
    if (dev && !g_bind) hook_device(dev);
    return dev;
}

static int is_renderer(const struct mach_header *h) {
    if (h->magic != 0xfeedface) return 0;
    const uint32_t *c = (const uint32_t *)(h + 1);
    for (uint32_t i = 0; i < h->ncmds; i++, c = (const uint32_t *)((const char *)c + c[1]))
        if (c[0] == 0x1b /* LC_UUID */) return !memcmp(c + 2, RENDERER_UUID, 16);
    return 0;
}

static void image_added(const struct mach_header *h, intptr_t slide) {
    (void)slide;
    if (g_create || !is_renderer(h)) return;
    volatile uint32_t *slot = (volatile uint32_t *)((uintptr_t)h + CREATE_SLOT);
    g_base = (uintptr_t)h;
    g_create = (create_fn)(uintptr_t)*slot;   /* the function, or dyld's lazy binder for it: both can be called */
    *slot = (uint32_t)(uintptr_t)skeuse_align_create;
}

__attribute__((constructor)) static void init(void) {
    const char *p = getprogname();
    if (!p || strcmp(p, "backboardd") || access(OFF_PATH, F_OK) == 0) return;
    _dyld_register_func_for_add_image(image_added);
}
