"""Shared fixtures: a fake Mac filesystem seeded with decoy personal names.

Every name in DECOYS must never appear in collector output or the report.
"""
import os
import plistlib
from pathlib import Path

import pytest

DECOYS = [
    "Secret Tax Return 2025",
    "Medical Records",
    "Divorce Letter",
    "ProjectNightingale",
    "jane.doe@example.com",
    "Bank Statement March",
    "my-private-repo",
    "Holiday in Lisbon",
    "Personal Album",
    "Client Acme Contract",
    "Grandma Recipes",
    "Résumé Final",
]

USER = "testuser"
COMPUTER = "Testy’s MacBook Air"  # curly apostrophe, like macOS uses


def write(path: Path, size: int = 10_000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def make_app(apps_dir: Path, name: str, bundle_id: str, size: int = 50_000,
             app_store: bool = False) -> Path:
    app = apps_dir / f"{name}.app"
    contents = app / "Contents"
    contents.mkdir(parents=True, exist_ok=True)
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump({"CFBundleIdentifier": bundle_id,
                       "CFBundleShortVersionString": "1.2.3",
                       "CFBundleName": name}, f)
    write(contents / "MacOS" / name.replace(" ", ""), size)
    if app_store:
        write(contents / "_MASReceipt" / "receipt", 100)
    return app


@pytest.fixture
def fake_root(tmp_path: Path) -> Path:
    """A fake '/' containing /Applications, /Library, /private/var and /Users."""
    root = tmp_path / "root"
    home = root / "Users" / USER

    # --- Applications ---
    apps = root / "Applications"
    make_app(apps, "Slack", "com.tinyspeck.slackmacgap", 200_000, app_store=True)
    make_app(apps, "Xcode", "com.apple.dt.Xcode", 500_000, app_store=True)
    make_app(apps / "Utilities", "Helper Tool", "com.vendor.helper", 20_000)
    make_app(home / "Applications", "Chrome Apps", "com.google.Chrome.app.x", 5_000)

    # --- System-level ---
    write(root / "Library" / "Caches" / "com.apple.something" / "blob", 30_000)
    write(root / "Library" / "Developer" / "CommandLineTools" / "usr" / "clang", 80_000)
    write(root / "private" / "var" / "vm" / "sleepimage", 90_000)
    write(root / "private" / "var" / "folders" / "zz" / "randomhash" / "C" / "x", 7_000)
    write(root / "opt" / "homebrew" / "Cellar" / "git" / "bin", 40_000)
    write(root / "Users" / "Shared" / "shared.bin", 4_000)
    # another user's home (name is personal)
    write(root / "Users" / "otherperson" / "Documents" / "Divorce Letter.pdf", 60_000)

    # --- Home: personal content ---
    write(home / "Documents" / "Secret Tax Return 2025.pdf", 120_000)
    write(home / "Documents" / "Medical Records" / "scan1.jpg", 70_000)
    write(home / "Documents" / "Résumé Final.docx", 9_000)
    write(home / "Desktop" / "Bank Statement March.xlsx", 8_000)
    write(home / "Downloads" / "Client Acme Contract.pdf", 33_000)
    write(home / "Downloads" / "ProjectNightingale" / "a.zip", 44_000)
    write(home / "my-private-repo" / "main.py", 3_000)
    write(home / "Grandma Recipes.txt", 2_000)
    write(home / ".Trash" / "Divorce Letter.pdf", 11_000)
    write(home / ".npm" / "_cacache" / "blob", 15_000)
    write(home / ".somethingsecret" / "Holiday in Lisbon.txt", 1_000)

    # Pictures / Music / Movies
    write(home / "Pictures" / "Photos Library.photoslibrary" / "originals" / "Holiday in Lisbon.heic", 250_000)
    write(home / "Pictures" / "Personal Album" / "img.png", 12_000)
    write(home / "Music" / "Music" / "Media.localized" / "Grandma Recipes.m4a", 25_000)
    write(home / "Movies" / "TV" / "Media.localized" / "show.mp4", 35_000)
    write(home / "Movies" / "Holiday in Lisbon.mov", 45_000)

    # --- Home: Library ---
    lib = home / "Library"
    write(lib / "Containers" / "com.tinyspeck.slackmacgap" / "Data" / "Library" / "jane.doe@example.com" / "db", 66_000)
    write(lib / "Containers" / "com.apple.mail" / "Data" / "x", 3_000)
    write(lib / "Containers" / "com.apple.iBooksX" / "Data" / "Grandma Recipes.epub", 5_000)
    write(lib / "Containers" / "com.apple.photoanalysisd" / "Data" / "x", 6_000)
    write(lib / "Group Containers" / "UBF8T346G9.Office" / "Client Acme Contract.docx", 7_000)
    write(lib / "Group Containers" / "group.com.apple.notes" / "NoteStore.sqlite", 8_000)
    write(lib / "Group Containers" / "243LU875E5.groups.com.apple.podcasts" / "x", 9_000)
    write(lib / "Application Support" / "Google" / "Chrome" / "Profile jane.doe@example.com" / "History", 22_000)
    write(lib / "Application Support" / "Slack" / "Cache" / "x", 18_000)
    write(lib / "Application Support" / "com.apple.TCC" / "TCC.db", 1_000)
    write(lib / "Caches" / "com.tinyspeck.slackmacgap" / "Cache.db", 14_000)
    write(lib / "Caches" / "Homebrew" / "downloads" / "x", 13_000)
    write(lib / "Developer" / "Xcode" / "DerivedData" / "my-private-repo-abcdef" / "Build" / "x", 77_000)
    write(lib / "Developer" / "Xcode" / "iOS DeviceSupport" / "18.0" / "x", 55_000)
    write(lib / "Developer" / "CoreSimulator" / "Devices" / "UUID" / "data" / "x", 66_000)
    write(lib / "Mail" / "V10" / "jane.doe@example.com" / "INBOX.mbox" / "Divorce Letter.emlx", 40_000)
    write(lib / "Messages" / "Attachments" / "ab" / "Holiday in Lisbon.jpg", 30_000)
    write(lib / "Mobile Documents" / "com~apple~CloudDocs" / "Medical Records.pdf", 5_000)
    write(lib / "Mobile Documents" / "iCloud~md~obsidian" / "Documents" / "Secret Tax Return 2025.md", 2_000)
    write(lib / "CloudStorage" / "GoogleDrive-jane.doe@example.com" / "My Drive" / "Divorce Letter.pdf", 3_000)
    write(lib / "Logs" / "DiagnosticReports" / "x.ips", 4_000)
    write(lib / "Preferences" / "com.apple.finder.plist", 1_000)
    return root


@pytest.fixture
def fake_home(fake_root: Path) -> Path:
    return fake_root / "Users" / USER
