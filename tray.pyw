"""Bed Remote in the system tray.

Click the tray icon to show a QR code. Scan it with your phone's camera to open
the remote, already logged in. Right-click the icon for New PIN and Quit.

Needs: pip install pystray qrcode pillow
"""

import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk
import webbrowser
from ctypes import wintypes
from tkinter import messagebox

import pystray
import qrcode
from PIL import Image, ImageDraw, ImageTk

import remote

BG = "#111214"
PANEL = "#1c1d21"
TEXT = "#ececef"
MUTED = "#8b8d96"
ACCENT = "#ff4d4d"


def make_icon_image(size=64):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 8, size - 2, size - 8), radius=14, fill=ACCENT)
    cx, cy, r = size / 2 + 2, size / 2, size * 0.17
    d.polygon([(cx - r, cy - r * 1.15), (cx - r, cy + r * 1.15), (cx + r * 1.2, cy)], fill="white")
    return img


def work_area():
    """Screen area not covered by the taskbar, as (left, top, right, bottom)."""
    rect = (ctypes.c_long * 4)()
    ctypes.windll.user32.SystemParametersInfoW(0x30, 0, rect, 0)  # SPI_GETWORKAREA
    return tuple(rect)


class _MONITORINFOEX(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]


def overlay_monitor_rect():
    """(x, y, width, height) of the screen that gets the overlays.

    The main (primary) monitor, which is the OLED ultrawide. To use another one, put
    e.g. "screen_off_monitor": "\\\\.\\DISPLAY3" in config.json.
    """
    wanted = remote.read_config().get("screen_off_monitor")
    found = {}
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                              ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def each(hmon, hdc, rect, data):
        mi = _MONITORINFOEX()
        mi.cbSize = ctypes.sizeof(mi)
        ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
        r = mi.rcMonitor
        box = (r.left, r.top, r.right - r.left, r.bottom - r.top)
        if (wanted and mi.szDevice == wanted) or (not wanted and mi.dwFlags & 1):
            found["rect"] = box
        found.setdefault("primary" if mi.dwFlags & 1 else "other", box)
        return True

    ctypes.windll.user32.EnumDisplayMonitors(None, None, proc(each), 0)
    return found.get("rect") or found.get("primary")


def keep_focus(make_window):
    """Run make_window() without taking keyboard focus away from the browser."""
    user32 = ctypes.windll.user32
    before = user32.GetForegroundWindow()
    make_window()
    if before and user32.GetForegroundWindow() != before:
        user32.SetForegroundWindow(before)


def click_through(win):
    """Let the mouse pass through a window and never give it focus."""
    win.update_idletasks()
    hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
    GWL_EXSTYLE = -20
    style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    # layered | transparent (click-through) | tool window (no taskbar) | no-activate
    style |= 0x80000 | 0x20 | 0x80 | 0x8000000
    ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def last_input_tick():
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
    return info.dwTime


class TrayApp:
    def __init__(self):
        self.events = queue.Queue()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Bed Remote")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.root.bind("<Escape>", lambda e: self.hide())
        self.scale = self.root.winfo_fpixels("1i") / 96
        self.qr_photo = None
        self.overlay = None
        self.counter = None
        self.overlay_kind = "none"
        self.last_tick = last_input_tick()
        self.build_window()

        self.icon = pystray.Icon(
            "bed-remote",
            make_icon_image(),
            "Bed Remote",
            menu=pystray.Menu(
                # default=True: this is what a left-click on the icon does.
                pystray.MenuItem("Show QR code", lambda: self.events.put("toggle"), default=True),
                pystray.MenuItem("New PIN", lambda: self.events.put("newpin")),
                pystray.MenuItem("Install YouTube helper", lambda: webbrowser.open(
                    f"http://127.0.0.1:{remote.PORT}/bed-remote.user.js")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit", lambda: self.events.put("quit")),
            ),
        )

    def build_window(self):
        pad = int(16 * self.scale)
        frame = tk.Frame(self.root, bg=BG, padx=pad, pady=pad)
        frame.pack()
        tk.Label(frame, text="Scan with your phone's camera", bg=BG, fg=TEXT,
                 font=("Segoe UI", 12, "bold")).pack()
        self.qr_label = tk.Label(frame, bg="white", bd=0)
        self.qr_label.pack(pady=(int(10 * self.scale), int(8 * self.scale)))
        self.url_label = tk.Label(frame, bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.url_label.pack()
        self.pin_label = tk.Label(frame, bg=BG, fg=TEXT, font=("Segoe UI", 11))
        self.pin_label.pack(pady=(2, int(10 * self.scale)))

        buttons = tk.Frame(frame, bg=BG)
        buttons.pack(fill="x")
        style = dict(bg=PANEL, fg=TEXT, activebackground="#2c2e34", activeforeground=TEXT,
                     relief="flat", bd=0, font=("Segoe UI", 10), padx=12, pady=6, cursor="hand2")
        tk.Button(buttons, text="New PIN", command=self.new_pin, **style).pack(side="left")
        tk.Button(buttons, text="Close", command=self.hide, **style).pack(side="right")

    def refresh(self):
        url = remote.remote_url(with_pin=True)
        qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,
                           box_size=max(4, round(7 * self.scale)), border=3)
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white").get_image().convert("RGB")
        self.qr_photo = ImageTk.PhotoImage(img)
        self.qr_label.configure(image=self.qr_photo)
        self.url_label.configure(text=remote.remote_url())
        self.pin_label.configure(text=f"PIN  {remote.PIN}")

    def show(self):
        self.refresh()
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        left, top, right, bottom = work_area()
        margin = int(12 * self.scale)
        # Bottom-right, just above the tray. Allow for the title bar.
        x = right - w - margin
        y = bottom - h - margin - int(32 * self.scale)
        self.root.geometry(f"+{x}+{y}")
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self):
        self.root.withdraw()

    def toggle(self):
        if self.root.state() == "withdrawn":
            self.show()
        else:
            self.hide()

    def new_pin(self):
        remote.set_pin(reset=True)
        if self.root.state() != "withdrawn":
            self.refresh()
        self.icon.notify("New PIN set. Phones need to scan the new QR code.", "Bed Remote")

    def quit(self):
        remote.log("Bed Remote quit from the tray menu")
        self.icon.stop()
        self.server.shutdown()
        self.root.destroy()

    # --- "Still watching?" and black screen, on the OLED only ---

    def build_overlay(self):
        ov = tk.Toplevel(self.root)
        ov.overrideredirect(True)
        ov.attributes("-topmost", True)
        ov.configure(bg="black")
        x, y, w, h = overlay_monitor_rect()
        ov.geometry(f"{w}x{h}+{x}+{y}")
        box = tk.Frame(ov, bg="black")
        box.place(relx=0.5, rely=0.5, anchor="center")
        self.ov_title = tk.Label(box, bg="black", fg="#d0d0d4", font=("Segoe UI", 54))
        self.ov_title.pack()
        self.ov_sub = tk.Label(box, bg="black", fg="#8b8d96", font=("Segoe UI", 22))
        self.ov_sub.pack(pady=(16, 6))
        self.ov_count = tk.Label(box, bg="black", fg="#c9a86a", font=("Segoe UI", 26))
        self.ov_count.pack()
        self.overlay = ov

    def build_counter(self):
        """Big dim number in the empty space left of the Shorts player. See-through and click-through."""
        KEY = "#010203"  # this colour becomes invisible
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=KEY)
        win.attributes("-transparentcolor", KEY)
        x, y, w, h = overlay_monitor_rect()
        cw, ch = int(w * 0.3), int(h * 0.6)
        cx = x + int(w * 0.2)  # centre of the left fifth-ish, clear of the centred Shorts player
        win.geometry(f"{cw}x{ch}+{cx - cw // 2}+{y + (h - ch) // 2}")
        self.counter_label = tk.Label(win, bg=KEY, fg="#8a8c95", justify="center")
        self.counter_label.place(relx=0.5, rely=0.5, anchor="center")
        click_through(win)
        self.counter = win

    def show_counter(self, text):
        if not self.counter:
            keep_focus(self.build_counter)
        big = text.isdigit()
        self.counter_label.configure(
            text=text if big else text.replace(" ", "\n", 1),
            font=("Segoe UI Semilight", 220 if big else 56))

    def show_overlay(self, kind, left):
        self.overlay_kind = kind
        if kind != "count" and self.counter:
            self.counter.destroy()
            self.counter = None
        if kind in ("none", "count"):
            if self.overlay:
                self.overlay.destroy()
                self.overlay = None
            if kind == "count":
                self.show_counter(left)
            return
        if not self.overlay:
            keep_focus(self.build_overlay)
        if kind == "warning":
            self.overlay.attributes("-alpha", 0.85)
            self.overlay.configure(cursor="")
            self.ov_title.configure(text="Still watching?")
            self.ov_sub.configure(text="Touch your remote or move the mouse")
            self.ov_count.configure(text=f"Screen off in {left // 60}:{left % 60:02d}")
        else:  # black: OLED pixels fully off
            self.overlay.attributes("-alpha", 1.0)
            self.overlay.configure(cursor="none")
            for label in (self.ov_title, self.ov_sub, self.ov_count):
                label.configure(text="")
        self.overlay.lift()

    def watch_pc_input(self):
        tick = last_input_tick()
        if tick != self.last_tick:
            self.last_tick = tick
            # Ignore the key/mouse events the remote itself just sent.
            if time.monotonic() - remote.LAST_INJECTED > 1.0:
                remote.SLEEP.activity(from_pc=True)
        for win in (self.overlay, self.counter):
            if win:
                win.lift()  # stay above a fullscreen video
        self.root.after(250, self.watch_pc_input)

    def poll(self):
        # pystray and the server call back on other threads; Tk work must happen on this one.
        try:
            while True:
                event = self.events.get_nowait()
                if event == "toggle":
                    self.toggle()
                elif event == "newpin":
                    self.new_pin()
                elif event == "quit":
                    return self.quit()
                elif isinstance(event, tuple) and event[0] == "overlay":
                    self.show_overlay(event[1], event[2])
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def run(self):
        remote.set_pin()
        try:
            self.server = remote.make_server()
        except OSError:
            messagebox.showerror(
                "Bed Remote",
                f"Bed Remote is already running, or port {remote.PORT} is in use.\n\n"
                "Look for its icon in the system tray (you may need to click ^).")
            self.root.destroy()
            return
        # A start with no "quit" line before it means the last run was killed, not closed.
        remote.log(f"Bed Remote started (process {os.getpid()})")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        remote.SLEEP.on_overlay = lambda kind, left: self.events.put(("overlay", kind, left))
        remote.start_watch()
        self.watch_pc_input()
        self.icon.run_detached()
        self.root.after(1500, lambda: self.icon.notify(
            "Running. Click the tray icon to show the QR code.", "Bed Remote"))
        self.poll()
        self.root.mainloop()


def main():
    if sys.platform != "win32":
        sys.exit("Bed Remote only works on Windows.")
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # crisp QR code on scaled displays
    except (AttributeError, OSError):
        pass
    TrayApp().run()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # pythonw has no console, so a crash would otherwise vanish silently.
        import traceback
        log = remote.HERE / "bed-remote-error.log"
        log.write_text(traceback.format_exc())
        messagebox.showerror("Bed Remote", f"Bed Remote crashed. Details were saved to:\n{log}")
        raise
