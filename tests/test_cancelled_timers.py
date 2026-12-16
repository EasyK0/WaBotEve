"""A cancelled timer (spam or a mistake) is not a site anywhere on the panel (audit 2026-12-16)."""

import sqlite3

from test_panel_data import GUILD, NOW, timer

from wabot import panel_data
from wabot.repository import Repository


async def test_cancelled_timer_is_left_out_everywhere(tmp_path):
    repo = Repository(tmp_path / "bot.sqlite3")
    await repo.initialize()
    await timer(repo, 1, "kino", "Kowal", NOW - 3600)
    spam = await timer(repo, 2, "kino", "Spammer", NOW - 60)
    await repo.cancel_timer(GUILD, spam.id)
    db = sqlite3.connect(tmp_path / "bot.sqlite3")
    db.row_factory = sqlite3.Row

    kino = panel_data.overview(db, GUILD, NOW)["systems"]["kino"]
    assert kino["last"]["pilot"] == "Kowal"
    assert kino["today"] == 1
    assert [row["pilot"] for row in panel_data.history(db, GUILD)] == ["Kowal"]
    for period in ("day", "week", "month", "all"):
        assert [row["pilot"] for row in panel_data.ranking(db, GUILD, period, NOW)] == ["Kowal"]
    assert list(panel_data.top_crabs(db, GUILD, NOW)) == ["id-Kowal"]
