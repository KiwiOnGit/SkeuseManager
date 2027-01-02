/* Skeuse Manager - iOS 7.1.2 on the iPhone 6s (N71AP / N71mAP). GPL-2.0-or-later.
 *
 * iOS 7.1.2 has no 375x667pt screen. On the 6s, port_rootfs.py makes IOMobileFramebufferGetDisplaySize answer
 * 640x1136 (the iPhone 5 / SE size) to every process; this library, loaded only into backboardd, stretches what
 * QuartzCore puts on the screen to the real panel, so the display controller scales it in hardware.
 *
 * Idea and argument layout: skeuse_6s_zoom.c for iOS 6 by yourlifesick233 (KiwiOnGit/Skeuse pull request #21).
 * Different here: the 11D257 slot address, and the real panel size is read from the framebuffer object itself.
 *
 * Off switch (restart backboardd): /private/var/tmp/skeuse_no_zoom   Log: /private/var/tmp/skeuse_zoom7.log */
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <dlfcn.h>

struct mach_header;
extern uint32_t _dyld_image_count(void);
extern const struct mach_header *_dyld_get_image_header(uint32_t);
extern const char *_dyld_get_image_name(uint32_t);
extern const char *getprogname(void);
extern int vm_protect(unsigned task, uint32_t addr, uint32_t size, int set_max, int prot);
extern unsigned mach_task_self_;

#define QC_NAME "/System/Library/Frameworks/QuartzCore.framework/QuartzCore"
#define QC_TEXT 0x2f954000u          /* unslid QuartzCore header in the 11D257 armv7s cache (as skeuse_ca_flush7.c) */
#define SETLAYER_SLOT 0x3871df08u    /* QuartzCore __la_symbol_ptr -> IOMobileFramebufferSwapSetLayer */
#define SETLAYER_FN 0x3277917du
#define FB_GETSIZE 0x1bcu            /* the driver's own GetDisplaySize inside the framebuffer object */
#define ZOOM_W 640.0f
#define ZOOM_H 1136.0f
#define PANEL_W 750.0f
#define PANEL_H 1334.0f

typedef int (*setlayer_fn)(void *, int, void *, float, float, float, float, float, float, float, float, uint32_t);
typedef int (*getsize_fn)(void *, float *);
static setlayer_fn g_setlayer;
static int g_logged;

static void zlog(const char *s) {
    int fd = open("/private/var/tmp/skeuse_zoom7.log", O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd >= 0) { (void)write(fd, s, strlen(s)); close(fd); }
}

/* Only the 6s panel is scaled: an external display keeps its own rectangles. */
static int is_panel(void *fb) {
    float sz[2] = {0, 0};
    getsize_fn f = fb ? *(getsize_fn *)((char *)fb + FB_GETSIZE) : 0;
    return f && f(fb, sz) == 0 && sz[0] == PANEL_W && sz[1] == PANEL_H;
}

int skeuse_zoom_setlayer(void *fb, int layer, void *buf, float sx, float sy, float sw, float sh,
                         float dx, float dy, float dw, float dh, uint32_t flags) {
    if (buf && dw > 0 && dh > 0 && is_panel(fb)) {
        dx *= PANEL_W / ZOOM_W; dw *= PANEL_W / ZOOM_W;
        dy *= PANEL_H / ZOOM_H; dh *= PANEL_H / ZOOM_H;
    }
    int r = g_setlayer(fb, layer, buf, sx, sy, sw, sh, dx, dy, dw, dh, flags);
    if (buf && g_logged < 8) {
        char b[160];
        g_logged++;
        snprintf(b, sizeof b, "layer %d src %d,%d %dx%d -> dst %d,%d %dx%d flags %#x = %#x\n", layer, (int)sx, (int)sy,
                 (int)sw, (int)sh, (int)dx, (int)dy, (int)dw, (int)dh, flags, r);
        zlog(b);
    }
    return r;
}

__attribute__((constructor)) static void init(void) {
    const char *p = getprogname();
    if (!p || strcmp(p, "backboardd") || access("/private/var/tmp/skeuse_no_zoom", F_OK) == 0) return;
    for (uint32_t i = 0, n = _dyld_image_count(); i < n; i++) {
        const char *name = _dyld_get_image_name(i);
        if (!name || strcmp(name, QC_NAME)) continue;
        uint32_t slide = (uint32_t)(uintptr_t)_dyld_get_image_header(i) - QC_TEXT;
        volatile uint32_t *slot = (volatile uint32_t *)(uintptr_t)(SETLAYER_SLOT + slide);
        if (*slot != SETLAYER_FN + slide) { zlog("unexpected QuartzCore: not scaling\n"); return; }
        uint32_t page = (SETLAYER_SLOT + slide) & ~0x3fffu;
        if (vm_protect(mach_task_self_, page, 0x4000, 0, 3) && vm_protect(mach_task_self_, page, 0x4000, 0, 0x13)) {
            zlog("vm_protect failed: not scaling\n");
            return;
        }
        g_setlayer = (setlayer_fn)(uintptr_t)*slot;
        *slot = (uint32_t)(uintptr_t)skeuse_zoom_setlayer;
        zlog("scaling 640x1136 to 750x1334\n");
        return;
    }
    zlog("QuartzCore not loaded: not scaling\n");
}
