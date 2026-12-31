import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest

from src.ai import ClipAdjustment
from src.config import Config
from src.services.clip_source import ClipSource
from src.services.task_service import TaskService


@pytest.fixture
def service(tmp_path, monkeypatch):
    @asynccontextmanager
    async def transaction(_db, _task_id):
        yield

    monkeypatch.setattr("src.repositories.edit_transaction.task_edit_transaction", transaction)
    config = Config()
    config.temp_dir = str(tmp_path)
    timing = tmp_path / "abc123DEF45.mp4"
    words = [{"text": w, "start": s * 1000, "end": s * 1000 + 500} for s, w in [(595, "antes"), (600, "começo"), (640, "fim.")]]
    timing.with_suffix(".transcript_cache.json").write_text(json.dumps({"words": words}))
    clip = {
        "id": "clip-1", "task_id": "task-1", "clip_order": 2, "file_path": str(tmp_path / "clip.mp4"),
        "start_time": "10:00", "end_time": "10:40", "text": "começo fim.", "hook_title": "Antigo",
    }
    svc = TaskService(db=None, config=config)
    svc.clip_repo.get_clip_by_id = AsyncMock(return_value=clip)
    svc.clip_repo.update_clip = AsyncMock()
    svc.clip_repo.update_clip_hook_title = AsyncMock()
    svc.task_repo.get_task_by_id = AsyncMock(return_value={"source_url": "https://youtu.be/abc123DEF45", "source_type": "youtube"})
    svc._load_task_source_settings = AsyncMock(return_value={"output_format": "vertical", "add_subtitles": True, "hook_intro": True})
    svc._get_clip_source_ranges = lambda _clip: [(600.0, 640.0)]
    svc._clip_source_for_task = AsyncMock(return_value=ClipSource(timing))
    svc.video_service.create_single_clip = AsyncMock(return_value={
        "filename": "new.mp4", "path": str(tmp_path / "new.mp4"), "start_time": "09:57",
        "end_time": "10:40", "duration": 43.0, "text": "antes começo fim.",
    })
    return svc


@pytest.mark.asyncio
async def test_a_request_renders_the_clip_again_and_saves_it(service, monkeypatch):
    asked = AsyncMock(return_value=ClipAdjustment(
        start_time="09:57", end_time="10:40", hook_title="Título novo", reply="Comecei 3 s antes."
    ))
    monkeypatch.setattr("src.ai.adjust_clip", asked)

    result = await service.adjust_clip_with_text("task-1", "clip-1", "começa 3 s antes e troca o título")

    assert "começa 3 s antes" in asked.await_args.args[0]
    segment = service.video_service.create_single_clip.await_args.args[1]
    assert (segment["start_time"], segment["end_time"], segment["hook_title"]) == ("09:57", "10:40", "Título novo")
    assert service.video_service.create_single_clip.await_args.args[2] == 1  # clip_order 2
    assert service.video_service.create_single_clip.await_args.kwargs["hook_intro"] is True
    service.clip_repo.update_clip.assert_awaited_once()
    service.clip_repo.update_clip_hook_title.assert_awaited_once_with(None, "clip-1", "Título novo")
    assert result["reply"] == "Comecei 3 s antes."


@pytest.mark.asyncio
async def test_an_impossible_request_changes_nothing(service, monkeypatch):
    monkeypatch.setattr("src.ai.adjust_clip", AsyncMock(return_value=ClipAdjustment(
        start_time="10:00", end_time="10:04", reply="."
    )))
    with pytest.raises(ValueError, match="menos de 15"):
        await service.adjust_clip_with_text("task-1", "clip-1", "deixa com 4 segundos")
    service.video_service.create_single_clip.assert_not_awaited()
    service.clip_repo.update_clip.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_typed_title_keeps_the_cuts_and_asks_no_ai(service, monkeypatch):
    asked = AsyncMock()
    monkeypatch.setattr("src.ai.adjust_clip", asked)
    service._load_task_source_settings.return_value = {"output_format": "vertical", "title_overlay": False}

    await service.change_clip_title("task-1", "clip-1", "  Ele não   esperava: 100% real! ")

    asked.assert_not_awaited()
    call = service.video_service.create_single_clip.await_args
    assert call.args[1]["keep_ranges"] == [(600.0, 640.0)]
    assert call.args[1]["hook_title"] == "Ele não esperava: 100% real!"
    assert call.kwargs["title_overlay"] is True
    service.clip_repo.update_clip_hook_title.assert_awaited_once_with(None, "clip-1", "Ele não esperava: 100% real!", None)


@pytest.mark.asyncio
async def test_an_empty_title_takes_it_off_and_a_long_one_is_refused(service):
    await service.change_clip_title("task-1", "clip-1", "  ")
    assert service.video_service.create_single_clip.await_args.args[1]["hook_title"] is None
    service.clip_repo.update_clip_hook_title.assert_awaited_once_with(None, "clip-1", None, None)
    with pytest.raises(ValueError, match="64"):
        await service.change_clip_title("task-1", "clip-1", "a" * 65)


@pytest.mark.asyncio
async def test_the_title_look_is_the_clips_own_and_stays(service, monkeypatch):
    service._load_task_source_settings.return_value = {"output_format": "vertical", "title_style": {"preset": "faixa"}}
    render = service.video_service.create_single_clip

    await service.change_clip_title("task-1", "clip-1", "Novo", {"preset": "destaque", "position": "bottom", "color": "nada"})
    look = render.await_args.kwargs["title_style"]
    assert (look["preset"], look["position"], look["color"]) == ("destaque", "bottom", "#E11D2E")
    service.clip_repo.update_clip_hook_title.assert_awaited_once_with(None, "clip-1", "Novo", look)

    # Without a look asked for, the clip's own one stays, also when the AI remakes it; else the video's.
    service.clip_repo.get_clip_by_id.return_value["title_style"] = look
    await service.change_clip_title("task-1", "clip-1", "Outro")
    assert render.await_args.kwargs["title_style"] == look
    monkeypatch.setattr("src.ai.adjust_clip", AsyncMock(return_value=ClipAdjustment(
        start_time="09:57", end_time="10:40", hook_title="Outro", reply="."
    )))
    await service.adjust_clip_with_text("task-1", "clip-1", "começa antes")
    assert render.await_args.kwargs["title_style"] == look
    service.clip_repo.get_clip_by_id.return_value["title_style"] = None
    await service.change_clip_title("task-1", "clip-1", "Outro")
    assert render.await_args.kwargs["title_style"] == {"preset": "faixa"}


def test_a_title_typed_outside_the_editor_wins_over_the_draft(tmp_path):
    from src.editor_document import editor_dir
    from src.services.editor_service import CARRIED, carry_editor

    old = editor_dir(str(tmp_path), "t", "c", "old.mp4")
    old.mkdir(parents=True)
    for name, text in {
        "clean.mp4": "v", "thumbnails.jpg": "i", "original.json": "{}", "asset.json": '{"status": "ready"}',
        "draft.json": '{"revision": 2, "document": {"volume": 0.5, "title": {"text": "Do editor"}}}',
    }.items():
        (old / name).write_text(text)
    assert carry_editor(str(tmp_path), "t", "c", "old.mp4", "new.mp4", new_title=True)
    draft = json.loads((editor_dir(str(tmp_path), "t", "c", "new.mp4") / "draft.json").read_text())
    assert draft["document"] == {"volume": 0.5, "title": None}

    waiting = editor_dir(str(tmp_path), "t", "c", "wait.mp4")
    waiting.mkdir(parents=True)
    (waiting / CARRIED).write_text('{"draft": {"title": {"text": "Do editor"}}}')
    assert carry_editor(str(tmp_path), "t", "c", "wait.mp4", "then.mp4", new_title=True)
    assert json.loads((editor_dir(str(tmp_path), "t", "c", "then.mp4") / CARRIED).read_text()) == {"draft": {"title": None}}


@pytest.mark.asyncio
async def test_a_failed_title_or_a_joined_clip_changes_nothing(service):
    service.video_service.create_single_clip.return_value = None
    with pytest.raises(ValueError, match="montar"):
        await service.change_clip_title("task-1", "clip-1", "Novo")
    service.clip_repo.get_clip_by_id.return_value["filename"] = "combined_x.mp4"
    with pytest.raises(ValueError, match="juntado"):
        await service.change_clip_title("task-1", "clip-1", "Novo")
    service.clip_repo.update_clip.assert_not_awaited()


def test_the_editor_draft_goes_with_the_new_version(tmp_path):
    from src.editor_document import editor_dir
    from src.services.editor_service import carry_editor, read_state

    old = editor_dir(str(tmp_path), "t", "c", "old.mp4")
    old.mkdir(parents=True)
    assert carry_editor(str(tmp_path), "t", "c", "old.mp4", "new.mp4") is False
    (old / "clean.mp4").write_bytes(b"video")
    (old / "thumbnails.jpg").write_bytes(b"img")
    (old / "original.json").write_text('{"a": 1}')
    (old / "draft.json").write_text('{"revision": 4, "document": {"a": 2}}')
    (old / "asset.json").write_text('{"status": "ready"}')
    assert carry_editor(str(tmp_path), "t", "c", "old.mp4", "new.mp4") is True
    new = editor_dir(str(tmp_path), "t", "c", "new.mp4")
    assert json.loads((new / "draft.json").read_text())["revision"] == 4
    assert (new / "clean.mp4").read_bytes() == b"video"
    # Opening it reads again how the new version looks (title, captions, camera).
    assert read_state(new) == {"status": "unprepared"}
