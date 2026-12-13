"""A Windows 11 look for ttk: rounded buttons and fields, white cards, thin scroll bars, Windows 11's own font.

Everything is drawn here at the right size, so no pictures have to be included. Windows' built-in ttk theme cannot be
recoloured or rounded. If anything fails, the app keeps that built-in theme.
"""
import logging
import struct
import tkinter as tk
import tkinter.font as tkfont
import zlib

import icons

log = logging.getLogger("chosti")
BACK, CARD, LINE, EDGE = "#f3f3f3", "#ffffff", "#e5e5e5", "#d0d0d0"
TEXT, SOFT, OFF = "#1b1b1b", "#5c5c5c", "#9d9d9d"
ACCENT, ACCENT_OVER, ACCENT_DOWN = "#0067c0", "#1975c5", "#3183ca"
RED, RED_OVER, RED_DOWN = "#c42b1c", "#cb4133", "#d05749"
NAVY, NAVY_OVER, TINT, TINT_OVER = "#00396b", "#0b4a80", "#d6e8f8", "#c3ddf4"
PICKED = "#dcebf8"
_images = {}             # (root, scale) -> {name: PhotoImage}; Tk forgets pictures nobody holds on to


def _rgb(color):
    return tuple(bytes.fromhex(color[1:]))


def _png(w, h, rows):
    raw = b"".join(b"\0" + r for r in rows)

    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) +
            part(b"IDAT", zlib.compress(raw, 1)) + part(b"IEND", b""))


def rounded(w, h, r, fill, edge=None, line=1.0, under=None):
    """Picture of a rounded box with smooth corners. edge: colour of a line around it, line: its width.
    under: a darker colour for the bottom line, as Windows 11 gives its buttons and text fields."""
    r = min(r, w / 2, h / 2)
    n = min(int(r) + 2, (min(w, h) + 1) // 2)            # only the corners need to be worked out pixel by pixel
    f, e = _rgb(fill), _rgb(edge or fill)
    u = _rgb(under) if under else e

    def pixel(x, y, rim):
        dx, dy = max(r - x - 0.5, 0), max(r - y - 0.5, 0)
        d = r - (dx * dx + dy * dy) ** 0.5 if dx and dy else min(x, y) + 0.5      # distance to the outside
        a = min(1.0, max(0.0, d + (0.5 if dx and dy else 1)))
        k = min(1.0, max(0.0, d - line + 0.5)) if edge else 1.0
        return bytes(round(c * k + o * (1 - k)) for c, o in zip(f, rim)) + bytes((round(a * 255),))

    def row(y, rim):
        left = [pixel(x, y, rim) for x in range(n)]
        mid = pixel(n + r, y, rim) if y < n else bytes(f) + b"\xff"
        return b"".join(left) + mid * (w - 2 * n) + b"".join(reversed(left))
    top = [row(y, e) for y in range(n)]
    side = [pixel(x, n + r, e) for x in range(n)]
    middle = b"".join(side) + (bytes(f) + b"\xff") * (w - 2 * n) + b"".join(reversed(side))
    bottom = [row(y, u) for y in reversed(range(n))]
    return tk.PhotoImage(data=_png(w, h, top + [middle] * (h - 2 * n) + bottom))


def _sign(size, name, color, share=0.75):
    """A small sign from the icon font in the middle of an empty square, as (mask, colour), or None."""
    inner = max(6, round(size * share))
    font = icons.font_name()
    mask = icons._mask(icons.GLYPHS[name], inner, font) if font else None
    return (mask, inner, _rgb(color)) if mask else None


def stamp(size, gap, box=None, sign=None):
    """Picture of size x size with 'gap' empty pixels on the right: a rounded box (r, fill, edge, line) and a sign."""
    rows = [[(0, 0, 0, 0)] * (size + gap) for _ in range(size)]
    if box:
        r, fill, edge, line = box
        f, e, half = _rgb(fill), _rgb(edge), size / 2
        for y in range(size):
            for x in range(size):
                dx = max(abs(x + 0.5 - half) - (half - r), 0)
                dy = max(abs(y + 0.5 - half) - (half - r), 0)
                d = r - (dx * dx + dy * dy) ** 0.5 if dx or dy else min(
                    half - abs(x + 0.5 - half), half - abs(y + 0.5 - half))
                a, k = min(1.0, max(0.0, d + 0.5)), min(1.0, max(0.0, d - line + 0.5))
                rows[y][x] = tuple(round(c * k + o * (1 - k)) for c, o in zip(f, e)) + (round(a * 255),)
    if sign:
        mask, inner, ink = sign
        off = (size - inner) // 2
        for y in range(inner):
            for x in range(inner):
                a = mask[y * inner + x]
                if a:
                    old = rows[y + off][x + off]
                    if old[3]:
                        rows[y + off][x + off] = tuple((c * a + o * (255 - a)) // 255 for c, o in zip(ink, old)) + (old[3],)
                    else:
                        rows[y + off][x + off] = ink + (a,)
    return tk.PhotoImage(data=_png(size + gap, size, [b"".join(bytes(p) for p in r) for r in rows]))


def set_fonts():
    """Windows 11's font for everything, or Segoe UI on Windows 10. Returns the bold and title family names."""
    have = set(tkfont.families())

    def first(*names):
        return next((n for n in names if n in have), "Segoe UI")
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont", "TkTooltipFont"):
        tkfont.nametofont(name).configure(family=first("Segoe UI Variable Text"), size=10, weight="normal")
    return first("Segoe UI Variable Text Semibold", "Segoe UI Semibold"), \
        first("Segoe UI Variable Display Semibold", "Segoe UI Variable Display Semib", "Segoe UI Semibold")


def use(style, scale):
    """Switches to the theme for this scale (1.0 = 100%), drawing it the first time."""
    name = f"chosti{round(scale * 100)}"
    if name not in style.theme_names():
        _images[str(style.master), name] = pics = {}
        style.theme_create(name, parent="clam")
        style.theme_use(name)
        _draw(style, pics, lambda n: max(1, round(n * scale)))
    style.theme_use(name)


def _draw(style, pics, sc):
    font = "TkDefaultFont"
    line = max(1.0, sc(10) / 10)

    def box(key, size, r, fill, edge=None, under=None):
        pics[key] = rounded(size, size, sc(r), fill, edge, line, under)
        return pics[key]

    def stretch(element, normal, *states, r, padding, size=None):
        """An element that stretches a picture but keeps its corners as they are."""
        style.element_create(element, "image", normal, *states, border=sc(r) + 2, padding=padding, sticky="nsew")

    style.configure(".", background=BACK, foreground=TEXT, font=font, borderwidth=0, focuscolor=TEXT,
                    troughcolor=BACK, selectbackground=ACCENT, selectforeground="#ffffff", insertcolor=TEXT,
                    insertwidth=max(1, sc(1)))
    style.map(".", foreground=[("disabled", OFF)])
    big = sc(32)

    # cards: white rounded areas that hold things which belong together
    stretch("Card.field", box("card", sc(64), 8, CARD, LINE), r=8, padding=0)
    style.layout("Card.TFrame", [("Card.field", {"sticky": "nsew"})])
    style.configure("Card.TFrame", background=BACK)
    for kind in ("TLabel", "TCheckbutton", "TRadiobutton", "TFrame"):
        style.configure("On." + kind, background=CARD)
    style.configure("Soft.TLabel", foreground=SOFT)
    style.configure("Line.TFrame", background=LINE)

    # buttons
    def button(name, fill, over, down, off, ink, off_ink, edge=None, under=None, r=5, pad=(11, 5)):
        e = edge
        normal = box(name + ".n", big, r, fill, e, under)
        stretch(name + ".field", normal, ("disabled", box(name + ".x", big, r, off, e and LINE)),
                ("pressed", box(name + ".p", big, r, down, e)), ("active", box(name + ".a", big, r, over, e, under)),
                ("focus", box(name + ".f", big, r, fill, TEXT)), r=r, padding=0)
        style.layout(name, [(name + ".field", {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})])
        for full, back in ((name, BACK), ("On." + name, CARD)):      # On.: the corners show the card behind it
            style.configure(full, foreground=ink, padding=tuple(sc(p) for p in pad), anchor="center", background=back)
            style.map(full, foreground=[("disabled", off_ink)], background=[])
    button("TButton", "#fdfdfd", "#f6f6f6", "#f0f0f0", "#f7f7f7", TEXT, OFF, LINE, EDGE)
    button("Accent.TButton", ACCENT, ACCENT_OVER, ACCENT_DOWN, "#d4d4d4", "#ffffff", "#8a8a8a", pad=(18, 8))
    button("Stop.TButton", RED, RED_OVER, RED_DOWN, "#d4d4d4", "#ffffff", "#8a8a8a", pad=(18, 8))
    style.layout("Left.TButton", style.layout("TButton"))
    style.configure("Left.TButton", foreground=TEXT, anchor="w", padding=(sc(12), sc(7)))

    # the four function buttons: shaded, the chosen one dark
    stretch("Function.field", box("fn.n", sc(48), 8, TINT, "#b4d3ee"),
            ("selected", "active", box("fn.sa", sc(48), 8, NAVY_OVER)), ("selected", box("fn.s", sc(48), 8, NAVY)),
            ("active", box("fn.a", sc(48), 8, TINT_OVER, "#9cc5e8")), ("focus", box("fn.f", sc(48), 8, TINT, NAVY)),
            r=8, padding=0)
    style.layout("Function.TRadiobutton", [("Function.field", {"sticky": "nsew", "children": [
        ("Radiobutton.padding", {"sticky": "nsew", "children": [("Radiobutton.label", {"sticky": "nsew"})]})]})])
    style.configure("Function.TRadiobutton", foreground=NAVY, anchor="center", padding=(sc(10), sc(13)), background=BACK)
    style.map("Function.TRadiobutton", foreground=[("selected", "#ffffff")], background=[])

    # tick boxes and round choices
    n, gap = sc(18), sc(8)

    def choice(element, r, marks):
        normal, *states = [(st, pics.setdefault(f"{element}{i}", stamp(n, gap, (r, fill, edge, w), sign)))
                           for i, (st, fill, edge, w, sign) in enumerate(marks)]
        style.element_create(element, "image", normal[1], *[tuple(st) + (img,) for st, img in states], sticky="w")
    tick = _sign(n, "done", "#ffffff", 0.8)
    choice("Check.box", sc(4), [((), "#fbfbfb", "#8a8a8a", line, None),
                                (("disabled", "selected"), "#c4c4c4", "#c4c4c4", line, tick),
                                (("disabled",), "#f7f7f7", "#c8c8c8", line, None),
                                (("selected", "active"), ACCENT_OVER, ACCENT_OVER, line, tick),
                                (("selected",), ACCENT, ACCENT, line, tick),
                                (("active",), "#f0f0f0", "#6e6e6e", line, None)])
    ring = n * 0.27
    choice("Round.box", n / 2, [((), "#fbfbfb", "#8a8a8a", line, None),
                                (("disabled", "selected"), "#ffffff", "#c4c4c4", ring, None),
                                (("disabled",), "#f7f7f7", "#c8c8c8", line, None),
                                (("selected", "active"), "#ffffff", ACCENT_OVER, n * 0.23, None),
                                (("selected",), "#ffffff", ACCENT, ring, None),
                                (("active",), "#f0f0f0", "#6e6e6e", line, None)])
    for kind, element in (("Checkbutton", "Check.box"), ("Radiobutton", "Round.box")):
        for prefix in ("", "On."):
            style.layout(f"{prefix}T{kind}", [(f"{kind}.padding", {"sticky": "nsew", "children": [
                (element, {"side": "left", "sticky": ""}),
                (f"{kind}.focus", {"side": "left", "sticky": "", "children": [(f"{kind}.label", {"sticky": "nsew"})]})]})])
            style.configure(f"{prefix}T{kind}", padding=(0, sc(3)), background=CARD if prefix else BACK, focusthickness=1)
            style.map(f"{prefix}T{kind}", background=[], foreground=[("disabled", OFF)])

    # text fields
    field = box("field", big, 5, "#ffffff", LINE, "#868686")
    for element in ("Entry.box", "Combo.box", "Spin.box"):
        stretch(element, field, ("disabled", box(element + "x", big, 5, "#f7f7f7", LINE)),
                ("focus", box(element + "f", big, 5, "#ffffff", LINE, ACCENT)), r=5, padding=0)
    small = sc(22)
    for key, sign, share in (("down", "down", 0.5), ("up", "up", 0.4), ("less", "down", 0.4)):
        pics["arrow." + key] = stamp(small, 0, None, _sign(small, sign, SOFT, share))
    style.element_create("Combo.downarrow", "image", pics["arrow.down"], sticky="")
    style.layout("TEntry", [("Entry.box", {"sticky": "nsew", "children": [
        ("Entry.padding", {"sticky": "nsew", "children": [("Entry.textarea", {"sticky": "nsew"})]})]})])
    style.layout("TCombobox", [("Combo.box", {"sticky": "nsew", "children": [
        ("Combo.downarrow", {"side": "right", "sticky": "ns"}),
        ("Combobox.padding", {"sticky": "nsew", "children": [("Combobox.textarea", {"sticky": "nsew"})]})]})])
    # side by side, like the number fields in Windows 11; Tk finds them by the words uparrow and downarrow
    style.element_create("Number.uparrow", "image", pics["arrow.up"], sticky="")
    style.element_create("Number.downarrow", "image", pics["arrow.less"], sticky="")
    style.layout("TSpinbox", [("Spin.box", {"sticky": "nsew", "children": [
        ("Number.downarrow", {"side": "right", "sticky": "ns"}), ("Number.uparrow", {"side": "right", "sticky": "ns"}),
        ("Spinbox.padding", {"sticky": "nsew", "children": [("Spinbox.textarea", {"sticky": "nsew"})]})]})])
    for kind in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(kind, padding=(sc(9), sc(5), sc(4), sc(6)), background=CARD, fieldbackground=CARD, foreground=TEXT)
        style.map(kind, fieldbackground=[], background=[], foreground=[("disabled", OFF)],
                  selectbackground=[("!focus", CARD)], selectforeground=[("!focus", TEXT)])

    # thin scroll bars without arrows
    t, w = sc(12), sc(6)
    for key, color in (("n", "#a8a8a8"), ("a", "#7d7d7d")):
        for way in "vh":
            bar = stamp_bar(t, w, sc(24), color, way)
            pics[f"bar.{way}{key}"] = bar
    for way, full, side in (("v", "Vertical", "ns"), ("h", "Horizontal", "ew")):
        cap = sc(5)
        style.element_create(f"Thin.{full}.thumb", "image", pics[f"bar.{way}n"], ("disabled", pics[f"bar.{way}n"]),
                             ("active", pics[f"bar.{way}a"]),
                             border=(0, cap) if way == "v" else (cap, 0), sticky="nsew")
        style.layout(f"{full}.TScrollbar", [(f"{full}.Scrollbar.trough", {"sticky": side, "children": [
            (f"Thin.{full}.thumb", {"expand": "1", "sticky": "nsew"})]})])
        style.configure(f"{full}.TScrollbar", troughcolor=CARD, background=CARD, bordercolor=CARD, darkcolor=CARD,
                        lightcolor=CARD, borderwidth=0, troughrelief="flat", relief="flat")

    # slider
    knob = sc(18)
    pics["knob"] = stamp(knob, 0, (knob / 2, ACCENT, "#ffffff", knob * 0.2))
    pics["knob.a"] = stamp(knob, 0, (knob / 2, ACCENT, "#ffffff", knob * 0.12))
    pics["rail"] = stamp_bar(knob, max(2, sc(4)), sc(40), "#8a8a8a", "h")
    style.element_create("Slide.slider", "image", pics["knob"], ("active", pics["knob.a"]), sticky="")
    style.element_create("Slide.trough", "image", pics["rail"], border=(sc(4), 0), sticky="ew")
    style.layout("Horizontal.TScale", [("Slide.trough", {"sticky": "ew", "children": [
        ("Slide.slider", {"side": "left", "sticky": ""})]})])
    style.configure("Horizontal.TScale", background=BACK)

    # lists
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nsew"})])
    style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT, borderwidth=0)
    style.map("Treeview", background=[("selected", PICKED)], foreground=[("selected", TEXT)])
    style.layout("Treeview.Heading", [("Treeheading.cell", {"sticky": "nsew"}), ("Treeheading.padding", {
        "sticky": "nsew", "children": [("Treeheading.image", {"side": "right", "sticky": ""}),
                                       ("Treeheading.text", {"sticky": "we"})]})])
    style.configure("Treeview.Heading", background=CARD, foreground=SOFT, font=font, relief="flat", borderwidth=0,
                    padding=(sc(8), sc(6)), bordercolor=CARD, lightcolor=CARD, darkcolor=CARD)
    style.map("Treeview.Heading", background=[("active", "#f3f3f3")], relief=[])
    # Tk 9 does not tell a picture whether its row is open, so this is Tk's own arrow
    style.element_create("Fold.indicator", "from", "default", "Treeitem.indicator")
    style.configure("Treeview.Item", indicatorsize=sc(9), indicatormargins=(sc(6), sc(2), sc(8), sc(2)), foreground=SOFT)
    style.configure("Item", indicatorsize=sc(9), indicatormargins=(sc(6), sc(2), sc(8), sc(2)), foreground=SOFT)
    for cell in ("Cell", "Treeview.Cell"):
        style.configure(cell, padding=(sc(8), 0))
    style.layout("Treeview.Item", [("Treeitem.padding", {"sticky": "nsew", "children": [
        ("Fold.indicator", {"side": "left", "sticky": ""}), ("Treeitem.image", {"side": "left", "sticky": ""}),
        ("Treeitem.text", {"sticky": "nsew"})]})])
    style.configure("Treeview", indent=sc(20))

    # pages without tabs
    style.layout("Pages.TNotebook.Tab", [])
    style.layout("Pages.TNotebook", [])
    style.configure("Pages.TNotebook", background=BACK, borderwidth=0, bordercolor=BACK, lightcolor=BACK,
                    darkcolor=BACK, padding=0, tabmargins=0)


def stamp_bar(thick, wide, length, color, way):
    """A round-ended bar 'wide' pixels wide in the middle of a strip 'thick' pixels wide."""
    ink, r, off = bytes(_rgb(color)), wide / 2, (thick - wide) / 2

    def alpha(along, across):
        dy = max(r - along - 0.5, along + 0.5 - (length - r), 0)
        dx = abs(across + 0.5 - off - r)
        return round(255 * min(1.0, max(0.0, r - (dx * dx + dy * dy) ** 0.5 + 0.5)))
    if way == "v":
        rows = [b"".join(ink + bytes((alpha(y, x),)) for x in range(thick)) for y in range(length)]
        return tk.PhotoImage(data=_png(thick, length, rows))
    rows = [b"".join(ink + bytes((alpha(x, y),)) for x in range(length)) for y in range(thick)]
    return tk.PhotoImage(data=_png(length, thick, rows))
