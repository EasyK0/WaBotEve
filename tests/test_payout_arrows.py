"""Live: the payout time follows the EVE clock and ▲ ▼ change it a minute at a time (2.8.0)."""

from page_source import STATIC
from test_audit6_frontend import _function, _node, _translate, needs_node


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


@needs_node
def test_the_payout_time_moves_by_minutes_past_midnight_too():
    code = (
        "const pad = n => String(n).padStart(2, '0'); const eveNow = () => '14:32';"
        + _function("shiftTime")
        + ";console.log(JSON.stringify([shiftTime('14:32', 1), shiftTime('14:32', -1),"
        " shiftTime('23:59', 1), shiftTime('00:02', -5), shiftTime(' 9:05 ', 1), shiftTime('x', -2)]));"
    )
    assert _node(code) == ["14:33", "14:31", "00:00", "23:57", "09:06", "14:30"]


def test_the_payout_time_follows_the_clock_until_the_pilot_changes_it():
    script = read("tabs/live/live.js")
    tick = _function("tick")
    assert "!payoutValue && document.activeElement !== payout" in tick
    assert "payout.value = eveNow()" in tick
    field = _function("payoutField")
    # Wheel only on the selected field, so scrolling the page never changes the time.
    assert "document.activeElement !== input" in field and "{passive: false}" in field
    assert "'ArrowUp'" in field and "'ArrowDown'" in field
    assert "arrow('▲', '1 minute later', 1)" in field and "arrow('▼', '1 minute earlier', -1)" in field
    assert "if (!(active && active.mine)) payoutValue = '';" in script
    # A hold stops even when Live redraws the buttons mid-hold (no pointerup then).
    assert "if (!b.isConnected) return stop();" in field and "setPointerCapture" in field


@needs_node
def test_the_arrow_labels_are_translated():
    for lang in ("ru", "zh"):
        words = _translate(lang, ["1 minute later", "1 minute earlier"])
        assert words[0] != "1 minute later" and words[1] != "1 minute earlier"
