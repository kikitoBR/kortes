"""Reframing helpers for the video pipeline."""

from typing import Any
from typing import Callable
from typing import Dict
from typing import List
from typing import Optional
from pathlib import Path
from typing import Tuple
import cv2
import numpy as np
import re
import shutil
import subprocess
import tempfile
from .common import (
    FACE_PRESENCE_MIN_AREA,
    FACE_PRESENCE_RATE,
    FACE_RATE_WINDOW,
    KENBURNS_MIN_SECONDS,
    KENBURNS_SUPERSAMPLE_H,
    KENBURNS_SUPERSAMPLE_W,
    KENBURNS_ZOOM_DELTA,
    LAYOUT_SNAP_WINDOW,
    MIN_LAYOUT_SECONDS,
    OUTPUT_FPS,
    UPSCALE_SHARPEN_FILTER,
    VERTICAL_SCALE_CHAIN,
    WEBCAM_OUTPUT_FORMATS,
    logger,
)
from .face_detection import open_haar_cascade, open_yunet_detector
from .webcam_detection import detect_webcam_box, find_steady_face
from .ffmpeg import (
    build_audio_output_args,
    build_final_video_encode_args,
    clamp_even,
    ffmpeg_escape_filter_path,
    ffprobe_duration,
    ffprobe_has_audio,
    ffprobe_video_size,
    loudnorm_filter_for,
    output_fps_for,
    round_to_even,
    run_ffmpeg_command,
    run_ffmpeg_with_progress,
    subtitles_filter_fragment,
)


def detect_optimal_crop_region(
    video_path: Path,
    start_time: float,
    end_time: float,
    target_ratio: float = 9 / 16,
) -> Tuple[int, int, int, int]:
    """Detect optimal crop region using improved face detection."""
    try:
        original_width, original_height = ffprobe_video_size(video_path)

        # Calculate target dimensions and ensure they're even
        if original_width / original_height > target_ratio:
            new_width = round_to_even(int(original_height * target_ratio))
            new_height = round_to_even(original_height)
        else:
            new_width = round_to_even(original_width)
            new_height = round_to_even(int(original_width / target_ratio))

        # Try improved face detection
        face_centers = detect_faces_in_clip(video_path, start_time, end_time)

        # Calculate crop position
        if face_centers:
            # Use weighted average of face centers with temporal consistency
            total_weight = sum(
                area * confidence for _, _, area, confidence in face_centers
            )
            if total_weight > 0:
                weighted_x = (
                    sum(
                        x * area * confidence for x, y, area, confidence in face_centers
                    )
                    / total_weight
                )
                weighted_y = (
                    sum(
                        y * area * confidence for x, y, area, confidence in face_centers
                    )
                    / total_weight
                )

                # Add slight bias towards upper portion for better face framing
                weighted_y = max(0, weighted_y - new_height * 0.1)

                x_offset = max(
                    0, min(int(weighted_x - new_width // 2), original_width - new_width)
                )
                y_offset = max(
                    0,
                    min(
                        int(weighted_y - new_height // 2), original_height - new_height
                    ),
                )

                logger.info(
                    f"Face-centered crop: {len(face_centers)} faces detected with improved algorithm"
                )
            else:
                # Center crop
                x_offset = (
                    (original_width - new_width) // 2
                    if original_width > new_width
                    else 0
                )
                y_offset = (
                    (original_height - new_height) // 2
                    if original_height > new_height
                    else 0
                )
        else:
            # Center crop
            x_offset = (
                (original_width - new_width) // 2 if original_width > new_width else 0
            )
            y_offset = (
                (original_height - new_height) // 2
                if original_height > new_height
                else 0
            )
            logger.info("Using center crop (no faces detected)")

        # Ensure offsets are even too
        x_offset = round_to_even(x_offset)
        y_offset = round_to_even(y_offset)

        logger.info(
            f"Crop dimensions: {new_width}x{new_height} at offset ({x_offset}, {y_offset})"
        )
        return (x_offset, y_offset, new_width, new_height)

    except Exception as e:
        logger.error(f"Error in crop detection: {e}")
        # Fallback to center crop
        original_width, original_height = ffprobe_video_size(video_path)
        if original_width / original_height > target_ratio:
            new_width = round_to_even(int(original_height * target_ratio))
            new_height = round_to_even(original_height)
        else:
            new_width = round_to_even(original_width)
            new_height = round_to_even(int(original_width / target_ratio))

        x_offset = (
            round_to_even((original_width - new_width) // 2)
            if original_width > new_width
            else 0
        )
        y_offset = (
            round_to_even((original_height - new_height) // 2)
            if original_height > new_height
            else 0
        )

        return (x_offset, y_offset, new_width, new_height)


def detect_faces_in_clip(
    video_path: Path, start_time: float, end_time: float
) -> List[Tuple[int, int, int, float]]:
    """
    Improved face detection using multiple methods and temporal consistency.
    Returns list of (x, y, area, confidence) tuples.
    """
    face_centers = []

    try:
        # YuNet (most accurate) with Haar as the last-resort fallback
        yunet, haar_cascade = _open_face_detectors()

        # Try to load DNN face detector (more accurate than Haar)
        dnn_net = None
        try:
            # Load OpenCV's DNN face detector
            prototxt_path = cv2.data.haarcascades.replace(
                "haarcascades", "opencv_face_detector.pbtxt"
            )
            model_path = cv2.data.haarcascades.replace(
                "haarcascades", "opencv_face_detector_uint8.pb"
            )

            # If DNN model files don't exist, we'll fall back to Haar cascade
            import os

            if os.path.exists(prototxt_path) and os.path.exists(model_path):
                dnn_net = cv2.dnn.readNetFromTensorflow(model_path, prototxt_path)
                logger.info("OpenCV DNN face detector loaded as backup")
            else:
                logger.info("OpenCV DNN face detector not available")
        except Exception:
            logger.info("OpenCV DNN face detector failed to load")

        # Sample more frames for better face detection (every 0.5 seconds)
        duration = end_time - start_time
        sample_interval = min(0.5, duration / 10)  # At least 10 samples, max every 0.5s
        sample_times = []

        current_time = start_time
        while current_time < end_time:
            sample_times.append(current_time)
            current_time += sample_interval

        # Ensure we always sample the middle and end
        if duration > 1.0:
            middle_time = start_time + duration / 2
            if middle_time not in sample_times:
                sample_times.append(middle_time)

        sample_times = [t for t in sample_times if t < end_time]
        logger.info(f"Sampling {len(sample_times)} frames for face detection")

        capture = cv2.VideoCapture(str(video_path))
        if not capture.isOpened():
            logger.warning("Unable to open video for face detection: %s", video_path)
            return []

        for sample_time in sample_times:
            try:
                capture.set(cv2.CAP_PROP_POS_MSEC, max(0.0, sample_time) * 1000.0)
                ok, frame_bgr = capture.read()
                if not ok or frame_bgr is None:
                    continue
                height, width = frame_bgr.shape[:2]
                detected_faces = []

                # Try YuNet first (most accurate)
                if yunet is not None:
                    try:
                        for fx, fy, fw, fh, confidence in yunet.detect(frame_bgr):
                            x, y, w, h = int(fx), int(fy), int(fw), int(fh)
                            if w > 30 and h > 30:  # Minimum face size
                                detected_faces.append((x, y, w, h, confidence))
                    except Exception as e:
                        logger.warning(
                            f"YuNet detection failed for frame at {sample_time}s: {e}"
                        )

                # If YuNet didn't find faces, try DNN detector
                if not detected_faces and dnn_net is not None:
                    try:
                        blob = cv2.dnn.blobFromImage(
                            frame_bgr, 1.0, (300, 300), [104, 117, 123]
                        )
                        dnn_net.setInput(blob)
                        detections = dnn_net.forward()

                        for i in range(detections.shape[2]):
                            confidence = detections[0, 0, i, 2]
                            if confidence > 0.5:  # Confidence threshold
                                x1 = int(detections[0, 0, i, 3] * width)
                                y1 = int(detections[0, 0, i, 4] * height)
                                x2 = int(detections[0, 0, i, 5] * width)
                                y2 = int(detections[0, 0, i, 6] * height)

                                w = x2 - x1
                                h = y2 - y1

                                if w > 30 and h > 30:  # Minimum face size
                                    detected_faces.append((x1, y1, w, h, confidence))
                    except Exception as e:
                        logger.warning(
                            f"DNN detection failed for frame at {sample_time}s: {e}"
                        )

                # If still no faces found, use Haar cascade
                if not detected_faces:
                    try:
                        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)

                        faces = haar_cascade.detectMultiScale(
                            gray,
                            scaleFactor=1.05,  # More sensitive
                            minNeighbors=3,  # Less strict
                            minSize=(40, 40),  # Smaller minimum size
                            maxSize=(
                                int(width * 0.7),
                                int(height * 0.7),
                            ),  # Maximum size limit
                        )

                        for x, y, w, h in faces:
                            # Estimate confidence based on face size and position
                            face_area = w * h
                            relative_size = face_area / (width * height)
                            confidence = min(
                                0.9, 0.3 + relative_size * 2
                            )  # Rough confidence estimate
                            detected_faces.append((x, y, w, h, confidence))
                    except Exception as e:
                        logger.warning(
                            f"Haar cascade detection failed for frame at {sample_time}s: {e}"
                        )

                # Process detected faces
                for x, y, w, h, confidence in detected_faces:
                    face_center_x = x + w // 2
                    face_center_y = y + h // 2
                    face_area = w * h

                    # Filter out very small or very large faces
                    frame_area = width * height
                    relative_area = face_area / frame_area

                    if (
                        0.005 < relative_area < 0.3
                    ):  # Face should be 0.5% to 30% of frame
                        face_centers.append(
                            (face_center_x, face_center_y, face_area, confidence)
                        )

            except Exception as e:
                logger.warning(f"Error detecting faces in frame at {sample_time}s: {e}")
                continue

        capture.release()

        # Remove outliers (faces that are very far from the median position)
        if len(face_centers) > 2:
            face_centers = filter_face_outliers(face_centers)

        logger.info(f"Detected {len(face_centers)} reliable face centers")
        return face_centers

    except Exception as e:
        logger.error(f"Error in face detection: {e}")
        return []


def filter_face_outliers(
    face_centers: List[Tuple[int, int, int, float]],
) -> List[Tuple[int, int, int, float]]:
    """Remove face detections that are outliers (likely false positives)."""
    if len(face_centers) < 3:
        return face_centers

    try:
        # Calculate median position
        x_positions = [x for x, y, area, conf in face_centers]
        y_positions = [y for x, y, area, conf in face_centers]

        median_x = np.median(x_positions)
        median_y = np.median(y_positions)

        # Calculate standard deviation
        std_x = np.std(x_positions)
        std_y = np.std(y_positions)

        # Filter out faces that are more than 2 standard deviations away
        filtered_faces = []
        for face in face_centers:
            x, y, area, conf = face
            if abs(x - median_x) <= 2 * std_x and abs(y - median_y) <= 2 * std_y:
                filtered_faces.append(face)

        logger.info(
            f"Filtered {len(face_centers)} -> {len(filtered_faces)} faces (removed outliers)"
        )
        return (
            filtered_faces if filtered_faces else face_centers
        )  # Return original if all filtered

    except Exception as e:
        logger.warning(f"Error filtering face outliers: {e}")
        return face_centers


def count_scene_cuts(video_path: Path, threshold: float = 0.35) -> int:
    """Count likely scene cuts in a clip using ffmpeg's scene score."""
    result = run_ffmpeg_command(
        [
            "ffmpeg",
            "-i",
            str(video_path),
            "-filter:v",
            f"select='gt(scene,{threshold})',showinfo",
            "-f",
            "null",
            "-",
        ],
        timeout=300,
    )
    if result.returncode != 0:
        return 0
    return len(re.findall(r"pts_time:", result.stderr))


def parse_motion_metadata(path: Path) -> Tuple[List[float], List[float]]:
    times: List[float] = []
    values: List[float] = []
    current_time: Optional[float] = None
    for line in path.read_text(errors="ignore").splitlines():
        time_match = re.search(r"pts_time:([0-9.]+)", line)
        if time_match:
            current_time = float(time_match.group(1))
            continue
        value_match = re.search(r"lavfi\.signalstats\.YAVG=([0-9.]+)", line)
        if value_match and current_time is not None:
            times.append(current_time)
            values.append(float(value_match.group(1)))
            current_time = None
    return times, values


def smooth_values(values: List[float], window: int = 15) -> List[float]:
    if not values:
        return []
    smoothed: List[float] = []
    half = window // 2
    for idx in range(len(values)):
        start = max(0, idx - half)
        end = min(len(values), idx + half + 1)
        smoothed.append(sum(values[start:end]) / (end - start))
    return smoothed


def build_speaker_timeline_from_motion(
    times: List[float],
    left_values: List[float],
    right_values: List[float],
    min_duration: float = 2.0,
    margin: float = 1.15,
    switch_after: float = 1.5,
) -> List[Dict[str, Any]]:
    """Left/right speaker timeline from raw region motion (no transcript).

    Fallback when diarized speaker framing is unavailable. Raw motion also
    rises when a listener gestures or moves the mic, so the other side must
    lead for ``switch_after`` seconds in a row before the frame moves, and
    every shot is held for ``min_duration`` seconds.
    """
    if not times or len(left_values) != len(right_values):
        return []

    def normalize(values: List[float]) -> List[float]:
        mean_value = sum(values) / max(len(values), 1)
        return [value / mean_value if mean_value > 0 else 0.0 for value in values]

    left = smooth_values(normalize(left_values))
    right = smooth_values(normalize(right_values))
    if not left or not right:
        return []

    current = 0 if left[0] >= right[0] else 1
    speakers: List[int] = []
    challenger_since: Optional[float] = None
    for t, left_value, right_value in zip(times, left, right):
        other_leads = (
            right_value > left_value * margin
            if current == 0
            else left_value > right_value * margin
        )
        if not other_leads:
            challenger_since = None
        elif challenger_since is None:
            challenger_since = t
        if challenger_since is not None and t - challenger_since >= switch_after:
            current = 1 - current
            challenger_since = None
        speakers.append(current)

    segments: List[Dict[str, Any]] = []
    idx = 0
    while idx < len(speakers):
        end_idx = idx
        while end_idx + 1 < len(speakers) and speakers[end_idx + 1] == speakers[idx]:
            end_idx += 1
        seg_start = times[idx]
        seg_end = times[min(end_idx + 1, len(times) - 1)]
        if seg_end <= seg_start:
            seg_end = seg_start + 0.05
        segments.append(
            {
                "start": seg_start,
                "end": seg_end,
                "speaker": "left" if speakers[idx] == 0 else "right",
            }
        )
        idx = end_idx + 1

    merged: List[Dict[str, Any]] = []
    for segment in segments:
        if merged and segment["end"] - segment["start"] < min_duration:
            merged[-1]["end"] = segment["end"]
            continue
        if merged and merged[-1]["speaker"] == segment["speaker"]:
            merged[-1]["end"] = segment["end"]
            continue
        merged.append(segment)
    return merged


def cluster_two_face_regions(
    face_centers: List[Tuple[int, int, int, float]],
    width: int,
    height: int,
) -> Optional[Dict[str, Dict[str, int]]]:
    """Approximate left/right face regions from sampled face centers."""
    if len(face_centers) < 2:
        return None

    median_x = float(np.median([face[0] for face in face_centers]))
    left_faces = [face for face in face_centers if face[0] <= median_x]
    right_faces = [face for face in face_centers if face[0] > median_x]
    if not left_faces or not right_faces:
        return None

    def region(faces: List[Tuple[int, int, int, float]]) -> Dict[str, int]:
        center_x = int(np.median([face[0] for face in faces]))
        center_y = int(np.median([face[1] for face in faces]))
        face_size = int(np.sqrt(max(1, float(np.median([face[2] for face in faces])))))
        roi_w = max(80, int(face_size * 1.4))
        roi_h = max(70, int(face_size * 0.9))
        roi_x = clamp_even(center_x - roi_w // 2, 0, max(0, width - roi_w))
        roi_y = clamp_even(center_y, 0, max(0, height - roi_h))
        tile_w = min(width, max(160, int(face_size * 2.8)))
        tile_h = min(height, max(160, int(face_size * 2.4)))
        tile_x = clamp_even(center_x - tile_w // 2, 0, max(0, width - tile_w))
        tile_y = clamp_even(center_y - int(tile_h * 0.42), 0, max(0, height - tile_h))
        return {
            "center_x": center_x,
            "center_y": center_y,
            "roi_x": roi_x,
            "roi_y": roi_y,
            "roi_w": round_to_even(min(roi_w, width - roi_x)),
            "roi_h": round_to_even(min(roi_h, height - roi_y)),
            "tile_x": tile_x,
            "tile_y": tile_y,
            "tile_w": round_to_even(min(tile_w, width - tile_x)),
            "tile_h": round_to_even(min(tile_h, height - tile_y)),
        }

    left = region(left_faces)
    right = region(right_faces)
    if abs(right["center_x"] - left["center_x"]) < width * 0.15:
        return None
    return {"left": left, "right": right}


def build_pan_expression(
    timeline: List[Dict[str, Any]], left_x: int, right_x: int, ramp: float = 0.45
) -> str:
    """Eased crop-x expression that glides between two speaker framings.

    Instead of snapping the crop instantly at each speaker change, this ramps
    smoothly over ``ramp`` seconds, giving a natural camera-pan feel.
    """
    if not timeline:
        return str(left_x)

    def x_for(speaker: str) -> int:
        return left_x if speaker == "left" else right_x

    keys: List[Tuple[float, float]] = [(0.0, float(x_for(timeline[0]["speaker"])))]
    for segment in timeline:
        switch_t = max(0.0, float(segment["start"]))
        target = float(x_for(segment["speaker"]))
        if abs(target - keys[-1][1]) < 1.0:
            continue
        keys.append((switch_t, keys[-1][1]))  # hold previous framing until switch
        keys.append((switch_t + ramp, target))  # then ease into the new framing

    cleaned: List[Tuple[float, int]] = []
    for t, x in keys:
        if cleaned and t <= cleaned[-1][0]:
            t = cleaned[-1][0] + 0.01
        cleaned.append((t, int(round(x))))

    if len(cleaned) < 2:
        return str(int(cleaned[0][1]) if cleaned else left_x)
    return build_smooth_pan_expression(cleaned)


def detect_speaker_reframe_plan(
    clip_path: Path,
    output_format: str,
) -> Optional[Dict[str, Any]]:
    """Build a speaker-aware pan or split-screen plan for a trimmed clip."""
    try:
        width, height = ffprobe_video_size(clip_path)
        if width / max(height, 1) <= 1.2:
            return None

        scene_cuts = count_scene_cuts(clip_path)
        if scene_cuts > 2:
            logger.info("Skipping speaker reframe: %d scene cuts detected", scene_cuts)
            return None

        duration = ffprobe_duration(clip_path)
        face_centers = detect_faces_in_clip(clip_path, 0, min(duration, 12.0))
        regions = cluster_two_face_regions(face_centers, width, height)
        if not regions:
            return None

        crop_w = round_to_even(min(width, int(height * 9 / 16)))
        left_x = clamp_even(
            regions["left"]["center_x"] - crop_w // 2,
            0,
            max(0, width - crop_w),
        )
        right_x = clamp_even(
            regions["right"]["center_x"] - crop_w // 2,
            0,
            max(0, width - crop_w),
        )

        if output_format == "vertical_split":
            return {
                "mode": "split",
                "width": width,
                "height": height,
                "regions": regions,
            }

        with tempfile.TemporaryDirectory(prefix="supoclip_motion_") as motion_dir:
            left_motion = Path(motion_dir) / "left.txt"
            right_motion = Path(motion_dir) / "right.txt"
            left = regions["left"]
            right = regions["right"]
            filter_complex = (
                f"[0:v]split=2[l][r];"
                f"[l]crop={left['roi_w']}:{left['roi_h']}:{left['roi_x']}:{left['roi_y']},"
                f"format=gray,tblend=all_mode=difference,signalstats,"
                f"metadata=mode=print:key=lavfi.signalstats.YAVG:file={ffmpeg_escape_filter_path(left_motion)}[lo];"
                f"[r]crop={right['roi_w']}:{right['roi_h']}:{right['roi_x']}:{right['roi_y']},"
                f"format=gray,tblend=all_mode=difference,signalstats,"
                f"metadata=mode=print:key=lavfi.signalstats.YAVG:file={ffmpeg_escape_filter_path(right_motion)}[ro]"
            )
            result = run_ffmpeg_command(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(clip_path),
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[lo]",
                    "-f",
                    "null",
                    "-",
                    "-map",
                    "[ro]",
                    "-f",
                    "null",
                    "-",
                ],
                timeout=300,
            )
            if result.returncode != 0:
                return None
            times, left_values = parse_motion_metadata(left_motion)
            _, right_values = parse_motion_metadata(right_motion)
            timeline = build_speaker_timeline_from_motion(
                times,
                left_values,
                right_values,
            )
            if len(timeline) < 2:
                return None

        return {
            "mode": "pan",
            "width": width,
            "height": height,
            "crop_w": crop_w,
            "crop_h": height,
            "x_expression": build_pan_expression(timeline, left_x, right_x),
            "timeline": timeline,
        }
    except Exception as exc:
        logger.warning("Speaker reframe planning failed: %s", exc)
        return None


# Gameplay layout: facecam stacked on top of the cropped game (both 1080 wide).
GAMEPLAY_CAM_H = 768
GAMEPLAY_GAME_H = 1920 - GAMEPLAY_CAM_H


def compute_gameplay_regions(
    width: int,
    height: int,
    face_centers: List[Tuple[int, int, int, float]],
) -> Optional[Dict[str, Dict[str, int]]]:
    """Locate the streamer's facecam and the game crop in a landscape frame.

    The facecam box is grown around the median detected face so it matches the
    top tile's aspect (head and shoulders, face slightly above centre). The game
    crop is a full-height centre cut matching the bottom tile's aspect.
    """
    if width <= 0 or height <= 0 or width / height <= 1.2:
        return None
    if len(face_centers) < 3:
        return None

    cx = float(np.median([f[0] for f in face_centers]))
    cy = float(np.median([f[1] for f in face_centers]))
    face_size = float(np.sqrt(max(1.0, float(np.median([f[2] for f in face_centers])))))

    cam_aspect = 1080 / GAMEPLAY_CAM_H
    cam_w = max(face_size * 3.4, width * 0.18)
    cam_w = min(cam_w, width * 0.6)
    cam_h = cam_w / cam_aspect
    if cam_h > height:
        cam_h = float(height)
        cam_w = cam_h * cam_aspect
    cam_w_i = max(2, round_to_even(int(cam_w)))
    cam_h_i = max(2, min(round_to_even(height), round_to_even(int(cam_w_i / cam_aspect))))
    cam_x = clamp_even(int(cx - cam_w_i / 2), 0, max(0, width - cam_w_i))
    cam_y = clamp_even(int(cy - cam_h_i * 0.45), 0, max(0, height - cam_h_i))

    return {
        "cam": {"x": cam_x, "y": cam_y, "w": cam_w_i, "h": cam_h_i},
        "game": _gameplay_game_crop(width, height),
    }


def _gameplay_game_crop(
    width: int, height: int, content_rows: Optional[Tuple[int, int]] = None
) -> Dict[str, int]:
    """Centre cut matching the bottom tile's aspect.

    ``content_rows`` = (top, height) of the picture inside letterbox bars; the
    cut then spans only those rows so the bars never reach the clip.
    """
    top, rows = content_rows if content_rows else (0, height)
    game_aspect = 1080 / GAMEPLAY_GAME_H
    game_h = round_to_even(rows)
    game_w = round_to_even(int(game_h * game_aspect))
    if game_w > width:
        game_w = round_to_even(width)
        game_h = round_to_even(int(game_w / game_aspect))
    game_x = clamp_even((width - game_w) // 2, 0, max(0, width - game_w))
    game_y = clamp_even(top + (rows - game_h) // 2, 0, max(0, height - game_h))
    return {"x": game_x, "y": game_y, "w": game_w, "h": game_h}


_CROPDETECT_RE = re.compile(r"crop=(\d+):(\d+):(\d+):(\d+)")


def parse_letterbox_rows(
    cropdetect_log: str, width: int, height: int
) -> Optional[Tuple[int, int]]:
    """(top, rows) of the picture between horizontal black bars, if any.

    Only plain letterboxing counts: the detected box must span (almost) the
    full width, trim at least a few rows and keep most of the height.
    """
    matches = _CROPDETECT_RE.findall(cropdetect_log or "")
    if not matches:
        return None
    w, h, _x, y = (int(v) for v in matches[-1])
    if w < width * 0.9 or h >= height - 8 or h < height * 0.6:
        return None
    return y, h


def detect_letterbox_rows(clip_path: Path, width: int, height: int) -> Optional[Tuple[int, int]]:
    try:
        result = run_ffmpeg_command(
            [
                "ffmpeg", "-hide_banner", "-t", "12", "-i", str(clip_path),
                "-vf", "fps=2,cropdetect=limit=24:round=2:reset=0",
                "-an", "-f", "null", "-",
            ],
            timeout=120,
        )
        if result.returncode != 0:
            return None
        return parse_letterbox_rows(result.stderr, width, height)
    except Exception as exc:
        logger.debug("Letterbox detection failed: %s", exc)
        return None


# Where the face sits in the webcam tile: centred across, a bit above the middle
# (room for the shoulders). To get there the crop may zoom into the webcam box,
# down to this share of the largest crop that fits it.
CAM_FACE_Y = 0.42
# Height is less important than centring across: the crop only zooms in to keep
# the face between these heights.
CAM_FACE_Y_RANGE = (0.35, 0.6)
CAM_MIN_CROP_SHARE = 0.7
# ...but never so tight that the head fills the tile.
CAM_MIN_FACE_WIDTHS = 2.6


def gameplay_regions_from_box(
    width: int,
    height: int,
    box: Dict[str, float],
    face: Optional[Tuple[float, float, float, float]] = None,
) -> Optional[Dict[str, Dict[str, int]]]:
    """Gameplay regions from a facecam box (0-1 fractions).

    The box is cover-fitted to the top tile's aspect, so the facecam fills the
    tile without stretching or pulling in game pixels. With the streamer's
    ``face`` (x, y, w, h in source pixels, or ``box["face"]`` as fractions) the
    crop is placed, and if needed tightened a little, so the face is centred;
    otherwise it is centred on the box.
    """
    if width <= 0 or height <= 0:
        return None
    bx, by = box["x"] * width, box["y"] * height
    bw, bh = box["w"] * width, box["h"] * height
    if bw < 16 or bh < 16:
        return None
    cam_aspect = 1080 / GAMEPLAY_CAM_H
    fit_w = min(bw, bh * cam_aspect)
    cx, cy = bx + bw / 2, by + bh / 2
    crop_w = fit_w
    if face is None and isinstance(box.get("face"), dict):
        f = box["face"]
        face = (f["x"] * width, f["y"] * height, f["w"] * width, f["h"] * height)
    if face is not None:
        fx, fy, fw, fh = face
        fcx, fcy = fx + fw / 2, fy + fh / 2
        if bx <= fcx <= bx + bw and by <= fcy <= by + bh:
            # Largest crop that keeps the face centred across and at a good height.
            low, high = CAM_FACE_Y_RANGE
            centred_w = min(
                fit_w,
                2 * min(fcx - bx, bx + bw - fcx),
                cam_aspect * min((fcy - by) / low, (by + bh - fcy) / (1 - high)),
            )
            crop_w = min(fit_w, max(centred_w, fit_w * CAM_MIN_CROP_SHARE, fw * CAM_MIN_FACE_WIDTHS))
            crop_h = crop_w / cam_aspect
            # Centre on the face, then slide back inside the box where it must.
            cx = min(max(fcx, bx + crop_w / 2), bx + bw - crop_w / 2)
            cy = min(max(fcy - CAM_FACE_Y * crop_h + crop_h / 2, by + crop_h / 2), by + bh - crop_h / 2)
    cw_i = max(2, min(round_to_even(int(crop_w)), round_to_even(width)))
    ch_i = max(2, min(round_to_even(int(cw_i / cam_aspect)), round_to_even(height)))
    return {
        "cam": {
            "x": clamp_even(int(cx - cw_i / 2), 0, max(0, width - cw_i)),
            "y": clamp_even(int(cy - ch_i / 2), 0, max(0, height - ch_i)),
            "w": cw_i,
            "h": ch_i,
        },
        "game": _gameplay_game_crop(width, height),
    }


def auto_gameplay_regions(
    clip_path: Path, width: int, height: int
) -> Optional[Dict[str, Dict[str, int]]]:
    """Gameplay regions from the auto-detected webcam overlay.

    Uses the steady-face + steady-border finder; falls back to growing a box
    around the dominant face when that finder sees no steady face.
    """
    found = detect_webcam_box(clip_path)
    if found and found.get("kind") == "full":
        logger.info("Whole frame is the camera; gameplay layout does not apply")
        return None
    if found and found.get("box"):
        x, y, w, h = found["box"]
        return gameplay_regions_from_box(
            width,
            height,
            {"x": x / width, "y": y / height, "w": w / width, "h": h / height},
            found.get("face"),
        )
    duration = ffprobe_duration(clip_path)
    faces = detect_faces_in_clip(clip_path, 0, min(duration, 12.0))
    return compute_gameplay_regions(width, height, faces)


def _face_for_region(clip_path: Path, region: Dict[str, Any]):
    """The steady face for a webcam box that does not carry one (picked by hand)."""
    if isinstance(region.get("face"), dict):
        return None  # gameplay_regions_from_box reads it from the box
    try:
        return find_steady_face(clip_path)
    except Exception as exc:
        logger.debug("No face for the picked webcam box: %s", exc)
        return None


def detect_gameplay_plan(
    clip_path: Path, webcam_region: Optional[Dict[str, float]] = None
) -> Optional[Dict[str, Dict[str, int]]]:
    """Facecam + game crop for a landscape gameplay clip; None if not found.

    A user-picked ``webcam_region`` wins; otherwise the face is detected.
    """
    try:
        width, height = ffprobe_video_size(clip_path)
        if width / max(height, 1) <= 1.2:
            return None
        regions = (
            gameplay_regions_from_box(
                width, height, webcam_region, _face_for_region(clip_path, webcam_region)
            )
            if webcam_region
            else None
        )
        if not regions:
            regions = auto_gameplay_regions(clip_path, width, height)
        if regions:
            rows = detect_letterbox_rows(clip_path, width, height)
            if rows:
                regions["game"] = _gameplay_game_crop(width, height, rows)
        return regions
    except Exception as exc:
        logger.warning("Gameplay layout planning failed: %s", exc)
        return None


def build_gameplay_filter(
    regions: Dict[str, Dict[str, int]], subs: Optional[str], cam_on_top: bool = True
) -> str:
    """Webcam and game stacked: webcam on top (default) or game on top."""
    cam = regions["cam"]
    game = regions["game"]
    tail = f",{subs}" if subs else ""
    order = "[cv][gv]" if cam_on_top else "[gv][cv]"
    return (
        f"[0:v]split=2[c][g];"
        f"[c]crop={cam['w']}:{cam['h']}:{cam['x']}:{cam['y']},"
        f"scale=1080:{GAMEPLAY_CAM_H}:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[cv];"
        f"[g]crop={game['w']}:{game['h']}:{game['x']}:{game['y']},"
        f"scale=1080:{GAMEPLAY_GAME_H}:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[gv];"
        f"{order}vstack,setsar=1{tail}[v]"
    )


# "Webcam flutuando": the game fills the screen, the webcam floats top-left,
# under the hook title and clear of the captions. Shared with the editor.
FLOAT_CAM_X, FLOAT_CAM_Y, FLOAT_CAM_W, FLOAT_CAM_BORDER = 40, 300, 480, 6


def build_cam_float_filter(
    regions: Dict[str, Dict[str, int]], width: int, height: int, subs: Optional[str]
) -> str:
    cam = regions["cam"]
    game = regions["game"]
    tail = f",{subs}" if subs else ""
    # A 9:16 cut of the game around the same centre as the stacked layout's.
    game_h = game["h"]
    game_w = min(round_to_even(width), round_to_even(int(game_h * 9 / 16)))
    centre = game["x"] + game["w"] / 2
    game_x = clamp_even(int(centre - game_w / 2), 0, max(0, width - game_w))
    cam_h = round_to_even(int(FLOAT_CAM_W * GAMEPLAY_CAM_H / 1080))
    border = FLOAT_CAM_BORDER
    return (
        f"[0:v]split=2[c][g];"
        f"[g]crop={game_w}:{game_h}:{game_x}:{game['y']},"
        f"scale=1080:1920:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[gv];"
        f"[c]crop={cam['w']}:{cam['h']}:{cam['x']}:{cam['y']},"
        f"scale={FLOAT_CAM_W}:{cam_h}:flags=lanczos,{UPSCALE_SHARPEN_FILTER},"
        f"pad={FLOAT_CAM_W + 2 * border}:{cam_h + 2 * border}:{border}:{border}:white,setsar=1[cv];"
        f"[gv][cv]overlay={FLOAT_CAM_X - border}:{FLOAT_CAM_Y - border},setsar=1{tail}[v]"
    )


def build_blur_filter(subs: Optional[str]) -> str:
    """"Fundo borrado": the whole picture in the middle over a blurred fill."""
    tail = f",{subs}" if subs else ""
    return (
        "[0:v]split=2[b][f];"
        "[b]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        "boxblur=24:2,eq=brightness=-0.06,setsar=1[bg];"
        "[f]scale=1080:1920:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,setsar=1[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1{tail}[v]"
    )


def compute_vertical_crop_dims(
    width: int, height: int, target_ratio: float = 9 / 16
) -> Tuple[int, int]:
    """Even-dimensioned 9:16 crop box that fits inside a source frame."""
    if width <= 0 or height <= 0:
        return width, height
    if width / height > target_ratio:
        crop_w = round_to_even(int(height * target_ratio))
        crop_h = round_to_even(height)
    else:
        crop_w = round_to_even(width)
        crop_h = round_to_even(int(width / target_ratio))
    return (
        max(2, min(crop_w, round_to_even(width))),
        max(2, min(crop_h, round_to_even(height))),
    )


def _open_face_detectors():
    """Initialise the YuNet (preferred) + Haar (fallback) face detectors.

    Returns (face_detector_or_None, haar). The YuNet wrapper also exposes a
    MediaPipe-style ``process``/``close`` so older call sites keep working.
    """
    return open_yunet_detector(), open_haar_cascade()


def _detect_dominant_face(frame_bgr, face_detector, haar) -> Optional[Tuple[float, float]]:
    """Return (center_x_fraction, area_fraction) of the dominant face, or None."""
    h, w = frame_bgr.shape[:2]
    frame_area = float(max(1, w * h))
    best: Optional[Tuple[float, float, float]] = None  # (score, cx, area_frac)

    if face_detector is not None:
        try:
            for fx, fy, fw, fh, conf in face_detector.detect(frame_bgr):
                score = fw * fh * conf
                if fw > 10 and fh > 10 and (best is None or score > best[0]):
                    best = (score, fx + fw / 2.0, (fw * fh) / frame_area)
        except Exception as exc:
            logger.debug("YuNet detection failed on frame: %s", exc)

    if best is None:
        try:
            gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
            min_side = max(14, int(w * 0.04))
            faces = haar.detectMultiScale(
                gray,
                scaleFactor=1.2,  # coarser scale steps -> ~2x faster
                minNeighbors=3,
                minSize=(min_side, min_side),
                maxSize=(int(w * 0.7), int(h * 0.7)),
            )
            for (fx, fy, fw, fh) in faces:
                score = float(fw * fh)
                if best is None or score > best[0]:
                    best = (score, fx + fw / 2.0, (fw * fh) / frame_area)
        except Exception:
            pass

    if best is None:
        return None
    return best[1] / w, best[2]


def _scene_cuts_from_diffs(diffs: List[Tuple[float, float]]) -> List[float]:
    """Derive scene-cut timestamps from per-frame difference spikes."""
    if len(diffs) < 3:
        return []
    vals = [d for _, d in diffs]
    mean = sum(vals) / len(vals)
    std = (sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5
    threshold = max(14.0, mean + 3.5 * std)
    cuts: List[float] = []
    for i, (t, d) in enumerate(diffs):
        if d <= threshold:
            continue
        if (i == 0 or d >= diffs[i - 1][1]) and (
            i == len(diffs) - 1 or d >= diffs[i + 1][1]
        ):
            cuts.append(t)
    return cuts


def analyze_vertical_clip(
    input_path: Path,
    *,
    sample_fps: float = 3.0,
    proc_width: int = 480,
) -> Tuple[List[Tuple[float, Optional[float], float]], List[float]]:
    """Fast single-pass clip analysis: face track + scene cuts in one decode.

    Replaces slow per-sample random seeks (and a separate scene-detect pass) with
    a single sequential ffmpeg decode at low fps/resolution, piped straight into
    lightweight face detection. Scene cuts come from frame differences computed
    in the same pass. Returns (track, scene_cuts) where track entries are
    (t, center_x_in_source_px or None, area_frac).
    """
    width, height = ffprobe_video_size(input_path)
    if width <= 0 or height <= 0:
        return [], []
    proc_w = round_to_even(min(proc_width, width))
    proc_h = round_to_even(max(2, int(round(proc_w * height / width))))
    frame_bytes = proc_w * proc_h * 3

    command = [
        "ffmpeg", "-v", "error", "-an", "-sn",
        "-i", str(input_path),
        "-vf", f"fps={sample_fps:.3f},scale={proc_w}:{proc_h}",
        "-pix_fmt", "bgr24", "-f", "rawvideo",
        "-threads", "0", "-",
    ]
    try:
        proc = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
    except Exception as exc:
        logger.warning("analyze_vertical_clip: ffmpeg spawn failed (%s)", exc)
        return [], []

    face_detector, haar = _open_face_detectors()
    track: List[Tuple[float, Optional[float], float]] = []
    diffs: List[Tuple[float, float]] = []
    prev_small = None
    idx = 0
    try:
        while True:
            raw = proc.stdout.read(frame_bytes)
            if not raw or len(raw) < frame_bytes:
                break
            frame = np.frombuffer(raw, dtype=np.uint8).reshape(proc_h, proc_w, 3)
            t = idx / sample_fps
            face = _detect_dominant_face(frame, face_detector, haar)
            if face is None:
                track.append((t, None, 0.0))
            else:
                cx_frac, area = face
                track.append((t, cx_frac * width, area))
            small = cv2.resize(frame, (32, 18)).astype(np.int16)
            if prev_small is not None:
                diffs.append((t, float(np.mean(np.abs(small - prev_small)))))
            prev_small = small
            idx += 1
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        proc.wait()

    return track, _scene_cuts_from_diffs(diffs)


def _median_filter(values: List[float], window: int = 3) -> List[float]:
    """Small median filter to remove single-frame detection spikes."""
    if window <= 1 or len(values) < window:
        return list(values)
    half = window // 2
    out: List[float] = []
    for i in range(len(values)):
        lo = max(0, i - half)
        hi = min(len(values), i + half + 1)
        seg = sorted(values[lo:hi])
        out.append(seg[len(seg) // 2])
    return out


def build_crop_trajectory(
    track: List[Tuple[float, Optional[float], float]],
    width: int,
    crop_w: int,
    *,
    deadzone_frac: float = 0.05,
    smooth_time: float = 0.9,
    max_pan_speed_frac: float = 0.4,
) -> List[Tuple[float, int]]:
    """Turn a raw face-centre track into a smooth, eased crop-x trajectory.

    Returns keyframes [(t, x)] for the crop's left edge. The motion is produced
    by a critically-damped spring (Unity-style SmoothDamp) easing toward a
    comfort-zone target, which gives natural ease-in/ease-out with no overshoot
    and no mechanical ramp-then-stop feel. A deadzone keeps the frame still for
    small head movements; a median pre-filter removes detection spikes. Returns
    [] when there isn't enough signal to track.
    """
    if not track:
        return []
    max_x = max(0, width - crop_w)
    if max_x <= 0:
        return []

    centers: List[Optional[float]] = [c for _, c, _ in track]
    times = [t for t, _, _ in track]
    detected = sum(1 for c in centers if c is not None)
    if detected < max(3, len(centers) // 5):
        return []  # too sparse to trust — caller falls back to a static crop

    # Gap-fill missing detections: forward fill, then back fill.
    last: Optional[float] = None
    for i in range(len(centers)):
        if centers[i] is None:
            centers[i] = last
        else:
            last = centers[i]
    last = None
    for i in range(len(centers) - 1, -1, -1):
        if centers[i] is None:
            centers[i] = last
        else:
            last = centers[i]
    if any(c is None for c in centers):
        return []

    desired = [min(max(c - crop_w / 2.0, 0.0), float(max_x)) for c in centers]
    desired = _median_filter(desired, window=3)

    deadzone = max(2.0, crop_w * deadzone_frac)
    max_speed = max(1.0, width * max_pan_speed_frac)
    smooth_time = max(0.05, smooth_time)
    omega = 2.0 / smooth_time

    # Comfort-zone target: a stable goal that only moves once the subject drifts
    # past the deadzone, so the spring isn't chasing sub-deadzone jitter.
    targets: List[float] = []
    anchor = desired[0]
    for d in desired:
        if d - anchor > deadzone:
            anchor = d - deadzone
        elif anchor - d > deadzone:
            anchor = d + deadzone
        targets.append(anchor)

    # Critically-damped spring toward the comfort-zone target.
    eased: List[float] = []
    cur = float(targets[0])
    vel = 0.0
    for i, tgt in enumerate(targets):
        dt = (times[i] - times[i - 1]) if i > 0 else 0.0
        if dt <= 0:
            eased.append(cur)
            continue
        x = omega * dt
        exp_factor = 1.0 / (1.0 + x + 0.48 * x * x + 0.235 * x * x * x)
        change = cur - tgt
        max_change = max_speed * smooth_time
        change = max(-max_change, min(change, max_change))
        adj_target = cur - change
        temp = (vel + omega * change) * dt
        vel = (vel - omega * temp) * exp_factor
        out = adj_target + (change + temp) * exp_factor
        # Prevent overshoot past the target.
        if (tgt - cur > 0) == (out > tgt):
            out = tgt
            vel = (out - tgt) / dt
        cur = min(max(out, 0.0), float(max_x))
        eased.append(cur)

    # Final low-pass pass: removes residual velocity steps so the piecewise-
    # linear keyframes read as continuous, fluid motion.
    eased = smooth_values(eased, window=5)

    # Keep keyframes fine enough that linear interpolation tracks the smooth
    # curve without visible faceting.
    def simplify(tol: float) -> List[Tuple[float, int]]:
        keys: List[Tuple[float, int]] = [(0.0, int(round(eased[0])))]
        for i in range(1, len(eased)):
            if abs(eased[i] - keys[-1][1]) >= tol:
                keys.append((times[i], int(round(eased[i]))))
        if keys[-1][0] < times[-1]:
            keys.append((times[-1], int(round(eased[-1]))))
        return keys

    tol = max(1.5, crop_w * 0.006)
    keys = simplify(tol)
    while len(keys) > 90:
        tol *= 1.5
        keys = simplify(tol)

    if keys and keys[0][0] > 0.0:
        keys[0] = (0.0, keys[0][1])
    return keys


def trajectory_has_movement(keys: List[Tuple[float, int]], crop_w: int) -> bool:
    """Whether a trajectory pans enough to be worth a moving crop."""
    if len(keys) < 2:
        return False
    xs = [x for _, x in keys]
    return (max(xs) - min(xs)) >= max(8, crop_w * 0.04)


def build_smooth_pan_expression(keys: List[Tuple[float, int]]) -> str:
    """Piecewise-linear ffmpeg crop-x expression interpolating the keyframes.

    Commas are escaped for use inside a quoted filtergraph expression. The
    result is rounded to an even integer for clean chroma subsampling.
    """
    if not keys:
        return "0"
    if len(keys) == 1:
        return str(int(keys[0][1]))

    expr = str(int(keys[-1][1]))
    for i in range(len(keys) - 2, -1, -1):
        t0, x0 = keys[i]
        t1, x1 = keys[i + 1]
        span = max(1e-3, t1 - t0)
        lerp = f"({int(x0)}+({int(x1) - int(x0)})*(t-{t0:.3f})/{span:.3f})"
        expr = f"if(lt(t\\,{t1:.3f})\\,{lerp}\\,{expr})"
    return f"trunc(({expr})/2)*2"


def build_layout_plan(
    track: List[Tuple[float, Optional[float], float]],
    scene_cuts: List[float],
    duration: float,
) -> List[Dict[str, Any]]:
    """Classify a clip into 'face' shots and 'fit' ones (no real face: a wide shot, a screen).

    Boundaries are debounced and snapped to scene cuts.
    """
    if duration <= 0 or not track:
        return [{"start": 0.0, "end": max(0.0, duration), "kind": "face"}]

    times = [t for t, _, _ in track]
    present = [
        1 if (c is not None and a >= FACE_PRESENCE_MIN_AREA) else 0
        for _, c, a in track
    ]

    # Classify by face-presence RATE over a window: a real talking shot has a
    # face in many frames (even if small/spotty); a content shot has ~none.
    diffs = [times[i] - times[i - 1] for i in range(1, len(times))]
    dt = sorted(diffs)[len(diffs) // 2] if diffs else 0.25
    half = max(1, int(round(FACE_RATE_WINDOW / 2.0 / max(dt, 0.05))))
    smoothed: List[int] = []
    for i in range(len(present)):
        seg = present[max(0, i - half) : min(len(present), i + half + 1)]
        rate = sum(seg) / len(seg)
        smoothed.append(1 if rate >= FACE_PRESENCE_RATE else 0)

    # Build runs of constant layout value.
    runs: List[List[float]] = []
    run_start, run_val = 0.0, smoothed[0]
    for i in range(1, len(times)):
        if smoothed[i] != run_val:
            runs.append([run_start, times[i], run_val])
            run_start, run_val = times[i], smoothed[i]
    runs.append([run_start, duration, run_val])

    def coalesce(rs: List[List[float]]) -> List[List[float]]:
        out = [rs[0][:]]
        for r in rs[1:]:
            if r[2] == out[-1][2]:
                out[-1][1] = r[1]
            else:
                out.append(r[:])
        return out

    # Merge any run shorter than the minimum layout duration (flip + coalesce).
    runs = coalesce(runs)
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for r in runs:
            if r[1] - r[0] < MIN_LAYOUT_SECONDS:
                r[2] = 1 - r[2]
                changed = True
                break
        if changed:
            runs = coalesce(runs)

    # Snap internal boundaries to nearby scene cuts for clean switches.
    cuts = sorted(c for c in (scene_cuts or []) if 0.05 < c < duration - 0.05)
    for i in range(len(runs) - 1):
        boundary = runs[i][1]
        near = [c for c in cuts if abs(c - boundary) <= LAYOUT_SNAP_WINDOW]
        if not near:
            continue
        snapped = min(near, key=lambda c: abs(c - boundary))
        if runs[i][0] + 0.1 < snapped < runs[i + 1][1] - 0.1:
            runs[i][1] = snapped
            runs[i + 1][0] = snapped

    return [
        {"start": r[0], "end": r[1], "kind": "face" if r[2] == 1 else "fit"}
        for r in runs
    ]


def kenburns_zoom_fragment(duration: float, fps: int = OUTPUT_FPS) -> Optional[str]:
    """Slow linear punch-in fragment producing a 1080x1920 [setsar-ed] stream.

    Zooms through a 1.5x supersampled frame so zoompan's integer crop offsets
    stay sub-pixel in the output (no visible stepping). The frame rate is
    normalised to the output fps *before* zoompan and re-declared on it, because
    zoompan re-times its output at its own fps — matching the two keeps the
    video duration identical and the audio in sync.
    """
    if duration < KENBURNS_MIN_SECONDS:
        return None
    z_expr = (
        f"if(isnan(it)\\,1\\,1+{KENBURNS_ZOOM_DELTA}*min(it/{duration:.3f}\\,1))"
    )
    return (
        f"scale={KENBURNS_SUPERSAMPLE_W}:{KENBURNS_SUPERSAMPLE_H}:flags=lanczos,"
        f"fps={fps},"
        f"zoompan=z='{z_expr}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)*0.35'"
        f":d=1:s=1080x1920:fps={fps},{UPSCALE_SHARPEN_FILTER},setsar=1"
    )


# A cut changes the tiny picture by at least this much (0-255), and this many times more than the frames around it.
SCENE_CUT_MIN_JUMP = 10.0
SCENE_CUT_RATIO = 4.0
# A scene this short with no face found keeps the crop of the one before.
SHORT_SCENE_SECONDS = 1.0


def exact_scene_cuts(input_path: Path) -> List[float]:
    """Scene cuts on the exact frame, so a crop never moves a few frames before or after its scene.

    ``analyze_vertical_clip`` looks 3 times a second; this looks at every frame, as a tiny picture, and keeps
    the jumps that stand out from the frames around them (a moving camera changes every frame a little).
    """
    small_w, small_h = 64, 36
    fps = output_fps_for(input_path)
    result = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-nostdin", "-an", "-sn", "-i", str(input_path),
            "-vf", f"fps={fps},scale={small_w}:{small_h}:flags=area", "-pix_fmt", "bgr24", "-f", "rawvideo", "-",
        ],
        capture_output=True, timeout=600,
    )
    size = small_w * small_h * 3
    count = len(result.stdout) // size
    if count < 3:
        return []
    frames = np.frombuffer(result.stdout[: count * size], dtype=np.uint8).reshape(count, size).astype(np.int16)
    jumps = np.array([float(np.abs(frames[i] - frames[i - 1]).mean()) for i in range(1, count)])
    around = max(3, int(round(fps * 0.4)))
    cuts: List[float] = []
    for i, jump in enumerate(jumps):
        near = np.concatenate([jumps[max(0, i - around):i], jumps[i + 1:i + 1 + around]])
        if jump < SCENE_CUT_MIN_JUMP or jump < SCENE_CUT_RATIO * float(np.median(near)) or jump < float(near.max()):
            continue
        # Halfway between the two frames: rounding never leaves the new scene's first frame with the old crop.
        t = (i + 0.5) / fps
        if not cuts or t - cuts[-1] > 0.2:
            cuts.append(t)
    return cuts


def build_fill_pieces(
    track: List[Tuple[float, Optional[float], float]],
    scene_cuts: List[float],
    duration: float,
    width: int,
    crop_w: int,
) -> List[Tuple[float, float, float, float]]:
    """Where the full-height crop sits, scene by scene: linear pieces (start, end, x0, x1).

    A scene with a face follows it; one with only a small figure (a person far away) stays on it; one with
    nobody stays in the middle, or where the crop already was when it is a short one (too few samples to
    tell, and a flash also looks like a cut). The crop only jumps where the picture itself cuts.
    """
    max_x = max(0, width - crop_w)
    edges = [0.0, *(c for c in sorted(scene_cuts) if 0.1 < c < duration - 0.1), duration]
    usual_area = float(np.median([a for _, c, a in track if c is not None] or [0.0]))
    pieces: List[Tuple[float, float, float, float]] = []
    for start, end in zip(edges, edges[1:]):
        # Samples right on a cut may belong to either scene.
        first, last = start + (0.05 if start > 0 else 0.0), end - (0.05 if end < duration else 0.0)
        shot = [entry for entry in track if first <= entry[0] < last]
        faces = [(t, c if c is not None and a >= FACE_PRESENCE_MIN_AREA else None, a) for t, c, a in shot]
        if pieces and end - start < SHORT_SCENE_SECONDS and sum(c is not None for _, c, _ in faces) == 1:
            # Seen only once: something on the wall, unless it is as big as the clip's faces.
            faces = [(t, c if a >= usual_area else None, a) for t, c, a in faces]
            shot = faces
        centres = [c for _, c, _ in faces if c is not None]
        # Leaves and textures give a stray "face" here and there: only a repeated one counts.
        if len(centres) >= max(min(2, len(shot)), FACE_PRESENCE_RATE * len(shot)) and centres:
            keys = build_crop_trajectory(faces, width, crop_w)
            if keys and trajectory_has_movement(keys, crop_w):
                keys = [(min(max(t, start), end), float(x)) for t, x in keys]
                keys[0] = (start, keys[0][1])
                keys.append((end, keys[-1][1]))
                pieces.extend((t0, t1, x0, x1) for (t0, x0), (t1, x1) in zip(keys, keys[1:]) if t1 > t0)
                continue
        else:
            centres = [c for _, c, _ in shot if c is not None]
            steady = len(centres) >= max(3, FACE_PRESENCE_RATE * len(shot))
            if not steady or float(np.percentile(centres, 80) - np.percentile(centres, 20)) > crop_w * 0.4:
                centres = []
        if not centres and pieces and end - start < SHORT_SCENE_SECONDS:
            pieces.append((start, end, pieces[-1][3], pieces[-1][3]))
            continue
        centre = float(np.median(centres)) if centres else width / 2.0
        x = float(clamp_even(int(centre - crop_w / 2.0), 0, max_x))
        pieces.append((start, end, x, x))
    return pieces


def build_diarized_speaker_chain(
    input_path: Path,
    width: int,
    height: int,
    speaker_turns: List[Dict[str, Any]],
    speaker_words: List[Dict[str, Any]],
) -> Optional[str]:
    """Crop chain cutting to whoever the transcript says is talking, or None.

    Each diarized speaker is matched to the face whose mouth moves while they
    talk, which is far steadier than raw motion (an interviewer moving the mic
    is not speaking).
    """
    from .speaker_framing import build_single_speaker_crop_chain, build_speaker_crop_chain

    crop_w, crop_h = compute_vertical_crop_dims(width, height)
    try:
        duration = ffprobe_duration(input_path)
        if not speaker_turns:
            # One voice for the whole clip: frame whoever's lips move.
            return build_single_speaker_crop_chain(
                input_path, width, height, crop_w, crop_h, duration, speaker_words
            )
        return build_speaker_crop_chain(
            input_path, width, height, crop_w, crop_h, duration,
            speaker_turns, speaker_words,
        )
    except Exception as exc:
        logger.warning("Speaker framing failed (%s); tracking dominant face", exc)
        return None


def build_vertical_filter_plan(
    input_path: Path,
    width: int,
    height: int,
    speaker_turns: Optional[List[Dict[str, Any]]] = None,
    speaker_words: Optional[List[Dict[str, Any]]] = None,
    speaker_chain_tried: bool = False,
) -> Tuple[str, str]:
    """Build the 9:16 reframing filter for the default vertical mode.

    Returns (filter, mode): mode 'vf' is a crop chain. The picture always fills
    the frame: a clip with faceless shots, or whose face changes place from one
    scene to the next, is cropped scene by scene (``build_fill_pieces``). The whole picture over a blurred fill is its own
    format ("Fundo borrado"), never mixed into this one.
    With diarized speaker turns, multi-person wide shots cut to whoever is
    talking (see ``speaker_framing``); otherwise the dominant face is tracked.
    ``speaker_chain_tried`` means the caller already ran that speaker analysis
    on this clip and it found nobody to cut to, so it is not decoded again.
    """
    crop_w, crop_h = compute_vertical_crop_dims(width, height)
    duration = ffprobe_duration(input_path)
    fps = output_fps_for(input_path)

    # Narrow/portrait source: no horizontal room to crop — static fit, with a
    # slow punch-in so the frame still breathes.
    if crop_w >= width:
        sx, sy, sw, sh = detect_optimal_crop_region(input_path, 0, min(duration, 12.0))
        tail = kenburns_zoom_fragment(duration, fps) or VERTICAL_SCALE_CHAIN
        return (f"crop={sw}:{sh}:{sx}:{sy},{tail}", "vf")

    # One fast decode pass yields both the face track and the scene cuts.
    try:
        track, scene_cuts = analyze_vertical_clip(input_path)
    except Exception as exc:
        logger.warning("Clip analysis failed (%s); using static crop", exc)
        track, scene_cuts = [], []

    keys = build_crop_trajectory(track, width, crop_w) if track else []
    moving = bool(keys and trajectory_has_movement(keys, crop_w))
    static_x = 0
    if moving:
        x_expr = build_smooth_pan_expression(keys)
        crop_chain = f"crop={crop_w}:{crop_h}:x='{x_expr}':y=0,{VERTICAL_SCALE_CHAIN}"
    else:
        if keys:
            static_x = clamp_even(
                int(np.median([x for _, x in keys])), 0, max(0, width - crop_w)
            )
        else:
            sx, _, _, _ = detect_optimal_crop_region(input_path, 0, min(duration, 12.0))
            static_x = clamp_even(sx, 0, max(0, width - crop_w))
        crop_chain = f"crop={crop_w}:{crop_h}:{static_x}:0,{VERTICAL_SCALE_CHAIN}"

    # Decide the layout over time. All-face clips keep the crop above.
    plan = build_layout_plan(track, scene_cuts, duration)
    fit_intervals = [(s["start"], s["end"]) for s in plan if s["kind"] == "fit"]
    if not fit_intervals and speaker_words and not speaker_chain_tried:
        # All-face clip with diarized speech: cut to whoever is talking on
        # multi-person wide shots (a single voice holds the face that talks,
        # not the biggest one).
        speaker_chain = build_diarized_speaker_chain(
            input_path, width, height, speaker_turns, speaker_words
        )
        if speaker_chain:
            return (speaker_chain, "vf")
    if fit_intervals or moving:
        try:
            scene_cuts = exact_scene_cuts(input_path)
        except Exception as exc:
            logger.warning("Exact scene cuts failed (%s); using the coarse ones", exc)
    if not fit_intervals and not (moving and any(0.1 < cut < duration - 0.1 for cut in scene_cuts)):
        # Static, all-face clip: add the slow Ken Burns punch-in. (The moving
        # tracked crop keeps the plain chain — it already has motion.)
        if not moving:
            zoom = kenburns_zoom_fragment(duration, fps)
            if zoom:
                return (f"crop={crop_w}:{crop_h}:{static_x}:0,{zoom}", "vf")
        return (crop_chain, "vf")

    from .speaker_framing import build_crop_x_expression

    pieces = build_fill_pieces(track, scene_cuts, duration, width, crop_w)
    logger.info(
        "Scene-by-scene vertical crop: %d scene(s), %d shot(s) without a face", len(scene_cuts) + 1, len(fit_intervals)
    )
    return (f"crop={crop_w}:{crop_h}:x='{build_crop_x_expression(pieces)}':y=0,{VERTICAL_SCALE_CHAIN}", "vf")


_CROP_RE = re.compile(r"^crop=(\d+):(\d+):(?:x='([^']+)':y=0|(\d+):(\d+))")
_TIME_RE = re.compile(r"(?:lt|gte)\(t\\,([\d.]+)\)")


def crop_framing(video_filter: str, width: int, height: int, duration: float) -> Optional[Dict[str, Any]]:
    """The crop a filter chain opens with, as fractions of the frame: {"w", "h", "y", "pieces"}.

    Read from the very expression ffmpeg gets, so what the page shows is what is rendered. Its x is
    linear between the times it names: "pieces" are [start, end, x at start, x at end].
    """
    match = _CROP_RE.match(video_filter)
    if not match or width <= 0 or height <= 0 or duration <= 0:
        return None
    crop_w, crop_h, expression, fixed_x, fixed_y = match.groups()
    if expression is None:
        pieces = [(0.0, duration, float(fixed_x), float(fixed_x))]
    else:
        code = compile(expression.replace("\\,", ",").replace("if(", "pick("), "<crop>", "eval")
        functions = {
            "__builtins__": {}, "trunc": int, "isnan": lambda value: 0, "lt": lambda a, b: int(a < b), "gte": lambda a, b: int(a >= b),
            "pick": lambda test, yes, no: yes if test else no,
        }
        times = sorted({0.0, duration, *(t for t in map(float, _TIME_RE.findall(expression)) if 0 < t < duration)})
        pieces = [
            (a, b, float(eval(code, functions, {"t": a})), float(eval(code, functions, {"t": max(a, b - 1e-4)})))
            for a, b in zip(times, times[1:])
        ]
    return {
        "w": round(int(crop_w) / width, 4),
        "h": round(int(crop_h) / height, 4),
        "y": round(int(fixed_y or 0) / height, 4),
        "pieces": [[round(a, 3), round(b, 3), round(x0 / width, 4), round(x1 / width, 4)] for a, b, x0, x1 in pieces],
    }


def render_reframed_clip_ffmpeg(
    input_path: Path,
    output_path: Path,
    output_format: str,
    subtitle_ass_path: Optional[Path] = None,
    fonts_dir: Optional[Path] = None,
    speaker_turns: Optional[List[Dict[str, Any]]] = None,
    speaker_words: Optional[List[Dict[str, Any]]] = None,
    webcam_region: Optional[Dict[str, float]] = None,
    gameplay_regions: Optional[Dict[str, Dict[str, int]]] = None,
    gameplay_checked: bool = False,
    on_framing: Optional[Callable[[Optional[Dict[str, Any]]], None]] = None,
    on_progress: Optional[Callable[[float], None]] = None,
) -> Tuple[bool, int, int]:
    """Render the final framed clip and (optionally) burn subtitles in one pass.

    ``gameplay_checked`` means the caller already looked for the webcam
    (``gameplay_regions``, None when there is none), so it is not detected twice.

    Collapsing reframing + subtitle burn into a single encode avoids a whole
    generation of re-encode loss. The pass uses the high-quality profile, CFR
    output and loudness-normalised audio.

    ``on_framing`` gets the crop right before the encode (``crop_framing``, {"split": boxes} for a
    split screen, None for the other layouts); ``on_progress`` the share encoded (0-1).
    """
    width, height = ffprobe_video_size(input_path)
    has_audio = ffprobe_has_audio(input_path)
    fps = output_fps_for(input_path)
    subs = (
        subtitles_filter_fragment(subtitle_ass_path, fonts_dir)
        if subtitle_ass_path
        else None
    )
    # Two-pass: every clip lands on -14 LUFS, whatever the source level.
    audio_args = build_audio_output_args(
        has_audio, loudnorm_filter=loudnorm_filter_for(input_path) if has_audio else None
    )

    def encode(command: List[str], framing: Optional[Dict[str, Any]] = None) -> subprocess.CompletedProcess:
        if on_framing:
            on_framing(framing)
        if on_progress:
            return run_ffmpeg_with_progress(command, ffprobe_duration(input_path), on_progress)
        return run_ffmpeg_command(command)

    def framing_of(video_filter: str) -> Optional[Dict[str, Any]]:
        if not on_framing:
            return None
        try:
            return crop_framing(video_filter, width, height, ffprobe_duration(input_path))
        except Exception as exc:  # only the page's show depends on it
            logger.debug("Crop path not readable: %s", exc)
            return None

    if output_format == "original":
        out_w, out_h = round_to_even(width), round_to_even(height)
        if not subs:
            if not has_audio:
                shutil.copyfile(input_path, output_path)
                return True, out_w, out_h
            # Picture untouched; only the audio is levelled.
            command = [
                "ffmpeg", "-y", "-i", str(input_path), "-map", "0:v:0", "-map", "0:a:0",
                "-c:v", "copy", *audio_args, "-movflags", "+faststart", str(output_path),
            ]
            return encode(command).returncode == 0, out_w, out_h
        command = [
            "ffmpeg", "-y", "-i", str(input_path),
            "-vf", f"{subs},setsar=1",
            *build_final_video_encode_args(fps=fps),
            *audio_args,
            "-movflags", "+faststart",
            str(output_path),
        ]
        return encode(command).returncode == 0, out_w, out_h

    if output_format == "vertical_blur":
        command = [
            "ffmpeg", "-y", "-i", str(input_path),
            "-filter_complex", build_blur_filter(subs),
            "-map", "[v]", "-map", "0:a?",
            *build_final_video_encode_args(fps=fps),
            *audio_args,
            "-movflags", "+faststart",
            str(output_path),
        ]
        if encode(command).returncode == 0:
            return True, 1080, 1920
        logger.warning("Blurred-background render failed; using default vertical framing")

    if output_format in WEBCAM_OUTPUT_FORMATS:
        regions = gameplay_regions if gameplay_checked else detect_gameplay_plan(input_path, webcam_region)
        if regions:
            layout_filter = (
                build_cam_float_filter(regions, width, height, subs)
                if output_format == "vertical_cam_float"
                else build_gameplay_filter(
                    regions, subs, cam_on_top=output_format == "vertical_gameplay"
                )
            )
            command = [
                "ffmpeg", "-y", "-i", str(input_path),
                "-filter_complex", layout_filter,
                "-map", "[v]", "-map", "0:a?",
                *build_final_video_encode_args(fps=fps),
                *audio_args,
                "-movflags", "+faststart",
                str(output_path),
            ]
            if encode(command).returncode == 0:
                return True, 1080, 1920
            # A broken layout must not cost the clip: render it framed normally.
            logger.warning("Gameplay layout render failed; using default vertical framing")
        else:
            logger.info("No facecam found for gameplay layout; using default vertical framing")

    speaker_chain_tried = False
    if output_format == "vertical_pan" and speaker_words:
        speaker_chain_tried = True
        speaker_chain = build_diarized_speaker_chain(
            input_path, width, height, speaker_turns, speaker_words
        )
        if speaker_chain:
            command = [
                "ffmpeg", "-y", "-i", str(input_path),
                "-vf", f"{speaker_chain},{subs}" if subs else speaker_chain,
                *build_final_video_encode_args(fps=fps),
                *audio_args,
                "-movflags", "+faststart",
                str(output_path),
            ]
            return encode(command, framing_of(speaker_chain)).returncode == 0, 1080, 1920

    # Raw-motion panning only helps when several people take turns; with a
    # single voice it chases whoever moves (an interviewer handling the mic),
    # so those clips fall through to the steady default framing instead.
    single_voice = output_format == "vertical_pan" and speaker_words and not speaker_turns
    plan = (
        detect_speaker_reframe_plan(input_path, output_format)
        if output_format in {"vertical_pan", "vertical_split"} and not single_voice
        else None
    )

    if plan and plan["mode"] == "split":
        left = plan["regions"]["left"]
        right = plan["regions"]["right"]
        vstack_tail = f",{subs}" if subs else ""
        video_filter = (
            f"[0:v]split=2[l][r];"
            f"[l]crop={left['tile_w']}:{left['tile_h']}:{left['tile_x']}:{left['tile_y']},"
            f"scale=1080:960:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[lv];"
            f"[r]crop={right['tile_w']}:{right['tile_h']}:{right['tile_x']}:{right['tile_y']},"
            f"scale=1080:960:flags=lanczos,{UPSCALE_SHARPEN_FILTER},setsar=1[rv];"
            f"[lv][rv]vstack,setsar=1{vstack_tail}[v]"
        )
        command = [
            "ffmpeg", "-y", "-i", str(input_path),
            "-filter_complex", video_filter,
            "-map", "[v]", "-map", "0:a?",
            *build_final_video_encode_args(fps=fps),
            *audio_args,
            "-movflags", "+faststart",
            str(output_path),
        ]
        boxes = [
            {"x": round(r["tile_x"] / width, 4), "y": round(r["tile_y"] / height, 4),
             "w": round(r["tile_w"] / width, 4), "h": round(r["tile_h"] / height, 4)}
            for r in (left, right)
        ]
        return encode(command, {"split": boxes}).returncode == 0, 1080, 1920

    if plan and plan["mode"] == "pan":
        video_filter = (
            f"crop={plan['crop_w']}:{plan['crop_h']}:x='{plan['x_expression']}':y=0,"
            f"{VERTICAL_SCALE_CHAIN}"
        )
        if subs:
            video_filter = f"{video_filter},{subs}"
        command = [
            "ffmpeg", "-y", "-i", str(input_path),
            "-vf", video_filter,
            *build_final_video_encode_args(fps=fps),
            *audio_args,
            "-movflags", "+faststart",
            str(output_path),
        ]
        return encode(command, framing_of(video_filter)).returncode == 0, 1080, 1920

    # Default "vertical": the crop follows the face and always fills the frame.
    video_filter, _ = build_vertical_filter_plan(
        input_path, width, height, speaker_turns, speaker_words,
        speaker_chain_tried=speaker_chain_tried,
    )
    if subs:
        video_filter = f"{video_filter},{subs}"
    command = [
        "ffmpeg", "-y", "-i", str(input_path),
        "-vf", video_filter,
        *build_final_video_encode_args(fps=fps),
        *audio_args,
        "-movflags", "+faststart",
        str(output_path),
    ]
    return encode(command, framing_of(video_filter)).returncode == 0, 1080, 1920
