"""scripts/vps/install.sh, checked as text (audit 4, D-1/D-2/D-4/D-5/D-7).

The script is never run here: it changes the system. Only `bash -n` checks its syntax, and
that of the two scripts it writes (wabot-cli and wabot-control), when a bash is at hand.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

INSTALL = Path(__file__).resolve().parents[1] / "scripts" / "vps" / "install.sh"
TEXT = INSTALL.read_text(encoding="utf-8")


def heredoc(start: str, end: str) -> str:
    match = re.search(re.escape(start) + r"\n(.*?)\n" + end + r"\n", TEXT, re.S)
    assert match, start
    return match.group(1)


BOT = heredoc("cat > /etc/systemd/system/wabot.service <<'UNIT'", "UNIT")
PANEL = heredoc("cat > /etc/systemd/system/wabot-panel.service <<UNIT", "UNIT")
CLI = heredoc("cat > /usr/local/bin/wabot-cli <<'CLI'", "CLI")
CTL = heredoc("cat > /usr/local/sbin/wabot-control <<'CTL'", "CTL")
# The stop before the swap (finish() has its own stop for a rollback, earlier in the file).
SWAP_STOP = '      systemctl stop "$unit"\n'


def bash() -> str | None:
    if sys.platform == "win32":
        # Git Bash; System32\bash.exe would be WSL.
        git = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
        return str(git) if git.exists() else None
    return shutil.which("bash")


@pytest.mark.parametrize("name", ["install.sh", "wabot-cli", "wabot-control"])
def test_bash_syntax(name):
    shell = bash()
    if shell is None:
        pytest.skip("no bash")
    source = {"install.sh": TEXT, "wabot-cli": CLI, "wabot-control": CTL}[name]
    # -n only reads the script: nothing in it runs.
    result = subprocess.run(
        [shell, "-n"], input=source.encode(), capture_output=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def test_python_never_puts_the_writable_working_folder_on_sys_path():
    # D-1: WorkingDirectory=/var/lib/wabot belongs to the wabot user; `python -m` would
    # import a planted package from there.
    for text in (BOT, PANEL, CLI):
        runs = re.findall(r"/opt/wabot/venv/bin/python[^\n]*", text)
        assert runs
        assert all(" -P -m " in run for run in runs), runs
    for text in (BOT, PANEL):
        assert "Environment=PYTHONSAFEPATH=1" in text
    # -P needs 3.11: checked before anything is stopped.
    assert "sys.version_info < (3, 11)" in TEXT
    assert TEXT.index("sys.version_info < (3, 11)") < TEXT.index(SWAP_STOP)


def test_cli_never_hands_roots_terminal_to_the_wabot_user():
    # D-2: TIOCSTI from the wabot process into root's terminal.
    assert "runuser --pty -u wabot" in CLI
    assert "setsid --wait runuser -u wabot" in CLI
    calls = [line for line in CLI.splitlines() if "/opt/wabot/venv/bin/python" in line]
    assert calls and all("as_wabot " in line for line in calls)
    assert "| grep" not in CLI  # pipefail + grep -q could end runuser --help with SIGPIPE


def test_update_prepares_everything_before_stopping_and_recovers_on_failure():
    # D-4
    stop = TEXT.index(SWAP_STOP)
    for step in (
        'python3 -m venv "$APP/venv.new"',
        '-m pip install -q --disable-pip-version-check -r "$APP/app.new/requirements.txt"',
        '-m pip install -q --disable-pip-version-check --no-deps "$APP/app.new"',
    ):
        assert TEXT.index(step) < stop, step
    assert 'rm -rf "$APP/app"\n' not in TEXT[:stop]
    assert "trap finish EXIT" in TEXT and TEXT.index("trap finish EXIT") < stop
    assert 'for unit in $RUNNING; do systemctl start "$unit"' in TEXT
    assert 'mv "$APP/$part.old" "$APP/$part"' in TEXT  # app and venv (audit 5, 5D-2)
    # Only one EXIT trap: a later one would replace finish().
    assert TEXT.count("' EXIT") == 0 and TEXT.count(" EXIT\n") == 2
    assert re.search(r"wabot-cli sync \|\| echo", TEXT)
    assert "venv/bin/pip" not in TEXT  # bin/pip keeps the path of the renamed venv.new


def test_tailscale_mode_binds_the_tailscale_address():
    # D-5
    branch = TEXT[TEXT.index('if [ -n "$DOMAIN" ]; then\n  PANEL_LISTEN') :]
    branch = branch[: branch.index("\nfi\n")]
    assert 'PANEL_LISTEN="--host 127.0.0.1 --port $PANEL_PORT"' in branch
    assert 'address="$(tailscale ip -4' in branch
    assert 'PANEL_LISTEN="--host $address --port $PANEL_PORT"' in branch
    assert '*[!0-9.]*)' in branch  # only digits and dots go into the unit file
    assert "Warning: no Tailscale address found" in branch
    assert "tailscaled.service" in PANEL


HARDENING = (
    "NoNewPrivileges=yes",
    "ProtectKernelTunables=yes",
    "ProtectKernelModules=yes",
    "ProtectKernelLogs=yes",
    "ProtectControlGroups=yes",
    "ProtectClock=yes",
    "ProtectHostname=yes",
    "RestrictNamespaces=yes",
    "RestrictRealtime=yes",
    "RestrictSUIDSGID=yes",
    "LockPersonality=yes",
    "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK",
    "SystemCallArchitectures=native",
    "SystemCallFilter=@system-service",
    "SystemCallErrorNumber=EPERM",
    "UMask=0077",
)


@pytest.mark.parametrize("text", [BOT, PANEL], ids=["wabot", "wabot-panel"])
def test_services_are_hardened(text):
    # D-7
    lines = set(text.splitlines())
    for directive in HARDENING:
        assert directive in lines, directive
    # These would break cffi/cryptography or `systemctl show` in the panel.
    for directive in ("MemoryDenyWriteExecute", "ProtectProc", "PrivateUsers"):
        assert directive not in text


def test_the_bot_keeps_retrying_and_a_start_clears_a_failed_state():
    # Audit 5 (5D-3): no start limit any more, a restart once a minute instead.
    unit_part = BOT[: BOT.index("[Service]")]
    assert "StartLimitIntervalSec=0" in unit_part and "StartLimitBurst" not in unit_part
    assert "RestartSec=60" in BOT.splitlines()
    assert "systemctl reset-failed wabot.service" in CTL
    assert TEXT.index("systemctl reset-failed wabot ") < TEXT.index("    systemctl start wabot\n")


def test_the_control_helper_reads_in_place_without_following_links():
    # D-6
    assert "mv " not in CTL
    assert 'dd if="$request" iflag=nofollow,nonblock bs=64 count=1' in CTL
    assert '[ -f "$request" ] && [ ! -L "$request" ]' in CTL


def test_the_key_of_the_eve_logins_is_made_once_and_not_backed_up():
    # 2.13.0: the backup has the encrypted logins, so the key must not be next to them.
    assert 'if [ ! -s "$ETC/esi.key" ]; then' in TEXT
    assert 'chown root:wabot "$ETC/esi.key"\nchmod 640 "$ETC/esi.key"\n' in TEXT
    assert "Environment=PANEL_ESI_KEY_PATH=/etc/wabot/esi.key" in PANEL.splitlines()
    backup = heredoc("cat > /usr/local/sbin/wabot-fullbackup <<'FULL'", "FULL")
    assert "--exclude=etc/wabot/esi.key" in backup
