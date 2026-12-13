"""Windows 11 style icons, drawn from the icon font that comes with Windows (nothing to download).

Windows 11 has 'Segoe Fluent Icons', Windows 10 'Segoe MDL2 Assets'. Elsewhere the app simply has no icons.
"""
import ctypes
import logging
import os
import struct
import tkinter as tk
import zlib

log = logging.getLogger("chosti")

FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")
BLUE, GREY = "#0067c0", "#a0a0a0"
GLYPHS = {
    "scan": 0xE721, "stop": 0xE71A, "browse": 0xE838, "refresh": 0xE72C, "bin": 0xE74D, "tips": 0xEA80,
    "log": 0xE8A5, "tick": 0xE73A, "untick": 0xE739, "clean": 0xEA99, "apps": 0xE71D, "chart": 0xEB05,
    "folders": 0xE8B7, "close": 0xE711, "admin": 0xEA18, "size": 0xE8E9, "go": 0xE72A, "info": 0xE946,
    # categories
    "temp": 0xE823, "browser": 0xE774, "launcher": 0xE7FC, "shader": 0xE7F4, "devcache": 0xE943,
    "cache": 0xE81E, "winupdate": 0xE895, "dumps": 0xE7BA, "logs": 0xE8A5, "oldapps": 0xE7B8,
    "dupes": 0xE8C8, "installers": 0xE896, "clipchamp": 0xE714, "steam": 0xE7FC, "downloads": 0xE896,
    "setup": 0xE90F, "drivers": 0xE950, "backups": 0xE777, "leftapps": 0xE7B8, "officeadd": 0xE8A1,
    "appdata": 0xE713, "edgedata": 0xE774, "keepinst": 0xE72E, "large": 0xEDA2, "old": 0xE81C,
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
    gap = size // 3 if text else 0
    img = get(name, size, color, gap)
    if img:
        button.configure(image=(img, "disabled", get(name, size, GREY, gap)), compound="left" if text else "image")
    return button


class ActionButton(tk.Button):
    """A filled button for what starts something (blue) or stops it (red). Grey while it cannot be used.

    It turns red by itself when its text becomes "Stop". Windows' own ttk buttons cannot be filled.
    """
    FILL = {"start": ("#0067c0", "#1a76c8"), "stop": ("#c42b1c", "#d13f31")}      # normal, mouse over it

    def __init__(self, parent, text, command, icon, font, size, state="normal"):
        self._icon, self._size, self._over, self._off, self._text_font = icon, size, False, state == "disabled", font
        super().__init__(parent, text=text, font=font, relief="flat", borderwidth=0, highlightthickness=2,
                         highlightcolor="#000000", command=lambda: None if self._off else command())
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.resize(size)

    def _hover(self, over):
        self._over = over
        self._paint()

    def resize(self, size):
        self._size = size
        self._paint()

    # Tk draws a pale patch behind the icon of a disabled button, so "disabled" is done here instead
    def configure(self, cnf=None, **kw):
        if "state" in kw:
            self._off = str(kw.pop("state")) == "disabled"
        out = super().configure(cnf, **kw) if cnf or kw else None
        self._paint()
        return out
    config = configure

    def cget(self, key):
        return ("disabled" if self._off else "normal") if key == "state" else super().cget(key)
    __getitem__ = cget

    def _paint(self):
        stop = self.cget("text") == "Stop"
        normal, over = self.FILL["stop" if stop else "start"]
        fill = "#dedede" if self._off else over if self._over else normal
        ink = "#8a8a8a" if self._off else "#ffffff"
        # Tk puts padx at both sides AND between icon and text, so padx is the small gap in the middle and the
        # room at the sides comes from the width. Icon and text then sit in the middle together.
        font, gap = self._text_font, self._size // 3
        line = font.metrics("linespace")
        img = get("stop" if stop else self._icon, self._size, GREY if self._off else ink,
                  drop=round(line * 0.06))                     # letters sit a little below the middle of their line
        if img:
            super().configure(width=self._size + gap + font.measure(self.cget("text")) + 2 * self._size,
                              height=max(line, self._size) + self._size, padx=gap, pady=0)
        else:
            super().configure(width=0, height=0, padx=self._size, pady=self._size // 2)
        super().configure(background=fill, activebackground=fill if self._off else over, foreground=ink,
                          activeforeground=ink, image=img or "", compound="left", highlightbackground=fill,
                          cursor="" if self._off else "hand2", takefocus=not self._off)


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
