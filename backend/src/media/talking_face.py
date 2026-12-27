"""Who is talking, seen in the picture alone: the face whose lips move more than they do when it is quiet.

Groq and Whisper write the words but not who said them, and one angle of a multi-camera interview puts people
where another angle had someone else. So every scene with two or more faces is read by the lips (head motion
removed). A listener seen in profile can move more on the picture than a speaker facing the camera, so a mouth is
not compared with the others but with its own usual level in that seat, learned from the whole clip. A price for
every change of person keeps the frame from flickering, and across a scene cut the clothes and hair tell who is
the same person. Speaker labels, when the transcript has them (AssemblyAI), only make changing person cheap
between two turns and dear inside one.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import subprocess

import cv2
import numpy as np

from .common import logger
from .ffmpeg import round_to_even
from .speaker_framing import (
    LIP_PROC_WIDTH,
    WIDE_SHOT_MIN_SECONDS,
    _nearest_face_box,
    analyze_speaker_clip,
    cluster_face_positions,
    shot_trajectory_pieces,
)

LIP_FPS = 10.0
# A mouth closes between words: only its movement over about a second tells who talks.
LIP_SMOOTH_SECONDS = 1.0
# What a change of person costs, in points of evidence (a clear second is worth up to EVIDENCE_LIMIT).
SWITCH_COST = 2.5
EVIDENCE_LIMIT = 3.0
# Leaving the person on screen when the film cuts to another angle costs this many times more: the angle itself
# changes how much every mouth seems to move.
CUT_COST = 2.0
# Faces narrower than this share of the crop are read less well: their evidence weighs less, down to a floor.
CLEAR_FACE, SMALL_FACE_TRUST = 0.25, 0.3
# A talking mouth moves about this many times more than the same mouth when quiet; the spread is of its logarithm.
TALKING_RATIO = 1.6
MOVEMENT_SPREAD = 0.35
# The quiet level assumed for a seat, and how many seconds of film it weighs against what is measured.
QUIET_LEVEL = 0.75
QUIET_LEVEL_SECONDS = 15.0
# How alike two people must look (0 to 1) to be held as the same across a cut, and what tells two apart.
SAME_LOOK = 0.4
LOOK_GAP = 0.25
# No change of person this close to a scene cut: it would only flash.
EDGE_SECONDS = 1.0
# With speaker labels: the same cost, times this between two turns / inside one.
AT_TURN, INSIDE_TURN = 0.3, 2.5
TURN_SLACK_SECONDS = 0.6
MIN_FACE_PIXELS = 12
LOOK_BINS = (6, 8, 8)

Piece = Tuple[float, float, float, float]
Shot = Tuple[float, float]


def scenes(scene_cuts: Sequence[float], duration: float) -> List[Shot]:
    """The same scenes ``build_fill_pieces`` works with."""
    edges = [0.0, *(c for c in sorted(scene_cuts) if 0.1 < c < duration - 0.1), duration]
    return list(zip(edges, edges[1:]))


def lip_movement(
    input_path: Path, width: int, height: int, crop_w: int,
    face_samples: Sequence[Tuple[float, List[Tuple[float, float, float, float]]]],
    people: Dict[Shot, List[Dict[str, float]]],
) -> Tuple[Dict[Shot, np.ndarray], Dict[Shot, List[np.ndarray]]]:
    """How much each face's mouth moves in each frame of its scene, {scene: (frames, faces)} with NaN when not
    seen, and the colours of each person (hair, skin, clothes) to know them in another angle.

    Each face is aligned with the frame before, so a turning head or a moving camera cancels out; the mouth's
    change is then divided by the upper face's (see ``speaker_framing.lip_motion_scores``).
    """
    proc_w = round_to_even(min(LIP_PROC_WIDTH, width))
    proc_h = round_to_even(max(2, int(round(proc_w * height / width))))
    scale = proc_w / float(width)
    tracks = {
        shot: [
            [
                (t, (x * scale, y * scale, w * scale, h * scale))
                for t, faces in face_samples if shot[0] <= t < shot[1]
                for x, y, w, h in faces if abs(x + w / 2 - person["cx"]) <= crop_w * 0.25
            ]
            for person in group
        ]
        for shot, group in people.items()
    }
    found: Dict[Shot, np.ndarray] = {
        shot: np.full((max(1, int(np.ceil((shot[1] - shot[0]) * LIP_FPS)) + 1), len(group)), np.nan)
        for shot, group in people.items()
    }
    looks = {shot: [np.zeros(LOOK_BINS, dtype=np.float32) for _ in group] for shot, group in people.items()}
    process = subprocess.Popen(
        [
            "ffmpeg", "-v", "error", "-nostdin", "-an", "-sn", "-i", str(input_path),
            "-vf", f"fps={LIP_FPS:.3f},scale={proc_w}:{proc_h}",
            "-pix_fmt", "yuv420p", "-f", "rawvideo", "-threads", "0", "-",
        ],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    before = None
    index = 0
    try:
        while True:
            raw = process.stdout.read(proc_w * proc_h * 3 // 2)
            if not raw or len(raw) < proc_w * proc_h * 3 // 2:
                break
            planes = np.frombuffer(raw, dtype=np.uint8)
            frame = planes[:proc_w * proc_h].reshape(proc_h, proc_w)
            t = index / LIP_FPS
            index += 1
            # Both frames of the pair must be of this scene.
            shot = next((s for s in people if s[0] + 1.5 / LIP_FPS <= t < s[1] - 0.05), None)
            if before is not None and shot is not None:
                row = found[shot][int((t - shot[0]) * LIP_FPS)]
                for slot, track in enumerate(tracks[shot]):
                    value = _mouth_change(before, frame, _nearest_face_box(track, t))
                    if value is not None:
                        row[slot] = value
                if index % int(LIP_FPS) == 0:
                    for look, person in zip(looks[shot], people[shot]):
                        look += _colours(planes, proc_w, proc_h, *(person[k] * scale for k in ("cx", "cy", "w", "h")))
            before = frame
    finally:
        process.stdout.close()
        process.wait()
    return found, {shot: [look / max(1.0, float(look.sum())) for look in group] for shot, group in looks.items()}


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


def _mouth_change(before: np.ndarray, after: np.ndarray, box: Optional[Tuple[float, float, float, float]]) -> Optional[float]:
    if box is None:
        return None
    x, y, w, h = box
    x0, x1 = max(0, int(x)), min(after.shape[1], int(x + w))
    y0, y1 = max(0, int(y)), min(after.shape[0], int(y + h))
    if x1 - x0 < MIN_FACE_PIXELS or y1 - y0 < MIN_FACE_PIXELS:
        return None
    old, new = (picture[y0:y1, x0:x1].astype(np.float32) for picture in (before, after))
    (dx, dy), _ = cv2.phaseCorrelate(old, new)
    old = cv2.warpAffine(old, np.float32([[1, 0, dx], [0, 1, dy]]), (x1 - x0, y1 - y0), borderMode=cv2.BORDER_REPLICATE)
    delta = np.abs(old - new)
    fh, fw = delta.shape
    mouth = delta[int(fh * 0.62):int(fh * 0.95), int(fw * 0.25):int(fw * 0.75)].mean()
    upper = delta[int(fh * 0.15):int(fh * 0.5), int(fw * 0.15):int(fw * 0.85)].mean()
    return float(mouth / (upper + 1.0))


def smoothed(movement: np.ndarray) -> np.ndarray:
    """The logarithm of each mouth's movement, averaged over the frames around; NaN where the face is not seen."""
    half = max(1, int(round(LIP_SMOOTH_SECONDS * LIP_FPS / 2)))
    kernel = np.ones(2 * half + 1)
    seen = ~np.isnan(movement)
    values = np.log(np.maximum(np.where(seen, movement, 1.0), 0.03))

    def around(grid: np.ndarray) -> np.ndarray:
        return np.stack([np.convolve(column, kernel)[half:half + len(column)] for column in grid.T], axis=1)

    count = around(seen.astype(float))
    return np.where(count > 0.5, around(values) / np.maximum(count, 1.0), np.nan)


def same_place(a: Dict[str, float], b: Dict[str, float], crop_w: int) -> bool:
    """The same seat in the same camera angle: same spot, same size."""
    return (
        abs(a["cx"] - b["cx"]) <= crop_w * 0.15
        and abs(a["cy"] - b["cy"]) <= max(a["h"], b["h"]) * 0.6
        and 0.75 <= a["w"] / max(1.0, b["w"]) <= 1.33
    )


def follow_talker(
    shots: Sequence[Shot],
    people: Dict[Shot, List[Dict[str, float]]],
    movement: Dict[Shot, np.ndarray],
    looks: Dict[Shot, List[np.ndarray]],
    crop_w: int,
    turns: Sequence[Dict[str, Any]] = (),
    labelled: bool = False,
) -> Dict[Shot, List[Tuple[float, float, int]]]:
    """The best path through the faces: {scene: [(start, end, face)]}.

    The path and each seat's quiet level are found together: who talks tells which moments count as quiet, and
    the quiet level tells who talks.
    """
    seats: List[Dict[str, float]] = []
    seat: Dict[Shot, List[int]] = {}
    for shot, group in people.items():
        seat[shot] = []
        for person in group:
            known = next((i for i, other in enumerate(seats) if same_place(other, person, crop_w)), None)
            if known is None:
                seats.append(person)
                known = len(seats) - 1
            seat[shot].append(known)

    levels = {shot: smoothed(movement[shot]) for shot in people}
    trust = {
        shot: float(np.clip(np.median([p["w"] for p in group]) / (crop_w * CLEAR_FACE), SMALL_FACE_TRUST, 1.0))
        for shot, group in people.items()
    }
    talking = float(np.log(TALKING_RATIO))
    quiet = np.full(len(seats), float(np.log(QUIET_LEVEL)))
    chosen: List[Tuple[Shot, int, int]] = []
    for _ in range(6):
        evidence = {
            shot: np.clip(
                np.nan_to_num(
                    (level - quiet[seat[shot]] - talking / 2) * talking / MOVEMENT_SPREAD ** 2, nan=-1.0
                ),
                -EVIDENCE_LIMIT, EVIDENCE_LIMIT,
            ) * trust[shot] / LIP_FPS
            for shot, level in levels.items()
        }
        chosen = _best_path(shots, evidence, looks, turns, labelled)
        total = np.full(len(seats), QUIET_LEVEL_SECONDS * LIP_FPS * float(np.log(QUIET_LEVEL)))
        count = np.full(len(seats), QUIET_LEVEL_SECONDS * LIP_FPS)
        for shot, frame, face in chosen:
            for k, value in enumerate(levels[shot][frame]):
                if not np.isnan(value):
                    total[seat[shot][k]] += value - (talking if k == face else 0.0)
                    count[seat[shot][k]] += 1
        settled = np.allclose(total / count, quiet, atol=1e-3)
        quiet = total / count
        if settled:
            break

    found: Dict[Shot, List[Tuple[float, float, int]]] = {}
    for shot, frame, face in chosen:
        start = shot[0] + frame / LIP_FPS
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
        frames = max(1, min(len(evidence[shot]), int(np.ceil((shot[1] - shot[0]) * LIP_FPS))))
        edge = EDGE_SECONDS * LIP_FPS
        for frame in range(frames):
            gain = evidence[shot][frame]
            if score is None:
                came, score = np.zeros(n, dtype=int), gain.copy()
            else:
                moving = np.zeros((len(score), n))
                if frame:
                    cost = cost_at(shot[0] + frame / LIP_FPS) if edge <= frame <= frames - edge else np.inf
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


def crop_centre(group: Sequence[Dict[str, float]], face: int, crop_w: int) -> float:
    """Where to centre the crop: on the face, or between it and a neighbour that would be cut in half."""
    who = group[face]
    near = [
        other for i, other in enumerate(group)
        if i != face and abs(other["cx"] - who["cx"]) + 0.8 * (other["w"] + who["w"]) <= crop_w
    ]
    if not near:
        return who["cx"]
    other = min(near, key=lambda o: abs(o["cx"] - who["cx"]))
    return (who["cx"] + other["cx"]) / 2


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
    people: Dict[Shot, List[Dict[str, float]]] = {}
    for shot in shots:
        if shot[1] - shot[0] >= WIDE_SHOT_MIN_SECONDS:
            # Samples right on a cut may belong to either scene.
            group = cluster_face_positions(samples, [(shot[0] + 0.05, shot[1] - 0.05)], crop_w)
            if len(group) >= 2:
                people[shot] = group
    if not people:
        return {}
    movement, looks = lip_movement(input_path, width, height, crop_w, samples, people)
    # Faces too small to read: leave the scene to the caller's own framing.
    people = {shot: group for shot, group in people.items() if not np.isnan(movement[shot]).all()}
    path = follow_talker(
        shots, people, movement, looks, crop_w, turns or (), labelled=bool(words),
    )

    max_x = float(max(0, width - crop_w))
    found: Dict[Shot, List[Piece]] = {}
    changes = 0
    for shot, parts in path.items():
        group = people[shot]
        pieces: List[Piece] = []
        for start, end, face in parts:
            shift = crop_centre(group, face, crop_w) - group[face]["cx"]
            near = [
                x + w / 2 for t, faces in samples if start <= t < end
                for x, _, w, _ in faces if abs(x + w / 2 - group[face]["cx"]) <= crop_w * 0.25
            ]
            centre = float(np.median(near)) if near else group[face]["cx"]
            moving = shot_trajectory_pieces(samples, (start, end), width, height, crop_w, follow_cx=centre)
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
