import io
import os
from pathlib import Path

import pytest

from macdisk import clean
from conftest import write


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    lib = h / "Library"
    write(lib / "Caches" / "com.example.app" / "blob", 40_000)
    write(lib / "Caches" / "com.apple.Safari" / "blob", 90_000)       # Apple's: never offered
    write(lib / "Caches" / "Microsoft Edge" / "blob", 30_000)
    write(lib / "Caches" / "Homebrew" / "dl", 20_000)
    write(lib / "Developer" / "Xcode" / "DerivedData" / "App-abc" / "x", 70_000)
    write(lib / "Developer" / "Xcode" / "iOS DeviceSupport" / "17.0 (21A)" / "sym", 50_000)
    write(lib / "Developer" / "Xcode" / "iOS DeviceSupport" / "18.0 (22A)" / "sym", 60_000)
    write(h / ".cache" / "tool" / "x", 10_000)
    write(h / ".npm" / "_cacache" / "x", 15_000)
    write(h / "Documents" / "Secret Tax Return 2025.pdf", 99_000)     # never offered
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
    return g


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
    return clean.find_candidates(home, github, **kw)


def labels(cands):
    return {c.label for c in cands}


def test_offers_known_cache_and_generated_locations(home, github):
    got = labels(find(home, github))
    assert "~/Library/Caches/com.example.app" in got
    assert "~/Library/Developer/Xcode/DerivedData" in got
    assert "~/Library/Developer/Xcode/iOS DeviceSupport/17.0 (21A)" in got
    assert "~/.cache" in got


def test_never_offers_apple_caches_or_personal_files(home, github):
    got = " ".join(labels(find(home, github)))
    assert "com.apple" not in got
    assert "Documents" not in got and "Secret" not in got


def test_cargo_targets_found_only_with_cargo_toml_and_git_ignored(home, github):
    cargo = [c for c in find(home, github) if c.group == "Cargo build output"]
    assert {c.label for c in cargo} == {"~/github/rusty/target",
                                        "~/github/tauri-app/src-tauri/target"}
    sizes = {c.label: c.bytes for c in cargo}
    assert sizes["~/github/rusty/target"] >= 80_000


def test_cargo_search_is_scoped_to_github_folder(home, github, tmp_path):
    write(home / "elsewhere" / "Cargo.toml", 100)
    write(home / "elsewhere" / "target" / "x", 9_000)
    run = fake_run(ignored=("rusty", "tauri-app", "elsewhere"))
    got = labels(find(home, github, run=run))
    assert not any("elsewhere" in l for l in got)


def test_tool_managed_paths_use_the_tools_command(home, github):
    by_label = {c.label: c for c in find(home, github)}
    assert by_label["~/.npm"].command == ["npm", "cache", "clean", "--force"]
    assert by_label["~/Library/Caches/Homebrew"].command == ["brew", "cleanup"]
    assert by_label["~/Library/Caches/com.example.app"].command is None


def test_tool_path_falls_back_to_removal_when_tool_missing(home, github):
    cands = find(home, github, have_tool=lambda name: name != "npm")
    npm = next(c for c in cands if c.label == "~/.npm")
    assert npm.command is None and npm.path == home / ".npm"


def test_skips_cache_of_running_app(home, github):
    cands = find(home, github, running=["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"])
    assert "~/Library/Caches/Microsoft Edge" not in labels(cands)
    assert "~/Library/Caches/com.example.app" in labels(cands)


def test_sorted_largest_first_with_measured_sizes(home, github):
    cands = find(home, github)
    sizes = [c.bytes for c in cands]
    assert sizes == sorted(sizes, reverse=True)
    derived = next(c for c in cands if c.label.endswith("DerivedData"))
    assert derived.bytes >= 70_000


def test_dry_run_deletes_nothing_and_lists_candidates(home, github):
    out = io.StringIO()
    removed = []
    run = fake_run()
    rc = clean.main(["--home", str(home), "--github", str(github)], out=out,
                    remove=removed.append, run=run, running=[], have_tool=lambda n: True,
                    ask=lambda q: pytest.fail("dry run must not prompt"))
    assert rc == 0 and removed == []
    assert not [c for c in run.calls if c[0][0] in ("npm", "brew", "cargo")]
    text = out.getvalue()
    assert "DerivedData" in text and "Dry run" in text
    assert "Secret" not in text


def test_apply_only_removes_what_is_confirmed(home, github):
    out = io.StringIO()
    removed = []
    answers = iter(["y", "n", "q"])
    run = fake_run()
    clean.main(["--home", str(home), "--github", str(github), "--apply"], out=out,
               remove=removed.append, run=run, running=[], have_tool=lambda n: True,
               ask=lambda q: next(answers), log=None)
    first = clean.find_candidates(home, github, run=fake_run(), running=[],
                                  have_tool=lambda n: True)[0]
    acted = len(removed) + len([c for c in run.calls if c[0][0] != "git"])
    assert acted == 1 and "done: " + first.label in out.getvalue()


def test_apply_all_answer_confirms_the_rest(home, github):
    removed, run = [], fake_run()
    clean.main(["--home", str(home), "--github", str(github), "--apply"], out=io.StringIO(),
               remove=removed.append, run=run, running=[], have_tool=lambda n: True,
               ask=lambda q: "a", log=None)
    removed_names = {p.name for p in removed}
    assert {"DerivedData", "17.0 (21A)", "com.example.app", ".cache"} <= removed_names
    ran = [c[0] for c in run.calls]
    assert ["npm", "cache", "clean", "--force"] in ran
    assert ["brew", "cleanup"] in ran
    assert ["cargo", "clean", "--manifest-path", str(github / "rusty" / "Cargo.toml")] in ran
    assert (home / "Documents" / "Secret Tax Return 2025.pdf") not in removed


def test_apply_writes_a_log(home, github, tmp_path):
    log = tmp_path / "clean.log"
    clean.main(["--home", str(home), "--github", str(github), "--apply"], out=io.StringIO(),
               remove=lambda p: None, run=fake_run(), running=[], have_tool=lambda n: True,
               ask=lambda q: "a", log=log)
    text = log.read_text()
    assert "DerivedData" in text and "bytes" in text


def test_refuses_paths_outside_the_allowlist(home, github, tmp_path):
    for bad in (home, home / "Documents", home / "Library", tmp_path, Path("/"),
                home / "Library" / "Caches" / ".." / ".." / "Documents"):
        assert not clean.is_removable(bad, home, github)
    assert clean.is_removable(home / "Library" / "Caches" / "com.example.app", home, github)
    assert clean.is_removable(github / "rusty" / "target", home, github)
    assert not clean.is_removable(github / "rusty" / "src", home, github)


def test_refuses_symlinks(home, github, tmp_path):
    victim = tmp_path / "victim"
    write(victim / "keep", 10)
    link = home / "Library" / "Caches" / "link"
    link.symlink_to(victim)
    assert not clean.is_removable(link, home, github)
    assert link.name not in {c.path.name for c in find(home, github) if c.path}


def test_remove_tree_deletes_directory(tmp_path):
    d = tmp_path / "d"
    write(d / "a" / "b", 10)
    clean.remove_tree(d)
    assert not d.exists()


def test_refuses_to_run_as_root(home, github):
    out = io.StringIO()
    rc = clean.main(["--home", str(home), "--github", str(github)], out=out, euid=0,
                    run=fake_run(), running=[], have_tool=lambda n: True)
    assert rc != 0 and "your own user" in out.getvalue()


TMUTIL = ("Snapshots for disk /:\n"
          "com.apple.TimeMachine.2026-12-19-093000.local\n"
          "com.apple.TimeMachine.2026-12-18-210500.local\n")


def test_dry_run_lists_local_snapshots_with_delete_commands(home, github):
    out = io.StringIO()
    rc = clean.main(["--home", str(home), "--github", str(github)], out=out, run=fake_run(),
                    running=[], have_tool=lambda n: True, snapshots=lambda: TMUTIL)
    text = out.getvalue()
    assert rc == 0
    assert "2 local Time Machine snapshots" in text
    assert "sudo tmutil deletelocalsnapshots 2026-12-18-210500" in text
    assert "sudo tmutil deletelocalsnapshots 2026-12-19-093000" in text


def test_snapshots_are_never_deleted_by_the_script(home, github):
    run = fake_run()
    clean.main(["--home", str(home), "--github", str(github), "--apply"], out=io.StringIO(),
               remove=lambda p: None, run=run, running=[], have_tool=lambda n: True,
               ask=lambda q: "a", log=None, snapshots=lambda: TMUTIL)
    assert not [c for c in run.calls if "tmutil" in c[0] or "sudo" in c[0]]


def test_no_snapshots_prints_nothing_about_them(home, github):
    out = io.StringIO()
    clean.main(["--home", str(home), "--github", str(github)], out=out, run=fake_run(),
               running=[], have_tool=lambda n: True,
               snapshots=lambda: "Snapshots for disk /:\n")
    assert "Time Machine" not in out.getvalue()


def test_snapshot_listing_failure_is_ignored(home, github):
    def boom():
        raise OSError("no tmutil")
    out = io.StringIO()
    rc = clean.main(["--home", str(home), "--github", str(github)], out=out, run=fake_run(),
                    running=[], have_tool=lambda n: True, snapshots=boom)
    assert rc == 0 and "Time Machine" not in out.getvalue()


def test_snapshots_shown_even_when_nothing_else_to_clean(tmp_path):
    out = io.StringIO()
    clean.main(["--home", str(tmp_path), "--github", str(tmp_path / "github")], out=out,
               run=fake_run(), running=[], have_tool=lambda n: True, snapshots=lambda: TMUTIL)
    assert "Nothing to clean" in out.getvalue() and "2 local Time Machine snapshots" in out.getvalue()


class FakeProgress:
    def __init__(self):
        self.areas, self.ticks, self.finished = [], [], []

    def area(self, label):
        self.areas.append(label)

    def tick(self, files, nbytes):
        self.ticks.append((files, nbytes))

    def finish(self, text):
        self.finished.append(text)


def test_find_candidates_reports_each_area_it_measures(home, github):
    prog = FakeProgress()
    find(home, github, progress=prog)
    assert "~/Library/Caches/com.example.app" in prog.areas
    assert "~/.cache" in prog.areas
    assert "~/Library/Developer/Xcode/DerivedData" in prog.areas
    assert any("Cargo" in a or "target" in a for a in prog.areas)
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


def test_main_writes_progress_to_the_progress_stream_not_stdout(home, github):
    out, err = io.StringIO(), io.StringIO()
    clean.main(["--home", str(home), "--github", str(github)], out=out, run=fake_run(),
               running=[], have_tool=lambda n: True, snapshots=lambda: "", progress_out=err)
    assert "DerivedData" in err.getvalue()
    assert "DerivedData" in out.getvalue()          # the table
    assert "Measured" not in out.getvalue()


def test_quiet_turns_progress_off(home, github):
    err = io.StringIO()
    clean.main(["--home", str(home), "--github", str(github), "--quiet"], out=io.StringIO(),
               run=fake_run(), running=[], have_tool=lambda n: True, snapshots=lambda: "",
               progress_out=err)
    assert err.getvalue() == ""
