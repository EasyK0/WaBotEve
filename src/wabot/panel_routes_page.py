"""The page itself: index.html, its scripts and styles, i18n, sw.js and the Ops dashboard."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
from pathlib import Path

from aiohttp import web

from wabot import panel_apps, panel_map
from wabot.panel_core import DEFAULT_LANG, LANGUAGES, PANEL_USER, error

PANEL_STATIC = Path(__file__).with_name("panel_static")
# The page's own scripts and styles (1.28.0): one folder per tab, shared code in core/.
PAGE_FILE = re.compile(
    r"main\.js|core/[a-z0-9-]{1,40}\.(?:js|css)|tabs/[a-z0-9]{1,20}/[a-z0-9-]{1,40}\.(?:js|css)"
)
PAGE_LINK = re.compile(r'(src|href)="/(main\.js|(?:core|tabs)/[^"?]+)"')

# Files of the Ops dashboard build (panel_static/ops): no folders but assets/, no dot files.
OPS_FILE = re.compile(r"(?:assets/)?[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}")
OPS_TYPES = {
    ".html": "text/html",
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


_PAGE_BUILD: list = []
_PAGE_IMPORT_MAP: list = []


def page_files() -> list[str]:
    """The page's own scripts and styles, as their addresses without the leading "/"."""
    return sorted(
        path.relative_to(PANEL_STATIC).as_posix()
        for folder in ("core", "tabs")
        for path in (PANEL_STATIC / folder).rglob("*")
        if path.is_file()
    ) + ["main.js"]


def page_build() -> str:
    """A short fingerprint of the page this server serves: open pages compare it and
    reload themselves after an update (2026-12-02)."""
    if not _PAGE_BUILD:
        digest = hashlib.sha256()
        for name in ("index.html", "sw.js", "i18n/ru.json", "i18n/zh.json", *page_files()):
            try:
                digest.update((PANEL_STATIC / name).read_bytes())
            except OSError:
                pass
        _PAGE_BUILD.append(digest.hexdigest()[:12])
    return _PAGE_BUILD[0]


def page_import_map() -> tuple[str, str]:
    """The page's import map, {"imports": {"/core/dom.js": "/core/dom.js?v=<build>", ...}} for
    every script, and its hash for the CSP (ADR 0004)."""
    if not _PAGE_IMPORT_MAP:
        build = page_build()
        imports = {
            f"/{name}": f"/{name}?v={build}" for name in page_files() if name.endswith(".js")
        }
        text = json.dumps({"imports": imports}, separators=(",", ":"))
        digest = base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()
        _PAGE_IMPORT_MAP.append((text, f"'sha256-{digest}'"))
    return _PAGE_IMPORT_MAP[0]


# The page for an address that does not exist, in the visitor's language (2.7.2).
NOT_FOUND_TEXT = {
    "en": {
        "title": "Page not found",
        "text": "This page does not exist or has moved.",
        "home": "To the home page",
        "nav": "Home",
        "apps": "EVE apps",
        "pages": "Pages",
    },
    "ru": {
        "title": "Страница не найдена",
        "text": "Такой страницы нет или она переехала.",
        "home": "На главную",
        "nav": "Главная",
        "apps": "Приложения для EVE",
        "pages": "Страницы",
    },
    "zh": {
        "title": "页面不存在",
        "text": "此页面不存在或已移动。",
        "home": "返回首页",
        "nav": "首页",
        "apps": "EVE 工具",
        "pages": "页面",
    },
}


def not_found_page(request: web.Request) -> web.Response:
    """A page in the site's look instead of the framework's bare "404: Not Found"."""
    lang = panel_apps.page_lang(
        request.query.get("lang"), request.headers.get("Accept-Language", "")
    )
    words = NOT_FOUND_TEXT[lang]
    page = (PANEL_STATIC / "404.html").read_text(encoding="utf-8")
    page = PAGE_LINK.sub(lambda m: f'{m[1]}="/{m[2]}?v={page_build()}"', page)
    for key, value in {"LANG": "zh-CN" if lang == "zh" else lang, **words}.items():
        page = page.replace("{{" + key.upper() + "}}", html.escape(value))
    return web.Response(status=404, text=page, content_type="text/html")


class PageRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

    async def i18n(self, request: web.Request) -> web.Response:
        """The page's words in one language (no login needed: the login page uses it)."""
        lang = request.match_info["lang"]
        if lang == "systems":  # system and Krai names as the EVE client shows them per language
            body = json.dumps(panel_map.LOCAL_NAMES, ensure_ascii=False).encode()
            response = web.Response(body=body, content_type="application/json")
            response.headers["Cache-Control"] = "public, max-age=3600"
            return response
        if lang not in LANGUAGES or lang == DEFAULT_LANG:
            return error("Unknown language.", 404)
        path = Path(__file__).with_name("panel_static") / "i18n" / f"{lang}.json"
        response = web.Response(body=path.read_bytes(), content_type="application/json")
        # The page asks with ?v=<build>: kept for good, and new words come with a new build.
        if request.query.get("v") == page_build():
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response

    async def service_worker(self, request: web.Request) -> web.Response:
        """Shows the notifications; at the root so it covers the whole page."""
        worker = Path(__file__).with_name("panel_static") / "sw.js"
        response = web.Response(
            text=worker.read_text(encoding="utf-8"), content_type="text/javascript"
        )
        response.headers["Cache-Control"] = "no-cache"
        return response

    async def manifest(self, request: web.Request) -> web.Response:
        """Lets a phone add the page to its home screen (iPhone needs that for notifications)."""
        body = {
            "name": "Cartel // Pochven",
            "short_name": "Pochven",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#080506",
            "theme_color": "#080506",
            "icons": [{"src": "/favicon.svg", "sizes": "any", "type": "image/svg+xml"}],
        }
        return web.json_response(body, content_type="application/manifest+json")

    async def ops_status(self, request: web.Request) -> web.Response:
        """Numbers for the admin Ops dashboard (admin only, see ADMIN_PATHS); create_app
        makes self.ops together with this route."""
        return web.json_response(await self.ops.snapshot(self.board_name(request[PANEL_USER])))

    async def ops_page(self, request: web.Request) -> web.Response:
        """The Ops dashboard page (panel_static/ops, the OpsBoard build): admins only."""
        name = self.user(request)
        if name is None:  # back to /ops after the login (tester report 2026-12-21)
            raise web.HTTPFound("/?next=/ops/")
        if self.access(request, name)[0] is not None:
            raise web.HTTPFound("/")
        if "path" not in request.match_info:
            raise web.HTTPFound("/ops/")
        wanted = request.match_info["path"] or "index.html"
        kind = OPS_TYPES.get(Path(wanted).suffix)
        if kind is None or not OPS_FILE.fullmatch(wanted):
            raise web.HTTPNotFound()
        file = Path(__file__).with_name("panel_static") / "ops" / wanted
        if not file.is_file():
            raise web.HTTPNotFound()
        response = web.Response(body=file.read_bytes(), content_type=kind)
        if wanted.startswith("assets/"):  # Vite puts a hash in these names
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    async def favicon(self, request: web.Request) -> web.Response:
        """The red triangle of the page header, as the browser tab icon."""
        icon = Path(__file__).with_name("panel_static") / "favicon.svg"
        response = web.Response(body=icon.read_bytes(), content_type="image/svg+xml")
        response.headers["Cache-Control"] = "public, max-age=604800"
        return response

    async def index(self, request: web.Request) -> web.Response:
        if self.ops is not None:
            self.ops.count_visit()
        page = PANEL_STATIC / "index.html"
        # Scripts and styles are files of their own (no inline script, so the page's CSP can
        # forbid them, audit 2); their addresses carry the build, so a browser keeps them
        # until the next update.
        text = PAGE_LINK.sub(
            lambda m: f'{m[1]}="/{m[2]}?v={page_build()}"', page.read_text(encoding="utf-8")
        )
        # The modules import each other by their plain address: the import map gives each
        # one the build too (ADR 0004). The CSP allows this one inline script by its hash.
        text = text.replace(
            '<script type="module"',
            f'<script type="importmap">{page_import_map()[0]}</script>\n<script type="module"',
            1,
        )
        return web.Response(text=text, content_type="text/html")

    async def page_file(self, request: web.Request) -> web.Response:
        """One script or style of the page: main.js, core/*, tabs/<tab>/* (1.28.0)."""
        name = request.path.lstrip("/")
        path = PANEL_STATIC / name
        if not PAGE_FILE.fullmatch(name) or not path.is_file():
            raise web.HTTPNotFound()
        text = path.read_text(encoding="utf-8")
        if name.endswith(".js"):
            text = text.replace("__PAGE_BUILD__", page_build())
        response = web.Response(
            text=text, content_type="text/javascript" if name.endswith(".js") else "text/css"
        )
        if request.query.get("v") == page_build():
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response
