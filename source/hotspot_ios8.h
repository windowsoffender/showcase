#ifndef SHOWCASE_HOTSPOT_IOS8_H
#define SHOWCASE_HOTSPOT_IOS8_H

/* Userspace Personal Hotspot for iOS 8 (iPad2,5 / armv7).
 *
 * iOS 8's misd refuses to start sharing on this device (Errnum 45), and
 * DeviceIdentity / bridge100 do not exist there.  The radio can still host an
 * AP: the driver implements APPLE80211_IOC_VIRTUAL_IF_CREATE (94) with role 5
 * and APPLE80211_IOC_HOST_AP_MODE (25), and hostapd applies the RSN config
 * when it starts from its launchd socket.
 *
 * ios8_ap_start() creates ap1, configures WPA2, writes /var/run/hostapd.conf,
 * restarts hostapd with that config, assigns 172.20.10.1/28, and spawns the
 * bundled dhcpd_mini so clients get a lease.  Returns 0 on success. */

int ios8_ap_is_up(void);
int ios8_ap_start(const char *ssid, const char *pass, const char *dhcpd_path,
                  int channel);
int ios8_ap_stop(void);

#endif
