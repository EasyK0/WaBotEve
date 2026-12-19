"""Small look fixes from the site review of 2026-12-19."""

from page_source import STATIC


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_apps_tab_has_a_heading_like_the_other_tabs():
    assert "el('p', {class: 'label', text: words.title})" in read("tabs/apps/apps.js")


def test_live_system_cards_say_what_is_known_instead_of_a_dash():
    live = read("tabs/live/live.js")
    assert "view.here ? 'No site here' : '—'" not in live
    for words in ("Maybe here", "Respawning", "Bugged here"):
        assert "'" + words + "'" in live
        for lang in ("ru", "zh"):
            assert '"' + words + '":' in read("i18n/" + lang + ".json")


def test_rename_is_not_drawn_as_the_main_button():
    assert "{class: 'btn secondary', text: 'Rename'" in read("tabs/account/accounts.js")


def test_autofilled_fields_keep_the_page_look():
    assert "input:-webkit-autofill" in read("core/base.css")
