"""The limit on characters added to the 7.62 list by hand."""

import json

import pytest
from test_new_packs import login, panel_client, post
from test_roster_watch import REVIEW_FILE, WATCH_FILE

from wabot.desktop_support import json_bytes

NOW = 1_800_000_000


def _files(folder, waiting):
    old = {
        str(10_000 + n): {"name": f"Old {n}", "owner": "A", "pack": "P", "at": n}
        for n in range(5000)
    }
    (folder / REVIEW_FILE).write_bytes(json_bytes({"added": old}))
    (folder / WATCH_FILE).write_bytes(json_bytes({"new": waiting}))


@pytest.mark.parametrize("action", ["new_pack", "add_many"])
async def test_7a1_added_stays_capped_when_many_are_added_at_once(tmp_path, action):
    """add_many and new_pack keep the 5000 cap on review["added"] too."""
    folder = tmp_path / "panel"
    folder.mkdir()
    waiting = {
        str(n): {"name": f"New {n}", "corp": 1, "guess": "P (A)", "same": {"P (A)": 3}}
        for n in range(1, 31)
    }
    _files(folder, waiting)
    client = await panel_client(tmp_path, folder, [NOW])
    try:
        await login(client, "boss")
        body = {"action": action, "ids": list(waiting)}
        if action == "new_pack":
            body |= {"owner": "A", "pack": "Next"}
        await post(client, body)
        added = json.loads((folder / REVIEW_FILE).read_text())["added"]
        assert len(added) == 5000
        assert set(waiting) <= set(added)  # the newest stay, the oldest go
    finally:
        await client.close()
