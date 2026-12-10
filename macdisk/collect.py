"""Walk the Data volume and classify usage into System Settings > Storage categories.

Privacy model: a path's name is emitted only when it sits in an allowlisted
location (system folders, ~/Library app-data folders, /Applications). Personal
locations (Documents, Desktop, Downloads, other home folders, other users,
Photos/Mail/Messages contents, cloud storage) are reported as totals only.
"""
from __future__ import annotations

import os
import plistlib
import stat
from collections import defaultdict
from pathlib import Path

from .redact import Redactor
from .walk import Measure, Walker

CATEGORIES = [
    "Applications", "Developer", "Documents", "iCloud Drive", "Mail", "Messages",
    "Music", "Photos", "Podcasts", "TV", "Books", "Trash", "Other Users",
    "macOS", "System Data",
]

CONTAINER_MAP = {
    "com.apple.mail": "Mail",
    "com.apple.MobileSMS": "Messages",
    "com.apple.iChat": "Messages",
    "com.apple.iBooksX": "Books",
    "com.apple.BKAgentService": "Books",
    "com.apple.podcasts": "Podcasts",
    "com.apple.Music": "Music",
    "com.apple.TV": "TV",
    "com.apple.Photos": "Photos",
}
GROUP_MAP = {"groups.com.apple.podcasts": "Podcasts", "group.com.apple.tv": "TV"}
APPLE_SUPPORT = {"AddressBook", "CallHistoryDB", "CallHistoryTransactions", "CloudDocs",
                 "CrashReporter", "FileProvider", "Knowledge", "MobileSync",
                 "AppleMediaServices", "DifferentialPrivacy", "Dock", "icdd",
                 "iCloud", "Animoji", "accountsd", "networkserviceproxy"}
DEV_DOT = {".npm", ".cache", ".cargo", ".rustup", ".docker", ".gradle", ".m2", ".pyenv",
           ".nvm", ".bun", ".deno", ".gem", ".cocoapods", ".android", ".vscode",
           ".vscode-server", ".cursor", ".ollama", ".local", ".conda", ".colima",
           ".orbstack", ".lima", ".swiftpm", ".expo", ".pnpm-store", ".yarn",
           ".claude", ".continue", ".rbenv", ".sdkman", ".garmin", ".minikube",
           ".kube", ".terraform.d", ".platformio", ".julia", ".dotnet", ".nuget",
           ".codeium", ".copilot", ".lmstudio", ".huggingface", ".keras", ".pub-cache"}
DEV_CACHE_DOT = {".npm", ".cache", ".gradle", ".m2", ".pnpm-store", ".yarn", ".bun",
                 ".cocoapods", ".pub-cache", ".nuget"}
DEV_CACHES = {"Homebrew", "pip", "pypoetry", "Yarn", "CocoaPods", "org.swift.swiftpm",
              "com.apple.dt.Xcode", "go-build", "ms-playwright", "node-gyp", "JetBrains",
              "typescript", "uv", "pnpm", "deno", "electron", "electron-builder",
              "Google/AndroidStudio", "com.microsoft.VSCode.ShipIt", "Cypress"}
# Apple's own caches: macOS manages these; don't suggest clearing them.
APPLE_CACHES = {"SiriTTS", "GeoServices", "CloudKit", "FamilyCircle", "PassKit", "Maps",
                "AMSDataMigratorTool", "AssetCache", "storeassetd", "Metadata"}
CACHE_HINTS = {
    "Homebrew": "Run `brew cleanup`.",
    "pip": "Run `pip cache purge`.",
    "pypoetry": "Run `poetry cache clear --all .`.",
    "Yarn": "Run `yarn cache clean`.",
    "CocoaPods": "Run `pod cache clean --all`.",
    "pnpm": "Run `pnpm store prune`.",
    "uv": "Run `uv cache clean`.",
    "go-build": "Run `go clean -cache`.",
}
DOT_HINTS = {
    ".npm": "Run `npm cache clean --force`.",
    ".cache": "Shared by many tools; check which tool owns the large subfolders before clearing.",
    ".gradle": "Delete `~/.gradle/caches` while no Gradle build is running.",
    ".m2": "Maven downloads; delete `~/.m2/repository` to re-download on next build.",
    ".pnpm-store": "Run `pnpm store prune`.",
    ".yarn": "Run `yarn cache clean`.",
    ".bun": "Run `bun pm cache rm`.",
    ".cocoapods": "Run `pod cache clean --all`.",
    ".pub-cache": "Run `dart pub cache clean`.",
    ".nuget": "Run `dotnet nuget locals all --clear`.",
}
GENERIC_CACHE = "Cache; apps recreate it. Clear while the app is quit."
XCODE_RECLAIM = {
    "DerivedData": "Build products; safe to delete, Xcode rebuilds as needed.",
    "iOS DeviceSupport": "Symbols for devices you've connected; delete old OS versions.",
    "watchOS DeviceSupport": "Symbols for watches; delete old OS versions.",
    "Archives": "App archives; keep any you may need to re-submit or symbolicate.",
}
DEV_RECLAIM = {
    "CoreSimulator": "Run `xcrun simctl delete unavailable` and remove unused runtimes.",
}
TOTAL_ONLY_HOME = {"Documents": "Documents", "Desktop": "Documents",
                   "Downloads": "Documents", "Public": "Documents"}


def _is_apple(name: str) -> bool:
    return name.startswith("com.apple.") or ".com.apple." in name or name.startswith("group.com.apple")


def personal_names(home: Path) -> set[str]:
    """Names of entries inside personal locations, for the final leak check."""
    names: set[str] = set()
    home = Path(home)
    allowed_top = {"Library", "Applications", "Pictures", "Music", "Movies", ".Trash",
                   *TOTAL_ONLY_HOME}
    for e in _scan(home):
        if e.name not in allowed_top and not e.name.startswith("."):
            names.add(e.name)
    for d in TOTAL_ONLY_HOME:
        names.update(e.name for e in _scan(home / d))
    for d in ("Pictures", "Movies"):
        names.update(e.name for e in _scan(home / d))
    return {n for n in names if not n.startswith(".") and n not in {"TV", "Music"}}


def _scan(path: Path) -> list:
    """List a directory, but never through a symlink (it could point anywhere)."""
    try:
        if os.path.islink(path):
            return []
        return list(os.scandir(path))
    except OSError:
        return []


def _real_dir(path: Path) -> bool:
    """A directory that is not a symlink."""
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def read_app(app: Path) -> dict:
    """Read an app's Info.plist without following any symlink in the bundle:
    the .app, its Contents, Info.plist and _MASReceipt must all be real."""
    info = {}
    contents = app / "Contents"
    inside = _real_dir(app) and _real_dir(contents)
    if inside:
        try:
            # O_NONBLOCK so a named pipe can't block the open; then read only
            # regular files (never pipes, devices or sockets).
            fd = os.open(contents / "Info.plist",
                         os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as f:
                if stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    info = plistlib.load(f)
        except Exception:
            pass
    if not isinstance(info, dict):
        info = {}
    bundle_id = info.get("CFBundleIdentifier")
    version = info.get("CFBundleShortVersionString")
    return {
        "name": app.name[:-4],
        "bundle_id": bundle_id if isinstance(bundle_id, str) else "",
        "version": str(version) if isinstance(version, (str, int, float)) else "",
        "source": "App Store" if inside and _real_dir(contents / "_MASReceipt") else "Other",
    }


class Collector:
    def __init__(self, root: Path, home: Path, redactor: Redactor, progress=None):
        self.root, self.home, self.r = Path(root), Path(home), redactor
        self.progress = progress
        self.w = Walker(on_progress=progress.tick if progress else None)
        self.items: list[dict] = []
        self.apps: list[dict] = []
        self.bundle_ids: set[str] = set()
        self.doc_types: dict = defaultdict(int)

    # ---------- helpers ----------
    def at(self, label: str) -> None:
        """Report the area being scanned. Callers pass only labels the report
        itself may contain; they are redacted again here."""
        if self.progress:
            self.progress.area(self.r.text(label))

    def disp(self, path: Path) -> str:
        path = Path(path)
        try:
            return "~/" + str(path.relative_to(self.home))
        except ValueError:
            return "/" + str(path.relative_to(self.root))

    def emit(self, label: str, category: str, m: Measure, tags=(), reclaim=None,
             note=None, key=None) -> None:
        if not m.exists and not m.bytes:
            return
        if category == "Documents":
            for k, v in m.by_ext.items():
                self.doc_types[k] += v
        self.items.append({"label": label, "category": category, "bytes": m.bytes,
                           "files": m.files, "unreadable": m.unreadable, "sharing": m.sharing(),
                           "tags": list(tags), "reclaim": reclaim, "note": note,
                           "key": key})

    def emit_path(self, path: Path, category: str, by_ext: bool | None = None, **kw) -> None:
        if by_ext is None:
            by_ext = category == "Documents"
        self.at(self.disp(path))
        self.emit(self.disp(path), category, self.w.measure(path, by_ext=by_ext), **kw)

    def emit_children(self, path: Path, classify, loose_category="System Data") -> None:
        self.at(self.disp(path))
        for name, m in self.w.children(path).items():
            if name is None:
                self.emit(f"{self.disp(path)}/(files)", loose_category, m)
                continue
            cat, kw = classify(name)
            self.emit(f"{self.disp(path)}/{name}", cat, m, key=name, **kw)

    def aggregate(self, label: str, category: str, paths: list[Path],
                  by_ext: bool | None = None) -> None:
        if not paths:
            return
        if by_ext is None:
            by_ext = category == "Documents"
        self.at(label)
        total = Measure()
        for p in paths:
            total.add(self.w.measure(p, by_ext=by_ext))
        self.emit(label, category, total)

    # ---------- applications ----------
    def scan_apps(self, apps_dir: Path, depth: int = 0) -> None:
        if depth == 0:
            self.at(self.disp(apps_dir))
        loose = []
        for e in sorted(_scan(apps_dir), key=lambda e: e.name):
            p = Path(e.path)
            if e.name.endswith(".app") and e.is_dir(follow_symlinks=False):
                info = read_app(p)
                m = self.w.measure(p)
                info.update(location=self.disp(apps_dir), bytes=m.bytes, sharing=m.sharing())
                self.apps.append(info)
                self.bundle_ids.add(info["bundle_id"])
                self.emit(self.disp(p), "Applications", m, key=info["bundle_id"])
            elif e.is_dir(follow_symlinks=False) and depth == 0:
                self.scan_apps(p, depth + 1)
            else:
                loose.append(p)
        if loose:
            self.aggregate(f"{self.disp(apps_dir)}/(other files)", "Applications", loose)

    # ---------- home ----------
    def scan_home(self) -> None:
        h = self.home
        other, hidden = [], []
        for e in sorted(_scan(h), key=lambda e: e.name):
            name, p = e.name, Path(e.path)
            if e.is_symlink():
                (hidden if name.startswith(".") else other).append(p)
            elif name == "Library":
                self.scan_library(p)
            elif name == "Applications":
                self.scan_apps(p)
            elif name in TOTAL_ONLY_HOME:
                self.emit_path(p, TOTAL_ONLY_HOME[name])
            elif name == "Pictures":
                kids = _scan(p)
                libs = [Path(k.path) for k in kids if k.name.endswith(".photoslibrary")]
                rest = [Path(k.path) for k in kids if not k.name.endswith(".photoslibrary")]
                self.aggregate(f"~/Pictures/Photos libraries ({len(libs)})", "Photos", libs)
                self.aggregate("~/Pictures (other)", "Documents", rest)
            elif name in ("Music", "Movies"):
                special = {"Music": ("Music", "Music"), "Movies": ("TV", "TV")}[name]
                kids = _scan(p)
                media = [Path(k.path) for k in kids if k.name == special[0]]
                rest = [Path(k.path) for k in kids if k.name != special[0]]
                for m in media:
                    self.emit_path(m, special[1])
                self.aggregate(f"~/{name} (other)", "Documents", rest)
            elif name == ".Trash":
                self.emit_path(p, "Trash", reclaim="Empty the Trash.")
            elif name in DEV_DOT:
                # Storage Settings files hidden home items under Documents; they
                # stay out of the by-type breakdown so caches don't swamp it.
                self.emit_path(p, "Documents", by_ext=False, tags=["dev"],
                               reclaim=DOT_HINTS.get(name) if name in DEV_CACHE_DOT else None)
            elif name.startswith("."):
                hidden.append(p)
            else:
                other.append(p)
        self.aggregate(f"~/Other folders and files ({len(other)})", "Documents", other)
        self.aggregate(f"~/Other hidden items ({len(hidden)})", "Documents", hidden,
                       by_ext=False)

    def scan_library(self, lib: Path) -> None:
        for e in sorted(_scan(lib), key=lambda e: e.name):
            name, p = e.name, Path(e.path)
            if not e.is_dir(follow_symlinks=False):
                continue
            handler = {
                "Containers": self._containers,
                "Group Containers": self._group_containers,
                "Application Support": self._app_support,
                "Caches": self._caches,
                "Developer": self._developer,
                "Mobile Documents": self._mobile_documents,
            }.get(name)
            if handler:
                handler(p)
            elif name == "Mail":
                self.emit_path(p, "Mail")
            elif name == "Messages":
                self.emit_path(p, "Messages")
            elif name == "CloudStorage":
                # totals only: no child names, no extension breakdown
                self.emit_path(p, "Documents", by_ext=False,
                               note="Third-party cloud drives; total only.")
            else:
                self.emit_path(p, "System Data")
        loose = [Path(e.path) for e in _scan(lib) if not e.is_dir(follow_symlinks=False)]
        self.aggregate("~/Library/(files)", "System Data", loose)

    def _mobile_documents(self, p: Path) -> None:
        # Totals only: a container-shaped name can still carry private text.
        self.emit_path(p, "iCloud Drive", by_ext=False)

    def _containers(self, p: Path) -> None:
        def classify(n):
            if n in CONTAINER_MAP:
                return CONTAINER_MAP[n], {}
            if n in self.bundle_ids:
                return "Applications", {}
            return ("System Data" if _is_apple(n) else "Applications"), {}
        self.emit_children(p, classify)

    def _group_containers(self, p: Path) -> None:
        def classify(n):
            for suffix, cat in GROUP_MAP.items():
                if n.endswith(suffix):
                    return cat, {}
            return ("System Data" if _is_apple(n) else "Applications"), {}
        self.emit_children(p, classify)

    def _app_support(self, p: Path) -> None:
        def classify(n):
            apple = _is_apple(n) or n in APPLE_SUPPORT
            return ("System Data" if apple else "Applications"), {}
        self.emit_children(p, classify)

    def _caches(self, p: Path) -> None:
        def classify(n):
            dev = n in DEV_CACHES
            apple = _is_apple(n) or n in APPLE_CACHES
            reclaim = None if apple else CACHE_HINTS.get(n, GENERIC_CACHE)
            return "System Data", {"tags": ["dev"] if dev else [], "reclaim": reclaim}
        self.emit_children(p, classify)

    def _developer(self, p: Path) -> None:
        self.at(self.disp(p))
        if (p / "Xcode").is_dir() and not (p / "Xcode").is_symlink():
            for sub, sm in self.w.children(p / "Xcode").items():
                label = f"{self.disp(p)}/Xcode/{sub}" if sub else f"{self.disp(p)}/Xcode/(files)"
                self.emit(label, "Developer", sm, tags=["dev"], reclaim=XCODE_RECLAIM.get(sub))
        for name, m in self.w.children(p, skip={"Xcode"}).items():
            label = f"{self.disp(p)}/{name}" if name else f"{self.disp(p)}/(files)"
            self.emit(label, "Developer", m, tags=["dev"], reclaim=DEV_RECLAIM.get(name))

    # ---------- system (Data volume root) ----------
    def scan_root(self) -> None:
        for e in sorted(_scan(self.root), key=lambda e: e.name):
            name, p = e.name, Path(e.path)
            if e.is_symlink():
                self.emit_path(p, "System Data", by_ext=False)
            elif name == "Applications":
                self.scan_apps(p)
            elif name == "System":
                # system assets downloaded onto the Data volume; Storage Settings
                # counts these under macOS
                self.scan_system(p)
            elif name == "Users":
                self.scan_users(p)
            elif name == "Library":
                self.at("/Library")
                for n, m in self.w.children(p, skip={"Developer"}).items():
                    self.emit(f"/Library/{n or '(files)'}", "System Data", m)
                if (p / "Developer").is_dir() and not (p / "Developer").is_symlink():
                    for sub, sm in self.w.children(p / "Developer").items():
                        self.emit(f"/Library/Developer/{sub or '(files)'}", "Developer", sm,
                                  tags=["dev"], reclaim=DEV_RECLAIM.get(sub))
            elif name in ("private", "opt", "usr") and e.is_dir(follow_symlinks=False):
                self.at(f"/{name}")
                skip = {"var"} if name == "private" else set()
                if skip and (p / "var").is_dir() and not (p / "var").is_symlink():
                    var = p / "var"
                    db = var / "db"
                    expand_db = db.is_dir() and not db.is_symlink()
                    for sub, sm in self.w.children(var, skip={"db"} if expand_db else set()).items():
                        self.emit(f"/private/var/{sub or '(files)'}", "System Data", sm,
                                  note=VAR_NOTES.get(sub))
                    if expand_db:
                        self.at("/private/var/db")
                        for sub, sm in self.w.children(db).items():
                            self.emit(f"/private/var/db/{sub or '(files)'}", "System Data", sm,
                                      note=DB_NOTES.get(sub),
                                      tags=["ai"] if sub in AI_DB else [])
                for n, m in self.w.children(p, skip=skip).items():
                    dev = (name, n) in {("opt", "homebrew"), ("usr", "local")}
                    self.emit(f"/{name}/{n or '(files)'}", "System Data", m,
                              tags=["dev"] if dev else [])
            else:
                self.emit_path(p, "System Data")

    def scan_system(self, system: Path) -> None:
        """/System on the Data volume: one row per folder, with Library/AssetsV2
        (downloadable OS components) split by asset family and the Apple
        Intelligence model families combined into one row."""
        lib, assets = system / "Library", system / "Library" / "AssetsV2"
        expand_lib = lib.is_dir() and not lib.is_symlink()
        expand_assets = expand_lib and assets.is_dir() and not assets.is_symlink()
        self.at("/System")
        for n, m in self.w.children(system, skip={"Library"} if expand_lib else set()).items():
            self.emit(f"/System/{n or '(files)'}", "macOS", m)
        if not expand_lib:
            return
        for n, m in self.w.children(lib, skip={"AssetsV2"} if expand_assets else set()).items():
            self.emit(f"/System/Library/{n or '(files)'}", "macOS", m)
        if not expand_assets:
            return
        self.at("/System/Library/AssetsV2")
        ai = sorted(e.name for e in _scan(assets)
                    if e.name.startswith(AI_ASSET_PREFIX) and e.is_dir(follow_symlinks=False))
        for n, m in self.w.children(assets, skip=set(ai)).items():
            self.emit(f"/System/Library/AssetsV2/{n or '(files)'}", "macOS", m,
                      note=asset_note(n) if n else None)
        if ai:
            total = Measure()
            for n in ai:
                total.add(self.w.measure(assets / n))
            note = "Apple Intelligence on-device models."
            if total.unreadable:
                note += (" Protected by System Integrity Protection: they can't be measured, "
                         "even with Full Disk Access and sudo, so their space is in Unattributed.")
            self.emit(f"/System/Library/AssetsV2/Apple Intelligence models ({len(ai)})",
                      "macOS", total, tags=["ai"], note=note)

    def scan_users(self, users: Path) -> None:
        others = []
        for e in _scan(users):
            p = Path(e.path)
            if e.is_symlink():
                self.aggregate("/Users/(files)", "System Data", [p])
            elif p == self.home:
                self.scan_home()
            elif e.name == "Shared":
                self.emit_path(p, "Documents")
            elif e.is_dir(follow_symlinks=False):
                others.append(p)
            else:
                self.aggregate("/Users/(files)", "System Data", [p])
        self.aggregate(f"Other user accounts ({len(others)})", "Other Users", others)

    def run(self) -> dict:
        # apps first so container bundle IDs can be matched
        for apps_dir in (self.root / "Applications", self.home / "Applications"):
            for e in _scan(apps_dir):
                if e.name.endswith(".app") and e.is_dir(follow_symlinks=False):
                    self.bundle_ids.add(read_app(Path(e.path))["bundle_id"])
        self.scan_root()
        self.join_app_data()
        home_items = [i for i in self.items if i["label"].startswith("~")]
        sharing_keys = Measure().sharing().keys()
        home_sharing = {k: sum(i["sharing"][k] for i in home_items) for k in sharing_keys}
        result = {
            "categories": CATEGORIES,
            "items": self.items,
            "apps": sorted(self.apps, key=lambda a: -(a["bytes"] + a["data_bytes"])),
            "doc_types": {k: {"bytes": v} for k, v in
                          sorted(self.doc_types.items(), key=lambda kv: -kv[1])},
            "home_total": {"sharing": home_sharing, "bytes": sum(i["bytes"] for i in home_items),
                           "unreadable": sum(i["unreadable"] for i in home_items)},
        }
        for i in result["items"]:
            i.pop("key", None)
        scrubbed = self.r.scrub(result, keys=False)
        # File extensions are data, even though they are stored as mapping keys.
        scrubbed["doc_types"] = self.r.scrub(result["doc_types"])
        return scrubbed

    def join_app_data(self) -> None:
        data_parents = ("~/Library/Containers/", "~/Library/Caches/",
                        "~/Library/Application Support/", "~/Library/Group Containers/")
        for app in self.apps:
            keys = {app["bundle_id"].lower(), app["name"].lower()} - {""}
            app["data_bytes"], app["data_locations"] = 0, []
            app["data_sharing"] = Measure().sharing()
            for i in self.items:
                if i["label"].startswith(data_parents) and i.get("key") \
                        and i["key"].lower() in keys:
                    app["data_bytes"] += i["bytes"]
                    for k in app["data_sharing"]:
                        app["data_sharing"][k] += i["sharing"][k]
                    app["data_locations"].append(i["label"])


AI_ASSET_PREFIX = "com_apple_MobileAsset_UAF_FM_"
# Asset families in /System/Library/AssetsV2, matched on the name with the
# com_apple_MobileAsset_ and UAF_ prefixes removed. First match wins.
ASSET_NAMES = [
    ("Siri_TextToSpeech", "Siri voices"),
    ("Siri_Understanding", "Siri language understanding"),
    ("Siri", "Siri"),
    ("Speech_AutomaticSpeechRecognition", "Dictation (speech recognition)"),
    ("TTSAXResourceModelAssets", "Spoken content voices (Accessibility)"),
    ("VoiceServices", "Voices"),
    ("VoiceTrigger", "\"Hey Siri\" detection"),
    ("LinguisticData", "Language data (keyboard, autocorrect)"),
    ("Photos_SpatialPhotos", "Photos spatial photos"),
    ("PhotosCuratedMusic", "Photos Memories music"),
    ("VCPMobileAssets", "Photos and video analysis"),
    ("SpotlightResources", "Spotlight"),
    ("SearchQueryUnderstanding", "Search query understanding"),
    ("DictionaryServices", "Dictionaries"),
    ("Translation", "Translation"),
    ("Shortcuts", "Shortcuts"),
    ("CoreSuggestions", "Siri Suggestions"),
    ("ContextKit", "Siri Suggestions context"),
    ("VideoAppsMusicAssets", "Clips / iMovie music"),
    ("GameController", "Game controller database"),
    ("PKITrustStore", "Certificate trust store"),
    ("Font", "Downloadable fonts"),
    ("GeoPolygonDataAssets", "Maps region data"),
    ("phoneNumberResolver", "Phone number lookup data"),
    ("RecoveryOSUpdateBrain", "Recovery update helper"),
    ("SafariBackgroundImage", "Safari start page images"),
]
ASSET_DIR_NOTES = {
    "PreinstalledAssetsV2": "Components that came preinstalled with macOS.",
    "persisted": "Asset bookkeeping.", "history": "Asset bookkeeping.",
    "manifests": "Asset bookkeeping.", "locks": "Asset bookkeeping.",
    "analytics": "Asset bookkeeping.",
}


def asset_note(name: str) -> str | None:
    if name in ASSET_DIR_NOTES:
        return ASSET_DIR_NOTES[name]
    short = name.removeprefix("com_apple_MobileAsset_").removeprefix("UAF_")
    for key, label in ASSET_NAMES:
        if short.startswith(key):
            return label + "."
    return None


AI_DB = {"AppleIntelligencePlatform", "modelmanagerd"}
DB_NOTES = {
    "diagnostics": "Unified system log store; macOS rotates it.",
    "uuidtext": "Lookup data for the system log.",
    "Spotlight-V100": "Spotlight search index.",
    "Spotlight": "Spotlight search index.",
    "oah": "Rosetta translations of Intel apps.",
    "KernelExtensionManagement": "Approved and staged kernel extensions.",
    "receipts": "Installer package receipts.",
    "powerlog": "Battery and energy history.",
    "systemstats": "Performance and power statistics.",
    "SystemPolicyConfiguration": "Gatekeeper and security policy.",
    "biome": "On-device usage history for Siri and suggestions.",
    "CoreDuet": "On-device usage history for Siri and suggestions.",
    "knowledgegraphd": "On-device knowledge graph for Siri and suggestions.",
    "AppleIntelligencePlatform": "Apple Intelligence state.",
    "modelmanagerd": "Apple Intelligence model manager.",
    "coreml": "Compiled machine-learning models.",
    "caches": "System caches.",
    "sysdiagnose": "Diagnostic reports.",
    "DumpPanic": "Kernel panic dumps.",
    "Wallpapers": "Wallpaper assets.",
    "timezone": "Time zone data.",
}

VAR_NOTES = {
    "vm": "Swap and sleep image; managed by macOS.",
    "folders": "Per-user temporary files and caches; cleared over time and at restart.",
    "db": "System databases (Spotlight, diagnostics, etc.).",
    "log": "System logs.",
}


def collect(root: Path, home: Path, redactor: Redactor, progress=None) -> dict:
    return Collector(root, home, redactor, progress=progress).run()
