"""The Translate button in Live chat and Map chat, and its Settings card (2.5.0)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import aiohttp
from aiohttp import web

from wabot import panel_translate
from wabot.panel_core import PANEL_USER, error, json_body

DEFAULT_SHORTCUTS = Path(__file__).parent / "assets" / "chat-shortcuts.txt"
# The request body may be 64 KB (create_app): 20,000 characters fit even in Chinese
# (3 bytes each). 100,000 could never arrive (tester report 2026-12-21).
GLOSSARY_MAX_CHARS = 20_000


def skipped_lines(text: str) -> int:
    """Lines of the shortcut list that are not used (wrong form, too long, a shortcut
    again): the save said nothing about them (tester report 2026-12-21)."""
    lines = [
        line
        for line in (text or "").splitlines()
        if line.strip() and line.split("|")[0].strip().lower() != "shortcut"
    ]
    return max(0, len(lines) - len(panel_translate.parse_glossary(text)))


class TranslateRoutes:
    """Mixed into Panel (wabot.panel), which holds the state these methods use."""

    def deepl_key(self) -> str:
        try:
            key = self.options().get("deepl_key")
        except sqlite3.Error:
            return ""
        return key if isinstance(key, str) and panel_translate.DEEPL_KEY.fullmatch(key) else ""

    def shortcuts_text(self) -> str:
        """The list saved in Settings; the built-in list until one is saved."""
        saved = self.options().get("deepl_glossary")
        if isinstance(saved, str):
            return saved
        try:
            return DEFAULT_SHORTCUTS.read_text(encoding="utf-8")
        except OSError:
            return ""

    async def chat_translate(self, request: web.Request) -> web.Response:
        """{"text"}: the message in the reader's page language. DeepL is asked once per
        message and language; the answer is kept in the message until its text changes."""
        room = self._room(request)
        key = self.deepl_key()
        if not key:
            return error("Translation is not set up.", 404)
        message = self._chat_message(request)
        if message is None:
            return error("Unknown message.", 404)
        text = message.get("text") or ""
        if not text.strip() or message.get("ping") or message.get("kill"):
            return error("This message has nothing to translate.", 400)
        lang = self.user_lang(request[PANEL_USER])
        kept = message.get("tr")
        if isinstance(kept, dict) and kept.get("src") == text and isinstance(kept.get(lang), str):
            return web.json_response({"text": kept[lang]})
        glossary_id = self.options().get("deepl_glossary_id")
        try:
            done = await panel_translate.translate(
                key, text, lang, glossary_id if isinstance(glossary_id, str) else None
            )
        except panel_translate.TranslateError as exc:
            return error(str(exc), 502)
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return error("DeepL does not answer right now.", 502)
        # The message may have been edited or removed while DeepL answered.
        if self._chat_message(request) is not message or message.get("text") != text:
            return web.json_response({"text": done})
        kept = message.get("tr")
        if not isinstance(kept, dict) or kept.get("src") != text:
            kept = {"src": text}
        kept[lang] = done
        message["tr"] = kept
        # Saved without a new chat version: nobody else's page has to load the chat again.
        self._save_chat_rows(room)
        return web.json_response({"text": done})

    async def translate_settings(self, request: web.Request) -> web.Response:
        options = self.options()
        key = self.deepl_key()
        answer = {
            "set": bool(key),
            "glossary": self.shortcuts_text(),
            "rows": len(panel_translate.parse_glossary(self.shortcuts_text())),
            "skipped": skipped_lines(self.shortcuts_text()),
            "glossary_on": bool(key and options.get("deepl_glossary_id")),
            "glossary_error": options.get("deepl_glossary_error") or "",
            "usage": None,
        }
        if key:
            try:
                answer["usage"] = await panel_translate.usage(key)
            except (panel_translate.TranslateError, aiohttp.ClientError, TimeoutError, ValueError):
                pass
        return web.json_response(answer)

    async def translate_settings_put(self, request: web.Request) -> web.Response:
        """{"key"?, "glossary"?, "remove"?}: a new key and/or a new shortcut list. An empty
        key keeps the saved one (tester report 2026-12-21); {"remove": true} turns the
        button off. Either change sends the list to DeepL again."""
        body = await json_body(request)
        if body.get("remove") is True:
            body["key"] = ""
        elif isinstance(body.get("key"), str) and not body["key"].strip():
            body.pop("key")  # nothing typed: the saved key stays
        if not set(body) & {"key", "glossary"}:
            return await self.translate_settings(request)
        if self.options_path is None:
            return error("Panel settings cannot be saved here.", 500)
        options = self.options()
        if "key" in body:
            key = body.get("key")
            if not isinstance(key, str) or (
                key.strip() and not panel_translate.DEEPL_KEY.fullmatch(key.strip())
            ):
                return error("This does not look like a DeepL API key.", 400)
            options["deepl_key"] = key.strip()
            options.pop("deepl_glossary_id", None)  # a glossary belongs to one account
        if "glossary" in body:
            text = body.get("glossary")
            if not isinstance(text, str) or len(text) > GLOSSARY_MAX_CHARS:
                return error(
                    f"The shortcut list can have at most {GLOSSARY_MAX_CHARS:,} characters.", 400
                )
            options["deepl_glossary"] = text
        key = options.get("deepl_key") or ""
        rows = panel_translate.parse_glossary(self.shortcuts_text_of(options))
        options.pop("deepl_glossary_error", None)
        if key and rows:
            try:
                options["deepl_glossary_id"] = await panel_translate.make_glossary(
                    key, rows, options.get("deepl_glossary_id")
                )
            except panel_translate.TranslateError as exc:
                options.pop("deepl_glossary_id", None)
                options["deepl_glossary_error"] = str(exc)
            except (aiohttp.ClientError, TimeoutError, ValueError):
                options.pop("deepl_glossary_id", None)
                options["deepl_glossary_error"] = "DeepL does not answer right now."
        elif not rows:
            options.pop("deepl_glossary_id", None)
        # The DeepL call can take a while: keep what others saved meanwhile and write back
        # only what this request changed (and the glossary made for the key it used).
        fresh = self.options()
        names = ["deepl_glossary_id", "deepl_glossary_error"]
        names += ["deepl_key"] if "key" in body else []
        names += ["deepl_glossary"] if "glossary" in body else []
        if (fresh.get("deepl_key") or "") != key and "key" not in body:
            names.remove("deepl_glossary_id")  # made for the old key: the newer save's stands
            names.remove("deepl_glossary_error")
        for name in names:
            if name in options:
                fresh[name] = options[name]
            else:
                fresh.pop(name, None)
        self.store.save_document("options", fresh)
        self.audit(request, "saved the chat translation settings")
        return await self.translate_settings(request)

    async def translate_test(self, request: web.Request) -> web.Response:
        """{"text", "lang"} from the Settings card: try the key and the shortcuts on a
        line without posting it in a chat. Nothing is kept."""
        key = self.deepl_key()
        if not key:
            return error("Translation is not set up.", 404)
        body = await json_body(request)
        text, lang = body.get("text"), body.get("lang")
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            return error("Write something to translate (at most 2000 characters).", 400)
        if lang not in panel_translate.TARGETS:
            return error("Unknown language.", 400)
        glossary_id = self.options().get("deepl_glossary_id")
        try:
            done = await panel_translate.translate(
                key, text, lang, glossary_id if isinstance(glossary_id, str) else None
            )
        except panel_translate.TranslateError as exc:
            return error(str(exc), 502)
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return error("DeepL does not answer right now.", 502)
        return web.json_response({"text": done})

    def shortcuts_text_of(self, options: dict) -> str:
        saved = options.get("deepl_glossary")
        return saved if isinstance(saved, str) else self.shortcuts_text()
