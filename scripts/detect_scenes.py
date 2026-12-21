#!/usr/bin/env python3
"""
Phase 1: Scene detection, ~600px thumbnail extraction, and master CSV builder
for the Ohlsen Family Memories (8mm Restoration) archive.

Safety rule:
    Source MP4 files in 1440p/ (and _YouTube_Staged/) are strictly read-only.
    All outputs are written into subfolders inside _YouTube_Staged/.

Recommended Python interpreter (already has PySceneDetect 0.7.4 + PyAV + OpenCV):
    C:\\Comfy\\python_embeded\\python.exe

Examples:
    # Step 1: Tune threshold on Reel 01 first (caches stats for instant re-runs)
    C:\\Comfy\\python_embeded\\python.exe scripts\\detect_scenes.py --tune-reel01

    # Re-run Reel 01 preview with a custom threshold (uses cached stats, ~seconds)
    C:\\Comfy\\python_embeded\\python.exe scripts\\detect_scenes.py --tune-reel01 --detector adaptive --threshold 4.0 --min-content-val 20

    # Step 2: Run all 22 reels after approving Reel 01 settings
    C:\\Comfy\\python_embeded\\python.exe scripts\\detect_scenes.py --all --detector adaptive --threshold 3.5 --min-content-val 15
"""

from __future__ import annotations

import argparse
import csv
import html
import os
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np

try:
    from scenedetect import FrameTimecode, SceneManager, open_video
    from scenedetect.detectors import AdaptiveDetector, ContentDetector, HistogramDetector

    HAS_SCENEDETECT = True
except ImportError:
    HAS_SCENEDETECT = False
    FrameTimecode = None  # type: ignore[assignment]
    SceneManager = None  # type: ignore[assignment]
    open_video = None  # type: ignore[assignment]
    AdaptiveDetector = None  # type: ignore[assignment]
    ContentDetector = None  # type: ignore[assignment]
    HistogramDetector = None  # type: ignore[assignment]

CSV_FIELDNAMES = [
    "reel_file",
    "youtube_id",
    "start_time",
    "end_time",
    "thumbnail_path",
    "estimated_year",
    "people",
    "segment_title",
    "keep",
]

ADAPTIVE_PRESETS: list[tuple[float, float]] = [
    (2.5, 15.0),
    (3.0, 15.0),
    (3.0, 20.0),
    (3.5, 15.0),
    (3.5, 20.0),
    (4.0, 20.0),
    (4.5, 20.0),
]
CONTENT_PRESETS: list[float] = [27.0, 35.0, 42.0, 50.0]


def reel_prefix(filename: str) -> str:
    """Extract clean reel label like 'Reel_01' from a filename."""
    match = re.match(r"^(Reel_\d+)", filename, flags=re.IGNORECASE)
    if match:
        return match.group(1)
    return Path(filename).stem


def natural_sort_key(path: Path) -> list[object]:
    """Sort filenames naturally so Reel_02 comes before Reel_10."""
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", path.name)
    ]


def format_hms(seconds: float) -> str:
    """Format seconds as Excel-safe HH:MM:SS."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_hms_filename(seconds: float) -> str:
    """Format seconds as Windows-safe HH-MM-SS."""
    return format_hms(seconds).replace(":", "-")


def open_video_safe(path: Path):
    """Open video with PyAV first, falling back to OpenCV if needed."""
    try:
        return open_video(str(path), backend="pyav")
    except Exception as exc:
        print(f"  [warn] PyAV backend failed ({exc}); falling back to OpenCV...")
        return open_video(str(path), backend="opencv")


def probe_video_info(mp4_path: Path) -> tuple[float, float]:
    """Return (fps, duration_sec) using ffprobe, falling back to PySceneDetect."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=r_frame_rate,duration",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1",
        str(mp4_path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
        fps = 0.0
        stream_dur = 0.0
        format_dur = 0.0
        for line in proc.stdout.splitlines():
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            val = val.strip()
            if not val or val == "N/A":
                continue
            if key == "r_frame_rate" and "/" in val:
                num, den = val.split("/", 1)
                if float(den) != 0:
                    fps = float(num) / float(den)
            elif key == "r_frame_rate":
                fps = float(val)
            elif key == "duration":
                if stream_dur == 0.0:
                    stream_dur = float(val)
                else:
                    format_dur = float(val)
        dur = format_dur if format_dur > 0 else stream_dur
        if fps > 0 and dur > 0:
            return fps, dur
    except Exception as exc:
        print(f"  [warn] ffprobe failed ({exc}); opening video directly.")

    video = open_video_safe(mp4_path)
    fps = float(video.frame_rate)
    dur = float(video.duration.seconds)
    return fps, dur


def merge_short_tail(
    scenes: list[tuple[float, float]], min_scene_len_sec: float
) -> list[tuple[float, float]]:
    """Merge a trailing final scene shorter than min_scene_len_sec into the previous scene."""
    scenes = list(scenes)
    while len(scenes) >= 2 and (scenes[-1][1] - scenes[-1][0]) < min_scene_len_sec:
        scenes[-2] = (scenes[-2][0], scenes[-1][1])
        scenes.pop()
    return scenes


def load_content_scores_from_stats(stats_path: Path) -> tuple[str, list[tuple[int, float]]]:
    """
    Parse PySceneDetect stats CSV and return (metric_col_name, [(frame_num, content_val), ...]).

    Handles the optional leading 'Timecode List:' metadata row written by StatsManager.
    """
    with stats_path.open("r", encoding="utf-8", newline="") as f:
        lines = f.readlines()

    header_idx: int | None = None
    for idx, line in enumerate(lines):
        if "Frame Number" in line:
            header_idx = idx
            break

    if header_idx is None:
        raise ValueError(f"Could not find 'Frame Number' header row in {stats_path}")

    reader = csv.DictReader(lines[header_idx:])
    if not reader.fieldnames:
        raise ValueError(f"Empty header in stats file {stats_path}")

    metric_col: str | None = None
    for col in reader.fieldnames:
        if col and col.strip().startswith("content_val"):
            metric_col = col
            break
    if metric_col is None:
        raise ValueError(
            f"No 'content_val' column found in {stats_path}. Columns: {reader.fieldnames}"
        )

    samples: list[tuple[int, float]] = []
    for row in reader:
        raw_frame = (row.get("Frame Number") or "").strip()
        raw_val = (row.get(metric_col) or "").strip()
        if not raw_frame or not raw_val:
            continue
        try:
            frame_num = int(raw_frame)
            score = float(raw_val)
        except ValueError:
            continue
        samples.append((frame_num, score))

    return metric_col, samples


def _format_timecode_ms(seconds: float) -> str:
    """Format seconds as HH:MM:SS.mmm for stats CSV rows."""
    ms_total = max(0, int(round(seconds * 1000.0)))
    secs_total, ms = divmod(ms_total, 1000)
    hours, rem = divmod(secs_total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


def _detect_scenes_from_scores(
    samples: list[tuple[int, float]],
    fps: float,
    total_duration_sec: float,
    detector_name: str,
    threshold: float,
    min_content_val: float = 15.0,
    window_width: int = 2,
    min_scene_len_sec: float = 10.0,
) -> list[tuple[float, float]]:
    """Run exact AdaptiveDetector or ContentDetector logic over (frame_num, content_val) pairs."""
    if detector_name not in ("adaptive", "content"):
        raise ValueError(f"Score replay only supports 'adaptive' or 'content', got {detector_name!r}")

    min_scene_frames = max(1, int(round(min_scene_len_sec * fps)))
    cuts_frames: list[int] = []

    if detector_name == "adaptive":
        if not samples:
            return [(0.0, total_duration_sec)]
        last_cut_frame: int | None = None
        buffer: list[tuple[int, float]] = []
        required = 1 + (2 * window_width)

        for frame_num, score in samples:
            if last_cut_frame is None:
                last_cut_frame = frame_num
            buffer.append((frame_num, score))
            if len(buffer) < required:
                continue
            if len(buffer) > required:
                buffer = buffer[-required:]
            target_frame, target_score = buffer[window_width]
            avg_window = sum(
                s for i, (_fr, s) in enumerate(buffer) if i != window_width
            ) / (2.0 * window_width)

            if abs(avg_window) < 0.00001:
                adaptive_ratio = 255.0 if target_score >= min_content_val else 0.0
            else:
                adaptive_ratio = min(target_score / avg_window, 255.0)

            if (
                adaptive_ratio >= threshold
                and target_score >= min_content_val
                and (target_frame - last_cut_frame) >= min_scene_frames
            ):
                last_cut_frame = target_frame
                cuts_frames.append(target_frame)
    else:
        last_cut_frame = 0
        for frame_num, score in samples:
            if score >= threshold and (frame_num - last_cut_frame) >= min_scene_frames:
                if frame_num > 0:
                    cuts_frames.append(frame_num)
                last_cut_frame = frame_num

    scenes: list[tuple[float, float]] = []
    start_sec = 0.0
    for cut_frame in cuts_frames:
        cut_sec = cut_frame / fps
        if cut_sec > start_sec and cut_sec < total_duration_sec:
            scenes.append((start_sec, cut_sec))
            start_sec = cut_sec
    scenes.append((start_sec, total_duration_sec))
    return merge_short_tail(scenes, min_scene_len_sec)


def replay_from_stats_csv(
    stats_path: Path,
    fps: float,
    total_duration_sec: float,
    detector_name: str,
    threshold: float,
    min_content_val: float = 15.0,
    window_width: int = 2,
    min_scene_len_sec: float = 10.0,
) -> list[tuple[float, float]]:
    """
    Replay AdaptiveDetector or ContentDetector directly over cached StatsManager CSV
    metrics without re-decoding the video file.
    """
    _col, samples = load_content_scores_from_stats(stats_path)
    return _detect_scenes_from_scores(
        samples=samples,
        fps=fps,
        total_duration_sec=total_duration_sec,
        detector_name=detector_name,
        threshold=threshold,
        min_content_val=min_content_val,
        window_width=window_width,
        min_scene_len_sec=min_scene_len_sec,
    )


def _write_recorded_stats_csv(
    stats_path: Path, recorded: list[tuple[int, str, float]]
) -> None:
    """Save recorded (frame_num, timecode, content_val) metrics for instant replay."""
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    with stats_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Frame Number", "Timecode", "content_val"])
        writer.writerows(recorded)


def _make_recording_detector(
    detector_name: str,
    threshold: float,
    min_scene_frames: int,
    window_width: int,
    min_content_val: float,
    recorded: list[tuple[int, str, float]] | None,
):
    """Build a PySceneDetect detector, optionally recording per-frame content_val scores."""
    if detector_name == "adaptive":
        if recorded is not None:
            class _RecordingAdaptiveDetector(AdaptiveDetector):
                def process_frame(self, timecode, frame_img):
                    cuts = super().process_frame(timecode, frame_img)
                    if self._frame_score is not None:
                        recorded.append(
                            (int(timecode.frame_num), timecode.get_timecode(), float(self._frame_score))
                        )
                    return cuts

            return _RecordingAdaptiveDetector(
                adaptive_threshold=threshold,
                min_scene_len=min_scene_frames,
                window_width=window_width,
                min_content_val=min_content_val,
            )
        return AdaptiveDetector(
            adaptive_threshold=threshold,
            min_scene_len=min_scene_frames,
            window_width=window_width,
            min_content_val=min_content_val,
        )

    if detector_name == "content":
        if recorded is not None:
            class _RecordingContentDetector(ContentDetector):
                def process_frame(self, timecode, frame_img):
                    cuts = super().process_frame(timecode, frame_img)
                    if self._frame_score is not None:
                        recorded.append(
                            (int(timecode.frame_num), timecode.get_timecode(), float(self._frame_score))
                        )
                    return cuts

            return _RecordingContentDetector(
                threshold=threshold,
                min_scene_len=min_scene_frames,
            )
        return ContentDetector(
            threshold=threshold,
            min_scene_len=min_scene_frames,
        )

    if detector_name == "histogram":
        return HistogramDetector(
            threshold=threshold,
            min_scene_len=min_scene_frames,
        )

    raise ValueError(f"Unsupported detector: {detector_name}")


def probe_video_dims(mp4_path: Path) -> tuple[int, int]:
    """Return (width, height) using ffprobe, falling back to opening the video."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "default=noprint_wrappers=1",
        str(mp4_path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
        width = 0
        height = 0
        for line in proc.stdout.splitlines():
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            val = val.strip()
            if key == "width" and val.isdigit():
                width = int(val)
            elif key == "height" and val.isdigit():
                height = int(val)
        if width > 0 and height > 0:
            return width, height
    except Exception as exc:
        print(f"  [warn] ffprobe dims failed ({exc}); opening video directly.")

    video = open_video_safe(mp4_path)
    w, h = video.frame_size
    return int(w), int(h)


def _read_exact(stream, num_bytes: int) -> bytes | None:
    """Read exactly num_bytes from a binary stream, returning None on clean EOF."""
    chunks: list[bytes] = []
    remaining = num_bytes
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            if not chunks:
                return None
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return chunks[0] if len(chunks) == 1 else b"".join(chunks)


def _detect_via_ffmpeg_cuda(
    mp4_path: Path,
    fps: float,
    total_dur: float,
    width: int,
    height: int,
    detector_name: str,
    threshold: float,
    min_content_val: float,
    window_width: int,
    min_scene_len_sec: float,
    frame_skip: int,
    downscale: int,
    stats_path: Path | None,
) -> list[tuple[float, float]] | None:
    """
    Decode and resize video on the NVIDIA GPU via FFmpeg h264_cuvid and pipe raw
    bgr24 frames straight into PySceneDetect's detector.process_frame().
    Returns None if CUDA decoding fails so the caller can fall back to CPU.
    """
    t0 = time.monotonic()
    w = max(2, (width // max(1, downscale)) & ~1)
    h = max(2, (height // max(1, downscale)) & ~1)
    step = max(1, frame_skip + 1)
    frame_bytes = w * h * 3
    min_scene_frames = max(1, int(round(min_scene_len_sec * fps)))

    use_scenedetect = HAS_SCENEDETECT
    if not use_scenedetect and detector_name not in ("adaptive", "content"):
        raise RuntimeError(
            f"PySceneDetect is required for detector '{detector_name}', "
            "but is not installed in this Python environment."
        )

    recorded: list[tuple[int, str, float]] | None = (
        [] if ((stats_path is not None or not use_scenedetect) and detector_name in ("adaptive", "content")) else None
    )
    detector = (
        _make_recording_detector(
            detector_name=detector_name,
            threshold=threshold,
            min_scene_frames=min_scene_frames,
            window_width=window_width,
            min_content_val=min_content_val,
            recorded=recorded,
        )
        if use_scenedetect
        else None
    )
    backend_tag = "cuda+scenedetect" if use_scenedetect else "cuda+cv2"

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-c:v",
        "h264_cuvid",
        "-resize",
        f"{w}x{h}",
        "-i",
        str(mp4_path),
        "-vf",
        f"select=not(mod(n\\,{step}))",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "pipe:1",
    ]
    print(
        f"  [scan:{backend_tag}] {mp4_path.name} | {width}x{height}->{w}x{h} | {fps:.3f} fps | "
        f"{total_dur:.1f}s ({total_dur/60:.2f} min) | step={step} (frame_skip={frame_skip}) | "
        f"detector={detector_name} thresh={threshold}"
    )

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=frame_bytes * 4,
        )
    except OSError as exc:
        print(f"  [warn] Could not launch ffmpeg h264_cuvid ({exc}); falling back to CPU.")
        return None

    assert proc.stdout is not None and proc.stderr is not None
    stderr_lines: list[bytes] = []

    def _drain_stderr() -> None:
        stderr_lines.append(proc.stderr.read())

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    cuts: list[object] = []
    prev_hsv: np.ndarray | None = None
    idx = 0
    total_expected = max(1, int(round((total_dur * fps) / step)))

    try:
        while True:
            buf = _read_exact(proc.stdout, frame_bytes)
            if buf is None:
                break
            frame_img = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 3))
            if use_scenedetect:
                tc = FrameTimecode(idx * step, fps=fps)
                new_cuts = detector.process_frame(tc, frame_img)
                if new_cuts:
                    cuts.extend(new_cuts)
            else:
                orig_frame = idx * step
                hsv = cv2.cvtColor(frame_img, cv2.COLOR_BGR2HSV)
                if prev_hsv is None:
                    score = 0.0
                else:
                    dh = float(cv2.absdiff(hsv[:, :, 0], prev_hsv[:, :, 0]).mean())
                    ds = float(cv2.absdiff(hsv[:, :, 1], prev_hsv[:, :, 1]).mean())
                    dv = float(cv2.absdiff(hsv[:, :, 2], prev_hsv[:, :, 2]).mean())
                    score = (dh + ds + dv) / 3.0
                prev_hsv = hsv
                assert recorded is not None
                recorded.append((orig_frame, _format_timecode_ms(orig_frame / fps), score))
            idx += 1
            if idx % 2000 == 0:
                elapsed = time.monotonic() - t0
                rate = (idx * step) / max(0.001, elapsed)
                pct = min(100.0, 100.0 * idx / total_expected)
                cuts_info = f" | cuts={len(cuts)}" if use_scenedetect else ""
                print(
                    f"    progress: {idx}/{total_expected} samples ({pct:.1f}%) | "
                    f"{rate:.0f} src fps | {elapsed:.1f}s{cuts_info}",
                    flush=True,
                )
    finally:
        proc.stdout.close()
        rc = proc.wait()
        err_thread.join(timeout=5.0)
        proc.stderr.close()

    stderr_text = b"".join(stderr_lines).decode("utf-8", errors="replace").strip()
    if rc != 0 or idx == 0:
        print(
            f"  [warn] ffmpeg h264_cuvid failed (rc={rc}, frames={idx})"
            + (f": {stderr_text}" if stderr_text else "")
            + "; falling back to CPU."
        )
        return None

    if recorded is not None and stats_path is not None:
        _write_recorded_stats_csv(stats_path, recorded)
        print(f"  [stats] Saved {len(recorded)} frame metrics to {stats_path}")

    if use_scenedetect:
        end_frame = max(1, int(round(total_dur * fps)))
        post_cuts = detector.post_process(FrameTimecode(end_frame, fps=fps))
        if post_cuts:
            cuts.extend(post_cuts)
        cut_secs = sorted({float(c.seconds) for c in cuts if 0.0 < float(c.seconds) < total_dur})
        scenes: list[tuple[float, float]] = []
        start_sec = 0.0
        for cut_sec in cut_secs:
            if cut_sec > start_sec:
                scenes.append((start_sec, cut_sec))
                start_sec = cut_sec
        scenes.append((start_sec, total_dur))
        scenes = merge_short_tail(scenes, min_scene_len_sec)
    else:
        assert recorded is not None
        samples = [(fr, sc) for fr, _tc, sc in recorded]
        scenes = _detect_scenes_from_scores(
            samples=samples,
            fps=fps,
            total_duration_sec=total_dur,
            detector_name=detector_name,
            threshold=threshold,
            min_content_val=min_content_val,
            window_width=window_width,
            min_scene_len_sec=min_scene_len_sec,
        )

    elapsed = time.monotonic() - t0
    print(f"  [done:{backend_tag}] {len(scenes)} scene(s) detected in {elapsed:.1f}s ({idx} samples)")
    return scenes


def detect_video_scenes(
    mp4_path: Path,
    detector_name: str = "adaptive",
    threshold: float = 3.5,
    min_content_val: float = 15.0,
    window_width: int = 2,
    min_scene_len_sec: float = 10.0,
    frame_skip: int = 2,
    downscale: int = 4,
    stats_path: Path | None = None,
    recompute_stats: bool = False,
    decoder: str = "cuda",
) -> list[tuple[float, float]]:
    """Detect scene boundaries for a single MP4, using cached stats CSV when available."""
    can_replay = (
        stats_path is not None
        and stats_path.exists()
        and not recompute_stats
        and detector_name in ("adaptive", "content")
    )
    if can_replay and stats_path is not None:
        fps, total_dur = probe_video_info(mp4_path)
        print(f"  [cache] Replaying stats from {stats_path.name} (fps={fps:.3f}, dur={total_dur:.1f}s)")
        return replay_from_stats_csv(
            stats_path=stats_path,
            fps=fps,
            total_duration_sec=total_dur,
            detector_name=detector_name,
            threshold=threshold,
            min_content_val=min_content_val,
            window_width=window_width,
            min_scene_len_sec=min_scene_len_sec,
        )

    if decoder == "cuda":
        fps, total_dur = probe_video_info(mp4_path)
        width, height = probe_video_dims(mp4_path)
        cuda_scenes = _detect_via_ffmpeg_cuda(
            mp4_path=mp4_path,
            fps=fps,
            total_dur=total_dur,
            width=width,
            height=height,
            detector_name=detector_name,
            threshold=threshold,
            min_content_val=min_content_val,
            window_width=window_width,
            min_scene_len_sec=min_scene_len_sec,
            frame_skip=frame_skip,
            downscale=downscale,
            stats_path=stats_path,
        )
        if cuda_scenes is not None:
            return cuda_scenes

    if not HAS_SCENEDETECT:
        raise RuntimeError(
            "PySceneDetect is required for CPU/histogram fallback, "
            "but is not installed in this Python environment."
        )

    t0 = time.monotonic()
    video = open_video_safe(mp4_path)
    fps = float(video.frame_rate)
    total_dur = float(video.duration.seconds)
    min_scene_frames = max(1, int(round(min_scene_len_sec * fps)))

    recorded: list[tuple[int, str, float]] | None = (
        [] if (stats_path is not None and detector_name in ("adaptive", "content")) else None
    )
    scene_manager = SceneManager()
    scene_manager.auto_downscale = False
    scene_manager.downscale = downscale
    detector = _make_recording_detector(
        detector_name=detector_name,
        threshold=threshold,
        min_scene_frames=min_scene_frames,
        window_width=window_width,
        min_content_val=min_content_val,
        recorded=recorded,
    )

    scene_manager.add_detector(detector)
    print(
        f"  [scan] {mp4_path.name} | {fps:.3f} fps | {total_dur:.1f}s ({total_dur/60:.2f} min) | "
        f"detector={detector_name} thresh={threshold} frame_skip={frame_skip} downscale={downscale}"
    )
    scene_manager.detect_scenes(video=video, frame_skip=frame_skip, show_progress=True)

    if recorded is not None and stats_path is not None:
        _write_recorded_stats_csv(stats_path, recorded)
        print(f"  [stats] Saved {len(recorded)} frame metrics to {stats_path}")

    scene_list = scene_manager.get_scene_list(start_in_scene=True)
    scenes = [
        (float(start.seconds), float(end.seconds))
        for start, end in scene_list
    ]
    if not scenes:
        scenes = [(0.0, total_dur)]
    scenes = merge_short_tail(scenes, min_scene_len_sec)
    elapsed = time.monotonic() - t0
    print(f"  [done] {len(scenes)} scene(s) detected in {elapsed:.1f}s")
    return scenes


def extract_thumbnail(
    mp4_path: Path,
    start_sec: float,
    end_sec: float,
    out_path: Path,
    thumb_width: int = 600,
    thumb_offset: float = 2.0,
) -> None:
    """Extract a ~600px wide JPEG thumbnail safely past any splice flash at frame 0."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    duration = max(0.0, end_sec - start_sec)
    capture_sec = start_sec + min(thumb_offset, duration * 0.25)
    if end_sec > 0.2:
        capture_sec = min(capture_sec, max(0.0, end_sec - 0.1))

    def _run_ffmpeg(seek_sec: float) -> None:
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{seek_sec:.3f}",
            "-i",
            str(mp4_path),
            "-frames:v",
            "1",
            "-vf",
            f"scale={thumb_width}:-2",
            "-q:v",
            "3",
            str(out_path),
        ]
        subprocess.run(cmd, check=True)

    try:
        _run_ffmpeg(capture_sec)
    except subprocess.CalledProcessError:
        pass

    if not out_path.exists() or out_path.stat().st_size == 0:
        _run_ffmpeg(max(0.0, start_sec))

    if not out_path.exists() or out_path.stat().st_size == 0:
        raise RuntimeError(f"Failed to extract thumbnail {out_path} from {mp4_path}")


def scene_stats(scenes: list[tuple[float, float]]) -> tuple[int, float, float, float]:
    """Return (count, min_sec, median_sec, max_sec)."""
    if not scenes:
        return (0, 0.0, 0.0, 0.0)
    durs = [max(0.0, e - s) for s, e in scenes]
    return (
        len(durs),
        min(durs),
        statistics.median(durs),
        max(durs),
    )


def build_rows_for_reel(
    mp4_path: Path,
    scenes: list[tuple[float, float]],
    base_dir: Path,
    thumbs_dir: Path,
    thumb_width: int,
    thumb_offset: float,
) -> list[dict[str, str]]:
    """Extract thumbnails for a reel's scenes and return CSV row dicts."""
    prefix = reel_prefix(mp4_path.name)
    rows: list[dict[str, str]] = []
    used_names: dict[str, int] = {}

    for idx, (start_sec, end_sec) in enumerate(scenes, start=1):
        ts_tag = format_hms_filename(start_sec)
        # Guard against rare rounding collisions in filename
        base_name = f"{prefix}_{ts_tag}"
        if base_name in used_names:
            used_names[base_name] += 1
            jpg_name = f"{base_name}_{used_names[base_name]}.jpg"
        else:
            used_names[base_name] = 0
            jpg_name = f"{base_name}.jpg"

        out_jpg = thumbs_dir / jpg_name
        extract_thumbnail(
            mp4_path=mp4_path,
            start_sec=start_sec,
            end_sec=end_sec,
            out_path=out_jpg,
            thumb_width=thumb_width,
            thumb_offset=thumb_offset,
        )
        rel_thumb = out_jpg.relative_to(base_dir).as_posix()
        rows.append(
            {
                "reel_file": mp4_path.name,
                "youtube_id": "",
                "start_time": format_hms(start_sec),
                "end_time": format_hms(end_sec),
                "thumbnail_path": rel_thumb,
                "estimated_year": "",
                "people": "",
                "segment_title": "",
                "keep": "yes",
            }
        )
        if idx % 10 == 0 or idx == len(scenes):
            print(f"  [thumbs] {prefix}: {idx}/{len(scenes)} extracted")
    return rows


def write_csv(rows: Iterable[dict[str, str]], csv_path: Path) -> None:
    """Write rows with exact CSV_FIELDNAMES header."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDNAMES)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_preview_html(
    rows: list[dict[str, str]],
    scenes: list[tuple[float, float]],
    base_dir: Path,
    html_out: Path,
    title: str,
    subtitle: str,
) -> None:
    """Generate a self-contained HTML contact sheet for visually inspecting detected cuts."""
    html_out.parent.mkdir(parents=True, exist_ok=True)
    count, min_s, med_s, max_s = scene_stats(scenes)
    cards: list[str] = []
    for idx, (row, (s_sec, e_sec)) in enumerate(zip(rows, scenes), start=1):
        thumb_abs = base_dir / Path(row["thumbnail_path"])
        rel_src = Path(os.path.relpath(thumb_abs, html_out.parent)).as_posix()
        dur_s = max(0.0, e_sec - s_sec)
        cards.append(
            f"""      <article class="card">
        <img src="{html.escape(rel_src)}" alt="Scene {idx} at {html.escape(row['start_time'])}" loading="lazy">
        <div class="meta">
          <div class="row-top">
            <span class="badge">Scene {idx:02d}</span>
            <span class="dur">{dur_s:.1f}s</span>
          </div>
          <div class="times">{html.escape(row['start_time'])} &rarr; {html.escape(row['end_time'])}</div>
          <div class="file">{html.escape(Path(row['thumbnail_path']).name)}</div>
        </div>
      </article>"""
        )

    doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)}</title>
  <style>
    :root {{
      color-scheme: light dark;
      --bg: #f6f7f9;
      --surface: #ffffff;
      --text: #1b1f24;
      --muted: #59636e;
      --border: #d8dee4;
      --accent: #0969da;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0d1117;
        --surface: #161b22;
        --text: #e6edf3;
        --muted: #8b949e;
        --border: #30363d;
        --accent: #58a6ff;
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 24px;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
    }}
    header {{
      max-width: 1400px;
      margin: 0 auto 20px;
      padding-bottom: 16px;
      border-bottom: 1px solid var(--border);
    }}
    h1 {{ margin: 0 0 6px; font-size: 1.5rem; }}
    .sub {{ color: var(--muted); font-size: 0.95rem; margin: 0 0 12px; }}
    .stats {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      font-size: 0.9rem;
    }}
    .pill {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 4px 12px;
    }}
    .grid {{
      max-width: 1400px;
      margin: 0 auto;
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
      gap: 16px;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }}
    .card img {{
      width: 100%;
      aspect-ratio: 3 / 2;
      object-fit: cover;
      display: block;
      background: #000;
    }}
    .meta {{ padding: 10px 12px; display: flex; flex-direction: column; gap: 4px; }}
    .row-top {{ display: flex; justify-content: space-between; align-items: center; }}
    .badge {{ font-weight: 600; color: var(--accent); font-size: 0.9rem; }}
    .dur {{ font-variant-numeric: tabular-nums; color: var(--muted); font-size: 0.85rem; }}
    .times {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 0.9rem; }}
    .file {{ color: var(--muted); font-size: 0.78rem; word-break: break-all; }}
  </style>
</head>
<body>
  <header>
    <h1>{html.escape(title)}</h1>
    <p class="sub">{html.escape(subtitle)}</p>
    <div class="stats">
      <span class="pill"><strong>{count}</strong> scenes</span>
      <span class="pill">Min: <strong>{min_s:.1f}s</strong></span>
      <span class="pill">Median: <strong>{med_s:.1f}s</strong></span>
      <span class="pill">Max: <strong>{max_s:.1f}s</strong></span>
    </div>
  </header>
  <main class="grid">
{chr(10).join(cards)}
  </main>
</body>
</html>
"""
    html_out.write_text(doc, encoding="utf-8")


def clear_jpgs(directory: Path) -> None:
    """Remove old .jpg files in a test preview directory before regenerating."""
    if not directory.exists():
        return
    for jpg in directory.glob("*.jpg"):
        jpg.unlink()


def run_tune_reel01(args: argparse.Namespace) -> None:
    """Decode Reel 01 once (cached), compare thresholds, and generate visual preview."""
    input_dir: Path = args.input_dir
    base_dir: Path = args.base_dir
    stats_dir: Path = args.stats_dir
    timeline_dir = args.csv_out.parent

    matches = sorted(input_dir.glob("Reel_01*.mp4"), key=natural_sort_key)
    if not matches:
        sys.exit(f"Could not find Reel_01*.mp4 in {input_dir}")
    reel01_path = matches[0]
    stats_path = stats_dir / "Reel_01_stats.csv"

    print(f"=== Reel 01 Threshold Tuning: {reel01_path.name} ===")
    # Ensure cached stats exist by running one live scan if needed
    live_scenes: list[tuple[float, float]] | None = None
    if not stats_path.exists() or args.recompute_stats:
        live_scenes = detect_video_scenes(
            mp4_path=reel01_path,
            detector_name="adaptive",
            threshold=args.threshold if args.threshold is not None else 3.5,
            min_content_val=args.min_content_val if args.min_content_val is not None else 15.0,
            window_width=args.window_width,
            min_scene_len_sec=args.min_scene_len,
            frame_skip=args.frame_skip,
            downscale=args.downscale,
            stats_path=stats_path,
            recompute_stats=True,
            decoder=args.decoder,
        )

    fps, total_dur = probe_video_info(reel01_path)
    results: list[tuple[str, float, float, list[tuple[float, float]]]] = []

    print("\n--- Threshold Comparison (from cached frame metrics) ---")
    print(f"{'Detector':<10} {'Params':<26} {'Scenes':>6} {'Min(s)':>8} {'Med(s)':>8} {'Max(s)':>8}")
    print("-" * 72)

    for thresh, min_cv in ADAPTIVE_PRESETS:
        sc = replay_from_stats_csv(
            stats_path=stats_path,
            fps=fps,
            total_duration_sec=total_dur,
            detector_name="adaptive",
            threshold=thresh,
            min_content_val=min_cv,
            window_width=args.window_width,
            min_scene_len_sec=args.min_scene_len,
        )
        cnt, mn, md, mx = scene_stats(sc)
        params_str = f"thresh={thresh:.1f}, min_cv={min_cv:.0f}"
        print(f"{'adaptive':<10} {params_str:<26} {cnt:>6} {mn:>8.1f} {md:>8.1f} {mx:>8.1f}")
        results.append(("adaptive", thresh, min_cv, sc))

    for thresh in CONTENT_PRESETS:
        sc = replay_from_stats_csv(
            stats_path=stats_path,
            fps=fps,
            total_duration_sec=total_dur,
            detector_name="content",
            threshold=thresh,
            min_scene_len_sec=args.min_scene_len,
        )
        cnt, mn, md, mx = scene_stats(sc)
        params_str = f"thresh={thresh:.1f}"
        print(f"{'content':<10} {params_str:<26} {cnt:>6} {mn:>8.1f} {md:>8.1f} {mx:>8.1f}")
        results.append(("content", thresh, 0.0, sc))

    # Cross-check live vs replay when we just ran the live scan
    if live_scenes is not None:
        check_thresh = args.threshold if args.threshold is not None else 3.5
        check_cv = args.min_content_val if args.min_content_val is not None else 15.0
        replay_check = replay_from_stats_csv(
            stats_path=stats_path,
            fps=fps,
            total_duration_sec=total_dur,
            detector_name="adaptive",
            threshold=check_thresh,
            min_content_val=check_cv,
            window_width=args.window_width,
            min_scene_len_sec=args.min_scene_len,
        )
        print(
            f"\n[verify] Live vs stats replay check (adaptive {check_thresh}/{check_cv}): "
            f"live={len(live_scenes)} scenes, replay={len(replay_check)} scenes"
        )

    # Choose preset for preview generation
    user_specified = (
        args.detector is not None
        or args.threshold is not None
        or args.min_content_val is not None
    )
    if user_specified:
        chosen_det = args.detector or "adaptive"
        chosen_thresh = args.threshold if args.threshold is not None else (3.5 if chosen_det == "adaptive" else 35.0)
        chosen_cv = args.min_content_val if args.min_content_val is not None else 15.0
        chosen_scenes = replay_from_stats_csv(
            stats_path=stats_path,
            fps=fps,
            total_duration_sec=total_dur,
            detector_name=chosen_det,
            threshold=chosen_thresh,
            min_content_val=chosen_cv,
            window_width=args.window_width,
            min_scene_len_sec=args.min_scene_len,
        )
    else:
        chosen_det, chosen_thresh, chosen_cv = "adaptive", 3.5, 15.0
        chosen_scenes = replay_from_stats_csv(
            stats_path=stats_path,
            fps=fps,
            total_duration_sec=total_dur,
            detector_name=chosen_det,
            threshold=chosen_thresh,
            min_content_val=chosen_cv,
            window_width=args.window_width,
            min_scene_len_sec=args.min_scene_len,
        )
        if len(chosen_scenes) > 60 or len(chosen_scenes) < 5:
            adaptive_only = [r for r in results if r[0] == "adaptive"]
            in_range = [r for r in adaptive_only if 12 <= len(r[3]) <= 45]
            pool = in_range if in_range else adaptive_only
            chosen_det, chosen_thresh, chosen_cv, chosen_scenes = min(
                pool, key=lambda r: abs(len(r[3]) - 28)
            )
            print(
                f"\n[auto] Default adaptive 3.5/15 gave extreme count; auto-selected "
                f"{chosen_det} thresh={chosen_thresh} min_cv={chosen_cv} ({len(chosen_scenes)} scenes)."
            )

    param_summary = (
        f"detector={chosen_det}, threshold={chosen_thresh}, min_content_val={chosen_cv}, "
        f"window_width={args.window_width}, min_scene_len={args.min_scene_len}s"
        if chosen_det == "adaptive"
        else f"detector={chosen_det}, threshold={chosen_thresh}, min_scene_len={args.min_scene_len}s"
    )
    print(f"\n=== Generating Reel 01 preview: {param_summary} ({len(chosen_scenes)} scenes) ===")

    test_thumbs_dir = args.thumbnails_dir / "reel01_test"
    clear_jpgs(test_thumbs_dir)
    rows = build_rows_for_reel(
        mp4_path=reel01_path,
        scenes=chosen_scenes,
        base_dir=base_dir,
        thumbs_dir=test_thumbs_dir,
        thumb_width=args.thumb_width,
        thumb_offset=args.thumb_offset,
    )

    tuning_csv = timeline_dir / "reel01_tuning.csv"
    write_csv(rows, tuning_csv)
    preview_html = timeline_dir / "reel01_preview.html"
    write_preview_html(
        rows=rows,
        scenes=chosen_scenes,
        base_dir=base_dir,
        html_out=preview_html,
        title=f"Reel 01 Scene Detection Preview ({reel01_path.name})",
        subtitle=param_summary,
    )
    print(f"[ok] Tuning CSV:   {tuning_csv}")
    print(f"[ok] Preview HTML: {preview_html}")
    print(f"[ok] Thumbnails:   {test_thumbs_dir}")


def run_only_reel(args: argparse.Namespace) -> None:
    """Run scene detection on a single matching reel into preview/tuning outputs."""
    matches = sorted(args.input_dir.glob(f"{args.only}*.mp4"), key=natural_sort_key)
    if not matches:
        sys.exit(f"No MP4 matching '{args.only}*.mp4' found in {args.input_dir}")
    mp4_path = matches[0]
    prefix = reel_prefix(mp4_path.name)
    stats_path = args.stats_dir / f"{prefix}_stats.csv"

    det = args.detector or "adaptive"
    thresh = args.threshold if args.threshold is not None else (3.5 if det == "adaptive" else 35.0)
    min_cv = args.min_content_val if args.min_content_val is not None else 15.0

    scenes = detect_video_scenes(
        mp4_path=mp4_path,
        detector_name=det,
        threshold=thresh,
        min_content_val=min_cv,
        window_width=args.window_width,
        min_scene_len_sec=args.min_scene_len,
        frame_skip=args.frame_skip,
        downscale=args.downscale,
        stats_path=stats_path,
        recompute_stats=args.recompute_stats,
        decoder=args.decoder,
    )

    test_dir_name = "reel01_test" if prefix.lower() == "reel_01" else f"{prefix.lower()}_test"
    test_thumbs_dir = args.thumbnails_dir / test_dir_name
    clear_jpgs(test_thumbs_dir)
    rows = build_rows_for_reel(
        mp4_path=mp4_path,
        scenes=scenes,
        base_dir=args.base_dir,
        thumbs_dir=test_thumbs_dir,
        thumb_width=args.thumb_width,
        thumb_offset=args.thumb_offset,
    )
    timeline_dir = args.csv_out.parent
    out_csv = timeline_dir / f"{prefix.lower()}_tuning.csv"
    write_csv(rows, out_csv)
    preview_html = timeline_dir / f"{prefix.lower()}_preview.html"
    write_preview_html(
        rows=rows,
        scenes=scenes,
        base_dir=args.base_dir,
        html_out=preview_html,
        title=f"{prefix} Scene Detection Preview ({mp4_path.name})",
        subtitle=f"detector={det}, threshold={thresh}, min_content_val={min_cv}, min_scene_len={args.min_scene_len}s",
    )
    print(f"[ok] Tuning CSV:   {out_csv}")
    print(f"[ok] Preview HTML: {preview_html}")
    print(f"[ok] Thumbnails:   {test_thumbs_dir}")


def run_all_reels(args: argparse.Namespace) -> None:
    """Run scene detection across all MP4s in 1440p/ and write master_timeline.csv."""
    csv_out: Path = args.csv_out
    if csv_out.exists() and not args.overwrite:
        sys.exit(
            f"Refusing to overwrite existing {csv_out}.\n"
            f"Pass --overwrite to save a timestamped backup and regenerate."
        )
    if csv_out.exists() and args.overwrite:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = csv_out.with_name(f"{csv_out.stem}.backup_{stamp}{csv_out.suffix}")
        shutil.copy2(csv_out, backup)
        print(f"[backup] Saved existing CSV to {backup}")

    mp4s = sorted(args.input_dir.glob("*.mp4"), key=natural_sort_key)
    if not mp4s:
        sys.exit(f"No MP4 files found in {args.input_dir}")

    det = args.detector or "adaptive"
    thresh = args.threshold if args.threshold is not None else (3.5 if det == "adaptive" else 35.0)
    min_cv = args.min_content_val if args.min_content_val is not None else 15.0

    print(
        f"=== Full Batch: {len(mp4s)} reels | detector={det} threshold={thresh} "
        f"min_content_val={min_cv} min_scene_len={args.min_scene_len}s ==="
    )
    all_rows: list[dict[str, str]] = []
    t_start = time.monotonic()

    for idx, mp4_path in enumerate(mp4s, start=1):
        prefix = reel_prefix(mp4_path.name)
        print(f"\n[{idx}/{len(mp4s)}] {mp4_path.name}")
        stats_path = args.stats_dir / f"{prefix}_stats.csv"
        scenes = detect_video_scenes(
            mp4_path=mp4_path,
            detector_name=det,
            threshold=thresh,
            min_content_val=min_cv,
            window_width=args.window_width,
            min_scene_len_sec=args.min_scene_len,
            frame_skip=args.frame_skip,
            downscale=args.downscale,
            stats_path=stats_path,
            recompute_stats=args.recompute_stats,
            decoder=args.decoder,
        )
        rows = build_rows_for_reel(
            mp4_path=mp4_path,
            scenes=scenes,
            base_dir=args.base_dir,
            thumbs_dir=args.thumbnails_dir,
            thumb_width=args.thumb_width,
            thumb_offset=args.thumb_offset,
        )
        all_rows.extend(rows)

    write_csv(all_rows, csv_out)
    elapsed = time.monotonic() - t_start
    print(f"\n[done] {len(all_rows)} total scene(s) across {len(mp4s)} reel(s) in {elapsed/60:.1f} min.")
    print(f"[ok] Master CSV: {csv_out}")
    print(f"[ok] Thumbnails: {args.thumbnails_dir}")


def parse_args() -> argparse.Namespace:
    default_base = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Ohlsen Family Memories — PySceneDetect scene cutter & thumbnail builder."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--tune-reel01",
        action="store_true",
        help="Scan Reel 01 once (cached), compare thresholds, and build reel01_preview.html.",
    )
    mode.add_argument(
        "--only",
        type=str,
        metavar="PREFIX",
        help="Run a single reel matching PREFIX*.mp4 (e.g. --only Reel_01).",
    )
    mode.add_argument(
        "--all",
        action="store_true",
        help="Run across all 22 MP4s in 1440p/ and write timeline/master_timeline.csv.",
    )

    parser.add_argument("--base-dir", type=Path, default=default_base)
    parser.add_argument("--input-dir", type=Path, default=None)
    parser.add_argument("--thumbnails-dir", type=Path, default=None)
    parser.add_argument("--csv-out", type=Path, default=None)
    parser.add_argument("--stats-dir", type=Path, default=None)

    parser.add_argument(
        "--detector",
        choices=["adaptive", "content", "histogram"],
        default=None,
        help="PySceneDetect detector (default: adaptive).",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=None,
        help="Detector threshold (default: 3.5 for adaptive, 35.0 for content).",
    )
    parser.add_argument(
        "--min-content-val",
        type=float,
        default=None,
        help="Minimum content delta for AdaptiveDetector (default: 15.0).",
    )
    parser.add_argument(
        "--window-width",
        type=int,
        default=2,
        help="Rolling window width for AdaptiveDetector (default: 2).",
    )
    parser.add_argument(
        "--min-scene-len",
        type=float,
        default=10.0,
        help="Minimum scene duration in seconds (default: 10.0).",
    )
    parser.add_argument(
        "--frame-skip",
        type=int,
        default=2,
        help="Frames to skip between analyses (default: 2 => ~20 fps for 59.94 fps video).",
    )
    parser.add_argument(
        "--downscale",
        type=int,
        default=4,
        help="Downscale factor for analysis frames (default: 4 => 540x360).",
    )
    parser.add_argument(
        "--thumb-width",
        type=int,
        default=600,
        help="JPEG thumbnail width in pixels (default: 600).",
    )
    parser.add_argument(
        "--thumb-offset",
        type=float,
        default=2.0,
        help="Seconds past scene start to grab thumbnail (default: 2.0, capped at 25%% of scene).",
    )
    parser.add_argument(
        "--decoder",
        choices=["cuda", "cpu"],
        default="cuda",
        help="Video decoder backend for scene analysis (default: cuda via FFmpeg h264_cuvid).",
    )
    parser.add_argument(
        "--recompute-stats",
        action="store_true",
        help="Ignore cached stats CSV and re-decode video.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow overwriting existing master_timeline.csv (creates timestamped backup first).",
    )

    args = parser.parse_args()
    args.base_dir = args.base_dir.resolve()
    args.input_dir = (args.input_dir or (args.base_dir / "1440p")).resolve()
    args.thumbnails_dir = (args.thumbnails_dir or (args.base_dir / "thumbnails")).resolve()
    args.csv_out = (args.csv_out or (args.base_dir / "timeline" / "master_timeline.csv")).resolve()
    args.stats_dir = (args.stats_dir or (args.base_dir / "timeline" / "stats")).resolve()
    return args


def main() -> None:
    args = parse_args()
    if not args.input_dir.exists():
        sys.exit(f"Input folder not found: {args.input_dir}")

    if args.tune_reel01:
        run_tune_reel01(args)
    elif args.only:
        run_only_reel(args)
    elif args.all:
        run_all_reels(args)


if __name__ == "__main__":
    main()
