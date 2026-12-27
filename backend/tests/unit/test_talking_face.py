from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest

from src.media import reframing, talking_face
from src.media.talking_face import LIP_FPS, crop_centre, follow_talker, scenes

CROP = 606
LEFT = {"cx": 500.0, "cy": 300.0, "w": 180.0, "h": 180.0}
RIGHT = {"cx": 1400.0, "cy": 300.0, "w": 180.0, "h": 180.0}


def look(colour):
    histogram = np.zeros(8, dtype=np.float32)
    histogram[colour] = 1.0
    return histogram


def mouths(*parts):
    """[(seconds, left, right)] -> how much each mouth moves in every frame."""
    return np.array([[a, b] for seconds, a, b in parts for _ in range(int(seconds * LIP_FPS))], dtype=float)


def follow(shots, movement, looks=None, people=None, **kwargs):
    people = people or {shot: [LEFT, RIGHT] for shot in shots}
    looks = looks or {shot: [look(0), look(1)] for shot in shots}
    return follow_talker(shots, people, movement, looks, CROP, **kwargs)


def test_the_camera_goes_to_whoever_starts_talking():
    shot = (0.0, 20.0)
    [first, second] = follow([shot], {shot: mouths((10, 1.2, 0.5), (10, 0.5, 1.2))})[shot]

    assert (first[2], second[2]) == (0, 1)
    assert first[0] == 0.0 and second[1] == 20.0
    assert first[1] == second[0] == pytest.approx(10.0, abs=0.7)


def test_a_short_reaction_does_not_move_the_camera():
    shot = (0.0, 20.0)
    found = follow([shot], {shot: mouths((10, 1.1, 0.5), (0.6, 0.5, 1.1), (9.4, 1.1, 0.5))})

    assert [face for _, _, face in found[shot]] == [0]


def test_a_mouth_is_compared_with_itself_not_with_the_others():
    # The listener on the right always seems to move more (profile, beard): only the left one ever changes.
    shot = (0.0, 40.0)
    found = follow([shot], {shot: mouths((20, 0.45, 1.0), (20, 1.0, 0.95))})

    assert found[shot][-1][2] == 0


def test_the_same_person_is_kept_when_the_angle_changes():
    shots = [(0.0, 10.0), (10.0, 14.0)]
    unclear = mouths((4, 0.8, 0.85))
    movement = {shots[0]: mouths((10, 1.2, 0.5)), shots[1]: unclear}
    # In the second angle the person who was talking sits on the right.
    found = follow(shots, movement, {shots[0]: [look(0), look(1)], shots[1]: [look(1), look(0)]})

    assert found[shots[0]][0][2] == 0
    assert [face for _, _, face in found[shots[1]]] == [1]


def test_nobody_flashes_on_screen_next_to_a_scene_cut():
    shot = (0.0, 10.0)
    found = follow([shot], {shot: mouths((0.4, 0.3, 2.5), (9.2, 1.3, 0.4), (0.4, 0.3, 2.5))})

    assert min(end - start for start, end, _ in found[shot]) >= 1.0 - 1e-6


def test_speaker_labels_hold_the_camera_inside_a_turn():
    shot = (0.0, 12.0)
    movement = {shot: mouths((5, 1.1, 0.6), (3, 0.6, 1.1), (4, 1.1, 0.6))}
    turns = [{"speaker": "A", "start": 0.0, "end": 12.0}]

    assert len(follow([shot], movement)[shot]) == 3
    assert len(follow([shot], movement, turns=turns, labelled=True)[shot]) == 1


def test_unseen_mouths_are_not_an_error():
    shot = (0.0, 5.0)
    movement = mouths((5, 1.0, 0.5))
    movement[:, 1] = np.nan

    assert [face for _, _, face in follow([shot], {shot: movement})[shot]] == [0]
    assert follow_talker([shot], {}, {}, {}, CROP) == {}


def test_a_close_neighbour_is_framed_whole_and_a_far_one_left_out():
    near = {**LEFT, "cx": 780.0}
    assert crop_centre([LEFT, near], 0, CROP) == 640.0
    assert crop_centre([LEFT, RIGHT], 0, CROP) == 500.0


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


def test_the_dominant_face_is_used_when_the_lips_fail_or_are_off(tmp_path):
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
