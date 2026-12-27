""""Auto 9:16" fills the frame in every scene, and moves only where the picture cuts."""

import shutil
import subprocess
from pathlib import Path

import pytest

from src.media import reframing

W, CROP = 1920, 606
MIDDLE = 656.0


def scene(start, end, centre=None, area=0.02, every=1):
    count = int((end - start) * 3)
    return [(start + i / 3, centre if centre is not None and i % every == 0 else None, area) for i in range(count)]


def at(pieces, t):
    a, b, x0, x1 = next(p for p in pieces if p[0] <= t < p[1])
    return x0 + (x1 - x0) * (t - a) / (b - a)


def test_each_scene_has_its_own_crop_and_covers_the_clip():
    track = scene(0, 5, 400) + scene(5, 10) + scene(10, 15, 1500)
    pieces = reframing.build_fill_pieces(track, [5.0, 10.0], 15.0, W, CROP)
    assert [at(pieces, t) for t in (0.0, 4.99, 5.0, 9.99, 10.0, 14.9)] == [96, 96, MIDDLE, MIDDLE, 1196, 1196]
    assert pieces[0][0] == 0.0 and pieces[-1][1] == 15.0
    assert all(a[1] == b[0] for a, b in zip(pieces, pieces[1:]))


def test_a_person_far_away_stays_in_the_picture():
    pieces = reframing.build_fill_pieces(scene(0, 6, 1400, area=0.0005, every=2), [], 6.0, W, CROP)
    assert at(pieces, 3.0) == pytest.approx(1400 - CROP / 2, abs=2)


def test_a_stray_face_among_leaves_does_not_pull_the_crop():
    one_big = scene(0, 1, None) + [(1.0, 1700.0, 0.01)]
    assert at(reframing.build_fill_pieces(one_big, [], 1.4, W, CROP), 0.5) == MIDDLE
    scattered = [(i / 3, float(c), 0.0005) for i, c in enumerate([100, 1800, 900, 300, 1600, 1000])]
    assert at(reframing.build_fill_pieces(scattered, [], 2.0, W, CROP), 1.0) == MIDDLE


def test_a_face_lost_inside_a_scene_does_not_make_the_crop_jump():
    pieces = reframing.build_fill_pieces(scene(0, 5, 400) + scene(5, 9), [], 9.0, W, CROP)
    assert {at(pieces, t) for t in (0.0, 4.9, 5.1, 8.9)} == {96.0}


def test_a_short_scene_with_no_face_found_keeps_the_crop_where_it_was():
    track = scene(0, 5, 400) + scene(5, 5.7) + scene(5.7, 9, 420)
    pieces = reframing.build_fill_pieces(track, [5.0, 5.7], 9.0, W, CROP)
    assert at(pieces, 5.3) == at(pieces, 4.9) == 96.0


@pytest.mark.parametrize("area, x", [(0.019, 96.0), (0.03, 1196.0)])
def test_a_face_seen_once_in_a_short_scene_counts_only_when_big(area, x):
    # A real clip: a skeleton on the wall, seen once in a 0.6 s shot of a hand drawing.
    track = scene(0, 5, 400, area=0.03) + [(5.33, 1500.0, area)] + scene(5.7, 9, 420, area=0.03)
    pieces = reframing.build_fill_pieces(track, [5.1, 5.6], 9.0, W, CROP)
    assert at(pieces, 5.3) == x


def plan(monkeypatch, track, cuts, duration):
    monkeypatch.setattr(reframing, "ffprobe_duration", lambda *_: duration)
    monkeypatch.setattr(reframing, "output_fps_for", lambda *_: 30)
    monkeypatch.setattr(reframing, "analyze_vertical_clip", lambda *_: (track, []))
    monkeypatch.setattr(reframing, "exact_scene_cuts", lambda *_: cuts)
    chain, _ = reframing.build_vertical_filter_plan(Path("in.mp4"), 1920, 1080)
    return reframing.crop_framing(chain, 1920, 1080, duration)["pieces"]


def test_the_crop_jumps_with_the_scene_when_every_scene_has_a_face(monkeypatch):
    track = scene(0, 8, 400) + scene(8, 16, 1500)
    pieces = plan(monkeypatch, track, [8.0], 16.0)
    assert [(a, b) for a, b, *_ in pieces] == [(0.0, 8.0), (8.0, 16.0)]
    assert pieces[0][3] == pytest.approx(96 / W, abs=0.002) and pieces[1][2] == pytest.approx(1196 / W, abs=0.002)
    # The same walk across the picture with no cut is still followed, without a jump.
    followed = plan(monkeypatch, track, [], 16.0)
    assert len(followed) > 3 and all(abs(a[3] - b[2]) < 0.01 for a, b in zip(followed, followed[1:]))


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs ffmpeg")
def test_scene_cuts_are_found_on_their_frame(tmp_path):
    clip = tmp_path / "clip.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc=s=320x180:r=30:d=1.5", "-f", "lavfi", "-i", "mandelbrot=s=320x180:r=30",
        "-filter_complex", "[1:v]trim=duration=1.5,setpts=PTS-STARTPTS[m];[0:v][m]concat=n=2:v=1[v]",
        "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", str(clip),
    ], check=True)
    assert reframing.exact_scene_cuts(clip) == [pytest.approx(1.5, abs=0.04)]
