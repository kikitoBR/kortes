"""The assembly show carries the real clip: cuts, timed words, webcam, preview."""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.config import Config, set_config_override
from src.media.reframing import crop_framing, build_smooth_pan_expression
from src.media.speaker_framing import build_crop_x_expression
from src.show import ShowReporter, clip_voice, read_show_state, show_dir, teaser_count

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")


class FakeRedis:
    def __init__(self):
        self.values = {}
        self.events = []

    async def setex(self, key, ttl, value):
        self.values[key] = value

    async def get(self, key):
        return self.values.get(key)

    async def delete(self, *keys):
        for key in keys:
            self.values.pop(key, None)

    async def publish(self, channel, payload):
        self.events.append(json.loads(payload))


@pytest.fixture
def config(tmp_path):
    cfg = Config()
    cfg.temp_dir = str(tmp_path / "temp")
    set_config_override(cfg)
    yield cfg
    set_config_override(None)


@pytest.fixture
def source(tmp_path):
    # Blue game with a red webcam bottom-left; one word per second.
    path = tmp_path / "source.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:size=640x360:rate=24:duration=12",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=12",
         "-vf", "drawbox=x=0:y=220:w=120:h=100:color=red:t=fill", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(path)],
        check=True, capture_output=True,
    )
    words = [{"text": f"palavra{i}.", "start": i * 1000, "end": i * 1000 + 600} for i in range(12)]
    levels = [-40.0 if i % 2 else -10.0 for i in range(12)]
    path.with_suffix(".transcript_cache.json").write_text(json.dumps({"words": words, "voice_energy_db": levels}))
    return path


def test_teaser_count():
    assert teaser_count([(10, 12), (12, 12.5), (5, 20)]) == 2
    assert teaser_count([(5, 10), (11, 20)]) == 0


@pytest.mark.asyncio
async def test_a_vertical_render_publishes_the_crop_it_makes(config, source):
    from src.services.video_service import VideoService

    show = ShowReporter(FakeRedis(), "task-crop")
    segment = {"start_time": "00:01", "end_time": "00:09", "hook_title": "Oi", "text": ""}
    await show.start_clip(0, 1, segment, "vertical", source)
    out = Path(config.temp_dir) / "clips"
    out.mkdir(parents=True)
    info = await VideoService.create_single_clip(
        source, segment, 0, out, None, None, None, "default", "vertical", True, {}, hook_intro=False, show=show,
    )
    await asyncio.sleep(0.2)
    assert info
    framing = show.state["clip"]["framing"]
    assert framing["pieces"][0][0] == 0 and framing["pieces"][-1][1] > 7
    assert abs(framing["w"] * 640 - 202) <= 2
    # The record of the clip is as long as the clip.
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", info["path"]],
        capture_output=True, text=True, check=True,
    )
    assert abs(float(probe.stdout) - info["duration"]) < 0.15


@pytest.mark.asyncio
async def test_a_render_publishes_its_real_assembly(config, source):
    from src.services.video_service import VideoService

    redis = FakeRedis()
    show = ShowReporter(redis, "task-show")
    segment = {"start_time": "00:01", "end_time": "00:09", "hook_title": "Que susto", "text": ""}
    await show.set_queue([{"n": 1, "status": "montando"}, {"n": 2, "status": "na fila"}])
    await show.start_clip(0, 2, segment, "vertical_gameplay", source)
    out = Path(config.temp_dir) / "clips"
    out.mkdir(parents=True)
    info = await VideoService.create_single_clip(
        source, segment, 0, out, None, None, None, "default", "vertical_gameplay", True, {},
        webcam_region={"x": 0.0, "y": 0.61, "w": 0.19, "h": 0.28}, hook_intro=False, show=show,
    )
    await asyncio.sleep(0.2)  # updates handed over from the render thread
    assert info and Path(info["path"]).exists()

    stages = [e["show"]["clip"]["stage"] for e in redis.events if e["show"].get("clip")]
    assert stages[0] == "momento"
    for stage in ("cortes", "enquadramento", "render"):
        assert stage in stages
    state = await read_show_state(redis, "task-show")
    clip = state["clip"]
    assert clip["title"] == "Que susto" and clip["layout"] == "vertical_gameplay"
    assert clip["ranges"] and clip["duration"] > 5
    assert clip["words"][0]["text"].startswith("palavra") and clip["words"][0]["start"] >= 0
    # What is said around the moment, on the source's clock; how loud each second of the clip is.
    assert clip["around"][0]["start"] == 0 and clip["around"][-1]["text"] == "palavra11."
    assert len(clip["voice"]) >= 7 and max(clip["voice"]) == 1.0 and min(clip["voice"]) < 0.3
    # The share rendered is told from the start of the encode.
    assert clip["render"] >= 0
    # The webcam found in the real cut, as fractions of its frame.
    assert clip["regions"]["cam"]["x"] < 0.05 and clip["regions"]["cam"]["y"] > 0.5
    # A light preview of the real cut and its filmstrip, served by the API.
    folder = show_dir("task-show") / clip["key"]
    assert (folder / "preview.mp4").exists() and (folder / "strip.jpg").exists()
    assert clip["preview"].startswith(f"/tasks/task-show/show/{clip['key']}/preview.mp4?v=")
    assert state["queue"][1]["status"] == "na fila"

    await show.finish()
    assert await read_show_state(redis, "task-show") == {"clip": None, "queue": []}
    assert not show_dir("task-show").exists()


def test_the_crop_shown_is_the_one_ffmpeg_gets():
    # Scene by scene: still, following a face, then a jump.
    pieces = [(0.0, 2.0, 100.0, 100.0), (2.0, 4.0, 100.0, 300.0), (4.0, 6.0, 600.0, 600.0)]
    framing = crop_framing(f"crop=608:1080:x='{build_crop_x_expression(pieces)}':y=0,scale=1080:1920", 1920, 1080, 6.0)
    assert framing["w"] == round(608 / 1920, 4) and framing["h"] == 1.0
    assert [p[:2] for p in framing["pieces"]] == [[0.0, 2.0], [2.0, 4.0], [4.0, 6.0]]
    x = [[round(v * 1920) for v in p[2:]] for p in framing["pieces"]]
    assert x[0] == [100, 100] and x[2] == [600, 600]
    assert x[1][0] == 100 and abs(x[1][1] - 300) <= 2

    # The tracked pan, with as many keys as it can have.
    keys = [(i * 0.5, 100 + i * 4) for i in range(91)]
    pan = crop_framing(f"crop=608:1080:x='{build_smooth_pan_expression(keys)}':y=0,scale=1080:1920", 1920, 1080, 45.0)
    assert len(pan["pieces"]) == 90 and abs(pan["pieces"][-1][3] * 1920 - 460) <= 3

    still = crop_framing("crop=608:1080:420:0,scale=1080:1920", 1920, 1080, 10.0)
    assert still["pieces"] == [[0.0, 10.0, 0.2188, 0.2188]]
    assert crop_framing("[0:v]split=2[a][b]", 1920, 1080, 10.0) is None


def test_clip_voice_follows_the_cuts():
    levels = [-60.0] * 10 + [-10.0] * 10
    # The teaser comes from the loud part and plays first.
    voice = clip_voice(levels, [(12.0, 14.0), (2.0, 6.0)])
    assert voice == [1.0, 1.0, *voice[2:]] and len(voice) == 6 and max(voice[2:]) < 0.2
    assert clip_voice([], [(0.0, 3.0)]) == [] and clip_voice(None, [(0.0, 3.0)]) == []
