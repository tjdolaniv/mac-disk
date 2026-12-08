"""Fixes after the first real run, and running under sudo."""
import types
from pathlib import Path

import pytest

from macdisk import cli
from macdisk.collect import collect
from macdisk.redact import Redactor
from macdisk.report import _notes, category_totals

from conftest import COMPUTER, USER, write


@pytest.fixture
def bare(tmp_path):
    root = tmp_path / "root"
    home = root / "Users" / USER
    (home / "Library").mkdir(parents=True)
    return tmp_path, root, home


def items(root, home):
    r = collect(root=root, home=home, redactor=Redactor(str(home), USER, [COMPUTER]))
    return {i["label"]: i for i in r["items"]}


# ---------- reclaim hints ----------

@pytest.mark.parametrize("name", ["com.apple.helpd", "SiriTTS", "GeoServices", "CloudKit",
                                  "com.apple.e5rt.e5bundlecache"])
def test_apple_caches_are_not_suggested_for_reclaiming(bare, name):
    _, root, home = bare
    write(home / "Library" / "Caches" / name / "x", 1000)
    assert not items(root, home)[f"~/Library/Caches/{name}"]["reclaim"]


def test_third_party_caches_are_still_suggested(bare):
    _, root, home = bare
    write(home / "Library" / "Caches" / "Microsoft Edge" / "x", 1000)
    assert items(root, home)["~/Library/Caches/Microsoft Edge"]["reclaim"]


@pytest.mark.parametrize("label,hint", [
    ("~/Library/Caches/Homebrew", "brew cleanup"),
    ("~/Library/Caches/pip", "pip cache purge"),
    ("~/.npm", "npm cache clean"),
])
def test_tool_caches_name_their_own_clean_command(bare, label, hint):
    _, root, home = bare
    write(home / label[2:] / "x", 1000)
    assert hint in items(root, home)[label]["reclaim"]


# ---------- notes punctuation ----------

def test_notes_are_joined_without_doubled_punctuation():
    text = _notes({"note": "Swap and sleep image; managed by macOS.", "unreadable": 3,
                   "reclaim": "x"})
    assert ".;" not in text
    assert text == "Swap and sleep image; managed by macOS; 3 unreadable; reclaimable"


# ---------- /System on the Data volume belongs to macOS ----------

def test_system_folder_on_data_volume_counts_as_macos(bare):
    _, root, home = bare
    write(root / "System" / "Library" / "AssetsV2" / "x", 1000)
    assert items(root, home)["/System/Library/AssetsV2/(files)"]["category"] == "macOS"


# ---------- System Data excludes purgeable, like Storage Settings ----------

def test_system_data_excludes_purgeable_space():
    res = {"items": [{"category": "System Data", "bytes": 40}],
           "disk": {"purgeable": 30, "volumes": [
               {"role": "Data", "name": "Data", "bytes": 100, "scanned": True},
               {"role": "VM", "name": "VM", "bytes": 5}]}}
    tot, parts = category_totals(res)
    assert parts["Purgeable (Storage Settings leaves this out)"] == -30
    assert tot["System Data"] == 40 + 5 + (100 - 40) - 30


# ---------- running under sudo ----------

def test_default_home_is_the_invoking_users_under_sudo(monkeypatch):
    monkeypatch.setattr(cli.os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_USER", "someone")
    monkeypatch.setattr(cli.pwd, "getpwnam",
                        lambda n: types.SimpleNamespace(pw_dir=f"/Users/{n}"))
    assert cli.default_home() == Path("/Users/someone")


def test_default_home_without_sudo(monkeypatch):
    monkeypatch.setattr(cli.os, "geteuid", lambda: 501)
    assert cli.default_home() == Path.home()


def test_outputs_are_handed_back_to_the_invoking_user(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(cli.os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_UID", "501")
    monkeypatch.setenv("SUDO_GID", "20")
    monkeypatch.setattr(cli.os, "chown", lambda p, u, g: calls.append((str(p), u, g)))
    out = tmp_path / "reports" / "run"
    out.mkdir(parents=True)
    (out / "report.md").write_text("x")
    cli.hand_back(tmp_path / "reports", out)
    assert (str(out / "report.md"), 501, 20) in calls
    assert (str(out), 501, 20) in calls
    assert (str(tmp_path / "reports"), 501, 20) in calls


def test_hand_back_does_nothing_without_sudo(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.os, "geteuid", lambda: 501)
    monkeypatch.setattr(cli.os, "chown", lambda *a: pytest.fail("chown called"))
    cli.hand_back(tmp_path, tmp_path)


# ---------- special files in app bundles ----------

def _read_app_in_child(app, timeout=5):
    """Run read_app in a child process so a hang fails the test instead of the suite."""
    import subprocess
    import sys
    code = ("import sys, json; from pathlib import Path; "
            "from macdisk.collect import read_app; "
            "print(json.dumps(read_app(Path(sys.argv[1]))))")
    return subprocess.run([sys.executable, "-c", code, str(app)], capture_output=True,
                          text=True, timeout=timeout, cwd=Path(__file__).parent.parent)


@pytest.mark.parametrize("kind", ["fifo", "dir"])
def test_non_regular_info_plist_is_skipped_without_hanging(tmp_path, kind):
    import json
    import os
    contents = tmp_path / "Odd.app" / "Contents"
    contents.mkdir(parents=True)
    plist = contents / "Info.plist"
    os.mkfifo(plist) if kind == "fifo" else plist.mkdir()
    r = _read_app_in_child(tmp_path / "Odd.app")
    info = json.loads(r.stdout)
    assert info["bundle_id"] == "" and info["name"] == "Odd"


def test_scan_with_fifo_info_plist_completes(fake_root, fake_home, tmp_path):
    import os
    import subprocess
    import sys
    contents = fake_root / "Applications" / "Pipe.app" / "Contents"
    contents.mkdir(parents=True)
    os.mkfifo(contents / "Info.plist")
    r = subprocess.run([sys.executable, "-m", "macdisk", "--root", str(fake_root),
                        "--home", str(fake_home), "--out", str(tmp_path / "out"),
                        "--no-disk", "--quiet"],
                       capture_output=True, text=True, timeout=30,
                       cwd=Path(__file__).parent.parent)
    assert r.returncode == 0, r.stderr[-500:]
