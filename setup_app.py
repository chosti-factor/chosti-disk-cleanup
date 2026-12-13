"""Installs, updates and removes the .exe for the current Windows user. No administrator rights needed.

Installed means: the .exe in %LOCALAPPDATA%\\Programs, a Start menu shortcut, and an entry in
Windows Settings > Apps > Installed apps. Nothing else is changed. The internet is only used when the user
presses "Check for updates".
"""
import ctypes
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time

log = logging.getLogger("chosti")
IS_WIN = os.name == "nt"
if IS_WIN:
    import winreg

TITLE = "Chosti Disk Cleanup"
EXE = "Chosti-Disk-Cleanup.exe"
LOCAL = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
FOLDER = os.path.join(LOCAL, "Programs", TITLE)
DATA = os.path.join(LOCAL, "ChostiDiskCleanup")            # settings and log of the .exe
REG = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ChostiDiskCleanup"
MENU = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs")
PAGE = "https://github.com/chosti-factor/chosti-disk-cleanup"
NEWEST = "https://api.github.com/repos/chosti-factor/chosti-disk-cleanup/releases/latest"
MUTEX = "ChostiDiskCleanup.Running"
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def number(text):
    return tuple(int(n) for n in re.findall(r"\d+", text)[:4])


def installed():
    """(version, .exe) of the installed copy, or (None, '')."""
    if not IS_WIN:
        return None, ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG) as k:
            ver, folder = (str(winreg.QueryValueEx(k, n)[0]) for n in ("DisplayVersion", "InstallLocation"))
    except OSError:
        return None, ""
    exe = os.path.join(folder, EXE)
    return (ver, exe) if os.path.isfile(exe) else (None, "")


def is_setup(path):
    """The installer is the same program under another name: Chosti-Disk-Cleanup-Setup.exe."""
    return "setup" in os.path.basename(path).lower()


def same(a, b):
    return bool(a and b) and os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def shortcut(path, exe):
    script = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:CH_LNK);$s.TargetPath=$env:CH_EXE;"
              "$s.WorkingDirectory=$env:CH_DIR;$s.Description='Find out what fills your drives and clean it up';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=60, check=True,
                   capture_output=True, creationflags=HIDDEN,
                   env=dict(os.environ, CH_LNK=path, CH_EXE=exe, CH_DIR=os.path.dirname(exe)))
    if not os.path.isfile(path):
        raise OSError(f"the shortcut {path} was not made")


def desktop():
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)       # also right when OneDrive moved it
    return buf.value


def put_exe(source):
    """Copies the program into place. A running copy cannot be overwritten, but it can be renamed."""
    os.makedirs(FOLDER, exist_ok=True)
    exe, new, old = (os.path.join(FOLDER, EXE + x) for x in ("", ".new", ".old"))
    shutil.copyfile(source, new)
    if os.path.exists(exe):
        if os.path.exists(old):
            try:
                os.remove(old)
            except OSError:
                old = os.path.join(FOLDER, f"{EXE}.{int(time.time())}.old")
        os.replace(exe, old)
        try:
            os.replace(new, exe)
        except OSError:
            os.replace(old, exe)                   # put the working version back
            raise
    else:
        os.replace(new, exe)
    tidy()
    return exe


def tidy():
    """Removes what an earlier update left behind, as far as it is no longer in use."""
    try:
        for name in os.listdir(FOLDER):
            if name.startswith(EXE + ".") and name.endswith((".old", ".new")):
                try:
                    os.remove(os.path.join(FOLDER, name))
                except OSError:
                    pass
    except OSError:
        pass
    shutil.rmtree(os.path.join(DATA, "update"), ignore_errors=True)


def install(source, version, on_desktop=False):
    """Installs or updates. Returns the installed .exe."""
    exe = put_exe(source)
    shortcut(os.path.join(MENU, TITLE + ".lnk"), exe)
    if on_desktop:
        shortcut(os.path.join(desktop(), TITLE + ".lnk"), exe)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG) as k:
        for name, val in (("DisplayName", TITLE), ("DisplayVersion", version), ("Publisher", "chosti-factor"),
                          ("DisplayIcon", exe), ("InstallLocation", FOLDER), ("UninstallString", f'"{exe}" --uninstall'),
                          ("InstallDate", time.strftime("%Y%m%d")), ("URLInfoAbout", PAGE)):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
        for name, val in (("NoModify", 1), ("NoRepair", 1), ("EstimatedSize", os.path.getsize(exe) // 1024)):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, val)
    log.info("installed version %s in %s", version, FOLDER)
    return exe


def start(exe, *args):
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"        # the new copy must unpack its own files
    subprocess.Popen([exe, *args], cwd=os.path.dirname(exe), close_fds=True)


def mark_running():
    """Lets the uninstaller see that the app is open. Windows forgets the mark when the app closes."""
    return ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX)


def only_setup(title):
    """False if the installer is already open; then that window comes to the front."""
    kernel, user = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.windll.user32
    ctypes.set_last_error(0)
    kernel.CreateMutexW(None, False, MUTEX + ".Setup")          # Windows forgets it when the installer closes
    if ctypes.get_last_error() != 183:                          # 183 = it exists already
        return True
    user.FindWindowW.restype = ctypes.c_void_p
    window = user.FindWindowW(None, title)
    if window:
        user.SetForegroundWindow(ctypes.c_void_p(window))
    return False


def is_running():
    h = ctypes.windll.kernel32.OpenMutexW(0x00100000, False, MUTEX)
    if h:
        ctypes.windll.kernel32.CloseHandle(h)
    return bool(h)


def uninstall(with_data):
    """Removes exactly what install() made. with_data: also the settings, the log and the duplicate memory."""
    _, exe = installed()
    for place in (MENU, desktop()):
        link = os.path.join(place, TITLE + ".lnk")
        if os.path.isfile(link):
            os.remove(link)
    if with_data:
        for h in log.handlers[:]:
            h.close()
            log.removeHandler(h)
        for sub, names in (("logs", r"chosti_disk_cleanup\.log(\.\d+)?"), ("", r"settings\.json|duplicate_checks\.json.*")):
            folder = os.path.join(DATA, sub)
            if os.path.isdir(folder):
                for name in os.listdir(folder):
                    if re.fullmatch(names, name):
                        try:
                            os.remove(os.path.join(folder, name))
                        except OSError:
                            pass
        shutil.rmtree(os.path.join(DATA, "update"), ignore_errors=True)
        for folder in (os.path.join(DATA, "logs"), DATA):
            try:
                os.rmdir(folder)                   # only works when nothing else is in it
            except OSError:
                pass
    tidy()
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG)
    except FileNotFoundError:
        pass
    if exe and not same(exe, sys.executable):
        os.remove(exe)
        os.rmdir(os.path.dirname(exe))


def delete_self():
    """Last step of uninstalling. A program cannot delete its own .exe, so a hidden command waits until it has closed."""
    exe = sys.executable
    if not same(exe, os.path.join(FOLDER, EXE)):
        return
    cmd = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")
    subprocess.Popen(f'"{cmd}" /d /c "(for /l %i in (1,1,60) do @if exist "{exe}" (ping -n 2 127.0.0.1 >nul & '
                     f'del /f /q "{exe}" >nul 2>nul)) & rmdir "{os.path.dirname(exe)}""',
                     cwd=os.environ.get("SystemRoot", "C:\\"), creationflags=HIDDEN, close_fds=True)


# ---- updates -------------------------------------------------------------
def _curl(*args, timeout):
    """Windows' own download tool; it checks the website's certificate."""
    curl = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
    r = subprocess.run([curl, "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
                        "--proto-redir", "=https", "--user-agent", "Chosti-Disk-Cleanup", *args],
                       capture_output=True, timeout=timeout, creationflags=HIDDEN)
    if r.returncode:
        raise OSError(r.stderr.decode("utf-8", "replace").strip() or f"curl error {r.returncode}")
    return r.stdout


def newest():
    """(version, address, SHA-256) of the newest release on GitHub."""
    d = json.loads(_curl("--max-time", "20", NEWEST, timeout=30))
    ver = ".".join(map(str, number(d["tag_name"])))
    for a in d.get("assets", []):
        digest = a.get("digest") or ""
        url = a.get("browser_download_url") or ""
        if a.get("name") == EXE and re.fullmatch(r"sha256:[0-9a-f]{64}", digest) and url.startswith(PAGE + "/releases/download/"):
            return ver, url, digest[7:]
    raise ValueError("the newest release has no program file with a checksum")


def download(url, digest):
    """Downloads the new .exe and returns its path, only if it is exactly the published file."""
    folder = os.path.join(DATA, "update")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, EXE)
    _curl("--max-time", "600", "--max-filesize", "104857600", "--output", path, url, timeout=630)
    with open(path, "rb") as f:
        got = hashlib.sha256(f.read()).hexdigest()
    if got != digest:
        os.remove(path)
        raise ValueError("the download does not match the published checksum, so it was thrown away")
    return path
