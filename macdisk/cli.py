"""Command line: scan the Data volume and write a redacted report."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from . import disk as disk_mod
from .collect import collect, personal_names
from .progress import Progress
from .redact import LeakError, Redactor
from .report import render


def _hostnames() -> list[str]:
    names = []
    for key in ("ComputerName", "LocalHostName", "HostName"):
        r = subprocess.run(["scutil", "--get", key], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            names.append(r.stdout.strip())
    names.append(platform.node().split(".")[0])
    return names


def _full_disk_access(home: Path) -> str:
    try:
        os.listdir(home / "Library" / "Safari")
        return "yes"
    except PermissionError:
        return "no"
    except OSError:
        return "unknown"


_ALLOWLISTED = ("/", "~/Library/", "~/Applications/", "~/.")


def _named_strings(result: dict) -> list[str]:
    """Every output field that can carry a name taken from the filesystem.
    Everything else in the report is fixed template text or system data."""
    out = [i["label"] for i in result["items"]]
    for a in result.get("apps", []):
        out += [a["name"], a["location"], *a.get("data_locations", [])]
    return out


def find_leaks(result: dict, home: Path) -> set[str]:
    """Personal entry names that appear as a whole path segment of a named
    field, other than where they also legitimately name an allowlisted
    location (e.g. a Documents folder that happens to be called 'Slack')."""
    exempt = set()
    for i in result["items"]:
        if i["label"].startswith(_ALLOWLISTED):
            exempt.update(i["label"].split("/"))
    exempt.update(a["name"] for a in result.get("apps", []))
    seen = set()
    for s in _named_strings(result):
        seen.update(s.split("/"))
        seen.add(s)
    return (personal_names(home) & seen) - exempt


def main(argv: list[str] | None = None) -> Path:
    p = argparse.ArgumentParser(prog="macdisk", description=__doc__)
    p.add_argument("--root", default="/System/Volumes/Data", help="Data volume root")
    p.add_argument("--home", default=str(Path.home()))
    p.add_argument("--out", default="reports")
    p.add_argument("--apple", help="JSON of figures from System Settings > Storage")
    p.add_argument("--no-disk", action="store_true", help="skip diskutil/tmutil (tests)")
    p.add_argument("--quiet", action="store_true", help="no status output on stderr")
    a = p.parse_args(argv)

    home = Path(a.home)
    root = Path(a.root)
    # home as seen from the Data volume root (e.g. /System/Volumes/Data/Users/me)
    walk_home = root / home.relative_to("/") if not str(home).startswith(str(root)) else home
    if not walk_home.exists():
        walk_home = home

    r = Redactor(home=str(home), user=home.name,
                 hostnames=[] if a.no_disk else _hostnames())
    prog = None if a.quiet else Progress()
    if prog:
        prog.message("Scanning. This can take several minutes; "
                     "Ctrl+C stops without writing anything.")
    result = collect(root=root, home=walk_home, redactor=r, progress=prog)
    if not a.no_disk:
        if prog:
            prog.step("Reading volume information")
        result["disk"] = r.scrub(disk_mod.gather(str(root)))
    if prog:
        prog.step("Checking the output for personal names")
    result["meta"] = {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                      "macos": platform.mac_ver()[0],
                      "full_disk_access": _full_disk_access(walk_home)}
    apple = json.loads(Path(a.apple).read_text()) if a.apple else None
    md = render(result, apple=apple)
    data = json.dumps(result, indent=1, ensure_ascii=False)

    # Final guard: nothing personal may be written.
    leaks = find_leaks(result, walk_home)
    if leaks:
        raise LeakError(f"{len(leaks)} personal name(s) reached the output; nothing written")
    r.assert_clean(md)   # username, home path, computer names, emails
    r.assert_clean(data)

    out = Path(a.out) / dt.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    (out / "data.json").write_text(data)
    (out / "report.md").write_text(md)
    if prog:
        prog.finish("Report written")
    return out / "report.md"


if __name__ == "__main__":  # pragma: no cover
    print(main(sys.argv[1:]))
