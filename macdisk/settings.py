"""Read the category figures from System Settings > General > Storage.

There is no API for these figures, so this opens the Storage pane and reads
the window's text with the macOS Accessibility API, the way a screen reader
would. The reading runs in a subprocess with a time limit, so a stuck window
can't hang the scan. The terminal running the scan needs Accessibility permission.
Only known category names and their sizes are kept; any other text in the
window is discarded. English-language System Settings only.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .collect import CATEGORIES

PANE_URL = "x-apple.systempreferences:com.apple.settings.Storage"

_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_UNIT = r"(?:TB|GB|MB|KB|bytes?)"
_SIZE_RE = re.compile(rf"^\s*({_NUM}|Zero)\s+({_UNIT})\s*$", re.I)
_NAMES = sorted(CATEGORIES, key=len, reverse=True)
_COMBINED_RE = re.compile(
    rf"^\s*({'|'.join(re.escape(n) for n in _NAMES)}),?\s+(({_NUM}|Zero)\s+{_UNIT})\s*$", re.I)

NOT_TRUSTED = "ACCESSIBILITY_NOT_ALLOWED"
_PKG_PARENT = str(Path(__file__).resolve().parent.parent)


class ScriptError(RuntimeError):
    """The reader subprocess exited with an error or timed out."""


class SettingsReadError(RuntimeError):
    """The figures could not be read; the message says why."""


def _normalize_size(num: str, unit: str) -> str:
    num = "0" if num.lower() == "zero" else num.replace(",", "")
    return f"{num} {unit}"


_SPACES = re.compile(r"[\u00a0\u2007\u2009\u202f]")
_HEADER_RE = re.compile(rf"({_NUM})\s*({_UNIT})\s+of\s+({_NUM})\s*({_UNIT})\s+used", re.I)
LOOKAHEAD = 4  # texts after a category name to search for its size


def _size(text: str) -> str | None:
    m = _SIZE_RE.match(text)
    return _normalize_size(m.group(1), m.group(2)) if m else None


def _free_bytes(texts: list[str]) -> int | None:
    """Free space from the 'X GB of Y GB used' header: the bar's free label."""
    from .report import parse_size
    for t in texts:
        m = _HEADER_RE.search(t)
        if m:
            used = parse_size(_normalize_size(m.group(1), m.group(2)))
            cap = parse_size(_normalize_size(m.group(3), m.group(4)))
            return cap - used
    return None


def parse_storage_texts(texts: list[str]) -> dict:
    """Category -> size, from the window's texts in order.

    A category's size is the first size within LOOKAHEAD texts after its name,
    stopping at the next category name (so the bar's legend, a run of names,
    pairs with nothing), or one combined 'Name, size' label. A later match
    wins, so rows override the legend. The bar's free-space label, which
    follows the legend's last entry, is never taken as a size."""
    from .report import parse_size
    canon = {n.lower(): n for n in CATEGORIES}
    out: dict = {}
    texts = [_SPACES.sub(" ", t).strip() for t in texts if isinstance(t, str)]
    free = _free_bytes(texts)
    free_seen = False
    for i, t in enumerate(texts):
        m = _COMBINED_RE.match(t)
        if m:
            num, unit = m.group(2).rsplit(" ", 1)
            out[canon[m.group(1).lower()]] = _normalize_size(num, unit)
            continue
        name = canon.get(t.lower())
        if not name:
            continue
        for u in texts[i + 1:i + 1 + LOOKAHEAD]:
            if u.lower() in canon or _COMBINED_RE.match(u):
                break
            size = _size(u)
            if not size:
                continue
            if (free is not None and not free_seen
                    and abs(parse_size(size) - free) <= max(10_000_000, free // 1000)):
                free_seen = True  # the free-space label, not this category
            else:
                out[name] = size
            break
    return out


def is_loading(texts: list[str]) -> bool:
    return not texts or any("calculating" in t.lower() for t in texts)


def snapshot_command(env=None, euid=None) -> list[str]:
    """This Python, reading the window in a subprocess. Under sudo it runs as
    the invoking user in their GUI session: root can't read their window."""
    env = os.environ if env is None else env
    euid = os.geteuid() if euid is None else euid
    code = (f"import sys; sys.path.insert(0, {_PKG_PARENT!r}); "
            "from macdisk.settings import _snapshot_main; _snapshot_main()")
    cmd = [sys.executable, "-c", code]
    if euid == 0 and env.get("SUDO_UID") and env.get("SUDO_USER"):
        cmd = ["launchctl", "asuser", env["SUDO_UID"], "sudo", "-u", env["SUDO_USER"]] + cmd
    return cmd


def _run(cmd: list[str], timeout: float) -> str:  # pragma: no cover - real subprocess
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise ScriptError("timed out reading the System Settings window") from e
    if r.returncode != 0:
        raise ScriptError(r.stderr.strip() or f"reader exited {r.returncode}")
    return r.stdout


def read(runner=_run, sleep=time.sleep, now=time.monotonic,
         wait: float = 240, poll: float = 5) -> dict:
    """Open the Storage pane and read its figures once they have loaded."""
    base = snapshot_command()
    start = now()
    first = True
    while True:
        try:
            out = runner(base + (["--open"] if first else []), timeout=90)
        except ScriptError as e:
            msg = str(e)
            if NOT_TRUSTED in msg or "-25211" in msg:
                raise SettingsReadError(
                    "macOS blocked reading the System Settings window. Allow your terminal "
                    "app under System Settings > Privacy & Security (Accessibility, or Device "
                    "Control and Data Access on newer macOS), quit and reopen the terminal, "
                    "then run again.") from e
            raise SettingsReadError(f"could not read System Settings: {msg}") from e
        first = False
        try:
            texts = json.loads(out or "[]")
        except ValueError:
            texts = []
        figures = parse_storage_texts(texts)
        if figures and not is_loading(texts):
            return figures
        if now() - start >= wait:
            raise SettingsReadError(
                "Storage Settings was still calculating; try again in a minute"
                if is_loading(texts) else "no category sizes found in the Storage window")
        sleep(poll)


# ---------- the subprocess: direct Accessibility API calls via ctypes ----------

def _ax_window_texts(pid: int, max_nodes: int = 20000) -> list[str]:  # pragma: no cover
    import ctypes
    vp = ctypes.c_void_p
    AS = ctypes.cdll.LoadLibrary(
        "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    CF = ctypes.cdll.LoadLibrary(
        "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    AS.AXUIElementCreateApplication.restype = vp
    AS.AXUIElementCreateApplication.argtypes = [ctypes.c_int]
    AS.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
    AS.AXUIElementCopyAttributeValue.argtypes = [vp, vp, ctypes.POINTER(vp)]
    AS.AXUIElementSetMessagingTimeout.restype = ctypes.c_int32
    AS.AXUIElementSetMessagingTimeout.argtypes = [vp, ctypes.c_float]
    CF.CFStringCreateWithCString.restype = vp
    CF.CFStringCreateWithCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_uint32]
    CF.CFGetTypeID.restype = ctypes.c_ulong
    CF.CFGetTypeID.argtypes = [vp]
    CF.CFStringGetTypeID.restype = ctypes.c_ulong
    CF.CFArrayGetTypeID.restype = ctypes.c_ulong
    CF.CFArrayGetCount.restype = ctypes.c_long
    CF.CFArrayGetCount.argtypes = [vp]
    CF.CFArrayGetValueAtIndex.restype = vp
    CF.CFArrayGetValueAtIndex.argtypes = [vp, ctypes.c_long]
    CF.CFStringGetLength.restype = ctypes.c_long
    CF.CFStringGetLength.argtypes = [vp]
    CF.CFStringGetCString.restype = ctypes.c_bool
    CF.CFStringGetCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    utf8 = 0x08000100
    str_t, arr_t = CF.CFStringGetTypeID(), CF.CFArrayGetTypeID()
    attr = {k: CF.CFStringCreateWithCString(None, k.encode(), utf8)
            for k in ("AXWindows", "AXChildren", "AXTitle", "AXValue", "AXDescription")}

    def get(el, name):
        out = vp()
        err = AS.AXUIElementCopyAttributeValue(el, attr[name], ctypes.byref(out))
        return out.value if err == 0 and out.value else None

    def text(ref):
        n = CF.CFStringGetLength(ref) * 4 + 1
        buf = ctypes.create_string_buffer(n)
        return buf.value.decode("utf-8", "replace") if CF.CFStringGetCString(ref, buf, n, utf8) else ""

    def items(arr):
        if not arr or CF.CFGetTypeID(arr) != arr_t:
            return []
        return [CF.CFArrayGetValueAtIndex(arr, i) for i in range(CF.CFArrayGetCount(arr))]

    app = AS.AXUIElementCreateApplication(pid)
    AS.AXUIElementSetMessagingTimeout(app, 5.0)
    windows = items(get(app, "AXWindows"))
    if not windows:
        return []
    texts: list[str] = []
    stack, seen = [windows[0]], 0
    while stack and seen < max_nodes:
        el = stack.pop()
        seen += 1
        for k in ("AXTitle", "AXValue", "AXDescription"):
            v = get(el, k)
            if v and CF.CFGetTypeID(v) == str_t:
                t = text(v)
                if t and (not texts or texts[-1] != t):
                    texts.append(t)
        stack.extend(reversed(items(get(el, "AXChildren"))))  # keep window order
    return texts


def _settings_pid(tries: int = 20):  # pragma: no cover
    for _ in range(tries):
        r = subprocess.run(["pgrep", "-x", "System Settings"], capture_output=True, text=True)
        if r.stdout.strip():
            return int(r.stdout.split()[0])
        time.sleep(0.5)
    return None


def _snapshot_main() -> None:  # pragma: no cover - needs a real window
    import ctypes
    AS = ctypes.cdll.LoadLibrary(
        "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    AS.AXIsProcessTrusted.restype = ctypes.c_bool
    if not AS.AXIsProcessTrusted():
        print(NOT_TRUSTED, file=sys.stderr)
        sys.exit(3)
    if "--open" in sys.argv:
        subprocess.run(["open", PANE_URL], check=False)
        time.sleep(3)
    pid = _settings_pid()
    print(json.dumps(_ax_window_texts(pid) if pid else []))
