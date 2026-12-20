# Changelog

Fork of [KyleTeal/ha-halo-collar](https://github.com/KyleTeal/ha-halo-collar). The upstream integration is read-only.

## Unreleased - 2026-12-20
- Tests only: cover the manual feedback commands and buttons, the mobile registration and the wake-up; the write guard now lists every allowed write. No change to the integration.

## 0.1.5 - 2026-12-06
- Wake the collar before every feedback command: request fresh telemetry from Halo (account map with RefreshTelemetry=True), wait up to 12 s for a new collar report, then send. Commands sent to a sleeping collar were accepted by Halo but never played.
- Refuse to send when Halo shows the collar offline.
- Log whether the collar woke, in the warning log and in diagnostics.
- Confirmed on real collars: the Whistle plays, about 3-4 s after the press.

## 0.1.4 - 2026-12-01
- Build the command deadline from Home Assistant's own clock instead of Halo's server time read as UTC.
- Log Halo's clock next to Home Assistant's for comparison.

## 0.1.3 - 2026-12-01
- Register Home Assistant with Halo as a mobile device (POST /account/mobile-data) and send that mobile id with every feedback command. The fallback id was taken by Halo but the collar did nothing.
- Log every feedback answer as a warning.

## 0.1.2 - 2026-12-01
- Manual feedback buttons per pet: Warning, Boundary (Halo FirstTime), Emergency (Escalation) and Whistle (ReturnWhistle).
- Learn Halo's per-pet command number from an "oldcommandnumber" answer and retry once.
- Fence outlines on the geofence sensor's `fences` attribute.

## 0.1.1 - 2026-11-25
- Find collar button (locate tone).
- Fences and beacons switches.

## Upstream (before 0.1.1)
- Upstream release: read-only polling of location and collar state.
