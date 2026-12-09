"""`macdisk --memory`: sample memory for a while and write its own report and zip."""
import io
import json
import zipfile

import pytest

from macdisk import cli, memory
from macdisk.bundle import write_zip
from macdisk.progress import Progress

from conftest import DECOYS, USER, write
from test_memory import GIB, VM_STAT, FakeClock, fake_sources
from test_progress import Clock, FakeTTY


def run_memory(fake_home, out, *extra):
    return cli.main(["--memory", "--duration", "0", "--home", str(fake_home),
                     "--out", str(out), "--no-disk", "--quiet", *extra])


@pytest.fixture
def no_disk_scan(monkeypatch):
    monkeypatch.setattr(cli, "collect", lambda **kw: pytest.fail("disk scan ran"))


def test_memory_run_writes_report_data_and_zip(fake_home, tmp_path, monkeypatch, no_disk_scan):
    fake_sources(monkeypatch, [("/Applications/Slack.app/Contents/MacOS/Slack", 3 * GIB),
                               ("/usr/libexec/WindowServer", GIB),
                               ("/usr/sbin/daemon", None)])
    path = run_memory(fake_home, tmp_path / "r")
    assert path.name == "memory-report.md"
    md = path.read_text()
    assert "# Mac memory report" in md
    assert "Memory Used" in md and "Slack" in md and "WindowServer" in md
    data = json.loads((path.parent / "memory.json").read_text())
    assert data["groups"][0]["label"] == "Slack"
    zips = list(path.parent.glob("*.zip"))
    assert [z.name.startswith("mac-memory-report-") for z in zips] == [True]
    names = {n.split("/", 1)[1] for n in zipfile.ZipFile(zips[0]).namelist()}
    assert {"memory-report.md", "memory.json", "README.md", "METHODOLOGY.md"} <= names


def test_memory_output_contains_nothing_personal(fake_home, tmp_path, monkeypatch, no_disk_scan):
    procs = [(f"{fake_home}/{d}/run", GIB) for d in DECOYS]
    procs += [(f"{fake_home}/Documents/{d}.app/Contents/MacOS/x", GIB) for d in DECOYS]
    procs += [(f"/private/var/folders/x/T/go-build/exe/{d}", GIB) for d in DECOYS]
    fake_sources(monkeypatch, procs)
    path = run_memory(fake_home, tmp_path / "r")
    for f in path.parent.iterdir():
        if f.suffix in (".md", ".json"):
            text = f.read_text()
            for d in DECOYS:
                assert d not in text, (f.name, d)
            assert USER not in text


def test_leak_guard_blocks_personal_names_from_home(fake_home, tmp_path, monkeypatch,
                                                    no_disk_scan):
    write(fake_home / "Documents" / "Medical Records" / "x", 10)
    monkeypatch.setattr(memory, "TOOL_DOT", memory.TOOL_DOT | {"my-private-repo"})
    fake_sources(monkeypatch, [(f"{fake_home}/my-private-repo/Medical Records", GIB)])
    out = tmp_path / "r"
    with pytest.raises(cli.LeakError):
        run_memory(fake_home, out)
    assert not any(out.rglob("*.md"))


def test_system_app_sharing_a_personal_folder_name_is_allowed(fake_home, tmp_path,
                                                              monkeypatch, no_disk_scan):
    write(fake_home / "Documents" / "Slack" / "x", 10)
    fake_sources(monkeypatch, [("/Applications/Slack.app/Contents/MacOS/Slack", GIB)])
    assert run_memory(fake_home, tmp_path / "r").exists()


def test_duration_and_interval_are_passed_to_the_sampler(fake_home, tmp_path, monkeypatch,
                                                         no_disk_scan):
    seen = {}
    real = memory.sample

    def spy(duration, interval, home, **kw):
        seen.update(duration=duration, interval=interval)
        clock = FakeClock()
        return real(duration, interval, home, clock=clock, sleep=clock.sleep)

    fake_sources(monkeypatch, [("/usr/libexec/WindowServer", GIB)])
    monkeypatch.setattr(memory, "sample", spy)
    cli.main(["--memory", "--duration", "120", "--interval", "10", "--home", str(fake_home),
              "--out", str(tmp_path / "r"), "--no-disk", "--quiet"])
    assert seen == {"duration": 120.0, "interval": 10.0}


def test_memory_report_explains_sampling_and_coverage(fake_home, tmp_path, monkeypatch,
                                                      no_disk_scan):
    fake_sources(monkeypatch, [("/usr/libexec/WindowServer", GIB), ("/usr/sbin/d", None)])
    md = run_memory(fake_home, tmp_path / "r").read_text()
    assert "1 sample" in md
    assert "Memory pressure" in md
    assert "could not be read" in md and "sudo" in md


# ---------- status line and zip prefix ----------

def test_progress_status_line():
    out, clock = FakeTTY(), Clock()
    p = Progress(stream=out, clock=clock)
    clock.t = 12
    p.status("sample 3/19 · memory used 13 GB")
    assert "[00:12] sample 3/19 · memory used 13 GB" in out.getvalue()
    plain = io.StringIO()
    Progress(stream=plain, clock=Clock()).status("sample 1/2")
    assert plain.getvalue() == "  sample 1/2\n"


def test_finish_without_file_counts_omits_them():
    out = io.StringIO()
    p = Progress(stream=out, clock=Clock())
    p.finish("Memory report written")
    assert "files" not in out.getvalue()


def test_write_zip_prefix(tmp_path):
    d = tmp_path / "2026-12-08-101500"
    d.mkdir()
    (d / "memory.json").write_text("{}")
    z = write_zip(d, ["memory.json"], hardware={"model": "Mac mini (2024)"},
                  prefix="mac-memory-report")
    assert z.name == "mac-memory-report-mac-mini-2024-2026-12-08-101500.zip"
