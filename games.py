"""Finds out which folders belong to installed games and apps, and which mods no game uses. Looking only.

Used by the scanner in disk_cleanup.py. When in doubt a mod counts as "in use".
"""
import ctypes
import glob
import json
import logging
import os
import re

import space_view as sv

log = logging.getLogger("chosti")
# Folders that hold many unrelated things: never one program's own folder.
NOT_A_HOME = re.compile(r"\\(downloads?|desktop|documents|temp|tmp|scratchpad|steamapps|common|xboxgames|users)(\\|$)")
INSIDE = re.compile(r"^(bin|bin32|bin64|binaries|x64|x86|win32|win64|release|retail|system)$", re.I)


def key(path):
    return os.path.normcase(os.path.normpath(path))


def drives():
    return [c + ":\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if ctypes.windll.kernel32.GetDriveTypeW(c + ":\\") == 3]


def app_folders(apps, run):
    """{folder: name} of installed games and apps. run: [(name, .exe)] of programs you have started."""
    out = {}
    for name, exe in run:                          # games and tools Windows does not list
        folder = os.path.dirname(exe)
        while INSIDE.match(os.path.basename(folder)):
            folder = os.path.dirname(folder)
        if sv.measurable(folder) and not NOT_A_HOME.search(key(folder)):
            out[key(folder)] = os.path.basename(folder)
    for root in drives():
        for folder in glob.glob(root + r"XboxGames\*\\"):
            if os.path.isdir(os.path.join(folder, "Content")):
                out[key(folder)] = os.path.basename(folder.rstrip("\\"))
    listed = {}
    for a in apps:
        if a.location and sv.measurable(a.location):
            k = key(a.location)
            if a.source in ("Steam", "Epic Games") or not NOT_A_HOME.search(k):
                # Starfield and its Creation Kit share a folder: the shorter name is the game
                listed[k] = min(listed.get(k, a.name), a.name, key=len)
    out.update(listed)
    return out


def vortex(games):
    """(folders in use, folders no game uses) of the mod manager Vortex, as {folder: title}.

    Vortex keeps its mods in a 'staging' folder and links them into the game. Not in use means three things
    together: no game has a record of that folder, the folder has none either, and nothing in it is linked.
    """
    used, idle = {}, {}
    for game, name in games.items():
        for sub in ("", "*\\", "*\\*\\"):
            for rec in glob.glob(os.path.join(glob.escape(game), sub + "vortex.deployment*.json")):
                try:
                    with open(rec, encoding="utf-8") as f:
                        staging = json.load(f).get("stagingPath")
                except (OSError, ValueError, AttributeError):
                    staging = None
                if staging:
                    used[key(staging)] = f"Vortex mods for {name}"
    marks = glob.glob(os.path.join(os.environ.get("APPDATA", ""), "Vortex", "*", "mods", "__vortex_staging_folder"))
    for root in drives():
        marks += glob.glob(root + r"Vortex Mods\*\__vortex_staging_folder")
    for mark in marks:
        folder = os.path.dirname(mark)
        name = os.path.basename(folder)
        name = os.path.basename(os.path.dirname(folder)) if name.lower() == "mods" else name
        if key(folder) in used:
            continue
        if glob.glob(os.path.join(glob.escape(folder), "vortex.deployment*")) or _linked(folder):
            used[key(folder)] = f"Vortex mods for {name}"
        else:
            idle[folder] = f"Vortex mods for {name} (not connected to any game)"
    return used, idle


def _linked(folder):
    """True if more than a few files are also somewhere else, such as in a game. Unreadable counts as True."""
    total = linked = 0
    try:
        for d, _, files in os.walk(folder):
            for name in files:
                total += 1
                linked += os.stat(os.path.join(d, name)).st_nlink > 1
    except OSError:
        return True
    return linked > total * 0.02


def mod_organizer():
    """(setups, mods off in every profile), as {folder: title}, for Mod Organizer 2 in its own folder."""
    used, idle = {}, {}
    places = [root + sub for root in drives() for sub in ("*\\", "*\\*\\")]
    places.append(os.path.join(os.environ.get("LOCALAPPDATA", ""), "ModOrganizer", "*") + "\\")
    for ini in (p for place in places for p in glob.glob(place + "ModOrganizer.ini")):
        base = os.path.dirname(ini)
        setup = os.path.basename(base)
        used[key(base)] = f"{setup} (Mod Organizer)"
        mods = os.path.join(base, "mods")
        lists = glob.glob(os.path.join(glob.escape(base), "profiles", "*", "modlist.txt"))
        try:
            on, known = set(), set()
            for path in lists:
                with open(path, encoding="utf-8-sig", errors="replace") as f:
                    for line in f:
                        if line[:1] in "+-*":
                            name = line[1:].strip().lower()
                            known.add(name)
                            if line[0] != "-":
                                on.add(name)
            if not on:                             # empty or unreadable lists prove nothing
                continue
            with os.scandir(mods) as it:
                for e in it:
                    low = e.name.lower()
                    if (low in known and low not in on and not low.endswith("_separator")
                            and e.is_dir(follow_symlinks=False)):
                        idle[e.path] = f"{e.name} (off in every profile of {setup})"
        except OSError as exc:
            log.debug("cannot read the mod lists of %s (%s)", base, exc)
    return used, idle


class Homes:
    """homes.name(folder) = the installed game, app or mod setup that folder belongs to, or ''."""

    def __init__(self, apps=(), run=()):
        self.idle = {}
        self.names = app_folders(apps, run)
        for find in (lambda: vortex(dict(self.names)), mod_organizer):
            try:
                used, idle = find()
                self.names.update(used)
                self.idle.update(idle)
            except Exception:                      # never let this stop a scan
                log.exception("cannot check which mods are in use")
        self.cache = {}
        log.info("folders of installed games and apps: %d, mods no game uses: %d", len(self.names), len(self.idle))

    def name(self, folder):
        k, todo = key(folder), []
        while k not in self.cache:
            todo.append(k)
            up = os.path.dirname(k)
            if k in self.names or up == k:
                self.cache[k] = self.names.get(k, "")
                break
            k = up
        found = self.cache[k]
        for k in todo:
            self.cache[k] = found
        return found
