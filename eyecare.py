"""
EyeCare - a CareUEyes-style eye protection app for Windows.

Features
  * Blue-light filter (warm tint) + brightness dimming via the Windows gamma ramp
  * Presets: Normal / Reading / Night
  * Break reminders (20-20-20 rule by default)
  * Scheduled filter (e.g. Night preset from 19:00 to 06:00)
  * Per-app profiles (e.g. no tint while Photoshop is focused)
  * System tray icon (closing the window hides it to the tray)
  * Start with Windows
  * Settings saved to %APPDATA%\\EyeCare\\settings.json

Priority when several things apply:  app profile  >  schedule  >  manual settings

Run:    pip install -r requirements.txt   then   python eyecare.py
Build:  build.bat   (creates dist\\EyeCare.exe)
"""

import atexit
import ctypes
import json
import os
import queue
import sys
import tkinter as tk
from ctypes import wintypes
from datetime import datetime
from tkinter import ttk

if sys.platform != "win32":
    raise SystemExit("EyeCare uses Windows APIs, so it only runs on Windows.")

import winreg

try:
    import pystray
    from PIL import Image, ImageDraw
    TRAY_OK = True
except ImportError:  # app still works without a tray icon
    TRAY_OK = False

APP_NAME = "EyeCare"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
CONFIG_PATH = os.path.join(CONFIG_DIR, "settings.json")
OWN_EXE = os.path.basename(sys.executable).lower()

PRESETS = {
    "Normal": (0, 100),
    "Reading": (35, 85),
    "Night": (65, 60),
}

DEFAULTS = {
    "filter_on": True,
    "strength": 35,
    "brightness": 90,
    "reminder_on": True,
    "work_min": 20,
    "rest_sec": 20,
    "schedule_on": False,
    "schedule_start": "19:00",
    "schedule_end": "06:00",
    "schedule_preset": "Night",
    "autostart": False,
    "start_minimized": False,
    "app_profiles": {},
}

VAR_TYPES = {
    "filter_on": bool, "strength": int, "brightness": int,
    "reminder_on": bool, "work_min": int, "rest_sec": int,
    "schedule_on": bool, "schedule_start": str, "schedule_end": str,
    "schedule_preset": str, "autostart": bool, "start_minimized": bool,
}

# ---------- Windows API ----------
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
gdi32.SetDeviceGammaRamp.argtypes = [wintypes.HDC, ctypes.c_void_p]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE


def set_gamma(red, green, blue):
    ramp = ((ctypes.c_ushort * 256) * 3)()
    for i in range(256):
        base = i * 256
        ramp[0][i] = min(65535, int(base * red))
        ramp[1][i] = min(65535, int(base * green))
        ramp[2][i] = min(65535, int(base * blue))
    hdc = user32.GetDC(None)
    gdi32.SetDeviceGammaRamp(hdc, ctypes.byref(ramp))
    user32.ReleaseDC(None, hdc)


def apply_filter(strength, brightness):
    s = max(0, min(100, strength)) / 100.0
    b = max(30, min(100, brightness)) / 100.0  # never go fully dark
    set_gamma(b, (1.0 - 0.25 * s) * b, (1.0 - 0.60 * s) * b)


def reset_screen():
    set_gamma(1.0, 1.0, 1.0)


atexit.register(reset_screen)


def foreground_exe():
    """Lower-case exe name of the focused window's process, or ''."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


# ---------- autostart ----------
def autostart_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    return f'"{exe}" "{os.path.abspath(__file__)}" --minimized'


def set_autostart(enabled):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, APP_NAME)
            return True
    except OSError:
        return False


# ---------- settings ----------
def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    if not isinstance(s.get("app_profiles"), dict):
        s["app_profiles"] = {}
    return s


def parse_hm(text):
    try:
        h, m = str(text).strip().split(":")
        h, m = int(h), int(m)
        if 0 <= h < 24 and 0 <= m < 60:
            return h * 60 + m
    except ValueError:
        pass
    return None


def in_schedule(start, end, now):
    if start is None or end is None or start == end:
        return False
    if start < end:
        return start <= now < end
    return now >= start or now < end  # overnight, e.g. 19:00 -> 06:00


def make_tray_image():
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 16, 60, 48), fill=(255, 255, 255, 255), outline=(30, 41, 59, 255), width=3)
    d.ellipse((22, 20, 42, 44), fill=(56, 189, 248, 255))
    d.ellipse((28, 26, 36, 38), fill=(15, 23, 42, 255))
    return img


# ---------- app ----------
class EyeCareApp:
    def __init__(self, root, start_hidden):
        self.root = root
        root.title("EyeCare")
        root.geometry("420x540")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.s = load_settings()
        self.s["autostart"] = autostart_enabled()
        self.profiles = self.s["app_profiles"]
        self.q = queue.Queue()
        self.icon = None
        self.filter_flag = self.s["filter_on"]  # thread-safe mirror for the tray menu
        self.applied = None
        self.last_fg = ""
        self.ticks = 0
        self.break_active = False
        self._loading = True
        self._autostart_state = self.s["autostart"]

        self.v = {}
        for key, typ in VAR_TYPES.items():
            cls = {bool: tk.BooleanVar, int: tk.IntVar, str: tk.StringVar}[typ]
            self.v[key] = cls(value=self.s[key])
        self.seconds_left = max(1, self.get("work_min")) * 60

        self.build_ui()
        self.refresh_profiles()
        self._loading = False
        for var in self.v.values():
            var.trace_add("write", self.on_change)

        self.start_tray()
        if start_hidden and self.icon:
            root.withdraw()

        self.refresh_screen(force=True)
        self.root.after(1000, self.poll)
        self.root.after(200, self.pump)

    # --- helpers ---
    def get(self, key):
        try:
            val = self.v[key].get()
            return int(float(val)) if VAR_TYPES[key] is int else val
        except (tk.TclError, ValueError):
            return DEFAULTS[key]

    def save(self):
        data = {k: self.get(k) for k in VAR_TYPES}
        data["app_profiles"] = self.profiles
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError:
            pass

    def ui(self, fn):
        """Run fn on the Tk thread (safe to call from the tray thread)."""
        self.q.put(fn)

    def pump(self):
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(200, self.pump)

    # --- UI ---
    def build_ui(self):
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        tabs = {}
        for name in ("Filter", "Break", "Schedule", "Apps", "General"):
            f = ttk.Frame(nb, padding=12)
            nb.add(f, text=name)
            tabs[name] = f

        # Filter
        f = tabs["Filter"]
        ttk.Checkbutton(f, text="Enable blue light filter", variable=self.v["filter_on"]).pack(anchor="w")
        ttk.Label(f, text="Warmth").pack(anchor="w", pady=(12, 0))
        ttk.Scale(f, from_=0, to=100, variable=self.v["strength"]).pack(fill="x")
        ttk.Label(f, text="Brightness").pack(anchor="w", pady=(12, 0))
        ttk.Scale(f, from_=30, to=100, variable=self.v["brightness"]).pack(fill="x")
        row = ttk.Frame(f)
        row.pack(fill="x", pady=16)
        for name in PRESETS:
            ttk.Button(row, text=name, command=lambda n=name: self.set_preset(n)).pack(
                side="left", expand=True, fill="x", padx=2)
        self.source_text = tk.StringVar()
        ttk.Label(f, textvariable=self.source_text, foreground="#555", wraplength=360).pack(anchor="w", pady=8)

        # Break
        f = tabs["Break"]
        ttk.Checkbutton(f, text="Remind me to rest my eyes", variable=self.v["reminder_on"]).pack(anchor="w")
        r = ttk.Frame(f)
        r.pack(fill="x", pady=(12, 0))
        ttk.Label(r, text="Work (minutes):").pack(side="left")
        ttk.Spinbox(r, from_=1, to=180, width=6, textvariable=self.v["work_min"]).pack(side="right")
        r = ttk.Frame(f)
        r.pack(fill="x", pady=(8, 0))
        ttk.Label(r, text="Rest (seconds):").pack(side="left")
        ttk.Spinbox(r, from_=5, to=300, width=6, textvariable=self.v["rest_sec"]).pack(side="right")
        self.timer_text = tk.StringVar()
        ttk.Label(f, textvariable=self.timer_text, foreground="#555").pack(anchor="w", pady=16)
        ttk.Button(f, text="Take a break now", command=self.show_break).pack(anchor="w")

        # Schedule
        f = tabs["Schedule"]
        ttk.Checkbutton(f, text="Switch preset automatically", variable=self.v["schedule_on"]).pack(anchor="w")
        for label, key in (("From (HH:MM)", "schedule_start"), ("Until (HH:MM)", "schedule_end")):
            r = ttk.Frame(f)
            r.pack(fill="x", pady=(10, 0))
            ttk.Label(r, text=label).pack(side="left")
            ttk.Entry(r, width=8, textvariable=self.v[key]).pack(side="right")
        r = ttk.Frame(f)
        r.pack(fill="x", pady=(10, 0))
        ttk.Label(r, text="Preset during that time").pack(side="left")
        ttk.Combobox(r, values=list(PRESETS), width=10, state="readonly",
                     textvariable=self.v["schedule_preset"]).pack(side="right")
        ttk.Label(f, text="Overnight ranges work (19:00 to 06:00). Outside the range your manual settings apply.",
                  foreground="#555", wraplength=360).pack(anchor="w", pady=16)

        # Apps
        f = tabs["Apps"]
        ttk.Label(f, text="While one of these apps is focused, its settings replace everything else.",
                  foreground="#555", wraplength=360).pack(anchor="w")
        self.tree = ttk.Treeview(f, columns=("exe", "warm", "bright"), show="headings", height=6)
        for col, text, w in (("exe", "App", 170), ("warm", "Warmth", 80), ("bright", "Brightness", 90)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=w)
        self.tree.pack(fill="x", pady=8)
        self.tree.bind("<<TreeviewSelect>>", self.on_tree_select)

        self.exe_var = tk.StringVar()
        self.p_warm = tk.IntVar(value=0)
        self.p_bright = tk.IntVar(value=100)
        r = ttk.Frame(f)
        r.pack(fill="x")
        ttk.Entry(r, textvariable=self.exe_var).pack(side="left", expand=True, fill="x")
        ttk.Button(r, text="Detect in 3s", command=self.detect_app).pack(side="right", padx=(6, 0))
        r = ttk.Frame(f)
        r.pack(fill="x", pady=6)
        ttk.Label(r, text="Warmth").pack(side="left")
        ttk.Spinbox(r, from_=0, to=100, width=5, textvariable=self.p_warm).pack(side="left", padx=(4, 12))
        ttk.Label(r, text="Brightness").pack(side="left")
        ttk.Spinbox(r, from_=30, to=100, width=5, textvariable=self.p_bright).pack(side="left", padx=4)
        r = ttk.Frame(f)
        r.pack(fill="x")
        ttk.Button(r, text="Add / update", command=self.add_profile).pack(side="left")
        ttk.Button(r, text="Remove selected", command=self.remove_profile).pack(side="left", padx=6)
        self.detect_text = tk.StringVar()
        ttk.Label(f, textvariable=self.detect_text, foreground="#555").pack(anchor="w", pady=6)

        # General
        f = tabs["General"]
        ttk.Checkbutton(f, text="Start with Windows", variable=self.v["autostart"]).pack(anchor="w")
        ttk.Checkbutton(f, text="Start hidden in the tray", variable=self.v["start_minimized"]).pack(anchor="w", pady=6)
        note = ("Closing this window hides EyeCare in the system tray. Use the tray icon's Quit to exit."
                if TRAY_OK else
                "Tray icon unavailable (install pystray and pillow). Closing the window exits the app.")
        ttk.Label(f, text=note, foreground="#555", wraplength=360).pack(anchor="w", pady=12)

    # --- filter logic ---
    def foreground(self):
        exe = foreground_exe()
        if not exe or exe == OWN_EXE:
            return self.last_fg
        self.last_fg = exe
        return exe

    def effective(self):
        exe = self.foreground()
        if exe in self.profiles:
            p = self.profiles[exe]
            return p["strength"], p["brightness"], f"App profile: {exe}"
        if self.get("schedule_on"):
            now = datetime.now()
            if in_schedule(parse_hm(self.get("schedule_start")), parse_hm(self.get("schedule_end")),
                           now.hour * 60 + now.minute):
                st, br = PRESETS.get(self.get("schedule_preset"), PRESETS["Night"])
                return st, br, f"Schedule: {self.get('schedule_preset')} preset"
        if self.get("filter_on"):
            return self.get("strength"), self.get("brightness"), "Manual settings"
        return 0, 100, "Filter off"

    def refresh_screen(self, force=False):
        st, br, source = self.effective()
        self.source_text.set(f"Active: {source}")
        # re-apply every 30s too, since Windows or drivers can reset the ramp
        if force or (st, br) != self.applied or self.ticks % 30 == 0:
            apply_filter(st, br)
            self.applied = (st, br)

    def set_preset(self, name):
        strength, brightness = PRESETS[name]
        self.v["strength"].set(strength)
        self.v["brightness"].set(brightness)
        self.v["filter_on"].set(name != "Normal")

    def toggle_filter(self):
        self.v["filter_on"].set(not self.get("filter_on"))

    def on_change(self, *_):
        if self._loading:
            return
        self.filter_flag = bool(self.get("filter_on"))
        self.seconds_left = min(self.seconds_left, max(1, self.get("work_min")) * 60)
        want = bool(self.get("autostart"))
        if want != self._autostart_state:
            if set_autostart(want):
                self._autostart_state = want
            else:
                self.v["autostart"].set(self._autostart_state)
        self.save()
        self.refresh_screen(force=True)

    # --- main loop ---
    def poll(self):
        self.ticks += 1
        self.refresh_screen()
        if not self.get("reminder_on"):
            self.timer_text.set("Reminders are off")
            self.seconds_left = max(1, self.get("work_min")) * 60
        elif self.break_active:
            self.timer_text.set("Break in progress")
        else:
            self.seconds_left -= 1
            m, s = divmod(max(self.seconds_left, 0), 60)
            self.timer_text.set(f"Next break in {m:02d}:{s:02d}")
            if self.seconds_left <= 0:
                self.show_break()
        self.root.after(1000, self.poll)

    def show_break(self):
        if self.break_active:
            return
        self.break_active = True
        rest = max(5, self.get("rest_sec"))
        win = tk.Toplevel(self.root)
        win.attributes("-topmost", True)
        win.overrideredirect(True)
        w, h = 420, 200
        win.geometry(f"{w}x{h}+{(win.winfo_screenwidth() - w) // 2}+{(win.winfo_screenheight() - h) // 2}")
        win.configure(bg="#1e293b")
        tk.Label(win, text="Time to rest your eyes", font=("Segoe UI", 16, "bold"),
                 fg="white", bg="#1e293b").pack(pady=(24, 4))
        tk.Label(win, text="Look at something about 20 feet (6 m) away",
                 font=("Segoe UI", 10), fg="#cbd5e1", bg="#1e293b").pack()
        count = tk.Label(win, text=str(rest), font=("Segoe UI", 30, "bold"), fg="#38bdf8", bg="#1e293b")
        count.pack(pady=8)
        state = {"left": rest, "job": None}

        def finish():
            if state["job"]:
                win.after_cancel(state["job"])
            win.destroy()
            self.break_active = False
            self.seconds_left = max(1, self.get("work_min")) * 60

        tk.Button(win, text="Skip", command=finish, relief="flat", bg="#334155", fg="white").pack()

        def countdown():
            state["left"] -= 1
            count.config(text=str(max(state["left"], 0)))
            if state["left"] <= 0:
                finish()
            else:
                state["job"] = win.after(1000, countdown)

        state["job"] = win.after(1000, countdown)

    # --- app profiles ---
    def refresh_profiles(self):
        self.tree.delete(*self.tree.get_children())
        for exe, p in sorted(self.profiles.items()):
            self.tree.insert("", "end", iid=exe, values=(exe, p["strength"], p["brightness"]))

    def on_tree_select(self, _event=None):
        sel = self.tree.selection()
        if sel and sel[0] in self.profiles:
            p = self.profiles[sel[0]]
            self.exe_var.set(sel[0])
            self.p_warm.set(p["strength"])
            self.p_bright.set(p["brightness"])

    def add_profile(self):
        exe = self.exe_var.get().strip().lower()
        if not exe:
            return
        if not exe.endswith(".exe"):
            exe += ".exe"
        try:
            warm = max(0, min(100, int(self.p_warm.get())))
            bright = max(30, min(100, int(self.p_bright.get())))
        except (tk.TclError, ValueError):
            return
        self.profiles[exe] = {"strength": warm, "brightness": bright}
        self.refresh_profiles()
        self.save()
        self.refresh_screen(force=True)

    def remove_profile(self):
        for exe in self.tree.selection():
            self.profiles.pop(exe, None)
        self.refresh_profiles()
        self.save()
        self.refresh_screen(force=True)

    def detect_app(self):
        self.detect_text.set("Switch to the app you want now...")

        def grab():
            exe = foreground_exe()
            if exe and exe != OWN_EXE:
                self.exe_var.set(exe)
                self.detect_text.set(f"Detected {exe}")
            else:
                self.detect_text.set("Couldn't detect an app. Try again or type the exe name.")

        self.root.after(3000, grab)

    # --- tray / window ---
    def start_tray(self):
        if not TRAY_OK:
            return

        def act(fn):
            return lambda icon, item: self.ui(fn)

        def preset_action(name):
            return lambda icon, item: self.ui(lambda: self.set_preset(name))

        menu = pystray.Menu(
            pystray.MenuItem("Open EyeCare", act(self.show_window), default=True),
            pystray.MenuItem("Filter enabled", act(self.toggle_filter), checked=lambda item: self.filter_flag),
            pystray.MenuItem("Presets", pystray.Menu(*[
                pystray.MenuItem(name, preset_action(name)) for name in PRESETS])),
            pystray.MenuItem("Take a break now", act(self.show_break)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", act(self.quit_app)),
        )
        self.icon = pystray.Icon(APP_NAME, make_tray_image(), "EyeCare", menu)
        self.icon.run_detached()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def on_close(self):
        if self.icon:
            self.root.withdraw()
        else:
            self.quit_app()

    def quit_app(self):
        self.save()
        reset_screen()
        if self.icon:
            self.icon.stop()
        self.root.destroy()


if __name__ == "__main__":
    _mutex = kernel32.CreateMutexW(None, False, "Local\\EyeCareSingleInstance")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS: another copy is running
        sys.exit(0)

    root = tk.Tk()
    hidden = "--minimized" in sys.argv or load_settings()["start_minimized"]
    EyeCareApp(root, hidden)
    root.mainloop()
