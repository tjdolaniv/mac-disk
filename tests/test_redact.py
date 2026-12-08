import pytest

from macdisk.redact import Redactor, LeakError

from conftest import COMPUTER, USER


@pytest.fixture
def r():
    return Redactor(home=f"/Users/{USER}", user=USER,
                    hostnames=[COMPUTER, "Testys-MacBook-Air"])


def test_home_path_becomes_tilde(r):
    assert r.text(f"/Users/{USER}/Library/Caches") == "~/Library/Caches"


def test_username_and_hostnames_removed(r):
    out = r.text(f"Backups of {COMPUTER} by {USER} on Testys-MacBook-Air.local")
    assert USER not in out and "Testy" not in out
    assert "<computer>" in out and "<user>" in out


def test_straight_apostrophe_variant_also_removed(r):
    assert "Testy" not in r.text("Backups of Testy's MacBook Air")


def test_emails_removed(r):
    assert r.text("Profile jane.doe@example.com") == "Profile <email>"


def test_scrub_walks_nested_structures(r):
    data = {"a": [f"/Users/{USER}/x", {"b": "jane@x.org"}], "n": 5}
    assert r.scrub(data) == {"a": ["~/x", {"b": "<email>"}], "n": 5}


def test_assert_clean_raises_on_forbidden_terms(r):
    with pytest.raises(LeakError):
        r.assert_clean("something about testuser", extra=[])
    with pytest.raises(LeakError):
        r.assert_clean("Medical Records", extra=["Medical Records"])
    r.assert_clean("all good ~/Library", extra=["Medical Records"])
