# iOS 8.4.1 userspace SoftAP for Showcase

> Not used anymore. On iOS 8 the iPad now joins the car's Wi-Fi router instead
> of running its own AP, and `hotspot_ios8.c`, `hotspot_ios8.h` and
> `dhcpd_mini.c` are gone from `source/`, and so is `tools/ap-probe/`. They're
> still in git history (the code last in 33c26fa, the probes in 409c0f1). Kept for the history and the driver findings.

How the iPad mini 1 (`iPad2,5`, armv7, iOS 8.4.1, Wi-Fi-only) is made to run a
CarPlay access point without the stock Personal Hotspot stack.

This documents the bring-up that actually works, the exact ioctl/daemon
sequence, and the failure modes that were hit and fixed along the way. It is
written from the working code in `source/hotspot_ios8.c` and `source/Showcase.m`.

---

## 1. Why the stock path is not usable

On iOS 8 the Personal Hotspot is driven by `wifid`/`misd`. On a Wi-Fi-only iPad
the MIS UI is not exposed and `MobileInternetSharing` does not accept a
configuration the way it does on cellular models. The `MobileWiFi` private
framework can be asked to start an AP, but the driver then applies its own RSN
configuration and there is no way to supply the pre-shared key we want, nor to
keep the BSS alive across app launches.

So the AP is brought up entirely from userspace:

* create a virtual AP interface with an `APPLE80211_IOC_VIRTUAL_IF_CREATE` ioctl,
* put it in host-AP mode with `APPLE80211_IOC_HOST_AP_MODE` (the 480-byte
  `apple80211_ap_mode` structure, PSK pre-computed),
* hand hostapd a 1024-byte config through its launchd socket so it attaches to
  the BSS and applies RSN at link-up,
* configure `172.20.10.1/28` on the interface, add the broadcast route, and run
  our own DHCP server (`dhcpd_mini`).

No kernel patch is involved. Everything goes through the public ioctl surface
plus the existing hostapd launchd job.

---

## 2. Components

| Piece | Location | Role |
|---|---|---|
| `hotspot_ios8.c` | `showcase/source/` | AP bring-up, hostapd config, DHCP spawn, teardown |
| `dhcpd_mini.c` | `showcase/source/` | Minimal DHCP server for `172.20.10.0/28` |
| hostapd | `/usr/libexec/hostapd` | Stock launchd daemon; applies RSN and beacons |
| hostapd socket | `/var/run/hostapd.socket` | Socket-activated config channel |
| hostapd config file | `/var/run/hostapd.conf` | Last config written (also used for the "is it ours?" check) |

Launchd job:

```
Label            com.apple.wifi.hostapd
Program          /usr/libexec/hostapd -l
OnDemand         true
Sockets/Listeners /var/run/hostapd.socket
```

Because the job is socket-activated, **killing hostapd and then connecting to
the socket starts a fresh instance that reads the new config.**

---

## 3. The bring-up sequence that works

`ios8_ap_start(ssid, pass, dhcpd_path, channel)`:

1. **Note whether a BSS was already up.**
   The current code always rebuilds the BSS for a new session (see the note
   at the top of section 8). `was_up` only picks the settle wait in step 3:
   1 s after a session drop, 7 s on a cold start.

2. **Full teardown of any previous BSS.**
   Always call `APPLE80211_IOC_HOST_AP_MODE` with `val=2`, then
   `ifconfig ap1 down`. This runs even when the interface looks down, because
   the driver can still hold a stale BSS that is not visible in `ifconfig`.

3. **Wait for the regulatory reset.**
   Leaving the joined network makes the driver reset its country code
   (`XZ` → real country). An AP created during that window comes up without
   beacons. `sleep(7)` lets the reset finish.

4. **Create the virtual interface.**
   `APPLE80211_IOC_VIRTUAL_IF_CREATE` on `en0` with a 32-byte payload:

   ```
   offset  0: u32 version = 1
   offset 12: u32 role    = 5   (AP)
   offset 16: char name_prefix[16] = "ap"
   ```

   `EEXIST` is treated as success: an earlier session may have already created
   it. `APPLE80211_IOC_VIRTUAL_IF_DELETE` (95) returns `ENOTSUP`, so the
   interface is never deleted; it is reused.

5. **Put the BSS in host-AP mode.**
   `APPLE80211_IOC_HOST_AP_MODE` with `val=1` and a 480-byte
   `apple80211_ap_mode`:

   ```
   +0   u32 version        = 1
   +4   u16 mode           = 2        (AP)
   +6   u16 auth_lower     = 1        (open system)
   +8   u16 auth_upper     = 0x8      (WPA2) when a passphrase is set
   +12  u32 ???            = 1
   +16  u32 channel        = 36
   +20  u32 channel_flags  = 18       (>14) or 10 (<=14)
   +24  u32 ssid_len
   +28  char ssid[32]
   +60  u32 key_version    = 0
   +64  u32 key_len        = 32
   +68  u32 key_cipher     = 5        (TKIP+AES, as wifid's WPA path)
   +72  u16 pad
   +74  u16 pad
   +76  u8  psk[32]        PBKDF2-HMAC-SHA1(pass, ssid, 4096, 32)
   +208 u32 phy_mode       = 1        (AUTO)
   +472 u32 ie_len         = 10       CarPlay IE, see section 12
   +476 u32 ie_ptr
   ```

   If the ioctl fails with "device not configured", retry once after 300 ms;
   the interface name may not be registered yet.

6. **Write the hostapd config.**
   Build a 1024-byte buffer and:
   * write the same text to `/var/run/hostapd.conf` (so `pollAP` can read the
     channel and the idempotency check can compare the SSID),
   * `killall hostapd`,
   * `usleep(200000)`,
   * connect to `/var/run/hostapd.socket` and write the full 1024 bytes.

   Config text:

   ```
   interface=ap1
   ssid=<ssid>
   hw_mode=a|g
   channel=<channel>
   macaddr_acl=0
   auth_algs=1
   wme_enabled=1
   eapol_key_index_workaround=0
   own_ip_addr=127.0.0.1
   wpa=2
   wpa_passphrase=<pass>
   wpa_key_mgmt=WPA-PSK
   wpa_pairwise=CCMP
   wpa_group_rekey=3600
   ```

   The order matters: **IOC25 → killall hostapd → write config.** hostapd only
   reads its config when it starts, and it applies RSN at link-up. Getting the
   order wrong leaves the BSS without a working RSN layer and every 4-way
   handshake times out.

7. **Ensure the network.**
   * `ifconfig ap1 172.20.10.1 netmask 255.255.255.240 up`
   * wait up to 3 s for `IFF_RUNNING` (the driver posts link-up asynchronously
     and drops routes added in between),
   * `route add -host 255.255.255.255 -interface ap1` (retry up to 3 times),
   * `start_dhcpd(dhcpd_path)`.

`ios8_ap_stop()` reverses it: stop DHCP, `IOC25 val=2`, `ifconfig ap1 down`.

---

## 4. DHCP server (`dhcpd_mini`)

Invoked as:

```
dhcpd_mini ap1 172.20.10.1 255.255.255.240 172.20.10.2 172.20.10.14 172.20.10.1 172.20.10.1 3600
```

* server `172.20.10.1`, mask `255.255.255.240`, pool `.2`–`.14`, router and DNS
  `172.20.10.1`, lease 3600 s.
* Replies are broadcast to `255.255.255.255:68` for DISCOVER/REQUEST without
  `ciaddr`; renewals with `ciaddr` are unicast.
* Signal handling uses `sigaction` **without** `SA_RESTART`, so `recvfrom`
  returns `EINTR` and the loop can exit on `SIGTERM`.
* It self-heals the broadcast route: `ensure_broadcast_route()` runs at startup
  and again when `sendto` returns `ENETUNREACH`.

---

## 5. Failure modes hit and how they were fixed

### 5.1 Two DHCP servers on :67

Old instances ignored `SIGTERM` because the handler was installed with
`SA_RESTART`, so `recvfrom` restarted automatically. Two servers then split
DISCOVER/REQUEST between lease tables. Fixed by:

* `sigaction` without `SA_RESTART`,
* `stop_dhcpd()` doing `killall dhcpd_mini`, wait 250 ms, then
  `killall -9 dhcpd_mini`,
* sweeping by name instead of trusting the pidfile (crashes leave it stale).

Verified with `netstat -an | grep '\.67 '`, exactly one `udp4 *.67` line.

### 5.2 Missing `255.255.255.255` route

The driver posts its link-up event a moment after the ioctl, and that event
drops routes added in between. Fixed by waiting for `IFF_RUNNING` before adding
the route, retrying the `route add`, and re-adding on `ENETUNREACH`.

### 5.3 Regulatory-domain race (no beacons)

After `en0` leaves the joined network the driver resets its country
(`XZ` → `AE`/`DE`). An AP created inside that window is up and `RUNNING` but
never beacons. Fixed by `sleep(7)` before creating the AP. The symptom is an
interface that looks healthy in `ifconfig` while no client can see the SSID.

Some boots the driver never learns a country at all and stays on `XZ`
(`HostCountry:0`, no `Country code changed` line), so the phone never sees the
SSID. Fixed 2026-11-02 by pinning it: `ios8_ap_start` sets
`APPLE80211_IOC_COUNTRY_CODE` (51) on `en0` to `AE` before building the AP. The
driver then logs `HostCountry:1, fCurrentHostCountryCode:AE` and the phone
joined 6 s later. `tools/ap-probe/cc_probe.c` sets it by hand.

### 5.4 Rebuilding a live BSS → `wpa_auth (0x80)` / handshake timeout

If the AP is already up and `ios8_ap_start` runs again (app relaunch, session
restart), rebuilding the BSS makes hostapd push RSN onto an interface the
firmware already considers up. The driver rejects it:

```
wpa_auth (0x80) failed, error BCOM Unsupported
```

After that every 4-way handshake times out (deauth reason 15). Fixed by:

* the idempotency check in step 1 (`hostapd_conf_matches` + `ios8_ap_is_up`),
* keeping the AP up across session drops instead of tearing it down
  (`keepHotspotOnStop` in `Showcase.m`; the explicit Stop button still tears it
  down),
* an unconditional full teardown (`IOC25 val=2` + `ifconfig ap1 down`) before
  any actual rebuild, so a stale BSS cannot survive into the new one.

### 5.5 Honeypot auto-rejoin → country flapping

If the home network ("honeypot") is still a saved network, iOS keeps trying to
rejoin it every time the app disassociates. Each attempt resets the country
code (`AE` ↔ `XZ` ↔ `DE`). Under `XZ` channel 36 (5 GHz) is not valid, so the
AP loses its beacons and the phone cannot see the SSID even though `ap1` is up.

**Fix: forget the honeypot network on the iPad** (Settings → Wi-Fi → ⓘ →
Forget This Network) before testing. The app's hold logic cannot fully stop the
system from re-adding a saved profile.

---

## 6. Verification checklist

After launching Showcase:

```sh
# interface up and addressed
ifconfig ap1                      # expect 172.20.10.1/28, UP,RUNNING

# exactly one DHCP listener
netstat -an | grep '\.67 '        # expect one udp4 *.67

# hostapd config is ours
grep '^ssid=\|^channel=' /var/run/hostapd.conf

# hostapd job alive
launchctl list com.apple.wifi.hostapd   # expect PID, LastExitStatus 0

# driver accepted the BSS
dmesg | grep -i 'setHOSTAP_MODE'  # expect "Success, posted link up"

# no RSN rejection
dmesg | grep -c 'wpa_auth (0x80'  # expect 0

# client side
#   phone sees CarPlay-Receiver, associates, completes the 4-way handshake,
#   gets 172.20.10.2 via DHCP, and mDNS on ap1 registers _airplay._tcp and
#   _raop._tcp
```

Logs:

* `/var/mobile/Library/Showcase/logs/app.log`: orchestration, `[HOTSPOT]`,
  `[RADIO]`, `[SESSION]`
* `/var/mobile/Library/Showcase/logs/dhcpd.log`: DISCOVER/OFFER/REQUEST/ACK
* `/var/mobile/Library/Showcase/logs/carplay_services.log`: mDNS/RTSP/AirPlay

Key log lines that mean success:

```
[HOTSPOT] ios8 ap start rc=0 ssid='CarPlay-Receiver'
[MDNS] transport interface ap1 (if=5, requested)
[MDNS] _airplay._tcp registered
```

Key log lines that mean the AP was reused instead of rebuilt:

```
[HOTSPOT] keeping the AP up after the session dropped
```

---

## 7. Diagnostics cheat sheet

```sh
# AP state
ifconfig ap1
netstat -an | grep '\.67 '
launchctl list com.apple.wifi.hostapd

# driver events
dmesg | grep -i 'setHOSTAP_MODE\|beacon\|BCN'
dmesg | grep -i 'wpa_auth\|eapol\|rsn'
dmesg | grep -i 'Country code changed'
dmesg | grep -i 'ASSOC_IND\|REASSOC_IND\|DEAUTH_IND'

# hostapd config
od -c /var/run/hostapd.conf

# app logs
grep -a 'HOTSPOT\|RADIO\|SESSION' /var/mobile/Library/Showcase/logs/app.log | tail -40
tail -20 /var/mobile/Library/Showcase/logs/dhcpd.log
```

---

## 8. The "works once after reboot" failure: root cause and fix

> **Superseded.** This section describes the earlier "never rebuild" fix and
> is kept for history. `ios8_ap_start` no longer has the idempotent path: a
> kept-up BSS went stale (the driver kept the departed phone's RSN state and
> the next 4-way handshake timed out), so every new session now tears the BSS
> down and builds a fresh one. `stopFlow` still leaves the AP up after a drop
> ("leaving the AP up for the next rebuild") so the held network stays paused
> until the rebuild. Logged sessions on 2026-10-27 reconnected fine this way.

Symptom: the first CarPlay session after a reboot works; every later session
fails with `WLC_E_DEAUTH_IND` reason 15 (4-way handshake timeout), even though
the phone associates and the AP beacons. No `wpa_auth (0x80)` error is logged,
so this is not the RSN-rejection path. The handshake simply never completes.

What was actually happening, confirmed from `app.log` and `dmesg`:

1. The session drops (phone leaves, screen locks, app backgrounds).
2. `stopFlow` runs and, because it believed the hotspot was Showcase's, called
   `showcase_set_hotspot(NO)` → `ios8_ap_stop()` → `IOC25 val=2` +
   `ifconfig ap1 down`. The AP was destroyed.
3. The auto-restart rebuilt the AP immediately. The rebuilt BSS is the one the
   driver will not accept RSN on (or the rebuild races hostapd's link-up), so
   the next handshake times out.

The fix is to **never rebuild the BSS after the first successful bring-up**:

* `keepHotspotOnStop` (in `Showcase.m`) is set on the session-drop path
  (`ipcHandleConnection` when the state was `StateActive`).
* In `stopFlow`, if `keepAP && ios8_ap_is_up()`, the AP is left running
  (`[HOTSPOT] keeping the AP up after the session dropped`) and
  `HOTSPOT_OWNED_KEY` is kept, so an explicit Stop still tears it down later.
* The auto-restart's `ios8_ap_start` then sees `ios8_ap_is_up()` +
  `hostapd_conf_matches(ssid)` and takes the idempotent path: it only
  re-ensures the address/route/DHCP, never `IOC25 val=1` again.
* A background task is started in `handleBackground` so iOS 8 does not suspend
  the app and break the IPC pipe to `carplay_services` in the first place.

Verified after a clean reboot:

```
[01:54:54] [HOTSPOT] ios8 ap start rc=0 ssid='CarPlay-Receiver'   ← once
[01:55:39] video live #300 ...                                   ← streaming
[01:55:57] [SESSION] iPhone ended the session; waiting for it again
[01:55:57] [HOTSPOT] keeping the AP up after the session dropped  ← kept
[01:55:58] [HOTSPOT] ios8 ap start rc=0 ssid='CarPlay-Receiver'   ← reuse
[01:55:59] AP detected on channel 36; advancing
[01:56:38] video live #600 ...                                   ← resumed
```

with `setHOSTAP_MODE` still at 2 (boot-time teardown + start), `wpa_auth`
errors 0, `DEAUTH_IND` 0, and 3 DHCP ACKs.

### Practical rules that follow from this

* **Forget the home network on the iPad.** A saved network that iOS keeps
  auto-rejoining flaps the country code (`AE`/`XZ`/`DE`) and kills the AP's
  beacons. The app's hold logic cannot reliably override a saved profile.
* **Let the AP live across sessions.** Do not add teardown calls to the
  session-end path. The only place an AP should be torn down is the explicit
  Stop/Close action.
* **A reboot is the only reliable way to clear a BSS the driver has already
  poisoned.** Once a handshake has started timing out, rebuilding in place does
  not recover it; reboot, then let the first bring-up be the one that works.

### Polish applied after the fix above

* **BSSID is no longer `22:00:00:00:00:00`.** `create_ap_interface()` now fills
  the MAC field of the IOC94 payload from `en0`'s hardware address with the
  locally-administered bit set (`ap_bssid()` in `hotspot_ios8.c`). The driver's
  all-zero-ish default is what some supplicants dislike. The BSSID is fixed at
  interface creation, and `APPLE80211_IOC_VIRTUAL_IF_DELETE` (95) returns
  `ENOTSUP`, so the change only takes effect after a reboot.

* **Reconnect no longer plays catch-up on stale frames.** `stopFlow` now sets
  `g_video_needs_resync = 1` and flushes the display layer when a session
  drops, so the next session starts on an IDR instead of presenting frames
  buffered from the old one. This removes the ~2 s latency spike that appeared
  during the first moments of a reconnect. AWDL suppression is unchanged and is
  still applied once the session is active.

---

## 9. Mid-session drops: carplay_services crashing on armv7

Symptom: CarPlay drops out at random, `app.log` says `services disconnected`
then `[SESSION] iPhone ended the session`, and `carplay_services.log` stops
right after a `TEARDOWN` for a single audio stream (usually type 103, the
buffered music stream). It looks like the phone hung up, but it did not.

Cause, from `/var/logs/CrashReporter/carplay_services_*.ips` (5 identical
reports between 2026-10-26 and 2026-10-27):

```
Exception Type:  EXC_BAD_ACCESS (SIGBUS)
Exception Subtype: EXC_ARM_DA_ALIGN
0 stop_audio_receiver   ldrexd r1, r2, [r0]     <- __sync_add_and_fetch(&stream->generation, 1)
1 handle_teardown
```

`__sync_add_and_fetch` on a `uint64_t` compiles to `ldrexd/strexd` on armv7,
which needs 8-byte alignment. The 32-bit ABI only aligns `uint64_t` to 4 inside
a struct, so `carplay_audio_stream_t` was 4 mod 8 in size and every odd entry
of `g_audio_streams[]` (types 101 and 103) had a misaligned `generation`. The
first time the phone tore down one of those streams (music paused, a nav
prompt ended), the helper died. arm64 does not care, which is why iOS 12+ never
hit it.

Fix: `generation` is declared `__attribute__((aligned(8)))`, and the 64-bit
HID counters that also use `__sync_*` are explicitly aligned too.

Note that setuid helpers' crash reports land in `/var/logs/CrashReporter/`
(root), not `/var/mobile/Library/Logs/CrashReporter/`.

### Diagnostics added with the fix

* `app.log` now says how the helper went away after `services disconnected`:
  `carplay_services crashed with signal 10 (Bus error)` versus
  `carplay_services exited with status 0` (the phone really ended it).
* Each helper log keeps the previous run as `<name>.log.prev`, because the
  automatic restart used to wipe the log of the session that dropped.

### Receiver stays awake during a session

Showcase now sets `idleTimerDisabled` while a session runs. Auto-lock (2 min on
this iPad) sleeps the device, sleep powers the Wi-Fi radio off, and that takes
the AP and the session with it. Nobody touches the receiver while music or
navigation plays, so the idle timer does fire in a car.

---

## 10. Building for iOS 8

`build_and_install.sh` targets iOS 12 and compiles on the device. For the iPad
mini use `build_ios8.sh`, which cross-compiles on Linux with theos
(SDK 10.3, `-target armv7-apple-ios8.0`):

```sh
iproxy 2222 22 &
./build_ios8.sh install
```

Install swaps only the four binaries and leaves `Info.plist`, icons and the
`mfi/` identity alone. Two things it handles that bit us:

* `libBTstack.dylib` on the device has armv6 + arm64 slices only. The linker
  rejects it for armv7, so the script links against a generated `.tbd` stub
  with the same exports (versions must be 0, or dyld refuses to load it).
* Binaries are copied to a temp name and `mv`'d into place. Writing over a
  binary that already ran keeps the inode, the kernel's cached code signature
  no longer matches, and the next `posix_spawn` fails with `Bad executable`.

---

## 11. Drops when music pauses: the phone's power save

Symptom: CarPlay drops about 15 s after music is paused or an audio stream
ends. The video stream stalls mid-frame, both directions go silent, and the
control connection times out. After that the phone associates but every 4-way
handshake times out (`DEAUTH_IND reason 15`), across AP rebuilds, a cold start
and even a Wi-Fi power cycle. Only a reboot clears it. This is very likely the
real cause of the "works once after reboot" failure in section 8.

What the kernel log shows (`logs/kernel.log`, see below):

* `IO80211PeerManager::dequeueStackOutputPackets cannot queue packet`, hundreds
  of times: the AP cannot hand frames to the firmware.
* On teardown, `_clearFlushedPacket WARN: Freeing packet marked as FW ... supr=1`.
  `supr` is the Broadcom "suppressed" flag: the firmware held the frame because
  it believed the station was in power save.

Cause: while audio plays the phone keeps its radio awake. When nothing plays it
dozes and asks the AP to buffer its frames. This softAP firmware buffers them
and never releases them. The beacon advertises U-APSD in its WMM IE, and the
driver builds that IE itself: `uapsd_advertisement_enabled=0` in the hostapd
config has no effect.

Fix: keep the phone from dozing. carplay_services, started with
`--keep-peer-awake` (Showcase passes it on iOS 8 only), sends an ICMP echo to
the phone every 50 ms from the moment it connects (`start_peer_keepalive`).
The phone answers each one, so it never enters power save. Every 30 s it logs
`[PEER-AWAKE] sent=N replies=N`, which doubles as a link monitor: replies
stopping means the link died.

Verified 2026-10-28: without it, a pause dropped the session about 17 s later,
every time. With a 50 ms ping running, four pauses and two stream teardowns in
a row kept the session up, with 549 of 550 pings answered per 30 s.

Things that did **not** help and were dropped: turning AWDL suppression off
(the driver already tears AWDL down itself when the softAP starts, and logs
`Tearing down AWDL before bringing up softAP`), setting
`APPLE80211_IOC_POWERSAVE` to 0 on `en0`/`ap1` after the fact, restarting
hostapd, a full AP teardown with a cold start, and a `WiFiManagerClientSetPower`
cycle. AWDL suppression still stays off on iOS 8 since the driver handles it.

Careful with `WiFiManagerClientSetPower(false)`: it persists as
`AllowEnable = 0` in `com.apple.wifi.plist`. If the matching `true` call does
not land, Wi-Fi stays off across a reboot and `ios8_ap_start` fails with
`-82` (`EPWROFF`).

### Kernel log recorder

The iPad's kernel message buffer holds a few dozen lines, so driver events were
always gone by the time anyone looked. `tools/klog/showcase_klog.c` polls dmesg
every second and appends new lines with wall-clock time to
`/var/mobile/Library/Showcase/logs/kernel.log` (rotated at 2 MB). Install:

```sh
# build with the same flags as build_ios8.sh, then on the device:
cp showcase_klog /usr/libexec/ && chmod 755 /usr/libexec/showcase_klog
cp com.rostane.showcase.klog.plist /Library/LaunchDaemons/
launchctl load /Library/LaunchDaemons/com.rostane.showcase.klog.plist
```


## 12. Showing up as a car network instead of a Personal Hotspot

iPhones listed the AP as a Personal Hotspot and turned on Low Data Mode. The
reason is two Apple vendor IEs the driver adds to beacons and probe responses
on its own (`Programming Apple Vendor IE (Capabilities)` and `(BT MAC
address)` in the kernel log):

```
dd .. 00:17:f2 06 01 01 03 01 00 00
dd .. 00:17:f2 06 02 01 06 <iPad BT MAC>
```

`iw dev <if> scan dump` hides vendor IEs. Use `scan dump -u` to see them.

wifid's AP setup (`sub_9C7D4` in iOS 8.4.1 wifid) has two more fields in
`apple80211_ap_mode`:

```
+208  u32 phy_mode   = 1 (AUTO) unless AP_MODE_PHY_MODE is given
+472  u32 ie_len     \  AP_MODE_IE_LIST, or for AP_MODE_CARPLAY the
+476  u32 ie_ptr     /  built-in 10-byte IE below
```

`hotspot_ios8.c` now passes the CarPlay IE:

```
dd 08 00 a0 40 00 00 02 00 20
```

With an IE list set, the driver logs `Programming Apple Device IE (Carplay)`
and skips its own Apple vendor IE. The beacon then only carries the CarPlay IE
and the Broadcom one. The phone still joins and CarPlay runs as before.

The firmware keeps a vendor IE programmed earlier in the same boot, so the
first time you switch over from an older build you need one reboot.

802.11n does not work this way. `phy_mode = 0x12` (11N|11A) is accepted, but
the beacon still has no HT IE and the rates stay 6-54 Mbps.
`APPLE80211_IOC_PHY_MODE` (14) returns `EOPNOTSUPP` on both `en0` and `ap1`.
The softAP stays on 11a, which is plenty for CarPlay (2-4 Mbps).

## 13. Drops on the road: ap1's send queue wedges for the rest of the boot

Symptom (test drives, 2026-11-01/02): every session dies after 1.5 to 5 min
with `[SESSION] iPhone ended the session`. After that the phone associates over
and over but every 4-way handshake times out (`DEAUTH_IND reason 15`) until a
reboot.

What the logs show (07:49 to 07:54 session, `carplay_services.log.prev`):

* video and audio start stalling (3 s gaps, sender reports `lossAvg 0.77`,
  `rttAvg 280`), then about 25 s later every send on ap1 fails with
  `No buffer space available` (ENOBUFS): mDNS, timing, and the PEER-AWAKE
  pings (`sent` stops counting). The control connection times out 50 s later.
* the kernel log has no wlan lines at all during the stall. The phone never
  deauths. The AP just stops transmitting.
* on every rebuild after that, hostapd sends EAPOL message 1 (one `bpfOutput`
  instead of the two a working handshake shows) and it never reaches the air.

Proof, with `tools/ap-probe/ap_probe.c` (brings up a throwaway AP, sends 400
broadcasts out of ap1, pauses 3 s, sends 20 more):

```
after the road drop:  burst ok=375 enobufs=25   after 3 s pause ok=0/20
clean boot (x2):      burst ok=400 enobufs=0    after 3 s pause ok=20/20
```

So the broken state is ap1's output queue: the driver stops pulling from it and
never starts again. `HOST_AP_MODE` off/on and `ifconfig down/up` do not reset
it, and ap1 can't be deleted (`VIRTUAL_IF_DELETE` is `ENOTSUP`), so it lasts
until reboot. This is very likely the same state section 11 hit with the power
save stall. What sets it off on the road is not proven yet.
