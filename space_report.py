"""
Chosti Disk Cleanup - the "Where Is My Space?" tab.

Accounts for every byte used on a drive: measures all folders, matches each one to an
installed app, Windows or the user's own files, and lists what is left with a reason.
Only Steam leftovers can be removed here (see removable_files); all the rest is for looking only.
Used by disk_cleanup.py.
"""

import logging
import os
import re
import shutil
import stat
import subprocess
import time
import tkinter as tk
from collections import defaultdict
from tkinter import messagebox, ttk

import space_view as sv

log = logging.getLogger("chosti")

# (key, title, tag) in display order
GROUPS = [
    ("left", "Leftovers and forgotten downloads", "alert"),
    ("unknown", "Not linked to any installed app", "alert"),
    ("apps", "Installed apps and games", "cat"),
    ("data", "Data kept by apps", "cat"),
    ("user", "Your files and other folders", "cat"),
    ("windows", "Windows", "cat"),
    ("reserved", "Reserved by Windows (memory and hibernation)", "cat"),
    ("hidden", "Hidden space", "cat"),
    ("onedrive", "OneDrive files on this PC (for information)", "info"),
    ("outside", "Same disk, outside this drive (for information)", "info"),
]
ABOUT = {
    "left": "Space nothing is using any more, or that its launcher does not show you. Check before removing.",
    "unknown": "Program folders that match no installed app. Often left behind by removed programs, but "
               "portable programs look the same.",
    "apps": "Remove these with List Apps & Games, never by deleting folders.",
    "data": "Settings, saves, caches and downloads. A very big one is worth a look inside.",
    "user": "Documents, downloads, projects and folders you or a program made on the drive.",
    "windows": "Leave it alone. Use 'Clean Up Files' for the parts that can go.",
    "reserved": "Managed by Windows. Do not delete by hand.",
    "onedrive": "Deleting these also deletes them from the cloud. To free the space, use 'Free up space' in Explorer.",
    "outside": "Not counted above: this drive letter does not include it.",
    "hidden": "Space Windows reports as used, but which is not in any file this program can read.",
}
SMALL = 20 * 1024 * 1024          # rows below this are added together

OLD_WINDOWS = {"windows.old", "$windows.~bt", "$windows.~ws", "$winreagent", "$getcurrent", "$sysreset"}
WINDOWS_ROOT = {"windows", "recovery", "boot", "perflogs", "config.msi", "system volume information",
                "documents and settings", "efi"}
PROFILE_FILES = {"desktop", "documents", "downloads", "pictures", "videos", "music", "saved games",
                 "3d objects", "favorites", "contacts", "links", "searches"}


# Folders whose name says nothing about the app they belong to.
KNOWN = {
    "dotnet": "Microsoft .NET, needed by many programs.", "wsl": "Windows Subsystem for Linux.",
    "pip": "Python package downloads. Listed in Clean Up Files.",
    "nuget": "Developer package downloads. Listed in Clean Up Files.",
    "npm-cache": "Developer package downloads. Listed in Clean Up Files.",
    "crashdumps": "Crash dumps. Listed in Clean Up Files.",
    "d3dscache": "Graphics shader cache. Listed in Clean Up Files.",
    "amd": "AMD drivers and tools.", "intel": "Intel drivers and tools.",
}


def norm(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


class Matcher:
    """Guesses which installed app a folder name belongs to."""

    GENERIC = {"app", "apps", "data", "game", "games", "common", "local", "program", "programs", "software",
               "temp", "cache", "update", "updater", "setup", "tools", "launcher", "windows", "client"}

    def __init__(self, apps):
        self.names = [(norm(a.name), a.name) for a in apps if len(norm(a.name)) >= 3]
        self.exact = {n: name for n, name in self.names}
        self.makers = sorted({(norm(a.publisher), a.publisher) for a in apps if len(norm(a.publisher)) >= 3})

    def find(self, folder):
        f = norm(folder)
        if len(f) < 3 or f in self.GENERIC:
            return ""
        for n, name in self.names:
            if f == n:
                return name
        for n, name in self.names:
            if len(f) >= 4 and n.endswith(f):                  # "Edge" -> Microsoft Edge
                return name
        for n, name in self.names:
            if (len(f) >= 4 and n.startswith(f)) or (len(n) >= 5 and f.startswith(n)):
                return name
        if self.maker(folder):
            return self.maker(folder)
        for n, name in self.names:
            if len(f) >= 6 and f in n:
                return name
        return ""


    def maker(self, folder):
        f = norm(folder)
        for n, maker in self.makers:
            if len(f) >= 3 and (n.startswith(f) or (len(n) >= 5 and f.startswith(n))):
                return f"programs by {maker.rstrip('.')}"
        return ""


class Row:
    __slots__ = ("group", "path", "name", "why", "size", "extra", "remove", "files", "unused")

    def __init__(self, group, path, name, why):
        self.group, self.path, self.name, self.why, self.size = group, path, name, why, 0
        self.extra = 0          # bytes the launcher does not know about
        self.unused = False     # space on the disk that belongs to no partition
        self.remove = ""        # "" = look only, "depot" / "uninstalled" = whole folder, "loose" = self.files
        self.files = []         # [(path, size)] for "loose"


def container(tail):
    """What kind of 'folder full of other things' this is ('' = an ordinary folder)."""
    if not tail:
        return "root"
    if tail in ("program files", "program files (x86)") or re.fullmatch(
            r"program files( \(x86\))?\\common files|users\\[^\\]+\\appdata\\local\\programs", tail):
        return "programs"
    if tail == "programdata" or re.fullmatch(r"users\\[^\\]+\\appdata\\(local|locallow|roaming)", tail):
        return "data"
    if re.fullmatch(r"users\\[^\\]+\\appdata\\local\\packages", tail):
        return "packages"
    if re.fullmatch(r"users\\[^\\]+", tail):
        return "profile"
    return {"users": "users", "windows": "windows"}.get(tail, "")


def explain(top, apps):
    """[Row] for every byte below top. The sizes add up to top.size exactly."""
    rows = {}

    def row(group, path, name, why=""):
        key = (group, os.path.normcase(path))
        if key not in rows:
            rows[key] = Row(group, path, name, why)
        return rows[key]

    owned, above = {}, set()               # app folders, and every folder above one
    for a in apps:
        if a.location and sv.measurable(a.location):
            key = os.path.normcase(a.location)
            if key not in owned or a.size > owned[key].size:     # a game and its editor can share one
                owned[key] = a
            up = os.path.dirname(key)
            while up not in above:
                above.add(up)
                if os.path.dirname(up) == up:
                    break
                up = os.path.dirname(up)
    steam_names = {a.command.rsplit("/", 1)[1]: a.name for a in apps if a.source == "Steam"}
    families = {norm(a.family): a.name for a in apps if a.family}
    match = Matcher(apps)

    def steam_rule(parent, c, name):
        """Folders inside a Steam library that the Steam library page does not show."""
        depot = re.search(r"\\steamapps\\content\\app_(\d+)$", parent)
        if depot and re.fullmatch(r"depot_\d+", name):
            game = steam_names.get(depot[1], f"a game that is not installed ({depot[1]})")
            r = row("left", c.path, f"Steam: separate copy of {game} ({name})",
                    "Downloaded by hand with Steam's console (for example an old version for mods). "
                    "Steam never shows or cleans it. Not part of the installed game.")
            r.remove = "depot"
            return r
        if parent.endswith("\\steamapps\\common"):
            if name in STEAM_OWN:
                return row("apps", c.path, f"Steam: {os.path.basename(c.path)}", "Used by Steam itself.")
            r = row("left", c.path, f"Steam: {os.path.basename(c.path)}",
                       "Steam does not list this game as installed. Can be what remains after "
                       "uninstalling, such as mods or settings.")
            r.remove = "uninstalled"
            return r
        if parent.endswith(("\\steamapps\\workshop\\content", "\\steamapps\\shadercache")) and name.isdigit():
            what = "Workshop mods" if "workshop" in parent else "shader cache"
            if name in steam_names:
                return row("apps", c.path, f"{steam_names[name]} ({what})", "Belongs to the installed Steam game.")
            return row("left", c.path, f"Steam: {what} for game {name}", "That game is not installed.")
        if parent.endswith("\\steamapps") and name in ("downloading", "temp"):
            return row("left", c.path, f"Steam: unfinished downloads ({name})",
                       "Normal while Steam is downloading. Otherwise finish or cancel it in Steam > Downloads.")
        return None

    def decide(parent, kind, c, current):
        """(row, kind) for folder c, found inside 'parent' which is a 'kind' container."""
        name = os.path.basename(c.path)
        low, key = name.lower(), os.path.normcase(c.path)
        tail = os.path.splitdrive(key)[1].strip("\\")
        if key in owned:
            a = owned[key]
            return row("apps", c.path, a.name, f"Installed by {a.source}."), ""
        if "\\steamapps" in parent:
            r = steam_rule(parent, c, low)
            if r:
                return r, ""
        if not kind:
            return current, ""
        inner = container(tail)
        holds_apps = key in above

        if kind == "root":
            if low == "$recycle.bin":
                return row("left", c.path, "Recycle Bin", "Empty it with the button at the top."), ""
            if low in OLD_WINDOWS:
                return row("left", c.path, name, "Left by a Windows update. Remove it with Windows' Disk Cleanup."), ""
            if low in ("nvidia", "amd", "intel"):
                return row("left", c.path, name, "Unpacked driver installers. Listed in Clean Up Files."), ""
            if low in WINDOWS_ROOT:
                return row("windows", c.path, name, ""), inner
            if inner == "programs":
                return row("apps", c.path, f"{name} (loose files)", ""), inner
            if inner == "data":
                return row("data", c.path, f"{name} (loose files)", ""), inner
            if inner == "users":
                return row("user", c.path, "Users (loose files)", ""), inner
            if holds_apps:
                return row("user", c.path, name, "Also contains installed apps, which are counted separately."), "own"
            who = match.find(name)
            return row("user", c.path, name, f"Probably belongs to {who}." if who else ""), ""
        if kind == "windows":
            return row("windows", c.path, f"Windows\\{name}", sv.NOTES.get(tail, "")), ""
        if kind == "users":
            return row("user", c.path, f"{name} (loose files)", "User account."), inner
        if kind == "profile":
            if low == "appdata":
                return row("data", c.path, "AppData (loose files)", ""), "profile-appdata"
            if low == "onedrive" or low.startswith("onedrive - "):
                return row("onedrive", c.path, name, "Files stored here. Files that are only in the cloud use no space."), ""
            if low in PROFILE_FILES or low.startswith("onedrive"):
                return row("user", c.path, name, "Your files."), ""
            if low.startswith("."):
                return row("data", c.path, name, "Settings and downloads of a command-line or developer tool."), ""
            who = match.find(name)
            return row("user", c.path, name, f"Probably belongs to {who}." if who else ""), ""
        if kind == "profile-appdata":
            return current, inner
        if kind == "packages":
            who = families.get(norm(name), "")
            if who:
                return row("data", c.path, who, "Data of this Microsoft Store app."), ""
            if low.startswith(("microsoft", "windows", "ncsiuwpapp", "c5e2524a", "e2a4f912", "f46d4000", "1527c705")):
                return row("data", c.path, name, "Data of a Windows component."), ""
            return row("unknown", c.path, name, "Data of a Store app that is not installed for you."), ""

        # programs / data / vendor: each child is one program or one company
        if inner:
            return current, inner
        if holds_apps:
            return row("data" if kind == "data" else "apps", c.path, f"{name} (other files)",
                       "Shared by installed apps."), "own" if kind == "own" else "vendor"
        if low == "temp" and kind == "data":
            return row("data", c.path, "Temp", "Temporary files. Listed in Clean Up Files."), ""
        if low in ("microsoft", "windowsapps", "package cache", "windows nt", "windows defender", "windows kits",
                   "microsoft.net", "modifiablewindowsapps", "packages", "regid.1991-06.com.microsoft"):
            return row("apps" if kind == "programs" else "data", c.path, name,
                       sv.NOTES.get(tail, "Part of Windows or Microsoft programs.")), ""
        if parent.endswith("\\windowsapps"):         # only Windows itself puts folders there
            return row("apps", c.path, name.split("_")[0], "Microsoft Store app, or a part that Store apps need."), ""
        if low in KNOWN:
            return row("apps" if kind == "programs" else "data", c.path, name, KNOWN[low]), ""
        who = match.find(name) or (match.maker(os.path.basename(parent)) if kind == "vendor" else "")
        if not who and norm(os.path.basename(parent)) in match.exact:
            who = match.exact[norm(os.path.basename(parent))]      # XboxGames\\<game>\\Shaders
        if kind == "own":                   # a folder the user made that happens to hold apps
            return row("user", c.path, name, f"Probably belongs to {who}." if who else ""), ""
        if who:
            return row("apps" if kind in ("programs", "vendor") else "data", c.path, name,
                       f"Probably belongs to {who}."), ""
        return row("unknown", c.path, name, "No installed app matches this folder."), ""

    key = os.path.normcase(top.path)
    tail = os.path.splitdrive(key)[1].strip("\\")
    start = row("user", top.path, "Files at the top of the drive" if not tail else "Loose files")
    stack = [(top, start, container(tail))]
    while stack:
        n, r, kind = stack.pop()
        r.size += n.size - sum(c.size for c in n.folders)        # files directly in this folder
        if kind in ("root", "windows", "profile"):               # big single files get their own row
            for path, size in n.big:
                name = os.path.basename(path)
                note = sv.NOTES.get(os.path.splitdrive(path)[1].strip("\\").lower(), "")
                memory = name.lower() in ("pagefile.sys", "hiberfil.sys", "swapfile.sys")
                if not note and name.lower().endswith((".tmp", ".dmp")):
                    note = "Temporary or crash file. Listed in Clean Up Files."
                row("reserved" if memory else r.group, path, name, note).size += size
                r.size -= size
        parent = os.path.normcase(n.path)
        special = kind or "\\steamapps" in parent
        for c in n.folders:
            if special or os.path.normcase(c.path) in owned:
                cr, ck = decide(parent, kind, c, r)
            else:
                cr, ck = r, ""
            stack.append((c, cr, ck))
    for k, a in owned.items():
        game = rows.get(("apps", k))
        loose = loose_archives(a.location) if game and a.source == "Steam" else []
        if loose:
            r = row("left", os.path.join(a.location, "*"), f"{a.name}: {len(loose)} game files in the wrong folder",
                    "Second copies of files the game keeps in its Data folder, lying loose next to the program. "
                    "The game reads the ones in Data. Often an old version copied one folder too high.")
            r.size, r.files, r.remove = sum(s for _, s in loose), loose, "loose"
            game.size -= r.size
    for k, a in owned.items():             # the launcher only knows the files it installed itself
        r = rows.get(("apps", k))
        if r and a.size_kind == "exact" and a.size and r.size - a.size > max(5 << 30, a.size // 10):
            r.why += (f" {a.source} counts only {a.size / (1 << 30):.1f} GB: the other "
                      f"{(r.size - a.size) / (1 << 30):.1f} GB was added later (mods, extra files, backups).")
            r.extra = r.size - a.size
    return [r for r in rows.values() if r.size]


def loose_archives(game):
    """[(path, size)] Bethesda archives lying next to the program that also exist in its Data folder."""
    try:
        with os.scandir(os.path.join(game, "Data")) as it:
            real = {e.name.lower() for e in it if e.is_file(follow_symlinks=False)}
        with os.scandir(game) as it:
            return [(e.path, e.stat().st_size) for e in it
                    if e.name.lower().endswith((".ba2", ".bsa", ".esm")) and e.name.lower() in real
                    and e.is_file(follow_symlinks=False)]
    except OSError:
        return []


STEAM_OWN = {"steam controller configs", "steamworks shared"}      # in 'common', but not games


def steam_leftovers():
    """([(folder, title)], [(title, [(path, size)])]): leftover folders, and loose game archives."""
    _, libs = sv.steam_libraries()
    games = sv.steam_games()[1]
    names = {g.command.rsplit("/", 1)[1]: g.name for g in games}
    installed = {os.path.normcase(g.location) for g in games}

    def folders(path):
        try:
            with os.scandir(path) as it:
                return [e for e in it if e.is_dir(follow_symlinks=False)
                        and not sv.is_link(e.stat(follow_symlinks=False))]
        except OSError:
            return []
    dirs = []
    for lib in libs:
        base = os.path.join(os.path.normpath(lib), "steamapps")
        for app in folders(os.path.join(base, "content")):
            m = re.fullmatch(r"app_(\d+)", app.name.lower())
            for depot in folders(app.path) if m else ():
                if re.fullmatch(r"depot_\d+", depot.name.lower()):
                    game = names.get(m[1], f"a game that is not installed ({m[1]})")
                    dirs.append((depot.path, f"Separate copy of {game} ({depot.name})"))
        for g in folders(os.path.join(base, "common")):
            if os.path.normcase(g.path) not in installed and g.name.lower() not in STEAM_OWN:
                dirs.append((g.path, f"{g.name} (not installed any more)"))
    loose = []
    main = {}                        # a game and its editor can share a folder: name the bigger one
    for g in sorted(games, key=lambda g: g.size):
        main[os.path.normcase(g.location)] = g
    for g in main.values():
        files = loose_archives(g.location)
        if files:
            loose.append((f"{g.name}: {len(files)} game files in the wrong folder", files))
    return dirs, loose


def removable_files(r):
    """(files, folders) to delete for a row, checked again right now. Raises OSError if it is not safe."""
    path = os.path.normcase(os.path.abspath(r.path))
    if r.remove == "loose":
        game = os.path.dirname(r.path)
        now = {p: s for p, s in loose_archives(game)}
        if not r.files or any(now.get(p) != s for p, s in r.files):
            raise OSError("The files have changed since the report was made. Press 'Analyze this Drive' again.")
        return list(r.files), []
    if r.remove == "depot":
        if not re.search(r"\\steamapps\\content\\app_\d+\\depot_\d+$", path):
            raise OSError("This is not a Steam console download.")
    elif r.remove == "uninstalled":
        if os.path.basename(os.path.dirname(path)) != "common" or "\\steamapps\\common\\" not in path:
            raise OSError("This is not a Steam game folder.")
        if path in {os.path.normcase(a.location) for a in sv.steam_games()[1]}:
            raise OSError("Steam lists this game as installed now.")
    else:
        raise OSError("This row is for looking only.")
    files, folders, stack = [], [], [r.path]
    if sv.is_link(os.lstat(r.path)):
        raise OSError("This folder is a link to another place.")
    while stack:
        d = stack.pop()
        folders.append(d)
        with os.scandir(d) as it:                 # an unreadable folder stops everything
            for e in it:
                st = e.stat(follow_symlinks=False)
                if sv.is_link(st) or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                    raise OSError(f"It contains a link to another place: {e.path}")
                if stat.S_ISDIR(st.st_mode):
                    stack.append(e.path)
                else:
                    files.append((e.path, st.st_size))
    return files, folders


def restore_points(drive):
    """Bytes used by restore points on 'C:', or None. Windows only tells administrators."""
    script = (f"$v=(Get-CimInstance Win32_Volume -Filter \"DriveLetter='{drive}'\").DeviceID;"
              "(Get-CimInstance Win32_ShadowStorage | ?{ $_.DiffVolume.DeviceID -eq $v } | "
              "Measure-Object UsedSpace -Sum).Sum")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=40,
                           capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return int(r.stdout.strip() or 0) if r.returncode == 0 and not r.stderr.strip() else None
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log.debug("cannot read restore point size: %s", exc)
        return None


def outside_drive(drive):
    """Rows for other partitions and unused space on the disk that holds 'C:'."""
    script = (f"$p=Get-Partition -DriveLetter {drive[0]} -ErrorAction Stop; $d=Get-Disk -Number $p.DiskNumber;"
              "Get-Partition -DiskNumber $p.DiskNumber | ?{ $_.PartitionNumber -ne $p.PartitionNumber } |"
              " %{ \"P|$($_.Size)|$($_.Type)|$(if([int]$_.DriveLetter){$_.DriveLetter})\" };"
              "\"D|$($d.Size)|$($d.AllocatedSize)|$($d.FriendlyName)\"")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=40,
                             capture_output=True, text=True, errors="replace",
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("cannot read the disk layout: %s", exc)
        return []
    rows = []
    for line in out.splitlines():
        f = line.strip().split("|")
        if len(f) != 4 or not f[1].isdigit():
            continue
        if f[0] == "P":
            r = Row("outside", "", f"Drive {f[3]}:" if f[3] else f"Hidden partition ({f[2]})",
                    "Another drive on the same disk." if f[3] else "Made by Windows to start or repair itself. Leave it alone.")
            r.size = int(f[1])
        elif f[0] == "D" and f[2].isdigit():
            r = Row("outside", "", f"Space with no partition ({f[3]})",
                    "Often set aside on purpose on an SSD (\"over-provisioning\", for example by Samsung Magician) to keep it "
                    "fast and make it last. Change it there or in Windows' Disk Management.")
            r.size = int(f[1]) - int(f[2])
            r.unused = True
        else:
            continue
        if r.size >= 1 << 20:
            rows.append(r)
    return rows


def denied_folders(top):
    out, stack = [], [top]
    while stack:
        n = stack.pop()
        if n.denied:
            out.append(n.path)
        stack.extend(n.folders)
    return out


def build_report(root, admin, cancel, progress):
    """(rows, bytes used on the drive or in the folder, number of unreadable folders)"""
    apps = sv.list_apps(cancel, progress, sizes=False)
    if apps is None:
        return None
    top = sv.measure(root, cancel, progress)
    if top is None:
        return None
    rows = explain(top, apps)
    if sum(r.size for r in rows) != top.size:
        log.error("space report does not add up: %d != %d", sum(r.size for r in rows), top.size)
    denied = denied_folders(top)
    used = top.size
    if os.path.dirname(root) == root:                    # a whole drive: explain the rest too
        used = shutil.disk_usage(root).used
        rest = used - top.size
        vss = restore_points(root[:2]) if admin else None
        if vss:
            r = Row("hidden", "", "Restore points", "Change the limit in Windows' System Protection.")
            r.size = vss
            rows.append(r)
            rest -= vss
        if rest > 0:
            why = (f"{len(denied)} folders could not be opened" if denied else "No folder was blocked")
            why += ("; the rest is mostly space kept free for updates and the drive's own index." if admin else
                    ". Can include Windows' crash dumps and service data, restore points, space kept free for updates, "
                    "and the drive's own index. Run as administrator to see more.")
            r = Row("hidden", "", "Not readable", why)
            r.size = rest
            rows.append(r)
        elif rest < 0:
            r = Row("hidden", "", "Counted twice or compressed",
                    "Some files have two names or are stored compressed, so they look bigger than they are.")
            r.size = rest
            rows.append(r)
        log.info("not readable or counted differently: %s bytes; restore points: %s bytes", rest, vss)
        if admin:                                        # what normal users cannot see, in more detail
            for name in ("serviceprofiles", "system32", "systemtemp", "temp", "prefetch"):
                _log_biggest(top, os.path.join(root, "Windows", name))
        log.debug("unreadable folders: %s", "; ".join(denied[:300]))
        if admin:                                        # raw Windows answer, to study the hidden part later
            try:
                out = subprocess.run(["fsutil", "storagereserve", "query", root[:2]], capture_output=True, text=True,
                                     errors="replace", timeout=20, creationflags=subprocess.CREATE_NO_WINDOW).stdout
                log.info("space Windows keeps for updates:\n%s", out.strip())
                out = subprocess.run(["fsutil", "fsinfo", "ntfsinfo", root[:2]], capture_output=True, text=True,
                                     errors="replace", timeout=20, creationflags=subprocess.CREATE_NO_WINDOW).stdout
                log.info("the drive's own index:\n%s", out.strip())
            except (OSError, subprocess.SubprocessError) as exc:
                log.debug("cannot read storage reserve: %s", exc)
        rows += outside_drive(root[:2])                  # group "outside" is not part of 'used'
    return rows, used, len(denied)


def _log_biggest(top, path):
    """Writes the biggest folders inside 'path' to the log."""
    want, node = os.path.normcase(path), top
    while node and os.path.normcase(node.path) != want:
        node = next((c for c in node.folders if (want + os.sep).startswith(os.path.normcase(c.path) + os.sep)), None)
    if not node:
        return
    found, stack = [], [(node, 0)]
    while stack:
        n, depth = stack.pop()
        own = n.size - sum(c.size for c in n.folders)
        if own >= 100 << 20:
            found.append((own, n.path))
        stack += [(c, depth + 1) for c in n.folders]
    log.info("inside %s (%d MB): %s", path, node.size >> 20,
             "; ".join(f"{p} {s >> 20} MB" for s, p in sorted(found, reverse=True)[:8]) or "no big folder")


class ReportTab(ttk.Frame):
    def __init__(self, parent, app, human, reveal, is_admin, deleter):
        super().__init__(parent, padding=(0, 0, 0, app.gap))
        self.app, self.human, self.reveal, self.is_admin = app, human, reveal, is_admin
        self.paths, self.worker, self.rows = {}, None, []
        self.deleter, self.by_iid, self.root_path, self.used = deleter, {}, "", 0

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, app.gap))
        self.load_btn = app.action(bar, "Analyze this Drive", self.load, "chart")
        self.load_btn.pack(side="left")
        self.load_btn.mover = app.mover(bar, 22, left=12)
        self.load_btn.mover.pack(side="left")
        self.info = tk.StringVar(value="Accounts for all the space used on the drive chosen above, including what no "
                                       "installed app explains.")
        self.show_btn = app.icon(ttk.Button(bar, text="Show in folder", command=self.show, state="disabled"), "browse")
        self.show_btn.pack(side="right")
        self.remove_btn = app.icon(ttk.Button(bar, text="Remove...", command=self.remove, state="disabled"), "bin")
        self.remove_btn.pack(side="right", padx=app.sc(8))
        ttk.Label(bar, textvariable=self.info).pack(side="left", padx=app.sc(12))      # last, so it gives way and not the buttons

        box = sv.SortableTree(self, ("size", "share", "why"), "tree headings")
        box.pack(fill="both", expand=True)
        self.tree = box.tree
        self.tree.heading("#0", text="What", anchor="w")
        self.tree.column("#0", width=app.sc(380))
        for col, title, width, anchor in (("size", "Size", 100, "e"), ("share", "Share", 70, "e"),
                                          ("why", "Why it is there", 620, "w")):
            self.tree.heading(col, text=title, anchor=anchor)
            self.tree.column(col, width=app.sc(width), anchor=anchor, stretch=col == "why")
        self.tree.ready(app.bold)
        self.tree.tag_configure("cat", font=app.bold)
        self.tree.tag_configure("alert", font=app.bold, foreground="#cf222e")
        self.tree.tag_configure("info", font=app.bold, foreground="#0067c0")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._selected())
        self.tree.bind("<Double-1>", self._double)

    def load(self):
        if self.worker:
            self.worker.cancel.set()
            return
        root = self.app.path_var.get().strip()
        if not os.path.isdir(root):
            messagebox.showerror("Space", f"'{root}' is not a folder or drive.")
            return
        root = os.path.abspath(root)
        if not self.app.before_explain():
            return
        self.load_btn.configure(text="Stop")
        log.info("space report for %s", root)
        t = time.time()

        def done(result, error):
            self.worker = None
            self.load_btn.configure(text="Analyze this Drive")
            if error or result is None:
                self.info.set(f"Could not analyze it: {error}" if error else "Stopped.")
                return
            self.rows, used, _ = result
            log.info("space report for %s done in %.1fs, %s used", root, time.time() - t, self.human(used))
            for r in sorted(self.rows, key=lambda r: -r.size)[:40]:
                log.info("  %-8s %10s  %s  (%s)", r.group, self.size(r.size), r.path or r.name, r.why)
            self._fill(root, used)
        self.worker = sv.Worker(self.app, lambda c, p: build_report(root, self.is_admin(), c, p),
                                self.info.set, done)

    def size(self, n):
        return "-" + self.human(-n) if n < 0 else self.human(n)

    def _fill(self, root, used):
        self.tree.delete(*self.tree.get_children())
        self.tree.opened = False
        self.paths.clear()
        self.by_iid.clear()
        self.root_path, self.used = root, used
        self._selected()
        groups = defaultdict(list)
        for r in self.rows:
            groups[r.group].append(r)

        def share(n):
            return f"{100 * n / used:.1f}%" if used else ""
        for key, title, tag in GROUPS:
            rows = sorted(groups.get(key, ()), key=lambda r: -r.size)
            if not rows:
                continue
            total = sum(r.size for r in rows)
            gid = self.tree.insert("", "end", text=title, tags=(tag,), open=tag in ("alert", "info") and total >= 1 << 30,
                                   values=(self.size(total), share(total), ABOUT[key]))
            small = [r for r in rows if 0 < r.size < SMALL]
            for r in rows:
                if 0 < r.size < SMALL:
                    continue
                iid = self.tree.insert(gid, "end", text=r.name, values=(self.size(r.size), share(r.size), r.why))
                self.paths[iid] = os.path.dirname(r.path) if r.remove == "loose" else r.path
                self.by_iid[iid] = r
            if small:
                n = sum(r.size for r in small)
                self.tree.insert(gid, "end", text=f"({len(small):,} small ones together)" if len(small) > 1 else "(1 small one)",
                                 values=(self.size(n), share(n), ""))
        odd = sum(r.size for r in self.rows if r.group in ("left", "unknown"))
        self.info.set(f"{self.human(used)} used on {root}. {self.human(odd)} of it is leftovers or not linked to any app. "
                      "Double-click to open a folder.")

    def _selected(self):
        sel = self.tree.selection()
        ok = bool(sel and self.paths.get(sel[0]))
        self.show_btn.configure(state="normal" if ok else "disabled")
        r = self.by_iid.get(sel[0]) if sel else None
        self.remove_btn.configure(state="normal" if r and r.remove and not self.worker else "disabled")

    def remove(self):
        sel = self.tree.selection()
        r = self.by_iid.get(sel[0]) if sel else None
        if not r or not r.remove or self.worker:
            return
        try:
            files, folders = removable_files(r)
            to_bin = self.deleter.fits_bin(files)
        except OSError as exc:
            log.warning("not removing %s: %s", r.path, exc)
            messagebox.showerror("Remove", f"This cannot be removed safely.\n\n{exc}")
            return
        total = sum(s for _, s in files)
        where = os.path.dirname(r.path) if r.remove == "loose" else r.path
        how = ("They will be moved to the Recycle Bin, so you can still restore them." if to_bin else
               "They do not fit in the Recycle Bin, so they will be DELETED PERMANENTLY. This cannot be undone.")
        note = {"loose": "Only the second copies next to the program are removed. The game's Data folder is not touched.",
                "depot": "The installed game is not touched.",
                "uninstalled": "Check the folder first for mods, saves or settings you want to keep."}[r.remove]
        if not messagebox.askyesno("Remove", f"{r.name}\n\nRemove {len(files):,} files ({self.human(total)}) from:\n{where}\n\n"
                                   f"{how}\n\n{note}", icon="warning", default="no"):
            log.info("removing %s cancelled at confirmation", r.path)
            return
        log.info("removing %d files (%s) from %s, %s", len(files), self.human(total), where,
                 "recycle bin" if to_bin else "permanent")
        self.load_btn.configure(text="Stop")

        def work(cancel, progress):
            failed, freed = [], 0
            for i in range(0, len(files), 100):
                if cancel.is_set():
                    break
                bad = self.deleter.delete(files[i:i + 100], to_bin, cancel,
                                          lambda p, i=i: progress(f"Removing... {i:,} / {len(files):,}   {p}"))
                failed += bad
                skip = {p for p, _ in bad}
                freed += sum(s for p, s in files[i:i + 100] if p not in skip and not os.path.lexists(p))
                if to_bin and any("NOT FOUND" in why for _, why in bad):
                    break
            for d in reversed(folders):            # deepest first; only folders that are empty now
                try:
                    os.rmdir(d)
                except OSError:
                    pass
            if r.remove == "depot":
                try:
                    os.rmdir(os.path.dirname(r.path))
                except OSError:
                    pass
            return failed, freed, cancel.is_set()

        def done(result, error):
            self.worker = None
            self.load_btn.configure(text="Analyze this Drive")
            self.app._update_space()
            if error:
                messagebox.showerror("Remove", f"Something went wrong: {error}\n\nDetails are in the log.")
                return
            failed, freed, stopped = result
            log.info("removed %s from %s, %d problems%s", self.human(freed), where, len(failed),
                     ", stopped by user" if stopped else "")
            r.size -= freed
            r.files = [(p, s) for p, s in r.files if os.path.lexists(p)]
            if to_bin and freed and os.path.splitdrive(self.root_path)[1] == os.sep:
                b = next((x for x in self.rows if x.name == "Recycle Bin"), None)     # moved, not freed yet
                if b is None:
                    b = Row("left", os.path.join(self.root_path, "$Recycle.Bin"), "Recycle Bin",
                            "Empty it with the button at the top.")
                    self.rows.append(b)
                b.size += freed
            else:
                self.used -= freed
            self.rows = [x for x in self.rows if x.size]
            self._fill(self.root_path, self.used)
            self.info.set(("Stopped. " if stopped else "") + f"{self.human(freed)} " +
                          ("moved to the Recycle Bin. Empty it to free the space." if to_bin else "removed."))
            if failed:
                self.app._show_failures(failed)
        self.worker = sv.Worker(self.app, work, self.info.set, done)
        self._selected()

    def _double(self, event):
        if self.paths.get(self.tree.identify_row(event.y)):
            self.show()
            return "break"
        return None

    def show(self):
        sel = self.tree.selection()
        if sel and self.paths.get(sel[0]):
            self.reveal(self.paths[sel[0]])
