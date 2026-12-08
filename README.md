# mac-disk

A privacy-preserving report of where storage goes on a Mac, organised like
**System Settings → General → Storage**, with a focus on macOS and app state.

## What it reports

- The Mac's model, chip, core count and memory
- Disk capacity, used, free, purgeable space, local Time Machine snapshots and APFS volumes
- Totals per Storage Settings category (Applications, Developer, Documents, Photos, System Data, ...), compared with the figures Storage Settings shows
- Each installed app with its size, plus its data in `~/Library` (Containers, Caches, Application Support)
- Developer footprint (Xcode, simulators, Homebrew, package caches), wherever macOS files it
- macOS components (Siri, dictation, language data, ...) and Apple Intelligence models, plus `/private/var/db` by folder
- Personal files by **extension only**
- Candidates for reclaiming space. It never deletes anything.
- Optionally (`--by-origin`), a standalone HTML page estimating how much is macOS, apps, your
  data and app caches, with the rules used

## Privacy model

- Names are emitted only for allowlisted locations: system folders, `/Applications`,
  and the app-data folders in `~/Library`, which are named by app or bundle ID.
- Documents, Desktop, Downloads, other home folders, other user accounts, and the contents of
  Photos, Mail, Messages and cloud drives appear as **totals only**.
- iCloud (`~/Library/Mobile Documents`) and third-party cloud drives (`~/Library/CloudStorage`)
  are each a single total, with no folder names and no breakdown by file type.
- Symlinks are never followed, so a link such as `~/Applications → elsewhere` cannot expose
  names from outside the scanned folders. This includes app bundles: an `Info.plist`,
  `Contents` folder or `.app` that is a symlink is not read.
- The scan path is passed to `osascript` as an argument, never as part of the script.
- Hardware details are limited to model, chip, cores and memory. The serial number, hardware
  UUID and part number are never read into the output.

## Running as root

Some system folders (`/private/var/db`, parts of `/private/var/folders`, other users' homes)
can only be read as root, and some (Mail, Messages, Safari) also need your terminal app to have
Full Disk Access (System Settings → Privacy & Security). A few folders, including the Apple
Intelligence models, the Spotlight index and the Rosetta cache, are protected by System
Integrity Protection and can't be read even then. To include the rest:

```bash
cd mac-disk && sudo "$(command -v python3)" -m macdisk --read-settings
```

- `sudo` resets `PATH`, so the full path to `python3` is passed in.
- `--read-settings` still reads the Storage window as you, not as root. To use a figures file
  instead, pass `--apple reports/apple-figures.json`.
- The scan still describes *your* home folder (from `SUDO_USER`), and the report files are
  handed back to you, not left owned by root.
- Root doesn't bypass macOS privacy controls: Terminal still needs Full Disk Access. Folders
  protected by System Integrity Protection stay unreadable even as root.
- Other users' homes are still reported only as one total ("Other user accounts").

## Scan scope

By default the scan starts at the Data volume's root (`/System/Volumes/Data`). Volume
figures (macOS, swap, and space no folder accounts for) are included only in that case.
With `--root` pointing at a subfolder or another volume, the report shows measured
folders only, so it doesn't double-count or attribute the rest of the volume to the scan.
- The username, home path, computer names and email addresses are redacted from all output.
- A final guard refuses to write the report if a name from a personal folder appears as a path
  segment in any output field built from the filesystem (`cli.find_leaks`). A separate check
  scans the whole output for the username, computer names and email addresses
  (`Redactor.assert_clean`).
- Reports are written to `reports/`, which is gitignored.
- Each run's folder also holds a shareable zip, `mac-storage-report-<date-time>.zip`, with
  `SUMMARY.md` (disk at a glance and the comparison with Storage Settings), `comparison.csv`,
  `report.md`, `data.json`, the Storage Settings figures when supplied, the storage-by-origin
  page with `--by-origin`, and this README and
  `METHODOLOGY.md`. Everything in it passes the same leak checks as the report.

## Usage

The most complete report: run as root, read the Storage Settings figures from the window,
and write the shareable zip. Your terminal needs Full Disk Access and the Accessibility
permission described below.

```bash
cd mac-disk && sudo "$(command -v python3)" -m macdisk --read-settings
```

The last line printed shows where the report and the zip were written (`reports/<date-time>/`).

Other ways to run it:

```bash
python3 -m pytest -q                     # tests use a fake filesystem with decoy names
python3 -m macdisk --read-settings       # without sudo: root-only system folders are skipped
python3 -m macdisk --apple reports/apple-figures.json   # figures typed into a file instead
```

Add `--by-origin` to any of these to also write `storage-by-origin.html`: a standalone page
(no scripts, nothing loaded from the internet) that sorts the same measurements into macOS,
apps and app data, your data, and app caches, with the rule for each bucket and its largest
locations. Open it in any browser. It is added to the zip too. See METHODOLOGY.md for the rules.

While it runs, a status line on stderr shows elapsed time, files and bytes scanned so far,
and the area being scanned. Areas are shown with the same allowlisted labels the report uses.
Pass `--quiet` to turn it off. A full scan can take several minutes. Ctrl+C stops it
without writing anything.

For the "Storage Settings shows" column, either let the scan read the figures itself:

```bash
python3 -m macdisk --read-settings
```

This opens System Settings → General → Storage, waits for it to finish calculating
(up to 4 minutes), and reads each category's size from the window with the macOS
Accessibility API. Your terminal app needs permission to control the computer: System Settings →
Privacy & Security → **Accessibility** (called **Device Control and Data Access** on newer
macOS). Add the terminal with **+**, then quit and reopen it. Only category names and sizes are kept, and they are saved as
`storage-settings-figures.json` next to the report. It works with English-language System Settings;
if it fails, the scan carries on and says why.

Or copy `apple-figures.example.json` to `reports/apple-figures.json`, fill it in by hand,
and pass it with `--apple`. With both options, figures read from the window take precedence
and the file fills any gaps.

Give the app running the scan **Full Disk Access** (System Settings → Privacy & Security)
for complete numbers. Without it, protected folders are counted as unreadable.
`sudo` is optional; it adds the root-only system folders (see "Running as root").
