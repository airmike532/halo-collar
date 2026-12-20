# Halo Collar (Skynet fork)

Unofficial Home Assistant integration for a [Halo Collar](https://www.halocollar.com/) account. It signs in with your Halo email and password, polls location and collar state, and (in this fork) can send a few commands to the collar.

This is a fork of [KyleTeal/ha-halo-collar](https://github.com/KyleTeal/ha-halo-collar), version **0.1.5**. The upstream MIT license is kept in [LICENSE](LICENSE). Changes by version are in [CHANGELOG.md](CHANGELOG.md).

This project is not affiliated with, endorsed by, or supported by Halo Collar.

## Credit

- Original integration: [KyleTeal/ha-halo-collar](https://github.com/KyleTeal/ha-halo-collar) (MIT).
- The Halo HTTP API was documented by [sevenlayercookie](https://github.com/sevenlayercookie) in [halo-collar-api](https://github.com/sevenlayercookie/halo-collar-api), an unofficial Python client for the Halo Collar REST and SignalR APIs. The request shapes for the fork's commands (find, fences, beacons, run-instant-correction) come from that client.

## What the upstream integration gives you

One Home Assistant device per pet:

- Device tracker with the collar's last GPS fix, so Home Assistant zones work
- Battery, connection (Wi-Fi, cellular, or offline), current geofence, and last telemetry time
- Fences on, beacons on, walk in progress, and online
- Configuration sync, firmware update status, and a read-only firmware entity
- Recent corrections count from the account map, when Halo attributes them to a pet

Pets without a collar still appear, with their entities unavailable.

## What this fork adds

- **Find collar button** (0.1.1): makes the collar play its locate tone.
- **Fences and beacons switches** (0.1.1): turn the pet's fences or beacons on and off. The collar confirms on a later poll.
- **Manual feedback buttons** (0.1.2), like the Halo app's Send Feedback panel: `button.<pet>_warning`, `_boundary`, `_emergency` and `_whistle` (Halo types Warning, FirstTime, Escalation and ReturnWhistle). What the collar does for each comes from the pet's settings in the Halo app.
- **Fence outlines** (0.1.2) on the `sensor.<pet>_geofence` attribute `fences`, for drawing a yard map.
- **Registers Home Assistant with Halo as a mobile device** (0.1.3) and uses that id on every feedback command, the way the apps do.
- **Command deadline from Home Assistant's own clock** (0.1.4), with Halo's clock logged next to it.
- **Wakes the collar before each feedback command** (0.1.5). Collars sleep between reports. Halo accepts a short-lived command sent to a sleeping collar and answers success, but the collar never plays it. The fork now asks Halo for fresh telemetry (the same call the Halo app makes when it opens), waits up to 12 seconds for a new collar report, then sends. Expect a 3 to 4 second delay per press. It refuses if Halo shows the collar offline.
- Every feedback send is logged as a warning and kept in the diagnostics (type, command number, deadline, whether the collar woke).

Success from Halo means Halo's cloud took the command, not that the collar acted. Depending on the pet's settings in the Halo app, Boundary and Emergency can deliver vibration or static correction. Test on a collar that is off the dog first, and never put these buttons in an automation.

There is still no way to start or stop a walk, edit fences or install firmware.

## Install (by hand, no HACS)

1. Copy `custom_components/halo_collar` into your Home Assistant `/config/custom_components/`.
2. Restart Home Assistant.
3. Settings > Devices & services > Add Integration > Halo Collar, and sign in with your Halo account.

To update, replace the folder and restart. Keep a copy of the old folder until the new one is confirmed working.

The password is sent to `https://auth.halocollar.com` and is not written to the config entry. Home Assistant stores the refresh token. If Halo rejects that token later, Home Assistant asks for the password again.

## Options

- **Update interval:** 60 to 900 seconds. Default 120.
- **Ask the collar for fresh telemetry:** off by default. Each poll then wakes the collar, which costs collar battery. Feedback buttons wake the collar on their own, so leave this off.

## Tests

```
pip install -r requirements_test.txt
pytest
```

Python 3.14. The Halo API is mocked: no test signs in, reaches Halo or sends a command to a collar. The harness is made for Linux.

## Privacy

Diagnostics redact the email, tokens, app instance id, collar serial, and coordinates. Pet names stay so the file is usable. Do not share an unredacted debug log; telemetry can contain a precise location.
