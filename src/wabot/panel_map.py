"""The Pochven map on the web page: its 27 systems, their gates and the notes people pin.

Systems, positions and gates come from the EVE static data (region 10000070, SDE of
2026-10-07). Positions are a flat, dotlan-like layout, not the 3D star positions.
"""

from __future__ import annotations

import re

# (system ID, name, Krai, x, y)
SYSTEMS = (
    (30001372, "Kino", "perun", 431, 40),
    (30000157, "Otela", "perun", 387, 83),
    (30001445, "Nalvula", "perun", 474, 83),
    (30005005, "Ignebaener", "perun", 344, 127),
    (30002737, "Konola", "perun", 518, 127),
    (30031392, "Komo", "perun", 301, 170),
    (30002079, "Krirald", "perun", 561, 170),
    (30010141, "Sakenta", "perun", 257, 214),
    (30000192, "Otanuomi", "perun", 605, 214),
    (30040141, "Urhinichi", "svarog", 648, 257),
    (30001413, "Nani", "svarog", 691, 301),
    (30002411, "Skarkon", "svarog", 735, 344),
    (30003495, "Raravoss", "svarog", 778, 387),
    (30003504, "Niarja", "svarog", 822, 431),
    (30002225, "Harva", "svarog", 735, 431),
    (30002770, "Tunudan", "svarog", 648, 431),
    (30000021, "Kuharah", "svarog", 561, 431),
    (30045328, "Ahtila", "svarog", 474, 431),
    (30020141, "Senda", "veles", 387, 431),
    (30000206, "Wirashoda", "veles", 301, 431),
    (30002652, "Ala", "veles", 214, 431),
    (30005029, "Vale", "veles", 127, 431),
    (30002702, "Archee", "veles", 40, 431),
    (30003046, "Angymonne", "veles", 83, 387),
    (30045329, "Ichoriya", "veles", 127, 344),
    (30002797, "Kaunokka", "veles", 170, 301),
    (30001381, "Arvasaras", "veles", 214, 257),
)
HOMES = ("Kino", "Niarja", "Archee")
KRAI = {"perun": "Krai Perun", "svarog": "Krai Svarog", "veles": "Krai Veles"}
# System and Krai names as the EVE client shows them in Chinese and Russian (SDE localized
# names via ref-data.everef.net, 2026-12-01). The page shows them on the map and swaps any of
# them in chat text for the reader's.
LOCAL_NAMES: dict[str, dict[str, str]] = {
    "zh": {
        "Kino": "吉诺",
        "Otela": "乌特拉",
        "Nalvula": "纳瓦拉",
        "Ignebaener": "伊杰巴尼尔",
        "Konola": "卡诺拉",
        "Komo": "克莫",
        "Krirald": "克里拉德",
        "Sakenta": "萨肯达",
        "Otanuomi": "欧塔诺米",
        "Urhinichi": "乌西里奇",
        "Nani": "拿尼",
        "Skarkon": "斯卡尔克恩",
        "Raravoss": "拉拉沃斯",
        "Niarja": "米亚尔加",
        "Harva": "哈洱瓦",
        "Tunudan": "图努但",
        "Kuharah": "库哈拉赫",
        "Ahtila": "艾特拉",
        "Senda": "森达",
        "Wirashoda": "维拉希达",
        "Ala": "埃拉",
        "Vale": "瓦勒",
        "Archee": "阿尔谢",
        "Angymonne": "安吉蒙勒",
        "Ichoriya": "伊切尼亚",
        "Kaunokka": "库瓦诺加",
        "Arvasaras": "埃瓦萨拉斯",
        "Krai Perun": "雷电裔边疆",
        "Krai Svarog": "熔火裔边疆",
        "Krai Veles": "暗泽裔边疆",
    },
    # The Russian client keeps the system names in Latin letters; only the Krai are translated.
    "ru": {
        "Kino": "Kino",
        "Otela": "Otela",
        "Nalvula": "Nalvula",
        "Ignebaener": "Ignebaener",
        "Konola": "Konola",
        "Komo": "Komo",
        "Krirald": "Krirald",
        "Sakenta": "Sakenta",
        "Otanuomi": "Otanuomi",
        "Urhinichi": "Urhinichi",
        "Nani": "Nani",
        "Skarkon": "Skarkon",
        "Raravoss": "Raravoss",
        "Niarja": "Niarja",
        "Harva": "Harva",
        "Tunudan": "Tunudan",
        "Kuharah": "Kuharah",
        "Ahtila": "Ahtila",
        "Senda": "Senda",
        "Wirashoda": "Wirashoda",
        "Ala": "Ala",
        "Vale": "Vale",
        "Archee": "Archee",
        "Angymonne": "Angymonne",
        "Ichoriya": "Ichoriya",
        "Kaunokka": "Kaunokka",
        "Arvasaras": "Arvasaras",
        "Krai Perun": "Перунов Край",
        "Krai Svarog": "Сварогов Край",
        "Krai Veles": "Велесов Край",
    },
}
# Stargates inside Pochven (each pair once).
GATES = (
    ("Kino", "Otela"),
    ("Kino", "Nalvula"),
    ("Otela", "Nalvula"),
    ("Otela", "Ignebaener"),
    ("Ignebaener", "Komo"),
    ("Komo", "Sakenta"),
    ("Sakenta", "Arvasaras"),
    ("Nalvula", "Konola"),
    ("Konola", "Krirald"),
    ("Krirald", "Otanuomi"),
    ("Otanuomi", "Urhinichi"),
    ("Urhinichi", "Nani"),
    ("Nani", "Skarkon"),
    ("Skarkon", "Raravoss"),
    ("Raravoss", "Niarja"),
    ("Raravoss", "Harva"),
    ("Harva", "Niarja"),
    ("Harva", "Tunudan"),
    ("Tunudan", "Kuharah"),
    ("Kuharah", "Ahtila"),
    ("Ahtila", "Senda"),
    ("Senda", "Wirashoda"),
    ("Wirashoda", "Ala"),
    ("Ala", "Vale"),
    ("Vale", "Archee"),
    ("Vale", "Angymonne"),
    ("Archee", "Angymonne"),
    ("Angymonne", "Ichoriya"),
    ("Ichoriya", "Kaunokka"),
    ("Kaunokka", "Arvasaras"),
)
NAMES = {name.lower(): name for _, name, *_ in SYSTEMS}

# Notes ---------------------------------------------------------------------------

NOTE_KINDS = ("hostile", "caution", "friendly", "info")
# Intel pings in the map chat (2026-12-01): a fixed list, so every reader sees the ping in
# their own page language. A ping can name a system and how many there are.
# Pochven rules (2026-12-01): no cynos, no capitals, so no hot drops; people come in through
# filaments and wormholes instead. List picked by the owner the same day.
PINGS = (
    "fight",
    "hostiles",
    "gatecamp",
    "bubbles",
    "tackled",
    "help",
    "reinforce",
    "scout",
    "fleet",
    "comehere",
    "retreat",
    "dockup",
    "clear",
    "left",
    "kill",
    "site",
    "sitetaken",
    # General alerts for everyone on the map, not about one system.
    "forming",
    "undock",
    "comms",
    "reship",
    "standdown",
    "pingfc",
)
GENERAL_PINGS = ("forming", "undock", "comms", "reship", "standdown", "pingfc")
# How a ping reads on Discord (1.17.1); the page has the same words in app.js PINGS.
PING_TEXT = {
    "fight": "⚔️ Fight",
    "hostiles": "🔴 Hostiles",
    "gatecamp": "🚧 Gate camp",
    "bubbles": "🫧 Bubbles on the gate",
    "tackled": "🎯 I'm tackled",
    "help": "🆘 Need help",
    "reinforce": "➕ Reinforcements needed",
    "scout": "👁️ Need a scout",
    "fleet": "🛡️ Our fleet",
    "comehere": "📢 Come here",
    "retreat": "🏃 Get out",
    "dockup": "🏠 Dock up",
    "clear": "✅ Clear",
    "left": "👋 Hostiles left",
    "kill": "🏆 Kill",
    "site": "📍 Site here",
    "sitetaken": "🏴‍☠️ Site taken by hostiles",
    "forming": "🚩 Fleet forming",
    "undock": "🚀 Undock now",
    "comms": "🎧 Get on comms",
    "reship": "🔧 Reship",
    "standdown": "🛑 Stand down",
    "pingfc": "⭐ FC ping",
    "zkill": "⚔️ Kills",
}


def ping_text(ping: dict) -> str:
    """ "**⚔️ Fight** · Kino → Arvi ×5", like the ping line on the page."""
    line = f"**{PING_TEXT.get(ping.get('kind'), '📡 Ping')}**"
    if ping.get("system"):
        line += f" · {ping['system']}"
    if ping.get("gate"):
        line += f" → {ping['gate']}"
    if ping.get("count"):
        line += f" ×{ping['count']}"
    return line


# The red ones: the same one about the same system at most once per person every
# LOUD_PING_SECONDS (fix plan 2026-12-01).
LOUD_PINGS = frozenset(
    {"fight", "hostiles", "gatecamp", "bubbles", "tackled", "help", "reinforce", "sitetaken"}
)
LOUD_PING_SECONDS = 10
# The other pings (scout, our fleet, clear...): the same one about the same system (and gate)
# from the same person once every QUIET_PING_SECONDS, so it is one card on Discord, not three.
QUIET_PING_SECONDS = 120
# These pings reach everyone on Discord with @everyone (2026-12-18, confirmed 2026-12-20:
# map pings do, the site reminder does not; Need help since 2026-12-23); the rest stay quiet.
EVERYONE_PINGS = frozenset({"fight", "help"})
# The colour of a ping card on Discord (2026-12-20): red alarms, amber calls, green all-clear,
# Discord's blurple for the general alerts.
PING_COLOURS = {
    **dict.fromkeys(LOUD_PINGS, 0xE0262E),
    **dict.fromkeys(("scout", "fleet", "comehere", "site", "retreat", "dockup"), 0xF2A93B),
    **dict.fromkeys(("clear", "left", "kill"), 0x23A55A),
    **dict.fromkeys(GENERAL_PINGS, 0x5865F2),
}
# Quick answers under a ping (2026-12-02), fitted to the ping: "Need a scout" gets
# "Sending scout", "Site here" gets "Taking the site" / "Coming to help". One per person.
ANSWERS_BY_KIND = {
    "fight": ("omw", "tackle", "cant"),
    "hostiles": ("omw", "checking", "cant"),
    "gatecamp": ("avoiding", "omw", "checking"),
    "bubbles": ("avoiding", "omw", "checking"),
    "tackled": ("omw", "tackle", "cant"),
    "help": ("omw", "tackle", "cant"),
    "reinforce": ("omw", "cant"),
    "scout": ("scouting", "cant"),
    "fleet": ("joining", "cant"),
    "comehere": ("omw", "cant"),
    "retreat": ("ok",),
    "dockup": ("ok",),
    "clear": ("ok",),
    "left": ("ok",),
    "kill": ("ok",),
    "site": ("taking", "helping"),
    "sitetaken": ("omw", "checking", "cant"),
    "forming": ("joining", "cant"),
    "undock": ("joining", "cant"),
    "comms": ("oncomms",),
    "reship": ("reshipping",),
    "standdown": ("ok",),
    "pingfc": ("ok",),
    "zkill": ("omw", "tackle", "checking", "cant"),
}
ALL_ANSWERS = tuple(dict.fromkeys(a for answers in ANSWERS_BY_KIND.values() for a in answers))


# The same answers as reactions on Discord (1.29.0): a reaction there is an answer here.
ANSWER_EMOJI = {
    "omw": "🚀",
    "checking": "👀",
    "cant": "❌",
    "tackle": "🎯",
    "taking": "🏴",
    "helping": "🛡️",
    "scouting": "🔭",
    "avoiding": "↩️",
    "joining": "➕",
    "oncomms": "🎧",
    "reshipping": "🔧",
    "ok": "👍",
}
# Their words, the same as on the page (pings.js PING_ANSWERS) and on the Discord buttons.
ANSWER_LABELS = {
    "omw": "On my way",
    "checking": "Checking",
    "cant": "Can't come",
    "tackle": "Sending tackle",
    "taking": "Taking the site",
    "helping": "Coming to help",
    "scouting": "Sending scout",
    "avoiding": "Avoiding it",
    "joining": "Joining",
    "oncomms": "On comms",
    "reshipping": "Reshipping",
    "ok": "Got it",
}


def answer_for_emoji(ping: dict | None, emoji: str) -> str | None:
    """The quick answer this emoji stands for under this ping, if any."""
    plain = emoji.replace("\ufe0f", "")
    return next(
        (a for a in answers_for(ping) if ANSWER_EMOJI[a].replace("\ufe0f", "") == plain), None
    )


def answers_for(ping: dict | None) -> tuple:
    return ANSWERS_BY_KIND.get((ping or {}).get("kind"), ("omw", "checking", "cant"))


# Pings that can sit on one gate of a system (2026-12-01): "gate camp in Kino on the
# Otela gate" instead of the whole system.
GATE_PINGS = ("gatecamp", "bubbles")
GATE_PAIRS = frozenset(frozenset(pair) for pair in GATES)
PING_MAX_COUNT = 999
NOTE_HOURS = (1, 3, 6, 24, 0)  # 0 = until someone removes it
NOTE_DEFAULT_HOURS = 6
NOTE_MAX_TEXT = 200
NOTE_KEEP = 300
NOTES_PER_SYSTEM = 20
NOTES_PER_USER = 30  # notes one account keeps on the map; admins are not capped (audit 5, 5A-2)


def layout() -> dict:
    """What the page needs to draw the map."""
    return {
        "systems": [
            {"id": sid, "name": name, "krai": krai, "x": x, "y": y, "home": name in HOMES}
            for sid, name, krai, x, y in SYSTEMS
        ],
        "gates": [list(pair) for pair in GATES],
        "krai": KRAI,
        "kinds": list(NOTE_KINDS),
        "hours": list(NOTE_HOURS),
        "default_hours": NOTE_DEFAULT_HOURS,
        "max_text": NOTE_MAX_TEXT,
    }


def system_name(value) -> str | None:
    return NAMES.get(value.strip().lower()) if isinstance(value, str) else None


def clean_note(value) -> str:
    """One line, printable, single spaces."""
    text = value if isinstance(value, str) else ""
    text = "".join(c if c.isprintable() else " " for c in text)
    return re.sub(r"\s+", " ", text).strip()


def valid_notes(data: dict) -> list[dict]:
    return [
        n
        for n in data.get("notes") or []
        if isinstance(n, dict)
        and type(n.get("id")) is int
        and n.get("system") in NAMES.values()
        and n.get("kind") in NOTE_KINDS
        and isinstance(n.get("text"), str)
        and (n.get("until") is None or type(n.get("until")) in (int, float))
    ]


def trim_notes(notes: list[dict], keep: int) -> list[dict]:
    """At most `keep` notes: the oldest notes that end anyway go first, permanent ones
    (no `until`) only when nothing else is left (audit 2)."""
    extra = len(notes) - keep
    if extra <= 0:
        return notes
    order = [n for n in notes if n.get("until")] + [n for n in notes if not n.get("until")]
    gone = {id(n) for n in order[:extra]}
    return [n for n in notes if id(n) not in gone]


def drop_expired(notes: list[dict], now: float) -> list[dict]:
    return [n for n in notes if not n.get("until") or n["until"] > now]


def clean_ping(value) -> dict | None:
    """{"kind", "system"?, "count"?} or None when it is not a valid ping."""
    if not isinstance(value, dict) or value.get("kind") not in PINGS:
        return None
    ping = {"kind": value["kind"]}
    if value.get("system") not in (None, "") and value["kind"] not in GENERAL_PINGS:
        name = system_name(value.get("system"))
        if name is None:
            return None
        ping["system"] = name
    if value.get("gate") not in (None, ""):
        # The gate in `system` that leads to `gate`; only for gate pings, only real gates.
        gate = system_name(value.get("gate"))
        if value["kind"] not in GATE_PINGS or "system" not in ping or gate is None:
            return None
        if frozenset((ping["system"], gate)) not in GATE_PAIRS:
            return None
        ping["gate"] = gate
    count = value.get("count")
    if count not in (None, 0):
        if type(count) is not int or not 1 <= count <= PING_MAX_COUNT:
            return None
        ping["count"] = count
    return ping
