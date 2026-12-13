"""Finds out whether the program an installer belongs to is still on this PC. Looking only.

Used by the scanner in disk_cleanup.py. When in doubt the answer is "installed" or "unknown", never "gone".
"""
import ctypes
import logging
import os
import re
import threading
import time
from collections import defaultdict

import space_report
import space_view as sv

log = logging.getLogger("chosti")
IS_WIN = os.name == "nt"
if IS_WIN:
    import winreg

GENERIC = {"setup", "installer", "install", "version", "update", "updater", "win", "windows", "win32", "win64",
           "x64", "x86", "amd64", "bit", "64bit", "32bit", "latest", "beta", "alpha", "release", "the", "for",
           "and", "via", "user", "usersetup", "edition", "dch", "whql", "web", "online", "offline", "en", "us"}
VENDORS = {"microsoft", "nvidia", "amd", "google", "adobe", "intel", "samsung", "corporation", "inc", "ltd"}
LOOKS_INSTALLER = re.compile(r"(?<!un)(?<!un-)(?<!un_)(setup|install)", re.I)
# Tools that Windows never lists as installed, because they work inside games or other programs.
# You may need their installer again to remove or update them.
NEVER_LISTED = {"reshade": "ReShade (works inside games)"}
MUI = r"Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\MuiCache"


def words(text):
    """{'mod', 'organizer'} from 'Mod.Organizer-2.5.3 Setup' (no versions, no filler words)."""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    out = set()
    for w in re.split(r"[^0-9a-zA-Z+]+", text.lower()):
        w = re.sub(r"^v?\d[\d.]*[a-z]?\d*$", "", w)
        if len(w) > 1 and w not in GENERIC:
            out.add(w)
    return out


def norm(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def version(text):
    return tuple(int(n) for n in text.split("."))


def file_info(path):
    """(product name, description) stored inside an .exe, '' where missing."""
    try:
        dll = ctypes.WinDLL("version")
        size = dll.GetFileVersionInfoSizeW(ctypes.c_wchar_p(path), None)
        if not size:
            return "", ""
        buf = ctypes.create_string_buffer(size)
        if not dll.GetFileVersionInfoW(ctypes.c_wchar_p(path), 0, size, buf):
            return "", ""
        ptr, n = ctypes.c_void_p(), ctypes.c_uint()

        def query(key):
            ok = dll.VerQueryValueW(buf, ctypes.c_wchar_p(key), ctypes.byref(ptr), ctypes.byref(n))
            return ptr.value if ok and n.value else None
        at = query(r"\VarFileInfo\Translation")
        langs = []
        if at:
            lang, code = (ctypes.c_ushort * 2).from_address(at)
            langs.append(f"{lang:04x}{code:04x}")
        out = []
        for field in ("ProductName", "FileDescription"):
            val = ""
            for lang in langs + ["040904b0", "040904e4", "000004b0"]:
                at = query(rf"\StringFileInfo\{lang}\{field}")
                if at:
                    val = ctypes.wstring_at(at).strip()
                    break
            out.append(val)
        return tuple(out)
    except (OSError, ValueError) as exc:
        log.debug("no version info in %s: %s", path, exc)
        return "", ""


def msi_info(path):
    """(product name, True if exactly this product is installed) from an .msi."""
    msi = ctypes.WinDLL("msi")
    db, view, rec = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
    if msi.MsiOpenDatabaseW(ctypes.c_wchar_p(path), ctypes.c_void_p(0), ctypes.byref(db)):    # 0 = read only
        return "", False
    try:
        out = []
        for prop in ("ProductName", "ProductCode"):
            val = ""
            sql = f"SELECT `Value` FROM `Property` WHERE `Property`='{prop}'"
            if not msi.MsiDatabaseOpenViewW(db, ctypes.c_wchar_p(sql), ctypes.byref(view)):
                if not msi.MsiViewExecute(view, 0) and not msi.MsiViewFetch(view, ctypes.byref(rec)):
                    buf, n = ctypes.create_unicode_buffer(512), ctypes.c_uint(512)
                    if not msi.MsiRecordGetStringW(rec, 1, buf, ctypes.byref(n)):
                        val = buf.value
                    msi.MsiCloseHandle(rec)
                msi.MsiCloseHandle(view)
            out.append(val)
        return out[0], bool(out[1]) and msi.MsiQueryProductStateW(ctypes.c_wchar_p(out[1])) >= 1
    finally:
        msi.MsiCloseHandle(db)


def programs_run_here():
    """Names of programs you have started that still exist, so portable ones are noticed too."""
    names = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MUI) as k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                name, val, _ = winreg.EnumValue(k, i)
                path = name.rpartition(".")[0]
                low = path.lower()
                if (name.endswith(".FriendlyAppName") and low.endswith(".exe") and isinstance(val, str)
                        and "\\temp\\" not in low and not LOOKS_INSTALLER.search(val)
                        and not LOOKS_INSTALLER.search(os.path.basename(path)) and os.path.isfile(path)):
                    names.append((val, path))
    except OSError:
        pass
    return names


def programs_gone():
    """{normalized name: program} for programs you once started whose .exe no longer exists."""
    info = defaultdict(dict)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MUI) as k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                name, val, _ = winreg.EnumValue(k, i)
                path, _, field = name.rpartition(".")
                if path.lower().endswith(".exe") and isinstance(val, str):
                    info[path][field] = val
    except OSError:
        pass
    out = {}
    for path, f in info.items():
        low = path.lower()
        if ("\\windowsapps\\" in low or "\\package cache\\" in low or "\\scratchpad\\" in low
                or not os.path.isdir(os.path.splitdrive(path)[0] + "\\")          # drive not connected
                or os.path.exists(path)):
            continue
        title = re.sub(r"( UI| Setup| Installer)$", "", f.get("FriendlyAppName") or "")
        if not title or title.lower().endswith(".exe"):
            title = os.path.splitext(os.path.basename(path))[0]
        m = re.search(r"\\(?:program files(?: \(x86\))?(?:\\common files)?|appdata\\(?:local\\programs|local|roaming)"
                      r"|programdata)\\([^\\]+)\\", path, re.I)
        for key in (m[1] if m else "", title, f.get("ApplicationCompany") or ""):
            if len(norm(key)) >= 5:
                out.setdefault(norm(key), title)
    return out


def main_folders():
    """Folder names near the top of every fixed drive, where programs without an uninstaller often live."""
    out = []
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        root = letter + ":\\"
        if ctypes.windll.kernel32.GetDriveTypeW(root) != 3:
            continue
        todo = [(root, 0)]
        while todo:
            folder, depth = todo.pop()
            try:
                with os.scandir(folder) as it:
                    here = list(it)
                subs = [e for e in here if e.is_dir(follow_symlinks=False)]
                for e in here:                     # e.g. ModOrganizer.exe in a mod folder
                    stem, ext = os.path.splitext(e.name)
                    if (ext.lower() == ".exe" and not LOOKS_INSTALLER.search(stem)
                            and not re.search(r"\d\.\d", stem)):        # "Tool-2.4.4.exe": an installer
                        out.append((stem, e.path))
            except OSError:
                continue
            for e in subs:
                low = e.name.lower()
                if "download" in low or low in ("windows", "users", "programdata", "$recycle.bin"):
                    continue
                out.append((e.name, e.path))
                if depth < 1:
                    todo.append((e.path, depth + 1))
    local = os.environ.get("LOCALAPPDATA", "")
    try:
        out += [(e.name, e.path) for e in os.scandir(os.path.join(local, "Programs")) if e.is_dir()]
    except OSError:
        pass
    return out


LEFTOVER_DAYS = 180
LEFTOVER_MIN = 1 << 20
# Parts of Windows and shared helpers that no app list mentions. Never call these leftovers.
NOT_LEFTOVER = re.compile(
    r"(microsoft|windows|internet explorer|msbuild|reference assemblies|common files|usoshared|usoprivate|packages?|"
    r"package cache|application verifier|comms|connecteddevices|cef$|easyanticheat|battleye|vulkan|unreal ?engine|"
    r"crashreport|crashdumps|squirrel|isolatedstorage|publishers|placeholdertile|toastnotif|diagsvc|java$|sun$|oracle|"
    r"chocolatey|downloaded installations|caches?$|setup$|logs$|backup|my games|gtk|temp$|tmp$|programs$|system|"
    r"services|modifiable|windowsapps|onedrive|regid|ssh|start menu|desktop$|documents$|templates|application data|"
    r"history|temporary internet|virtualstore|peerdist|elevateddiagnostics|designer|installshield|uninstall|dotnet|"
    r"nvidia|amd$|intel|realtek|ntuser|identities|claude|.*-updater$|\.|\{)")
SAVES = re.compile(r"(save ?games?|saves?|saved|profiles?)$|.*\.(sav|save|ess)$", re.I)


def look_inside(folder):
    """(size, newest change, True if it may hold saved games). A folder that cannot be read counts as in use."""
    size, newest, saves, todo = 0, 0.0, False, [folder]
    try:
        while todo:
            with os.scandir(todo.pop()) as it:
                for e in it:
                    st = e.stat(follow_symlinks=False)
                    saves = saves or bool(SAVES.match(e.name))
                    if sv.is_link(st):
                        return 0, 0.0, False            # links to somewhere else: leave the whole thing alone
                    if e.is_dir(follow_symlinks=False):
                        todo.append(e.path)
                    else:
                        size += st.st_size
                        newest = max(newest, st.st_mtime)
    except OSError:
        return size, time.time(), saves
    return size, newest, saves


EDGE = re.compile(r"\\microsoft\\edge\\user data\\(.*)$")
EDGE_PARTS = [
    (r"snapshots\\", "Backups of your profile from before Edge updates"),
    (r"(provenancedata|edgellm|edge entity|edgelanguage|speech rec|edge_?on_?device|optimizationguide)",
     "Built-in AI and language files (Edge can download them again)"),
    (r"[^\\]+\\(extensions|local extension settings|sync extension settings|extension state|extension rules|"
     r"extension scripts|extensionactivity[^\\]*)\\", "Extensions and their settings"),
    (r"[^\\]+\\(file system|indexeddb|local storage|session storage|service worker|storage|databases|"
     r"shared dictionary|webstorage)\\", "Data saved by websites (can sign you out or lose offline work)"),
    (r"(subresource filter|safe browsing|typosquatting|hyphen-data|zxcvbndata|edge shopping|autolaunchpredictor|"
     r"component_crx|extensions_crx|widevinecdm|trusttoken|web notifications|well known|workspacesnavigation)",
     "Protection lists and small parts (Edge can download them again)"),
]


def edge_part(path):
    """Sub-heading for a file in Edge's data folder, or '' for anything not to list (passwords, cookies,
    history, bookmarks, wallet and whatever is unknown)."""
    m = EDGE.search(path.lower())
    if m:
        for pattern, title in EDGE_PARTS:
            if re.match(pattern, m[1]):
                return title
    return ""


class Installed:
    """What is on this PC. ok is False when that could not be read: then nothing is ever called 'gone'."""

    def __init__(self):
        self.names, self.joined, self.ok, self.cache = [], {}, False, {}
        self.joined_elsewhere, self.homes = set(), set()
        self.driver = self.nvapp = None
        self.matcher = None
        self.apps, self.run = [], []
        if not IS_WIN:
            return
        try:
            apps = sv.list_apps(threading.Event(), lambda *a: None, sizes=False)
            self.apps = apps
            for a in apps:
                w = words(a.name)
                if w - VENDORS:
                    self.names.append((w, a.name))
                m = re.match(r"NVIDIA Graphics Driver (\d+\.\d+)$", a.name)
                self.driver = version(m[1]) if m else self.driver
                m = re.match(r"NVIDIA App (\d+(?:\.\d+)+)$", a.name)
                self.nvapp = version(m[1]) if m else self.nvapp
            self.matcher = space_report.Matcher(apps)
            self.homes = {os.path.normcase(a.location) for a in apps if a.location}
            run = self.run = programs_run_here()
            for name, path in run:
                w = words(name)
                if w - VENDORS:
                    self.names.append((w, f"{name} ({path})"))
            for name, path in main_folders():
                key = re.sub(r"\d+$", "", "".join(re.findall(r"[a-z0-9]+", name.lower())))
                if len(key) > 3:
                    self.joined.setdefault(key, path)
                    if not re.match(r"[a-z]:\\program", path, re.I):     # e.g. D:\\Wabbajack
                        self.joined_elsewhere.add(key)
            self.ok = len(apps) > 5
            log.info("installers: %d apps, %d programs you have run, %d folders to compare with",
                     len(apps), len(run), len(self.joined))
        except Exception:                       # never let this stop a scan
            log.exception("cannot list installed apps, so no installer is called old")

    def match_app(self, text):
        """Like match, but only looks at installed apps and programs you have run, not at folder names."""
        w = words(text)
        return next((name for have, name in self.names if w - VENDORS and (have <= w or w <= have)), "")

    def match(self, text):
        """Name of an installed app that could be this one, or ''."""
        w = words(text)
        if not w - VENDORS:
            return ""
        for key, name in NEVER_LISTED.items():
            if key in text.lower().replace(" ", ""):
                return name
        for have, name in self.names:
            if have <= w or w <= have:
                return name
        key = "".join(re.findall(r"[a-z]+", "".join(sorted(w, key=text.lower().find))))
        return self.joined.get(key, "") if len(key) > 3 else ""

    def check(self, path, loose):
        """('installed' | 'gone' | 'unknown' | 'no', title). 'no' = an .exe that is not an installer.

        loose: the file lies in Downloads, Temp or an updater's folder. Elsewhere it may belong to
        something else (a game's own setup files), so it is never called 'gone'.
        """
        base = os.path.basename(path)
        stem, ext = os.path.splitext(base)
        if "unins" in stem.lower():
            return "no", ""
        updater = re.search(r"\\([^\\]+)-updater\\", path, re.I)
        exact = False
        if ext.lower() == ".msi":
            try:
                product, exact = msi_info(path)
            except OSError:
                product = ""
            desc = ""
        else:
            product, desc = file_info(path)
            if not (updater or LOOKS_INSTALLER.search(stem) or LOOKS_INSTALLER.search(product)
                    or LOOKS_INSTALLER.search(desc)):
                return "no", ""
        if exact:
            return "installed", product
        for text in (product, stem, desc, updater[1] if updater else ""):
            hit = self.match(text) if text else ""
            if hit:
                log.debug("installer kept: %s belongs to %s", path, hit)
                return "installed", (product or stem) if ":\\" in hit else hit
        if self.ok and loose and words(product) - VENDORS:
            return "gone", product
        return "unknown", ""

    # -- folders left behind by programs that are gone ----------------------
    def leftovers(self):
        """[(folder, title)] of program and data folders that nothing on this PC seems to use.

        Sure: you once started a program with that name and it is gone. Less sure: no installed app
        matches and nothing inside changed for half a year. Always for the user to check.
        """
        if not self.ok:
            return []
        gone = {k: t for k, t in programs_gone().items() if not self.match_app(t)}
        env, places = os.environ, []
        for var, sub in (("ProgramFiles", ""), ("ProgramFiles(x86)", ""), ("ProgramFiles", "Common Files"),
                         ("ProgramFiles(x86)", "Common Files"), ("ProgramData", ""), ("APPDATA", ""),
                         ("LOCALAPPDATA", ""), ("LOCALAPPDATA", "Programs"), ("LOCALAPPDATA", r"..\LocalLow")):
            if env.get(var):
                places.append(os.path.normpath(os.path.join(env[var], sub)))
        out, cut = [], time.time() - LEFTOVER_DAYS * 86400
        for place in places:
            try:
                with os.scandir(place) as it:
                    subs = [e for e in it if e.is_dir(follow_symlinks=False)
                            and not sv.is_link(e.stat(follow_symlinks=False))]
            except OSError:
                continue
            for e in subs:
                low, key = e.name.lower(), norm(e.name)
                path = os.path.normcase(e.path)
                if (len(key) < 3 or NOT_LEFTOVER.match(low) or low in space_report.KNOWN
                        or any(h == path or h.startswith(path + os.sep) for h in self.homes)):
                    continue
                was = next((t for k, t in gone.items() if key == k or len(key) >= 5 and k.startswith(key)), "")
                if self.matcher.find(e.name) or self.match_app(e.name) or (
                        not was and (self.match(e.name) or self._used(key))):
                    continue
                size, newest, saves = look_inside(e.path)
                if was and size:
                    title = f"{was} (removed program)" if key in norm(was) else f"{e.name} (from {was}, removed)"
                elif size >= LEFTOVER_MIN and newest < cut and not saves and not self._inside(e.path):
                    title = f"{e.name} (no installed app matches)"
                else:
                    continue
                out.append((e.path, title + (" - may hold saved games" if saves else "")))
        log.info("leftovers of removed programs: %s", "; ".join(p for p, _ in out) or "none")
        return out

    def _inside(self, folder):
        """True if a folder inside is named after something installed: nexon\\DAVE THE DIVER."""
        for d, subs, _ in os.walk(folder):
            if any(self.matcher.find(s) or self.match_app(s) for s in subs if len(norm(s)) > 3):
                return True
            if d.count(os.sep) > folder.count(os.sep):
                subs.clear()                       # two levels is enough
        return False

    def _used(self, key):
        return len(key) > 3 and re.sub(r"\d+$", "", key) in self.joined_elsewhere

    # -- whole folders with old versions ------------------------------------
    def folder(self, path):
        """('gone' | 'installed' | 'clipchamp', title) for folders with a known meaning, else None."""
        low = path.lower() + "\\"
        if "\\clipchamp.clipchamp_" in low and "\\indexeddb\\" in low:
            return "clipchamp", "Videos and projects kept by Clipchamp"
        m = re.match(r"^.*\\microsoft\\office\\solutionpackages\\[^\\]+\\", low)
        if m:
            return "office", self._addin(path[:m.end() - 1])
        m = re.search(r"^.*\\ota-artifacts\\(grd|nvapp)\\(?:post-processing\\)?([0-9a-f]{32})\\", low)
        if m:
            base = low[:low.index("\\ota-artifacts\\")] + "\\ota-artifacts\\" + m[1] + "\\" + m[2]
            return self._nvidia(m[1] == "grd", self._nv_version(base, m[1]))
        m = re.match(r"^[a-z]:\\nvidia\\displaydriver\\(\d+\.\d+)\\", low)
        if m:
            return self._nvidia(True, version(m[1]))
        m = re.match(r"^(.*\\appdata\\local\\discord)\\app-(\d+(?:\.\d+)+)\\", low)
        if m:
            new = self._discord(m[1])
            if new and version(m[2]) < new:
                return "gone", f"Old Discord version {m[2]} (you have {'.'.join(map(str, new))})"
        return None

    def _addin(self, folder):
        if folder not in self.cache:
            name = ""
            for sub in (("PackageResources", "AppxManifest.xml"), ("PackageResources", "Manifest.xml")):
                try:
                    with open(os.path.join(folder, *sub), encoding="utf-8-sig", errors="replace") as f:
                        text = f.read(200000)
                except OSError:
                    continue
                m = re.search(r"<DisplayName>([^<]+)</DisplayName>|<DisplayName[^>]*DefaultValue=\"([^\"]+)", text)
                name = (m[1] or m[2]).strip() if m else ""
                if name and not name.startswith("ms-resource"):
                    break
            self.cache[folder] = name if name and not name.startswith("ms-resource") else "Unnamed add-in"
        return self.cache[folder]

    def _nv_version(self, folder, kind):
        if folder not in self.cache:
            found = None
            try:
                for name in os.listdir(folder):
                    m = re.match(r"(\d{3}\.\d\d)-.*\.exe$" if kind == "grd" else
                                 r"NvidiaApp.*_(\d+(?:\.\d+){3})_.*\.exe$", name, re.I)
                    found = version(m[1]) if m else found
            except OSError:
                pass
            self.cache[folder] = found
        return self.cache[folder]

    def _nvidia(self, is_driver, ver):
        have = self.driver if is_driver else self.nvapp
        what = "driver" if is_driver else "app"
        if not ver or not have:
            return None
        text = ".".join(map(str, ver))
        if ver < have:
            return "gone", f"Old NVIDIA {what} {text} (you have {'.'.join(map(str, have))})"
        return "installed", f"NVIDIA {what} {text}"

    def _discord(self, folder):
        """Newest complete version, or None while an older one is running (an update is half done)."""
        if folder not in self.cache:
            vers = []
            try:
                for name in os.listdir(folder):
                    m = re.match(r"app-(\d+(?:\.\d+)+)$", name)
                    if m and os.path.isfile(os.path.join(folder, name, "Discord.exe")):
                        vers.append(version(m[1]))
                exe = os.path.join(folder, "app-" + ".".join(map(str, max(vers))), "Discord.exe") if vers else ""
                busy = False
                for v in vers:                     # a running .exe cannot be opened for writing
                    old = os.path.join(folder, "app-" + ".".join(map(str, v)), "Discord.exe")
                    if old != exe:
                        try:
                            with open(old, "r+b"):
                                pass
                        except OSError:
                            busy = True
                self.cache[folder] = max(vers) if vers and not busy else None
            except OSError:
                self.cache[folder] = None
        return self.cache[folder]
