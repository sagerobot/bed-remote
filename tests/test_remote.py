"""Test Bed Remote on localhost only, without touching the real keyboard or mouse."""
import ctypes, http.client, json, sys, threading
from http.server import ThreadingHTTPServer

import pathlib
PROJECT = sys.argv[1] if len(sys.argv) > 1 else str(pathlib.Path(__file__).resolve().parent.parent)
sys.path.insert(0, PROJECT)
import remote

pressed, sent = [], []
remote.press = lambda vk: pressed.append(vk)
remote._send = lambda inputs: sent.append(list(inputs))
remote.PIN = "123456"
import pathlib, tempfile
remote.CONFIG = pathlib.Path(tempfile.mkdtemp()) / "config.json"
remote.LOG = remote.CONFIG.parent / "bed-remote.log"   # never the real log
# Pretend volume, so the tests never touch the real speakers.
FAKE_VOL = {"level": 30, "muted": True}
def fake_set_volume(level):
    FAKE_VOL["level"] = level
    if level > 0: FAKE_VOL["muted"] = False
remote.set_volume = fake_set_volume
remote.get_volume = lambda: dict(FAKE_VOL)
srv = ThreadingHTTPServer(("127.0.0.1", 0), remote.Handler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

conn = http.client.HTTPConnection("127.0.0.1", port)  # one kept-alive connection throughout

def post(path, pin, body=None, raw=None):
    data = raw if raw is not None else json.dumps(body or {}).encode()
    conn.request("POST", path, body=data, headers={"X-PIN": pin, "Content-Type": "application/json"})
    r = conn.getresponse(); r.read()
    return r.status

results = []
def check(name, got, want):
    results.append(got == want)
    print(("PASS" if got == want else "FAIL"), name, "->", got)

check("INPUT struct is the size Windows expects (x64)", ctypes.sizeof(remote.INPUT), 40)
conn.request("GET", "/"); r = conn.getresponse(); r.read()
check("page loads", r.status, 200)
check("other path 404", post("/nope", "123456"), 404)
check("right PIN check (with body, keep-alive)", post("/api/check", "123456"), 200)
check("valid action", post("/api/cmd", "123456", {"action": "next"}), 200)
check("unknown action", post("/api/cmd", "123456", {"action": "shutdown"}), 400)
check("key sent was Down arrow only", pressed, [0x28])

# Mouse
sent.clear()
check("mouse move", post("/api/mouse", "123456", {"dx": 10, "dy": -5}), 200)
mi = sent[-1][0].mi
check("move is relative 10,-5", (sent[-1][0].type, mi.dx, mi.dy, mi.dwFlags), (0, 10, -5, 1))
post("/api/mouse", "123456", {"dx": 99999, "dy": 0})
check("huge move clamped to 600", sent[-1][0].mi.dx, 600)
post("/api/mouse", "123456", {"wheel": -240})
check("scroll down 2 notches", (sent[-1][0].mi.dwFlags, ctypes.c_int32(sent[-1][0].mi.mouseData).value), (0x800, -240))
check("text instead of number", post("/api/mouse", "123456", {"dx": "abc"}), 400)
check("Infinity rejected", post("/api/mouse", "123456", raw=b'{"dx": Infinity}'), 400)
check("true rejected", post("/api/mouse", "123456", {"dx": True}), 400)
sent.clear()
check("left click", post("/api/cmd", "123456", {"action": "click"}), 200)
check("click = down + up", [i.mi.dwFlags for i in sent[-1]], [0x2, 0x4])

# Typing
sent.clear()
check("type", post("/api/type", "123456", {"text": "hi\n", "backspaces": 2}), 200)
ins = sent[-1]
check("2 backspaces + h + i + Enter = 10 events", len(ins), 10)
check("unicode chars", [chr(i.ki.wScan) for i in ins[4:8:2]], ["h", "i"])
check("newline becomes Enter", ins[8].ki.wVk, 0x0D)
sent.clear()
post("/api/type", "123456", {"text": "😀"})
check("emoji sent as 2 UTF-16 units (4 events)", len(sent[-1]), 4)
check("control chars dropped", (sent.clear(), post("/api/type", "123456", {"text": "\x1b\x07"}), len(sent[-1]))[2], 0)
check("too long text", post("/api/type", "123456", {"text": "x" * 501}), 400)
check("text not a string", post("/api/type", "123456", {"text": 5}), 400)
check("body not an object", post("/api/type", "123456", raw=b"[1]"), 400)

# PIN still guards everything
n = len(sent)
check("mouse without PIN", post("/api/mouse", "", {"dx": 5}), 401)
check("type with wrong PIN", post("/api/type", "000000", {"text": "x"}), 401)
check("nothing sent without PIN", len(sent), n)
check("oversized body refused", post("/api/type", "123456", raw=b"x" * 5000), 413)

conn = http.client.HTTPConnection("127.0.0.1", port)
for i in range(2):
    post("/api/check", "000000")
check("5th wrong PIN still 401", post("/api/check", "000001"), 401)
check("then locked even with right PIN", post("/api/check", "123456"), 429)
check("mouse blocked while locked", post("/api/mouse", "123456", {"dx": 1}), 429)
check("still nothing sent", len(sent), n)

# ---------- Sleep endpoints ----------
conn = http.client.HTTPConnection("127.0.0.1", port)
remote._fails.clear()
def post_json(path, pin, body=None, headers=None):
    h = {"X-PIN": pin, "Content-Type": "application/json"}; h.update(headers or {})
    conn.request("POST", path, body=json.dumps(body or {}).encode(), headers=h)
    r = conn.getresponse(); data = r.read()
    return r.status, (json.loads(data) if data else None)
s, st = post_json("/api/state", "123456")
check("state readable", (s, sorted(st)), (200, sorted(["state","warning_left","timer_left","auto","autoplays","shorts_idle_min","screen_off","helper","upnext","videos_version","autoswipe","swipe_phase","count","test","swipe_starts_in","volume"])))
check("state needs PIN", post_json("/api/state", "")[0], 401)
remote._fails.clear()
s, st = post_json("/api/sleep", "123456", {"minutes": 30})
check("30 min timer set", (s, 1795 <= st["timer_left"] <= 1800), (200, True))
check("negative minutes rejected", post_json("/api/sleep", "123456", {"minutes": -5})[0], 400)
check("autoplays 0 rejected", post_json("/api/sleep", "123456", {"autoplays": 0})[0], 400)
check("auto must be true/false", post_json("/api/sleep", "123456", {"auto": "yes"})[0], 400)
s, st = post_json("/api/sleep", "123456", {"auto": False, "autoplays": 2})
check("auto settings saved", (st["auto"], st["autoplays"], json.loads(remote.CONFIG.read_text())["sleep_autoplays"]), (False, 2, 2))
post_json("/api/sleep", "123456", {"minutes": 0, "auto": True})
check("helper without header refused", post_json("/api/yt", "", {"playing": True})[0], 403)
H = {"X-Bed-Remote-Helper": "1"}
remote.SLEEP.autoswipe = False  # not whatever the real config.json says
check("helper accepted from this PC", post_json("/api/yt", "", {"playing": True}, H), (200, {"cmds": [], "hold": False, "swipe": False, "final": False, "untouched": 0}))
post_json("/api/cmd", "123456", {"action": "nav_shorts"})
check("Shorts button reaches the helper", post_json("/api/yt", "", {"playing": True}, H)[1]["cmds"], [{"do": "nav", "to": "shorts"}])
post_json("/api/cmd", "123456", {"action": "screenoff"})
check("screen off", post_json("/api/state", "123456")[1]["screen_off"], True)
post_json("/api/cmd", "123456", {"action": "screenon"})
check("screen on", post_json("/api/state", "123456")[1]["screen_off"], False)
conn.request("GET", "/bed-remote.user.js"); r = conn.getresponse(); js = r.read().decode()
check("userscript served with port filled in", (r.status, "__PORT__" in js, f"127.0.0.1:{remote.PORT}/api/yt" in js), (200, False, True))

# ---------- Sleep logic ----------
import time
def fresh():
    w = remote.SleepWatch(); shown = []
    w.on_overlay = lambda k, l: shown.append(k); w.shorts_idle_min = 15; w.autoplay_limit = 1; w.auto = True
    return w, shown
w, shown = fresh()
w.helper_report(True, False, False, False)
w.last_activity -= 100
w.helper_report(True, False, True, False)
w.tick()
check("autoplay untouched -> Still watching?", (w.state, shown[-1]), ("warning", "warning"))
w.warning_end = time.monotonic() - 1
w.tick()
check("after countdown -> asleep, black, fade+pause sent", (w.state, shown[-1], w.commands), ("asleep", "black", [{"do": "sleep"}]))
w.activity()
check("phone touch wakes it", (w.state, shown[-1]), ("awake", "none"))
w, shown = fresh()
w.last_activity -= 100
w.helper_report(True, False, True, True)
w.tick()
check("video you clicked is not an autoplay", (w.autoplays, w.state), (0, "awake"))
w, shown = fresh()
w.helper_report(True, False, True, False)
w.tick()
check("video right after a remote touch is not an autoplay", (w.autoplays, w.state), (0, "awake"))
w, shown = fresh()
w.last_activity -= 100
w.helper_report(False, False, True, False)
w.tick()
check("paused video never triggers", w.state, "awake")
w, shown = fresh()
w.autoplay_limit = 2
w.last_activity -= 100
w.helper_report(True, False, True, False); w.tick()
check("limit 2: one autoplay is fine", w.state, "awake")
w.helper_report(True, False, True, False); w.tick()
check("limit 2: second autoplay asks", w.state, "warning")
w, shown = fresh()
w.helper_report(True, True, False, False)
w.last_activity -= 16 * 60
w.tick()
check("Shorts: 15 min without a swipe asks", w.state, "warning")
w, shown = fresh()
w.helper_report(True, True, False, False)
w.last_activity -= 10 * 60
w.tick()
check("Shorts: 10 min is fine", w.state, "awake")
w, shown = fresh()
w.auto = False
w.last_activity -= 100
w.helper_report(True, False, True, False); w.tick()
check("auto off: autoplay ignored", w.state, "awake")
pressed.clear()
w, shown = fresh()
w.set_timer(1); w.timer_end = time.monotonic() - 1; w.tick()
check("timer ends -> asks (no helper needed)", w.state, "warning")
w.warning_end = time.monotonic() - 1; w.tick()
check("no helper: pauses with the media key", (w.state, pressed), ("asleep", [0xB3]))
w, shown = fresh()
w.set_screen(True)
check("Screen off button -> black", shown[-1], "black")
w.activity()
check("phone volume etc. keeps it black", shown[-1], "black")
w.activity(from_pc=True)
check("real PC input turns it back on", shown[-1], "none")

# ---------- Videos drawer ----------
remote.SLEEP = remote.SleepWatch()
vids = [{"id": "abcdefghijk", "title": "  The Most Complete\nGuide to Amphibians ", "channel": "Clint's Reptiles", "duration": "2:33:59"},
        {"id": "bad id!", "title": "nope"},
        {"id": "ABCDEFGHIJK", "title": "", "channel": "x"},
        {"id": "zyxwvutsrqp", "title": "<img src=x onerror=alert(1)>", "duration": "<b>9:99</b>"},
        "junk"]
up = {"id": "abcdefghijk", "title": "Amphibians", "channel": "Clint's Reptiles", "duration": "2:33:59", "left": 8, "paused": False}
s, rep = post_json("/api/yt", "", {"playing": False, "videos": vids, "upnext": up}, H)
check("helper sends list + up next", s, 200)
s, vl = post_json("/api/videos", "123456")
check("only valid videos kept", [v["id"] for v in vl["list"]], ["abcdefghijk", "zyxwvutsrqp"])
check("title whitespace tidied", vl["list"][0]["title"], "The Most Complete Guide to Amphibians")
check("bad duration dropped (title kept as plain text)", (vl["list"][1]["duration"], vl["list"][1]["title"]), ("", "<img src=x onerror=alert(1)>"))
st = post_json("/api/state", "123456")[1]
check("up next reaches the phone", (st["upnext"]["id"], st["upnext"]["left"], st["upnext"]["paused"]), ("abcdefghijk", 8, False))
v1 = st["videos_version"]
post_json("/api/yt", "", {"videos": vids}, H)
check("same list doesn't bump version", post_json("/api/state", "123456")[1]["videos_version"], v1)
post_json("/api/yt", "", {"upnext": None}, H)
check("countdown over -> no up next", post_json("/api/state", "123456")[1]["upnext"], None)
check("play needs a valid id", post_json("/api/cmd", "123456", {"action": "play", "id": "x'; drop"})[0], 400)
post_json("/api/cmd", "123456", {"action": "play", "id": "abcdefghijk"})
post_json("/api/cmd", "123456", {"action": "upnext_cancel"})
check("play + cancel reach the helper", post_json("/api/yt", "", {}, H)[1]["cmds"],
      [{"do": "play", "id": "abcdefghijk"}, {"do": "upnext_cancel"}])
post_json("/api/state", "123456", {"browsing": True})
check("scrolling the list holds autoplay", post_json("/api/yt", "", {}, H)[1]["hold"], True)
post_json("/api/state", "123456", {"browsing": False})
check("back at the top releases it", post_json("/api/yt", "", {}, H)[1]["hold"], False)
post_json("/api/state", "123456", {"browsing": True})
remote.SLEEP.hold_until = time.monotonic() - 1
check("hold lapses if the phone goes quiet", post_json("/api/yt", "", {}, H)[1]["hold"], False)
check("bad upnext ignored", post_json("/api/yt", "", {"upnext": {"id": "short"}}, H)[0], 200)
check("videos not a list rejected", post_json("/api/yt", "", {"videos": {"a": 1}}, H)[0], 400)
big = [{"id": "abcdefghijk", "title": "x" * 140, "channel": "y" * 50, "duration": "1:00"}] * 30
check("30-video list fits", post_json("/api/yt", "", {"videos": big}, H)[0], 200)

# ---------- Shorts loop rule ----------
def loops_case(n, length, touched_at=None):
    w, shown = fresh()
    if touched_at is not None:
        w.helper_report(True, True, False, False, loops=touched_at, loop_len=length); w.activity()
    w.helper_report(True, True, False, False, loops=n, loop_len=length)
    w.last_activity -= 100; w.tick()
    return w.state
check("5s Short: 19 loops is fine", loops_case(19, 5), "awake")
check("5s Short: 20 loops asks", loops_case(20, 5), "warning")
check("60s Short: 2 loops is fine", loops_case(2, 60), "awake")
check("60s Short: 3 loops asks", loops_case(3, 60), "warning")
check("30s Short: 5 loops is fine", loops_case(5, 30), "awake")
check("30s Short: 6 loops asks", loops_case(6, 30), "warning")
check("2-min Short: 3 loops asks", loops_case(3, 120), "warning")
check("loops before your last touch don't count", loops_case(10, 60, touched_at=8), "awake")
w, shown = fresh()
w.helper_report(True, True, False, False, loops=15, loop_len=5); w.activity()
w.helper_report(True, True, False, False, loops=0, loop_len=5)
w.helper_report(True, True, False, False, loops=20, loop_len=5); w.last_activity -= 100; w.tick()
check("new Short starts the count over", w.state, "warning")
check("loops on a regular video ignored", (lambda w: (w[0].helper_report(True, False, False, False, loops=50, loop_len=5), w[0].tick(), w[0].state)[2])(fresh()), "awake")
check("bad loops value rejected", post_json("/api/yt", "", {"loops": "lots"}, H)[0], 400)

# ---------- Auto-scroll Shorts wind-down ----------
def fresh_swipe():
    w = remote.SleepWatch(); shown = []
    w.on_overlay = lambda k, l: shown.append((k, l)); w.auto = True; w.autoswipe = True
    return w, shown
w, shown = fresh_swipe()
r = w.helper_report(True, True, False, False, loops=0, loop_len=20)
check("auto-scroll on: helper told to swipe", (r["swipe"], r["final"]), (True, False))
w.last_activity -= 20 * 60; w.tick()
check("20 min untouched: still just scrolling (no 15-min rule)", (w.state, w.swipe_phase), ("awake", "swiping"))
w.last_activity -= 10 * 60 + 1; w.tick()
check("30 min untouched: countdown starts at 5", (w.swipe_phase, w.count, shown[-1]), ("countdown", 5, ("count", "5")))
for n in (4, 3, 2):
    w.helper_report(True, True, True, False, loops=0, loop_len=20)
    check(f"next auto-scrolled Short shows {n}", shown[-1], ("count", str(n)))
r = w.helper_report(True, True, True, False, loops=0, loop_len=20)
check("Short #5 is the last: shows 1, plays twice (no swipe)", (w.swipe_phase, shown[-1], r["swipe"], r["final"]), ("final", ("count", "1"), False, True))
check("Shorts don't count as autoplays", w.autoplays, 0)
w.helper_report(True, True, False, False, loops=1, loop_len=20); w.tick()
check("after its first play: 'Going to sleep'", (w.state, shown[-1]), ("awake", ("count", "Going to sleep")))
w.helper_report(True, True, False, False, loops=2, loop_len=20); w.tick()
check("after its second play: asleep, black, stop sent", (w.state, shown[-1][0], w.commands), ("asleep", "black", [{"do": "stop"}]))
w.activity()
check("touch afterwards: awake, scrolling again, overlay gone", (w.state, w.swipe_phase, shown[-1][0]), ("awake", "swiping", "none"))
w, shown = fresh_swipe()
w.helper_report(True, True, False, False); w.last_activity -= 31 * 60; w.tick()
w.helper_report(True, True, True, False)
w.activity()
check("touch during the countdown starts the 30 min over", (w.swipe_phase, shown[-1][0]), ("swiping", "none"))
w, shown = fresh_swipe()
w.helper_report(True, True, False, False); w.last_activity -= 31 * 60; w.tick()
w.helper_report(True, True, True, True)
check("swiping yourself also resets it", w.swipe_phase, "swiping")
w, shown = fresh_swipe()
w.helper_report(True, True, False, False); w.last_activity -= 31 * 60; w.tick()
w.helper_report(True, False, True, False); w.tick()
check("leaving Shorts cancels the countdown", (w.swipe_phase, shown[-1][0]), ("swiping", "none"))
w, shown = fresh_swipe()
w.autoswipe = False
w.helper_report(True, True, False, False); w.last_activity -= 16 * 60; w.tick()
check("auto-scroll off: old 15-min Shorts rule still applies", w.state, "warning")
w, shown = fresh_swipe()
w.helper_report(True, True, False, False, loops=20, loop_len=5); w.last_activity -= 100; w.tick()
check("safety net: if swiping ever fails, 20 loops still asks", w.state, "warning")
r = post_json("/api/sleep", "123456", {"autoswipe": True})
check("phone switch turns auto-scroll on (and saves it)", (r[1]["autoswipe"], json.loads(remote.CONFIG.read_text())["shorts_autoswipe"]), (True, True))
check("autoswipe must be true/false", post_json("/api/sleep", "123456", {"autoswipe": 1})[0], 400)
post_json("/api/sleep", "123456", {"autoswipe": False})

# ---------- Test mode ----------
w, shown = fresh_swipe()
w.autoswipe = False
remote.update_config  # (writes go to the temp config)
w.set_test(True)
check("test mode turns auto-scroll on", (w.autoswipe, w.status()["test"]), (True, True))
w.helper_report(True, True, False, False); w.activity()
check("test: wind-down due in ~60 s", 58 <= w.status()["swipe_starts_in"] <= 60, True)
w.last_activity -= 50; w.tick()
check("test: 50 s untouched, still scrolling", w.swipe_phase, "swiping")
w.last_activity -= 11; w.tick()
check("test: after 1 min the countdown starts at 5", (w.swipe_phase, w.count), ("countdown", 5))
for _ in range(4): w.helper_report(True, True, True, False, loops=0, loop_len=10)
w.helper_report(True, True, False, False, loops=2, loop_len=10); w.tick()
check("test run finishes asleep and switches test mode off", (w.state, w.status()["test"]), ("asleep", False))
w.activity(); w.helper_report(True, True, False, False); w.last_activity -= 120; w.tick()
check("after the test, back to 30 minutes", w.swipe_phase, "swiping")
w, shown = fresh_swipe()
w.set_test(True); w.set_test(False)
check("stopping the test goes back to 30 minutes", (w.status()["test"], w._swipe_seconds(time.monotonic())), (False, 1800))
w.set_test(True); w.test_until = time.monotonic() - 1
check("test mode expires by itself", w.status()["test"], False)
check("test must be true/false", post_json("/api/sleep", "123456", {"test": "on"})[0], 400)

# Auto-scroll guard: the helper is told how long nobody has touched anything
w, shown = fresh_swipe()
w.last_activity -= 50
r = w.helper_report(True, True, False, False)
check("guard: untouched seconds sent while auto-scroll runs", 49 <= r["untouched"] <= 51, True)
w.activity(); r = w.helper_report(True, True, False, False)
check("guard: a touch resets untouched", r["untouched"], 0)
w.last_activity -= 50; r = w.helper_report(True, False, False, False)
check("guard: off on regular videos", r["untouched"], 0)
w.autoswipe = False; r = w.helper_report(True, True, False, False)
check("guard: off when auto-scroll is off", r["untouched"], 0)
w.autoswipe = True; w.state = "asleep"; r = w.helper_report(True, True, False, False)
check("guard: off once asleep", r["untouched"], 0)
w.state = "awake"; r = w.helper_report(True, True, False, False, resumed=True)
check("guard: resumed report accepted", "untouched" in r, True)
st, rr = post_json("/api/yt", "", {"playing": True, "short": True, "resumed": True}, H)
check("guard: helper endpoint accepts resumed", st, 200)

# Volume slider
s_, st = post_json("/api/state", "123456", {})
check("state includes the PC volume", st["volume"], {"level": 30, "muted": True})
check("setvol jumps to a level and unmutes", post_json("/api/cmd", "123456", {"action": "setvol", "level": 75}), (200, {"volume": {"level": 75, "muted": False}}))
check("setvol 0 allowed", post_json("/api/cmd", "123456", {"action": "setvol", "level": 0})[1]["volume"]["level"], 0)
for bad in (101, -1, "50", 50.5, True, None):
    check(f"setvol rejects {bad!r}", post_json("/api/cmd", "123456", {"action": "setvol", "level": bad})[0], 400)
check("setvol needs the PIN", post_json("/api/cmd", "000000", {"action": "setvol", "level": 100})[0], 401)
def broken(level): raise OSError("no speakers")
remote.set_volume = broken
check("no speakers -> 503, not a crash", post_json("/api/cmd", "123456", {"action": "setvol", "level": 10})[0], 503)
remote.set_volume = fake_set_volume

# ---------- Typing / using the PC while a Short loops ----------
w, shown = fresh()
w.helper_report(True, True, False, False, loops=25, loop_len=10, short_id="s:aaaaaaaaaaa")
w.last_activity -= 30; w.tick()
check("touched 30 s ago: no question even after 25 loops", w.state, "awake")
w.last_activity -= 70; w.tick()
check("...but after 100 s untouched it asks", w.state, "warning")
# Two YouTube tabs reporting in turn must not undo the reset your typing made
w, shown = fresh()
A, B = "s:aaaaaaaaaaa", "s:bbbbbbbbbbb"
w.helper_report(True, True, False, False, loops=30, loop_len=10, short_id=A)
w.helper_report(True, False, False, False)                                    # tab 2: a regular video
w.helper_report(True, True, False, False, loops=7, loop_len=60, short_id=B)   # tab 3: another Short
w.activity()   # you type
for _ in range(5):
    w.helper_report(True, True, False, False, loops=30, loop_len=10, short_id=A)
    w.helper_report(True, False, False, False)
    w.helper_report(True, True, False, False, loops=7, loop_len=60, short_id=B)
    w.helper_report(True, True, False, False, loops=30, loop_len=10, short_id=A)
w.last_activity -= 100; w.tick()
check("other tabs' reports don't bring back loops from before your touch", (w.state, w.loop_counts[A][1]), ("awake", 0))
w.helper_report(True, True, False, False, loops=50, loop_len=10, short_id=A); w.tick()
check("loops after your touch still count", (w.state, w.loop_counts[A][1]), ("warning", 20))
check("helper sends short_id", post_json("/api/yt", "", {"playing": True, "short": True, "short_id": "s:aaaaaaaaaaa", "loops": 2}, H)[0], 200)
check("odd short_id ignored, not rejected", post_json("/api/yt", "", {"playing": True, "short": True, "short_id": 5}, H)[0], 200)
check("the log records why", "Still watching?" in remote.LOG.read_text(encoding="utf-8"), True)

srv.shutdown()
print("ALL PASS" if all(results) else "SOME FAILED")
