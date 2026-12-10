"""Command line: scan the Data volume and write a redacted report."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import pwd
import subprocess
import sys
from pathlib import Path

from . import disk as disk_mod
from . import bundle, machine, origin
from . import settings
from .collect import collect, personal_names
from . import kit, memory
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


def default_home() -> Path:
    """The invoking user's home, also when run with sudo (HOME may be root's)."""
    user = os.environ.get("SUDO_USER")
    if os.geteuid() == 0 and user and user != "root":
        return Path(pwd.getpwnam(user).pw_dir)
    return Path.home()


def hand_back(base: Path, out: Path) -> None:
    """Under sudo, give the report folder and files back to the invoking user."""
    uid, gid = os.environ.get("SUDO_UID"), os.environ.get("SUDO_GID")
    if os.geteuid() != 0 or not uid or not gid:
        return
    paths = [base, out] + sorted(out.iterdir())
    for p in paths:
        if os.path.exists(p):
            try:
                os.chown(p, int(uid), int(gid))
            except OSError:
                pass  # e.g. FAT/ExFAT USB keys, which have no file owners


def run_memory(a, home: Path, r: Redactor, prog) -> Path:
    """Sample memory for a.duration seconds and write memory-report.md,
    memory.json and a zip. The disk is not scanned."""
    if prog:
        prog.message(f"Sampling memory for {a.duration:g} seconds, every {a.interval:g} s. "
                     "Ctrl+C stops without writing anything.")
    samples = memory.sample(a.duration, a.interval, str(home), progress=prog)
    leaks = personal_names(home) & memory.home_labels(samples)
    if leaks:
        raise LeakError(f"{len(leaks)} personal name(s) reached the output; nothing written")
    summary = memory.summarize(samples)
    summary["meta"] = {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                       "macos": platform.mac_ver()[0], "interval": a.interval,
                       "root": os.geteuid() == 0}
    if not a.no_disk:
        summary["meta"]["hardware"] = machine.gather()
    summary = r.scrub(summary)
    md = memory.render(summary)
    data = json.dumps(summary, indent=1, ensure_ascii=False)
    r.assert_clean(md)
    r.assert_clean(data)

    out = Path(a.out) / dt.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    (out / "memory-report.md").write_text(md)
    (out / "memory.json").write_text(data)
    files = ["memory-report.md", "memory.json"]
    for d in bundle.DOC_FILES:
        if (bundle.DOCS_DIR / d).is_file():
            (out / d).write_text((bundle.DOCS_DIR / d).read_text())
            files.append(d)
    zip_path = bundle.write_zip(out, files, hardware=summary["meta"].get("hardware"),
                                prefix="mac-memory-report")
    hand_back(Path(a.out), out)
    if prog:
        prog.finish(f"Memory report written; shareable zip: {zip_path}")
    return out / "memory-report.md"


def main(argv: list[str] | None = None) -> Path:
    p = argparse.ArgumentParser(prog="macdisk", description=__doc__)
    p.add_argument("--root", default="/System/Volumes/Data", help="Data volume root")
    p.add_argument("--home", default=None, help="home folder (default: yours, even under sudo)")
    p.add_argument("--out", default="reports")
    p.add_argument("--apple", help="JSON of figures from System Settings > Storage")
    p.add_argument("--read-settings", action="store_true",
                   help="read the figures from System Settings > Storage (needs "
                        "Accessibility permission for your terminal); --apple fills any gaps")
    p.add_argument("--by-origin", action="store_true",
                   help="also write storage-by-origin.html: a standalone page estimating how "
                        "much is macOS, apps, your data and app caches")
    p.add_argument("--memory", action="store_true",
                   help="sample memory instead of scanning the disk, and write a memory "
                        "report and zip")
    p.add_argument("--duration", type=float, default=90,
                   help="with --memory: seconds to sample for (default 90)")
    p.add_argument("--interval", type=float, default=5,
                   help="with --memory: seconds between samples (default 5)")
    p.add_argument("--make-kit", metavar="FOLDER",
                   help="copy everything needed to run the reports on another Mac into "
                        "FOLDER/mac-disk (e.g. a USB key), with a script to double-click")
    p.add_argument("--python", metavar="PATH",
                   help="with --make-kit: also copy a portable Python onto the key (an "
                        "Apple Silicon python-build-standalone install_only .tar.gz, or "
                        "its unpacked python folder), for Macs without Python or internet")
    p.add_argument("--no-disk", action="store_true", help="skip diskutil/tmutil (tests)")
    p.add_argument("--quiet", action="store_true", help="no status output on stderr")
    a = p.parse_args(argv)
    if a.make_kit:
        say = None if a.quiet else (lambda text: print(f"  {text}", file=sys.stderr, flush=True))
        folder = kit.make_kit(Path(a.make_kit), python=Path(a.python) if a.python else None,
                              say=say)
        if not a.quiet:
            print(f"Kit written to {folder}. On the other Mac, double-click "
                  f"\"{kit.RUN_SCRIPT}\" in that folder.", file=sys.stderr)
        return folder

    home = Path(a.home) if a.home else default_home()
    root = Path(a.root)
    # home as seen from the Data volume root (e.g. /System/Volumes/Data/Users/me)
    walk_home = root / home.relative_to("/") if not str(home).startswith(str(root)) else home
    if not walk_home.exists():
        walk_home = home

    r = Redactor(home=str(home), user=home.name,
                 hostnames=[] if a.no_disk else _hostnames())
    prog = None if a.quiet else Progress()
    if a.memory:
        return run_memory(a, home, r, prog)
    if prog:
        prog.message("Scanning. This can take several minutes; "
                     "Ctrl+C stops without writing anything.")
    result = collect(root=root, home=walk_home, redactor=r, progress=prog)
    if not a.no_disk:
        if prog:
            prog.step("Reading volume information")
        result["disk"] = r.scrub(disk_mod.gather(str(root)), keys=False)
    if prog:
        prog.step("Checking the output for personal names")
    result["meta"] = {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                      "macos": platform.mac_ver()[0],
                      "full_disk_access": _full_disk_access(walk_home),
                      "root": os.geteuid() == 0}
    if not a.no_disk:
        result["meta"]["hardware"] = r.scrub(machine.gather(), keys=False)
    apple = json.loads(Path(a.apple).read_text()) if a.apple else None
    read_figures = None
    if a.read_settings:
        if prog:
            prog.step("Reading System Settings > Storage")
        try:
            read_figures = settings.read()
        except settings.SettingsReadError as e:
            print(f"macdisk: couldn't read Storage Settings: {e}"
                  + (" Using the --apple file instead." if a.apple else ""), file=sys.stderr)
        else:
            apple = {**(apple or {}), **read_figures}
    md = render(result, apple=apple)
    data = json.dumps(result, indent=1, ensure_ascii=False)
    figures = {k: v for k, v in (apple or {}).items() if v is not None}
    files = ["SUMMARY.md", "comparison.csv", "report.md", "data.json"]
    if figures:
        files.append(bundle.FIGURES_FILE)
    page = origin.render_html(result) if a.by_origin else None
    if page is not None:
        files.append(bundle.ORIGIN_FILE)
    files += [d for d in bundle.DOC_FILES if (bundle.DOCS_DIR / d).is_file()]
    summary = bundle.summary_md(result, apple, files)
    comparison = bundle.comparison_csv(result, apple)

    # Final guard: nothing personal may be written.
    leaks = find_leaks(result, walk_home)
    if leaks:
        raise LeakError(f"{len(leaks)} personal name(s) reached the output; nothing written")
    r.assert_clean_values(result)
    r.assert_clean_values(list(result.get("doc_types", {})))
    r.assert_clean_values(list(figures))
    r.assert_clean_values(figures)
    for rendered in (md, data, summary, comparison):
        r.assert_clean(rendered, names=False)
    if page is not None:
        r.assert_clean(page, names=False)

    out = Path(a.out) / dt.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    (out / "data.json").write_text(data)
    (out / "report.md").write_text(md)
    (out / "SUMMARY.md").write_text(summary)
    (out / "comparison.csv").write_text(comparison)
    if figures:
        (out / bundle.FIGURES_FILE).write_text(json.dumps(figures, indent=1) + "\n")
    if page is not None:
        (out / bundle.ORIGIN_FILE).write_text(page)
    for d in bundle.DOC_FILES:
        if d in files:
            (out / d).write_text((bundle.DOCS_DIR / d).read_text())
    zip_path = bundle.write_zip(out, files, hardware=result["meta"].get("hardware"))
    hand_back(Path(a.out), out)
    if prog:
        prog.finish(f"Report written; shareable zip: {zip_path}")
    return out / "report.md"


if __name__ == "__main__":  # pragma: no cover
    print(main(sys.argv[1:]))
