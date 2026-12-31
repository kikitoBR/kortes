import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest

from src.media import reframing, talking_face
from src.media.talking_face import FPS, _beside, crop_centre, follow_talker, people_in_scene, scenes, sound_features

CROP = 606
LEFT = {"cx": 500.0, "cy": 300.0, "w": 180.0, "h": 180.0}
RIGHT = {"cx": 1400.0, "cy": 300.0, "w": 180.0, "h": 180.0}


def look(colour):
    histogram = np.zeros(8, dtype=np.float32)
    histogram[colour] = 1.0
    return histogram


def talks(*parts):
    """[(seconds, left, right)] -> how likely each face is to be talking in every picture (above 0 = talking)."""
    return np.array([[a, b] for seconds, a, b in parts for _ in range(int(seconds * FPS))], dtype=float)


def follow(shots, scores, looks=None, **kwargs):
    return follow_talker(shots, scores, looks or {shot: [look(0), look(1)] for shot in shots}, **kwargs)


def test_the_camera_goes_to_whoever_starts_talking():
    shot = (0.0, 20.0)
    [first, second] = follow([shot], {shot: talks((10, 2, -2), (10, -2, 2))})[shot]

    assert (first[2], second[2]) == (0, 1)
    assert first[0] == 0.0 and second[1] == 20.0
    assert first[1] == second[0] == pytest.approx(10.0, abs=0.1)


def test_a_short_reaction_does_not_move_the_camera():
    shot = (0.0, 20.0)
    found = follow([shot], {shot: talks((10, 2, -2), (0.4, -2, 2), (9.6, 2, -2))})

    assert [face for _, _, face in found[shot]] == [0]


def test_a_voice_from_outside_the_picture_leaves_the_camera_where_it_is():
    shot = (0.0, 20.0)
    found = follow([shot], {shot: talks((10, 2, -2), (10, -2, -2))})

    assert [face for _, _, face in found[shot]] == [0]


def test_the_same_person_is_kept_when_the_angle_changes():
    shots = [(0.0, 10.0), (10.0, 14.0)]
    scores = {shots[0]: talks((10, 2, -2)), shots[1]: talks((4, 0.1, 0.0))}
    # In the second angle the person who was talking sits on the right.
    found = follow(shots, scores, {shots[0]: [look(0), look(1)], shots[1]: [look(1), look(0)]})

    assert found[shots[0]][0][2] == 0
    assert [face for _, _, face in found[shots[1]]] == [1]


def test_nobody_flashes_on_screen_next_to_a_scene_cut():
    shot = (0.0, 10.0)
    found = follow([shot], {shot: talks((0.6, -3, 3), (8.8, 3, -3), (0.6, -3, 3))})

    assert min(end - start for start, end, _ in found[shot]) >= 1.0 - 1e-6


def test_speaker_labels_hold_the_camera_inside_a_turn():
    shot = (0.0, 12.0)
    scores = {shot: talks((5, 1, -1), (3, -1, 1), (4, 1, -1))}
    turns = [{"speaker": "A", "start": 0.0, "end": 12.0}]

    assert len(follow([shot], scores)[shot]) == 3
    assert len(follow([shot], scores, turns=turns, labelled=True)[shot]) == 1


def test_no_scenes_is_not_an_error():
    assert follow_talker([(0.0, 5.0)], {}, {}) == {}


def test_the_sound_is_read_the_way_the_model_learned():
    # One row per 10 ms, 13 numbers, the first one the energy (python_speech_features' layout).
    tone = (np.sin(np.arange(16000) * 2 * np.pi * 440 / 16000) * 8000).astype(np.int16)
    loud, quiet = sound_features(tone), sound_features((tone // 100).astype(np.int16))

    assert loud.shape == (99, 13) and loud.dtype == np.float32
    assert np.allclose(loud[10:90, 0] - quiet[10:90, 0], 2 * np.log(100), atol=0.2)
    assert sound_features(np.zeros(16000, dtype=np.int16)).shape == (99, 13)


@pytest.fixture
def two_faces(tmp_path):
    def make(sound):
        path = tmp_path / "in.mp4"
        audio = ["-f", "lavfi", "-i", "sine=440:duration=2"] if sound else []
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2",
             *audio, "-pix_fmt", "yuv420p", "-shortest", str(path)],
            check=True,
        )
        samples = [(i * 0.3, [(120.0, 135.0, 80.0, 90.0), (440.0, 135.0, 80.0, 90.0)]) for i in range(7)]
        shots = [(0.0, 0.9), (0.9, 2.0)]
        return talking_face.talking_scores(path, 640, 360, {s: people_in_scene(samples, s, 202) for s in shots})
    return make


def test_the_model_scores_every_face_in_every_picture(two_faces):
    scores, looks = two_faces(sound=True)

    assert {shot: score.shape for shot, score in scores.items()} == {(0.0, 0.9): (23, 2), (0.9, 2.0): (27, 2)}
    assert all(np.isfinite(score).all() for score in scores.values())
    assert all(look.sum() == pytest.approx(1.0, abs=1e-3) for group in looks.values() for look in group)


def test_a_clip_without_sound_is_left_to_the_other_framings(two_faces):
    assert two_faces(sound=False) == ({}, {})


def test_a_scene_with_nobody_in_it_does_not_stop_the_others(tmp_path):
    # A channel's logo between two parts of an interview: the camera still follows who talks in the interview.
    faces = [(410.0, 210.0, 180.0, 180.0), (1310.0, 210.0, 180.0, 180.0)]
    samples = [(i * 0.3, [] if 4 <= i * 0.3 < 8 else faces) for i in range(40)]

    def scores(*args):
        people = args[-1]
        return {s: talks((s[1] - s[0], -2, 2)) for s in people}, {s: [look(0), look(1)] for s in people}

    with (
        patch.object(talking_face, "analyze_speaker_clip", return_value={"face_samples": samples}),
        patch.object(talking_face, "talking_scores", side_effect=scores),
    ):
        found = talking_face.talking_face_pieces(tmp_path / "in.mp4", 1920, 1080, CROP, 12.0, [4.0, 8.0])

    assert list(found) == [(0.0, 4.0), (8.0, 12.0)]
    assert all(piece[2] == pytest.approx(1400 - CROP / 2, abs=2) for pieces in found.values() for piece in pieces)


def test_a_neighbour_the_edge_would_cut_is_shown_whole_and_any_other_leaves_the_face_centred():
    cut = {**LEFT, "cx": 780.0}
    assert crop_centre([LEFT, cut], 0, CROP) == pytest.approx(500 + 280 + 126 - CROP / 2)
    assert crop_centre([LEFT, cut], 1, CROP) == pytest.approx(780 - 280 - 126 + CROP / 2)
    assert crop_centre([LEFT, RIGHT], 0, CROP) == 500.0  # far away: out of the picture
    assert crop_centre([LEFT, {**LEFT, "cx": 660.0}], 0, CROP) == 500.0  # already whole
    assert crop_centre([{**LEFT, "cx": 220.0}, LEFT, cut], 1, CROP) == 500.0  # one on each side


def test_whoever_talks_is_never_cut_to_show_a_neighbour():
    # A big face at the edge: to show it whole the crop would have to leave the one talking behind.
    assert crop_centre([{**LEFT, "cx": 0.0, "w": 500.0}, LEFT], 1, CROP) == 500.0


def test_the_crop_does_not_move_for_someone_who_is_not_there_yet():
    # The one talking is in the middle; the camera turns at the end of the scene and shows a friend on the left.
    def at(i):
        swing = min(250, max(0, i - 29) * 60)
        talker = (900.0 + swing, 200.0, 180.0, 180.0)
        return [talker] if i < 30 else [(620.0 + swing, 200.0, 180.0, 180.0), talker]

    group = people_in_scene([(i * 0.3, at(i)) for i in range(40)], (0.0, 12.0), CROP)
    assert [round(person["support"], 2) for person in group] == [0.26, 1.0]

    alone = _beside(group, 1, 0.0, 9.0)
    assert len(alone) == 1
    assert crop_centre(alone, 0, CROP) == group[1]["cx"]
    # Once both are there the friend is shown whole, measured from where the one talking is then.
    both = _beside(group, 1, 9.0, 12.0)
    assert both[1]["cx"] - both[0]["cx"] == pytest.approx(-280)
    assert crop_centre(both, 0, CROP) == pytest.approx(both[0]["cx"] - 280 - 126 + CROP / 2)


def test_people_are_told_apart_while_the_camera_swings():
    # Handheld: everyone drifts 350 px, so each person passes where the next one stood; one looks away for 1.5 s.
    def at(i):
        shift = 350 * np.sin(i / 8)
        faces = [(x + shift, 200.0, 110.0, 110.0) for x in (300.0, 700.0, 1100.0, 1450.0)]
        return faces[:1] + faces[2:] if 10 <= i < 15 else faces

    samples = [(i * 0.3, at(i)) for i in range(50)]
    people = people_in_scene(samples, (0.0, 15.0), CROP)

    assert len(people) == 4
    for person, first in zip(people, (300.0, 700.0, 1100.0, 1450.0)):
        assert all(face[0] == pytest.approx(first + 350 * np.sin(t / 0.3 / 8)) for t, face in person["faces"].items())


def test_the_same_head_found_twice_is_one_person():
    samples = [(i * 0.3, [(300.0, 200.0, 110.0, 110.0), (320.0, 215.0, 60.0, 60.0)]) for i in range(10)]
    assert len(people_in_scene(samples, (0.0, 3.0), CROP)) == 1


def test_scenes_match_the_fill_pieces():
    assert scenes([5.0, 0.05, 9.95], 10.0) == [(0.0, 5.0), (5.0, 10.0)]


@pytest.mark.parametrize("output_format", ["vertical", "vertical_pan"])
def test_both_formats_show_the_talking_face_without_speaker_labels(output_format, tmp_path):
    filters = []

    def ffmpeg(command, *_, **__):
        filters.append(" ".join(map(str, command)))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    track = [(i / 3, 500.0, 0.03) for i in range(30)]  # the biggest face is the silent one
    with (
        patch.object(reframing, "ffprobe_video_size", return_value=(1920, 1080)),
        patch.object(reframing, "ffprobe_duration", return_value=10.0),
        patch.object(reframing, "analyze_vertical_clip", return_value=(track, [])),
        patch.object(reframing, "exact_scene_cuts", return_value=[4.0]),
        patch.object(talking_face, "talking_face_pieces", return_value={(4.0, 10.0): [(4.0, 10.0, 1097.0, 1097.0)]}),
        patch.object(reframing, "run_ffmpeg_with_progress", side_effect=ffmpeg),
        patch.object(reframing, "run_ffmpeg_command", side_effect=ffmpeg),
    ):
        reframing.render_reframed_clip_ffmpeg(
            tmp_path / "in.mp4", tmp_path / "out.mp4", output_format, gameplay_checked=True
        )

    assert filters and "1097" in filters[0] and "196" in filters[0]


def test_the_dominant_face_is_used_when_the_model_fails_or_is_off(tmp_path):
    track = [(i / 3, 960.0, 0.03) for i in range(30)]
    with (
        patch.object(reframing, "ffprobe_duration", return_value=10.0),
        patch.object(reframing, "analyze_vertical_clip", return_value=(track, [])),
        patch.object(reframing, "exact_scene_cuts", return_value=[]),
        patch.object(talking_face, "talking_face_pieces", side_effect=RuntimeError("boom")) as lips,
    ):
        failed, _ = reframing.build_vertical_filter_plan(tmp_path / "in.mp4", 1920, 1080)
        assert lips.call_count == 1
        off, _ = reframing.build_vertical_filter_plan(tmp_path / "in.mp4", 1920, 1080, follow_speaker=False)
        assert lips.call_count == 1

    assert "crop=606:1080:656:0" in failed and "crop=606:1080:656:0" in off
