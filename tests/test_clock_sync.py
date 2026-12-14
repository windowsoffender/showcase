"""Feed the production clock filter a drive with the drift measured on the
iPad mini (about 60 ppm against the iPhone). The offset has to stay close for
the whole drive: a frame 250 ms late is decoded but never shown."""
from pathlib import Path
import subprocess
import tempfile

source = (Path(__file__).resolve().parents[1] / 'source/carplay_services.m').read_text()
start = source.index('/* Offset between the two clocks')
code = source[start:source.index('static void timing_thread_func', start)]
harness = r'''
#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
static volatile double g_timing_remote_minus_local = 0.0;
static volatile int32_t g_timing_offset_valid = 0;
''' + code + r'''
int main(void) {
    srand(1);
    double worst = 0, atEnd = 0;
    /* Three hours, one sample every 2.5 s. */
    for (int i = 0; i < 3 * 3600 * 2 / 5; i++) {
        double truth = 0.5 - 60e-6 * i * 2.5;
        double out = 0.0017 + 0.004 * rand() / RAND_MAX, back = 0.0017 + 0.004 * rand() / RAND_MAX;
        if (rand() % 10 == 0) back += 0.4;          /* Wi-Fi hiccup */
        timing_sample(out + back, truth + (out - back) / 2);
        assert(g_timing_offset_valid);
        atEnd = fabs(g_timing_remote_minus_local - truth);
        if (i > 10 && atEnd > worst) worst = atEnd;
    }
    fprintf(stderr, "worst error %.1f ms, at the end %.1f ms\n", worst * 1000, atEnd * 1000);
    assert(worst < 0.020);

    /* Nonsense samples change nothing. */
    double before = g_timing_remote_minus_local;
    for (int i = 0; i < 100; i++) { timing_sample(-0.1, 9); timing_sample(1.5, 9); }
    assert(g_timing_remote_minus_local == before);

    /* A new negotiation forgets the old clock. */
    timing_reset();
    assert(!g_timing_offset_valid);
    assert(timing_sample(0.5, 7) && g_timing_remote_minus_local == 7);
    return 0;
}
'''

with tempfile.TemporaryDirectory() as d:
    c = Path(d) / 'clock.c'
    exe = Path(d) / 'clock'
    c.write_text(harness)
    subprocess.run(['cc', '-std=gnu11', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                    '-Wall', '-Werror', str(c), '-o', str(exe), '-lm'], check=True)
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
print('PASS: clock offset follows 60 ppm drift for three hours,', run.stderr.strip())
