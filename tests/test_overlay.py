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
print("overlay monitor (real):", tray.overlay_monitor_rect())
real = tray.overlay_monitor_rect()
tray.overlay_monitor_rect = lambda: (real[0] + 60, real[1] + 60, 1100, 460)   # small test window
app = tray.TrayApp()
from PIL import ImageGrab
def grab(name):
    app.root.update(); app.root.after(300); app.root.update()
    x, y, w, h = tray.overlay_monitor_rect()
    ImageGrab.grab((x, y, x + w, y + h), all_screens=True).resize((550, 230)).save(os.path.join(out, name))
app.show_overlay("warning", 107); grab("ov_warning.png")
app.show_overlay("black", 0); grab("ov_black.png")
app.show_overlay("none", 0); app.root.update()
print("overlay closed:", app.overlay is None)
app.root.destroy()
