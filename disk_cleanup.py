#!/usr/bin/env python3
"""
Chosti Disk Cleanup
===================
Scans a drive or folder, suggests files that are probably safe (or worth
reviewing) to delete, grouped by category and sorted by size, and lets you
send the ones you tick to the Recycle Bin.

Windows-first, also runs on Linux/macOS.  Needs only the Python standard
library (Python 3.8+).  Run:   python disk_cleanup.py

A log is written to the "logs" folder next to this script (or, if that folder
is not writable, to %LOCALAPPDATA%\\ChostiDiskCleanup\\logs).  Use the "Open log"
button in the app to find it.
"""

import ctypes
import hashlib
import json
import logging
import logging.handlers
import os
import platform
import queue
import re
import shutil
import stat
import string
import subprocess
import sys
import threading
import time
from collections import defaultdict

import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk

import icons
import installers
import space_report
import space_view

IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"

APP_NAME = "Chosti Disk Cleanup"
APP_VERSION = "1.12"
log = logging.getLogger("chosti")
LOG_FILE = None   # set by setup_logging()
MAX_ROWS_PER_CATEGORY = 3000   # rows shown per category (the rest are grouped)

# --------------------------------------------------------------------------
# Categories (display order = priority order when a file matches several)
# --------------------------------------------------------------------------
CATEGORIES = [
    ("temp", "Temporary files", "Safe",
     "Files inside Temp folders plus leftover temp files (.tmp, .partial, "
     "~$ Office lock files, Thumbs.db). Programs recreate them when needed. Files "
     "that are in use will just fail to delete, which is harmless."),
    ("browser", "Browser caches", "Safe",
     "Copies of web pages and pictures kept by Edge, Chrome, Firefox and similar. Close the "
     "browser first. Sites load a little slower the first time afterwards. Your history, "
     "cookies and passwords are not included."),
    ("launcher", "Game launcher caches", "Safe",
     "Store pages and pictures kept by Steam, Epic, Ubisoft, GOG and similar. Exit the "
     "launcher first (also from the icons near the clock). Games and saves are not included."),
    ("shader", "Graphics shader caches", "Safe",
     "Prepared graphics code for your games and apps. It is rebuilt automatically, but games "
     "may stutter or load slowly at first. Worth cleaning mainly after a graphics driver update."),
    ("devcache", "Developer package caches", "Safe",
     "Downloads and compiled files kept by pip, NuGet, npm, Python and similar. They are "
     "downloaded or rebuilt again when needed."),
    ("cache", "Other app caches", "Safe",
     "Caches of all other programs. Apps rebuild them, so the first launch afterwards may "
     "be a bit slower."),
    ("winupdate", "Windows Update leftovers", "Safe",
     "Update packages Windows already downloaded and installed "
     "(Windows\\SoftwareDistribution\\Download). Windows downloads them again if it "
     "ever needs them. Needs the program to run as administrator."),
    ("dumps", "Crash dumps", "Safe",
     "Snapshots saved when Windows or a program crashed (.dmp). They can be very big. Keep "
     "them if you are still trying to find out why something crashes."),
    ("logs", "Logs", "Safe",
     "Log files (.log), OneDrive's logs, and Windows event logs with nothing new in the last 30 days. "
     "Only useful when troubleshooting a problem."),
    ("oldapps", "Old installers & app versions", "Safe",
     "Installers of programs that were not found on this PC, and old versions that NVIDIA and "
     "Discord left behind after updating. If you want such a program back, download it again."),
    ("dupes", "Duplicate files", "Review",
     "Files with byte-for-byte identical content. In each set the NEWEST copy (most "
     "recently modified) is kept and is not listed; the older copies listed here are "
     "the extras. The 'Kept copy' column shows where the kept copy is."),
    ("installers", "Installers & archives", "Review",
     "Installer packages and disk images (.msi, .iso, ...) anywhere, plus .exe/.zip/"
     ".rar/.7z files in Downloads folders. Usually not needed once the program is "
     "installed or the archive has been extracted."),
    ("clipchamp", "Clipchamp videos & projects", "Review",
     "Videos and projects the Clipchamp video editor keeps on this PC. Deleting them here can break your "
     "projects. It is better to open Clipchamp and delete the projects you no longer need there."),
    ("steam", "Steam leftovers", "Review",
     "Copies of games downloaded by hand with Steam's console, folders of games Steam no longer "
     "lists as installed (these can hold mods or settings), and game files copied to the wrong "
     "folder. Steam does not show them. Your installed games are not included."),
    ("leftapps", "Leftovers of removed apps", "Review",
     "Folders that nothing on this PC seems to use: either the program you once ran is gone, or no installed "
     "app matches and nothing changed in them for half a year. This is a guess. They can hold saved games "
     "or settings you want back if you install the program again."),
    ("officeadd", "Office add-in files", "Review",
     "Small extras that run inside Word, Excel, Outlook and PowerPoint. Office downloads the ones it "
     "needs again, so it may start slower once. Close all Office programs first."),
    ("downloads", "Old downloads", "Review",
     "Files in Downloads folders that were neither changed nor created on this PC in the last "
     "90 days. Check them first: they can include unpacked mods, games or documents you "
     "still use. (Installers and archives are listed separately.)"),
    ("setup", "Windows setup logs", "Review",
     "Logs left by installing Windows and by big updates (Windows\\Panther). Only useful if an "
     "update went wrong, so wait until you are happy with the latest one. Deleting them needs "
     "the program to run as administrator."),
    ("drivers", "Driver installer leftovers", "Review",
     "Files unpacked by NVIDIA, AMD and Intel driver installers (C:\\NVIDIA, C:\\AMD, C:\\Intel). "
     "Normally not needed once the driver works, but repairing or removing the driver may ask "
     "for them. Delete the whole group or none of it."),
    ("backups", "Backup copies", "Review",
     "Backup files programs left behind (.bak, .old). Many are leftovers, but some are the "
     "only backup of a save game, a settings file or a modded game file."),
    ("appdata", "App data in cache-like folders", "Careful",
     "Files that look like caches or logs but may hold real data: Store apps' private data "
     "(LocalCache), website data and sign-ins inside launcher web caches, small databases "
     "(000003.log), downloaded game content. Deleting them can sign you out or reset an app."),
    ("edgedata", "Edge browser data (not cache)", "Careful",
     "Extensions, website data, profile backups and built-in parts of Microsoft Edge. Deleting some of these "
     "signs you out of sites or resets extensions. Your current passwords, cookies, history and bookmarks are never "
     "listed. Close Edge first."),
    ("keepinst", "Installers of installed apps", "Careful",
     "Installers of programs you still have. Keep them: some programs need their installer to be "
     "repaired or uninstalled cleanly. Uninstall the program first, then its installer moves to "
     "'Old installers & app versions'."),
    ("large", "Large files", "Careful",
     "Files bigger than the 'Large file' size you set. These are not necessarily junk "
     "(videos, games, virtual machines...). Check each one before deleting."),
    ("old", "Old files", "Careful",
     "Files not modified for a long time that are bigger than the minimum size you set. "
     "They might be documents or photos you want to keep. Consider archiving them "
     "to an external drive instead of deleting them."),
    ("security", "Windows Defender files", "Dangerous",
     "Files that belong to your antivirus. Do NOT delete these: it can break your protection "
     "against viruses. They are listed only so you can see the space they use. Windows looks "
     "after them itself and blocks most attempts to delete them."),
]
CAT_KEYS = [c[0] for c in CATEGORIES]
RISKS = ("Safe", "Review", "Careful", "Dangerous")       # order on screen
CAT_INFO = {c[0]: c for c in CATEGORIES}
RISK_COLORS = {"Safe": "#1a7f37", "Review": "#9a6700", "Careful": "#cf222e", "Dangerous": "#ffffff"}
SAFE_CATS = tuple(c[0] for c in CATEGORIES if c[2] == "Safe")

# .bak/.old are NOT here: programs use them for save games, settings and mod backups
TEMP_EXT = {".tmp", ".temp", ".chk", ".gid", ".~tmp", ".crdownload",
            ".partial", ".part"}
TEMP_NAMES = {"thumbs.db", "ehthumbs.db", ".ds_store"}
CACHE_NAME = re.compile(r"^(thumbcache|iconcache)_.*\.db$")   # Explorer thumbnail cache
LOG_EXT = {".log", ".etl"}
DUMP_EXT = {".dmp", ".mdmp", ".hdmp"}
LOG_ROTATED = re.compile(r"\.log\.(\d+|\d+\.gz|old|bak)$")
# Folder names that really are caches: Cache, DXCache, webcache_4430, CacheStorage, __pycache__...
# but not "3D_V-Cache_Performance_Optimizer_Driver" or "cachecontrol".
CACHE_DIR = re.compile(r"caches?([ _-]?\d+|[ _-]?(storage|data)|_+)?$")
# LocalCache is where Store apps keep private data; premium_cache is Minecraft content.
# cloudcache sits next to Epic save games.
NOT_CACHE_DIRS = {"localcache", "premium_cache", "cloudcache"}
BACKUP_EXT = {".bak", ".old"}
# database files, not logs: LevelDB 000003.log (browsers, Minecraft), Windows ESE edb.log/edb0001A.log
DB_JOURNAL = re.compile(r"^(\d{6}|(edb|v01|uss)([0-9a-f]{5}|tmp)?)\.log$")
# Browser profiles sometimes live inside a "webcache" folder: never call these junk.
PROFILE_DIRS = {"local storage", "session storage", "indexeddb", "databases", "sync data",
                "extensions", "local extension settings", "file system"}
PROFILE_FILE = re.compile(r"^(login data|cookies|web data|local state|(secure )?preferences|history|"
                          r"bookmarks|favicons|top sites|trust tokens|network persistent state|"
                          r"transportsecurity)\b")
INSTALLER_EXT = {".msi", ".msp", ".msix", ".msixbundle", ".appx", ".iso", ".img",
                 ".dmg", ".pkg", ".deb", ".rpm", ".appimage"}
DOWNLOAD_EXT = {".exe", ".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz",
                ".zst", ".cab"}

# Folders never scanned (system files / deleting by hand breaks things).
WIN_SKIP_AT_DRIVE_ROOT = {
    "windows", "program files", "program files (x86)", "$recycle.bin",
    "system volume information", "recovery", "$winreagent", "config.msi",
    "$windows.~bt", "$windows.~ws", "$sysreset", "boot", "windows.old",
    "$getcurrent", "onedrivetemp",
}
SKIP_DIR_NAMES = {".git", ".svn", ".hg", "package cache", "winsxs", "$recycle.bin",
                  "system volume information", ".trash", ".trashes"}
SKIP_FILE_NAMES = {"pagefile.sys", "hiberfil.sys", "swapfile.sys", "dumpstack.log",
                   "dumpstack.log.tmp", "bootmgr", "bootnxt", "ntuser.dat"}
POSIX_SKIP_PATHS = {"/proc", "/sys", "/dev", "/run", "/boot", "/snap", "/System",
                    "/private/var/vm", "/Volumes", "/lost+found"}
DUMP_DIR_NAMES = {"crashdumps", "minidump", "crash reports", "crashreports", "crashpad"}

# Windows file attributes
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
CLOUD_ONLY = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS

F_TEMP, F_CACHE, F_DOWNLOADS, F_DUMPS, F_WINUPDATE, F_APPDATA, F_SECURITY = 1, 2, 4, 8, 16, 32, 64
F_LOGS, F_DRIVERS, F_SETUP, F_EVENTS = 128, 256, 512, 1024
OLD_DOWNLOAD_DAYS = 90
OLD_EVENT_LOG_DAYS = 30
ONEDRIVE_LOG_EXT = {".odl", ".odlsent", ".odlgz", ".aodl"}
INSTALLER_MIN = 256 * 1024      # smaller .exe/.msi files are not checked

# Junk folders inside C:\Windows (which is otherwise never scanned), with the
# category flag forced on everything inside them.
WINDOWS_JUNK_DIRS = [
    ("Temp", F_TEMP),
    (os.path.join("SoftwareDistribution", "Download"), F_WINUPDATE),
    ("Logs", F_LOGS),
    ("Minidump", F_DUMPS),
    ("LiveKernelReports", F_DUMPS),
    ("Panther", F_SETUP),
    (os.path.join("System32", "winevt", "Logs"), F_EVENTS),
]
# Single files in C:\\Windows worth listing, with their category.
WINDOWS_JUNK_FILES = [("MEMORY.DMP", "dumps")]     # full crash dump, often several GB


def human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def dir_flags(name_lower, flags):
    if name_lower.startswith("windows defender"):
        flags |= F_SECURITY
    if name_lower in ("temp", "tmp"):
        flags |= F_TEMP
    if CACHE_DIR.search(name_lower) and name_lower not in NOT_CACHE_DIRS:
        flags |= F_CACHE
    elif "cache" in name_lower or (flags & F_CACHE and name_lower in PROFILE_DIRS):
        flags = flags & ~F_CACHE | F_APPDATA
    if name_lower == "downloads":
        flags |= F_DOWNLOADS
    if name_lower in DUMP_DIR_NAMES:
        flags |= F_DUMPS
    return flags


ONEDRIVE_TEXT = ("OneDrive files  [For information]: these are never offered for deletion, because deleting one here also "
                 "deletes it from the cloud and from your other devices. To get the space back safely, right-click the "
                 "folder in Explorer and choose 'Free up space': the files stay in the cloud. Double-click to open it.")


def onedrive_usage(cancel):
    """[(folder, bytes on this PC, files)] for every OneDrive folder. Cloud-only files use no space."""
    out = []
    folders = {os.path.normpath(os.environ[v]) for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")
               if os.environ.get(v)}
    for folder in sorted(folders):
        size = n = 0
        stack = [folder]
        while stack and not cancel.is_set():
            try:
                with os.scandir(stack.pop()) as it:
                    for e in it:
                        st = e.stat(follow_symlinks=False)
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif not st.st_file_attributes & CLOUD_ONLY:
                            size, n = size + st.st_size, n + 1
            except OSError:
                continue
        if n:
            out.append((folder, size, n))
    return out


DRIVER_DIRS = {"nvidia", "amd", "intel"}      # only directly under the drive: C:\\NVIDIA...
SHADER_EXT = {".ushaderprecache"}            # Unreal Engine games
BROWSER_PATH = re.compile(r"\\(microsoft\\edge|google\\chrome|mozilla\\firefox|bravesoftware|"
                          r"opera software|vivaldi)( beta| dev| sxs)?\\")
LAUNCHER_PATH = re.compile(r"\\(appdata|programdata)\\(.*\\)?(steam|epicgameslauncher|epic games|"
                           r"ubisoft game launcher|gog\.com|origin|electronic arts|ea desktop|battle\.net|"
                           r"blizzard entertainment|rockstar games|riot games|\.minecraft)\\"
                           r"|\\steam\\(?!.*steamapps\\)")
SHADER_PATH = re.compile(r"\\(dxcache|glcache|vkcache|d3dscache|dxccache|computecache|nv_cache|"
                         r"[a-z]*shadercache|psocache)\\")
DEV_PATH = re.compile(r"\\(__pycache__|appdata\\local\\pip|nuget|npm-cache|yarn|\.cupy|\.xmake|"
                      r"\.gradle|\.cargo|\.npm|chocolateyhttpcache)\\")


APP_CACHE_PLACES = re.compile(r"\\(appdata|programdata|windows|\.cache)\\")


def cache_kind(folder):
    """Which cache category the files in this folder belong to."""
    f = folder.replace("/", "\\").lower() + "\\"
    if "\\steamapps\\shadercache\\" in f:
        return "shader"
    for rx, cat in ((BROWSER_PATH, "browser"), (LAUNCHER_PATH, "launcher"),
                    (SHADER_PATH, "shader"), (DEV_PATH, "devcache")):
        if rx.search(f):
            return cat
    # Elsewhere a "cache" folder can be a person's own collection (mod managers keep
    # downloaded mods in "archive-cache"), so only trust the places apps normally use.
    return "cache" if APP_CACHE_PLACES.search(f) else "appdata"


class FileRec:
    __slots__ = ("path", "size", "mtime", "cat", "note", "checked", "group")

    def __init__(self, path, size, mtime, cat, note="", group=""):
        self.path, self.size, self.mtime, self.cat, self.note = path, size, mtime, cat, note
        self.checked = False
        self.group = group      # sub-heading inside the category ("" = none)


# --------------------------------------------------------------------------
# Scanner (runs in a worker thread, reports through a queue)
# --------------------------------------------------------------------------
class Scanner:
    def __init__(self, root, opts, out_q, cancel):
        self.root = os.path.abspath(root)
        self.opts = opts
        self.q = out_q
        self.cancel = cancel

    def run(self):
        try:
            self._run()
        except Exception as exc:  # never let the thread die silently
            log.exception("scan crashed")
            self.q.put(("error", f"The scan failed: {type(exc).__name__}: {exc}\n\n"
                                 f"Details are in the log:\n{LOG_FILE}"))

    def _skip_dir(self, path, name_l, drive_root):
        if name_l in SKIP_DIR_NAMES:
            return True
        if IS_WIN:
            parent = os.path.normcase(os.path.dirname(path))
            if parent == drive_root and name_l in WIN_SKIP_AT_DRIVE_ROOT:
                return True
        elif path in POSIX_SKIP_PATHS:
            return True
        return False

    def _run(self):
        o = self.opts
        now = time.time()
        large_b = o["large_mb"] * 1024 * 1024
        old_cut = now - o["old_days"] * 86400
        old_download_cut = now - OLD_DOWNLOAD_DAYS * 86400
        old_min = o["old_min_mb"] * 1024 * 1024
        dupe_min = o["dupe_min_mb"] * 1024 * 1024
        find_dupes = o["find_dupes"]

        results = {k: [] for k in CAT_KEYS}
        pending = []           # dupe candidates, categorized after dupe detection
        drive_root = os.path.normcase(os.path.splitdrive(self.root)[0] + os.sep) if IS_WIN else "/"
        try:
            root_dev = os.stat(self.root).st_dev
        except OSError as exc:
            log.error("cannot open scan root %s: %s", self.root, exc)
            self.q.put(("error", f"Cannot open {self.root}: {exc}"))
            return
        log.info("scan started: %s  options=%s", self.root, o)
        t_start = time.time()

        # only the scan root's own name counts (scanning ...\Temp directly works,
        # but scanning D:\tmp\Photos must not treat all photos as temp files)
        root_flags = dir_flags(os.path.basename(self.root.rstrip("\\/")).lower(), 0)

        # ...except antivirus files, which must be recognised wherever the scan starts
        if any(p.startswith("windows defender") for p in self.root.lower().split(os.sep)):
            root_flags |= F_SECURITY

        def driver_flag(path, name_l):
            at_root = os.path.normcase(os.path.dirname(path)) == drive_root
            return F_DRIVERS if IS_WIN and at_root and name_l in DRIVER_DIRS else 0
        root_flags |= driver_flag(self.root, os.path.basename(self.root).lower())

        # Steam leftovers: whole folders (left_dirs) and single files (left_files)
        left_dirs, left_files, extra = {}, {}, []
        if IS_WIN:
            try:
                dirs, loose = space_report.steam_leftovers()
            except Exception:                      # never let this stop a scan
                log.exception("cannot look for Steam leftovers")
                dirs, loose = [], []
            here = os.path.normcase(self.root).rstrip("\\") + "\\"

            def protected(path):                   # in a folder the normal scan skips
                first = os.path.normcase(path)[len(drive_root):].split("\\")[0]
                return here == drive_root and first in WIN_SKIP_AT_DRIVE_ROOT
            for p, title in dirs:
                left_dirs[os.path.normcase(p)] = ("steam", title)
                if os.path.normcase(p).startswith(here) and protected(p):
                    extra.append(p)
            for title, files in loose:
                for p, size in files:
                    left_files[os.path.normcase(p)] = title
                    if os.path.normcase(p).startswith(here) and protected(p):
                        results["steam"].append(FileRec(p, size, os.path.getmtime(p), "steam", group=title))

        if IS_WIN:
            self.q.put(("phase", "Reading the list of installed apps..."))
        apps = installers.Installed() if IS_WIN else None
        meaning = {"gone": "oldapps", "installed": "keepinst", "clipchamp": "clipchamp", "office": "officeadd"}
        root_left = None
        if IS_WIN:
            try:
                removed = apps.leftovers()
            except Exception:                      # never let this stop a scan
                log.exception("cannot look for leftovers of removed apps")
                removed = []
            for p, title in removed:
                left_dirs[os.path.normcase(p)] = ("leftapps", title)
                if os.path.normcase(p).startswith(here) and protected(p):
                    extra.append(p)
            root_left = next((t for p, t in left_dirs.items() if here.startswith(p + "\\")), None)

        stack = [(self.root, root_flags, root_left)]
        stack += [(p, 0, left_dirs[os.path.normcase(p)]) for p in extra]
        n_files = n_bytes = n_errors = 0
        last_report = 0.0

        while stack:
            if self.cancel.is_set():
                log.info("scan stopped by user after %d files", n_files)
                self.q.put(("cancelled",))
                return
            d, flags, title = stack.pop()
            kind = cache_kind(d) if flags & F_CACHE and IS_WIN else "cache"
            d_low = os.path.normcase(d) + os.sep
            special = apps.folder(d) if apps else None
            onedrive_logs = "\\onedrive\\logs\\" in d_low
            in_appdata = "\\appdata\\" in d_low or "\\programdata\\" in d_low
            in_edge = "\\microsoft\\edge\\user data\\" in d_low
            in_updater = "-updater\\" in d_low or "\\downloaded installations\\" in d_low
            try:
                it = os.scandir(d)
            except OSError as exc:
                n_errors += 1
                log.debug("cannot open folder %s (%s)", d, exc.strerror or exc)
                continue
            with it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        st = e.stat(follow_symlinks=False)
                        attrs = getattr(st, "st_file_attributes", 0)
                        if e.is_dir(follow_symlinks=False):
                            if attrs & FILE_ATTRIBUTE_REPARSE_POINT:   # junctions, OneDrive
                                log.debug("skipping link/junction/cloud folder %s", e.path)
                                continue
                            name_l = e.name.lower()
                            if self._skip_dir(e.path, name_l, drive_root):
                                log.debug("skipping protected folder %s", e.path)
                                if IS_WIN and name_l == "windows":
                                    for sub, f in WINDOWS_JUNK_DIRS:
                                        sp = os.path.join(e.path, sub)
                                        if os.path.isdir(sp):
                                            sp = os.path.realpath(sp)    # some people link these to another drive
                                            log.info("including Windows junk folder %s", sp)
                                            stack.append((sp, f, None))
                                    for sub, junk_cat in WINDOWS_JUNK_FILES:
                                        sp = os.path.join(e.path, sub)
                                        try:
                                            fst = os.lstat(sp)
                                        except OSError:
                                            continue      # normally: there is none
                                        log.info("including Windows junk file %s", sp)
                                        n_files += 1
                                        n_bytes += fst.st_size
                                        results[junk_cat].append(
                                            FileRec(sp, fst.st_size, fst.st_mtime, junk_cat))
                                continue
                            if not IS_WIN and st.st_dev != root_dev:   # other mounts
                                log.debug("skipping other drive mounted at %s", e.path)
                                continue
                            stack.append((e.path, dir_flags(name_l, flags) | driver_flag(e.path, name_l),
                                          title or left_dirs.get(os.path.normcase(e.path))))
                            continue
                        if not stat.S_ISREG(st.st_mode) or attrs & CLOUD_ONLY:
                            continue   # cloud-only OneDrive files use no disk space
                    except OSError as exc:
                        n_errors += 1
                        log.debug("cannot read %s (%s)", e.path, exc.strerror or exc)
                        continue

                    size, mtime = st.st_size, st.st_mtime
                    n_files += 1
                    n_bytes += size
                    name_l = e.name.lower()
                    if name_l in SKIP_FILE_NAMES:
                        continue
                    ext = os.path.splitext(name_l)[1]
                    if title:
                        results[title[0]].append(FileRec(e.path, size, mtime, title[0], group=title[1]))
                        continue
                    leftover = left_files and left_files.get(os.path.normcase(e.path))
                    if leftover:
                        results["steam"].append(FileRec(e.path, size, mtime, "steam", group=leftover))
                        continue

                    if special and not flags & F_SECURITY:
                        results[meaning[special[0]]].append(
                            FileRec(e.path, size, mtime, meaning[special[0]], group=special[1]))
                        continue
                    if flags & F_EVENTS:           # the newer ones are still useful
                        if ext == ".evtx" and mtime < now - OLD_EVENT_LOG_DAYS * 86400:
                            results["logs"].append(FileRec(e.path, size, mtime, "logs"))
                        continue
                    # installers: is their program still on this PC?
                    verdict = ""
                    if (apps and ext in (".msi", ".exe") and size >= INSTALLER_MIN
                            and not flags & (F_SECURITY | F_DRIVERS | F_SETUP | F_WINUPDATE | F_CACHE)
                            and (ext == ".msi" or flags & (F_DOWNLOADS | F_TEMP) or in_updater
                                 or in_appdata and installers.LOOKS_INSTALLER.search(name_l))):
                        loose = bool(flags & (F_DOWNLOADS | F_TEMP)) or in_updater
                        verdict, what = apps.check(e.path, loose)
                        if verdict == "installed" or verdict == "gone" and not flags & F_TEMP:
                            results[meaning[verdict]].append(
                                FileRec(e.path, size, mtime, meaning[verdict], group=what))
                            continue

                    if flags & F_SECURITY:         # before everything else
                        cat = "security"
                    elif flags & F_DRIVERS:
                        cat = "drivers"
                    elif flags & F_SETUP:
                        cat = "setup"
                    elif (flags & F_TEMP or ext in TEMP_EXT or name_l in TEMP_NAMES
                            or name_l.startswith("~$")):
                        cat = "temp"
                    elif flags & F_WINUPDATE:
                        cat = "winupdate"
                    elif (flags & F_CACHE and not PROFILE_FILE.match(name_l)) or CACHE_NAME.match(name_l):
                        cat = kind
                    elif ext in SHADER_EXT:
                        cat = "shader"
                    elif DB_JOURNAL.match(name_l):
                        cat = "appdata"
                    elif ext in DUMP_EXT or flags & F_DUMPS:
                        cat = "dumps"
                    elif ext in LOG_EXT or flags & F_LOGS or onedrive_logs and ext in ONEDRIVE_LOG_EXT or LOG_ROTATED.search(name_l):
                        cat = "logs"
                    elif ext in INSTALLER_EXT or verdict == "unknown" or (flags & F_DOWNLOADS and ext in DOWNLOAD_EXT):
                        cat = "installers"
                    elif ext in BACKUP_EXT:
                        cat = "backups"
                    elif flags & (F_APPDATA | F_CACHE):    # F_CACHE: sign-ins, cookies...
                        cat = "appdata"
                    # unpacked files keep their old "modified" date, so also look at when
                    # they were created on this PC (st_ctime on Windows before Python 3.12)
                    elif (flags & F_DOWNLOADS and name_l != "desktop.ini" and
                          max(mtime, getattr(st, "st_birthtime", st.st_ctime)) < old_download_cut):
                        cat = "downloads"
                    elif size >= large_b:
                        cat = "large"
                    elif mtime < old_cut and size >= old_min:
                        cat = "old"
                    else:
                        cat = None

                    if in_edge and cat in (None, "appdata", "large", "old", "backups"):
                        part = "" if PROFILE_FILE.match(name_l) and "\\snapshots\\" not in d_low else \
                            installers.edge_part(e.path)
                        if part:
                            results["edgedata"].append(FileRec(e.path, size, mtime, "edgedata", group=part))
                        continue

                    if find_dupes and size >= dupe_min and cat not in SAFE_CATS + ("security", "drivers", "setup"):
                        pending.append(FileRec(e.path, size, mtime, cat))
                    elif cat:
                        results[cat].append(FileRec(e.path, size, mtime, cat))

                t = time.time()
                if t - last_report > 0.15:
                    last_report = t
                    self.q.put(("progress", n_files, n_bytes, d))

        if find_dupes:
            dupes = self._find_dupes(pending)
            if dupes is None:
                log.info("scan stopped by user during duplicate check")
                self.q.put(("cancelled",))
                return
            for rec in pending:
                if rec in dupes:
                    rec.cat, rec.note = "dupes", dupes[rec]
                if rec.cat:
                    results[rec.cat].append(rec)

        for lst in results.values():
            lst.sort(key=lambda r: r.size, reverse=True)
        log.info("scan finished in %.1fs: %d files (%s), %d unreadable items",
                 time.time() - t_start, n_files, human(n_bytes), n_errors)
        for k in CAT_KEYS:
            log.info("  %-26s %8d files  %10s", CAT_INFO[k][1], len(results[k]),
                     human(sum(r.size for r in results[k])))
        if IS_WIN:
            here = os.path.normcase(self.root).rstrip("\\") + "\\"
            self.q.put(("onedrive", [o for o in onedrive_usage(self.cancel)
                                     if (os.path.normcase(o[0]) + "\\").startswith(here)]))
        self.q.put(("done", results, n_files, n_bytes, n_errors))

    # -- duplicate detection: size -> partial hash -> full hash ------------
    def _hash(self, path, partial):
        h = hashlib.blake2b(digest_size=20)
        try:
            with open(path, "rb") as f:
                if partial:
                    h.update(f.read(65536))
                    try:
                        f.seek(-65536, os.SEEK_END)
                    except OSError:
                        pass
                    h.update(f.read(65536))
                else:
                    while True:
                        if self.cancel.is_set():
                            return None
                        chunk = f.read(1 << 20)
                        if not chunk:
                            break
                        h.update(chunk)
        except OSError as exc:
            log.debug("cannot read for duplicate check: %s (%s)", path, exc)
            return None
        return h.digest()

    def _find_dupes(self, recs):
        """Return {redundant_rec: path_of_kept_copy}, or None if cancelled."""
        by_size = defaultdict(list)
        for r in recs:
            by_size[r.size].append(r)
        groups = [g for g in by_size.values() if len(g) > 1]
        total = sum(len(g) for g in groups)
        done = n_sets = 0
        last_report = 0.0
        redundant = {}
        log.info("duplicate check: %d candidate files, %d share a size with another file",
                 len(recs), total)
        for g in groups:
            if self.cancel.is_set():
                return None
            by_partial = defaultdict(list)
            for r in g:
                h = self._hash(r.path, True)
                if h:
                    by_partial[h].append(r)
            for sub in by_partial.values():
                if len(sub) < 2:
                    continue
                by_full = defaultdict(list)
                for r in sub:
                    h = self._hash(r.path, False)
                    if self.cancel.is_set():
                        return None
                    if h:
                        by_full[h].append(r)
                for same in by_full.values():
                    if len(same) < 2:
                        continue
                    # keep the most recently modified copy, list the older ones
                    same.sort(key=lambda r: (-r.mtime, r.path))
                    keep = same[0]
                    n_sets += 1
                    log.debug("duplicate set (%s each): keep %s | extras: %s", human(keep.size),
                              keep.path, "; ".join(r.path for r in same[1:]))
                    for r in same[1:]:
                        redundant[r] = keep.path
            done += len(g)
            t = time.time()
            if t - last_report > 0.15:
                last_report = t
                self.q.put(("phase", f"Checking for duplicates... {done:,} / {total:,} files"))
        log.info("duplicate check done: %d sets, %d extra copies (%s)", n_sets, len(redundant),
                 human(sum(r.size for r in redundant)))
        return redundant


# --------------------------------------------------------------------------
# Deleting
# --------------------------------------------------------------------------
if IS_WIN:
    import winreg
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                    ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_void_p)]

    FO_DELETE = 3
    FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 0x4, 0x10, 0x40, 0x400
    FOF_WANTNUKEWARNING = 0x4000   # Windows asks before deleting a too-big file for good
    MAX_RECYCLE_PATH = 259         # tested on Windows 11: 259 goes to the Bin, 260 does not
    DRIVE_FIXED = 3
    BITBUCKET = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"
    EXPLORER_POLICY = r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer"
    RECYCLE_ERRORS = {0x5: "access denied (may need administrator rights)",
                      0x20: "in use by another program",
                      0x78: "access denied (may need administrator rights)",
                      0x4C7: "cancelled"}

    class SHQUERYRBINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong),
                    ("i64NumItems", ctypes.c_longlong)]

    def _reg_dword(hive, key, name):
        try:
            with winreg.OpenKey(hive, key) as k:
                return int(winreg.QueryValueEx(k, name)[0])
        except (OSError, ValueError, TypeError):
            return None

    def _user_sid():
        """SID string of the current user (names their folder inside $Recycle.Bin)."""
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.LocalFree.argtypes = [ctypes.c_void_p]
        adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                            wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        token = wintypes.HANDLE()
        if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x8, ctypes.byref(token)):  # TOKEN_QUERY
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            buf = ctypes.create_string_buffer(256)
            n = wintypes.DWORD()
            if not adv.GetTokenInformation(token, 1, buf, len(buf), ctypes.byref(n)):    # TokenUser
                raise ctypes.WinError(ctypes.get_last_error())
            text = wintypes.LPWSTR()
            sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
            if not adv.ConvertSidToStringSidW(sid, ctypes.byref(text)):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                return text.value
            finally:
                k32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
        finally:
            k32.CloseHandle(token)

    def _volume_of(path):
        buf = ctypes.create_unicode_buffer(1024)
        if not ctypes.windll.kernel32.GetVolumePathNameW(path, buf, len(buf)):
            raise ctypes.WinError()
        return buf.value

    class RecycleBin:
        """The Recycle Bin of one volume: what fits in it, and what really arrived."""

        def __init__(self, volume):
            self.volume = volume
            self.folder = os.path.join(volume, "$Recycle.Bin", _user_sid())
            self.refusal = None      # why this volume cannot recycle anything
            self.capacity = 0
            if ctypes.windll.kernel32.GetDriveTypeW(volume) != DRIVE_FIXED:
                self.refusal = "this drive has no Recycle Bin"
                return
            if any(_reg_dword(h, EXPLORER_POLICY, "NoRecycleFiles")
                   for h in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)):
                self.refusal = "the Recycle Bin is turned off by a Windows policy"
                return
            guid = ctypes.create_unicode_buffer(64)
            cap = None
            if ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(volume, guid, len(guid)):
                key = BITBUCKET + "\\" + guid.value[guid.value.find("{"):].rstrip("\\")
                if _reg_dword(winreg.HKEY_CURRENT_USER, key, "NukeOnDelete"):
                    self.refusal = "the Recycle Bin is turned off for this drive"
                    return
                cap = _reg_dword(winreg.HKEY_CURRENT_USER, key, "MaxCapacity")
            # no setting stored yet: assume 5% of the drive (less than Windows' default)
            self.capacity = cap * 1024 * 1024 if cap is not None else shutil.disk_usage(volume).total // 20
            log.debug("Recycle Bin on %s: limit %s%s, used %s", volume, human(self.capacity),
                      "" if cap is not None else " (assumed)", human(self.used()))

        def used(self):
            info = SHQUERYRBINFO()
            info.cbSize = ctypes.sizeof(info)
            rc = ctypes.windll.shell32.SHQueryRecycleBinW(ctypes.c_wchar_p(self.volume), ctypes.byref(info))
            if rc:
                log.debug("SHQueryRecycleBinW(%s) returned 0x%X", self.volume, rc & 0xFFFFFFFF)
                return 0             # Windows reports an error when the Bin was never used
            return info.i64Size

        def index_names(self):
            try:
                return {n for n in os.listdir(self.folder) if n.upper().startswith("$I")}
            except FileNotFoundError:
                return set()         # created on first use

        def arrivals(self, before):
            """Original paths (normcased) of the items added since 'before'."""
            found = set()
            for n in self.index_names() - before:
                try:
                    with open(os.path.join(self.folder, n), "rb") as f:
                        d = f.read()
                    if not os.path.lexists(os.path.join(self.folder, "$R" + n[2:])):
                        continue
                    # header: version (8), size (8), deletion time (8), then the path
                    start = 28 if int.from_bytes(d[:8], "little") >= 2 else 24
                    p = d[start:].decode("utf-16-le", "replace").split("\0")[0]
                    found.add(os.path.normcase(p[4:] if p.startswith("\\\\?\\") else p))
                except OSError as exc:
                    log.debug("cannot read Recycle Bin entry %s (%s)", n, exc)
            return found

    def _recycle_batch(paths):
        buf = ctypes.create_unicode_buffer("\0".join(paths) + "\0")  # double-NUL end
        op = SHFILEOPSTRUCTW()
        op.wFunc = FO_DELETE
        op.pFrom = ctypes.addressof(buf)
        op.fFlags = (FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
                     | FOF_WANTNUKEWARNING)
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if rc:
            log.debug("SHFileOperationW returned 0x%X for %d file(s)", rc, len(paths))
        return rc

    def _recycle_verified(rbin, paths, failed, lost):
        """Recycle one batch, then look in the Bin to see what really arrived."""
        before = rbin.index_names()
        _recycle_batch(paths)
        for p in paths:                # one bad file can abort a batch: retry singly
            if os.path.lexists(p):
                rc = _recycle_batch([p])
                if os.path.lexists(p):
                    failed[p] = RECYCLE_ERRORS.get(rc) or why_locked(p)
        arrived = rbin.arrivals(before)
        for p in paths:
            # realpath: the Bin stores the real location (short 8.3 names, subst drives)
            if (p not in failed and os.path.normcase(p) not in arrived
                    and os.path.normcase(os.path.realpath(p)) not in arrived):
                lost[p] = "NOT FOUND IN THE RECYCLE BIN - it may have been deleted permanently"

    def recycle_files(files):
        """Send (path, size) pairs to the Recycle Bin.

        Windows deletes a file for good, reporting success, when its path is too long
        or it is bigger than the Bin; one such path destroys the whole batch it is in.
        So those files are refused up front, and every batch is checked afterwards.
        Returns ({path: why it is still there}, {path: why it may be gone for good}).
        """
        failed, lost = {}, {}
        bins, todo = {}, defaultdict(list)
        for p, size in files:
            if not os.path.lexists(p):
                failed[p] = "already gone"
                continue
            if len(p.encode("utf-16-le", "surrogatepass")) // 2 > MAX_RECYCLE_PATH:
                failed[p] = "path too long for the Recycle Bin - left alone"
                continue
            try:
                vol = _volume_of(p)
                if vol not in bins:
                    bins[vol] = RecycleBin(vol)
            except OSError as exc:
                failed[p] = f"could not check the Recycle Bin ({exc.strerror or exc}) - left alone"
                continue
            if bins[vol].refusal:
                failed[p] = bins[vol].refusal + " - left alone"
            else:
                todo[vol].append((p, size))
        for vol, items in todo.items():
            rbin = bins[vol]
            for i in range(0, len(items), 100):
                # an over-full Bin silently drops its oldest items, so never overfill it
                room = rbin.capacity - rbin.used()
                batch = []
                for p, size in items[i:i + 100]:
                    if size > rbin.capacity:
                        failed[p] = "too big for the Recycle Bin - left alone"
                    elif size > room:
                        failed[p] = "not enough room left in the Recycle Bin - empty it and try again"
                    else:
                        room -= size
                        batch.append(p)
                if batch:
                    _recycle_verified(rbin, batch, failed, lost)
                if lost:               # something unexpected: do not risk any more files
                    for p, _ in files:
                        if p not in failed and os.path.lexists(p):
                            failed[p] = "not attempted - stopped because of a Recycle Bin problem"
                    return failed, lost
        return failed, lost

    def bin_contents():
        """(items, bytes) in the current user's Recycle Bin on all drives, or None."""
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(info)
        rc = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        if rc:
            log.debug("SHQueryRecycleBinW(all) returned 0x%X", rc & 0xFFFFFFFF)
            return None
        return info.i64NumItems, info.i64Size

    def empty_bin(volume=None):
        """Permanently empty the Recycle Bin (all drives, or one like 'D:\\\\'). 0 = ok."""
        # no Windows confirmation / progress / sound: the app asks and reports itself
        # call it from a worker thread: on the main thread a test program hung on exit
        com = ctypes.windll.ole32.CoInitializeEx(None, 0x2) >= 0
        try:
            return ctypes.windll.shell32.SHEmptyRecycleBinW(None, volume, 0x1 | 0x2 | 0x4) & 0xFFFFFFFF
        finally:
            if com:
                ctypes.windll.ole32.CoUninitialize()

    HAVE_TRASH = True
else:
    def bin_contents():
        return None

    try:
        from send2trash import send2trash  # optional: pip install send2trash

        def recycle_files(files):
            failed = {}
            for p, _size in files:
                try:
                    send2trash(p)
                except Exception as exc:
                    failed[p] = str(exc) or why_locked(p)
            return failed, {}

        HAVE_TRASH = True
    except ImportError:
        HAVE_TRASH = False


def why_locked(path):
    """Best guess at why a file could not be deleted (for the log / failure list)."""
    if not os.path.lexists(path):
        return "already gone"
    try:
        with open(path, "r+b"):
            pass
    except OSError as exc:
        return exc.strerror or str(exc)    # e.g. 'Permission denied', file in use
    return "Recycle Bin refused it (unknown reason)"


def delete_permanently(path):
    try:
        os.remove(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)   # clear read-only flag and retry
        os.remove(path)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def list_drives():
    if IS_WIN:
        if hasattr(os, "listdrives"):
            drives = os.listdrives()
        else:
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            drives = [f"{c}:\\" for i, c in enumerate(string.ascii_uppercase) if mask >> i & 1]
        out = []
        for d in drives:
            try:
                shutil.disk_usage(d)
                out.append(d)
            except OSError:   # empty card reader / DVD drive
                pass
        return out
    out = ["/", os.path.expanduser("~")]
    for base in ("/Volumes", "/media", "/mnt", f"/media/{os.environ.get('USER', '')}"):
        if os.path.isdir(base):
            out += [os.path.join(base, n) for n in sorted(os.listdir(base))
                    if os.path.isdir(os.path.join(base, n))]
    return list(dict.fromkeys(out))


def describe_space(path):
    try:
        u = shutil.disk_usage(path)
        return f"{human(u.free)} free of {human(u.total)}"
    except OSError:
        return ""


def reveal_in_file_manager(path):
    if IS_WIN:
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
    elif IS_MAC:
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])


def open_file(path):
    if IS_WIN:
        os.startfile(path)
    elif IS_MAC:
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# Programs whose caches get in the way of a clean-up while they are open.
BUSY_PROGRAMS = {
    "chrome.exe": "Google Chrome", "msedge.exe": "Microsoft Edge", "firefox.exe": "Firefox",
    "brave.exe": "Brave", "opera.exe": "Opera", "vivaldi.exe": "Vivaldi",
    "steam.exe": "Steam", "epicgameslauncher.exe": "Epic Games Launcher",
    "upc.exe": "Ubisoft Connect", "ubisoftconnect.exe": "Ubisoft Connect",
    "galaxyclient.exe": "GOG Galaxy", "eadesktop.exe": "EA app", "origin.exe": "Origin",
    "battle.net.exe": "Battle.net", "minecraftlauncher.exe": "Minecraft Launcher",
    "discord.exe": "Discord", "vortex.exe": "Vortex",
}


def running_programs():
    """Names of open browsers and launchers, or None if that could not be checked."""
    if not IS_WIN:
        return None
    try:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
                             errors="replace", timeout=15, check=True,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("cannot list running programs: %s", exc)
        return None
    exes = {line.split('","')[0].strip('"').lower() for line in out.splitlines()}
    return sorted({name for exe, name in BUSY_PROGRAMS.items() if exe in exes})


def close_programs(names, force=False, wait=10):
    """Ask the named BUSY_PROGRAMS to close and wait a little. Returns the names still running.

    Without force this is the same as clicking each window's X, so a program can still ask
    about unsaved work. force ends it at once.
    """
    for exe, name in BUSY_PROGRAMS.items():
        if name not in names:
            continue
        cmd = ["taskkill", "/IM", exe] + (["/F"] if force else [])
        if exe == "steam.exe" and not force:             # closing Steam's window only hides it
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                    cmd = [os.path.normpath(winreg.QueryValueEx(k, "SteamExe")[0]), "-shutdown"]
            except OSError:
                pass
        log.info("%s %s", "forcing to close:" if force else "asking to close:", name)
        try:
            subprocess.run(cmd, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("could not close %s: %s", name, exc)
    end = time.time() + wait
    while True:
        left = [n for n in running_programs() or [] if n in names]
        if not left or time.time() > end:
            log.info("still open after closing: %s", ", ".join(left) or "none")
            return left
        time.sleep(0.5)


def _settings_path():
    return os.path.join(os.path.dirname(os.path.dirname(LOG_FILE)), "settings.json") if LOG_FILE else None


def load_settings():
    try:
        with open(_settings_path() or "", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("cannot read settings: %s", exc)
        return {}


def save_settings(data):
    try:
        with open(_settings_path() or "", "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except OSError as exc:
        log.warning("cannot save settings: %s", exc)


def is_admin():
    if IS_WIN:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0


def bin_shortage(recs):
    """'' if the files fit in the Recycle Bin, else a line per drive saying how much does not."""
    need = defaultdict(int)
    for r in recs:
        need[os.path.splitdrive(r.path)[0].upper()] += r.size
    lines = []
    for drive, size in need.items():
        try:
            rbin = RecycleBin(_volume_of(drive + "\\"))
            room = 0 if rbin.refusal else max(0, rbin.capacity - rbin.used())
        except OSError as exc:
            log.debug("cannot check the Recycle Bin of %s: %s", drive, exc)
            continue                        # recycle_files checks again and leaves such files alone
        if size > room:
            lines.append(f"{drive} {human(size)} ticked, room for {human(room)}")
    return "\n".join(lines)


class Deleter:
    """Deleting for the other tabs, with the same safety checks as 'Files to clean'."""

    @staticmethod
    def fits_bin(files):
        """True if all (path, size) files can go to the Recycle Bin together."""
        if not files or any(len(p.encode("utf-16-le", "surrogatepass")) // 2 > MAX_RECYCLE_PATH
                            for p, _ in files):
            return False
        rbin = RecycleBin(_volume_of(files[0][0]))
        return not rbin.refusal and sum(s for _, s in files) <= rbin.capacity - rbin.used()

    @staticmethod
    def delete(files, to_bin, cancel, progress):
        """Returns [(path, reason)] for files with a problem."""
        if to_bin:
            progress(files[0][0])
            failed, lost = recycle_files(files)
            for p, _ in files:
                if p in failed or p in lost:
                    log.warning("FAILED    %s: %s", p, failed.get(p) or lost[p])
                else:
                    log.info("recycled  %s", p)
            return list(failed.items()) + list(lost.items())
        bad = []
        for p, size in files:
            if cancel.is_set():
                break
            progress(p)
            try:
                if os.path.getsize(p) != size:
                    raise OSError("the file changed, so it was left alone")
                delete_permanently(p)
                log.info("deleted   %s (%s)", p, human(size))
            except OSError as exc:
                bad.append((p, exc.strerror or str(exc)))
                log.warning("FAILED    %s: %s", p, exc)
        return bad


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------
BOX_OFF, BOX_ON, BOX_PART = "☐", "☑", "▣"


class App:
    def __init__(self, root):
        self.root = root
        root.title(APP_NAME + ("" if is_admin() else "  (not administrator - some folders are skipped)"))
        # sizes below are for a 100% display; sc() scales them (e.g. x2.25 at 225%)
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96) if IS_WIN else 1.0

        self.q = queue.Queue()
        self.cancel = threading.Event()
        self.worker = None
        self.results = {k: [] for k in CAT_KEYS}
        self.item_rec = {}       # tree iid -> FileRec
        self.groups = {}         # tree iid of a sub-heading -> (title, [FileRec])
        self.sort_key = "size"
        self.sort_reverse = True

        self.settings = load_settings()
        self.onedrive = []       # [(folder, size, files)] kept on this PC, only shown
        self._build_styles()
        self._build_ui()
        self.refresh_drives()
        self._size_window()
        self.root.after(100, self._poll)

    # ---- layout --------------------------------------------------------
    def sc(self, n):
        return round(n * self.scale)

    def icon(self, button, name, color=icons.BLUE, text=True):
        return icons.put(button, name, self.sc(15), color, text)

    def tab_icon(self, name):
        img = icons.get(name, self.sc(15), gap=self.sc(5))
        return {"image": img, "compound": "left"} if img else {}

    def _size_window(self):
        """Open big enough that every button shows, but never bigger than the screen."""
        root = self.root
        root.update_idletasks()
        max_w = root.winfo_screenwidth() - self.sc(20)
        max_h = root.winfo_screenheight() - self.sc(90)      # title bar + taskbar
        min_w, min_h = min(root.winfo_reqwidth(), max_w), min(root.winfo_reqheight(), max_h)
        w = min(max(self.sc(1200), min_w), max_w)
        h = min(max(self.sc(760), min_h), max_h)
        root.minsize(min_w, min_h)
        # centre it above the taskbar (Windows' own choice can push the bottom off screen)
        x = (root.winfo_screenwidth() - w) // 2
        y = max(0, (max_h - h) // 2)
        root.geometry(f"{w}x{h}+{x}+{y}")

    def _build_styles(self):
        style = ttk.Style()
        if IS_WIN and "vista" in style.theme_names():
            style.theme_use("vista")
        f = tkfont.nametofont("TkDefaultFont")
        style.configure("Treeview", rowheight=f.metrics("linespace") + 6)
        self.bold = f.copy()
        self.bold.configure(weight="bold")
        self.huge = f.copy()
        self.huge.configure(size=22, weight="bold")
        style.configure("Big.TButton", padding=(12, 4))

    def _build_ui(self):
        pad = dict(padx=6, pady=4)

        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)
        ttk.Label(top, text="Drive or folder:").pack(side="left")
        self.path_var = tk.StringVar()
        self.path_box = ttk.Combobox(top, textvariable=self.path_var, width=50)
        self.path_box.pack(side="left", padx=4)
        self.path_box.bind("<<ComboboxSelected>>", lambda e: self._update_space())
        self.path_box.bind("<FocusOut>", lambda e: self._update_space())
        self.icon(ttk.Button(top, text="Browse...", command=self.browse), "browse").pack(side="left")
        self.icon(ttk.Button(top, text="↻", width=3, command=self.refresh_drives), "refresh",
                  text=False).pack(side="left", padx=2)
        self.scan_btn = self.icon(ttk.Button(top, text="Scan", style="Big.TButton", command=self.start_scan), "scan")
        self.scan_btn.pack(side="left", padx=(12, 2))
        self.cancel_btn = self.icon(ttk.Button(top, text="Stop", command=self.stop, state="disabled"), "stop", "#c42b1c")
        self.cancel_btn.pack(side="left")
        self.space_var = tk.StringVar()
        ttk.Label(top, textvariable=self.space_var).pack(side="left", padx=12)
        self.bin_var = tk.StringVar()
        if IS_WIN:
            self.bin_btn = self.icon(ttk.Button(top, text="Empty...", command=self.empty_recycle_bin), "bin")
            self.bin_btn.pack(side="right")
            ttk.Label(top, textvariable=self.bin_var).pack(side="right", padx=6)

        banner = ttk.Frame(self.root)
        banner.pack(fill="x", padx=6, pady=(10, 2))
        self.headline_var = tk.StringVar(value="Choose a drive and press Scan")
        self.subline_var = tk.StringVar(value="")
        ttk.Label(banner, textvariable=self.headline_var, font=self.huge).pack()
        ttk.Label(banner, textvariable=self.subline_var).pack()

        opts = ttk.LabelFrame(self.root, text="What to look for")
        opts.pack(fill="x", **pad)
        self.large_mb = tk.IntVar(value=500)
        self.old_days = tk.IntVar(value=730)
        self.old_min_mb = tk.IntVar(value=50)
        self.find_dupes = tk.BooleanVar(value=True)
        self.dupe_min_mb = tk.IntVar(value=1)

        def spin(parent, var, lo, hi, inc, width=7):
            return ttk.Spinbox(parent, from_=lo, to=hi, increment=inc, textvariable=var, width=width)

        ttk.Label(opts, text="Large file ≥").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        spin(opts, self.large_mb, 10, 1_000_000, 100).grid(row=0, column=1)
        ttk.Label(opts, text="MB").grid(row=0, column=2, sticky="w", padx=(2, 20))
        ttk.Label(opts, text="Old file: unchanged for").grid(row=0, column=3, sticky="w")
        spin(opts, self.old_days, 30, 36500, 30).grid(row=0, column=4, padx=2)
        ttk.Label(opts, text="days and ≥").grid(row=0, column=5)
        spin(opts, self.old_min_mb, 0, 1_000_000, 10).grid(row=0, column=6, padx=2)
        ttk.Label(opts, text="MB").grid(row=0, column=7, sticky="w", padx=(2, 20))
        ttk.Checkbutton(opts, text="Find duplicates ≥", variable=self.find_dupes).grid(row=0, column=8)
        spin(opts, self.dupe_min_mb, 0, 1_000_000, 1).grid(row=0, column=9, padx=2)
        ttk.Label(opts, text="MB  (slower)").grid(row=0, column=10, sticky="w")

        # tree
        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill="both", expand=True, **pad)
        mid = ttk.Frame(self.tabs, padding=self.sc(4))
        self.tabs.add(mid, text="Files to clean", **self.tab_icon("clean"))
        if IS_WIN:
            self.apps_tab = space_view.AppsTab(self.tabs, self, human, reveal_in_file_manager)
            self.tabs.add(self.apps_tab, text="Apps & games", **self.tab_icon("apps"))
            self.report_tab = space_report.ReportTab(self.tabs, self, human, reveal_in_file_manager, is_admin,
                                                     Deleter)
            self.tabs.add(self.report_tab, text="Where is my space?", **self.tab_icon("chart"))
        self.space_tab = space_view.SpaceTab(self.tabs, self, human, reveal_in_file_manager)
        self.tabs.add(self.space_tab, text="All folders by size", **self.tab_icon("folders"))
        cols = ("count", "size", "modified", "folder", "note")
        self.tree = ttk.Treeview(mid, columns=cols, selectmode="extended")
        self.tree.heading("#0", text="Name", command=lambda: self.sort_by("name"))
        self.tree.heading("count", text="Files")
        self.tree.column("count", width=self.sc(70), anchor="e", stretch=False)
        self.tree.heading("size", text="Size ▼", command=lambda: self.sort_by("size"))
        self.tree.heading("modified", text="Modified", command=lambda: self.sort_by("mtime"))
        self.tree.heading("folder", text="Folder", command=lambda: self.sort_by("folder"))
        self.tree.heading("note", text="Kept copy (newest)")
        self.tree.column("#0", width=self.sc(330), minwidth=self.sc(150))
        self.tree.column("size", width=self.sc(90), anchor="e", stretch=False)
        self.tree.column("modified", width=self.sc(95), anchor="center", stretch=False)
        self.tree.column("folder", width=self.sc(430))
        self.tree.column("note", width=self.sc(200))
        ys = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        xs = ttk.Scrollbar(mid, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        mid.rowconfigure(0, weight=1)
        mid.columnconfigure(0, weight=1)
        self.tree.tag_configure("cat", font=self.bold)
        self.tree.tag_configure("Safe", foreground="#1a7f37")
        self.tree.tag_configure("Review", foreground="#9a6700")
        self.tree.tag_configure("Careful", foreground="#cf222e")
        self.tree.tag_configure("Dangerous", foreground="#ffffff", background="#a40e26")
        self.tree.tag_configure("info", foreground=icons.BLUE)
        self.tree.tag_configure("more", foreground="#666666")

        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<space>", self._on_space)
        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-3>", self._on_right_click)
        if IS_MAC:
            self.tree.bind("<Button-2>", self._on_right_click)

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Show in folder", command=lambda: self._ctx(reveal_in_file_manager))
        self.menu.add_command(label="Open file", command=lambda: self._ctx(open_file))
        self.menu.add_command(label="Copy path", command=lambda: self._ctx(self._copy))
        self.menu.add_separator()
        self.menu.add_command(label="Tick", command=lambda: self._set_selected(True))
        self.menu.add_command(label="Untick", command=lambda: self._set_selected(False))

        self.desc_var = tk.StringVar(value="Pick a drive and press Scan. Tick files (click the box or press "
                                           "Space) then press 'Clean ticked files'. "
                                           "Double-click a file to show it in Explorer, right-click for more.")
        ttk.Label(self.root, textvariable=self.desc_var, wraplength=self.sc(1150), justify="left").pack(fill="x", **pad)

        bottom = ttk.Frame(self.root)
        bottom.pack(fill="x", **pad)
        self.icon(ttk.Button(bottom, text="Tick all 'Safe' categories", command=self.tick_safe),
                  "tick", "#1a7f37").pack(side="left")
        self.icon(ttk.Button(bottom, text="Untick all", command=self.untick_all), "untick").pack(side="left", padx=4)
        self.icon(ttk.Button(bottom, text="Open log", command=self.open_log), "log").pack(side="left", padx=(12, 0))
        self.icon(ttk.Button(bottom, text="Tips", command=self.show_tips), "tips").pack(side="left", padx=(4, 0))
        self.detailed_log = tk.BooleanVar(value=True)
        ttk.Checkbutton(bottom, text="Detailed log", variable=self.detailed_log,
                        command=self._set_log_level).pack(side="left", padx=4)
        self.sel_var = tk.StringVar(value="Nothing ticked")
        ttk.Label(bottom, textvariable=self.sel_var, font=self.bold).pack(side="left", padx=12)

        self.delete_btn = self.icon(ttk.Button(bottom, text="Clean ticked files", style="Big.TButton",
                                               command=self.delete_checked, state="disabled"), "clean")
        self.delete_btn.pack(side="right")
        self.mode = tk.StringVar(value="trash" if HAVE_TRASH else "permanent")
        ttk.Radiobutton(bottom, text="Delete permanently", value="permanent",
                        variable=self.mode).pack(side="right", padx=6)
        rb = ttk.Radiobutton(bottom, text="Move to Recycle Bin" if IS_WIN else "Move to Trash",
                             value="trash", variable=self.mode)
        rb.pack(side="right")
        if not HAVE_TRASH:
            rb.configure(state="disabled")

        self.status_var = tk.StringVar(value="Ready")
        status = ttk.Frame(self.root, relief="sunken")
        status.pack(fill="x", side="bottom")
        ttk.Label(status, textvariable=self.status_var).pack(side="left", padx=6)

    # ---- drive selection ----------------------------------------------
    def refresh_drives(self):
        drives = list_drives()
        self.path_box["values"] = drives
        if not self.path_var.get() and drives:
            self.path_var.set(drives[0])
        self._update_space()

    def browse(self):
        d = filedialog.askdirectory(initialdir=self.path_var.get() or None, title="Choose a drive or folder")
        if d:
            self.path_var.set(os.path.normpath(d))
            self._update_space()

    def _update_space(self):
        p = self.path_var.get().strip()
        self.space_var.set(describe_space(p) if p and os.path.isdir(p) else "")
        self._update_bin()

    def _update_bin(self):
        if not IS_WIN:
            return
        c = bin_contents()
        self.bin_var.set("Recycle Bin: " + ("unknown" if c is None else human(c[1]) if c[0] else "empty"))
        busy = str(self.cancel_btn["state"]) == "normal"
        self.bin_btn.configure(state="disabled" if busy or (c is not None and not c[0]) else "normal")

    def empty_recycle_bin(self):
        c = bin_contents()
        what = f"{c[0]:,} items ({human(c[1])})" if c else "everything"
        if not messagebox.askyesno(
                APP_NAME, f"Permanently delete {what} in the Recycle Bin, on all drives?\n\n"
                "This includes anything you put there yourself, not only files from this program. "
                "It cannot be undone.\n\nIf you cleaned files recently, use your PC for a day "
                "first to make sure nothing is missing.", icon="warning", default="no"):
            log.info("emptying the Recycle Bin cancelled at confirmation")
            return
        self._busy(True)
        self.cancel_btn.configure(state="disabled")      # emptying cannot be stopped
        self.bin_btn.configure(state="disabled")
        self.status_var.set("Emptying the Recycle Bin...")
        log.info("emptying the Recycle Bin: %s", what)

        def work():
            rc = None
            try:
                rc = empty_bin()
            except Exception:
                log.exception("emptying the Recycle Bin crashed")
            self.q.put(("binemptied", c, rc))
        threading.Thread(target=work, daemon=True).start()

    def _bin_emptied(self, before, rc):
        self._busy(False)
        self._update_space()
        after = bin_contents()
        log.info("Recycle Bin emptied: result %s, before %s, after %s",
                 "crash" if rc is None else hex(rc), before, after)
        if after and after[0]:
            self.status_var.set(f"{after[0]:,} items could not be removed from the Recycle Bin.")
        elif rc or rc is None:
            self.status_var.set("The Recycle Bin could not be emptied. Details are in the log.")
        else:
            self.status_var.set("Recycle Bin emptied" + (f": {human(before[1])} freed." if before else ".")
                                + f"  Drive now: {self.space_var.get()}")

    # ---- scanning ------------------------------------------------------
    def _read_opts(self):
        try:
            return dict(large_mb=max(1, int(self.large_mb.get())),
                        old_days=max(1, int(self.old_days.get())),
                        old_min_mb=max(0, int(self.old_min_mb.get())),
                        find_dupes=bool(self.find_dupes.get()),
                        dupe_min_mb=max(0, int(self.dupe_min_mb.get())))
        except (tk.TclError, ValueError):
            messagebox.showerror(APP_NAME, "Please enter whole numbers in the options.")
            return None

    def start_scan(self):
        path = self.path_var.get().strip()
        if not os.path.isdir(path):
            messagebox.showerror(APP_NAME, f"'{path}' is not a folder or drive.")
            return
        opts = self._read_opts()
        if opts is None:
            return
        if not self.settings.get("hide_tips") and not self.show_tips(before_scan=True):
            return
        self.results = {k: [] for k in CAT_KEYS}
        self._populate()
        self.cancel.clear()
        self._busy(True)
        self.scan_started = time.time()
        self.status_var.set(f"Scanning {path} ...")
        self.headline_var.set("Scanning...")
        self.subline_var.set("")
        self.tabs.select(0)
        self.worker = threading.Thread(target=Scanner(path, opts, self.q, self.cancel).run, daemon=True)
        self.worker.start()

    def show_welcome(self):
        """First window: says what the app does and lets the user pick where to start."""
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title("Welcome")
        win.transient(self.root)
        win.resizable(False, False)
        body = ttk.Frame(win, padding=self.sc(18))
        body.pack(fill="both", expand=True)
        head = ttk.Frame(body)
        head.pack(fill="x", pady=(0, self.sc(10)))
        logo = icons.app_icon(self.sc(48))
        if logo:
            ttk.Label(head, image=logo).pack(side="left", padx=(0, self.sc(12)))
        title = tkfont.nametofont("TkDefaultFont").copy()
        title.configure(size=16, weight="bold")
        win.title_font = title                   # Tk forgets fonts nobody holds on to
        words = ttk.Frame(head)
        words.pack(side="left", fill="x")
        ttk.Label(words, text=f"Welcome to {APP_NAME}", font=title).pack(anchor="w")
        ttk.Label(words, text="Find out what fills your drives, and clean up what you don't need.").pack(anchor="w")
        hide = tk.BooleanVar(value=bool(self.settings.get("hide_welcome")))

        def done(tab=None):
            if bool(hide.get()) != bool(self.settings.get("hide_welcome")):
                self.settings["hide_welcome"] = bool(hide.get())
                save_settings(self.settings)
            win.destroy()
            if tab is not None:
                self.tabs.select(tab)
        choices = [("clean", "Find files to clean", "Junk, duplicates, leftovers and big files, sorted by how safe they are.", mid)
                   for mid in self.tabs.tabs()[:1]]
        if IS_WIN:
            choices += [("chart", "See where my space went", "Explains everything on a drive, also what Windows does "
                         "not show you.", self.report_tab),
                        ("apps", "See my apps and games", "Sizes of everything installed. Uninstall what you don't use.",
                         self.apps_tab)]
        choices.append(("folders", "See all folders by size", "Every folder on a drive, biggest first.", self.space_tab))
        first = None
        for name, label, text, tab in choices:
            row = ttk.Frame(body)
            row.pack(fill="x", pady=self.sc(4))
            b = ttk.Button(row, text="  " + label, width=26, command=lambda t=tab: done(t))
            icons.put(b, name, self.sc(20)).pack(side="left", ipady=self.sc(4))
            ttk.Label(row, text=text, wraplength=self.sc(330), justify="left").pack(side="left", padx=self.sc(12))
            first = first or b
        ttk.Label(body, text="Nothing is ever deleted until you tick it and confirm.", font=self.bold,
                  foreground="#1a7f37").pack(anchor="w", pady=(self.sc(12), 0))
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(self.sc(12), 0))
        ttk.Checkbutton(row, text="Don't show this when the app starts", variable=hide).pack(side="left")
        ttk.Button(row, text="Close", command=done).pack(side="right")
        win.bind("<Escape>", lambda e: done())
        win.protocol("WM_DELETE_WINDOW", done)
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_reqheight()) // 3
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        win.deiconify()
        win.grab_set()
        first.focus_set()
        self.root.wait_window(win)

    def show_tips(self, before_scan=False):
        """'Before you scan' window. Returns True if the user chose to go ahead."""
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title("Before you scan" if before_scan else "Tips")
        win.transient(self.root)
        win.resizable(False, False)
        body = ttk.Frame(win, padding=self.sc(14))
        body.pack(fill="both", expand=True)
        wrap = self.sc(560)

        def section(title, text="", var=None):
            ttk.Label(body, text=title, font=self.bold).pack(anchor="w", pady=(self.sc(8), 0))
            lab = ttk.Label(body, wraplength=wrap, justify="left")
            lab.configure(**({"textvariable": var} if var else {"text": text}))
            lab.pack(anchor="w")
            return lab

        open_var = tk.StringVar()
        open_lab = section("1. Close your browsers and game launchers", var=open_var)

        def check():
            names = running_programs()
            if names:
                open_var.set("Open now: " + ", ".join(names) + ".\nSave your work and close them. Some keep "
                             "running as an icon near the clock: right-click it and choose Exit or Quit.")
            elif names is None:
                open_var.set("Their files cannot be deleted while they are open.")
            else:
                open_var.set("None of the usual ones are open.")
            open_lab.configure(foreground="#cf222e" if names else "#1a7f37" if names == [] else "")
            log.info("open programs: %s", "unknown" if names is None else ", ".join(names) or "none")
            found[:] = names or []
            check_btn.configure(state="normal")
            close_btn.configure(state="normal" if found else "disabled")

        def close(names, force):
            check_btn.configure(state="disabled")
            close_btn.configure(state="disabled")
            open_var.set("Closing " + ", ".join(names) + "...\nIf one of them asks you something, answer it.")

            def work():
                try:
                    left = close_programs(names, force)
                except Exception:
                    log.exception("closing programs crashed")
                    left = names
                self.q.put(("call", lambda: closed(left, force)))
            threading.Thread(target=work, daemon=True).start()

        def closed(left, forced):
            if not win.winfo_exists():
                return
            check()
            if not left:
                return
            if forced:
                messagebox.showinfo(APP_NAME, "Could not close: " + ", ".join(left) + ".\n\nIt may be running as "
                                    "administrator. Please close it yourself.", parent=win)
            elif messagebox.askyesno(
                    APP_NAME, "Still running: " + ", ".join(left) + ".\n\nIt may be waiting for an answer from you, or "
                    "running in the background near the clock.\n\nForce it to close? Anything not saved in it will be "
                    "lost.", icon="warning", default="no", parent=win):
                close(left, True)

        def ask_close():
            names = list(found)
            if names and messagebox.askyesno(
                    APP_NAME, "Close these programs now?\n\n" + "\n".join(names) + "\n\nSave your work first. Games and "
                    "downloads running in a launcher may stop too.", parent=win):
                close(names, False)

        found = []
        btns = ttk.Frame(body)
        btns.pack(anchor="w", pady=(self.sc(4), 0))
        check_btn = ttk.Button(btns, text="Check again", command=check)
        check_btn.pack(side="left")
        close_btn = ttk.Button(btns, text="Close them for me", command=ask_close, state="disabled")
        close_btn.pack(side="left", padx=self.sc(6))
        if not IS_WIN:
            close_btn.pack_forget()
        section("2. Scanning does not delete anything",
                "It only makes a list. Nothing is removed until you tick files, press 'Clean ticked "
                "files' and confirm. A whole drive can take a few minutes.")
        section("3. What the labels mean",
                "Safe: junk that programs normally recreate. Still worth a quick look.\n"
                "Review: probably not needed, but check the list first.\n"
                "Careful: may be files you want. Check each one.\n"
                "Dangerous: antivirus files. Leave them alone.\n"
                "OneDrive: only shown, never deleted here, because that would delete the files from the cloud "
                "and your other devices too.")
        section("4. Start small",
                "Clean one category at a time, then use your PC for a day. Files go to the Recycle Bin "
                "(unless you pick 'Delete permanently'), so you can restore them. The space is only "
                "freed when you empty it.")
        if IS_WIN and not is_admin():
            section("5. Administrator is optional",
                    "Only needed for Windows' own leftovers. To use it, close this program, right-click "
                    "'Chosti Disk Cleanup.bat' and choose 'Run as administrator'.")

        hide = tk.BooleanVar(value=bool(self.settings.get("hide_tips")))
        result = []

        def finish(go):
            if bool(hide.get()) != bool(self.settings.get("hide_tips")) and (go or not before_scan):
                self.settings["hide_tips"] = bool(hide.get())
                save_settings(self.settings)
            if go:
                result.append(True)
            win.destroy()

        row = ttk.Frame(body)
        row.pack(fill="x", pady=(self.sc(14), 0))
        ttk.Checkbutton(row, text="Don't show this before each scan", variable=hide).pack(side="left")
        if before_scan:
            ttk.Button(row, text="Cancel", command=lambda: finish(False)).pack(side="right")
            main = ttk.Button(row, text="Start scan", style="Big.TButton", command=lambda: finish(True))
        else:
            main = ttk.Button(row, text="Close", command=lambda: finish(False))
            ttk.Button(row, text="Welcome window", command=lambda: (finish(False), self.show_welcome())).pack(
                side="right")
        main.pack(side="right", padx=self.sc(6))
        win.bind("<Return>", lambda e: main.invoke())
        win.bind("<Escape>", lambda e: finish(False))
        win.protocol("WM_DELETE_WINDOW", lambda: finish(False))

        check()
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_reqheight()) // 3
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        win.deiconify()
        win.grab_set()
        main.focus_set()
        self.root.wait_window(win)
        return bool(result)

    def stop(self):
        self.cancel.set()
        self.status_var.set("Stopping...")

    def _busy(self, busy):
        self.scan_btn.configure(state="disabled" if busy else "normal")
        self.cancel_btn.configure(state="normal" if busy else "disabled")
        self.delete_btn.configure(state="disabled" if busy or not self._any_checked() else "normal")
        self.root.configure(cursor="watch" if busy else "")
        self._update_bin()

    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "progress":
                    _, n, b, d = msg
                    self.status_var.set(f"Scanned {n:,} files ({human(b)})   {d}")
                elif kind == "phase":
                    self.status_var.set(msg[1])
                elif kind == "onedrive":
                    self.onedrive = msg[1]
                elif kind == "done":
                    _, self.results, n, b, errs = msg
                    self._busy(False)
                    self._populate()
                    self._update_headline()
                    total = sum(r.size for k, lst in self.results.items() if k != "security" for r in lst)
                    secs = time.time() - self.scan_started
                    self.status_var.set(
                        f"Done in {secs:.0f}s: scanned {n:,} files ({human(b)}). "
                        f"Suggestions total {human(total)}."
                        + (f"  {errs:,} folders/files could not be read (permissions)." if errs else ""))
                elif kind == "cancelled":
                    self._busy(False)
                    self.status_var.set("Scan stopped.")
                elif kind == "error":
                    log.error("shown to user: %s", msg[1])
                    self._busy(False)
                    self.status_var.set("Error")
                    messagebox.showerror(APP_NAME, msg[1])
                elif kind == "call":           # results from the other tabs
                    msg[1]()
                elif kind == "binemptied":
                    self._bin_emptied(*msg[1:])
                elif kind == "deleted":
                    self._after_delete(*msg[1:])
                elif kind == "delprogress":
                    self.status_var.set(f"Deleting... {msg[1]:,} / {msg[2]:,}")
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    # ---- tree content --------------------------------------------------
    def _sorted(self, lst):
        k = self.sort_key
        if k == "size":
            key = lambda r: r.size
        elif k == "mtime":
            key = lambda r: r.mtime
        elif k == "name":
            key = lambda r: os.path.basename(r.path).lower()
        else:
            key = lambda r: r.path.lower()
        return sorted(lst, key=key, reverse=self.sort_reverse)

    def sort_by(self, key):
        if self.sort_key == key:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_key = key
            self.sort_reverse = key in ("size", "mtime")
        arrow = " ▼" if self.sort_reverse else " ▲"
        names = {"#0": ("name", "Name"), "size": ("size", "Size"),
                 "modified": ("mtime", "Modified"), "folder": ("folder", "Folder")}
        for col, (k, label) in names.items():
            self.tree.heading(col, text=label + (arrow if k == key else ""))
        self._populate()

    def _populate(self):
        open_cats = {iid for iid in self.tree.get_children() if self.tree.item(iid, "open")}
        open_groups = {title for iid, (title, _) in self.groups.items() if self.tree.item(iid, "open")}
        self.tree.delete(*self.tree.get_children())
        self.item_rec.clear()
        self.groups.clear()
        totals = {k: sum(r.size for r in self.results.get(k, [])) for k in CAT_KEYS}
        # colours stay together; the biggest category comes first within each colour
        for key, label, risk, _ in sorted(CATEGORIES, key=lambda c: (RISKS.index(c[2]), -totals[c[0]])):
            recs = self.results.get(key, [])
            if not recs:
                continue
            cid = "cat:" + key
            total = totals[key]
            self.tree.insert("", "end", iid=cid, text="", open=cid in open_cats,
                             values=(f"{len(recs):,}", human(total), "", f"{risk} — click ▸ to see the files", ""),
                             tags=("cat", risk), image=self.row_icon(key, RISK_COLORS[risk]))
            shown = self._sorted(recs)
            if any(r.group for r in recs):
                self._populate_groups(key, cid, shown, open_groups)
                self._refresh_cat(key)
                continue
            for i, r in enumerate(shown[:MAX_ROWS_PER_CATEGORY]):
                iid = f"f:{key}:{i}"
                self.item_rec[iid] = r
                self.tree.insert(cid, "end", iid=iid,
                                 text=f"{BOX_ON if r.checked else BOX_OFF}  {os.path.basename(r.path)}",
                                 values=("", human(r.size), time.strftime("%Y-%m-%d", time.localtime(r.mtime)),
                                         os.path.dirname(r.path), r.note))
            rest = shown[MAX_ROWS_PER_CATEGORY:]
            if rest:
                self.tree.insert(cid, "end", iid="more:" + key, text="",
                                 values=(f"{len(rest):,}", human(sum(r.size for r in rest)), "", "", ""), tags=("more",))
            self._refresh_cat(key)
        for i, (folder, size, n) in enumerate(self.onedrive):
            self.tree.insert("", "end", iid=f"info:onedrive:{i}", tags=("cat", "info"), image=self.row_icon("info", icons.BLUE),
                             text="OneDrive files on this PC",
                             values=(f"{n:,}", human(size), "", "Not deletable here — " + folder, ""))
        self._update_selection_label()

    def row_icon(self, name, color):
        return icons.get(name, self.sc(15), color, self.sc(6))

    def _populate_groups(self, key, cid, shown, open_groups):
        """Files under sub-headings, each with its own tick box. Biggest group first."""
        by_title = defaultdict(list)
        for r in shown:
            by_title[r.group].append(r)
        n = 0
        for j, (title, recs) in enumerate(sorted(by_title.items(), key=lambda t: -sum(r.size for r in t[1]))):
            gid = f"g:{key}:{j}"
            self.groups[gid] = (title, recs)
            folder = os.path.commonpath([os.path.dirname(r.path) for r in recs])
            if os.path.dirname(folder) == folder or folder.lower().endswith("\\appdata"):
                folder = "(several folders)"
            self.tree.insert(cid, "end", iid=gid, text="", open=title in open_groups,
                             values=(f"{len(recs):,}", human(sum(r.size for r in recs)), "", folder, ""))
            for r in recs[:MAX_ROWS_PER_CATEGORY // 3]:
                iid = f"f:{key}:{n}"
                n += 1
                self.item_rec[iid] = r
                self.tree.insert(gid, "end", iid=iid,
                                 text=f"{BOX_ON if r.checked else BOX_OFF}  {os.path.basename(r.path)}",
                                 values=("", human(r.size), time.strftime("%Y-%m-%d", time.localtime(r.mtime)),
                                         os.path.dirname(r.path), r.note))
            rest = len(recs) - MAX_ROWS_PER_CATEGORY // 3
            if rest > 0:
                self.tree.insert(gid, "end", iid=f"info:{key}:{j}", tags=("more",),
                                 text=f"… {rest:,} more files (tick the group above to include them)")

    def _update_headline(self):
        junk = sum(r.size for k in SAFE_CATS for r in self.results.get(k, []))
        review = sum(r.size for k in CAT_KEYS if k not in SAFE_CATS + ("security",) for r in self.results.get(k, []))
        self.headline_var.set(f"{human(junk)} of junk files found")
        self.subline_var.set(f"plus {human(review)} of other files to review"
                             f"   •   {self.space_var.get()}")

    def _cat_recs(self, key, hidden_only=False):
        recs = self.results.get(key, [])
        if hidden_only:
            shown = {id(r) for iid, r in self.item_rec.items() if iid.startswith(f"f:{key}:")}
            return [r for r in recs if id(r) not in shown]
        return recs

    def _box(self, recs):
        n = sum(1 for r in recs if r.checked)
        return BOX_OFF if n == 0 else BOX_ON if n == len(recs) else BOX_PART

    def _refresh_cat(self, key):
        cid = "cat:" + key
        if not self.tree.exists(cid):
            return
        _, label, risk, _ = CAT_INFO[key]
        self.tree.item(cid, text=f"{self._box(self._cat_recs(key))}  {label}")
        for gid, (title, recs) in self.groups.items():
            if gid.startswith(f"g:{key}:"):
                self.tree.item(gid, text=f"{self._box(recs)}  {title}")
        mid = "more:" + key
        if self.tree.exists(mid):
            hidden = self._cat_recs(key, hidden_only=True)
            self.tree.item(mid, text=f"{self._box(hidden)}  … {len(hidden):,} more smaller files")

    def _refresh_file(self, iid):
        r = self.item_rec[iid]
        self.tree.item(iid, text=f"{BOX_ON if r.checked else BOX_OFF}  {os.path.basename(r.path)}")

    # ---- ticking -------------------------------------------------------
    def _toggle(self, iid, value=None):
        """Toggle a row (file, 'more' row or category). Returns category key."""
        if iid.startswith("f:"):
            r = self.item_rec[iid]
            r.checked = (not r.checked) if value is None else value
            self._refresh_file(iid)
            return iid.split(":")[1]
        if iid.startswith("more:"):
            key = iid[5:]
            recs = self._cat_recs(key, hidden_only=True)
        elif iid.startswith("g:"):
            key = iid.split(":")[1]
            recs = self.groups[iid][1]
        else:
            key = iid[4:]
            recs = self._cat_recs(key)
        if value is None:
            value = not all(r.checked for r in recs)
        for r in recs:
            r.checked = value
        for child in self.item_rec:
            if child.startswith(f"f:{key}:"):
                self._refresh_file(child)
        return key

    def _after_toggle(self, keys):
        for k in set(keys):
            self._refresh_cat(k)
        self._update_selection_label()

    def _on_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "tree":
            return
        if "text" not in self.tree.identify_element(event.x, event.y):
            return   # expand/collapse arrow or the empty space around it
        iid = self.tree.identify_row(event.y)
        if not iid or iid.startswith("info:"):
            return
        # only toggle when the click is on the check box glyph (start of the text)
        x0 = event.x
        while x0 > 0 and "text" in self.tree.identify_element(x0 - 1, event.y):
            x0 -= 1
        font = self.bold if iid.startswith("cat:") else tkfont.nametofont("TkDefaultFont")
        if event.x - x0 <= font.measure(BOX_ON + " "):
            self._after_toggle([self._toggle(iid)])

    def _on_space(self, _event):
        sel = [i for i in self.tree.selection() if not i.startswith("info:")]
        if not sel:
            return "break"
        # if everything selected is ticked -> untick, else tick
        target = not all(self._is_checked(i) for i in sel)
        self._after_toggle([self._toggle(i, target) for i in sel])
        return "break"

    def _is_checked(self, iid):
        if iid.startswith("f:"):
            return self.item_rec[iid].checked
        if iid.startswith("g:"):
            return all(r.checked for r in self.groups[iid][1])
        key = iid.split(":", 1)[1]
        return all(r.checked for r in self._cat_recs(key, hidden_only=iid.startswith("more:")))

    def _set_selected(self, value):
        sel = [i for i in self.tree.selection() if not i.startswith("info:")]
        self._after_toggle([self._toggle(i, value) for i in sel])

    def tick_safe(self):
        self._after_toggle([self._toggle("cat:" + k, True) for k in SAFE_CATS if self.results.get(k)])

    def untick_all(self):
        self._after_toggle([self._toggle("cat:" + k, False) for k in CAT_KEYS if self.results.get(k)])

    def _checked(self):
        return [r for k in CAT_KEYS for r in self.results.get(k, []) if r.checked]

    def _any_checked(self):
        return any(r.checked for lst in self.results.values() for r in lst)

    def _update_selection_label(self):
        recs = self._checked()
        if recs:
            self.sel_var.set(f"Ticked: {len(recs):,} files, {human(sum(r.size for r in recs))}")
        else:
            self.sel_var.set("Nothing ticked")
        busy = self.worker is not None and self.worker.is_alive()
        self.delete_btn.configure(state="normal" if recs and not busy else "disabled")

    # ---- other tree events ---------------------------------------------
    def _on_select(self, _event):
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        key = iid.split(":")[1]
        if key == "onedrive":
            self.desc_var.set(ONEDRIVE_TEXT)
            return
        _, label, risk, desc = CAT_INFO[key]
        text = f"{label}  [{risk}]: {desc}"
        if iid in self.item_rec:
            text = self.item_rec[iid].path + "\n" + text
        self.desc_var.set(text)

    def _on_double(self, event):
        iid = self.tree.identify_row(event.y)
        if iid.startswith("info:onedrive:"):
            open_file(self.onedrive[int(iid.split(":")[2])][0])
            return "break"
        if iid in self.item_rec:
            try:
                reveal_in_file_manager(self.item_rec[iid].path)
            except OSError as exc:
                messagebox.showerror(APP_NAME, str(exc))
            return "break"

    def _on_right_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        self.ctx_iid = iid
        state = "normal" if iid in self.item_rec else "disabled"
        for idx in (0, 1, 2):
            self.menu.entryconfigure(idx, state=state)
        self.menu.tk_popup(event.x_root, event.y_root)

    def _ctx(self, fn):
        r = self.item_rec.get(getattr(self, "ctx_iid", ""))
        if r:
            try:
                fn(r.path)
            except OSError as exc:
                messagebox.showerror(APP_NAME, str(exc))

    def _copy(self, path):
        self.root.clipboard_clear()
        self.root.clipboard_append(path)

    # ---- deleting ------------------------------------------------------
    def delete_checked(self):
        recs = self._checked()
        if not recs:
            return
        total = sum(r.size for r in recs)
        careful = sum(1 for r in recs if CAT_INFO[r.cat][2] != "Safe")
        permanent = self.mode.get() == "permanent"
        if not permanent and IS_WIN:
            short = bin_shortage(recs)
            if short:
                if not messagebox.askyesno(
                        APP_NAME, f"These files do not fit in the Recycle Bin:\n\n{short}\n\nDelete ALL {len(recs):,} ticked files "
                        f"({human(total)}) PERMANENTLY instead? They cannot be recovered.\n\nPress No to go back. You can then "
                        "tick fewer files.", icon="warning", default="no"):
                    log.info("delete of %d files cancelled: they do not fit in the Recycle Bin", len(recs))
                    return
                permanent = True
        msg = f"Delete {len(recs):,} files ({human(total)})?\n\n"
        msg += ("They will be DELETED PERMANENTLY and cannot be recovered."
                if permanent else
                "They will be moved to the Recycle Bin. Empty the Recycle Bin afterwards "
                "to actually free the space. Files that cannot go to the Recycle Bin (too big, "
                "or path too long) are left alone and listed afterwards.")
        if careful:
            msg += (f"\n\n{careful:,} of them are in 'Review' or 'Careful' categories "
                    "(not necessarily junk). Make sure you checked them.")
        danger = sum(1 for r in recs if CAT_INFO[r.cat][2] == "Dangerous")
        if danger:
            msg = (f"STOP: {danger:,} of the ticked files belong to Windows Defender, your antivirus. "
                   "Deleting them can break your protection against viruses. Press No and untick "
                   "'Windows Defender files' unless you are certain.\n\n" + msg)
        for key, text in (("clipchamp", "belong to your Clipchamp videos and projects. Deleting them can break those "
                                        "projects; it is better to delete projects inside Clipchamp"),
                          ("leftapps", "belong to apps that seem to be removed. That is a guess, and some may hold "
                                       "saved games"),
                          ("edgedata", "belong to Microsoft Edge. You may be signed out of websites or lose extension "
                                       "settings"),
                          ("keepinst", "are installers of programs you still have. You may need them to repair or "
                                       "uninstall those programs")):
            n = sum(1 for r in recs if r.cat == key)
            if n:
                msg = f"CAREFUL: {n:,} of the ticked files {text}.\n\n" + msg
        still_open = running_programs()
        if still_open:
            msg += ("\n\nStill open: " + ", ".join(still_open) + ". Close them first, or their "
                    "files may be skipped. (Press No, then Tips: it can close them for you.)")
        if not messagebox.askyesno(APP_NAME, msg, icon="warning"):
            log.info("delete of %d files cancelled at confirmation", len(recs))
            return
        self._busy(True)
        self.status_var.set("Deleting...")
        threading.Thread(target=self._delete_worker, args=(recs, permanent), daemon=True).start()

    def _delete_worker(self, recs, permanent):
        failed = []
        mode = "permanent" if permanent or not HAVE_TRASH else "recycle bin"
        log.info("deleting %d files (%s), mode: %s", len(recs), human(sum(r.size for r in recs)), mode)
        try:
            if mode == "permanent":
                for i, r in enumerate(recs):
                    try:
                        delete_permanently(r.path)
                        log.info("deleted   [%s] %s (%s)", r.cat, r.path, human(r.size))
                    except OSError as exc:
                        why = exc.strerror or str(exc)
                        failed.append((r.path, why))
                        log.warning("FAILED    [%s] %s: %s", r.cat, r.path, why)
                    if i % 200 == 0:
                        self.q.put(("delprogress", i, len(recs)))
            else:
                by_path = {r.path: r for r in recs}
                paths = list(by_path)
                done = 0
                for i in range(0, len(paths), 500):
                    chunk = paths[i:i + 500]
                    bad, lost = recycle_files([(p, by_path[p].size) for p in chunk])
                    for p in chunk:
                        r = by_path[p]
                        if p in lost:
                            failed.append((p, lost[p]))
                            log.error("LOST      [%s] %s: %s", r.cat, p, lost[p])
                        elif p in bad:
                            why = bad[p]
                            failed.append((p, why))
                            log.warning("FAILED    [%s] %s: %s", r.cat, p, why)
                        else:
                            log.info("recycled  [%s] %s (%s)", r.cat, p, human(r.size))
                    done += len(chunk)
                    self.q.put(("delprogress", done, len(recs)))
                    if lost:
                        log.error("stopped: %d file(s) did not reach the Recycle Bin", len(lost))
                        failed.extend((p, "not attempted - stopped because of a Recycle Bin problem")
                                      for p in paths[i + 500:])
                        break
        except Exception as exc:
            log.exception("delete crashed")
            failed.append(("(unexpected error - see log)", str(exc)))
        log.info("delete finished: %d ok, %d failed", len(recs) - len(failed), len(failed))
        self.q.put(("deleted", recs, failed))

    def _after_delete(self, recs, failed):
        failed_paths = {p for p, _ in failed}
        missing = [r for r in recs if not os.path.lexists(r.path)]
        gone = [r for r in missing if r.path not in failed_paths]
        gone_ids = {id(r) for r in missing}   # whatever is not on disk leaves the list
        for k in CAT_KEYS:
            self.results[k] = [r for r in self.results.get(k, []) if id(r) not in gone_ids]
        self._busy(False)
        self._populate()
        freed = sum(r.size for r in gone)
        self._update_space()
        self._update_headline()
        self.status_var.set(f"Removed {len(gone):,} files ({human(freed)}). "
                            f"{len(failed):,} had a problem.  Drive now: {self.space_var.get()}")
        if failed:
            self._show_failures(failed)

    def _set_log_level(self):
        level = logging.DEBUG if self.detailed_log.get() else logging.INFO
        log.setLevel(level)
        log.info("log level set to %s", logging.getLevelName(level))

    def open_log(self):
        for h in log.handlers:
            h.flush()
        if not LOG_FILE:
            messagebox.showinfo(APP_NAME, "Logging is not available (no writable log folder).")
            return
        try:
            reveal_in_file_manager(LOG_FILE)
        except OSError as exc:
            messagebox.showinfo(APP_NAME, f"The log file is here:\n{LOG_FILE}\n\n({exc})")

    def _show_failures(self, failed):
        win = tk.Toplevel(self.root)
        win.title(f"{len(failed):,} files had a problem")
        win.geometry(f"{self.sc(800)}x{self.sc(400)}")
        ttk.Label(win, text="The reason is shown after each file. If a file is in use, close programs "
                            "(or restart) and try again. Files that cannot go to the Recycle Bin "
                            "were left alone; only 'Delete permanently' can remove them. "
                            f"This list is also in the log:\n{LOG_FILE}",
                  wraplength=self.sc(780)).pack(fill="x", padx=8, pady=6)
        txt = tk.Text(win, wrap="none")
        txt.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        txt.insert("1.0", "\n".join(f"{p}    ({why})" for p, why in failed))
        txt.configure(state="disabled")
        ttk.Button(win, text="Close", command=win.destroy).pack(pady=(0, 8))


def _log_dirs():
    here = os.path.dirname(os.path.abspath(sys.argv[0] or __file__))
    yield os.path.join(here, "logs")
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    yield os.path.join(base, "ChostiDiskCleanup", "logs")


def setup_logging():
    """Log to logs/chosti_disk_cleanup.log (rotated: 5 files x 5 MB)."""
    global LOG_FILE
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s [%(threadName)s] %(message)s")
    for d in _log_dirs():
        try:
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, "chosti_disk_cleanup.log")
            h = logging.handlers.RotatingFileHandler(path, maxBytes=5 * 1024 * 1024,
                                                     backupCount=4, encoding="utf-8")
        except OSError:
            continue
        h.setFormatter(fmt)
        log.addHandler(h)
        LOG_FILE = path
        break
    log.setLevel(logging.DEBUG)
    log.propagate = False

    def excepthook(exc_type, exc, tb):
        log.critical("unhandled error", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)
    sys.excepthook = excepthook

    def thread_hook(args):
        log.critical("unhandled error in thread %s", args.thread.name if args.thread else "?",
                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
    threading.excepthook = thread_hook

    log.info("=" * 70)
    log.info("%s %s starting", APP_NAME, APP_VERSION)
    log.info("python %s (%s) on %s", platform.python_version(), sys.executable, platform.platform())
    log.info("script: %s", os.path.abspath(__file__))
    log.info("administrator: %s   recycle bin support: %s", is_admin(), HAVE_TRASH)


def main():
    setup_logging()
    if IS_WIN:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # sharp text on high-DPI screens
        except Exception:
            pass
        try:                                 # own taskbar icon instead of Python's
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Chosti.DiskCleanup")
        except Exception:
            pass
    root = tk.Tk()
    if icons.app_icon():
        root.iconphoto(True, icons.app_icon(), icons.app_icon(32))

    def tk_error(exc_type, exc, tb):     # errors inside button/click handlers
        log.error("error in GUI handler", exc_info=(exc_type, exc, tb))
        messagebox.showerror(APP_NAME, f"Something went wrong: {exc}\n\nDetails are in the log:\n{LOG_FILE}")
    root.report_callback_exception = tk_error

    log.info("drives found: %s", ", ".join(list_drives()))
    app = App(root)
    if not app.settings.get("hide_welcome"):
        root.after(300, app.show_welcome)
    root.mainloop()
    log.info("closed")


if __name__ == "__main__":
    main()
