"""Transcription through the Kortes site: in parts, joined without losing words, finished on the PC when it must be."""

import json
from types import SimpleNamespace

import httpx
import pytest

from src.media import cloud_transcription as cloud
from src.media import transcription

CONFIG = SimpleNamespace(
    desktop=True, kortes_site_url="https://site.test", transcription_provider="assemblyai",
    transcription_fallback="whisper", assembly_ai_api_key=None, transcription_language="pt", whisper_model="small",
)


def lines(start, seconds, speaker=None):
    """One word a second of the recording's own clock, on the part's clock."""
    first = int(start) if start == int(start) else int(start) + 1
    return [
        {
            "start": t - start, "end": t - start + 0.6, "text": f"w{t}",
            "words": [{"word": f"w{t}", "start": t - start, "end": t - start + 0.6, "probability": 0.9, "speaker": speaker}],
        }
        for t in range(first, int(start + seconds))
    ]


class Site:
    """The site: transcribes each part, or answers what the test says."""

    def __init__(self, answer=None):
        self.answer = answer or (lambda request, start, seconds: httpx.Response(
            200, json={"status": "done", "segments": lines(start, seconds, "A"), "language": "pt"}))
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if request.method == "POST":
            report = request.url.path.endswith("/report")
            return self.answer(request, 0.0 if report else float(request.content), float(request.url.params.get("seconds", 0)))
        return self.answer(request, 0.0, 0.0)


@pytest.fixture
def site(monkeypatch):
    server = Site()
    monkeypatch.setattr(cloud, "_pause_until", 0.0)
    monkeypatch.setattr(cloud, "_session", lambda: "ks_test")
    monkeypatch.setattr(cloud, "_local_only", lambda: False)
    monkeypatch.setattr(cloud, "_client", lambda config: httpx.Client(
        base_url="https://site.test/api/v1", transport=httpx.MockTransport(server)))
    monkeypatch.setattr(cloud, "_cut_audio", lambda audio, start, seconds: str(start).encode())
    monkeypatch.setattr(cloud.time, "sleep", lambda seconds: None)
    return server


def run(tmp_path, duration, local=None, **options):
    local = local or (lambda start, seconds: pytest.fail("the PC must not transcribe"))
    return cloud.transcribe(tmp_path / "a.mp3", duration, "pt", CONFIG, tmp_path / "a.cloud_parts.json", local, **options)


def words(result):
    return [w["word"] for s in result["segments"] for w in s["words"]]


def test_a_long_recording_keeps_every_word_once(site, tmp_path):
    steps = []
    result = run(tmp_path, 1000.0, on_progress=steps.append)
    assert words(result) == [f"w{t}" for t in range(1000)]
    starts = [w["start"] for s in result["segments"] for w in s["words"]]
    assert starts == [float(t) for t in range(1000)]
    assert len(site.requests) == 4
    assert steps[-1] == 1.0 and steps == sorted(steps)
    # "A" of one part may be someone else in the next one.
    assert {w["speaker"] for s in result["segments"] for w in s["words"]} == {"1A", "2A", "3A", "4A"}


def test_a_short_recording_is_one_request_and_leaves_no_file(site, tmp_path):
    assert words(run(tmp_path, 20.0, speakers=False)) == [f"w{t}" for t in range(20)]
    assert len(site.requests) == 1
    assert "speakers" not in site.requests[0].url.params
    assert site.requests[0].url.params["language"] == "pt"
    assert list(tmp_path.iterdir()) == []


def test_a_tail_shorter_than_the_overlap_is_not_a_part_of_its_own(site, tmp_path):
    assert words(run(tmp_path, 304.0)) == [f"w{t}" for t in range(304)]
    assert len(site.requests) == 1


def test_what_no_account_takes_is_done_on_the_pc(site, tmp_path, monkeypatch):
    monkeypatch.setattr(cloud, "PARALLEL_PARTS", 1)
    good = site.answer
    site.answer = lambda request, start, seconds: good(request, start, seconds) if start < 300 else httpx.Response(
        503, json={"code": "no_capacity"})
    here = []

    def local(start, seconds):
        here.append(start)
        return lines(start, seconds)

    assert words(run(tmp_path, 1000.0, local=local)) == [f"w{t}" for t in range(1000)]
    assert here == [300.0, 600.0, 900.0]
    assert len(site.requests) == 2  # told once, it does not insist
    assert cloud.available(CONFIG) is False
    assert len(site.requests) == 2


def test_waits_for_a_part_still_working(site, tmp_path):
    good, polls = site.answer, []

    def answer(request, start, seconds):
        if request.method == "POST":
            return httpx.Response(200, json={"status": "working", "id": "job-1"})
        if request.method == "DELETE":
            return httpx.Response(200, json={"ok": True})
        polls.append(request.url.path)
        if len(polls) < 3:
            return httpx.Response(200, json={"status": "working", "id": "job-1"})
        return good(request, 0.0, 20.0)

    site.answer = answer
    assert len(words(run(tmp_path, 20.0))) == 20
    assert polls == ["/api/v1/transcribe/job-1"] * 3


def test_a_part_one_provider_failed_goes_to_the_other(site, tmp_path):
    good = site.answer

    def answer(request, start, seconds):
        if request.method == "GET":
            return httpx.Response(502, json={"code": "failed"})
        if request.url.params.get("skip") == "assemblyai":
            return good(request, start, seconds)
        return httpx.Response(200, json={"status": "working", "id": "job-1"})

    site.answer = answer
    assert len(words(run(tmp_path, 20.0))) == 20


def test_the_text_is_forgotten_there_and_problems_reach_the_panel(site, tmp_path, monkeypatch):
    good, seen = site.answer, []

    def answer(request, start, seconds):
        seen.append((request.method, request.url.path, bytes(request.content)))
        if request.method == "DELETE":
            return httpx.Response(200, json={"ok": True})
        if request.method == "POST":
            return httpx.Response(200, json={"status": "working", "id": "job-1"})
        return good(request, 0.0, 20.0)

    site.answer = answer
    assert len(words(run(tmp_path, 20.0))) == 20
    assert seen[-1][:2] == ("DELETE", "/api/v1/transcribe/job-1")

    # ffmpeg broken: this PC does it, and the panel hears why.
    monkeypatch.setattr(cloud, "_cut_audio", lambda *a: (_ for _ in ()).throw(RuntimeError("ffmpeg could not cut")))
    monkeypatch.setattr(cloud, "_send", lambda *a: pytest.fail("nothing to send"))
    assert len(words(run(tmp_path, 20.0, local=lines))) == 20
    assert seen[-1][1] == "/api/v1/transcribe/report"
    assert json.loads(seen[-1][2]) == {"code": "app", "detail": "RuntimeError: ffmpeg could not cut"}


def test_goes_on_from_the_parts_already_done(site, tmp_path):
    good = site.answer

    def broken(start, seconds):
        raise RuntimeError("closed")

    site.answer = lambda request, start, seconds: good(request, start, seconds) if start < 300 else httpx.Response(503, json={})
    cloud.PARALLEL_PARTS, before = 1, cloud.PARALLEL_PARTS
    try:
        with pytest.raises(RuntimeError):
            run(tmp_path, 1000.0, local=broken)
    finally:
        cloud.PARALLEL_PARTS = before
    assert list(json.loads((tmp_path / "a.cloud_parts.json").read_text())["parts"]) == ["0"]
    site.answer, site.requests = good, []
    assert words(run(tmp_path, 1000.0)) == [f"w{t}" for t in range(1000)]
    assert len(site.requests) == 3


def said(text, start, step, speaker=None):
    """A line whose words come one every ``step`` seconds."""
    found = [{"word": w, "start": start + i * step, "end": start + (i + 1) * step, "speaker": speaker}
             for i, w in enumerate(text.split())]
    return {"start": start, "end": found[-1]["end"], "text": text, "words": found}


def joined(before, after):
    end, begin = cloud._seam(before, after, 300.0, 306.0)
    kept = cloud._between(before, 0.0, end) + cloud._between(after, begin, float("inf"))
    return " ".join(w["word"] for s in kept for w in s["words"])


def test_a_word_across_the_seam_is_kept_once():
    segment = said("a b c d", 299.5, 1.0)
    assert joined([segment], [segment]) == "a b c d"
    # Only one part heard words in the stretch: it keeps them all.
    assert cloud._seam([], [segment], 300.0, 306.0) == (300.0, 300.0)
    assert cloud._seam([segment], [], 300.0, 306.0) == (306.0, 306.0)
    kept = cloud._between([segment], 300.4, 301.5)
    assert [w["word"] for w in kept[0]["words"]] == ["b"] and kept[0]["text"] == "b"


def test_last_words_squeezed_by_the_provider_are_not_said_twice():
    # Seen in a real video: AssemblyAI gave the last words of a part 0.02 s each, before their real time.
    before = [said("um caju do maior cajueiro do mundo.", 301.4, 0.2),
              said("Nessa altura do campeonato, você já deve", 302.76, 0.02)]
    after = [said("cajueiro do mundo. Nessa altura do campeonato você já deve tá olhando o cajueiro", 302.3, 0.25)]
    assert joined(before, after).replace(",", "") == (
        "um caju do maior cajueiro do mundo. Nessa altura do campeonato você já deve tá olhando o cajueiro")


def test_parts_that_wrote_different_words_meet_in_the_longest_pause():
    before = [said("alfa beta", 300.0, 0.5), said("gama", 304.0, 0.5)]
    after = [said("alpha betta", 300.0, 0.5), said("gamma delta", 304.0, 0.5)]
    assert cloud._seam(before, after, 300.0, 306.0) == (302.5, 302.5)
    assert joined(before, after) == "alfa beta gamma delta"


@pytest.mark.parametrize("session,local_only,desktop,expected", [
    ("ks_test", False, True, True), (None, False, True, False), ("ks_test", True, True, False), ("ks_test", False, False, False),
])
def test_only_a_signed_in_desktop_that_allows_it_asks_the_site(site, monkeypatch, session, local_only, desktop, expected):
    site.answer = lambda *_: httpx.Response(200, json={"available": True})
    monkeypatch.setattr(cloud, "_session", lambda: session)
    monkeypatch.setattr(cloud, "_local_only", lambda: local_only)
    assert cloud.available(SimpleNamespace(**{**vars(CONFIG), "desktop": desktop})) is expected
    assert len(site.requests) == (1 if expected else 0)


def test_an_old_site_or_no_internet_means_this_pc(site):
    site.answer = lambda *_: httpx.Response(404, text="<html>")
    assert cloud.available(CONFIG) is False
    cloud._pause_until = 0.0
    site.answer = lambda *_: (_ for _ in ()).throw(httpx.ConnectError("offline"))
    assert cloud.available(CONFIG) is False
    assert transcription.transcribes_on_this_pc(CONFIG) is True


def test_the_transcript_is_saved_like_any_other(site, tmp_path, monkeypatch):
    good = site.answer
    site.answer = lambda request, start, seconds: httpx.Response(200, json={"available": True}) if request.method == "GET" else good(request, start, seconds)
    video = tmp_path / "video.mp4"
    monkeypatch.setattr(transcription, "get_config", lambda: CONFIG)
    monkeypatch.setattr(transcription, "_prepare_audio_for_transcription", lambda path: path)
    monkeypatch.setattr(transcription, "_audio_seconds", lambda path: 400.0)
    monkeypatch.setattr(transcription, "_get_transcript_with_whisper", lambda *a, **k: pytest.fail("not here"))
    text = transcription.get_video_transcript(video)
    assert text.startswith("[00:00 - 00:00] w0")
    data = transcription.load_cached_transcript_data(video)
    assert len(data["words"]) == 400 and data["words"][399]["start"] == 399000 and data["words"][0]["speaker"] == "1A"
    assert data["language_code"] == "pt"
    assert not list(tmp_path.glob("*.cloud_parts.json"))


OUT_OF_CREDIT = RuntimeError("Your current account balance is negative. Please top up to continue using the API.")


@pytest.mark.parametrize(("own_key", "own_error", "expected"), [
    ("chave-do-cliente", None, ["own"]),
    ("chave-do-cliente", OUT_OF_CREDIT, ["own", "kortes"]),
    (None, None, ["kortes"]),
])
@pytest.mark.parametrize("live", [False, True])
def test_the_customers_key_is_spent_before_the_kortes_accounts(tmp_path, monkeypatch, own_key, own_error, expected, live):
    from src.workers import live as live_worker

    config = SimpleNamespace(**{**vars(CONFIG), "assembly_ai_api_key": own_key}, fast_mode_transcript_model="universal-2")
    used = []

    def own(*args, **kwargs):
        used.append("own")
        if own_error:
            raise own_error
        return "texto"

    def kortes(*args, **kwargs):
        used.append("kortes")
        return "texto"

    monkeypatch.setattr(transcription, "get_config", lambda: config)
    monkeypatch.setattr(live_worker, "get_config", lambda: config)
    monkeypatch.setattr(transcription, "_get_transcript_with_assemblyai", own)
    monkeypatch.setattr(transcription, "get_transcript_without_own_key", kortes)
    if live:
        live_worker.transcribe_live_audio(tmp_path / "piece.m4a")
    else:
        assert transcription.get_video_transcript(tmp_path / "video.mp4") == "texto"
    assert used == expected
