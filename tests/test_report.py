import pytest

from macdisk.collect import collect
from macdisk.redact import Redactor
from macdisk.report import fmt_bytes, render

from conftest import COMPUTER, DECOYS, USER


@pytest.fixture
def result(fake_root, fake_home):
    r = Redactor(home=str(fake_home), user=USER, hostnames=[COMPUTER])
    res = collect(root=fake_root, home=fake_home, redactor=r)
    res["disk"] = {"container_size": 245_107_195_904, "free": 19_654_959_104,
                   "available": 59_286_801_688, "purgeable": 39_631_842_584,
                   "used_as_shown": 185_820_394_216,
                   "volumes": [{"role": "System", "name": "Macintosh HD", "bytes": 13_762_945_024},
                               {"role": "Data", "name": "Data", "bytes": 198_107_242_496}],
                   "snapshots": {"count": 2, "oldest": "2026-12-01", "newest": "2026-12-07"}}
    return res


def test_fmt_bytes_uses_decimal_units_like_finder():
    assert fmt_bytes(185_860_000_000) == "185.86 GB"
    assert fmt_bytes(19_100_000) == "19.1 MB"
    assert fmt_bytes(10_000_000) == "10 MB"
    assert fmt_bytes(999) == "999 bytes"


def test_report_has_storage_settings_sections_in_order(result):
    md = render(result)
    idx = [md.index(f"### {c}") for c in ["Applications", "Developer", "Documents", "Photos", "System Data"]]
    assert idx == sorted(idx)


def test_report_reconciles_against_apple_figures(result):
    md = render(result, apple={"Applications": 54_810_000_000, "Developer": 2_050_000_000})
    assert "54.81 GB" in md and "2.05 GB" in md


def test_report_shows_disk_summary_and_purgeable(result):
    md = render(result)
    assert "245.11 GB" in md
    assert "Purgeable" in md
    assert "2 local Time Machine snapshots" in md


def test_report_lists_reclaim_candidates(result):
    md = render(result)
    assert "## Reclaimable" in md
    assert "DerivedData" in md


def test_report_contains_no_decoys(result):
    md = render(result)
    for d in DECOYS:
        assert d not in md
    assert USER not in md


def test_parse_size_rounds_instead_of_truncating():
    from macdisk.report import parse_size
    assert parse_size("2.05 GB") == 2_050_000_000
    assert parse_size("54.76 GB") == 54_760_000_000
    assert parse_size("25.4 MB") == 25_400_000
