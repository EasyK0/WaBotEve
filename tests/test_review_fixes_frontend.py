"""Page fixes from the 2026-12-19 review: EVE days, empty statistics, translations, ranking widths."""

import pytest
from page_source import STATIC
from test_audit6_frontend import HTML, _function, _node, _translate, needs_node


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


@needs_node
def test_last_seen_counts_eve_days_on_the_server_clock():
    code = (
        "const NOW = Date.UTC(2026, 11, 19, 0, 10) / 1000; const now = () => NOW;"
        + _function("agoText")
        + ";console.log(JSON.stringify([Date.UTC(2026, 11, 19, 0, 5), Date.UTC(2026, 11, 18, 23, 50),"
        " Date.UTC(2026, 11, 16, 12, 0)].map(t => agoText(t / 1000)).concat(agoText(0))));"
    )
    # Ten minutes into the new EVE day, 23:50 yesterday is "1 day ago", not "today".
    assert _node(code) == ["today", "1 day ago", "3 days ago", "–"]


def test_statistics_month_follows_the_server_clock():
    script = read("tabs/list762/list762.js")
    assert "const eveMonth = () => new Date(now() * 1000).toISOString().slice(0, 7);" in script
    assert "$('#intelNext').disabled = shown >= eveMonth();" in script
    # Tester report 2.9.3: ‹ stops at the first month with a record, and the header names
    # the month the answer is for.
    assert "$('#intelPrev').disabled = shown <= (data.first || eveMonth());" in script
    assert "/^\\d{4}-\\d{2}$/.test(data.period) ? data.period : intelMonth" in script
    assert "new Date().toISOString()" not in script


def test_empty_periods_show_a_dash_not_zero_isk():
    script = read("tabs/list762/list762.js")
    assert "const money = (s, v) => s.done ? isk(v) : '–';" in script
    for value in ("all.isk_per_day", "all.isk_total", "all.lp_per_day", "all.lp_total"):
        assert f"money(all, {value})" in script
    for value in ("s.isk_total", "s.isk_per_day", "s.lp_total", "s.lp_per_day"):
        assert f"money(s, {value})" in script
    assert "all.done ? isk(all.isk_total) : '–'" in read("tabs/home/home.js")


def test_history_show_more_starts_again_for_another_view():
    history = _function("refreshHistory")
    assert (
        "if (full && of !== historyOf) { historyLimit = HISTORY_STEP; historyOf = of; }" in history
    )


def test_owner_filter_has_a_label():
    assert '<select id="listOwner" aria-label="Owner">' in HTML


def test_ranking_stays_a_table_on_mid_size_screens():
    css = read("tabs/ranking/ranking.css")
    block = css.split("@media (min-width: 601px) and (max-width: 860px) {")[1].split("}")[0]
    assert "display: table;" in block


@needs_node
@pytest.mark.parametrize("lang", ["ru", "zh"])
def test_the_new_labels_are_translated(lang):
    texts = ["Month before", "Month after", "Pages", "Translate into", "Owner"]
    for text, done in zip(texts, _translate(lang, texts), strict=True):
        assert done != text, (lang, text)


def test_tester_report_293_page_fixes():
    kills = read("tabs/kills/kills.js")
    # Last week draws its own days; the biggest kill is the server's 24 h one, and in the
    # group views only a kill, never a loss.
    assert "const bars = part.days || data.days;" in kills
    assert "const dayTop = !part && data.day && data.day.top;" in kills
    assert "part ? k.side === 'kill' : now() - k.time < 86400" in kills
    # Killboard rows open from the keyboard and keep the focus when the list is redrawn.
    assert "row.tabIndex = 0;" in kills and "e.key === 'Enter' || e.key === ' '" in kills
    assert (
        "if (focused) [...table.rows].find(r => r.dataset.kill === focused)?.focus({preventScroll: true});"
        in kills
    )
    # Ranking drops a late answer for a period no longer picked.
    assert "if (asked !== period) return;" in read("tabs/ranking/ranking.js")
    lists = read("tabs/list762/list762.js")
    # The 7.62 table sorts from the keyboard; posts without pilots get no empty owner card.
    assert "th.tabIndex = 0;" in lists and "th.onkeydown = e =>" in lists
    assert "...(empty ? [] : [banner]), packTables, forum);" in lists
    # Statistics: the daily chart of All time says it shows 30 days; month clicks drop
    # answers for the month before.
    assert "'Sites done per day · last 30 days'" in lists
    assert "intelMonth = d.toISOString().slice(0, 7); viewChanged();" in lists
    assert 'id="dailyTitle"' in HTML
    # Settings counts the whole list after Save list, not only the extra names.
    settings = read("tabs/settings/settings.js")
    assert "const total = (await api('/api/roster')).pilots.length;" in settings
    assert "result.count" not in settings
