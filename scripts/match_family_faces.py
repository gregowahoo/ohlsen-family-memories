#!/usr/bin/env python3
"""
Match faces in the 22 restored 8mm reels against your existing labeled
FamilyCast + FamilyCast_v2 reference libraries (strictly read-only) and fill
the `people` column of timeline/master_timeline.csv.

Safety rules:
    - Never modifies, moves, or deletes any MP4, FamilyCast, FamilyCast_v2,
      or H:\\ComfyModels file.
    - Uses local H:\\ComfyModels\\insightface\\models\\buffalo_l (zero downloads).
    - Skips Unknown* clusters, discarded clusters, flagged_fix faces, AI_DRIFT
      faces, and repair_queue.json exclusions.
    - Saves a timestamped backup CSV before modifying master_timeline.csv.
    - By default ONLY fills blank `people` cells (never overwrites manual edits
      unless --force is passed).
    - Caches raw per-frame face detections + top similarity scores into
      timeline/face_detections_cache.json so thresholds can be re-tuned in
      seconds without re-scanning videos.

Usage:
    # Run full match across all 22 reels and rebuild review_editor.html:
    python scripts\\match_family_faces.py

    # Instant threshold re-tuning from cached detections (no video re-scan):
    python scripts\\match_family_faces.py --reapply-only --threshold 0.44 --strong-threshold 0.54
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import warnings
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

warnings.filterwarnings("ignore", category=FutureWarning)

from insightface.model_zoo import get_model
from insightface.utils import face_align

DEFAULT_FAMILYCAST = Path(r"C:\Comfy\ComfyUI\output\FamilyCast")
DEFAULT_FAMILYCAST_V2 = Path(r"C:\Comfy\ComfyUI\output\FamilyCast_v2")
DEFAULT_MODEL_DIR = Path(r"H:\ComfyModels\insightface\models\buffalo_l")


def hms_to_sec(ts: str) -> float:
    parts = [float(p) for p in ts.strip().split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def normalize_vec(v: np.ndarray) -> np.ndarray:
    arr = np.asarray(v, dtype=np.float32).flatten()
    norm = float(np.linalg.norm(arr))
    if norm < 1e-8:
        return arr
    return arr / norm


def reel_prefix(name: str) -> str:
    m = re.match(r"^(Reel_\d+)", name, flags=re.IGNORECASE)
    return m.group(1) if m else Path(name).stem


def probe_video_meta(mp4_path: Path) -> tuple[float, float, int, int]:
    """Return (fps, duration_sec, width, height) via ffprobe."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=r_frame_rate,width,height,duration",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1",
        str(mp4_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    fps = 59.94
    width = 2160
    height = 1440
    dur = 0.0
    for line in proc.stdout.splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if not v or v == "N/A":
            continue
        if k == "r_frame_rate":
            if "/" in v:
                n, d = v.split("/", 1)
                if float(d) != 0:
                    fps = float(n) / float(d)
            else:
                fps = float(v)
        elif k == "width":
            width = int(v)
        elif k == "height":
            height = int(v)
        elif k == "duration":
            dur = max(dur, float(v))
    return fps, dur, width, height


def _read_exact(stream, num_bytes: int) -> bytes | None:
    chunks: list[bytes] = []
    remaining = num_bytes
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return chunks[0] if len(chunks) == 1 else b"".join(chunks)


def load_models(model_dir: Path):
    """Load InsightFace det_10g and w600k_r50 directly from local model folder."""
    det_path = model_dir / "det_10g.onnx"
    rec_path = model_dir / "w600k_r50.onnx"
    if not det_path.exists() or not rec_path.exists():
        sys.exit(f"Missing buffalo_l ONNX files in {model_dir}")

    providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    det = get_model(str(det_path), providers=providers)
    det.prepare(ctx_id=0, input_size=(640, 640))
    rec = get_model(str(rec_path), providers=providers)
    rec.prepare(ctx_id=0)
    print(f"[model] det_10g providers={det.session.get_providers()} | rec={rec.session.get_providers()}")
    return det, rec


def load_repair_exclusions(fc2_dir: Path) -> list[tuple[str, float]]:
    rq = fc2_dir / "repair_queue.json"
    if not rq.exists():
        return []
    try:
        items = json.loads(rq.read_text(encoding="utf-8"))
        out = []
        for it in items:
            person = str(it.get("person_name") or "").strip().lower()
            t = float(it.get("time_sec", -999.0))
            if person and t >= 0:
                out.append((person, t))
        return out
    except Exception:
        return []


def build_gallery(
    fc_dir: Path,
    fc2_dir: Path,
    det,
    rec,
) -> dict[str, dict[str, object]]:
    """
    Build clean L2-normalized embedding gallery per named family member from
    FamilyCast (embeddings.npz + cast_db.json) and FamilyCast_v2 (*.png).
    Returns {person_name: {"embs": np.ndarray (N, 512), "era": str, "sources": dict}}.
    """
    cast_db = json.loads((fc_dir / "cast_db.json").read_text(encoding="utf-8"))
    idx_db = json.loads((fc_dir / "family_cast_index.json").read_text(encoding="utf-8"))
    z = np.load(fc_dir / "embeddings.npz")
    exclusions = load_repair_exclusions(fc2_dir)

    clusters = cast_db.get("clusters", {})
    faces_by_cid: dict[str, list[dict]] = defaultdict(list)
    for f in cast_db.get("faces", []):
        cid = f.get("cluster_id")
        if cid:
            faces_by_cid[cid].append(f)

    # Map clean named people -> list of cluster_ids (skip Unknown* & discarded)
    people_cids: dict[str, list[str]] = defaultdict(list)
    people_era: dict[str, str] = {}
    for cid, meta in clusters.items():
        if meta.get("discarded"):
            continue
        name = str(meta.get("name") or "").strip()
        if not name or name.lower().startswith("unknown"):
            continue
        people_cids[name].append(cid)
        era = str(meta.get("era") or "").strip()
        if era and name not in people_era:
            people_era[name] = era

    # Also ensure anything named in family_cast_index is included
    for _key, info in idx_db.get("people", {}).items():
        name = str(info.get("name") or "").strip()
        cid = info.get("cluster_id")
        if not name or name.lower().startswith("unknown") or not cid:
            continue
        if cid not in people_cids[name]:
            people_cids[name].append(cid)
        era = str(info.get("era") or "").strip()
        if era and name not in people_era:
            people_era[name] = era

    gallery: dict[str, dict[str, object]] = {}
    print("\n=== Building Family Reference Gallery (read-only) ===")
    for name in sorted(people_cids.keys()):
        cids = people_cids[name]
        all_faces = [f for cid in cids for f in faces_by_cid.get(cid, []) if f.get("id") in z.files]
        # Filter out flagged_fix and AI_DRIFT
        clean_faces = [
            f for f in all_faces
            if not f.get("flagged_fix") and f.get("drift_status") == "CLEAN"
        ]
        if len(clean_faces) >= 2:
            chosen = clean_faces
            tier = "CLEAN"
        else:
            mild_faces = [
                f for f in all_faces
                if not f.get("flagged_fix") and f.get("drift_status") in ("CLEAN", "MILD_DRIFT")
            ]
            if mild_faces:
                chosen = mild_faces
                tier = "CLEAN+MILD"
            else:
                chosen = [f for f in all_faces if not f.get("flagged_fix")]
                tier = "LOW_REF"

        embs = [normalize_vec(z[f["id"]]) for f in chosen]
        fc_count = len(embs)
        v2_added = 0
        v2_skipped = 0

        # Augment from FamilyCast_v2/<name>/*.png if present
        v2_person_dir = fc2_dir / name
        if v2_person_dir.is_dir():
            for png in sorted(v2_person_dir.glob("*.png")):
                # Check repair_queue exclusion if sidecar json matches
                meta_json = png.with_suffix(".json")
                if meta_json.exists():
                    try:
                        jmeta = json.loads(meta_json.read_text(encoding="utf-8"))
                        t_sec = float(jmeta.get("time_sec", -999.0))
                        if any(p == name.lower() and abs(t_sec - rt) < 1.0 for p, rt in exclusions):
                            v2_skipped += 1
                            continue
                    except Exception:
                        pass
                img = cv2.imread(str(png))
                if img is None:
                    v2_skipped += 1
                    continue
                bboxes, kpss = det.detect(img, max_num=3)
                if bboxes is None or len(bboxes) == 0 or kpss is None:
                    v2_skipped += 1
                    continue
                # Pick largest detected face
                areas = (bboxes[:, 2] - bboxes[:, 0]) * (bboxes[:, 3] - bboxes[:, 1])
                best_i = int(np.argmax(areas))
                aligned = face_align.norm_crop(img, landmark=kpss[best_i])
                emb = normalize_vec(rec.get_feat(aligned))
                # Sanity check against existing FamilyCast embeddings (avoid bad masks/mismatches)
                if fc_count > 0:
                    existing_mat = np.stack(embs[:fc_count], axis=0)
                    max_sim = float(np.max(existing_mat @ emb))
                    if max_sim < 0.35:
                        v2_skipped += 1
                        continue
                embs.append(emb)
                v2_added += 1

        if not embs:
            print(f"  [skip] {name:<18} (no usable reference embeddings)")
            continue

        mat = np.stack(embs, axis=0).astype(np.float32)
        gallery[name] = {
            "embs": mat,
            "era": people_era.get(name, ""),
            "fc_count": fc_count,
            "v2_added": v2_added,
            "tier": tier,
        }
        v2_note = f", +{v2_added} v2" if v2_added else ""
        if v2_skipped:
            v2_note += f" ({v2_skipped} v2 skipped)"
        print(
            f"  {name:<18} refs={len(embs):>2} ({fc_count} {tier}{v2_note})  "
            f"era={people_era.get(name, '-')}"
        )

    print(f"[gallery] Ready with {len(gallery)} named family members.\n")
    return gallery


def score_embedding_against_gallery(
    emb: np.ndarray,
    gallery: dict[str, dict[str, object]],
    top_k: int = 3,
) -> list[tuple[str, float, float]]:
    """
    Score a normalized 512-D face embedding against every person in the gallery.
    Returns sorted list of (person_name, topk_mean_sim, max_sim), highest topk first.
    """
    scored: list[tuple[str, float, float]] = []
    for name, info in gallery.items():
        mat: np.ndarray = info["embs"]  # type: ignore[assignment]
        sims = mat @ emb
        max_sim = float(np.max(sims))
        k = min(top_k, sims.shape[0])
        if k == 1:
            topk_mean = max_sim
        else:
            top_vals = np.partition(sims, -k)[-k:]
            topk_mean = float(np.mean(top_vals))
        # Blend top-k stability with best match so single-angle refs still work nicely
        scored.append((name, topk_mean, max_sim))
    scored.sort(key=lambda x: (x[1], x[2]), reverse=True)
    return scored


def scan_reels_and_cache(
    base_dir: Path,
    rows: list[dict[str, str]],
    gallery: dict[str, dict[str, object]],
    det,
    rec,
    sample_sec: float,
    min_det_score: float,
    min_face_px: int,
    resize_w: int,
    cache_path: Path,
) -> dict[str, list[dict]]:
    """
    Stream each 1440p MP4 via FFmpeg h264_cuvid at ~1 frame per `sample_sec`,
    detect/embed faces with InsightFace buffalo_l, and cache raw top candidates.
    """
    scenes_by_reel: dict[str, list[dict]] = defaultdict(list)
    for idx, r in enumerate(rows):
        scenes_by_reel[r["reel_file"]].append(
            {
                "row_idx": idx,
                "start_sec": hms_to_sec(r["start_time"]),
                "end_sec": hms_to_sec(r["end_time"]),
                "start_time": r["start_time"],
                "end_time": r["end_time"],
            }
        )

    reel_names = sorted(scenes_by_reel.keys())
    cache: dict[str, list[dict]] = {}
    t_all = time.monotonic()
    total_frames = 0
    total_faces = 0

    for r_idx, reel_name in enumerate(reel_names, start=1):
        mp4_path = base_dir / "1440p" / reel_name
        if not mp4_path.exists():
            print(f"  [warn] Missing MP4: {mp4_path}")
            continue
        fps, dur, width, height = probe_video_meta(mp4_path)
        step = max(1, int(round(fps * sample_sec)))
        w = max(2, resize_w & ~1)
        h = max(2, int(round(height * (w / width))) & ~1)
        frame_bytes = w * h * 3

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
        t0 = time.monotonic()
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=frame_bytes * 4,
        )
        assert proc.stdout is not None and proc.stderr is not None
        stderr_buf: list[bytes] = []

        def _drain() -> None:
            stderr_buf.append(proc.stderr.read())

        th = threading.Thread(target=_drain, daemon=True)
        th.start()

        reel_dets: list[dict] = []
        f_idx = 0
        f_faces = 0
        try:
            while True:
                buf = _read_exact(proc.stdout, frame_bytes)
                if buf is None:
                    break
                frame_img = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 3))
                t_sec = (f_idx * step) / fps
                f_idx += 1

                bboxes, kpss = det.detect(frame_img, max_num=12)
                if bboxes is None or len(bboxes) == 0 or kpss is None:
                    continue
                for b, lmk in zip(bboxes, kpss):
                    score = float(b[4])
                    fw = float(b[2] - b[0])
                    fh = float(b[3] - b[1])
                    face_px = min(fw, fh)
                    if score < min_det_score or face_px < min_face_px:
                        continue
                    aligned = face_align.norm_crop(frame_img, landmark=lmk)
                    emb = normalize_vec(rec.get_feat(aligned))
                    cands = score_embedding_against_gallery(emb, gallery, top_k=3)
                    top3 = [
                        {"name": n, "topk": round(tk, 4), "max": round(mx, 4)}
                        for n, tk, mx in cands[:3]
                    ]
                    reel_dets.append(
                        {
                            "t": round(t_sec, 2),
                            "det": round(score, 3),
                            "px": int(round(face_px)),
                            "top3": top3,
                        }
                    )
                    f_faces += 1
        finally:
            proc.stdout.close()
            rc = proc.wait()
            th.join(timeout=5.0)
            proc.stderr.close()

        err = b"".join(stderr_buf).decode("utf-8", errors="replace").strip()
        if rc != 0:
            print(f"  [warn] ffmpeg exited rc={rc} on {reel_name}: {err}")

        cache[reel_name] = reel_dets
        total_frames += f_idx
        total_faces += f_faces
        print(
            f"[{r_idx:02d}/{len(reel_names):02d}] {reel_prefix(reel_name):<7} "
            f"{f_idx:>4} frames | {f_faces:>4} faces | {time.monotonic() - t0:5.1f}s"
        )

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, indent=None), encoding="utf-8")
    print(
        f"\n[cache] Saved {total_faces} face detections across {total_frames} frames "
        f"({time.monotonic() - t_all:.1f}s) -> {cache_path}"
    )
    return cache


def aggregate_matches(
    rows: list[dict[str, str]],
    cache: dict[str, list[dict]],
    threshold: float,
    strong_threshold: float,
    margin: float,
    min_hits: int,
    low_ref_people: set[str],
    low_ref_bonus: float = 0.06,
) -> tuple[list[dict], dict[str, int]]:
    """
    Aggregate per-frame face detections into per-scene matched people lists.
    Uses top-k mean similarity with a margin guard against ambiguous matches.
    """
    scene_results: list[dict] = []
    person_scene_counts: dict[str, int] = defaultdict(int)

    for idx, r in enumerate(rows):
        reel_name = r["reel_file"]
        s_sec = hms_to_sec(r["start_time"])
        e_sec = hms_to_sec(r["end_time"])
        dets = [d for d in cache.get(reel_name, []) if s_sec <= d["t"] < e_sec]

        # Track per-person unique frame timestamps + peak score
        hits_by_person: dict[str, set[float]] = defaultdict(set)
        peak_by_person: dict[str, float] = defaultdict(float)

        for d in dets:
            top3 = d.get("top3") or []
            if not top3:
                continue
            best = top3[0]
            runner_up = top3[1] if len(top3) > 1 else {"topk": 0.0, "max": 0.0}
            name = best["name"]
            score = float(best["topk"])
            runner_score = float(runner_up["topk"])
            req_thresh = threshold + (low_ref_bonus if name in low_ref_people else 0.0)

            if score >= req_thresh and (score - runner_score) >= margin:
                hits_by_person[name].add(d["t"])
                peak_by_person[name] = max(peak_by_person[name], score)

        accepted: list[tuple[str, int, float]] = []
        for name, frame_ts in hits_by_person.items():
            n_hits = len(frame_ts)
            peak = peak_by_person[name]
            req_strong = strong_threshold + (low_ref_bonus if name in low_ref_people else 0.0)
            if n_hits >= min_hits or peak >= req_strong:
                accepted.append((name, n_hits, peak))

        # Order by number of matched frames desc, then peak score desc
        accepted.sort(key=lambda x: (x[1], x[2]), reverse=True)
        for name, _nh, _pk in accepted:
            person_scene_counts[name] += 1

        scene_results.append(
            {
                "row_idx": idx,
                "reel_file": reel_name,
                "start_time": r["start_time"],
                "end_time": r["end_time"],
                "faces_seen": len(dets),
                "matched": [
                    {"name": n, "hits": nh, "peak_score": round(pk, 3)}
                    for n, nh, pk in accepted
                ],
            }
        )

    return scene_results, dict(sorted(person_scene_counts.items(), key=lambda x: -x[1]))


def write_csv_atomic(csv_path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    tmp = csv_path.with_suffix(csv_path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, csv_path)


def parse_args() -> argparse.Namespace:
    default_base = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Match Ohlsen Family Memories faces against FamilyCast + FamilyCast_v2."
    )
    parser.add_argument("--base-dir", type=Path, default=default_base)
    parser.add_argument("--csv", type=Path, default=None)
    parser.add_argument("--familycast-dir", type=Path, default=DEFAULT_FAMILYCAST)
    parser.add_argument("--familycast-v2-dir", type=Path, default=DEFAULT_FAMILYCAST_V2)
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--cache", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--sample-sec", type=float, default=2.0, help="Sample 1 frame every N seconds (default: 2.0).")
    parser.add_argument("--resize-w", type=int, default=1080, help="GPU decode width for face detection (default: 1080).")
    parser.add_argument("--min-det-score", type=float, default=0.55, help="Minimum face detection confidence (default: 0.55).")
    parser.add_argument("--min-face-px", type=int, default=44, help="Ignore faces smaller than N px (default: 44).")
    parser.add_argument("--threshold", type=float, default=0.40, help="Top-3 mean cosine similarity threshold (default: 0.40).")
    parser.add_argument("--strong-threshold", type=float, default=0.50, help="Single-frame override threshold (default: 0.50).")
    parser.add_argument("--margin", type=float, default=0.04, help="Min gap over runner-up person (default: 0.04).")
    parser.add_argument("--min-hits", type=int, default=2, help="Min matched frames in scene (default: 2).")
    parser.add_argument("--reapply-only", action="store_true", help="Reuse cached detections without re-scanning videos.")
    parser.add_argument("--force", action="store_true", help="Overwrite non-blank `people` cells.")
    parser.add_argument("--dry-run", action="store_true", help="Print match summary without editing the CSV.")
    parser.add_argument("--no-rebuild-editor", action="store_true", help="Skip rebuilding review_editor.html.")
    args = parser.parse_args()
    args.base_dir = args.base_dir.resolve()
    args.csv = (args.csv or (args.base_dir / "timeline" / "master_timeline.csv")).resolve()
    args.cache = (args.cache or (args.base_dir / "timeline" / "face_detections_cache.json")).resolve()
    args.report = (args.report or (args.base_dir / "timeline" / "face_match_report.json")).resolve()
    return args


def main() -> None:
    args = parse_args()
    if not args.csv.exists():
        sys.exit(f"CSV not found: {args.csv}")

    with args.csv.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    low_ref_people: set[str] = set()
    if args.reapply_only and args.cache.exists():
        print(f"[cache] Reusing existing face detections from {args.cache}")
        cache = json.loads(args.cache.read_text(encoding="utf-8"))
        # Read low_ref list from previous report if available
        if args.report.exists():
            try:
                prev_rep = json.loads(args.report.read_text(encoding="utf-8"))
                low_ref_people = set(prev_rep.get("low_ref_people", []))
            except Exception:
                pass
    else:
        det, rec = load_models(args.model_dir)
        gallery = build_gallery(args.familycast_dir, args.familycast_v2_dir, det, rec)
        low_ref_people = {
            name for name, info in gallery.items() if info.get("tier") == "LOW_REF"
        }
        cache = scan_reels_and_cache(
            base_dir=args.base_dir,
            rows=rows,
            gallery=gallery,
            det=det,
            rec=rec,
            sample_sec=args.sample_sec,
            min_det_score=args.min_det_score,
            min_face_px=args.min_face_px,
            resize_w=args.resize_w,
            cache_path=args.cache,
        )

    scene_results, counts = aggregate_matches(
        rows=rows,
        cache=cache,
        threshold=args.threshold,
        strong_threshold=args.strong_threshold,
        margin=args.margin,
        min_hits=args.min_hits,
        low_ref_people=low_ref_people,
    )

    matched_scenes = sum(1 for sr in scene_results if sr["matched"])
    print("\n=== Face Match Summary ===")
    print(
        f"Params: threshold={args.threshold}, strong={args.strong_threshold}, "
        f"margin={args.margin}, min_hits={args.min_hits}"
    )
    print(f"Scenes with at least 1 matched person: {matched_scenes}/{len(rows)}")
    for name, cnt in counts.items():
        tag = " (low-ref)" if name in low_ref_people else ""
        print(f"  {name:<18} {cnt:>3} scene(s){tag}")

    report_payload = {
        "params": {
            "threshold": args.threshold,
            "strong_threshold": args.strong_threshold,
            "margin": args.margin,
            "min_hits": args.min_hits,
            "sample_sec": args.sample_sec,
        },
        "low_ref_people": sorted(low_ref_people),
        "matched_scenes": matched_scenes,
        "total_scenes": len(rows),
        "person_scene_counts": counts,
        "scenes": scene_results,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report_payload, indent=2), encoding="utf-8")
    print(f"[ok] Match report saved: {args.report}")

    if args.dry_run:
        print("[dry-run] Did not modify master_timeline.csv.")
        return

    updated = 0
    for sr in scene_results:
        idx = sr["row_idx"]
        names = [m["name"] for m in sr["matched"]]
        if not names:
            continue
        existing = (rows[idx].get("people") or "").strip()
        if existing and not args.force:
            continue
        rows[idx]["people"] = ", ".join(names)
        updated += 1

    if updated > 0:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = args.csv.with_name(f"{args.csv.stem}.backup_{stamp}{args.csv.suffix}")
        shutil.copy2(args.csv, backup)
        write_csv_atomic(args.csv, fieldnames, rows)
        print(f"[backup] Saved original CSV to {backup}")
        print(f"[ok] Updated `people` column on {updated} row(s) in {args.csv}")
    else:
        print("[info] No rows needed updating.")

    if not args.no_rebuild_editor:
        editor_script = args.base_dir / "scripts" / "build_review_editor.py"
        if editor_script.exists():
            subprocess.run([sys.executable, str(editor_script)], check=True)


if __name__ == "__main__":
    main()
