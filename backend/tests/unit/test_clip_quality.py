"""Clip choice and captions: context at the start, clean caption lines, no made-up Whisper text."""

from src import ai
from src.ai import TranscriptSegment, _pull_start_for_context
from src.media.captions import caption_chunks, clean_caption_words
from src.media.transcription import drop_whisper_hallucinations


def _lines(*rows):
    return [
        {"start_time": a, "end_time": b, "start_seconds": ai._parse_transcript_timestamp_seconds(a),
         "end_seconds": ai._parse_transcript_timestamp_seconds(b), "text": text}
        for a, b, text in rows
    ]


def _segment(start, end):
    return TranscriptSegment(start_time=start, end_time=end, text="x y z", relevance_score=0.8, reasoning="r")


def test_a_clip_that_opens_mid_thought_starts_where_the_subject_is_introduced():
    lines = _lines(
        ("00:10", "00:16", "Meu pai comprou um carro velho no leilão."),
        ("00:16", "00:22", "Aí ele abriu o capô e tinha um gato lá dentro."),
        ("00:22", "00:50", "A gente riu por meia hora."),
    )
    segment = _segment("00:16", "00:50")
    assert _pull_start_for_context(segment, lines, 16, 50, max_duration=60) == 10
    assert segment.start_time == "00:10"


def test_a_clip_that_opens_cleanly_or_would_grow_too_long_stays():
    lines = _lines(("00:00", "00:20", "Contexto."), ("00:20", "00:30", "Eu nunca contei isso."), ("00:30", "01:20", "..."))
    clean = _segment("00:20", "01:20")
    assert _pull_start_for_context(clean, lines, 20, 80, max_duration=90) == 20
    dangling = _lines(("00:00", "00:20", "Contexto."), ("00:20", "00:30", "Então ele saiu."), ("00:30", "01:20", "..."))
    long_clip = _segment("00:20", "01:20")
    assert _pull_start_for_context(long_clip, dangling, 20, 80, max_duration=70) == 20  # would pass the limit


def _words(*rows):
    return [{"text": t, "start": a, "end": b} for t, a, b in rows]


def test_caption_lines_break_on_sentences_pauses_and_width():
    words = clean_caption_words(_words(
        ("Olha", 0.0, 0.3), ("isso.", 0.3, 0.6), ("Ninguém", 0.7, 1.0), ("acreditou", 1.0, 1.4),
        ("depois", 3.0, 3.3), ("extraordinariamente", 3.3, 4.0), ("rápido", 4.0, 4.3),
    ))
    assert caption_chunks(words, max_words=4, max_chars=28) == [[0, 1], [2, 3], [4, 5], [6]]


def test_caption_words_get_sane_timings():
    words = clean_caption_words(_words(("b", 1.0, 0.9), ("", 1.2, 1.3), ("a", 0.5, 1.5), ("c", 1.4, 1.6)))
    assert [w["text"] for w in words] == ["a", "b", "c"]
    for first, second in zip(words, words[1:]):
        assert first["end"] <= second["start"] and first["start"] < first["end"]


def test_made_up_whisper_lines_are_dropped():
    result = {"text": "", "segments": [
        {"text": " Fala, galera!", "no_speech_prob": 0.1, "avg_logprob": -0.3},
        {"text": " Legendas pela comunidade Amara.org", "no_speech_prob": 0.2, "avg_logprob": -0.4},
        {"text": " Obrigado por assistir.", "no_speech_prob": 0.9, "avg_logprob": -1.4},
        {"text": " não não não não não não não não não não", "no_speech_prob": 0.1, "avg_logprob": -0.5},
        {"text": " Bora pro próximo.", "no_speech_prob": 0.1, "avg_logprob": -0.3},
    ]}
    kept = drop_whisper_hallucinations(result)
    assert [s["text"].strip() for s in kept["segments"]] == ["Fala, galera!", "Bora pro próximo."]


def test_every_judge_reads_the_same_playbook():
    for prompt in (ai.transcript_analysis_system_prompt, ai.candidate_rerank_system_prompt,
                   ai.clip_review_system_prompt, ai.live_moments_system_prompt):
        assert "COLD-VIEWER TEST" in prompt and "GAMEPLAY / LIVE STREAM" in prompt


def test_desktop_transcribes_in_portuguese_unless_told(monkeypatch):
    from src.config import Config

    monkeypatch.setenv("KORTES_EDITION", "desktop")
    monkeypatch.delenv("TRANSCRIPTION_LANGUAGE", raising=False)
    assert Config().transcription_language == "pt"
    monkeypatch.setenv("TRANSCRIPTION_LANGUAGE", "auto")
    assert Config().transcription_language == ""
