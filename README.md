# Bed Remote

Control YouTube on your PC from your phone in bed: swipe through Shorts, scrub, change the volume,
use a touchpad and keyboard. A sleep timer notices when you've dozed off, fades the audio out and
turns only the OLED ultrawide black.

![The phone remote and its Videos drawer](docs/images/remote.webp)

## Why

I like to fall asleep to YouTube with the PC on the other side of the room. Getting up to skip a
video, turn the volume down or wake the screen kills the mood, and leaving it all night burns an
OLED ultrawide for no reason. So the PC serves a small web page I open on my phone, and a sleep
timer that works out when I've stopped watching and turns off just the ultrawide.

## How it works

```
phone page --(PIN, home network)--> Bed Remote tray app --> keys, mouse, volume, overlays
                                          ^
Firefox + userscript on youtube.com ------+  (127.0.0.1 only)
```

- **`remote.py`** is a small web server (Python standard library only) on port 8765. It turns
  requests from the phone into media keys, key presses, mouse moves and volume changes, and runs the
  sleep rules and the "Still watching?" and black overlays.
- **`tray.pyw`** puts it in the system tray and shows a QR code that opens the remote on your phone
  already logged in.
- **`remote.html`** is the whole phone page, one HTML file. Add it to your home screen and it opens
  like an app.
- **`bed-remote.user.js`** is an optional userscript (via Violentmonkey in Firefox) that runs only on
  youtube.com. It tells Bed Remote what's playing and what's suggested, and makes the Videos drawer,
  page switching, Up next and Auto-scroll Shorts possible. It talks only to Bed Remote on the same PC.

## Requirements

- Windows, with Python 3 (the server uses only the standard library; the tray needs
  `pystray`, `qrcode` and `pillow` from `requirements.txt`).
- A phone on the same home network (Wi-Fi), on a network Windows calls **Private**.
- For the YouTube helper features: Firefox with Violentmonkey.

![Sleep timer settings, and the "Still watching?" screen](docs/images/sleep-timer.webp)

## One-time setup
1. Open PowerShell **as administrator**, `cd` into this folder, and run `.\setup-firewall.ps1`.
   It offers to mark your home network as Private and opens port 8765 on Private networks only.
   (If PowerShell refuses to run scripts, run
   `powershell -ExecutionPolicy Bypass -File .\setup-firewall.ps1` instead.)
2. If Windows asks whether Python may use networks, tick **Private only** and click Allow.
3. The tray version needs three libraries: `python -m pip install --user -r requirements.txt`
4. **YouTube helper (Firefox):** install **Violentmonkey** from addons.mozilla.org. Then, with
   Bed Remote running, right-click the tray icon > **Install YouTube helper** and click Confirm.
   It runs only on youtube.com and talks only to Bed Remote on this PC (127.0.0.1).
   Violentmonkey picks up new versions from Bed Remote by itself.

5. **Start with Windows (optional):** run `.\setup-autostart.ps1` (no administrator needed).
   Bed Remote then starts by itself when you sign in. `.\setup-autostart.ps1 -Remove` undoes it.

## Every time
1. Double-click **Start Bed Remote.bat** (not needed if it starts with Windows). A red play icon appears in the system tray
   (if you don't see it, click the **^** arrow next to the clock; you can drag it onto the taskbar).
2. Click the tray icon. A QR code appears; scan it with your phone's camera.
   The remote opens already logged in. Add it to your home screen so it opens like an app.
3. Open YouTube on the PC and click the video once, so the browser has keyboard focus.

Right-click the tray icon for **New PIN** (logs out every phone), **Install YouTube helper** and **Quit**.

## The remote
| Phone | Does |
|---|---|
| Swipe up / down on the big area | Next / previous Short (Down / Up arrow) |
| Tap the big area | Play / pause (media key; works even if the browser isn't focused) |
| Double-tap left / right half | Back / forward 5 seconds |
| Right-edge volume strip | Its fill shows the PC volume. Touch or slide anywhere on it and the volume jumps there: top = 100, middle = 50, bottom = 0 |
| Auto-scroll (top bar) | Turns Auto-scroll Shorts on or off (amber = on) |
| Vol − / ⏯ / Vol + | Volume and play/pause; volume repeats while held |
| Home / Shorts / Subs | Switch YouTube page (needs the YouTube helper) |
| Videos | Drawer with the suggestions next to the video (or the Home / Subscriptions grid); tap one to play it |
| Screen off / Screen on | Black out the ultrawide now; audio keeps playing |
| Fullscreen | F key (regular videos; Shorts have no fullscreen) |
| ⋯ | Touchpad and keyboard, Mute, Lock this remote |

### Up next (needs the YouTube helper)
When a video ends and YouTube's autoplay switch is on, the helper cancels YouTube's own countdown
and runs its own, and the **Videos** drawer opens on the phone with a big **Up next** card
(**Cancel** / **Play now**). While you scroll down the list, the countdown is paused; scroll back to
the top and it starts again from 10. If YouTube changes its page and the helper can't find the
countdown, YouTube's normal autoplay simply carries on.

### Auto-scroll Shorts (moon button > Auto-scroll Shorts; needs the YouTube helper)
Each Short plays once, then the helper moves to the next one. After 30 minutes without a touch
(phone, mouse or keyboard), a big dim number appears in the empty space left of the Shorts and
counts down **5, 4, 3, 2, 1**, one per Short. The one showing **1** plays twice while its volume
slowly fades to nothing; after its first play the number changes to **Going to sleep**, and after
the second the video stops and the ultrawide goes black. Its volume is put back for next time.
Any touch at any point starts the 30 minutes over. While auto-scroll is on, the 15-minute
"no swipe" Shorts rule is off; the 20-loop rule stays as a safety net.

### Sleep timer (moon button, top right)
- **Timer:** 15–90 minutes.
- **Notice when I fall asleep** (needs the YouTube helper):
  - A long video you never touch is fine.
  - If YouTube *autoplays* the next video (1, 2 or 3 in a row, you choose) and nobody touched the
    remote, the mouse or the keyboard since, it asks if you're still watching.
  - On Shorts: when one Short has looped 20 times since your last touch, or at least 3 times
    adding up to 3 minutes (a 60 s Short: 3 loops; a 30 s Short: 6). Or after 15 minutes without a swipe
    (change it with `"sleep_shorts_idle_min"` in `config.json`).
- None of these rules fire within 90 seconds of any touch: typing or moving the mouse anywhere on
  the PC (a comment, another window) counts, and so does the remote.
- `bed-remote.log` (next to `remote.py`) records each start and quit, and each time it asked or went dark
  and why. A start with no quit before it means something else closed it.
- **Then:** "Still watching?" covers the ultrawide (and the phone) for 2 minutes. Touch the remote
  or move the mouse to dismiss it. Otherwise the video fades out over 20 seconds and pauses,
  and the ultrawide goes pure black (OLED pixels off). Its volume is put back for next time.
- **The PC never sleeps or locks.** Your other monitors and anything running keep going.
- Touching the phone or moving the mouse brings the screen back.
  After **Screen off**, phone buttons (like volume) keep it black; use **Screen on** or the mouse.
- The overlays go on the main monitor (the ultrawide). To use another, add
  `"screen_off_monitor": "\\\\.\\DISPLAY3"` to `config.json`.

![The Up next card in the Videos drawer, and the touchpad and keyboard](docs/images/up-next-touchpad.webp)

### Touchpad and keyboard (⋯ > Touchpad and keyboard)
- Drag one finger to move the mouse; tap to left-click.
- Drag two fingers to scroll; tap with two fingers to right-click.
- **Left click / Right click** buttons at the bottom.
- Tap **Tap here to type** to bring up your phone's keyboard; text appears on the PC as you type.
  ⌫ and ⏎ send Backspace and Enter (⌫ works even when the box is empty).
- ◀ goes back to the remote.

## Security
- With the touchpad and keyboard, anyone who has the PIN can fully control the PC,
  so treat the PIN like a password and use **New PIN** if someone else saw the QR code.
- Typed text goes over your home network unencrypted. Don't type passwords through it.
- The PC never logs what you type, only how many characters.
- Every request needs the PIN. 5 wrong PINs from one device locks it out for 60 seconds.
- The YouTube helper's connection is accepted only from this PC itself.
- Reachable only on networks Windows calls Private. Never port-forward 8765 on your router.
- New PIN: `python remote.py --new-pin` (phones will be asked for it again).
- Remove the firewall rule: `.\setup-firewall.ps1 -Remove` (as administrator).

## Tests

Run them from the project folder; none of them press real keys, move the real mouse, change the
real volume or touch your `config.json`.

```sh
python tests/test_remote.py      # the main suite: server, PIN, sleep rules, Shorts auto-scroll, volume
python tests/preview_remote.py   # try the phone page at http://127.0.0.1:8799/#pin=123456 (actions are only printed)
```

The screenshot scripts for the tray, overlays and Shorts counter are described in
[tests/README.md](tests/README.md).
