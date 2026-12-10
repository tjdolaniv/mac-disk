"""Measure allocated disk usage without following symlinks or crossing devices.

Sizes are allocated blocks (st_blocks * 512), like `du`. Hard-linked files are
counted once across the whole scan (one Walker instance). APFS shared allocations remain in allocated totals; private bytes are measured
separately when Darwin metadata is available.
"""
from __future__ import annotations

import os
import re
import stat

from .apfs import private_size
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

_EXT_RE = re.compile(r"^[a-z0-9]{1,8}$")


def safe_ext(name: str) -> str:
    """Return a file's extension bucket; never returns any part of the stem."""
    base = name.rsplit("/", 1)[-1]
    if base.startswith(".") and base.count(".") == 1:
        return "(no extension)"
    if "." not in base:
        return "(no extension)"
    ext = base.rsplit(".", 1)[1].lower()
    return f".{ext}" if _EXT_RE.match(ext) else "(other)"


@dataclass
class Measure:
    bytes: int = 0
    files: int = 0
    unreadable: int = 0
    exists: bool = True
    by_ext: dict = field(default_factory=lambda: defaultdict(int))

    private_bytes: int = 0
    sharing_known_bytes: int = 0
    sharing_unknown_bytes: int = 0
    sharing_checked_files: int = 0
    sharing_unknown_files: int = 0

    def sharing(self) -> dict:
        return {"private_bytes": self.private_bytes,
                "shared_reference_bytes": self.sharing_known_bytes - self.private_bytes,
                "known_allocated_bytes": self.sharing_known_bytes,
                "unknown_allocated_bytes": self.sharing_unknown_bytes,
                "checked_files": self.sharing_checked_files,
                "unknown_files": self.sharing_unknown_files}

    def add(self, other: "Measure") -> None:
        for attr in ("private_bytes", "sharing_known_bytes", "sharing_unknown_bytes",
                     "sharing_checked_files", "sharing_unknown_files"):
            setattr(self, attr, getattr(self, attr) + getattr(other, attr))
        self.bytes += other.bytes
        self.files += other.files
        self.unreadable += other.unreadable
        for k, v in other.by_ext.items():
            self.by_ext[k] += v


class Walker:
    def __init__(self, on_progress=None, every: int = 2000) -> None:
        self._seen: set[tuple[int, int]] = set()
        self.on_progress = on_progress
        self.every = every
        self.files_seen = 0
        self.bytes_seen = 0

    def _count(self, nbytes: int) -> None:
        """Cumulative totals across the whole scan, for status output."""
        self.files_seen += 1
        self.bytes_seen += nbytes
        if self.on_progress and self.files_seen % self.every == 0:
            self.on_progress(self.files_seen, self.bytes_seen)

    def _file_bytes(self, st: os.stat_result) -> int:
        if st.st_nlink > 1 and not stat.S_ISDIR(st.st_mode):
            key = (st.st_dev, st.st_ino)
            if key in self._seen:
                return 0
            self._seen.add(key)
        return st.st_blocks * 512

    def _sharing(self, m, path, st, allocated):
        if not allocated:
            return
        value = private_size(path) if stat.S_ISREG(st.st_mode) else None
        if value is None or value > allocated:
            m.sharing_unknown_bytes += allocated
            m.sharing_unknown_files += 1
        else:
            m.private_bytes += value
            m.sharing_known_bytes += allocated
            m.sharing_checked_files += 1

    def measure(self, path: Path, by_ext: bool = False) -> Measure:
        path = Path(path)
        m = Measure()
        try:
            top = os.lstat(path)
        except FileNotFoundError:
            m.exists = False
            return m
        except PermissionError:
            m.unreadable += 1
            return m
        if not stat.S_ISDIR(top.st_mode):
            m.bytes += self._file_bytes(top)
            self._sharing(m, path, top, m.bytes)
            m.files += 1
            self._count(m.bytes)
            if by_ext:
                m.by_ext[safe_ext(path.name)] += m.bytes
            return m
        dev = top.st_dev
        m.bytes += top.st_blocks * 512
        m.sharing_unknown_bytes += top.st_blocks * 512
        stack = [str(path)]
        while stack:
            d = stack.pop()
            try:
                it = os.scandir(d)
            except (PermissionError, OSError):
                m.unreadable += 1
                continue
            with it:
                while True:
                    # Listing can fail part-way (e.g. a cloud file provider
                    # timing out): keep what was listed, count the folder as
                    # unreadable and move on.
                    try:
                        e = next(it)
                    except StopIteration:
                        break
                    except OSError:
                        m.unreadable += 1
                        break
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        m.unreadable += 1
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        if st.st_dev != dev:
                            continue  # another mounted volume
                        m.bytes += st.st_blocks * 512
                        m.sharing_unknown_bytes += st.st_blocks * 512
                        stack.append(e.path)
                    else:
                        b = self._file_bytes(st)
                        m.bytes += b
                        self._sharing(m, e.path, st, b)
                        m.files += 1
                        self._count(b)
                        if by_ext:
                            m.by_ext[safe_ext(e.name)] += b
        if self.on_progress:
            self.on_progress(self.files_seen, self.bytes_seen)
        return m

    def children(self, path: Path, by_ext: bool = False, skip=frozenset()) -> dict:
        """Measure each immediate child. Loose files (and the directory entry
        itself) are combined under the key None. Child directories named in
        `skip` are left unmeasured so the caller can expand them without
        measuring twice (which would drop hard-linked files). A symlinked
        `path` is never listed: it is measured as a single loose entry."""
        path = Path(path)
        out: dict = {}
        loose = Measure()
        try:
            st = os.lstat(path)
            loose.bytes += st.st_blocks * 512
            loose.sharing_unknown_bytes += st.st_blocks * 512
            if stat.S_ISLNK(st.st_mode):
                loose.files += 1
                return {None: loose}
            entries = list(os.scandir(path))
        except FileNotFoundError:
            return {}
        except (PermissionError, OSError):
            loose.unreadable += 1
            return {None: loose}
        for e in entries:
            if e.name in skip and e.is_dir(follow_symlinks=False):
                continue
            if e.is_dir(follow_symlinks=False):
                out[e.name] = self.measure(Path(e.path), by_ext=by_ext)
            else:
                loose.add(self.measure(Path(e.path), by_ext=by_ext))
        if loose.bytes or loose.files or loose.unreadable:
            out[None] = loose
        return out
