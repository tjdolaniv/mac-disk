"""Storage by origin: a rough estimate of how much space is macOS itself, apps,
your own data, and app caches that come back by themselves.

Every measured location goes in exactly one bucket. Volume figures (the
system volume, Preboot, Recovery/Update, swap and unattributed space) are
added when the scan covered a whole Data volume, as in category_totals.
The rules are an outside estimate, not Apple's.
"""
from __future__ import annotations

from collections import defaultdict
from html import escape

from .report import _hardware_line, category_totals, sudo_word

MACOS = "macOS"
APPS = "Apps and app data"
USER = "Your data"
CACHES = "App caches and regenerable"
UNKNOWN = "Unknown"
BUCKETS = (MACOS, APPS, USER, CACHES, UNKNOWN)

# macOS groups
SEALED = "Sealed system volume (macOS itself)"
PREBOOT = "Preboot (boot files, Safari/system cryptexes)"
RECOVERY = "Recovery and Update volumes"
DOWNLOADED = "Downloaded macOS components (Siri, dictation, language, Photos)"
SYSTEM_STATE = "macOS system state (/private/var/db, /Library, settings)"
MAC_CACHES = "macOS caches, indexes, logs and swap"
# apps groups
BUNDLES = "Third-party app bundles"
APPLE_OPTIONAL = "Apple optional apps (iMovie, GarageBand, iWork)"
APP_DATA = "App data (Application Support, containers)"
DEV_TOOLS = "Developer tools (Xcode tools, toolchains, Homebrew)"
# your data groups
PERSONAL = "Personal files (Documents, Desktop, Downloads, projects)"
APPLE_APPS_DATA = "Apple apps' data (Safari, Reminders, FaceTime, iCloud sync, Keychain, ...)"
# app cache groups
PKG_CACHES = "Package-manager caches (npm, pip, Homebrew, ~/.cache)"
APP_CACHES = "App caches"
APP_LOGS = "App logs (~/Library/Logs)"
BUILD = "Build output in code projects (.rlib, .o, .rmeta, .a, .pyc)"
LIBS = "Installed libraries in projects (.dylib, .so, .node: venvs, node_modules)"
UNATTRIBUTED = "Unattributed minus purgeable (incl. Apple Intelligence models, SIP folders, APFS metadata)"

APPLE_OPTIONAL_APPS = {"iMovie", "GarageBand", "Keynote", "Pages", "Numbers",
                       "Keynote Creator Studio", "Pages Creator Studio", "Numbers Creator Studio"}
PKG_CACHE_PATHS = {"~/.npm", "~/.cache", "~/Library/Caches/pip", "~/Library/Caches/Homebrew",
                   "~/Library/Caches/node-gyp", "~/Library/Caches/claude-cli-nodejs"}
# Apple caches in ~/Library/Caches whose names don't start with com.apple.
APPLE_CACHE_NAMES = {"SiriTTS", "SiriEntityCache", "GeoServices", "CloudKit", "PassKit", "GameKit",
                     "SharedImageCache", "familycircled", "FamilyCircle", "askpermissiond",
                     "mbuseragent", "AMSDataMigratorTool"}
INDEXES = {"/.Spotlight-V100", "/private/var/db/Spotlight-V100", "~/Library/Metadata",
           "~/Library/Biome", "/private/var/db/biome", "~/Library/DuetExpertCenter",
           "~/Library/Containers/com.apple.mediaanalysisd",
           "~/Library/Containers/com.apple.photoanalysisd"}
SYSTEM_LOGS = {"diagnostics", "uuidtext", "powerlog", "systemstats", "analyticsd", "DumpPanic",
               "sysdiagnose"}
DEV_PATHS = ("~/.rustup", "~/.cargo", "~/.local", "~/.claude", "~/.vscode", "~/.cursor", "~/.bun",
             "~/.deno", "~/.nvm", "~/.pyenv", "~/.conda", "~/.ollama", "~/.docker", "~/.colima",
             "/opt/homebrew")
USER_CATEGORIES = {"Photos", "Messages", "Mail", "iCloud Drive", "Music", "Podcasts", "TV",
                   "Books", "Trash", "Other Users"}
BUILD_EXTS = (".rlib", ".o", ".rmeta", ".a", ".pyc", ".d", ".map")
LIB_EXTS = (".dylib", ".so", ".node", ".metallib")


def classify(i: dict) -> tuple[str, str]:
    """(bucket, group) for one measured location."""
    L, c, tags = i["label"], i["category"], i.get("tags") or []
    if L.startswith("/System/"):
        if L.startswith("/System/Library/Caches"):
            return MACOS, MAC_CACHES
        if "VideoAppsMusicAssets" in L:
            return APPS, APPLE_OPTIONAL
        return MACOS, DOWNLOADED
    if c == "Applications":
        if L.startswith(("/Applications/", "~/Applications/")):
            name = L.rsplit("/", 1)[-1].removesuffix(".app")
            return APPS, APPLE_OPTIONAL if name in APPLE_OPTIONAL_APPS else BUNDLES
        return APPS, APP_DATA
    if c == "Developer":
        return APPS, DEV_TOOLS
    if L in PKG_CACHE_PATHS:
        return CACHES, PKG_CACHES
    if L in ("/Library/Caches", "/private/var/folders"):
        return MACOS, MAC_CACHES
    if L.startswith("~/Library/Caches/"):
        name = L.split("/")[3]
        if name.startswith("com.apple.") or name in APPLE_CACHE_NAMES:
            return MACOS, MAC_CACHES
        return CACHES, APP_CACHES
    if "/Caches" in L:
        return CACHES, APP_CACHES
    if L in INDEXES:
        return MACOS, MAC_CACHES
    if L == "~/Library/Logs":
        return CACHES, APP_LOGS
    if L.split("/")[-1] in SYSTEM_LOGS or L == "/private/var/log":
        return MACOS, MAC_CACHES
    if L.startswith(DEV_PATHS) or "dev" in tags:
        return APPS, DEV_TOOLS
    if c in USER_CATEGORIES:
        return USER, c
    if c == "Documents":
        return USER, PERSONAL
    if L.startswith("/Library/Application Support") or L == "/Library/Audio":
        return APPS, APP_DATA
    if L.startswith(("/Library/", "/private/", "/usr/")):
        return MACOS, SYSTEM_STATE
    # The rest of ~/Library in System Data: Apple apps' and services' per-user data.
    return USER, APPLE_APPS_DATA


def origin_rows(result: dict) -> list[dict]:
    """One row per location (and per volume figure): bucket, group, label, category, bytes."""
    rows = []

    def add(bucket, group, n, label=None, category=""):
        if n:
            rows.append({"bucket": bucket, "group": group, "label": label or group,
                         "category": category, "bytes": int(n)})

    _, extra = category_totals(result)
    if extra:
        vol = defaultdict(int)
        for v in result["disk"]["volumes"]:
            vol[v["role"]] += v["bytes"]
        add(MACOS, SEALED, vol["System"])
        add(MACOS, PREBOOT, vol["Preboot"])
        add(MACOS, RECOVERY, vol["Recovery"] + vol["Update"])
        add(MACOS, MAC_CACHES, vol["VM"], "Swap (VM volume)")
        add(UNKNOWN, UNATTRIBUTED, extra["Unattributed on scanned volume"]
            + extra["Purgeable (Storage Settings leaves this out)"])

    for i in result["items"]:
        add(*classify(i), i["bytes"], i["label"], i["category"])

    # Build output and installed libraries inside personal files come back with a build.
    dt = result.get("doc_types") or {}
    build = sum(dt.get(k, {}).get("bytes", 0) for k in BUILD_EXTS)
    libs = sum(dt.get(k, {}).get("bytes", 0) for k in LIB_EXTS)
    add(USER, PERSONAL, -build, "Build output moved to app caches (from personal files)",
        "Documents")
    add(USER, PERSONAL, -libs, "Installed libraries moved to app caches (from personal files)",
        "Documents")
    add(CACHES, BUILD, build, "Build output inside project folders "
        "(.rlib, .o, .rmeta, .a, .pyc)", "Documents")
    add(CACHES, LIBS, libs, "Installed libraries inside project folders "
        "(.dylib, .so, .node, .metallib)", "Documents")
    return rows


# ---------------------------------------------------------------- the page

TOP = 15  # locations listed per bucket

COLORS = {MACOS: "#4e79a7", APPS: "#f28e2b", USER: "#59a14f", CACHES: "#b07aa1", UNKNOWN: "#9a9a9a"}
IDS = {MACOS: "os", APPS: "apps", USER: "user", CACHES: "caches", UNKNOWN: "unknown"}
CARD_NOTES = {MACOS: "The system, its downloads, caches and swap",
              APPS: "Programs, their data, developer tools",
              USER: "Photos, Messages, files, Apple apps' data",
              CACHES: "Package caches, build output, app caches"}

RULES = {
    MACOS: "everything on the system volumes (the sealed system volume, Preboot, Recovery and "
           "Update), the components macOS downloads into <code>/System</code> on the Data "
           "volume (Siri, dictation, language data, Photos features), and Apple's system state "
           "in <code>/private/var/db</code>, <code>/Library</code> and <code>/private</code>. It "
           "also holds macOS's own caches and regenerable files, as a group of their own: swap, "
           "<code>/System/Library/Caches</code> and <code>/Library/Caches</code>, the per-user "
           "temporary space in <code>/private/var/folders</code>, the Spotlight index and "
           "on-device analysis (Photos and media analysis, Biome), system logs and diagnostics, "
           "and Apple's caches in <code>~/Library/Caches</code> (everything named "
           "<code>com.apple.*</code>, plus Siri, Maps, CloudKit, Wallet and Game Center). One "
           "exception: iMovie and GarageBand's music assets count as apps.",
    APPS: "every app bundle and everything Storage Settings files under Applications "
          "(Application Support, containers and group containers named for an app), "
          "<code>/Library/Application Support</code> and <code>/Library/Audio</code>, plus "
          "developer tools you would reinstall rather than restore: Command Line Tools, Homebrew "
          "and toolchains such as <code>~/.rustup</code> and <code>~/.cargo</code>. Apple's free "
          "optional apps (iMovie, GarageBand, Pages, Keynote, Numbers) are a group of their own.",
    USER: "the Photos library, Messages, Mail, iCloud Drive and the media apps; your personal "
          "files (Documents, Desktop, Downloads and other home folders); and the per-user data "
          "Apple's own apps keep in <code>~/Library</code> (Safari, Reminders, FaceTime, "
          "Keychain, iCloud sync state). Compiled build output and installed libraries found "
          "inside project folders are moved out of personal files and into app caches, using "
          "the scan's breakdown by file type; negative rows show that move.",
    CACHES: "caches and regenerable files that belong to installed apps and tools, not to "
            "macOS: package-manager caches (<code>~/.npm</code>, <code>~/.cache</code>, pip, "
            "Homebrew, node-gyp), third-party apps' folders in <code>~/Library/Caches</code>, "
            "app logs in <code>~/Library/Logs</code>, and build output and installed libraries "
            "inside code projects. Each comes back by itself, or with one build or install, if "
            "it is deleted. Caches inside an app's own container stay with that app's data, as "
            "Storage Settings counts them.",
    UNKNOWN: "space APFS reports in use on the Data volume that no readable folder accounts "
             "for, after taking off purgeable space. It holds folders macOS protects even from "
             "root (the Apple Intelligence models, the Spotlight store, the Rosetta cache) and "
             "file-system metadata. Their real size can't be measured, so this is a net figure.",
}

CSS = """
:root { color-scheme: light dark; --fg: #1f1f1f; --muted: #6b6b6b; --bg: #fbfbf9;
  --panel: #ffffff; --line: #e4e2dc; }
@media (prefers-color-scheme: dark) {
  :root { --fg: #ecebe8; --muted: #a3a19c; --bg: #1c1c1b; --panel: #262624; --line: #3a3936; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif; }
main { max-width: 960px; margin: 0 auto; padding: 32px 20px 64px; display: flex;
  flex-direction: column; gap: 32px; }
h1 { font: 400 30px/1.2 ui-serif, Georgia, serif; margin: 0; }
h2 { font-size: 18px; font-weight: 600; margin: 0; display: flex; align-items: center; gap: 8px; }
p, li { margin: 0; max-width: 72ch; }
.lede { font-size: 18px; }
.muted, .rule { color: var(--muted); }
.sub { color: var(--muted); font-size: 13px; }
header { display: flex; flex-direction: column; gap: 8px; }
.num { font-variant-numeric: tabular-nums; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 16px;
  display: flex; flex-direction: column; gap: 4px; color: inherit; text-decoration: none; }
.card b { font-weight: 600; display: flex; align-items: center; gap: 6px; }
.card .gb { font: 400 26px/1.2 ui-serif, Georgia, serif; font-variant-numeric: tabular-nums; }
.card .note { color: var(--muted); font-size: 13px; }
.sw { width: 10px; height: 10px; border-radius: 2px; flex: none; display: inline-block; }
.bar { display: flex; height: 30px; border-radius: 4px; overflow: hidden; gap: 2px; }
.bar div { color: #fff; font-size: 12px; line-height: 30px; padding-left: 6px; overflow: hidden;
  white-space: nowrap; min-width: 0; }
.legend { display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: 13px; color: var(--muted); }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
section { display: flex; flex-direction: column; gap: 12px; }
.wrap { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font-size: 14px; }
th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { color: var(--muted); font-weight: 500; font-size: 12px; }
.r { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
code { font: 0.9em ui-monospace, Menlo, monospace; overflow-wrap: anywhere; }
tr.more td, .neg { color: var(--muted); }
summary { cursor: pointer; color: var(--muted); }
details[open] summary { margin-bottom: 8px; }
ul { margin: 0; padding-left: 1.2em; display: flex; flex-direction: column; gap: 4px; }
"""


def _gb(n: float) -> str:
    return f"{n / 1e9:,.2f} GB"


def _sw(bucket: str) -> str:
    return f'<span class="sw" style="background:{COLORS[bucket]}"></span>'


def render_html(result: dict) -> str:
    """A standalone page: inline styles, no scripts, nothing loaded from elsewhere."""
    rows = origin_rows(result)
    total = sum(r["bytes"] for r in rows)
    bucket_bytes = {b: sum(r["bytes"] for r in rows if r["bucket"] == b) for b in BUCKETS}
    share = {b: round(100 * n / total) if total else 0 for b, n in bucket_bytes.items()}
    groups = defaultdict(lambda: defaultdict(int))
    for r in rows:
        groups[r["bucket"]][r["group"]] += r["bytes"]
    label_bytes = defaultdict(int)
    for r in rows:
        label_bytes[r["label"]] += r["bytes"]
    meta = result.get("meta") or {}
    has_volumes = any(r["group"] == SEALED for r in rows)

    H = ["<!DOCTYPE html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width, initial-scale=1">',
         "<title>Where this Mac's storage comes from</title>",
         f"<style>{CSS}</style>", "</head>", "<body>", "<main>"]

    # ---- header
    facts = [f"Scanned {escape(meta['generated'])}" if meta.get("generated") else "",
             f"macOS {escape(meta['macos'])}" if meta.get("macos") else "",
             f"Full Disk Access: {escape(meta['full_disk_access'])}"
             if meta.get("full_disk_access") else "",
             f"Run with sudo: {sudo_word(meta)}"]
    hw = _hardware_line(meta.get("hardware") or {})
    H += ["<header>", "<h1>Where this Mac's storage comes from</h1>",
          f'<p class="lede">Of <b class="num">{total / 1e9:,.2f}</b> GB in use, macOS and its own '
          f'caches take <b class="num">{share[MACOS]}</b>%, apps and their data '
          f'<b class="num">{share[APPS]}</b>%, your own data <b class="num">{share[USER]}</b>% '
          f'and app caches and other regenerable files <b class="num">{share[CACHES]}</b>%.</p>',
          f'<p class="sub">A rough estimate from this scan. {" · ".join(f for f in facts if f)}'
          + (f"<br>{escape(hw)}" if hw else "") +
          "<br>Every measured location is put in exactly one bucket by the rules below. "
          "Purgeable space (mostly local Time Machine snapshots) is left out, as Storage "
          "Settings leaves it out. Sizes are decimal GB. These rules are an outside estimate, "
          "not Apple's.</p>"]
    if not has_volumes:
        H.append('<p class="sub">Volume figures weren\'t available for this scan, so the '
                 "system volume, Preboot, Recovery, swap and unattributed space are not "
                 "included: only measured folders are.</p>")
    H.append("</header>")

    # ---- cards and bar
    H.append('<div class="cards">')
    for b in (MACOS, APPS, USER, CACHES):
        H.append(f'<a class="card" href="#{IDS[b]}"><b>{_sw(b)}{b}</b>'
                 f'<span class="gb">{_gb(bucket_bytes[b])}</span>'
                 f'<span class="note">{CARD_NOTES[b]}</span></a>')
    H.append("</div>")
    shown = [b for b in BUCKETS if bucket_bytes[b] > 0]
    H += ["<section>", "<h2>How the space splits</h2>",
          '<div class="bar" role="img" aria-label="Space in use by bucket: '
          + escape(", ".join(f"{b} {share[b]}%" for b in shown)) + '">']
    for b in shown:
        H.append(f'<div style="flex:{bucket_bytes[b]} 1 0;background:{COLORS[b]}" '
                 f'title="{escape(b)}: {_gb(bucket_bytes[b])} ({share[b]}%)">'
                 f"{share[b]}%</div>")
    H.append("</div>")
    H.append('<div class="legend">' + "".join(
        f"<span>{_sw(b)}{escape(b)} {_gb(bucket_bytes[b])}</span>" for b in shown) + "</div>")
    H.append("</section>")

    # ---- one section per bucket
    for b in BUCKETS:
        if b == UNKNOWN:
            if bucket_bytes[b]:
                H += [f'<section id="{IDS[b]}">',
                      f"<h2>{_sw(b)}{b}: {_gb(bucket_bytes[b])}</h2>",
                      f'<p class="rule"><strong>Rule:</strong> {RULES[b]}</p>', "</section>"]
            continue
        H += [f'<section id="{IDS[b]}">', f"<h2>{_sw(b)}{b}: {_gb(bucket_bytes[b])}</h2>",
              f'<p class="rule"><strong>Rule:</strong> {RULES[b]}</p>',
              '<div class="wrap"><table><thead><tr><th>What\'s in it</th><th class="r">Size</th>'
              '<th class="r">Share of bucket</th></tr></thead><tbody>']
        for g, n in sorted(groups[b].items(), key=lambda x: -x[1]):
            pct = round(100 * n / bucket_bytes[b]) if bucket_bytes[b] else 0
            H.append(f'<tr><td>{escape(g)}</td><td class="r">{_gb(n)}</td>'
                     f'<td class="r">{pct}%</td></tr>')
        H.append("</tbody></table></div>")
        locs = sorted((r for r in rows if r["bucket"] == b), key=lambda r: -abs(r["bytes"]))
        if locs:
            H += ["<details><summary>Largest locations in this bucket</summary>",
                  '<div class="wrap"><table><thead><tr><th>Location</th><th>Storage Settings '
                  'category</th><th class="r">Size</th></tr></thead><tbody>']
            for r in locs[:TOP]:
                neg = " neg" if r["bytes"] < 0 else ""
                H.append(f'<tr class="loc"><td><code>{escape(r["label"])}</code></td>'
                         f'<td>{escape(r["category"])}</td>'
                         f'<td class="r{neg}">{_gb(r["bytes"])}</td></tr>')
            rest = locs[TOP:]
            if rest:
                H.append(f'<tr class="more"><td colspan="2">{len(rest)} smaller locations</td>'
                         f'<td class="r">{_gb(sum(r["bytes"] for r in rest))}</td></tr>')
            H.append("</tbody></table></div></details>")
        H.append("</section>")

    # ---- a fresh Mac
    fresh = [f"Roughly the macOS bucket, {_gb(bucket_bytes[MACOS])}"]
    if groups[MACOS].get(MAC_CACHES):
        fresh.append(f", less most of its {_gb(groups[MACOS][MAC_CACHES])} of caches, indexes, "
                     "logs and swap: those grow with use, and a new Mac starts with a few GB "
                     "of them")
    fresh.append(".")
    if groups[MACOS].get(DOWNLOADED):
        fresh.append(f" Several of its downloaded components ({_gb(groups[MACOS][DOWNLOADED])} "
                     "here) only arrive once a feature such as Siri or dictation is used.")
    fresh.append(" The Apple Intelligence models can't be measured; once Apple Intelligence is "
                 "on they add several GB, counted in Unknown.")
    if groups[APPS].get(APPLE_OPTIONAL):
        fresh.append(" If iMovie, GarageBand, Pages, Keynote and Numbers come preinstalled, add "
                     f"{_gb(groups[APPS][APPLE_OPTIONAL])}.")
    H += ["<section>", "<h2>What a brand-new Mac would carry</h2>",
          f"<p>{''.join(fresh)}</p>", "</section>"]

    # ---- judgement calls
    calls = []
    hidden = [L for L in ("~/.npm", "~/.cache") if label_bytes.get(L)]
    if hidden:
        calls.append(" and ".join(f"<code>{L}</code> ({_gb(label_bytes[L])})" for L in hidden)
                     + (" are hidden home folders" if len(hidden) > 1 else
                        " is a hidden home folder")
                     + ", which Storage Settings counts as Documents. Here they count as app "
                       "caches, because that is what they are.")
    if label_bytes.get("/private/var/folders"):
        calls.append(f"<code>/private/var/folders</code> ({_gb(label_bytes['/private/var/folders'])}) "
                     "is temporary space macOS manages for every program, so some of it is "
                     "apps' temporary files. It counts as macOS caches because the scan can't "
                     "tell whose each file is.")
    calls += ["The Spotlight index covers your own files but counts as macOS.",
              "Photos and Messages count as your data even where iCloud also stores them.",
              "Apple apps' data (Safari, Reminders, Keychain and so on) counts as your data, not "
              "macOS: a fresh Mac has almost none of it, and it grows with use.",
              "App data (Application Support, containers) counts as apps even where part of it "
              "is regenerable: the scan can't tell which part."]
    H += ["<section>", "<h2>Calls that could go either way</h2>", "<ul>"]
    H += [f"<li>{c}</li>" for c in calls]
    H += ["</ul>", "</section>"]

    # ---- quick to reclaim
    reclaim = []
    if label_bytes.get("~/.npm"):
        reclaim.append(f"<code>~/.npm</code>: {_gb(label_bytes['~/.npm'])}, cleared with "
                       "<code>npm cache clean --force</code>.")
    if groups[CACHES].get(BUILD):
        reclaim.append(f"Build output in code projects: {_gb(groups[CACHES][BUILD])}, cleared "
                       "with each project's clean command (for example <code>cargo clean</code>).")
    if label_bytes.get("~/.cache"):
        reclaim.append(f"<code>~/.cache</code>: {_gb(label_bytes['~/.cache'])}, mostly package "
                       "downloads that come back only as needed.")
    if reclaim:
        H += ["<section>", "<h2>Quick to reclaim</h2>", "<ul>"]
        H += [f"<li>{c}</li>" for c in reclaim]
        H += ["</ul>", "</section>"]

    from .report import sharing_rows
    H += ['<section><h2>APFS private and shared allocations</h2>',
          '<p>Supplementary measurements do not change bucket totals. Shared references '
          'may overlap other files or snapshots; do not sum them as unique space. '
          'Partial values exclude unknown allocations. Private bytes are not guaranteed deletion savings.</p>',
          '<table><tr><th>Location</th><th>Allocated</th><th>Private</th>'
          '<th>Shared references</th><th>Coverage</th></tr>']
    for values in sharing_rows(result):
        H.append('<tr>' + ''.join('<td>' + escape(v) + '</td>' for v in values) + '</tr>')
    H.append('</table></section>')
    H += ["</main>", "</body>", "</html>", ""]
    return "\n".join(H)
