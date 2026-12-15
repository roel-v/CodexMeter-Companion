# CodexMeter Companion

Keep your Codex quota, token usage and chat status on a small display beside your
computer. The Windows companion runs in the system tray and sends updates over
USB or Bluetooth LE to a **Waveshare C6**, a **Spotpear Ball**, or both.

<table>
  <tr><th>Waveshare C6</th><th>Spotpear Ball</th></tr>
  <tr>
    <td align="center"><img src="docs/assets/windows-c6/device-photo.jpg" width="340" alt="Waveshare C6 running CodexMeter in a 3D-printed robot case"></td>
    <td align="center"><img src="docs/assets/spotpear-ball/ball-photo.jpg" width="340" alt="Spotpear Ball running CodexMeter on a desk"></td>
  </tr>
  <tr><td colspan="2"><sub>Both displays running CodexMeter. The printed-case photo shows an earlier dashboard; current screens are shown below.</sub></td></tr>
</table>

**[Download the latest release](https://github.com/roel-v/CodexMeter-Companion/releases/latest)** ·
[Setup](README.windows.md) · [Ball guide](docs/spotpear-ball.md) · [Changelog](CHANGELOG.txt)

This is an English Windows fork of
[tomatoeggs/CodexMeter](https://github.com/tomatoeggs/CodexMeter), with firmware
for the two displays shown here. The companion is a single executable: no
installer or separate Python installation is needed.

## Get started

You need Windows 10/11, Codex installed and signed in, a
supported display, and a USB data cable to flash its firmware.

1. Download **CodexMeter.exe** from the [latest release](https://github.com/roel-v/CodexMeter-Companion/releases/latest). For a new display, download its [firmware and flashing instructions](https://github.com/roel-v/CodexMeter-Companion/releases/tag/windows-c6-2026.11.25).
2. Follow the [Waveshare C6 setup](README.windows.md) or
   [Spotpear Ball setup](docs/spotpear-ball.md#build-and-flash) to flash the board.
3. Run the companion, register your display in the control panel and start the
   bridge. You can register both displays in the same app.
4. Enable startup at login if you want it to run whenever you sign in.

| Display | Firmware download | Screen |
| --- | --- | --- |
| Waveshare **ESP32-C6-Touch-AMOLED-2.16(-EN)** | `waveshare-c6-amoled-216-factory.bin` | 480 × 480 AMOLED |
| Spotpear **ESP32-S3 1.28-inch Ball/BOX V2** | `spotpear-ball-v2-factory.bin` | 240 × 240 round LCD |

Use the image for your exact board; these firmwares are not interchangeable.
The release includes flashing instructions and SHA-256 checksums. In Auto mode the companion prefers a USB data connection and falls back to
Bluetooth LE when available. Choose USB only on a PC without Bluetooth. No separate API key is needed, and
Codex credentials stay on the computer.

## What you can see

The **Classic Tasks** dashboard shows your weekly quota remaining, when it resets,
and three chat counts:

- **Running:** chats currently working.
- **Waiting:** chats that need your input or approval.
- **Done:** chats with a completed turn you haven't read yet.

Token details show today's usage and the last seven days, split into uncached
input, cached input and output, with estimated costs at Standard API rates.
Both displays show completion notifications and return to your selected page
afterward. Pages stay where you leave them until you swipe again.

### Waveshare C6

In **Classic Tasks**, swipe left from the dashboard for token details, then left
again for the weekly quota. The quota page shows the percentage remaining in
large type, the reset countdown and the Running, Waiting and Done counts.
One more swipe returns to the dashboard. Swipe right to go back, or tap
**Today** or **7 days** on the token-details page to choose the period.

<table>
  <tr><th>Dashboard</th><th>Token details</th><th>Weekly quota</th></tr>
  <tr>
    <td><img src="docs/assets/windows-c6/classic-tasks.png" width="280" alt="C6 dashboard with token totals, weekly quota, reset countdown and chat counts"></td>
    <td><img src="docs/assets/windows-c6/token-details.png" width="280" alt="C6 token details showing input, cached input, output and estimated API costs"></td>
    <td><img src="docs/assets/windows-c6/weekly-quota.png" width="280" alt="C6 weekly quota showing 58% remaining, a reset in 2 days and 4 hours, 2 running chats, 0 waiting and 7 done"></td>
  </tr>
  <tr><td colspan="3"><sub>Captured from the C6 display. Values are examples from the capture.</sub></td></tr>
</table>

The C6 supports automatic rotation and shows USB or battery status. It also
includes the original themes: Classic, Cyberpunk, Famicom, Animal Crossing,
Gundam, Gargantua, NIXIE RACK, Three Body, WALL-E, WALL-E EARTH and WALL-E BLUEPRINT.

### Spotpear Ball

The Ball uses the same information across three pages: quota and chats, Today,
and 7 days. Swipe left or right, or briefly press BOOT, to move through them.
Swiping past the last page takes you back to the first.

<table>
  <tr><th>Quota and chats</th><th>Today</th><th>7 days</th></tr>
  <tr>
    <td><img src="docs/assets/spotpear-ball/quota-tasks.png" width="240" alt="Ball weekly quota, reset countdown and chat counts"></td>
    <td><img src="docs/assets/spotpear-ball/today.png" width="240" alt="Ball Today token breakdown and estimated API costs"></td>
    <td><img src="docs/assets/spotpear-ball/seven-days.png" width="240" alt="Ball seven-day token breakdown and estimated API costs"></td>
  </tr>
  <tr><td colspan="3"><sub>Captured from the Ball display using test values.</sub></td></tr>
</table>

The Ball has one layout. Brightness and rotation can be set from the companion.
Automatic rotation, battery/USB indicators and audio are not supported on this
board. See the [Ball guide](docs/spotpear-ball.md) for controls and hardware details.

## The Windows companion

Open the tray icon to check the connection or change settings. Closing the
control panel leaves the companion running; choose **Quit CodexMeter** from
the tray menu to stop it. Codex's executable is found automatically, including
after Codex updates.

On Windows, the companion installs the Desktop wrapper automatically for live
**Running** and **Waiting** counts. If Codex Desktop is already open on first
run, quit it after your chats finish and reopen it from Start. Clear **Use Desktop
wrapper for live chat counts** to opt out. The wrapper
finds the bundled CLI again on each launch. **Codex data status / details**
shows whether the companion can read the current version.

For multiple displays, open **Displays** to check each connection and control
supported settings separately. They share the same usage and chat data while
keeping their own page and settings.

<img src="docs/assets/spotpear-ball/mixed-displays.png" width="760" alt="Windows Displays panel with a Waveshare C6 and Spotpear Ball connected">

When the companion hasn't connected yet, or the connection is lost, both displays
show **Waiting for companion app**. They return to your selected page when data
arrives. Manually turning a screen off keeps it off; the Windows lock policy
also still applies.

<p>
  <img src="docs/assets/windows-c6/waiting.png" width="240" alt="C6 waiting screen with CodexMeter title, USB indicator and Waiting for companion app message"><br>
  <sub>The waiting screen on the C6. The Ball shows the message without a power indicator.</sub>
</p>

### Usage and cost estimates

Quota comes from Codex. Token totals come from this computer's local session
logs, so they won't include work done on other computers or cloud-only chats.
Unknown or stale chat counts show `--`.

The dollar amounts estimate what the recorded tokens would cost at Standard API
rates; they are not your subscription bill. A **+** means some usage couldn't be
priced. Open **Tokens / pricing** for the model breakdown and saved pricing history.

The app checks the OpenAI pricing page daily. If it changes, **Review pricing
change** opens an explanation and comparison with the saved rates. A page edit
can trigger this even when prices stay the same. Accepting reviewed rates adds
a dated revision and keeps the earlier history. See the
[pricing guide](docs/token-pricing.md) for how estimates are calculated.

### Updates and privacy

Install [3.12.3.11](https://github.com/roel-v/CodexMeter-Companion/releases/tag/windows-c6-2026.12.15)
or newer manually once. Open **Updates** and choose **Automatic** to verify and
install future signed Windows releases. **Notify only** is the default.
**Disabled** turns off background checks. Firmware updates are always manual.
[How updates and rollback work](README.windows.md#companion-updates).

Usage processing and diagnostics stay on your computer. The release and pricing
checks contact GitHub and OpenAI respectively, without sending chat contents or
usage records. Local logs can contain task summaries, so review them before
sharing. Reading chat status does not mark your chats as read.

## Compatibility and testing

Use the companion and board firmware from the same release when possible. Older
C6 firmware still receives usage data, but may lack newer controls. The app
reports unsupported protocol versions per display. The
[compatibility table](docs/spotpear-ball.md#compatibility-and-validation) covers
the combinations and test results.

Testing covers one C6 and one Ball together, including 20 Bluetooth reconnects
and independent controls. Long-duration and host sleep/resume testing is still
outstanding. More than two physical displays and rotated touch gestures on the
Ball have not been tested. Audio is not implemented, and the C6's static fonts
are limited to English/Latin text. Chat counts depend on Codex's desktop
interface and may need an update if that interface changes.

## About this fork

This fork provides the Windows tray app and standalone packaging, firmware for
the Waveshare C6 and Spotpear Ball, the Classic Tasks layouts, chat counts,
token-cost estimates, pricing history and per-display controls. Local diagnostics
and Bluetooth recovery help troubleshoot connection problems; the app does not
automatically restart itself after a crash.

The quota collection, local token counting, Bluetooth protocol and original
artwork build on [tomatoeggs/CodexMeter](https://github.com/tomatoeggs/CodexMeter).
The original macOS and Waveshare S3 code is retained. The
[original README (Chinese)](README.upstream.md) documents that version, and
[implementation notes](docs/windows-port.md) describe the Windows port.

For source builds, use the [Windows build guide](README.windows.md). The scripts
use D: for builds and caches and E: for retained bundles in the development setup;
see [location configuration](README.windows.md#locations) when building elsewhere.
For contributors, [code structure](docs/architecture.md) explains the display, transport and data-reader boundaries.
The maintained branch is `main`.

Thanks to the upstream authors for the application, firmware and themes.
The [MIT license](LICENSE) and original copyright are retained; see
[NOTICE.md](NOTICE.md) for third-party attribution.

## When Codex readings stop working

Open **Codex data status / details…** in the control panel, or **Codex data status…** from the tray menu.
It shows which readings work and why others are unavailable. CodexMeter warns once when it detects an unsupported
format, or after five minutes of missing readings when the cause is unknown. Closing Codex and computer sleep do
not count as an unexplained outage. A warning clears after fresh data validates twice.

Use **Check for updates…** to open the update dialog. Only the Automatic setting enables installation. **Copy diagnostics** copies
a local report without chat text, account IDs, credentials or personal paths. Opening the warning makes no network
request. A Codex version number alone cannot establish compatibility with undocumented future format changes.

Desktop and firmware 3.12.3.4 add reliable unknown/partial task counts on both display models. Update both firmwares
with this desktop change: older Ball firmware may show zero for unknown counts, and older firmware may reject a null
running count. Device status reports the required upgrade. Other working readings continue independently.
