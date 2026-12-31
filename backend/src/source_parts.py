"""Kortes Desktop: the video already downloaded stays on this PC for a few days.

Each clip of a long YouTube video is rendered from a downloaded part of a few minutes, and a
short video is downloaded whole. Both used to be deleted right after the cut, so opening the
editor downloaded them again (8-30 s, and YouTube sometimes refuses). They stay for
``SOURCE_PARTS_DAYS`` (desktop 7, web 0 = off), at most ``SOURCE_PARTS_MAX_GB`` in all, oldest
out first, and go early when the disk is short.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import List, Optional, Tuple

from .config import get_config

logger = logging.getLogger(__name__)

# (file, source second it starts at, source duration)
Part = Tuple[Path, float, Optional[float]]

LOW_DISK_BYTES = 5 * 1024**3
# A file used this recently may still be feeding a render.
IN_USE_SECONDS = 3600
WHOLE_VIDEO = re.compile(r"[A-Za-z0-9_-]{11}\.mp4")


def keeping() -> bool:
    return getattr(get_config(), "source_parts_days", 0) > 0


def _parts_dir() -> Path:
    return Path(get_config().temp_dir) / "sections"


def whole_video(video_id: Optional[str]) -> Optional[Path]:
    """The kept download of this video, if there is one."""
    if not video_id or not keeping():
        return None
    path = Path(get_config().temp_dir) / f"{video_id}.mp4"
    try:
        if path.stat().st_size <= 0:
            return None
        os.utime(path)
    except OSError:
        return None
    return path


def find(video_id: Optional[str], start: float, end: float) -> Optional[Part]:
    """A kept part of this video holding all of [start, end]."""
    if not video_id or not keeping():
        return None
    for note in _parts_dir().glob(f"{video_id}-*.json"):
        path = note.with_suffix(".mkv")
        try:
            part = json.loads(note.read_text())
            if part["start"] <= start + 0.001 and part["end"] >= end - 0.001 and path.stat().st_size > 0:
                os.utime(path)
                return path, float(part["offset"]), part.get("duration")
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def remember(start: float, end: float, part: Part) -> None:
    """Keep a downloaded part, which holds [start, end] of its video."""
    if not keeping():
        return
    path, offset, duration = part
    try:
        Path(path).with_suffix(".json").write_text(
            json.dumps({"start": start, "end": end, "offset": offset, "duration": duration})
        )
    except OSError:
        logger.warning("Could not note a kept video part", exc_info=True)


def prune() -> int:
    """Delete what is old, over the size limit, or in the way on a full disk."""
    config = get_config()
    if not keeping():
        return 0
    now = time.time()
    files: List[Tuple[float, int, Path]] = []
    candidates = [*_parts_dir().glob("*.mkv")]
    candidates += [p for p in Path(config.temp_dir).glob("*.mp4") if WHOLE_VIDEO.fullmatch(p.name)]
    for path in candidates:
        try:
            stat = path.stat()
        except OSError:
            continue
        files.append((stat.st_mtime, stat.st_size, path))
    total = sum(size for _, size, _ in files)
    try:
        free = shutil.disk_usage(config.temp_dir).free
    except OSError:
        free = LOW_DISK_BYTES
    removed = 0
    for modified, size, path in sorted(files, key=lambda item: item[0]):
        old = now - modified > config.source_parts_days * 86400
        if not old and total <= config.source_parts_max_gb * 1024**3 and free >= LOW_DISK_BYTES:
            break
        if now - modified < IN_USE_SECONDS:
            break
        try:
            path.unlink()
        except OSError:
            continue  # open in a render right now
        if path.suffix == ".mkv":
            path.with_suffix(".json").unlink(missing_ok=True)
        total, free, removed = total - size, free + size, removed + 1
    if removed:
        logger.info("Removed %d kept source files", removed)
    return removed
