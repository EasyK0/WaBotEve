"""EVE apps: the public page at /apps with a fixed set of apps (2.6.0).

The list is fixed here; Settings can only hide an app and show it again. The page is
built on the server (no script), in English, Russian or Chinese.
"""

from __future__ import annotations

import html
from pathlib import Path

from wabot.panel_core import DEFAULT_LANG, LANGUAGES

PICTURES = Path(__file__).parent / "assets" / "apps"
TEMPLATE = Path(__file__).with_name("panel_static") / "apps.html"

GITHUB = "https://github.com/EasyK0/"

# Each app: name, picture, source repo, links (the first is the main button) and its text
# per language. Texts are for EVE players, so they use the game's own words.
APPS: tuple[dict, ...] = (
    {
        "id": "remapplanner",
        "name": "EVE Remap Planner",
        "picture": "remapplanner.jpg",
        "source": GITHUB + "EveRemapPlanner",
        "links": (
            ("open", "https://easyk0.github.io/EveRemapPlanner/"),
            ("exe", GITHUB + "EveRemapPlanner/releases/latest/download/EveRemapPlanner.exe"),
        ),
        "text": {
            "en": {
                "tagline": "The fastest remap for your skill plan or fit.",
                "how": (
                    "Paste a skill plan from the in-game planner, or an EFT fit from the game or Pyfa.",
                    "It tries every attribute spread (0, 1 or 2 remaps, +0 to +5 implants) and gives"
                    " you the remap that trains the plan fastest, with the queue in the right order"
                    " (Cybernetics first, prereqs never late).",
                    "Catches missing prereqs and suggests support skills. For a fit it shows what you"
                    " need for Minimum, Good or Elite.",
                    "One click copies the result back in the in-game skill plan format.",
                    "Runs in your browser: no login, no ESI, nothing is sent anywhere.",
                ),
                "open": "Open in browser",
                "exe": "Download .exe (Windows)",
                "note": "The .exe is the same page in its own window.",
            },
            "ru": {
                "tagline": "Самый быстрый ремап под твой скилл-план или фит.",
                "how": (
                    "Вставь скилл-план из игрового планировщика или EFT-фит из игры или Pyfa.",
                    "Перебирает все раскладки атрибутов (0, 1 или 2 ремапа, импланты +0…+5) и выдаёт"
                    " ремап, с которым план качается быстрее всего, а очередь ставит в правильном"
                    " порядке (Cybernetics первым, пререквизиты никогда не позже).",
                    "Находит забытые пререквизиты и советует саппорт-скиллы. Для фита показывает,"
                    " что нужно на Minimum, Good или Elite.",
                    "Одним кликом копирует результат обратно в формате игрового скилл-плана.",
                    "Работает в браузере: без логина, без ESI, никуда ничего не отправляет.",
                ),
                "open": "Открыть в браузере",
                "exe": "Скачать .exe (Windows)",
                "note": "Exe — та же страница в отдельном окне.",
            },
            "zh": {
                "tagline": "为你的技能计划或装配算出最快的属性重配。",
                "how": (
                    "粘贴游戏内技能规划器的技能计划，或游戏 / Pyfa 导出的 EFT 装配。",
                    "穷举所有属性分配（0、1 或 2 次重配，+0 到 +5 植入体），给出训练最快的方案，"
                    "并排好技能队列（先练 Cybernetics，前置技能永远在前）。",
                    "找出漏掉的前置技能并推荐辅助技能；装配可按 Minimum、Good、Elite 三档显示所需技能。",
                    "一键复制回游戏内技能计划格式。",
                    "完全在浏览器里运行：无需登录、不用 ESI、不上传任何数据。",
                ),
                "open": "在浏览器中打开",
                "exe": "下载 .exe（Windows）",
                "note": "exe 就是同一个页面的独立窗口版。",
            },
        },
    },
    {
        "id": "liveswitcher",
        "name": "LivePreviewSwitcher",
        "picture": "liveswitcher.jpg",
        "source": GITHUB + "LivePreviewSwitcher",
        "links": (
            ("download", GITHUB + "LivePreviewSwitcher/releases/latest"),
            ("other", GITHUB + "LivePreviewSwitcher/releases/tag/v1.5.2"),
        ),
        "text": {
            "en": {
                "tagline": "Live previews of every client for multiboxing, with system and DPS on each one.",
                "how": (
                    "A live thumbnail of every EVE client. Click one or hit its hotkey and that client"
                    " jumps to the front.",
                    "Each thumbnail shows the toon's current system (from Local) and live DPS (from"
                    " the combat logs).",
                    "Minimizes the clients you are not on; profiles keep the layout and hotkeys of each setup.",
                    "The Fleet pages do what PochvenFleetMaker does: kick and re-invite alts, groups,"
                    " saved layouts.",
                    "One key = one client. No input broadcasting, no automation: it only switches"
                    " windows, the way CCP allows.",
                    "Nothing to install: download the exe and run it. The settings file is made next to it.",
                ),
                "download": "Download (GitHub)",
                "other": "Old version (1.5.2)",
                "note": "On the release page: EVE-X-Preview.exe. Built on EVE-X-Preview by g0nzo83."
                " Windows may show a SmartScreen warning:"
                " More info, then Run anyway.",
            },
            "ru": {
                "tagline": "Живые превью всех окон для мультибокса, с системой и ДПС на каждом.",
                "how": (
                    "Живое превью каждого клиента EVE. Клик или хоткей — и этот клиент выходит на"
                    " передний план.",
                    "На каждом превью текущая система персонажа (из Local) и ДПС в реальном времени"
                    " (из комбат-логов).",
                    "Сворачивает неактивные окна; профили хранят расклад и хоткеи под каждый сетап.",
                    "Страницы Fleet умеют то же, что PochvenFleetMaker: кик и реинвайт альтов, группы,"
                    " сохранённые расклады.",
                    "Одна клавиша = одно окно. Никакого бродкаста и автоматизации: только"
                    " переключение окон, как разрешает CCP.",
                    "Ничего не устанавливается: скачал exe и запустил. Файл настроек появится рядом.",
                ),
                "download": "Скачать (GitHub)",
                "other": "Старая версия (1.5.2)",
                "note": "На странице релиза: EVE-X-Preview.exe. Основано на EVE-X-Preview от g0nzo83."
                " Windows может показать SmartScreen:"
                " «Подробнее», затем «Выполнить в любом случае».",
            },
            "zh": {
                "tagline": "多开用的客户端实时预览，每个缩略图都显示星系和 DPS。",
                "how": (
                    "为每个 EVE 客户端显示实时缩略图。点击或按快捷键，就切到那个客户端。",
                    "每个缩略图显示角色当前所在星系（读取本地频道）和实时 DPS（读取战斗日志）。",
                    "自动最小化不在操作的客户端；配置档为每套多开保存布局和快捷键。",
                    "Fleet 页面包含 PochvenFleetMaker 的全部功能：踢出和重新邀请小号、分组、保存的舰队布局。",
                    "一个按键 = 一个客户端。没有同步操作、没有自动化：只切换窗口，符合 CCP 的规定。",
                    "无需安装：下载 exe 直接运行，设置文件会生成在同一目录。",
                ),
                "download": "下载（GitHub）",
                "other": "旧版本（1.5.2）",
                "note": "在发布页面下载 EVE-X-Preview.exe。基于 g0nzo83 的 EVE-X-Preview。"
                "Windows 可能弹出 SmartScreen 提示：点“更多信息”，再点“仍要运行”。",
            },
        },
    },
    {
        "id": "fleetmaker",
        "name": "PochvenFleetMaker",
        "picture": "fleetmaker.jpg",
        "source": GITHUB + "PochvenFleetMaker",
        "links": (("download", GITHUB + "PochvenFleetMaker/releases/latest"),),
        "text": {
            "en": {
                "tagline": "Fleet boss tool for multibox packs: kick and re-invite alts in one click.",
                "how": (
                    "Log in your fleet boss toons once through EVE SSO. On Refresh the app finds"
                    " which one is boss.",
                    "See who is in fleet and which running clients are not. Tick pilots and Kick or"
                    " Invite, or Invite all with a hotkey.",
                    "Drop the extra alts before the site payout (12 cap) and pull them back right after.",
                    "Saved layouts: one button invites everyone straight into their wing and squad."
                    " Invited pilots land in the boss's wing, so one right click adds them all to the"
                    " watch list.",
                    "Official ESI only, it never touches the client. Each alt still clicks Accept itself.",
                ),
                "download": "Download (GitHub)",
                "note": "Windows. On the release page: the Setup .exe installer or the portable zip."
                " Only the boss toons need an ESI login.",
            },
            "ru": {
                "tagline": "Тулза для босса флота с мультибокс-паками: кик и реинвайт альтов в один клик.",
                "how": (
                    "Один раз залогинь своих боссов через EVE SSO. По Refresh приложение само найдёт,"
                    " кто сейчас босс.",
                    "Видно, кто во флоте и какие запущенные окна ещё нет. Отметь пилотов и жми Kick"
                    " или Invite, или Invite all по хоткею.",
                    "Выкидывай лишних альтов перед выплатой за сайт (лимит 12) и сразу возвращай обратно.",
                    "Сохранённые расклады: одна кнопка инвайтит всех прямо в их винг и сквад."
                    " Инвайченные попадают в винг босса, так что один правый клик добавляет всех в"
                    " вотчлист.",
                    "Только официальный ESI, клиент не трогает. Accept каждый альт жмёт сам.",
                ),
                "download": "Скачать (GitHub)",
                "note": "Windows. На странице релиза: установщик Setup .exe или portable zip."
                " ESI-логин нужен только боссам.",
            },
            "zh": {
                "tagline": "多开舰队的舰队老板工具：一键踢出、一键重新邀请小号。",
                "how": (
                    "用 EVE SSO 把你的舰队老板角色各登录一次。点 Refresh，程序自动找出谁是老板。",
                    "查看谁在舰队里、哪些已开的客户端还没进。勾选后 Kick 或 Invite，或用快捷键 Invite all。",
                    "站点结算前把多余的小号踢出（上限 12 人），结算后马上拉回来。",
                    "保存的舰队布局：一个按钮把所有人直接邀请到各自的联队和中队。"
                    "被邀请的人会进入老板的联队，右键一次就能把他们全部加入关注列表。",
                    "只用官方 ESI，不碰客户端。每个小号仍需自己点接受。",
                ),
                "download": "下载（GitHub）",
                "note": "Windows。发布页面上有 Setup .exe 安装版和便携版 zip。只有老板角色需要 ESI 登录。",
            },
        },
    },
)
APP_IDS = tuple(app["id"] for app in APPS)
# Apps a new install leaves hidden until an admin ticks them in Settings.
DEFAULT_HIDDEN: tuple[str, ...] = ()

PAGE_TEXT = {
    "en": {
        "title": "EVE apps",
        "intro": "Tools we use in Pochven, free to download. Windows unless said otherwise.",
        "how": "How it works",
        "source": "Source on GitHub",
        "login": "Members: log in",
        "pages": "Pages",
        "empty": "No apps here right now.",
        "footer": "Not made by or affiliated with CCP. EVE Online is a trademark of CCP hf.",
    },
    "ru": {
        "title": "Приложения для EVE",
        "intro": "Тулзы, которыми мы пользуемся в Почвене, бесплатно. Для Windows, если не сказано иначе.",
        "how": "Как это работает",
        "source": "Код на GitHub",
        "login": "Для своих: вход",
        "pages": "Страницы",
        "empty": "Пока здесь нет приложений.",
        "footer": "Не связано с CCP. EVE Online — товарный знак CCP hf.",
    },
    "zh": {
        "title": "EVE 工具",
        "intro": "我们在 Pochven 用的工具，免费下载。除非另有说明，均为 Windows 版。",
        "how": "使用说明",
        "source": "GitHub 源码",
        "login": "成员登录",
        "pages": "页面",
        "empty": "目前没有可用的工具。",
        "footer": "与 CCP 无关。EVE Online 是 CCP hf. 的商标。",
    },
}


def page_lang(query: str | None, accept_language: str) -> str:
    """?lang= first, then the browser's most wanted language the page has (its q=), else
    English. "ru;q=0" means "not Russian"."""
    if query in LANGUAGES:
        return query
    best, best_q = DEFAULT_LANG, 0.0
    for part in accept_language.split(","):
        code, *params = part.split(";")
        code = code.strip().lower()[:2]
        weight = 1.0
        for param in params:
            name, _, value = param.strip().partition("=")
            if name.strip().lower() == "q":
                try:
                    weight = float(value)
                except ValueError:
                    weight = 0.0
        if code in LANGUAGES and weight > best_q:
            best, best_q = code, weight
    return best


def hidden_apps(options: dict) -> list[str]:
    saved = options.get("apps_hidden")
    if isinstance(saved, list):
        return [name for name in saved if name in APP_IDS]
    return list(DEFAULT_HIDDEN)


def cards(lang: str, hidden: list[str]) -> str:
    """The intro and one card per shown app, for the public page. Built from the fixed
    texts above, escaped. tab_data() gives the panel tab the same cards as data."""
    esc = html.escape
    words = PAGE_TEXT[lang]
    out = [f'<p class="muted apps-intro">{esc(words["intro"])}</p>']
    for app in APPS:
        if app["id"] in hidden:
            continue
        text = app["text"][lang]
        buttons = "".join(
            f'<a class="btn{"" if i == 0 else " secondary"}" href="{esc(url)}"'
            f' rel="noopener noreferrer">{esc(text[key])}</a>'
            for i, (key, url) in enumerate(app["links"])
        )
        how = "".join(f"<li>{esc(line)}</li>" for line in text["how"])
        out.append(
            f'<article class="card app" id="app-{app["id"]}">'
            f'<img src="/apps/img/{app["picture"]}" alt="{esc(app["name"])}" loading="lazy">'
            f'<div class="body"><h3 translate="no">{esc(app["name"])}</h3>'
            f'<p class="tagline">{esc(text["tagline"])}</p>'
            f'<p class="label">{esc(words["how"])}</p><ul>{how}</ul>'
            f'<div class="links">{buttons}</div>'
            f'<p class="muted small">{esc(text["note"])}'
            f' · <a href="{esc(app["source"])}" rel="noopener noreferrer">{esc(words["source"])}</a></p>'
            f"</div></article>"
        )
    if len(out) == 1:
        out.append(f'<p class="muted">{esc(words["empty"])}</p>')
    out.append(f'<p class="muted small apps-footer">{esc(words["footer"])}</p>')
    return "".join(out)


def tab_data(lang: str, hidden: list[str]) -> dict:
    """The same cards as data, for the EVE apps tab inside the panel (built there with el())."""
    words = PAGE_TEXT[lang]
    return {
        "words": {
            key: words[key] for key in ("title", "intro", "how", "source", "empty", "footer")
        },
        "apps": [
            {
                "id": app["id"],
                "name": app["name"],
                "picture": "/apps/img/" + app["picture"],
                "source": app["source"],
                "tagline": app["text"][lang]["tagline"],
                "how": list(app["text"][lang]["how"]),
                "note": app["text"][lang]["note"],
                "links": [
                    {"label": app["text"][lang][key], "url": url} for key, url in app["links"]
                ],
            }
            for app in APPS
            if app["id"] not in hidden
        ],
    }


def render(lang: str, hidden: list[str]) -> str:
    """The public page for visitors: the site's frame, with only this page and Log in."""
    esc = html.escape
    words = PAGE_TEXT[lang]
    langs = " · ".join(
        f"<b>{esc(name)}</b>" if code == lang else f'<a href="/apps?lang={code}">{esc(name)}</a>'
        for code, name in LANGUAGES.items()
    )
    page = TEMPLATE.read_text(encoding="utf-8")
    for key, value in {
        # Like the panel page (i18n.js): Chinese is zh-CN.
        "LANG": "zh-CN" if lang == "zh" else lang,
        "TITLE": esc(words["title"]),
        "INTRO": esc(words["intro"]),
        "LOGIN": esc(words["login"]),
        "PAGES": esc(words["pages"]),
        "LANGS": langs,
        "APPS": cards(lang, hidden),
    }.items():
        page = page.replace("{{" + key + "}}", value)
    return page
