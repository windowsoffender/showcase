/* showcase_klog: keep the kernel log on iOS 8 receivers.
 *
 * The iPad mini's kernel message buffer holds a few dozen lines, so the Wi-Fi
 * driver events around a dropped session are gone before anyone looks. This
 * polls dmesg every second and appends new lines, prefixed with wall-clock
 * time, to /var/mobile/Library/Showcase/logs/kernel.log (rotated at 2 MB).
 * Runs from /Library/LaunchDaemons/com.rostane.showcase.klog.plist. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/stat.h>

#define LOG_PATH  "/var/mobile/Library/Showcase/logs/kernel.log"
#define PREV_PATH "/var/mobile/Library/Showcase/logs/kernel.log.prev"
#define MAX_LINES 4096
#define MAX_BYTES (2 * 1024 * 1024)

static char *lines[MAX_LINES];
static int count;
static char last[512];

static void read_dmesg(void) {
    for (int i = 0; i < count; i++) free(lines[i]);
    count = 0;
    FILE *p = popen("/sbin/dmesg", "r");
    if (!p) return;
    char buf[512];
    while (count < MAX_LINES && fgets(buf, sizeof buf, p)) lines[count++] = strdup(buf);
    pclose(p);
}

int main(void) {
    for (;;) {
        read_dmesg();
        /* Print what follows the last line written. If it scrolled out,
         * everything in the buffer is new. */
        int start = 0;
        if (last[0]) {
            for (int i = count - 1; i >= 0; i--)
                if (strcmp(lines[i], last) == 0) { start = i + 1; break; }
        }
        if (start < count) {
            struct stat st;
            if (stat(LOG_PATH, &st) == 0 && st.st_size > MAX_BYTES) rename(LOG_PATH, PREV_PATH);
            FILE *out = fopen(LOG_PATH, "a");
            if (out) {
                char stamp[32];
                time_t now = time(NULL);
                strftime(stamp, sizeof stamp, "%H:%M:%S", localtime(&now));
                for (int i = start; i < count; i++) fprintf(out, "[%s] %s", stamp, lines[i]);
                fclose(out);
            }
            snprintf(last, sizeof last, "%s", lines[count - 1]);
        }
        sleep(1);
    }
}
