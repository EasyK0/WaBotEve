import os

from wabot import panel_market
from wabot.panel import Panel
from wabot.panel_market import MarketWatch
from wabot.panel_names import NameCache


class Catalog:
    by_id = {587: type("I", (), {"name": "Rifter"})()}


class Watch:
    def _catalog(self):
        return Catalog()


async def test_ship_newer_than_the_catalog_is_named_by_esi_once(tmp_path):
    asked = []

    async def fetch(ids):
        asked.append(sorted(ids))
        return {i: "Brand New Ship" for i in ids}

    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        market_watch=Watch(),
        names=NameCache(tmp_path / "names.json", fetch=fetch),
        show_status=lambda service: None,
    )
    assert await panel.type_names({587, 95630, None}) == {587: "Rifter", 95630: "Brand New Ship"}
    assert await panel.type_names({95630}) == {95630: "Brand New Ship"}
    assert asked == [[95630]]  # the catalog's ships are not asked, a new one only once
    # The sync path (7.62 profiles) sees the kept name too.
    assert panel._type_names({95630}) == {95630: "Brand New Ship"}


def test_item_catalog_is_downloaded_again_after_a_week(tmp_path, monkeypatch):
    downloads = []
    monkeypatch.setattr(
        panel_market.ItemCatalog, "download", classmethod(lambda cls, path: downloads.append(path))
    )
    now = [1_000_000_000.0]
    watch = MarketWatch(settings=None, store_path=tmp_path / "market.json", clock=lambda: now[0])
    assert watch.refresh_catalog() is True  # nothing saved yet
    saved = tmp_path / "eve-items.json.gz"
    saved.write_bytes(b"x")
    os.utime(saved, (now[0], now[0]))
    now[0] += 6 * 86400
    assert watch.refresh_catalog() is False
    now[0] += 2 * 86400
    assert watch.refresh_catalog() is True
    assert downloads == [saved, saved]
