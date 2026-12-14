# Arelis (Android)

One sideloaded app. The house serves updates. Scan the **Get the app**
QR on the PC with the camera, install, then scan the pair QR with this
app. This is not a Play Store build, and it is not a second copy of
Arelis.

When the PC is reachable, the first open of the day is a new chat
(orbit), like the PC. Yesterday stays under **chats**. When the house
is away, the phone keeps today's seat. After pair, install the
offline brain (Gemma 4 E2B, ~2.6 GB) so she still talks and can look at
a photo if the PC is down. Wi-Fi is nicer; mobile data is allowed if
you say so. Those words copy back when the house is up.

Google Messages stays your messenger. SMS/RCS grants are **optional**
(Settings → Texts).

## Build / install

From the repo root: `python scripts/build_companion.py`. That stages
`companion/arelis.apk` so Settings → Notify can hand it to the phone.
Release signing reads `ARELIS_ANDROID_KEYSTORE*` from the environment.
Without those you get a debug APK. Never commit a keystore — this repo
is public. `python scripts/generate_android_keystore.py` writes one
outside the tree.

Android Studio still works:

1. Open this folder (Giraffe+ / SDK 34).
2. Sync Gradle, connect the phone, **Run** the `app` configuration.
3. Or: `./gradlew :app:assembleDebug` (Windows: `gradlew.bat`) then
   install `app/build/outputs/apk/debug/app-debug.apk`.
4. **Uninstall** the old `app.arelis.notify` package first. This id is
   `app.arelis`.

JVM tests (no emulator): `./gradlew :app:testDebugUnitTest` from this
folder (`gradlew.bat` on Windows). Pairing, radio auth/routes, URL
strip, inbound queue, Gemma install, ready-file, voice latches, pings.
Not screenshots, not Gemma inference, not the notification listener.

The Gradle wrapper (8.7) lives in `gradle/wrapper/`. CI runs the same
task from `.github/workflows/android-companion.yml`. If
`gradle-wrapper.jar` is missing, that workflow installs Gradle from
`gradle-wrapper.properties` instead of `./gradlew`.

Android 13+ / 15: Play Protect may block a GitHub APK. Install anyway
from this repo, turn Protect back on.

## Configure

1. Reachable LAN to the PC (Wi-Fi or ethernet). The SMS radio also
   starts on cellular; the PC still has to be able to hit the listen
   URL. Arelis running (window, tray, or `--core` with the window open
   so she can think).
2. On the PC: Settings → **Notify**. Scan the QR (or paste the pairing
   text). Pairing is once.
3. Talk. Chat is home. **chats** and **files** are only at the house —
   same history as the PC, plus a new conversation. While the PC is off,
   you stay in the conversation you can already see. Gemma talk copies
   back silently when Arelis is up, including while it is still loading.
   System back goes up one screen. From chat, back leaves the app.
4. Optional **Settings → Texts**: restricted settings, SMS, notification
   access, Battery Unrestricted. Then inbound RCS and SMS-out after
   Allow. Re-pair only from Settings if this is a different PC.

## Notes

- Status is **at the house**, **at the house · remote** (over Tailscale / WireGuard), or **on the phone**. Honest: Gemma can
  talk and look at a photo (plus a read-only mirror of your active facts). She cannot mail, text, or open PC files offline.
- Uses SSE (`/mobile/events`) for instant Allow cards and live updates, typed LiteRT-LM `0.13.1` on Kotlin `2.0.21`, Filament default styling, live tool status, turn cancel (`Stop`), chat search, and Memory fact viewing/editing.
- Arelis pings only for Allow waiting and finished jobs — never for a
  text or an email. Google already did that.
- Do not expose ingest directly to the public internet. Allow TCP 8765 on the PC
  firewall from your LAN or private VPN/Tailscale interface. UDP 18765 (outbound broadcast) lets the phone
  find this PC after DHCP without a new QR.
- Gemma is an install option after pair (~2.6 GB). Wait for Wi-Fi, or
  use mobile data on purpose. Not stuffed in the APK, and not a surprise
  the first time the PC is down.

PC how-to: [docs/notify-inbound.md](../../docs/notify-inbound.md).
