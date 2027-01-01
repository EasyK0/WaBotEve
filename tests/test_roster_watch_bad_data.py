"""The 7.62 list check (roster_watch) with malformed data, and the address of a public panel."""

import json
import re
from pathlib import Path

from wabot.roster_watch import WatchApi, _cached_ids

INSTALL = Path(__file__).resolve().parents[1] / "scripts" / "vps" / "install.sh"


# Character IDs kept from earlier checks -----------------------------------------------


def test_cached_ids_never_take_a_corporation_named_like_a_pilot(tmp_path):
    (tmp_path / "names.json").write_text(
        json.dumps(
            {
                "98000001": "Alpha01",  # a player corporation called like the pilot
                "1000125": "NPC Corp",  # an NPC corporation
                "2112000005": "Same Alliance",  # ESI said: an alliance (name-kinds.json)
                "2112000001": "Pilot One",
                "2112000002": "Alpha01",
            }
        )
    )
    (tmp_path / "name-kinds.json").write_text(json.dumps({"others": [2112000005]}))
    assert _cached_ids(tmp_path) == {"pilot one": 2112000001, "alpha01": 2112000002}


def test_cached_ids_skip_keys_python_reads_as_digits_but_cannot_convert(tmp_path):
    (tmp_path / "names.json").write_text(json.dumps({"²": "Odd", "7": "Kowal"}))
    assert _cached_ids(tmp_path) == {"kowal": 7}


# Malformed answers --------------------------------------------------------------------


def api_answering(answer):
    async def no_sleep(_):
        return None

    api = WatchApi(session_factory=lambda: None, sleep=no_sleep)

    async def fake_json(method, url, body=None):
        return answer(url)

    api._json = fake_json
    return api


async def test_malformed_esi_rows_are_skipped_not_fatal():
    api = api_answering(lambda url: [{"character_id": 5}, "x", {"id": 7, "name": "Ok"}])
    assert await api.affiliation([5]) == {}
    assert await api.names([7]) == {7: "Ok"}
    api = api_answering(lambda url: {"characters": [{"name": "A"}, {"name": "B", "id": 2}]})
    assert await api.ids(["A", "B"]) == {"b": 2}
    api = api_answering(lambda url: {"characters": {"oops": 1}})
    assert await api.ids(["A"]) == {}
    api = api_answering(lambda url: [{"corporation_id": 3, "character_id": "5"}])
    assert await api.affiliation([5]) == {}


async def test_zkillboard_rows_need_an_int_id_and_a_hex_hash():
    rows = [
        {"killmail_id": "100", "zkb": {"hash": "ab"}},  # str: `k > start` would raise
        {"killmail_id": 101, "zkb": {"hash": "../../characters/1/"}},  # leaves the ESI path
        {"killmail_id": 102, "zkb": {"hash": "abc?x=1"}},
        {"killmail_id": 103, "zkb": {"hash": "0a1B2c"}},
        {"killmail_id": True, "zkb": {"hash": "ab"}},
    ]
    api = api_answering(lambda url: rows)
    assert await api.corp_kills(1) == [(103, "0a1B2c")]
    assert await api.char_kills(1) == [(103, "0a1B2c")]
    api = api_answering(lambda url: {"error": "rate limited"})
    assert await api.corp_kills(1) == []


async def test_one_malformed_killmail_does_not_fail_the_whole_check(tmp_path):
    from tests.test_roster_watch import CORP_ONE, DAY, ENEMY, FLEET, NOW, kill, setup

    folder, world, clock, alerts, watch = setup(tmp_path)
    bad = kill(NOW - DAY, ENEMY, *FLEET)
    bad["attackers"].append({"character_id": [1], "corporation_id": CORP_ONE})
    world["kills"][CORP_ONE] = [100, 101]
    world["mails"][101] = bad
    state = await watch.check()
    assert state["error"] is None
    assert state["new"]["999"]["name"] == "Newbie"  # killmail 100 was still read


# The address of a public panel --------------------------------------------------------


def test_public_panel_gets_its_origin_from_the_installer():
    text = INSTALL.read_text(encoding="utf-8")
    unit = re.search(r"wabot-panel.service <<UNIT\n(.*?)\nUNIT\n", text, re.S).group(1)
    assert "Environment=PANEL_ORIGIN=$PANEL_ORIGIN" in unit
    assert 'PANEL_ORIGIN="https://$DOMAIN"' in text
    assert 'PANEL_ORIGIN=""' in text
    # Set after the domain was checked.
    assert text.index('PANEL_ORIGIN="https://$DOMAIN"') > text.index('valid_domain "$DOMAIN" ||')
