"""Run the production iPhone lookup against fake Bonjour answers. With two
paired iPhones on the Wi-Fi only the picked one may be called."""
from pathlib import Path
import subprocess
import tempfile

source = (Path(__file__).resolve().parents[1] / 'source/carplay_services.m').read_text()
start = source.index('/* iPhones seen on the network')
code = source[start:source.index('/* ═', start)]

harness = r'''
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <arpa/inet.h>
#include <sys/select.h>
#include <unistd.h>

/* ── fake dns_sd: one resolve at a time ── */
typedef struct { int unused; } *DNSServiceRef;
typedef uint32_t DNSServiceFlags;
typedef int DNSServiceErrorType;
typedef void (*reply_t)(DNSServiceRef, DNSServiceFlags, uint32_t, DNSServiceErrorType, const char *,
                        const char *, uint16_t, uint16_t, const unsigned char *, void *);
enum { kDNSServiceErr_NoError = 0, kDNSServiceFlagsForceMulticast = 0x400 };

static struct { const char *name, *id; uint16_t port; } network[12];
static reply_t reply;
static void *reply_context;
static int asked = -1, answers[2];

static DNSServiceErrorType DNSServiceResolve(DNSServiceRef *ref, DNSServiceFlags f, uint32_t i, const char *name,
                                             const char *type, const char *domain, reply_t cb, void *ctx) {
    (void)f; (void)i; (void)type; (void)domain;
    *ref = NULL;
    reply = cb;
    reply_context = ctx;
    asked = -1;
    for (int n = 0; n < 12; n++)
        if (network[n].name && !strcmp(network[n].name, name)) asked = n;
    return 0;
}
static int DNSServiceRefSockFD(DNSServiceRef r) { (void)r; return answers[0]; }
static DNSServiceErrorType DNSServiceProcessResult(DNSServiceRef r) {
    if (asked < 0) return 0;
    const char *id = network[asked].id;
    unsigned char txt[64];
    uint16_t length = 0;
    if (id) {
        length = (uint16_t)snprintf((char *)txt + 1, sizeof(txt) - 1, "id=%s", id) + 1;
        txt[0] = (unsigned char)(length - 1);
    }
    reply(r, 0, 2, 0, network[asked].name, "host.local.", htons(network[asked].port), length, txt, reply_context);
    return 0;
}
static void DNSServiceRefDeallocate(DNSServiceRef r) { (void)r; }
static const void *TXTRecordGetValuePtr(uint16_t n, const void *txt, const char *key, uint8_t *length) {
    const char *t = txt;
    if (n < 4 || strcmp(key, "id")) return NULL;
    *length = (uint8_t)(t[0] - 3);
    return t + 4;
}
static void trim_dot(const char *s, char *d, size_t n) { snprintf(d, n, "%.*s", (int)strlen(s) - 1, s); }

#define LAST_IPHONE_PATH "last-iphone"
#define KNOWN_IPHONES_PATH "iphones"
''' + code + r'''
static void save(const char *path, const char *text) {
    FILE *f = fopen(path, "w");
    fputs(text, f);
    fclose(f);
}
static int port(void) {
    ResolveResult r;
    return resolve_ctrl_port(&r) ? r.port : 0;
}

int main(void) {
    assert(pipe(answers) == 0 && write(answers[1], "x", 1) == 1);
    const char *mine = "AA:AA:AA:AA:AA:AA", *other = "BB:BB:BB:BB:BB:BB";
    assert(port() == 0);                        /* nobody there yet */

    network[0].name = "Mine";  network[0].id = mine;  network[0].port = 1;
    network[1].name = "Other"; network[1].id = other; network[1].port = 2;
    remember_ctrl_advert("Mine", "t", "d", 2);
    remember_ctrl_advert("Other", "t", "d", 2);

    assert(port() == 2);                        /* nothing picked yet: the newest, like before */
    save("last-iphone", "AA:AA:AA:AA:AA:AA\n");
    save("iphones", "BB:BB:BB:BB:BB:BB\tOther\nAA:AA:AA:AA:AA:AA\tMine\n");
    assert(port() == 1);
    save("last-iphone", "bb:bb:bb:bb:bb:bb\n"); /* the user picks the other one */
    assert(port() == 2);

    /* Only the other paired iPhone is here: keep waiting for the picked one. */
    save("last-iphone", "AA:AA:AA:AA:AA:AA\n");
    network[0].name = "Away";
    assert(port() == 0);

    /* An advert that doesn't say who it is, or from an iPhone we never paired, still works. */
    network[1].id = NULL;
    assert(port() == 2);
    network[1].id = "CC:CC:CC:CC:CC:CC";
    assert(port() == 2);

    /* The list is full of old names: the newest still gets in, once. */
    char name[16];
    for (int i = 0; i < 20; i++) { snprintf(name, sizeof(name), "Old %d", i); remember_ctrl_advert(name, "t", "d", 2); }
    network[0].name = "Mine"; network[1].name = NULL;
    for (int i = 0; i < 20; i++) remember_ctrl_advert("Mine", "t", "d", 2);
    assert(port() == 1);
    int copies = 0;
    for (int i = 0; i < g_ctrl_advert_count; i++) copies += !strcmp(g_ctrl_adverts[i].name, "Mine");
    assert(copies == 1);
    return 0;
}
'''

with tempfile.TemporaryDirectory() as d:
    c = Path(d) / 'choice.c'
    exe = Path(d) / 'choice'
    c.write_text(harness)
    subprocess.run(['cc', '-std=gnu11', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                    '-Wall', '-Werror', '-Wno-format-truncation', str(c), '-o', str(exe), '-lpthread'], check=True)
    run = subprocess.run([str(exe)], cwd=d, capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
print('PASS: the picked iPhone is called when two are on the network')
