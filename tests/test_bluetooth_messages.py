"""Run the production carplay_bt packet handler against a fake BTstack.
Checks iAP2 parameter lengths that lie (ASan catches any read past the
message), and that a second iPhone can't disturb the connected one."""
from pathlib import Path
import subprocess
import tempfile

source = (Path(__file__).resolve().parents[1] / 'source/carplay_bt.m').read_text()
start = source.index('/* Connection progress for the Showcase setup screen.')
code = source[start:source.index('int main(int argc')].replace('@autoreleasepool', '')

harness = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "mfi_local.h"

#define usleep(us) ((void)(us))
/* Nothing here may touch the real Showcase files. */
#define fopen(path, mode) NULL
#define mkdir(path, mode) 0

#define NOTIFY_STATUS_OK 0
static int notify_register_check(const char *n, int *t) { (void)n; *t = 1; return 0; }
static void notify_set_state(int t, uint64_t s) { (void)t; (void)s; }
static void notify_post(const char *n) { (void)n; }

/* The 15 s watchdog only logs. */
void *_NSConcreteStackBlock[32], *_NSConcreteGlobalBlock[32];
#define NSEC_PER_SEC 1000000000ull
#define DISPATCH_TIME_NOW 0
#define DISPATCH_QUEUE_PRIORITY_DEFAULT 0
#define dispatch_time(when, delta) 0
#define dispatch_get_global_queue(priority, flags) 0
static void dispatch_after(int when, int queue, void (^block)(void)) { (void)when; (void)queue; (void)block; }

mfi_local_t *mfi_local_load_installed(char *err, size_t cap) { (void)err; (void)cap; return NULL; }
const uint8_t *mfi_local_certificate(const mfi_local_t *m, size_t *len) { (void)m; *len = 0; return NULL; }
int mfi_local_sign(void *s, const uint8_t *c, size_t n, uint8_t *sig, size_t cap) {
    (void)s; (void)c; (void)n; (void)sig; (void)cap; return -1;
}
''' + code + r'''
/* ── fake BTstack ── */
#define COMMAND(name) const void *name = #name;
COMMAND(btstack_set_power_mode) COMMAND(btstack_set_discoverable)
COMMAND(btstack_set_system_bluetooth_enabled) COMMAND(hci_write_local_name)
COMMAND(hci_write_class_of_device) COMMAND(hci_write_extended_inquiry_response)
COMMAND(hci_write_simple_pairing_mode) COMMAND(hci_accept_connection_request)
COMMAND(hci_disconnect) COMMAND(hci_io_capability_request_reply)
COMMAND(hci_user_confirmation_request_reply) COMMAND(rfcomm_register_service)
COMMAND(rfcomm_accept_connection) COMMAND(rfcomm_decline_connection)
COMMAND(rfcomm_create_channel) COMMAND(sdp_client_query_rfcomm_services)
COMMAND(sdp_register_service_record) COMMAND(hci_read_bd_addr) COMMAND(hci_remote_name_request)

static const void *last_command;
static uint8_t sent[4096];
static int sent_count;
static void (*timer_handler[2])(void *);
static void *timers[2];

int bt_send_cmd(const void *cmd, ...) { last_command = *(const void **)cmd; return 0; }
int bt_send_rfcomm(uint16_t cid, uint8_t *data, uint16_t len) {
    (void)cid;
    memcpy(sent, data, len);
    sent_count++;
    return len;
}
void run_loop_set_timer(void *t, uint32_t ms) { (void)t; (void)ms; }
void run_loop_set_timer_handler(void *t, void (*h)(void *)) {
    timer_handler[t == (void *)page_timer] = h;
}
void run_loop_add_timer(void *t) { timers[t == (void *)page_timer] = t; }
int run_loop_remove_timer(void *t) { timers[t == (void *)page_timer] = NULL; return 0; }
/* Fires the detect timer the way the run loop does: once, if it is armed. */
static bool fire_detect_timer(void) {
    void *t = timers[0];
    if (!t) return false;
    timers[0] = NULL;
    timer_handler[0](t);
    return true;
}

/* Exact-size heap copy so ASan flags any read past the message. */
static void message(uint16_t id, const char *params, int length) {
    uint8_t *copy = malloc(length ? length : 1);
    memcpy(copy, params, length);
    handle_ctrl_msg(id, copy, length);
    free(copy);
}

static void event(const uint8_t *bytes, int length) {
    uint8_t copy[64] = {0};
    memcpy(copy, bytes, length);
    handler(4, 0, copy, (uint16_t)length);
}

/* Addresses travel lowest byte first. */
static void open_channel(uint8_t phone, uint16_t handle, uint16_t cid) {
    const uint8_t e[] = { 0x80, 14, 0, phone, 0, 0, 0, 0, 0, (uint8_t)handle, (uint8_t)(handle >> 8),
                          3, (uint8_t)cid, (uint8_t)(cid >> 8), 0xEF, 0x03 };
    event(e, sizeof(e));
}
static void incoming_channel(uint8_t phone, uint16_t cid) {
    const uint8_t e[] = { 0x82, 9, phone, 0, 0, 0, 0, 0, 3, (uint8_t)cid, (uint8_t)(cid >> 8) };
    event(e, sizeof(e));
}
static void close_channel(uint16_t cid) {
    const uint8_t e[] = { 0x81, 2, (uint8_t)cid, (uint8_t)(cid >> 8) };
    event(e, sizeof(e));
}
static void disconnect(uint16_t handle) {
    const uint8_t e[] = { 0x05, 4, 0, (uint8_t)handle, (uint8_t)(handle >> 8), 0x13 };
    event(e, sizeof(e));
}

int main(void) {
    /* ── Lengths that lie: longer than the message, or too short to be one ── */
    const uint16_t ids[] = { 0x1D03, 0x4300, 0x4E0B, 0x4E0D, 0x4E0E, 0xAA02, 0xEA00, 0x1234 };
    for (size_t i = 0; i < sizeof(ids) / sizeof(ids[0]); i++) {
        for (int id = 0; id < 2; id++) {
            char lies[] = { '\xFF', '\xFF', 0, (char)id, 1, 2 };
            for (int n = 0; n <= (int)sizeof(lies); n++) message(ids[i], lies, n);
            char over_by_one[] = { 0, 11, 0, (char)id, 1, 2, 3, 4, 5, 6 };
            message(ids[i], over_by_one, sizeof(over_by_one));
            for (char small = 0; small < 4; small++) {
                char tiny[] = { 0, small, 0, (char)id, 0, small, 0, (char)id };
                message(ids[i], tiny, sizeof(tiny));
            }
        }
    }

    /* ── Honest messages still work ── */
    reset_wireless_handoff_state();
    message(0x4E0D, "\x00\x06\x00\x01\x00\x01" "\x00\x05\x00\x00\x01", 11);
    assert(wireless_carplay_connecting_seen);
    active_cid = 1;
    message(0xEA00, "\x00\x05\x00\x00\x01" "\x00\x06\x00\x01\x12\x34", 11);
    assert(sent[13] == 0xEA && sent[14] == 0x03);      /* reply names the session */
    assert(sent[19] == 0x12 && sent[20] == 0x34);
    active_cid = 0;

    /* ── Hello is repeated until the iPhone answers ── */
    sent_count = 0;
    open_channel('A', 11, 1);
    assert(active_cid == 1 && sent_count == 1);
    assert(fire_detect_timer() && sent_count == 2);
    assert(fire_detect_timer() && sent_count == 3);
    uint8_t echo[6];
    memcpy(echo, iap2_detect, 6);
    handler(7, 1, echo, 6);
    assert(iap2_detected);
    sent_count = 0;
    fire_detect_timer();
    assert(sent_count == 0);

    /* ── A second iPhone comes and goes while the first is connected ── */
    link_established = 1;
    incoming_channel('B', 2);
    assert(last_command == rfcomm_decline_connection);
    close_channel(2);
    assert(active_cid == 1 && iap2_detected && link_established);
    disconnect(12);
    assert(active_cid == 1 && iap2_detected && link_established);
    /* The connected one may open its channel again. */
    incoming_channel('A', 3);
    assert(last_command == rfcomm_accept_connection);

    /* ── The connected iPhone leaves ── */
    disconnect(11);
    assert(active_cid == 0 && !iap2_detected && !link_established);
    open_channel('A', 13, 4);
    close_channel(4);
    assert(active_cid == 0);
    incoming_channel('B', 5);
    assert(last_command == rfcomm_accept_connection);

    fputs("PASS\n", stderr);
    return 0;
}
'''

include = Path(__file__).resolve().parents[1] / 'source'
with tempfile.TemporaryDirectory() as d:
    c = Path(d) / 'bt.c'
    exe = Path(d) / 'bt'
    c.write_text(harness)
    subprocess.run(['clang', '-std=gnu11', '-g', '-fblocks', '-fsanitize=address,undefined',
                    '-fno-sanitize-recover=all', '-Wall', '-Werror', '-Wno-unused-function',
                    '-Wno-unused-variable', '-I', str(include), str(c), '-o', str(exe)], check=True)
    run = subprocess.run([str(exe)], capture_output=True, text=True, errors='replace')
    assert run.returncode == 0 and run.stderr.strip() == 'PASS', run.stderr[-3000:]
print('PASS: iAP2 lengths stay inside the message; a second iPhone leaves the connected one alone')
