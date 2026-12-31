"""
EyeCare 2.6.0 - a CareUEyes-style eye protection app for Windows.

Features
  * Blue-light filter shown in Kelvin (6500 K down to 2700 K) + brightness
  * Extra dim: goes darker than the screen's own limit with a click-through overlay
  * Grayscale for reading: 0-100% slider, hotkey, tray toggle, preset and per-app profiles
  * Smooth fade between settings, works on every connected monitor
  * Custom presets (save your own, use them from the tray and the schedule)
  * Pause the filter for 1 hour or until tomorrow morning
  * Global hotkeys (work in any app)
        Ctrl+Alt+E      turn the filter on/off
        Ctrl+Alt+Up     brighter
        Ctrl+Alt+Down   dimmer
        Ctrl+Alt+P      pause / resume
        Ctrl+Alt+G      grayscale on/off
        Ctrl+Alt+R      fix the screen (clear everything and apply it again)
  * Schedule: custom times, or automatic sunset-to-sunrise from your coordinates
  * Per-app profiles (e.g. no tint while Photoshop is focused)
  * Break reminders (20-20-20) with eye exercises and an optional sound
  * Idle detection: the timer waits while you're away, and a long absence counts as a break
  * Re-applies the filter after sleep, unlock and monitor changes
  * Daily stats, system tray icon, start with Windows
  * Rounded, smooth look: Red & Black, Dark and Light themes, your own accent color, and a roundness slider
  * Floating button that hides at a screen edge and slides out on hover
  * Quick settings panel (click the tray icon), a Fix screen reset, a bedtime nudge with
    overnight dimming, and a welcome screen on first run
  * Clicking the pinned taskbar shortcut again opens the window of the running app
  * Error log (%APPDATA%\\EyeCare\\eyecare.log) and a "copy diagnostics" button
  * Update check against the GitHub releases page
  * Import / export your settings
  * Settings in %APPDATA%\\EyeCare\\settings.json, stats in stats.json

Priority when several things apply:
    pause  >  app profile  >  schedule  >  manual settings

Run:    pip install -r requirements.txt   then   python eyecare.py
Build:  build.bat   (creates dist\\EyeCare.exe)
"""

import atexit
import ctypes
import json
import logging
import logging.handlers
import math
import os
import platform
import queue
import re
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import webbrowser
from ctypes import wintypes
from datetime import date, datetime, timedelta
from tkinter import filedialog, messagebox, simpledialog

if sys.platform != "win32":
    raise SystemExit("EyeCare uses Windows APIs, so it only runs on Windows.")

import winreg
import winsound

try:
    import eyecare_ui as eui
    import eyecare_widget
except ImportError as e:  # Pillow is needed to draw the rounded look
    ctypes.WinDLL("user32").MessageBoxW(
        None, f"EyeCare needs the Pillow package.\n\nInstall it with:  pip install pillow\n\n{e}", "EyeCare", 0x10)
    raise SystemExit(1)

try:
    import pystray
    from PIL import Image, ImageDraw
    TRAY_OK = True
except ImportError:  # app still works without a tray icon
    TRAY_OK = False

APP_NAME = "EyeCare"
APP_VERSION = "2.6.0"
GITHUB_REPO = "HeavendooM-exe/Eyecare"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
CONFIG_PATH = os.path.join(CONFIG_DIR, "settings.json")
STATS_PATH = os.path.join(CONFIG_DIR, "stats.json")
OWN_EXE = os.path.basename(sys.executable).lower()
LOG_PATH = os.path.join(CONFIG_DIR, "eyecare.log")
APP_USER_MODEL_ID = "HeavendooM.EyeCare"  # groups the taskbar button with its shortcut

log = logging.getLogger("eyecare")


def resource_path(name):
    """Path to a bundled file, both when running the script and inside the PyInstaller exe."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def setup_logging():
    """Write problems to eyecare.log (kept small: two files of up to 200 KB)."""
    if log.handlers:  # already set up
        return
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            LOG_PATH, maxBytes=200_000, backupCount=1, encoding="utf-8")
    except OSError:
        handler = logging.NullHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.setLevel(logging.INFO)
    log.addHandler(handler)

    def on_crash(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        log.error("Unhandled error", exc_info=(exc_type, exc, tb))
        try:
            user32.MessageBoxW(
                None, "EyeCare hit an unexpected error and will close.\n\n"
                f"{exc_type.__name__}: {exc}\n\nDetails were saved to:\n{LOG_PATH}", "EyeCare", 0x10)
        except Exception:
            pass

    def on_thread_error(args):
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread else "?"
        log.error("Error in thread %s", name,
                  exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = on_crash
    threading.excepthook = on_thread_error

# preset = (warmth 0-100, brightness 30-100, extra dim 0-80, grayscale 0-100)
PRESETS = {
    "Normal": (0, 100, 0, 0),
    "Reading": (35, 85, 0, 0),
    "Night": (65, 60, 0, 0),
    "Grayscale": (35, 85, 0, 100),
}
IDENTITY = (0, 100, 0, 0)

MODE_CUSTOM = "Custom times"
MODE_SUN = "Sunset to sunrise"

DEFAULTS = {
    "filter_on": True,
    "strength": 35,          # warmth 0-100 (0 = 6500 K, 100 = 2700 K)
    "brightness": 90,
    "extra_dim": 0,
    "gray": 0,               # grayscale 0-100% (0 = full color)
    "reminder_on": True,
    "work_min": 20,
    "rest_sec": 20,
    "break_sound": True,
    "idle_on": True,
    "idle_min": 2,
    "schedule_on": False,
    "schedule_mode": MODE_CUSTOM,
    "schedule_start": "19:00",
    "schedule_end": "06:00",
    "schedule_preset": "Night",
    "latitude": "23.81",     # Dhaka - change on the Schedule tab
    "longitude": "90.41",
    "smooth_fade": True,
    "all_monitors": True,
    "theme": "Red & Black",
    "accent_color": "",      # empty = the theme's own accent
    "roundness": 70,         # 0 = sharp corners, 100 = fully round
    "animations": True,
    "bedtime_on": False,
    "bedtime_time": "23:30",
    "bedtime_dim": 25,
    "welcome_done": False,
    "update_check": True,
    "widget_on": True,       # floating button
    "widget_pos": "",        # "edge,offset,x,y"; empty = right edge
    "widget_opacity": 70,    # floating button see-through level, 20-100
    "autostart": False,
    "start_minimized": False,
    "app_profiles": {},
    "custom_presets": {},
}

VAR_TYPES = {
    "filter_on": bool, "strength": int, "brightness": int, "extra_dim": int, "gray": int,
    "reminder_on": bool, "work_min": int, "rest_sec": int, "break_sound": bool,
    "idle_on": bool, "idle_min": int,
    "schedule_on": bool, "schedule_mode": str, "schedule_start": str,
    "schedule_end": str, "schedule_preset": str, "latitude": str, "longitude": str,
    "smooth_fade": bool, "all_monitors": bool, "theme": str, "accent_color": str, "roundness": int,
    "animations": bool, "bedtime_on": bool, "bedtime_time": str, "bedtime_dim": int,
    "welcome_done": bool, "update_check": bool, "widget_on": bool, "widget_pos": str, "widget_opacity": int,
    "autostart": bool, "start_minimized": bool,
}

LIMITS = {"strength": (0, 100), "brightness": (30, 100), "extra_dim": (0, 80),
          "gray": (0, 100), "roundness": (0, 100), "widget_opacity": (20, 100), "bedtime_dim": (0, 60), "work_min": (1, 180), "rest_sec": (5, 300), "idle_min": (1, 60)}

EXPORT_KEYS = [k for k in VAR_TYPES if k not in ("autostart", "welcome_done", "widget_pos")]  # per-PC settings

BREAK_TIPS = [
    "Look at something about 20 feet (6 m) away",
    "Blink slowly, 10 times",
    "Gently roll your eyes in slow circles",
    "Close your eyes and relax your face",
]

BEDTIME_END = 5 * 60    # bedtime dimming lasts until 05:00
BEDTIME_WARMTH = 55    # warmth is raised to at least this overnight
FADE_STEP = 3.0        # units per frame (0-100 scale)
FADE_MS = 30           # milliseconds per frame
IDLE_PAUSE_S = 30      # seconds without input before the break timer waits
WARM_K_RANGE = (6500, 2700)

# ---------- Windows API ----------
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
user32.MessageBoxW.restype = ctypes.c_int
user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
user32.SystemParametersInfoW.restype = wintypes.BOOL
shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wintypes.LPCWSTR]
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.EnumDisplayDevicesW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DISPLAY_DEVICEW), wintypes.DWORD]
user32.EnumDisplayDevicesW.restype = wintypes.BOOL
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
user32.GetLastInputInfo.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.CloseDesktop.restype = wintypes.BOOL
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
gdi32.SetDeviceGammaRamp.argtypes = [wintypes.HDC, ctypes.c_void_p]
gdi32.SetDeviceGammaRamp.restype = wintypes.BOOL
gdi32.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
gdi32.CreateDCW.restype = wintypes.HDC
gdi32.DeleteDC.argtypes = [wintypes.HDC]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.GetTickCount.restype = wintypes.DWORD
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenEventW.restype = wintypes.HANDLE
kernel32.SetEvent.argtypes = [wintypes.HANDLE]
kernel32.SetEvent.restype = wintypes.BOOL
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD

MUTEX_NAME = "Local\\EyeCareSingleInstance"
SHOW_EVENT_NAME = "Local\\EyeCareShowWindow"
QUIT_EVENT_NAME = "Local\\EyeCareQuit"
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
WM_HOTKEY = 0x0312
GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x8000000


def idle_seconds():
    """Seconds since the last keyboard or mouse input."""
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def desktop_locked():
    """True while the lock screen or a secure desktop is showing."""
    handle = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
    if not handle:
        return True
    user32.CloseDesktop(handle)
    return False


def work_area(root):
    """Usable desktop area (left, top, right, bottom), without the taskbar."""
    try:
        rect = wintypes.RECT()
        if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0) and rect.right > rect.left:  # SPI_GETWORKAREA
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def screen_signature():
    """Changes when monitors are plugged in, removed or rearranged."""
    return tuple(user32.GetSystemMetrics(i) for i in (80, 76, 77, 78, 79))


# ---------- color temperature and gamma ----------
def kelvin_rgb(k):
    t = max(10.0, min(400.0, k / 100.0))
    red = 255.0 if t <= 66 else 329.698727446 * ((t - 60) ** -0.1332047592)
    green = (99.4708025861 * math.log(t) - 161.1195681661 if t <= 66
             else 288.1221695283 * ((t - 60) ** -0.0755148492))
    if t >= 66:
        blue = 255.0
    elif t <= 19:
        blue = 0.0
    else:
        blue = 138.5177312231 * math.log(t - 10) - 305.0447927307
    return tuple(max(0.0, min(255.0, c)) for c in (red, green, blue))


_REF_WHITE = kelvin_rgb(6500)


def kelvin_multipliers(k):
    """Per-channel multipliers that turn a 6500 K screen into a k-Kelvin screen."""
    return tuple(c / r for c, r in zip(kelvin_rgb(k), _REF_WHITE))


def kelvin_of(warmth):
    k = WARM_K_RANGE[0] - max(0.0, min(100.0, warmth)) * (WARM_K_RANGE[0] - WARM_K_RANGE[1]) / 100.0
    return int(round(k / 10.0) * 10)


def warmth_of(kelvin):
    span = WARM_K_RANGE[0] - WARM_K_RANGE[1]
    return int(round(max(0, min(100, (WARM_K_RANGE[0] - kelvin) * 100.0 / span))))


_displays = []
_displays_time = 0.0
_floor = 0.0  # lowest channel multiplier Windows has accepted so far (learned automatically)
_last_good = (1.0, 1.0, 1.0)  # the last ramp Windows accepted


def active_displays(force=False):
    """Device names of the monitors attached to the desktop (cached for 10 s)."""
    global _displays, _displays_time
    if force or time.time() - _displays_time > 10:
        names = []
        i = 0
        while True:
            dd = DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(dd)
            if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                break
            if dd.StateFlags & 1:  # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
                names.append(dd.DeviceName)
            i += 1
        _displays = names
        _displays_time = time.time()
    return _displays


def _try_ramp(red, green, blue, all_monitors):
    ramp = ((ctypes.c_ushort * 256) * 3)()
    for i in range(256):
        base = i * 256
        ramp[0][i] = min(65535, int(base * red))
        ramp[1][i] = min(65535, int(base * green))
        ramp[2][i] = min(65535, int(base * blue))
    done = False
    if all_monitors:
        for name in active_displays():
            hdc = gdi32.CreateDCW("DISPLAY", name, None, None)
            if hdc:
                if gdi32.SetDeviceGammaRamp(hdc, ctypes.byref(ramp)):
                    done = True
                gdi32.DeleteDC(hdc)
    if not done:  # fall back to the primary display
        hdc = user32.GetDC(None)
        done = bool(gdi32.SetDeviceGammaRamp(hdc, ctypes.byref(ramp)))
        user32.ReleaseDC(None, hdc)
    return done


def set_gamma(red, green, blue, all_monitors=True):
    """Apply a gamma ramp. Windows refuses ramps that are too extreme, so when that
    happens we find the limit automatically and stay just inside it."""
    global _floor, _last_good
    for _ in range(14):
        r, g, b = (max(_floor, x) for x in (red, green, blue))
        if _try_ramp(r, g, b, all_monitors):
            _last_good = (r, g, b)
            return
        if not _try_ramp(*_last_good, all_monitors):
            return  # even the previous setting failed (screen locked, driver busy): try again later
        _floor = min(1.0, max(_floor, min(r, g, b)) + 0.04)
        log.warning("Windows refused a color setting; limiting how extreme it can be (floor %.2f)", _floor)


def reset_gamma_limit():
    """Forget the learned limit, so the next change tries the full setting again."""
    global _floor
    _floor = 0.0


def relax_gamma_limit(amount=0.08):
    """Slowly lower the learned limit, so a one-off refusal can't hold the screen back for long."""
    global _floor
    _floor = max(0.0, _floor - amount)


def apply_filter(strength, brightness, all_monitors=True):
    kelvin = (WARM_K_RANGE[0] - max(0.0, min(100.0, strength)) *
              (WARM_K_RANGE[0] - WARM_K_RANGE[1]) / 100.0)
    r, g, b = kelvin_multipliers(kelvin)
    level = max(30.0, min(100.0, brightness)) / 100.0
    set_gamma(r * level, g * level, b * level, all_monitors)


class MAGCOLOREFFECT(ctypes.Structure):
    _fields_ = [("transform", (ctypes.c_float * 5) * 5)]


_mag = {"dll": None, "active": False, "failed": False, "warned": False}
_GRAY_WEIGHTS = (0.299, 0.587, 0.114)  # how much red, green and blue count toward brightness


def gray_effect(amount):
    """5x5 color matrix: amount 0 = unchanged colors, 1 = black and white."""
    eff = MAGCOLOREFFECT()
    for i in range(5):
        for j in range(5):
            ident = 1.0 if i == j else 0.0
            if i < 3 and j < 3:
                eff.transform[i][j] = (1.0 - amount) * ident + amount * _GRAY_WEIGHTS[i]
            else:
                eff.transform[i][j] = ident
    return eff


def _mag_load():
    if _mag["dll"] is None and not _mag["failed"]:
        try:
            dll = ctypes.WinDLL("magnification.dll", use_last_error=True)
            dll.MagInitialize.restype = wintypes.BOOL
            dll.MagUninitialize.restype = wintypes.BOOL
            dll.MagSetFullscreenColorEffect.argtypes = [ctypes.POINTER(MAGCOLOREFFECT)]
            dll.MagSetFullscreenColorEffect.restype = wintypes.BOOL
            _mag["dll"] = dll
        except (OSError, AttributeError) as e:
            _mag["failed"] = True
            log.warning("Grayscale isn't available (magnification.dll): %s", e)
    return _mag["dll"]


def grayscale_unavailable():
    return _mag["failed"]


def set_grayscale(amount):
    """Remove color from the whole screen: 0 = normal, 100 = black and white."""
    a = max(0.0, min(100.0, amount)) / 100.0
    if a < 0.005:
        if _mag["active"]:
            dll = _mag["dll"]
            dll.MagSetFullscreenColorEffect(ctypes.byref(gray_effect(0.0)))
            dll.MagUninitialize()
            _mag["active"] = False
        return
    dll = _mag_load()
    if dll is None:
        return
    if not _mag["active"]:
        if not dll.MagInitialize():
            _mag["failed"] = True
            log.warning("Grayscale couldn't start (MagInitialize failed, error %s)", ctypes.get_last_error())
            return
        _mag["active"] = True
    if not dll.MagSetFullscreenColorEffect(ctypes.byref(gray_effect(a))) and not _mag["warned"]:
        _mag["warned"] = True
        log.warning("Grayscale effect was refused by Windows (error %s)", ctypes.get_last_error())


def reset_screen():
    set_gamma(1.0, 1.0, 1.0, True)
    set_grayscale(0)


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


class Hotkeys(threading.Thread):
    """Registers global hotkeys and forwards presses to a callback."""

    def __init__(self, bindings, callback):
        super().__init__(daemon=True)
        self.bindings = bindings  # (id, modifiers, virtual key, label)
        self.callback = callback
        self.failed = []

    def run(self):
        for hid, mods, vk, label in self.bindings:
            if not user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
                self.failed.append(label)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                self.callback(int(msg.wParam))


class DimOverlay:
    """A black, click-through window over every monitor. Its opacity is the extra dim."""

    def __init__(self, root):
        self.root = root
        self.win = None

    def _create(self):
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.configure(bg="black")
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.01)
        self.win = win
        self.fit()
        win.update_idletasks()
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                              style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)

    def fit(self):
        if self.win is None:
            return
        r = self.root
        x, y, w, h = r.winfo_vrootx(), r.winfo_vrooty(), r.winfo_vrootwidth(), r.winfo_vrootheight()
        if w <= 1 or h <= 1:
            x, y, w, h = 0, 0, r.winfo_screenwidth(), r.winfo_screenheight()
        self.win.geometry(f"{w}x{h}{x:+d}{y:+d}")

    def set(self, percent):
        alpha = max(0.0, min(0.85, percent / 100.0))
        if alpha <= 0.0:
            if self.win is not None and self.win.state() != "withdrawn":
                self.win.withdraw()
            return
        if self.win is None:
            self._create()
        if self.win.state() == "withdrawn":
            self.win.deiconify()
            self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", alpha)

    def destroy(self):
        if self.win is not None:
            try:
                self.win.destroy()
            except tk.TclError:
                pass
            self.win = None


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


# ---------- settings, schedule, sun ----------
def clamp(value, low, high):
    return max(low, min(high, value))


def clean_entry(p):
    """Validate one profile or preset: {'strength', 'brightness', 'dim', 'gray'}."""
    try:
        return {"strength": int(clamp(float(p["strength"]), 0, 100)),
                "brightness": int(clamp(float(p["brightness"]), 30, 100)),
                "dim": int(clamp(float(p.get("dim", 0)), 0, 80)),
                "gray": int(clamp(float(p.get("gray", 0)), 0, 100))}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def clean_entries(raw):
    out = {}
    if isinstance(raw, dict):
        for name, p in raw.items():
            entry = clean_entry(p)
            if entry is not None and isinstance(name, str) and name:
                out[name] = entry
    return out


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            loaded = json.load(f)
        s.update(loaded)
        if "welcome_done" not in loaded:  # existing users have already been welcomed
            s["welcome_done"] = True
        if "theme" not in loaded and "dark_theme" in loaded:  # settings from before themes existed
            s["theme"] = "Dark" if loaded["dark_theme"] else "Light"
    except (OSError, ValueError):
        pass
    s["app_profiles"] = clean_entries(s.get("app_profiles"))
    s["custom_presets"] = {k: v for k, v in clean_entries(s.get("custom_presets")).items()
                           if k not in PRESETS}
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


def sun_times(lat, lon, day):
    """Sunrise and sunset in local minutes after midnight (NOAA formulas).
    Returns 'night' or 'day' where the sun never rises or never sets."""
    lat = max(-89.5, min(89.5, lat))
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1)
    eq = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                   - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    lr = math.radians(lat)
    c = (math.cos(math.radians(90.833)) / (math.cos(lr) * math.cos(decl))
         - math.tan(lr) * math.tan(decl))
    if c > 1:
        return "night"
    if c < -1:
        return "day"
    ha = math.degrees(math.acos(c))
    offset = datetime.now().astimezone().utcoffset().total_seconds() / 60
    rise = (720 - 4 * (lon + ha) - eq + offset) % 1440
    sset = (720 - 4 * (lon - ha) - eq + offset) % 1440
    return rise, sset


def sun_is_night(lat, lon, now):
    t = sun_times(lat, lon, now.date())
    if t == "night":
        return True
    if t == "day":
        return False
    rise, sset = t
    return in_schedule(int(sset), int(rise), now.hour * 60 + now.minute)


def fmt_minutes(m):
    m = int(m) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def fmt_duration(seconds):
    minutes = int(seconds) // 60
    return f"{minutes // 60}h {minutes % 60:02d}m"


def parse_version(text):
    nums = re.findall(r"\d+", str(text))[:3]
    return tuple(int(n) for n in nums) if nums else None


class Stats:
    """Daily counters: breaks taken, breaks skipped, seconds the filter was on."""

    def __init__(self):
        self.data = {}
        try:
            with open(STATS_PATH, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            pass
        if not isinstance(self.data, dict):
            self.data = {}

    def today(self):
        d = self.data.get(date.today().isoformat())
        if not isinstance(d, dict):
            d = {"taken": 0, "skipped": 0, "filter_sec": 0}
            self.data[date.today().isoformat()] = d
        return d

    def add(self, field, n=1):
        d = self.today()
        d[field] = d.get(field, 0) + n

    def recent(self, days=7):
        rows = []
        for i in range(days):
            key = (date.today() - timedelta(days=i)).isoformat()
            d = self.data.get(key)
            d = d if isinstance(d, dict) else {}
            rows.append((key, d.get("taken", 0), d.get("skipped", 0), d.get("filter_sec", 0)))
        return rows

    def save(self):
        keys = sorted(self.data)[-60:]
        self.data = {k: self.data[k] for k in keys}
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(STATS_PATH, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
        except OSError as e:
            log.warning("Couldn't save stats: %s", e)


def make_tray_image(state):
    """The app logo for the tray: full color when on, gray when off, pause bars when paused."""
    try:
        base = Image.open(resource_path("eyecare.ico")).convert("RGBA").resize((64, 64), Image.LANCZOS)
    except (OSError, ValueError):
        log.info("Logo file not found; using a plain tray icon")
        base = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        ImageDraw.Draw(base).ellipse((6, 6, 58, 58), fill=(251, 146, 60, 255))
    if state == "off":
        gray = base.convert("RGB").convert("L")
        base = Image.merge("RGBA", (gray, gray, gray, base.getchannel("A")))
    elif state == "paused":
        d = ImageDraw.Draw(base)
        d.ellipse((28, 28, 63, 63), fill=(30, 41, 59, 255))
        for x in (37, 49):
            d.rectangle((x, 35, x + 6, 56), fill=(251, 191, 36, 255))
    return base


# ---------- app ----------
class EyeCareApp:
    def __init__(self, root, start_hidden):
        self.root = root
        root.title(f"EyeCare {APP_VERSION}")
        root.geometry("500x660")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.report_callback_exception = self.on_tk_error
        try:
            root.iconbitmap(default=resource_path("eyecare.ico"))
        except tk.TclError:
            log.info("Window icon not found; using the default icon")

        self.s = load_settings()
        self.s["autostart"] = autostart_enabled()
        self.profiles = self.s["app_profiles"]
        self.custom_presets = self.s["custom_presets"]
        self.stats = Stats()
        self.overlay = DimOverlay(root)
        self.q = queue.Queue()
        self.icon = None
        self.tray_images = {}
        self.tray_state = None
        self.filter_flag = self.s["filter_on"]  # thread-safe mirrors for the tray menu
        self.gray_flag = self.s["gray"] > 0
        self.pause_flag = False
        self.paused_until = None
        self.target = IDENTITY
        self.current = IDENTITY
        self.fade_job = None
        self.last_fg = ""
        self.ticks = 0
        self.break_active = False
        self.break_index = 0
        self._break = None
        self._quick = None
        self._quick_deadline = 0.0
        self._bed_toast = None
        self.bed_nudged_key = None
        self.bed_snooze_until = None
        self._welcome = None
        self.idle_counted = False
        self.reapply_burst = 0
        self.last_tick_time = time.time()
        self.screen_sig = screen_signature()
        self.was_locked = False
        self.update_url = RELEASES_URL
        self.update_busy = False
        self._loading = True
        self._autostart_state = self.s["autostart"]
        self._all_monitors = self.s["all_monitors"]

        self.v = {}
        for key, typ in VAR_TYPES.items():
            cls = {bool: tk.BooleanVar, int: tk.IntVar, str: tk.StringVar}[typ]
            self.v[key] = cls(value=self.s[key])
        self.seconds_left = max(1, self.get("work_min")) * 60

        self.look = eui.UI(root, self.s["theme"], self.s["accent_color"], self.s["roundness"],
                           self.s["animations"])
        self.build_ui()
        self.refresh_profiles()
        self.refresh_preset_lists()
        self.refresh_stats_view()
        self.update_sun_text()
        self.update_labels()
        self.widget_flag = self.s["widget_on"]
        self.widget = eyecare_widget.FloatingWidget(self, self.all_presets)
        self._loading = False
        for var in self.v.values():
            var.trace_add("write", self.on_change)

        log.info("EyeCare %s started (Python %s, %s, tray=%s, monitors=%d)", APP_VERSION,
                 platform.python_version(), platform.platform(), TRAY_OK, len(active_displays()))
        self.start_tray()
        if start_hidden and self.icon:
            root.withdraw()

        self.start_hotkeys()
        self.start_event_listeners()
        self.refresh_screen(force=True)
        self.widget.refresh()
        self.root.after(1000, self.poll)
        self.root.after(200, self.pump)
        self.root.after(6000, self.auto_check_updates)
        if not self.get("welcome_done") and not (start_hidden and self.icon):
            self.root.after(900, self.show_welcome)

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
        data["custom_presets"] = self.custom_presets
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError as e:
            log.warning("Couldn't save settings: %s", e)

    def ui(self, fn):
        """Run fn on the Tk thread (safe to call from the tray, hotkey or network thread)."""
        self.q.put(fn)

    def pump(self):
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(200, self.pump)

    # --- UI ---
    TABS = ("Filter", "Break", "Schedule", "Apps", "Stats", "Look", "General")

    def show_page(self, name):
        for page in self.pages.values():
            page.pack_forget()
        self.pages[name].pack(fill="both", expand=True)
        if name == "Stats":
            self.refresh_stats_view()

    def build_ui(self):
        look = self.look
        self.tabbar = look.tabs(self.root, self.TABS, self.show_page)
        self.tabbar.pack(fill="x", padx=10, pady=(10, 6))
        host = look.frame(self.root, "bg")
        host.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.pages = {name: look.frame(host, "bg") for name in self.TABS}

        def card(page, title=None):
            c = look.card(self.pages[page], title)
            c.pack(fill="x", pady=(0, 8))
            return c.inner

        def row(parent, pady=(6, 0)):
            r = look.frame(parent, "card")
            r.pack(fill="x", pady=pady)
            return r

        def pair(parent, text, make):
            r = row(parent)
            look.label(r, text).pack(side="left")
            w = make(r)
            w.pack(side="right")
            return w

        # Filter
        c = card("Filter", "Screen filter")
        look.toggle(c, "Enable blue light filter", self.v["filter_on"]).pack(anchor="w")
        self.warm_label, self.bright_label = tk.StringVar(), tk.StringVar()
        self.dim_label, self.gray_label = tk.StringVar(), tk.StringVar()
        for var, key, low, high in ((self.warm_label, "strength", 0, 100), (self.bright_label, "brightness", 30, 100),
                                    (self.dim_label, "extra_dim", 0, 80), (self.gray_label, "gray", 0, 100)):
            r = row(c, (8, 0))
            look.label(r, textvariable=var, width=17).pack(side="left")
            look.slider(r, self.v[key], low, high).pack(side="left", fill="x", expand=True)
        self.gray_hint = tk.StringVar(
            value="Extra dim goes darker than brightness alone. Grayscale removes color (Ctrl+Alt+G).")
        look.label(c, textvariable=self.gray_hint, role="muted", wraplength=420).pack(anchor="w", pady=(6, 0))

        c = card("Filter", "Presets")
        r = row(c, (0, 0))
        for name in PRESETS:
            look.button(r, name, lambda n=name: self.set_preset(n)).pack(side="left", expand=True, fill="x", padx=2)
        r = row(c, (8, 0))
        self.preset_var = tk.StringVar()
        self.preset_combo = look.combo(r, self.preset_var, [], chars=11)
        self.preset_combo.pack(side="left", padx=2)
        look.button(r, "Apply", self.apply_selected_preset).pack(side="left", padx=2)
        look.button(r, "Save current...", self.save_preset, kind="accent").pack(side="left", padx=2)
        look.button(r, "Delete", self.delete_preset).pack(side="left", padx=2)

        c = card("Filter", "Pause or fix the filter")
        r = row(c, (0, 0))
        for text, command in (("1 hour", lambda: self.pause_for(60)),
                              ("Until tomorrow", lambda: self.pause_for(until_tomorrow=True)),
                              ("Resume", self.resume), ("Fix screen", self.fix_screen)):
            look.button(r, text, command).pack(side="left", expand=True, fill="x", padx=2)
        self.source_text = tk.StringVar()
        look.label(c, textvariable=self.source_text, role="muted", wraplength=420).pack(anchor="w", pady=(8, 0))
        look.label(c, "Fix screen clears every effect and applies it again (Ctrl+Alt+R). "
                      "Use it if the screen ever looks wrong.", role="muted", wraplength=420).pack(anchor="w", pady=(4, 0))

        # Break
        c = card("Break", "Break reminders")
        look.toggle(c, "Remind me to rest my eyes", self.v["reminder_on"]).pack(anchor="w")
        look.toggle(c, "Play a sound", self.v["break_sound"]).pack(anchor="w", pady=(4, 0))
        pair(c, "Work (minutes)", lambda p: look.spin(p, self.v["work_min"], 1, 180, chars=4))
        pair(c, "Rest (seconds)", lambda p: look.spin(p, self.v["rest_sec"], 5, 300, chars=4))
        self.timer_text = tk.StringVar()
        look.label(c, textvariable=self.timer_text, role="muted", wraplength=420).pack(anchor="w", pady=(8, 0))
        look.button(c, "Take a break now", self.show_break, kind="accent").pack(anchor="w", pady=(8, 0))
        c = card("Break", "When I'm away")
        look.toggle(c, "Wait while I'm away from the PC", self.v["idle_on"]).pack(anchor="w")
        pair(c, "Count as a break after (minutes)", lambda p: look.spin(p, self.v["idle_min"], 1, 60, chars=4))
        c = card("Break", "Bedtime")
        look.toggle(c, "Nudge me at bedtime and dim until 05:00", self.v["bedtime_on"]).pack(anchor="w")
        pair(c, "Bedtime (HH:MM)", lambda p: look.entry(p, self.v["bedtime_time"], chars=7))
        pair(c, "Extra dim overnight (%)", lambda p: look.spin(p, self.v["bedtime_dim"], 0, 60, step=5, chars=3))

        # Schedule
        c = card("Schedule", "Automatic preset")
        look.toggle(c, "Switch preset automatically", self.v["schedule_on"]).pack(anchor="w")
        pair(c, "Mode", lambda p: look.combo(p, self.v["schedule_mode"], [MODE_CUSTOM, MODE_SUN], chars=16))
        self.sched_combo = pair(c, "Preset during that time",
                                lambda p: look.combo(p, self.v["schedule_preset"], [], chars=12))
        c = card("Schedule", "Custom times")
        pair(c, "From (HH:MM)", lambda p: look.entry(p, self.v["schedule_start"], chars=7))
        pair(c, "Until (HH:MM)", lambda p: look.entry(p, self.v["schedule_end"], chars=7))
        c = card("Schedule", "Sunset to sunrise")
        pair(c, "Latitude", lambda p: look.entry(p, self.v["latitude"], chars=10))
        pair(c, "Longitude", lambda p: look.entry(p, self.v["longitude"], chars=10))
        self.sun_text = tk.StringVar()
        look.label(c, textvariable=self.sun_text, role="muted", wraplength=420).pack(anchor="w", pady=(8, 0))
        look.label(c, "Find your coordinates by searching your city on Google Maps. "
                      "East and north are positive.", role="muted", wraplength=420).pack(anchor="w", pady=(4, 0))

        # Apps
        c = card("Apps", "App profiles")
        look.label(c, "While one of these apps is focused, its settings replace the schedule "
                      "and your manual settings.", role="muted", wraplength=420).pack(anchor="w", pady=(0, 6))
        panel = look.panel(c)
        panel.pack(fill="x")
        self.tree = look.tree(panel.inner, ("exe", "temp", "bright", "gray"),
                              ("App", "Temperature", "Brightness", "Gray"), (150, 100, 90, 60), 4)
        self.tree.pack(fill="x")
        self.tree.bind("<<TreeviewSelect>>", self.on_tree_select)
        self.exe_var = tk.StringVar()
        self.p_kelvin = tk.IntVar(value=6500)
        self.p_bright = tk.IntVar(value=100)
        self.p_gray = tk.IntVar(value=0)
        r = row(c, (8, 0))
        look.button(r, "Detect in 3s", self.detect_app).pack(side="right", padx=(6, 0))
        look.entry(r, self.exe_var, chars=20).pack(side="left", fill="x", expand=True)
        r = row(c, (8, 0))
        look.label(r, "Kelvin").pack(side="left")
        look.spin(r, self.p_kelvin, 2700, 6500, step=100, chars=4).pack(side="left", padx=(6, 16))
        look.label(r, "Brightness").pack(side="left")
        look.spin(r, self.p_bright, 30, 100, chars=3).pack(side="left", padx=6)
        r = row(c, (8, 0))
        look.label(r, "Gray %").pack(side="left")
        look.spin(r, self.p_gray, 0, 100, step=10, chars=3).pack(side="left", padx=(6, 16))
        look.button(r, "Add / update", self.add_profile, kind="accent").pack(side="left", padx=2)
        look.button(r, "Remove selected", self.remove_profile).pack(side="left", padx=2)
        self.detect_text = tk.StringVar()
        look.label(c, textvariable=self.detect_text, role="muted").pack(anchor="w", pady=(8, 0))

        # Stats
        c = card("Stats", "Today")
        self.today_text = tk.StringVar()
        look.label(c, textvariable=self.today_text, wraplength=420).pack(anchor="w")
        c = card("Stats", "Last 7 days")
        panel = look.panel(c)
        panel.pack(fill="x")
        self.stats_tree = look.tree(panel.inner, ("date", "taken", "skipped", "filter"),
                                    ("Date", "Breaks", "Skipped", "Filter on"), (110, 80, 80, 110), 7)
        self.stats_tree.pack(fill="x")
        look.label(c, "Stats are stored on this PC only (stats.json next to your settings).",
                   role="muted", wraplength=420).pack(anchor="w", pady=(8, 0))

        # Look
        c = card("Look", "Theme")
        look.chips(c, self.v["theme"]).pack(fill="x")
        r = row(c, (12, 0))
        look.label(r, "Accent color").pack(side="left")
        look.button(r, "Reset", self.reset_accent).pack(side="right")
        look.button(r, "Choose...", self.choose_accent).pack(side="right", padx=6)
        self.accent_label = tk.StringVar()
        look.label(r, textvariable=self.accent_label, role="muted").pack(side="right", padx=4)
        look.swatch(r).pack(side="right", padx=6)
        c = card("Look", "Floating button")
        self.widget_label = tk.StringVar()
        r = row(c, (0, 0))
        look.label(r, textvariable=self.widget_label, width=17).pack(side="left")
        look.slider(r, self.v["widget_opacity"], 20, 100).pack(side="left", fill="x", expand=True)
        look.label(c, "Hides at a screen edge. Move the mouse there and it slides out. "
                      "Drag it to move it to another edge.", role="muted", wraplength=420).pack(anchor="w", pady=(4, 0))
        c = card("Look", "Shape and motion")
        self.round_label = tk.StringVar()
        r = row(c, (0, 0))
        look.label(r, textvariable=self.round_label, width=17).pack(side="left")
        look.slider(r, self.v["roundness"], 0, 100).pack(side="left", fill="x", expand=True)
        look.label(c, "0 is sharp corners, 100 is fully round.", role="muted").pack(anchor="w", pady=(4, 8))
        look.toggle(c, "Smooth animations", self.v["animations"]).pack(anchor="w")

        # General
        c = card("General", "Startup and behavior")
        for text, key in (("Floating button", "widget_on"), ("Start with Windows", "autostart"), ("Start hidden in the tray", "start_minimized"),
                          ("Smooth fade between settings", "smooth_fade"), ("Apply to all monitors", "all_monitors")):
            look.toggle(c, text, self.v[key]).pack(anchor="w", pady=(0, 3))
        c = card("General", "Backup and updates")
        r = row(c, (0, 0))
        look.button(r, "Export settings...", self.export_settings).pack(side="left", padx=(0, 6))
        look.button(r, "Import settings...", self.import_settings).pack(side="left")
        look.toggle(c, "Check for updates on GitHub", self.v["update_check"]).pack(anchor="w", pady=(10, 0))
        r = row(c, (6, 0))
        look.button(r, "Check now", lambda: self.check_updates(manual=True)).pack(side="left", padx=(0, 6))
        look.button(r, "Open download page", lambda: webbrowser.open(self.update_url)).pack(side="left")
        self.update_status = tk.StringVar(value=f"EyeCare v{APP_VERSION}")
        look.label(c, textvariable=self.update_status, role="muted", wraplength=420).pack(anchor="w", pady=(6, 0))
        c = card("General", "Help")
        r = row(c, (0, 0))
        look.button(r, "Open log folder", self.open_log_folder).pack(side="left", padx=(0, 6))
        look.button(r, "Copy diagnostics", self.copy_diagnostics).pack(side="left", padx=(0, 6))
        look.button(r, "Show welcome", self.show_welcome).pack(side="left")
        self.hotkey_text = tk.StringVar(
            value="Hotkeys: Ctrl+Alt+E on/off, Up/Down brightness, P pause, G grayscale, R fix screen")
        look.label(c, textvariable=self.hotkey_text, role="muted", wraplength=420).pack(anchor="w", pady=(8, 0))
        note = ("Closing this window hides EyeCare in the system tray. Use the tray icon's Quit to exit."
                if TRAY_OK else
                "Tray icon unavailable (install pystray and pillow). Closing the window exits the app.")
        look.label(c, note, role="muted", wraplength=420).pack(anchor="w", pady=(4, 0))

        self.show_page("Filter")

    def choose_accent(self):
        from tkinter import colorchooser
        _rgb, hexcode = colorchooser.askcolor(color=self.look.colors["accent"], parent=self.root,
                                              title="Accent color")
        if hexcode:
            self.v["accent_color"].set(hexcode)

    def reset_accent(self):
        self.v["accent_color"].set("")

    def update_labels(self):
        self.warm_label.set(f"Warmth: {kelvin_of(self.get('strength'))} K")
        self.bright_label.set(f"Brightness: {self.get('brightness')}%")
        self.dim_label.set(f"Extra dim: {self.get('extra_dim')}%")
        self.gray_label.set(f"Grayscale: {self.get('gray')}%")
        self.round_label.set(f"Roundness: {self.get('roundness')}%")
        self.widget_label.set(f"Opacity: {self.get('widget_opacity')}%")
        accent = self.get("accent_color")
        self.accent_label.set(accent if eui.valid_hex(accent) else "Theme default")

    # --- filter logic ---
    def foreground(self):
        exe = foreground_exe()
        if not exe or exe == OWN_EXE:
            return self.last_fg
        self.last_fg = exe
        return exe

    def latlon(self):
        try:
            lat, lon = float(self.get("latitude")), float(self.get("longitude"))
        except ValueError:
            return None
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
        return None

    def all_presets(self):
        presets = dict(PRESETS)
        for name, p in list(self.custom_presets.items()):
            presets[name] = (p["strength"], p["brightness"], p.get("dim", 0), p.get("gray", 0))
        return presets

    def bedtime_active(self, now=None):
        if not self.get("bedtime_on"):
            return False
        now = now or datetime.now()
        return in_schedule(parse_hm(self.get("bedtime_time")), BEDTIME_END, now.hour * 60 + now.minute)

    def effective(self):
        st, br, dim, gray, source = self._base_effective()
        if self.bedtime_active() and not source.startswith(("Paused", "App profile")):
            st, dim = max(st, BEDTIME_WARMTH), max(dim, self.get("bedtime_dim"))
            source += " + bedtime dimming"
        return st, br, dim, gray, source

    def _base_effective(self):
        now = datetime.now()
        if self.paused_until:
            if now < self.paused_until:
                return 0, 100, 0, 0, f"Paused until {self.paused_until:%H:%M}"
            self.paused_until = None
            self.pause_flag = False
        exe = self.foreground()
        if exe in self.profiles:
            p = self.profiles[exe]
            return (p["strength"], p["brightness"], p.get("dim", 0), p.get("gray", 0),
                    f"App profile: {exe}")
        if self.get("schedule_on"):
            if self.get("schedule_mode") == MODE_SUN:
                ll = self.latlon()
                night = ll is not None and sun_is_night(ll[0], ll[1], now)
            else:
                night = in_schedule(parse_hm(self.get("schedule_start")),
                                    parse_hm(self.get("schedule_end")),
                                    now.hour * 60 + now.minute)
            if night:
                name = self.get("schedule_preset")
                st, br, dim, gray = self.all_presets().get(name, PRESETS["Night"])
                return st, br, dim, gray, f"Schedule: {name} preset"
        gray = self.get("gray")  # grayscale has its own slider, independent of the filter switch
        if self.get("filter_on"):
            return self.get("strength"), self.get("brightness"), self.get("extra_dim"), gray, "Manual settings"
        return 0, 100, 0, gray, ("Grayscale only" if gray else "Filter off")

    def apply_current(self):
        apply_filter(self.current[0], self.current[1], self.get("all_monitors"))
        self.overlay.set(self.current[2])
        set_grayscale(self.current[3])

    def set_target(self, t):
        if t == self.target:
            return
        self.target = t
        if not self.get("smooth_fade"):
            self.cancel_fade()
            self.current = t
            self.apply_current()
        elif self.fade_job is None:
            self.fade_step()

    def cancel_fade(self):
        if self.fade_job is not None:
            self.root.after_cancel(self.fade_job)
            self.fade_job = None

    def fade_step(self):
        self.fade_job = None
        new, done = [], True
        for cur, tgt in zip(self.current, self.target):
            diff = tgt - cur
            if abs(diff) <= FADE_STEP:
                new.append(tgt)
            else:
                new.append(cur + (FADE_STEP if diff > 0 else -FADE_STEP))
                done = False
        self.current = tuple(new)
        self.apply_current()
        if not done:
            self.fade_job = self.root.after(FADE_MS, self.fade_step)

    def refresh_screen(self, force=False):
        st, br, dim, gray, source = self.effective()
        self.source_text.set(f"Active: {source}")
        self.set_target((st, br, dim, gray))
        if force:
            self.apply_current()
        elif self.reapply_burst > 0:  # after sleep, unlock or a monitor change
            self.reapply_burst -= 1
            self.apply_current()
        elif self.ticks % 5 == 0:     # Windows or drivers can reset the ramp at any time
            self.apply_current()
        self.update_tray_state()

    def watch_system(self):
        """Notice sleep/wake, unlock and monitor changes, and re-apply the filter."""
        now_t = time.time()
        gap = now_t - self.last_tick_time
        self.last_tick_time = now_t
        sig = screen_signature()
        locked = desktop_locked()
        changed = sig != self.screen_sig
        if gap > 5 or changed or (self.was_locked and not locked):
            active_displays(force=True)
            reset_gamma_limit()
            if changed:
                self.overlay.fit()
                self.widget.keep_on_screen()
            self.reapply_burst = 6
        self.screen_sig = sig
        self.was_locked = locked

    # --- presets ---
    def refresh_preset_lists(self):
        names = list(self.all_presets())
        self.preset_combo["values"] = names
        self.sched_combo["values"] = names
        if self.preset_var.get() not in names:
            self.preset_var.set("")

    def set_preset(self, name):
        presets = self.all_presets()
        if name not in presets:
            return
        self.resume()
        st, br, dim, gray = presets[name]
        self.v["strength"].set(st)
        self.v["brightness"].set(br)
        self.v["extra_dim"].set(dim)
        self.v["gray"].set(gray)
        self.v["filter_on"].set((st, br, dim) != IDENTITY[:3])

    def apply_selected_preset(self):
        self.set_preset(self.preset_var.get())

    def save_preset(self):
        name = simpledialog.askstring("Save preset", "Name for this preset:", parent=self.root)
        if not name:
            return
        name = name.strip()[:30]
        if not name or name in PRESETS:
            messagebox.showwarning("Preset name", "Pick a name other than Normal, Reading, Night or Grayscale.",
                                   parent=self.root)
            return
        self.custom_presets[name] = {"strength": self.get("strength"),
                                     "brightness": self.get("brightness"),
                                     "dim": self.get("extra_dim"),
                                     "gray": self.get("gray")}
        self.refresh_preset_lists()
        self.preset_var.set(name)
        self.save()

    def delete_preset(self):
        name = self.preset_var.get()
        if name in self.custom_presets:
            del self.custom_presets[name]
            self.preset_var.set("")
            self.refresh_preset_lists()
            self.save()
            self.refresh_screen(force=True)
        else:
            messagebox.showinfo("Delete preset", "Choose one of your own presets to delete.",
                                parent=self.root)

    def toggle_gray(self):
        self.resume()
        self.v["gray"].set(0 if self.get("gray") > 0 else 100)

    def toggle_filter(self):
        if self.paused_until:
            self.resume()
            return
        self.v["filter_on"].set(not self.get("filter_on"))

    def nudge_brightness(self, delta):
        self.resume()
        self.v["filter_on"].set(True)
        self.v["brightness"].set(max(30, min(100, self.get("brightness") + delta)))

    def pause_for(self, minutes=None, until_tomorrow=False):
        now = datetime.now()
        if until_tomorrow:
            t = now.replace(hour=6, minute=0, second=0, microsecond=0)
            if t <= now:
                t += timedelta(days=1)
        else:
            t = now + timedelta(minutes=minutes)
        self.paused_until = t
        self.pause_flag = True
        self.refresh_screen(force=True)

    def resume(self):
        if self.paused_until:
            self.paused_until = None
            self.pause_flag = False
            self.refresh_screen(force=True)

    def toggle_pause(self):
        if self.paused_until:
            self.resume()
        else:
            self.pause_for(60)

    def on_change(self, *_):
        if self._loading:
            return
        self.filter_flag = bool(self.get("filter_on"))
        self.gray_flag = self.get("gray") > 0
        self.widget_flag = bool(self.get("widget_on"))
        self.seconds_left = min(self.seconds_left, max(1, self.get("work_min")) * 60)

        want = bool(self.get("autostart"))
        if want != self._autostart_state:
            if set_autostart(want):
                self._autostart_state = want
            else:
                self.v["autostart"].set(self._autostart_state)

        all_mon = bool(self.get("all_monitors"))
        if all_mon != self._all_monitors:
            reset_screen()  # clear every monitor before switching mode
            self._all_monitors = all_mon

        self.look.configure(theme=self.get("theme"), accent=self.get("accent_color"),
                            roundness=self.get("roundness"), animations=self.get("animations"))

        self.save()
        self.update_labels()
        self.update_sun_text()
        self.refresh_screen(force=True)
        self.widget.refresh()

    def update_sun_text(self):
        ll = self.latlon()
        if ll is None:
            text = "Enter a valid latitude and longitude."
        else:
            t = sun_times(ll[0], ll[1], date.today())
            if t == "night":
                text = "The sun does not rise today at this location."
            elif t == "day":
                text = "The sun does not set today at this location."
            else:
                text = f"Today: sunrise {fmt_minutes(t[0])}, sunset {fmt_minutes(t[1])}"
        self.sun_text.set(text)

    # --- main loop ---
    def poll(self):
        self.ticks += 1
        self.watch_system()
        self.refresh_screen()
        if grayscale_unavailable():
            self.gray_hint.set("Grayscale isn't available on this PC. Details are in the log.")
        if self.target != IDENTITY:
            self.stats.add("filter_sec")

        work = max(1, self.get("work_min")) * 60
        if not self.get("reminder_on"):
            self.timer_text.set("Reminders are off")
            self.seconds_left = work
        elif self.break_active:
            self.timer_text.set("Break in progress")
        else:
            idle = idle_seconds() if self.get("idle_on") else 0.0
            if idle >= IDLE_PAUSE_S:
                if idle >= max(1, self.get("idle_min")) * 60:
                    if not self.idle_counted:
                        self.idle_counted = True
                        self.stats.add("taken")
                        self.refresh_stats_view()
                    self.seconds_left = work
                    self.timer_text.set("You were away, so that counts as a break")
                else:
                    self.timer_text.set("Timer paused while you're away")
            else:
                self.idle_counted = False
                self.seconds_left -= 1
                m, s = divmod(max(self.seconds_left, 0), 60)
                self.timer_text.set(f"Next break in {m:02d}:{s:02d}")
                if self.seconds_left <= 0:
                    self.show_break()

        if self.ticks % 60 == 0:
            self.stats.save()
            self.update_sun_text()
        if self.ticks % 120 == 0:
            relax_gamma_limit()
        self.check_bedtime()
        self.widget.refresh()
        if self._quick is not None and time.time() > self._quick_deadline:
            self.close_quick_panel()
        if self.ticks % 10 == 0:
            self.refresh_stats_view()
        self.root.after(1000, self.poll)

    def beep(self, kind):
        if self.get("break_sound"):
            try:
                winsound.MessageBeep(kind)
            except RuntimeError:
                pass

    def show_break(self):
        if self.break_active:
            return
        self.break_active = True
        rest = max(5, self.get("rest_sec"))
        first = self.break_index % len(BREAK_TIPS)
        self.break_index += 1
        self.beep(winsound.MB_ICONASTERISK)

        look, c = self.look, self.look.colors
        w, h = 460, 250
        win = tk.Toplevel(self.root)
        win.attributes("-topmost", True)
        win.overrideredirect(True)
        key = c["key"]
        try:
            win.attributes("-transparentcolor", key)  # rounded corners on Windows
        except tk.TclError:
            pass
        win.configure(bg=key)
        win.geometry(f"{w}x{h}+{(win.winfo_screenwidth() - w) // 2}+{(win.winfo_screenheight() - h) // 2}")
        cv = tk.Canvas(win, width=w, height=h, bg=key, highlightthickness=0, bd=0)
        cv.pack()
        keep = []  # images must stay referenced while the popup is open
        panel = look.shape(w, h, look.r_card(), c["card"], c["accent"], 2)
        keep.append(panel)
        cv.create_image(0, 0, image=panel, anchor="nw")
        cv.create_text(w / 2, 44, text="Time to rest your eyes", fill=c["text"], font=look.font(16, True))
        tip = cv.create_text(w / 2, 82, text=BREAK_TIPS[first], fill=c["muted"], font=look.font(11), width=w - 60)
        count = cv.create_text(w / 2, 136, text=str(rest), fill=c["accent"], font=look.font(30, True))
        bar_x, bar_y, bar_w, bar_h = 40, 172, w - 80, 8
        track = look.shape(bar_w, bar_h, look.r_ctl(bar_h), c["trough"])
        keep.append(track)
        cv.create_image(bar_x, bar_y, image=track, anchor="nw")
        fill = cv.create_image(bar_x, bar_y, anchor="nw")
        state = {"t0": time.time(), "job": None, "fill": None}

        def finish(skipped):
            if state["job"]:
                win.after_cancel(state["job"])
            win.destroy()
            self.break_active = False
            self._break = None
            self.stats.add("skipped" if skipped else "taken")
            if not skipped:
                self.beep(winsound.MB_OK)
            self.seconds_left = max(1, self.get("work_min")) * 60
            self.refresh_stats_view()

        skip = look.button(cv, "Skip", lambda: finish(True), bgkey="card", width=110)
        cv.create_window(w / 2, 214, window=skip)

        def tick():
            elapsed = time.time() - state["t0"]
            if elapsed >= rest:
                finish(False)
                return
            cv.itemconfigure(count, text=str(int(math.ceil(rest - elapsed))))
            step = min(len(BREAK_TIPS) - 1, int(elapsed * len(BREAK_TIPS) / rest))
            cv.itemconfigure(tip, text=BREAK_TIPS[(first + step) % len(BREAK_TIPS)])
            fw = max(bar_h, int(bar_w * elapsed / rest))
            state["fill"] = eui.ImageTk.PhotoImage(
                eui.render_round_rect(fw, bar_h, look.r_ctl(bar_h), c["accent"]), master=self.root)
            cv.itemconfigure(fill, image=state["fill"])
            state["job"] = win.after(50, tick)

        self._break = {"window": win, "finish": finish}
        tick()

    # --- stats view ---
    def refresh_stats_view(self):
        today = self.stats.today()
        self.today_text.set(
            f"Today: {today.get('taken', 0)} breaks taken, {today.get('skipped', 0)} skipped, "
            f"filter on for {fmt_duration(today.get('filter_sec', 0))}")
        self.stats_tree.delete(*self.stats_tree.get_children())
        for key, taken, skipped, sec in self.stats.recent(7):
            self.stats_tree.insert("", "end", values=(key, taken, skipped, fmt_duration(sec)))

    # --- app profiles ---
    def refresh_profiles(self):
        self.tree.delete(*self.tree.get_children())
        for exe, p in sorted(self.profiles.items()):
            self.tree.insert("", "end", iid=exe,
                             values=(exe, f"{kelvin_of(p['strength'])} K", p["brightness"],
                                     f"{p.get('gray', 0)}%"))

    def on_tree_select(self, _event=None):
        sel = self.tree.selection()
        if sel and sel[0] in self.profiles:
            p = self.profiles[sel[0]]
            self.exe_var.set(sel[0])
            self.p_kelvin.set(kelvin_of(p["strength"]))
            self.p_bright.set(p["brightness"])
            self.p_gray.set(p.get("gray", 0))

    def add_profile(self):
        exe = self.exe_var.get().strip().lower()
        if not exe:
            return
        if not exe.endswith(".exe"):
            exe += ".exe"
        try:
            warmth = warmth_of(int(self.p_kelvin.get()))
            bright = max(30, min(100, int(self.p_bright.get())))
            gray = max(0, min(100, int(self.p_gray.get())))
        except (tk.TclError, ValueError):
            return
        self.profiles[exe] = {"strength": warmth, "brightness": bright, "dim": 0, "gray": gray}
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

    # --- import / export ---
    def export_settings(self):
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Export settings", defaultextension=".json",
            initialfile="eyecare-settings.json", filetypes=[("JSON file", "*.json")])
        if not path:
            return
        data = {k: self.get(k) for k in EXPORT_KEYS}
        data["app_profiles"] = self.profiles
        data["custom_presets"] = self.custom_presets
        data["exported_by"] = f"EyeCare {APP_VERSION}"
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError as e:
            log.warning("Export failed: %s", e)
            messagebox.showerror("Export failed", str(e), parent=self.root)
            return
        messagebox.showinfo("Export", "Settings exported.", parent=self.root)

    def coerce(self, key, value):
        typ = VAR_TYPES[key]
        if typ is bool:
            if isinstance(value, bool):
                return value
            raise ValueError(key)
        if typ is int:
            low, high = LIMITS.get(key, (-10 ** 9, 10 ** 9))
            return int(clamp(int(float(value)), low, high))
        text = str(value)
        if key == "schedule_mode" and text not in (MODE_CUSTOM, MODE_SUN):
            raise ValueError(key)
        if key == "theme" and text not in eui.THEMES:
            raise ValueError(key)
        if key == "bedtime_time" and parse_hm(text) is None:
            raise ValueError(key)
        if key == "accent_color" and text and not eui.valid_hex(text):
            raise ValueError(key)
        return text

    def import_settings(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="Import settings", filetypes=[("JSON file", "*.json")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("not a settings file")
        except (OSError, ValueError) as e:
            log.warning("Import failed: %s", e)
            messagebox.showerror("Import failed", f"Couldn't read that file.\n\n{e}", parent=self.root)
            return
        self._loading = True  # apply everything first, then react once
        try:
            for key in EXPORT_KEYS:
                if key in data:
                    try:
                        self.v[key].set(self.coerce(key, data[key]))
                    except (ValueError, TypeError, tk.TclError):
                        pass
            if "app_profiles" in data:
                self.profiles.clear()
                self.profiles.update(clean_entries(data["app_profiles"]))
            if "custom_presets" in data:
                self.custom_presets.clear()
                self.custom_presets.update({k: v for k, v in clean_entries(data["custom_presets"]).items()
                                            if k not in PRESETS})
        finally:
            self._loading = False
        self.refresh_profiles()
        self.refresh_preset_lists()
        self.on_change()
        messagebox.showinfo("Import", "Settings imported.", parent=self.root)

    # --- updates ---
    def auto_check_updates(self):
        if self.get("update_check"):
            self.check_updates()
        self.root.after(24 * 3600 * 1000, self.auto_check_updates)

    def check_updates(self, manual=False):
        if self.update_busy:
            return
        self.update_busy = True
        if manual:
            self.update_status.set("Checking for updates...")

        def work():
            try:
                req = urllib.request.Request(
                    f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
                    headers={"User-Agent": "EyeCare", "Accept": "application/vnd.github+json"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    data = json.load(resp)
                result = ("ok", str(data.get("tag_name", "")), str(data.get("html_url", "")))
            except urllib.error.HTTPError as e:
                log.info("Update check: HTTP %s", e.code)
                result = ("none",) if e.code == 404 else ("error",)
            except Exception as e:
                log.info("Update check failed: %s", e)
                result = ("error",)
            self.ui(lambda: self.finish_update_check(result, manual))

        threading.Thread(target=work, daemon=True).start()

    def finish_update_check(self, result, manual):
        self.update_busy = False
        if result[0] == "ok":
            latest, mine = parse_version(result[1]), parse_version(APP_VERSION)
            if result[2].startswith("https://github.com/"):
                self.update_url = result[2]
            if latest and mine and latest > mine:
                self.update_status.set(f"New version {result[1]} is available. "
                                       f"You have v{APP_VERSION}.")
                if self.icon:
                    try:
                        self.icon.notify(f"Version {result[1]} is ready to download.",
                                         "EyeCare update available")
                    except Exception:
                        pass
            else:
                self.update_status.set(f"You're up to date (v{APP_VERSION}).")
        elif manual:
            self.update_status.set("No releases found yet." if result[0] == "none"
                                   else "Couldn't check for updates. Are you online?")

    # --- hotkeys ---
    def start_hotkeys(self):
        mods = MOD_CONTROL | MOD_ALT
        bindings = [
            (1, mods, 0x45, "Ctrl+Alt+E"),
            (2, mods, 0x26, "Ctrl+Alt+Up"),
            (3, mods, 0x28, "Ctrl+Alt+Down"),
            (4, mods, 0x50, "Ctrl+Alt+P"),
            (5, mods, 0x47, "Ctrl+Alt+G"),
            (6, mods, 0x52, "Ctrl+Alt+R"),
        ]
        self.hotkeys = Hotkeys(bindings, lambda hid: self.ui(lambda: self.on_hotkey(hid)))
        self.hotkeys.start()
        self.root.after(800, self.check_hotkeys)

    def check_hotkeys(self):
        if self.hotkeys.failed:
            log.warning("Hotkeys already used by another program: %s", ", ".join(self.hotkeys.failed))
            self.hotkey_text.set("Already used by another program: " + ", ".join(self.hotkeys.failed))

    def on_hotkey(self, hid):
        if hid == 1:
            self.toggle_filter()
        elif hid == 2:
            self.nudge_brightness(10)
        elif hid == 3:
            self.nudge_brightness(-10)
        elif hid == 4:
            self.toggle_pause()
        elif hid == 5:
            self.toggle_gray()
        elif hid == 6:
            self.fix_screen()

    # --- tray / window ---
    def start_tray(self):
        if not TRAY_OK:
            return
        self.tray_images = {s: make_tray_image(s) for s in ("on", "off", "paused")}

        def act(fn):
            return lambda icon, item: self.ui(fn)

        def preset_action(name):
            return lambda icon, item: self.ui(lambda: self.set_preset(name))

        def preset_items():
            return (pystray.MenuItem(name, preset_action(name)) for name in list(self.all_presets()))

        menu = pystray.Menu(
            pystray.MenuItem("Quick settings", act(self.toggle_quick_panel), default=True),
            pystray.MenuItem("Open EyeCare", act(self.show_window)),
            pystray.MenuItem("Filter enabled", act(self.toggle_filter), checked=lambda item: self.filter_flag),
            pystray.MenuItem("Grayscale (reading mode)", act(self.toggle_gray), checked=lambda item: self.gray_flag),
            pystray.MenuItem("Floating button",
                             act(lambda: self.v["widget_on"].set(not self.get("widget_on"))),
                             checked=lambda item: self.widget_flag),
            pystray.MenuItem("Pause filter", pystray.Menu(
                pystray.MenuItem("For 1 hour", act(lambda: self.pause_for(60))),
                pystray.MenuItem("Until tomorrow morning", act(lambda: self.pause_for(until_tomorrow=True))),
                pystray.MenuItem("Resume now", act(self.resume), enabled=lambda item: self.pause_flag),
            )),
            pystray.MenuItem("Presets", pystray.Menu(preset_items)),
            pystray.MenuItem("Take a break now", act(self.show_break)),
            pystray.MenuItem("Fix screen (reset)", act(self.fix_screen)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", act(self.quit_app)),
        )
        try:
            self.icon = pystray.Icon(APP_NAME, self.tray_images["off"], "EyeCare", menu)
            self.icon.run_detached()
        except Exception:
            log.exception("Tray icon failed to start")
            self.icon = None

    def update_tray_state(self):
        if not self.icon:
            return
        if self.paused_until:
            state, label = "paused", "paused"
        elif self.target != IDENTITY:
            state, label = "on", "filter on"
        else:
            state, label = "off", "filter off"
        if state != self.tray_state:
            self.tray_state = state
            try:
                self.icon.icon = self.tray_images[state]
                self.icon.title = f"EyeCare ({label})"
            except Exception:
                pass

    def start_event_listeners(self):
        """Lets a second launch control this copy: the pinned shortcut opens the window,
        and the installer asks the app to quit before updating or removing it."""
        for name, action in ((SHOW_EVENT_NAME, self.show_window), (QUIT_EVENT_NAME, self.quit_app)):
            handle = kernel32.CreateEventW(None, False, False, name)
            if handle:
                threading.Thread(target=self._wait_event, args=(handle, action), daemon=True).start()

    def _wait_event(self, handle, action):
        while True:
            if kernel32.WaitForSingleObject(handle, 0xFFFFFFFF) == 0:  # WAIT_OBJECT_0
                self.ui(action)
            else:
                time.sleep(1)  # unexpected result: don't spin

    def on_tk_error(self, exc_type, exc, tb):
        log.error("Error in a button or timer", exc_info=(exc_type, exc, tb))

    def open_log_folder(self):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            os.startfile(CONFIG_DIR)
        except OSError as e:
            messagebox.showerror("Open folder", str(e), parent=self.root)

    def diagnostics_text(self):
        lines = [
            f"EyeCare {APP_VERSION}",
            f"Python {platform.python_version()} on {platform.platform()}",
            f"Packaged exe: {bool(getattr(sys, 'frozen', False))}, tray icon available: {TRAY_OK}",
            f"Monitors: {len(active_displays())}, color limit learned: {_floor:.2f}",
            "", "Settings (location left out):",
        ]
        for key in sorted(VAR_TYPES):
            if key not in ("latitude", "longitude"):
                lines.append(f"  {key} = {self.get(key)}")
        lines.append(f"  app profiles: {len(self.profiles)}, custom presets: {len(self.custom_presets)}")
        lines += ["", "Recent log:"]
        try:
            with open(LOG_PATH, encoding="utf-8", errors="replace") as f:
                tail = f.readlines()[-80:]
        except OSError:
            tail = ["(no log yet)\n"]
        return "\n".join(lines) + "\n" + "".join(tail)

    def copy_diagnostics(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.diagnostics_text())
        self.root.update()
        messagebox.showinfo("Copied", "Diagnostic info copied. Paste it into your message.", parent=self.root)

    def show_window(self):
        self.close_quick_panel()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        if not self.get("welcome_done") and self._welcome is None:
            self.root.after(400, self.show_welcome)

    # --- fix screen ---
    def fix_screen(self):
        """Clear every effect and apply it again from scratch, in case the screen gets stuck."""
        log.info("Fix screen requested")
        reset_gamma_limit()
        active_displays(force=True)
        self.cancel_fade()
        self.overlay.destroy()
        reset_screen()
        self.target = self.current = IDENTITY
        self.reapply_burst = 4
        self.refresh_screen(force=True)
        if self.icon:
            try:
                self.icon.notify("Screen refreshed", "EyeCare")
            except Exception:
                pass

    # --- quick settings panel (click the tray icon) ---
    def toggle_quick_panel(self):
        if self._quick is not None:
            self.close_quick_panel()
        else:
            self.open_quick_panel()

    def close_quick_panel(self):
        if self._quick is not None:
            try:
                self._quick.destroy()
            except tk.TclError:
                pass
            self._quick = None
            self.look.prune()

    def _quick_focus_check(self):
        if self._quick is None:
            return
        try:
            focused = self._quick.focus_displayof()
        except (KeyError, tk.TclError):
            focused = None
        if focused is None:
            self.close_quick_panel()

    def open_quick_panel(self):
        self.widget.close_panel()
        look, c = self.look, self.look.colors
        pop = tk.Toplevel(self.root)
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        try:
            pop.attributes("-transparentcolor", c["key"])  # rounded corners on Windows
        except tk.TclError:
            pass
        pop.configure(bg=c["key"])
        card = look.card(pop, None, "key", pad=14)
        card.pack()
        body = card.inner
        head = look.frame(body, "card")
        head.pack(fill="x")
        look.label(head, "EyeCare", role="title").pack(side="left")
        look.button(head, "Open", self.show_window, height=28, width=70).pack(side="right")
        for var, key, low, high in ((self.warm_label, "strength", 0, 100), (self.bright_label, "brightness", 30, 100),
                                    (self.dim_label, "extra_dim", 0, 80), (self.gray_label, "gray", 0, 100)):
            r = look.frame(body, "card")
            r.pack(fill="x", pady=(8, 0))
            look.label(r, textvariable=var, width=17).pack(side="left")
            look.slider(r, self.v[key], low, high).pack(side="left", fill="x", expand=True)
        r = look.frame(body, "card")
        r.pack(fill="x", pady=(10, 0))
        for name in PRESETS:
            look.button(r, name, lambda n=name: self.set_preset(n), height=30).pack(
                side="left", expand=True, fill="x", padx=2)
        r = look.frame(body, "card")
        r.pack(fill="x", pady=(6, 0))
        look.button(r, "Pause 1 hour", lambda: self.pause_for(60), height=30).pack(
            side="left", expand=True, fill="x", padx=2)
        look.button(r, "Fix screen", self.fix_screen, height=30).pack(side="left", expand=True, fill="x", padx=2)

        pop.update_idletasks()
        w, h = card.winfo_reqwidth(), card.winfo_reqheight()
        left, top, right, bottom = work_area(self.root)
        pop.geometry(f"{w}x{h}+{max(left, right - w - 12)}+{max(top, bottom - h - 12)}")
        self._quick = pop
        self._quick_deadline = time.time() + 25

        def keep_open(_e=None):
            self._quick_deadline = time.time() + 25

        for event in ("<Motion>", "<ButtonPress>", "<Key>"):
            pop.bind(event, keep_open, add="+")
        pop.bind("<Escape>", lambda e: self.close_quick_panel())
        pop.bind("<FocusOut>", lambda e: self.root.after(250, self._quick_focus_check))
        pop.focus_force()

    # --- bedtime nudge ---
    def bedtime_key(self, now):
        start = parse_hm(self.get("bedtime_time"))
        minutes = now.hour * 60 + now.minute
        day = now.date() if start is not None and minutes >= start else now.date() - timedelta(days=1)
        return day.isoformat()

    def check_bedtime(self, now=None):
        now = now or datetime.now()
        if self._bed_toast is not None or not self.bedtime_active(now):
            return
        if self.bed_snooze_until and now < self.bed_snooze_until:
            return
        key = self.bedtime_key(now)
        if self.bed_nudged_key == key:
            return
        self.bed_nudged_key = key
        self.bed_snooze_until = None
        self.show_bedtime_nudge()

    def show_bedtime_nudge(self):
        look, c = self.look, self.look.colors
        w, h = 370, 176
        win = tk.Toplevel(self.root)
        win.attributes("-topmost", True)
        win.overrideredirect(True)
        try:
            win.attributes("-transparentcolor", c["key"])
        except tk.TclError:
            pass
        win.configure(bg=c["key"])
        left, top, right, bottom = work_area(self.root)
        win.geometry(f"{w}x{h}+{max(left, right - w - 16)}+{max(top, bottom - h - 16)}")
        cv = tk.Canvas(win, width=w, height=h, bg=c["key"], highlightthickness=0, bd=0)
        cv.pack()
        panel = look.shape(w, h, look.r_card(), c["card"], c["accent"], 2)
        cv.create_image(0, 0, image=panel, anchor="nw")
        cv.create_text(26, 36, text="It's getting late", anchor="w", fill=c["text"], font=look.font(14, True))
        cv.create_text(26, 66, anchor="nw", fill=c["muted"], font=look.font(10), width=w - 52,
                       text="Time to wind down. Your screen is warmer and dimmer for the night.")
        state = {"job": None, "panel": panel}

        def close(snooze=False):
            if state["job"]:
                try:
                    win.after_cancel(state["job"])
                except tk.TclError:
                    pass
            win.destroy()
            self._bed_toast = None
            self.look.prune()
            if snooze:
                self.bed_nudged_key = None
                self.bed_snooze_until = datetime.now() + timedelta(minutes=15)

        snooze = look.button(cv, "Snooze 15 min", lambda: close(True), width=130, height=32)
        okay = look.button(cv, "OK", lambda: close(False), kind="accent", width=90, height=32)
        cv.create_window(26, h - 34, window=snooze, anchor="w")
        cv.create_window(w - 26, h - 34, window=okay, anchor="e")
        state["job"] = win.after(60000, lambda: close(False))
        self._bed_toast = {"window": win, "close": close}
        self.beep(winsound.MB_ICONASTERISK)

    # --- welcome screen (first run) ---
    def show_welcome(self):
        if self._welcome is not None:
            try:
                self._welcome.lift()
                return
            except tk.TclError:
                self._welcome = None
        look, c = self.look, self.look.colors
        win = tk.Toplevel(self.root)
        win.title("Welcome to EyeCare")
        win.configure(bg=c["bg"])
        win.resizable(False, False)
        try:
            win.iconbitmap(resource_path("eyecare.ico"))
        except tk.TclError:
            pass
        w, h = 520, 640
        win.geometry(f"{w}x{h}+{max(0, (win.winfo_screenwidth() - w) // 2)}+{max(0, (win.winfo_screenheight() - h) // 3)}")
        body = look.frame(win, "bg")
        body.pack(fill="both", expand=True, padx=16, pady=14)
        look.label(body, "Welcome to EyeCare", role="big", bgkey="bg").pack(anchor="w")
        look.label(body, "A calmer screen in three quick steps.", role="muted", bgkey="bg").pack(anchor="w", pady=(2, 10))

        card = look.card(body, "1. Pick a look")
        card.pack(fill="x", pady=(0, 8))
        look.chips(card.inner, self.v["theme"]).pack(fill="x")

        card = look.card(body, "2. Choose a starting preset")
        card.pack(fill="x", pady=(0, 8))
        r = look.frame(card.inner, "card")
        r.pack(fill="x")
        for name in ("Reading", "Night", "Grayscale", "Normal"):
            look.button(r, name, lambda n=name: self.set_preset(n)).pack(side="left", expand=True, fill="x", padx=2)

        card = look.card(body, "3. Start with Windows?")
        card.pack(fill="x", pady=(0, 8))
        look.toggle(card.inner, "Start EyeCare when Windows starts", self.v["autostart"]).pack(anchor="w")

        card = look.card(body, "Handy hotkeys (they work in any app)")
        card.pack(fill="x", pady=(0, 10))
        for keys, what in (("Ctrl+Alt+E", "turn the filter on or off"), ("Ctrl+Alt+Up / Down", "brighter or dimmer"),
                           ("Ctrl+Alt+P", "pause the filter"), ("Ctrl+Alt+G", "grayscale for reading"),
                           ("Ctrl+Alt+R", "fix the screen if it looks wrong")):
            r = look.frame(card.inner, "card")
            r.pack(fill="x", pady=1)
            look.label(r, keys, role="accent", width=19).pack(side="left")
            look.label(r, what, role="muted").pack(side="left")

        def done():
            self.v["welcome_done"].set(True)
            self._welcome = None
            win.destroy()
            self.look.prune()

        look.button(body, "Get started", done, kind="accent", width=150, height=38).pack(anchor="e")
        win.protocol("WM_DELETE_WINDOW", done)
        self._welcome = win
        win.lift()
        win.focus_force()

    def on_close(self):
        if self.icon:
            self.root.withdraw()
        else:
            self.quit_app()

    def quit_app(self):
        self.save()
        self.stats.save()
        self.cancel_fade()
        self.widget.destroy()
        self.overlay.destroy()
        reset_screen()
        if self.icon:
            self.icon.stop()
        self.root.destroy()


if __name__ == "__main__":
    if "--version" in sys.argv:  # used by build.bat
        print(APP_VERSION)
        sys.exit(0)

    setup_logging()
    try:
        shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass

    _mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS: another copy is running
        wants_quit = "--quit" in sys.argv
        if wants_quit or "--minimized" not in sys.argv:
            # a normal launch asks the running copy to show itself; --quit asks it to exit
            event = kernel32.OpenEventW(0x0002, False, QUIT_EVENT_NAME if wants_quit else SHOW_EVENT_NAME)
            if event:
                kernel32.SetEvent(event)
                kernel32.CloseHandle(event)
        sys.exit(0)
    if "--quit" in sys.argv:  # nothing is running, so nothing to quit
        sys.exit(0)

    root = tk.Tk()
    hidden = "--minimized" in sys.argv or load_settings()["start_minimized"]
    EyeCareApp(root, hidden)
    root.mainloop()
