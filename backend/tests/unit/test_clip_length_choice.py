"""The creator's clip length ("Longo" 60-120 s) is kept by every step."""

from src import ai
from src.ai import ClipReview, LiveMoment, get_clip_duration_profile
from src.clip_review import apply_review
from src.live.session import build_live_prompt, filter_moments

LONG = get_clip_duration_profile("long")


def test_the_analysis_prompt_has_no_fixed_short_length():
    assert "15-60 seconds" not in ai.transcript_analysis_system_prompt
    assert "25-50" not in ai.transcript_analysis_system_prompt
    prompt = ai.build_transcript_analysis_prompt("[00:00 - 00:10] oi", clip_duration="long")
    assert "DURATION TARGET" in prompt and "60-120 seconds" in prompt


def test_the_review_does_not_trim_a_long_clip_under_its_minimum():
    segment = {"start_time": "10:00", "end_time": "10:52", "text": "x"}
    verdict = ClipReview(score=6, problems=["dead_start", "cut_ending"], start_time="10:08", end_time="10:55")
    fixed, changes = apply_review(segment, verdict, teaser_available=True, min_seconds=LONG["min_accepted"])
    assert (fixed["start_time"], fixed["end_time"]) == ("10:00", "10:55")
    assert all(not change.startswith("cortei") for change in changes)
    # Without a chosen length the trim still happens.
    fixed, _ = apply_review(segment, verdict, teaser_available=True)
    assert fixed["start_time"] == "10:08"


def test_a_live_moment_a_bit_short_takes_the_context_before_it():
    moments = [
        LiveMoment(start_time="05:00", end_time="05:30", score=8, reason=""),  # 30 s: 20 s short of 50
        LiveMoment(start_time="08:00", end_time="08:10", score=8, reason=""),  # 10 s: too short to stretch
    ]
    taken = filter_moments(
        moments, [], min_score=6, finished_before=900, newer_than=0,
        min_seconds=LONG["min_accepted"], max_seconds=LONG["max_accepted"],
    )
    assert [(t["start"], t["end"]) for t in taken] == [(280.0, 330.0)]


def test_the_live_ai_is_told_the_clip_length():
    prompt = build_live_prompt("Live", "[00:00] oi", 600, 0, [], min_seconds=50, max_seconds=135)
    assert "every clip lasts 50-135 seconds" in prompt
