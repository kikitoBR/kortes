"""Kortes Desktop keeps downloaded video for a few days, so the editor never downloads it again."""

import os
import time
from types import SimpleNamespace

import pytest

from src import source_parts, youtube_utils
from src.services import clip_source as clip_source_module
from src.services.clip_source import ClipSource

VIDEO = "abcdefghijk"
URL = f"https://www.youtube.com/watch?v={VIDEO}"


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    config = SimpleNamespace(temp_dir=str(tmp_path), source_parts_days=7, source_parts_max_gb=5)
    monkeypatch.setattr(source_parts, "get_config", lambda: config)
    monkeypatch.setattr(youtube_utils, "get_config", lambda: config)
    monkeypatch.setattr(source_parts.shutil, "disk_usage", lambda _: SimpleNamespace(free=100 * 1024**3))
    (tmp_path / "sections").mkdir()
    return config


def part(tmp_path, name, *, days=0.0, size=10):
    path = tmp_path / name
    path.write_bytes(b"x" * size)
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))
    return path


async def test_a_clip_part_is_downloaded_only_once(tmp_path, desktop, monkeypatch):
    calls = []

    def download(url, start, end):
        calls.append((start, end))
        return part(tmp_path / "sections", f"{VIDEO}-{len(calls)}.mkv"), start - 2, 3600.0

    monkeypatch.setattr(clip_source_module, "download_youtube_section", download)
    monkeypatch.setattr(clip_source_module, "known_source_duration", lambda _: 3600.0)
    source = ClipSource(tmp_path / f"{VIDEO}.m4a", URL, sections=True)
    first = await source.render_source(100.0, 160.0)
    source.release(first)
    assert first[0].exists()
    assert await source.render_source(100.0, 160.0) == first
    assert await source.render_source(110.0, 150.0) == first
    assert calls == [(100.0, 160.0)]
    # Longer than what is kept: this part has to come from YouTube.
    assert (await source.render_source(100.0, 170.0))[0] != first[0]
    assert calls[-1] == (100.0, 170.0)


async def test_the_web_still_deletes_each_part(tmp_path, desktop, monkeypatch):
    desktop.source_parts_days = 0
    monkeypatch.setattr(clip_source_module, "download_youtube_section",
                        lambda *_: (part(tmp_path / "sections", f"{VIDEO}-1.mkv"), 98.0, None))
    source = ClipSource(tmp_path / f"{VIDEO}.m4a", URL, sections=True)
    rendered = await source.render_source(100.0, 160.0)
    source.release(rendered)
    assert not rendered[0].exists()


def test_the_whole_video_stays_after_the_cut(tmp_path, desktop):
    video, audio = part(tmp_path, f"{VIDEO}.mp4"), part(tmp_path, f"{VIDEO}.m4a")
    youtube_utils.cleanup_downloaded_files(VIDEO)
    assert video.exists() and not audio.exists()
    assert source_parts.whole_video(VIDEO) == video
    desktop.source_parts_days = 0
    assert source_parts.whole_video(VIDEO) is None
    youtube_utils.cleanup_downloaded_files(VIDEO)
    assert not video.exists()


def test_old_parts_go_first_and_nothing_else_is_touched(tmp_path, desktop, monkeypatch):
    old, recent = part(tmp_path / "sections", "a-1.mkv", days=8), part(tmp_path / "sections", "a-2.mkv", days=2)
    old.with_suffix(".json").write_text("{}")
    mine = part(tmp_path, "meu-video.mp4", days=90)
    assert source_parts.prune() == 1
    assert not old.exists() and not old.with_suffix(".json").exists()
    assert recent.exists() and mine.exists()
    # Short of disk: everything goes, but not what may be rendering now.
    now = part(tmp_path, f"{VIDEO}.mp4")
    monkeypatch.setattr(source_parts.shutil, "disk_usage", lambda _: SimpleNamespace(free=1024**3))
    assert source_parts.prune() == 1
    assert not recent.exists() and now.exists() and mine.exists()


def test_the_size_limit_drops_the_oldest(tmp_path, desktop):
    desktop.source_parts_max_gb = 25 / 1024**3
    files = [part(tmp_path / "sections", f"a-{i}.mkv", days=3 - i) for i in range(3)]
    source_parts.prune()
    assert [f.exists() for f in files] == [False, True, True]
