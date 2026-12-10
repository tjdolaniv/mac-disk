"""Memory sampling: Activity Monitor style categories over time, and what uses
the memory, grouped by app, with the same privacy rules as the disk report."""
import json
import os
import sys

import pytest

from macdisk import memory
from macdisk.memory import (group_label, parse_swapusage, parse_vm_stat, summarize,
                            system_snapshot)

from conftest import DECOYS, USER

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                     6263.
Pages active:                                 254805.
Pages inactive:                               250773.
Pages speculative:                              3334.
Pages throttled:                                   0.
Pages wired down:                             167300.
Pages purgeable:                               10129.
"Translation faults":                     1401448810.
Pages copy-on-write:                        65777101.
Pages zero filled:                         950774448.
Pages reactivated:                         133205562.
Pages purged:                               24813077.
File-backed pages:                            175310.
Anonymous pages:                              333602.
Pages stored in compressor:                   677996.
Pages occupied by compressor:                 327396.
Decompressions:                             93500475.
Compressions:                              112094625.
Pageins:                                    76723543.
Pageouts:                                     192109.
Swapins:                                      131446.
Swapouts:                                     334931.
"""
PAGE = 16384
GIB = 1024 ** 3
HOME = f"/Users/{USER}"


# ---------- parsing ----------

def test_parse_vm_stat():
    vm = parse_vm_stat(VM_STAT)
    assert vm["page_size"] == PAGE
    assert vm["free"] == 6263
    assert vm["wired"] == 167300
    assert vm["purgeable"] == 10129
    assert vm["file_backed"] == 175310
    assert vm["anonymous"] == 333602
    assert vm["compressor_occupied"] == 327396
    assert vm["compressor_stored"] == 677996
    assert vm["swapouts"] == 334931
    assert vm["pageouts"] == 192109


def test_parse_swapusage_in_bytes():
    s = parse_swapusage("vm.swapusage: total = 3072.00M  used = 2337.06M  free = 734.94M  (encrypted)")
    assert s == {"total": 3072 * 1024 ** 2, "used": round(2337.06 * 1024 ** 2),
                 "free": round(734.94 * 1024 ** 2)}
    assert parse_swapusage("total = 0.00M  used = 0.00M  free = 0.00M")["used"] == 0


# ---------- Activity Monitor categories ----------

def test_system_snapshot_matches_activity_monitor_formulas():
    vm = parse_vm_stat(VM_STAT)
    s = system_snapshot(vm, memsize=16 * GIB, internal_pages=332811,
                        swap={"total": 3 * GIB, "used": 2 * GIB, "free": GIB},
                        free_percent=50, pressure_level=1)
    assert s["physical"] == 16 * GIB
    assert s["app"] == (332811 - 10129) * PAGE
    assert s["wired"] == 167300 * PAGE
    assert s["compressed"] == 327396 * PAGE
    assert s["cached_files"] == (175310 + 10129) * PAGE
    assert s["used"] == s["app"] + s["wired"] + s["compressed"]
    assert s["swap_used"] == 2 * GIB
    assert s["pressure"] == "normal" and s["free_percent"] == 50


def test_app_memory_falls_back_to_anonymous_pages():
    vm = parse_vm_stat(VM_STAT)
    s = system_snapshot(vm, memsize=16 * GIB, internal_pages=None,
                        swap={"total": 0, "used": 0, "free": 0}, free_percent=None,
                        pressure_level=4)
    assert s["app"] == (333602 - 10129) * PAGE
    assert s["pressure"] == "critical"


# ---------- grouping processes (privacy) ----------

@pytest.mark.parametrize("path,label", [
    ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "Google Chrome"),
    ("/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Framework.framework/"
     "Versions/1/Helpers/Google Chrome Helper (Renderer).app/Contents/MacOS/"
     "Google Chrome Helper (Renderer)", "Google Chrome"),
    ("/System/Applications/Mail.app/Contents/MacOS/Mail", "Mail"),
    ("/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder", "Finder"),
    (f"{HOME}/Applications/Chrome Apps.localized/Docs.app/Contents/MacOS/app_mode_loader", "Docs"),
    ("/private/var/folders/zz/abc/T/AppTranslocation/X/d/Foo.app/Contents/MacOS/Foo", "Foo"),
    ("/usr/libexec/WindowServer", "WindowServer"),
    ("/System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer", "WindowServer"),
    ("/usr/sbin/mDNSResponder", "mDNSResponder"),
    ("/opt/homebrew/Cellar/python@3.14/3.14.4/bin/python3.14", "python3.14"),
    (f"{HOME}/.rustup/toolchains/stable-aarch64-apple-darwin/bin/rust-analyzer", "rust-analyzer"),
    (f"{HOME}/.local/share/claude/versions/2.1.0", "Programs run from your home folder"),
    (f"{HOME}/my-private-repo/target/debug/my-private-repo", "Programs run from your home folder"),
    (f"{HOME}/Library/Developer/Xcode/DerivedData/ProjectNightingale-abc/Build/Products/"
     "Debug/ProjectNightingale.app/Contents/MacOS/ProjectNightingale",
     "Programs run from your home folder"),
    ("/Volumes/Secret Tax Return 2025/tool", "Programs on other volumes"),
    ("/private/var/folders/zz/abc/T/go-build123/b001/exe/my-private-repo",
     "Programs in temporary folders"),
    ("/private/tmp/Grandma Recipes", "Programs in temporary folders"),
    ("/opt/secretstuff/bin/x", "Programs in other locations"),
    ("/Users/Shared/Medical Records/run", "Programs in other locations"),
    ("kernel_task", "kernel_task"),
    (None, "Unidentified processes"),
    ("", "Unidentified processes"),
])
def test_group_label(path, label):
    assert group_label(path, HOME) == label


# ---------- summarising samples ----------

def _sample(t, used, groups, unreadable=0, pressure="normal", swapouts=100):
    return {"t": t,
            "system": {"physical": 16 * GIB, "app": used // 2, "wired": used // 4,
                       "compressed": used - used // 2 - used // 4, "cached_files": GIB,
                       "used": used, "swap_used": GIB, "swap_total": 2 * GIB,
                       "free_percent": 50, "pressure": pressure,
                       "counters": {"pageins": 10, "pageouts": 5, "swapins": 1,
                                    "swapouts": swapouts, "compressions": 7,
                                    "decompressions": 3, "page_size": PAGE}},
            "groups": groups, "unreadable": unreadable, "processes": 100}


def test_summarize_averages_peaks_and_deltas():
    s = [_sample(0, 10 * GIB, {"Chrome": {"bytes": 4 * GIB, "count": 10}}),
         _sample(5, 12 * GIB, {"Chrome": {"bytes": 6 * GIB, "count": 12},
                               "Xcode": {"bytes": 2 * GIB, "count": 1}}, pressure="warning",
                 swapouts=164)]
    out = summarize(s)
    assert out["samples"] == 2 and out["duration"] == 5
    assert out["system"]["used"] == {"avg": 11 * GIB, "min": 10 * GIB, "max": 12 * GIB}
    assert out["pressure"] == {"normal": 1, "warning": 1, "worst": "warning"}
    assert out["activity"]["swapouts"] == {"pages": 64, "bytes": 64 * PAGE}
    chrome, xcode = out["groups"][0], out["groups"][1]
    assert chrome == {"label": "Chrome", "avg": 5 * GIB, "peak": 6 * GIB, "processes": 11}
    assert xcode == {"label": "Xcode", "avg": GIB, "peak": 2 * GIB, "processes": 0.5}


def test_summarize_reports_unreadable_processes():
    out = summarize([_sample(0, GIB, {}, unreadable=180), _sample(5, GIB, {}, unreadable=170)])
    assert out["unreadable_processes"] == 175


# ---------- running a sampling session ----------

class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def fake_sources(monkeypatch, procs):
    monkeypatch.setattr(memory, "read_system", lambda: system_snapshot(
        parse_vm_stat(VM_STAT), memsize=16 * GIB, internal_pages=332811,
        swap={"total": 0, "used": 0, "free": 0}, free_percent=50, pressure_level=1))
    monkeypatch.setattr(memory, "list_processes", lambda: procs)


def test_sample_session_takes_samples_across_the_duration(monkeypatch):
    fake_sources(monkeypatch, [("/usr/libexec/WindowServer", 100), ("/usr/sbin/x", None)])
    clock = FakeClock()
    samples = memory.sample(duration=60, interval=5, home=HOME, clock=clock, sleep=clock.sleep)
    assert len(samples) == 13                    # t = 0, 5, ..., 60
    assert samples[-1]["t"] == 60
    assert samples[0]["groups"] == {"WindowServer": {"bytes": 100, "count": 1}}
    assert samples[0]["unreadable"] == 1


def test_sample_output_contains_nothing_personal(monkeypatch):
    procs = [(f"{HOME}/{d}/{d}.app/Contents/MacOS/{d}", 1000) for d in DECOYS]
    procs += [(f"/Volumes/{d}/x", 1) for d in DECOYS]
    fake_sources(monkeypatch, procs)
    clock = FakeClock()
    out = summarize(memory.sample(duration=10, interval=5, home=HOME, clock=clock,
                                  sleep=clock.sleep))
    blob = json.dumps(out)
    for d in DECOYS:
        assert d not in blob
    assert USER not in blob


# ---------- the real machine ----------

def test_read_system_falls_back_when_hw_memsize_is_unavailable(monkeypatch):
    monkeypatch.setattr(memory, "_run", lambda *cmd: VM_STAT if cmd == ("vm_stat",) else "")
    sysconf = {"SC_PHYS_PAGES": 1048576, "SC_PAGE_SIZE": 16384}
    monkeypatch.setattr(memory.os, "sysconf", sysconf.__getitem__)

    snapshot = memory.read_system()
    assert snapshot["physical"] == 16 * GIB
    assert snapshot["used"] > 0


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_real_sources_return_data():
    s = memory.read_system()
    assert s["physical"] > 0 and s["used"] > 0
    procs = memory.list_processes()
    me = [b for p, b in procs if p and os.path.basename(p).lower().startswith("python")]
    assert me and any(b for b in me), "no readable footprint for this Python process"
