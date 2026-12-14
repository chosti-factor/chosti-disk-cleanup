"""
Chosti Disk Cleanup - the "List Apps & Games" and "All space used" tabs.

Neither tab deletes anything itself:
  * List Apps & Games lists installed programs and starts THEIR OWN uninstaller.
  * All space used only shows folder sizes.
Used by disk_cleanup.py; not meant to be run on its own.
"""

import csv
import ctypes
import glob
import io
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import icons
import speed
import theme

IS_WIN = os.name == "nt"
if IS_WIN:
    import winreg

log = logging.getLogger("chosti")

REPARSE, CLOUD_ONLY = 0x400, 0x1000 | 0x40000 | 0x400000     # Windows file attributes
SPARSE_OR_COMPRESSED = 0x200 | 0x800
BIG_FILE = 50 * 1024 * 1024       # files this big get their own row in the space tab
MAX_CHILDREN = 300                # rows shown per folder in the space tab
SETTINGS_APPS = "ms-settings:appsfeatures"


def is_link(st):
    return bool(getattr(st, "st_file_attributes", 0) & REPARSE)


def is_cloud_folder(st):
    """OneDrive marks its folder like a link, but the files in it can be on this PC."""
    return getattr(st, "st_reparse_tag", 0) & 0xFFFF0FFF == 0x9000001A


def is_cloud(st):
    return bool(getattr(st, "st_file_attributes", 0) & CLOUD_ONLY)


def folder_size(path, cancel, skip=()):
    """Bytes in a folder. Links are not followed; 'skip' = normcased folder paths to leave out."""
    total, stack = 0, [path]
    while stack and not cancel.is_set():
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                        if e.is_dir(follow_symlinks=False):
                            if not is_link(st) and os.path.normcase(e.path) not in skip:
                                stack.append(e.path)
                        elif not is_cloud(st):
                            total += st.st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


# --------------------------------------------------------------------------
# Installed apps
# --------------------------------------------------------------------------
class AppInfo:
    """size_kind: 'exact' (measured / from the launcher), 'estimate' (from Windows),
    'shared' (its folder is counted in another row) or 'unknown'."""

    def __init__(self, name, source, location="", size=0, size_kind="unknown", command="", date="",
                 publisher="", family=""):
        self.name, self.source, self.location = name, source, location
        self.size, self.size_kind, self.command, self.date = size, size_kind, command, date
        self.publisher, self.family = publisher, family      # family: Microsoft Store package
        self.inside = []      # names of other listed apps that live inside this one's folder


def steam_libraries():
    """(steam folder, [library folders])"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            steam = os.path.normpath(winreg.QueryValueEx(k, "SteamPath")[0])
        with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), encoding="utf-8") as f:
            libs = [p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', f.read())]
    except OSError:
        return "", []
    return steam, libs


def steam_games():
    """(steam folder, [AppInfo]) from Steam's own records."""
    steam, libs = steam_libraries()
    out, seen = [], set()
    for lib in libs:
        for man in glob.glob(os.path.join(glob.escape(lib), "steamapps", "appmanifest_*.acf")):
            try:
                with open(man, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue

            def val(key):
                m = re.search(rf'"{key}"\s+"([^"]*)"', text)
                return m[1] if m else ""
            appid = val("appid")
            if not appid.isdigit() or appid in seen:
                continue
            seen.add(appid)
            out.append(AppInfo(val("name") or f"Steam app {appid}", "Steam",
                               os.path.join(lib, "steamapps", "common", val("installdir")),
                               int(val("SizeOnDisk") or 0), "exact", f"steam://uninstall/{appid}"))
    return steam, out


def epic_games():
    base = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                        "Epic", "EpicGamesLauncher", "Data", "Manifests")
    out = []
    for p in glob.glob(os.path.join(glob.escape(base), "*.item")):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            loc = os.path.normpath(d["InstallLocation"])
            if os.path.isdir(loc):
                out.append(AppInfo(d.get("DisplayName") or os.path.basename(loc), "Epic Games", loc,
                                   int(d.get("InstallSize") or 0), "exact",
                                   "com.epicgames.launcher://store/library"))
        except (OSError, ValueError, KeyError) as exc:
            log.debug("cannot read Epic manifest %s (%s)", p, exc)
    return out


def registry_apps():
    """Programs shown in Windows' own 'Installed apps' list."""
    key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    out, seen = [], set()
    for hive, view in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
                       (winreg.HKEY_CURRENT_USER, 0)):
        try:
            root = winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    sub = winreg.EnumKey(root, i)
                    with winreg.OpenKey(root, sub) as k:
                        def val(name, default=""):
                            try:
                                return winreg.QueryValueEx(k, name)[0]
                            except OSError:
                                return default
                        name = str(val("DisplayName")).strip()
                        cmd = str(val("UninstallString")).strip()
                        if (not name or not cmd or val("SystemComponent", 0) or val("ParentKeyName")
                                or "steam://" in cmd.lower()):      # Steam games are read from Steam
                            continue
                        loc = str(val("InstallLocation")).strip().strip('"')
                        if (name, cmd) in seen:
                            continue
                        seen.add((name, cmd))
                        est = val("EstimatedSize", 0)
                        est = est * 1024 if isinstance(est, int) else 0
                        d = str(val("InstallDate"))
                        out.append(AppInfo(name, "Windows", os.path.normpath(loc) if loc else "", est,
                                           "estimate" if est else "unknown", cmd,
                                           f"{d[:4]}-{d[4:6]}-{d[6:]}" if re.fullmatch(r"\d{8}", d) else "",
                                           publisher=str(val("Publisher")).strip()))
                except OSError:
                    continue
    return out


def store_apps():
    """Microsoft Store apps and Xbox games (needs PowerShell)."""
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
              "$n=@{}; Get-StartApps | %{ $f=($_.AppID -split '!')[0]; if(-not $n[$f]){$n[$f]=$_.Name} };"
              "Get-AppxPackage | ?{ -not $_.IsFramework -and -not $_.NonRemovable -and "
              "$_.SignatureKind -ne 'System' } | %{ [pscustomobject]@{"
              "Name=$(if($n[$_.PackageFamilyName]){$n[$_.PackageFamilyName]}else{$_.Name});"
              "Fam=$_.PackageFamilyName; Loc=$_.InstallLocation} } | ConvertTo-Csv -NoTypeInformation")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)
        rows = list(csv.DictReader(io.StringIO(r.stdout.decode("utf-8-sig", "replace"))))
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("cannot list Store apps: %s", exc)
        return []
    return [AppInfo(d["Name"], "Microsoft Store", os.path.realpath(d["Loc"]), command=SETTINGS_APPS,
                    family=d.get("Fam") or "")
            for d in rows if d.get("Name") and d.get("Loc")]


def measurable(path):
    """True if the folder is specific enough to be one program's own folder."""
    p = os.path.normcase(os.path.normpath(path)) if path else ""
    if not p or not os.path.isabs(p) or not os.path.isdir(p) or os.path.dirname(p) == p:
        return False
    env = os.environ
    shared = [env.get(v, "") for v in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData",
                                       "USERPROFILE", "LOCALAPPDATA", "APPDATA")]
    shared.append(os.path.join(env.get("ProgramFiles", ""), "Common Files"))
    shared = [os.path.normcase(os.path.normpath(s)) for s in shared if s]
    windows = os.path.normcase(env.get("SystemRoot", r"C:\Windows")) + os.sep
    return p not in shared and not p.startswith(windows)


def list_apps(cancel, progress, sizes=True):
    """Installed apps, biggest first. sizes=False skips measuring their folders (much faster)."""
    progress("Reading the list of installed apps...")
    steam, apps = steam_games()
    apps += epic_games()
    taken = {os.path.normcase(a.location) for a in apps}
    for a in registry_apps() + store_apps():
        if steam and a.name == "Steam" and not a.location:
            a.location = steam        # Windows does not record it; needed for the games warning
        if a.location and os.path.normcase(a.location) in taken:
            continue                                   # the launcher already listed it
        apps.append(a)
    # A launcher's folder often contains its games: list those separately, count them once.
    places = [(os.path.normcase(a.location), a) for a in apps if a.location]
    for key, a in places:
        if measurable(a.location):
            a.inside = sorted({b.name for k, b in places if k.startswith(key + os.sep)})
    if not sizes:
        return apps
    sizes = {}                                         # several entries can share a folder
    for i, a in enumerate(apps):
        if cancel.is_set():
            return None
        if a.size_kind == "exact" or not measurable(a.location):
            continue
        progress(f"Measuring apps... {i + 1} / {len(apps)}   {a.name}")
        key = os.path.normcase(a.location)
        if key not in sizes:
            skip = {k for k, _ in places if k.startswith(key + os.sep)}
            if steam and key == os.path.normcase(steam):
                skip.add(os.path.join(key, "steamapps"))       # all Steam games
            sizes[key] = folder_size(a.location, cancel, skip)
            first = True
        else:
            first = False
        if key in taken or not first:                  # extra entry for a folder already counted
            a.size, a.size_kind = 0, "shared"
        elif sizes[key] or a.size_kind == "unknown":
            a.size, a.size_kind = sizes[key], "exact" if sizes[key] else "unknown"
    apps.sort(key=lambda a: a.size, reverse=True)
    return apps


def split_command(cmd):
    """'"C:\\x y\\un.exe" /S' -> (exe, arguments). Also copes with missing quotes."""
    cmd = os.path.expandvars(cmd.strip())
    if cmd.startswith('"'):
        exe, _, args = cmd[1:].partition('"')
        return exe, args.strip()
    for m in re.finditer(r"\.(exe|bat|cmd)(?=\s|$)", cmd, re.I):      # first one that exists
        if os.path.isfile(cmd[:m.end()]):
            return cmd[:m.end()], cmd[m.end():].strip()
    exe, _, args = cmd.partition(" ")
    return exe, args.strip()


def start_uninstaller(app):
    """Open the app's own uninstaller (or the launcher / Windows Settings)."""
    if "://" in app.command or app.command.startswith("ms-settings:"):
        os.startfile(app.command)
        return
    exe, args = split_command(app.command)
    folder = os.path.dirname(exe) if os.path.isabs(exe) else None
    # ShellExecute shows Windows' own administrator prompt when the uninstaller needs it
    rc = ctypes.windll.shell32.ShellExecuteW(None, "open", exe, args or None, folder, 1)
    if rc <= 32:
        raise OSError(f"Windows could not start the uninstaller (code {rc})")


class Tip:
    """A short text next to the mouse while it rests on a button that only has an icon."""

    def __init__(self, widget, text, app, above=False):
        self.above = above                     # for buttons at the bottom of the window
        self.widget, self.text, self.app, self.timer, self.win = widget, text, app, None, None
        widget.bind("<Enter>", self._enter, add="+")
        for event in ("<Leave>", "<ButtonPress>", "<Destroy>"):
            widget.bind(event, self._leave, add="+")

    def _enter(self, _event):
        self._leave()
        self.timer = self.widget.after(400, self._show)

    def _leave(self, _event=None):
        if self.timer:
            self.widget.after_cancel(self.timer)
        if self.win:
            self.win.destroy()
        self.timer = self.win = None

    def _show(self):
        self.timer, sc = None, self.app.sc
        self.win = win = tk.Toplevel(self.widget, background="#c8c8c8")
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        tk.Label(win, text=self.text, background="#ffffff", foreground="#1b1b1b", padx=sc(9), pady=sc(5)).pack(padx=1, pady=1)
        win.update_idletasks()
        x = self.widget.winfo_rootx() + (self.widget.winfo_width() - win.winfo_reqwidth()) // 2
        y = -win.winfo_reqheight() - sc(4) if self.above else self.widget.winfo_height() + sc(4)
        win.geometry(f"+{x}+{self.widget.winfo_rooty() + y}")
        win.deiconify()


def show_bar(bar, first, last):
    """Scroll bars only show when there is something to scroll."""
    bar.set(first, last)
    if float(first) <= 0 and float(last) >= 1:
        bar.grid_remove()
    else:
        bar.grid()


GREEN, YELLOW, RED = "#2e9e4f", "#e5a50a", "#d13438"
NEARLY_FULL, FULL = 75, 90                     # percent: from here yellow, from here red (the user's choice)


def drive_of(path):
    return os.path.splitdrive(os.path.abspath(path))[0] + os.sep if os.name == "nt" else path


def drive_name(drive):
    """'Games (D:)', or 'Local Disk (C:)' for a drive without a name, as Windows Explorer shows it."""
    if os.name != "nt":
        return drive
    name = ctypes.create_unicode_buffer(261)
    ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(drive), name, 261, None, None, None, None, 0)
    return f"{name.value or 'Local Disk'} ({drive.rstrip(os.sep)})"


class DriveMeter(ttk.Frame):
    """A drive as in Windows' This PC: icon, name, a bar that shows how full it is, and the free space."""

    def __init__(self, parent, app, human, width=230, short=False):
        on = "On." if app.themed else ""
        super().__init__(parent, **({"style": "On.TFrame"} if app.themed else {}))
        self.app, self.human, self.width, self.short = app, human, width, short
        self.percent = None
        self.icon = ttk.Label(self, style=on + "TLabel")
        self.icon.grid(row=0, column=0, rowspan=3, padx=(0, app.sc(10)))
        self.name = ttk.Label(self, style=on + "TLabel")
        self.name.grid(row=0, column=1, sticky="w")
        self.full = ttk.Label(self, style=on + "TLabel")
        self.full.grid(row=0, column=2, sticky="e", padx=(app.sc(6), 0))
        self.bar = tk.Canvas(self, highlightthickness=0, borderwidth=0,
                             background=ttk.Style().lookup(on + "TLabel", "background") or "#ffffff")
        self.bar.grid(row=1, column=1, columnspan=2, sticky="ew")
        self.free = ttk.Label(self, style=on + "TLabel")
        self.free.grid(row=2, column=1, columnspan=2, sticky="w")
        self.columnconfigure(1, weight=1)
        self.bar.bind("<Configure>", self._draw)
        self.resize()

    def show(self, path):
        """Shows the drive that holds this path. Empty if there is no such drive."""
        self.percent = None
        texts = "", "", ""
        try:
            use = shutil.disk_usage(path)
            if use.total:
                self.percent = 100 * (use.total - use.free) / use.total
                free = f"{self.human(use.free)} free" + ("" if self.short else f" of {self.human(use.total)}")
                texts = drive_name(drive_of(path)), f"{self.percent:.0f}% full", free
        except (OSError, ValueError):
            pass
        for label, text in zip((self.name, self.full, self.free), texts):
            label.configure(text=text)
        self.resize()

    def color(self):
        return RED if self.percent >= FULL else YELLOW if self.percent > NEARLY_FULL else GREEN

    def resize(self):
        sc = self.app.sc
        self.icon.configure(image=icons.get("large", sc(30), "#5c5c5c") if self.percent is not None else "")
        self.bar.configure(width=sc(self.width), height=sc(10))
        self._draw()

    def _draw(self, _event=None):
        w, h = self.bar.winfo_width(), self.app.sc(10)
        self.bar.delete("all")
        if self.percent is None or w < 3 * h:
            return
        thick = h - 2 * (h // 5)
        fill = max(thick, round(w * min(self.percent, 100) / 100))
        self.shots = [theme.rounded(w, thick, thick / 2, "#e3e3e3"), theme.rounded(fill, thick, thick / 2, self.color())]
        for shot in self.shots:
            self.bar.create_image(0, (h - thick) // 2, image=shot, anchor="nw")


class DriveRow(ttk.Frame):
    """All drives of this PC next to each other, for the page that covers them all."""

    def __init__(self, parent, app, human, **kw):
        super().__init__(parent, **kw)
        self.app, self.human, self.meters = app, human, {}

    def show(self, drives):
        if os.name == "nt":                    # a network drive that does not answer must not hold up the window
            drives = [d for d in drives if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(d)) != 4]
        if list(self.meters) != drives:
            for m in self.meters.values():
                m.destroy()
            self.meters = {d: DriveMeter(self, self.app, self.human, 110, short=True) for d in drives}
            for i, m in enumerate(self.meters.values()):
                m.grid(row=i // 5, column=i % 5, sticky="ew", padx=self.app.sc(9),
                       pady=(self.app.sc(8) if i >= 5 else 0, 0))
            for i in range(5):
                self.columnconfigure(i, weight=1 if i < len(drives) else 0, uniform="drive" if i < len(drives) else "")
        for d, m in self.meters.items():
            m.show(d)

    def resize(self):
        for m in self.meters.values():
            m.resize()


class WideTree(ttk.Treeview):
    """A list whose columns are never narrower than the text in them. What does not fit can be scrolled sideways.

    Tk itself always squeezes the columns into the window and cuts the texts. Here that only happens until the user
    opens a row. Closed categories do not count, so they do not make the list wide.
    """

    def __init__(self, parent, **kw):
        super().__init__(parent, **kw)
        self._longest, self._planned, self._wide = {}, None, None     # {row: [longest texts per column]}
        self.ready_font = None
        self.opened = False                    # the user opened a row: from then on it may be wider than the window
        for event in ("<<TreeviewOpen>>", "<<TreeviewClose>>"):
            self.bind(event, self._touched, add="+")
        self.bind("<Configure>", self._resized, add="+")

    def ready(self, font, optional=()):
        """Call once the columns are set up: their widths are the smallest ones, and 'stretch' ones share the rest.
        optional: columns that only show while an open row has something in them."""
        self.ready_font, self._optional = font, optional
        cols = ("#0",) + tuple(self["columns"]) if "tree" in str(self["show"]) else tuple(self["columns"])
        self._least = {c: self.column(c, "width") for c in cols}
        self._grow = [c for c in cols if self.column(c, "stretch")]
        for c in cols:
            self.column(c, stretch=False)
        self._plan()

    def rescale(self, factor):
        self._least = {c: w * factor for c, w in self._least.items()}
        self._plan()

    def insert(self, parent, index, iid=None, **kw):
        new = super().insert(parent, index, iid, **kw)
        self._longest.pop(new, None)
        texts = [str(kw.get("text", ""))] + [str(v) for v in kw.get("values", ())]
        tops = self._longest.setdefault(parent, [])
        while len(tops) < len(texts):
            tops.append([])
        for top, text in zip(tops, texts):
            if len(top) < 6 or len(text) > len(top[-1]):      # the longest few: letters differ in width
                top.append(text)
                top.sort(key=len, reverse=True)
                del top[6:]
        self._plan()
        return new

    def delete(self, *items):
        if self.opened and len(items) == len(self.get_children()):
            self.opened = any(self.item(i, "open") for i in items if not self.parent(i))
        super().delete(*items)
        for item in items:
            self._longest.pop(item, None)
        if not self.get_children():
            self._longest.clear()
        self._plan()

    def _touched(self, _event):
        self.opened = True
        self._plan()

    def _resized(self, event):
        if event.width != self._wide:
            self._wide = event.width
            self._plan()

    def _plan(self, _event=None):
        if self.ready_font and not self._planned:
            self._planned = self.after_idle(self._fit)

    def _fit(self):
        self._planned = None
        room, unit = self.winfo_width(), self.ready_font.measure("0")
        need = {c: self.ready_font.measure(self.heading(c, "text")) + 3 * unit for c in self._least}
        names = ["#0"] + list(self["columns"])
        todo, used = [("", 0)], set()
        while todo:
            row, depth = todo.pop()
            for col, texts in zip(names, self._longest.get(row, ())):
                if any(texts):
                    used.add(col)
                if col in need and texts:
                    extra = (depth * 3 + 11) * unit if col == "#0" else 3 * unit        # arrow, icon and box; margins
                    need[col] = max(need[col], max(self.ready_font.measure(t) for t in texts) + extra)
            todo += [(r, depth + 1) for r in self.get_children(row) if r in self._longest and self.item(r, "open")]
        for col in self._optional:
            if col not in used:
                del need[col]
        shown, grow = tuple(c for c in self["columns"] if c in need), [c for c in self._grow if c in need]
        if tuple(self["displaycolumns"]) != shown:
            self["displaycolumns"] = shown
        if "#0" in need and len(need) > 1:         # a very long name must not push the sizes out of sight
            need["#0"] = min(need["#0"], max(self._least["#0"], room * 0.5))
        text, need = need, {c: max(w, self._least[c]) for c, w in need.items()}
        spare = room - sum(need.values())
        if spare > 0 and grow:
            whole = sum(self._least[c] for c in grow)
            for c in grow:
                need[c] += spare * self._least[c] / whole
        elif spare < 0:                            # too wide: first take away the empty room
            empty = sum(need[c] - text[c] for c in need)
            part = min(1, -spare / empty) if empty else 0
            need = {c: w - (w - text[c]) * part for c, w in need.items()}
            over = sum(need.values()) - room
            if over > 0 and not self.opened and grow:      # a fresh list always fits the window (the user's wish)
                whole = sum(need[c] for c in grow)
                for c in grow:
                    need[c] -= over * need[c] / whole
        for c, w in need.items():
            if self.column(c, "width") != int(w):
                self.column(c, width=int(w))


class SortableTree(ttk.Frame):
    def __init__(self, parent, columns, show):
        super().__init__(parent, padding=parent.app.sc(6))
        if ttk.Style().layout("Card.TFrame"):
            self.configure(style="Card.TFrame")
        self.tree = WideTree(self, columns=columns, show=show, selectmode="browse")
        ys = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        xs = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=lambda a, b: show_bar(ys, a, b), xscrollcommand=lambda a, b: show_bar(xs, a, b))
        xs.grid(row=1, column=0, sticky="ew")
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)


class Worker:
    """Runs fn(cancel, progress) in a thread and hands the result back to the GUI thread."""

    def __init__(self, app, fn, on_progress, on_done):
        self.app, self.cancel = app, threading.Event()
        last = [0.0]

        def progress(text):
            if time.time() - last[0] > 0.15:
                last[0] = time.time()
                app.q.put(("call", lambda: on_progress(text)))

        def run():
            try:
                result, error = fn(self.cancel, progress), None
            except Exception as exc:
                log.exception("background work crashed")
                result, error = None, exc
            app.q.put(("call", lambda: on_done(result, error)))
        threading.Thread(target=run, daemon=True).start()


class AppsTab(ttk.Frame):
    def __init__(self, parent, app, human, reveal):
        super().__init__(parent, padding=(0, 0, 0, app.gap))
        self.app, self.human, self.reveal = app, human, reveal
        self.apps, self.rows, self.worker = [], {}, None
        self.key, self.reverse = "size", True

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, app.gap))
        self.load_btn = app.action(bar, "List installed apps", self.load, "apps")
        self.load_btn.pack(side="left")
        self.load_btn.mover = app.mover(bar, 22, left=12)
        self.load_btn.mover.pack(side="left")
        ttk.Label(bar, text="Find:").pack(side="left", padx=(app.sc(16), app.sc(8)))
        self.filter = tk.StringVar()
        self.filter.trace_add("write", lambda *_: self.fill())
        ttk.Entry(bar, textvariable=self.filter, width=24).pack(side="left")
        self.info = tk.StringVar(value="Programs and games on all drives. Uninstalling opens the app's own uninstaller.")
        self.un_btn = app.icon(ttk.Button(bar, text="Uninstall...", command=self.uninstall, state="disabled"), "bin")
        self.un_btn.pack(side="right")
        self.show_btn = app.icon(ttk.Button(bar, text="Show in folder", command=self.show, state="disabled"), "browse")
        self.show_btn.pack(side="right", padx=app.sc(8))
        ttk.Label(bar, textvariable=self.info).pack(side="left", padx=app.sc(12))      # last, so it gives way and not the buttons

        box = SortableTree(self, ("name", "size", "source", "date", "folder"), "headings")
        box.pack(fill="both", expand=True)
        self.tree = box.tree
        for col, title, width, anchor in (("name", "Name", 380, "w"), ("size", "Size", 100, "e"),
                                          ("source", "Installed by", 130, "w"),
                                          ("date", "Installed on", 100, "center"),
                                          ("folder", "Folder", 480, "w")):
            self.tree.heading(col, text=title, anchor=anchor, command=lambda c=col: self.sort(c))
            self.tree.column(col, width=app.sc(width), anchor=anchor, stretch=col in ("name", "folder"))
        self.tree.ready(app.bold)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._buttons())
        self.tree.bind("<Double-1>", lambda e: self.show() if self.tree.identify_row(e.y) else None)

    def load(self):
        if self.worker:
            self.worker.cancel.set()
            return
        self.load_btn.configure(text="Stop")
        log.info("listing installed apps")
        t = time.time()

        def done(apps, error):
            self.worker = None
            self.load_btn.configure(text="Refresh")
            if error or apps is None:
                self.info.set(f"Could not list the apps: {error}" if error else "Stopped.")
                return
            self.apps = apps
            log.info("%d apps, %s, in %.1fs", len(apps), self.human(sum(a.size for a in apps)), time.time() - t)
            self.fill()
        self.worker = Worker(self.app, list_apps, self.info.set, done)

    def sort(self, key):
        self.reverse = not self.reverse if key == self.key else key in ("size", "date")
        self.key = key
        self.fill()

    def fill(self):
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        word = self.filter.get().strip().lower()
        shown = [a for a in self.apps if word in a.name.lower()]
        keys = {"name": lambda a: a.name.lower(), "size": lambda a: a.size, "source": lambda a: a.source,
                "date": lambda a: a.date, "folder": lambda a: a.location.lower()}
        for a in sorted(shown, key=keys[self.key], reverse=self.reverse):
            size = (a.size_kind if a.size_kind in ("unknown", "shared") else
                    ("~ " if a.size_kind == "estimate" else "") + self.human(a.size))
            iid = self.tree.insert("", "end", values=(a.name, size, a.source, a.date, a.location))
            self.rows[iid] = a
        if self.apps:
            self.info.set(f"{len(shown)} apps, {self.human(sum(a.size for a in shown))}   (~ = Windows' estimate, shared = counted in another row)")
        self._buttons()

    def selected(self):
        sel = self.tree.selection()
        return self.rows.get(sel[0]) if sel else None

    def _buttons(self):
        a = self.selected()
        self.un_btn.configure(state="normal" if a else "disabled")
        self.show_btn.configure(state="normal" if a and os.path.isdir(a.location) else "disabled")

    def show(self):
        a = self.selected()
        if a and os.path.isdir(a.location):
            self.reveal(a.location)

    def uninstall(self):
        a = self.selected()
        if not a:
            return
        how = {"Steam": "Steam will open and ask you to confirm.",
               "Epic Games": "The Epic launcher will open. Find the game in your Library and choose Uninstall there.",
               "Microsoft Store": "Windows Settings will open. Find the app in the list and choose Uninstall there.",
               }.get(a.source, "Its own uninstaller will open. Some uninstallers start straight away without "
                               "asking again. Windows may ask for permission.")
        size = "" if a.size_kind in ("unknown", "shared") else f" ({self.human(a.size)})"
        if a.inside:
            more = f" and {len(a.inside) - 5} more" if len(a.inside) > 5 else ""
            how = (f"CAREFUL: these are installed inside its folder and may be removed with it: "
                   f"{', '.join(a.inside[:5])}{more}.\n\n{how}")
        if not messagebox.askyesno("Uninstall", f"Uninstall {a.name}{size}?\n\n{how}\n\nUninstalled apps do not go to "
                                   "the Recycle Bin. For games, make sure your saves are backed up or in the cloud.",
                                   icon="warning", default="no"):
            return
        log.info("starting uninstaller for %s [%s]: %s", a.name, a.source, a.command)
        try:
            start_uninstaller(a)
            self.info.set(f"Uninstaller opened for {a.name}. Press Refresh when it has finished.")
        except OSError as exc:
            log.warning("uninstaller failed for %s: %s", a.name, exc)
            if messagebox.askyesno("Uninstall", f"The uninstaller for {a.name} could not be started.\n\n"
                                   "Open Windows' own list of installed apps instead?"):
                os.startfile(SETTINGS_APPS)


# --------------------------------------------------------------------------
# All space used
# --------------------------------------------------------------------------
NOTES = {   # lower-case path below the drive -> explanation
    "hiberfil.sys": "Used by hibernation and Fast Startup. Do not delete by hand.",
    "pagefile.sys": "Extra memory for Windows. Leave it alone.",
    "swapfile.sys": "Extra memory for Store apps. Leave it alone.",
    "windows": "Windows itself. Leave it alone.",
    "windows\\winsxs": "Windows components that nothing else uses right now. Clean only with Windows' Disk Cleanup.",
    "windows\\installer": "Needed to repair or uninstall programs. Leave it alone.",
    "windows\\serviceprofiles": "Data of Windows services, such as updates being downloaded.",
    "windows\\memory.dmp": "Windows crash dump. Listed under Crash dumps in Clean Up Files.",
    "windows\\panther": "Windows setup logs. Listed in Clean Up Files.",
    "windows\\system32": "Windows itself. Leave it alone.",
    "windows.old": "Your previous Windows. Remove it with Windows' Disk Cleanup.",
    "system volume information": "Restore points. Manage them in System Protection.",
    "$recycle.bin": "The Recycle Bin. Use the Empty button at the top.",
    "program files": "Installed programs. Use List Apps & Games.",
    "program files (x86)": "Installed programs. Use List Apps & Games.",
    "program files\\windowsapps": "Microsoft Store apps. Use List Apps & Games.",
    "xboxgames": "Xbox games. Use List Apps & Games.",
    "programdata\\package cache": "Needed to repair or uninstall programs. Leave it alone.",
}


class Node:
    __slots__ = ("path", "parent", "size", "files", "folders", "big", "denied")

    def __init__(self, path, parent=None):
        self.path, self.parent = path, parent
        self.size = self.files = 0
        self.folders, self.big, self.denied = [], [], False


def disk_size(path, st):
    """Bytes a file really takes: less than its size if it is compressed or only partly filled (downloads)."""
    if not getattr(st, "st_file_attributes", 0) & SPARSE_OR_COMPRESSED:
        return st.st_size
    high = ctypes.c_uint32(0)
    get = ctypes.windll.kernel32.GetCompressedFileSizeW
    get.restype = ctypes.c_uint32
    low = get(ctypes.c_wchar_p("\\\\?\\" + os.path.abspath(path)), ctypes.byref(high))
    if low == 0xFFFFFFFF and ctypes.windll.kernel32.GetLastError():
        return st.st_size
    return (high.value << 32) + low


def store_folders(parent):
    """Folders of Store apps inside 'parent' (WindowsApps). Normal users may open each one, but not list them."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-AppxPackage | %{ $_.InstallLocation }"],
                           capture_output=True, timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("cannot list Store app folders: %s", exc)
        return []
    found = {os.path.realpath(p.strip()) for p in r.stdout.decode("utf-8-sig", "replace").splitlines() if p.strip()}
    want = os.path.normcase(parent)
    return sorted(p for p in found if os.path.normcase(os.path.dirname(p)) == want and os.path.isdir(p))


LINKED = re.compile(r"^[a-z]:\\(windows|program files|program files \(x86\)|programdata\\microsoft)(\\|$)", re.I)


def _read_folder(path):
    """(folders, files) in a folder: [path], [(path, size on disk, file number if it has several names else 0)]"""
    check_links = os.name == "nt" and LINKED.match(path)
    folders, files = [], []
    for e in speed.list_folder(path):
        try:
            st = e.stat(follow_symlinks=False)
            if e.is_dir(follow_symlinks=False):
                if not is_link(st) or is_cloud_folder(st):      # only measured here, never deleted
                    folders.append(e.path)
            elif not is_cloud(st):
                number = 0
                if check_links and st.st_size > 4096:
                    try:
                        full = os.stat(e.path, follow_symlinks=False)
                        number = full.st_ino if full.st_nlink > 1 else 0
                    except OSError:
                        pass
                files.append((e.path, disk_size(e.path, st), number))
        except OSError:
            continue
    return folders, files


def measure(root, cancel, progress):
    """Tree of folder sizes below root. Reads names and sizes only.

    A file with several names (hard links, mostly in Windows and Program Files) is counted once. WinSxS
    is read last, so such files count for the place that uses them.
    """
    top = Node(root)
    order, count, seen = [], 0, set()
    with speed.Pool(_read_folder, min(speed.threads_for(root), speed.READERS)) as reader:      # reads folders ahead
        stack = [(top, reader.add(root))]
        while stack:
            if cancel.is_set():
                return None
            n, job = stack.pop()
            order.append(n)
            try:
                folders, files = reader.get(job)
            except OSError:
                n.denied, files = True, []
                folders = store_folders(n.path) if os.name == "nt" and \
                    os.path.basename(n.path).lower() == "windowsapps" else []
            for path in folders:
                child = Node(path, n)
                n.folders.append(child)
                item = (child, reader.add(path))
                if os.path.basename(path).lower() == "winsxs":
                    stack.insert(0, item)
                else:
                    stack.append(item)
            for path, size, number in files:
                n.files += 1
                count += 1
                if number:
                    if number in seen:
                        continue
                    seen.add(number)
                n.size += size
                if size >= BIG_FILE:
                    n.big.append((path, size))
            progress(f"Measuring... {count:,} files   {n.path}")
    for n in reversed(order):          # children come after their parent in 'order'
        if n.parent:
            n.parent.size += n.size
            n.parent.files += n.files
    return top


class SpaceTab(ttk.Frame):
    def __init__(self, parent, app, human, reveal):
        super().__init__(parent, padding=(0, 0, 0, app.gap))
        self.app, self.human, self.reveal = app, human, reveal
        self.top, self.nodes, self.paths, self.worker = None, {}, {}, None

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, app.gap))
        self.load_btn = app.action(bar, "Measure this drive or folder", self.load, "folders")
        self.load_btn.pack(side="left")
        self.load_btn.mover = app.mover(bar, 22, left=12)
        self.load_btn.mover.pack(side="left")
        self.info = tk.StringVar(value="Shows what uses the space in the drive or folder chosen above. "
                                       "For looking only: nothing can be deleted here.")
        ttk.Label(bar, textvariable=self.info).pack(side="left", padx=app.sc(12))

        box = SortableTree(self, ("size", "share", "files", "note"), "tree headings")
        box.pack(fill="both", expand=True)
        self.tree = box.tree
        self.tree.heading("#0", text="Folder or big file", anchor="w")
        self.tree.column("#0", width=app.sc(480))
        for col, title, width, anchor in (("size", "Size", 100, "e"), ("share", "Share", 70, "e"),
                                          ("files", "Files", 90, "e"), ("note", "What it is", 450, "w")):
            self.tree.heading(col, text=title, anchor=anchor)
            self.tree.column(col, width=app.sc(width), anchor=anchor, stretch=col == "note")
        self.tree.bind("<<TreeviewOpen>>", self._open, add="+")
        self.tree.ready(app.bold)
        self.tree.bind("<Button-3>", self._menu)
        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="Show in folder", command=self._show)

    def load(self):
        if self.worker:
            self.worker.cancel.set()
            return
        root = self.app.path_var.get().strip()
        if not os.path.isdir(root):
            messagebox.showerror("Space", f"'{root}' is not a folder or drive.")
            return
        root = os.path.abspath(root)
        self.load_btn.configure(text="Stop")
        log.info("measuring %s", root)
        t = time.time()

        def done(top, error):
            self.worker = None
            self.load_btn.configure(text="Measure this drive or folder")
            if error or top is None:
                self.info.set(f"Could not measure it: {error}" if error else "Stopped.")
                return
            self.top = top
            log.info("measured %s: %s, %d files, in %.1fs", root, self.human(top.size), top.files, time.time() - t)
            self._fill()
        self.worker = Worker(self.app, lambda c, p: measure(root, c, p), self.info.set, done)

    def _fill(self):
        self.tree.delete(*self.tree.get_children())
        self.tree.opened = False
        self.nodes.clear()
        self.paths.clear()
        iid = self._add("", self.top)
        self.tree.item(iid, open=True)
        self._expand(iid)
        text = f"{self.human(self.top.size)} in {self.top.files:,} files."
        if os.path.dirname(self.top.path) == self.top.path:
            hidden = shutil.disk_usage(self.top.path).used - self.top.size
            if hidden > 1 << 30:
                text += f"  Another {self.human(hidden)} is in places this program cannot read."
        self.info.set(text + "  Right-click to open a folder.")

    def _note(self, path, denied=False):
        note = NOTES.get(os.path.splitdrive(path)[1].strip("\\").lower(), "")
        return (note + " (cannot be read)").strip() if denied else note

    def _row(self, parent, text, size, files, path, denied=False):
        share = f"{100 * size / self.top.size:.1f}%" if self.top.size else ""
        iid = self.tree.insert(parent, "end", text=text,
                               values=("?" if denied else self.human(size), share, files, self._note(path, denied)))
        self.paths[iid] = path
        return iid

    def _add(self, parent, node):
        name = os.path.basename(node.path) or node.path
        iid = self._row(parent, name, node.size, f"{node.files:,}", node.path, node.denied)
        self.nodes[iid] = node
        if node.folders or node.big:
            self.tree.insert(iid, "end", text="...")        # replaced when the row is opened
        return iid

    def _open(self, _event):
        self._expand(self.tree.focus())

    def _expand(self, iid):
        node = self.nodes.pop(iid, None)
        if node is None:
            return                                           # a file, or already filled in
        self.tree.delete(*self.tree.get_children(iid))
        items = [(n.size, n) for n in node.folders] + [(s, p) for p, s in node.big]
        items.sort(key=lambda x: x[0], reverse=True)
        for size, x in items[:MAX_CHILDREN]:
            if isinstance(x, Node):
                self._add(iid, x)
            else:
                self._row(iid, os.path.basename(x), size, "", x)
        rest = node.size - sum(s for s, _ in items[:MAX_CHILDREN])
        if rest > 0:
            self.tree.insert(iid, "end", text="(smaller files and folders)",
                             values=(self.human(rest), f"{100 * rest / self.top.size:.1f}%", "", ""))

    def _menu(self, event):
        iid = self.tree.identify_row(event.y)
        if iid in self.paths:
            self.tree.selection_set(iid)
            self.menu.tk_popup(event.x_root, event.y_root)

    def _show(self):
        sel = self.tree.selection()
        if sel and sel[0] in self.paths:
            self.reveal(self.paths[sel[0]])
