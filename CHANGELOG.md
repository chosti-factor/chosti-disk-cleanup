# Changelog

What changed in each version, newest first. Versions before 1.12 were not published.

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
