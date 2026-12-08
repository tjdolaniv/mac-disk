import io

from macdisk import cli
from macdisk.progress import Progress
from macdisk.walk import Walker

from conftest import DECOYS, USER, write


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_tty_shows_area_files_bytes_and_elapsed():
    out, clock = FakeTTY(), Clock()
    p = Progress(stream=out, clock=clock, interval=0.2)
    p.area("~/Library/Caches")
    clock.t = 75
    p.tick(12_345, 5_000_000_000)
    text = out.getvalue()
    assert "~/Library/Caches" in text
    assert "12,345 files" in text
    assert "5 GB" in text
    assert "01:15" in text
    assert "\r" in text  # updates in place


def test_tty_ticks_are_throttled():
    out, clock = FakeTTY(), Clock()
    p = Progress(stream=out, clock=clock, interval=0.2)
    p.area("x")
    before = out.getvalue().count("\r")
    for i in range(100):
        p.tick(i, i)          # clock never advances
    assert out.getvalue().count("\r") == before


def test_non_tty_prints_one_line_per_area_and_no_carriage_returns():
    out = io.StringIO()
    p = Progress(stream=out, clock=Clock())
    p.area("~/Documents")
    p.tick(10, 10)
    p.area("~/Library/Caches")
    p.area("~/Library/Caches")  # repeated area isn't printed twice
    text = out.getvalue()
    assert "\r" not in text
    assert text.count("~/Library/Caches") == 1
    assert "~/Documents" in text


def test_step_and_finish_end_the_status_line():
    out, clock = FakeTTY(), Clock()
    p = Progress(stream=out, clock=clock)
    p.area("x")
    p.step("Reading volume information")
    clock.t = 61
    p.finish("Report written")
    text = out.getvalue()
    assert "Reading volume information" in text
    assert text.endswith("\n")
    assert "01:01" in text


def test_walker_reports_cumulative_progress(tmp_path):
    for i in range(5):
        write(tmp_path / "a" / f"{i}.bin", 1000)
    for i in range(5):
        write(tmp_path / "b" / f"{i}.bin", 1000)
    calls = []
    w = Walker(on_progress=lambda f, b: calls.append((f, b)), every=2)
    w.measure(tmp_path / "a")
    w.measure(tmp_path / "b")
    files = [c[0] for c in calls]
    assert files == sorted(files) and files[-1] == 10
    assert calls[-1][1] > 0


def test_cli_status_output_contains_nothing_personal(fake_root, fake_home, tmp_path, capsys):
    cli.main(["--root", str(fake_root), "--home", str(fake_home),
              "--out", str(tmp_path / "out"), "--no-disk"])
    err = capsys.readouterr().err
    assert "~/Library/Containers" in err       # areas are shown
    assert "Report written" in err
    for d in DECOYS:
        assert d not in err
    assert USER not in err
    assert str(fake_root) not in err


def test_cli_quiet_prints_no_status(fake_root, fake_home, tmp_path, capsys):
    cli.main(["--root", str(fake_root), "--home", str(fake_home),
              "--out", str(tmp_path / "out"), "--no-disk", "--quiet"])
    assert capsys.readouterr().err == ""
