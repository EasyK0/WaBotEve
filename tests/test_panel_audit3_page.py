"""Audit 3, package 13: what the page loads (translations with the build, every server
message translated) and the phone map limits in the page script."""

import ast
import json
import re
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
from page_source import page_script
from panel_accounts import store_at

from wabot.desktop_support import json_bytes
from wabot.panel import Panel, create_app
from wabot.panel_core import set_user
from wabot.panel_routes_page import page_build

SRC = Path(__file__).resolve().parents[1] / "src" / "wabot"
STATIC = SRC / "panel_static"
# Messages only a broken client or a broken server ever sees.
NOT_FOR_PEOPLE = {"not an object", "Missing panel header.", "Invalid panel accounts file."}


async def start(tmp_path):
    (tmp_path / "config.json").write_bytes(json_bytes({"guild_ids": ["111111111111111111"]}))
    set_user(store_at(tmp_path / "auth.json"), "boss", "long enough password", admin=True)
    panel = Panel(
        config_path=tmp_path / "config.json",
        log_path=tmp_path / "wabot.log",
        auth_path=tmp_path / "auth.json",
        control_path=tmp_path / "request",
        show_status=lambda service: None,
    )
    client = TestClient(TestServer(create_app(panel)))
    await client.start_server()
    return client


async def test_translations_carry_the_page_build(tmp_path):
    client = await start(tmp_path)
    try:
        script = await (await client.get("/core/i18n.js")).text()
        assert "__PAGE_BUILD__" not in script
        assert f"const I18N_BUILD = '{page_build()}'" in script
        fresh = await client.get(f"/i18n/ru.json?v={page_build()}")
        assert fresh.status == 200 and "immutable" in fresh.headers["Cache-Control"]
        plain = await client.get("/i18n/ru.json")
        assert plain.headers["Cache-Control"] == "no-cache"
        old = await client.get("/i18n/ru.json?v=000000000000")
        assert old.headers["Cache-Control"] == "no-cache"
    finally:
        await client.close()


def _template(node: ast.expr, n: list[int]) -> str:
    """The message text with every part not written out in the code as {0}, {1}, …: the
    f-string fields and the values glued on with + (audit 4, F-2)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(_template(value, n) for value in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _template(node.left, n) + _template(node.right, n)
    n[0] += 1
    return f"{{{n[0] - 1}}}"


def _server_messages() -> set[str]:
    found = set()
    # servers.py: the panel answers its ValueErrors (apply_server) with error(str(exc)).
    names = ("panel.py", "panel_push.py", "panel_market.py", "panel_link.py", "panel_map.py", "servers.py")
    names += ("panel_core.py", *sorted(p.name for p in SRC.glob("panel_routes_*.py")))
    for name in names:
        for node in ast.walk(ast.parse((SRC / name).read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if func not in ("error", "ValueError"):
                continue
            first = node.args[0]
            if isinstance(first, (ast.Constant, ast.JoinedStr, ast.BinOp)):
                text = _template(first, [0])
                if re.search(r"[A-Za-z]", re.sub(r"\{\d\}", "", text)):
                    found.add(text)
    return found - NOT_FOR_PEOPLE


def test_every_server_message_has_a_translation():
    def key(text):
        return re.sub(r"\s+", " ", text).strip()

    for lang in ("ru", "zh"):
        words = json.loads((STATIC / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        exact = {key(k) for k in words}
        patterns = [
            re.compile("^" + "(.+?)".join(map(re.escape, re.split(r"\{\d\}", key(k)))) + "$")
            for k in words
            if re.search(r"\{\d\}", k)
        ]
        missing = []
        for message in _server_messages():
            text = key(message)
            sample = re.sub(r"\{\d\}", "7", text)
            if text not in exact and not any(p.match(sample) for p in patterns):
                missing.append(text)
        assert not missing, (lang, missing)


def test_the_map_zooms_out_far_enough_for_a_small_phone():
    script = page_script()
    assert "MAP_MIN_K = 0.1" in script
    assert "Math.max(0.2, " not in script  # every zoom path uses the same limit
