/* SPDX-License-Identifier: GPL-2.0-or-later
 * Test program: shows a full-screen picture and a progress bar from an iOS restore/SSH ramdisk.
 * Display setup follows n0ir's tools/ipod/installer/installer.c (GPL-2.0-or-later, Dani-error).
 *
 * Commands on stdin, one per line:  <percent> <file>   percent -1: no bar; file: w*h*4 bytes BGRA
 *                                   quit
 * Needs no iOS SDK: every framework call is looked up at run time.
 */
#include <dlfcn.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* each step is reported before it is taken, so a kill or hang shows which call did it */
#define STEP(t) write(2, "step " t "\n", sizeof("step " t "\n") - 1)
static int traced; /* set after the first picture is on screen */

typedef const void *ref;
typedef struct { double x, y, w, h; } rect;

static ref (*dict_new)(ref, long, const void *, const void *);
static void (*dict_set)(ref, ref, ref);
static ref (*num_new)(ref, long, const void *);
static const void *key_cb, *value_cb;

static void set_num(ref dict, void *lib, const char *key, int64_t v)
{
    ref *k = dlsym(lib, key);
    if (k)
        dict_set(dict, *k, num_new(NULL, 4 /* kCFNumberSInt64Type */, &v));
}

/* a bar with rounded ends */
static void bar(uint32_t *px, int stride, int x, int y, int w, int h, uint32_t col)
{
    int r = h / 2;
    for (int j = 0; j < h; j++)
        for (int i = 0; i < w; i++) {
            int cx = i < r ? r : (i >= w - r ? w - r - 1 : i);
            if ((i - cx) * (i - cx) + (j - r) * (j - r) <= r * r)
                px[(y + j) * stride + x + i] = col;
        }
}

int main(void)
{
    STEP("start");
    setvbuf(stdout, NULL, _IOLBF, 0);
    void *cf = dlopen("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation", RTLD_NOW);
    void *s = dlopen("/System/Library/Frameworks/IOSurface.framework/IOSurface", RTLD_NOW);
    if (!s)
        s = dlopen("/System/Library/PrivateFrameworks/IOSurface.framework/IOSurface", RTLD_NOW);
    void *f = dlopen("/System/Library/PrivateFrameworks/IOMobileFramebuffer.framework/IOMobileFramebuffer", RTLD_NOW);
    if (!cf || !s || !f) {
        printf("err library: %s\n", dlerror());
        return 1;
    }
    STEP("libraries loaded");
    dict_new = dlsym(cf, "CFDictionaryCreateMutable");
    dict_set = dlsym(cf, "CFDictionarySetValue");
    num_new = dlsym(cf, "CFNumberCreate");
    key_cb = dlsym(cf, "kCFTypeDictionaryKeyCallBacks");
    value_cb = dlsym(cf, "kCFTypeDictionaryValueCallBacks");

    int (*get_main)(void **) = dlsym(f, "IOMobileFramebufferGetMainDisplay");
    int (*get_size)(void *, double *) = dlsym(f, "IOMobileFramebufferGetDisplaySize");
    int (*power)(void *, int) = dlsym(f, "IOMobileFramebufferRequestPowerChange");
    int (*begin)(void *, int *) = dlsym(f, "IOMobileFramebufferSwapBegin");
    int (*layer)(void *, int, void *, rect, rect, int) = dlsym(f, "IOMobileFramebufferSwapSetLayer");
    int (*end)(void *) = dlsym(f, "IOMobileFramebufferSwapEnd");
    void *(*create)(ref) = dlsym(s, "IOSurfaceCreate");
    void *(*base)(void *) = dlsym(s, "IOSurfaceGetBaseAddress");
    size_t (*row)(void *) = dlsym(s, "IOSurfaceGetBytesPerRow");
    int (*lock)(void *, uint32_t, void *) = dlsym(s, "IOSurfaceLock");
    if (!dict_new || !dict_set || !num_new || !get_main || !get_size || !begin || !layer || !end ||
        !create || !base || !row || !lock) {
        printf("err a function is missing\n");
        return 1;
    }

    void *fb = NULL;
    double size[2] = {0, 0};
    STEP("get main display");
    int e = get_main(&fb);
    if (e || !fb) {
        printf("err open display %x\n", e);
        return 1;
    }
    STEP("get display size");
    e = get_size(fb, size);
    int w = (int)size[0], h = (int)size[1];
    if (e || w < 320 || h < 480) {
        printf("err display size %x %dx%d\n", e, w, h);
        return 1;
    }
    void *surface[2];
    uint32_t *px[2];
    int stride = 0;
    STEP("make surfaces");
    for (int i = 0; i < 2; i++) {
        ref d = dict_new(NULL, 0, key_cb, value_cb);
        set_num(d, s, "kIOSurfaceBytesPerRow", (w * 4 + 63) & ~63);
        set_num(d, s, "kIOSurfaceWidth", w);
        set_num(d, s, "kIOSurfaceHeight", h);
        set_num(d, s, "kIOSurfacePixelFormat", 0x42475241); /* 'BGRA' */
        set_num(d, s, "kIOSurfaceBytesPerElement", 4);
        set_num(d, s, "kIOSurfaceCacheMode", 0x400);
        surface[i] = create(d);
        if (!surface[i] || lock(surface[i], 0, NULL)) {
            printf("err no surface\n");
            return 1;
        }
        px[i] = base(surface[i]);
        stride = (int)(row(surface[i]) / 4);
    }
    STEP("power on");
    if (power)
        power(fb, 1);
    printf("ok size %d %d\n", w, h);

    size_t bytes = (size_t)w * h * 4;
    uint32_t *picture = malloc(bytes), *back = malloc(bytes);
    char line[512], file[400], loaded[400] = "";
    int percent, n = 0;
    while (picture && back && fgets(line, sizeof line, stdin)) {
        if (!strncmp(line, "quit", 4))
            break;
        if (sscanf(line, "%d %399s", &percent, file) != 2) {
            printf("err bad command\n");
            continue;
        }
        if (strcmp(file, loaded)) {
            int fd = open(file, O_RDONLY);
            size_t got = 0;
            long r = 0;
            while (fd >= 0 && got < bytes && (r = read(fd, (char *)picture + got, bytes - got)) > 0)
                got += (size_t)r;
            if (fd >= 0)
                close(fd);
            if (got != bytes) {
                printf("err picture %s\n", file);
                continue;
            }
            strcpy(loaded, file);
        }
        memcpy(back, picture, bytes);
        if (percent >= 0) {
            /* same place as the mock-up, which is 270x480 */
            int x = w * 45 / 270, y = h * 315 / 480, bw = w * 180 / 270, bh = h * 6 / 480;
            int fill = bw * (percent > 100 ? 100 : percent) / 100;
            bar(back, w, x, y, bw, bh, 0xff2c2c2e);
            if (fill >= bh)
                bar(back, w, x, y, fill, bh, 0xffffffff);
        }
        for (int y = 0; y < h; y++)
            memcpy(px[n] + y * stride, back + (size_t)y * w, (size_t)w * 4);
        int token = 0;
        rect r = {0, 0, w, h};
        if (!traced) STEP("swap begin");
        e = begin(fb, &token);
        if (!e) {
            if (!traced) STEP("set layer");
            layer(fb, 1, surface[n], r, r, 0);
            if (!traced) STEP("swap end");
            e = end(fb);
        }
        printf(e ? "err swap %x\n" : "ok drawn\n", e);
        n ^= 1;
        traced = 1;
    }
    return 0;
}
