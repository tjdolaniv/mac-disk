"""Reading the category figures from System Settings > General > Storage."""
import json

import pytest

from macdisk import cli, settings
from macdisk.settings import SettingsReadError, is_loading, parse_storage_texts, snapshot_command

# Texts in window order, as the Storage pane exposes them: the usage header,
# the coloured legend under the bar (whose last entry sits next to the free
# space label), recommendations, then one row per category.
WINDOW = [
    "Storage", "Macintosh HD", "175.82 GB of 245.11 GB used",
    "Applications", "Documents", "Photos", "Music Creation", "System Data", "69.29 GB",
    "Recommendations", "Store in iCloud", "Store all files ... 5 GB is needed.",
    "Applications", "41.54 GB",
    "Developer", "1.42 GB",
    "Documents", "33.25 GB",
    "iCloud Drive", "16.8 MB",
    "Mail", "15.8 MB",
    "Messages", "1.46 GB",
    "Music Creation", "2.38 GB",
    "Photos", "1,024.5 MB",
    "Trash", "Zero KB",
    "macOS", "18.64 GB",
    "System Data", "52.7 GB",
]


def test_pairs_each_category_row_with_its_size():
    got = parse_storage_texts(WINDOW)
    assert got == {
        "Applications": "41.54 GB", "Developer": "1.42 GB", "Documents": "33.25 GB",
        "iCloud Drive": "16.8 MB", "Mail": "15.8 MB", "Messages": "1.46 GB",
        "Photos": "1024.5 MB", "Trash": "0 KB", "macOS": "18.64 GB",
        "System Data": "52.7 GB",
    }


# As read from a real Mac (macOS 27): the filtered texts of the window, with
# unrelated row texts ("Show details", an icon label) between each name and
# its size, and the free-space label right after the legend's last entry.
REAL = [
    "Users & Groups", "iCloud", "175.93 GB of 245.11 GB used",
    "Applications", "Documents", "Photos", "Music Creation", "Messages", "Developer",
    "System Data", "macOS", "69.18 GB",
    "Store in iCloud", "Store all files, photos, and messages in iCloud ...", "Store in iCloud…",
    "Empty Trash automatically", "Save space by automatically erasing items ...",
]
for _name, _size in [("Applications", "41.54 GB"), ("Developer", "1.42 GB"),
                     ("Documents", "34.97 GB"), ("iCloud Drive", "16.8 MB"),
                     ("Mail", "15.8 MB"), ("Messages", "1.46 GB"),
                     ("Music Creation", "2.38 GB"), ("Photos", "24.91 GB"),
                     ("macOS", "30.72 GB"), ("System Data", "38.5 GB")]:
    REAL += ["icon", _name, "Show details", _size]


def test_real_window_with_texts_between_name_and_size():
    assert parse_storage_texts(REAL) == {
        "Applications": "41.54 GB", "Developer": "1.42 GB", "Documents": "34.97 GB",
        "iCloud Drive": "16.8 MB", "Mail": "15.8 MB", "Messages": "1.46 GB",
        "Photos": "24.91 GB", "macOS": "30.72 GB", "System Data": "38.5 GB",
    }


def test_free_space_label_is_never_a_category_size():
    # macOS has a legend entry beside the free-space label but no row yet.
    texts = ["175.93 GB of 245.11 GB used", "Applications", "macOS", "69.18 GB",
             "Applications", "x", "41.54 GB"]
    assert parse_storage_texts(texts) == {"Applications": "41.54 GB"}


def test_lookahead_stops_at_the_next_category_name():
    assert parse_storage_texts(["Applications", "Documents", "x", "5 GB"]) == {
        "Documents": "5 GB"}


def test_lookahead_is_limited():
    assert parse_storage_texts(["Applications", "a", "b", "c", "d", "e", "5 GB"]) == {}


def test_legend_next_to_free_space_is_overridden_by_the_row():
    assert parse_storage_texts(["System Data", "69.29 GB", "System Data", "52.7 GB"]) == {
        "System Data": "52.7 GB"}


def test_legend_alone_is_not_a_figure():
    # Row not loaded yet: only the legend entry beside the free-space label.
    assert parse_storage_texts(["System Data", "69.29 GB used"]) == {}


def test_row_exposed_as_one_combined_label():
    got = parse_storage_texts(["Applications, 41.54 GB", "Developer 1.42 GB", "iCloud Drive, 16.8 MB"])
    assert got == {"Applications": "41.54 GB", "Developer": "1.42 GB",
                   "iCloud Drive": "16.8 MB"}


def test_unknown_names_and_stray_sizes_are_ignored():
    got = parse_storage_texts(["Music Creation", "2.38 GB", "5 GB", "Secret Thing", "1 GB"])
    assert got == {}


def test_parsed_sizes_are_accepted_by_the_report():
    from macdisk.report import parse_size
    for v in parse_storage_texts(WINDOW).values():
        parse_size(v)


@pytest.mark.parametrize("texts,loading", [
    (WINDOW, False),
    (WINDOW + ["Calculating…"], True),
    (["Applications", "Calculating..."], True),
    ([], True),
])
def test_is_loading(texts, loading):
    assert is_loading(texts) is loading


# ---------- reading, with the osascript runner swapped out ----------

def test_read_waits_until_sizes_are_calculated():
    calls = []
    frames = [["Applications", "Calculating…"], WINDOW]

    def runner(cmd, timeout):
        calls.append(cmd)
        return json.dumps(frames[min(len(calls) - 1, 1)])

    got = settings.read(runner=runner, sleep=lambda s: None, wait=60, poll=5)
    assert got["Applications"] == "41.54 GB"
    assert len(calls) == 2


def test_read_gives_up_after_the_wait():
    def runner(cmd, timeout):
        return json.dumps(["Applications", "Calculating…"])

    clock = iter(range(0, 1000, 5))
    with pytest.raises(SettingsReadError, match="still calculating"):
        settings.read(runner=runner, sleep=lambda s: None, wait=20, poll=5,
                      now=lambda: next(clock))


def test_read_explains_missing_accessibility_permission():
    def runner(cmd, timeout):
        raise settings.ScriptError(settings.NOT_TRUSTED)

    with pytest.raises(SettingsReadError, match="Accessibility"):
        settings.read(runner=runner, sleep=lambda s: None)


def test_read_reports_a_timeout_instead_of_hanging():
    def runner(cmd, timeout):
        raise settings.ScriptError("timed out reading the System Settings window")

    with pytest.raises(SettingsReadError, match="timed out"):
        settings.read(runner=runner, sleep=lambda s: None)


def test_only_the_first_snapshot_opens_the_pane():
    cmds = []
    frames = iter([["Calculating…"], WINDOW])

    def runner(cmd, timeout):
        cmds.append(cmd)
        return json.dumps(next(frames))

    settings.read(runner=runner, sleep=lambda s: None)
    assert "--open" in cmds[0] and "--open" not in cmds[1]


def test_snapshot_runs_this_python_and_package():
    import sys
    cmd = snapshot_command(env={}, euid=501)
    assert cmd[0] == sys.executable
    assert "osascript" not in cmd


def test_snapshot_runs_as_the_invoking_user_under_sudo():
    cmd = snapshot_command(env={"SUDO_UID": "501", "SUDO_USER": "someone"}, euid=0)
    assert cmd[:6] == ["launchctl", "asuser", "501", "sudo", "-u", "someone"]


# ---------- CLI ----------

def run(fake_root, fake_home, out, *extra):
    return cli.main(["--root", str(fake_root), "--home", str(fake_home),
                     "--out", str(out), "--no-disk", "--quiet", *extra])


def test_read_settings_flag_uses_window_figures(fake_root, fake_home, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "read", lambda **kw: {"Applications": "41.54 GB"})
    path = run(fake_root, fake_home, tmp_path / "r", "--read-settings")
    assert "41.54 GB" in path.read_text()
    saved = json.loads((path.parent / "storage-settings-figures.json").read_text())
    assert saved == {"Applications": "41.54 GB"}


def test_read_settings_overrides_file_and_keeps_its_other_figures(
        fake_root, fake_home, tmp_path, monkeypatch):
    fig = tmp_path / "apple.json"
    fig.write_text(json.dumps({"Applications": "1 GB", "Developer": "2.05 GB"}))
    monkeypatch.setattr(settings, "read", lambda **kw: {"Applications": "41.54 GB"})
    md = run(fake_root, fake_home, tmp_path / "r", "--read-settings",
             "--apple", str(fig)).read_text()
    assert "41.54 GB" in md and "2.05 GB" in md


def test_read_settings_failure_falls_back_to_file(fake_root, fake_home, tmp_path,
                                                  monkeypatch, capsys):
    fig = tmp_path / "apple.json"
    fig.write_text(json.dumps({"Developer": "2.05 GB"}))

    def boom(**kw):
        raise SettingsReadError("macOS blocked it; allow Accessibility")

    monkeypatch.setattr(settings, "read", boom)
    path = run(fake_root, fake_home, tmp_path / "r", "--read-settings", "--apple", str(fig))
    assert "2.05 GB" in path.read_text()
    assert "Accessibility" in capsys.readouterr().err
    saved = json.loads((path.parent / "storage-settings-figures.json").read_text())
    assert saved == {"Developer": "2.05 GB"}  # the file's figures, nothing read
