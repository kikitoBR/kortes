"""The editor's copy of a one-stretch clip: no encoding, and exact to the frame."""

import json
import shutil
import subprocess

import numpy as np
import pytest

from src.media.ffmpeg import render_source_ranges_ffmpeg
from src.services.editor_service import copy_clean, encode_clean, make_assets

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is required")


def video(path, *codec):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30", "-f", "lavfi", "-i",
         "sine=f=300", "-t", "14", *codec, "-c:a", "aac", str(path)],
        check=True,
    )
    return path


def frame(path, second):
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", str(second), "-i", str(path), "-frames:v", "1", "-f", "rawvideo",
         "-pix_fmt", "gray", "-"], capture_output=True, check=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).astype(int)


H264 = ("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "120")


def test_copy_starts_and_ends_on_the_exact_frame(tmp_path):
    source = video(tmp_path / "source.mp4", *H264)
    clean = tmp_path / "clean.mp4"
    assert copy_clean(source, [(5.5, 11.5)], clean)
    for second in (0, 0.5, 5.9):
        assert np.array_equal(frame(clean, second), frame(source, 5.5 + second))
    made = make_assets(tmp_path)
    assert made["duration"] == pytest.approx(6, abs=0.05)
    assert made["fps"] == pytest.approx(30, abs=0.1) and made["hasAudio"] and len(made["waveform"]) == 160
    sizes = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(tmp_path / "thumbnails.jpg")],
        capture_output=True, check=True).stdout)["streams"][0]
    assert (sizes["width"], sizes["height"]) == (1920, 90)


def test_copy_reads_a_downloaded_part(tmp_path):
    part = video(tmp_path / "part.mp4", *H264)
    clean = tmp_path / "clean.mp4"
    assert copy_clean(tmp_path / "gone.mp4", [(105.0, 109.0)], clean, render_source=(part, 100.0))
    assert np.array_equal(frame(clean, 1), frame(part, 6))


def test_copy_takes_the_levelled_sound_of_the_finished_clip(tmp_path, monkeypatch):
    source = video(tmp_path / "source.mp4", *H264)
    finished, shorter = tmp_path / "finished.mp4", tmp_path / "shorter.mp4"
    for path, length in ((finished, "6"), (shorter, "3")):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "5.5", "-i", str(source), "-t", length, "-c:a", "aac", str(path)], check=True)
    measured = []
    monkeypatch.setattr("src.media.ffmpeg.loudnorm_filter_for", lambda path: measured.append(path))
    clean = tmp_path / "clean.mp4"
    assert copy_clean(source, [(5.5, 11.5)], clean, None, finished) and not measured
    assert np.array_equal(frame(clean, 1), frame(source, 6.5))
    assert make_assets(tmp_path)["hasAudio"]
    assert copy_clean(source, [(5.5, 11.5)], clean, None, shorter) and len(measured) == 1


def test_several_cuts_take_the_finished_sound_too(tmp_path):
    source, clean, finished = video(tmp_path / "source.mp4", *H264), tmp_path / "clean.mp4", tmp_path / "finished.mp4"
    cuts = [(1.0, 3.0), (3.4, 6.0), (6.5, 9.0)]
    assert render_source_ranges_ffmpeg(source, cuts, finished)
    assert encode_clean(source, cuts, clean, None, finished)
    made = make_assets(tmp_path)
    assert made["hasAudio"] and made["duration"] == pytest.approx(7.1, abs=0.5)
    assert np.abs(frame(clean, 1) - frame(finished, 1)).mean() < 1
    # Another length (the clip was changed since): levelled again by the usual render.
    clean.unlink()
    assert not encode_clean(source, cuts[:2], clean, None, finished) and not clean.exists()
    assert not encode_clean(source, cuts, clean, None, None)


@pytest.mark.parametrize("ranges,codec", [
    ([(1.0, 3.0), (5.0, 7.0)], H264),  # several cuts
    ([(2.0, 13.0)], ("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "9999")),  # slow to seek
    ([(2.0, 5.0)], ("-c:v", "mpeg4")),  # the page cannot play it
])
def test_other_clips_are_encoded_as_before(tmp_path, ranges, codec):
    source = video(tmp_path / "source.mp4", *codec)
    assert not copy_clean(source, ranges, tmp_path / "clean.mp4")
    assert not (tmp_path / "clean.mp4").exists()
