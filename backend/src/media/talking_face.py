"""Who is talking, seen in the picture and heard in the sound.

Groq and Whisper write the words but not who said them, and one angle of a multi-camera interview puts people
where another angle had someone else. So in every scene with two or more faces a small model trained for this
(LR-ASD, ``models/README.md``) looks at each face while it listens to the voice and says how likely that face is
to be the one talking. Rules about how much a mouth moves do not carry from one video to another: a bearded
listener seen in profile moves as much as a speaker, and the microphone hides mouths. A price for every change of
person keeps the frame from flickering, and across a scene cut the clothes and hair tell who is the same person.
Speaker labels, when the transcript has them (AssemblyAI), only make changing person cheap between two turns and
dear inside one.
"""

from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import os
import subprocess

import cv2
import numpy as np

from .common import logger
from .ffmpeg import round_to_even
from .speaker_framing import (
    CLUSTER_MIN_SUPPORT,
    LIP_PROC_WIDTH,
    WIDE_SHOT_MIN_SECONDS,
    analyze_speaker_clip,
    shot_trajectory_pieces,
)

MODEL_PATH = Path(__file__).parent / "models" / "talking_face_lr_asd.onnx"
# What the model was trained on: 25 pictures and 100 sound frames a second, faces of 112x112 in grey.
FPS = 25
SOUND_RATE = 16000
SOUND_FRAMES = 4  # per picture
FACE_SIZE = 112
# Faces read at once: 10 s is more than the model needs to tell, and keeps the memory small.
WINDOW_FRAMES = 10 * FPS
# What a change of person costs, in points of evidence (a clear second is worth up to EVIDENCE_LIMIT).
SWITCH_COST = 2.5
EVIDENCE_LIMIT = 3.0
# Leaving the person on screen when the film cuts to another angle costs this many times more.
CUT_COST = 1.0
# How alike two people must look (0 to 1) to be held as the same across a cut, and what tells two apart.
SAME_LOOK = 0.4
LOOK_GAP = 0.25
# No change of person this close to a scene cut: it would only flash.
EDGE_SECONDS = 1.0
# With speaker labels: the same cost, times this between two turns / inside one.
AT_TURN, INSIDE_TURN = 0.3, 2.5
TURN_SLACK_SECONDS = 0.6
# Smaller than this (in the 1280 px wide picture) nobody can tell a mouth.
MIN_FACE_PIXELS = 16
LOOK_BINS = (6, 8, 8)
# How far a face goes between two looks (0.3 s), in crop widths, on top of what the whole picture moved.
SAME_FACE_REACH = 0.25

Piece = Tuple[float, float, float, float]
Face = Tuple[float, float, float, float]
Shot = Tuple[float, float]


def scenes(scene_cuts: Sequence[float], duration: float) -> List[Shot]:
    """The same scenes ``build_fill_pieces`` works with."""
    edges = [0.0, *(c for c in sorted(scene_cuts) if 0.1 < c < duration - 0.1), duration]
    return list(zip(edges, edges[1:]))


@lru_cache(maxsize=1)
def _model() -> Any:
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
    options.log_severity_level = 3
    return onnxruntime.InferenceSession(str(MODEL_PATH), options, providers=["CPUExecutionProvider"])


@lru_cache(maxsize=1)
def _mel_filters() -> np.ndarray:
    """26 triangular filters over the 257 bins of a 512-point spectrum."""
    top = 2595 * np.log10(1 + SOUND_RATE / 2 / 700)
    edges = np.floor(513 * 700 * (10 ** (np.linspace(0, top, 28) / 2595) - 1) / SOUND_RATE)
    bins = np.arange(257)
    rows = []
    for low, middle, high in zip(edges, edges[1:], edges[2:]):
        up, down = (bins - low) / (middle - low), (high - bins) / (high - middle)
        rows.append(np.where((bins >= low) & (bins < middle), up, np.where((bins >= middle) & (bins < high), down, 0.0)))
    return np.array(rows)


def sound_features(samples: np.ndarray) -> np.ndarray:
    """The 13 MFCCs of every 10 ms (25 ms windows), as python_speech_features writes them: the model learned those."""
    step, size, filters = SOUND_RATE // 100, SOUND_RATE // 40, 26
    sound = np.append(samples[:1], samples[1:] - 0.97 * samples[:-1]).astype(np.float64)
    count = 1 + int(np.ceil(max(0, len(sound) - size) / step))
    sound = np.pad(sound, (0, max(0, (count - 1) * step + size - len(sound))))
    tiny = np.finfo(float).eps
    parts = []
    for first in range(0, count, 3000):  # 30 s at a time
        starts = np.arange(first, min(count, first + 3000)) * step
        power = np.abs(np.fft.rfft(sound[starts[:, None] + np.arange(size)], 512)) ** 2 / 512
        energy = power.sum(axis=1)
        parts.append((np.log(np.maximum(power @ _mel_filters().T, tiny)), np.log(np.maximum(energy, tiny))))
    bands, energy = (np.concatenate(part) for part in zip(*parts))
    order = np.arange(13)
    cosine = np.sqrt(2 / filters) * np.cos(np.pi * order[:, None] * (2 * np.arange(filters) + 1) / (2 * filters))
    cosine[0] /= np.sqrt(2)
    features = bands @ cosine.T * (1 + 11 * np.sin(np.pi * order / 22))
    features[:, 0] = energy
    return features.astype(np.float32)


def _read_sound(input_path: Path) -> np.ndarray:
    result = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-nostdin", "-i", str(input_path), "-vn", "-sn",
            "-af", "aresample=async=1:first_pts=0", "-ac", "1", "-ar", str(SOUND_RATE), "-f", "s16le", "-",
        ],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    return np.frombuffer(result.stdout[: len(result.stdout) // 2 * 2], dtype=np.int16)


def people_in_scene(
    samples: Sequence[Tuple[float, List[Face]]], shot: Shot, crop_w: int,
) -> List[Dict[str, Any]]:
    """Everyone in a scene, left to right, each followed from look to look: {cx, cy, w, h, support, faces: {t: box}}.

    A camera held in the hand swings, and over a whole scene one person passes where another one was: grouping the
    faces by their place on the screen made two people one.
    """
    looks = [(t, faces) for t, faces in samples if shot[0] + 0.05 <= t < shot[1] - 0.05]
    tracks: List[Dict[str, Any]] = []
    swing = 0.0
    for t, faces in looks:
        # The same head found twice (or a face printed on its shirt): the bigger box stays.
        alone: List[Face] = []
        for face in sorted(faces, key=lambda f: -f[2] * f[3]):
            if all(
                abs(_middle(face)[0] - _middle(o)[0]) > 0.6 * o[2] or abs(_middle(face)[1] - _middle(o)[1]) > 0.9 * o[3]
                for o in alone
            ):
                alone.append(face)
        reach = crop_w * SAME_FACE_REACH
        free, moves = set(range(len(tracks))), []
        # What the picture as a whole moved is read from the people who are certain, then helps with the others.
        pairs = sorted(
            (_distance(track["last"], face, swing), i, j)
            for i, track in enumerate(tracks) for j, face in enumerate(alone)
        )
        taken: Dict[int, int] = {}
        for distance, i, j in pairs:
            if distance <= reach and i in free and j not in taken:
                free.discard(i)
                taken[j] = i
                moves.append(_middle(alone[j])[0] - _middle(tracks[i]["last"])[0])
        swing = float(np.median(moves)) if moves else 0.0
        for i in free:  # out of sight: they went along with the picture
            x, y, w, h = tracks[i]["last"]
            tracks[i]["last"] = (x + swing, y, w, h)
        for j, face in enumerate(alone):
            if j not in taken:
                taken[j] = len(tracks)
                tracks.append({"faces": {}})
            tracks[taken[j]]["last"] = face
            tracks[taken[j]]["faces"][t] = face
    people = []
    for track in tracks:
        support = len(track["faces"]) / len(looks)
        if support >= CLUSTER_MIN_SUPPORT:
            x, y, w, h = np.median([(*_middle(face), face[2], face[3]) for face in track["faces"].values()], axis=0)
            people.append({
                "cx": float(x), "cy": float(y), "w": float(w), "h": float(h),
                "support": support, "faces": track["faces"],
            })
    return sorted(people, key=lambda person: person["cx"])


def _middle(face: Face) -> Tuple[float, float]:
    return face[0] + face[2] / 2, face[1] + face[3] / 2


def _distance(last: Face, face: Face, swing: float) -> float:
    """How far a face is from where it was last seen, whether the camera kept its swing or stopped."""
    (x0, y0), (x1, y1) = _middle(last), _middle(face)
    return min(abs(x1 - x0), abs(x1 - x0 - swing)) + 0.5 * abs(y1 - y0)


def _face_path(person: Dict[str, Any], scale: float) -> Tuple[np.ndarray, np.ndarray]:
    """Where one face is during its scene: times and (centre x, centre y, half side), without single jumps."""
    faces = sorted(person["faces"].items())
    path = np.array([(*_middle(face), max(face[2], face[3]) / 2) for _, face in faces]) * scale
    steady = np.stack([np.median(path[max(0, i - 1):i + 2], axis=0) for i in range(len(path))])
    return np.array([t for t, _ in faces]), steady


def talking_scores(
    input_path: Path, width: int, height: int,
    people: Dict[Shot, List[Dict[str, Any]]],
) -> Tuple[Dict[Shot, np.ndarray], Dict[Shot, List[np.ndarray]]]:
    """How likely each face is to be talking in each picture of its scene, {scene: (pictures, faces)} (above 0 =
    talking), and the colours of each person (hair, skin, clothes) to know them in another angle."""
    sound = _read_sound(input_path)
    if len(sound) < SOUND_RATE // 2:
        return {}, {}
    heard = sound_features(sound)
    model = _model()
    proc_w = round_to_even(min(LIP_PROC_WIDTH, width))
    proc_h = round_to_even(max(2, int(round(proc_w * height / width))))
    scale = proc_w / float(width)
    paths = {shot: [_face_path(person, scale) for person in group] for shot, group in people.items()}
    looks = {shot: [np.zeros(LOOK_BINS, dtype=np.float32) for _ in group] for shot, group in people.items()}
    scores: Dict[Shot, List[np.ndarray]] = {shot: [] for shot in people}
    pictures: List[np.ndarray] = []

    def read(shot: Shot, first: int) -> None:
        """Score the pictures kept so far; ``first`` is the number of the first one."""
        faces = np.stack(pictures, axis=1).astype(np.float32)
        count = faces.shape[1]
        part = heard[first * SOUND_FRAMES:(first + count) * SOUND_FRAMES]
        missing = count * SOUND_FRAMES - len(part)
        if missing >= count * SOUND_FRAMES:
            scores[shot].append(np.zeros((count, len(faces))))  # the sound ended before the picture
            return
        part = np.pad(part, ((0, missing), (0, 0)), "edge")
        # One face at a time: twice as fast on the processor as all of them together.
        found = [model.run(None, {"audio": part[None], "faces": face[None]})[0][0] for face in faces]
        scores[shot].append(np.stack(found, axis=1))

    process = subprocess.Popen(
        [
            "ffmpeg", "-v", "error", "-nostdin", "-an", "-sn", "-i", str(input_path),
            "-vf", f"fps={FPS},scale={proc_w}:{proc_h}",
            "-pix_fmt", "yuv420p", "-f", "rawvideo", "-threads", "0", "-",
        ],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    index, current = 0, None
    try:
        while True:
            raw = process.stdout.read(proc_w * proc_h * 3 // 2)
            if not raw or len(raw) < proc_w * proc_h * 3 // 2:
                break
            planes = np.frombuffer(raw, dtype=np.uint8)
            t = index / FPS
            shot = next((s for s in people if s[0] <= t < s[1]), None)
            if pictures and (shot != current or len(pictures) == WINDOW_FRAMES):
                read(current, index - len(pictures))
                pictures.clear()
            current = shot
            if shot is not None:
                frame = planes[:proc_w * proc_h].reshape(proc_h, proc_w)
                pictures.append(np.stack([_face_picture(frame, times, path, t) for times, path in paths[shot]]))
                if index % FPS == FPS // 2:
                    for look, person, (times, path) in zip(looks[shot], people[shot], paths[shot]):
                        x, y = (float(np.interp(t, times, path[:, i])) for i in range(2))
                        look += _colours(planes, proc_w, proc_h, x, y, person["w"] * scale, person["h"] * scale)
            index += 1
        if pictures:
            read(current, index - len(pictures))
    finally:
        process.stdout.close()
        process.wait()
    return (
        {shot: np.concatenate(parts) for shot, parts in scores.items() if parts},
        {shot: [look / max(1.0, float(look.sum())) for look in group] for shot, group in looks.items()},
    )


def _face_picture(frame: np.ndarray, times: np.ndarray, path: np.ndarray, t: float) -> np.ndarray:
    x, y, half = (np.interp(t, times, path[:, i]) for i in range(3))
    zoom = FACE_SIZE / (2 * max(half, 1.0))
    place = np.float32([[zoom, 0, FACE_SIZE / 2 - x * zoom], [0, zoom, FACE_SIZE / 2 - y * zoom]])
    return cv2.warpAffine(
        frame, place, (FACE_SIZE, FACE_SIZE), borderMode=cv2.BORDER_CONSTANT, borderValue=110,
    )


def _colours(planes: np.ndarray, width: int, height: int, cx: float, cy: float, w: float, h: float) -> np.ndarray:
    """Colour histogram of a head and shoulders in a yuv420p frame."""
    x0, x1 = max(0, int(cx - w * 0.8)) // 2, min(width, int(cx + w * 0.8)) // 2
    y0, y1 = max(0, int(cy - h * 0.9)) // 2, min(height, int(cy + h * 2.2)) // 2
    if x1 <= x0 or y1 <= y0:
        return np.zeros(LOOK_BINS, dtype=np.float32)
    luma = planes[:width * height].reshape(height, width)[::2, ::2]
    chroma = planes[width * height:].reshape(2, height // 2, width // 2)
    yuv = np.dstack([plane[y0:y1, x0:x1] for plane in (luma, chroma[0], chroma[1])])
    # LAB tells two people in dark clothes apart better than the frame's own YUV.
    lab = cv2.cvtColor(cv2.cvtColor(yuv, cv2.COLOR_YUV2BGR), cv2.COLOR_BGR2LAB)
    return cv2.calcHist([lab], [0, 1, 2], None, list(LOOK_BINS), [0, 256, 96, 160, 96, 160])


def follow_talker(
    shots: Sequence[Shot],
    scores: Dict[Shot, np.ndarray],
    looks: Dict[Shot, List[np.ndarray]],
    turns: Sequence[Dict[str, Any]] = (),
    labelled: bool = False,
) -> Dict[Shot, List[Tuple[float, float, int]]]:
    """The best path through the faces: {scene: [(start, end, face)]}."""
    evidence = {shot: np.clip(score, -EVIDENCE_LIMIT, EVIDENCE_LIMIT) / FPS for shot, score in scores.items()}
    found: Dict[Shot, List[Tuple[float, float, int]]] = {}
    for shot, frame, face in _best_path(shots, evidence, looks, turns, labelled):
        start = shot[0] + frame / FPS
        parts = found.setdefault(shot, [])
        if parts and parts[-1][2] == face:
            continue
        if parts:
            parts[-1] = (parts[-1][0], start, parts[-1][2])
        parts.append((start if parts else shot[0], shot[1], face))
    return found


def _best_path(
    shots: Sequence[Shot],
    evidence: Dict[Shot, np.ndarray],
    looks: Dict[Shot, List[np.ndarray]],
    turns: Sequence[Dict[str, Any]],
    labelled: bool,
) -> List[Tuple[Shot, int, int]]:
    """The person on screen in every frame, with the most evidence once each change of person is paid for."""
    changes = [float(turn["start"]) for turn in turns[1:]]

    def cost_at(t: float) -> float:
        if not labelled:
            return SWITCH_COST
        return SWITCH_COST * (AT_TURN if any(abs(t - c) <= TURN_SLACK_SECONDS for c in changes) else INSIDE_TURN)

    steps: List[Tuple[Shot, int]] = []
    back: List[np.ndarray] = []
    score: Optional[np.ndarray] = None
    previous: Optional[Shot] = None
    for shot in shots:
        if shot not in evidence:
            previous = None  # someone alone on screen: nothing to hold on to
            continue
        n = evidence[shot].shape[1]
        frames = max(1, min(len(evidence[shot]), int(np.ceil((shot[1] - shot[0]) * FPS))))
        edge = EDGE_SECONDS * FPS
        for frame in range(frames):
            gain = evidence[shot][frame]
            if score is None:
                came, score = np.zeros(n, dtype=int), gain.copy()
            else:
                moving = np.zeros((len(score), n))
                if frame:
                    cost = cost_at(shot[0] + frame / FPS) if edge <= frame <= frames - edge else np.inf
                    moving[~np.eye(n, dtype=bool)] = cost
                elif previous is not None:
                    for i, old in enumerate(looks[previous]):
                        alike = np.array([float(np.minimum(old, new).sum()) for new in looks[shot]])
                        if alike.max() >= SAME_LOOK:
                            moving[i] = (
                                CUT_COST * cost_at(shot[0]) * np.clip((alike.max() - alike) / LOOK_GAP, 0.0, 1.0)
                            )
                reach = score[:, None] - moving
                came = reach.argmax(axis=0)
                score = reach.max(axis=0) + gain
            steps.append((shot, frame))
            back.append(came)
        previous = shot
    if score is None:
        return []
    faces = [int(score.argmax())]
    for came in reversed(back[1:]):
        faces.append(int(came[faces[-1]]))
    faces.reverse()
    return [(shot, frame, face) for (shot, frame), face in zip(steps, faces)]


def crop_centre(group: Sequence[Dict[str, Any]], face: int, crop_w: int) -> float:
    """Where to centre the crop: on the face, or as little to the side as shows whole a neighbour the edge would cut.

    Never so far that whoever is talking leaves the picture: a neighbour that does not fit stays cut.
    """
    who = group[face]
    room = max(0.0, crop_w / 2 - 0.7 * who["w"])
    cut = []
    for i, other in enumerate(group):
        away = abs(other["cx"] - who["cx"])
        if i != face and away - other["w"] / 2 < crop_w / 2 < away + 0.7 * other["w"]:
            cut.append((away + 0.7 * other["w"] - crop_w / 2) * (1 if other["cx"] > who["cx"] else -1))
    # Cut on both sides: moving to one would only cut the other more.
    return who["cx"] + (cut[0] if len(cut) == 1 and abs(cut[0]) <= room else 0.0)


def _beside(group: Sequence[Dict[str, Any]], face: int, start: float, end: float) -> List[Dict[str, Any]]:
    """The person on screen from ``start`` to ``end`` (first in the list) and who is beside them for most of it.

    Places are read from the looks where both are seen: over the whole scene the camera swings and people come in
    late, and the crop moved aside for someone who was not there yet.
    """
    looks = {t: box for t, box in group[face]["faces"].items() if start <= t < end}
    if not looks:
        return [group[face]]
    who = {**group[face], "w": float(np.median([box[2] for box in looks.values()]))}
    near = [who]
    for i, other in enumerate(group):
        both = [t for t in other["faces"] if t in looks]
        if i != face and len(both) * 2 >= len(looks):
            away = np.median([_middle(other["faces"][t])[0] - _middle(looks[t])[0] for t in both])
            width = np.median([other["faces"][t][2] for t in both])
            near.append({**other, "cx": who["cx"] + float(away), "w": float(width)})
    return near


def talking_face_pieces(
    input_path: Path,
    width: int,
    height: int,
    crop_w: int,
    duration: float,
    scene_cuts: Sequence[float],
    turns: Optional[Sequence[Dict[str, Any]]] = None,
    words: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[Shot, List[Piece]]:
    """Crop pieces (start, end, x0, x1) for every scene with two or more faces; {} when there is none."""
    if crop_w >= width or duration <= 0:
        return {}
    analysis = analyze_speaker_clip(input_path, width, height)
    if not analysis:
        return {}
    samples = analysis["face_samples"]
    shots = scenes(scene_cuts, duration)
    smallest = MIN_FACE_PIXELS * width / min(LIP_PROC_WIDTH, width)
    people: Dict[Shot, List[Dict[str, Any]]] = {}
    for shot in shots:
        if shot[1] - shot[0] >= WIDE_SHOT_MIN_SECONDS:
            group = people_in_scene(samples, shot, crop_w)
            # Faces too small to read: leave the scene to the caller's own framing.
            if len(group) >= 2 and max(person["w"] for person in group) >= smallest:
                people[shot] = group
    if not people:
        return {}
    scores, looks = talking_scores(input_path, width, height, people)
    path = follow_talker(shots, scores, looks, turns or (), labelled=bool(words))

    max_x = float(max(0, width - crop_w))
    found: Dict[Shot, List[Piece]] = {}
    changes = 0
    for shot, parts in path.items():
        group = people[shot]
        pieces: List[Piece] = []
        for start, end, face in parts:
            shift = crop_centre(_beside(group, face, start, end), 0, crop_w) - group[face]["cx"]
            seen = group[face]["faces"]
            near = [_middle(box)[0] for t, box in seen.items() if start <= t < end]
            centre = float(np.median(near)) if near else group[face]["cx"]
            alone = [(t, [seen[t]] if t in seen else []) for t, _ in samples]
            moving = shot_trajectory_pieces(alone, (start, end), width, height, crop_w)
            still = min(max(centre - crop_w / 2, 0.0), max_x)
            for t0, t1, x0, x1 in moving or [(start, end, still, still)]:
                pieces.append((t0, t1, min(max(x0 + shift, 0.0), max_x), min(max(x1 + shift, 0.0), max_x)))
        found[shot] = pieces
        changes += len(parts) - 1
    logger.info(
        "Talking face: %d scene(s) with two or more people, %d change(s) of person inside them%s",
        len(found), changes, "" if words else " (no speaker labels)",
    )
    return found
