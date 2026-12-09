"""The shareable bundle: a zip with the report, its data and the context
needed to read it (summary, comparison with Storage Settings, methodology).

Everything here is derived from the same redacted scan result as the report,
plus the project's own documentation.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from pathlib import Path

from .report import _hardware_line, _table, category_totals, fmt_bytes, parse_size, sudo_word

DOCS_DIR = Path(__file__).resolve().parent.parent
DOC_FILES = ("METHODOLOGY.md", "README.md")
FIGURES_FILE = "storage-settings-figures.json"
ORIGIN_FILE = "storage-by-origin.html"

FILE_DESCRIPTIONS = {
    "SUMMARY.md": "This page: the disk at a glance and the comparison with Storage Settings",
    "comparison.csv": "Category totals: this scan vs. Storage Settings, in bytes and GB",
    "report.md": "The full report: disk overview, each category's largest locations, "
                 "installed apps, developer footprint, Apple Intelligence, file types, "
                 "reclaim candidates",
    "data.json": "The raw scan data the report was rendered from",
    FIGURES_FILE: "The figures System Settings → General → Storage showed",
    ORIGIN_FILE: "Storage by origin: how much is macOS, apps, your data and app caches, "
                 "with the rules used (open in a browser)",
    "METHODOLOGY.md": "How sizes are measured, categories mapped and privacy protected, "
                      "with known limitations",
    "README.md": "The scanner project's README: purpose, privacy model, usage",
}
BIG_DIFFERENCE = 1_000_000_000  # differences this large are shown in bold


def _apple_bytes(apple: dict | None) -> dict:
    return {k: parse_size(v) for k, v in (apple or {}).items() if v is not None}


def _comparison(result: dict, apple: dict | None) -> list[tuple]:
    """(category, measured, storage_settings or None) for every category with
    a figure on either side, in Storage Settings order."""
    tot, _ = category_totals(result)
    a = _apple_bytes(apple)
    return [(c, tot.get(c, 0), a.get(c)) for c in result["categories"]
            if tot.get(c) or c in a]


def comparison_csv(result: dict, apple: dict | None) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["category", "measured_bytes", "storage_settings_bytes", "difference_bytes",
                "measured_gb", "storage_settings_gb", "difference_gb"])
    for c, m, a in _comparison(result, apple):
        w.writerow([c, m, "" if a is None else a, "" if a is None else m - a,
                    f"{m / 1e9:.2f}", "" if a is None else f"{a / 1e9:.2f}",
                    "" if a is None else f"{(m - a) / 1e9:.2f}"])
    return buf.getvalue()


def summary_md(result: dict, apple: dict | None, files: list[str]) -> str:
    meta = result.get("meta") or {}
    disk = result.get("disk") or {}
    L = ["# Mac storage report: summary", ""]
    facts = [f"macOS {meta['macos']}" if meta.get("macos") else "",
             f"{fmt_bytes(disk['container_size'])} disk" if disk.get("container_size") else ""]
    hw = _hardware_line(meta.get("hardware") or {})
    L += [f"A privacy-preserving breakdown of where storage goes on one Mac"
          f"{' (' + ', '.join(f for f in facts if f) + ')' if any(facts) else ''}, grouped like "
          "**System Settings → General → Storage**."
          + (f" Scanned {meta['generated']}." if meta.get("generated") else "")
          + (f" Full Disk Access: {meta['full_disk_access']}." if meta.get("full_disk_access")
             else "")
          + f" Run with sudo: {sudo_word(meta)}.", ""]
    if hw:
        L += [hw, ""]
    L += ["Personal files are reported only as totals and by file extension. No document "
          "names, usernames, computer names or email addresses are included. App names and "
          "sizes are included.", ""]

    L += ["## What's in this bundle", ""]
    L += _table(["File", "What it is"],
                [[f"`{f}`", FILE_DESCRIPTIONS.get(f, "")] for f in files])
    L.append("")

    if disk:
        L += ["## Disk at a glance", ""]
        L += _table(["Measure", "Size"], [
            ["Disk capacity", fmt_bytes(disk["container_size"])],
            ["Used, as Storage Settings shows it", fmt_bytes(disk["used_as_shown"])],
            ["Purgeable (snapshots and caches macOS can drop)", fmt_bytes(disk["purgeable"])],
            ["Actually free", fmt_bytes(disk["free"])],
        ])
        L.append("")

    rows = _comparison(result, apple)
    if apple:
        L += ["## Comparison with Storage Settings", ""]
        table = []
        for c, m, a in rows:
            if a is None:
                table.append([c, fmt_bytes(m), "not shown", ""])
                continue
            d = fmt_bytes(m - a)
            table.append([c, fmt_bytes(m), fmt_bytes(a),
                          f"**{d}**" if abs(m - a) >= BIG_DIFFERENCE else d])
        shown = [(m, a) for _, m, a in rows if a is not None]
        table.append(["**Total**", f"**{fmt_bytes(sum(m for _, m, _ in rows))}**",
                      f"**{fmt_bytes(sum(a for _, a in shown))}**", ""])
        L += _table(["Category", "This scan", "Storage Settings", "Difference"], table)
        L += ["", "Differences of 1 GB or more are in bold. Apple doesn't document how it "
                  "assigns categories, so some space is likely counted under a different "
                  "category rather than missing. See `METHODOLOGY.md` and the System Data "
                  "breakdown in `report.md`.", ""]
    else:
        L += ["## Category totals", ""]
        L += _table(["Category", "This scan"], [[c, fmt_bytes(m)] for c, m, _ in rows])
        L += ["", "No Storage Settings figures were supplied. Run with `--read-settings` (or "
                  "`--apple`) to add the comparison.", ""]
    return "\n".join(L)


MODEL_SLUG_MAX = 40


def model_slug(hw: dict | None) -> str:
    """File-name-safe form of the Mac's model: 'MacBook Air (13-inch, M3, 2024)'
    -> 'macbook-air-13-inch-m3-2024'. Falls back to the model identifier
    ('Mac16,10' -> 'mac16-10'); empty if neither is known."""
    hw = hw or {}
    for raw in (hw.get("model"), hw.get("model_id")):
        slug = re.sub(r"[^a-z0-9]+", "-", str(raw or "").lower()).strip("-")
        if slug:
            return slug[:MODEL_SLUG_MAX].rstrip("-")
    return ""


def write_zip(run_dir: Path, files: list[str], hardware: dict | None = None,
              prefix: str = "mac-storage-report") -> Path:
    """Zip the named files from run_dir under a top folder named like the zip:
    <prefix>-<model>-<date-time>, or without <model> if unknown."""
    slug = model_slug(hardware)
    name = "-".join(x for x in (prefix, slug, run_dir.name) if x)
    path = run_dir / f"{name}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(run_dir / f, f"{name}/{f}")
    return path
