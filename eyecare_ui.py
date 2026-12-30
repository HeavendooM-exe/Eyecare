"""
Rounded, anti-aliased widgets for EyeCare.

Every shape is drawn with Pillow at a higher resolution and shrunk, so corners stay smooth.
Colors come from a theme, and the corner roundness is a single number
(0 = sharp corners, 100 = fully round). Changes apply to the whole app at once.
"""

import re
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

THEMES = {
    "Red & Black": dict(bg="#0c0c0d", card="#171718", field="#242426", text="#efe9e6", muted="#9b9390",
                        accent="#c8282f", accent_text="#fff4f2", trough="#303033", line="#27272a"),
    "Dark": dict(bg="#1b2030", card="#252b3d", field="#2f364b", text="#e5e7eb", muted="#9ca3af",
                 accent="#38bdf8", accent_text="#06202e", trough="#3a4259", line="#2f364b"),
    "Light": dict(bg="#eceef2", card="#ffffff", field="#eceef2", text="#1d2128", muted="#6b7280",
                  accent="#2563eb", accent_text="#ffffff", trough="#d5d9e0", line="#e1e4ea"),
}
DEFAULT_THEME = "Red & Black"


# ---------- color helpers ----------
def hex_to_rgb(color):
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def rgb_to_hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(c)))) for c in rgb)


def mix(a, b, t):
    """Blend color a toward color b by t (0 = a, 1 = b)."""
    ra, rb = hex_to_rgb(a), hex_to_rgb(b)
    return rgb_to_hex(tuple(x + (y - x) * t for x, y in zip(ra, rb)))


def luminance(color):
    def lin(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in hex_to_rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def readable_on(color):
    """Black or white text, whichever reads better on this color."""
    return "#111111" if luminance(color) > 0.35 else "#ffffff"


def valid_hex(text):
    return bool(re.fullmatch(r"#[0-9a-fA-F]{6}", str(text or "")))


# ---------- drawing ----------
def render_round_rect(w, h, r, fill, outline=None, ow=1):
    """A smooth (anti-aliased) rounded rectangle as an RGBA image."""
    area = w * h
    s = 4 if area <= 40000 else (3 if area <= 160000 else 2)
    img = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    full = (0, 0, w * s - 1, h * s - 1)
    if outline:
        d.rounded_rectangle(full, radius=r * s, fill=outline)
        inner = (ow * s, ow * s, w * s - 1 - ow * s, h * s - 1 - ow * s)
        d.rounded_rectangle(inner, radius=max(0.0, r - ow) * s, fill=fill)
    else:
        d.rounded_rectangle(full, radius=r * s, fill=fill)
    return img.resize((w, h), Image.LANCZOS)


class UI:
    """Holds the look of the app (theme, accent, roundness, animations) and builds widgets."""

    def __init__(self, root, theme=DEFAULT_THEME, accent="", roundness=70, animations=True):
        self.root = root
        self.theme_name = theme if theme in THEMES else DEFAULT_THEME
        self.accent_override = accent if valid_hex(accent) else ""
        self.roundness = max(0, min(100, int(roundness)))
        self.animations = bool(animations)
        self._widgets = []
        self._cache = {}
        self._fonts = {}
        self._job = None
        families = set(tkfont.families(root))
        self.family = next((f for f in ("Segoe UI", "Helvetica Neue", "DejaVu Sans") if f in families),
                           tkfont.nametofont("TkDefaultFont").actual("family"))
        self.colors = {}
        self.style = ttk.Style(root)
        self.style.theme_use("clam")
        self._apply()

    # --- look ---
    def _compute_colors(self):
        c = dict(THEMES[self.theme_name])
        if self.accent_override:
            c["accent"] = self.accent_override
            c["accent_text"] = readable_on(self.accent_override)
        light = luminance(c["bg"]) > 0.5
        c["accent_hover"] = mix(c["accent"], "#000000" if light else "#ffffff", 0.14)
        c["hover"] = mix(c["field"], c["text"], 0.10)
        # see-through color for pop-up corners: close to the background, but used by nothing else
        key = c["bg"]
        while key in c.values():
            r, g, b = hex_to_rgb(key)
            key = rgb_to_hex((r, g, b - 1 if b > 0 else b + 1))
        c["key"] = key
        self.colors = c

    def _apply(self):
        self._compute_colors()
        self._cache.clear()
        self.root.configure(bg=self.colors["bg"])
        self._apply_ttk()
        alive = []
        for w in self._widgets:
            try:
                if w.winfo_exists():
                    w.restyle()
                    alive.append(w)
            except tk.TclError:
                pass
        self._widgets = alive

    def _apply_ttk(self):
        c, s = self.colors, self.style
        s.layout("EC.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        s.configure("EC.Treeview", background=c["field"], fieldbackground=c["field"], foreground=c["text"],
                    borderwidth=0, rowheight=26, font=self.font(10))
        s.configure("EC.Treeview.Heading", background=c["field"], foreground=c["muted"], relief="flat",
                    borderwidth=0, font=self.font(9, True))
        s.map("EC.Treeview", background=[("selected", c["accent"])], foreground=[("selected", c["accent_text"])])
        s.map("EC.Treeview.Heading", background=[("active", c["field"])])

    def configure(self, theme=None, accent=None, roundness=None, animations=None):
        """Change the look. Several quick changes (like dragging a slider) are applied together."""
        changed = False
        if theme is not None and theme in THEMES and theme != self.theme_name:
            self.theme_name, changed = theme, True
        if accent is not None:
            accent = accent if valid_hex(accent) else ""
            if accent != self.accent_override:
                self.accent_override, changed = accent, True
        if roundness is not None:
            roundness = max(0, min(100, int(roundness)))
            if roundness != self.roundness:
                self.roundness, changed = roundness, True
        if animations is not None:
            self.animations = bool(animations)
        if changed and self._job is None:
            self._job = self.root.after(30, self._flush)

    def _flush(self):
        self._job = None
        self._apply()

    # --- measurements ---
    def font(self, size=10, bold=False):
        return (self.family, size, "bold") if bold else (self.family, size)

    def measure(self, text, size=10, bold=False):
        key = (size, bold)
        if key not in self._fonts:
            self._fonts[key] = tkfont.Font(root=self.root, family=self.family, size=size,
                                           weight="bold" if bold else "normal")
        return self._fonts[key].measure(text)

    def r_card(self):
        return self.roundness / 100.0 * 30

    def r_ctl(self, height):
        return self.roundness / 100.0 * (height / 2.0)

    def shape(self, w, h, r, fill, outline=None, ow=1):
        w, h = max(1, int(round(w))), max(1, int(round(h)))
        r = max(0.0, min(float(r), w / 2.0, h / 2.0))
        key = (w, h, round(r, 1), fill, outline, ow)
        img = self._cache.get(key)
        if img is None:
            if len(self._cache) > 600:
                self._cache.clear()
            img = ImageTk.PhotoImage(render_round_rect(w, h, r, fill, outline, ow), master=self.root)
            self._cache[key] = img
        return img

    def register(self, widget):
        self._widgets.append(widget)

    def prune(self):
        """Forget widgets that were destroyed (for example a closed pop-up)."""
        alive = []
        for w in self._widgets:
            try:
                if w.winfo_exists():
                    alive.append(w)
            except tk.TclError:
                pass
        self._widgets = alive

    # --- widget factories ---
    def frame(self, parent, bgkey="card", **kw):
        return Frame(parent, self, bgkey, **kw)

    def card(self, parent, title=None, bgkey="bg", pad=12):
        return Card(parent, self, title, bgkey, pad)

    def panel(self, parent):
        """A smaller rounded inset, for tables and lists inside a card."""
        return Card(parent, self, None, "card", 10, fillkey="field", r_scale=0.6)

    def label(self, parent, text="", textvariable=None, role="text", bgkey="card", wraplength=0, **kw):
        return Label(parent, self, text, textvariable, role, bgkey, wraplength, **kw)

    def button(self, parent, text, command=None, kind="normal", bgkey="card", width=None, height=34):
        return RoundButton(parent, self, text, command, kind, bgkey, width, height)

    def toggle(self, parent, text, variable, bgkey="card", command=None):
        return Toggle(parent, self, text, variable, bgkey, command)

    def slider(self, parent, variable, low, high, bgkey="card"):
        return RoundSlider(parent, self, variable, low, high, bgkey)

    def entry(self, parent, variable, chars=12, bgkey="card"):
        return RoundEntry(parent, self, variable, chars, bgkey)

    def spin(self, parent, variable, low, high, step=1, chars=5, bgkey="card"):
        return RoundSpin(parent, self, variable, low, high, step, chars, bgkey)

    def combo(self, parent, variable, values, chars=14, bgkey="card"):
        return RoundCombo(parent, self, variable, values, chars, bgkey)

    def tabs(self, parent, names, command, bgkey="bg"):
        return TabBar(parent, self, names, command, bgkey)

    def chips(self, parent, variable, bgkey="card"):
        return ThemeChips(parent, self, variable, bgkey)

    def swatch(self, parent, size=28, bgkey="card"):
        return Swatch(parent, self, size, bgkey)

    def tree(self, parent, columns, heads, widths, height=6):
        tv = ttk.Treeview(parent, columns=columns, show="headings", height=height, style="EC.Treeview",
                          selectmode="browse")
        for col, head, w in zip(columns, heads, widths):
            tv.heading(col, text=head, anchor="w")
            tv.column(col, width=w, anchor="w")
        return tv


# ---------- basic containers ----------
class Frame(tk.Frame):
    def __init__(self, parent, ui, bgkey="card", **kw):
        super().__init__(parent, bg=ui.colors[bgkey], bd=0, highlightthickness=0, **kw)
        self.ui, self.bgkey = ui, bgkey
        ui.register(self)

    def restyle(self):
        self.configure(bg=self.ui.colors[self.bgkey])


class Label(tk.Label):
    def __init__(self, parent, ui, text, textvariable, role, bgkey, wraplength, **kw):
        super().__init__(parent, text=text, textvariable=textvariable, bd=0, highlightthickness=0,
                         anchor="w", justify="left", wraplength=wraplength, **kw)
        self.ui, self.role, self.bgkey = ui, role, bgkey
        ui.register(self)
        self.restyle()

    def restyle(self):
        c = self.ui.colors
        fg = {"text": c["text"], "muted": c["muted"], "accent": c["accent"], "title": c["text"],
              "big": c["text"]}[self.role]
        size, bold = {"text": (10, False), "muted": (9, False), "accent": (10, True), "title": (11, True),
                      "big": (17, True)}[self.role]
        self.configure(bg=c[self.bgkey], fg=fg, font=self.ui.font(size, bold))


class Card(tk.Frame):
    """A rounded panel. Put your widgets in card.inner."""

    def __init__(self, parent, ui, title=None, bgkey="bg", pad=12, fillkey="card", r_scale=1.0):
        super().__init__(parent, bg=ui.colors[bgkey], bd=0, highlightthickness=0)
        self.ui, self.bgkey, self.fillkey, self.r_scale = ui, bgkey, fillkey, r_scale
        self._img = None
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=ui.colors[bgkey])
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.inner = tk.Frame(self, bg=ui.colors[fillkey], bd=0, highlightthickness=0)
        self.inner.pack(fill="both", expand=True, padx=pad, pady=pad)
        self.title = None
        if title:
            self.title = Label(self.inner, ui, title, None, "title", fillkey, 0)
            self.title.pack(anchor="w", pady=(0, 6))
        self.bind("<Configure>", lambda e: self.redraw())
        ui.register(self)

    def redraw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            return
        c = self.ui.colors
        self._img = self.ui.shape(w, h, self.ui.r_card() * self.r_scale, c[self.fillkey], c["line"], 1)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._img, anchor="nw")

    def restyle(self):
        c = self.ui.colors
        self.configure(bg=c[self.bgkey])
        self.canvas.configure(bg=c[self.bgkey])
        self.inner.configure(bg=c[self.fillkey])
        self.redraw()


# ---------- canvas widgets ----------
class _Widget(tk.Canvas):
    def __init__(self, parent, ui, bgkey, width, height, **kw):
        super().__init__(parent, width=width, height=height, highlightthickness=0, bd=0,
                         bg=ui.colors[bgkey], **kw)
        self.ui, self.bgkey = ui, bgkey
        self._imgs = []
        self._job = None
        ui.register(self)
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, event):
        if event.widget is self and self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None

    def restyle(self):
        self.configure(bg=self.ui.colors[self.bgkey])
        self.redraw()

    def redraw(self):
        pass

    def _size(self):
        w, h = self.winfo_width(), self.winfo_height()
        return (w if w > 1 else int(self["width"])), (h if h > 1 else int(self["height"]))

    def _put(self, img, x=0, y=0, tag="bg"):
        self._imgs.append(img)
        return self.create_image(x, y, image=img, anchor="nw", tags=tag)


class RoundButton(_Widget):
    def __init__(self, parent, ui, text, command=None, kind="normal", bgkey="card", width=None, height=34):
        self.text, self.command, self.kind = text, command, kind
        w = width or int(ui.measure(text, 10, kind == "accent") + 32)
        super().__init__(parent, ui, bgkey, w, height, cursor="hand2")
        self._t = self._goal = 0.0
        self._pressed = False
        self.bind("<Enter>", lambda e: self._go(1.0))
        self.bind("<Leave>", lambda e: (setattr(self, "_pressed", False), self._go(0.0)))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Configure>", lambda e: self.redraw())
        self.redraw()

    def _go(self, goal):
        self._goal = goal
        if not self.ui.animations:
            self._t = goal
            self.redraw()
        elif self._job is None:
            self._step()

    def _step(self):
        self._job = None
        d = self._goal - self._t
        if abs(d) < 0.05:
            self._t = self._goal
        else:
            self._t += d * 0.5
            self._job = self.after(16, self._step)
        self.redraw()

    def _press(self, _e):
        self._pressed = True
        self.redraw()

    def _release(self, e):
        was = self._pressed
        self._pressed = False
        self.redraw()
        if was and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height() and self.command:
            self.command()

    def redraw(self):
        c = self.ui.colors
        w, h = self._size()
        if self.kind == "accent":
            base, hover, fg = c["accent"], c["accent_hover"], c["accent_text"]
        elif self.kind == "ghost":
            base, hover, fg = c[self.bgkey], c["field"], c["text"]
        else:
            base, hover, fg = c["field"], c["hover"], c["text"]
        color = mix(base, hover, self._t)
        if self._pressed:
            color = mix(color, "#000000", 0.18)
        self.delete("all")
        self._imgs.clear()
        self._put(self.ui.shape(w, h, self.ui.r_ctl(h), color))
        self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=self.ui.font(10, self.kind == "accent"))


class Toggle(_Widget):
    SW, SH = 42, 24

    def __init__(self, parent, ui, text, variable, bgkey="card", command=None):
        self.text, self.var, self.command = text, variable, command
        w = self.SW + 12 + ui.measure(text, 10) + 6
        super().__init__(parent, ui, bgkey, w, 30, cursor="hand2")
        self._pos = self._goal = 1.0 if self._read() else 0.0
        self._trace = variable.trace_add("write", self._on_var)
        self.bind("<Button-1>", self._click)
        self.bind("<Destroy>", self._drop_trace, add="+")
        self.redraw()

    def _read(self):
        try:
            return bool(self.var.get())
        except tk.TclError:
            return False

    def _drop_trace(self, event):
        if event.widget is self:
            try:
                self.var.trace_remove("write", self._trace)
            except (tk.TclError, ValueError):
                pass

    def _click(self, _e):
        self.var.set(not self._read())
        if self.command:
            self.command()

    def _on_var(self, *_):
        self._goal = 1.0 if self._read() else 0.0
        if not self.ui.animations:
            self._pos = self._goal
            self.redraw()
        elif self._job is None:
            self._step()

    def _step(self):
        self._job = None
        d = self._goal - self._pos
        if abs(d) < 0.04:
            self._pos = self._goal
        else:
            self._pos += d * 0.45
            self._job = self.after(16, self._step)
        self.redraw()

    def redraw(self):
        c, rf = self.ui.colors, self.ui.roundness / 100.0
        h = int(self["height"])
        y0 = (h - self.SH) / 2
        self.delete("all")
        self._imgs.clear()
        track = mix(c["trough"], c["accent"], self._pos)
        self._put(self.ui.shape(self.SW, self.SH, rf * self.SH / 2, track), 0, y0)
        k = self.SH - 8
        kx = 4 + self._pos * (self.SW - 8 - k)
        knob = mix(c["muted"], "#ffffff", self._pos)
        self._put(self.ui.shape(k, k, rf * k / 2, knob), kx, y0 + 4, tag="knob")
        self.create_text(self.SW + 12, h / 2, text=self.text, anchor="w", fill=c["text"], font=self.ui.font(10))


class RoundSlider(_Widget):
    THUMB = 10

    def __init__(self, parent, ui, variable, low, high, bgkey="card", height=28):
        super().__init__(parent, ui, bgkey, 200, height, cursor="hand2", takefocus=1)
        self.var, self.low, self.high = variable, low, high
        self._goal = self._shown = float(self._read())
        self._snap = False
        self._trace = variable.trace_add("write", self._on_var)
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<Left>", lambda e: self._nudge(-1))
        self.bind("<Right>", lambda e: self._nudge(1))
        self.bind("<Destroy>", self._drop_trace, add="+")
        self.redraw()

    def _read(self):
        try:
            v = float(self.var.get())
        except (tk.TclError, ValueError):
            v = self.low
        return max(self.low, min(self.high, v))

    def _drop_trace(self, event):
        if event.widget is self:
            try:
                self.var.trace_remove("write", self._trace)
            except (tk.TclError, ValueError):
                pass

    def _value_at(self, x):
        pad = self.THUMB + 2
        frac = (x - pad) / max(1, self.winfo_width() - 2 * pad)
        return self.low + max(0.0, min(1.0, frac)) * (self.high - self.low)

    def _set(self, value, snap):
        self._snap = snap
        self.var.set(int(round(value)))
        self._snap = False

    def _press(self, e):
        self.focus_set()
        self._set(self._value_at(e.x), snap=False)

    def _drag(self, e):
        self._set(self._value_at(e.x), snap=True)

    def _nudge(self, d):
        self._set(self._read() + d, snap=True)

    def _on_var(self, *_):
        self._goal = float(self._read())
        if self._snap or not self.ui.animations:
            self._shown = self._goal
            self.redraw()
        elif self._job is None:
            self._step()

    def _step(self):
        self._job = None
        d = self._goal - self._shown
        span = max(1.0, float(self.high - self.low))
        if abs(d) < span * 0.004:
            self._shown = self._goal
        else:
            self._shown += d * 0.4
            self._job = self.after(16, self._step)
        self.redraw()

    def redraw(self):
        c, rf = self.ui.colors, self.ui.roundness / 100.0
        w, h = self._size()
        s = 3
        img = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        pad, ty, th = self.THUMB + 2, h / 2.0, 8.0
        x0, x1 = pad, max(pad + 1, w - pad)
        frac = (self._shown - self.low) / max(1.0, float(self.high - self.low))
        x = x0 + max(0.0, min(1.0, frac)) * (x1 - x0)
        rt = rf * th / 2
        d.rounded_rectangle((x0 * s, (ty - th / 2) * s, x1 * s, (ty + th / 2) * s), radius=rt * s, fill=c["trough"])
        d.rounded_rectangle((x0 * s, (ty - th / 2) * s, max(x, x0 + th) * s, (ty + th / 2) * s),
                            radius=rt * s, fill=c["accent"])
        tr = self.THUMB
        d.rounded_rectangle(((x - tr) * s, (ty - tr + 1.5) * s, (x + tr) * s, (ty + tr + 1.5) * s),
                            radius=rf * tr * s, fill=mix(c["bg"], "#000000", 0.35) if self.bgkey == "bg"
                            else mix(c["card"], "#000000", 0.3))   # soft shadow
        d.rounded_rectangle(((x - tr) * s, (ty - tr) * s, (x + tr) * s, (ty + tr) * s),
                            radius=rf * tr * s, fill=c["accent"])
        ir = tr - 3.5
        d.rounded_rectangle(((x - ir) * s, (ty - ir) * s, (x + ir) * s, (ty + ir) * s),
                            radius=rf * ir * s, fill="#ffffff")
        photo = ImageTk.PhotoImage(img.resize((w, h), Image.LANCZOS), master=self.ui.root)
        self.delete("all")
        self._imgs.clear()
        self._put(photo)


class RoundEntry(_Widget):
    PAD = 12

    def __init__(self, parent, ui, variable, chars=12, bgkey="card", height=32, right_pad=0):
        self.right_pad = right_pad
        w = int(chars * ui.measure("0", 10) + 2 * self.PAD + right_pad)
        super().__init__(parent, ui, bgkey, w, height)
        self._focused = False
        self.entry = tk.Entry(self, textvariable=variable, bd=0, relief="flat", highlightthickness=0,
                              font=ui.font(10))
        self._win = self.create_window(self.PAD, height / 2, window=self.entry, anchor="w",
                                       width=w - 2 * self.PAD - right_pad)
        self.entry.bind("<FocusIn>", lambda e: self._focus(True))
        self.entry.bind("<FocusOut>", lambda e: self._focus(False))
        self.bind("<Configure>", lambda e: self.redraw())
        self._style_entry()
        self.redraw()

    def _focus(self, state):
        self._focused = state
        self.redraw()

    def _style_entry(self):
        c = self.ui.colors
        self.entry.configure(bg=c["field"], fg=c["text"], insertbackground=c["text"],
                             selectbackground=c["accent"], selectforeground=c["accent_text"],
                             font=self.ui.font(10))

    def restyle(self):
        self._style_entry()
        super().restyle()

    def redraw(self):
        c = self.ui.colors
        w, h = self._size()
        self.delete("bg")
        self._imgs.clear()
        self._put(self.ui.shape(w, h, self.ui.r_ctl(h), c["field"], c["accent"] if self._focused else None, 2))
        self.tag_lower("bg")
        self.itemconfigure(self._win, width=max(10, w - 2 * self.PAD - self.right_pad))
        self.redraw_extra(w, h)

    def redraw_extra(self, w, h):
        pass


class RoundSpin(RoundEntry):
    def __init__(self, parent, ui, variable, low, high, step=1, chars=5, bgkey="card"):
        self.var, self.low, self.high, self.step = variable, low, high, step
        self._hold = None
        super().__init__(parent, ui, variable, chars, bgkey, right_pad=52)
        self.entry.configure(justify="left")
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._stop)
        self.entry.bind("<MouseWheel>", lambda e: self._bump(self.step if e.delta > 0 else -self.step))
        self.entry.bind("<FocusOut>", self._tidy, add="+")

    def _number(self):
        try:
            return float(self.var.get())
        except (tk.TclError, ValueError):
            return float(self.low)

    def _bump(self, delta):
        v = max(self.low, min(self.high, self._number() + delta))
        self.var.set(int(round(v)) if isinstance(self.step, int) else round(v, 2))

    def _tidy(self, _e=None):
        self._bump(0)

    def _press(self, e):
        w = self.winfo_width()
        if e.x < w - 52:
            return
        delta = self.step if e.x >= w - 26 else -self.step
        self._bump(delta)
        self._hold = self.after(380, lambda: self._repeat(delta))

    def _repeat(self, delta):
        self._bump(delta)
        self._hold = self.after(60, lambda: self._repeat(delta))

    def _stop(self, _e):
        if self._hold is not None:
            self.after_cancel(self._hold)
            self._hold = None

    def redraw_extra(self, w, h):
        c = self.ui.colors
        self.delete("sym")
        for x, sym in ((w - 39, "\u2212"), (w - 13, "+")):
            self.create_text(x, h / 2, text=sym, fill=c["muted"], font=self.ui.font(12, True), tags="sym")


class RoundCombo(_Widget):
    def __init__(self, parent, ui, variable, values, chars=14, bgkey="card", height=32):
        self.var, self._values, self._popup = variable, list(values), None
        w = int(chars * ui.measure("0", 10) + 44)
        super().__init__(parent, ui, bgkey, w, height, cursor="hand2")
        self._trace = variable.trace_add("write", lambda *a: self.redraw())
        self.bind("<Button-1>", self._toggle_popup)
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Destroy>", self._on_gone, add="+")
        self.redraw()

    def __getitem__(self, key):
        return tuple(self._values) if key == "values" else super().__getitem__(key)

    def __setitem__(self, key, value):
        if key == "values":
            self._values = list(value)
        else:
            super().__setitem__(key, value)

    def get(self):
        return self.var.get()

    def set(self, value):
        self.var.set(value)

    def _on_gone(self, event):
        if event.widget is self:
            self._close()
            try:
                self.var.trace_remove("write", self._trace)
            except (tk.TclError, ValueError):
                pass

    def redraw(self):
        c = self.ui.colors
        w, h = self._size()
        self.delete("all")
        self._imgs.clear()
        self._put(self.ui.shape(w, h, self.ui.r_ctl(h), c["field"]))
        try:
            text = str(self.var.get())
        except tk.TclError:
            text = ""
        self.create_text(14, h / 2, text=text or "Choose...", anchor="w", font=self.ui.font(10),
                         fill=c["text"] if text else c["muted"])
        cx, cy = w - 18, h / 2
        self.create_line(cx - 4, cy - 2, cx, cy + 2, cx + 4, cy - 2, fill=c["muted"], width=2,
                         capstyle="round", joinstyle="round")

    # --- dropdown list ---
    def _toggle_popup(self, _e=None):
        if self._popup is not None:
            self._close()
        else:
            self._open()

    def _close(self):
        if self._popup is not None:
            try:
                self.winfo_toplevel().unbind("<Button-1>", self._click_id)
            except (tk.TclError, AttributeError):
                pass
            try:
                self._popup.destroy()
            except tk.TclError:
                pass
            self._popup = None

    def _open(self):
        if not self._values:
            return
        c, ui = self.ui.colors, self.ui
        self.update_idletasks()
        w = max(self.winfo_width(), 120)
        rh, pad = 30, 6
        shown = min(len(self._values), 9)
        h = shown * rh + 2 * pad
        x, y = self.winfo_rootx(), self.winfo_rooty() + self.winfo_height() + 4
        if y + h > self.winfo_screenheight() - 40:
            y = self.winfo_rooty() - h - 4
        pop = tk.Toplevel(self)
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        key = c["key"]
        try:
            pop.attributes("-transparentcolor", key)  # rounded corners on Windows
        except tk.TclError:
            pass
        pop.configure(bg=key)
        cv = tk.Canvas(pop, width=w, height=h, bg=key, highlightthickness=0, bd=0)
        cv.pack()
        pop.geometry(f"{w}x{h}+{x}+{y}")
        state = {"offset": 0, "hover": -1}
        imgs = []

        def draw():
            cv.delete("all")
            imgs.clear()
            panel = ui.shape(w, h, min(ui.r_card(), 18), c["card"], c["line"], 1)
            imgs.append(panel)
            cv.create_image(0, 0, image=panel, anchor="nw")
            for i in range(shown):
                idx = state["offset"] + i
                if idx >= len(self._values):
                    break
                top = pad + i * rh
                if i == state["hover"]:
                    hl = ui.shape(w - 2 * pad, rh - 2, ui.r_ctl(rh - 2), c["field"])
                    imgs.append(hl)
                    cv.create_image(pad, top + 1, image=hl, anchor="nw")
                chosen = str(self._values[idx]) == str(self.var.get())
                cv.create_text(pad + 12, top + rh / 2, anchor="w", text=str(self._values[idx]),
                               fill=c["accent"] if chosen else c["text"], font=ui.font(10, chosen))

        def index_at(ev):
            i = int((ev.y - pad) // rh)
            return i if 0 <= i < shown and state["offset"] + i < len(self._values) else -1

        def motion(ev):
            i = index_at(ev)
            if i != state["hover"]:
                state["hover"] = i
                draw()

        def choose(ev):
            i = index_at(ev)
            if i >= 0:
                self.var.set(self._values[state["offset"] + i])
            self._close()

        def wheel(ev):
            top = max(0, len(self._values) - shown)
            state["offset"] = max(0, min(top, state["offset"] + (-1 if ev.delta > 0 else 1)))
            draw()

        cv.bind("<Motion>", motion)
        cv.bind("<Button-1>", choose)
        cv.bind("<MouseWheel>", wheel)
        pop.bind("<Escape>", lambda e: self._close())
        draw()
        self._popup = pop
        # clicking anywhere else in the app closes the list
        self._click_id = self.winfo_toplevel().bind(
            "<Button-1>", lambda e: self._close() if e.widget is not self else None, add="+")


class TabBar(_Widget):
    def __init__(self, parent, ui, names, command, bgkey="bg", height=42):
        self.names, self.command, self.index = list(names), command, 0
        super().__init__(parent, ui, bgkey, 400, height, cursor="hand2")
        self._hover = -1
        self._fsize = 10
        self._hx = None          # (x0, x1) of the highlight as drawn
        self._goal = None
        self.bind("<Configure>", lambda e: self._relayout())
        self.bind("<Button-1>", self._click)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._set_hover(-1))
        self._slots = []
        self._relayout(snap=True)

    def _relayout(self, snap=False):
        w = max(self._size()[0], 60)
        m = 4
        avail = w - 2 * m
        self._fsize = 10
        texts = [self.ui.measure(n, self._fsize, True) for n in self.names]
        if sum(texts) + 2 * 8 * len(texts) > avail:      # too tight: use a slightly smaller font
            self._fsize = 9
            texts = [self.ui.measure(n, self._fsize, True) for n in self.names]
        pad = max(4.0, min(14.0, (avail - sum(texts)) / (2 * len(texts))))
        base = [t + 2 * pad for t in texts]
        extra = max(0.0, (avail - sum(base)) / len(base))
        x, slots = m, []
        for b in base:
            slots.append((x, x + b + extra))
            x += b + extra
        self._slots = slots
        self._goal = slots[self.index]
        if snap or self._hx is None or not self.ui.animations:
            self._hx = self._goal
            self.redraw()
        elif self._job is None:
            self._step()

    def select(self, index, notify=True):
        if isinstance(index, str):
            index = self.names.index(index)
        if index == self.index:
            return
        self.index = index
        self._goal = self._slots[index]
        if not self.ui.animations:
            self._hx = self._goal
            self.redraw()
        elif self._job is None:
            self._step()
        if notify and self.command:
            self.command(self.names[index])

    def _step(self):
        self._job = None
        gx0, gx1 = self._goal
        x0, x1 = self._hx
        if abs(gx0 - x0) < 0.6 and abs(gx1 - x1) < 0.6:
            self._hx = self._goal
        else:
            self._hx = (x0 + (gx0 - x0) * 0.35, x1 + (gx1 - x1) * 0.35)
            self._job = self.after(16, self._step)
        self.redraw()

    def _index_at(self, x):
        for i, (a, b) in enumerate(self._slots):
            if a <= x <= b:
                return i
        return -1

    def _click(self, e):
        i = self._index_at(e.x)
        if i >= 0:
            self.select(i)

    def _motion(self, e):
        self._set_hover(self._index_at(e.x))

    def _set_hover(self, i):
        if i != self._hover:
            self._hover = i
            self.redraw()

    def redraw(self):
        c = self.ui.colors
        w, h = self._size()
        self.delete("all")
        self._imgs.clear()
        self._put(self.ui.shape(w, h, self.ui.r_ctl(h), c["card"], c["line"], 1))
        if self._hx:
            x0, x1 = self._hx
            m = 4
            self._put(self.ui.shape(x1 - x0, h - 2 * m, self.ui.r_ctl(h - 2 * m), c["accent"]), x0, m, tag="hl")
        for i, (name, (a, b)) in enumerate(zip(self.names, self._slots)):
            selected = i == self.index
            fg = c["accent_text"] if selected else (c["text"] if i == self._hover else c["muted"])
            self.create_text((a + b) / 2, h / 2, text=name, fill=fg, font=self.ui.font(self._fsize, True))


class ThemeChips(_Widget):
    """Clickable previews of each theme."""

    def __init__(self, parent, ui, variable, bgkey="card", height=82):
        self.var = variable
        super().__init__(parent, ui, bgkey, 400, height, cursor="hand2")
        self._trace = variable.trace_add("write", lambda *a: self.redraw())
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Button-1>", self._click)
        self.bind("<Destroy>", self._drop_trace, add="+")
        self.redraw()

    def _drop_trace(self, event):
        if event.widget is self:
            try:
                self.var.trace_remove("write", self._trace)
            except (tk.TclError, ValueError):
                pass

    def _slots(self):
        w = self._size()[0]
        gap, n = 10, len(THEMES)
        tw = (w - gap * (n - 1)) / n
        return [(i * (tw + gap), i * (tw + gap) + tw) for i in range(n)]

    def _click(self, e):
        for name, (a, b) in zip(THEMES, self._slots()):
            if a <= e.x <= b:
                self.var.set(name)

    def redraw(self):
        ui = self.ui
        w, h = self._size()
        self.delete("all")
        self._imgs.clear()
        try:
            current = self.var.get()
        except tk.TclError:
            current = ""
        for name, (a, b) in zip(THEMES, self._slots()):
            t = THEMES[name]
            tw = int(b - a)
            selected = name == current
            self._put(ui.shape(tw, h, ui.r_card() * 0.6, t["bg"], ui.colors["accent"] if selected else t["line"],
                               3 if selected else 1), a, 0)
            self._put(ui.shape(tw - 20, 22, ui.r_ctl(22), t["card"]), a + 10, 10)
            self._put(ui.shape(30, 10, ui.r_ctl(10), t["accent"]), a + 18, 16)
            self.create_text(a + tw / 2, h - 20, text=name, fill=t["text"], font=ui.font(9, True))


class Swatch(_Widget):
    """A small rounded square showing the current accent color."""

    def __init__(self, parent, ui, size=28, bgkey="card"):
        self.size = size
        super().__init__(parent, ui, bgkey, size, size)
        self.redraw()

    def redraw(self):
        c = self.ui.colors
        self.delete("all")
        self._imgs.clear()
        self._put(self.ui.shape(self.size, self.size, self.ui.r_ctl(self.size) * 0.8, c["accent"], c["line"], 1))
