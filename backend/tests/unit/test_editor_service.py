from contextlib import asynccontextmanager
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.editor_document import EditDocument, atomic_json, editor_dir
from src.editor_look import LOOK_VERSION
from src.services.editor_service import combine_editor, prepare_editor, read_state


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
async def test_combine_worker_keeps_inputs_and_creates_editable_draft(
    tmp_path, monkeypatch
):
    from src.config import Config

    config = Config()
    config.temp_dir = str(tmp_path)
    monkeypatch.setattr("src.config.get_config", lambda: config)
    clips = [
        {"id": f"clip{i}", "filename": f"clip{i}.mp4", "clip_order": i} for i in (1, 2)
    ]
    entries = []
    for clip in clips:
        directory = editor_dir(str(tmp_path), "task", clip["id"], clip["filename"])
        directory.mkdir(parents=True)
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=blue:size=320x180:rate=30:duration=1",
                "-c:v",
                "libx264",
                str(directory / "clean.mp4"),
            ],
            capture_output=True,
            check=True,
        )
        doc = EditDocument.model_validate(
            {
                "segments": [{"id": "a", "start": 0.1, "end": 0.9}],
                "words": [{"id": "w", "start": 0.2, "end": 0.8, "text": clip["id"]}],
                "framing": {"aspect": "original"},
            }
        )
        entries.append(
            {
                **clip,
                "document": doc.model_dump(),
                "state": {"width": 320, "height": 180, "hasAudio": False},
                "ranges": [[0, 1]],
            }
        )
    directory = editor_dir(str(tmp_path), "task", "clip1", "clip1.mp4")
    job = "b" * 32
    atomic_json(directory / f"request-{job}.json", {"inputs": entries})
    atomic_json(directory / f"job-{job}.json", {"status": "queued"})
    created = []

    async def create(_db, *args, **kwargs):
        created.append(args)
        return kwargs["clip_id"]

    repository = SimpleNamespace(
        get_clips_by_task=AsyncMock(return_value=clips),
        create_clip=create,
        reorder_task_clips=AsyncMock(),
    )
    service = SimpleNamespace(
        clip_repo=repository, _seconds_to_mmss=lambda s: f"00:{int(s):02d}",
        _load_task_source_settings=AsyncMock(return_value={}),
    )

    @asynccontextmanager
    async def sessions():
        yield object()

    @asynccontextmanager
    async def transaction(*args):
        yield

    monkeypatch.setattr("src.database.AsyncSessionLocal", sessions)
    monkeypatch.setattr("src.services.task_service.TaskService", lambda _db: service)
    monkeypatch.setattr(
        "src.repositories.edit_transaction.task_edit_transaction", transaction
    )
    await combine_editor({}, "task", "clip1", "clip1.mp4", job)
    state = json.loads((directory / f"job-{job}.json").read_text())
    assert state["status"] == "completed", state
    assert state["clip_id"]
    assert len(clips) == 2
    assert len(created) == 1
    filename = created[0][1]
    combined = read_state(editor_dir(str(tmp_path), "task", state["clip_id"], filename))
    assert combined["status"] == "ready"
    assert [w["text"] for w in combined["draft"]["document"]["words"]] == [
        "clip1",
        "clip2",
    ]
    assert combined["duration"] == pytest.approx(1.6, abs=0.1)
    repository.reorder_task_clips.assert_awaited_once()


async def test_prepare_failure_is_recoverable(tmp_path, monkeypatch):
    from src.config import Config

    config = Config()
    config.temp_dir = str(tmp_path)
    monkeypatch.setattr("src.config.get_config", lambda: config)

    @asynccontextmanager
    async def sessions():
        yield object()

    monkeypatch.setattr("src.database.AsyncSessionLocal", sessions)
    service = SimpleNamespace(
        clip_repo=SimpleNamespace(get_clip_by_id=AsyncMock(return_value=None)),
        task_repo=SimpleNamespace(get_task_by_id=AsyncMock(return_value=None)),
    )
    monkeypatch.setattr("src.services.task_service.TaskService", lambda _: service)
    await prepare_editor({}, "task", "missing", "missing.mp4")
    state = read_state(editor_dir(str(tmp_path), "task", "missing", "missing.mp4"))
    assert state["status"] == "failed"


async def test_storage_failure_during_prepare_does_not_leave_preparing(tmp_path, monkeypatch):
    from src.config import Config
    from src.media_storage import MediaStorage
    config = Config()
    config.temp_dir = str(tmp_path)
    monkeypatch.setattr("src.config.get_config", lambda: config)
    directory = editor_dir(str(tmp_path), "task", "clip", "clip.mp4")
    atomic_json(directory / "asset.json", {"status": "preparing"})
    monkeypatch.setattr(MediaStorage, "restore_editor", lambda *a, **k: (_ for _ in ()).throw(OSError("S3 unavailable")))
    monkeypatch.setattr(MediaStorage, "save_editor", lambda *a, **k: None)
    await prepare_editor({}, "task", "clip", "clip.mp4")
    assert read_state(directory)["status"] == "failed"


async def test_clips_of_one_youtube_video_share_a_single_download(tmp_path):
    import asyncio

    from src.services.editor_service import _shared_youtube_source

    url = "https://www.youtube.com/watch?v=YMnCg1Ks3kQ"
    downloads = []

    async def download_video(source_url):
        downloads.append(source_url)
        await asyncio.sleep(0.05)
        path = tmp_path / "YMnCg1Ks3kQ.mp4"
        path.write_bytes(b"video")
        return path

    video_service = SimpleNamespace(download_video=download_video)
    first, second = await asyncio.gather(
        _shared_youtube_source(video_service, url, str(tmp_path)),
        _shared_youtube_source(video_service, url, str(tmp_path)),
    )
    third = await _shared_youtube_source(video_service, url, str(tmp_path))
    assert first == second == third == tmp_path / "YMnCg1Ks3kQ.mp4"
    assert downloads == [url]


async def test_prefetch_prepares_the_next_unprepared_clip_in_the_window(tmp_path, monkeypatch):
    from src.config import Config
    from src.media_storage import MediaStorage
    from src.repositories.clip_repository import ClipRepository
    from src.services.editor_service import prefetch_next_clip
    from src.workers.job_queue import JobQueue

    config = Config()
    config.temp_dir = str(tmp_path)
    monkeypatch.setattr("src.config.get_config", lambda: config)

    @asynccontextmanager
    async def sessions():
        yield object()

    monkeypatch.setattr("src.database.AsyncSessionLocal", sessions)
    clips = [{"id": name, "filename": f"{name}.mp4", "file_path": f"/clips/{name}.mp4"} for name in "abcd"]
    monkeypatch.setattr(ClipRepository, "get_clips_by_task", AsyncMock(return_value=clips))
    monkeypatch.setattr(MediaStorage, "restore_editor", lambda *a, **k: None)
    enqueue = AsyncMock(return_value="job")
    monkeypatch.setattr(JobQueue, "enqueue_job", enqueue)
    # b is already prepared; c is next; d is past the window of 2.
    atomic_json(editor_dir(str(tmp_path), "task", "b", "b.mp4") / "asset.json", {"status": "ready", "look": LOOK_VERSION})
    (editor_dir(str(tmp_path), "task", "b", "b.mp4") / "draft.json").write_text("{}")
    (editor_dir(str(tmp_path), "task", "b", "b.mp4") / "original.json").write_text("{}")

    assert await prefetch_next_clip("task", "a", 2) == "c"
    enqueue.assert_awaited_once_with("prepare_editor", "task", "c", "c.mp4", prefetch=0)
    assert read_state(editor_dir(str(tmp_path), "task", "c", "c.mp4"))["status"] == "preparing"
    # c is being prepared now, so nothing is left in a's window.
    assert await prefetch_next_clip("task", "a", 2) is None
    assert await prefetch_next_clip("task", "d", 2) is None
    assert await prefetch_next_clip("task", "a", 0) is None
    assert enqueue.await_count == 1
