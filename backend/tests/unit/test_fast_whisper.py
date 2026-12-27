"""Kortes Desktop's Whisper (faster-whisper) answers like openai-whisper and is downloaded once."""

import asyncio
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from src.media import transcription
from src.services.video_service import VideoService

RATE = transcription.WHISPER_SAMPLE_RATE


def _segment(start, end, text):
    word = SimpleNamespace(word=text, start=start, end=end, probability=0.9)
    return SimpleNamespace(start=start, end=end, text=text, no_speech_prob=0.1, avg_logprob=-0.2, words=[word])


@pytest.fixture
def faster_whisper(monkeypatch):
    calls = {"loaded": 0, "voice": 0.0}

    class WhisperModel:
        def __init__(self, path, **options):
            calls["loaded"] += 1
            calls["model"] = (path, options)

        def transcribe(self, audio, **options):
            calls["options"], calls["audio"] = options, audio
            if len(audio) < 20 * RATE:  # the hole, on its own
                calls["again"] = calls.get("again", []) + [len(audio) / RATE]
                return iter([_segment(1.0, 3.0, " Pulado.")]), SimpleNamespace(duration=10.0, language="pt")
            segments = [_segment(0.0, 5.0, " Olá."), _segment(5.0, 10.0, " Tudo bem?")]
            return iter(segments), SimpleNamespace(duration=20.0, language="pt")

    def speech(piece):
        return [{"start": 0, "end": int(calls["voice"] * RATE)}]

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=WhisperModel))
    monkeypatch.setitem(sys.modules, "faster_whisper.vad", SimpleNamespace(get_speech_timestamps=speech))
    monkeypatch.setattr(transcription, "fast_whisper_available", lambda: True)
    monkeypatch.setattr(transcription, "download_fast_whisper", lambda name, *_: f"folder/{name}")
    monkeypatch.setattr(transcription, "get_config", lambda: SimpleNamespace(whisper_engine="faster"))
    monkeypatch.setattr(transcription, "_WHISPER_MODEL_CACHE", {})
    monkeypatch.setattr(transcription, "_prepare_audio_for_transcription", lambda path: path)
    monkeypatch.setattr(transcription, "_audio_seconds", lambda path: 20.0)
    monkeypatch.setattr(transcription, "_load_audio_part", lambda path, start, seconds: np.zeros(20 * RATE))
    return calls


def test_it_answers_like_openai_whisper_and_reports_progress(faster_whisper, tmp_path):
    shares = []
    for _ in range(2):
        result = transcription.transcribe_with_whisper(tmp_path / "a.mp4", "small", "pt", shares.append)
    assert faster_whisper["loaded"] == 1  # kept for the next video
    path, options = faster_whisper["model"]
    assert path == "folder/small" and options["compute_type"] == "int8" and options["device"] == "cpu"
    assert faster_whisper["options"]["word_timestamps"] and faster_whisper["options"]["language"] == "pt"
    assert faster_whisper["options"]["temperature"] == [0.0, 0.4]  # unsure: one second try, no more
    assert len(faster_whisper["audio"]) == 20 * RATE  # read by our ffmpeg, never by PyAV
    assert result["text"].strip() == "Olá. Tudo bem?" and result["language"] == "pt"
    assert shares[:3] == [0.25, 0.5, 1.0]
    cached = transcription._whisper_result_to_transcript_data(result)
    assert [(w["text"], w["start"], w["end"]) for w in cached["words"]] == [(" Olá.", 0, 5000), (" Tudo bem?", 5000, 10000)]


def test_speech_whisper_skipped_is_read_again(faster_whisper, tmp_path):
    faster_whisper["voice"] = 6.0
    result = transcription.transcribe_with_whisper(tmp_path / "a.mp4", "small", "pt")
    assert faster_whisper["again"] == [10.0]  # only the hole
    assert [(s["start"], s["text"]) for s in result["segments"]] == [(0.0, " Olá."), (5.0, " Tudo bem?"), (11.0, " Pulado.")]
    assert result["segments"][2]["words"][0]["start"] == 11.0  # on the video's clock


def test_silence_is_not_read_again(faster_whisper, tmp_path):
    transcription.transcribe_with_whisper(tmp_path / "a.mp4", "small", "pt")
    assert "again" not in faster_whisper


def test_the_web_keeps_openai_whisper(monkeypatch):
    monkeypatch.setattr(transcription, "get_config", lambda: SimpleNamespace(whisper_engine="openai"))
    assert transcription.whisper_needs_download(SimpleNamespace(whisper_model="small")) is False


@pytest.mark.asyncio
async def test_the_first_download_shows_how_far_it_is(monkeypatch):
    said = []

    async def progress(percent, message, status):
        said.append(message)

    def download(name, on_download):
        for share in (0.001, 0.5, 0.501, 1.0):
            on_download(share)

    monkeypatch.setattr("src.services.video_service.download_fast_whisper", download)
    await VideoService.download_whisper("small", progress)
    await asyncio.sleep(0.05)
    assert [m.rsplit(" ", 1)[1] for m in said if "Baixando" in m] == ["0%", "50%", "100%"]
    assert "Gerando a transcrição..." in said
