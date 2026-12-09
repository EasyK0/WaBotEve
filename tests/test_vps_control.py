"""The root helper that turns a panel request into systemctl (audit 3, H1; audit 4, D-6).

The helper is taken out of scripts/vps/install.sh, pointed at temporary folders and run with a
fake systemctl that only records what it was asked. It needs a POSIX bash with coreutils.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

INSTALL = Path(__file__).resolve().parents[1] / "scripts" / "vps" / "install.sh"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="needs a POSIX bash with coreutils",
)


def helper_source() -> str:
    text = INSTALL.read_text(encoding="utf-8")
    match = re.search(r"cat > /usr/local/sbin/wabot-control <<'CTL'\n(.*?)\nCTL\n", text, re.S)
    assert match, "the helper is not in install.sh"
    return match.group(1)


@pytest.fixture
def run(tmp_path):
    panel = tmp_path / "lib" / "wabot" / "panel"
    private = tmp_path / "lib" / "wabot-control"
    panel.mkdir(parents=True)
    private.mkdir(mode=0o700)
    fake = tmp_path / "bin"
    fake.mkdir()
    calls = tmp_path / "calls"
    (fake / "systemctl").write_text(f'#!/bin/sh\necho "$@" >> {calls}\n')
    (fake / "systemctl").chmod(0o755)
    script = tmp_path / "wabot-control"
    source = helper_source().replace("/var/lib/wabot/panel", str(panel))
    source = source.replace("/var/lib/wabot-control", str(private))
    script.write_text(source)
    script.chmod(0o755)
    env = dict(os.environ, PATH=f"{fake}:{os.environ.get('PATH', '')}")

    def go():
        subprocess.run(["bash", str(script)], env=env, timeout=30, check=False)
        return calls.read_text().split("\n")[:-1] if calls.exists() else []

    go.panel, go.private, go.root = panel, private, tmp_path
    return go


RESTART = ["reset-failed wabot.service", "restart wabot.service"]


def test_a_plain_request_runs_once(run):
    (run.panel / "request").write_text("restart\n")
    assert run() == RESTART
    assert not (run.panel / "request").exists()
    assert list(run.private.iterdir()) == []  # nothing is moved out any more (audit 4, D-6)
    assert run() == RESTART  # nothing new: no request


def test_stop_does_not_clear_the_start_limit(run):
    (run.panel / "request").write_text("stop\n")
    assert run() == ["stop wabot.service"]


def test_only_the_first_64_bytes_are_read(run):
    (run.panel / "request").write_text("x" * 64 + "start\n")
    assert run() == []  # "start" lies past the limit
    assert not (run.panel / "request").exists()


def test_unknown_words_do_nothing(run):
    (run.panel / "request").write_text("reboot; rm -rf /\n")
    assert run() == []
    assert not (run.panel / "request").exists()


def test_a_symlinked_request_is_never_followed(run):
    secret = run.root / "secret"
    secret.write_text("restart\n")
    (run.panel / "request").symlink_to(secret)
    assert run() == []
    assert secret.read_text() == "restart\n"  # neither moved, read nor removed
    assert not os.path.lexists(run.panel / "request")


def test_a_planted_taking_name_cannot_redirect_the_move(run):
    target = run.root / "elsewhere"
    target.mkdir()
    # The old helper moved into request.taking: a symlink there to a folder moved the request
    # into that folder as root. The new one never uses a name in the panel folder.
    (run.panel / "request.taking").symlink_to(target)
    (run.panel / "request").write_text("stop\n")
    assert run() == ["stop wabot.service"]
    assert list(target.iterdir()) == []
    assert os.path.islink(run.panel / "request.taking")  # left alone, never used


def test_the_helper_no_longer_moves_the_request():
    # mv across the service's bind mounts copied the request, a planted folder too, as root.
    source = helper_source()
    assert "mv " not in source
    assert "iflag=nofollow,nonblock" in source and "bs=64 count=1" in source


def test_a_symlinked_panel_folder_is_refused(run, tmp_path):
    real = tmp_path / "other"
    real.mkdir()
    (real / "request").write_text("start\n")
    shutil.rmtree(run.panel)
    run.panel.symlink_to(real)
    assert run() == []
    assert (real / "request").read_text() == "start\n"


def test_a_folder_or_fifo_request_is_removed_unread(run):
    (run.panel / "request").mkdir()
    (run.panel / "request" / "x").write_text("start")
    outside = run.root / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    (run.panel / "request" / "link").symlink_to(outside)
    assert run() == []
    assert not (run.panel / "request").exists()
    assert (outside / "keep").read_text() == "keep"  # rm -r did not follow the symlink
    os.mkfifo(run.panel / "request")
    assert run() == []  # a FIFO is not read (it would block)
    assert not os.path.lexists(run.panel / "request")
