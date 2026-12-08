"""Breaking /System (Data volume) and /private/var/db down by component."""
import os

import pytest

from macdisk.collect import collect
from macdisk.redact import Redactor
from macdisk.report import render
from macdisk.walk import Walker

from conftest import COMPUTER, USER, write

A = "/System/Library/AssetsV2"
FM = ["com_apple_MobileAsset_UAF_FM_GenerativeModels",
      "com_apple_MobileAsset_UAF_FM_Visual",
      "com_apple_MobileAsset_UAF_FM_Overrides"]


@pytest.fixture
def bare(tmp_path):
    root = tmp_path / "root"
    home = root / "Users" / USER
    (home / "Library").mkdir(parents=True)
    return root, home


def run(root, home):
    return collect(root=root, home=home, redactor=Redactor(str(home), USER, [COMPUTER]))


def items(root, home):
    return {i["label"]: i for i in run(root, home)["items"]}


@pytest.fixture
def chmod_restore():
    locked = []
    yield locked
    for p in locked:
        os.chmod(p, 0o755)


# ---------- /System ----------

def test_each_asset_family_is_its_own_macos_row_with_a_readable_name(bare):
    root, home = bare
    write(root / A[1:] / "com_apple_MobileAsset_UAF_Siri_Understanding" / "m", 5_000)
    write(root / A[1:] / "com_apple_MobileAsset_SomethingNew" / "m", 1_000)
    it = items(root, home)
    siri = it[f"{A}/com_apple_MobileAsset_UAF_Siri_Understanding"]
    assert siri["category"] == "macOS"
    assert "Siri" in siri["note"]
    assert it[f"{A}/com_apple_MobileAsset_SomethingNew"]["category"] == "macOS"
    assert "/System" not in it


def test_apple_intelligence_models_are_one_tagged_row(bare):
    root, home = bare
    for i, name in enumerate(FM):
        write(root / A[1:] / name / "model", 10_000 * (i + 1))
    it = items(root, home)
    ai = it[f"{A}/Apple Intelligence models (3)"]
    assert ai["category"] == "macOS"
    assert "ai" in ai["tags"]
    assert ai["files"] == 3
    assert not any(name in label for label in it for name in FM)


def test_unreadable_apple_intelligence_models_say_they_cannot_be_measured(bare, chmod_restore):
    root, home = bare
    p = root / A[1:] / FM[0]
    write(p / "model", 10_000)
    os.chmod(p, 0)
    chmod_restore.append(p)
    ai = items(root, home)[f"{A}/Apple Intelligence models (1)"]
    assert ai["unreadable"] >= 1
    # Confirmed on a real Mac: still blocked with Full Disk Access and sudo.
    assert "System Integrity Protection" in ai["note"]
    assert "even with Full Disk Access and sudo" in ai["note"]
    assert "may allow" not in ai["note"]


def test_rest_of_system_is_broken_down_by_folder(bare):
    root, home = bare
    write(root / "System" / "Library" / "Speech" / "x", 2_000)
    write(root / "System" / "Other" / "x", 2_000)
    write(root / A[1:] / "loose", 1_000)
    it = items(root, home)
    for label in ("/System/Library/Speech", "/System/Other", f"{A}/(files)"):
        assert it[label]["category"] == "macOS"


def test_system_breakdown_adds_up_to_the_whole_folder(bare):
    root, home = bare
    write(root / "System" / "Library" / "Speech" / "x", 2_000)
    write(root / "System" / "Other" / "x", 3_000)
    write(root / A[1:] / "com_apple_MobileAsset_UAF_Siri_Understanding" / "m", 5_000)
    write(root / A[1:] / FM[0] / "m", 7_000)
    write(root / A[1:] / "loose", 1_000)
    total = Walker().measure(root / "System").bytes
    got = sum(i["bytes"] for i in run(root, home)["items"] if i["label"].startswith("/System"))
    assert got == total


# ---------- /private/var/db ----------

def test_var_db_is_broken_down_by_folder(bare):
    root, home = bare
    db = root / "private" / "var" / "db"
    write(db / "diagnostics" / "x", 9_000)
    write(db / "Spotlight-V100" / "x", 4_000)
    write(db / "auth.db", 1_000)
    it = items(root, home)
    assert "/private/var/db" not in it
    diag = it["/private/var/db/diagnostics"]
    assert diag["category"] == "System Data"
    assert "log" in diag["note"].lower()
    assert "Spotlight" in it["/private/var/db/Spotlight-V100"]["note"]
    assert it["/private/var/db/(files)"]["category"] == "System Data"


def test_var_db_breakdown_adds_up_to_the_whole_folder(bare):
    root, home = bare
    db = root / "private" / "var" / "db"
    write(db / "diagnostics" / "x", 9_000)
    write(db / "receipts" / "x", 2_000)
    write(db / "auth.db", 1_000)
    total = Walker().measure(db).bytes
    got = sum(i["bytes"] for i in run(root, home)["items"]
              if i["label"].startswith("/private/var/db/"))
    assert got == total


@pytest.mark.parametrize("name", ["AppleIntelligencePlatform", "modelmanagerd"])
def test_apple_intelligence_state_in_var_db_is_tagged(bare, name):
    root, home = bare
    write(root / "private" / "var" / "db" / name / "x", 1_000)
    row = items(root, home)[f"/private/var/db/{name}"]
    assert row["category"] == "System Data"
    assert "ai" in row["tags"]


# ---------- report ----------

def test_report_has_an_apple_intelligence_section(bare):
    root, home = bare
    write(root / A[1:] / FM[0] / "m", 10_000)
    write(root / "private" / "var" / "db" / "modelmanagerd" / "x", 1_000)
    md = render(run(root, home))
    assert "## Apple Intelligence" in md
    section = md.split("## Apple Intelligence", 1)[1].split("\n## ", 1)[0]
    assert "Apple Intelligence models (1)" in section
    assert "/private/var/db/modelmanagerd" in section


def test_report_omits_apple_intelligence_section_when_absent(bare):
    root, home = bare
    write(root / "System" / "Library" / "Speech" / "x", 2_000)
    assert "## Apple Intelligence" not in render(run(root, home))
