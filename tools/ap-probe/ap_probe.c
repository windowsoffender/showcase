/* ap_probe: is ap1's send path wedged?
 *
 * Brings up a throwaway AP (SSID the phone does not know), sends 400 UDP
 * broadcasts out of ap1 and counts send errors, then tears the AP down.
 * Healthy: every send succeeds. Wedged: ENOBUFS once the queue fills.
 *
 *   ap_probe [ssid]     exit 0 healthy, 2 wedged, 1 could not start the AP
 */
#include "../../source/hotspot_ios8.h"

#include <errno.h>
#include <net/if.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    /* -n: test the AP that is already up, do not rebuild or tear it down */
    int keep = argc > 1 && !strcmp(argv[1], "-n");
    const char *ssid = argc > 1 && !keep ? argv[1] : "ap-probe";
    if (!keep) {
        int rc = ios8_ap_start(ssid, "probeprobe", "", 36);
        printf("ap start rc=%d\n", rc);
        if (rc != 0) return 1;
        sleep(2);
    }

    int s = socket(AF_INET, SOCK_DGRAM, 0);
    int on = 1;
    setsockopt(s, SOL_SOCKET, SO_BROADCAST, &on, sizeof on);
    unsigned idx = if_nametoindex("ap1");
    setsockopt(s, IPPROTO_IP, IP_BOUND_IF, &idx, sizeof idx);
    struct sockaddr_in to = { .sin_len = sizeof to, .sin_family = AF_INET,
                              .sin_port = htons(9) };
    to.sin_addr.s_addr = inet_addr("172.20.10.15");

    char buf[1000];
    memset(buf, 0xab, sizeof buf);
    int ok = 0, nobufs = 0, other = 0, first_err = -1;
    for (int i = 0; i < 400; i++) {
        if (sendto(s, buf, sizeof buf, 0, (struct sockaddr *)&to, sizeof to) >= 0) ok++;
        else {
            if (first_err < 0) first_err = i;
            if (errno == ENOBUFS) nobufs++; else other++;
        }
        usleep(5000);
    }
    printf("burst ok=%d enobufs=%d other=%d first_err_at=%d\n", ok, nobufs, other, first_err);

    /* A slow queue drains in a few seconds; a wedged one never does. */
    sleep(3);
    int later_ok = 0;
    for (int i = 0; i < 20; i++) {
        if (sendto(s, buf, sizeof buf, 0, (struct sockaddr *)&to, sizeof to) >= 0) later_ok++;
        usleep(100000);
    }
    printf("after 3 s pause ok=%d/20\n", later_ok);
    close(s);
    if (!keep) ios8_ap_stop();
    return later_ok < 10 ? 2 : 0;
}
