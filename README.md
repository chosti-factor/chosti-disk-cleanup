# Chosti Disk Cleanup

**Finds out what is really filling your Windows drives, and what is safe to delete.**

- **Clean Up Files:** junk, duplicates, old installers and leftovers of removed apps, grouped by how safe they are to delete, with
  the biggest first. Files go to the Recycle Bin by default.
- **Where Is My Space?** accounts for all the space used on a drive, including what Windows' own Storage page does not explain.
- **List Apps & Games** shows everything installed on all your drives, biggest first.
- **List All Folders by Size** shows what takes up the space in any drive or folder.

Nothing is deleted until you tick it and confirm.

**[Download the latest version](https://github.com/chosti-factor/chosti-disk-cleanup/releases/latest)** for Windows 10 or 11 (64-bit). It is free, and needs no Python.

## Running it

**The easy way:** get one of these two files from the
[latest release](https://github.com/chosti-factor/chosti-disk-cleanup/releases/latest) and double-click it. Neither needs
Python. Windows 10 or 11, 64-bit.

| | `Chosti-Disk-Cleanup-Setup.exe` (installer) | `Chosti-Disk-Cleanup.exe` (just run it) |
|---|---|---|
| What happens | Installs the app in `%LOCALAPPDATA%\Programs`, with a Start menu shortcut and an entry in Windows' list of apps. No administrator rights needed | The app opens. Nothing is installed |
| Update | Press **Updates** in the app, or run a newer installer. Your settings stay | Press **Updates** to see if there is a newer one; it opens the download page |
| Remove | Windows Settings > Apps > Installed apps > Chosti Disk Cleanup > Uninstall | Delete the file and the folder `%LOCALAPPDATA%\ChostiDiskCleanup` (settings and log) |

The title of the window shows which version you have. The app only goes online when you press **Updates**. It then asks GitHub for the newest version, and the installed app downloads it
only if you say yes. The download is installed only if it matches the checksum GitHub publishes for it.

The .exe is not signed, because certificates cost money. Windows may therefore show "Windows protected your PC" the first
time. If you downloaded it from the page above, choose **More info**, then **Run anyway**. The release page lists the file's
SHA-256, so you can check that your download is complete and unchanged.

**Don't trust a ready-made .exe?** Good habit. All the code is here to read, and you can
[build the same .exe yourself](#build-the-exe-yourself) in a few minutes, or run the code directly:

1. Install Python 3 from https://www.python.org/downloads/ (tick **"Add python.exe to PATH"**).
   Nothing else is needed: it uses only Python's built-in libraries.
2. Double-click **`Chosti Disk Cleanup.bat`**, or run `python disk_cleanup.py`.
   - To also clean Windows Update leftovers, `C:\Windows\Temp` and system logs,
     right-click `Chosti Disk Cleanup.bat` (or the .exe) and choose **Run as administrator**.

## How to use

The window reads from top to bottom: what you want to do, on which drive, with which settings, then the results. Blue buttons start something, and the red one stops it. A moving icon shows that the app is
working (it stands still if you switched off animation effects in Windows).

1. Choose **Clean Up Files** at the top. The other three buttons are explained under "The other functions".
2. Pick a drive (or **Browse...** to a folder), change **What to look for** if you like, and press **Scan**.
   The bar next to the drive shows how full it is: green up to 75%, yellow above that, red from 90%.
3. Open a category with the arrow to see its files. Tick files by clicking the ☐ box
   (or select rows and press **Space**). Ticking a category ticks everything in it.
   **Tick all 'Safe' categories** is the one-click option.
4. Double-click a file to show it in Explorer. Right-click it to open it or copy its path.
5. Press **Clean ticked files**. By default files go to the **Recycle Bin**, so you
   can still restore them. Empty the Recycle Bin to actually free the space.

## Text size and administrator

- The **Text size** slider at the bottom right makes everything bigger or smaller (also Ctrl and +, - or 0).
  It stops at the biggest size that fits your screen, and is remembered.
- Without administrator rights some files are invisible to the scan or cannot be deleted. **Quit and restart as
  administrator** (in the window before each scan, and under **Tips**) starts the app again with those rights.

## Categories

| Category | Risk | What it finds |
|---|---|---|
| Temporary files | Safe | Anything in `Temp`/`tmp` folders, `.tmp .partial`, `~$` Office lock files, `Thumbs.db` |
| Browser caches | Safe | Edge, Chrome, Firefox... Not history, cookies or passwords |
| Game launcher caches | Safe | Steam, Epic, Ubisoft, GOG... Not games or saves |
| Graphics shader caches | Safe | Rebuilt automatically; games may stutter at first |
| Developer package caches | Safe | pip, NuGet, npm, Python `__pycache__`... |
| Other app caches | Safe | Cache folders of all other programs, Explorer thumbnail cache |
| Windows Update leftovers | Safe | `C:\Windows\SoftwareDistribution\Download` and downloaded updates kept to share with other PCs (needs administrator) |
| Crash dumps | Safe | `.dmp`, crash-dump folders and `C:\Windows\MEMORY.DMP`. Keep them while investigating a crash |
| Logs | Safe | `.log`, `.etl`, `C:\Windows\Logs` (needs administrator), OneDrive logs. Not Windows' event logs: Windows does not let them be deleted |
| Old installers & app versions | Safe | Installers of programs not found on this PC, old NVIDIA downloads, old Discord versions |
| Clipchamp videos & projects | Review | Better removed inside Clipchamp; deleting the files can break projects |
| Duplicate files | Review | Identical content. The newest (most recently modified) copy is kept and not listed; the older copies are listed. Rest the mouse on one to see where the copy that stays is |
| Installers & archives | Review | `.msi .iso .msix ...` anywhere, plus `.exe .zip .rar .7z` in Downloads |
| Steam leftovers | Review | Games downloaded with Steam's console, folders of games no longer installed, game files copied to the wrong folder. Grouped, so you can tick each one separately |
| Old downloads | Review | Files in Downloads neither changed nor created on this PC for 90 days. May include unpacked mods or documents |
| Windows setup logs | Review | `C:\Windows\Panther`. Keep until you are happy with the latest Windows update |
| Driver installer leftovers | Review | `C:\NVIDIA`, `C:\AMD`, `C:\Intel`. A driver repair may ask for them |
| Leftovers of removed apps | Review | Folders of programs that are gone, or that match no installed app and have not changed for 180 days. A guess, so check them |
| Office add-in files | Review | Extras that run inside Word, Excel, Outlook... Office downloads the ones it needs again |
| Edge browser data (not cache) | Careful | Extensions, website data, profile backups. Never your current passwords, cookies, history or bookmarks |
| OneDrive files | (shown only) | Never deletable here: that would also delete them from the cloud. Use "Free up space" in Explorer |
| Space with no partition | (shown only) | Part of the same disk that belongs to no drive. On an SSD often set aside on purpose ("over-provisioning"). Shown when you scan a whole drive |
| Setup files of installed apps | Review | `.exe` installers and update packages of programs you still have. Only needed to install them again |
| Windows installers (.msi) of installed apps | Careful | Windows can ask for this file to repair, update or uninstall the program |
| Mods no game uses | Review | Vortex mods that are not connected to any game, and mods switched off in every Mod Organizer profile |
| Files of installed games & apps | Careful | Large, old or duplicate files inside the folders of installed games, apps and mod setups. Uninstall the game instead |
| Backup copies | Review | `.bak .old`. Some are the only backup of a save game or settings file |
| App data in cache-like folders | Careful | Looks like cache or logs but may be real data: Store apps' `LocalCache`, cache folders outside the usual app locations (such as a mod manager's downloads), website data and sign-ins, small databases |
| Large files | Review | Bigger than the size you set (default 500 MB). Files of games the app recognises are listed separately. Check each one |
| Old files | Review | Not changed for N days (default 2 years) and at least the size you set (default 50 MB). Can be documents or photos you want to keep |
| Windows Defender files | Dangerous | Your antivirus' own files. Listed for information only: do not delete |

Every yellow and red category also shows a low, medium or high risk. Rest the mouse on it to read what can go wrong. Yellow starts
with the low risks. Before anything is deleted, the app names the risks of what you ticked.

## The other functions

- **List Apps & Games** lists installed programs and games (Windows, Steam, Epic, Microsoft Store/Xbox), biggest
  first. **Uninstall...** asks you, then opens the app's own uninstaller, its launcher or Windows Settings. It
  warns you when other apps or games are inside the same folder.
- **Where Is My Space?** accounts for all the space used on a drive. It matches every folder to an installed
  app, Windows or your own files, and puts what nothing explains at the top: forgotten Steam downloads, what
  uninstalled games left behind, folders of removed programs. It also says when a game's folder holds much more than
  its launcher reports. **Remove...** works only for Steam leftovers (console downloads, folders of games that are no
  longer installed, game files copied to the wrong folder). It asks first, and says when they cannot go to the Recycle Bin.
  Sizes are what files really take on the disk: a file with two names counts once, and compressed or partly downloaded
  files count for what they use. **Not readable** is the space no file explains. It shrinks when you run as administrator.
  Without those rights, a window first offers to restart as administrator; the app then analyzes the same drive by itself.
- **List All Folders by Size** shows every folder and big file on the chosen drive or folder by size, including Windows
  and Program Files. It is for looking only: nothing can be deleted there.

## Built-in safety

- It never scans `C:\Windows` (except the junk folders above), `Program Files`,
  `ProgramData\Package Cache`, `System Volume Information`, the Recycle Bin, `Windows.old`,
  `.git` folders, or `pagefile.sys` and `hiberfil.sys`.
- It doesn't follow junctions or symlinks, and it skips OneDrive "online-only" files
  and OneDrive folders, since deleting those would delete them from the cloud too.
- Nothing is deleted until you tick it **and** confirm.
- Next to the drive, the window shows how much is in the Recycle Bin (all drives). **Empty...** deletes it for good, after
  asking you.
- Before each scan, a "Before you scan" window names the browsers and game launchers that are still
  open and gives a few tips. **Close them for me** asks those programs to close normally; it only forces one to close
  if you agree. You can turn it off there; the **Tips** button brings it back.
- If the ticked files do not fit in the Recycle Bin, nothing is deleted until you choose: delete them
  permanently, or go back and tick fewer.
- Right before a duplicate is deleted, it is compared byte by byte with the newer copy that stays. If that copy changed, is gone, or
  is ticked for deletion too, the duplicate is kept.
- Files that are in use are skipped, and you get a list of them at the end.
- Files that cannot go to the Recycle Bin (path of 260 characters or more, too big for the Bin, or
  on a drive without one) are left alone and listed at the end with the reason.

To remove `Windows.old` (a previous Windows version), use Windows' own
*Settings → System → Storage → Temporary files*.

## Speed

On an SSD the app reads folders and compares files with several threads at once; on a spinning hard disk it uses one, because more
would slow the disk down. It also remembers the result of each duplicate check, so a later scan only reads files that are new or
changed. That memory is a file called `duplicate_checks.json` next to the settings. It stays on your PC, holds file paths, sizes, dates
and checksums, and can be deleted at any time.

## Log file (for diagnosing problems)

Everything the program does is written to `logs\chosti_disk_cleanup.log`, next to
`disk_cleanup.py`. Click **Open log** in the app to find it. If that folder can't be
written to, the log goes to `%LOCALAPPDATA%\ChostiDiskCleanup\logs` instead. The .exe always uses that second folder.

The log records:
- **Start-up:** version, Python, Windows version, whether you're running as administrator.
- **Each scan:** folder, options, duration, what was skipped and why, folders that couldn't
  be read, every duplicate set (which copy is kept), and totals per category.
- **Each clean-up:** every file deleted or sent to the Recycle Bin, and every failure with
  its reason (for example "in use" or "Permission denied").
- **Crashes:** any error, with its full technical details (traceback).

**Detailed log** (on by default) adds the per-folder and per-duplicate lines. Turn it off
for smaller logs. The log rotates automatically: at most 5 files of 5 MB each.
If something goes wrong, send the log file.

## Build the .exe yourself

You get the same program, made on your own PC from the code you can read here.

1. Install Python 3 for Windows from https://www.python.org/downloads/ (tick **"Add python.exe to PATH"**).
2. Get the code: on the GitHub page choose **Code > Download ZIP** and unpack it, or use
   `git clone https://github.com/chosti-factor/chosti-disk-cleanup.git`.
3. Open the folder in Explorer, click the address bar, type `powershell` and press Enter.
4. Run these commands. They put the two build tools in a separate folder, so your own Python stays as it is:

   ```powershell
   python -m venv build-tools
   .\build-tools\Scripts\python -m pip install pyinstaller pillow
   .\build-tools\Scripts\python build_exe.py
   ```

5. Your program is `dist\Chosti-Disk-Cleanup.exe`, and the installer is next to it. It is the same file under another name: with
   "Setup" in its name the program installs itself. You can delete the `build-tools` and `build` folders.

[PyInstaller](https://pyinstaller.org) packs the code and Python into one file; [Pillow](https://python-pillow.org) draws the
icon. The short script [build_exe.py](build_exe.py) shows exactly what goes in. The published .exe is made with the same script.

Your file will have a different SHA-256 than the published one. That is normal: every build contains its own build time, and
your versions of Python and the tools may differ.

## What changed

See [CHANGELOG.md](CHANGELOG.md).

## License

MIT. See [LICENSE](LICENSE). The .exe also contains Python and Tcl/Tk, which have their own free licenses
(`Third-party-licenses.txt` on the release page).
