"""Run the tray app bound to localhost, with fake key presses, and screenshot the QR window."""
import ctypes, importlib.machinery, importlib.util, os, sys
from http.server import ThreadingHTTPServer
ctypes.windll.shcore.SetProcessDpiAwareness(1)
import pathlib, tempfile
PROJECT = sys.argv[1] if len(sys.argv) > 1 else str(pathlib.Path(__file__).resolve().parent.parent)
SHOTS = sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp(prefix="bed-remote-shots-")
folder, out = PROJECT, SHOTS
print("screenshots go to", out)
sys.path.insert(0, folder)
import remote
remote.press = lambda vk: print("pressed", vk, flush=True)
remote.PORT = 8799
remote.lan_ip = lambda: "127.0.0.1"
remote.CONFIG = __import__("pathlib").Path(out) / "test_config.json"
remote.LOG = __import__("pathlib").Path(out) / "test.log"   # never the real log
remote.make_server = lambda port=None: ThreadingHTTPServer(("127.0.0.1", 8799), remote.Handler)
loader = importlib.machinery.SourceFileLoader("tray", os.path.join(folder, "tray.pyw"))
spec = importlib.util.spec_from_loader("tray", loader); tray = importlib.util.module_from_spec(spec); loader.exec_module(tray)

app = tray.TrayApp()
def grab():
    from PIL import ImageGrab
    r = app.root
    r.update()
    x, y = r.winfo_rootx(), r.winfo_rooty()
    ImageGrab.grab((x, y, x + r.winfo_width(), y + r.winfo_height()), all_screens=True).save(os.path.join(out, "qr_window.png"))
    print("PIN", remote.PIN, "URL", remote.remote_url(with_pin=True), flush=True)
def watch():
    if os.path.exists(os.path.join(out, "quit.flag")):
        app.events.put("quit"); return
    app.root.after(300, watch)
app.root.after(2000, lambda: app.events.put("toggle"))
app.root.after(3500, grab)
app.root.after(4000, watch)
app.run()
print("exited cleanly", flush=True)
