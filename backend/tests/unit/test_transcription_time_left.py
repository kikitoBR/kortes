"""A long video transcribed on the PC tells how long is left."""

from types import SimpleNamespace

import pytest

from src.services import video_service
from src.services.video_service import VideoService


async def _messages(monkeypatch, tmp_path, *, seconds, key="", busy=False):
    video = tmp_path / "v.mp4"
    video.touch()
    config = SimpleNamespace(
        max_video_duration=36000, transcription_provider="assemblyai", transcription_fallback="whisper",
        assembly_ai_api_key=key,
    )
    clock = iter(range(0, 100000, 60))  # a minute goes by between two steps
    monkeypatch.setattr(video_service, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    monkeypatch.setattr(video_service, "get_config", lambda: config)
    monkeypatch.setattr(video_service, "whisper_is_busy", lambda: busy)
    monkeypatch.setattr(VideoService, "resolve_local_video_path", staticmethod(lambda url: video))
    monkeypatch.setattr(VideoService, "_get_file_duration", staticmethod(lambda path: seconds))

    async def transcribe(path, on_progress=None, **kwargs):
        if not key:
            await on_progress(0.02)
            await on_progress(0.04)
        raise RuntimeError("stop here")

    monkeypatch.setattr(VideoService, "generate_transcript", staticmethod(transcribe))
    seen = []

    async def progress(percent, message, status="processing"):
        seen.append(message)

    with pytest.raises(Exception, match="stop here"):
        await VideoService.process_video_complete(
            url="upload://v.mp4", source_type="video_url", progress_callback=progress
        )
    return seen


@pytest.mark.asyncio
async def test_a_long_video_on_this_pc_says_how_long_is_left(monkeypatch, tmp_path):
    seen = await _messages(monkeypatch, tmp_path, seconds=7200)
    assert seen[-3:] == [
        "Gerando a transcrição neste PC... calculando o tempo",
        "Gerando a transcrição neste PC... 2%",
        "Gerando a transcrição neste PC... 4%, faltam cerca de 50 min",
    ]


@pytest.mark.asyncio
async def test_a_short_video_and_an_assemblyai_key_stay_as_they_were(monkeypatch, tmp_path):
    assert (await _messages(monkeypatch, tmp_path, seconds=300))[-1] == "Gerando a transcrição... 4%"
    assert (await _messages(monkeypatch, tmp_path, seconds=7200, key="k"))[-1] == "Gerando a transcrição..."


@pytest.mark.asyncio
async def test_the_second_video_says_it_waits_its_turn(monkeypatch, tmp_path):
    seen = await _messages(monkeypatch, tmp_path, seconds=7200, busy=True)
    assert "Esperando a transcrição do outro vídeo terminar..." in seen
