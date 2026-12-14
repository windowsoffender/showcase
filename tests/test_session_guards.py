"""Run the production connection handler and request router over local sockets.
Only the connection that logged in may use or end the session, nothing that
changes a session works before login, a screen port nobody connects to doesn't
block the next one, and the other ports answer over IPv4 and IPv6."""
from pathlib import Path
import subprocess
import tempfile

source = (Path(__file__).resolve().parents[1] / 'source/carplay_services.m').read_text()


def between(start, end):
    at = source.index(start)
    return source[at:source.index(end, at)]


structs = between('typedef struct {\n    uint8_t readKey[32];', 'static dispatch_semaphore_t g_event_send_lock')
parser = between('typedef struct {\n    char method[32];', '/* ═')
sender = between('static void send_message(', 'static void send_response(')
router = between('/* What a connection may do before', '/* ═')
client = between('static void handle_client(int c) {', '/* iOS 8 receivers only')
ports = between('/* Binds fd to any free port', '/*\n * AirPlayReceiverSession opens')
screen = between('/* Waits for the iPhone to open the screen stream', 'static void *screen_thread_func')

harness = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
#define TCP_KEEPALIVE TCP_KEEPIDLE

static int exits;
#define exit(code) ((void)(code), exits++)
#define printf(...) ((void)0)

''' + structs + parser + r'''
static int encrypted_sends;
static int enc_send_stream(int sock, encrypted_ctx_t *enc, const uint8_t *d, size_t n) {
    (void)sock; (void)enc; (void)d; (void)n; encrypted_sends++; return 0;
}
static int enc_recv_frame(int sock, encrypted_ctx_t *enc, uint8_t *out, size_t n) {
    (void)enc;
    ssize_t got = recv(sock, out, n, 0);
    return got > 0 ? (int)got : -1;
}
''' + sender + r'''
static char called[32];
static int status;
static void send_response(int s, const char *proto, int code, const char *text, const char *type,
                          const uint8_t *body, size_t n, int cseq) {
    (void)s; (void)proto; (void)text; (void)type; (void)body; (void)n; (void)cseq;
    status = code;
}
#define HANDLER(name) static void name(int s, const HTTPReq *r) { \
    (void)s; (void)r; snprintf(called, sizeof(called), "%s", #name); }
HANDLER(send_ok) HANDLER(handle_info) HANDLER(handle_pair_setup) HANDLER(handle_fp_setup)
HANDLER(handle_auth_setup) HANDLER(handle_feedback) HANDLER(handle_post_generic)
HANDLER(handle_options) HANDLER(handle_rtsp_setup) HANDLER(handle_record) HANDLER(handle_setrate)
HANDLER(handle_setrate_anchor_time) HANDLER(handle_flush_buffered) HANDLER(handle_teardown)
HANDLER(handle_rtsp_generic)
static int pinged;
static void start_peer_keepalive(const struct sockaddr *p) { (void)p; pinged++; }
static void handle_pair_verify(int sock, const HTTPReq *r) {
    (void)r;
    snprintf(called, sizeof(called), "handle_pair_verify");
    g_enc_sock = sock;
    g_enc.active = true;
}
''' + router + client + r'''
static volatile int g_screen_listen_fd = -1;
static const char *addr_family_name(int family) { (void)family; return ""; }
''' + screen + ports + r'''
static void request(const char *method, const char *path) {
    HTTPReq r;
    memset(&r, 0, sizeof(r));
    snprintf(r.method, sizeof(r.method), "%s", method);
    snprintf(r.path, sizeof(r.path), "%s", path);
    snprintf(r.protocol, sizeof(r.protocol), "RTSP/1.0");
    called[0] = 0;
    status = 0;
    route_request(1, &r);
}

static void *run_client(void *fd) { handle_client((int)(intptr_t)fd); return NULL; }
static void *drop_screen(void *fd) { (void)fd; usleep(50000); g_screen_listen_fd = -1; return NULL; }

static int listener(struct sockaddr_in *at) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    socklen_t n = sizeof(*at);
    memset(at, 0, sizeof(*at));
    at->sin_family = AF_INET;
    at->sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    assert(bind(fd, (struct sockaddr *)at, sizeof(*at)) == 0 && listen(fd, 1) == 0);
    assert(getsockname(fd, (struct sockaddr *)at, &n) == 0);
    return fd;
}

static void reach(int type, int family) {
    uint16_t port = 0;
    int fd = open_port(type, &port);
    assert(fd >= 0 && port);
    struct sockaddr_in v4 = { .sin_family = AF_INET, .sin_port = htons(port),
                              .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
    struct sockaddr_in6 v6 = { .sin6_family = AF_INET6, .sin6_port = htons(port),
                               .sin6_addr = IN6ADDR_LOOPBACK_INIT };
    int from = socket(family, type, 0);
    assert(family == AF_INET ? connect(from, (struct sockaddr *)&v4, sizeof(v4)) == 0
                             : connect(from, (struct sockaddr *)&v6, sizeof(v6)) == 0);
    assert(write(from, "hi", 2) == 2);
    int at = type == SOCK_STREAM ? accept(fd, NULL, NULL) : fd;
    char got[4];
    assert(read(at, got, sizeof(got)) == 2);
    if (at != fd) close(at);
    close(from);
    close(fd);
}

int main(void) {
    alarm(30);
    for (int type = SOCK_STREAM; ; type = SOCK_DGRAM) {
        reach(type, AF_INET);
        reach(type, AF_INET6);
        if (type == SOCK_DGRAM) break;
    }

    /* ── Before login ── */
    const char *blocked[][2] = {
        { "SETUP", "rtsp://x/1" }, { "RECORD", "rtsp://x/1" }, { "TEARDOWN", "rtsp://x/1" },
        { "SETRATE", "rtsp://x/1" }, { "SETRATEANCHORTIME", "rtsp://x/1" },
        { "FLUSHBUFFERED", "rtsp://x/1" }, { "POST", "/command" }, { "POST", "/feedback" },
        { "FLUSH", "rtsp://x/1" } };
    for (size_t i = 0; i < sizeof(blocked) / sizeof(blocked[0]); i++) {
        request(blocked[i][0], blocked[i][1]);
        assert(status == 403 && !called[0]);
    }
    const char *allowed[][3] = {
        { "GET", "/info", "handle_info" }, { "POST", "/pair-setup", "handle_pair_setup" },
        { "POST", "/auth-setup", "handle_auth_setup" }, { "POST", "/fp-setup", "handle_fp_setup" },
        { "OPTIONS", "*", "handle_options" }, { "POST", "/pair-verify", "handle_pair_verify" } };
    for (size_t i = 0; i < sizeof(allowed) / sizeof(allowed[0]); i++) {
        request(allowed[i][0], allowed[i][1]);
        assert(!status && !strcmp(called, allowed[i][2]));
    }
    request("SETUP", "rtsp://x/1");          /* pair-verify logged it in */
    assert(!status && !strcmp(called, "handle_rtsp_setup"));

    /* ── Replies are encrypted for the logged in connection only ── */
    int pair[2], other[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, other) == 0);
    char got[16];
    g_enc_sock = pair[0];
    send_message(pair[0], "head", 4, (const uint8_t *)"body", 4);
    assert(encrypted_sends == 1);
    send_message(other[0], "head", 4, (const uint8_t *)"body", 4);
    assert(encrypted_sends == 1 && recv(other[1], got, sizeof(got), MSG_PEEK) > 0);
    close(pair[0]); close(pair[1]); close(other[0]); close(other[1]);
    g_enc.active = false;

    /* ── A connection that was open before the iPhone logged in ── */
    for (int sends = 0; sends < 2; sends++) {
        pthread_t thread;
        assert(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
        g_enc.active = false;
        pthread_create(&thread, NULL, run_client, (void *)(intptr_t)pair[0]);
        usleep(50000);
        g_enc_sock = 9999;
        g_enc.active = true;
        called[0] = 0;
        if (sends) assert(write(pair[1], "GET /info RTSP/1.0\r\n\r\n", 22) == 22);
        close(pair[1]);
        pthread_join(thread, NULL);
        assert(exits == 0 && !called[0]);
    }

    /* ── The iPhone logs in, gets the pings, and leaves ── */
    assert(pinged == 0);
    pthread_t thread;
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    g_enc.active = false;
    pthread_create(&thread, NULL, run_client, (void *)(intptr_t)pair[0]);
    const char *verify = "POST /pair-verify RTSP/1.0\r\nContent-Length: 0\r\n\r\n";
    assert(write(pair[1], verify, strlen(verify)) == (ssize_t)strlen(verify));
    usleep(50000);
    assert(g_enc.active && exits == 0 && pinged == 1);
    close(pair[1]);
    pthread_join(thread, NULL);
    assert(exits == 1);

    /* ── Screen port: a connection gets through, an abandoned port ends the wait ── */
    struct sockaddr_in at;
    struct sockaddr_storage peer;
    socklen_t peerLen = sizeof(peer);
    int port = listener(&at);
    int phone = socket(AF_INET, SOCK_STREAM, 0);
    assert(connect(phone, (struct sockaddr *)&at, sizeof(at)) == 0);
    g_screen_listen_fd = port;
    int stream = accept_screen_connection(port, &peer, &peerLen);
    assert(stream >= 0);
    close(stream); close(phone);
    pthread_create(&thread, NULL, drop_screen, NULL);
    alarm(5);
    assert(accept_screen_connection(port, &peer, &peerLen) == -1);
    pthread_join(thread, NULL);
    close(port);
    puts("PASS");
    return 0;
}
'''

with tempfile.TemporaryDirectory() as d:
    c = Path(d) / 'guards.c'
    exe = Path(d) / 'guards'
    c.write_text(harness)
    subprocess.run(['cc', '-std=gnu11', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                    '-Wall', '-Werror', '-Wno-unused-function', '-Wno-unused-but-set-variable',
                    '-Wno-unused-variable', str(c), '-o', str(exe), '-lpthread'], check=True)
    subprocess.run([str(exe)], check=True, stdout=subprocess.DEVNULL)
print('PASS: only the logged in connection uses, ends or keeps the session alive; ports answer')
