"""EVE apps: the public /apps page and its show/hide card in Settings (2.6.0)."""

from test_discord_chat import chat_client
from test_panel_link import HEADERS, login

from wabot import panel_apps


async def test_the_apps_page_is_open_to_everyone_in_three_languages(tmp_path):
    client, panel, _ = await chat_client(tmp_path)
    try:
        page = await client.get("/apps")  # no login
        assert page.status == 200
        html = await page.text()
        assert "EVE Remap Planner" in html and "LivePreviewSwitcher" in html
        assert '/LivePreviewSwitcher/releases/latest"' in html
        assert "PochvenFleetMaker" in html and "/PochvenFleetMaker/releases/latest" in html
        assert "<script" not in html
        assert 'lang="en"' in html
        assert "frame-src" not in page.headers["Content-Security-Policy"]
        ru = await (await client.get("/apps?lang=ru")).text()
        assert 'lang="ru"' in ru and "Как это работает" in ru
        zh = await (await client.get("/apps", headers={"Accept-Language": "zh-CN,zh;q=0.9"})).text()
        assert 'lang="zh-CN"' in zh and "使用说明" in zh and 'aria-label="页面"' in zh
        picture = await client.get("/apps/img/liveswitcher.jpg")
        assert picture.status == 200 and picture.content_type == "image/jpeg"
        assert (await client.get("/apps/img/..%2Fpanel.py")).status == 404
        assert (await client.get("/api/admin-apps")).status == 401
    finally:
        await client.close()


def test_the_page_language_follows_the_browsers_q_values():
    assert panel_apps.page_lang(None, "en;q=0.1, ru") == "ru"
    assert panel_apps.page_lang(None, "ru;q=0, en") == "en"
    assert panel_apps.page_lang(None, "ru;q=0") == "en"
    assert panel_apps.page_lang(None, "de, zh-CN;q=0.8, ru;q=0.5") == "zh"
    assert panel_apps.page_lang(None, "ru;q=abc") == "en"
    assert panel_apps.page_lang("zh", "ru") == "zh"


async def test_the_apps_page_styles_carry_the_build(tmp_path):
    client, panel, _ = await chat_client(tmp_path)
    try:
        page = await client.get("/apps")
        html = await page.text()
        assert 'href="/core/tokens.css?v=' in html and 'href="/tabs/apps/apps.css?v=' in html
        assert 'href="/core/tokens.css"' not in html
        assert "Accept-Language" in page.headers.get("Vary", "")
    finally:
        await client.close()


async def test_a_wrong_address_gets_a_page_but_files_and_the_api_a_plain_404(tmp_path):
    client, panel, _ = await chat_client(tmp_path)
    try:
        page = await client.get(
            "/no-such-page", headers={"Accept": "text/html", "Accept-Language": "ru"}
        )
        assert page.status == 404 and page.content_type == "text/html"
        html = await page.text()
        assert "Страница не найдена" in html and 'lang="ru"' in html and "<script" not in html
        assert 'href="/core/base.css?v=' in html and "{{" not in html
        picture = await client.get("/apps/img/x.png", headers={"Accept": "image/*"})
        assert picture.status == 404 and picture.content_type == "text/plain"
        assert (await client.get("/api/nothing", headers={"Accept": "text/html"})).status == 401
    finally:
        await client.close()


async def test_an_admin_hides_and_shows_apps(tmp_path):
    client, panel, _ = await chat_client(tmp_path)
    panel.options_path = tmp_path / "options.json"
    try:
        await login(client, "kowal")
        refused = await client.put("/api/admin-apps", json={"hidden": []}, headers=HEADERS)
        assert refused.status == 403  # only an admin

        await login(client, "boss")
        view = await (await client.get("/api/admin-apps")).json()
        assert [a["id"] for a in view["apps"]] == list(panel_apps.APP_IDS)
        assert not any(a["hidden"] for a in view["apps"])
        bad = await client.put("/api/admin-apps", json={"hidden": ["nope"]}, headers=HEADERS)
        assert bad.status == 400
        saved = await client.put(
            "/api/admin-apps", json={"hidden": ["liveswitcher"]}, headers=HEADERS
        )
        assert [a["id"] for a in (await saved.json())["apps"] if a["hidden"]] == ["liveswitcher"]
        tab = await (await client.get("/api/apps?lang=ru")).json()
        assert [a["id"] for a in tab["apps"]] == ["remapplanner", "fleetmaker"]
        assert tab["words"]["how"] == "Как это работает"
        assert tab["words"]["title"] == "Приложения для EVE"  # the tab's heading
        # Logged in, /apps opens the panel's own tab; visitors get the public page.
        moved = await client.get("/apps", allow_redirects=False)
        assert moved.status == 302 and moved.headers["Location"] == "/#apps"
        await client.post("/api/logout", headers=HEADERS)
        html = await (await client.get("/apps")).text()
        assert "PochvenFleetMaker" in html and "LivePreviewSwitcher" not in html

        await login(client, "boss")
        await client.put(
            "/api/admin-apps", json={"hidden": list(panel_apps.APP_IDS)}, headers=HEADERS
        )
        assert (await (await client.get("/api/apps")).json())["apps"] == []
        await client.post("/api/logout", headers=HEADERS)
        assert "No apps here right now." in await (await client.get("/apps")).text()
    finally:
        await client.close()


def test_every_app_has_every_text_in_every_language():
    for app in panel_apps.APPS:
        assert (panel_apps.PICTURES / app["picture"]).is_file()
        keys = {"tagline", "how", "note"} | {key for key, _ in app["links"]}
        for lang in ("en", "ru", "zh"):
            assert set(app["text"][lang]) == keys, (app["id"], lang)
            assert len(app["text"][lang]["how"]) == len(app["text"]["en"]["how"])
