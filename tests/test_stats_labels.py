"""Statistics, History and Ranking labels that say what they count (2026-12-19 site check)."""

import pytest
from test_audit6_frontend import HTML, SCRIPT, _function, _translate, needs_node


def test_home_cards_say_they_count_the_last_seven_days():
    # Home reads Intel's rolling 7 days; Ranking's "This week" starts on Monday: the labels
    # no longer both say "this week" for different numbers.
    assert "'Sites · last 7 days'" in SCRIPT and "'ISK · last 7 days'" in SCRIPT
    assert "'Sites this week'" not in SCRIPT and "'ISK this week'" not in SCRIPT


def test_history_shows_more_and_the_payout():
    history = _function("refreshHistory")
    assert "qp('limit=' + historyLimit)" in history and "'Show more'" in history
    assert "isk(row.isk)" in history and "isk(row.lp) + ' LP'" in history
    assert "text: 'Paid'" in history and "text: 'Payout'" in history


def test_ranking_tables_keep_the_same_columns():
    assert "el('table', {class: 'ranktab'})" in _function("renderRanking")


def test_statistics_and_settings_wording():
    assert "(fixed payout per site)" in SCRIPT and "today’s payout" not in SCRIPT
    assert "p.isk ? isk(p.isk) : '–'" in SCRIPT
    assert "Payout per site · for Statistics" in HTML and "for Intel" not in HTML
    assert "(server.name || 'no name yet')" in SCRIPT


def test_new_characters_count_characters_not_groups():
    assert "const waiting = likely.length + fresh.length;" in SCRIPT
    assert "'Possible new packs · ' + groups.size, ' · '," in _function("renderNewPacks")


TEXTS = [
    "Sites · last 7 days",
    "ISK · last 7 days",
    "Paid",
    "Payout per site · for Statistics",
    "1.61 B in total (fixed payout per site)",
    "Discord server · no name yet",
    "47 characters",
]


@needs_node
@pytest.mark.parametrize("lang", ["ru", "zh"])
def test_the_new_words_are_translated(lang):
    for text, done in zip(TEXTS, _translate(lang, TEXTS), strict=True):
        assert done != text, (lang, text)
