"""Kortes Desktop "Lives agendadas": a saved channel's live is cut as soon as it starts."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.live.capture import looks_offline, schedulable_live_url, youtube_channel_live_url
from src.services import live_schedule
from src.services.live_schedule import check_schedule, within_hours

NOW = datetime(2026, 12, 20, 21, 0, tzinfo=timezone.utc)


def test_links_that_can_be_scheduled():
    assert schedulable_live_url("https://twitch.tv/gaules?x=1") == "https://www.twitch.tv/gaules"
    assert schedulable_live_url("https://www.twitch.tv/gaules/videos") == "https://www.twitch.tv/gaules"
    assert schedulable_live_url("kick.com/foo") is None  # no scheme: not a link
    assert schedulable_live_url("https://kick.com/foo") == "https://kick.com/foo"
    assert schedulable_live_url("https://www.youtube.com/@canal") == "https://www.youtube.com/@canal/live"
    assert schedulable_live_url("https://youtube.com/@canal/videos") == "https://www.youtube.com/@canal/live"
    assert schedulable_live_url("https://www.youtube.com/@canal/live") == "https://www.youtube.com/@canal/live"
    assert schedulable_live_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ") is None
    assert schedulable_live_url("https://www.twitch.tv/directory") is None
    assert schedulable_live_url("https://vimeo.com/123") is None


def test_a_youtube_channel_page_means_its_live():
    assert youtube_channel_live_url("https://www.youtube.com/channel/UCabc") == "https://www.youtube.com/channel/UCabc/live"
    assert youtube_channel_live_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ") is None
    assert youtube_channel_live_url("https://www.twitch.tv/x") is None


def test_offline_errors_are_recognised():
    assert looks_offline(RuntimeError("ERROR: [twitch:stream] gaules: The channel is not currently live"))
    assert not looks_offline(RuntimeError("HTTP Error 403: Forbidden"))


@pytest.mark.parametrize(
    "hours,hour,inside",
    [
        ((None, None), 3, True),
        ((18, 23), 20, True),
        ((18, 23), 23, False),
        ((18, 2), 23, True),
        ((18, 2), 1, True),
        ((18, 2), 12, False),
        ((5, 5), 12, True),
    ],
)
def test_watch_hours(hours, hour, inside):
    assert within_hours(*hours, hour) is inside


def _schedule(**extra):
    return {
        "id": "s1", "user_id": "u1", "url": "https://www.twitch.tv/canal",
        "options": {"clip_duration": "long", "output_format": "vertical_gameplay"},
        "hours_from": None, "hours_to": None, "task_status": None,
        "last_stream_id": None, "last_started_at": None, **extra,
    }


class Recorder:
    def __init__(self):
        self.calls = []

    async def __call__(self, schedule_id, **values):
        self.calls.append(values)


async def _run(schedule, stream=None, create=None, now=NOW):
    recorded = Recorder()
    created = []

    async def probe(url):
        probe.called = True
        return stream

    probe.called = False

    async def default_create(user_id, data):
        created.append((user_id, data))
        return {"task_id": "t-new"}

    state = await check_schedule(
        schedule, now=now, probe=probe, create=create or default_create, record=recorded
    )
    return state, recorded.calls[-1], created, probe.called


@pytest.mark.asyncio
async def test_an_offline_channel_keeps_waiting():
    state, record, created, _ = await _run(_schedule())
    assert state == "waiting" and not created
    assert record["next_check_seconds"] == live_schedule.CHECK_SECONDS


@pytest.mark.asyncio
async def test_a_channel_that_goes_live_starts_its_task_with_the_saved_options():
    stream = SimpleNamespace(stream_id="4242", title="Live")
    state, record, created, _ = await _run(_schedule(), stream=stream)
    assert state == "live"
    assert created == [(
        "u1",
        {
            "clip_duration": "long", "output_format": "vertical_gameplay",
            "source": {"url": "https://www.twitch.tv/canal", "title": None}, "live": True,
        },
    )]
    assert record["task_id"] == "t-new" and record["stream_id"] == "4242"


@pytest.mark.asyncio
async def test_a_live_being_cut_is_not_probed_again():
    state, _, created, probed = await _run(_schedule(task_status="processing"), stream=object())
    assert state == "live" and not created and not probed


@pytest.mark.asyncio
async def test_a_live_stopped_by_hand_is_not_started_again():
    stream = SimpleNamespace(stream_id="4242")
    state, _, created, _ = await _run(_schedule(last_stream_id="4242", task_status="completed"), stream=stream)
    assert state == "cut" and not created
    # The next broadcast has a new id: it is cut.
    state, _, created, _ = await _run(
        _schedule(last_stream_id="4242", task_status="completed"), stream=SimpleNamespace(stream_id="5000")
    )
    assert state == "live" and created


@pytest.mark.asyncio
async def test_without_a_stream_id_a_recent_start_counts_as_the_same_live():
    stream = SimpleNamespace(stream_id=None)
    recent = _schedule(task_status="cancelled", last_started_at=NOW - timedelta(hours=1))
    state, _, created, _ = await _run(recent, stream=stream)
    assert state == "cut" and not created
    old = _schedule(task_status="completed", last_started_at=NOW - timedelta(hours=20))
    state, _, created, _ = await _run(old, stream=stream)
    assert state == "live" and created


@pytest.mark.asyncio
async def test_outside_the_watch_hours_nothing_is_probed():
    state, _, created, probed = await _run(_schedule(hours_from=8, hours_to=12), stream=object())
    assert state == "offhours" and not created and not probed


@pytest.mark.asyncio
async def test_no_free_cuts_left_waits_half_an_hour_and_says_why():
    async def refuse(user_id, data):
        raise HTTPException(status_code=402, detail="Seus cortes grátis acabaram.")

    state, record, _, _ = await _run(_schedule(), stream=SimpleNamespace(stream_id="1"), create=refuse)
    assert state == "error"
    assert record["error"] == "Seus cortes grátis acabaram."
    assert record["next_check_seconds"] == live_schedule.NO_CUTS_RETRY_SECONDS


@pytest.mark.asyncio
async def test_a_live_that_ends_between_the_two_looks_keeps_waiting():
    async def gone(user_id, data):
        raise HTTPException(status_code=422, detail={"code": "LIVE_NOT_ON_AIR", "message": "x"})

    state, record, _, _ = await _run(_schedule(), stream=SimpleNamespace(stream_id="1"), create=gone)
    assert state == "waiting" and record.get("error") is None


@pytest.mark.asyncio
async def test_the_cron_reads_the_saved_account_before_starting(monkeypatch):
    # The worker only knows the signed-in account after loading app_settings:
    # without it every scheduled live failed as "Entre na sua conta do Kortes".
    from src import database, runtime_settings
    from src.repositories.live_schedule_repository import LiveScheduleRepository

    calls: list[str] = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    async def due(db):
        return [{"id": "s1", "url": "https://www.twitch.tv/canal"}]

    async def load(db):
        calls.append("load")

    async def check(schedule):
        calls.append("check")
        return "live"

    monkeypatch.setattr(database, "AsyncSessionLocal", Session)
    monkeypatch.setattr(LiveScheduleRepository, "due", staticmethod(due))
    monkeypatch.setattr(runtime_settings, "load_runtime_settings_cache", load)
    monkeypatch.setattr(live_schedule, "check_schedule", check)

    await live_schedule.check_live_schedules({})
    assert calls == ["load", "check"]


@pytest.mark.asyncio
@pytest.mark.parametrize("stream_id", ["4242", None])
@pytest.mark.parametrize("status,resumed", [("error", True), ("cancelled", False), ("completed", False)])
async def test_only_a_live_that_failed_is_tried_again(stream_id, status, resumed):
    calls = []

    async def probe(url):
        return SimpleNamespace(stream_id=stream_id)

    async def resume(task_id):
        calls.append(task_id)

    async def create(user_id, data):
        raise AssertionError("the same broadcast must not get a second task")

    schedule = _schedule(
        last_stream_id=stream_id, last_task_id="t-old", task_status=status, last_started_at=NOW - timedelta(minutes=5)
    )
    state = await check_schedule(schedule, now=NOW, probe=probe, create=create, record=Recorder(), resume=resume)
    assert calls == (["t-old"] if resumed else [])
    assert state == ("live" if resumed else "cut")
