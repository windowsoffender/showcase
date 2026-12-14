#!/bin/bash
# build_ios8.sh: cross-compile Showcase for iOS 8 (armv7, iPad mini 1) on
# Linux with the theos toolchain, and optionally install it over USB.
#
#   ./build_ios8.sh            build into build/ios8/
#   ./build_ios8.sh install    build, then replace the binaries on the device
#
# Install swaps the four binaries and the car icons. Info.plist, app icons,
# languages and the mfi/ identity already in /Applications/Showcase.app stay as
# they are, and the old binaries are kept in /var/root/showcase-backup/.
#
# Needs: theos at $THEOS (default ~/theos) with iPhoneOS10.3.sdk, ldid,
# sshpass, and `iproxy 2222 22` running for install.

set -e

THEOS="${THEOS:-$HOME/theos}"
SDK="${SDK:-$THEOS/sdks/iPhoneOS10.3.sdk}"
TC="$THEOS/toolchain/linux/iphone/bin"
DIR="$(cd "$(dirname "$0")" && pwd)"
SRC="$DIR/source"
OUT="$DIR/build/ios8"
IPAD_HOST="${IPAD_HOST:-localhost}"
IPAD_PORT="${IPAD_PORT:-2222}"
IPAD_USER="${IPAD_USER:-root}"
IPAD_PASS="${IPAD_PASS:-alpine}"
APP=/Applications/Showcase.app
SSHOPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
         -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAcceptedAlgorithms=+ssh-rsa)
. "$DIR/packaging/scripts/version.sh"

# The SDK's .tbd stubs predate armv7 device slices in this toolchain, so the
# compiler-rt helpers (__udivdi3 and friends) are left for dyld to find in
# libSystem at launch, like the on-device build did.
CC=("$TC/clang" -target armv7-apple-ios8.0 -isysroot "$SDK"
    -miphoneos-version-min=8.0 -Os -g -Wl,-dead_strip
    -Wl,-undefined,dynamic_lookup -Wno-unused-command-line-argument)

mkdir -p "$OUT"
cd "$SRC"

# Loads the CarPlay certificate and signs with its key.
MFI=(mfi_local.c vendor/mbedtls/library/*.c -Ivendor/mbedtls/include -Ivendor/mbedtls
     -DMBEDTLS_CONFIG_FILE='"iplay_config.h"')

echo "[1/3] Showcase"
# libopus: iOS 8 has no Opus codec, and CarPlay sends Siri and calls as Opus.
"${CC[@]}" -fobjc-arc -o "$OUT/Showcase" Showcase.m \
    vendor/opus/celt/*.c vendor/opus/silk/*.c vendor/opus/silk/fixed/*.c vendor/opus/src/*.c \
    -DSHOWCASE_LIBOPUS=1 -DOPUS_BUILD -DFIXED_POINT -DDISABLE_FLOAT_API -DVAR_ARRAYS \
    -DHAVE_LRINT -DHAVE_LRINTF -Ivendor/opus/include \
    -iquote vendor/opus/celt -iquote vendor/opus/silk -iquote vendor/opus/silk/fixed \
    -DAPP_VERSION="\"$DISPLAY_VERSION\"" -DPACKAGE_VERSION="\"$PACKAGE_VERSION\"" \
    -framework UIKit -framework AVFoundation -framework AudioToolbox \
    -framework CoreMedia -framework Foundation -framework Security \
    -framework CoreGraphics -framework QuartzCore

echo "[2/3] carplay_bt"
BTSTACK="$OUT/libBTstack.dylib"
if [ ! -f "$BTSTACK" ]; then
    sshpass -p "$IPAD_PASS" scp "${SSHOPTS[@]}" -O -P "$IPAD_PORT" \
        "$IPAD_USER@$IPAD_HOST:/usr/lib/libBTstack.dylib" "$BTSTACK"
fi
# The packaged libBTstack only has armv6 and arm64 slices. armv7 loads the
# armv6 slice fine at runtime, but the linker refuses it, so link against a
# stub listing the same exports.
BTSTACK_TBD="$OUT/libBTstack.tbd"
{
    echo '--- !tapi-tbd-v2'
    echo 'archs: [ armv7 ]'
    echo 'platform: ios'
    echo 'install-name: /usr/lib/libBTstack.dylib'
    echo 'current-version: 0'
    echo 'compatibility-version: 0'
    echo 'exports:'
    echo '  - archs: [ armv7 ]'
    echo "    symbols: [ $(llvm-nm -gU --defined-only --arch=armv6 "$BTSTACK" |
                          awk '{print $NF}' | paste -sd, - | sed 's/,/, /g') ]"
    echo '...'
} > "$BTSTACK_TBD"
"${CC[@]}" -fobjc-arc -o "$OUT/carplay_bt" carplay_bt.m "${MFI[@]}" "$BTSTACK_TBD" \
    -framework Foundation -framework Security

echo "[3/3] carplay_services"
"${CC[@]}" -fobjc-arc -o "$OUT/carplay_services" \
    carplay_services.m carplay_pair.c "${MFI[@]}" \
    vendor/monocypher/monocypher.c vendor/monocypher/monocypher-ed25519.c \
    vendor/libtommath/tommath.c \
    -framework Foundation -framework Security

ldid -Sent_app.xml "$OUT/Showcase"
ldid -Sent_bt.xml  "$OUT/carplay_bt"
ldid -Sent_svc.xml "$OUT/carplay_services"
echo "Built $DISPLAY_VERSION into $OUT"

[ "${1:-}" = install ] || exit 0

ssh_cmd() { sshpass -p "$IPAD_PASS" ssh "${SSHOPTS[@]}" -p "$IPAD_PORT" "$IPAD_USER@$IPAD_HOST" "$@"; }

echo "Installing to $APP"
ssh_cmd "rm -rf /tmp/showcase-new && mkdir -p /tmp/showcase-new"
sshpass -p "$IPAD_PASS" scp "${SSHOPTS[@]}" -O -P "$IPAD_PORT" \
    "$OUT/Showcase" "$OUT/carplay_bt" "$OUT/carplay_services" \
    "$IPAD_USER@$IPAD_HOST:/tmp/showcase-new/"
ssh_cmd "rm -rf /tmp/CarIcons"
sshpass -p "$IPAD_PASS" scp "${SSHOPTS[@]}" -O -r -P "$IPAD_PORT" \
    "$DIR/icon/generated/cars" "$IPAD_USER@$IPAD_HOST:/tmp/CarIcons"
ssh_cmd "
set -e
killall Showcase carplay_services carplay_bt 2>/dev/null || true
mkdir -p /var/root/showcase-backup
for b in Showcase carplay_bt carplay_services; do
    [ -f $APP/\$b ] && cp -p $APP/\$b /var/root/showcase-backup/\$b
    # Swap in a new file instead of writing over the old one. The kernel
    # caches the code signature per file, so rewriting a binary that already
    # ran makes the next posix_spawn fail with 'Bad executable'.
    cp /tmp/showcase-new/\$b $APP/.\$b.new
    chown root:wheel $APP/.\$b.new
    chmod 4755 $APP/.\$b.new
    mv -f $APP/.\$b.new $APP/\$b
done
rm -rf /tmp/showcase-new
# Left by builds that ran their own hotspot.
rm -f $APP/dhcpd_mini
rm -rf $APP/CarIcons && mv /tmp/CarIcons $APP/CarIcons
ls -la $APP | grep -E 'Showcase|carplay'
"
echo "Installed. Old binaries are in /var/root/showcase-backup/"
