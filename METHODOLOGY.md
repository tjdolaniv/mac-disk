# Mac storage report methodology

## Goal

Explain where storage goes on a Mac, with an emphasis on macOS, installed apps, app data, and developer tools. Use the categories in **System Settings → General → Storage** so the report can be compared with the figures macOS displays. Identify candidates for reclaiming space while keeping personal file and folder names out of the report. The scanner measures usage and does not delete files.

## Disk space accounting

By default, the scanner walks the macOS Data volume at `/System/Volumes/Data`. It measures allocated space from filesystem metadata using `st_blocks × 512`, which is closer to what `du` measures than summing logical file lengths. The report displays decimal units, where 1 GB is 1,000,000,000 bytes.

The scanner counts a hard-linked file’s allocated blocks once across the scan. The first measured location receives the bytes, so the category attribution of a file linked from multiple locations can depend on traversal order. APFS clones can share blocks without being hard links. The scanner cannot identify that sharing, so it can count those blocks more than once.

The disk overview uses `diskutil` for APFS container capacity, free space, and volume usage. It uses Foundation’s available-capacity estimate for important usage to estimate how much space macOS can make available. The report estimates purgeable space by subtracting current free space from estimated available space, with a floor of zero. It estimates used space by subtracting estimated available space from container capacity. Time Machine snapshot count and date range come from `tmutil`. The scan does not measure snapshot sizes individually.

When the scan starts at the mount root of an identified APFS Data volume, the report reconciles file measurements with APFS volume usage.

- **macOS** includes the APFS System and Preboot volumes.
- **System Data** includes files classified as System Data, the VM, Recovery, and Update volumes, and the difference between APFS-reported Data volume usage and total measured usage.
- **Unattributed on scanned volume** is the label for that difference. It can include snapshots, filesystem metadata, and files the scanner could not read. It can be negative when measured allocations exceed APFS-reported usage, for example because of shared clone blocks.

For a subdirectory scan, a System volume scan, or a scan whose Data volume cannot be identified, the category totals use measured files alone.

## Mapping to macOS Storage Settings

The report follows the category order in **System Settings → General → Storage**. It assigns files using their locations, known macOS folder names, and recognized app or bundle identifiers. Apple’s category rules are undocumented, so the mapping is an approximation.

| Category or section | How the scanner assigns it |
| --- | --- |
| Applications | App bundles under system and user Applications folders, plus some app data. The app inventory associates measured data in Containers, Group Containers, Caches, and Application Support by app name or bundle ID. |
| Developer | Recognized development directories, including Xcode and simulator files. The Developer footprint section also includes tagged tools and caches categorized elsewhere, such as Homebrew and package caches in System Data. |
| Documents | Documents, Desktop, Downloads, Public, other personal folders, and media outside recognized libraries. Third-party cloud storage is included as a total with no extension breakdown. |
| iCloud Drive | One aggregate for `~/Library/Mobile Documents`. |
| Photos, Music, TV, Podcasts, and Books | Recognized media libraries or known application containers. Other media files may fall under Documents or System Data. |
| Mail and Messages | Recognized library directories and containers, measured in aggregate. |
| Trash and Other Users | The current user’s Trash and an aggregate for other users’ home directories. Shared files are classified separately under Documents. |
| macOS and System Data | Measured system and app-state files, plus applicable APFS volume figures when the scan qualifies for reconciliation. |

If Storage Settings figures are supplied, the report shows them alongside its estimates. The **Difference** column subtracts the supplied figure from the scanner’s measured total. The app inventory and Developer footprint are views of the same scan, so adding them to the category totals would count some space twice.

## Privacy rules

- **Personal files are aggregated.** The report uses fixed labels for personal locations and omits the names of documents, other users’ accounts, and files inside Photos, Mail, Messages, and cloud storage. For eligible personal files, it reports aggregate bytes by extension without showing filename stems. iCloud and third-party cloud storage have no extension breakdown.
- **Selected locations can appear by name.** The report can show installed app names, bundle identifiers, versions, and labels from selected system and app-data locations. These details can reveal installed software or machine-specific information.
- **Identifying strings are redacted.** The scanner scrubs the configured home path and username, detected computer names, and strings that match its email address pattern. It checks filename-bearing output fields against a sampled set of personal entry names and checks both rendered outputs for identifying strings before writing them.
- **Reports are local.** The CLI writes `report.md` and `data.json` under `reports/` by default, and Git ignores that directory.

## Limitations

- **Coverage depends on permissions and scan scope.** Without Full Disk Access, macOS may prevent the scanner from reading protected locations. Coverage counters record some failures, but failed directory listings in parts of the collector can also appear as empty directories. The Full Disk Access indicator uses Safari folder access as a proxy.
- **The scan measures a changing filesystem.** File allocations, disk availability, cloud downloads, and snapshots can change during the scan or between the scan and a Storage Settings reading.
- **Allocated bytes approximate storage attribution.** Hard links, APFS clones, snapshots, and filesystem metadata complicate assigning physical usage to individual files or categories. Cloud files that are largely online-only use little local space. Deleting an item may reclaim a different amount of space than the report shows.
- **Category and app matching are heuristic.** App data can stay unmatched or be assigned to a different category than Apple uses. The app inventory can miss shared data, alternate identifiers, or folders whose names differ from the app name.
- **Redaction is best-effort.** The personal-name check samples selected locations, and the identifying-string checks match known names and patterns. An app label, bundle identifier, APFS volume name, or uncommon file extension can still contain identifying information. Review both Markdown and JSON before sharing them.
- **Live validation was limited.** The reviewed revision passed 123 tests, including synthetic checks for iCloud privacy, scan scope, and symlink handling. The review environment could not complete the live `diskutil` probe, and the Foundation capacity query returned zero despite free space reported by `df`. The review also reproduced a scan hang when an app’s `Info.plist` is a named pipe. No personal-file scan was performed during the review.
