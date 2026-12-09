"""Audit 7, the page (7B-1..7B-3): the site's own words on a forum post (a translate="no"
box) in the page language, maps keyed by pilot and pack names without a prototype, and one
7.62 list change at a time."""

import re

import pytest
from test_audit6_frontend import HTML, SCRIPT, _function, _translate, needs_node

OPEN_POST = _function("openPost")


# 7B-1: buttons and notes on a forum post are translated by hand -------------------------------

SITE_WORDS = [
    "← All pilots",
    "Marked banned on the site",
    "🚫 Banned",
    "Not banned",
    "Mark banned",
    "Only on the site. The forum post stays as it is.",
    "Remove empty pack",
    "Hides it on the site. The forum post stays as it is.",
    "Only on the site: not in the forum post yet",
    "Player not banned",
    "Mark player banned",
    "All packs of this player, only on the site. The forum post stays as it is.",
]


def test_the_post_view_is_not_translated_by_the_page():
    # The forum text stays as written, so every word of the site in it needs tr().
    assert 'id="postView" translate="no"' in HTML


def test_site_words_on_a_forum_post_go_through_tr():
    for word in SITE_WORDS:
        assert f"'{word}'" in OPEN_POST, word
        assert re.search(rf"tr\([^()]*'{re.escape(word)}'", OPEN_POST), word
    for code in (
        "tr(' · only on the site')",
        "tr('Show removed packs · ' + gone.length)",
        "text: tr(source)",
        "'📍 ' + tr(where)",
    ):
        assert code in OPEN_POST, code


@needs_node
@pytest.mark.parametrize("lang", ["ru", "zh"])
def test_site_words_on_a_forum_post_have_translations(lang):
    texts = SITE_WORDS + [
        " · only on the site",
        "Show removed packs · 2",
        "From the Discord forum · 3 added or moved on the site (dotted) · drag a pilot onto another pack to move it",
    ]
    out = _translate(lang, texts)
    assert [t for t, o in zip(texts, out, strict=True) if t == o] == []


# 7B-2: name-keyed maps without a prototype ----------------------------------------------------


def test_name_keyed_maps_have_no_prototype():
    assert "const byName = Object.create(null);" in OPEN_POST
    assert "const perPack = Object.create(null);" in OPEN_POST
    refresh = _function("refreshList")
    assert "list.ids = Object.create(null);" in refresh
    assert "list.now = Object.create(null);" in refresh
    assert "const perOwner = Object.create(null);" in refresh


# 7B-3: one list change at a time --------------------------------------------------------------


@pytest.mark.parametrize("name", ["rosterPost", "movePilot", "packView"])
def test_one_roster_change_at_a_time(name):
    code = _function(name)
    assert (
        code.index("if (rosterBusy) return;")
        < code.index("rosterBusy = true;")
        < code.index("await api(")
    )
    assert "finally { rosterBusy = false; }" in code
    assert "let rosterBusy = false;" in SCRIPT
