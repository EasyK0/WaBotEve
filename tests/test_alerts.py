import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from wabot.alerts import (
    ALERT_COOLDOWN_SECONDS,
    OUTAGE_ALERT_SECONDS,
    AdminAlerts,
    parse_alerts,
)
from wabot.models import Timer
from wabot.queue import DeliveryQueue
from wabot.transport import Delivery, PermanentDeliveryError


def make_timer(**changes):
    values = dict(
        id=1,
        interaction_id="100",
        guild_id="10",
        channel_id="20",
        author_id="30",
        author_name="Pilot",
        system="kino",
        payout_at=0,
        due_at=1380,
        created_at=1,
        next_attempt_at=1380,
    )
    return Timer(**(values | changes))


class MemoryRepository:
    def __init__(self, *timers):
        self.rows = {timer.id: timer for timer in timers}

    async def recover_sending(self):
        recovered = [t.id for t in self.rows.values() if t.status == "sending"]
        for timer_id in recovered:
            self.rows[timer_id] = replace(self.rows[timer_id], status="delivery_unknown")
        return recovered

    async def claim_next_due(self, now):
        for timer in self.rows.values():
            if timer.status in {"pending", "retry"} and timer.due_at <= now:
                timer = replace(timer, status="sending", attempt_count=timer.attempt_count + 1)
                self.rows[timer.id] = timer
                return timer
        return None

    async def update_delivery(self, timer_id, status, **changes):
        self.rows[timer_id] = replace(self.rows[timer_id], status=status)


class Sender:
    def __init__(self, error=None):
        self.error = error

    async def send(self, timer, *, delayed):
        if self.error is not None:
            raise self.error
        return Delivery("500")


def alerts(admin="900", clock=None):
    client = Mock()
    user = Mock()
    user.dm_channel = None
    user.create_dm = AsyncMock(return_value=SimpleNamespace(id=4242))
    client.get_user.return_value = user
    sender = Mock()
    sender.post_message = AsyncMock()
    now = clock or [1000.0]
    return AdminAlerts(client, admin, sender, clock=lambda: now[0]), sender, now


def test_parse_alerts_admin_id():
    assert parse_alerts(None).admin_user_id is None
    assert parse_alerts({"admin_user_id": None}).admin_user_id is None
    assert parse_alerts({"admin_user_id": ""}).admin_user_id is None
    assert parse_alerts({"admin_user_id": "123"}).admin_user_id == "123"
    # The alerts channel of the first betas is ignored, not an error.
    assert parse_alerts({"channel_id": "123"}).admin_user_id is None
    for bad in ({"admin_user_id": "abc"}, {"channel": "1"}, "123"):
        with pytest.raises(ValueError):
            parse_alerts(bad)


async def test_alert_never_pings_and_repeats_at_most_every_30_minutes():
    notifier, sender, now = alerts()
    assert await notifier.send("backup", "The backup failed.")
    # The alert goes to the admin's direct-message channel.
    assert sender.post_message.call_args.args[0] == "4242"
    payload = sender.post_message.call_args.args[1]
    assert payload["allowed_mentions"] == {
        "parse": [],
        "users": [],
        "roles": [],
        "replied_user": False,
    }
    assert "The backup failed." in payload["content"]
    assert sender.post_message.call_args.kwargs == {"retry_server_errors": False}
    now[0] += ALERT_COOLDOWN_SECONDS - 1
    assert not await notifier.send("backup", "The backup failed.")
    assert await notifier.send("other", "Something else.")
    now[0] += 1
    assert await notifier.send("backup", "The backup failed.")
    assert sender.post_message.await_count == 3


async def test_empty_channel_turns_alerts_off():
    notifier, sender, _ = alerts(admin=None)
    assert not await notifier.send("x", "text")
    notifier.notify("x", "text")
    await notifier.drain()
    sender.post_message.assert_not_called()


async def test_unknown_admin_or_closed_dms_send_nothing():
    import discord

    notifier, sender, _ = alerts()
    notifier.client.get_user.return_value = None
    notifier.client.fetch_user = AsyncMock(side_effect=discord.NotFound(Mock(status=404), "x"))
    assert not await notifier.send("x", "text")
    sender.post_message.assert_not_called()


async def test_dm_channel_is_opened_once_and_reopened_after_a_failure():
    notifier, sender, _ = alerts()
    user = notifier.client.get_user.return_value
    assert await notifier.send("a", "one")
    assert await notifier.send("b", "two")
    assert user.create_dm.await_count == 1
    sender.post_message.side_effect = PermanentDeliveryError("closed")
    assert not await notifier.send("c", "three")
    sender.post_message.side_effect = None
    assert await notifier.send("d", "four")
    assert user.create_dm.await_count == 2


async def test_failed_delivery_is_logged_not_raised():
    notifier, sender, _ = alerts()
    sender.post_message.side_effect = PermanentDeliveryError("no")
    assert not await notifier.send("x", "text")


async def test_outage_alert_after_15_minutes_and_one_recovery_message():
    notifier, sender, now = alerts()
    notifier.failure("market", "Market reports")
    now[0] += OUTAGE_ALERT_SECONDS - 1
    notifier.failure("market", "Market reports")
    await notifier.drain()
    sender.post_message.assert_not_called()
    now[0] += 1
    notifier.failure("market", "Market reports")
    notifier.failure("market", "Market reports")
    await notifier.drain()
    assert sender.post_message.await_count == 1
    assert "has not worked for 15 minutes" in sender.post_message.call_args.args[1]["content"]
    notifier.success("market", "Market reports")
    notifier.success("market", "Market reports")
    await notifier.drain()
    assert sender.post_message.await_count == 2
    assert "works again" in sender.post_message.call_args.args[1]["content"]


async def test_short_outage_sends_nothing():
    notifier, sender, now = alerts()
    notifier.failure("pvp", "Killfeed")
    now[0] += 60
    notifier.success("pvp", "Killfeed")
    now[0] += OUTAGE_ALERT_SECONDS
    notifier.failure("pvp", "Killfeed")
    await notifier.drain()
    sender.post_message.assert_not_called()


def test_queue_reports_skipped_failed_and_unknown_reminders():
    async def scenario():
        problems = []
        late = make_timer(id=1, due_at=1000, next_attempt_at=1000)
        failing = make_timer(id=2, interaction_id="101", due_at=1380, next_attempt_at=1380)
        stuck = make_timer(id=3, interaction_id="102", status="sending")
        repository = MemoryRepository(late, failing, stuck)
        worker = DeliveryQueue(
            repository,
            Sender(error=PermanentDeliveryError("Channel missing.")),
            clock=lambda: 1380,
            on_problem=lambda *args: problems.append(args),
        )
        while await worker.run_once():
            pass
        return problems

    problems = asyncio.run(scenario())
    assert [(timer_id, status) for timer_id, _, status, _ in problems] == [
        (3, "delivery_unknown"),
        (1, "skipped_expired"),
        (2, "failed"),
    ]
    assert problems[2][3] == "Channel missing."


def test_parse_alert_channels():
    from wabot.alerts import AlertSettings, parse_alerts

    assert parse_alerts(None) == AlertSettings()
    settings = parse_alerts(
        {"admin_user_id": "123", "log_channel_id": "456", "list_channel_id": "789"}
    )
    assert settings == AlertSettings("123", "456", "789")
    assert settings.to_json() == {
        "admin_user_id": "123",
        "log_channel_id": "456",
        "list_channel_id": "789",
    }
    # Without channels the saved object is the same as before 2.3.0.
    assert parse_alerts({"admin_user_id": "123", "log_channel_id": ""}).to_json() == {
        "admin_user_id": "123"
    }
    for bad in ({"log_channel_id": "abc"}, {"list_channel_id": 5}):
        with pytest.raises(ValueError):
            parse_alerts(bad)


def channel_alerts(admin="900", log="77", listed=None):
    notifier, sender, now = alerts(admin)
    notifier.log_channel_id = log
    notifier.list_channel_id = listed
    return notifier, sender, now


async def test_alert_goes_to_dm_and_log_channel_once_per_30_minutes():
    notifier, sender, now = channel_alerts()
    assert await notifier.send("backup", "The backup failed.")
    targets = [c.args[0] for c in sender.post_message.call_args_list]
    assert targets == ["4242", "77"]
    for call in sender.post_message.call_args_list:
        assert call.args[1]["allowed_mentions"]["parse"] == []
    now[0] += ALERT_COOLDOWN_SECONDS - 1
    assert not await notifier.send("backup", "The backup failed.")
    assert sender.post_message.await_count == 2


async def test_log_channel_alone_turns_alerts_on():
    notifier, sender, _ = channel_alerts(admin=None)
    assert notifier.enabled
    assert await notifier.send("backup", "The backup failed.")
    assert [c.args[0] for c in sender.post_message.call_args_list] == ["77"]


async def test_alert_to_own_channel_replaces_log_channel():
    notifier, sender, _ = channel_alerts(listed="88")
    assert await notifier.send("roster-check", "New pack.", channel_id=notifier.list_channel_id)
    assert [c.args[0] for c in sender.post_message.call_args_list] == ["4242", "88"]


async def test_failed_channel_post_keeps_dm_working():
    notifier, sender, _ = channel_alerts()

    async def post(channel, payload, **kwargs):
        if channel == "77":
            raise PermanentDeliveryError("missing access")

    sender.post_message.side_effect = post
    assert await notifier.send("backup", "The backup failed.")
    assert notifier._dm_channel_id == "4242"


async def test_no_target_sends_nothing():
    notifier, sender, _ = channel_alerts(admin=None, log=None, listed="88")
    assert not await notifier.send("backup", "The backup failed.")
    sender.post_message.assert_not_awaited()


def test_parse_7_62_in_pochven_switch():
    from wabot.alerts import parse_alerts

    assert parse_alerts({"list_pochven": True}).list_pochven is True
    assert parse_alerts({}).list_pochven is False
    with pytest.raises(ValueError):
        parse_alerts({"list_pochven": "yes"})
