#include "mfi_local.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>

#include "mbedtls/ecdsa.h"
#include "mbedtls/pk.h"
#include "mbedtls/platform_util.h"

struct mfi_local {
    uint8_t *cert;
    size_t cert_len;
    mbedtls_pk_context key;
};

/* mbedTLS wants 0 on success, non-zero on failure. Read straight from the
 * kernel CSPRNG; the file is opened per call so a fork can never share state. */
static int rng(void *unused, unsigned char *out, size_t n) {
    (void)unused;
    int fd = open("/dev/urandom", O_RDONLY);
    if (fd < 0) return -1;
    size_t done = 0;
    while (done < n) {
        ssize_t got = read(fd, out + done, n - done);
        if (got <= 0) { close(fd); return -1; }
        done += (size_t)got;
    }
    close(fd);
    return 0;
}

static mfi_local_t *fail(mfi_local_t *m, char *err, size_t cap, const char *fmt, ...) {
    if (err && cap) {
        va_list ap;
        va_start(ap, fmt);
        vsnprintf(err, cap, fmt, ap);
        va_end(ap);
    }
    mfi_local_free(m);
    return NULL;
}

static int contains(const uint8_t *hay, size_t n, const uint8_t *needle, size_t k) {
    for (size_t i = 0; k <= n && i <= n - k; i++)
        if (memcmp(hay + i, needle, k) == 0) return 1;
    return 0;
}

mfi_local_t *mfi_local_load(const uint8_t *cert, size_t cert_len, const uint8_t *pk8, size_t pk8_len,
                            char *err, size_t err_cap) {
    if (cert_len == 0 || cert_len > MFI_LOCAL_MAX_CERTIFICATE)
        return fail(NULL, err, err_cap, "Local certificate length %zu is outside 1..%d", cert_len,
                    MFI_LOCAL_MAX_CERTIFICATE);
    if (pk8_len == 0 || pk8_len > MFI_LOCAL_MAX_PRIVATE_KEY)
        return fail(NULL, err, err_cap, "Local private key length %zu is outside 1..%d", pk8_len,
                    MFI_LOCAL_MAX_PRIVATE_KEY);
    mfi_local_t *m = calloc(1, sizeof *m);
    if (!m) return fail(NULL, err, err_cap, "out of memory");
    mbedtls_pk_init(&m->key);
    m->cert = malloc(cert_len);
    if (!m->cert) return fail(m, err, err_cap, "out of memory");
    memcpy(m->cert, cert, cert_len);
    m->cert_len = cert_len;

    if (mbedtls_pk_parse_key(&m->key, pk8, pk8_len, NULL, 0) != 0)
        return fail(m, err, err_cap, "Could not parse the local MFi PKCS#8 private key");
    if (mbedtls_pk_get_type(&m->key) != MBEDTLS_PK_ECKEY ||
        mbedtls_pk_ec(m->key)->grp.id != MBEDTLS_ECP_DP_SECP256R1)
        return fail(m, err, err_cap, "Local MFi private key is not a P-256 key (AuthV3)");

    // Recompute the public point from the scalar rather than trusting the optional copy in the key.
    mbedtls_ecp_keypair *ec = mbedtls_pk_ec(m->key);
    mbedtls_ecp_point q;
    mbedtls_ecp_point_init(&q);
    uint8_t point[65];
    size_t point_len = 0;
    int ok = mbedtls_ecp_mul(&ec->grp, &q, &ec->d, &ec->grp.G, rng, NULL) == 0 &&
             mbedtls_ecp_point_write_binary(&ec->grp, &q, MBEDTLS_ECP_PF_UNCOMPRESSED, &point_len, point,
                                            sizeof point) == 0;
    mbedtls_ecp_point_free(&q);
    if (!ok) return fail(m, err, err_cap, "Could not derive the local MFi public key");
    if (!contains(m->cert, m->cert_len, point, point_len))
        return fail(m, err, err_cap, "Local MFi private key does not match the certificate public key");
    return m;
}

static uint8_t *read_document(const char *name, size_t *length) {
    static const char *const dirs[] = {"/var/mobile/Library/Showcase/mfi", "/Applications/Showcase.app/mfi"};
    for (size_t i = 0; i < sizeof dirs / sizeof *dirs; i++) {
        char path[256];
        snprintf(path, sizeof path, "%s/%s", dirs[i], name);
        FILE *file = fopen(path, "rb");
        if (!file) continue;
        uint8_t *data = malloc(MFI_LOCAL_MAX_CERTIFICATE + 1);  // one over, so mfi_local_load sees it's too long
        *length = data ? fread(data, 1, MFI_LOCAL_MAX_CERTIFICATE + 1, file) : 0;
        fclose(file);
        if (*length > 0) return data;
        free(data);
    }
    return NULL;
}

mfi_local_t *mfi_local_load_installed(char *err, size_t err_cap) {
    size_t cert_len = 0, key_len = 0;
    uint8_t *cert = read_document("certificate.p7b", &cert_len);
    uint8_t *key = read_document("identity.pk8", &key_len);
    mfi_local_t *m = cert && key ? mfi_local_load(cert, cert_len, key, key_len, err, err_cap)
                                 : fail(NULL, err, err_cap, "missing %s%s%s", cert ? "" : "certificate.p7b",
                                        cert || key ? "" : " and ", key ? "" : "identity.pk8");
    if (key) mbedtls_platform_zeroize(key, key_len);
    free(key);
    free(cert);
    return m;
}

void mfi_local_free(mfi_local_t *m) {
    if (!m) return;
    mbedtls_pk_free(&m->key);
    free(m->cert);
    free(m);
}

const uint8_t *mfi_local_certificate(const mfi_local_t *m, size_t *len) {
    *len = m->cert_len;
    return m->cert;
}

int mfi_local_sign(void *signer, const uint8_t *challenge, size_t len, uint8_t *sig, size_t cap) {
    mfi_local_t *m = signer;
    if (!m || !challenge || len == 0 || cap < MFI_LOCAL_SIGNATURE_BYTES) return -1;
    mbedtls_ecp_keypair *ec = mbedtls_pk_ec(m->key);
    mbedtls_mpi r, s;
    mbedtls_mpi_init(&r);
    mbedtls_mpi_init(&s);
    // NONEwithECDSA: the challenge itself is the 32-byte "hash".
    int ok = mbedtls_ecdsa_sign(&ec->grp, &r, &s, &ec->d, challenge, len, rng, NULL) == 0 &&
             mbedtls_mpi_write_binary(&r, sig, 32) == 0 && mbedtls_mpi_write_binary(&s, sig + 32, 32) == 0;
    mbedtls_mpi_free(&r);
    mbedtls_mpi_free(&s);
    return ok ? MFI_LOCAL_SIGNATURE_BYTES : -1;
}
