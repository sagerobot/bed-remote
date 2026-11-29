import ctypes, importlib.machinery, importlib.util, os, sys
ctypes.windll.shcore.SetProcessDpiAwareness(1)
import pathlib, tempfile
PROJECT = sys.argv[1] if len(sys.argv) > 1 else str(pathlib.Path(__file__).resolve().parent.parent)
SHOTS = sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp(prefix="bed-remote-shots-")
folder, out = PROJECT, SHOTS
print("screenshots go to", out)
sys.path.insert(0, folder)
loader = importlib.machinery.SourceFileLoader("tray", os.path.join(folder, "tray.pyw"))
spec = importlib.util.spec_from_loader("tray", loader); tray = importlib.util.module_from_spec(spec); loader.exec_module(tray)
u = ctypes.windll.user32
app = tray.TrayApp()
from PIL import ImageGrab
fg_before = u.GetForegroundWindow()
def grab(name):
    app.root.update(); app.root.after(700); app.root.update()
    c = app.counter
    x, y, w, h = c.winfo_rootx(), c.winfo_rooty(), c.winfo_width(), c.winfo_height()
    ImageGrab.grab((x, y, x + w, y + h), all_screens=True).resize((w // 3, h // 3)).save(os.path.join(out, name))
    return (x, y, w, h)
box = grab_box = None
app.show_overlay("count", "3"); box = grab("counter_3.png")
app.show_overlay("count", "Going to sleep"); grab("counter_sleep.png")
fg_after = u.GetForegroundWindow()
hwnd = u.GetParent(app.counter.winfo_id())
ex = u.GetWindowLongW(hwnd, -20)
app.show_overlay("none", 0); app.root.update()
print("counter window (x, y, w, h):", box, "on monitor", tray.overlay_monitor_rect())
print("focus kept on the same window:", fg_before == fg_after)
print("click-through:", bool(ex & 0x20), " no-activate:", bool(ex & 0x8000000))
print("closed:", app.counter is None)
app.root.destroy()
