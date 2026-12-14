"""A "Longo" clip never comes out under 60 s (YouTube only pays from 60 s)."""

import json
from unittest.mock import patch

import pytest

from src import ai
from src.media import timeline


def _speech(seconds: int, sentence_every: int = 8, silence=()):
    """One word a second, a sentence end every few words, no words inside ``silence``."""
    words = []
    for second in range(seconds):
        if any(a <= second < b for a, b in silence):
            continue
        text = "fim." if (second + 1) % sentence_every == 0 else "fala"
        words.append({"text": text, "start": second * 1000, "end": second * 1000 + 800, "confidence": 0.99})
    return words


def _video(tmp_path, words):
    path = tmp_path / "source.mp4"
    path.with_suffix(".transcript_cache.json").write_text(
        json.dumps({"version": 2, "words": words, "utterances": []}), encoding="utf-8"
    )
    return path


def _total(ranges):
    return sum(b - a for a, b in ranges)


@pytest.fixture
def video(tmp_path):
    return _video(tmp_path, _speech(300))


def test_only_long_has_a_floor_and_it_accepts_from_60():
    assert ai.clip_min_seconds("long") == 60
    assert ai.get_clip_duration_profile("long")["min_accepted"] >= 60
    assert ai.clip_min_seconds("medium") == 0
    assert ai.clip_min_seconds("auto") == 0
    assert ai.clip_min_seconds(None) == 0


def test_a_58_second_clip_grows_just_past_60(video):
    with patch("src.media.timeline.ffprobe_duration", return_value=300.0):
        ranges = timeline.extend_keep_ranges_to_min_duration(video, [(100.0, 158.0)], 60)
    assert _total(ranges) >= 60
    assert ranges[0][0] == 100.0
    # The missing 2 s, then on toward the end of the sentence (capped as before).
    assert 160.5 <= ranges[-1][1] <= 165.0


def test_a_long_enough_clip_is_left_alone(video):
    with patch("src.media.timeline.ffprobe_duration", return_value=300.0):
        assert timeline.extend_keep_ranges_to_min_duration(video, [(100.0, 175.0)], 60) == [(100.0, 175.0)]
        assert timeline.extend_keep_ranges_to_min_duration(video, [(100.0, 130.0)], 0) == [(100.0, 130.0)]


def test_pause_cleanup_that_takes_time_off_is_made_up(tmp_path):
    video = _video(tmp_path, _speech(300, silence=[(110, 118), (130, 138)]))
    cleanup = {"cut_long_pauses": True, "pause_threshold_ms": 500}
    with patch("src.media.timeline.ffprobe_duration", return_value=300.0):
        cleaned = timeline.build_clip_keep_ranges(video, 100.0, 162.0, cleanup)
        assert _total(cleaned) < 60  # the pauses took the clip under a minute
        ranges = timeline.extend_keep_ranges_to_min_duration(video, cleaned, 60, cleanup)
    assert _total(ranges) >= 60
    assert ranges[0][0] == cleaned[0][0]


def test_at_the_end_of_the_video_the_time_comes_from_before(video):
    with patch("src.media.timeline.ffprobe_duration", return_value=300.0):
        ranges = timeline.extend_keep_ranges_to_min_duration(video, [(250.0, 300.0)], 60)
    assert _total(ranges) >= 60
    assert ranges[-1][1] == 300.0
    assert ranges[0][0] < 250.0


def test_a_live_clip_stays_inside_its_window(video):
    with patch("src.media.timeline.ffprobe_duration", side_effect=RuntimeError("no file")):
        ranges = timeline.extend_keep_ranges_to_min_duration(
            video, [(100.0, 155.0)], 60, window=(80.0, 158.0)
        )
    assert _total(ranges) >= 60
    assert ranges[0][0] >= 80.0 and ranges[-1][1] <= 158.0


@pytest.mark.asyncio
async def test_the_render_applies_the_floor_only_to_ai_moments(video, tmp_path, monkeypatch):
    from src.services import video_service as vs

    seen = []

    def fake_create(*args, **kwargs):
        seen.append(args[10] if len(args) > 10 else kwargs.get("keep_ranges"))
        return True

    monkeypatch.setattr(vs, "create_optimized_clip", fake_create)
    monkeypatch.setattr(vs, "save_clip_source_ranges", lambda *a, **k: None)
    segment = {"start_time": "01:40", "end_time": "02:38", "text": "fala fala fala", "hook_title": "x"}
    with patch("src.media.timeline.ffprobe_duration", return_value=300.0):
        await vs.VideoService.create_single_clip(
            video, dict(segment), 0, tmp_path, hook_intro=False, min_seconds=60
        )
        await vs.VideoService.create_single_clip(
            video, {**segment, "keep_ranges": [(100.0, 140.0)]}, 1, tmp_path, min_seconds=60
        )
    assert _total(seen[0]) >= 60
    assert _total(seen[1]) < 50  # an edited clip keeps its length
