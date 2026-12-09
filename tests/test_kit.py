"""`macdisk --make-kit DEST`: copy what's needed to run on another Mac (e.g. onto
a USB key), with a double-clickable script that writes reports next to it."""
import os
import stat
import subprocess
import sys
from pathlib import Path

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


# ---------- a portable Python on the key ----------
# The key holds the Python build as one archive (python.tar.gz); the run script
# unpacks it into a temporary folder on the Mac it runs on, and removes it after.

FAKE_PY = """#!/bin/bash
echo "bundled $0 $*" >> "$LOG"
"""


def fake_python(tmp_path, tarball=True):
    """A stand-in for a python-build-standalone build: python/bin/python3 is a
    symlink to python3.13, as in the real thing."""
    root = tmp_path / "pbs"
    b = root / "python" / "bin"
    b.mkdir(parents=True)
    (b / "python3.13").write_text(FAKE_PY)
    (b / "python3.13").chmod(0o755)
    (b / "python3").symlink_to("python3.13")
    (root / "python" / "lib" / "python3.13").mkdir(parents=True)
    (root / "python" / "lib" / "python3.13" / "os.py").write_text("")
    if not tarball:
        return root / "python"
    import tarfile
    t = tmp_path / "cpython-3.13-aarch64-apple-darwin-install_only.tar.gz"
    with tarfile.open(t, "w:gz") as z:
        z.add(root / "python", arcname="python")
    return t


def members(archive):
    import tarfile
    with tarfile.open(archive) as z:
        return {m.name: m for m in z.getmembers()}


def key(tmp_path):
    d = tmp_path / "key"
    d.mkdir()
    return d


@pytest.mark.parametrize("tarball", [True, False])
def test_kit_holds_python_as_one_archive(tmp_path, tarball):
    folder = kit.make_kit(key(tmp_path), python=fake_python(tmp_path, tarball))
    archive = folder / kit.PY_ARCHIVE
    assert archive.is_file()
    assert not (folder / "python").exists()
    m = members(archive)
    assert m["python/bin/python3"].issym()            # unpacked on the Mac, so links survive
    assert "python/lib/python3.13/os.py" in m


def test_a_downloaded_archive_is_copied_as_is(tmp_path):
    src = fake_python(tmp_path)
    folder = kit.make_kit(key(tmp_path), python=src)
    assert (folder / kit.PY_ARCHIVE).read_bytes() == src.read_bytes()


def test_python_must_look_like_a_python_build(tmp_path):
    import tarfile
    (tmp_path / "notpython").mkdir()
    with pytest.raises(ValueError):
        kit.make_kit(tmp_path, python=tmp_path / "notpython")
    t = tmp_path / "other.tar.gz"
    with tarfile.open(t, "w:gz") as z:
        z.add(tmp_path / "notpython", arcname="python")
    with pytest.raises(ValueError):
        kit.make_kit(tmp_path, python=t)


def test_unsafe_archives_are_refused(tmp_path):
    import io
    import tarfile
    t = tmp_path / "evil.tar.gz"
    with tarfile.open(t, "w:gz") as z:
        data = b"x"
        info = tarfile.TarInfo("python/../../escaped")
        info.size = len(data)
        z.addfile(info, io.BytesIO(data))
    dest = key(tmp_path)
    with pytest.raises(ValueError):
        kit.make_kit(dest, python=t)
    assert not (dest / "mac-disk" / kit.PY_ARCHIVE).exists()


def test_remaking_without_python_keeps_the_archive(tmp_path):
    dest = key(tmp_path)
    kit.make_kit(dest, python=fake_python(tmp_path))
    folder = kit.make_kit(dest)
    assert (folder / kit.PY_ARCHIVE).is_file()


def test_unpacked_python_from_an_older_kit_is_removed(tmp_path):
    dest = key(tmp_path)
    old = dest / "mac-disk" / "python" / "bin"
    old.mkdir(parents=True)
    (old / "python3").write_text("old")
    folder = kit.make_kit(dest, python=fake_python(tmp_path))
    assert not (folder / "python").exists()


def test_make_kit_reports_progress(tmp_path):
    said = []
    kit.make_kit(key(tmp_path), python=fake_python(tmp_path), say=said.append)
    text = " ".join(said)
    assert "Python" in text and "macdisk" in text


def test_make_kit_option_passes_python_and_prints_progress(tmp_path, capsys):
    folder = cli.main(["--make-kit", str(key(tmp_path)), "--python", str(fake_python(tmp_path))])
    assert (folder / kit.PY_ARCHIVE).is_file()
    assert "Python" in capsys.readouterr().err


# ---------- which Python the run script uses ----------

def run_script(tmp_path, folder, arch="arm64", clt=True, system_python=True):
    """Run the kit's script with stand-ins for uname, xcode-select, sudo,
    python3 and open, and return (exit code, output, python calls)."""
    stubs = tmp_path / "stubs"
    stubs.mkdir(exist_ok=True)
    log = tmp_path / "calls.log"
    scripts = {
        "uname": f'echo {arch}',
        "xcode-select": "exit 0" if clt else "exit 2",
        "sudo": 'if [ "$1" = -v ]; then exit 1; fi; exec "$@"',
        "open": "exit 0",
    }
    if system_python:
        scripts["python3"] = 'echo "system $0 $*" >> "$LOG"'
    for name, body in scripts.items():
        (stubs / name).write_text(f"#!/bin/bash\n{body}\n")
        (stubs / name).chmod(0o755)
    # Without the developer tools, /usr/bin/python3 is only a placeholder; the
    # script must decide by xcode-select, not by whether python3 is on PATH.
    env = {"PATH": f"{stubs}:/bin:/usr/bin", "LOG": str(log), "HOME": str(tmp_path),
           "TMPDIR": str(tmp_path / "machine-tmp")}
    (tmp_path / "machine-tmp").mkdir(exist_ok=True)
    out = subprocess.run(["/bin/bash", str(folder / kit.RUN_SCRIPT)], input="\n\n\n",
                         env=env, capture_output=True, text=True, timeout=30)
    calls = log.read_text().splitlines() if log.exists() else []
    return out.returncode, out.stdout + out.stderr, calls


def test_run_script_unpacks_the_bundled_python_and_cleans_up(tmp_path):
    folder = kit.make_kit(key(tmp_path), python=fake_python(tmp_path))
    code, text, calls = run_script(tmp_path, folder, clt=False, system_python=False)
    assert code == 0, text
    assert [c.split()[0] for c in calls] == ["bundled", "bundled"]
    assert "--memory" in calls[0] and "--read-settings" in calls[1]
    assert all(" -B " in c for c in calls)            # no cache files on the key, even under sudo
    used = calls[0].split()[1]
    assert not used.startswith(str(folder))            # ran from the Mac's disk, not the key
    assert not Path(used).exists()                     # and the temporary copy is gone
    assert not list((tmp_path / "machine-tmp").iterdir())


def test_run_script_uses_the_macs_python_on_intel(tmp_path):
    folder = kit.make_kit(key(tmp_path), python=fake_python(tmp_path))
    code, text, calls = run_script(tmp_path, folder, arch="x86_64")
    assert code == 0, text
    assert [c.split()[0] for c in calls] == ["system", "system"]
    assert "Apple Silicon" in text


def test_run_script_without_any_python_explains_and_stops(tmp_path):
    folder = kit.make_kit(tmp_path)
    code, text, calls = run_script(tmp_path, folder, clt=False, system_python=False)
    assert code == 1 and calls == []
    assert "--python" in text and "Command Line Developer Tools" in text
