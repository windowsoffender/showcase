/* Userspace Personal Hotspot bring-up for iOS 8 / armv7.
 *
 * See hotspot_ios8.h for the why.  Everything here is plain BSD: the two
 * Apple80211 ioctls, a 1024-byte hostapd config written to its launchd socket,
 * ifconfig/route for the address, and a forked dhcpd_mini for leases.
 */
#include "hotspot_ios8.h"

#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <net/if_dl.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <CommonCrypto/CommonKeyDerivation.h>

extern char **environ;

struct apple80211req {
    char ifname[16];
    uint32_t type;
    uint32_t val;
    uint32_t len;
    void *data;
};

#define SIOCSA80211 0x802069C8

#define IOC_VIRTUAL_IF_CREATE 94
#define IOC_HOST_AP_MODE      25

#define AP_IFNAME     "ap1"
#define AP_ADDRESS    "172.20.10.1"
#define AP_NETMASK    "255.255.255.240"
#define AP_PREFIX     "ap"
#define HOSTAPD_SOCK  "/var/run/hostapd.socket"
#define HOSTAPD_CONF  "/var/run/hostapd.conf"
#define DHCPD_PIDFILE "/var/run/showcase_dhcpd.pid"

static int g_sock = -1;

static int ap_req(const char *ifn, uint32_t type, uint32_t val,
                  void *data, uint32_t len)
{
    struct apple80211req r;
    memset(&r, 0, sizeof r);
    strncpy(r.ifname, ifn, sizeof r.ifname - 1);
    r.type = type;
    r.val = val;
    r.len = len;
    r.data = data;
    return ioctl(g_sock, SIOCSA80211, &r) < 0 ? -errno : 0;
}

/* Run a helper to completion; returns its exit status, -1 if it did not run. */
static int run_tool(const char *path, char *const argv[])
{
    pid_t pid;
    posix_spawn_file_actions_t fa;
    posix_spawn_file_actions_init(&fa);
    posix_spawn_file_actions_addopen(&fa, 1, "/dev/null", O_WRONLY, 0);
    posix_spawn_file_actions_addopen(&fa, 2, "/dev/null", O_WRONLY, 0);
    int rc = posix_spawn(&pid, path, &fa, NULL, argv, environ);
    posix_spawn_file_actions_destroy(&fa);
    if (rc != 0) return -1;
    int status = 0;
    if (waitpid(pid, &status, 0) < 0) return -1;
    return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}

int ios8_ap_is_up(void)
{
    struct ifaddrs *list = NULL, *cur;
    if (getifaddrs(&list) != 0) return 0;
    int up = 0;
    for (cur = list; cur; cur = cur->ifa_next) {
        if (!cur->ifa_name || strcmp(cur->ifa_name, AP_IFNAME)) continue;
        if ((cur->ifa_flags & IFF_UP) && (cur->ifa_flags & IFF_RUNNING)) {
            up = 1;
            break;
        }
    }
    freeifaddrs(list);
    return up;
}

/* Derive the AP BSSID from en0's hardware address.  The driver's default is
 * 22:00:00:00:00:00, which some supplicants treat as synthetic and refuse to
 * associate with.  Copying en0 and setting the locally-administered bit gives
 * a stable, unique BSSID per device.  Falls back to a fixed address when en0
 * cannot be read. */
static void ap_bssid(unsigned char *mac)
{
    static const unsigned char fallback[6] =
        { 0x02, 0x00, 0x5a, 0x00, 0x00, 0x01 };
    struct ifaddrs *list = NULL, *cur;
    int found = 0;
    if (getifaddrs(&list) == 0) {
        for (cur = list; cur; cur = cur->ifa_next) {
            if (!cur->ifa_name || strcmp(cur->ifa_name, "en0")) continue;
            if (cur->ifa_addr && cur->ifa_addr->sa_family == AF_LINK) {
                struct sockaddr_dl *sdl = (struct sockaddr_dl *)cur->ifa_addr;
                if (sdl->sdl_alen == 6) {
                    memcpy(mac, LLADDR(sdl), 6);
                    found = 1;
                    break;
                }
            }
        }
        freeifaddrs(list);
    }
    if (!found) memcpy(mac, fallback, 6);
    mac[0] = (unsigned char)((mac[0] | 0x02) & 0xfe); /* local, not multicast */
}

static int create_ap_interface(void)
{
    unsigned char p[32];
    memset(p, 0, sizeof p);
    *(uint32_t *)(p + 0) = 1;                 /* version */
    strncpy((char *)(p + 16), AP_PREFIX, 15); /* interface name prefix */
    *(uint32_t *)(p + 12) = 5;                /* role 5 = AP */
    ap_bssid(p + 4);                          /* BSSID; zero would mean "driver picks" */
    int rc = ap_req("en0", IOC_VIRTUAL_IF_CREATE, 0, p, sizeof p);
    /* Already created by an earlier session is not a failure. */
    if (rc == -EEXIST) rc = 0;
    return rc;
}

#define PHY_MODE_AUTO 0x01             /* apple80211 phy mode */

/* The vendor IE wifid adds when asked for a CarPlay AP (AP_MODE_CARPLAY).
 * With an IE list set the driver programs this ("Apple Device IE (Carplay)")
 * instead of its own Apple vendor IE (00:17:f2 capabilities + BT MAC), which
 * is what made iPhones list the AP as a Personal Hotspot with Low Data Mode.
 * The firmware keeps an IE programmed earlier in the boot, so after switching
 * from an older build it takes one reboot to drop it. */
static const unsigned char carplay_ie[10] =
    { 0xdd, 0x08, 0x00, 0xa0, 0x40, 0x00, 0x00, 0x02, 0x00, 0x20 };

static int host_ap_mode(const char *ssid, const char *pass, int channel, int on)
{
    if (!on)
        return ap_req(AP_IFNAME, IOC_HOST_AP_MODE, 2, NULL, 0);

    unsigned char cfg[480];
    memset(cfg, 0, sizeof cfg);

    *(uint32_t *)(cfg + 0)  = 1;
    *(uint16_t *)(cfg + 4)  = 2;               /* AP mode */
    *(uint16_t *)(cfg + 6)  = 1;               /* auth_lower = open system */
    *(uint16_t *)(cfg + 8)  = pass && *pass ? 0x8 : 0; /* auth_upper bit3 = WPA2 */
    *(uint32_t *)(cfg + 12) = 1;
    *(uint32_t *)(cfg + 16) = (uint32_t)channel;
    *(uint32_t *)(cfg + 20) = channel <= 14 ? 10 : 18;
    uint32_t sl = (uint32_t)strlen(ssid);
    if (sl > 32) sl = 32;
    *(uint32_t *)(cfg + 24) = sl;
    memcpy(cfg + 28, ssid, sl);

    if (pass && *pass) {
        unsigned char psk[32];
        CCKeyDerivationPBKDF(kCCPBKDF2, pass, strlen(pass),
                             (const uint8_t *)ssid, sl,
                             kCCPRFHmacAlgSHA1, 4096, psk, sizeof psk);
        *(uint32_t *)(cfg + 60) = 0;   /* key version */
        *(uint32_t *)(cfg + 64) = 32;  /* key length */
        *(uint32_t *)(cfg + 68) = 5;   /* TKIP+AES, as wifid's WPA path */
        *(uint16_t *)(cfg + 72) = 0;
        *(uint16_t *)(cfg + 74) = 0;
        memcpy(cfg + 76, psk, 32);
    }
    /* IE list: u32 length at +472, user pointer at +476 (armv7). */
    *(uint32_t *)(cfg + 472) = sizeof carplay_ie;
    *(uint32_t *)(cfg + 476) = (uint32_t)(uintptr_t)carplay_ie;

    /* Phy mode, AUTO as wifid sends.  Asking for 11N|11A here is accepted but
     * the beacon still has no HT IE: the driver keeps the softAP on 11a. */
    *(uint32_t *)(cfg + 208) = PHY_MODE_AUTO;
    return ap_req(AP_IFNAME, IOC_HOST_AP_MODE, 1, cfg, sizeof cfg);
}

static int write_hostapd_config(const char *ssid, const char *pass, int channel)
{
    char buf[1024];
    memset(buf, 0, sizeof buf);
    int n = snprintf(buf, sizeof buf,
        "interface=%s\n"
        "ssid=%s\n"
        "hw_mode=%s\n"
        "channel=%u\n"
        "macaddr_acl=0\n"
        "auth_algs=1\n"
        "wme_enabled=1\n"
        "eapol_key_index_workaround=0\n"
        "own_ip_addr=127.0.0.1\n"
        "wpa=%u\n"
        "wpa_passphrase=%s\n"
        "wpa_key_mgmt=WPA-PSK\n"
        "wpa_pairwise=%s\n"
        "wpa_group_rekey=3600\n",
        AP_IFNAME, ssid, channel <= 14 ? "g" : "a", (unsigned)channel,
        pass && *pass ? 2 : 0, pass && *pass ? pass : "",
        pass && *pass ? "CCMP" : "TKIP");
    if (n <= 0) return -1;

    /* pollAP logs the channel from this file. */
    int fd = open(HOSTAPD_CONF, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) {
        ssize_t w = write(fd, buf, (size_t)n);
        (void)w;
        close(fd);
    }

    /* hostapd only reads its config when it starts, so retire the running
     * instance first; launchd respawns it when we connect to the socket. */
    char *kill_argv[] = { (char *)"killall", (char *)"hostapd", NULL };
    run_tool("/usr/bin/killall", kill_argv);
    usleep(200000);

    fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    struct sockaddr_un sun;
    memset(&sun, 0, sizeof sun);
    sun.sun_family = AF_UNIX;
#ifdef __APPLE__
    sun.sun_len = (uint8_t)(sizeof sun.sun_len + sizeof sun.sun_family +
                            strlen(HOSTAPD_SOCK) + 1);
#endif
    strncpy(sun.sun_path, HOSTAPD_SOCK, sizeof sun.sun_path - 1);
    if (connect(fd, (struct sockaddr *)&sun, sizeof sun) != 0) {
        close(fd);
        return -1;
    }
    ssize_t w = write(fd, buf, sizeof buf);
    close(fd);
    return w == (ssize_t)sizeof buf ? 0 : -1;
}

/* Kill the DHCP server we started last time.  A crash or a relaunch leaves
 * the pidfile stale, so also sweep any orphan by name; two servers on :67
 * would split DISCOVER/REQUEST between lease tables. */
static int stop_dhcpd(void)
{
    FILE *f = fopen(DHCPD_PIDFILE, "r");
    if (f) {
        int pid = 0;
        if (fscanf(f, "%d", &pid) == 1 && pid > 1) kill(pid, SIGTERM);
        fclose(f);
    }
    unlink(DHCPD_PIDFILE);

    char *kill_argv[] = { (char *)"killall", (char *)"dhcpd_mini", NULL };
    run_tool("/usr/bin/killall", kill_argv);
    usleep(250000);
    /* A server stuck in recvfrom ignores SIGTERM; make sure it is gone. */
    char *kill9_argv[] = { (char *)"killall", (char *)"-9", (char *)"dhcpd_mini", NULL };
    run_tool("/usr/bin/killall", kill9_argv);
    return 0;
}

static int start_dhcpd(const char *path)
{
    if (!path || !*path) return -1;
    stop_dhcpd();
    usleep(150000);

    pid_t pid;
    posix_spawn_file_actions_t fa;
    posix_spawn_file_actions_init(&fa);
    posix_spawn_file_actions_addopen(&fa, 1, "/var/mobile/Library/Showcase/logs/dhcpd.log",
                                     O_WRONLY | O_CREAT | O_APPEND, 0644);
    posix_spawn_file_actions_adddup2(&fa, 1, 2);
    char *argv[] = {
        (char *)path,
        (char *)AP_IFNAME,
        (char *)AP_ADDRESS,
        (char *)AP_NETMASK,
        (char *)"172.20.10.2",
        (char *)"172.20.10.14",
        (char *)AP_ADDRESS,
        (char *)AP_ADDRESS,
        (char *)"3600",
        NULL
    };
    int rc = posix_spawn(&pid, path, &fa, NULL, argv, environ);
    posix_spawn_file_actions_destroy(&fa);
    if (rc != 0) return -1;

    FILE *f = fopen(DHCPD_PIDFILE, "w");
    if (f) { fprintf(f, "%d\n", (int)pid); fclose(f); }
    return 0;
}

int ios8_ap_start(const char *ssid, const char *pass, const char *dhcpd_path,
                  int channel)
{
    if (!ssid || !*ssid) return -1;
    if (channel <= 0) channel = 36;

    g_sock = socket(AF_INET, SOCK_DGRAM, 0);
    if (g_sock < 0) return -1;

    int rc = 0;
    /* Was a BSS already running before this call?  Mid-session rebuilds happen
     * while the radio is already in APSTA mode and the station is already off
     * the joined network, so the regulatory-domain reset has long finished.
     * A cold start is the only case that needs the full settle wait. */
    int was_up = ios8_ap_is_up();
    /* Always rebuild the BSS for a new session.  A kept-up BSS goes stale on
     * iOS 8: the driver retains the departed STA's RSN/PMKSA state and the
     * next 4-way handshake times out (deauth reason 15), so a freshly built
     * BSS is the only reliable state for a re-association.  The teardown below
     * is a no-op when nothing is up, so a cold start costs nothing extra. */

    /* Always take any previous BSS down completely before rebuilding.  Even
     * when ap1 looks down the driver may still hold the BSS, and rebuilding
     * over it makes the firmware reject RSN (wpa_auth 0x80, BCOM Unsupported),
     * after which every 4-way handshake times out.  A no-op teardown when the
     * interface never existed costs nothing. */
    ap_req(AP_IFNAME, IOC_HOST_AP_MODE, 2, NULL, 0);
    char *down_argv[] = { (char *)"ifconfig", (char *)AP_IFNAME,
                          (char *)"down", NULL };
    run_tool("/sbin/ifconfig", down_argv);
    sleep(1);

    /* Leaving the joined network makes the driver reset its regulatory
     * domain (XZ, then the real country).  An AP created inside that window
     * comes up without beacons, so let the reset finish first.  Only a cold
     * start can land in that window; a rebuild after a session drop cannot. */
    sleep(was_up ? 1 : 7);

    rc = create_ap_interface();
    if (rc != 0) { close(g_sock); g_sock = -1; return rc; }

    rc = host_ap_mode(ssid, pass, channel, 1);
    if (rc != 0) {
        /* Interface name not registered yet: retry once after a beat. */
        usleep(300000);
        rc = host_ap_mode(ssid, pass, channel, 1);
    }
    if (rc != 0) { close(g_sock); g_sock = -1; return rc; }

    rc = write_hostapd_config(ssid, pass, channel);

    {
        char *if_argv[] = { (char *)"ifconfig", (char *)AP_IFNAME, (char *)AP_ADDRESS,
                            (char *)"netmask", (char *)AP_NETMASK, (char *)"up", NULL };
        run_tool("/sbin/ifconfig", if_argv);

        /* The driver posts its link-up event a moment after the ioctl, and that
         * event drops routes added in between.  Wait for IFF_RUNNING first. */
        for (int i = 0; i < 30 && !ios8_ap_is_up(); i++) usleep(100000);

        char *rt_argv[] = { (char *)"route", (char *)"add", (char *)"-host",
                            (char *)"255.255.255.255", (char *)"-interface",
                            (char *)AP_IFNAME, NULL };
        for (int i = 0; i < 3; i++) {
            if (run_tool("/sbin/route", rt_argv) == 0) break;
            usleep(200000);
        }

        start_dhcpd(dhcpd_path);
    }

    close(g_sock);
    g_sock = -1;
    return rc;
}

int ios8_ap_stop(void)
{
    stop_dhcpd();

    g_sock = socket(AF_INET, SOCK_DGRAM, 0);
    if (g_sock >= 0) {
        ap_req(AP_IFNAME, IOC_HOST_AP_MODE, 2, NULL, 0);
        close(g_sock);
        g_sock = -1;
    }

    char *if_argv[] = { (char *)"ifconfig", (char *)AP_IFNAME, (char *)"down", NULL };
    run_tool("/sbin/ifconfig", if_argv);
    return 0;
}
