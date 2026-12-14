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

import games
import icons
import installers
import setup_app
import space_report
import space_view
import speed
import theme

IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"

APP_NAME = "Chosti Disk Cleanup"
APP_VERSION = "2.0.2"
FROZEN = getattr(sys, "frozen", False)      # running as the single .exe made by build_exe.py
# The .exe unpacks itself into a folder in Temp while it runs. Never offer that folder, or the .exe, for deletion.
OWN_FILES = {os.path.normcase(os.path.realpath(p)) for p in (getattr(sys, "_MEIPASS", ""), sys.executable) if p} if FROZEN else set()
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
     "the extras. Rest the mouse on one to see the copy that stays."),
    ("installers", "Installers & archives", "Review",
     "Installer packages and disk images (.msi, .iso, ...) anywhere, plus .exe/.zip/"
     ".rar/.7z files in Downloads folders. Usually not needed once the program is "
     "installed or the archive has been extracted. Check .iso and .zip files "
     "first: they can hold files of your own."),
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
    ("modsoff", "Mods no game uses", "Review",
     "Mods that Vortex has not connected to any game, and mods switched off in every Mod Organizer profile. "
     "Your games do not load them. If you still use the mod manager, remove the mods there, so its list stays right."),
    ("exeinst", "Setup files of installed apps", "Review",
     "Setup programs (.exe) and update packages of apps you still have. Uninstalling normally uses a separate "
     "uninstaller, so most are only needed to install the app again."),
    ("large", "Large files", "Review",
     "Files bigger than the 'Large file' size you set. Big does not mean junk: these can be videos, virtual "
     "machines or games you still play. Check each one. Uninstall games in their launcher instead of "
     "deleting their files here."),
    ("old", "Old files", "Review",
     "Files not modified for a long time that are bigger than the minimum size you set. "
     "They might be documents or photos you want to keep. Consider archiving them "
     "to an external drive instead of deleting them."),
    ("appdata", "App data in cache-like folders", "Careful",
     "Files that look like caches or logs but may hold real data: Store apps' private data "
     "(LocalCache), website data and sign-ins inside launcher web caches, small databases "
     "(000003.log), downloaded game content. Deleting them can sign you out or reset an app."),
    ("edgedata", "Edge browser data (not cache)", "Careful",
     "Extensions, website data, profile backups and built-in parts of Microsoft Edge. Deleting some of these "
     "signs you out of sites or resets extensions. Your current passwords, cookies, history and bookmarks are never "
     "listed. Close Edge first."),
    ("keepinst", "Windows installers (.msi) of installed apps", "Careful",
     "Installer packages of programs you still have. Keep them: Windows can ask for this file when it "
     "repairs, updates or uninstalls the program. Uninstall the program first, then its installer moves to "
     "'Old installers & app versions'."),
    ("games", "Files of installed games & apps", "Careful",
     "Large, old or duplicate files inside the folders of games, apps and mod setups you have installed. Games you "
     "still play need them. To get the space back, uninstall the whole game in its launcher instead."),
    ("security", "Windows Defender files", "Dangerous",
     "Files that belong to your antivirus. Do NOT delete these: it can break your protection "
     "against viruses. They are listed only so you can see the space they use. Windows looks "
     "after them itself and blocks most attempts to delete them."),
]
LEVELS = ("Low", "Medium", "High")
# What can go wrong when you delete a category that is not Safe: (how bad, what happens)
RISK_TEXT = {
    "dupes": ("Low", "the newest copy stays, but a program may miss this one"),
    "installers": ("Low", "you may have to download them again"),
    "exeinst": ("Low", "you may have to download the installer again"),
    "officeadd": ("Low", "Office downloads them again, so it may start slower once"),
    "setup": ("Low", "only needed to find out why a Windows update went wrong"),
    "drivers": ("Low", "repairing a driver may ask for them"),
    "modsoff": ("Medium", "mods you made yourself can be lost for good"),
    "steam": ("Medium", "mods or settings of removed games can be lost"),
    "leftapps": ("Medium", "saved games or settings of a removed program can be lost"),
    "downloads": ("Medium", "your own files can be among them"),
    "backups": ("Medium", "can be the only backup of a saved game or settings"),
    "large": ("Medium", "can be your own videos or other files, so check each one"),
    "old": ("Medium", "can be documents or photos you want to keep"),
    "clipchamp": ("High", "your videos and projects can be lost for good"),
    "appdata": ("Medium", "can sign you out, reset an app or lose downloads"),
    "edgedata": ("Medium", "can sign you out of websites or reset extensions"),
    "keepinst": ("Medium", "you may not be able to repair or uninstall the program"),
    "games": ("High", "the game or app can break until you reinstall it"),
    "security": ("High", "can break your protection against viruses"),
}


# The longer story, shown when the mouse rests on the category
RISK_MORE = {
    "dupes": "Every file here has a newer, identical copy that stays (rest the mouse on a file to see where it is), and the app compares the two once more before deleting. "
             "The only danger is a program that expects the file in exactly this folder. Duplicates in your own folders, "
             "such as Downloads or Pictures, are the safest to remove.",
    "installers": "The programs you installed with these keep working. At worst you download a file again. Look twice at .iso, "
                  ".img and .zip files: they can hold files of your own, and old downloads may no longer be available.",
    "exeinst": "The apps keep working. You only need these to install an app again, and nearly all can be downloaded. Updaters "
               "simply fetch a new package next time.",
    "officeadd": "Office fetches the add-ins it needs again. The first start of Word, Excel or Outlook may take longer, and "
                 "you need to be online for it.",
    "setup": "Windows does not need these to run. They only help to find out why an update failed, so keep them if an "
             "update is giving you trouble right now.",
    "drivers": "The driver itself is installed elsewhere and keeps working. If you ever repair or remove it, it may ask for "
               "these files, and you then download the driver again.",
    "modsoff": "No game loads these mods right now, so your games and saves are not affected. Mods from the internet can "
               "usually be downloaded again. Mods you made or changed yourself cannot: look for those first. In Mod "
               "Organizer you can also no longer switch a deleted mod back on.",
    "steam": "Games you still have installed are not touched, and Steam can download removed games again. Mods, settings "
             "and sometimes saved games in these folders do not come back.",
    "leftapps": "It is a guess that nothing uses these folders. If you install the program again, it starts fresh: settings "
                "and saved games that were only stored here are gone.",
    "downloads": "Nothing on your PC should stop working. But this is a place where people keep things, so documents, "
                 "photos or unpacked mods can be among them. Open the list before you tick it.",
    "backups": "Everything keeps working today. You notice it only when something goes wrong later, because this can be the "
               "only older copy of a saved game, a settings file or a mod.",
    "large": "Large only says something about the size. Windows and the games this app recognises are not in this list, but your own "
             "videos, recordings, virtual machines and mod downloads can be. Check each file.",
    "old": "Old only says that nobody changed the file for a long time. Photos, documents and films are often old and still "
           "wanted. Consider moving them to another drive instead.",
    "clipchamp": "This is where Clipchamp keeps the videos you imported and the projects you made. Deleting the files can "
                 "break a project or lose the only copy of a video. Open Clipchamp and delete projects there instead.",
    "appdata": "Apps keep real data here, next to things that are only cache. An app can forget your sign-in or settings, or "
               "lose content it downloaded, such as mods. Nothing in Windows itself depends on it.",
    "edgedata": "Your passwords, history and bookmarks are never listed. But websites can sign you out, work you did "
                "offline in a website can be lost, and extensions can lose their settings.",
    "keepinst": "The program keeps working. But Windows can ask for exactly this file when you repair, update or uninstall "
                "it, and stop if the file is missing. The maker's website may no longer offer the same version.",
    "games": "These files belong to something you have installed. A game or app that misses one can crash or refuse to "
             "start, and a mod setup can break. Steam and other launchers can repair or download a game again, which "
             "takes time. Your own mods and changes do not come back.",
    "security": "Your antivirus needs these files. Without them it can stop protecting you, and Windows blocks most attempts "
                "to delete them anyway.",
}


def risk_line(key):
    """'High risk: ...' for categories that are not Safe, else ''."""
    return "{} risk: {}".format(*RISK_TEXT[key]) if key in RISK_TEXT else ""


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
    # updates Windows downloaded and keeps to share with other PCs
    (os.path.join("ServiceProfiles", "NetworkService", "AppData", "Local", "Microsoft", "Windows",
                  "DeliveryOptimization", "Cache"), F_WINUPDATE),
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


UNUSED_TEXT = ("Space with no partition  [For information]: part of this SSD or disk that belongs to no drive letter, so it is "
               "not part of the used or free space above. On an SSD it is often set aside on purpose (\"over-provisioning\", for "
               "example by Samsung Magician) to keep it fast and make it last. There is nothing to delete.")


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
        self.threads = speed.threads_for(self.root)
        with speed.Pool(speed.list_folder, min(self.threads, speed.READERS)) as reader:      # reads folders ahead
            self._walk(reader)

    def _walk(self, reader):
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
        meaning = {"gone": "oldapps", "installed": "exeinst", "clipchamp": "clipchamp", "office": "officeadd"}
        root_left = homes = None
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
            homes = games.Homes(apps.apps, apps.run)
            for p, title in homes.idle.items():
                left_dirs[os.path.normcase(p)] = ("modsoff", title)
            root_left = next((t for p, t in left_dirs.items() if here.startswith(p + "\\")), None)

        stack = [(self.root, root_flags, root_left, reader.add(self.root))]
        stack += [(p, 0, left_dirs[os.path.normcase(p)], reader.add(p)) for p in extra]
        n_files = n_bytes = n_errors = 0
        last_report = 0.0

        while stack:
            if self.cancel.is_set():
                log.info("scan stopped by user after %d files", n_files)
                self.q.put(("cancelled",))
                return
            d, flags, title, job = stack.pop()
            kind = cache_kind(d) if flags & F_CACHE and IS_WIN else "cache"
            d_low = os.path.normcase(d) + os.sep
            special = apps.folder(d) if apps else None
            onedrive_logs = "\\onedrive\\logs\\" in d_low
            home = homes.name(d) if homes and not flags & F_DOWNLOADS else ""
            in_appdata = "\\appdata\\" in d_low or "\\programdata\\" in d_low
            in_edge = "\\microsoft\\edge\\user data\\" in d_low
            in_updater = "-updater\\" in d_low or "\\downloaded installations\\" in d_low
            try:
                entries = reader.get(job)
            except OSError as exc:
                n_errors += 1
                log.debug("cannot open folder %s (%s)", d, exc.strerror or exc)
                continue
            if entries:
                for e in entries:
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
                            if OWN_FILES and os.path.normcase(os.path.realpath(e.path)) in OWN_FILES:
                                log.debug("skipping this program's own folder %s", e.path)
                                continue
                            if self._skip_dir(e.path, name_l, drive_root):
                                log.debug("skipping protected folder %s", e.path)
                                if IS_WIN and name_l == "windows":
                                    for sub, f in WINDOWS_JUNK_DIRS:
                                        sp = os.path.join(e.path, sub)
                                        if os.path.isdir(sp):
                                            sp = os.path.realpath(sp)    # some people link these to another drive
                                            log.info("including Windows junk folder %s", sp)
                                            stack.append((sp, f, None, reader.add(sp)))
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
                                          title or left_dirs.get(os.path.normcase(e.path)), reader.add(e.path)))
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
                    if OWN_FILES and name_l.endswith(".exe") and os.path.normcase(os.path.realpath(e.path)) in OWN_FILES:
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
                            to = "keepinst" if verdict == "installed" and ext == ".msi" else meaning[verdict]
                            results[to].append(FileRec(e.path, size, mtime, to, group=what))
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

                    # an installed game needs its files, however big, old or oddly named they are
                    if home and (cat in ("large", "old", "installers", "appdata")
                                 or cat == "temp" and not flags & F_TEMP and name_l not in TEMP_NAMES):
                        cat = "games"

                    if find_dupes and size >= dupe_min and cat not in SAFE_CATS + ("security", "drivers", "setup"):
                        pending.append(FileRec(e.path, size, mtime, cat, group=home))
                    elif cat:
                        results[cat].append(FileRec(e.path, size, mtime, cat, group=home if cat == "games" else ""))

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
                    rec.cat, rec.note = "games" if rec.group else "dupes", dupes[rec]
                if rec.cat != "games":
                    rec.group = ""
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
            whole = re.fullmatch(r"[a-z]:\\", here)
            self.q.put(("unused", [r for r in space_report.outside_drive(here[:2]) if r.unused] if whole else []))
        self.q.put(("done", results, n_files, n_bytes, n_errors))

    # -- duplicate detection: size -> partial hash -> full hash ------------
    def _find_dupes(self, recs):
        """Return {redundant_rec: path_of_kept_copy}, or None if cancelled."""
        folder = os.path.dirname(_settings_path() or "")
        memory = speed.HashMemory(os.path.join(folder, "duplicate_checks.json") if folder else None)
        try:
            return self._compare(recs, memory)
        finally:
            memory.save()

    def _hash_all(self, recs, partial, memory, what):
        """{rec: hash} for the files that can be read. None if cancelled."""
        out, total, last_report = {}, len(recs), 0.0
        with speed.Pool(lambda r: None if self.cancel.is_set() else memory.hash(r.path, partial, self.cancel),
                        self.threads) as pool:
            for i, (r, h) in enumerate(zip(recs, pool.map(recs))):
                if self.cancel.is_set():
                    return None
                if h:
                    out[r] = h
                t = time.time()
                if t - last_report > 0.15:
                    last_report = t
                    self.q.put(("phase", f"Checking for duplicates ({what})... {i:,} / {total:,} files"))
        return out

    def _compare(self, recs, memory):
        def alike(groups, hashes):
            """Splits groups by hash and keeps those with two or more files."""
            out = []
            for g in groups:
                by_hash = defaultdict(list)
                for r in g:
                    if r in hashes:
                        by_hash[hashes[r]].append(r)
                out += [s for s in by_hash.values() if len(s) > 1]
            return out

        t0 = time.time()
        by_size = defaultdict(list)
        for r in recs:
            by_size[r.size].append(r)
        groups = [g for g in by_size.values() if len(g) > 1]
        log.info("duplicate check: %d candidate files, %d share a size with another file",
                 len(recs), sum(len(g) for g in groups))
        for partial, what in ((True, "quick look"), (False, "full comparison")):
            hashes = self._hash_all([r for g in groups for r in g], partial, memory, what)
            if hashes is None:
                return None
            groups = alike(groups, hashes)
        redundant = {}
        for same in groups:
            # keep the most recently modified copy, list the older ones
            same.sort(key=lambda r: (-r.mtime, r.path))
            keep = same[0]
            log.debug("duplicate set (%s each): keep %s | extras: %s", human(keep.size),
                      keep.path, "; ".join(r.path for r in same[1:]))
            for r in same[1:]:
                redundant[r] = keep.path
        log.info("duplicate check done in %.1fs: %d sets, %d extra copies (%s), %d answers remembered from before",
                 time.time() - t0, len(groups), len(redundant), human(sum(r.size for r in redundant)), memory.hits)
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


def start_as_admin(path, explain=False):
    """Starts a second copy with administrator rights (Windows asks first). True if it started.
    explain: it goes straight to "Where Is My Space?" and explains that drive."""
    script = [] if FROZEN else [os.path.abspath(__file__)]
    params = subprocess.list2cmdline(script + ["--path", path] + (["--explain"] if explain else []))
    shell = ctypes.WinDLL("shell32")
    shell.ShellExecuteW.restype = ctypes.c_void_p
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"      # the new copy must unpack its own files, ours disappear
    folder = os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__))
    code = shell.ShellExecuteW(None, "runas", sys.executable, params, folder, 1) or 0
    log.info("restart as administrator: %s", "started" if code > 32 else f"not started (code {code})")
    return code > 32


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
    """Deleting for the other tabs, with the same safety checks as 'Clean Up Files'."""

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


# (icon, label) of the main functions, in the order of their buttons and pages
FUNCTIONS = [("clean", "Clean Up Files"), ("chart", "Where Is My Space?"), ("apps", "List Apps & Games"),
             ("folders", "List All Folders by Size")]
ZOOM_MIN, ZOOM_MAX = 80, 200      # percent


START = ("Press Scan to see what you can clean",
         "Scanning only makes a list. Nothing is deleted until you tick files and confirm.")


class App:
    def __init__(self, root):
        self.root = root
        root.title(f"{APP_NAME} {APP_VERSION}" + ("" if is_admin() else "  (not administrator - some folders are skipped)"))
        # sizes below are for a 100% display; sc() scales them (e.g. x2.25 at 225%)
        self.screen_scale = self.scale = max(1.0, root.winfo_fpixels("1i") / 96) if IS_WIN else 1.0
        self.actions = []        # the filled buttons, resized together with the rest
        self.movers = []         # the moving icons
        self.iconed = []         # [(button, icon name, colour, has text)], redrawn when the size changes

        self.q = queue.Queue()
        self.cancel = threading.Event()
        self.worker = None
        self.results = {k: [] for k in CAT_KEYS}
        self.item_rec = {}       # tree iid -> FileRec
        self.groups = {}         # tree iid of a sub-heading -> (title, [FileRec])
        self.sort_key = "size"
        self.sort_reverse = True

        self.settings = load_settings()
        self.explain_asked = False           # the pop-up before "Analyze this Drive" was answered
        self.unused = []         # rows for space on the same disk with no partition, only shown
        self.onedrive = []       # [(folder, size, files)] kept on this PC, only shown
        self._build_styles()
        self._build_ui()
        self._draw_function_icons()
        self.refresh_drives()
        self.zoom = 100
        self._size_window()
        saved = self.settings.get("zoom")
        if isinstance(saved, int) and saved != 100:
            self.set_zoom(saved, save=False)
        self.root.after(100, self._poll)

    # ---- layout --------------------------------------------------------
    def sc(self, n):
        return round(n * self.scale)

    def icon(self, button, name, color=icons.BLUE, text=True):
        self.iconed.append((button, name, color, text))
        return icons.put(button, name, self.sc(15), color, text)

    def action(self, parent, text, command, icon, state="normal", card=False):
        """A filled button for something that starts or stops work. card: it lies on a white card."""
        self.actions = [b for b in self.actions if b.winfo_exists()]
        self.actions.append(icons.ActionButton(parent, text, command, icon, self.sc(16), state,
                                               "On." if card and self.themed else ""))
        return self.actions[-1]

    def _on_function(self, _event=None):
        """A function was chosen: light up its button and show the drive row only where it matters."""
        page = self.tabs.select()
        self.function.set(self.tabs.index(page))
        self._draw_function_icons()
        if IS_WIN and page == str(self.apps_tab):        # apps are listed for all drives at once
            self.drive_row.pack_forget()
            self.all_drives.show(list(self.path_box["values"]))
            self.all_drives.pack(fill="x", padx=self.margin, pady=(0, self.gap), before=self.tabs)
        elif not self.drive_row.winfo_manager():
            self.all_drives.pack_forget()
            self.drive_row.pack(fill="x", padx=self.margin, pady=(0, self.gap), before=self.tabs)

    def _draw_function_icons(self):
        for i, (btn, name) in enumerate(self.function_btns):
            color = "#ffffff" if i == self.function.get() else "#00396b"
            btn.configure(image=icons.get(name, self.sc(26), color, self.sc(10)), compound="left")

    def _size_window(self):
        """Open big enough that every button shows, but never bigger than the screen."""
        root = self.root
        root.update_idletasks()
        max_w, max_h = self._room()
        min_w, min_h = self._needed()
        min_w, min_h = min(min_w, max_w), min(min_h, max_h)
        w = min(max(self.sc(1200), min_w), max_w)
        h = min(max(self.sc(820), min_h), max_h)
        root.minsize(min_w, min_h)
        # centre it above the taskbar (Windows' own choice can push the bottom off screen)
        x = (root.winfo_screenwidth() - w) // 2
        y = max(0, (max_h - h) // 2)
        root.geometry(f"{w}x{h}+{x}+{y}")

    def _room(self):
        """Biggest window that fits on the screen, without title bar and taskbar."""
        k = self.screen_scale
        return self.root.winfo_screenwidth() - round(20 * k), self.root.winfo_screenheight() - round(90 * k)

    def _needed(self):
        """Smallest window in which every button shows (the lists can shrink)."""
        self.root.update_idletasks()
        parts = [w for w in self.root.winfo_children() if w.winfo_manager() == "pack" and w not in (self.tabs, self.all_drives)]
        parts += [w for w in self.clean_page.winfo_children() if w is not self.list_frame]
        if self.drive_row not in parts:
            parts.append(self.drive_row)
        return (max(w.winfo_reqwidth() for w in parts) + 2 * self.margin,
                sum(w.winfo_reqheight() + self.gap for w in parts) + self.sc(165))

    def mover(self, parent, size, left=0, right=0):
        """The moving icon for a place where work goes on."""
        self.movers.append(icons.Mover(parent, lambda: self.sc(size), lambda: (self.sc(left), self.sc(right))))
        return self.movers[-1]

    def set_zoom(self, percent, save=True):
        """Makes all text, buttons and icons bigger or smaller. Stops at what fits on the screen."""
        want = percent = max(ZOOM_MIN, min(ZOOM_MAX, round(percent / 10) * 10))
        self._apply_zoom(percent)
        max_w, max_h = self._room()
        while percent > 100:
            w, h = self._needed()
            if w <= max_w and h <= max_h:
                break
            percent -= 10
            self._apply_zoom(percent)
        self.zoom_var.set(percent)
        self.zoom_text.set(f"{percent}%")
        w, h = self._needed()
        w, h = min(w, max_w), min(h, max_h)
        self.root.minsize(w, h)
        if self.root.state() == "normal":          # growing must not push it off the screen
            self.root.update_idletasks()
            w, h = max(w, self.root.winfo_width()), max(h, self.root.winfo_height())
            x, y = self.root.winfo_x(), self.root.winfo_y()
            if 0 <= x < self.root.winfo_screenwidth():       # leave it alone on a second screen
                self.root.geometry(f"{w}x{h}+{max(0, min(x, max_w - w))}+{max(0, min(y, max_h - h))}")
        if percent < want:
            self.status_var.set(f"{percent}% is the biggest size that fits on this screen.")
        if save and self.settings.get("zoom", 100) != percent:
            self.settings["zoom"] = percent
            save_settings(self.settings)

    def _apply_zoom(self, percent):
        old, self.zoom = self.scale, percent
        self.scale = self.screen_scale * percent / 100
        for font, size in self.font_sizes:
            font.configure(size=round(size * percent / 100) or size)
        self._set_style_sizes()
        self.iconed = [i for i in self.iconed if i[0].winfo_exists()]
        for button, name, color, text in self.iconed:
            icons.put(button, name, self.sc(15), color, text)
        for button in self.actions:
            if button.winfo_exists():
                button.resize(self.sc(16))
        for thing in self.movers + [self.meter, self.all_drives]:
            thing.resize()
        self._draw_function_icons()
        self.root.update_idletasks()
        for box in [self.path_box] + [w for w in self.opts.winfo_children() if w.winfo_class() == "TSpinbox"]:
            box.configure(width=box.cget("width"))         # puts the text back in the middle of the taller box
        trees = [self.tree] + [t.tree for t in (getattr(self, n, None) for n in ("apps_tab", "report_tab", "space_tab")) if t]
        for tree in trees:
            tree.rescale(self.scale / old)
        for iid in self.tree.get_children():
            if iid.startswith("cat:"):
                self.tree.item(iid, image=self.row_icon(iid[4:], RISK_COLORS[CAT_INFO[iid[4:]][2]]))
            else:
                self.tree.item(iid, image=self.row_icon("info", icons.BLUE))
        self.desc_label.configure(wraplength=self.sc(1150))

    def _set_style_sizes(self):
        style = ttk.Style()
        if self.themed:
            theme.use(style, self.scale)
            style.configure("Treeview", rowheight=tkfont.nametofont("TkDefaultFont").metrics("linespace") + self.sc(9))
            for kind in ("Accent.TButton", "Stop.TButton", "On.Accent.TButton", "On.Stop.TButton"):
                style.configure(kind, font=self.bold)
            style.configure("Function.TRadiobutton", font=self.large)
            return
        style.configure("Treeview", rowheight=tkfont.nametofont("TkDefaultFont").metrics("linespace") + self.sc(3))
        more = self.scale / self.screen_scale - 1           # 0 at 100%: buttons grow a bit more than their text
        extra = max(0, round(8 * self.screen_scale * more))
        style.configure("TButton", padding=(1 + extra, 1 + extra // 2))
        style.configure("Big.TButton", padding=(12 + extra, 4 + extra // 2))
        style.configure("Left.TButton", padding=(self.sc(8), 1 + extra // 2), anchor="w")

    def _dialog(self, win):
        """(body, foot) for a pop-up: body scrolls when it is too tall for the screen, foot always shows."""
        win.withdraw()
        win.transient(self.root)
        win.resizable(False, False)
        foot = ttk.Frame(win, padding=(self.sc(20), self.sc(12), self.sc(20), self.sc(18)))
        foot.pack(side="bottom", fill="x")
        area = ttk.Frame(win)
        area.pack(side="top", fill="both", expand=True)
        canvas = tk.Canvas(area, highlightthickness=0, borderwidth=0,
                           background=ttk.Style().lookup("TFrame", "background") or win.cget("background"))
        bar = ttk.Scrollbar(area, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        body = ttk.Frame(canvas, padding=(self.sc(20), self.sc(14), self.sc(20), 0))
        canvas.create_window(0, 0, window=body, anchor="nw")
        win.scrolls = False

        def fit(_event=None):
            w, h = body.winfo_reqwidth(), body.winfo_reqheight()
            room = self._room()[1] - foot.winfo_reqheight()
            win.scrolls = h > room
            canvas.configure(width=max(w, foot.winfo_reqwidth()), height=min(h, room), scrollregion=(0, 0, w, h))
            if win.scrolls:
                bar.pack(side="right", fill="y", before=canvas)
            else:
                bar.pack_forget()
                canvas.yview_moveto(0)

        def scroll(units):
            if win.scrolls:
                canvas.yview_scroll(units, "units")
        canvas.configure(yscrollincrement=self.sc(20))
        body.bind("<Configure>", fit)
        win.bind("<MouseWheel>", lambda e: scroll(-3 if e.delta > 0 else 3))
        win.bind("<Prior>", lambda e: scroll(-12))
        win.bind("<Next>", lambda e: scroll(12))
        win.canvas, win.fit = canvas, fit
        return body, foot

    def _heading(self, body, text):
        ttk.Label(body, text=text, font=self.title).pack(anchor="w", pady=(0, self.sc(4)))

    def _show_dialog(self, win, focus):
        """Centres the pop-up on the main window, keeps it on the screen, and waits until it is closed."""
        win.update_idletasks()
        win.fit()
        win.update_idletasks()
        max_w, max_h = self._room()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - w) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - h) // 3
        win.geometry(f"+{max(0, min(x, max_w - w))}+{max(0, min(y, max_h - h))}")
        win.deiconify()
        win.grab_set()
        focus.focus_set()
        self.root.wait_window(win)

    def restart_as_admin(self, explain=False):
        """True if a copy with administrator rights is starting; this one then closes."""
        if self.worker is not None and self.worker.is_alive():
            messagebox.showinfo(APP_NAME, "Wait until the current scan or clean-up is done, or press Stop first.")
            return False
        if not start_as_admin(self.path_var.get(), explain):
            messagebox.showinfo(APP_NAME, "Not restarted: Windows did not give administrator rights. "
                                          "You can go on without them.")
            return False
        self.root.after(50, self.root.destroy)
        return True

    def _build_styles(self):
        style = ttk.Style()
        if IS_WIN and "vista" in style.theme_names():
            style.theme_use("vista")
        self.themed, heavy = False, None
        if IS_WIN:
            try:
                heavy = theme.set_fonts()
                theme.use(style, self.scale)
                self.themed = True
                self.root.configure(background=theme.BACK)
            except Exception:                  # looks are never a reason not to start
                log.exception("cannot use the Windows 11 look")
                style.theme_use("vista")
        self.margin, self.gap = self.sc(18), self.sc(12)      # around the window, and between its parts
        f = tkfont.nametofont("TkDefaultFont")
        self.bold = f.copy()
        self.bold.configure(weight="bold")
        self.title = f.copy()
        self.title.configure(size=14, weight="bold")
        self.large = f.copy()
        self.large.configure(size=12, weight="bold")
        self.huge = f.copy()
        self.huge.configure(size=18, weight="bold")
        if heavy:                              # Windows 11 uses a semibold font instead of a bold one
            for font, family in ((self.bold, heavy[0]), (self.large, heavy[0]), (self.title, heavy[1]), (self.huge, heavy[1])):
                font.configure(family=family, weight="normal")
        self.font_sizes = [(font, font.cget("size")) for font in
                           [tkfont.nametofont(n) for n in tkfont.names() if n.startswith("Tk") and n != "TkIconFont"]
                           + [self.bold, self.title, self.large, self.huge]]
        self._set_style_sizes()

    def _build_ui(self):
        margin, gap = self.margin, self.gap
        on = "On." if self.themed else ""      # for things that lie on a white card

        # 1. what do you want to do?
        chooser = self.chooser = ttk.Frame(self.root)
        chooser.pack(fill="x", padx=margin - self.sc(4), pady=(margin, gap))
        self.function = tk.IntVar(value=0)
        self.function_btns = []
        for i, (name, label) in enumerate(FUNCTIONS if IS_WIN else (FUNCTIONS[0], FUNCTIONS[3])):
            btn = ttk.Radiobutton(chooser, text=label, variable=self.function, value=i, cursor="hand2",
                                  command=lambda: self.tabs.select(self.function.get()),
                                  style="Function.TRadiobutton" if self.themed else "Toolbutton")
            btn.grid(row=0, column=i, sticky="nsew", padx=self.sc(4))
            chooser.columnconfigure(i, weight=1, uniform="function")
            self.function_btns.append((btn, name))

        # 2. where?
        card = dict(style="Card.TFrame") if self.themed else {}
        top = self.drive_row = ttk.Frame(self.root, padding=(self.sc(16), self.sc(10)), **card)
        top.pack(fill="x", padx=margin, pady=(0, gap))
        ttk.Label(top, text="Drive or folder", style=on + "TLabel").pack(side="left")
        self.path_var = tk.StringVar()
        self.path_box = ttk.Combobox(top, textvariable=self.path_var, width=30)
        self.path_box.pack(side="left", padx=self.sc(10))
        self.path_box.bind("<<ComboboxSelected>>", lambda e: self._update_space())
        self.path_box.bind("<FocusOut>", lambda e: self._update_space())
        self.icon(ttk.Button(top, text="Browse...", style=on + "TButton", command=self.browse), "browse").pack(side="left")
        again = self.icon(ttk.Button(top, text="↻", style=on + "TButton", command=self.refresh_drives), "refresh", text=False)
        again.pack(side="left", padx=self.sc(6))
        self.refresh_tip = space_view.Tip(again, "Refresh", self)
        self.space_var = tk.StringVar()
        self.meter = space_view.DriveMeter(top, self, human)
        self.meter.pack(side="left", padx=(self.sc(14), self.sc(10)))
        self.bin_var = tk.StringVar()
        if IS_WIN:
            self.bin_btn = self.icon(ttk.Button(top, text="Empty...", style=on + "TButton", command=self.empty_recycle_bin), "bin")
            self.bin_btn.pack(side="right")
            ttk.Label(top, textvariable=self.bin_var, style=on + "TLabel").pack(side="right", padx=self.sc(10))

        self.all_drives = space_view.DriveRow(self.root, self, human, padding=(self.sc(7), self.sc(10)), **card)     # List Apps & Games

        # 3. one page per function; the buttons above choose the page
        ttk.Style().layout("Pages.TNotebook.Tab", [])
        self.tabs = ttk.Notebook(self.root, style="Pages.TNotebook")
        self.tabs.pack(fill="both", expand=True, padx=margin)
        page = self.clean_page = ttk.Frame(self.tabs)
        self.tabs.add(page)
        if IS_WIN:
            self.apps_tab = space_view.AppsTab(self.tabs, self, human, reveal_in_file_manager)
            self.report_tab = space_report.ReportTab(self.tabs, self, human, reveal_in_file_manager, is_admin,
                                                     Deleter)
            self.tabs.add(self.report_tab)
            self.tabs.add(self.apps_tab)
        self.space_tab = space_view.SpaceTab(self.tabs, self, human, reveal_in_file_manager)
        self.tabs.add(self.space_tab)
        self.tabs.bind("<<NotebookTabChanged>>", self._on_function)

        opts = self.opts = ttk.Frame(page, padding=(self.sc(16), self.sc(10)), **card)
        opts.pack(fill="x")
        self.large_mb = tk.IntVar(value=500)
        self.old_days = tk.IntVar(value=730)
        self.old_min_mb = tk.IntVar(value=50)
        self.find_dupes = tk.BooleanVar(value=True)
        self.dupe_min_mb = tk.IntVar(value=1)

        def spin(parent, var, lo, hi, inc, width=7):
            return ttk.Spinbox(parent, from_=lo, to=hi, increment=inc, textvariable=var, width=width)

        def say(text, left=6, right=6):
            ttk.Label(opts, text=text, style=on + "TLabel").pack(side="left", padx=(self.sc(left), self.sc(right)))
        say("Large files over", 0)
        spin(opts, self.large_mb, 10, 1_000_000, 100, 5).pack(side="left")
        say("MB", 6, 18)
        say("Old files over", 0)
        spin(opts, self.old_days, 30, 36500, 30, 4).pack(side="left")
        say("days and")
        spin(opts, self.old_min_mb, 0, 1_000_000, 10, 4).pack(side="left")
        say("MB", 6, 18)
        ttk.Checkbutton(opts, text="Duplicates over", variable=self.find_dupes, style=on + "TCheckbutton").pack(side="left")
        spin(opts, self.dupe_min_mb, 0, 1_000_000, 1, 3).pack(side="left", padx=(self.sc(6), 0))
        say("MB")
        self.cancel_btn = self.action(opts, "Stop", self.stop, "stop", "disabled", card=True)
        self.cancel_btn.pack(side="right")
        self.scan_btn = self.action(opts, "Scan", self.start_scan, "scan", card=True)
        self.scan_btn.pack(side="right", padx=(self.sc(16), self.sc(8)))

        # results
        banner = ttk.Frame(page)
        banner.pack(fill="x", pady=gap)
        self.clean_mover = self.mover(banner, 36, right=12)
        self.clean_mover.pack(side="left")
        self.headline_var, self.subline_var = tk.StringVar(value=START[0]), tk.StringVar(value=START[1])
        ttk.Label(banner, textvariable=self.headline_var, font=self.huge).pack(anchor="w")
        ttk.Label(banner, textvariable=self.subline_var, style="Soft.TLabel").pack(anchor="w")
        mid = self.list_frame = ttk.Frame(page, padding=self.sc(6), **card)
        mid.pack(fill="both", expand=True)
        cols = ("count", "size", "modified", "folder", "note")
        self.tree = space_view.WideTree(mid, columns=cols, selectmode="extended")
        self.tree.heading("#0", text="Name", command=lambda: self.sort_by("name"))
        self.tree.heading("count", text="Files")
        self.tree.column("count", width=self.sc(70), anchor="e", stretch=False)
        self.tree.heading("size", text="Size ▼", command=lambda: self.sort_by("size"))
        self.tree.heading("modified", text="Modified", command=lambda: self.sort_by("mtime"))
        self.tree.heading("folder", text="Risk / Location", command=lambda: self.sort_by("folder"))
        self.tree.column("#0", width=self.sc(320), minwidth=self.sc(150))
        self.tree.column("size", width=self.sc(90), anchor="e", stretch=False)
        self.tree.column("modified", width=self.sc(95), anchor="center", stretch=False)
        self.tree.column("folder", width=self.sc(380))
        self.tree.heading("note", text="Duplicate of (this one stays)")
        self.tree.column("note", width=self.sc(230))
        for col in ("#0",) + cols:              # titles line up with what is below them
            self.tree.heading(col, anchor=self.tree.column(col, "anchor"))
        self.tree.ready(self.bold, ("note",))
        ys = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        xs = ttk.Scrollbar(mid, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=lambda a, b: space_view.show_bar(ys, a, b),
                            xscrollcommand=lambda a, b: space_view.show_bar(xs, a, b))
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
        self.hint = self.hint_row = self.hint_timer = None
        self.tree.bind("<Motion>", self._on_hover)
        for event in ("<Leave>", "<MouseWheel>", "<Destroy>"):
            self.tree.bind(event, self._hide_hint, add="+")
        if IS_MAC:
            self.tree.bind("<Button-2>", self._on_right_click)

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Show in folder", command=lambda: self._ctx(reveal_in_file_manager))
        self.menu.add_command(label="Show the copy that stays", command=lambda: self._ctx(reveal_in_file_manager, True))
        self.menu.add_command(label="Open file", command=lambda: self._ctx(open_file))
        self.menu.add_command(label="Copy path", command=lambda: self._ctx(self._copy))
        self.menu.add_separator()
        self.menu.add_command(label="Tick", command=lambda: self._set_selected(True))
        self.menu.add_command(label="Untick", command=lambda: self._set_selected(False))

        self.desc_var = tk.StringVar(value="Pick a drive and press Scan. Tick files (click the box or press "
                                           "Space) then press 'Clean ticked files'. "
                                           "Double-click a file to show it in Explorer, right-click for more.")
        self.desc_label = ttk.Label(page, textvariable=self.desc_var, wraplength=self.sc(1150), justify="left")
        bottom = ttk.Frame(page)
        bottom.pack(side="bottom", fill="x", pady=(0, gap))
        self.desc_label.pack(side="bottom", fill="x", pady=gap)
        mid.pack_forget()                   # the list comes last, so it shrinks before the buttons do
        mid.pack(fill="both", expand=True)
        self.icon(ttk.Button(bottom, text="Tick all 'Safe' categories", command=self.tick_safe),
                  "tick", "#1a7f37").pack(side="left")
        self.icon(ttk.Button(bottom, text="Untick all", command=self.untick_all), "untick").pack(side="left", padx=self.sc(8))
        self.sel_var = tk.StringVar(value="Nothing ticked")
        ttk.Label(bottom, textvariable=self.sel_var, font=self.bold).pack(side="left", padx=self.sc(10))

        self.delete_btn = self.action(bottom, "Clean ticked files", self.delete_checked, "clean", state="disabled")
        self.delete_btn.pack(side="right")
        self.mode = tk.StringVar(value="trash" if HAVE_TRASH else "permanent")
        ttk.Radiobutton(bottom, text="Delete permanently", value="permanent",
                        variable=self.mode).pack(side="right", padx=self.sc(16))
        rb = ttk.Radiobutton(bottom, text="Move to Recycle Bin" if IS_WIN else "Move to Trash",
                             value="trash", variable=self.mode)
        rb.pack(side="right")
        if not HAVE_TRASH:
            rb.configure(state="disabled")

        self.status_var = tk.StringVar(value="Ready")
        status = ttk.Frame(self.root)
        status.pack(fill="x", side="bottom", padx=margin, pady=self.sc(8), before=self.tabs)     # never cut off
        ttk.Frame(self.root, style="Line.TFrame", height=max(1, self.sc(1))).pack(fill="x", side="bottom", before=self.tabs)
        self.zoom_var = tk.DoubleVar(value=100)
        self.zoom_text = tk.StringVar(value="100%")
        ttk.Label(status, textvariable=self.zoom_text, width=5, anchor="e").pack(side="right")
        slider = ttk.Scale(status, from_=ZOOM_MIN, to=ZOOM_MAX, variable=self.zoom_var, length=self.sc(130),
                           command=lambda v: self.zoom_text.set(f"{round(float(v) / 10) * 10}%"))
        slider.pack(side="right", pady=2)
        ttk.Label(status, text="Text size").pack(side="right", padx=(self.sc(16), self.sc(8)))
        slider.bind("<ButtonRelease-1>", lambda e: self.root.after_idle(lambda: self.set_zoom(self.zoom_var.get())))
        for key in ("<KeyRelease-Left>", "<KeyRelease-Right>"):
            slider.bind(key, lambda e: self.set_zoom(self.zoom + (10 if e.keysym == "Right" else -10)))
        for key, step in (("<Control-plus>", 10), ("<Control-equal>", 10), ("<Control-KP_Add>", 10),
                          ("<Control-minus>", -10), ("<Control-KP_Subtract>", -10)):
            self.root.bind(key, lambda e, s=step: self.set_zoom(self.zoom + s))
        self.root.bind("<Control-0>", lambda e: self.set_zoom(100))
        self.detailed_log = tk.BooleanVar(value=True)
        ttk.Checkbutton(status, text="Detailed log", variable=self.detailed_log,
                        command=self._set_log_level).pack(side="right", padx=self.sc(8))
        self.icon(ttk.Button(status, text="Open log", command=self.open_log), "log").pack(side="right", padx=(self.sc(6), 0))
        self.icon(ttk.Button(status, text="Tips", command=self.show_tips), "tips").pack(side="right", padx=(self.sc(6), 0))
        if IS_WIN:
            self.update_btn = self.icon(ttk.Button(status, text="Updates", command=self.check_updates), "refresh")
            self.update_btn.pack(side="right", padx=(self.sc(6), 0))
            self.update_tip = space_view.Tip(self.update_btn, f"You have version {APP_VERSION}. Click to look for a newer one.", self, above=True)
        # packed last, so a long message is cut off instead of pushing the slider away
        self.status_mover = self.mover(status, 18, right=8)
        self.status_mover.pack(side="left")
        ttk.Label(status, textvariable=self.status_var, width=10, style="Soft.TLabel").pack(side="left", fill="x", expand=True)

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
        known = bool(p) and os.path.isdir(p)
        self.space_var.set(describe_space(p) if known else "")
        self.meter.show(p if known else "")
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
        self._busy(True, "clean")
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
        win.title("Welcome")
        body, foot = self._dialog(win)
        head = ttk.Frame(body)
        head.pack(fill="x", pady=(0, self.sc(10)))
        logo = icons.app_icon(self.sc(48))
        if logo:
            ttk.Label(head, image=logo).pack(side="left", padx=(0, self.sc(12)))
        title = self.title.copy()
        title.configure(size=round(16 * self.zoom / 100))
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
            choices += [("chart", "See where my space went", "Analyzes everything on a drive, also what Windows does "
                         "not show you.", self.report_tab),
                        ("apps", "See my apps and games", "Sizes of everything installed. Uninstall what you don't use.",
                         self.apps_tab)]
        choices.append(("folders", "See all folders by size", "Every folder on a drive, biggest first.", self.space_tab))
        first = None
        for name, label, text, tab in choices:
            row = ttk.Frame(body)
            row.pack(fill="x", pady=self.sc(4))
            b = ttk.Button(row, text=label, width=26, style="Left.TButton", command=lambda t=tab: done(t))
            icons.put(b, name, self.sc(20)).pack(side="left", ipady=self.sc(4))
            ttk.Label(row, text=text, wraplength=self.sc(330), justify="left").pack(side="left", padx=self.sc(12))
            first = first or b
        ttk.Label(body, text="Nothing is ever deleted until you tick it and confirm.", font=self.bold,
                  foreground="#1a7f37").pack(anchor="w", pady=(self.sc(12), 0))
        row = ttk.Frame(foot)
        row.pack(fill="x")
        ttk.Checkbutton(row, text="Don't show this when the app starts", variable=hide).pack(side="left")
        ttk.Button(row, text="Close", command=done).pack(side="right")
        win.bind("<Escape>", lambda e: done())
        win.protocol("WM_DELETE_WINDOW", done)
        self._show_dialog(win, first)

    # ---- install and update ---------------------------------------------
    def check_updates(self):
        """Asks GitHub for the newest version. Only runs when the user presses the button."""
        if self.worker is not None and self.worker.is_alive():
            messagebox.showinfo(APP_NAME, "Wait until the current scan or clean-up is done, or press Stop first.")
            return
        self.update_btn.configure(state="disabled")
        self.status_var.set("Asking GitHub for the newest version...")
        self._in_background(setup_app.newest, self._update_found)

    def _in_background(self, fn, then):
        """Runs fn in a thread, then calls then(result, error) in the window's own thread."""
        out = []

        def run():
            try:
                out.append((fn(), None))
            except Exception as exc:
                log.warning("update: %s", exc)
                out.append((None, exc))

        def poll():
            if out:
                self.status_mover.stop()
                then(*out[0])
            else:
                self.root.after(100, poll)
        threading.Thread(target=run, daemon=True).start()
        self.status_mover.start("busy")
        poll()

    def _update_done(self, text):
        self.update_btn.configure(state="normal")
        self.status_var.set(text)

    def _update_found(self, found, error):
        if error:
            self._update_done("Could not check for updates.")
            messagebox.showinfo(APP_NAME, f"Could not check for updates: {error}\n\nYou can look for yourself at\n"
                                          f"{setup_app.PAGE}/releases")
            return
        ver, url, digest = found
        log.info("update: newest is %s, this is %s", ver, APP_VERSION)
        if setup_app.number(ver) <= setup_app.number(APP_VERSION):
            self._update_done(f"You have the newest version ({APP_VERSION}).")
            messagebox.showinfo(APP_NAME, f"You have the newest version ({APP_VERSION}).")
            return
        if FROZEN and not setup_app.same(setup_app.installed()[1], sys.executable):       # the download that just runs
            self._update_done(f"Version {ver} is available.")
            if messagebox.askyesno(APP_NAME, f"Version {ver} is available. You have {APP_VERSION}.\n\nOpen the download page?"):
                os.startfile(setup_app.PAGE + "/releases/latest")
            return
        if not FROZEN:
            self._update_done(f"Version {ver} is available.")
            messagebox.showinfo(APP_NAME, f"Version {ver} is available, you have {APP_VERSION}. You run the code itself, so get "
                                          f"the new code from\n{setup_app.PAGE}")
            return
        if not messagebox.askyesno(APP_NAME, f"Version {ver} is available. You have {APP_VERSION}.\n\nDownload it from GitHub and "
                                             "install it now? The app then restarts. Your settings stay."):
            self._update_done(f"Version {ver} is available.")
            return
        self.status_var.set(f"Downloading version {ver}...")
        self._in_background(lambda: setup_app.download(url, digest), self._update_ready)

    def _update_ready(self, path, error):
        if not error:
            try:
                setup_app.start(path, "--install")
                self.root.after(50, self.root.destroy)
                return
            except OSError as exc:
                error = exc
        self._update_done("The update did not work.")
        messagebox.showerror(APP_NAME, f"The update did not work: {error}\n\nNothing was changed.")

    def before_explain(self):
        """Pop-up before "Analyze this Drive" when not administrator. True = go on without those rights.
        Shown once each time the app runs."""
        if not IS_WIN or is_admin() or self.explain_asked:
            return True
        win = tk.Toplevel(self.root)
        win.title("Before you analyze a drive")
        body, foot = self._dialog(win)
        self._heading(body, "Before you analyze a drive")
        for title, text in (
                ("You are not running as administrator",
                 "Windows hides some of its own folders from normal users: crash dumps, data of Windows services, "
                 "restore points. On the Windows drive that can be many GB. It will show up as 'Not readable' "
                 "instead of being analyzed."),
                ("What happens if you restart",
                 "Windows asks for permission, then the app opens again on this page and analyzes the same drive "
                 "by itself."),
                ("This only looks",
                 "Analyzing a drive never deletes anything. It usually takes less than a minute.")):
            ttk.Label(body, text=title, font=self.bold).pack(anchor="w", pady=(self.sc(8), 0))
            ttk.Label(body, text=text, wraplength=self.sc(520), justify="left").pack(anchor="w")
        result = []

        def go_on():
            self.explain_asked = True
            result.append(True)
            win.destroy()

        def admin():
            if self.restart_as_admin(explain=True):
                win.destroy()
        first = self.action(foot, "Quit and restart as administrator", admin, "admin")
        first.pack(side="left")
        ttk.Button(foot, text="Cancel", command=win.destroy).pack(side="right")
        ttk.Button(foot, text="Analyze anyway", command=go_on).pack(side="right", padx=self.sc(6))
        win.bind("<Escape>", lambda e: win.destroy())
        win.bind("<Return>", lambda e: win.focus_get().invoke() if hasattr(win.focus_get(), "invoke") else None)
        self._show_dialog(win, first)
        return bool(result)

    def show_tips(self, before_scan=False):
        """'Before you scan' window. Returns True if the user chose to go ahead."""
        win = tk.Toplevel(self.root)
        win.title("Before you scan" if before_scan else "Tips")
        body, foot = self._dialog(win)
        wrap, numbers = self.sc(560), iter("123456789")
        self._heading(body, "Before you scan" if before_scan else "Tips for a safe clean-up")

        def section(title, text="", var=None):
            ttk.Label(body, text=f"{next(numbers)}. {title}", font=self.bold).pack(anchor="w", pady=(self.sc(8), 0))
            lab = ttk.Label(body, wraplength=wrap, justify="left")
            lab.configure(**({"textvariable": var} if var else {"text": text}))
            lab.pack(anchor="w")
            return lab

        open_var = tk.StringVar()
        open_lab = section("Close your browsers and game launchers", var=open_var)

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
        if IS_WIN and not is_admin():
            section("Some files need an administrator",
                    "Unless you start the app as administrator, some files are invisible to the scan or cannot be "
                    "deleted. These are mostly Windows' own leftovers; everything else works normally.")

            def admin():
                if self.restart_as_admin():
                    finish(False)
            icons.put(ttk.Button(body, text="Quit and restart as administrator", command=admin), "admin",
                      self.sc(15)).pack(anchor="w", pady=(self.sc(4), 0))
        section("Scanning does not delete anything",
                "It only makes a list. Nothing is removed until you tick files, press 'Clean ticked "
                "files' and confirm. A whole drive can take a few minutes.")
        section("What the labels mean",
                "Safe: junk that programs normally recreate. Still worth a quick look.\n"
                "Review: often not needed, but check the list first.\n"
                "Careful: something may stop working or be lost. Check each one.\n"
                "Dangerous: antivirus files. Leave them alone.\n"
                "Rest the mouse on a yellow or red group to see what can go wrong.\n"
                "OneDrive: only shown, never deleted here, because that would delete the files from the cloud "
                "and your other devices too.")
        section("Start small",
                "Clean one category at a time, then use your PC for a day. Files go to the Recycle Bin "
                "(unless you pick 'Delete permanently'), so you can restore them. The space is only "
                "freed when you empty it.")
        hide = tk.BooleanVar(value=bool(self.settings.get("hide_tips")))
        result = []

        def finish(go):
            if bool(hide.get()) != bool(self.settings.get("hide_tips")) and (go or not before_scan):
                self.settings["hide_tips"] = bool(hide.get())
                save_settings(self.settings)
            if go:
                result.append(True)
            win.destroy()

        row = ttk.Frame(foot)
        row.pack(fill="x")
        ttk.Checkbutton(row, text="Don't show this before each scan", variable=hide).pack(side="left")
        if before_scan:
            ttk.Button(row, text="Cancel", command=lambda: finish(False)).pack(side="right")
            main = self.action(row, "Start scan", lambda: finish(True), "scan")
        else:
            main = ttk.Button(row, text="Close", command=lambda: finish(False))
            ttk.Button(row, text="Welcome window", command=lambda: (finish(False), self.show_welcome())).pack(
                side="right")
        main.pack(side="right", padx=self.sc(6))
        win.bind("<Return>", lambda e: main.invoke())
        win.bind("<Escape>", lambda e: finish(False))
        win.protocol("WM_DELETE_WINDOW", lambda: finish(False))

        check()
        self._show_dialog(win, main)
        return bool(result)

    def stop(self):
        self.cancel.set()
        self.status_var.set("Stopping...")

    def _busy(self, busy, kind="scan"):
        if busy:
            self.clean_mover.start(kind)
        else:
            self.clean_mover.stop()
            if self.headline_var.get() == "Scanning...":         # stopped or failed: there is no result
                self.headline_var.set(START[0])
                self.subline_var.set(START[1])
            elif self.headline_var.get() == "Cleaning...":
                self._update_headline()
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
                elif kind == "unused":
                    self.unused = msg[1]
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
                        + (f"  {errs:,} could not be read." if errs else ""))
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
                 "modified": ("mtime", "Modified"), "folder": ("folder", "Risk / Location")}
        for col, (k, label) in names.items():
            self.tree.heading(col, text=label + (arrow if k == key else ""))
        self._populate()

    def _populate(self):
        open_cats = {iid for iid in self.tree.get_children() if self.tree.item(iid, "open")}
        open_groups = {title for iid, (title, _) in self.groups.items() if self.tree.item(iid, "open")}
        self._hide_hint()
        self.tree.delete(*self.tree.get_children())
        self.item_rec.clear()
        self.groups.clear()
        totals = {k: sum(r.size for r in self.results.get(k, [])) for k in CAT_KEYS}
        # colours stay together, yellow is split into low and higher risk; then the biggest category comes first
        for key, label, risk, _ in sorted(CATEGORIES, key=lambda c: (RISKS.index(c[2]), c[2] == "Review" and LEVELS.index(RISK_TEXT[c[0]][0]), -totals[c[0]])):
            recs = self.results.get(key, [])
            if not recs:
                continue
            cid = "cat:" + key
            total = totals[key]
            self.tree.insert("", "end", iid=cid, text="", open=cid in open_cats,
                             values=(f"{len(recs):,}", human(total), "", f"{RISK_TEXT[key][0]} risk — hover to see why" if key in RISK_TEXT else f"{risk} — click ▸ to see the files", ""),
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
                             values=(f"{n:,}", human(size), "", "Only shown, not deletable here — " + folder, ""))
        for i, r in enumerate(self.unused):
            self.tree.insert("", "end", iid=f"info:unused:{i}", tags=("cat", "info"), image=self.row_icon("info", icons.BLUE),
                             text="Space with no partition",
                             values=("", human(r.size), "", "Only shown, outside this drive — " + r.name.split("(", 1)[-1].rstrip(")"), ""))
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
        review = sum(r.size for k in CAT_KEYS if k not in SAFE_CATS + ("security", "games") for r in self.results.get(k, []))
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
        if x0 == 0 and self.tree.xview()[0] > 0:
            return   # scrolled sideways: the box itself is out of sight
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
        if key == "unused":
            self.desc_var.set(UNUSED_TEXT)
            return
        _, label, risk, desc = CAT_INFO[key]
        level = f", {RISK_TEXT[key][0].lower()} risk" if key in RISK_TEXT else ""
        text = f"{label}  [{risk}{level}]: {desc}"
        if iid in self.item_rec:
            text = self.item_rec[iid].path + "\n" + text
        self.desc_var.set(text)

    # ---- risk explanation next to the mouse ------------------------------
    def _on_hover(self, event):
        row = self.tree.identify_row(event.y)
        rec = self.item_rec.get(row)
        row = row if row.startswith("cat:") and row[4:] in RISK_MORE or rec and rec.note else None
        if row != self.hint_row:
            self._hide_hint()
            self.hint_row = row
            if row:
                self.hint_timer = self.root.after(350, self._show_hint, row, event.x_root, event.y_root)

    def _hide_hint(self, _event=None):
        if self.hint_timer:
            self.root.after_cancel(self.hint_timer)
        if self.hint:
            self.hint.destroy()
        self.hint = self.hint_row = self.hint_timer = None

    def _show_hint(self, row, x, y):
        self.hint_timer = None
        rec = self.item_rec.get(row)
        key = rec.cat if rec else row[4:]
        color = RISK_COLORS[CAT_INFO[key][2]] if key != "security" else "#a40e26"
        if rec:                                # a duplicate: which copy stays
            title, text = "Duplicate: a newer, identical copy stays", f"This file:\n{rec.path}\n\nThe copy that stays:\n{rec.note}"
        else:
            title, text = f"{CAT_INFO[key][1]}: {RISK_TEXT[key][0].lower()} risk", RISK_MORE[key]
        self.hint = win = tk.Toplevel(self.root, background=color)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        box = tk.Frame(win, background="#ffffff", padx=self.sc(12), pady=self.sc(9))
        box.pack(padx=1, pady=1)
        tk.Label(box, text=title, font=self.bold, foreground=color,
                 background="#ffffff").pack(anchor="w")
        tk.Label(box, text=text, wraplength=self.sc(560 if rec else 430), justify="left", foreground="#1b1b1b",
                 background="#ffffff").pack(anchor="w", pady=(self.sc(4), 0))
        win.update_idletasks()
        w, h, gap = win.winfo_reqwidth(), win.winfo_reqheight(), self.sc(18)
        edge = self.root.winfo_rootx() + self.root.winfo_width()         # stay on the window's own screen
        low = self.root.winfo_rooty() + self.root.winfo_height()
        win.geometry(f"+{min(x + gap, edge - w)}+{y + gap if y + gap + h <= low else y - gap - h}")
        win.deiconify()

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
        for idx in (0, 2, 3):
            self.menu.entryconfigure(idx, state=state)
        self.menu.entryconfigure(1, state="normal" if iid in self.item_rec and self.item_rec[iid].note else "disabled")
        self.menu.tk_popup(event.x_root, event.y_root)

    def _ctx(self, fn, stays=False):
        r = self.item_rec.get(getattr(self, "ctx_iid", ""))
        if r:
            try:
                fn(r.note if stays else r.path)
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
            msg += f"\n\n{careful:,} of them are not in a Safe category. What can go wrong:"
            ticked = {r.cat for r in recs if r.cat in RISK_TEXT}
            for key in sorted(ticked, key=lambda k: -LEVELS.index(RISK_TEXT[k][0])):
                msg += f"\n\u2022 {CAT_INFO[key][1]}. {risk_line(key)}."
        danger = sum(1 for r in recs if CAT_INFO[r.cat][2] == "Dangerous")
        if danger:
            msg = (f"STOP: {danger:,} of the ticked files belong to Windows Defender, your antivirus. "
                   "Deleting them can break your protection against viruses. Press No and untick "
                   "'Windows Defender files' unless you are certain.\n\n" + msg)
        still_open = running_programs()
        if still_open:
            msg += ("\n\nStill open: " + ", ".join(still_open) + ". Close them first, or their "
                    "files may be skipped. (Press No, then Tips: it can close them for you.)")
        if not messagebox.askyesno(APP_NAME, msg, icon="warning"):
            log.info("delete of %d files cancelled at confirmation", len(recs))
            return
        self._busy(True, "clean")
        self.headline_var.set("Cleaning...")
        self.subline_var.set("Deleting the ticked files for good." if permanent else "Moving the ticked files to the Recycle Bin.")
        self.status_var.set("Deleting...")
        threading.Thread(target=self._delete_worker, args=(recs, permanent), daemon=True).start()

    def _recheck_duplicates(self, recs, going):
        """{path: why it must stay}: compares every ticked duplicate with the copy that stays, just before deleting."""
        pairs = [(r.path, r.note) for r in recs if r.note]           # also duplicates inside games
        if not pairs:
            return {}
        self.q.put(("phase", "Comparing duplicates once more before deleting..."))
        bad = speed.check_duplicates(pairs, going, speed.threads_for(pairs[0][0]))
        for p, why in bad.items():
            log.warning("KEPT      [duplicate] %s: %s", p, why)
        return bad

    def _delete_worker(self, recs, permanent):
        failed = []
        going = {os.path.normcase(r.path) for r in recs}
        mode = "permanent" if permanent or not HAVE_TRASH else "recycle bin"
        log.info("deleting %d files (%s), mode: %s", len(recs), human(sum(r.size for r in recs)), mode)
        try:
            if mode == "permanent":
                stay = {}
                for i, r in enumerate(recs):
                    if i % 100 == 0:                     # in small steps, so little time passes before deleting
                        stay = self._recheck_duplicates(recs[i:i + 100], going)
                    if r.path in stay:
                        failed.append((r.path, stay[r.path]))
                        continue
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
                    stay = self._recheck_duplicates([by_path[p] for p in chunk], going)
                    failed.extend(stay.items())
                    chunk = [p for p in chunk if p not in stay]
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
                    done += len(chunk) + len(stay)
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
    if not FROZEN:                     # the .exe can be anywhere, such as Downloads: keep that folder tidy
        yield os.path.join(os.path.dirname(os.path.abspath(sys.argv[0] or __file__)), "logs")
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
    log.info("program: %s", sys.executable if FROZEN else os.path.abspath(__file__))
    log.info("administrator: %s   recycle bin support: %s", is_admin(), HAVE_TRASH)


def setup_window(root):
    """The window of the installer download: installs the app, or updates the installed one."""
    style, scale = ttk.Style(), max(1.0, root.winfo_fpixels("1i") / 96)
    sc = lambda n: round(n * scale)
    heavy = "Segoe UI Semibold"
    try:
        heavy = theme.set_fonts()[1]
        theme.use(style, scale)
        root.configure(background=theme.BACK)
    except Exception:                          # looks are never a reason not to install
        log.exception("cannot use the Windows 11 look")
        style.theme_use("vista")
    have, exe = setup_app.installed()
    mine, theirs = setup_app.number(APP_VERSION), setup_app.number(have or "0")
    if not have:
        head, do = f"Install {APP_NAME} {APP_VERSION}", "Install"
        text = ("It appears in the Start menu and in Windows Settings under Installed apps, where you can also uninstall it. "
                "Only for your Windows account; no administrator rights are needed.")
    elif mine > theirs:
        head, do, text = f"Update {APP_NAME}", "Update", f"You have version {have}. This is {APP_VERSION}. Your settings stay as they are."
    elif mine == theirs:
        head, do, text = f"{APP_NAME} {have} is already installed", "Install again", "Installing it again repairs the program. Your settings stay."
    else:
        head, do, text = "You have a newer version", "Open it", f"Version {have} is installed. This installer has {APP_VERSION}, so nothing needs to be done."
    root.title(APP_NAME + " Setup")
    root.resizable(False, False)
    body = ttk.Frame(root, padding=sc(24))
    body.pack(fill="both", expand=True)
    top = ttk.Frame(body)
    top.pack(fill="x")
    if icons.app_icon(sc(48)):
        ttk.Label(top, image=icons.app_icon(sc(48))).pack(side="left", padx=(0, sc(14)))
    ttk.Label(top, text=head, font=(heavy, 15)).pack(side="left")
    ttk.Label(body, text=text, wraplength=sc(440), justify="left").pack(anchor="w", pady=(sc(16), sc(12)))
    on_desktop = tk.BooleanVar(value=False)
    if not have:
        ttk.Checkbutton(body, text="Also put a shortcut on the desktop", variable=on_desktop).pack(anchor="w")
    foot = ttk.Frame(body)
    foot.pack(fill="x", pady=(sc(20), 0))

    def go():
        root.configure(cursor="watch")
        ok.configure(state="disabled", text="One moment...")
        root.update()
        try:
            setup_app.start(exe if mine < theirs else setup_app.install(sys.executable, APP_VERSION, on_desktop.get()))
        except (OSError, subprocess.SubprocessError) as exc:
            log.exception("cannot install")
            root.configure(cursor="")
            ok.configure(state="normal", text=do)
            messagebox.showerror(APP_NAME, f"Installing did not work: {exc}")
            return
        root.destroy()
    ttk.Button(foot, text="Cancel", command=root.destroy).pack(side="right")
    ok = icons.ActionButton(foot, do, go, "go" if mine < theirs else "tick", sc(16))
    ok.pack(side="right", padx=sc(8))
    ok.focus_set()
    root.bind("<Return>", lambda e: go())
    root.bind("<Escape>", lambda e: root.destroy())
    root.update_idletasks()
    w, h = root.winfo_reqwidth(), root.winfo_reqheight()
    root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")


def uninstall_window():
    """Opened by Windows Settings > Installed apps > Uninstall."""
    if setup_app.is_running():
        messagebox.showinfo(APP_NAME, f"Close {APP_NAME} first, then uninstall it again.")
        return
    if not messagebox.askyesno(APP_NAME, f"Remove {APP_NAME} from this PC?\n\nThis removes the program and its shortcuts. "
                                         "Your own files are not touched."):
        return
    data = messagebox.askyesno(APP_NAME, "Also remove the app's settings, log and memory of duplicate checks?\n\n"
                                         "Press No if you may install it again.", default="no")
    log.info("uninstalling, also settings and log: %s", data)
    try:
        setup_app.uninstall(data)
    except OSError as exc:
        log.exception("cannot uninstall")
        messagebox.showerror(APP_NAME, f"Not everything could be removed: {exc}")
        return
    messagebox.showinfo(APP_NAME, f"{APP_NAME} has been removed.")
    setup_app.delete_self()


def install_update():
    """Started by the app itself after downloading a new version."""
    try:
        setup_app.start(setup_app.install(sys.executable, APP_VERSION))
    except (OSError, subprocess.SubprocessError) as exc:
        log.exception("cannot update")
        messagebox.showerror(APP_NAME, f"The update did not work: {exc}\n\nDownload it yourself from\n{setup_app.PAGE}/releases")


def main():
    setup_logging()
    if FROZEN and IS_WIN:                    # programs started from here must not load DLLs from our folder
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    if IS_WIN:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # sharp text on high-DPI screens
        except Exception:
            pass
        if not FROZEN:                       # own taskbar icon instead of Python's. The .exe must not do this:
            try:                             # Windows would no longer see that the window belongs to the installed app
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Chosti.DiskCleanup")
            except Exception:
                pass
    setting_up = FROZEN and IS_WIN and setup_app.is_setup(sys.executable) and not {"--path", "--install", "--uninstall"} & set(sys.argv)
    if setting_up and not setup_app.only_setup(APP_NAME + " Setup"):
        log.info("the installer is already open")           # for example after one double-click too many
        return
    root = tk.Tk()
    if icons.app_icon():
        root.iconphoto(True, icons.app_icon(), icons.app_icon(32))

    def tk_error(exc_type, exc, tb):     # errors inside button/click handlers
        log.error("error in GUI handler", exc_info=(exc_type, exc, tb))
        messagebox.showerror(APP_NAME, f"Something went wrong: {exc}\n\nDetails are in the log:\n{LOG_FILE}")
    root.report_callback_exception = tk_error

    if FROZEN and IS_WIN and ("--uninstall" in sys.argv or "--install" in sys.argv):
        root.withdraw()
        uninstall_window() if "--uninstall" in sys.argv else install_update()
        root.destroy()
        return
    if setting_up:
        setup_window(root)
        root.mainloop()
        return
    running = setup_app.mark_running() if FROZEN and IS_WIN else None       # kept until the app closes
    log.info("drives found: %s", ", ".join(list_drives()))
    app = App(root)
    if FROZEN and IS_WIN and setup_app.same(setup_app.installed()[1], sys.executable):
        setup_app.tidy()                       # what the last update left behind
    if "--path" in sys.argv[1:-1]:           # restarted as administrator: go on where the user was
        app.path_var.set(sys.argv[sys.argv.index("--path") + 1])
        app._update_space()
        if "--explain" in sys.argv:
            app.tabs.select(app.report_tab)
            root.after(300, app.report_tab.load)
    elif not app.settings.get("hide_welcome"):
        root.after(300, app.show_welcome)
    root.mainloop()
    log.info("closed")


if __name__ == "__main__":
    main()
