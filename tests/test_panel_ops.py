"""The admin Ops dashboard: /ops/ page and /api/ops numbers (1.20.0)."""

import re
import time
from datetime import UTC, datetime

from page_source import STATIC
from panel_accounts import store_at
from test_panel import client, files, login  # noqa: F401  (fixtures)

from wabot.panel_core import set_user
from wabot.panel_ops import Ops


async def show(service):
    return {"ActiveState": "active", "NRestarts": "2", "ActiveEnterTimestamp": "x"}


async def test_ops_numbers_are_for_admins_only(client, files):  # noqa: F811
    client.clock[0] = time.time()  # the audit log lines get today's date
    assert (await client.get("/api/ops")).status == 401
    set_user(store_at(files / "panel-auth.json"), "kolega", "kolega password 1")
    await login(client, "kolega password 1", "kolega")
    assert (await client.get("/api/ops")).status == 403
    await client.post("/api/logout", headers={"X-Wabot-Panel": "1"})
    await login(client)
    client.panel.show_status = show
    data = await (await client.get("/api/ops")).json()
    assert data["live"] is True and data["user"] == "admin"
    assert [s["name"] for s in data["services"]][:4] == [
        "Discord bot",
        "Web panel",
        "Caddy / HTTPS",
        "JobScout",
    ]
    assert data["services"][0]["label"] == "OK" and data["services"][0]["b"] == "2 restarts"
    assert len(data["week"]["days"]) == 7 and len(data["errorTrend"]) == 12
    # The week runs Monday to Sunday (EVE time); the numbers end at today.
    assert data["week"]["days"][0] == "Mon" and data["week"]["days"][-1] == "Sun"
    assert len(data["week"]["visits"]) == datetime.now(UTC).weekday() + 1
    # The login above is in the audit log, so it shows as today's login and as an event.
    assert data["week"]["logins"][-1] >= 1
    assert any("admin: login" in e["text"] for e in data["events"])


async def test_ops_page_opens_only_for_a_logged_in_admin(client, files):  # noqa: F811
    page = await client.get("/ops/", allow_redirects=False)
    assert page.status == 302 and page.headers["Location"] == "/?next=/ops/"
    set_user(store_at(files / "panel-auth.json"), "kolega", "kolega password 1")
    await login(client, "kolega password 1", "kolega")
    assert (await client.get("/ops/", allow_redirects=False)).status == 302
    await client.post("/api/logout", headers={"X-Wabot-Panel": "1"})
    await login(client)
    short = await client.get("/ops", allow_redirects=False)
    assert short.status == 302 and short.headers["Location"] == "/ops/"
    page = await client.get("/ops/")
    assert page.status == 200 and page.content_type == "text/html"
    for bad in ("/ops/../index.html", "/ops/.env", "/ops/assets/x.py", "/ops/a/b/c.js"):
        assert (await client.get(bad, allow_redirects=False)).status in (302, 404), bad


async def test_visits_and_people_are_counted_per_day(client, files):  # noqa: F811
    await client.get("/")
    await client.get("/")
    await login(client)
    await client.get("/api/chat")
    ops = client.panel.ops
    today = ops._today()
    assert today["visits"] == 2 and today["people"] == ["admin"]
    # The day counters live in the panel database and survive a restart.
    (files / "panel").mkdir(exist_ok=True)
    client.panel.link_folder = files / "panel"
    kept = Ops(client.panel)
    kept.count_visit()
    kept.count_person("admin")
    kept.save()
    assert Ops(client.panel).days == kept.days


def test_ops_bundle_matches_the_panel_menu_and_name():
    """The built Ops page: same menu as the panel (EVE apps, no Skill plans), the site's name,
    and times in EVE time (UTC)."""
    ops = STATIC / "ops"
    page = (ops / "index.html").read_text(encoding="utf-8")
    assert "<title>Ops · Cartel Pochven</title>" in page
    (bundle,) = [ops / "assets" / name for name in re.findall(r'src="\./assets/([^"]+\.js)"', page)]
    code = bundle.read_text(encoding="utf-8")
    assert "`EVE apps`,`#apps`" in code and "Skill plans" not in code
    assert "← Cartel Pochven › " in code and "← WaBotEve" not in code
    assert "`UTC`" in code


def test_live_events_put_the_newest_first_within_a_minute():
    """Tester report 2.9.3: lines of one minute came oldest first."""
    audit = [
        "2026-12-21 10:05:01Z  admin  1.2.3.4  login",
        "2026-12-21 10:05:40Z  admin  1.2.3.4  user created",
        "2026-12-21 10:04:00Z  admin  1.2.3.4  logout",
    ]
    events = Ops._events(None, audit, [])
    assert [e["text"] for e in events] == [
        "admin: user created",
        "admin: login",
        "admin: logout",
    ]
    # The page's list scrolls, so all of them can be read.
    page = (STATIC / "ops" / "index.html").read_text(encoding="utf-8")
    bundle = re.search(r'src="\./(assets/index-[\w-]+\.js)"', page)[1]
    script = (STATIC / "ops" / bundle).read_text(encoding="utf-8")
    assert "className:`h-full overflow-y-auto`,children:[!e.events.length" in script
