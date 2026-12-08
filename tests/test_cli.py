import json

import pytest

from macdisk import cli
from macdisk.redact import LeakError

from conftest import DECOYS


def run(fake_root, fake_home, out, *extra):
    return cli.main(["--root", str(fake_root), "--home", str(fake_home),
                     "--out", str(out), "--no-disk", *extra])


def test_writes_report_and_data(fake_root, fake_home, tmp_path):
    out = tmp_path / "reports"
    path = run(fake_root, fake_home, out)
    md = path.read_text()
    data = json.loads((path.parent / "data.json").read_text())
    assert "# Mac storage report" in md
    assert data["items"]
    for d in DECOYS:
        assert d not in md


def test_apple_figures_file_is_used(fake_root, fake_home, tmp_path):
    fig = tmp_path / "apple.json"
    fig.write_text(json.dumps({"Applications": "54.81 GB", "Photos": None}))
    path = run(fake_root, fake_home, tmp_path / "r", "--apple", str(fig))
    assert "54.81 GB" in path.read_text()


def test_leak_guard_blocks_output(fake_root, fake_home, tmp_path, monkeypatch):
    real = cli.collect

    def leaky(**kw):
        res = real(**kw)
        res["items"][0]["label"] = "~/Documents/my-private-repo"
        return res

    monkeypatch.setattr(cli, "collect", leaky)
    out = tmp_path / "r"
    with pytest.raises(LeakError):
        run(fake_root, fake_home, out)
    assert not any(out.rglob("*.md"))
