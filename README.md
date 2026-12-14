# Showcase on my old iPad mini

This is my fork of [Showcase](https://github.com/amineross/showcase), which turns an old jailbroken iPad into a wireless CarPlay screen. I use it to run CarPlay in my car on an iPad mini 1 (iPad2,5) on iOS 8.4.1. The original needs iOS 12 or newer.

If your iPad is on iOS 12 or newer, get the [original](https://github.com/amineross/showcase). This one won't start CarPlay there without the certificate files below.

What I changed from the original:

- Runs on iOS 8
- The CarPlay certificate and key come from files on the iPad. The original asks Apple for a certificate, and iOS 8 can't do that
- On iOS 8 the iPad and iPhone both join a Wi-Fi router in the car, no Personal Hotspot
- A dashboard to start and stop CarPlay and pick which iPhone connects. Tap with three fingers to bring it up over CarPlay
- It remembers every iPhone that connected and only connects to the one you picked. New iPhones can still pair
- Each car can have its own icon in CarPlay, with 30 brand logos to pick from
- Sound stays in sync with video
- Siri and calls use the iPad's mic. This is new and calls aren't tested much yet
- CarPlay keeps running when you switch to another app

It's based on Beta 5-2, plus the faster Bluetooth start from Beta 5-3. Nothing else from 5-3 is in here yet.

## Setting it up on iOS 8

There's no package for iOS 8, so you need to be ok with building it and copying files over SSH.

1. Put your certificate and key on the iPad as `/var/mobile/Library/Showcase/mfi/certificate.p7b` and `/var/mobile/Library/Showcase/mfi/identity.pk8`. They're not in this repo
2. Run `iproxy 2222 22`, then `./build_ios8.sh install`. It builds on Linux, and the top of the script lists what you need. It only swaps the binaries and car icons, so `Showcase.app` and BTstack have to be on the iPad already
3. Join the car's router in the iPad's Settings > Wi-Fi, then put the same name and password in Showcase under Settings > Car Wi-Fi
4. For Siri and calls, check that Showcase is on in the iPad's Settings > Privacy > Microphone

Anonymous usage reports are still on by default and still go to the original developer, not me. You can turn them off in Settings > Anonymous Usage.

Everything below is the original Showcase readme, so the install steps and packages there are for the original. The build scripts it came with (`build_and_install.sh` and the ones in `packaging/`) don't work in this fork, only `build_ios8.sh` does.

---

# Showcase

## Updates

This repository contains the Showcase source. Install the packaged tweak from the Rostane source in Sileo.

```text
https://aminerostane.com/repo
```

Beta 5-2

- Turns on Prioritize Quality once for everyone, including existing setups. Turn it off in Settings > Display and it stays off.
- Adds a star button on the home screen that links to this repository.
- Adds anonymous usage reporting, on by default. Settings > Anonymous Usage turns it off or turns off single items. See [Anonymous Usage](#anonymous-usage).

Beta 5

- Adds a resolution picker and a 30 or 60 fps choice in Settings > Display. The resolutions follow your screen's shape, like on a Mac.
- Adds Prioritize Quality and Prioritize Performance. Quality streams the largest resolution at 60 fps; Performance is the old Prefer Smooth Video.
- Speaks French, Spanish, Simplified Chinese and Japanese. Showcase follows your device's language, and Settings > Language lets you pick another.
- Ships a separate Showcase for Taurine package for Taurine on iOS 14.

Beta 4-3

- Fixes the false hotspot name warning on iOS 16 and newer.

Beta 4-2

- Reconnects to your iPhone by itself, like a car. Open Showcase and CarPlay comes back without touching the iPhone.
- Starts CarPlay when you open Showcase. You can turn this off in Settings.
- Stops cleanly and waits for your iPhone when it leaves or turns off Wi-Fi.
- Rootless: keeps the Bluetooth pairing after a reboot.
- Relaunching no longer asks for internet, Try Again works, and Showcase retries when the network comes back.
- Opens without the long black screen.
- Warns when the hotspot name doesn't match the device name.

Beta 4

- Starts Personal Hotspot by itself, and asks you to turn it on in Settings when iOS refuses.
- Lets you pick where sound plays by tapping the receiver or the CarPlay sender on the Sound page.
- Shortens the connection steps and drops the small explanation text.
- Returns to CarPlay when you tap anywhere on the dimmed controls screen.
- Removes the 5 GHz hotspot option. The hotspot uses the band iOS chooses.
- Reads every version string from the `VERSION` file.

Showcase turns an older jailbroken Apple device into a software wireless CarPlay receiver. The iPhone pairs through Settings, joins the receiver's hotspot, sends the encrypted CarPlay video stream, and receives touch input from the receiver.

Showcase ships in rootful and rootless package layouts. Both use iOS 12 as the deployment minimum.

## Install

Add the package source in Sileo, Cydia, or Zebra.

```text
https://aminerostane.com/repo
```

Then install `Showcase`.

On Taurine (iOS 14), install `Showcase for Taurine` instead. It starts Bluetooth in the order Taurine needs, waits longer for the controller and adds BTQuiet, which slows Bluetooth clients' reconnects while Showcase owns the controller. It replaces the regular package.

Install guide and protocol write-up

https://aminerostane.com/articles/showcase

## Requirements

| Item | Requirement |
| --- | --- |
| Receiver | Jailbroken iPhone or iPad with Personal Hotspot |
| Tested rootful receiver | iPad Air 1, A1475, iPad4,2, iOS 12.5.8, checkra1n |
| Tested rootless receiver | iPhone 7, iPhone9,3, iOS 15.8.4, Dopamine rootless |
| Runtime packages | Rootful uses `uikittools`; rootless uses `uikittools` and `ldid` |

Sileo, Cydia, and Zebra install runtime packages through normal APT dependency resolution. Manual dependency installation is only needed when sideloading a `.deb` with `dpkg -i`.

The package bundles `BTdaemon`, `libBTstack.dylib`, and the BTstack launch daemon needed for `/tmp/BTstack`. It conflicts with the old `ch.ringwald.btstack` package to avoid file ownership collisions.

## What Works

- Wireless CarPlay discovery over Bluetooth and AirPlay/mDNS.
- BTstack takeover while the receiver runs.
- iAP2 link setup, identification, certificate authentication, Wi-Fi handoff, and EAP session setup.
- AirPlay pair-setup, pair-verify, auth-setup, RTSP control, timing, event channel, and screen stream setup.
- H.264 screen stream decryption with ChaCha20-Poly1305.
- Single-finger touch forwarding over the encrypted event channel.
- Stream sizing derived from the receiver's native aspect ratio, memory, processor count, and decode budget.
- Sender-timeline H.264 presentation with an adaptive jitter budget and stale-frame recovery after transport stalls.
- Stream telemetry for arrival rate, bitrate, frame gaps, presentation delay, and UI enqueue time.
- Receiver audio for navigation, calls, radio, Apple Music, and third-party media apps.
- A named vehicle app with the Showcase icon and a clean CarPlay sidebar.
- Three-finger controls that dim the video and block CarPlay input until you tap to return.
- Persistent controller pairing, CarPlay screen-resource handoff, and fresh-keyframe recovery after backgrounding.
- A Bluetooth compatibility report when BTstack cannot control the receiver hardware.

Showcase embeds Monocypher and LibTomMath for CarPlay cryptography. Users no longer need an OpenSSL package or repository.

## Video Quality

Settings > Display sets the CarPlay stream. Reconnect CarPlay after a change.

- **Resolution** lists sizes that match the screen's aspect ratio, like the scaled resolutions macOS offers, up to 1920 pixels wide and 1080p worth of pixels. **Default** is sized from the receiver's memory and processor count.
- **Frame Rate** is 30 or 60 fps. The default is 60, or 30 on receivers with HSIC Wi-Fi such as the iPad Air, which drop large bursts. About > Wi-Fi Bus shows yours.
- **Prioritize Quality** uses the largest listed resolution at 60 fps.
- **Prioritize Performance** uses about half the default's pixels at 30 fps, which roughly halves what each frame puts on the hotspot. It replaces Prefer Smooth Video and keeps that setting.

Either priority grays out Resolution and Frame Rate; only one can be on. The About page and the `display profile` log line show what Showcase requested. The iPhone still decides the H.264 bitrate.

The sharper stream started with [@edouaz](https://github.com/edouaz) in [#26](https://github.com/amineross/showcase/pull/26), tested on an iPad Air (iPad4,1) on iOS 12.5.7. `tests/test_display_profile.py` compiles the production selector and checks every mode across 576 receiver profiles.

## Anonymous Usage

Showcase reports how many people use it and on what, so I know which devices and jailbreaks to support. Settings > Anonymous Usage lists every item with the value Showcase sends, and turns each one off, or all of them.

| Item | Example |
| --- | --- |
| `id` | `bedab7dc-d7d5-42e8-9ecb-6132d381e320`, a random UUID made on first use. It isn't derived from the device |
| `model` | `iPad4,2` |
| `ios` | `12.5.8` |
| `jailbreak` | `amethyst`, guessed from the jailbreak's marker file, or `unknown` |
| `version` | `1.0~beta5-2` |
| `package` | `rootful`, `rootless` or `taurine` |
| `language` | `fr` |
| `country` | `true` asks the server to store the country Cloudflare sees for the request |

Showcase posts these as JSON to `https://aminerostane.com/api/ping` 10 seconds after launch, only when the items differ from the last report or 30 days have passed. If the request fails, Showcase drops it and tries again next launch; nothing shows on screen.

The endpoint is a Cloudflare Worker, `telemetry/worker.js`, with a D1 database. It keeps one row per `id` with first and last report dates and stores no IP address. An item turned off is cleared from that row on the next report. The app side is `send_anonymous_usage()` in `source/Showcase.m`.

## Languages

Showcase speaks English, French, Spanish, Simplified Chinese and Japanese. It follows the device's preferred languages; Settings > Language picks another one. iOS places and features use Apple's own names in each language.

Translations live in `tools/localization/translations.py`. After changing a string or a translation, run `tools/localization/generate.py` to rewrite `source/Localizations/*.lproj`, then `tests/test_localization.py`.

## Source Layout

```text
source/       app, Bluetooth helper, AirPlay helper, pairing code
btstack-rootless/
              patched BTstack v1.1 iOS daemon source used by the rootless package
source/Localizations/
              generated translations
packaging/    Debian control files, depictions, package scripts
tweak/        BTQuiet, shipped only in the Taurine package
telemetry/    Cloudflare Worker and schema behind anonymous usage
tools/localization/
              translation table and generator
icon/         app icons
```

## Build From Source

`./build_ios8.sh` builds the three binaries on Linux into `build/ios8/`. `./build_ios8.sh install` also copies them to the iPad, see [Setting it up on iOS 8](#setting-it-up-on-ios-8).

To run the tests: `for t in tests/test_*.py; do python3 $t || break; done`. They need `cc` and Python's `cryptography`.

## Logs

```text
/var/mobile/Library/Showcase/logs/app.log
/var/mobile/Library/Showcase/logs/btdaemon.log
/var/mobile/Library/Showcase/logs/carplay_bt.log
/var/mobile/Library/Showcase/logs/carplay_services.log
/var/mobile/Library/Showcase/logs/identity.log
```

Older runs are next to them, ending in `.prev`.

Check logs before posting them in public issues. Logs can include device names, hotspot names, network details, and pairing traces.

## BTstack Rootless Source

The rootless package bundles a patched BTstack daemon. Its source lives in `btstack-rootless/`.

The patch set fixes classic BR/EDR authentication state, incoming RFCOMM cid registration, RFCOMM data routing, and classic-only daemon builds on Procursus SDKs. See `btstack-rootless/README.rootless.md` for the build command.

## License

GPL-3.0-or-later. The pairing code includes work adapted from UxPlay and csrp. Binary packages bundle BTstack runtime files from the historical `ch.ringwald.btstack` jailbreak package by Matthias Ringwald.
