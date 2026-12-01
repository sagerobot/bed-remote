"""Bed Remote: control YouTube on this PC from your phone.

Windows only, Python standard library only. The phone opens a web page served
by this program. Buttons press media/YouTube keys; the touchpad screen moves and
clicks the mouse and types text. Every request needs the PIN.

    python remote.py            start (creates a PIN on first run)
    python remote.py --new-pin  start with a fresh PIN
"""

import ctypes
import hmac
import json
import re
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.json"
PAGE = HERE / "remote.html"
USERSCRIPT = HERE / "bed-remote.user.js"


def read_config():
    try:
        cfg = json.loads(CONFIG.read_text())
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def update_config(**changes):
    cfg = read_config()
    cfg.update(changes)
    CONFIG.write_text(json.dumps(cfg, indent=2))


# To use another port, put e.g. "port": 50000 in config.json (and rerun setup-firewall.ps1).
DEFAULT_PORT = 8765
PORT = int(read_config().get("port", DEFAULT_PORT))

MAX_FAILS = 5          # wrong PINs allowed from one device...
LOCKOUT_SECONDS = 60   # ...before it is locked out for this long

# Action name -> Windows virtual-key code. Nothing outside this list can be sent.
ACTIONS = {
    "next": 0x28,        # Down arrow: next Short
    "prev": 0x26,        # Up arrow: previous Short
    "playpause": 0xB3,   # Media Play/Pause key (works even if the browser isn't focused)
    "volup": 0xAF,       # System volume up
    "voldown": 0xAE,     # System volume down
    "mute": 0xAD,        # System mute
    "back": 0x25,        # Left arrow: back 5 seconds
    "forward": 0x27,     # Right arrow: forward 5 seconds
    "fullscreen": 0x46,  # F: YouTube's fullscreen toggle
    "enter": 0x0D,
    "backspace": 0x08,
}
EXTENDED_KEYS = {0x25, 0x26, 0x27, 0x28, 0xAD, 0xAE, 0xAF, 0xB3}

# Mouse button actions -> (down flag, up flag)
CLICKS = {
    "click": (0x0002, 0x0004),       # left
    "rightclick": (0x0008, 0x0010),  # right
}

KEYEVENTF_EXTENDEDKEY = 0x1
KEYEVENTF_KEYUP = 0x2
KEYEVENTF_UNICODE = 0x4
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_WHEEL = 0x0800
VK_BACK, VK_RETURN = 0x08, 0x0D

MAX_MOVE = 600     # pixels per request
MAX_WHEEL = 1200   # 120 = one scroll notch
MAX_TEXT = 500     # characters per request

PIN = ""
_fails = {}  # ip -> (wrong attempts, locked_until)
_fails_lock = threading.Lock()

# When we last injected a key or mouse event. The tray uses this to tell the
# remote's own input apart from someone actually using the PC.
LAST_INJECTED = 0.0


def press(vk):
    global LAST_INJECTED
    LAST_INJECTED = time.monotonic()
    user32 = ctypes.windll.user32
    scan = user32.MapVirtualKeyW(vk, 0)
    flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_KEYS else 0
    user32.keybd_event(vk, scan, flags, 0)
    user32.keybd_event(vk, scan, flags | KEYEVENTF_KEYUP, 0)



# --- System volume (Windows Core Audio), for the slider that jumps to a level ---

class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    def __init__(self, text):
        import uuid
        u = uuid.UUID(text)
        super().__init__(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))


_CLSID_ENUMERATOR = _GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_ENUMERATOR = _GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_ENDPOINT_VOLUME = _GUID("5CDF2C82-841E-4546-9722-0CF74078229A")
_volume_lock = threading.Lock()


def _com_call(obj, index, *argtypes):
    """Method number `index` of a COM object, as a callable."""
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)
    return lambda *args: proto(vtable[index])(obj, *args)


def _with_endpoint_volume(work):
    """Run work(volume_interface) on the default speakers. Looked up fresh each time,
    so it follows you switching to headphones."""
    ole32 = ctypes.windll.ole32
    with _volume_lock:
        ole32.CoInitializeEx(None, 0)  # this request's thread; harmless if already done
        enum = dev = vol = None
        try:
            enum = ctypes.c_void_p()
            ole32.CoCreateInstance(ctypes.byref(_CLSID_ENUMERATOR), None, 1,  # CLSCTX_INPROC_SERVER
                                   ctypes.byref(_IID_ENUMERATOR), ctypes.byref(enum))
            dev = ctypes.c_void_p()
            # GetDefaultAudioEndpoint(eRender, eMultimedia)
            _com_call(enum, 4, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(0, 1, ctypes.byref(dev))
            vol = ctypes.c_void_p()
            _com_call(dev, 3, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                ctypes.byref(_IID_ENDPOINT_VOLUME), 23, None, ctypes.byref(vol))  # CLSCTX_ALL
            return work(vol)
        finally:
            for obj in (vol, dev, enum):
                if obj:
                    _com_call(obj, 2)()  # Release
            ole32.CoUninitialize()


def get_volume():
    """{'level': 0..100, 'muted': bool}, or None if Windows has no speakers to ask."""
    def work(vol):
        level, muted = ctypes.c_float(), wintypes.BOOL()
        _com_call(vol, 9, ctypes.POINTER(ctypes.c_float))(ctypes.byref(level))   # GetMasterVolumeLevelScalar
        _com_call(vol, 15, ctypes.POINTER(wintypes.BOOL))(ctypes.byref(muted))   # GetMute
        return {"level": round(level.value * 100), "muted": bool(muted.value)}
    try:
        return _with_endpoint_volume(work)
    except OSError:
        return None


def set_volume(level):
    """Set the speakers to level (0..100). Moving it above 0 also unmutes, like Windows does."""
    def work(vol):
        _com_call(vol, 7, ctypes.c_float, ctypes.c_void_p)(level / 100, None)  # SetMasterVolumeLevelScalar
        if level > 0:
            _com_call(vol, 14, wintypes.BOOL, ctypes.c_void_p)(False, None)     # SetMute
    _with_endpoint_volume(work)

# --- Mouse and text input via SendInput ---------------------------------------

from ctypes import wintypes  # noqa: E402


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _mouse(flags, dx=0, dy=0, data=0):
    return INPUT(type=0, mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0))


def _key(vk=0, scan=0, flags=0):
    return INPUT(type=1, ki=KEYBDINPUT(vk, scan, flags, 0, 0))


def _send(inputs):
    global LAST_INJECTED
    LAST_INJECTED = time.monotonic()
    if inputs:
        arr = (INPUT * len(inputs))(*inputs)
        ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def move_mouse(dx, dy, wheel):
    inputs = []
    if dx or dy:
        inputs.append(_mouse(MOUSEEVENTF_MOVE, dx, dy))
    if wheel:
        inputs.append(_mouse(MOUSEEVENTF_WHEEL, data=wheel))
    _send(inputs)


def click(action):
    down, up = CLICKS[action]
    _send([_mouse(down), _mouse(up)])


def type_text(text, backspaces=0):
    inputs = []
    for _ in range(backspaces):
        inputs += [_key(VK_BACK), _key(VK_BACK, flags=KEYEVENTF_KEYUP)]
    for ch in text:
        if ch == "\n":
            inputs += [_key(VK_RETURN), _key(VK_RETURN, flags=KEYEVENTF_KEYUP)]
            continue
        if ch < " " or ch == "\x7f":
            continue  # drop other control characters
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):  # emoji etc. are two UTF-16 units
            code = int.from_bytes(units[i:i + 2], "little")
            inputs += [_key(scan=code, flags=KEYEVENTF_UNICODE),
                       _key(scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
    _send(inputs)


def load_pin(reset):
    cfg = read_config()
    pin = cfg.get("pin")
    if not reset and isinstance(pin, str) and pin.isdigit() and len(pin) >= 6:
        return pin
    pin = f"{secrets.randbelow(10**6):06d}"
    cfg["pin"] = pin
    CONFIG.write_text(json.dumps(cfg, indent=2))
    return pin


def set_pin(reset=False):
    """Load (or with reset=True, replace) the PIN and make it the active one."""
    global PIN
    PIN = load_pin(reset)
    with _fails_lock:
        _fails.clear()
    return PIN


class Server(ThreadingHTTPServer):
    # Python's HTTP server turns this on, but on Windows it lets two programs share
    # one port. Off, a port that's already taken fails loudly instead.
    allow_reuse_address = False


def make_server(port=None):
    """Create the server on all interfaces. Raises OSError if the port is taken."""
    return Server(("0.0.0.0", port or PORT), Handler)


def remote_url(with_pin=False):
    url = f"http://{lan_ip()}:{PORT}/"
    # The part after '#' stays on the phone; browsers never send it to the server.
    return url + f"#pin={PIN}" if with_pin else url


def check_pin(ip, given):
    """Return 'ok', 'bad' or 'locked'."""
    now = time.monotonic()
    with _fails_lock:
        count, locked_until = _fails.get(ip, (0, 0.0))
        if locked_until > now:
            return "locked"
        if hmac.compare_digest(given.encode(), PIN.encode()):
            _fails.pop(ip, None)
            return "ok"
        count += 1
        if count >= MAX_FAILS:
            _fails[ip] = (0, now + LOCKOUT_SECONDS)
            print(f"  ! {ip} entered a wrong PIN {count} times, locked out for {LOCKOUT_SECONDS}s")
        else:
            _fails[ip] = (count, 0.0)
            print(f"  ! wrong PIN from {ip}")
        return "bad"


def _int(value, limit):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TypeError
    return max(-limit, min(limit, int(value)))


# --- Falling-asleep detection --------------------------------------------------

WARN_SECONDS = 120     # "Still watching?" countdown before the screen goes black
AUTOPLAY_GRACE = 10    # a new video this soon after a touch was started by you
HELPER_FRESH = 6       # seconds a YouTube-helper heartbeat counts as live
# One Short looping untouched: ask after 20 loops, or after at least 3 loops that
# add up to 3 minutes (a 60 s Short: 3 loops; a 30 s Short: 6 loops).
SHORT_MAX_LOOPS = 20
SHORT_MIN_LOOPS = 3
SHORT_LOOP_SECONDS = 180
AUTO_MIN_IDLE = 90     # the "fell asleep" rules never fire this soon after any touch (PC or phone)
LOG = HERE / "bed-remote.log"


def log(message):
    """Print a line and keep it in bed-remote.log (the last few hundred lines), so you can see
    afterwards why the screen went dark."""
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {message}"
    print("  " + line[11:])
    try:
        old = LOG.read_text(encoding="utf-8").splitlines()[-299:] if LOG.exists() else []
        LOG.write_text("".join(f"{x}{chr(10)}" for x in old + [line]), encoding="utf-8")
    except OSError:
        pass


# Auto-scroll Shorts: after this long without a touch, count down this many Shorts
# on the ultrawide; the last one plays twice while fading out, then sleep.
AUTOSWIPE_MINUTES = 30
COUNTDOWN_FROM = 5
TEST_MINUTES = 1         # test mode: wind down after 1 minute instead of 30...
TEST_EXPIRES_MIN = 20    # ...and switch test mode off by itself after this long
NAV_PAGES = {"nav_home": "home", "nav_shorts": "shorts", "nav_subs": "subs"}
VIDEO_ID = re.compile(r"[\w-]{11}")
DURATION = re.compile(r"(\d{1,2}:)?\d{1,2}:\d{2}")


def clean_video(v):
    """Keep only the fields we expect from the helper's video list, in safe sizes."""
    if not isinstance(v, dict) or not isinstance(v.get("id"), str) or not VIDEO_ID.fullmatch(v["id"]):
        return None
    title = v.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    channel = v.get("channel") if isinstance(v.get("channel"), str) else ""
    duration = v.get("duration") if isinstance(v.get("duration"), str) else ""
    return {
        "id": v["id"],
        "title": " ".join(title.split())[:150],
        "channel": " ".join(channel.split())[:60],
        "duration": duration if DURATION.fullmatch(duration) else "",
    }


class SleepWatch:
    """Decides when you've probably fallen asleep.

    awake -> warning ("Still watching?", 2 min) -> asleep (fade out, pause, black screen).
    Any touch on the phone or real PC input goes back to awake. The PC itself never sleeps.
    """

    def __init__(self):
        cfg = read_config()
        self.lock = threading.Lock()
        self.auto = bool(cfg.get("sleep_auto", True))
        self.autoplay_limit = int(cfg.get("sleep_autoplays", 1))
        self.shorts_idle_min = int(cfg.get("sleep_shorts_idle_min", 15))
        self.timer_end = None
        self.state = "awake"
        self.warning_end = 0.0
        self.manual_off = False      # "Screen off" button: stays off until "Screen on" or PC input
        self.last_activity = time.monotonic()
        self.autoplays = 0           # videos YouTube started on its own since your last touch
        self.helper = {}
        self.helper_seen = -1e9
        self.commands = []           # waiting for the YouTube helper to pick up
        self.on_overlay = None       # callback(kind, seconds_left); kind: none / warning / black
        self._shown = None
        self.videos = []             # suggestions on the current YouTube page
        self.videos_version = 0
        self.upnext = None           # the helper's own autoplay countdown, if one is running
        self.hold_until = 0.0        # autoplay paused while you scroll the video list
        self.short_loops = 0         # times the current Short has looped (from the helper)
        # Short id -> [loops last reported, loops since your last touch]. Kept per Short so that
        # reports from a second YouTube tab can't undo the count reset your touch made.
        self.loop_counts = {}
        self.loop_id = None
        self.loop_len = 0            # its length in seconds
        self.autoswipe = bool(cfg.get("shorts_autoswipe", False))
        self.swipe_phase = "swiping"  # swiping -> countdown (5..2) -> final (1, plays twice) -> done
        self.count = 0
        self.test_until = 0.0         # test mode (1-minute wind-down) on until this time

    def _helper_live(self, now):
        return now - self.helper_seen < HELPER_FRESH

    def _reset_swipe(self):
        self.swipe_phase = "swiping"
        self.count = 0

    def activity(self, from_pc=False):
        with self.lock:
            self.last_activity = time.monotonic()
            self.autoplays = 0
            for entry in self.loop_counts.values():
                entry[1] = 0
            self.state = "awake"
            self._reset_swipe()
            if from_pc:
                self.manual_off = False
        self._update()

    def set_autoswipe(self, on):
        with self.lock:
            self.autoswipe = on
            self._reset_swipe()
            if not on:
                self.test_until = 0.0
            update_config(shorts_autoswipe=on)
        self._update()

    def set_test(self, on):
        """Test mode: the Shorts wind-down starts 1 minute after your last touch."""
        if on and not self.autoswipe:
            self.set_autoswipe(True)
        with self.lock:
            self.test_until = time.monotonic() + TEST_EXPIRES_MIN * 60 if on else 0.0
            self._reset_swipe()
        self._update()

    def _swipe_seconds(self, now):
        return (TEST_MINUTES if now < self.test_until else AUTOSWIPE_MINUTES) * 60

    def set_timer(self, minutes):
        with self.lock:
            self.timer_end = time.monotonic() + minutes * 60 if minutes else None

    def set_auto(self, auto=None, autoplays=None):
        with self.lock:
            if auto is not None:
                self.auto = auto
            if autoplays is not None:
                self.autoplay_limit = autoplays
            update_config(sleep_auto=self.auto, sleep_autoplays=self.autoplay_limit)

    def set_screen(self, off):
        with self.lock:
            self.manual_off = off
        self._update()

    def queue(self, command):
        with self.lock:
            self.commands = (self.commands + [command])[-10:]

    def browsing(self, on):
        """The phone is (or stopped being) scrolled down the video list.

        While on, autoplay is held. It lapses by itself 6 s after the phone stops
        saying so, in case the phone goes to sleep mid-scroll.
        """
        with self.lock:
            self.hold_until = time.monotonic() + 6 if on else 0.0

    def helper_report(self, playing, short, event_video, gesture, videos=None, upnext=False,
                      loops=0, loop_len=0, resumed=False, short_id=None):
        """Heartbeat from the YouTube helper. Returns the reply for it."""
        if resumed:
            log("A Short stopped by itself during auto-scroll: started it again")
        reply = self._helper_report(playing, short, event_video, gesture, videos, upnext, loops, loop_len,
                                    short_id)
        self._update()  # the Shorts countdown number may have changed
        return reply

    def _helper_report(self, playing, short, event_video, gesture, videos, upnext, loops, loop_len,
                       short_id=None):
        now = time.monotonic()
        with self.lock:
            self.helper = {"playing": playing, "short": short}
            self.helper_seen = now
            if short:
                key = short_id or "?"   # older helpers don't send the id
                entry = self.loop_counts.get(key)
                if entry is None:
                    entry = self.loop_counts[key] = [loops, loops]
                    while len(self.loop_counts) > 8:
                        del self.loop_counts[next(iter(self.loop_counts))]
                elif loops > entry[0]:
                    entry[1] += loops - entry[0]
                entry[0] = loops   # lower = it started over (a new Short, with an older helper)
                self.loop_id = key
            self.short_loops, self.loop_len = loops, loop_len
            if videos is not None and videos != self.videos:
                self.videos = videos
                self.videos_version += 1
            if upnext is not False:
                self.upnext = upnext
            if event_video:
                if gesture:
                    self.last_activity = now
                    self.autoplays = 0
                    self._reset_swipe()
                elif short:
                    # Shorts don't count as autoplays; auto-scroll has its own countdown.
                    if self.swipe_phase == "countdown":
                        self.count -= 1
                        if self.count <= 1:
                            self.count = 1
                            self.swipe_phase = "final"
                            print(f"  {time.strftime('%H:%M:%S')}  Last Short: playing it twice while fading out")
                elif now - self.last_activity > AUTOPLAY_GRACE:
                    self.autoplays += 1
                    print(f"  {time.strftime('%H:%M:%S')}  YouTube autoplayed a video ({self.autoplays} in a row)")
            cmds, self.commands = self.commands, []
            return {
                "cmds": cmds,
                "hold": now < self.hold_until,
                # Auto-scroll: move to the next Short when this one ends...
                "swipe": self.autoswipe and self.state == "awake" and self.swipe_phase in ("swiping", "countdown"),
                # ...except the last one, which plays twice while fading out.
                "final": self.autoswipe and self.swipe_phase == "final",
                # Seconds since anyone touched anything, while auto-scroll is running. The helper
                # restarts a Short that stopped by itself (not one you paused).
                "untouched": (int(now - self.last_activity)
                              if self.autoswipe and self.state == "awake" and short else 0),
            }

    def tick(self):
        """Called once a second."""
        now = time.monotonic()
        pause_with_key = False
        with self.lock:
            live = self._helper_live(now)
            playing = live and self.helper.get("playing")
            on_shorts = live and self.helper.get("short")
            # --- Auto-scroll Shorts wind-down ---
            if self.state == "awake" and self.autoswipe and on_shorts:
                if (self.swipe_phase == "swiping" and playing
                        and now - self.last_activity >= self._swipe_seconds(now)):
                    self.swipe_phase = "countdown"
                    self.count = COUNTDOWN_FROM
                    print(f"  {time.strftime('%H:%M:%S')}  {self._swipe_seconds(now) // 60} min of Shorts untouched: counting down")
                elif self.swipe_phase == "final" and self.short_loops >= 2:
                    self.swipe_phase = "done"
                    self.state = "asleep"
                    self.timer_end = None
                    self.test_until = 0.0  # a test run ends test mode
                    self.commands.append({"do": "stop"})
                    log("Asleep after the last Short: stopping and turning the screen black")
            elif self.state == "awake" and self.swipe_phase != "swiping":
                self._reset_swipe()  # left Shorts, or auto-scroll switched off
            if self.state == "awake":
                reason = None
                if self.timer_end and now >= self.timer_end:
                    reason = "sleep timer ended"
                elif self.auto and playing and now - self.last_activity >= AUTO_MIN_IDLE:
                    entry = self.loop_counts.get(self.loop_id)
                    untouched_loops = entry[1] if entry else 0
                    if self.autoplays >= self.autoplay_limit:
                        reason = f"{self.autoplays} video(s) autoplayed untouched"
                    elif self.helper.get("short") and (
                            untouched_loops >= SHORT_MAX_LOOPS
                            or (untouched_loops >= SHORT_MIN_LOOPS
                                and untouched_loops * self.loop_len >= SHORT_LOOP_SECONDS)):
                        reason = f"the same Short looped {untouched_loops} times"
                    elif (self.helper.get("short") and not self.autoswipe
                          and now - self.last_activity >= self.shorts_idle_min * 60):
                        reason = f"no swipe for {self.shorts_idle_min} min on Shorts"
                if reason:
                    self.state = "warning"
                    self.warning_end = now + WARN_SECONDS
                    log(f"Still watching? ({reason}; last touch {int(now - self.last_activity)} s ago, "
                        f"Short {self.loop_id}, {self.loop_len} s long)")
            elif self.state == "warning" and now >= self.warning_end:
                self.state = "asleep"
                self.timer_end = None
                self.autoplays = 0
                if live:
                    if playing:
                        self.commands.append({"do": "sleep"})  # fade out, then pause
                else:
                    pause_with_key = True  # no helper: best guess is that it's playing
                log("Asleep: pausing and turning the screen black")
        if pause_with_key:
            press(ACTIONS["playpause"])
        self._update()

    def status(self):
        now = time.monotonic()
        with self.lock:
            return {
                "state": self.state,
                "warning_left": max(0, round(self.warning_end - now)) if self.state == "warning" else 0,
                "timer_left": max(0, round(self.timer_end - now)) if self.timer_end else None,
                "auto": self.auto,
                "autoplays": self.autoplay_limit,
                "shorts_idle_min": self.shorts_idle_min,
                "screen_off": self.manual_off or self.state == "asleep",
                "helper": self._helper_live(now),
                "upnext": self.upnext if self._helper_live(now) else None,
                "videos_version": self.videos_version,
                "autoswipe": self.autoswipe,
                "swipe_phase": self.swipe_phase,
                "count": self.count,
                "test": now < self.test_until,
                "swipe_starts_in": (max(0, round(self._swipe_seconds(now) - (now - self.last_activity)))
                                    if self.swipe_phase == "swiping" else 0),
            }

    def video_list(self):
        with self.lock:
            return {"list": self.videos, "version": self.videos_version}

    def _update(self):
        with self.lock:
            if self.state == "asleep" or self.manual_off:
                shown = ("black", 0)
            elif self.state == "warning":
                shown = ("warning", max(0, round(self.warning_end - time.monotonic())))
            elif self.swipe_phase == "countdown":
                shown = ("count", str(self.count))
            elif self.swipe_phase == "final":
                # After the first of its two plays, the number becomes "Going to sleep".
                shown = ("count", "Going to sleep" if self.short_loops >= 1 else "1")
            else:
                shown = ("none", 0)
            changed = shown != self._shown
            self._shown = shown
        if changed and self.on_overlay:
            self.on_overlay(*shown)


SLEEP = SleepWatch()


def start_watch():
    def loop():
        while True:
            try:
                SLEEP.tick()
            except Exception as e:  # never let the watcher die silently
                print("  ! sleep watcher error:", e)
            time.sleep(1)
    threading.Thread(target=loop, daemon=True, name="sleep-watch").start()


class Handler(BaseHTTPRequestHandler):
    server_version = "BedRemote"
    sys_version = ""
    protocol_version = "HTTP/1.1"  # keep-alive: the touchpad sends many small requests
    timeout = 30                   # close idle connections

    def log_message(self, *args):
        pass  # keep the console quiet; we print our own lines

    def reply(self, status, body=b"", content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, status, obj):
        self.reply(status, json.dumps(obj).encode())

    def do_GET(self):
        if self.path == "/" or self.path.startswith("/?"):
            self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/bed-remote.user.js":
            # Opening this in Firefox makes Violentmonkey offer to install it.
            script = USERSCRIPT.read_text(encoding="utf-8").replace("__PORT__", str(PORT))
            self.reply(200, script.encode("utf-8"), "text/javascript; charset=utf-8")
        else:
            self.reply(404, b"")

    def helper_post(self, raw):
        # Only the userscript on this PC may use this. The custom header can't be sent
        # by an ordinary web page without a CORS preflight, which we never approve.
        if self.client_address[0] != "127.0.0.1" or self.headers.get("X-Bed-Remote-Helper") != "1":
            return self.reply_json(403, {"error": "forbidden"})
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise TypeError
            videos = None
            if "videos" in body:
                if not isinstance(body["videos"], list):
                    raise TypeError
                videos = [v for v in map(clean_video, body["videos"][:30]) if v]
            loops = body.get("loops", 0)
            loop_len = body.get("loop_len", 0)
            loops = max(0, _int(loops, 10000)) if loops else 0
            loop_len = max(0, _int(loop_len, 3600)) if loop_len else 0
            upnext = False  # False = not reported this time
            if "upnext" in body:
                upnext = None
                if isinstance(body["upnext"], dict) and clean_video(body["upnext"]):
                    upnext = clean_video(body["upnext"])
                    upnext["left"] = max(0, min(60, _int(body["upnext"].get("left", 0), 60)))
                    upnext["paused"] = body["upnext"].get("paused") is True
            reply = SLEEP.helper_report(
                playing=body.get("playing") is True,
                short=body.get("short") is True,
                event_video=body.get("event") == "video",
                gesture=body.get("gesture") is True,
                videos=videos,
                upnext=upnext,
                loops=loops,
                loop_len=loop_len,
                resumed=body.get("resumed") is True,
                short_id=(body["short_id"] if isinstance(body.get("short_id"), str)
                          and 0 < len(body["short_id"]) <= 40 else None),
            )
        except (ValueError, TypeError, AttributeError, OverflowError):
            return self.reply_json(400, {"error": "bad request"})
        self.reply_json(200, reply)

    def do_POST(self):
        # Always read the whole body first, so the kept-alive connection stays in sync.
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        limit = 65536 if self.path == "/api/yt" else 4096  # the helper sends the video list
        if not 0 <= length <= limit:
            self.close_connection = True
            return self.reply_json(413, {"error": "too large"})
        raw = self.rfile.read(length)

        if self.path == "/api/yt":
            return self.helper_post(raw)
        if self.path not in ("/api/check", "/api/state", "/api/awake", "/api/sleep", "/api/videos",
                             "/api/cmd", "/api/mouse", "/api/type"):
            return self.reply(404, b"")

        result = check_pin(self.client_address[0], self.headers.get("X-PIN", ""))
        if result == "locked":
            return self.reply_json(429, {"error": "locked"})
        if result == "bad":
            return self.reply_json(401, {"error": "bad pin"})

        if self.path == "/api/check":
            return self.reply_json(200, {"ok": True})
        if self.path == "/api/state":
            # The phone says whether you're scrolled down the video list (pauses autoplay).
            try:
                flag = json.loads(raw or b"{}").get("browsing")
                if isinstance(flag, bool):
                    SLEEP.browsing(flag)
            except (ValueError, AttributeError):
                pass
            return self.reply_json(200, dict(SLEEP.status(), volume=get_volume()))
        if self.path == "/api/videos":
            return self.reply_json(200, SLEEP.video_list())

        # Everything else means you're awake and using the remote.
        SLEEP.activity()

        try:
            body = json.loads(raw) if raw else {}
            if not isinstance(body, dict):
                raise TypeError
            if self.path == "/api/awake":
                pass
            elif self.path == "/api/sleep":
                if "minutes" in body:
                    minutes = _int(body["minutes"], 240)
                    if minutes < 0:
                        raise ValueError
                    SLEEP.set_timer(minutes)
                auto = body.get("auto")
                if auto is not None and not isinstance(auto, bool):
                    raise TypeError
                autoplays = body.get("autoplays")
                if autoplays is not None:
                    autoplays = _int(autoplays, 5)
                    if autoplays < 1:
                        raise ValueError
                if auto is not None or autoplays is not None:
                    SLEEP.set_auto(auto, autoplays)
                autoswipe = body.get("autoswipe")
                if autoswipe is not None:
                    if not isinstance(autoswipe, bool):
                        raise TypeError
                    SLEEP.set_autoswipe(autoswipe)
                test = body.get("test")
                if test is not None:
                    if not isinstance(test, bool):
                        raise TypeError
                    SLEEP.set_test(test)
                return self.reply_json(200, SLEEP.status())
            elif self.path == "/api/cmd":
                action = body["action"]
                if action in CLICKS:
                    click(action)
                elif action in NAV_PAGES:
                    SLEEP.queue({"do": "nav", "to": NAV_PAGES[action]})
                elif action == "play":
                    vid = body.get("id")
                    if not isinstance(vid, str) or not VIDEO_ID.fullmatch(vid):
                        raise ValueError
                    SLEEP.queue({"do": "play", "id": vid})
                elif action in ("upnext_cancel", "upnext_play"):
                    SLEEP.queue({"do": action})
                elif action in ("screenoff", "screenon"):
                    SLEEP.set_screen(action == "screenoff")
                elif action == "setvol":
                    level = body.get("level")
                    if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 100:
                        raise ValueError
                    try:
                        set_volume(level)
                    except OSError:
                        return self.reply_json(503, {"error": "no speakers"})
                    return self.reply_json(200, {"volume": get_volume()})
                else:
                    press(ACTIONS[action])
                print(f"  {time.strftime('%H:%M:%S')}  {action}")
            elif self.path == "/api/mouse":
                move_mouse(_int(body.get("dx", 0), MAX_MOVE), _int(body.get("dy", 0), MAX_MOVE),
                           _int(body.get("wheel", 0), MAX_WHEEL))
            else:  # /api/type
                text = body.get("text", "")
                if not isinstance(text, str) or len(text) > MAX_TEXT:
                    raise ValueError
                backspaces = max(0, _int(body.get("backspaces", 0), MAX_TEXT))
                type_text(text, backspaces)
                # Log only how much was typed, never what.
                print(f"  {time.strftime('%H:%M:%S')}  typed {len(text)} chars, {backspaces} backspaces")
        except (ValueError, KeyError, TypeError, OverflowError):
            return self.reply_json(400, {"error": "bad request"})

        self.reply_json(200, {"ok": True})


def lan_ip():
    # Connecting a UDP socket sends no packets; it just picks the outgoing interface.
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def main():
    if sys.platform != "win32":
        sys.exit("Bed Remote only works on Windows.")
    set_pin(reset="--new-pin" in sys.argv)

    server = make_server()
    SLEEP.on_overlay = lambda kind, left: kind != "warning" and print(f"  [screen overlay: {kind}]")
    start_watch()
    print()
    print("  Bed Remote is running (the Still watching? / black screen overlays need the tray version)")
    print(f"  On your phone, open:  {remote_url()}")
    print(f"  PIN:                  {PIN}")
    print()
    print("  Click the YouTube tab once so it has focus. Close this window to stop.")
    print()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
