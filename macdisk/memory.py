"""Memory sampling: Activity Monitor style figures over time, and what uses
the memory, grouped by app.

Sources are built into macOS: `vm_stat` and `sysctl` for the system-wide
figures, and libproc (through ctypes) for each process's footprint, the same
per-process figure Activity Monitor shows. No packages are needed.

Privacy: processes are labelled by app or executable name only, never by
their arguments (which often hold file paths). Programs that live in your
home folder, in temporary folders, on other volumes or elsewhere outside the
system folders are grouped without names, because their names can be
personal (project names, script names).
"""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import time
from collections import Counter, defaultdict

from .report import _hardware_line, _table, fmt_bytes

UNIDENTIFIED = "Unidentified processes"
HOME_LABEL = "Programs run from your home folder"
VOLUMES_LABEL = "Programs on other volumes"
TEMP_LABEL = "Programs in temporary folders"
OTHER_LABEL = "Programs in other locations"

# Toolchains installed by package managers into the home folder; their
# executables are well-known tool names (rust-analyzer, node, ...).
TOOL_DOT = {".rustup", ".cargo", ".nvm", ".pyenv", ".rbenv", ".bun", ".deno", ".sdkman",
            ".conda", ".vscode", ".vscode-server", ".cursor", ".docker", ".orbstack",
            ".colima", ".lima", ".ollama", ".gradle", ".m2", ".android", ".dotnet",
            ".julia", ".gem", ".swiftpm", ".platformio", ".lmstudio"}
SYSTEM_PREFIXES = ("/System/", "/usr/", "/bin/", "/sbin/", "/Library/", "/Applications/",
                   "/opt/homebrew/", "/opt/local/")

_VM_KEYS = {
    "Pages free": "free", "Pages active": "active", "Pages inactive": "inactive",
    "Pages speculative": "speculative", "Pages throttled": "throttled",
    "Pages wired down": "wired", "Pages purgeable": "purgeable",
    "File-backed pages": "file_backed", "Anonymous pages": "anonymous",
    "Pages stored in compressor": "compressor_stored",
    "Pages occupied by compressor": "compressor_occupied",
    "Decompressions": "decompressions", "Compressions": "compressions",
    "Pageins": "pageins", "Pageouts": "pageouts", "Swapins": "swapins", "Swapouts": "swapouts",
}
COUNTERS = ("pageins", "pageouts", "swapins", "swapouts", "compressions", "decompressions")
PRESSURE = {1: "normal", 2: "warning", 4: "critical"}
PRESSURE_ORDER = ["normal", "warning", "critical"]
SYSTEM_FIELDS = ("physical", "used", "app", "wired", "compressed", "cached_files",
                 "swap_used", "swap_total")


# ---------- parsing ----------

def parse_vm_stat(text: str) -> dict:
    out = {}
    m = re.search(r"page size of (\d+) bytes", text)
    out["page_size"] = int(m.group(1)) if m else 4096
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, _, val = line.rpartition(":")
        key = key.strip().strip('"')
        if key in _VM_KEYS:
            try:
                out[_VM_KEYS[key]] = int(val.strip().rstrip("."))
            except ValueError:
                pass
    return out


def parse_swapusage(text: str) -> dict:
    out = {}
    for k in ("total", "used", "free"):
        m = re.search(rf"{k} = ([\d.]+)([KMG])", text)
        mult = {"K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}[m.group(2)] if m else 0
        out[k] = round(float(m.group(1)) * mult) if m else 0
    return out


def system_snapshot(vm: dict, memsize: int, internal_pages: int | None, swap: dict,
                    free_percent: int | None, pressure_level: int | None) -> dict:
    """Activity Monitor's Memory tab figures, in bytes. Apple doesn't publish
    the formulas; these are the commonly used equivalents:
    App Memory = internal (anonymous) pages - purgeable; Cached Files =
    file-backed + purgeable; Memory Used = App + Wired + Compressed."""
    page = vm["page_size"]
    internal = internal_pages if internal_pages is not None else vm.get("anonymous", 0)
    app = max(0, internal - vm.get("purgeable", 0)) * page
    wired = vm.get("wired", 0) * page
    compressed = vm.get("compressor_occupied", 0) * page
    return {
        "physical": memsize,
        "app": app,
        "wired": wired,
        "compressed": compressed,
        "cached_files": (vm.get("file_backed", 0) + vm.get("purgeable", 0)) * page,
        "used": app + wired + compressed,
        "swap_used": swap.get("used", 0),
        "swap_total": swap.get("total", 0),
        "free_percent": free_percent,
        "pressure": PRESSURE.get(pressure_level, "unknown"),
        "counters": {**{k: vm.get(k, 0) for k in COUNTERS}, "page_size": page},
    }


# ---------- grouping ----------

def group_label(path: str | None, home: str) -> str:
    """The name a process is reported under: its app, its executable name, or
    a fixed label for locations where names could be personal."""
    if path == "kernel_task":
        return "kernel_task"
    if not path:
        return UNIDENTIFIED
    home_prefix = str(home).rstrip("/") + "/"
    if path.startswith(home_prefix):
        rel = path[len(home_prefix):]
        if not rel.startswith("Applications/"):
            top = rel.split("/", 1)[0]
            if top in TOOL_DOT and ".app/" not in path:
                return os.path.basename(path)
            return HOME_LABEL
    elif path.startswith("/Volumes/"):
        return VOLUMES_LABEL
    elif path.startswith(("/private/", "/tmp/", "/var/")):
        app = _outermost_app(path)
        return app if app else TEMP_LABEL
    elif not path.startswith(SYSTEM_PREFIXES):
        return OTHER_LABEL
    return _outermost_app(path) or os.path.basename(path)


def _outermost_app(path: str) -> str | None:
    for part in path.split("/"):
        if part.endswith(".app") and len(part) > 4:
            return part[:-4]
    return None


# ---------- real sources ----------

def _run(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout


def _sysctl_int(name: str) -> int | None:
    try:
        return int(_run("sysctl", "-n", name).strip())
    except ValueError:
        return None


def _physical_memory() -> int:
    memsize = _sysctl_int("hw.memsize")
    if memsize is not None and memsize > 0:
        return memsize
    # Restricted environments can deny hw.memsize while exposing physical pages.
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError):
        return 0
    return pages * page_size if pages > 0 and page_size > 0 else 0


def read_system() -> dict:  # pragma: no cover - touches the real machine
    return system_snapshot(
        parse_vm_stat(_run("vm_stat")),
        memsize=_physical_memory(),
        internal_pages=_sysctl_int("vm.page_pageable_internal_count"),
        swap=parse_swapusage(_run("sysctl", "-n", "vm.swapusage")),
        free_percent=_sysctl_int("kern.memorystatus_level"),
        pressure_level=_sysctl_int("kern.memorystatus_vm_pressure_level"),
    )


class _RusageV0(ctypes.Structure):
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(f, ctypes.c_uint64) for f in (
        "user_time", "system_time", "pkg_idle_wkups", "interrupt_wkups", "pageins",
        "wired_size", "resident_size", "phys_footprint", "proc_start_abstime",
        "proc_exit_abstime")]


def list_processes() -> list:  # pragma: no cover - touches the real machine
    """[(executable path or None, footprint bytes or None)] for every process.
    The footprint is None when it can't be read (other users' processes
    without root). Arguments are never read."""
    lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    n = lib.proc_listallpids(None, 0)
    pids = (ctypes.c_int * (max(n, 0) * 2 + 64))()
    n = lib.proc_listallpids(pids, ctypes.sizeof(pids))
    buf = ctypes.create_string_buffer(4096)
    out = []
    for pid in pids[:max(n, 0)]:
        if pid == 0:
            path = "kernel_task"
        else:
            length = lib.proc_pidpath(pid, buf, ctypes.sizeof(buf))
            path = buf.value.decode("utf-8", "replace") if length > 0 else None
        ru = _RusageV0()
        ok = lib.proc_pid_rusage(pid, 0, ctypes.byref(ru)) == 0
        out.append((path, ru.phys_footprint if ok else None))
    return out


# ---------- sampling ----------

def take_sample(t: float, home: str) -> dict:
    system = read_system()
    procs = list_processes()
    groups = defaultdict(lambda: {"bytes": 0, "count": 0})
    unreadable = 0
    home_labels = set()
    home_prefix = str(home).rstrip("/") + "/"
    for path, nbytes in procs:
        if nbytes is None:
            unreadable += 1
            continue
        label = group_label(path, home)
        if path and path.startswith(home_prefix):
            home_labels.add(label)
        g = groups[label]
        g["bytes"] += nbytes
        g["count"] += 1
    return {"t": t, "system": system, "groups": dict(groups),
            "unreadable": unreadable, "processes": len(procs),
            "home_labels": sorted(home_labels)}


def home_labels(samples: list) -> set:
    """Labels that came from programs in the home folder (for the leak guard)."""
    return {lbl for s in samples for lbl in s.get("home_labels", [])}


def sample(duration: float, interval: float, home: str, clock=time.monotonic,
           sleep=time.sleep, progress=None) -> list:
    """Sample at 0, interval, 2*interval, ... up to `duration` seconds."""
    interval = max(interval, 0.5)
    expected = int(duration // interval) + 1
    start = clock()
    samples = []
    while True:
        s = take_sample(round(clock() - start, 1), home)
        samples.append(s)
        if progress:
            progress.status(f"sample {len(samples)}/{expected} · memory used "
                            f"{fmt_bytes(s['system']['used'])} of "
                            f"{fmt_bytes(s['system']['physical'])} · pressure "
                            f"{s['system']['pressure']}")
        elapsed = clock() - start
        if elapsed >= duration:
            return samples
        next_at = len(samples) * interval
        sleep(max(0.0, min(next_at, duration) - elapsed))


def summarize(samples: list) -> dict:
    n = len(samples)
    system = {}
    for f in SYSTEM_FIELDS:
        vals = [s["system"].get(f) or 0 for s in samples]
        system[f] = {"avg": round(sum(vals) / n), "min": min(vals), "max": max(vals)}
    free = [s["system"].get("free_percent") for s in samples
            if s["system"].get("free_percent") is not None]
    levels = Counter(s["system"].get("pressure", "unknown") for s in samples)
    worst = max((p for p in levels if p in PRESSURE_ORDER), key=PRESSURE_ORDER.index,
                default="unknown")
    first, last = samples[0]["system"]["counters"], samples[-1]["system"]["counters"]
    page = last.get("page_size", 4096)
    activity = {}
    for k in COUNTERS:
        pages = max(0, last.get(k, 0) - first.get(k, 0))
        activity[k] = {"pages": pages, "bytes": pages * page}
    labels = {lbl for s in samples for lbl in s["groups"]}
    groups = []
    for lbl in labels:
        vals = [s["groups"].get(lbl, {}).get("bytes", 0) for s in samples]
        counts = [s["groups"].get(lbl, {}).get("count", 0) for s in samples]
        groups.append({"label": lbl, "avg": round(sum(vals) / n), "peak": max(vals),
                       "processes": round(sum(counts) / n, 1)})
    groups.sort(key=lambda g: (-g["avg"], g["label"]))
    return {
        "samples": n,
        "duration": round(samples[-1]["t"] - samples[0]["t"], 1),
        "system": system,
        "free_percent": {"avg": round(sum(free) / len(free)), "min": min(free)} if free else None,
        "pressure": {**dict(levels), "worst": worst},
        "activity": activity,
        "groups": groups,
        "processes": round(sum(s["processes"] for s in samples) / n),
        "unreadable_processes": round(sum(s["unreadable"] for s in samples) / n),
    }


# ---------- report ----------

TOP_GROUPS = 25
_LABELS = [("used", "Memory Used (App + Wired + Compressed)"), ("app", "App Memory"),
           ("wired", "Wired Memory"), ("compressed", "Compressed"),
           ("cached_files", "Cached Files"), ("swap_used", "Swap Used")]


def _range(d: dict) -> str:
    return (fmt_bytes(d["avg"]) if d["min"] == d["max"]
            else f"{fmt_bytes(d['avg'])} ({fmt_bytes(d['min'])} to {fmt_bytes(d['max'])})")


def render(summary: dict) -> str:
    meta = summary.get("meta") or {}
    n, dur = summary["samples"], summary["duration"]
    L = ["# Mac memory report", ""]
    head = [x for x in (meta.get("generated"),
                        f"macOS {meta['macos']}" if meta.get("macos") else None,
                        _hardware_line(meta.get("hardware") or {})) if x]
    if head:
        L += [" · ".join(head), ""]
    every = f", every {meta['interval']:g} s" if meta.get("interval") and n > 1 else ""
    L += [f"Based on {n} sample{'s' if n != 1 else ''} over {dur:g} seconds{every}"
          f"{' (run as root)' if meta.get('root') else ''}. Sizes are decimal "
          "(1 GB = 1,000,000,000 bytes). Values are averages, with the range across samples.",
          ""]

    sysd = summary["system"]
    L += ["## Memory overview", "",
          "The figures Activity Monitor shows on its Memory tab.", ""]
    rows = [["Physical memory", fmt_bytes(sysd["physical"]["max"])]]
    rows += [[label, _range(sysd[k])] for k, label in _LABELS]
    rows += [["Swap size", _range(sysd["swap_total"])]]
    L += _table(["Measure", "Size"], rows)
    L.append("")

    pr = summary["pressure"]
    counts = ", ".join(f"{k} in {pr[k]} of {n}" for k in ("normal", "warning", "critical")
                       if pr.get(k))
    free = summary.get("free_percent")
    L += ["## Memory pressure", "",
          f"Worst level seen: **{pr.get('worst', 'unknown')}** ({counts or 'not reported'})."]
    if free:
        L += ["", f"macOS reported {free['avg']}% of memory free on average "
                  f"(lowest {free['min']}%), the figure behind Activity Monitor's "
                  "Memory Pressure graph."]
    L += ["", "Green (normal) means memory is being used efficiently. Yellow (warning) means "
              "macOS is compressing and swapping to keep up. Red (critical) means it is "
              "running out and may ask you to quit apps.", ""]

    act = summary["activity"]
    if n > 1:
        L += ["## Paging during the sample", "",
              "How much memory moved to and from disk and the compressor while sampling. "
              "Sustained swap-outs mean apps need more memory than is free.", ""]
        L += _table(["Activity", "Amount"], [
            ["Swapped out to disk", fmt_bytes(act["swapouts"]["bytes"])],
            ["Swapped in from disk", fmt_bytes(act["swapins"]["bytes"])],
            ["Compressed", fmt_bytes(act["compressions"]["bytes"])],
            ["Decompressed", fmt_bytes(act["decompressions"]["bytes"])],
            ["Paged in (files read into memory)", fmt_bytes(act["pageins"]["bytes"])],
        ])
        L.append("")

    groups = summary["groups"]
    L += ["## What's using memory", "",
          "Each process's footprint (Activity Monitor's Memory column), added up by app. "
          "Helper processes count toward their app. A footprint includes the process's "
          "compressed memory and some memory it shares with others, so the total can exceed "
          "Memory Used.", ""]
    shown, rest = groups[:TOP_GROUPS], groups[TOP_GROUPS:]
    L += _table(["App or process", "Average", "Peak", "Processes"],
                [[g["label"], fmt_bytes(g["avg"]), fmt_bytes(g["peak"]), f"{g['processes']:g}"]
                 for g in shown])
    if rest:
        L += [f"| *{len(rest)} smaller* | {fmt_bytes(sum(g['avg'] for g in rest))} | | |"]
    total = sum(g["avg"] for g in groups)
    L += ["", f"Footprints add up to {fmt_bytes(total)} on average across "
              f"{summary['processes']:,} processes."]
    if summary["unreadable_processes"]:
        L += ["", f"⚠️ {summary['unreadable_processes']:,} processes could not be read (other "
                  "users' and system processes). Run with `sudo` to include them."]
    L += ["", "Programs in your home folder (other than known developer toolchains), in "
              "temporary folders or on other volumes are grouped without names, because their "
              "names can be personal.", ""]
    return "\n".join(L)
