"""
The floating widget: a small tab that hides at a screen edge.

Move the mouse to the tab and it slides out into a rounded button with a white sun.
Click the button for the warmth and brightness sliders and the modes. Drag it to move it;
it snaps to the nearest edge (left, right, top or bottom) when you let go.
"""

import ctypes
import logging
import math
import os
import tkinter as tk
from ctypes import wintypes

from PIL import Image, ImageDraw, ImageTk

import eyecare_ui as eui

log = logging.getLogger("eyecare")

BTN = 56            # the button when it has slid out
TAB = 20            # how much stays showing at the screen edge
DRAG_START = 5      # pixels of movement before a click counts as a drag
COLLAPSE_MS = 450   # how long the mouse must be away before it hides again
FILL = "#1a1a1d"    # dark glass; the opacity setting makes it see-through
EDGES = ("left", "right", "top", "bottom")


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


user32 = ctypes.WinDLL("user32", use_last_error=True)   # private copy, so argtypes stay ours
user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HANDLE
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]


def monitor_info(handle):
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(info)
    return info if handle and user32.GetMonitorInfoW(handle, ctypes.byref(info)) else None


def work_area_at(root, x, y):
    """Work area (left, top, right, bottom) of the monitor nearest to (x, y)."""
    try:
        info = monitor_info(user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2))
        if info:
            r = info.rcWork
            return r.left, r.top, r.right, r.bottom
    except Exception:
        log.debug("Monitor lookup failed", exc_info=True)
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def fullscreen_at(x, y):
    """True if another app is fullscreen on the monitor holding (x, y)."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid():
            return False
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, name, 64)
        if name.value in ("Progman", "WorkerW", "Shell_TrayWnd"):   # desktop and taskbar
            return False
        mon = user32.MonitorFromWindow(hwnd, 2)
        if mon != user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2):
            return False
        info = monitor_info(mon)
        rect = wintypes.RECT()
        if not info or not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        m = info.rcMonitor
        covers = (rect.left <= m.left and rect.top <= m.top
                  and rect.right >= m.right and rect.bottom >= m.bottom)
        captioned = user32.GetWindowLongW(hwnd, -16) & 0xC00000 == 0xC00000   # maximized, not fullscreen
        return covers and not captioned
    except Exception:
        log.debug("Fullscreen check failed", exc_info=True)
        return False


class FloatingWidget:
    def __init__(self, app, presets):
        self.app, self.root, self.look = app, app.root, app.look
        self.presets = presets
        self.win = self.canvas = self.panel = None
        self.modes = {}
        self.edge, self.offset = "right", 0
        self.area = (0, 0, 1, 1)
        self.anchor = (0, 0)
        self.free = None                  # (x, y) while the button is being dragged
        self.p = self.goal = 0.0          # 0 = tucked away, 1 = slid out
        self.job = self.hold = None
        self.drag = None
        self.hidden = False
        self.alpha = None
        self.images = []
        self.sun = None
        self.look.register(self)

    # UI.register() needs these two
    def winfo_exists(self):
        return True

    def restyle(self):
        if self.win is None:
            return
        self.root.after_idle(self.close_panel)
        self._apply_key()
        self.draw()

    # --- showing ---
    def refresh(self):
        """Follow the on/off and opacity settings. Safe to call often."""
        if not self.app.get("widget_on"):
            self.destroy()
            return
        if self.win is None:
            self._create()
        alpha = max(20, min(100, self.app.get("widget_opacity"))) / 100.0
        if alpha != self.alpha:
            self.alpha = alpha
            self.win.attributes("-alpha", alpha)
        x, y, w, h = self._rect()
        hide = self.panel is None and self.drag is None and fullscreen_at(x + w // 2, y + h // 2)
        if hide != self.hidden:
            self.hidden = hide
            if hide:
                self.win.withdraw()
            else:
                self.win.deiconify()
                self.win.attributes("-topmost", True)

    def keep_on_screen(self):
        """Call after monitors change."""
        if self.win is not None:
            self.close_panel()
            self.area = work_area_at(self.root, *self.anchor)
            self.draw()

    def _apply_key(self):
        key = self.look.colors["key"]
        self.win.configure(bg=key)
        self.canvas.configure(bg=key)
        try:
            self.win.attributes("-transparentcolor", key)
        except tk.TclError:
            pass

    def _create(self):
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        cv = tk.Canvas(win, width=BTN, height=BTN, highlightthickness=0, bd=0, cursor="hand2")
        cv.place(x=0, y=0)
        self.win, self.canvas, self.hidden, self.alpha = win, cv, False, None
        self.sun = self._make_sun()
        self._apply_key()
        cv.bind("<Enter>", self._enter)
        cv.bind("<Leave>", self._leave)
        cv.bind("<ButtonPress-1>", self._press)
        cv.bind("<B1-Motion>", self._motion)
        cv.bind("<ButtonRelease-1>", self._release)
        cv.bind("<Button-3>", lambda e: self.app.show_window())
        self._load_pos()
        self.p = self.goal = 0.0
        self.draw()
        win.update_idletasks()   # stay out of Alt+Tab and never take focus
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        style = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, style | 0x80 | 0x8000000)

    def _load_pos(self):
        try:
            edge, offset, ax, ay = str(self.app.get("widget_pos")).split(",")
            if edge not in EDGES:
                raise ValueError(edge)
            self.edge, self.offset, self.anchor = edge, int(offset), (int(ax), int(ay))
            self.area = work_area_at(self.root, *self.anchor)
        except ValueError:      # first run (or an older settings file): right edge, lower half
            self.area = work_area_at(self.root, 0, 0)
            left, top, right, bottom = self.area
            self.edge, self.offset = "right", top + (bottom - top) * 2 // 3
            self.anchor = (right - 10, self.offset)

    def _make_sun(self):
        s, k = int(BTN * 0.62), 8
        img = Image.new("RGBA", (s * k, s * k), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        c, core = s * k / 2, s * k * 0.20
        d.ellipse((c - core, c - core, c + core, c + core), fill="white")
        for i in range(8):
            a = math.pi / 4 * i
            r0, r1 = s * k * 0.31, s * k * 0.46
            d.line((c + r0 * math.cos(a), c + r0 * math.sin(a), c + r1 * math.cos(a), c + r1 * math.sin(a)),
                   fill="white", width=int(s * k * 0.07))
        return ImageTk.PhotoImage(img.resize((s, s), Image.LANCZOS), master=self.root)

    # --- geometry: (x, y, width, height) of the window right now ---
    def _rect(self):
        if self.free is not None:
            return self.free[0], self.free[1], BTN, BTN
        left, top, right, bottom = self.area
        t = int(round(TAB + (BTN - TAB) * self.p))
        if self.edge in ("left", "right"):
            y = int(max(top, min(self.offset, bottom - BTN)))
            return (left if self.edge == "left" else right - t), y, t, BTN
        x = int(max(left, min(self.offset, right - BTN)))
        return x, (top if self.edge == "top" else bottom - t), BTN, t

    def draw(self):
        if self.canvas is None:
            return
        x, y, w, h = self._rect()
        self.win.geometry(f"{w}x{h}{x:+d}{y:+d}")
        look, cv, e = self.look, self.canvas, self.edge
        radius = look.r_ctl(BTN) * 0.8
        pad = int(radius) + 2          # the rounded corners at the screen edge stay off screen
        half = BTN / 2
        if self.free is not None:
            sw, sh, sx, sy, cx, cy = BTN, BTN, 0, 0, half, half
        elif e == "right":
            sw, sh, sx, sy, cx, cy = w + pad, h, 0, 0, w - half, half
        elif e == "left":
            sw, sh, sx, sy, cx, cy = w + pad, h, -pad, 0, half, half
        elif e == "bottom":
            sw, sh, sx, sy, cx, cy = w, h + pad, 0, 0, half, h - half
        else:
            sw, sh, sx, sy, cx, cy = w, h + pad, 0, -pad, half, half
        body = look.shape(sw, sh, radius, FILL, eui.mix(FILL, "#ffffff", 0.28), 1)
        self.images = [body]
        cv.delete("all")
        cv.create_image(sx, sy, image=body, anchor="nw")
        if self.free is not None or self.p > 0.45:
            cv.create_image(cx, cy, image=self.sun)
        else:                           # a small handle so you can see where the tab is
            vertical = e in ("left", "right")
            grip = look.shape(4 if vertical else 20, 20 if vertical else 4, 2, "#dcdce0")
            self.images.append(grip)
            if vertical:
                cv.create_image(6 if e == "right" else w - 10, half - 10, image=grip, anchor="nw")
            else:
                cv.create_image(half - 10, 6 if e == "bottom" else h - 10, image=grip, anchor="nw")

    # --- sliding out and back ---
    def _go(self, goal):
        self.goal = float(goal)
        if not self.look.animations:
            self.p = self.goal
            self.draw()
        elif self.job is None:
            self._step()

    def _step(self):
        self.job = None
        d = self.goal - self.p
        if abs(d) < 0.03:
            self.p = self.goal
        else:
            self.p += d * 0.45
            self.job = self.root.after(16, self._step)
        self.draw()

    def _enter(self, _e):
        if self.hold is not None:
            self.root.after_cancel(self.hold)
            self.hold = None
        self._go(1)

    def _leave(self, _e):
        if self.drag is None:
            self._later_collapse()

    def _later_collapse(self):
        if self.win is None:
            return
        if self.hold is not None:
            self.root.after_cancel(self.hold)
        self.hold = self.root.after(COLLAPSE_MS, self._collapse_check)

    def _collapse_check(self):
        self.hold = None
        if self.win is None or self.panel is not None or self.drag is not None:
            return
        px, py = self.root.winfo_pointerxy()
        x, y, w, h = self._rect()
        if not (x <= px < x + w and y <= py < y + h):
            self._go(0)

    # --- click and drag ---
    def _press(self, e):
        x, y, _w, _h = self._rect()
        self.drag = {"px": e.x_root, "py": e.y_root, "x": x, "y": y, "moved": False}

    def _motion(self, e):
        d = self.drag
        if d is None:
            return
        dx, dy = e.x_root - d["px"], e.y_root - d["py"]
        if d["moved"] or abs(dx) + abs(dy) > DRAG_START:
            if not d["moved"]:
                d["moved"] = True
                self.close_panel()
                self.p = self.goal = 1.0
            self.free = (d["x"] + dx, d["y"] + dy)
            self.draw()

    def _release(self, _e):
        d, self.drag = self.drag, None
        if d is None:
            return
        if d["moved"]:
            self._dock()
        elif self.panel is None:
            self.open_panel()
        else:
            self.close_panel()

    def _dock(self):
        """Snap to the nearest edge of the screen the button was dropped on."""
        x, y = self.free
        cx, cy = x + BTN // 2, y + BTN // 2
        left, top, right, bottom = self.area = work_area_at(self.root, cx, cy)
        gaps = {"left": cx - left, "right": right - cx, "top": cy - top, "bottom": bottom - cy}
        self.edge = min(gaps, key=gaps.get)
        self.offset = y if self.edge in ("left", "right") else x
        self.anchor = (cx, cy)
        self.free = None
        self.draw()
        x, y, w, h = self._rect()
        self.offset = y if self.edge in ("left", "right") else x    # as clamped
        self.app.v["widget_pos"].set(f"{self.edge},{self.offset},{cx},{cy}")
        self._later_collapse()

    # --- panel ---
    def open_panel(self):
        app, look, c = self.app, self.look, self.look.colors
        app.close_quick_panel()
        self.p = self.goal = 1.0
        self.draw()
        pop = tk.Toplevel(self.root)
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        pop.configure(bg=c["key"])
        try:
            pop.attributes("-transparentcolor", c["key"])
        except tk.TclError:
            pass
        card = look.card(pop, None, "key", pad=14)
        card.pack(fill="both", expand=True)
        body = card.inner
        head = look.frame(body, "card")
        head.pack(fill="x")
        look.toggle(head, "Filter", app.v["filter_on"]).pack(side="left")
        look.button(head, "Open", app.show_window, height=28, width=70).pack(side="right")
        for var, key, low, high in ((app.warm_label, "strength", 0, 100),
                                    (app.bright_label, "brightness", 30, 100)):
            r = look.frame(body, "card")
            r.pack(fill="x", pady=(8, 0))
            look.label(r, textvariable=var, width=17).pack(side="left")
            look.slider(r, app.v[key], low, high).pack(side="left", fill="x", expand=True)
        self.modes = {}
        names = list(self.presets())
        for start in range(0, len(names), 4):
            r = look.frame(body, "card")
            r.pack(fill="x", pady=(8 if start == 0 else 4, 0))
            for name in names[start:start + 4]:
                b = look.button(r, name, lambda n=name: self._choose(n), height=30)
                b.pack(side="left", expand=True, fill="x", padx=2)
                self.modes[name] = b
        look.label(body, textvariable=app.source_text, role="muted", wraplength=320).pack(anchor="w", pady=(8, 0))
        self.panel = pop
        self._mark_mode()
        pop.update_idletasks()
        w, h = card.winfo_reqwidth(), card.winfo_reqheight()
        bx, by, bw, bh = self._rect()
        left, top, right, bottom = self.area
        if self.edge == "right":
            x, y = bx - w - 8, by + bh // 2 - h // 2
        elif self.edge == "left":
            x, y = bx + bw + 8, by + bh // 2 - h // 2
        elif self.edge == "top":
            x, y = bx + bw // 2 - w // 2, by + bh + 8
        else:
            x, y = bx + bw // 2 - w // 2, by - h - 8
        x, y = max(left, min(x, right - w)), max(top, min(y, bottom - h))
        pop.geometry(f"{w}x{h}{x:+d}{y:+d}")
        pop.bind("<Escape>", lambda e: self.close_panel())
        pop.bind("<FocusOut>", lambda e: self.root.after(200, self._focus_check))
        pop.focus_force()

    def _choose(self, name):
        self.app.set_preset(name)
        self._mark_mode()

    def _mark_mode(self):
        """Highlight the mode that matches the current settings."""
        if self.panel is None:
            return
        now = tuple(self.app.get(k) for k in ("strength", "brightness", "extra_dim", "gray"))
        if not self.app.get("filter_on"):
            now = (0, 100, 0, now[3])
        for name, values in self.presets().items():
            b = self.modes.get(name)
            kind = "accent" if tuple(values) == now else "normal"
            if b is not None and b.kind != kind:
                b.kind = kind
                b.redraw()

    def _focus_check(self):
        if self.panel is None or self.drag is not None:
            return
        try:
            focused = self.panel.focus_displayof()
        except (KeyError, tk.TclError):
            focused = None
        if focused is None:
            self.close_panel()

    def close_panel(self):
        if self.panel is not None:
            panel, self.panel, self.modes = self.panel, None, {}
            try:
                panel.destroy()
            except tk.TclError:
                pass
            self.look.prune()
            self._later_collapse()

    def destroy(self):
        self.close_panel()
        for name in ("job", "hold"):
            if getattr(self, name) is not None:
                try:
                    self.root.after_cancel(getattr(self, name))
                except tk.TclError:
                    pass
                setattr(self, name, None)
        if self.win is not None:
            self.win.destroy()
            self.win = self.canvas = None
        self.drag = self.free = None
        self.p = self.goal = 0.0
