"""Build the vendored libopus with the iOS 8 flags from build_ios8.sh and
round-trip one 20 ms mono frame at each CarPlay voice rate. Checks the
encoded mic packet fits MIC_MAX_PAYLOAD and decodes back to the frame count
the player sizes its buffers for."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
opus = root / 'source/vendor/opus'
flags = ['-DOPUS_BUILD', '-DFIXED_POINT', '-DDISABLE_FLOAT_API', '-DVAR_ARRAYS',
         '-DHAVE_LRINT', '-DHAVE_LRINTF', '-I', str(opus / 'include')]
for d in ['celt', 'silk', 'silk/fixed']:
    flags += ['-iquote', str(opus / d)]
sources = [str(p) for d in ['celt', 'silk', 'silk/fixed', 'src']
           for p in sorted((opus / d).glob('*.c'))]

harness = r'''
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include "opus.h"
#define MIC_MAX_PAYLOAD 1400
int main(void) {
    const int rates[] = { 16000, 24000, 48000 };
    for (int r = 0; r < 3; r++) {
        int rate = rates[r], frames = rate / 50, error = 0;
        OpusEncoder *enc = opus_encoder_create(rate, 1, OPUS_APPLICATION_VOIP, &error);
        OpusDecoder *dec = opus_decoder_create(rate, 1, &error);
        assert(enc && dec);
        opus_int16 in[960], out[960];
        unsigned char packet[MIC_MAX_PAYLOAD];
        double energy = 0;
        for (int n = 0; n < 10; n++) {
            for (int i = 0; i < frames; i++)
                in[i] = (opus_int16)(8000 * sin(2 * M_PI * 440 * (n * frames + i) / rate));
            int bytes = opus_encode(enc, in, frames, packet, MIC_MAX_PAYLOAD);
            assert(bytes > 0 && bytes <= MIC_MAX_PAYLOAD);
            assert(opus_decode(dec, packet, bytes, out, frames, 0) == frames);
            if (n == 9) for (int i = 0; i < frames; i++) energy += (double)out[i] * out[i];
        }
        /* The tone comes back, not silence. */
        assert(sqrt(energy / frames) > 2000);
        printf("%d ok\n", rate);
        opus_encoder_destroy(enc);
        opus_decoder_destroy(dec);
    }
    return 0;
}
'''

with tempfile.TemporaryDirectory() as d:
    c = Path(d) / 'opus_test.c'
    exe = Path(d) / 'opus_test'
    c.write_text(harness)
    subprocess.run(['cc', '-std=gnu99', '-O1', *flags, str(c), *sources, '-lm',
                    '-o', str(exe)], check=True)
    out = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout

assert out.split() == ['16000', 'ok', '24000', 'ok', '48000', 'ok'], out
print('PASS: vendored libopus round-trips 20 ms mono frames at 16, 24 and 48 kHz')
