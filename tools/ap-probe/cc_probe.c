/* cc_probe: read or set the Wi-Fi country code.
 *   cc_probe            print the current code
 *   cc_probe AE         set it, then print it again
 */
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

struct apple80211req { char ifname[16]; uint32_t type, val, len; void *data; };
struct cc_data { uint32_t version; char cc[3]; };

#define SIOCSA80211 0x802069C8
#define SIOCGA80211 0xC02069C9
#define IOC_COUNTRY_CODE 51

static int req(int s, unsigned long op, struct cc_data *d)
{
    struct apple80211req r;
    memset(&r, 0, sizeof r);
    strcpy(r.ifname, "en0");
    r.type = IOC_COUNTRY_CODE;
    r.len = sizeof *d;
    r.data = d;
    return ioctl(s, op, &r) < 0 ? -errno : 0;
}

int main(int argc, char **argv)
{
    int s = socket(AF_INET, SOCK_DGRAM, 0);
    struct cc_data d = { .version = 1 };
    if (argc > 1) {
        memcpy(d.cc, argv[1], 2);
        printf("set %s rc=%d\n", argv[1], req(s, SIOCSA80211, &d));
        memset(&d, 0, sizeof d);
        d.version = 1;
    }
    int rc = req(s, SIOCGA80211, &d);
    printf("get rc=%d cc=%.2s\n", rc, d.cc);
    return rc ? 1 : 0;
}
