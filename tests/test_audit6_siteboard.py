"""Audit 6 (6D-1..6D-7): the site board (take-back spam, answering in time) and the VPS
installer (Caddy left on, unpinned build backend, domain check, Caddy failure, no terminal).

install.sh is never run: its text is checked, and a few small pieces are cut out and run in
bash on temporary files with systemctl as a shell function that only records its calls.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from tests.test_site_board import (  # noqa: F401
    GUILD,
    board,
    interaction,
    repository,
    web_channel,
)
from wabot.site_board import UNDO_LIMIT_SECONDS

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / "scripts" / "vps" / "install.sh").read_text(encoding="utf-8")
SWAP_STOP = '      systemctl stop "$unit"\n'


def piece(start: str, end: str) -> str:
    begin = TEXT.index(start)
    return TEXT[begin : TEXT.index(end, begin) + len(end)]


def bash() -> str | None:
    if sys.platform == "win32":
        return None
    return shutil.which("bash")


# 6D-1: report -> Release (take back) -> report pinged the role again and again ----------


async def test_take_back_works_once_then_waits_so_a_role_cannot_be_spammed(board, repository):  # noqa: F811
    channel = web_channel()
    board.client.get_channel.return_value = channel
    pings = 0
    for _ in range(2):
        first = interaction(user=1, name="Finder")
        await board.button(first, "find", "kino")
        if first.response.send_message.call_args.kwargs.get("content") == "<@&441>":
            pings += 1
        site_id = str((await repository.active_board_sites(GUILD))[0].id)
        release = interaction(user=1, name="Finder")
        await board.button(release, "release", site_id)
    # The first take-back (a misclick) works; the second one in the window does not.
    assert pings == 2
    assert "already took a report back" in release.response.send_message.call_args.args[0]
    assert len(await repository.active_board_sites(GUILD)) == 1
    again = interaction(user=1, name="Finder")
    await board.button(again, "find", "kino")
    assert "nobody was pinged again" in again.response.send_message.call_args.args[0]
    # Another pilot is not held back by it, and a moderator never is.
    moderator = interaction(user=3, name="Mod", moderator=True)
    await board.button(moderator, "release", site_id)
    assert "Taken back" in moderator.response.send_message.call_args.args[0]


async def test_take_back_limit_also_on_the_web_and_ends_after_the_window(board, repository):  # noqa: F811
    board.client.get_channel.return_value = web_channel()
    finder = SimpleNamespace(id=1, display_name="Finder")
    other = SimpleNamespace(id=2, display_name="Other")

    async def report_and_take_back(member, system):
        await board.web_action(GUILD, member, {"action": "report", "system": system})
        site = (await repository.active_board_sites(GUILD))[-1]
        return await board.web_action(GUILD, member, {"action": "release", "site_id": site.id})

    assert (await report_and_take_back(finder, "kino"))[0]
    ok, text = await report_and_take_back(finder, "niarja")
    assert not ok and "already took a report back" in text
    site = (await repository.active_board_sites(GUILD))[-1]
    assert (await board.web_action(GUILD, finder, {"action": "gone", "site_id": site.id}))[0]
    assert (await report_and_take_back(other, "archee"))[0]
    board.test_clock[0] += UNDO_LIMIT_SECONDS + 1
    assert (await report_and_take_back(finder, "kino"))[0]


# 6D-2: Discord wants an answer within 3 seconds; notices and deletes came first ----------


async def test_bugged_yes_is_answered_before_the_slow_discord_calls(board, repository):  # noqa: F811
    channel = web_channel()
    board.client.get_channel.return_value = channel
    order = []
    channel.ping.delete = AsyncMock(side_effect=lambda: order.append("delete"))
    board.sender.post_message = AsyncMock(side_effect=lambda *a, **k: order.append("notice"))
    await board.button(interaction(user=1, name="Finder"), "find", "kino")
    site = (await repository.active_board_sites(GUILD))[0]
    board.trusted = lambda user_id: user_id == "9"  # Trusted+ only since ef50eb1
    yes = interaction(user=9, name="Scout")
    yes.response.edit_message = AsyncMock(side_effect=lambda **k: order.append("answer"))
    await board.bugged(yes, site.id)
    assert order == ["answer", "delete", "notice"]


async def test_bugged_still_closes_and_tells_when_the_answer_fails(board, repository):  # noqa: F811
    board.client.get_channel.return_value = web_channel()
    seen = []
    board.on_bug = lambda site, name: seen.append(name)
    await board.button(interaction(user=1, name="Finder"), "find", "kino")
    site = (await repository.active_board_sites(GUILD))[0]
    board.trusted = lambda user_id: user_id == "9"  # Trusted+ only since ef50eb1
    late = interaction(user=9, name="Scout")
    late.response.edit_message.side_effect = discord.NotFound(
        SimpleNamespace(status=404, reason="x"), "Unknown interaction"
    )
    await board.bugged(late, site.id)  # no exception out of the button callback
    assert await repository.active_board_sites(GUILD) == []
    board.sender.post_message.assert_awaited()
    assert seen == ["Scout"]


async def test_take_back_on_discord_is_answered_before_the_ping_goes(board, repository):  # noqa: F811
    channel = web_channel()
    board.client.get_channel.return_value = channel
    order = []
    channel.ping.delete = AsyncMock(side_effect=lambda: order.append("delete"))
    await board.button(interaction(user=1, name="Finder"), "find", "kino")
    site_id = str((await repository.active_board_sites(GUILD))[0].id)
    finder = interaction(user=1, name="Finder")
    finder.response.send_message = AsyncMock(side_effect=lambda *a, **k: order.append("answer"))
    await board.button(finder, "release", site_id)
    assert order == ["answer", "delete"]
    assert await repository.active_board_sites(GUILD) == []


# 6D-3: --tailscale-only left an enabled but stopped Caddy (and our site) in place -------

CLOSE = piece("elif systemctl is-active --quiet caddy 2>/dev/null", "\nfi\n")


def run_close(tmp_path, caddyfile: str | None, active: bool):
    shell = bash()
    if shell is None:
        pytest.skip("no bash")
    target = tmp_path / "Caddyfile"
    if caddyfile is not None:
        target.write_text(caddyfile)
    log = tmp_path / "log"
    script = (
        f'systemctl() {{ echo "$*" >> "{log}"; [ "$1" = is-active ] && return {0 if active else 3}; '
        "return 0; }\nufw() { :; }\nif false; then :\n"
        + CLOSE.replace("/etc/caddy/Caddyfile", str(target))
    )
    subprocess.run([shell, "-c", "set -euo pipefail\n" + script], check=True)
    calls = log.read_text() if log.exists() else ""
    return calls, (target.read_text() if target.exists() else None)


def test_tailscale_only_disables_our_caddy_even_when_it_is_not_running(tmp_path):
    ours = "# Written by the WaBotEve installer. HTTPS certificates are fetched automatically.\n"
    ours += "panel.example.com {\n\treverse_proxy 127.0.0.1:8787\n}\n"
    calls, after = run_close(tmp_path, ours, active=False)
    assert "disable --now caddy" in calls
    assert "reverse_proxy" not in after
    # Closed once: the next update does not close it again.
    calls, _ = run_close(tmp_path, after, active=False)
    assert calls.count("disable --now caddy") == 1


def test_tailscale_only_leaves_a_foreign_stopped_caddy_alone(tmp_path):
    calls, after = run_close(tmp_path, "example.org {\n\trespond hi\n}\n", active=False)
    assert "disable" not in calls and "respond hi" in after


# 6D-4: pip built the bot with the newest setuptools from PyPI, run as root ---------------


def test_bot_is_built_with_a_pinned_setuptools_without_build_isolation():
    assert re.search(r'^SETUPTOOLS="setuptools==\d+\.\d+\.\d+"$', TEXT, re.M)
    install = TEXT.index('-m pip install -q --disable-pip-version-check "$SETUPTOOLS"')
    build = TEXT.index('--no-deps "$APP/app.new" \\\n  --no-build-isolation\n')
    assert install < build < TEXT.index(SWAP_STOP)
    assert TEXT.count("-m pip install") == 3
    # Nothing is downloaded and run: curl fetches Caddy's signing key and package list
    # (apt checks the packages against that key) and makes the final HTTPS check.
    assert not re.search(r"\|\s*(ba)?sh\b", TEXT)
    assert [line.strip() for line in TEXT.splitlines() if "curl -" in line] == [
        "if curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \\",
        "&& curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \\",
        'if curl -fsS -o /dev/null --max-time 30 "https://$DOMAIN/"; then',
    ]


# 6D-5: the domain went into the Caddyfile unchecked --------------------------------------


def test_domain_is_checked_before_anything_stops_and_before_the_caddyfile():
    function = piece("valid_domain() {\n", "\n}\n")
    shell = bash()
    if shell is None:
        pytest.skip("no bash")
    cases = {
        "panel.example.com": True,
        "xn--80ak6aa92e.com": True,
        "vps123": False,
        "localhost": False,
        "1.2.3.4": False,
        "evil.com {": False,
        "a.com\nb.com": False,
        "a.com\n}\n:80 {\n\treverse_proxy 127.0.0.1:22": False,
        "-x.com": False,
        "a" * 64 + ".com": False,
    }
    for domain, good in cases.items():
        result = subprocess.run([shell, "-c", function + '\nvalid_domain "$1"', "_", domain])
        assert (result.returncode == 0) is good, domain
    assert TEXT.index('if [ -n "$DOMAIN" ] && ! valid_domain "$DOMAIN"; then') < TEXT.index(
        SWAP_STOP
    )
    resolved = TEXT.index('DOMAIN="$(cat "$ETC/panel-domain" 2>/dev/null || hostname -f)"')
    write = TEXT.index('echo "$DOMAIN" > "$ETC/panel-domain"')
    assert resolved < TEXT.index('valid_domain "$DOMAIN" || {', resolved) < write
    assert TEXT.index("holds no valid domain name") < TEXT.index("cat > /etc/caddy/Caddyfile")


# 6D-6: a Caddy that did not start rolled the code back under the new units ---------------


def test_caddy_failure_is_a_warning_not_a_rollback():
    assert 'systemctl restart caddy \\\n    || echo "Warning: Caddy did not start.' in TEXT
    assert re.search(r"^\s*systemctl restart caddy\s*$", TEXT, re.M) is None


# 6D-7: without a terminal: rollback after an import, endless password loop ---------------


def test_runs_without_a_terminal_neither_roll_back_nor_loop():
    assert '[y/N] " answer || answer=n\n' in TEXT
    block = piece('elif [ -z "$panel_users" ]; then\n', "\nfi\nsystemctl restart")
    assert block.index("if [ -t 0 ]; then") < block.index("until wabot-cli panel-password")
    assert "later: wabot-cli panel-password" in block


def test_the_first_admin_is_asked_for_only_when_the_panel_has_no_account():
    # 2.0.0: the accounts are in the panel database. Listing them reads an older
    # panel-auth.json in first, so an update that still has the file is not asked again.
    check = piece("if ! panel_users=", "\nfi\nsystemctl restart")
    assert '"$(wabot-cli panel-users </dev/null)"' in check
    assert check.index("cannot read its accounts") < check.index('elif [ -z "$panel_users" ]')


def run_first_admin(tmp_path, listed: str, status: int = 0, old_file: bool = False):
    shell = bash()
    if shell is None:
        pytest.skip("no bash")
    settings = tmp_path / "bot"
    settings.mkdir(exist_ok=True)
    if old_file:
        (settings / "panel-auth.json").write_text("{damaged")
    log = tmp_path / "log"
    block = piece("if ! panel_users=", "\nfi\n")
    script = (
        f'SETTINGS="{settings}"\n'
        f'wabot-cli() {{ echo "$*" >> "{log}"; [ "$1" = panel-users ] && printf %s "{listed}";'
        f" return {status}; }}\n" + block + "echo went-on\n"
    )
    done = subprocess.run(
        [shell, "-c", "set -euo pipefail\n" + script], capture_output=True, text=True
    )
    return done.returncode, done.stdout, log.read_text() if log.exists() else ""


def test_an_accounts_file_that_could_not_be_read_stops_the_update(tmp_path):
    """A damaged panel-auth.json: never a new `admin`, which would keep its accounts out
    for good. exit 1 lets finish() put the previous version back."""
    code, out, calls = run_first_admin(tmp_path, "", old_file=True)
    assert code == 1 and "went-on" not in out
    assert "panel-auth.json holds the panel accounts" in out
    assert "panel-password" not in calls
    # A panel database the new code cannot open (a newer one, say) stops it too.
    code, out, calls = run_first_admin(tmp_path, "", status=1)
    assert code == 1 and "cannot read its accounts" in out and "panel-password" not in calls
    # Accounts read in, or a fresh install without the file: the update goes on.
    assert run_first_admin(tmp_path, "boss  (admin)", old_file=True)[0] == 0
    (tmp_path / "fresh").mkdir()
    code, out, _ = run_first_admin(tmp_path / "fresh", "")
    assert code == 0 and "no admin account yet" in out and "went-on" in out
