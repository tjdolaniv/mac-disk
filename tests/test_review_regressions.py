"""Regression tests for the external review findings (1-6)."""
import json
import os
import plistlib
from pathlib import Path

import pytest

from macdisk import cli
from macdisk.collect import collect
from macdisk.disk import parse_apfs
from macdisk.redact import Redactor
from macdisk.report import category_totals, render
from macdisk.walk import Walker

from conftest import COMPUTER, USER, make_app, write


@pytest.fixture
def bare(tmp_path):
    """An empty fake root with just a home Library."""
    root = tmp_path / "root"
    home = root / "Users" / USER
    (home / "Library").mkdir(parents=True)
    return tmp_path, root, home


def run(root, home):
    return collect(root=root, home=home, redactor=Redactor(str(home), USER, [COMPUTER]))


def items_total(result):
    return sum(i["bytes"] for i in result["items"])


# ---------- 1. cloud storage stays totals-only ----------

def test_1_icloud_names_outside_container_id_pattern_are_hidden(bare):
    _, root, home = bare
    md = home / "Library" / "Mobile Documents"
    write(md / "Holiday in Lisbon" / "a", 1000)            # not a container ID
    write(md / "com~apple~CloudDocs" / "Secret.pdf", 1000)
    write(md / "iCloud~md~obsidian" / "x", 1000)
    write(md / "57T9237FN3~net~whatever" / "x", 1000)
    r = run(root, home)
    blob = json.dumps(r)
    assert "Holiday in Lisbon" not in blob
    assert "Secret" not in blob
    labels = {i["label"]: i["category"] for i in r["items"]}
    assert labels["~/Library/Mobile Documents/com~apple~CloudDocs"] == "iCloud Drive"
    assert labels["~/Library/Mobile Documents/iCloud~md~obsidian"] == "iCloud Drive"
    assert labels["~/Library/Mobile Documents/57T9237FN3~net~whatever"] == "iCloud Drive"
    assert labels["~/Library/Mobile Documents/Other items (1)"] == "iCloud Drive"


def test_1_third_party_cloud_files_add_no_extension_buckets(bare):
    _, root, home = bare
    write(home / "Library" / "CloudStorage" / "Dropbox" / "x.gsheet", 1000)
    r = run(root, home)
    assert ".gsheet" not in r["doc_types"]
    assert "Dropbox" not in json.dumps(r)


# ---------- 2. symlinked named directories are not followed ----------

@pytest.mark.parametrize("link_at", [
    "Users/{u}/Applications", "Users/{u}/Library", "Users/{u}/Pictures",
    "Users/{u}/Music", "Users/{u}/Library/Containers",
    "Users/{u}/Library/Developer", "Users/{u}/Library/Mobile Documents",
    "Applications", "Library", "private",
])
def test_2_symlinked_named_dirs_expose_nothing_outside_the_tree(bare, link_at):
    tmp, root, home = bare
    outside = tmp / "outside"
    write(outside / "Secret Folder" / "Music" / "x", 10)
    write(outside / "Secret Folder" / "var" / "x", 10)
    make_app(outside / "Secret Folder", "Hidden Thing", "a.b")
    make_app(outside, "Leaky", "c.d")
    link = root / link_at.format(u=USER)
    if link.exists():
        link.rmdir()
    link.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(outside, link)
    blob = json.dumps(run(root, home))
    for name in ("Secret Folder", "Hidden Thing", "Leaky"):
        assert name not in blob, f"{name} leaked via {link_at}"


# ---------- 3. leak guard does not trip on fixed report text ----------

@pytest.mark.parametrize("folder", ["report", "Mac", "storage", "Caches", "Developer"])
def test_3_personal_folder_matching_template_words_still_writes(fake_root, fake_home,
                                                                tmp_path, folder):
    write(fake_home / "Documents" / folder / "x", 100)
    write(fake_home / folder / "y", 100)
    path = cli.main(["--root", str(fake_root), "--home", str(fake_home),
                     "--out", str(tmp_path / "out"), "--no-disk"])
    assert path.exists()


# ---------- 4. hard links are not lost by measuring twice ----------

@pytest.mark.parametrize("where", [
    "Users/{u}/Library/Developer/Xcode/DerivedData",
    "Library/Developer/Tools",
    "private/var/db",
])
def test_4_hardlinks_in_expanded_dirs_are_counted(bare, where):
    _, root, home = bare
    d = root / where.format(u=USER)
    a = write(d / "a", 40_000)
    os.link(a, d / "b")
    r = run(root, home)
    w = Walker()
    actual = sum(w.measure(root / p).bytes for p in ["Library", "private", "Users"])
    assert actual > 0
    assert items_total(r) == actual


# ---------- 5. malformed Info.plist values ----------

@pytest.mark.parametrize("plist", [
    {"CFBundleIdentifier": 123, "CFBundleShortVersionString": 4},
    {"CFBundleIdentifier": ["x"]},
    ["not", "a", "dict"],
])
def test_5_malformed_bundle_plists_do_not_crash(bare, plist):
    _, root, home = bare
    contents = root / "Applications" / "Odd.app" / "Contents"
    contents.mkdir(parents=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    write(home / "Library" / "Containers" / "123" / "x", 100)
    r = run(root, home)
    app = {a["name"]: a for a in r["apps"]}["Odd"]
    assert app["bundle_id"] == "" and isinstance(app["version"], str)


# ---------- 6. APFS reconciliation ----------

APFS = {"Containers": [{"ContainerReference": "disk3", "CapacityCeiling": 100,
                        "CapacityFree": 10, "Volumes": [
    {"DeviceIdentifier": "disk3s1", "Name": "Macintosh HD", "Roles": ["System"], "CapacityInUse": 20},
    {"DeviceIdentifier": "disk3s5", "Name": "Data", "Roles": ["Data"], "CapacityInUse": 60},
    {"DeviceIdentifier": "disk3s7", "Name": "Other", "Roles": [], "CapacityInUse": 5},
]}]}


def test_6_scanned_volume_is_the_one_root_lives_on():
    d = parse_apfs(APFS, "disk3", 30, scanned_device="disk3s7")
    assert [v["name"] for v in d["volumes"] if v["scanned"]] == ["Other"]
    d = parse_apfs(APFS, "disk3", 30, scanned_device="disk3s5")
    assert [v["name"] for v in d["volumes"] if v["scanned"]] == ["Data"]
    d = parse_apfs(APFS, "disk3", 30, scanned_device="disk3s1s1")  # sealed snapshot of System
    assert [v["name"] for v in d["volumes"] if v["scanned"]] == ["Macintosh HD"]


def test_6_no_negative_system_data_without_a_scanned_volume():
    res = {"items": [{"category": "System Data", "bytes": 5_000}],
           "disk": {"volumes": [{"role": "System", "name": "x", "bytes": 1}]}}
    tot, parts = category_totals(res)
    assert tot["System Data"] == 5_000
    assert "Unattributed on Data volume" not in parts


def test_6_unattributed_uses_scanned_volume_not_data_role():
    res = {"items": [{"category": "System Data", "bytes": 3}],
           "disk": {"volumes": [
               {"role": "Data", "name": "Data", "bytes": 60, "scanned": False},
               {"role": "None", "name": "Other", "bytes": 5, "scanned": True}]}}
    _, parts = category_totals(res)
    assert parts["Unattributed on scanned volume"] == 2


def test_6_report_renders_without_data_role():
    res = {"categories": ["System Data"], "items": [
        {"label": "/x", "category": "System Data", "bytes": 5, "files": 1,
         "unreadable": 0, "tags": [], "reclaim": None, "note": None}],
        "disk": {"container_size": 100, "free": 10, "available": 30, "purgeable": 20,
                 "used_as_shown": 70, "volumes": [{"role": "System", "name": "x", "bytes": 1}]}}
    md = render(res)
    assert "-" not in md.split("## Storage Settings categories")[1].split("##")[0].replace("---", "").replace("–", "")
