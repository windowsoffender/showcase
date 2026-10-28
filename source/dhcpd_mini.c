/* dhcpd_mini -- tiny DHCP server for the iOS AP interface (ap1).
 *
 * usage: dhcpd_mini <ifname> <server_ip> <netmask> <range_start> <range_end> [router] [dns] [lease_secs]
 * defaults: ap1 172.20.10.1 255.255.255.240 172.20.10.2 172.20.10.14 172.20.10.1 172.20.10.1 3600
 *
 * Replies are broadcast to 255.255.255.255:68 (or unicast to ciaddr for renewals),
 * so no ARP entry for the client is required.
 */
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>
#include <unistd.h>
#include <errno.h>
#include <fcntl.h>
#include <time.h>
#include <signal.h>
#include <spawn.h>
#include <sys/socket.h>
#include <sys/ioctl.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <net/if.h>
#include <netinet/in.h>
#include <arpa/inet.h>

extern char **environ;

#ifndef IP_BOUND_IF
#define IP_BOUND_IF 25
#endif

#define MAX_LEASES 64

struct dhcp_pkt {
    uint8_t  op, htype, hlen, hops;
    uint32_t xid;
    uint16_t secs, flags;
    uint32_t ciaddr, yiaddr, siaddr, giaddr;
    uint8_t  chaddr[16];
    uint8_t  sname[64];
    uint8_t  file[128];
    uint32_t cookie;
    uint8_t  opts[576];
} __attribute__((packed));

struct lease {
    int      used;
    uint8_t  mac[16];
    int      maclen;
    uint32_t ip;      /* network order */
    uint32_t expiry;  /* seconds since start */
};

static struct lease leases[MAX_LEASES];
static uint32_t server_ip, netmask, range_start, range_end, router_ip, dns_ip, bcast_ip;
static unsigned lease_secs = 3600;
static unsigned idx;
static int sock_fd = -1;
static const char *g_ifname = "ap1";
static volatile int running = 1;
static time_t start_time;

static void on_signal(int s) { (void)s; running = 0; }

static uint32_t ip_at(uint32_t start, unsigned off) { return htonl(ntohl(start) + off); }
static unsigned ip_count(uint32_t a, uint32_t b) {
    uint32_t x = ntohl(a), y = ntohl(b);
    return (y >= x) ? (y - x + 1) : 0;
}

static uint8_t *find_opt(uint8_t *opts, int len, uint8_t code, int *outlen)
{
    int i = 0;
    while (i < len) {
        uint8_t c = opts[i];
        if (c == 255) break;
        if (c == 0) { i++; continue; }
        if (i + 1 >= len) break;
        int l = opts[i + 1];
        if (i + 2 + l > len) break;
        if (c == code) {
            if (outlen) *outlen = l;
            return opts + i + 2;
        }
        i += 2 + l;
    }
    return NULL;
}

static void put_opt(uint8_t *buf, int *o, int max, uint8_t code, const void *data, int len)
{
    if (*o + 2 + len > max) return;
    buf[(*o)++] = code;
    buf[(*o)++] = (uint8_t)len;
    if (len) memcpy(buf + *o, data, len);
    *o += len;
}

static void put_u8(uint8_t *buf, int *o, int max, uint8_t code, uint8_t v)
{
    put_opt(buf, o, max, code, &v, 1);
}

static void put_u32(uint8_t *buf, int *o, int max, uint8_t code, uint32_t v)
{
    put_opt(buf, o, max, code, &v, 4);
}

static const char *mac_str(const uint8_t *m, int len, char *buf)
{
    int p = 0;
    buf[0] = 0;
    for (int i = 0; i < len && i < 16; i++)
        p += snprintf(buf + p, 8, "%s%02x", i ? ":" : "", m[i]);
    return buf;
}

/* inet_ntoa shares one static buffer, so a printf with several addresses
 * would print the last one five times. */
static const char *ip_str(uint32_t ip)
{
    static char bufs[6][INET_ADDRSTRLEN];
    static int slot;
    char *b = bufs[slot];
    slot = (slot + 1) % 6;
    return inet_ntop(AF_INET, &ip, b, INET_ADDRSTRLEN);
}

static uint32_t now_secs(void) { return (uint32_t)(time(NULL) - start_time); }

/* Return the IP for this client, allocating one if needed. 0 on failure. */
static uint32_t lease_for(const uint8_t *mac, int maclen)
{
    uint32_t now = now_secs();
    for (int i = 0; i < MAX_LEASES; i++)
        if (leases[i].used && leases[i].maclen == maclen && !memcmp(leases[i].mac, mac, maclen)) {
            if ((int32_t)(leases[i].expiry - now) > 0)
                return leases[i].ip;
            leases[i].used = 0;
        }
    /* allocate the first free address in range */
    unsigned n = ip_count(range_start, range_end);
    for (unsigned off = 0; off < n; off++) {
        uint32_t ip = ip_at(range_start, off);
        if (ip == server_ip || ip == router_ip) continue;
        int taken = 0;
        for (int i = 0; i < MAX_LEASES; i++)
            if (leases[i].used && leases[i].ip == ip && (int32_t)(leases[i].expiry - now) > 0) {
                taken = 1;
                break;
            }
        if (taken) continue;
        for (int i = 0; i < MAX_LEASES; i++)
            if (!leases[i].used) {
                leases[i].used = 1;
                leases[i].ip = ip;
                leases[i].maclen = maclen > 16 ? 16 : maclen;
                memset(leases[i].mac, 0, sizeof leases[i].mac);
                memcpy(leases[i].mac, mac, leases[i].maclen);
                leases[i].expiry = now + lease_secs;
                return ip;
            }
        return 0;
    }
    return 0;
}

static void lease_release(const uint8_t *mac, int maclen, uint32_t ip)
{
    for (int i = 0; i < MAX_LEASES; i++)
        if (leases[i].used && leases[i].ip == ip &&
            leases[i].maclen == maclen && !memcmp(leases[i].mac, mac, maclen)) {
            leases[i].used = 0;
            return;
        }
}

static int in_range(uint32_t ip)
{
    uint32_t x = ntohl(ip);
    return x >= ntohl(range_start) && x <= ntohl(range_end);
}

static void ensure_broadcast_route(void)
{
    pid_t pid;
    char *argv[] = { (char *)"route", (char *)"add", (char *)"-host",
                     (char *)"255.255.255.255", (char *)"-interface",
                     (char *)g_ifname, NULL };
    posix_spawn_file_actions_t fa;
    posix_spawn_file_actions_init(&fa);
    posix_spawn_file_actions_addopen(&fa, 1, "/dev/null", O_WRONLY, 0);
    posix_spawn_file_actions_addopen(&fa, 2, "/dev/null", O_WRONLY, 0);
    if (posix_spawn(&pid, "/sbin/route", &fa, NULL, argv, environ) == 0) {
        int status = 0;
        waitpid(pid, &status, 0);
    }
    posix_spawn_file_actions_destroy(&fa);
}

static int send_reply(struct dhcp_pkt *r, int pktlen, uint32_t unicast_ip)
{
    struct sockaddr_in to;
    memset(&to, 0, sizeof to);
    to.sin_family = AF_INET;
    to.sin_port = htons(68);
    if (unicast_ip)
        to.sin_addr.s_addr = unicast_ip;
    else
        to.sin_addr.s_addr = htonl(INADDR_BROADCAST);

    ssize_t n = sendto(sock_fd, r, pktlen, 0, (struct sockaddr *)&to, sizeof to);
    if (n < 0 && errno == ENETUNREACH) {
        /* The driver drops routes when the AP link settles; put the
         * limited-broadcast route back and try once more. */
        ensure_broadcast_route();
        n = sendto(sock_fd, r, pktlen, 0, (struct sockaddr *)&to, sizeof to);
    }
    if (n < 0) {
        fprintf(stderr, "sendto: %s\n", strerror(errno));
        return -1;
    }
    return 0;
}

static void handle(struct dhcp_pkt *req, int len)
{
    if (len < (int)(240 + 3)) return;
    if (req->op != 1) return;
    if (ntohl(req->cookie) != 0x63825363) return;

    int optlen = len - 240;
    uint8_t *mt = find_opt(req->opts, optlen, 53, NULL);
    if (!mt) return;
    uint8_t msgtype = mt[0];

    int cidlen = 0;
    uint8_t *cid = find_opt(req->opts, optlen, 61, &cidlen);
    const uint8_t *mac = cid ? cid : req->chaddr;
    int maclen = cid ? cidlen : req->hlen;
    if (maclen <= 0 || maclen > 16) return;

    char mb[64], ib[32];
    mac_str(mac, maclen, mb);

    uint32_t req_ip = 0;
    int rl = 0;
    uint8_t *rp = find_opt(req->opts, optlen, 50, &rl);
    if (rp && rl == 4) memcpy(&req_ip, rp, 4);

    uint32_t sid = 0;
    int sl = 0;
    uint8_t *sp = find_opt(req->opts, optlen, 54, &sl);
    if (sp && sl == 4) memcpy(&sid, sp, 4);

    printf("%s %s %s\n",
           msgtype == 1 ? "DISCOVER" : msgtype == 3 ? "REQUEST" :
           msgtype == 4 ? "DECLINE" : msgtype == 7 ? "RELEASE" :
           msgtype == 8 ? "INFORM" : "OTHER", mb,
           req_ip ? inet_ntop(AF_INET, &req_ip, ib, sizeof ib) : "-");
    fflush(stdout);

    if (msgtype == 7) { /* RELEASE */
        lease_release(mac, maclen, req->ciaddr);
        return;
    }
    if (msgtype == 4) { /* DECLINE: burn the address for a while */
        for (int i = 0; i < MAX_LEASES; i++)
            if (leases[i].used && leases[i].ip == req_ip) leases[i].expiry = now_secs() + 600;
        return;
    }

    uint32_t offer;
    if (msgtype == 3 && req_ip) {
        /* client wants a specific address */
        uint32_t held = lease_for(mac, maclen);
        if (in_range(req_ip) && (req_ip == held || held == 0)) {
            offer = req_ip;
            if (held == 0) {
                /* remember it under this client */
                for (int i = 0; i < MAX_LEASES; i++)
                    if (leases[i].used && leases[i].ip == req_ip && leases[i].maclen == maclen &&
                        !memcmp(leases[i].mac, mac, maclen)) { leases[i].expiry = now_secs() + lease_secs; break; }
            }
        } else if (sid && sid != server_ip) {
            return; /* meant for another server */
        } else {
            offer = 0; /* NAK below */
        }
    } else {
        offer = lease_for(mac, maclen);
    }

    struct dhcp_pkt r;
    memset(&r, 0, sizeof r);
    r.op = 2;
    r.htype = req->htype;
    r.hlen = req->hlen;
    r.xid = req->xid;
    r.flags = req->flags;
    r.siaddr = server_ip;
    memcpy(r.chaddr, req->chaddr, 16);
    r.cookie = htonl(0x63825363);

    int o = 0;
    int max = sizeof r.opts;
    uint32_t lease_time = htonl(lease_secs);
    uint32_t renew = htonl(lease_secs / 2);
    uint32_t rebind = htonl((lease_secs * 7) / 8);
    uint8_t t;

    if (msgtype == 8) { /* INFORM */
        t = 5;
        put_u8(r.opts, &o, max, 53, t);
        put_u32(r.opts, &o, max, 54, server_ip);
        put_u32(r.opts, &o, max, 1, netmask);
        put_u32(r.opts, &o, max, 3, router_ip);
        put_u32(r.opts, &o, max, 6, dns_ip);
        put_u32(r.opts, &o, max, 28, bcast_ip);
        put_u8(r.opts, &o, max, 255, 0);
        send_reply(&r, 240 + o, 0);
        return;
    }

    if (msgtype == 3 && !offer) {
        /* NAK */
        t = 6;
        put_u8(r.opts, &o, max, 53, t);
        put_u32(r.opts, &o, max, 54, server_ip);
        put_u8(r.opts, &o, max, 255, 0);
        printf("  -> NAK\n");
        fflush(stdout);
        send_reply(&r, 240 + o, 0);
        return;
    }

    if (!offer) {
        printf("  -> no free address\n");
        fflush(stdout);
        return;
    }

    r.yiaddr = offer;
    t = (msgtype == 3) ? 5 : 2; /* ACK : OFFER */
    put_u8(r.opts, &o, max, 53, t);
    put_u32(r.opts, &o, max, 54, server_ip);
    put_u32(r.opts, &o, max, 51, lease_time);
    put_u32(r.opts, &o, max, 1, netmask);
    put_u32(r.opts, &o, max, 3, router_ip);
    put_u32(r.opts, &o, max, 6, dns_ip);
    put_u32(r.opts, &o, max, 28, bcast_ip);
    put_u32(r.opts, &o, max, 58, renew);
    put_u32(r.opts, &o, max, 59, rebind);
    put_u8(r.opts, &o, max, 255, 0);

    printf("  -> %s %s\n", t == 5 ? "ACK" : "OFFER",
           inet_ntop(AF_INET, &offer, ib, sizeof ib));
    fflush(stdout);

    /* renewals (ciaddr set) go straight back to the client */
    send_reply(&r, 240 + o, (msgtype == 3 && req->ciaddr) ? req->ciaddr : 0);
}

int main(int argc, char **argv)
{
    const char *ifn = argc > 1 ? argv[1] : "ap1";
    server_ip  = inet_addr(argc > 2 ? argv[2] : "172.20.10.1");
    netmask    = inet_addr(argc > 3 ? argv[3] : "255.255.255.240");
    range_start = inet_addr(argc > 4 ? argv[4] : "172.20.10.2");
    range_end   = inet_addr(argc > 5 ? argv[5] : "172.20.10.14");
    router_ip  = inet_addr(argc > 6 ? argv[6] : "172.20.10.1");
    dns_ip     = inet_addr(argc > 7 ? argv[7] : "172.20.10.1");
    if (argc > 8) lease_secs = (unsigned)strtoul(argv[8], NULL, 0);
    bcast_ip = htonl((ntohl(server_ip) & ntohl(netmask)) | ~ntohl(netmask));

    setvbuf(stdout, NULL, _IOLBF, 0);
    start_time = time(NULL);
    /* No SA_RESTART: the signal must interrupt recvfrom so the loop can end. */
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_signal;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    signal(SIGPIPE, SIG_IGN);

    idx = if_nametoindex(ifn);
    if (!idx) { fprintf(stderr, "no interface %s\n", ifn); return 1; }
    g_ifname = ifn;

    sock_fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (sock_fd < 0) { perror("socket"); return 1; }

    int one = 1;
    setsockopt(sock_fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    setsockopt(sock_fd, SOL_SOCKET, SO_REUSEPORT, &one, sizeof one);
    setsockopt(sock_fd, SOL_SOCKET, SO_BROADCAST, &one, sizeof one);
    if (setsockopt(sock_fd, IPPROTO_IP, IP_BOUND_IF, &idx, sizeof idx) != 0)
        fprintf(stderr, "IP_BOUND_IF: %s\n", strerror(errno));

    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons(67);
    a.sin_addr.s_addr = htonl(INADDR_ANY);
    if (bind(sock_fd, (struct sockaddr *)&a, sizeof a) != 0) {
        perror("bind 67");
        return 1;
    }

    printf("dhcpd_mini on %s: server %s mask %s pool %s-%s router %s lease %us\n",
           ifn, ip_str(server_ip), ip_str(netmask),
           ip_str(range_start), ip_str(range_end),
           ip_str(router_ip), lease_secs);
    fflush(stdout);
    ensure_broadcast_route();

    struct dhcp_pkt req;
    while (running) {
        struct sockaddr_in from;
        socklen_t fl = sizeof from;
        ssize_t n = recvfrom(sock_fd, &req, sizeof req, 0, (struct sockaddr *)&from, &fl);
        if (n < 0) {
            if (errno == EINTR) continue;
            fprintf(stderr, "recvfrom: %s\n", strerror(errno));
            continue;
        }
        handle(&req, (int)n);
    }
    close(sock_fd);
    printf("dhcpd_mini exiting\n");
    return 0;
}
