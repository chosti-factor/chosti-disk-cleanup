# Changelog

What changed in each version, newest first. Versions before 1.12 were not published.

## 2.0.3 (2026-12-13)
- Windows' event logs and the logs of Windows Update's repair service are no longer listed, because Windows does not let anyone delete them.

## 2.0.2 (2026-12-13)
- **How full is the drive?** Next to the chosen drive you see its name and a bar: green up to 75% full, yellow above that, red from 90%.
  List Apps & Games shows all your drives.
- At large text sizes the button "Show in folder" is no longer cut off.
- The version number is in the title of the window, and appears when you rest the mouse on **Updates**.

## 2.0.1 (2026-12-13)
- The installer can no longer be open twice. After an extra double-click, a second window stayed open behind the first one.
- The running window and the installed app now have the same identity for Windows, so a taskbar button belongs to its shortcut.

## 2.0 (2026-12-13)
- **Installer:** there are two downloads now. `Chosti-Disk-Cleanup-Setup.exe` installs the app for your Windows account, with a Start
  menu shortcut and an entry in Windows Settings > Installed apps. `Chosti-Disk-Cleanup.exe` just runs, as before.
- **Updates button:** asks GitHub for the newest version, only when you press it. The installed app can install it for you.
- **New look** in the style of Windows 11: its font, rounded corners, more room, and everything lined up.
- **Long names and paths can be read:** the lists scroll sideways when an opened category does not fit in the window.
- **Moving icons** show that the app is working: a magnifier while scanning, a broom while cleaning, a turning arrow elsewhere.
- **Risk explained:** yellow and red categories show a low, medium or high risk. Rest the mouse on one to read what can go wrong.
  The question before deleting names the risks too. Within yellow, the lowest risk comes first.
- **New red category "Files of installed games & apps":** large, old and duplicate files that your games, apps and mod setups need.
  They used to be listed between the files to review.
- **New yellow category "Mods no game uses":** Vortex mods not connected to any game, and mods that are off in every Mod Organizer profile.
- Other large files and old files moved from red to yellow: big or old does not mean risky, only worth a look.
- `.exe` installers of apps you still have are yellow now. `.msi` installers stay red, because Windows can ask for them.
- "Explain this drive" is now called "Analyze this Drive". In the results, the column "Folder" is now "Risk / Location".
- Duplicates: the column "Kept copy" is now "Duplicate of (this one stays)" and only appears while you look at duplicates. You can also
  rest the mouse on one to see which copy stays, or right-click it to show that copy.
- The tips before a scan have a title, and the one about administrator rights moved up. The refresh button next to Browse says what it is.
- The question above the main buttons is gone, which leaves more room for the list.

## 1.17 (2026-12-13)
- **Faster:** folders are read and files are compared with several threads on an SSD. On the test PC a scan takes less than half
  the time it did, and "Explain this drive" about two thirds. On a spinning hard disk the app still uses one thread, which is best there.
- **Duplicate checks are remembered** between scans, so only new or changed files are read again.
- **Safer:** right before a duplicate is deleted, it is compared byte by byte with the newer copy that stays. It is kept if the newer
  copy changed, is gone, or is ticked for deletion too.
- The main function buttons are bigger and shaded. Buttons that start something are blue, Stop is red.
- At large text sizes the list now shrinks before the buttons do, so "Clean ticked files" is never cut off.

## 1.16 (2026-12-13)
- First one-click `Chosti-Disk-Cleanup.exe`: no Python needed. `build_exe.py` makes it.
- The app never lists its own files for deletion.

## 1.15 (2026-12-13)
- A window before "Explain this drive" offers to restart as administrator; the app then explains the same drive by itself.
- OneDrive files and disk space with no partition are shown, for information only.
- Microsoft Store apps are counted in the space report without administrator rights too.

## 1.14 (2026-12-13)
- New window order: what to do, on which drive, with which settings, then the results.
- The space report uses the real size on disk, counts files with two names once, and includes OneDrive files on this PC.
- Scan can list downloaded updates that Windows keeps to share with other PCs (as administrator).

## 1.13 (2026-12-13)
- Text and button size slider. Pop-ups scroll when they do not fit the screen.
- "Quit and restart as administrator" button.

## 1.12 (2026-12-13): first version on GitHub
- Lists leftovers of removed apps, Office add-in files and Edge data that is not cache.
- Welcome window and Windows 11 icons.

## 1.11
- Tells installers of programs you still have from installers of programs that are gone.
- Old NVIDIA downloads, old Discord versions, OneDrive logs, old Windows event logs and Clipchamp projects.

## 1.10
- "Close them for me" closes open browsers and game launchers before a scan.

## 1.9
- Scan also lists Steam leftovers. Categories are sorted by size within each colour.
- Asks first when the ticked files do not fit in the Recycle Bin.

## 1.8
- Steam leftovers can be removed from "Where Is My Space?". Space with no partition is listed.

## 1.5 to 1.7
- New: "Where Is My Space?", the list of apps and games, and all folders by size.
- New categories: Windows setup logs and old downloads.

## 1.4
- Caches split by kind, crash dumps apart from logs, driver leftovers. Recycle Bin size and "Empty..." button.

## 1.3
- Fits high-resolution screens. "Before you scan" window. Backup copies, app data and Windows Defender files got their own categories.

## 1.2
- **Fixed:** files with very long paths, or too big for the Recycle Bin, could be deleted for good while the app said they were recycled.
  The app now checks that every file really arrived in the Bin.

## 1.1
- First version: scans a drive or folder, groups files by category, biggest first.
