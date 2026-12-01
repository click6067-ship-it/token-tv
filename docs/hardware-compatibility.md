# Hardware compatibility

Only what has been checked on a real clock is listed as verified. Everything else is unknown,
not "probably fine".

## Buying a clock

- **What to look for:** a 240×240 Wi-Fi desk clock in the GeekMagic SmallTV style whose web page has a photo album
  (photo upload) page. TokenTV draws by uploading pictures there, so that page matters more than the brand.
- **Price:** these usually sell for about US$5–13 on AliExpress, depending on region, shipping and deals. The
  crossed-out "original" price is not a guide; compare the checkout price with shipping. The author's SD_PRO cost
  about US$4 (₩5,650). geekmagic.com, a separate shop, lists the Ultra at about US$20.
- **From the maker:** to buy from GeekMagic itself, use the shop linked from its site [geekmagic.cc](https://geekmagic.cc)
  or the authorized AliExpress stores at the top of its [smalltv-ultra README](https://github.com/GeekMagicClock/smalltv-ultra).
  TokenTV is a community project with no tie to GeekMagic, and these are plain links, not affiliate links. Buying
  there is a choice, not a requirement: the author's own SD_PRO came from an AliExpress discount.
- **Safest picks today:** the cards below, an SD_PRO and a SmallTV-Ultra on `Ultra-V9.0.54`, `Ultra-V9.0.51`, `Ultra-V9.0.40`
  or `9.1.54`.
  SmallTV and SmallTV-Ultra share the same ESP8266 board; the SmallTV Pro is an ESP32 model and is not checked yet.
  Many look-alikes are sold under other names; they may work if the photo album page behaves the same, but nobody
  has checked them. If you try one, please open an issue with what `token-tv start` printed, so it can get a card.

## Verified units

One card per clock checked with TokenTV on real hardware. "Not checked" means nobody has tried it on that unit,
not that it fails. `token-tv start` prints your clock's model and firmware, and says when that pair is not on a
card yet.

### The author's SD_PRO (GeekMagic SmallTV-style, 240×240)

| Field | |
| --- | --- |
| Clock | A SmallTV-style Wi-Fi clock bought on a Korean AliExpress discount (receipt: ₩5,650; prices vary by region) |
| Firmware | Stock, with the **SD_PRO** web UI and a photo album; it reports no version number |
| What TokenTV uses | `/theme/list`, `/photo/list`, `/photo/upload`, photo theme id `2` |
| Still / GIF | Both: still faces and the animated GIF faces (Arcade, Space) |
| Restore | `token-tv run --restore-display` is covered by the fake-clock contract test; a restore on this unit is not recorded |
| Host | Linux |
| Date | 2026-10-02 onwards |
| Evidence | [photo of the running clock](images/real-clock.jpg) |

### SmallTV-Ultra on Ultra-V9.0.54 (#7, @yethihahtwe)

| Field | |
| --- | --- |
| Clock | GeekMagic **SmallTV-Ultra** (`/v.json` reports `SmallTV-Ultra`) |
| Firmware | Stock `Ultra-V9.0.54` |
| What TokenTV uses | `/app.json`, `/album.json`, `/doUpload?dir=/image/`, `/set?img=`, Photo Album theme `3` |
| Still / GIF | Still: the Pixel Retro face (upload HTTP 200, display receipt). Animated: not checked on this unit |
| Restore | Not checked |
| Host | Not reported |
| Date | 2026-10-12 |
| Evidence | Photos, the firmware screen and a display receipt: [#7](https://github.com/click6067-ship-it/token-tv/pull/7#issuecomment-6117957156) |

### A new SmallTV-Ultra with no /app.json yet, on a Raspberry Pi 4 (#10, @okalentiev)

| Field | |
| --- | --- |
| Clock | GeekMagic **SmallTV-Ultra**, new: its theme had never been changed, so `/app.json` answered 404 |
| Firmware | Stock `Ultra-V9.0.54` |
| Still / GIF | Both: Digital (JPEG) and Space (animated GIF, about 208 kB, upload HTTP 200, plays on the clock) |
| Restore | Not checked on the clock; the new-unit backup and restore (no saved theme) ran only against a fake clock |
| Host | Raspberry Pi 4, Debian 13 arm64, Python 3.13, TokenTV 0.2.0 from PyPI as a systemd user service |
| Date | 2026-10-16 |
| Evidence | [#10](https://github.com/click6067-ship-it/token-tv/pull/10) |

### SmallTV-Ultra on the pre-release firmware 9.1.54 (#7, @yethihahtwe)

| Field | |
| --- | --- |
| Clock | The same GeekMagic **SmallTV-Ultra** as the V9.0.54 card, updated |
| Firmware | GeekMagic's pre-release `9.1.54` (the "NEW WEB UI" pre-release) |
| Still / GIF | A TokenTV face shows on the clock (video); which kind is not stated |
| Restore | Not checked |
| Host | Not reported |
| Date | 2026-10-27 |
| Evidence | [video in #7](https://github.com/click6067-ship-it/token-tv/pull/7#issuecomment-6433844118) |

### SmallTV-Ultra on Ultra-V9.0.51 (#13, @sym0nd0)

| Field | |
| --- | --- |
| Clock | GeekMagic **SmallTV-Ultra**, bought on AliExpress |
| Firmware | Stock `Ultra-V9.0.51` |
| Still / GIF | Still: the HUD face (upload HTTP 200, and the picture read back from the clock matched TokenTV's). Arcade (animated) and Claude Code mode were reported working too, without a receipt |
| Restore | Not checked |
| Host | Not reported; TokenTV 0.6.2 |
| Date | 2026-11-19 |
| Evidence | A photo of the clock and the upload receipt: [#13](https://github.com/click6067-ship-it/token-tv/issues/13) |

### SmallTV-Ultra on Ultra-V9.0.40 (#16, @yosser)

| Field | |
| --- | --- |
| Clock | GeekMagic **SmallTV-Ultra** |
| Firmware | Stock `Ultra-V9.0.40` |
| Still / GIF | Reported as working ("works fine"); which faces were tried is not stated |
| Restore | Not checked |
| Host | Not reported |
| Date | 2026-11-26 |
| Evidence | The report itself, with no photo or receipt: [#16](https://github.com/click6067-ship-it/token-tv/issues/16) |

TokenTV never flashes firmware and never deletes your photos. It uploads one picture, switches the
clock to its photo theme, and `token-tv run --restore-display` puts the original theme back.

On the SmallTV-Ultra, TokenTV also turns the album's autoplay off while it is showing. Restoring puts
the theme and autoplay back, but there is no known way to read which photo was selected before, so
TokenTV's picture can stay in the album. Delete `tokentv.jpg` / `tokentv.gif` on the clock's image page
if you want them gone.

The Ultra writes each new image over the one it is playing. TokenTV reads the saved file back and compares
it with the upload before reporting delivery. If the bytes differ, TokenTV retries on a later update. A
partial image can remain visible until that retry. The readback adds one request per changed image.

On the SD_PRO, leave TokenTV's `tokentv*.gif` files alone in the album while TokenTV runs: it switches them
itself, and one turned on by hand can be the next file TokenTV writes while the clock plays it.

The SD_PRO shows each picture of a GIF for as long as the GIF asks, but never shorter than about 142 ms (on the
author's unit: two films at 120 fps of pictures asking 70 ms, and a test GIF holding one picture for 3 s), so
TokenTV times the end of each animation loop by its pictures' times that way, and a change lands as a loop ends. A
unit whose shortest picture is longer or shorter can say so in the config: `"device_frame_ms": 150` (20 to 2000).
The GIF itself stays as it is. On the Ultra, TokenTV times a loop as long as the GIF declares (not measured yet).

A new SmallTV-Ultra has no `/app.json` (it answers 404) until its theme is changed for the first time.
TokenTV then records that there was no saved theme, switches to the Photo Album as usual, and on restore
puts autoplay back but leaves the theme alone. Pick a theme on the clock's settings page afterwards if you
want a different one.

## Not verified

- Other GeekMagic models, SmallTV Pro, and clones that look the same. A similar case is not evidence
  of the same firmware.
- SmallTV-Ultra on firmware other than `Ultra-V9.0.54`, `Ultra-V9.0.51`, `Ultra-V9.0.40` and the pre-release `9.1.54`.
- Restoring the original theme on a real SmallTV-Ultra.
- Firmware without the photo album page or with different photo API paths.
- macOS and Windows hosts.

## Check your own clock before connecting accounts

1. Open the clock's address (shown on its screen) in a browser on the same network.
2. Look for a photo album / photo upload page. Without one, TokenTV cannot draw on it.
3. `npx token-tv demo` needs no clock and no login. `npx token-tv start` then looks for the clock on
   your Wi-Fi, or asks for its address, and checks its form before writing anything.

Tried another model or firmware? Please open a [Hardware compatibility issue](https://github.com/click6067-ship-it/token-tv/issues/new?template=hardware_compatibility.md)
(`.github/ISSUE_TEMPLATE/hardware_compatibility.md`) with the model, the firmware, the faces you tried and
the result: your report becomes the next card. Leave out Wi-Fi names, passwords and public IP addresses.

## What you need besides the clock

A computer that stays on in the same network, with Claude Code, Codex or the Grok CLI signed in, and
Node for `npx` (the launcher brings its own Python if it needs one). The clock only shows the picture;
the computer reads usage and draws it, so while the computer sleeps the clock keeps its last picture.
