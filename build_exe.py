#!/usr/bin/env python3
"""Makes dist\\Chosti-Disk-Cleanup.exe, one file that runs on Windows without Python, and the installer next to it.

Run on Windows:   python build_exe.py
Needs two extra packages, only for building:   pip install pyinstaller pillow
"""
import glob
import hashlib
import os
import re
import shutil
import sys

import PyInstaller.__main__
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
WORK, DIST = os.path.join(HERE, "build"), os.path.join(HERE, "dist")
NAME = "Chosti-Disk-Cleanup"


def draw_icon(path):
    """A white broom on a blue rounded square, drawn here so no font or picture has to be included."""
    s = 1024
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=205, fill="#0067c0")
    broom = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    b = ImageDraw.Draw(broom)
    b.rounded_rectangle((482, 90, 542, 520), radius=30, fill="white")                  # handle
    b.rounded_rectangle((392, 490, 632, 580), radius=34, fill="white")                 # band
    b.polygon([(400, 612), (624, 612), (712, 900), (312, 900)], fill="white")          # brush
    for x, dx in ((456, -34), (512, 0), (568, 34)):
        b.line((x, 700, x + dx, 905), fill="#0067c0", width=20)
    broom = broom.rotate(-40, resample=Image.BICUBIC, center=(512, 512))
    img.alpha_composite(broom)
    img.resize((256, 256), Image.LANCZOS).save(path, sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)])


def version_file(path, version):
    nums = (version.split(".") + ["0", "0", "0"])[:4]
    four = ", ".join(nums)
    strings = {"CompanyName": "chosti-factor", "FileDescription": "Chosti Disk Cleanup", "FileVersion": version,
               "ProductName": "Chosti Disk Cleanup", "ProductVersion": version, "InternalName": NAME,
               "OriginalFilename": NAME + ".exe", "LegalCopyright": "(c) 2026 chosti-factor, MIT license"}
    table = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"VSVersionInfo(ffi=FixedFileInfo(filevers=({four}), prodvers=({four})), kids=["
                f"StringFileInfo([StringTable('040904B0', [{table}])]), "
                "VarFileInfo([VarStruct('Translation', [1033, 1200])])])")


def main():
    with open(os.path.join(HERE, "disk_cleanup.py"), encoding="utf-8") as f:
        version = re.search(r'^APP_VERSION = "([\d.]+)"', f.read(), re.M)[1]
    os.makedirs(WORK, exist_ok=True)
    os.makedirs(DIST, exist_ok=True)
    icon, info = os.path.join(WORK, "app.ico"), os.path.join(WORK, "version.txt")
    draw_icon(icon)
    version_file(info, version)
    PyInstaller.__main__.run([
        os.path.join(HERE, "disk_cleanup.py"), "--onefile", "--windowed", "--noconfirm", "--clean", "--noupx",
        "--name", NAME, "--icon", icon, "--version-file", info,
        "--distpath", DIST, "--workpath", WORK, "--specpath", WORK,
        "--exclude-module", "send2trash", "--exclude-module", "PIL", "--exclude-module", "numpy",
        "--exclude-module", "_ssl", "--exclude-module", "_hashlib"])      # no OpenSSL needed: Python has its own hashes
    # Python and Tcl/Tk are inside the .exe, so their licenses go along with it
    tk = glob.glob(os.path.join(sys.base_prefix, "tcl", "tk*", "**", "license.terms"), recursive=True)
    with open(os.path.join(DIST, "Third-party-licenses.txt"), "w", encoding="utf-8") as out:
        for title, path in (("Python", os.path.join(sys.base_prefix, "LICENSE.txt")), ("Tcl/Tk", tk[0])):
            with open(path, encoding="utf-8", errors="replace") as f:
                out.write(f"===== {title} =====\n\n{f.read()}\n\n")
    exe = os.path.join(DIST, NAME + ".exe")
    with open(exe, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    shutil.copyfile(exe, os.path.join(DIST, NAME + "-Setup.exe"))      # the same program: this name makes it the installer
    print(f"\nversion {version}: {exe}  {os.path.getsize(exe) / 1048576:.1f} MB\nSHA-256 {digest}")


if __name__ == "__main__":
    main()
