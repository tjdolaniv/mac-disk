"""Regression tests for the second external review (findings 1-4)."""
import json
import os
import subprocess

import pytest

from macdisk import disk
from macdisk.collect import collect
from macdisk.disk import capacity_cmd, parse_apfs, scanned_device_for
from macdisk.redact import Redactor
from macdisk.report import category_totals

from conftest import COMPUTER, USER, make_app, write


@pytest.fixture
def bare(tmp_path):
    root = tmp_path / "root"
    home = root / "Users" / USER
    (home / "Library").mkdir(parents=True)
    return tmp_path, root, home


def run(root, home):
    return collect(root=root, home=home, redactor=Redactor(str(home), USER, [COMPUTER]))


# ---------- 1. the scan path never becomes JavaScript source ----------

NASTY = ['/tmp/a"b', '/tmp/a\\b', '/tmp/x");evil();("', "/tmp/it's", "/tmp/`x`${y}"]


@pytest.mark.parametrize("path", NASTY)
def test_1_script_source_is_constant_and_path_is_a_separate_argument(path):
    cmd = capacity_cmd(path)
    assert cmd[:-1] == capacity_cmd("/")[:-1]      # script never changes
    assert cmd[-1] == path                          # path arrives unchanged
    assert all(path not in part for part in cmd[:-1])


def test_1_relative_paths_become_absolute_so_they_cannot_look_like_options():
    assert capacity_cmd("-e")[-1] == os.path.abspath("-e")


def test_1_important_available_runs_the_fixed_command(monkeypatch):
    seen = {}

    def fake(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "123\n", "")

    monkeypatch.setattr(disk.subprocess, "run", fake)
    assert disk.important_available('/tmp/x");evil();("') == 123
    assert seen["cmd"] == capacity_cmd('/tmp/x");evil();("')


# ---------- 2. iCloud is totals-only ----------

def test_2_icloud_is_one_total_with_no_child_names(bare):
    _, root, home = bare
    md = home / "Library" / "Mobile Documents"
    write(md / "iCloud~example~PRIVATEPROJECT" / "x", 1000)
    write(md / "com~apple~CloudDocs" / "Secret.pdf", 1000)
    write(md / "Holiday in Lisbon" / "a", 1000)
    write(md / "loose.txt", 1000)
    r = run(root, home)
    blob = json.dumps(r)
    for name in ("PRIVATEPROJECT", "CloudDocs", "Holiday", "Secret", "loose"):
        assert name not in blob, name
    icloud = [i for i in r["items"] if i["category"] == "iCloud Drive"]
    assert [i["label"] for i in icloud] == ["~/Library/Mobile Documents"]
    assert icloud[0]["bytes"] > 0


# ---------- 3. reconcile only from the Data volume's mount root ----------

def test_3_scan_scope_requires_the_mount_root(tmp_path):
    mnt = tmp_path / "Data"
    (mnt / "Users").mkdir(parents=True)
    info = {"DeviceIdentifier": "disk3s5", "MountPoint": str(mnt)}
    assert scanned_device_for(str(mnt), info) == "disk3s5"
    assert scanned_device_for(str(mnt) + "/", info) == "disk3s5"
    assert scanned_device_for(str(mnt / "Users"), info) is None


APFS = {"Containers": [{"ContainerReference": "disk3", "CapacityCeiling": 1000,
                        "CapacityFree": 100, "Volumes": [
    {"DeviceIdentifier": "disk3s1", "Name": "Macintosh HD", "Roles": ["System"], "CapacityInUse": 100},
    {"DeviceIdentifier": "disk3s5", "Name": "Data", "Roles": ["Data"], "CapacityInUse": 600},
    {"DeviceIdentifier": "disk3s6", "Name": "VM", "Roles": ["VM"], "CapacityInUse": 20},
]}]}


def scanned(d):
    return [v["name"] for v in d["volumes"] if v["scanned"]]


def test_3_data_mount_root_is_reconciled():
    d = parse_apfs(APFS, "disk3", 100, scanned_device="disk3s5")  # nothing purgeable
    assert scanned(d) == ["Data"]
    res = {"items": [{"category": "System Data", "bytes": 40},
                     {"category": "Documents", "bytes": 500}], "disk": d}
    tot, parts = category_totals(res)
    assert tot["macOS"] == 100
    assert parts["Unattributed on scanned volume"] == 600 - 540
    assert tot["System Data"] == 40 + 20 + 60


def test_3_subdirectory_of_data_is_not_reconciled():
    d = parse_apfs(APFS, "disk3", 300, scanned_device=None)  # not the mount root
    assert scanned(d) == []
    tot, parts = category_totals({"items": [{"category": "System Data", "bytes": 40}], "disk": d})
    assert parts == {}
    assert tot["System Data"] == 40
    assert "macOS" not in tot


def test_3_system_volume_mount_root_is_not_double_counted():
    d = parse_apfs(APFS, "disk3", 300, scanned_device="disk3s1")
    assert scanned(d) == []                      # only a Data volume can be "scanned"
    res = {"items": [{"category": "System Data", "bytes": 40}], "disk": d}
    tot, parts = category_totals(res)
    assert tot.get("macOS", 0) + tot["System Data"] == 40


def test_3_scanned_flag_on_non_data_volume_is_ignored_by_report():
    res = {"items": [{"category": "System Data", "bytes": 40}],
           "disk": {"volumes": [{"role": "System", "name": "s", "bytes": 100, "scanned": True}]}}
    tot, _ = category_totals(res)
    assert tot.get("macOS", 0) == 0 and tot["System Data"] == 40


# ---------- 4. app metadata never read through symlinks ----------

def test_4_symlinked_app_is_not_read_or_used_for_classification(bare):
    tmp, root, home = bare
    make_app(tmp / "outside", "Leaky", "com.apple.leaky")
    (root / "Applications").mkdir()
    os.symlink(tmp / "outside" / "Leaky.app", root / "Applications" / "Leaky.app")
    write(home / "Library" / "Containers" / "com.apple.leaky" / "x", 100)
    r = run(root, home)
    cats = {i["label"]: i["category"] for i in r["items"]}
    assert cats["~/Library/Containers/com.apple.leaky"] == "System Data"
    assert "Leaky" not in {a["name"] for a in r["apps"]}


@pytest.mark.parametrize("link", ["Contents", "Contents/Info.plist", "Contents/_MASReceipt"])
def test_4_symlinks_inside_a_real_bundle_are_not_followed(bare, link):
    tmp, root, home = bare
    outside = make_app(tmp / "outside", "Source", "com.outside.secret", app_store=True)
    app = root / "Applications" / "Real.app"
    target = outside / link
    dest = app / link
    if link != "Contents":
        make_app(root / "Applications", "Real", "com.real.app")
        if dest.is_dir():
            import shutil
            shutil.rmtree(dest)
        elif dest.exists():
            dest.unlink()
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target, dest)
    r = run(root, home)
    assert "com.outside.secret" not in json.dumps(r)
    real = {a["name"]: a for a in r["apps"]}["Real"]
    assert real["source"] == "Other"
    if link == "Contents":
        assert real["bundle_id"] == "" and real["version"] == ""


def test_3_mount_point_finds_the_enclosing_volume_root(tmp_path):
    from macdisk.disk import mount_point
    sub = tmp_path / "a" / "b"
    sub.mkdir(parents=True)
    m = mount_point(str(sub))
    # Firmlinks mean the mount root need not be a textual prefix of the path
    # (e.g. /private/var lives on /System/Volumes/Data), so only sanity-check.
    assert os.path.isabs(m) and os.path.isdir(m)


def test_3_parse_df_handles_spaces_in_mount_point():
    from macdisk.disk import parse_df_mount
    out = ("Filesystem   1024-blocks      Used Available Capacity  Mounted on\n"
           "/dev/disk3s5   478724992 392257304  33059488    93%    /System/Volumes/Data\n")
    assert parse_df_mount(out) == "/System/Volumes/Data"
    out2 = ("Filesystem 1024-blocks Used Available Capacity Mounted on\n"
            "/dev/disk5s1 100 50 50 50% /Volumes/Backups of Someone's Mac\n")
    assert parse_df_mount(out2) == "/Volumes/Backups of Someone's Mac"
