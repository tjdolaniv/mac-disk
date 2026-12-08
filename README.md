# mac-disk

A privacy-preserving report of where storage goes on a Mac, organised like
**System Settings → General → Storage**, with a focus on macOS and app state.

## What it reports

- Disk capacity, used, free, purgeable space, local Time Machine snapshots and APFS volumes
- Totals per Storage Settings category (Applications, Developer, Documents, Photos, System Data, ...), compared with the figures Storage Settings shows
- Each installed app with its size, plus its data in `~/Library` (Containers, Caches, Application Support)
- Developer footprint (Xcode, simulators, Homebrew, package caches), wherever macOS files it
- Personal files by **extension only**
- Candidates for reclaiming space. It never deletes anything.

## Privacy model

- Names are emitted only for allowlisted locations: system folders, `/Applications`,
  and the app-data folders in `~/Library`, which are named by app or bundle ID.
- Documents, Desktop, Downloads, other home folders, other user accounts, and the contents of
  Photos, Mail, Messages and cloud drives appear as **totals only**.
- iCloud (`~/Library/Mobile Documents`) shows one total per app container, named only when the
  name is an iCloud container ID (`com~apple~…`, `iCloud~…`, `TEAMID~…`). Anything else there
  is grouped as "Other items". Third-party cloud drives (`~/Library/CloudStorage`) are a single
  total with no breakdown by file type.
- Symlinks are never followed, so a link such as `~/Applications → elsewhere` cannot expose
  names from outside the scanned folders.
- The username, home path, computer names and email addresses are redacted from all output.
- A final guard refuses to write the report if a name from a personal folder appears as a path
  segment in any output field built from the filesystem (`cli.find_leaks`). A separate check
  scans the whole output for the username, computer names and email addresses
  (`Redactor.assert_clean`).
- Reports are written to `reports/`, which is gitignored.

## Usage

```bash
python3 -m pytest -q                     # tests use a fake filesystem with decoy names
python3 -m macdisk --apple reports/apple-figures.json
```

Copy `apple-figures.example.json` to `reports/apple-figures.json` and fill it in from
Storage Settings to get the "Storage Settings shows" column.

Give the app running the scan **Full Disk Access** (System Settings → Privacy & Security)
for complete numbers. Without it, protected folders are counted as unreadable.
No `sudo` is required.
