"""Storage by origin: every measured location in one of macOS, apps, your data,
app caches or unknown, and the standalone HTML page that shows it."""
import re
import zipfile

import pytest

from macdisk import cli
from macdisk.origin import (APPS, CACHES, MACOS, UNKNOWN, USER, BUCKETS, MAC_CACHES,
                            APP_CACHES, PKG_CACHES, APP_LOGS, classify, origin_rows,
                            render_html)
from macdisk.report import category_totals

from conftest import DECOYS, USER as USERNAME

SD = "System Data"
GB = 1_000_000_000


def item(label, category=SD, bytes=1_000, tags=()):
    return {"label": label, "category": category, "bytes": bytes, "files": 1,
            "unreadable": 0, "tags": list(tags), "reclaim": None, "note": None}


# ---------- classify ----------

@pytest.mark.parametrize("label", [
    "/System/Library/Caches", "/Library/Caches", "/private/var/folders",
    "/.Spotlight-V100", "~/Library/Metadata", "~/Library/Biome", "/private/var/db/biome",
    "~/Library/DuetExpertCenter", "~/Library/Containers/com.apple.mediaanalysisd",
    "~/Library/Containers/com.apple.photoanalysisd", "/private/var/db/diagnostics",
    "/private/var/db/uuidtext", "/private/var/log", "~/Library/Caches/com.apple.helpd",
    "~/Library/Caches/com.apple.Safari", "~/Library/Caches/SiriTTS",
    "~/Library/Caches/GeoServices", "~/Library/Caches/CloudKit", "~/Library/Caches/PassKit",
    "~/Library/Caches/GameKit",
])
def test_macos_caches_go_to_the_macos_bucket(label):
    assert classify(item(label)) == (MACOS, MAC_CACHES)


@pytest.mark.parametrize("label,category", [
    ("~/.npm", "Documents"), ("~/.cache", "Documents"), ("~/Library/Caches/pip", SD),
    ("~/Library/Caches/Homebrew", SD), ("~/Library/Caches/node-gyp", SD)])
def test_package_manager_caches_are_app_caches(label, category):
    assert classify(item(label, category)) == (CACHES, PKG_CACHES)


@pytest.mark.parametrize("label", [
    "~/Library/Caches/bitwarden-updater", "~/Library/Caches/Google",
    "~/Library/Caches/com.microsoft.OneDrive", "~/Library/Caches/(files)"])
def test_third_party_caches_are_app_caches(label):
    assert classify(item(label)) == (CACHES, APP_CACHES)


def test_user_logs_are_app_logs():
    assert classify(item("~/Library/Logs")) == (CACHES, APP_LOGS)


@pytest.mark.parametrize("it,expected", [
    (item("/System/Library/AssetsV2/com_apple_MobileAsset_UAF_Siri_Understanding", "macOS"),
     (MACOS, "Downloaded macOS components (Siri, dictation, language, Photos)")),
    (item("/System/Library/AssetsV2/com_apple_MobileAsset_VideoAppsMusicAssets", "macOS"),
     (APPS, "Apple optional apps (iMovie, GarageBand, iWork)")),
    (item("/Applications/Slack.app", "Applications"), (APPS, "Third-party app bundles")),
    (item("/Applications/GarageBand.app", "Applications"),
     (APPS, "Apple optional apps (iMovie, GarageBand, iWork)")),
    (item("~/Library/Containers/com.example.app/Data/Library/Caches", "Applications"),
     (APPS, "App data (Application Support, containers)")),
    (item("~/Library/Developer/Xcode", "Developer"),
     (APPS, "Developer tools (Xcode tools, toolchains, Homebrew)")),
    (item("~/.rustup", "Documents"), (APPS, "Developer tools (Xcode tools, toolchains, Homebrew)")),
    (item("/Library/Application Support/Adobe"), (APPS, "App data (Application Support, containers)")),
    (item("~/Pictures/Photos Library.photoslibrary", "Photos"), (USER, "Photos")),
    (item("~/Documents", "Documents"),
     (USER, "Personal files (Documents, Desktop, Downloads, projects)")),
    (item("/private/var/db/receipts"), (MACOS, "macOS system state (/private/var/db, /Library, settings)")),
    (item("~/Library/Safari"),
     (USER, "Apple apps' data (Safari, Reminders, FaceTime, iCloud sync, Keychain, ...)")),
])
def test_other_locations(it, expected):
    assert classify(it) == expected


# ---------- origin_rows ----------

def result(with_disk=True, doc_types=None):
    items = [item("/Applications/Slack.app", "Applications", 40 * GB),
             item("~/Documents", "Documents", 10 * GB),
             item("~/.npm", "Documents", 5 * GB),
             item("/System/Library/Caches", "macOS", 1 * GB)]
    r = {"categories": ["Applications", "Documents", "macOS", SD], "items": items,
         "doc_types": doc_types or {}}
    if with_disk:
        r["disk"] = {"purgeable": 3 * GB, "used_as_shown": 0, "volumes": [
            {"role": "System", "bytes": 12 * GB, "scanned": False},
            {"role": "Preboot", "bytes": 8 * GB, "scanned": False},
            {"role": "Recovery", "bytes": 1 * GB, "scanned": False},
            {"role": "VM", "bytes": 2 * GB, "scanned": False},
            {"role": "Data", "bytes": 60 * GB, "scanned": True}]}
    return r


def by(rows, key):
    out = {}
    for r in rows:
        out[r[key]] = out.get(r[key], 0) + r["bytes"]
    return out


def test_rows_add_up_to_the_category_totals():
    r = result()
    tot, _ = category_totals(r)
    assert sum(x["bytes"] for x in origin_rows(r)) == sum(tot.values())


def test_volume_figures_land_in_their_buckets():
    rows = origin_rows(result())
    groups = by(rows, "group")
    assert groups["Sealed system volume (macOS itself)"] == 12 * GB
    assert groups["Preboot (boot files, Safari/system cryptexes)"] == 8 * GB
    assert groups["Recovery and Update volumes"] == 1 * GB
    assert groups[MAC_CACHES] == 1 * GB + 2 * GB          # system caches + swap
    # Data volume 60 GB, measured 56 GB, purgeable 3 GB
    assert by(rows, "bucket")[UNKNOWN] == 1 * GB


def test_without_volume_figures_only_measured_locations():
    rows = origin_rows(result(with_disk=False))
    assert sum(x["bytes"] for x in rows) == 56 * GB
    assert UNKNOWN not in by(rows, "bucket")


def test_build_output_moves_from_personal_files_to_app_caches():
    rows = origin_rows(result(doc_types={".rlib": {"bytes": 2 * GB}, ".pyc": {"bytes": GB},
                                         ".dylib": {"bytes": GB}, ".pdf": {"bytes": 4 * GB}}))
    b = by(rows, "bucket")
    assert b[USER] == 10 * GB - 4 * GB
    assert b[CACHES] == 5 * GB + 4 * GB
    groups = by(rows, "group")
    assert groups["Build output in code projects (.rlib, .o, .rmeta, .a, .pyc)"] == 3 * GB
    assert groups["Installed libraries in projects (.dylib, .so, .node: venvs, node_modules)"] == GB


def test_every_row_is_in_a_known_bucket():
    assert {r["bucket"] for r in origin_rows(result())} <= set(BUCKETS)


# ---------- render_html ----------

def test_html_is_standalone():
    html = render_html(result())
    assert html.startswith("<!DOCTYPE html>")
    assert not re.search(r"""(src|href)=["']?(https?:|//)""", html)
    assert "<script" not in html
    assert "@import" not in html


def test_html_shows_buckets_rules_groups_and_locations():
    r = result()
    r["meta"] = {"generated": "2026-12-08 05:33", "macos": "27.2.1",
                 "hardware": {"model": "Mac mini (2024)", "chip": "Apple M4", "memory": "16 GB"}}
    html = render_html(r)
    for b in (MACOS, APPS, USER, CACHES):
        assert f">{b}<" in html
    assert MAC_CACHES in html
    assert "/Applications/Slack.app" in html
    assert "Mac mini (2024)" in html and "2026-12-08 05:33" in html
    assert "40.00 GB" in html                                  # Slack, in its bucket's table
    assert "Rule:" in html


def test_html_escapes_labels():
    r = result()
    r["items"].append(item("~/Library/Caches/<b>odd&name", SD, GB))
    html = render_html(r)
    assert "<b>odd" not in html
    assert "&lt;b&gt;odd&amp;name" in html


def test_html_lists_at_most_15_locations_per_bucket_and_counts_the_rest():
    r = result(with_disk=False)
    r["items"] += [item(f"~/Library/Caches/app{i}", SD, GB + i) for i in range(20)]
    html = render_html(r)
    caches = html.split(f'id="caches"', 1)[1].split("</section>", 1)[0]
    assert caches.count('<tr class="loc">') == 15
    assert "6 smaller locations" in caches            # 21 locations: 20 caches + ~/.npm


# ---------- the CLI option ----------

def run(fake_root, fake_home, out, *extra):
    return cli.main(["--root", str(fake_root), "--home", str(fake_home),
                     "--out", str(out), "--no-disk", "--quiet", *extra])


def test_by_origin_writes_the_page_and_adds_it_to_the_zip(fake_root, fake_home, tmp_path):
    path = run(fake_root, fake_home, tmp_path / "r", "--by-origin")
    page = path.parent / "storage-by-origin.html"
    assert page.read_text().startswith("<!DOCTYPE html>")
    z = zipfile.ZipFile(next(path.parent.glob("mac-storage-report-*.zip")))
    names = {n.split("/", 1)[1] for n in z.namelist()}
    assert "storage-by-origin.html" in names
    top = z.namelist()[0].split("/")[0]
    assert "storage-by-origin.html" in z.read(f"{top}/SUMMARY.md").decode()


def test_without_the_option_no_page_is_written(fake_root, fake_home, tmp_path):
    path = run(fake_root, fake_home, tmp_path / "r")
    assert not (path.parent / "storage-by-origin.html").exists()


def test_page_contains_no_personal_names(fake_root, fake_home, tmp_path):
    path = run(fake_root, fake_home, tmp_path / "r", "--by-origin")
    html = (path.parent / "storage-by-origin.html").read_text()
    assert USERNAME not in html
    for d in DECOYS:
        assert d not in html
