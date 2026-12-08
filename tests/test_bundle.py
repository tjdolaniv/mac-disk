"""The shareable zip written with every report."""
import csv
import io
import json
import zipfile

from macdisk import cli
from macdisk.bundle import comparison_csv, summary_md

from conftest import DECOYS, USER

RESULT = {
    "categories": ["Applications", "Developer", "Documents", "Podcasts", "macOS", "System Data"],
    "items": [
        {"label": "/Applications/Slack.app", "category": "Applications", "bytes": 54_492_110_848,
         "files": 1, "unreadable": 0, "tags": [], "reclaim": None, "note": None},
        {"label": "~/Documents", "category": "Documents", "bytes": 10_634_166_272,
         "files": 1, "unreadable": 0, "tags": [], "reclaim": None, "note": None},
        {"label": "~/Library/Group Containers/x.podcasts", "category": "Podcasts",
         "bytes": 263_397_376, "files": 1, "unreadable": 0, "tags": [], "reclaim": None,
         "note": None},
    ],
    "meta": {"generated": "2026-12-08 05:00", "macos": "27.2.1", "full_disk_access": "yes",
             "hardware": {"model": "Mac mini (2024)", "chip": "Apple M4", "memory": "16 GB"}},
}
APPLE = {"Applications": "54.76 GB", "Documents": "15.2 GB", "Developer": "2.05 GB"}


def rows(text):
    return {r["category"]: r for r in csv.DictReader(io.StringIO(text))}


# ---------- comparison.csv ----------

def test_comparison_csv_columns_and_values():
    r = rows(comparison_csv(RESULT, APPLE))
    assert list(r["Applications"]) == [
        "category", "measured_bytes", "storage_settings_bytes", "difference_bytes",
        "measured_gb", "storage_settings_gb", "difference_gb"]
    assert r["Applications"]["measured_bytes"] == "54492110848"
    assert r["Applications"]["storage_settings_bytes"] == "54760000000"
    assert r["Applications"]["difference_bytes"] == "-267889152"
    assert r["Applications"]["difference_gb"] == "-0.27"
    assert r["Documents"]["difference_gb"] == "-4.57"


def test_comparison_csv_category_only_on_one_side():
    r = rows(comparison_csv(RESULT, APPLE))
    assert r["Podcasts"]["storage_settings_bytes"] == ""      # Storage Settings didn't show it
    assert r["Developer"]["measured_bytes"] == "0"           # shown there, nothing measured
    assert "macOS" not in r                                   # neither side has a figure


def test_comparison_csv_without_storage_settings_figures():
    r = rows(comparison_csv(RESULT, None))
    assert r["Applications"]["storage_settings_bytes"] == ""
    assert set(r) == {"Applications", "Documents", "Podcasts"}


# ---------- SUMMARY.md ----------

def test_summary_lists_bundle_files_and_comparison():
    md = summary_md(RESULT, APPLE, ["SUMMARY.md", "comparison.csv", "report.md"])
    assert md.startswith("# Mac storage report: summary")
    assert "Mac mini (2024)" in md and "macOS 27.2.1" in md
    assert "| `comparison.csv` |" in md and "| `report.md` |" in md
    assert "| `data.json` |" not in md                        # only files in the bundle
    assert "| Documents | 10.63 GB | 15.2 GB | **-4.57 GB** |" in md
    assert "| Applications | 54.49 GB | 54.76 GB | -267.89 MB |" in md


def test_summary_without_storage_settings_figures_says_so():
    md = summary_md(RESULT, None, ["SUMMARY.md"])
    assert "--read-settings" in md
    assert "Storage Settings shows" not in md


# ---------- the CLI writes the bundle ----------

def run(fake_root, fake_home, out, *extra):
    return cli.main(["--root", str(fake_root), "--home", str(fake_home),
                     "--out", str(out), "--no-disk", "--quiet", *extra])


def bundle(path):
    zips = list(path.parent.glob("mac-storage-report-*.zip"))
    assert len(zips) == 1
    return zipfile.ZipFile(zips[0])


def test_every_run_writes_a_zip_with_data_and_context(fake_root, fake_home, tmp_path):
    path = run(fake_root, fake_home, tmp_path / "r")
    z = bundle(path)
    top = z.namelist()[0].split("/")[0]
    assert top.startswith("mac-storage-report-")
    names = {n.split("/", 1)[1] for n in z.namelist()}
    assert {"SUMMARY.md", "comparison.csv", "report.md", "data.json",
            "METHODOLOGY.md", "README.md"} <= names
    assert "storage-settings-figures.json" not in names
    assert z.read(f"{top}/report.md").decode() == path.read_text()


def test_zip_includes_storage_settings_figures(fake_root, fake_home, tmp_path):
    fig = tmp_path / "apple.json"
    fig.write_text(json.dumps({"Applications": "54.81 GB", "Photos": None}))
    z = bundle(run(fake_root, fake_home, tmp_path / "r", "--apple", str(fig)))
    top = z.namelist()[0].split("/")[0]
    assert json.loads(z.read(f"{top}/storage-settings-figures.json")) == {
        "Applications": "54.81 GB"}
    assert "54.81 GB" in z.read(f"{top}/SUMMARY.md").decode()


def test_zip_contains_no_personal_names(fake_root, fake_home, tmp_path):
    z = bundle(run(fake_root, fake_home, tmp_path / "r"))
    for n in z.namelist():
        text = z.read(n).decode("utf-8", "replace")
        assert USER not in text
        for d in DECOYS:
            assert d not in text, f"{d} leaked in {n}"
