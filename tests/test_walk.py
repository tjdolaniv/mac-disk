import os
from pathlib import Path

from macdisk.walk import Walker, safe_ext

from conftest import write


def blocks(p: Path) -> int:
    return os.lstat(p).st_blocks * 512


def test_measure_sums_allocated_bytes(tmp_path):
    a = write(tmp_path / "d" / "a.bin", 10_000)
    b = write(tmp_path / "d" / "sub" / "b.bin", 20_000)
    m = Walker().measure(tmp_path / "d")
    assert m.bytes >= blocks(a) + blocks(b)
    assert m.files == 2
    assert m.unreadable == 0


def test_hardlinks_counted_once_across_whole_scan(tmp_path):
    a = write(tmp_path / "one" / "a.bin", 40_000)
    (tmp_path / "two").mkdir()
    os.link(a, tmp_path / "two" / "a-link.bin")
    w = Walker()
    first = w.measure(tmp_path / "one")
    second = w.measure(tmp_path / "two")
    assert first.bytes >= blocks(a)
    assert second.bytes < blocks(a)  # already counted in first


def test_symlinks_not_followed(tmp_path):
    big = write(tmp_path / "outside" / "big.bin", 100_000)
    (tmp_path / "d").mkdir()
    os.symlink(tmp_path / "outside", tmp_path / "d" / "link")
    m = Walker().measure(tmp_path / "d")
    assert m.bytes < blocks(big)


def test_unreadable_directories_are_counted_not_raised(tmp_path):
    locked = tmp_path / "d" / "locked"
    write(locked / "x.bin", 1000)
    os.chmod(locked, 0)
    try:
        m = Walker().measure(tmp_path / "d")
        assert m.unreadable == 1
    finally:
        os.chmod(locked, 0o755)


def test_missing_path_measures_zero(tmp_path):
    m = Walker().measure(tmp_path / "nope")
    assert m.bytes == 0 and m.files == 0 and not m.exists


def test_extension_buckets_when_requested(tmp_path):
    write(tmp_path / "d" / "Secret Thing.PDF", 10_000)
    write(tmp_path / "d" / "noext", 10_000)
    m = Walker().measure(tmp_path / "d", by_ext=True)
    assert set(m.by_ext) == {".pdf", "(no extension)"}


def test_children_measures_each_child_and_loose_files(tmp_path):
    write(tmp_path / "d" / "A" / "x", 1000)
    write(tmp_path / "d" / "B" / "y", 1000)
    write(tmp_path / "d" / "loose.txt", 1000)
    kids = Walker().children(tmp_path / "d")
    assert set(kids) == {"A", "B", None}  # None = loose files directly inside


def test_safe_ext_never_leaks_names():
    assert safe_ext("Secret Tax Return 2025.pdf") == ".pdf"
    assert safe_ext("archive.tar.gz") == ".gz"
    assert safe_ext("Makefile") == "(no extension)"
    assert safe_ext("weird.jane-doe-secret") == "(other)"
    assert safe_ext(".bashrc") == "(no extension)"


def test_errors_while_listing_a_directory_are_counted_not_raised(tmp_path, monkeypatch):
    """Cloud file providers (OneDrive, iCloud) can time out mid-listing."""
    import macdisk.walk as walk_mod
    write(tmp_path / "d" / "ok" / "a.bin", 10_000)
    write(tmp_path / "d" / "flaky" / "b.bin", 10_000)
    write(tmp_path / "d" / "flaky" / "c.bin", 10_000)
    real_scandir = os.scandir

    class Flaky:
        def __init__(self, path):
            self._it = real_scandir(path)
            self._n = 0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._it.close()

        def __iter__(self):
            return self

        def __next__(self):
            if self._n == 1:
                raise TimeoutError(60, "Operation timed out")
            self._n += 1
            return next(self._it)

    def fake_scandir(path):
        return Flaky(path) if str(path).endswith("flaky") else real_scandir(path)

    monkeypatch.setattr(walk_mod.os, "scandir", fake_scandir)
    m = Walker().measure(tmp_path / "d")
    assert m.unreadable == 1
    assert m.files == 2  # a.bin plus the one entry listed before the timeout
