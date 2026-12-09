"""Each disk scan records whether it ran as root (sudo), and every output says so."""
import json
import os

import pytest

from macdisk import bundle, origin
from macdisk.report import render

from test_cli import run


@pytest.mark.parametrize("euid,root", [(501, False), (0, True)])
def test_scan_records_whether_it_ran_as_root(fake_root, fake_home, tmp_path, monkeypatch,
                                             euid, root):
    monkeypatch.setattr(os, "geteuid", lambda: euid)
    monkeypatch.delenv("SUDO_UID", raising=False)
    path = run(fake_root, fake_home, tmp_path / "r", "--by-origin", "--quiet")
    data = json.loads((path.parent / "data.json").read_text())
    assert data["meta"]["root"] is root
    word = "yes" if root else "no"
    for f in ("report.md", "SUMMARY.md", "storage-by-origin.html"):
        assert f"Run with sudo: {word}" in (path.parent / f).read_text(), f


def _result(meta):
    return {"categories": {}, "items": [], "apps": [], "doc_types": {}, "home_total": {},
            "disk": {}, "meta": meta}


def test_older_scans_without_the_flag_say_unknown():
    meta = {"generated": "2026-12-08 05:32", "macos": "27.2.1", "full_disk_access": "yes"}
    assert "Run with sudo: unknown" in render(_result(meta))
    assert "Run with sudo: unknown" in bundle.summary_md(_result(meta), None, [])
    assert "Run with sudo: unknown" in origin.render_html(_result(meta))
