"""Chat translation through the DeepL API (2.5.0).

Nothing is translated by itself: a reader presses Translate on one message and the server
asks DeepL once per message and language, then keeps the answer in the message. The admin
saves the API key and a list of chat shortcuts ("gf", "o7", "scram" ...) in Settings; the
list goes to DeepL as a glossary, so EVE words come out the way players say them.
"""

from __future__ import annotations

import re

import aiohttp

from wabot import panel_map

# A DeepL key is a UUID; keys of the free plan end in ":fx" and use the free server.
DEEPL_KEY = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}(?::fx)?")
DEEPL_FREE = "https://api-free.deepl.com"
DEEPL_PRO = "https://api.deepl.com"
# The page languages and what DeepL calls them as a target.
TARGETS = {"en": "EN-GB", "zh": "ZH-HANS", "ru": "RU"}
# Glossary dictionaries name the base language; "zh" covers simplified Chinese.
GLOSSARY_LANGS = ("en", "zh", "ru")
GLOSSARY_NAME = "WaBot chat shortcuts"
GLOSSARY_MAX_ROWS = 1000
GLOSSARY_MAX_FIELD = 200
TIMEOUT = aiohttp.ClientTimeout(total=15)


class TranslateError(Exception):
    """DeepL said no; the text is what the reader sees."""


def base_url(key: str) -> str:
    return DEEPL_FREE if key.endswith(":fx") else DEEPL_PRO


def headers(key: str) -> dict:
    return {"Authorization": f"DeepL-Auth-Key {key}"}


def parse_glossary(text: str) -> list[tuple[str, str, str, str]]:
    """Rows "shortcut | EN | ZH | RU", one per line, as in the list of the group. The header line,
    empty lines and lines without all four parts are left out; a shortcut counts once
    (the first line wins), whatever its letter case."""
    rows, seen = [], set()
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 4 or not all(parts) or parts[0].lower() == "shortcut":
            continue
        if any(len(p) > GLOSSARY_MAX_FIELD or "\t" in p for p in parts):
            continue
        if parts[0].lower() in seen:
            continue
        seen.add(parts[0].lower())
        rows.append(tuple(parts))
        if len(rows) >= GLOSSARY_MAX_ROWS:
            break
    return rows


def dictionaries(rows) -> list[dict]:
    """One dictionary per language pair. A shortcut is written the same way in every
    language's chat, so each source language gets every shortcut, translated into the
    target's column. Pochven system names stay in Latin letters (DeepL wrote "Кино")."""
    column = {"en": 1, "zh": 2, "ru": 3}
    mine = {row[0].lower() for row in rows}
    systems = [name for _, name, *_ in panel_map.SYSTEMS if name.lower() not in mine]
    out = []
    for source in GLOSSARY_LANGS:
        for target in GLOSSARY_LANGS:
            if source == target:
                continue
            lines = [f"{row[0]}\t{row[column[target]]}" for row in rows]
            lines += [f"{name}\t{name}" for name in systems]
            out.append(
                {
                    "source_lang": source,
                    "target_lang": target,
                    "entries": "\n".join(lines),
                    "entries_format": "tsv",
                }
            )
    return out


async def _answer(response: aiohttp.ClientResponse) -> dict:
    if response.status == 456:
        raise TranslateError("The translation limit is reached.")
    if response.status in (401, 403):
        raise TranslateError("DeepL refused the API key.")
    if response.status == 429:
        raise TranslateError("Too many translations right now. Try again in a moment.")
    if response.status >= 400:
        detail = ""
        try:
            detail = str((await response.json(content_type=None)).get("message") or "")
        except (aiohttp.ContentTypeError, ValueError, AttributeError):
            pass
        raise TranslateError(f"DeepL answered {response.status}. {detail}".strip())
    if response.status == 204:
        return {}
    return await response.json(content_type=None)


# Chinese characters and Cyrillic letters tell the chat's three languages apart. DeepL's own
# guess fails on short chat lines ("o7 gf all" came back as Welsh, "brb 5 min, afk" as
# Turkmen) and then finds no glossary dictionary for that language.
CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
CYRILLIC = re.compile(r"[\u0400-\u04ff]")


def source_lang(text: str) -> str:
    if CJK.search(text):
        return "zh"
    if CYRILLIC.search(text):
        return "ru"
    return "en"


async def translate(key: str, text: str, lang: str, glossary_id: str | None) -> str:
    """`text` in the page language `lang`. A message already in that language comes back
    as it is, without a call."""
    source = source_lang(text)
    if source == lang:
        return text
    body = {"text": [text], "source_lang": source.upper(), "target_lang": TARGETS[lang]}
    if glossary_id:
        body["glossary_id"] = glossary_id
    async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
        async with session.post(
            base_url(key) + "/v2/translate", json=body, headers=headers(key)
        ) as response:
            payload = await _answer(response)
    try:
        return str(payload["translations"][0]["text"])
    except (KeyError, IndexError, TypeError) as exc:
        raise TranslateError("DeepL gave an answer the panel cannot read.") from exc


async def make_glossary(key: str, rows, old_id: str | None) -> str:
    """Sends the list to DeepL as one glossary and removes the one it replaces."""
    async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
        async with session.post(
            base_url(key) + "/v3/glossaries",
            json={"name": GLOSSARY_NAME, "dictionaries": dictionaries(rows)},
            headers=headers(key),
        ) as response:
            payload = await _answer(response)
        new_id = payload.get("glossary_id") if isinstance(payload, dict) else None
        if not isinstance(new_id, str) or not new_id:
            raise TranslateError("DeepL did not make the glossary.")
        if old_id and old_id != new_id:
            try:
                async with session.delete(
                    base_url(key) + f"/v3/glossaries/{old_id}", headers=headers(key)
                ) as response:
                    await _answer(response)
            except (TranslateError, aiohttp.ClientError, TimeoutError):
                pass  # an old glossary left on DeepL costs nothing
    return new_id


async def usage(key: str) -> dict:
    """{"used", "limit"} in characters, for Settings."""
    async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
        async with session.get(base_url(key) + "/v2/usage", headers=headers(key)) as response:
            payload = await _answer(response)
    used, limit = payload.get("character_count"), payload.get("character_limit")
    return {
        "used": used if type(used) is int else 0,
        "limit": limit if type(limit) is int else 0,
    }
