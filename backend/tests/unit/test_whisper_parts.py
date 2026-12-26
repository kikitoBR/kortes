"""Long audio goes through Whisper in parts: light on memory, no word lost, resumable."""

import json

import numpy as np
import pytest

from src.media import transcription

RATE = transcription.WHISPER_SAMPLE_RATE


class _Model:
    """Hears one line every 7 s of the recording's own clock (the samples hold the time)."""

    def __init__(self, fail_after=None):
        self.lengths = []
        self.languages = []
        self.fail_after = fail_after

    def transcribe(self, audio, **options):
        if self.fail_after is not None and len(self.lengths) >= self.fail_after:
            raise RuntimeError("DefaultCPUAllocator: not enough memory")
        self.lengths.append(len(audio) / RATE)
        self.languages.append(options["language"])
        start, end = float(audio[0]), float(audio[0]) + len(audio) / RATE
        segments = []
        number = int(np.ceil(start / 7 - 1e-6))
        while number * 7 < end:
            line_end = min(number * 7 + 6, end)  # cut in half at the end of the part
            word = {"word": f" w{number}", "start": number * 7 - start, "end": line_end - start, "probability": 0.9}
            whole = line_end == number * 7 + 6
            segments.append({
                "start": word["start"], "end": word["end"], "text": f" linha {number}" + ("" if whole else " cortada"),
                "no_speech_prob": 0.0, "avg_logprob": -0.1, "words": [word],
            })
            number += 1
        progress = transcription._whisper_progress.callback
        if progress:
            progress(1.0)
        return {"segments": segments, "text": "", "language": "pt"}


@pytest.fixture
def long_audio(monkeypatch, tmp_path):
    duration = 2400.0
    monkeypatch.setattr(transcription, "_prepare_audio_for_transcription", lambda path: path)
    monkeypatch.setattr(transcription, "_audio_seconds", lambda path: duration)
    monkeypatch.setattr(transcription, "_install_whisper_progress_bar", lambda: None)

    def part(path, start, seconds):
        audio = np.zeros(int(round(seconds * RATE)), np.float32)
        audio[0] = start
        return audio

    monkeypatch.setattr(transcription, "_load_audio_part", part)
    return tmp_path / "video.m4a", duration


def _numbers(result):
    return [int(s["text"].split()[1]) for s in result["segments"]]


def test_a_long_video_is_transcribed_in_parts_without_losing_or_cutting_a_line(long_audio, monkeypatch):
    path, duration = long_audio
    model, shares = _Model(), []
    monkeypatch.setattr(transcription, "_get_whisper_model", lambda name: model)
    result = transcription.transcribe_with_whisper(path, on_progress=shares.append)
    assert len(model.lengths) >= 4 and max(model.lengths) <= transcription.WHISPER_PART_SECONDS
    expected = [n for n in range(343) if n * 7 < duration]
    assert _numbers(result) == expected  # every line once, in order
    assert not any("cortada" in s["text"] for s in result["segments"][:-1])
    assert result["segments"][200]["words"][0]["start"] == pytest.approx(1400, abs=0.01)  # the video's clock
    assert shares == sorted(shares) and shares[-1] == 1.0
    assert model.languages == [None] + ["pt"] * (len(model.languages) - 1)  # one language for the whole video


def test_a_failure_goes_on_from_the_last_part(long_audio, monkeypatch):
    path, _ = long_audio
    monkeypatch.setattr(transcription, "_get_whisper_model", lambda name: broken)
    broken = _Model(fail_after=2)
    with pytest.raises(RuntimeError):
        transcription.transcribe_with_whisper(path)
    saved = path.with_name("video.whisper_parts.json")
    assert json.loads(saved.read_text(encoding="utf-8"))["position"] > 1000
    again = _Model()
    monkeypatch.setattr(transcription, "_get_whisper_model", lambda name: again)
    result = transcription.transcribe_with_whisper(path)
    assert len(again.lengths) < 4 and _numbers(result) == list(range(343))


def test_an_unreadable_partial_transcription_starts_over(long_audio, monkeypatch):
    path, _ = long_audio
    path.with_name("video.whisper_parts.json").write_text("{broken", encoding="utf-8")
    model = _Model()
    monkeypatch.setattr(transcription, "_get_whisper_model", lambda name: model)
    assert _numbers(transcription.transcribe_with_whisper(path)) == list(range(343))


def test_a_short_video_still_goes_whole(monkeypatch, tmp_path):
    seen = []

    class Model:
        def transcribe(self, audio, **options):
            seen.append(audio)
            return {"segments": [], "text": ""}

    monkeypatch.setattr(transcription, "_prepare_audio_for_transcription", lambda path: path)
    monkeypatch.setattr(transcription, "_audio_seconds", lambda path: 600.0)
    monkeypatch.setattr(transcription, "_get_whisper_model", lambda name: Model())
    transcription.transcribe_with_whisper(tmp_path / "a.mp4")
    assert seen == [str(tmp_path / "a.mp4")]


@pytest.mark.parametrize("seconds,label", [
    (20, "falta cerca de 1 min"), (250, "faltam cerca de 4 min"), (24 * 60, "faltam cerca de 25 min"),
    (61 * 60, "falta cerca de 1 h"), (100 * 60, "falta cerca de 1 h 40 min"), (130 * 60, "faltam cerca de 2 h 10 min"),
])
def test_time_left_reads_naturally(seconds, label):
    assert transcription.time_left_label(seconds) == label
