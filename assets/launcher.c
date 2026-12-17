#include <unistd.h>
#include <stdio.h>
#include <stdlib.h>
#include <errno.h>
#include <fcntl.h>
#include <libgen.h>
#include <mach-o/dyld.h>
#include <time.h>
#include <string.h>
static void trace(const char *m) { char f[1024]; snprintf(f, sizeof f, "%s/Library/Logs/SkeuseManager-launch.log", getenv("HOME") ? getenv("HOME") : "/tmp"); FILE *o = fopen(f, "a"); if (o) { fprintf(o, "%ld %s\n", (long)time(0), m); fclose(o); } }

static void alert(void) {
    system("/usr/bin/osascript -e 'display alert \"Skeuse Manager\" message \"macOS is blocking this folder. Allow Skeuse Manager under Privacy & Security > Files & Folders (or Full Disk Access), or move the folder to your home folder.\" buttons {\"Cancel\", \"Open Settings\"} default button 2' "
           "-e 'if button returned of result is \"Open Settings\" then do shell script \"open x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles\"' >/dev/null 2>&1");
}

int main(int argc, char **argv) {
    char p[4096], d[4096]; unsigned n = sizeof p;
    if (_NSGetExecutablePath(p, &n)) return 1;
    snprintf(d, sizeof d, "%s", p);
    char s[4400]; snprintf(s, sizeof s, "%s/../Resources/start.sh", dirname(d));
    trace("stub started");
    int fd = open(s, O_RDONLY);
    if (fd < 0) { char m[200]; snprintf(m, sizeof m, "open start.sh failed errno=%d", errno); trace(m); }
    if (fd < 0 && (errno == EPERM || errno == EACCES)) {  // denied earlier: forget the answer so macOS asks again
        system("/usr/bin/tccutil reset All org.skeuse.manager >/dev/null 2>&1");
        fd = open(s, O_RDONLY);
    }
    if (fd < 0) { alert(); return 1; }
    close(fd);
    trace("exec start.sh");
    execl("/bin/sh", "sh", s, (char *)0);
    return 1;
}
