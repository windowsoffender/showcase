"""Run the production pairing key loader in an empty folder. A new iPad makes
its own key once, and one that paired before keeps the key its iPhones know."""
from pathlib import Path
import subprocess
import tempfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

root = Path(__file__).resolve().parents[1]
source = (root / 'source/carplay_services.m').read_text()
start = source.index('/* The Ed25519 key that proves')
code = source[start:source.index('static bool ensure_pair_context(void) {', start)]
SHARED = '1b15f0ad62c894721c4097651801e62845451a183c8df8af7d6b20430823586f'

harness = r'''
#include <assert.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <unistd.h>
#include "monocypher.h"
#include "monocypher-ed25519.h"
#define PAIRING_STORE_DIR  "store"
#define PAIRING_STORE_PATH PAIRING_STORE_DIR "/paired-controllers.plist"
#define PAIRING_KEY_PATH   PAIRING_STORE_DIR "/pairing-key"
#define kSecRandomDefault 0
#define errSecSuccess 0
#define SecRandomCopyBytes(which, n, out) (getrandom(out, n, 0) == (n) ? 0 : -1)
''' + code + r'''
int main(void) {
    load_pairing_key();
    fprintf(stderr, "%s", g_pairing_pk_hex);
    return 0;
}
'''

with tempfile.TemporaryDirectory() as d:
    c = Path(d) / 'key.c'
    exe = Path(d) / 'key'
    c.write_text(harness)
    mono = root / 'source/vendor/monocypher'
    subprocess.run(['cc', '-std=gnu11', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                    '-Wall', '-Werror', '-I', str(mono), str(c), str(mono / 'monocypher.c'),
                    str(mono / 'monocypher-ed25519.c'), '-o', str(exe)], check=True)

    def public_key(folder):
        (Path(d) / folder).mkdir(exist_ok=True)
        return subprocess.run([str(exe)], cwd=Path(d) / folder, check=True, capture_output=True, text=True).stderr

    first = public_key('new')
    saved = Path(d) / 'new/store/pairing-key'
    assert saved.stat().st_mode & 0o777 == 0o600
    expected = Ed25519PrivateKey.from_private_bytes(saved.read_bytes()).public_key()
    assert first == expected.public_bytes(Encoding.Raw, PublicFormat.Raw).hex() != SHARED
    (Path(d) / 'new/store/paired-controllers.plist').touch()
    assert public_key('new') == first
    assert public_key('another') not in (first, SHARED)

    (Path(d) / 'old/store').mkdir(parents=True)
    (Path(d) / 'old/store/paired-controllers.plist').touch()
    assert public_key('old') == SHARED and not (Path(d) / 'old/store/pairing-key').exists()
print('PASS: each iPad makes its own pairing key and keeps it; already paired ones stay paired')
