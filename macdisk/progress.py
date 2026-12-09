"""Status output on stderr while scanning.

Only labels the report itself may contain are ever shown (the collector
passes redacted, allowlisted labels), so the status line follows the same
privacy rules as the report.
"""
from __future__ import annotations

import shutil
import sys
import time

from .report import fmt_bytes


def _elapsed(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


class Progress:
    def __init__(self, stream=None, clock=time.monotonic, interval: float = 0.2):
        self.out = stream if stream is not None else sys.stderr
        self.clock = clock
        self.interval = interval
        self.tty = bool(getattr(self.out, "isatty", lambda: False)())
        self.start = clock()
        self.last_draw = None
        self.label = ""
        self.files = 0
        self.bytes = 0
        self.drawn = False

    def _write(self, s: str) -> None:
        self.out.write(s)
        self.out.flush()

    def _status(self) -> str:
        return (f"[{_elapsed(self.clock() - self.start)}] {self.files:,} files · "
                f"{fmt_bytes(self.bytes)} · {self.label}")

    def _draw(self) -> None:
        width = shutil.get_terminal_size((100, 20)).columns
        line = self._status()
        if len(line) > width - 1:
            line = line[: width - 2] + "…"
        self._write("\r\x1b[K" + line)
        self.drawn = True
        self.last_draw = self.clock()

    def _end_line(self) -> None:
        if self.tty and self.drawn:
            self._write("\r\x1b[K")
            self.drawn = False

    def message(self, text: str) -> None:
        self._end_line()
        self._write(text + "\n")

    def area(self, label: str) -> None:
        if label == self.label:
            return
        self.label = label
        if self.tty:
            self._draw()
        else:
            self._write(f"  {label}\n")

    def tick(self, files: int, nbytes: int) -> None:
        self.files, self.bytes = files, nbytes
        if self.tty and (self.last_draw is None
                         or self.clock() - self.last_draw >= self.interval):
            self._draw()

    def status(self, text: str) -> None:
        """A free-form status line (used while sampling memory)."""
        if self.tty:
            width = shutil.get_terminal_size((100, 20)).columns
            line = f"[{_elapsed(self.clock() - self.start)}] {text}"
            if len(line) > width - 1:
                line = line[: width - 2] + "…"
            self._write("\r\x1b[K" + line)
            self.drawn = True
        else:
            self._write(f"  {text}\n")

    def step(self, text: str) -> None:
        self.message(f"{text}…")

    def finish(self, text: str) -> None:
        counts = f" ({self.files:,} files, {fmt_bytes(self.bytes)})" if self.files else ""
        self.message(f"{text} [{_elapsed(self.clock() - self.start)}]{counts}")
