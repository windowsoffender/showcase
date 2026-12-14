"""Compile Showcase's own log code: the Wi-Fi password stays out of app.log,
and a big app.log is moved aside at launch instead of growing for ever."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / 'source/Showcase.m').read_text()


def part(start, end):
    at = source.index(start)
    return source[at:source.index(end, at)]


harness = r'''
#include <assert.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#define LOG_DIR "."
#define APP_LOG "app.log"
#define mkdir(path, mode) (void)(path)
static FILE *g_logfile;
static char logged[4096];
static void ip_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(logged, sizeof(logged), fmt, ap);
    va_end(ap);
}
''' + part('static void ip_log_open(void) {', '/* openURL:options') \
    + part('/* The Wi-Fi password is on', 'static int run_blocking(') + r'''
static long size_of(const char *path) {
    struct stat st;
    return stat(path, &st) == 0 ? (long)st.st_size : -1;
}

int main(void) {
    char *argv[] = {"carplay_bt", "--ssid", "Car", "--pass", "hunter2 secret", "--name", "iPad", NULL};
    log_command("spawn_daemon", "/a/carplay_bt", argv);
    assert(!strcmp(logged, "spawn_daemon: /a/carplay_bt --ssid Car --pass ****** --name iPad"));
    char big[6000];
    memset(big, 'x', sizeof(big) - 1);
    big[sizeof(big) - 1] = 0;
    char *longArgv[] = {"sh", "-c", big, "more", "--pass", "hunter2", NULL};
    log_command("run_blocking", "/bin/sh", longArgv);
    assert(!strstr(logged, "hunter2"));

    ip_log_open();
    fclose(g_logfile);
    long small = size_of("app.log");
    ip_log_open();
    fclose(g_logfile);
    assert(size_of("app.log") > small && size_of("app.log.prev") == -1);

    assert(truncate("app.log", 6 * 1024 * 1024) == 0);
    ip_log_open();
    fclose(g_logfile);
    assert(size_of("app.log.prev") == 6 * 1024 * 1024 && size_of("app.log") == small);
    return 0;
}
'''
with tempfile.TemporaryDirectory() as d:
    c = Path(d) / 'logs.c'
    c.write_text(harness)
    subprocess.run(['cc', '-std=gnu11', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                    '-Wall', '-Werror', str(c), '-o', str(Path(d) / 'logs')], check=True)
    subprocess.run([str(Path(d) / 'logs')], cwd=d, check=True)

# The exported process list must not show command lines: carplay_bt has the password on its own.
assert '(char*)"ps", (char*)"auxc"' in source
print('PASS: no Wi-Fi password in app.log or the exported process list; a big app.log is moved aside')
