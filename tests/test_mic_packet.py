"""Compile the production audio_send_mic_packet, send two mic packets over
localhost and open them with an independent ChaCha20-Poly1305. Checks the
layout the phone expects (same vector as altima-headunit's
MicrophonePacketizerTest): RTP header in clear with payload type 100 and
SSRC 0, timestamp+SSRC as AAD, tag, then the 8-byte little-endian nonce."""
from pathlib import Path
import struct
import subprocess
import tempfile

from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

root = Path(__file__).resolve().parents[1]
source = (root / 'source/carplay_services.m').read_text()
start = source.index('typedef struct {\n    uint32_t type;\n    int dataFd;')
end = source.index('} carplay_audio_stream_t;') + len('} carplay_audio_stream_t;')
struct_src = source[start:end]
fn_start = source.index('#define MIC_MAX_PAYLOAD')
fn_end = source.index('static void audio_receiver_func(void *arg) {')
sender = source[fn_start:fn_end]

harness = r'''
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <assert.h>
#include <errno.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>
#include "monocypher.h"
static pthread_mutex_t g_audio_control_lock = PTHREAD_MUTEX_INITIALIZER;
''' + struct_src + '\n' + sender + r'''
int main(void) {
    int rx = socket(AF_INET, SOCK_DGRAM, 0);
    struct sockaddr_in at = { .sin_family = AF_INET,
                              .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
    socklen_t atLen = sizeof(at);
    assert(bind(rx, (struct sockaddr *)&at, sizeof(at)) == 0);
    assert(getsockname(rx, (struct sockaddr *)&at, &atLen) == 0);
    struct timeval wait = { .tv_sec = 1 };
    setsockopt(rx, SOL_SOCKET, SO_RCVTIMEO, &wait, sizeof(wait));

    static carplay_audio_stream_t s;
    s.type = 100;
    s.dataFd = socket(AF_INET, SOCK_DGRAM, 0);
    memcpy(&s.micPeer, &at, sizeof(at));
    s.micPeerLength = sizeof(at);
    for (int i = 0; i < 32; i++) s.micKey[i] = (uint8_t)(i + 1);
    s.micEnabled = true;

    const uint8_t body[4] = { 0x28, 0x01, 0x02, 0x03 };
    uint8_t packet[256];
    for (int n = 0; n < 2; n++) {
        audio_send_mic_packet(&s, 480, body, sizeof(body));
        ssize_t got = recv(rx, packet, sizeof(packet), 0);
        assert(got == 12 + 4 + 16 + 8);
        for (ssize_t i = 0; i < got; i++) printf("%02x", packet[i]);
        printf("\n");
    }
    /* Torn down: nothing goes out. */
    s.micEnabled = false;
    audio_send_mic_packet(&s, 480, body, sizeof(body));
    struct timeval brief = { .tv_usec = 100000 };
    setsockopt(rx, SOL_SOCKET, SO_RCVTIMEO, &brief, sizeof(brief));
    assert(recv(rx, packet, sizeof(packet), 0) < 0);
    return 0;
}
'''

mono = root / 'source/vendor/monocypher'
with tempfile.TemporaryDirectory() as d:
    c = Path(d) / 'mic.c'
    exe = Path(d) / 'mic'
    c.write_text(harness)
    subprocess.run(['cc', '-std=c11', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                    '-Wall', '-Werror', '-I', str(mono), str(c), str(mono / 'monocypher.c'),
                    '-o', str(exe)], check=True)
    out = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout
    packets = [bytes.fromhex(line) for line in out.split() if len(line) == 2 * 40]

key = bytes(range(1, 33))
assert len(packets) == 2
for n, p in enumerate(packets):
    header, sealed, tail = p[:12], p[12:-8], p[-8:]
    assert header[0] == 0x80 and header[1] == 100
    seq, ts, ssrc = struct.unpack('>HII', header[2:12])
    assert (seq, ts, ssrc) == (n, 480 * n, 0)
    assert struct.unpack('<Q', tail)[0] == n
    opened = ChaCha20Poly1305(key).decrypt(b'\0' * 4 + tail, sealed, header[4:12])
    assert opened == bytes([0x28, 0x01, 0x02, 0x03])

print('PASS: mic packets match the phone layout and open with the input key')
