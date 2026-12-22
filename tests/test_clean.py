import io
import os
import time
from pathlib import Path

import pytest

from macdisk import clean
from conftest import write

XCODE_APP = "/Applications/Xcode.app/Contents/MacOS/Xcode"
XCODE_GIT = "/Applications/Xcode.app/Contents/Developer/usr/bin/git"
TMUTIL = ("Snapshots for disk /:\n"
          "com.apple.TimeMachine.2026-12-19-093000.local\n"
          "com.apple.TimeMachine.2026-12-18-210500.local\n")
DERIVED = "~/Library/Developer/Xcode/DerivedData"
SUPPORT = "~/Library/Developer/Xcode/iOS DeviceSupport/17.0 (21A)"
SWIFTPM = "~/Library/Caches/org.swift.swiftpm"
RUNTIME = "iOS simulator runtime"


def age_tree(path, seconds=172_800):
    """Make every file and folder under `path` look untouched for a while."""
    old = time.time() - seconds
    for dirpath, dirs, files in os.walk(path):
        for n in dirs + files:
            os.utime(Path(dirpath) / n, (old, old))
    os.utime(path, (old, old))


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    lib = h / "Library"
    write(lib / "Caches" / "com.example.app" / "blob", 40_000)
    write(lib / "Caches" / "com.apple.Safari" / "blob", 90_000)       # Apple's: never offered
    write(lib / "Caches" / "Microsoft Edge" / "blob", 30_000)
    write(lib / "Caches" / "Homebrew" / "dl", 20_000)
    write(lib / "Caches" / "org.swift.swiftpm" / "repo", 60_000)
    write(lib / "Developer" / "Xcode" / "DerivedData" / "App-abc" / "x", 70_000)
    write(lib / "Developer" / "Xcode" / "iOS DeviceSupport" / "17.0 (21A)" / "sym", 50_000)
    write(lib / "Developer" / "Xcode" / "iOS DeviceSupport" / "18.0 (22A)" / "sym", 60_000)
    write(lib / "Developer" / "CoreSimulator" / "Devices" / "ABC" / "data", 40_000)
    write(lib / "Messages" / "chat.db", 20_000)
    write(lib / "Application Support" / "BigApp" / "data", 30_000)
    write(lib / "Application Support" / "Tiny" / "x", 100)
    write(h / ".cache" / "tool" / "x", 10_000)
    write(h / ".npm" / "_cacache" / "x", 15_000)
    write(h / ".Trash" / "old.txt", 7_000)
    write(h / ".Trash" / "dir" / "x", 3_000)
    write(h / "Documents" / "Secret Tax Return 2025.pdf", 99_000)     # never offered
    write(h / "Downloads" / "Client Acme Contract.pdf", 33_000)       # reported by size only
    return h


@pytest.fixture
def github(tmp_path):
    g = tmp_path / "home" / "github"
    write(g / "rusty" / "Cargo.toml", 100)
    write(g / "rusty" / "target" / "debug" / "a.rlib", 80_000)
    write(g / "tauri-app" / "src-tauri" / "Cargo.toml", 100)
    write(g / "tauri-app" / "src-tauri" / "target" / "debug" / "b.o", 60_000)
    write(g / "not-rust" / "target" / "x", 5_000)                      # no Cargo.toml
    write(g / "tracked" / "Cargo.toml", 100)
    write(g / "tracked" / "target" / "x", 5_000)                       # not git-ignored
    age_tree(g)
    return g


@pytest.fixture
def sysroot(tmp_path):
    root = tmp_path / "sys"
    write(root / "System/Library/AssetsV2/com_apple_MobileAsset_iOSSimulatorRuntime/rt.dmg", 90_000)
    return root


def fake_run(ignored=("rusty", "tauri-app")):
    """Records commands; answers `git check-ignore` from the project names in `ignored`."""
    calls = []

    def run(argv, cwd=None):
        calls.append((list(argv), cwd))
        if argv[:2] == ["git", "check-ignore"]:
            return 0 if any(n in str(cwd) for n in ignored) else 1
        return 0
    run.calls = calls
    return run


def find(home, github, **kw):
    kw.setdefault("run", fake_run())
    kw.setdefault("running", [])
    kw.setdefault("have_tool", lambda name: True)
    kw.setdefault("root", home.parent / "sys")
    return clean.find_candidates(home, github, **kw)


def by_label(cands):
    return {c.label: c for c in cands}


def labels(cands):
    return {c.label for c in cands}


def router(mapping, default="n"):
    """An `ask` that answers by substring of the question and records every question."""
    def ask(q):
        ask.questions.append(q)
        for key, answer in mapping.items():
            if key in q:
                return answer
        return default
    ask.questions = []
    return ask


def run_main(home, github, *flags, **kw):
    out = io.StringIO()
    kw.setdefault("run", fake_run())
    kw.setdefault("running", [])
    kw.setdefault("have_tool", lambda n: True)
    kw.setdefault("snapshots", lambda: "")
    kw.setdefault("progress_out", io.StringIO())
    kw.setdefault("root", home.parent / "sys")
    kw.setdefault("log", None)
    kw.setdefault("remove", lambda p: pytest.fail(f"deleted {p} unexpectedly"))
    kw.setdefault("ask", lambda q: pytest.fail(f"unexpected prompt: {q}"))
    rc = clean.main(["--home", str(home), "--github", str(github), *flags], out=out, **kw)
    return rc, out.getvalue()


# ---- what is offered, and in which tier -------------------------------------------------

def test_tier_assignment(home, github, sysroot):
    c = by_label(find(home, github))
    for label in ("~/Library/Caches/com.example.app", "~/.npm", "~/Library/Caches/Homebrew"):
        assert c[label].tier == 1, label
    for label in ("~/.cache", SWIFTPM, DERIVED, SUPPORT, "~/github/rusty/target",
                  "~/github/tauri-app/src-tauri/target", "~/Library/Developer/CoreSimulator"):
        assert c[label].tier == 2, label
    for label in ("~/.Trash", "~/Library/Developer/CoreSimulator/Devices", RUNTIME):
        assert c[label].tier == 3, label


def test_never_offers_apple_caches_or_personal_files(home, github):
    got = " ".join(labels(find(home, github)))
    assert "com.apple" not in got
    assert "Documents" not in got and "Secret" not in got and "Downloads" not in got


def test_cargo_targets_found_only_with_cargo_toml_and_git_ignored(home, github):
    cargo = [c for c in find(home, github) if c.group == "Cargo build output"]
    assert {c.label for c in cargo} == {"~/github/rusty/target",
                                        "~/github/tauri-app/src-tauri/target"}
    assert {c.label: c.bytes for c in cargo}["~/github/rusty/target"] >= 80_000


def test_cargo_search_is_scoped_to_github_folder(home, github):
    write(home / "elsewhere" / "Cargo.toml", 100)
    write(home / "elsewhere" / "target" / "x", 9_000)
    run = fake_run(ignored=("rusty", "tauri-app", "elsewhere"))
    assert not any("elsewhere" in l for l in labels(find(home, github, run=run)))


def test_tool_managed_paths_use_the_tools_command(home, github):
    c = by_label(find(home, github))
    assert c["~/.npm"].command == ["npm", "cache", "clean", "--force"]
    assert c["~/Library/Caches/Homebrew"].command == ["brew", "cleanup"]
    assert c["~/Library/Caches/com.example.app"].command is None
    assert c["~/Library/Developer/CoreSimulator"].command == ["xcrun", "simctl", "delete", "unavailable"]


def test_tool_path_falls_back_to_removal_when_tool_missing(home, github):
    cands = find(home, github, have_tool=lambda name: name != "npm")
    npm = by_label(cands)["~/.npm"]
    assert npm.command is None and npm.path == home / ".npm"


def test_simulator_commands_are_skipped_without_xcrun(home, github):
    got = labels(find(home, github, have_tool=lambda name: name != "xcrun"))
    assert "~/Library/Developer/CoreSimulator" not in got
    assert "~/Library/Developer/CoreSimulator/Devices" not in got


def test_skips_cache_of_running_app(home, github):
    cands = find(home, github, running=["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"])
    assert "~/Library/Caches/Microsoft Edge" not in labels(cands)
    assert "~/Library/Caches/com.example.app" in labels(cands)


def test_sorted_by_tier_then_largest_first_with_measured_sizes(home, github):
    cands = find(home, github)
    keys = [(c.tier, -c.bytes) for c in cands]
    assert keys == sorted(keys)
    assert by_label(cands)[DERIVED].bytes >= 70_000


def test_refuses_symlinks(home, github, tmp_path):
    victim = tmp_path / "victim"
    write(victim / "keep", 10)
    link = home / "Library" / "Caches" / "link"
    link.symlink_to(victim)
    assert not clean.is_removable(link, home, github)
    assert link.name not in {c.path.name for c in find(home, github) if c.path}


# ---- simulator runtime and Trash (tier 3) -----------------------------------------------

def test_simulator_runtime_is_listed_with_a_command_to_run_yourself(home, github, sysroot):
    rt = by_label(find(home, github))[RUNTIME]
    assert rt.bytes >= 90_000 and rt.command is None
    assert "Xcode" in rt.manual and "simctl runtime delete" in rt.manual


def test_runtime_absent_when_not_installed(home, github):
    assert RUNTIME not in labels(find(home, github))


def test_trash_is_emptied_not_removed(home, github):
    t = by_label(find(home, github))["~/.Trash"]
    assert t.empty and t.confirm == "trash" and t.bytes >= 10_000


def test_empty_trash_is_not_offered(home, github):
    for p in (home / ".Trash").iterdir():
        clean.remove_tree(p)
    assert "~/.Trash" not in labels(find(home, github))


def test_unreadable_trash_says_why(home, github):
    trash = home / ".Trash"
    trash.chmod(0o000)
    try:
        t = by_label(find(home, github))["~/.Trash"]
    finally:
        trash.chmod(0o700)
    assert t.bytes == 0 and "Full Disk Access" in t.blocked


# ---- guards: dev/test activity ----------------------------------------------------------

def test_xcode_running_blocks_xcode_items_only(home, github):
    c = by_label(find(home, github, running=[XCODE_APP]))
    assert c[DERIVED].blocked == "Xcode is running"
    assert c[SUPPORT].blocked == "Xcode is running"
    assert c["~/Library/Caches/com.example.app"].blocked == ""
    assert c["~/.npm"].blocked == ""


def test_xcode_helper_binaries_do_not_count_as_xcode_running(home, github):
    c = by_label(find(home, github, running=[XCODE_GIT]))
    assert c[DERIVED].blocked == ""


def test_cargo_running_blocks_cargo_targets(home, github):
    c = by_label(find(home, github, running=["/Users/x/.cargo/bin/cargo"]))
    assert c["~/github/rusty/target"].blocked == "cargo is running"
    assert c[DERIVED].blocked == ""


def test_recently_modified_target_is_blocked(home, github):
    write(github / "rusty" / "target" / "debug" / "fresh.o", 10)
    c = by_label(find(home, github))
    assert "last hour" in c["~/github/rusty/target"].blocked
    assert c["~/github/tauri-app/src-tauri/target"].blocked == ""


def test_simulator_app_blocks_simulator_commands(home, github):
    sim = "/Applications/Xcode.app/Contents/Developer/Applications/Simulator.app/Contents/MacOS/Simulator"
    c = by_label(find(home, github, running=[sim]))
    assert c["~/Library/Developer/CoreSimulator"].blocked == "Simulator is running"
    assert c["~/Library/Developer/CoreSimulator/Devices"].blocked == "Simulator is running"


# ---- dry run -----------------------------------------------------------------------------

def test_dry_run_groups_by_tier_and_deletes_nothing(home, github, sysroot):
    rc, text = run_main(home, github)
    assert rc == 0
    for header in ("SAFE ANYTIME", "SAFE WHEN DEV AND TEST ARE IDLE", "HAS IMPLICATIONS",
                   "REPORT ONLY"):
        assert header in text
    assert text.index("SAFE ANYTIME") < text.index("SAFE WHEN DEV") < text.index("HAS IMPL")
    assert "Dry run" in text and "--dev" in text and "--risky" in text
    assert "Secret" not in text and "Contract" not in text


def test_dry_run_shows_blocked_items_and_costs(home, github):
    rc, text = run_main(home, github, running=[XCODE_APP])
    assert "blocked: Xcode is running" in text
    assert "cost:" in text


def test_dry_run_shows_per_tier_subtotals(home, github):
    rc, text = run_main(home, github)
    assert text.count(" — ") >= 3 and "(" in text.split("SAFE ANYTIME")[1].splitlines()[0]


def test_dev_and_risky_flags_without_apply_still_delete_nothing(home, github):
    rc, text = run_main(home, github, "--dev", "--risky")
    assert rc == 0 and "only matter with --apply" in text


# ---- apply: tier 1 -----------------------------------------------------------------------

def test_apply_default_is_tier_one_with_one_batch_confirmation(home, github):
    removed, run = [], fake_run()
    ask = router({"safe items": "y"})
    run_main(home, github, "--apply", remove=removed.append, run=run, ask=ask)
    assert len(ask.questions) == 1 and "safe items" in ask.questions[0]
    names = {p.name for p in removed}
    assert "com.example.app" in names
    assert not names & {"DerivedData", ".cache", "org.swift.swiftpm", "17.0 (21A)", "old.txt"}
    ran = [c[0] for c in run.calls]
    assert ["npm", "cache", "clean", "--force"] in ran and ["brew", "cleanup"] in ran
    assert not [c for c in ran if c[0] == "cargo" or c[:2] == ["xcrun", "simctl"]]


def test_declining_the_batch_removes_nothing(home, github):
    run = fake_run()
    run_main(home, github, "--apply", run=run, ask=router({"safe items": "n"}))
    assert not [c for c in run.calls if c[0][0] in ("npm", "brew")]


# ---- apply: tier 2 -----------------------------------------------------------------------

def test_dev_tier_all_answer_clears_idle_items(home, github):
    removed, run = [], fake_run()
    ask = router({"safe items": "n", "Cost:": "a"})
    run_main(home, github, "--apply", "--dev", remove=removed.append, run=run, ask=ask)
    names = {p.name for p in removed}
    assert {"DerivedData", "17.0 (21A)", "18.0 (22A)", ".cache", "org.swift.swiftpm"} <= names
    ran = [c[0] for c in run.calls]
    assert ["cargo", "clean", "--manifest-path", str(github / "rusty" / "Cargo.toml")] in ran
    assert ["xcrun", "simctl", "delete", "unavailable"] in ran
    assert "old.txt" not in names and ["xcrun", "simctl", "erase", "all"] not in ran


def test_dev_tier_asks_per_item_and_quit_stops(home, github):
    removed, run = [], fake_run()
    answers = iter(["y", "n", "q"])
    ask = lambda q: "n" if "safe items" in q else next(answers)  # noqa: E731
    first = [c for c in find(home, github) if c.tier == 2 and not c.blocked][0]
    rc, text = run_main(home, github, "--apply", "--dev", remove=removed.append, run=run, ask=ask)
    acted = len(removed) + len([c for c in run.calls if c[0][0] != "git"])
    assert acted == 1 and f"done: {first.label}" in text
    assert "Stopped" in text


def test_blocked_items_are_skipped_with_the_reason(home, github):
    removed = []
    ask = router({"safe items": "n", "Cost:": "a"})
    rc, text = run_main(home, github, "--apply", "--dev", remove=removed.append, ask=ask,
                        running=[XCODE_APP])
    assert "skipped" in text and "Xcode is running" in text
    names = {p.name for p in removed}
    assert "DerivedData" not in names and ".cache" in names
    assert not any("DerivedData" in q for q in ask.questions)


# ---- apply: tier 3 -----------------------------------------------------------------------

def test_risky_items_need_the_typed_word(home, github, sysroot):
    removed, run = [], fake_run()
    ask = router({"safe items": "n", "'trash'": "yes please", "'erase'": "no"})
    run_main(home, github, "--apply", "--risky", remove=removed.append, run=run, ask=ask)
    assert removed == []
    assert not [c for c in run.calls if c[0][:2] == ["xcrun", "simctl"]]
    assert any("Type 'trash'" in q and "permanently" in q for q in ask.questions)


def test_typed_word_empties_trash_but_never_removes_the_folder(home, github, sysroot):
    removed = []
    ask = router({"safe items": "n", "'trash'": "trash", "'erase'": "n"})
    run_main(home, github, "--apply", "--risky", remove=removed.append, ask=ask)
    assert {p.name for p in removed} == {"old.txt", "dir"}
    assert all(p.parent == home / ".Trash" for p in removed)


def test_typed_word_runs_erase_all(home, github, sysroot):
    run = fake_run()
    ask = router({"safe items": "n", "'trash'": "n", "'erase'": "erase"})
    run_main(home, github, "--apply", "--risky", run=run, ask=ask)
    assert ["xcrun", "simctl", "erase", "all"] in [c[0] for c in run.calls]


def test_manual_items_are_never_offered_or_run(home, github, sysroot):
    removed, run = [], fake_run()
    ask = router({"safe items": "y", "Cost:": "a", "'trash'": "trash", "'erase'": "erase"})
    rc, text = run_main(home, github, "--apply", "--dev", "--risky", remove=removed.append,
                        run=run, ask=ask)
    assert not any(RUNTIME in q for q in ask.questions)
    assert not any("AssetsV2" in str(p) for p in removed)
    assert not [c for c in run.calls if "runtime" in c[0]]
    assert "simctl runtime delete" in text          # shown as a command for the user


def test_unreadable_trash_is_skipped_not_prompted(home, github):
    trash = home / ".Trash"
    trash.chmod(0o000)
    try:
        ask = router({"safe items": "n", "'erase'": "n"})
        rc, text = run_main(home, github, "--apply", "--risky", ask=ask)
    finally:
        trash.chmod(0o700)
    assert "Full Disk Access" in text and not any("'trash'" in q for q in ask.questions)


def test_apply_writes_a_log(home, github, tmp_path):
    log = tmp_path / "clean.log"
    run_main(home, github, "--apply", "--dev", log=log, remove=lambda p: None,
             ask=router({"safe items": "y", "Cost:": "a"}))
    text = log.read_text()
    assert "DerivedData" in text and "com.example.app" in text and "bytes" in text


# ---- allowlist and removal ---------------------------------------------------------------

def test_refuses_paths_outside_the_allowlist(home, github, tmp_path):
    for bad in (home, home / "Documents", home / "Library", tmp_path, Path("/"), home / ".Trash",
                home / "Library" / "Caches" / ".." / ".." / "Documents"):
        assert not clean.is_removable(bad, home, github), bad
    assert clean.is_removable(home / "Library" / "Caches" / "com.example.app", home, github)
    assert clean.is_removable(github / "rusty" / "target", home, github)
    assert not clean.is_removable(github / "rusty" / "src", home, github)


def test_poetry_downloads_are_offered_but_never_its_virtualenvs(home, github):
    poetry = home / "Library" / "Caches" / "pypoetry"
    write(poetry / "cache" / "blob", 30_000)
    write(poetry / "artifacts" / "wheel", 30_000)
    write(poetry / "virtualenvs" / "app-py3.12" / "pyvenv.cfg", 30_000)
    offered = {c.path for c in clean.find_candidates(home, github, running=[], run=lambda *a, **k: 0,
                                                     have_tool=lambda n: False)}
    assert {poetry / "cache", poetry / "artifacts"} <= offered
    assert poetry not in offered and poetry / "virtualenvs" not in offered

    assert clean.is_removable(poetry / "cache", home, github)
    for keep in (poetry, poetry.parent / "PyPoetry", poetry / "virtualenvs",
                 poetry / "virtualenvs" / "app-py3.12"):
        assert not clean.is_removable(keep, home, github), keep


def test_apply_keeps_poetry_virtualenvs(home, github):
    poetry = home / "Library" / "Caches" / "pypoetry"
    write(poetry / "cache" / "blob", 30_000)
    write(poetry / "virtualenvs" / "app-py3.12" / "pyvenv.cfg", 30_000)
    clean.main(["--apply", "--quiet", "--home", str(home), "--github", str(github)],
               out=io.StringIO(), running=[], run=lambda *a, **k: 0, have_tool=lambda n: False,
               ask=lambda _: "y", log=None, euid=501, snapshots=lambda: "")
    assert not (poetry / "cache").exists()
    assert (poetry / "virtualenvs" / "app-py3.12" / "pyvenv.cfg").exists()


def test_only_the_contents_of_the_trash_are_removable(home, github):
    assert clean.is_removable(home / ".Trash" / "old.txt", home, github)
    assert clean.is_removable(home / ".Trash" / "dir", home, github)
    assert not clean.is_removable(home / ".Trash" / "dir" / "x", home, github)


def test_remove_tree_deletes_directories_files_and_links_without_following(tmp_path):
    d = tmp_path / "d"
    write(d / "a" / "b", 10)
    clean.remove_tree(d)
    assert not d.exists()
    f = write(tmp_path / "f", 10)
    clean.remove_tree(f)
    assert not f.exists()
    victim = tmp_path / "victim"
    write(victim / "keep", 10)
    link = tmp_path / "link"
    link.symlink_to(victim)
    clean.remove_tree(link)
    assert not link.exists() and (victim / "keep").exists()


def test_refuses_to_run_as_root(home, github):
    rc, text = run_main(home, github, euid=0)
    assert rc != 0 and "your own user" in text


# ---- report-only -------------------------------------------------------------------------

def test_report_only_lists_big_personal_folders_without_names(home):
    got = clean.find_report_only(home, app_min_bytes=20_000)
    names = {c.label for c in got}
    assert {"~/Downloads", "~/Library/Messages", "~/Library/Application Support/BigApp"} <= names
    assert "~/Library/Application Support/Tiny" not in names
    assert not any("Contract" in n or "chat.db" in n for n in names)
    assert all(c.tier == 0 and not c.command and not c.empty for c in got)


def test_report_only_is_never_a_candidate_or_prompt(home, github):
    assert not {"~/Downloads", "~/Library/Messages"} & labels(find(home, github))
    ask = router({"safe items": "y", "Cost:": "a", "'trash'": "trash", "'erase'": "erase"})
    run_main(home, github, "--apply", "--dev", "--risky", remove=lambda p: None, ask=ask)
    assert not any("Downloads" in q or "Messages" in q for q in ask.questions)


# ---- snapshots ---------------------------------------------------------------------------

def test_dry_run_lists_local_snapshots_with_delete_commands(home, github):
    rc, text = run_main(home, github, snapshots=lambda: TMUTIL)
    assert "2 local Time Machine snapshots" in text
    assert "sudo tmutil deletelocalsnapshots 2026-12-18-210500" in text
    assert "sudo tmutil deletelocalsnapshots 2026-12-19-093000" in text
    assert text.index("HAS IMPLICATIONS") < text.index("local Time Machine snapshots")


def test_snapshots_are_never_deleted_by_the_script(home, github):
    run = fake_run()
    ask = router({"safe items": "y", "Cost:": "a", "'trash'": "trash", "'erase'": "erase"})
    run_main(home, github, "--apply", "--dev", "--risky", run=run, ask=ask,
             remove=lambda p: None, snapshots=lambda: TMUTIL)
    assert not [c for c in run.calls if "tmutil" in c[0] or "sudo" in c[0]]


def test_no_snapshots_prints_nothing_about_them(home, github):
    rc, text = run_main(home, github, snapshots=lambda: "Snapshots for disk /:\n")
    assert "Time Machine" not in text


def test_snapshot_listing_failure_is_ignored(home, github):
    def boom():
        raise OSError("no tmutil")
    rc, text = run_main(home, github, snapshots=boom)
    assert rc == 0 and "Time Machine" not in text


def test_snapshots_shown_even_when_nothing_else_to_clean(tmp_path):
    rc, text = run_main(tmp_path, tmp_path / "github", snapshots=lambda: TMUTIL)
    assert "Nothing to clean" in text and "2 local Time Machine snapshots" in text


# ---- progress ----------------------------------------------------------------------------

class FakeProgress:
    def __init__(self):
        self.areas, self.ticks, self.finished = [], [], []

    def area(self, label):
        self.areas.append(label)

    def tick(self, files, nbytes):
        self.ticks.append((files, nbytes))

    def finish(self, text):
        self.finished.append(text)


def test_find_candidates_reports_each_area_it_measures(home, github, sysroot):
    prog = FakeProgress()
    find(home, github, progress=prog)
    for expected in ("~/Library/Caches/com.example.app", "~/.cache", DERIVED, "~/.Trash", RUNTIME):
        assert expected in prog.areas
    assert any("Cargo" in a for a in prog.areas)
    assert not any("Secret" in a or "Documents" in a for a in prog.areas)


def test_walker_progress_is_wired_to_the_callback(home, github, monkeypatch):
    seen = {}
    real = clean.Walker

    def spy(on_progress=None, every=2000):
        seen["cb"] = on_progress
        return real(on_progress=on_progress, every=every)
    monkeypatch.setattr(clean, "Walker", spy)
    prog = FakeProgress()
    find(home, github, progress=prog)
    assert seen["cb"] == prog.tick


def test_progress_starts_before_running_apps_are_listed(home, github):
    events = []

    class P(FakeProgress):
        def area(self, label):
            events.append(("area", label))

    def get_running():
        events.append(("running", None))
        return []
    clean.find_candidates(home, github, run=fake_run(), running=None, get_running=get_running,
                          have_tool=lambda n: True, progress=P(), root=home.parent / "sys")
    assert events[0][0] == "area" and "running apps" in events[0][1]
    assert events[1] == ("running", None)


def test_cargo_walk_feeds_the_progress_counter(home, github):
    prog = FakeProgress()
    find(home, github, progress=prog)
    assert prog.ticks          # the folder walk itself ticks; Walker alone would not (small tree)


def test_snapshot_listing_is_announced_before_the_measured_line(home, github):
    err = io.StringIO()
    run_main(home, github, snapshots=lambda: TMUTIL, progress_out=err)
    text = err.getvalue()
    assert "Time Machine" in text and text.index("Time Machine") < text.index("Measured")


def test_main_writes_progress_to_the_progress_stream_not_stdout(home, github):
    err = io.StringIO()
    rc, text = run_main(home, github, progress_out=err)
    assert "DerivedData" in err.getvalue()
    assert "DerivedData" in text and "Measured" not in text


def test_quiet_turns_progress_off(home, github):
    err = io.StringIO()
    run_main(home, github, "--quiet", progress_out=err)
    assert err.getvalue() == ""


# ---- display details ---------------------------------------------------------------------

def test_unreadable_report_only_folder_says_why_instead_of_vanishing(home):
    msgs = home / "Library" / "Messages"
    msgs.chmod(0o000)
    try:
        got = {c.label: c for c in clean.find_report_only(home)}
    finally:
        msgs.chmod(0o700)
    assert "Full Disk Access" in got["~/Library/Messages"].note


def test_small_tier_one_items_are_summarised(home, github, monkeypatch):
    monkeypatch.setattr(clean, "SMALL_BYTES", 35_000)
    rc, text = run_main(home, github)
    assert "~/Library/Caches/com.example.app" in text
    assert "Microsoft Edge" not in text and "Homebrew" not in text.split("SAFE WHEN")[0].replace(
        "[brew cleanup]", "")
    assert "smaller items" in text.split("SAFE WHEN")[0]


def test_apply_still_counts_the_summarised_items(home, github, monkeypatch):
    monkeypatch.setattr(clean, "SMALL_BYTES", 35_000)
    ask = router({"safe items": "n"})
    run_main(home, github, "--apply", ask=ask)
    total = len([c for c in find(home, github) if c.tier == 1])
    assert f"Clear all {total} safe items" in ask.questions[0]


def test_commands_are_shown_in_full_without_machine_paths(home, github):
    rc, text = run_main(home, github)
    assert "[xcrun simctl delete unavailable]" in text
    assert "[xcrun simctl erase all]" in text
    assert "[cargo clean]" in text and "--manifest-path" not in text


def test_log_records_the_full_command(home, github, tmp_path):
    log = tmp_path / "clean.log"
    run_main(home, github, "--apply", "--risky", log=log, remove=lambda p: None,
             ask=router({"safe items": "n", "'erase'": "erase"}))
    assert "ran xcrun simctl erase all" in log.read_text()
