"""`macdisk --make-kit DEST`: copy what's needed to run on another Mac (e.g. onto
a USB key), with a double-clickable script that writes reports next to it."""
import os
import stat
import subprocess
import sys

import pytest

from macdisk import cli, kit

PKG = sorted(p.name for p in (kit.REPO / "macdisk").glob("*.py"))


def test_kit_has_package_docs_and_run_script(tmp_path):
    folder = kit.make_kit(tmp_path)
    assert folder == tmp_path / "mac-disk"
    assert sorted(p.name for p in (folder / "macdisk").iterdir()) == PKG
    for f in ("README.md", "METHODOLOGY.md", "LICENSE", "apple-figures.example.json",
              kit.HOWTO, kit.RUN_SCRIPT):
        assert (folder / f).is_file(), f
    mode = (folder / kit.RUN_SCRIPT).stat().st_mode
    assert mode & stat.S_IXUSR


def test_kit_leaves_out_reports_tests_and_caches(tmp_path):
    folder = kit.make_kit(tmp_path)
    names = {p.name for p in folder.rglob("*")}
    assert not names & {"reports", "tests", "__pycache__", ".git", "pyproject.toml"}
    assert not any(n.endswith(".pyc") for n in names)


def test_remaking_the_kit_updates_files_and_keeps_reports(tmp_path):
    folder = kit.make_kit(tmp_path)
    (folder / "reports" / "2026-01-01-000000").mkdir(parents=True)
    (folder / "macdisk" / "cli.py").write_text("stale")
    (folder / "macdisk" / "gone.py").write_text("old module")
    kit.make_kit(tmp_path)
    assert (folder / "reports" / "2026-01-01-000000").is_dir()
    assert (folder / "macdisk" / "cli.py").read_text() != "stale"
    assert not (folder / "macdisk" / "gone.py").exists()


def test_destination_must_already_exist(tmp_path):
    with pytest.raises(FileNotFoundError):
        kit.make_kit(tmp_path / "typo")


def test_run_script_is_valid_bash_and_runs_both_reports(tmp_path):
    script = kit.make_kit(tmp_path) / kit.RUN_SCRIPT
    subprocess.run(["bash", "-n", str(script)], check=True)
    text = script.read_text()
    assert 'cd "$(dirname "$0")"' in text
    assert "--memory" in text and "--read-settings" in text
    assert text.count("--out reports") == 2
    assert "PYTHONDONTWRITEBYTECODE=1" in text
    assert "xcode-select" in text
    assert text.index("--memory") < text.index("--read-settings")


def test_make_kit_option_does_not_scan(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "collect", lambda **kw: pytest.fail("disk scan ran"))
    monkeypatch.setattr(cli.memory, "sample", lambda *a, **k: pytest.fail("sampled"))
    assert cli.main(["--make-kit", str(tmp_path), "--quiet"]) == tmp_path / "mac-disk"


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_kit_runs_on_its_own(tmp_path):
    """The copied folder works without the repo: run a memory sample from it."""
    folder = kit.make_kit(tmp_path)
    home = tmp_path / "zqxhome"
    (home / "Documents").mkdir(parents=True)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PYTHONPATH", None)
    out = subprocess.run([sys.executable, "-m", "macdisk", "--memory", "--duration", "0",
                          "--no-disk", "--quiet", "--home", str(home), "--out", "reports"],
                         cwd=folder, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert list((folder / "reports").glob("*/memory-report.md"))
    assert not list(folder.rglob("__pycache__"))


def test_hand_back_tolerates_volumes_without_owners(tmp_path, monkeypatch):
    """USB keys formatted ExFAT or FAT can refuse chown; the report must still finish."""
    out = tmp_path / "run"
    out.mkdir()
    (out / "a.md").write_text("x")
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_UID", "501")
    monkeypatch.setenv("SUDO_GID", "20")

    def refuse(*a):
        raise PermissionError("Operation not permitted")

    monkeypatch.setattr(os, "chown", refuse)
    cli.hand_back(tmp_path, out)
