"""The assembly show: the clip really being made, step by step, for the page.

While a clip renders, its state is published (Redis key + SSE "show" event):

  momento        the moment the AI picked (times, title) and what is said around its start and end
  revisao        the AI review of the moment, before it is cut (score, fixes)
  cortes         the cuts (teaser and body ranges), every word with its time and how loud the voice is
  trecho         the minutes of the source being downloaded
  enquadramento  a light preview of the real cut (and a filmstrip of its frames)
                 plus where the webcam and the game were found in it
  render         the final encode: the crop it makes, which follows the face, and the share done
  pronto         the finished clip

The state is kept so a page opened mid-render shows the clip being made and
the queue behind it. Preview files live in TEMP_DIR/show/<task>/<clip> and are
removed when the next clip starts and when the task ends.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import get_config

logger = logging.getLogger(__name__)

SHOW_TTL_SECONDS = 6 * 3600
STRIP_SECONDS_PER_FRAME = 2.5
STRIP_MIN_FRAMES, STRIP_MAX_FRAMES = 8, 40
PREVIEW_HEIGHT = 480
# Seconds between two "x% rendered" updates.
SHOW_PROGRESS_SECONDS = 1.5
# What is said this long before/after each end of the moment goes to the page (the review moves a start
# up to 15 s back and an end up to 8 s on).
EXCERPT_OUTSIDE_SECONDS, EXCERPT_INSIDE_SECONDS = 22.0, 14.0


def show_dir(task_id: str) -> Path:
    safe = "".join(ch for ch in str(task_id) if ch.isalnum() or ch == "-")
    return Path(get_config().temp_dir) / "show" / safe


def show_key(task_id: str) -> str:
    return f"show:{task_id}"


def teaser_count(ranges: Sequence[Tuple[float, float]]) -> int:
    """Ranges that play first but happen later (the hook teaser and its rewind)."""
    if len(ranges) < 2:
        return 0
    first = ranges[0][0]
    return next((i for i in range(1, len(ranges)) if ranges[i][0] < first), 0)


def moment_details(video_path: Path, start_time: Any, end_time: Any) -> Dict[str, Any]:
    """What is said around the start and the end of a moment (on the source's clock) and how loud it is."""
    from .media.timeline import get_absolute_words_in_range, parse_timestamp_to_seconds
    from .media.transcription import load_cached_transcript_data

    try:
        start, end = parse_timestamp_to_seconds(start_time), parse_timestamp_to_seconds(end_time)
        transcript = load_cached_transcript_data(video_path) or {}
        words = get_absolute_words_in_range(
            transcript, max(0.0, start - EXCERPT_OUTSIDE_SECONDS), end + EXCERPT_OUTSIDE_SECONDS
        )
    except Exception:
        logger.debug("No text around the moment", exc_info=True)
        return {}
    around = [
        {"text": w["text"], "start": round(w["start"], 2), "end": round(w["end"], 2)}
        for w in words
        if w["start"] < start + EXCERPT_INSIDE_SECONDS or w["end"] > end - EXCERPT_INSIDE_SECONDS
    ]
    return {"around": around, "voice": clip_voice(transcript.get("voice_energy_db"), [(start, end)])}


def caption_look(
    template_name: Optional[str], font: Optional[str], color: Optional[str], size: Optional[int]
) -> Dict[str, Any]:
    """How the captions are drawn, for the page's phone."""
    from .caption_templates import get_template
    from .media.captions import get_scaled_font_size

    template = get_template(template_name or "default")
    name = font or template["font_family"]
    return {
        "font": name,
        "size": round(get_scaled_font_size(size or template["font_size"], 1080) / 1080, 4),
        "color": color or template["font_color"],
        "highlight": template["highlight_color"],
        # The Bold Font draws small letters as capitals.
        "upper": bool(template.get("uppercase")) or name == "THEBOLDFONT",
        "y": template.get("position_y", 0.8),
    }


def clip_voice(levels: Optional[Sequence[float]], ranges: Sequence[Tuple[float, float]]) -> List[float]:
    """How loud each second of the clip is (0-1), from the source's level per second."""
    if not levels:
        return []
    heard: List[float] = []
    second = 0.0  # where on the clip the next value falls
    cursor = 0.0
    for start, end in ranges:
        while second < cursor + (end - start):
            at = int(start + second - cursor)
            heard.append(float(levels[min(at, len(levels) - 1)]))
            second += 1.0
        cursor += end - start
    if not heard:
        return []
    ordered = sorted(heard)
    low, high = ordered[len(ordered) // 20] - 3.0, ordered[-1 - len(ordered) // 20]
    return [round(min(1.0, max(0.0, (level - low) / max(1.0, high - low))), 2) for level in heard]


def caption_words_per_line(template_name: Optional[str]) -> int:
    """Words per caption line, as the render groups them."""
    from .caption_templates import get_template

    try:
        return max(1, int(get_template(template_name or "default").get("max_words_per_line", 4) or 4))
    except Exception:
        return 4


def strip_frame_count(duration: float) -> int:
    return int(min(STRIP_MAX_FRAMES, max(STRIP_MIN_FRAMES, round(duration / STRIP_SECONDS_PER_FRAME))))


def make_preview_assets(source_clip: Path, out_dir: Path) -> Dict[str, Any]:
    """A light, silent copy of the real cut and a strip of its frames."""
    out_dir.mkdir(parents=True, exist_ok=True)
    preview = out_dir / "preview.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(source_clip), "-an",
         "-vf", f"scale=-2:{PREVIEW_HEIGHT}", "-c:v", "libx264", "-preset", "ultrafast",
         "-crf", "30", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(preview)],
        check=True, capture_output=True, timeout=300,
    )
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=width,height",
         "-of", "json", str(preview)],
        capture_output=True, text=True, timeout=60,
    )
    info = json.loads(probe.stdout or "{}")
    duration = float((info.get("format") or {}).get("duration") or 0) or 1.0
    stream = (info.get("streams") or [{}])[0]
    strip = out_dir / "strip.jpg"
    frames = strip_frame_count(duration)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(preview),
         "-vf", f"fps={frames / duration:.5f},scale=160:-2,tile={frames}x1",
         "-frames:v", "1", "-q:v", "5", str(strip)],
        check=True, capture_output=True, timeout=120,
    )
    return {
        "preview_size": [stream.get("width"), stream.get("height")],
        "strip_frames": frames,
    }


class ShowReporter:
    """Keeps and publishes one task's show state (safe to call from threads)."""

    def __init__(self, redis, task_id: str):
        self.redis = redis
        self.task_id = task_id
        self.loop = asyncio.get_running_loop()
        self.state: Dict[str, Any] = {"clip": None, "queue": []}
        self.clip_key: Optional[str] = None
        self._publishing = asyncio.Lock()

    @property
    def clip_dir(self) -> Optional[Path]:
        return show_dir(self.task_id) / self.clip_key if self.clip_key else None

    def asset_url(self, name: str) -> str:
        return f"/tasks/{self.task_id}/show/{self.clip_key}/{name}"

    async def _publish(self) -> None:
        # One at a time: an older state must never land on top of a newer one.
        async with self._publishing:
            await self._send()

    async def _send(self) -> None:
        self.state["updated"] = time.time()
        payload = json.dumps(self.state, default=str)
        try:
            await self.redis.setex(show_key(self.task_id), SHOW_TTL_SECONDS, payload)
            await self.redis.publish(
                f"progress:{self.task_id}",
                json.dumps({"task_id": self.task_id, "event_type": "show", "show": self.state}, default=str),
            )
        except Exception:
            logger.debug("Show state publish failed", exc_info=True)

    async def load(self) -> "ShowReporter":
        """Continue the task's published show (a render job of its own)."""
        state = await read_show_state(self.redis, self.task_id)
        self.state["queue"] = state.get("queue") or []
        return self

    async def start_clip(
        self, index: int, total: int, segment: Dict[str, Any], layout: str, video_path: Optional[Path] = None
    ) -> None:
        old = self.clip_dir
        self.clip_key = f"c{index + 1:03d}-{uuid.uuid4().hex[:8]}"
        if old:
            shutil.rmtree(old, ignore_errors=True)
        self.state["clip"] = {
            "key": self.clip_key,
            "index": index,
            "total": total,
            "stage": "momento",
            "start_time": segment.get("start_time"),
            "end_time": segment.get("end_time"),
            "title": segment.get("hook_title"),
            "layout": layout,
            **(
                await asyncio.to_thread(moment_details, video_path, segment.get("start_time"), segment.get("end_time"))
                if video_path else {}
            ),
        }
        await self._publish()

    async def clip(self, **fields: Any) -> None:
        if self.state.get("clip") is None:
            return
        self.state["clip"].update(fields)
        await self._publish()

    def clip_threadsafe(self, **fields: Any) -> None:
        """For the render threads: hand the update to the event loop and move on."""
        try:
            asyncio.run_coroutine_threadsafe(self.clip(**fields), self.loop)
        except Exception:
            logger.debug("Show update from thread failed", exc_info=True)

    async def set_queue(self, items: List[Dict[str, Any]]) -> None:
        self.state["queue"] = items
        await self._publish()

    async def finish(self) -> None:
        try:
            await self.redis.delete(show_key(self.task_id))
        except Exception:
            pass
        shutil.rmtree(show_dir(self.task_id), ignore_errors=True)


async def read_show_state(redis, task_id: str) -> Dict[str, Any]:
    raw = await redis.get(show_key(task_id))
    if not raw:
        return {"clip": None, "queue": []}
    try:
        return json.loads(raw)
    except ValueError:
        return {"clip": None, "queue": []}
