import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from src.config import Config
from src.media.ffmpeg import ffprobe_duration
from src.media.transcription import load_cached_transcript_data
from src.services.clip_source import ClipSource

URL = "https://www.youtube.com/watch?v=abc123DEF45"


def timing(tmp_path, **extra):
    path = tmp_path / "abc123DEF45.mp4"
    path.with_suffix(".transcript_cache.json").write_text(json.dumps({"words": [], **extra}))
    return path


def test_duration_comes_from_the_transcript_cache_when_the_media_is_gone(tmp_path):
    path = timing(tmp_path, source_duration=14400.5)
    assert ffprobe_duration(path) == 14400.5


@pytest.mark.asyncio
async def test_each_clip_takes_its_own_section_and_releases_it(tmp_path):
    path = timing(tmp_path)
    sections = tmp_path / "sections"
    sections.mkdir()
    section = sections / "abc.mkv"
    section.write_bytes(b"x")
    source = ClipSource(path, URL, sections=True)
    with patch("src.services.clip_source.download_youtube_section", return_value=(section, 0.0, 7200.0)) as fetch:
        render = await source.render_source(3600.0, 3660.0)
    fetch.assert_called_once_with(URL, 3600.0, 3660.0)
    assert render == (section, 0.0)
    # The source duration is now on record for later edits.
    assert json.loads(path.with_suffix(".transcript_cache.json").read_text())["source_duration"] == 7200.0
    source.release(render)
    assert not section.exists()


@pytest.mark.asyncio
async def test_a_failed_section_falls_back_to_one_full_download(tmp_path):
    path = timing(tmp_path)
    full = tmp_path / "abc123DEF45.full.mp4"
    full.write_bytes(b"x")
    source = ClipSource(path, URL, sections=True)
    download = AsyncMock(return_value=full)
    with patch("src.services.clip_source.download_youtube_section", return_value=None), patch(
        "src.services.video_service.VideoService.download_video", download
    ):
        assert await source.render_source(10.0, 70.0) == (full, 0.0)
        assert await source.render_source(100.0, 160.0) == (full, 0.0)
    download.assert_awaited_once()
    source.release((full, 0.0))
    assert full.exists()  # the shared full video is not a section


def apify_download(tmp_path):
    """Apify gives each download a folder of its own, away from the word timings."""
    folder = tmp_path / "apify-abc123DEF45-x"
    folder.mkdir()
    full = folder / "abc123DEF45.mp4"
    full.write_bytes(b"x")
    return full


@pytest.mark.asyncio
@pytest.mark.parametrize("partial_download", [True, False])
async def test_a_full_download_in_its_own_folder_keeps_the_word_timings(tmp_path, monkeypatch, partial_download):
    config = Config()
    config.temp_dir = str(tmp_path)
    config.youtube_partial_download = partial_download
    monkeypatch.setattr("src.services.clip_source.get_config", lambda: config)
    monkeypatch.setattr("src.youtube_utils.get_config", lambda: config)
    monkeypatch.setattr("src.services.clip_source.download_youtube_section", lambda *_: None)
    monkeypatch.setattr("src.services.clip_source.ffprobe_duration", lambda _: 7200.0)
    word = {"text": "oi", "start": 0, "end": 300}
    path = timing(tmp_path, words=[word])
    full = apify_download(tmp_path)
    monkeypatch.setattr("src.services.video_service.VideoService.download_video", AsyncMock(return_value=full))

    source = await ClipSource.for_task(None, URL, "youtube")
    assert await source.render_source(10.0, 70.0) == (full, 0.0)

    assert load_cached_transcript_data(source.timing_path)["words"] == [word]
    # The timing path has no video of its own: its duration must be on record.
    assert ffprobe_duration(source.timing_path) == 7200.0
    source.close()
    assert not full.parent.exists()
    assert path.with_suffix(".transcript_cache.json").exists()


@pytest.mark.asyncio
async def test_a_full_download_becomes_the_timing_source_without_word_timings(tmp_path):
    full = apify_download(tmp_path)
    source = ClipSource(tmp_path / "abc123DEF45.mp4", URL, sections=True)
    with patch("src.services.clip_source.download_youtube_section", return_value=None), patch(
        "src.services.video_service.VideoService.download_video", AsyncMock(return_value=full)
    ):
        await source.render_source(10.0, 70.0)
    assert source.timing_path == full


@pytest.mark.asyncio
async def test_uploads_render_from_their_own_file(tmp_path):
    video = tmp_path / "upload.mp4"
    video.write_bytes(b"x")
    source = ClipSource(video)
    assert await source.render_source(0, 10) is None
