"""EVE apps: the public /apps page and its Settings card (2.6.0)."""

from __future__ import annotations

import re
import sqlite3

from aiohttp import web

from wabot import panel_apps
from wabot.panel_core import error, json_body

PICTURE = re.compile(r"[a-z]{1,30}\.jpg")


class AppsRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

    def _hidden_apps(self) -> list[str]:
        try:
            return panel_apps.hidden_apps(self.options())
        except sqlite3.Error:
            return list(panel_apps.DEFAULT_HIDDEN)

    async def apps_page(self, request: web.Request) -> web.Response:
        """Open to everyone, no login: only the fixed texts and links, no data of the bot."""
        lang = panel_apps.page_lang(
            request.query.get("lang"), request.headers.get("Accept-Language", "")
        )
        return web.Response(
            text=panel_apps.render(lang, self._hidden_apps()), content_type="text/html"
        )

    async def apps_picture(self, request: web.Request) -> web.Response:
        name = request.match_info["name"]
        path = panel_apps.PICTURES / name
        if not PICTURE.fullmatch(name) or not path.is_file():
            raise web.HTTPNotFound()
        response = web.Response(body=path.read_bytes(), content_type="image/jpeg")
        response.headers["Cache-Control"] = "public, max-age=604800"
        return response

    async def apps_settings(self, request: web.Request) -> web.Response:
        hidden = self._hidden_apps()
        return web.json_response(
            {
                "apps": [
                    {"id": app["id"], "name": app["name"], "hidden": app["id"] in hidden}
                    for app in panel_apps.APPS
                ]
            }
        )

    async def apps_settings_put(self, request: web.Request) -> web.Response:
        """{"hidden": [app id, …]}: the apps the page leaves out."""
        body = await json_body(request)
        hidden = body.get("hidden")
        if not isinstance(hidden, list) or not all(
            isinstance(name, str) and name in panel_apps.APP_IDS for name in hidden
        ):
            return error("Unknown app.", 400)
        if self.options_path is None:
            return error("Panel settings cannot be saved here.", 500)
        options = self.options()
        options["apps_hidden"] = sorted(set(hidden))
        self.store.save_document("options", options)
        self.audit(request, "changed the apps on the EVE apps page")
        return await self.apps_settings(request)
