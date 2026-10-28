// Minimal mbedTLS 2.28 configuration for iPlay: only the primitives the MFi signer and the
// AirPlay pairing and stream crypto use. Selected with -DMBEDTLS_CONFIG_FILE.
#ifndef IPLAY_MBEDTLS_CONFIG_H
#define IPLAY_MBEDTLS_CONFIG_H

// MBEDTLS_HAVE_ASM stays off: plain C bignum, no ARM assembly on the old toolchain. Callers
// always pass an RNG (/dev/urandom), so ECP needs no DRBG of its own.
#define MBEDTLS_ECP_NO_INTERNAL_RNG

#define MBEDTLS_AES_C
#define MBEDTLS_CIPHER_MODE_CTR
#define MBEDTLS_BIGNUM_C
#define MBEDTLS_ECP_C
#define MBEDTLS_ECP_DP_SECP256R1_ENABLED
#define MBEDTLS_ECDSA_C
#define MBEDTLS_ASN1_PARSE_C
#define MBEDTLS_ASN1_WRITE_C
#define MBEDTLS_OID_C
#define MBEDTLS_PK_C
#define MBEDTLS_PK_PARSE_C
#define MBEDTLS_MD_C
#define MBEDTLS_SHA1_C
#define MBEDTLS_SHA256_C
#define MBEDTLS_SHA512_C
#define MBEDTLS_HKDF_C
#define MBEDTLS_CHACHA20_C
#define MBEDTLS_POLY1305_C
#define MBEDTLS_CHACHAPOLY_C

#include "mbedtls/check_config.h"

#endif  // IPLAY_MBEDTLS_CONFIG_H
