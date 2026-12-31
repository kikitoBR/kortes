"""The editor opens a clip like the ready one, and keeps the person's work over a new version of it."""

import copy
import shutil
import subprocess

import pytest

from src import desktop, youtube_sections
from src.editor_document import EditDocument, atomic_json, camera_filter, follows_camera, render_document
from src.editor_look import (
    CutMap,
    clip_captions,
    clip_title,
    move_document,
    move_segments,
    refresh_document,
    slice_camera,
    split_from,
)
from src.failures import failure_report
from src.services.editor_service import carry_editor, editor_dir, joined_camera, read_state

CAMERA = {"pieces": [[0, 1, 0.2, 0.2], [1, 3, 0.8, 0.8]], "push": 0, "duration": 3}


def document(**changes):
    return EditDocument.model_validate({
        "segments": [{"id": "a", "start": 0, "end": 3}],
        "words": [
            {"id": "w0", "start": 0.2, "end": 0.6, "text": "Olha"},
            {"id": "w1", "start": 1.2, "end": 1.6, "text": "isso"},
        ],
        **changes,
    }).model_dump()


def test_only_what_nobody_touched_takes_the_new_look():
    before = document()
    fresh = document(
        framing={"follow": True}, title={"enabled": True, "text": "Que susto"},
        captions={"template": "hormozi", "color": "#00FF00"},
    )
    draft = copy.deepcopy(before)
    draft["framing"]["zoom"] = 1.4
    draft["captions"]["color"] = "#123456"
    draft["words"][0]["text"] = "Olhe"
    result = refresh_document(draft, before, fresh)
    assert result["title"]["text"] == "Que susto"
    assert result["captions"]["color"] == "#123456"
    assert [word["text"] for word in result["words"]] == ["Olhe", "isso"]
    assert result["framing"]["zoom"] == 1.4


@pytest.mark.parametrize("x, follows", [(0.5, True), (0.2, False)])
def test_a_zoom_from_before_follows_the_speaker_unless_it_was_moved(x, follows):
    before = document()
    del before["framing"]["follow"]
    draft = copy.deepcopy(before)
    draft["framing"].update(zoom=1.5, x=x)
    result = refresh_document(draft, before, document(framing={"follow": True}))
    assert result["framing"]["follow"] is follows
    assert (result["framing"]["zoom"], result["framing"]["x"]) == (1.5, x)


def test_cuts_and_corrections_go_with_a_clip_that_starts_earlier():
    before, draft = document(), document()
    draft["segments"] = [{"id": "a", "start": 0, "end": 1}, {"id": "b", "start": 2, "end": 3}]
    draft["words"][1]["text"] = "ISSO"
    fresh = document(
        segments=[{"id": "n", "start": 0, "end": 5}],
        words=[
            {"id": "n0", "start": 2.2, "end": 2.6, "text": "Olha"},
            {"id": "n1", "start": 3.2, "end": 3.6, "text": "isso"},
        ],
    )
    # The clip was 10-13 s of the source and is now 8-13 s.
    result = move_document(draft, before, fresh, [(10, 13)], [(8, 13)], 3, 5)
    assert [(s["start"], s["end"]) for s in result["segments"]] == [(0.0, 3.0), (4.0, 5.0)]
    assert [word["text"] for word in result["words"]] == ["Olha", "ISSO"]
    EditDocument.model_validate(result).validate_duration(5)


def test_a_trimmed_end_does_not_open_a_hole_in_a_longer_clip():
    kept = [{"id": "a", "start": 1, "end": 2}]  # 11-12 s of 10-13 s
    moved = move_segments(kept, CutMap([(10, 13)]), CutMap([(5, 18)]), 3, 13)
    assert [(s["start"], s["end"]) for s in moved] == [(0.0, 13.0)]
    # The same ends, a moment further: still trimmed.
    moved = move_segments(kept, CutMap([(10, 13)]), CutMap([(9.6, 13.8)]), 3, 4.2)
    assert [(round(s["start"], 2), round(s["end"], 2)) for s in moved] == [(1.4, 2.4)]


def test_title_and_captions_of_the_ready_clip():
    clip = {"hook_title": "Que susto", "title_shown": None}
    assert clip_title(clip, {})["enabled"] is True
    assert clip_title(clip, {"title_overlay": False})["enabled"] is False
    # Typed by hand on a video made with titles off: it stays.
    assert clip_title({**clip, "title_shown": True}, {"title_overlay": False})["enabled"] is True
    # The look picked for this clip, else the video's.
    settings = {"title_style": {"preset": "faixa", "position": "middle"}}
    assert clip_title(clip, settings)["position"] == "middle"
    assert clip_title({**clip, "title_style": {"preset": "classico", "position": "bottom"}}, settings)["position"] == "bottom"
    look = clip_captions({"caption_template": "hormozi", "font_size": 200}, {}, {"position_y": 0.6})
    assert (look["template"], look["y"], look["size"]) == ("hormozi", 0.6, 132)
    assert clip_captions({}, {"add_subtitles": False}, {})["enabled"] is False
    EditDocument.model_validate(document(captions=look))


def test_the_camera_follows_and_stops_when_the_person_takes_over():
    framing = EditDocument.model_validate(document(framing={"follow": True})).framing
    assert follows_camera(framing, CAMERA) and not follows_camera(framing, None)
    assert not follows_camera(framing.model_copy(update={"follow": False}), CAMERA)
    assert not follows_camera(framing.model_copy(update={"fit": "contain"}), CAMERA)
    assert "crop=202:360" in camera_filter(framing, CAMERA, 640, 360, 540, 960, 0, 3, 30)
    assert slice_camera(CAMERA, 0.5, 2, 10) == [[10, 10.5, 0.2, 0.2], [10.5, 11.5, 0.8, 0.8]]


def test_joined_clips_keep_each_ones_camera():
    entries = [
        {"document": document(framing={"follow": True}), "state": {"camera": CAMERA, "width": 640, "height": 360}},
        {"document": document(framing={"x": 1}), "state": {"camera": None, "width": 640, "height": 360}},
    ]
    pieces = joined_camera(entries, 6)["pieces"]
    assert pieces[:2] == [[0, 1, 0.2, 0.2], [1, 3, 0.8, 0.8]]
    assert pieces[2][:2] == [3, 6] and pieces[2][2] > 0.8
    assert joined_camera([entries[1]], 3) is None


def test_split_boxes_stay_inside_the_picture():
    boxes = split_from({"split": [{"x": -0.1, "y": 0, "w": 0.5, "h": 1}, {"x": 0.7, "y": 0, "w": 0.5, "h": 1}]})
    assert boxes["top"]["x"] == 0 and boxes["bottom"]["x"] + boxes["bottom"]["w"] <= 1
    assert split_from({"pieces": []}) is None


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is required")
@pytest.mark.parametrize("framing, expected", [
    ({"follow": True}, ("red", "blue")),
    ({"follow": True, "zoom": 1.5}, ("red", "blue")),
    ({"follow": False, "x": 0}, ("red", "red")),
    ({"layout": "split", "split": {"top": {"x": 0, "y": 0, "w": 0.4, "h": 1}, "bottom": {"x": 0.6, "y": 0, "w": 0.4, "h": 1}}}, None),
])
def test_the_export_shows_who_the_camera_points_at(tmp_path, framing, expected):
    """Red on the left, blue on the right; the camera goes from one to the other at 1 s."""
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
        "color=red:s=320x360:r=30:d=3[l];color=blue:s=320x360:r=30:d=3[r];[l][r]hstack",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(tmp_path / "clean.mp4"),
    ], check=True)
    atomic_json(tmp_path / "asset.json", {"status": "ready", "camera": CAMERA})
    atomic_json(tmp_path / "job-j.json", {"status": "queued", "progress": 0})
    draft = EditDocument.model_validate(document(framing=framing, words=[], captions={"enabled": False}))
    render_document(tmp_path, "j", draft, "tiktok")
    output = tmp_path / "export-j.mp4"

    def color(at, y):
        pixel = subprocess.run([
            "ffmpeg", "-loglevel", "error", "-ss", str(at), "-i", str(output), "-frames:v", "1",
            "-vf", f"crop=20:20:iw/2:ih*{y},scale=1:1,format=rgb24", "-f", "rawvideo", "-",
        ], check=True, capture_output=True).stdout
        return "red" if pixel[0] > pixel[2] else "blue"

    if expected:
        assert (color(0.5, 0.5), color(2, 0.5)) == expected
    else:
        assert (color(1, 0.2), color(1, 0.8)) == ("red", "blue")


def prepared(folder, **asset):
    folder.mkdir(parents=True)
    (folder / "clean.mp4").write_bytes(b"video")
    (folder / "thumbnails.jpg").write_bytes(b"image")
    atomic_json(folder / "original.json", document())
    atomic_json(folder / "draft.json", {"revision": 2, "document": document(muted=True)})
    atomic_json(folder / "asset.json", {"status": "ready", "duration": 3, "camera": CAMERA, **asset})


def test_a_clip_prepared_by_an_older_version_is_refreshed_when_opened(tmp_path):
    prepared(tmp_path / "old")
    prepared(tmp_path / "now", look=2)
    assert read_state(tmp_path / "old")["status"] == "unprepared"
    assert read_state(tmp_path / "now")["draft"]["document"]["muted"] is True


def test_another_moment_takes_only_the_draft_along(tmp_path):
    prepared(editor_dir(str(tmp_path), "t", "c", "old.mp4"), look=2)
    assert carry_editor(str(tmp_path), "t", "c", "old.mp4", "new.mp4", [(10, 13)], [(8, 13)])
    new = editor_dir(str(tmp_path), "t", "c", "new.mp4")
    assert [item.name for item in new.iterdir() if item.suffix != ".lock"] == ["carried.json"]
    # Remade again before anyone opened the editor.
    assert carry_editor(str(tmp_path), "t", "c", "new.mp4", "newer.mp4", [(8, 13)], [(8, 13)])
    assert (editor_dir(str(tmp_path), "t", "c", "newer.mp4") / "carried.json").exists()


def test_an_edited_copy_and_the_ready_cut_live_side_by_side(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")

    def names():
        return sorted(item.name for item in (tmp_path / "out" / "Video").iterdir())

    def copy_to(title, edited=False):
        return desktop.copy_clip_to_folder(str(tmp_path / "out"), "Video", str(clip), 3, title, edited)

    copy_to("Que susto")
    copy_to("Que susto", edited=True)
    assert names() == ["03 - Que susto (editado).mp4", "03 - Que susto.mp4"]
    copy_to("Outro título")
    copy_to("Mais um", edited=True)
    assert names() == ["03 - Mais um (editado).mp4", "03 - Outro título.mp4"]
    assert desktop.clip_file_name({"clip_order": 2, "hook_title": 'A: "B"?'}) == "02 - A B.mp4"
    assert desktop.clip_file_name({"clip_order": 2}, " (capa)", ".jpg") == "02 - Corte 2 (capa).jpg"


def test_a_long_tool_log_keeps_its_start_and_its_end():
    report = failure_report(RuntimeError("começo " + "x" * 2000 + " Permission denied"), "Exportar no editor")
    assert "Exportar no editor" in report and "começo" in report and "Permission denied" in report


async def test_a_stopped_workers_jobs_are_free_again(monkeypatch):
    class Redis:
        gone = ()

        async def zrange(self, *_):
            return [b"one", b"two"]

        async def delete(self, *keys):
            self.gone = keys
            return len(keys)

    redis = Redis()
    monkeypatch.delenv("KORTES_EDITION", raising=False)
    assert await desktop.release_dead_jobs(redis, "q") == 0 and not redis.gone
    monkeypatch.setenv("KORTES_EDITION", "desktop")
    assert await desktop.release_dead_jobs(redis, "q") == 2
    assert redis.gone == ("arq:in-progress:one", "arq:in-progress:two")


def test_a_refused_youtube_part_is_asked_again_with_new_links(monkeypatch, tmp_path):
    asked, tries = [], []
    monkeypatch.setattr(youtube_sections, "LINK_RETRY_SECONDS", 0)
    monkeypatch.setattr(youtube_sections, "youtube_format_info", lambda *_: asked.append(1) or {"duration": 3600, "link": len(asked)})

    def download(info, window, work, output, *_):
        tries.append(info["link"])
        if len(tries) < 3:
            raise youtube_sections.SectionDownloadError("403 Forbidden")
        return 0.0

    monkeypatch.setattr(youtube_sections, "_fast_download", download)
    monkeypatch.setattr(youtube_sections, "_exact_cut", lambda *_: pytest.fail("not needed"))
    found = youtube_sections.download_youtube_section("https://youtu.be/dQw4w9WgXcQ", 100, 160)
    assert found and found[2] == 3600
    assert tries == [1, 2, 3]


def test_captions_stay_on_time_when_the_text_has_more_or_fewer_words():
    from src.clip_editor import _caption_words_with_timings

    spoken = [
        {"text": text, "start": i * 0.5, "end": i * 0.5 + 0.4}
        for i, text in enumerate("Olha só, isso aqui vale muito dinheiro hoje".split())
    ]

    def times(text):
        words = _caption_words_with_timings(text.split(), spoken, 4)
        assert all(a["start"] < b["start"] and a["end"] <= b["start"] + 0.05 for a, b in zip(words, words[1:]))
        return {word["text"]: round(word["start"], 2) for word in words}

    # The saved text stops before the clip does (it grew to the end of a sentence).
    assert times("Olha só, isso aqui vale") == {"Olha": 0, "só,": 0.5, "isso": 1, "aqui": 1.5, "vale": 2}
    # Two words taken out, one put in, one corrected.
    assert times("Olha isso vale muito dinheiro agora hoje")["hoje"] == 3.5
    added = times("Olha só, isso aqui VALE mesmo muito dinheiro hoje")
    assert added["VALE"] == 2 and 2 < added["mesmo"] < 2.5 and added["muito"] == 2.5
    assert len(times("nada a ver com o áudio daqui não mesmo viu")) == 10


def test_an_accent_from_another_font_does_not_bump_the_title_band():
    from src.caption_templates import get_template
    from src.media.captions import CaptionFontCoverage, build_hook_title_ass

    coverage = CaptionFontCoverage("THEBOLDFONT", "THE BOLD FONT")
    if not coverage.fallback_name:
        pytest.skip("fonts not installed")

    def events(title):
        style = {"preset": "duas_cores"}
        return build_hook_title_ass(title, get_template("hormozi"), 1080, 1920, 20, "THE BOLD FONT", 60, coverage, style)[1]

    assert len(events("Olha isso aqui")) == len([1 for event in events("Olha isso aqui") if "HookBox" in event])
    band, text = events("Ninguém")
    assert ",HookBox," in band and "NINGUEM" in band and r"\1a&HFF&" in band
    assert ",Hook," in text and r"\bord0" in text and "É" in text
