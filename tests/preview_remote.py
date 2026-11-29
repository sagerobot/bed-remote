"""Serve the phone page on http://127.0.0.1:8799/#pin=123456 for trying the UI.
Keys, mouse and volume are all pretend, and your real config.json is never touched."""
import sys
from http.server import ThreadingHTTPServer
import pathlib
PROJECT = sys.argv[1] if len(sys.argv) > 1 else str(pathlib.Path(__file__).resolve().parent.parent)
sys.path.insert(0, PROJECT)
import remote
remote.press = lambda vk: print("key", vk, flush=True)
def fake_send(inputs):
    for i in inputs:
        print("mouse" if i.type == 0 else "kbd", (i.mi.dx, i.mi.dy, i.mi.dwFlags) if i.type == 0 else (i.ki.wVk, i.ki.wScan, i.ki.dwFlags), flush=True)
remote._send = fake_send
# Pretend volume: never touch the real speakers.
FAKE_VOL = {"level": 42, "muted": False}
def fake_set_volume(level):
    FAKE_VOL.update(level=level, muted=FAKE_VOL["muted"] and level == 0); print("volume", level, flush=True)
remote.set_volume = fake_set_volume
remote.get_volume = lambda: dict(FAKE_VOL)
remote.PIN = "123456"
import pathlib, tempfile
remote.CONFIG = pathlib.Path(tempfile.mkdtemp()) / "config.json"  # never touch the real settings
ThreadingHTTPServer(("127.0.0.1", 8799), remote.Handler).serve_forever()
