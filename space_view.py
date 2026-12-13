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

import speed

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


class SortableTree(ttk.Frame):
    def __init__(self, parent, columns, show):
        super().__init__(parent)
        self.tree = ttk.Treeview(self, columns=columns, show=show, selectmode="browse")
        ys = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ys.set)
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
        super().__init__(parent, padding=app.sc(4))
        self.app, self.human, self.reveal = app, human, reveal
        self.apps, self.rows, self.worker = [], {}, None
        self.key, self.reverse = "size", True

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, app.sc(4)))
        self.load_btn = app.action(bar, "List installed apps", self.load, "apps")
        self.load_btn.pack(side="left")
        ttk.Label(bar, text="Find:").pack(side="left", padx=(app.sc(12), 4))
        self.filter = tk.StringVar()
        self.filter.trace_add("write", lambda *_: self.fill())
        ttk.Entry(bar, textvariable=self.filter, width=24).pack(side="left")
        self.info = tk.StringVar(value="Programs and games on all drives. Uninstalling opens the app's own uninstaller.")
        ttk.Label(bar, textvariable=self.info).pack(side="left", padx=app.sc(12))
        self.un_btn = app.icon(ttk.Button(bar, text="Uninstall...", command=self.uninstall, state="disabled"), "bin")
        self.un_btn.pack(side="right")
        self.show_btn = app.icon(ttk.Button(bar, text="Show in folder", command=self.show, state="disabled"), "browse")
        self.show_btn.pack(side="right", padx=4)

        box = SortableTree(self, ("name", "size", "source", "date", "folder"), "headings")
        box.pack(fill="both", expand=True)
        self.tree = box.tree
        for col, title, width, anchor in (("name", "Name", 380, "w"), ("size", "Size", 100, "e"),
                                          ("source", "Installed by", 130, "w"),
                                          ("date", "Installed on", 100, "center"),
                                          ("folder", "Folder", 480, "w")):
            self.tree.heading(col, text=title, command=lambda c=col: self.sort(c))
            self.tree.column(col, width=app.sc(width), anchor=anchor, stretch=col in ("name", "folder"))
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
        super().__init__(parent, padding=app.sc(4))
        self.app, self.human, self.reveal = app, human, reveal
        self.top, self.nodes, self.paths, self.worker = None, {}, {}, None

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, app.sc(4)))
        self.load_btn = app.action(bar, "Measure this drive or folder", self.load, "folders")
        self.load_btn.pack(side="left")
        self.info = tk.StringVar(value="Shows what uses the space in the drive or folder chosen above. "
                                       "For looking only: nothing can be deleted here.")
        ttk.Label(bar, textvariable=self.info).pack(side="left", padx=app.sc(12))

        box = SortableTree(self, ("size", "share", "files", "note"), "tree headings")
        box.pack(fill="both", expand=True)
        self.tree = box.tree
        self.tree.heading("#0", text="Folder or big file")
        self.tree.column("#0", width=app.sc(480))
        for col, title, width, anchor in (("size", "Size", 100, "e"), ("share", "Share", 70, "e"),
                                          ("files", "Files", 90, "e"), ("note", "What it is", 450, "w")):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=app.sc(width), anchor=anchor, stretch=col == "note")
        self.tree.bind("<<TreeviewOpen>>", self._open)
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
