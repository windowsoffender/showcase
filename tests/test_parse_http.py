"""Compile the production parse_http and feed it requests cut at bad places.
Buffers from the network aren't zero-terminated, so the parser must stay
inside len (ASan catches any read past it)."""
from pathlib import Path
import subprocess
import tempfile

source = (Path(__file__).resolve().parents[1] / 'source/carplay_services.m').read_text()
start = source.index('typedef struct {\n    char method[32];')
end = source.index(' * HTTP Response Helper')
parser = source[start:source.rindex('/*', 0, end)]
harness = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
''' + parser + r'''
/* Exact-size heap copy so ASan flags any read past len. */
static bool parse(const char *data, size_t len, HTTPReq *r, uint8_t **copy) {
    *copy = malloc(len);
    memcpy(*copy, data, len);
    return parse_http(*copy, len, r);
}

int main(void) {
    HTTPReq r;
    uint8_t *b;

    /* A full request then half of the next one. */
    const char *two = "POST /pair-setup RTSP/1.0\r\nCSeq: 3\r\nContent-Length: 4\r\n\r\nabcdGET /info RTSP/1.0\r\nCSe";
    assert(parse(two, strlen(two), &r, &b));
    assert(!strcmp(r.method, "POST") && !strcmp(r.path, "/pair-setup") && !strcmp(r.protocol, "RTSP/1.0"));
    assert(r.cseq == 3 && r.contentLength == 4);
    assert(r.body && r.body + r.bodyLen == b + strlen(two) && !memcmp(r.body, "abcd", 4));
    free(b);

    /* Headers cut short, with an old request's \r\n\r\n sitting after len
     * in the same buffer: the parser must not find it. */
    const char *stale = "POST /pair-setup RTSP/1.0\r\nCSeq: 4\r\nContent-Len" "gth: 4\r\n\r\nabcd";
    size_t cut = strlen("POST /pair-setup RTSP/1.0\r\nCSeq: 4\r\nContent-Len");
    uint8_t big[128];
    memcpy(big, stale, strlen(stale));
    assert(parse_http(big, cut, &r));
    assert(r.body == NULL && r.headerLen <= cut && r.contentLength == 0);

    /* Same cut in an exact-size buffer. */
    assert(parse(stale, cut, &r, &b) && r.body == NULL);
    free(b);

    /* Request line not finished yet. */
    assert(!parse("GET /info RTSP/1.0", 18, &r, &b));
    free(b);

    /* Every prefix of a full request stays in bounds. */
    const char *one = "SETUP rtsp://x/1 RTSP/1.0\r\nCSeq: 7\r\nContent-Type: application/x-apple-binary-plist\r\nContent-Length: 2\r\n\r\nhi";
    for (size_t n = 0; n <= strlen(one); n++) {
        if (parse(one, n, &r, &b) && r.body) assert(r.body + r.bodyLen == b + n);
        free(b);
    }
    assert(parse(one, strlen(one), &r, &b) && r.cseq == 7 && r.bodyLen == 2 &&
           !strcmp(r.contentType, "application/x-apple-binary-plist"));
    free(b);

    puts("PASS: parse_http stays inside len for split and cut requests");
    return 0;
}
'''

with tempfile.TemporaryDirectory() as d:
    c = Path(d) / 'parse_http.c'
    exe = Path(d) / 'parse_http'
    c.write_text(harness)
    subprocess.run(['cc', '-std=c11', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                    '-Wall', '-Werror', str(c), '-o', str(exe)], check=True)
    print(subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout.strip())
