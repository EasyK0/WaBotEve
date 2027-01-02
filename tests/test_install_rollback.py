"""scripts/vps/install.sh: update rollback, SIGHUP, restarts, token, CI.

The swap and finish() are cut out of install.sh and run in bash on temporary folders, with
systemctl as a shell function that only records its calls. Nothing else of the script runs.
"""

import contextlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "scripts" / "vps" / "install.sh"
TEXT = INSTALL.read_text(encoding="utf-8")


def heredoc(start: str, end: str) -> str:
    match = re.search(re.escape(start) + r"\n(.*?)\n" + end + r"\n", TEXT, re.S)
    assert match, start
    return match.group(1)


BOT = heredoc("cat > /etc/systemd/system/wabot.service <<'UNIT'", "UNIT")
CLI = heredoc("cat > /usr/local/bin/wabot-cli <<'CLI'", "CLI")
WRITER = heredoc('python3 - "$TMP/credentials.json" "$ETC/wabot.env" <<\'PY\'', "PY")


def piece(start: str, end: str) -> str:
    begin = TEXT.index(start)
    stop = TEXT.index(end, begin) + len(end)
    return TEXT[begin:stop]


# finish() and the traps; the start-up recovery of a cut-off swap; the stop and the swap.
FINISH = piece('TMP=""\n', "trap 'exit 143' TERM\n")
RECOVER = piece("\nfor part in app venv; do\n", "\ndone\n")  # the one at column 0
SWAP = piece("UPDATE=0\n", "SWAPPED=1\ntrap 'exit 129' HUP\n")
COMMIT = 'COMMITTED=1\nrm -rf "$APP/app.old" "$APP/venv.old" "$APP/db.old"\n'


def bash() -> str | None:
    if sys.platform == "win32":
        # Git Bash; System32\bash.exe would be WSL.
        git = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
        return str(git) if git.exists() else None
    return shutil.which("bash")


FAKE = """
systemctl() {
  echo "$*" >> "$LOG"
  if [ "$1" = show ]; then
    for pair in $STATES; do
      [ "${pair%%=*}" = "$5" ] && { echo "${pair#*=}"; return 0; }
    done
    echo inactive
  fi
  if [ "$1 $2" = "stop wabot" ] && [ -n "${HUP_ON_STOP:-}" ]; then kill -HUP $$; fi
  return 0
}
"""


@pytest.fixture
def sim(tmp_path):
    shell = bash()
    if shell is None:
        pytest.skip("no bash")

    def run(
        tail: str,
        states: str = "wabot=active wabot-panel=active",
        head: str = "",
        env: dict | None = None,
    ):
        app = tmp_path / "opt"
        log = tmp_path / "log"
        script = tmp_path / "sim.sh"
        script.write_text(
            "set -euo pipefail\n"
            f"DATA='{(tmp_path / 'data').as_posix()}'\nAPP='{app.as_posix()}'\nLOG='{log.as_posix()}'\nSTATES='{states}'\n"
            + FAKE
            + head
            + FINISH
            + RECOVER
            + SWAP
            + tail,
            encoding="utf-8",
            newline="\n",
        )
        result = subprocess.run(
            [shell, script.as_posix()],
            capture_output=True,
            timeout=60,
            check=False,
            env=dict(os.environ, **(env or {})),
        )
        calls = log.read_text().splitlines() if log.exists() else []
        return result, calls, app

    def layout(old=True):
        app = tmp_path / "opt"
        for part in ("app", "venv"):
            if old:
                (app / part).mkdir(parents=True)
                (app / part / "v").write_text("old")
            (app / f"{part}.new").mkdir(parents=True, exist_ok=True)
            (app / f"{part}.new" / "v").write_text("new")
        return app

    run.layout = layout
    return run


def version(app: Path) -> dict:
    return {
        name: (app / name / "v").read_text() if (app / name / "v").exists() else None
        for name in sorted(os.listdir(app))
    }


def starts(calls):
    return [c for c in calls if c.startswith("start ")]


def test_a_failure_after_the_swap_puts_the_old_code_back(sim):
    # wabot-cli check (or anything later) fails after the swap.
    sim.layout()
    result, calls, app = sim("false\n")
    assert result.returncode == 1
    assert version(app) == {"app": "old", "venv": "old"}
    assert starts(calls) == ["start wabot-panel", "start wabot"]


def test_rollback_does_not_depend_on_what_was_running(sim):
    # The old code comes back also when no service had been running.
    sim.layout()
    result, calls, app = sim("false\n", states="")
    assert version(app) == {"app": "old", "venv": "old"}
    assert starts(calls) == []


def test_a_successful_update_keeps_the_new_code_and_removes_the_old(sim):
    sim.layout()
    result, calls, app = sim(COMMIT + "exit 0\n")
    assert result.returncode == 0, result.stderr
    assert version(app) == {"app": "new", "venv": "new"}
    assert starts(calls) == []


@pytest.mark.parametrize("commit", [False, True])
@pytest.mark.parametrize("newer", [False, True])
def test_a_rollback_puts_a_newer_panel_database_back(sim, tmp_path, newer, commit):
    # The new code has already moved the database to its version, which the previous
    # code refuses. In the same version what was written since then stays.
    sim.layout()
    file = tmp_path / "data" / "panel" / "panel.sqlite3"
    file.parent.mkdir(parents=True)

    def write(version, text):
        with contextlib.closing(sqlite3.connect(file)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS t (x)")
            db.execute("INSERT INTO t VALUES (?)", (text,))
            db.execute(f"PRAGMA user_version = {version}")

    write(3, "before")
    after = tmp_path / "after.sqlite3"
    shutil.copy(file, after)
    file, real = after, file
    write(4 if newer else 3, "since then")
    swap_in = f"cp '{after.as_posix()}' '{real.as_posix()}'\n"  # what the new code did
    result, calls, app = sim(swap_in + (COMMIT + "exit 0\n" if commit else "false\n"))
    assert set(version(app)) == {"app", "venv"}  # no copy is left over
    with contextlib.closing(sqlite3.connect(real)) as db:
        rows = [row[0] for row in db.execute("SELECT x FROM t")]
    assert rows == (["before"] if newer and not commit else ["before", "since then"])


def test_a_failure_after_the_commit_changes_nothing(sim):
    sim.layout()
    result, calls, app = sim(COMMIT + "false\n")
    assert result.returncode == 1
    assert version(app) == {"app": "new", "venv": "new"}
    assert starts(calls) == []


def test_sighup_after_the_swap_rolls_back_and_starts_again(sim):
    # A dropped SSH connection ends with an error and everything is started again.
    sim.layout()
    result, calls, app = sim("kill -HUP $$\nsleep 1\n" + COMMIT)
    assert result.returncode == 129
    assert version(app) == {"app": "old", "venv": "old"}
    assert starts(calls) == ["start wabot-panel", "start wabot"]


def test_sighup_during_the_stop_does_not_cut_the_swap_short(sim):
    # HUP is ignored from the stop to the end of the swap.
    sim.layout()
    result, calls, app = sim(COMMIT + "exit 0\n", env={"HUP_ON_STOP": "1"})
    assert result.returncode == 0, result.stderr
    assert version(app) == {"app": "new", "venv": "new"}


def test_finish_works_with_a_dead_terminal(sim):
    # echo to a closed terminal fails: with set -e it must not end finish() before systemctl.
    sim.layout()
    result, calls, app = sim("exec 1>&- 2>&-\nfalse\n")
    assert result.returncode == 1
    assert version(app) == {"app": "old", "venv": "old"}
    assert starts(calls) == ["start wabot-panel", "start wabot"]


def test_a_crash_looping_bot_is_stopped_and_started_again(sim):
    # "activating" (auto-restart) counts as running; every unit is stopped.
    sim.layout()
    result, calls, app = sim("false\n", states="wabot=activating wabot-panel=inactive")
    stops = [c for c in calls if c.startswith("stop ")][:3]  # finish() stops again later
    assert stops == ["stop wabot-panel", "stop wabot-control.path", "stop wabot"]
    assert starts(calls) == ["start wabot"]


@pytest.mark.parametrize(
    ("states", "flag"),
    [("wabot-panel=active", "bot=0"), ("wabot=activating", "bot=1"), ("wabot=active", "bot=1")],
)
def test_bot_was_running_is_recorded_for_the_update(sim, states, flag):
    sim.layout()
    _, calls, _ = sim('echo "bot=$BOT_WAS_RUNNING" >> "$LOG"\n' + COMMIT, states=states)
    assert flag in calls


def test_a_swap_cut_off_halfway_is_put_back(sim):
    # app moved to app.old, then the next mv fails (app.new missing).
    app = sim.layout()
    shutil.rmtree(app / "app.new")
    result, calls, app = sim(COMMIT)
    assert result.returncode != 0
    assert version(app)["app"] == "old"
    assert not (app / "app.old").exists()
    assert starts(calls) == ["start wabot-panel", "start wabot"]


def test_start_brings_back_app_old_when_app_is_missing(sim):
    # A run killed (SIGKILL, power) between the two mv leaves only app.old.
    app = sim.layout()
    (app / "app").rename(app / "app.old")
    result, calls, app = sim(COMMIT)
    # RECOVER runs before the swap: app.old became app again, then was swapped normally.
    assert result.returncode == 0, result.stderr
    assert version(app) == {"app": "new", "venv": "new"}
    assert TEXT.index(RECOVER) < TEXT.index('rm -rf "$APP/unpack" "$APP/app.new"')


def test_old_code_is_removed_only_after_the_bot_was_started():
    # No rm of app.old right after the swap.
    removal = TEXT.index('rm -rf "$APP/app.old" "$APP/venv.old" "$APP/db.old"\n')
    assert removal > TEXT.index("    systemctl start wabot\n")
    assert removal > TEXT.index("wabot-cli check\n")
    assert TEXT.index("    COMMITTED=1\n") > TEXT.index("wabot-cli check\n")
    assert "trap 'exit 129' HUP" in FINISH
    assert "set +e" in FINISH and "trap '' HUP INT TERM PIPE" in FINISH
    assert re.search(r"^\s+echo ", FINISH, re.M) is None  # only say(), never a bare echo


def test_bot_restarts_every_minute_without_a_start_limit():
    lines = BOT.splitlines()
    assert "RestartSec=60" in lines and "Restart=always" in lines
    assert "StartLimitIntervalSec=0" in lines
    assert "StartLimitBurst=10" not in lines


def test_update_keeps_a_stopped_bot_stopped():
    tail = TEXT[TEXT.index("answer=y\n") :]
    assert 'elif [ "$UPDATE" = 1 ] && [ "$BOT_WAS_RUNNING" != 1 ]; then' in tail
    assert "  answer=keep\n" in tail
    keep = tail[tail.index("  keep)") : tail.index(";;", tail.index("  keep)"))]
    assert "systemctl start" not in keep.replace(
        "Start it with: wabot-cli sync && systemctl start", ""
    )
    assert TEXT.index("UPDATE=0") < TEXT.index("cat > /etc/systemd/system/wabot.service")


@pytest.mark.parametrize(
    ("token", "ok"),
    [
        ("MTIz.abc-DEF_9.xyz", True),
        ("abc\nLOG_LEVEL=DEBUG", False),
        ("$(touch /tmp/x)", False),
        ("a b", False),
        ("tok'en", False),
        ("", False),
    ],
)
def test_token_writer_refuses_anything_but_token_characters(tmp_path, token, ok):
    credentials = tmp_path / "credentials.json"
    credentials.write_text(json.dumps({"discord_token": token}), encoding="utf-8")
    env = tmp_path / "wabot.env"
    result = subprocess.run(
        [sys.executable, "-I", "-", str(credentials), str(env)],
        input=WRITER.encode(),
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert (result.returncode == 0) is ok, result.stderr
    if ok:
        assert env.read_text(encoding="utf-8") == f"DISCORD_TOKEN={token}\n"
    else:
        assert not env.exists()
        assert token.encode() not in result.stderr or not token


@pytest.mark.parametrize(
    ("typed", "in_package", "on_server", "expected"),
    [
        ("bad token\n\nMTIz.abc-DEF_9.xyz\n", None, False, "MTIz.abc-DEF_9.xyz"),
        ("", None, False, "stopped"),
        ("", "old.package_token.x", False, "old.package_token.x"),
        ("", None, True, "no question"),
    ],
)
def test_install_asks_for_a_token_only_when_there_is_none(
    tmp_path, typed, in_package, on_server, expected
):
    shell = bash()
    if shell is None:
        pytest.skip("no bash")
    credentials = tmp_path / "credentials.json"
    if in_package:
        credentials.write_text(json.dumps({"discord_token": in_package}), encoding="utf-8")
    if on_server:
        (tmp_path / "wabot.env").write_text("DISCORD_TOKEN=kept\n", encoding="utf-8")
    ask = piece('  if [ ! -f "$TMP/credentials.json" ] && [ ! -f', "    unset token\n  fi\n")
    result = subprocess.run(
        [shell, "-c", f'set -euo pipefail\nTMP="{tmp_path.as_posix()}" ETC="$TMP"\n{ask}'],
        input=typed.encode(),
        capture_output=True,
        timeout=30,
        check=False,
    )
    if expected == "stopped":
        assert result.returncode == 1 and not credentials.exists()
    elif expected == "no question":
        assert result.returncode == 0 and not credentials.exists()
    else:
        assert result.returncode == 0, result.stderr
        assert json.loads(credentials.read_text(encoding="utf-8"))["discord_token"] == expected
    assert b"MTIz" not in result.stdout + result.stderr


def test_cli_reads_wabot_env_as_data(tmp_path):
    # No `. /etc/wabot/wabot.env` as root.
    assert ". /etc/wabot/wabot.env" not in CLI and "set -a" not in CLI
    shell = bash()
    if shell is None:
        pytest.skip("no bash")
    end = "done < /etc/wabot/wabot.env\nfi\n"
    block = CLI[CLI.index('cr="$(printf') : CLI.index(end) + len(end)]
    envfile = tmp_path / "wabot.env"
    marker = tmp_path / "pwned"
    envfile.write_bytes(
        (
            "DISCORD_TOKEN=abc.def-1_2\r\n"
            f'OFFSITE_BACKUP_DIR="/srv/off site"\n'
            f"LOG_LEVEL=$(touch {marker.as_posix()})\n"
            f"PATH=/nowhere\n"
            f"touch {marker.as_posix()}\n"
            "BACKUP_DIR='/b'"
        ).encode()
    )
    script = block.replace("/etc/wabot/wabot.env", envfile.as_posix()) + (
        'printf "%s|" "$DISCORD_TOKEN" "$OFFSITE_BACKUP_DIR" "$LOG_LEVEL" "$BACKUP_DIR" "$PATH"\n'
    )
    result = subprocess.run(
        [shell, "-c", "set -euo pipefail\n" + script],
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    fields = result.stdout.decode().split("|")
    assert fields[:4] == ["abc.def-1_2", "/srv/off site", f"$(touch {marker.as_posix()})", "/b"]
    assert fields[4] != "/nowhere"
    assert not marker.exists()


def test_workflows_pin_actions_and_drop_the_release_credentials():
    workflows = ROOT / ".github" / "workflows"
    for name in ("ci.yml", "release.yml"):
        text = (workflows / name).read_text(encoding="utf-8")
        uses = re.findall(r"uses:\s*(\S+)", text)
        assert uses
        assert all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u) for u in uses), uses
        assert "persist-credentials: false" in text
