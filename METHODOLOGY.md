# Mac storage report methodology

## Goal

Explain where storage goes on a Mac, with an emphasis on macOS, installed apps, app data, and developer tools. Use the categories in **System Settings → General → Storage** so the report can be compared with the figures macOS displays. Identify candidates for reclaiming space while keeping personal file and folder names out of the report. The scanner measures usage and does not delete files.

## Disk space accounting

By default, the scanner walks the macOS Data volume at `/System/Volumes/Data`. It measures allocated space from filesystem metadata using `st_blocks × 512`, which is closer to what `du` measures than summing logical file lengths. The report displays decimal units, where 1 GB is 1,000,000,000 bytes.

The scanner counts a hard-linked file’s allocated blocks once across the scan. The first measured location receives the bytes, so the category attribution of a file linked from multiple locations can depend on traversal order. APFS clones can share blocks without being hard links. Allocated totals can count those blocks more than once; supplementary private/shared measurements describe overlap where supported.

The disk overview uses `diskutil` for APFS container capacity, free space, and volume usage. It uses Foundation’s available-capacity estimate for important usage to estimate how much space macOS can make available. The report estimates purgeable space by subtracting current free space from estimated available space, with a floor of zero. It estimates used space by subtracting estimated available space from container capacity. Time Machine snapshot count and date range come from `tmutil`. The scan does not measure snapshot sizes individually.

When the scan starts at the mount root of an identified APFS Data volume, the report reconciles file measurements with APFS volume usage.

- **macOS** includes the APFS System and Preboot volumes, plus the `/System` folder on the Data volume (system assets that macOS downloads), which is measured like any other folder.
- **System Data** includes files classified as System Data, the VM, Recovery, and Update volumes, and the difference between APFS-reported Data volume usage and total measured usage.
- **Unattributed on scanned volume** is the label for that difference. It can include snapshots, filesystem metadata, and files the scanner could not read. It can be negative when measured allocations exceed APFS-reported usage, for example because of shared clone blocks.
- **Purgeable space**, estimated as described above, is then subtracted from System Data, because Storage Settings leaves purgeable space out of its "used" figure. With this adjustment the category totals add up to the used space Storage Settings reports.

For a subdirectory scan, a System volume scan, or a scan whose Data volume cannot be identified, the category totals use measured files alone. The `/System` folder, if measured, still counts as macOS.

## Mapping to macOS Storage Settings

The report follows the category order in **System Settings → General → Storage**. It assigns files using their locations, known macOS folder names, and recognized app or bundle identifiers. Apple’s category rules are undocumented, so the mapping is an approximation.

| Category or section | How the scanner assigns it |
| --- | --- |
| Applications | App bundles under system and user Applications folders, plus some app data. The app inventory associates measured data in Containers, Group Containers, Caches, and Application Support by app name or bundle ID. |
| Developer | Recognized development directories, including Xcode and simulator files. The Developer footprint section also includes tagged tools and caches categorized elsewhere, such as Homebrew in System Data and package caches like `~/.npm` in Documents. |
| Documents | Documents, Desktop, Downloads, Public, other personal folders, and media outside recognized libraries. Hidden items in the home folder (such as `~/.cache`, `~/.rustup`, or `~/.vscode`) are included, matching Storage Settings. Third-party cloud storage and hidden home items are included as totals with no extension breakdown. |
| iCloud Drive | One aggregate for `~/Library/Mobile Documents`. |
| Photos, Music, TV, Podcasts, and Books | Recognized media libraries or known application containers. Other media files may fall under Documents or System Data. |
| Mail and Messages | Recognized library directories and containers, measured in aggregate. |
| Trash and Other Users | The current user’s Trash and an aggregate for other users’ home directories. Shared files are classified separately under Documents. |
| macOS and System Data | Measured system and app-state files, plus applicable APFS volume figures when the scan qualifies for reconciliation. Components macOS downloads onto the Data volume (`/System/Library/AssetsV2`, such as Siri, dictation and language data) count as macOS, one row per component with a readable name. `/private/var/db` is listed one folder per row under System Data. |

If Storage Settings figures are supplied, the report shows them alongside its estimates. They come from a file you fill in, or with `--read-settings` from the Storage window itself, read through Accessibility. Those are the rounded sizes the window displays, and only category names and sizes are kept. The **Difference** column subtracts the supplied figure from the scanner’s measured total. The **Apple Intelligence** section groups the on-device model folders in `/System/Library/AssetsV2` (counted as macOS) with the model state in `/private/var/db` (counted as System Data). The model folders are protected by System Integrity Protection and can't be read even with Full Disk Access and sudo, so they count as zero and their space falls into Unattributed. The same applies to a few folders in `/private/var/db`, such as the Spotlight index and the Rosetta cache. The app inventory, Developer footprint and Apple Intelligence section are views of the same scan, so adding them to the category totals would count some space twice.

## Storage by origin (optional)

With `--by-origin`, the scanner also writes `storage-by-origin.html`, a standalone page (inline styles, no scripts, nothing loaded from elsewhere) that regroups the same measurements by where the space comes from, rather than by Storage Settings category. Every location goes in exactly one bucket; the rules are in `macdisk/origin.py` and are an outside estimate, not Apple's:

- **macOS**: the system volume, Preboot, Recovery and Update; components macOS downloads into `/System`; Apple's system state in `/private/var/db`, `/Library` and `/private`; and, as a group of their own, macOS's caches, indexes, logs and swap (`/System/Library/Caches`, `/Library/Caches`, `/private/var/folders`, Spotlight and on-device analysis, system logs, and Apple's folders in `~/Library/Caches`).
- **Apps and app data**: app bundles, everything Storage Settings counts as Applications, `/Library/Application Support`, and developer tools. Apple's optional apps (iMovie, GarageBand, iWork) are their own group.
- **Your data**: Photos, Messages, Mail, iCloud Drive, the media apps, personal files, and the per-user data Apple's own apps keep in `~/Library`.
- **App caches and regenerable**: package-manager caches (`~/.npm`, `~/.cache`, pip, Homebrew), third-party apps' folders in `~/Library/Caches`, `~/Library/Logs`, and build output and installed libraries inside code projects. The last two are estimated from the file-type breakdown of personal files and moved out of Your data.
- **Unknown**: unattributed space minus purgeable space, as in System Data.

The buckets add up to the same total as the category table. Volume figures are included only when the scan covered a whole Data volume. `/private/var/folders` counts as macOS although some of it holds apps' temporary files, because the scan can't tell whose each file is. The page contains the same location labels as `report.md`, and passes the same checks for identifying strings before it is written.

## Memory report (optional)

`--memory` takes a sample every `--interval` seconds (default 5) for `--duration` seconds (default 90). Each sample reads:

- **System figures** from `vm_stat` and `sysctl`: App Memory (internal pages minus purgeable), Wired, Compressed (pages occupied by the compressor), Cached Files (file-backed plus purgeable), Memory Used (App + Wired + Compressed), swap used and size (`vm.swapusage`), the free-memory percentage behind the Memory Pressure graph (`kern.memorystatus_level`) and the pressure level (`kern.memorystatus_vm_pressure_level`). Apple doesn't publish Activity Monitor's formulas, so these are close to its figures but may not match exactly.
- **Each process's footprint**, the figure in Activity Monitor's Memory column, through `proc_pid_rusage` in `libproc`, and its executable path through `proc_pidpath`. Process arguments are never read.

Processes are added up under their outermost `.app` bundle, so helper processes count toward their app; otherwise under their executable name. The report shows averages and ranges across samples, the worst pressure level seen, and how much was swapped, compressed and paged in between the first and last sample. Footprints include compressed memory and some shared memory, so they can add up to more than Memory Used.

Executables in the home folder (other than known toolchain folders such as `~/.rustup` and `~/.nvm`), in temporary folders, on other volumes, or outside the system and app folders are reported under fixed labels without names. Before writing, the memory report passes the same identifying-string checks as the disk report, plus a check that no name from a personal folder came from a program in the home folder. Without root, other users' and system processes can't be read and are counted as unreadable.

## Privacy rules

- **Personal files are aggregated.** The report uses fixed labels for personal locations and omits the names of documents, other users’ accounts, and files inside Photos, Mail, Messages, and cloud storage. For eligible personal files, it reports aggregate bytes by extension without showing filename stems. iCloud and third-party cloud storage have no extension breakdown.
- **Selected locations can appear by name.** The report can show installed app names, bundle identifiers, versions, and labels from selected system and app-data locations. These details can reveal installed software or machine-specific information.
- **Identifying strings are redacted.** The scanner scrubs the configured home path and username, detected computer names, and strings that match its email address pattern. Before writing, it checks the output fields built from folder names against the names of entries directly inside personal locations (Documents, Desktop, Downloads, Public, Pictures, Movies, and the home folder itself). Names deeper inside those folders are not checked. It also checks both rendered outputs for identifying strings.
- **Hardware details are limited.** The report header shows the Mac's model name and identifier (such as `Mac16,10`), chip, core count and memory, read from `system_profiler` and `ioreg`. The serial number, hardware UUID, provisioning UDID and part number are never read into the output.
- **Symlinks are not followed.** The scanner never lists a folder or reads app metadata through a symlink, so links cannot expose names from outside the scanned folders.
- **Status output follows the same rules.** The progress line on stderr uses only labels that the report itself may contain.
- **Running as root.** Under `sudo`, the scan describes the invoking user's home folder (from `SUDO_USER`) and hands the report files back to that user. Each report records whether it ran as root (`meta.root`), so coverage can be compared between scans. Other users' home folders become readable but are still reported as one total.
- **Reports are local.** The CLI writes `report.md`, `data.json` (and `storage-by-origin.html` with `--by-origin`) under `reports/` by default, and Git ignores that directory.

## Limitations

- **Coverage depends on permissions and scan scope.** Without Full Disk Access, macOS may prevent the scanner from reading protected locations. Coverage counters record some failures, but failed directory listings in parts of the collector can also appear as empty directories. The Full Disk Access indicator uses Safari folder access as a proxy.
- **The scan measures a changing filesystem.** File allocations, disk availability, cloud downloads, and snapshots can change during the scan or between the scan and a Storage Settings reading.
- **Allocated bytes approximate storage attribution.** Hard links, APFS clones, snapshots, and filesystem metadata complicate assigning physical usage to individual files or categories. Cloud files that are largely online-only use little local space. Deleting an item may reclaim a different amount of space than the report shows.
- **Category and app matching are heuristic.** App data can stay unmatched or be assigned to a different category than Apple uses. The app inventory can miss shared data, alternate identifiers, or folders whose names differ from the app name.
- **Redaction is best-effort.** The personal-name check covers only entries directly inside personal locations, and the identifying-string checks match known names and patterns. An app label, bundle identifier, APFS volume name, or uncommon file extension can still contain identifying information. Review both Markdown and JSON before sharing them.
- **Validation.** The revision used for the accompanying scan passed 151 automated tests on synthetic filesystems, including checks that decoy personal names never reach the output, plus tests for iCloud privacy, scan scope, symlink handling and running under `sudo`. Two live scans of one Mac completed: one with Full Disk Access (236 folders unreadable) and one as root (90 unreadable). On that Mac the `diskutil` probe and the Foundation capacity query both worked. An earlier review environment could not run the `diskutil` probe and got zero from the capacity query.
- **Files the scanner opens.** The scan reads file metadata only, except for each app's `Info.plist`. That file is opened without following symlinks and without blocking, and is read only if it is a regular file. A named pipe in its place, which previously hung the scan, is skipped.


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
