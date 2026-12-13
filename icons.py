"""Windows 11 style icons, drawn from the icon font that comes with Windows (nothing to download).

Windows 11 has 'Segoe Fluent Icons', Windows 10 'Segoe MDL2 Assets'. Elsewhere the app simply has no icons.
"""
import ctypes
import logging
import math
import os
import struct
import tkinter as tk
import zlib
from tkinter import ttk

log = logging.getLogger("chosti")

FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")
BLUE, GREY = "#0067c0", "#a0a0a0"
GLYPHS = {
    "scan": 0xE721, "stop": 0xE71A, "browse": 0xE838, "refresh": 0xE72C, "bin": 0xE74D, "tips": 0xEA80,
    "log": 0xE8A5, "tick": 0xE73A, "untick": 0xE739, "clean": 0xEA99, "apps": 0xE71D, "chart": 0xEB05,
    "folders": 0xE8B7, "close": 0xE711, "admin": 0xEA18, "size": 0xE8E9, "go": 0xE72A, "info": 0xE946,
    "done": 0xE73E, "down": 0xE70D, "up": 0xE70E, "right": 0xE76C,
    # categories
    "temp": 0xE823, "browser": 0xE774, "launcher": 0xE7FC, "shader": 0xE7F4, "devcache": 0xE943,
    "cache": 0xE81E, "winupdate": 0xE895, "dumps": 0xE7BA, "logs": 0xE8A5, "oldapps": 0xE7B8,
    "dupes": 0xE8C8, "installers": 0xE896, "clipchamp": 0xE714, "steam": 0xE7FC, "downloads": 0xE896,
    "setup": 0xE90F, "drivers": 0xE950, "backups": 0xE777, "leftapps": 0xE7B8, "officeadd": 0xE8A1,
    "appdata": 0xE713, "edgedata": 0xE774, "keepinst": 0xE72E, "large": 0xEDA2, "modsoff": 0xE7FC, "exeinst": 0xE896, "games": 0xE7FC, "old": 0xE81C,
    "security": 0xEA18,
}
_made, _font = {}, None


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("w", ctypes.c_int32), ("h", ctypes.c_int32),
                ("planes", ctypes.c_uint16), ("bits", ctypes.c_uint16), ("rest", ctypes.c_uint32 * 7)]


def _mask(code, size, font):
    """How much ink each pixel has (bytes, size x size), or None if the font is missing."""
    gdi = ctypes.WinDLL("gdi32")
    ptr = ctypes.c_void_p
    for f in ("CreateCompatibleDC", "CreateDIBSection", "CreateFontW", "SelectObject"):
        getattr(gdi, f).restype = ptr
    gdi.SelectObject.argtypes = [ptr, ptr]
    gdi.DeleteObject.argtypes = gdi.DeleteDC.argtypes = gdi.CreateCompatibleDC.argtypes = [ptr]
    gdi.CreateDIBSection.argtypes = [ptr, ptr, ctypes.c_uint, ptr, ptr, ctypes.c_uint32]
    gdi.TextOutW.argtypes = [ptr, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p, ctypes.c_int]
    gdi.GetTextFaceW.argtypes = [ptr, ctypes.c_int, ctypes.c_wchar_p]
    gdi.SetTextColor.argtypes = gdi.SetBkColor.argtypes = [ptr, ctypes.c_uint32]
    dc = gdi.CreateCompatibleDC(None)
    info = _BITMAPINFO(40, size, -size, 1, 32)
    bits = ptr()
    bmp = gdi.CreateDIBSection(dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
    fnt = gdi.CreateFontW(-size, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, font)      # 4 = smooth edges
    old = gdi.SelectObject(dc, bmp), gdi.SelectObject(dc, fnt)
    try:
        face = ctypes.create_unicode_buffer(64)
        gdi.GetTextFaceW(dc, 64, face)
        if face.value != font:
            return None
        gdi.SetTextColor(dc, 0xFFFFFF)
        gdi.SetBkColor(dc, 0)
        gdi.TextOutW(dc, 0, 0, chr(code), 1)
        gdi.GdiFlush()
        return ctypes.string_at(bits, size * size * 4)[1::4]
    finally:
        gdi.SelectObject(dc, old[0])
        gdi.SelectObject(dc, old[1])
        gdi.DeleteObject(fnt)
        gdi.DeleteObject(bmp)
        gdi.DeleteDC(dc)


def _png(size, pixels, gap=0):
    """PNG file bytes from size*size (r, g, b, a) bytes, with an empty strip of 'gap' pixels on the right."""
    raw = b"".join(b"\0" + pixels[y * size * 4:(y + 1) * size * 4] + bytes(gap * 4) for y in range(size))

    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", size + gap, size, 8, 6, 0, 0, 0)) +
            part(b"IDAT", zlib.compress(raw)) + part(b"IEND", b""))


def _rgb(color):
    return bytes.fromhex(color[1:])


def get(name, size, color=BLUE, gap=0, drop=0):
    """PhotoImage, or '' when there is no icon font. gap: empty space before the text next to it.
    drop: pixels to move the drawing down, to line it up with the letters."""
    global _font
    key = (name, size, color, gap, drop)
    if key not in _made:
        _made[key] = ""
        try:
            for font in ([_font] if _font else FONTS) if os.name == "nt" else ():
                mask = _mask(GLYPHS[name], size, font)
                if mask:
                    mask = bytes(drop * size) + mask[:(size - drop) * size]
                    _font, rgb = font, _rgb(color)
                    _made[key] = tk.PhotoImage(data=_png(size, b"".join(rgb + bytes((a,)) for a in mask), gap))
                    break
        except Exception:                      # icons are decoration: never let them stop the app
            log.exception("cannot draw icon %s", name)
    return _made[key]


def put(button, name, size, color=BLUE, text=True):
    """Adds an icon to a ttk button, greyed out together with it."""
    gap = size // 2 if text else 0
    img = get(name, size, color, gap)
    if img:
        button.configure(image=(img, "disabled", get(name, size, GREY, gap)), compound="left" if text else "image")
    return button


def font_name():
    """The icon font of this PC, or None."""
    if not _font and os.name == "nt":
        get("close", 12)
    return _font


class ActionButton(ttk.Button):
    """A filled button for what starts something (blue) or stops it (red). Grey while it cannot be used.

    It turns red by itself when its text becomes "Stop".
    """

    def __init__(self, parent, text, command, icon, size, state="normal", prefix=""):
        self._icon, self._size, self._prefix = icon, size, prefix
        self.mover = None                      # a Mover that runs as long as this button says "Stop"
        super().__init__(parent, text=text, command=command, state=state, cursor="hand2")
        self._paint()

    def resize(self, size):
        self._size = size
        self._paint()

    def configure(self, cnf=None, **kw):
        out = super().configure(cnf, **kw) if cnf or kw else super().configure()
        if "text" in kw:
            self._paint()
            if self.mover:
                self.mover.start("busy") if kw["text"] == "Stop" else self.mover.stop()
        return out
    config = configure

    def _paint(self):
        stop = str(self.cget("text")) == "Stop"
        name, gap = "stop" if stop else self._icon, self._size // 2
        img = get(name, self._size, "#ffffff", gap)
        super().configure(style=self._prefix + ("Stop.TButton" if stop else "Accent.TButton"))
        if img:
            super().configure(image=(img, "disabled", get(name, self._size, "#8a8a8a", gap)), compound="left")


# what moves while the app works: icon, its part of the space, pictures in one round, time for each (ms)
MOVES = {"busy": ("refresh", 0.9, 30, 40), "scan": ("scan", 0.74, 30, 50), "clean": ("clean", 0.8, 24, 45)}


def _moved(kind, size, color):
    """The pictures of one round: the arrow turns, the magnifier circles, the broom sweeps. [] without an icon font."""
    key = ("move", kind, size, color)
    if key in _made:
        return _made[key]
    name, part, count, _ = MOVES[kind]
    _made[key], out, small = [], [], round(size * part)
    get(name, small)                           # finds the font
    mask = _mask(GLYPHS[name], small, _font) if _font else None
    if not mask:
        return []
    ink = [(i % small, i // small) for i, a in enumerate(mask) if a > 60]
    mx, my = ((min(v) + max(v)) / 2 for v in zip(*ink))        # the middle of the drawing
    rgb, half = _rgb(color), (size - 1) / 2
    for n in range(count):
        turn = 2 * math.pi * n / count
        angle = dx = dy = 0
        px, py = mx, my                        # the point it turns around
        if kind == "busy":
            angle = turn
        elif kind == "scan":
            dx, dy = size * 0.11 * math.cos(turn), size * 0.11 * math.sin(turn)
        else:                                  # held at the top of the handle
            angle, px, py = 0.2 * math.sin(turn), small * 0.9, small * 0.1
        cos, sin = math.cos(angle), math.sin(angle)
        ox, oy = half - mx + px + dx, half - my + py + dy
        pixels = bytearray()
        for y in range(size):
            for x in range(size):
                u, v = x - ox, y - oy
                sx, sy = cos * u + sin * v + px, cos * v - sin * u + py
                ix, iy = math.floor(sx), math.floor(sy)
                ink = 0
                if -1 <= ix < small and -1 <= iy < small:
                    fx, fy = sx - ix, sy - iy
                    for gx, gy, share in ((ix, iy, (1 - fx) * (1 - fy)), (ix + 1, iy, fx * (1 - fy)),
                                          (ix, iy + 1, (1 - fx) * fy), (ix + 1, iy + 1, fx * fy)):
                        if 0 <= gx < small and 0 <= gy < small:
                            ink += mask[gy * small + gx] * share
                pixels += rgb + bytes((min(255, round(ink)),))
        out.append(tk.PhotoImage(data=_png(size, bytes(pixels))))
    _made[key] = out
    return out


def animations_on():
    """False if the user switched off animation effects in Windows Settings > Accessibility > Visual effects."""
    on = ctypes.c_int(1)
    if os.name == "nt":
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)       # SPI_GETCLIENTAREAANIMATION
    return bool(on.value)


class Mover(ttk.Label):
    """A small moving picture that shows the app is working. Takes no room while nothing happens."""

    def __init__(self, parent, size, pad=(0, 0)):
        super().__init__(parent)
        self._size, self._pad = size, pad      # functions or numbers, so the text size slider works
        self._kind = self._timer = None
        self._shots, self._at = [], 0

    def start(self, kind):
        self.stop()
        try:
            self._shots = _moved(kind, self._size(), BLUE)
        except Exception:                      # decoration: never let it stop the work
            log.exception("cannot draw the moving icon")
            self._shots = []
        self._kind = kind
        if self._shots:
            left, right = self._pad() if callable(self._pad) else self._pad
            self.configure(image=self._shots[0], padding=(left, 0, right, 0))
            if animations_on():
                self._timer = self.after(MOVES[kind][3], self._next)

    def _next(self):
        self._at = (self._at + 1) % len(self._shots)
        self.configure(image=self._shots[self._at])
        self._timer = self.after(MOVES[self._kind][3], self._next)

    def stop(self):
        if self._timer:
            self.after_cancel(self._timer)
        self._kind = self._timer = None
        self._at = 0
        self.configure(image="", padding=0)

    def resize(self):
        if self._kind:
            self.start(self._kind)


def app_icon(size=64):
    """White broom on a blue rounded square, for the window and taskbar. '' if not possible."""
    key = ("app", size)
    if key not in _made:
        _made[key] = ""
        try:
            inner = size * 5 // 8
            get("clean", inner)                # finds the font
            mask = _mask(GLYPHS["clean"], inner, _font) if _font else None
            if mask:
                off, r, out = (size - inner) // 2, size * 0.2, bytearray()
                blue = _rgb(BLUE)
                for y in range(size):
                    for x in range(size):
                        dx = max(r - x - 0.5, x + 0.5 - (size - r), 0)
                        dy = max(r - y - 0.5, y + 0.5 - (size - r), 0)
                        edge = min(1.0, max(0.0, r + 0.5 - (dx * dx + dy * dy) ** 0.5))
                        ix, iy = x - off, y - off
                        a = mask[iy * inner + ix] if 0 <= ix < inner and 0 <= iy < inner else 0
                        out += bytes(b + (255 - b) * a // 255 for b in blue) + bytes((int(edge * 255),))
                _made[key] = tk.PhotoImage(data=_png(size, bytes(out)))
        except Exception:
            log.exception("cannot draw the window icon")
    return _made[key]
