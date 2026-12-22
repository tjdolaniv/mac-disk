# mac-disk

A privacy-preserving report of where storage goes on a Mac, organised like
**System Settings → General → Storage**, with a focus on macOS and app state.
It only reads; it never deletes anything.

## What it reports

- The Mac's model, chip, core count and memory
- Disk capacity, used, free, purgeable space, local Time Machine snapshots and APFS volumes
- Totals per Storage Settings category (Applications, Developer, Documents, Photos, System Data, ...), compared with the figures Storage Settings shows
- Each installed app with its size, plus its data in `~/Library` (Containers, Caches, Application Support)
- Developer footprint (Xcode, simulators, Homebrew, package caches), wherever macOS files it
- macOS components (Siri, dictation, language data, ...) and Apple Intelligence models, plus `/private/var/db` by folder
- Personal files by **extension only**
- Candidates for reclaiming space
- Optionally (`--by-origin`), a standalone HTML page estimating how much is macOS, apps, your
  data and app caches, with the rules used
- Separately (`--memory`), a memory report: Activity Monitor's Memory figures sampled over a
  minute or two, memory pressure, swapping, and which apps use the most memory

## Requirements

Nothing to install with `pip`: it uses only the Python standard library and tools built into
macOS (`diskutil`, `tmutil`, `df`, `vm_stat`, `sysctl`, `system_profiler`, `osascript`).

It needs Python 3.9 or later. The `python3` that comes with macOS (3.9) works. On a freshly
installed Mac, the first time you run `python3` macOS offers to install the **Command Line
Developer Tools**, which include it; accept, wait for the install, then run the command again.
The tests also need `pytest` (`python3 -m pip install --user pytest`).

## Usage

Run every command from the `mac-disk` folder (the folder this README is in).

The most complete report runs as root and reads the Storage Settings figures from the window:

```bash
sudo "$(command -v python3)" -m macdisk --read-settings
```

Or let the wrapper script do it (it runs from the right folder and passes extra flags through,
for example `./run-report.sh --by-origin` or `./run-report.sh --memory`):

```bash
./run-report.sh
```

Other ways to run it:

```bash
python3 -m macdisk --read-settings                      # without sudo: root-only system folders are skipped
python3 -m macdisk --apple reports/apple-figures.json   # Storage Settings figures typed into a file instead
python3 -m pytest -q                                    # tests; they use a fake filesystem with decoy names
```

Add `--by-origin` to either scan command to also write `storage-by-origin.html` (see "Output").

### Cleaning up caches and generated content

The report never deletes anything. A separate script does, and only for a fixed list of caches
and build output, measured live and run as **your own user** (it refuses to run under `sudo`).
Everything it finds is sorted into three tiers, and a dry run shows all three:

```bash
./clean.sh                          # dry run: every tier, with sizes; deletes nothing
./clean.sh --apply                  # tier 1 only, one confirmation for the whole group
./clean.sh --apply --dev            # also tier 2, item by item (y/n/a=all/q=quit)
./clean.sh --apply --dev --risky    # also tier 3, each needs a typed word
```

| Tier | What | Checked before it is offered |
|---|---|---|
| **1. Safe anytime** | Caches in `~/Library/Caches` (not Apple's), `~/.npm`, Homebrew and pip caches (cleared with their own commands when installed). For Poetry, only its downloads: the virtualenvs it keeps in the same folder are never touched | The app that owns the cache is not running |
| **2. Safe when dev and test are idle** | Xcode `DerivedData` and `iOS DeviceSupport`, the SwiftPM cache, `~/.cache`, `xcrun simctl delete unavailable`, Cargo `target/` folders under `~/github` that have a `Cargo.toml` and are git-ignored (`cargo clean`) | The tools that use that item are not running (checked per item: Xcode, `xcodebuild`, `swift-build`, `swift-package`, Simulator, `cargo`, `rustc`), and a `target/` has not changed in the last hour. A blocked item is shown with the reason and skipped. |
| **3. Has implications** | The Trash (emptied, folder kept), `xcrun simctl erase all` (wipes simulator data), the iOS simulator runtime and local Time Machine snapshots | Each prints what it costs and needs a typed word (`trash`, `erase`). The runtime and the snapshots are only listed, with the command to run yourself. |

`~/Downloads`, `~/Library/Messages` and the largest app-data folders are listed by size under
**Report only**; they are never offered for deletion. Reading the Trash and Messages needs Full
Disk Access for your terminal; without it the script says so instead of leaving them out.

While it measures, a status line on stderr shows what it is doing and the folder it is scanning
(`--quiet` turns it off). Every deletion is checked against an allowlist, symlinks are refused,
and each action is appended to `reports/clean.log`. Sizes on APFS can overstate what you get
back when blocks are shared.

### Memory report

`--memory` samples memory instead of scanning the disk, and writes its own report and zip:

```bash
sudo "$(command -v python3)" -m macdisk --memory                     # 90 seconds, a sample every 5 s
python3 -m macdisk --memory --duration 120 --interval 10              # without sudo: system processes are left out
```

A good routine is to run `--memory` while the Mac is doing its usual work, then run the disk
scan. Each run writes its own folder and zip.

Without `sudo`, only your own processes can be read (about two thirds of them); the report
says how many were left out. Programs that live in your home folder, in temporary folders or on
other volumes are grouped without names, because their names can be personal; known developer
toolchains under the home folder (`~/.rustup`, `~/.cargo`, `~/.nvm`, ...) keep their names.

While it runs, a status line on stderr shows elapsed time, files and bytes scanned so far,
and the area being scanned, using the same allowlisted labels as the report. Pass `--quiet`
to turn it off. A full scan can take several minutes; Ctrl+C stops it without writing anything.
The last line printed shows where the report and the zip were written.

### Running on another Mac (USB key)

Copy everything needed onto a USB key (or any folder) with:

```bash
python3 -m macdisk --make-kit /Volumes/YOUR-KEY
```

This writes a `mac-disk` folder on the key with the `macdisk` package, the docs, `HOW TO
RUN.txt` and `Run Mac Report.command`. Tests, caches and your own reports are not copied. The
folder must already exist, so a mistyped path fails instead of writing to your startup disk.
Running it again updates the kit and keeps any reports already on the key.

#### Macs without Python or internet

A Mac without the Command Line Developer Tools has no working `python3`, and installing them
needs internet. For such a Mac, put a portable Python on the key: download the Apple Silicon
`install_only` build from [python-build-standalone](https://github.com/astral-sh/python-build-standalone/releases)
(a file named like `cpython-3.13.<n>+<date>-aarch64-apple-darwin-install_only.tar.gz`, about
23 MB) and pass it with `--python`:

```bash
python3 -m macdisk --make-kit /Volumes/YOUR-KEY --python ~/Downloads/cpython-3.13.18+20261208-aarch64-apple-darwin-install_only.tar.gz
```

The archive is copied onto the key as one file, `mac-disk/python.tar.gz`, which takes seconds.
(An unpacked `python` folder works too; it is packed into the archive first.) Before copying, the
archive is checked: it must hold `python/bin/python3`, and nothing in it may unpack outside its own
folder. The "downloaded from the internet" flag isn't copied, so Gatekeeper doesn't stop it.
Remaking the kit without `--python` keeps the archive already on the key; an unpacked `python`
folder left by an older kit is removed.

When the run script starts on an Apple Silicon Mac, it unpacks the archive into a temporary
folder on that Mac (a fraction of a second), runs the reports with it, and deletes the folder
when it ends. On an Intel Mac it says the archive is for Apple Silicon and uses the Mac's own
Python instead. If there's no Python at all, it says what to do and stops. Python runs with `-B`,
so no cache files are written to the key, even under `sudo`.

On the other Mac, open the key's `mac-disk` folder and double-click `Run Mac Report.command`.
It asks for the password (Ctrl+C at the prompt runs without `sudo`), samples memory for 90
seconds, then scans the disk with `--read-settings`. Both reports and their zips are written to
`reports/` on the key. If Python isn't installed yet, the script starts the Command Line
Developer Tools install and asks you to run it again afterwards. Give Terminal the permissions
below on that Mac first for complete numbers. Keys formatted FAT or ExFAT work; files on them
have no owner, so the reports aren't handed back to a user there.

### Permissions

Your terminal app (Terminal, iTerm, ...) needs these in **System Settings → Privacy & Security**.
After granting either one, quit and reopen the terminal.

- **Full Disk Access**, for complete numbers. Without it, protected folders such as Mail,
  Messages and Safari are counted as unreadable.
- **Accessibility** (called **Device Control and Data Access** on newer macOS), only for
  `--read-settings`.

### Storage Settings figures

The comparison with Storage Settings needs its figures, from either source:

- `--read-settings` opens System Settings → General → Storage, waits for it to finish
  calculating (up to 4 minutes), and reads each category's size from the window with the macOS
  Accessibility API. Only category names and sizes are kept. It works with English-language
  System Settings; if it fails, the scan carries on and says why.
- `--apple FILE` reads them from a JSON file: copy `apple-figures.example.json` to
  `reports/apple-figures.json` and fill it in by hand.

With both, figures read from the window take precedence and the file fills any gaps.

## Output

Each run writes a folder `reports/<date-time>/`. The `reports/` folder is gitignored. The run
folder holds:

- `report.md`: the full report
- `data.json`: the data it was rendered from
- `SUMMARY.md`: the disk at a glance and the comparison with Storage Settings
- `comparison.csv`: each category, this scan vs. Storage Settings
- `storage-settings-figures.json`: the Storage Settings figures, when supplied
- `storage-by-origin.html`, with `--by-origin`: a standalone page (no scripts, nothing loaded
  from the internet) that sorts the same measurements into macOS, apps and app data, your
  data, and app caches, with the rule for each bucket and its largest locations. Open it in
  any browser. See METHODOLOGY.md for the rules.
- copies of this README and `METHODOLOGY.md`
- **a shareable zip of all of the above**, named after the Mac's model and the run, for example
  `mac-storage-report-macbook-air-13-inch-m4-2025-2026-12-08-101500.zip`. If the model can't be
  read, the model part is left out.

A `--memory` run folder holds `memory-report.md`, `memory.json` (the averages, ranges and
per-app figures), copies of this README and `METHODOLOGY.md`, and a zip named
`mac-memory-report-<model>-<date-time>.zip`.

Everything written passes the same leak checks as the report (see "Privacy model").

## Running as root

Some system folders (`/private/var/db`, parts of `/private/var/folders`, other users' homes)
can only be read as root. `sudo` is optional; it adds them. Each report records whether it ran
as root ("Run with sudo: yes/no" in `report.md`, `SUMMARY.md` and the by-origin page, and
`meta.root` in `data.json`); reports made before this was recorded say "unknown".

- `sudo` resets `PATH`, so the commands above pass in the full path to `python3`.
- The scan still describes *your* home folder (from `SUDO_USER`), and the report files are
  handed back to you, not left owned by root.
- `--read-settings` still reads the Storage window as you, not as root.
- Root doesn't bypass macOS privacy controls: your terminal still needs Full Disk Access.
- A few folders, including the Apple Intelligence models, the Spotlight index and the Rosetta
  cache, are protected by System Integrity Protection and stay unreadable even as root.
- Other users' homes are still reported only as one total ("Other user accounts").

## Scan scope

By default the scan starts at the Data volume's root (`/System/Volumes/Data`). Volume
figures (macOS, swap, and space no folder accounts for) are included only in that case.
With `--root` pointing at a subfolder or another volume, the report shows measured
folders only, so it doesn't double-count or attribute the rest of the volume to the scan.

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
  UUID and part number are never read into the output. The model also names the zip.
- The username, home path, computer names and email addresses are redacted from all output.
- A final guard refuses to write anything if a name from a personal folder appears as a path
  segment in any output field built from the filesystem (`cli.find_leaks`). A separate check
  scans the whole output for the username, computer names and email addresses
  (`Redactor.assert_clean`).

See `METHODOLOGY.md` for how sizes are measured and mapped, and for known limitations.

## License

[0BSD](LICENSE): use, copy, change and share it for any purpose, with no conditions.


## APFS private and shared allocations

Allocated totals retain their existing meaning and may count shared blocks in
multiple files. On Darwin the scanner also requests ATTR_CMNEXT_PRIVATESIZE
through getattrlist, checks returned attributes and rejects symlinks in all
path components. It reads metadata only. Private bytes exclude blocks held by
clones or snapshots. Shared references equal allocated minus private bytes for
successfully measured files; they are not a deduplicated physical footprint.
Clone IDs alone are not used to subtract allocations: modified clones can share
only some blocks.

Coverage records known and unknown allocated bytes and file counts. Unsupported
attributes, access failures, inconsistent values and nonregular objects remain
unknown. Directory allocations are unknown. Zero-allocation entries require no
sharing adjustment. Partial totals include only successfully measured files.
Hard-linked allocations and metadata count once using existing traversal rules.
Private totals do not predict whole-folder deletion savings because internal
sharing, hard links, snapshots and concurrent writes affect the result.

Markdown and origin HTML show the 25 largest locations. JSON retains sharing
measurements per location, app, matched app data and home aggregate. Category
reconciliation and APFS used/free figures are unchanged. Unattributed space is
a net residual including unreadable files, metadata, snapshots and overlapping
allocations, rather than a measurement of uniquely owned blocks.
