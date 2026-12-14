// File-backed MFi authenticator: the certificate is sent to the phone byte for byte and the
// private key answers its challenges.
//
// Ported from mfi/LocalMfiAuthenticationClient.kt, AuthV3 only: a DER PKCS#7 certificate plus an
// unencrypted DER PKCS#8 P-256 key, signing the raw 32-byte challenge (NONEwithECDSA) into a
// 64-byte r||s. The Kotlin RSA/AuthV2 path is not ported. Instead of parsing the PKCS#7 to match
// the key against the certificate, the load checks that the key's public point appears in it.
#ifndef XCP_MFI_LOCAL_H
#define XCP_MFI_LOCAL_H

#include <stddef.h>
#include <stdint.h>

#define MFI_LOCAL_CHALLENGE_BYTES 32
#define MFI_LOCAL_SIGNATURE_BYTES 64
#define MFI_LOCAL_MAX_CERTIFICATE 65525
#define MFI_LOCAL_MAX_PRIVATE_KEY (16 * 1024)

typedef struct mfi_local mfi_local_t;

// Copies both documents. Returns NULL with a reason in `err` when either is unusable.
mfi_local_t *mfi_local_load(const uint8_t *cert, size_t cert_len, const uint8_t *pk8, size_t pk8_len,
                            char *err, size_t err_cap);
// Loads the identity installed on this iPad: the writable copy first, so it can be replaced without
// reinstalling, then the one inside the app.
mfi_local_t *mfi_local_load_installed(char *err, size_t err_cap);
void mfi_local_free(mfi_local_t *m);

const uint8_t *mfi_local_certificate(const mfi_local_t *m, size_t *len);

// Signs one AuthV3 challenge into `sig`. Returns 64, or -1. Takes the signer as `void *` so it
// plugs straight into iap2_ctl_io_t.sign with the signer as `user`.
int mfi_local_sign(void *signer, const uint8_t *challenge, size_t len, uint8_t *sig, size_t cap);

#endif  // XCP_MFI_LOCAL_H
