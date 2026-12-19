import os
import stat
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "run-report.sh"


def stub(path, body):
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def run_script(tmp_path, *args, cwd=None):
    """Run the script with fake sudo/python3 that record how they were called."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "log"
    stub(bindir / "sudo", f'echo "sudo $@" > "{log}"; pwd >> "{log}"\n')
    stub(bindir / "python3", "exit 0\n")
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin"}
    result = subprocess.run(["/bin/bash", str(SCRIPT), *args], env=env,
                            cwd=cwd or tmp_path, capture_output=True, text=True)
    return result, log


def test_script_is_executable():
    assert SCRIPT.stat().st_mode & stat.S_IEXEC


def test_runs_profiler_under_sudo_with_read_settings(tmp_path):
    result, log = run_script(tmp_path)
    assert result.returncode == 0, result.stderr
    first, _ = log.read_text().splitlines()
    assert first == f"sudo {tmp_path}/bin/python3 -m macdisk --read-settings"


def test_runs_from_repo_folder_whatever_the_cwd(tmp_path):
    result, log = run_script(tmp_path)
    assert log.read_text().splitlines()[1] == str(SCRIPT.parent)


def test_extra_arguments_are_passed_through(tmp_path):
    result, log = run_script(tmp_path, "--by-origin", "--quiet")
    assert log.read_text().splitlines()[0].endswith("--read-settings --by-origin --quiet")


def test_memory_flag_drops_read_settings(tmp_path):
    result, log = run_script(tmp_path, "--memory", "--duration", "60")
    line = log.read_text().splitlines()[0]
    assert "--read-settings" not in line
    assert line.endswith("-m macdisk --memory --duration 60")


def test_stops_with_message_when_python3_missing(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub(bindir / "sudo", "exit 0\n")
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin"}
    # /usr/bin/python3 may exist on the host, so hide it by using an empty PATH + bash builtin
    env["PATH"] = str(bindir)
    result = subprocess.run(["/bin/bash", str(SCRIPT)], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert "python3" in result.stderr


CLEAN = SCRIPT.parent / "clean.sh"


def test_clean_script_runs_cleanup_as_user_without_sudo(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "log"
    stub(bindir / "sudo", f'echo sudo >> "{log}"\n')
    stub(bindir / "python3", f'echo "python3 $@" > "{log}"; pwd >> "{log}"\n')
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin"}
    result = subprocess.run(["/bin/bash", str(CLEAN), "--apply"], env=env, cwd=tmp_path,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert CLEAN.stat().st_mode & stat.S_IEXEC
    lines = log.read_text().splitlines()
    assert lines[0] == "python3 -m macdisk.clean --apply"
    assert lines[1] == str(CLEAN.parent) and "sudo" not in lines
