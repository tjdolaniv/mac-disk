import json

import pytest

from macdisk.collect import CATEGORIES, collect
from macdisk.redact import Redactor

from conftest import COMPUTER, DECOYS, USER


@pytest.fixture
def result(fake_root, fake_home):
    r = Redactor(home=str(fake_home), user=USER, hostnames=[COMPUTER])
    return collect(root=fake_root, home=fake_home, redactor=r)


def by_label(result):
    return {i["label"]: i for i in result["items"]}


def cat_of(result, label):
    return by_label(result)[label]["category"]


# ---------- privacy ----------

def test_no_decoy_names_anywhere_in_output(result):
    blob = json.dumps(result, ensure_ascii=False)
    for d in DECOYS:
        assert d not in blob, f"leaked: {d}"


def test_no_user_home_or_other_user_names(result, fake_root):
    blob = json.dumps(result, ensure_ascii=False)
    assert USER not in blob
    assert "otherperson" not in blob
    assert str(fake_root) not in blob  # absolute temp paths are redacted to '/'
    assert ".somethingsecret" not in blob


def test_derived_data_project_names_hidden(result):
    assert "abcdef" not in json.dumps(result)


# ---------- category mapping (mirrors System Settings > Storage) ----------

def test_categories_follow_storage_settings_order(result):
    assert CATEGORIES[:4] == ["Applications", "Developer", "Documents", "iCloud Drive"]
    assert set(i["category"] for i in result["items"]) <= set(CATEGORIES)


@pytest.mark.parametrize("label,category", [
    ("/Applications/Slack.app", "Applications"),
    ("/Applications/Utilities/Helper Tool.app", "Applications"),
    ("~/Applications/Chrome Apps.app", "Applications"),
    ("~/Library/Containers/com.tinyspeck.slackmacgap", "Applications"),
    ("~/Library/Containers/com.apple.mail", "Mail"),
    ("~/Library/Containers/com.apple.iBooksX", "Books"),
    ("~/Library/Containers/com.apple.photoanalysisd", "System Data"),
    ("~/Library/Group Containers/UBF8T346G9.Office", "Applications"),
    ("~/Library/Group Containers/group.com.apple.notes", "System Data"),
    ("~/Library/Group Containers/243LU875E5.groups.com.apple.podcasts", "Podcasts"),
    ("~/Library/Application Support/Slack", "Applications"),
    ("~/Library/Application Support/Google", "Applications"),
    ("~/Library/Application Support/com.apple.TCC", "System Data"),
    ("~/Library/Caches/com.tinyspeck.slackmacgap", "System Data"),
    ("~/Library/Developer/Xcode/DerivedData", "Developer"),
    ("~/Library/Developer/Xcode/iOS DeviceSupport", "Developer"),
    ("~/Library/Developer/CoreSimulator", "Developer"),
    ("~/Library/Mail", "Mail"),
    ("~/Library/Messages", "Messages"),
    ("~/Library/Mobile Documents", "iCloud Drive"),
    ("~/Library/Logs", "System Data"),
    ("~/Documents", "Documents"),
    ("~/Desktop", "Documents"),
    ("~/Downloads", "Documents"),
    ("~/Pictures (other)", "Documents"),
    ("~/Pictures/Photos libraries (1)", "Photos"),
    ("~/Music/Music", "Music"),
    ("~/Movies/TV", "TV"),
    ("~/Movies (other)", "Documents"),
    ("~/Other folders and files (2)", "Documents"),
    ("~/.npm", "Documents"),
    ("~/Other hidden items (1)", "Documents"),
    ("~/.Trash", "Trash"),
    ("/Users/Shared", "Documents"),
    ("Other user accounts (1)", "Other Users"),
    ("/Library/Developer/CommandLineTools", "Developer"),
    ("~/Library/CloudStorage", "Documents"),
    ("/Library/Caches", "System Data"),
    ("/private/var/vm", "System Data"),
    ("/private/var/folders", "System Data"),
    ("/opt/homebrew", "System Data"),
])
def test_item_categories(result, label, category):
    assert cat_of(result, label) == category


def test_dev_items_are_tagged_for_developer_footprint(result):
    items = by_label(result)
    for label in ["~/.npm", "/opt/homebrew", "~/Library/Caches/Homebrew",
                  "~/Library/Developer/Xcode/DerivedData"]:
        assert "dev" in items[label]["tags"], label


def test_reclaim_hints_present(result):
    items = by_label(result)
    assert items["~/Library/Developer/Xcode/DerivedData"]["reclaim"]
    assert items["~/.Trash"]["reclaim"]
    assert not items["~/Documents"].get("reclaim")


def test_no_double_counting_items_are_disjoint(result, fake_root):
    from macdisk.walk import Walker
    total_items = sum(i["bytes"] for i in result["items"])
    w = Walker()
    actual = sum(w.measure(fake_root / p).bytes
                 for p in ["Applications", "Library", "private", "opt", "Users"])
    assert total_items == actual


# ---------- apps ----------

def test_apps_inventory(result):
    apps = {a["name"]: a for a in result["apps"]}
    assert set(apps) == {"Slack", "Xcode", "Helper Tool", "Chrome Apps"}
    assert apps["Slack"]["source"] == "App Store"
    assert apps["Helper Tool"]["source"] == "Other"
    assert apps["Slack"]["bundle_id"] == "com.tinyspeck.slackmacgap"
    assert apps["Slack"]["version"] == "1.2.3"
    assert apps["Chrome Apps"]["location"] == "~/Applications"


def test_app_data_joined_to_app(result):
    slack = {a["name"]: a for a in result["apps"]}["Slack"]
    assert slack["data_bytes"] >= 66_000 + 14_000 + 18_000
    assert set(slack["data_locations"]) >= {
        "~/Library/Containers/com.tinyspeck.slackmacgap",
        "~/Library/Caches/com.tinyspeck.slackmacgap",
        "~/Library/Application Support/Slack",
    }


# ---------- documents ----------

def test_document_types_by_extension_only(result):
    assert ".pdf" in result["doc_types"]
    assert result["doc_types"][".pdf"]["bytes"] > 0


def test_hidden_home_items_count_as_documents_without_type_breakdown(result, fake_home):
    # Storage Settings files hidden home items (tool caches like ~/.npm and
    # anything else starting with a dot) under Documents. They stay out of the
    # "Personal files by type" breakdown so caches don't swamp real documents.
    items = by_label(result)
    assert items["~/.npm"]["category"] == "Documents"
    assert "dev" in items["~/.npm"]["tags"]
    assert items["~/.npm"]["reclaim"]
    assert items["~/Other hidden items (1)"]["category"] == "Documents"
    # ~/Grandma Recipes.txt counts; ~/.somethingsecret/Holiday in Lisbon.txt does not
    grandma = (fake_home / "Grandma Recipes.txt").stat().st_blocks * 512
    assert result["doc_types"][".txt"]["bytes"] == grandma


def test_personal_names_list_for_final_leak_check(fake_home):
    from macdisk.collect import personal_names
    names = personal_names(fake_home)
    assert {"my-private-repo", "Medical Records", "Grandma Recipes.txt"} <= names
    assert "Library" not in names


def test_home_total_recorded(result):
    assert result["home_total"]["bytes"] > 0
