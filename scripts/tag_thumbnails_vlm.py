#!/usr/bin/env python3
"""
Optional Phase 1b: Rough-draft segment_title and estimated_year using a local
Unsloth / OpenAI-compatible Vision-Language Model (VLM).

Safety rules:
    - Never touches any MP4 file.
    - By default, ONLY fills blank 'segment_title' and 'estimated_year' cells.
      Existing manual text is never overwritten unless --force is passed.
    - Never guesses people's names into 'people'.
    - Creates a timestamped backup CSV before the first write and saves atomically
      after each row so long runs can be stopped and resumed cleanly.

Works with any local OpenAI-compatible vision server (Unsloth, llama-server,
vLLM, LM Studio, Ollama /v1). For example, with your local Unsloth VLMs:
    - huihui-ai/Huihui-DeepSeek-V4.1-Flash-1017-abliterated-GGUF
    - OpenUncensored/Qwen4-35B-A3B-Uncensored-GGUF

Example usage:
    # Preview on first 5 rows without modifying the CSV:
    C:\\Comfy\\python_embeded\\python.exe scripts\\tag_thumbnails_vlm.py --api-url http://127.0.0.1:8080/v1 --limit 5 --dry-run

    # Draft-tag all blank rows in master_timeline.csv:
    C:\\Comfy\\python_embeded\\python.exe scripts\\tag_thumbnails_vlm.py --api-url http://127.0.0.1:8080/v1

    # Tag only Reel 01 tuning CSV:
    C:\\Comfy\\python_embeded\\python.exe scripts\\tag_thumbnails_vlm.py --csv timeline\\reel01_tuning.csv --api-url http://127.0.0.1:8080/v1
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

SYSTEM_PROMPT = (
    "You are helping catalog restored 1940s-1980s 8mm family home movie stills. "
    "Return ONLY valid JSON with two string keys: \"segment_title\" and \"estimated_year\". "
    "Rules:\n"
    "- \"segment_title\": concise 4-8 word factual description of the visible scene, activity, "
    "or setting (e.g. \"Children playing in snowy backyard\", \"Bride and groom leaving church\").\n"
    "- \"estimated_year\": rough decade or approximate year ONLY if clothing, cars, hairstyles, "
    "or decor give clear visual clues (e.g. \"c. 1968\" or \"1970s\"); otherwise \"\".\n"
    "- Do NOT invent or guess anyone's personal name.\n"
    "- Output raw JSON only, with no commentary."
)

USER_PROMPT = (
    "Describe this single frame from a restored 8mm family home movie. "
    "Return JSON: {\"segment_title\": \"...\", \"estimated_year\": \"...\"}."
)


def detect_model_id(api_url: str, api_key: str, timeout: int) -> str:
    """Query GET <api_url>/models and return the first loaded model ID."""
    url = f"{api_url.rstrip('/')}/models"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    resp = requests.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    models = data.get("data") or []
    if not models or not models[0].get("id"):
        raise RuntimeError(f"No models reported by {url}. Pass --model explicitly.")
    for m in models:
        if m.get("loaded") and m.get("id"):
            return str(m["id"])
    return str(models[0]["id"])


def encode_image_data_url(image_path: Path) -> str:
    """Encode a local JPEG file as a base64 data URI."""
    raw = image_path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    mime = "image/jpeg" if image_path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    return f"data:{mime};base64,{b64}"


def parse_vlm_json(text: str) -> tuple[str, str]:
    """Extract (segment_title, estimated_year) from VLM output, stripping think tags and code fences."""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        candidate = fence_match.group(1)
    else:
        brace_match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        candidate = brace_match.group(0) if brace_match else cleaned

    obj = json.loads(candidate)
    title = str(obj.get("segment_title") or "").strip().strip('"')
    year = str(obj.get("estimated_year") or "").strip().strip('"')
    # Collapse whitespace/newlines so CSV stays clean single-line
    title = re.sub(r"\s+", " ", title)
    year = re.sub(r"\s+", " ", year)
    return title, year


def call_vlm(
    api_url: str,
    model: str,
    api_key: str,
    image_path: Path,
    timeout: int,
) -> tuple[str, str]:
    """Send a single thumbnail to the OpenAI-compatible chat completions endpoint."""
    url = f"{api_url.rstrip('/')}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 512,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": USER_PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": encode_image_data_url(image_path)},
                    },
                ],
            },
        ],
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    content = data["choices"][0]["message"]["content"]
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    return parse_vlm_json(str(content))


def write_csv_atomic(csv_path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    """Atomically write CSV via temp file + os.replace so partial writes never corrupt data."""
    tmp_path = csv_path.with_suffix(csv_path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp_path, csv_path)


def parse_args() -> argparse.Namespace:
    default_base = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description=(
            "Optional rough-draft tagger for Ohlsen Family Memories thumbnails using a local "
            "Unsloth / OpenAI-compatible VLM server (e.g., Qwen4-35B-A3B or DeepSeek-V4.1-Flash)."
        )
    )
    parser.add_argument(
        "--base-dir",
        type=Path,
        default=default_base,
        help="Root _YouTube_Staged directory (used to resolve relative thumbnail_path).",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=None,
        help="CSV file to update (default: <base-dir>\\timeline\\master_timeline.csv).",
    )
    parser.add_argument(
        "--api-url",
        type=str,
        default="http://127.0.0.1:8080/v1",
        help="Base URL of local OpenAI-compatible VLM server (default: http://127.0.0.1:8080/v1).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Model name/ID (if omitted, auto-queries GET <api-url>/models).",
    )
    parser.add_argument(
        "--api-key",
        type=str,
        default="",
        help="Optional Bearer API key (leave blank for keyless Unsloth Studio localhost access).",
    )
    parser.add_argument(
        "--reel",
        type=str,
        default=None,
        help="Optional substring filter on reel_file (e.g., --reel Reel_01).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of rows to process in this run (useful for a quick test).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing segment_title / estimated_year values (default: fill blanks only).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print VLM suggestions without writing to the CSV.",
    )
    parser.add_argument(
        "--rebuild-editor",
        action="store_true",
        help="Rebuild timeline\\review_editor.html after tagging finishes.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="HTTP request timeout in seconds per thumbnail (default: 120).",
    )
    args = parser.parse_args()
    args.base_dir = args.base_dir.resolve()
    args.csv = (args.csv or (args.base_dir / "timeline" / "master_timeline.csv")).resolve()
    return args


def main() -> None:
    args = parse_args()
    if not args.csv.exists():
        sys.exit(f"CSV file not found: {args.csv}")

    with args.csv.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    required = {"reel_file", "thumbnail_path", "segment_title", "estimated_year"}
    missing = required - set(fieldnames)
    if missing:
        sys.exit(f"CSV is missing required column(s): {sorted(missing)}")

    candidates: list[int] = []
    for idx, row in enumerate(rows):
        if args.reel and args.reel.lower() not in (row.get("reel_file") or "").lower():
            continue
        needs_title = args.force or not (row.get("segment_title") or "").strip()
        needs_year = args.force or not (row.get("estimated_year") or "").strip()
        if needs_title or needs_year:
            candidates.append(idx)

    if args.limit is not None:
        candidates = candidates[: max(0, args.limit)]

    if not candidates:
        print("No rows need tagging (all matching segment_title/estimated_year cells are filled).")
        return

    try:
        model = args.model or detect_model_id(args.api_url, args.api_key, args.timeout)
    except Exception as exc:
        sys.exit(
            f"Could not connect to local VLM server at {args.api_url}: {exc}\n"
            f"Start your Unsloth / llama-server / vLLM vision server first, then re-run."
        )

    print(
        f"=== VLM Draft Tagger | model={model} | rows={len(candidates)} | "
        f"force={args.force} | dry_run={args.dry_run} ==="
    )

    backed_up = False
    updated = 0
    errors = 0

    for step, idx in enumerate(candidates, start=1):
        row = rows[idx]
        thumb_rel = (row.get("thumbnail_path") or "").strip()
        thumb_path = args.base_dir / Path(thumb_rel)
        if not thumb_path.exists():
            print(f"[{step}/{len(candidates)}] [skip] Thumbnail missing: {thumb_path}")
            errors += 1
            continue

        t0 = time.monotonic()
        try:
            title, year = call_vlm(args.api_url, model, args.api_key, thumb_path, args.timeout)
        except Exception as exc:
            print(f"[{step}/{len(candidates)}] [error] {thumb_path.name}: {exc}")
            errors += 1
            continue

        elapsed = time.monotonic() - t0
        changed = False
        old_title = (row.get("segment_title") or "").strip()
        old_year = (row.get("estimated_year") or "").strip()

        if (args.force or not old_title) and title:
            row["segment_title"] = title
            changed = True
        if (args.force or not old_year) and year:
            row["estimated_year"] = year
            changed = True

        print(
            f"[{step}/{len(candidates)}] {thumb_path.name} ({elapsed:.1f}s) -> "
            f"year={year!r} | title={title!r}"
        )

        if changed and not args.dry_run:
            if not backed_up:
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                backup = args.csv.with_name(f"{args.csv.stem}.backup_{stamp}{args.csv.suffix}")
                shutil.copy2(args.csv, backup)
                print(f"  [backup] Saved original CSV to {backup}")
                backed_up = True
            write_csv_atomic(args.csv, fieldnames, rows)
            updated += 1
        elif changed and args.dry_run:
            updated += 1

    print(
        f"\n[done] {'Would update' if args.dry_run else 'Updated'} {updated} row(s), "
        f"{errors} error(s)."
    )
    if args.rebuild_editor and not args.dry_run and updated > 0:
        import subprocess
        editor_script = args.base_dir / "scripts" / "build_review_editor.py"
        if editor_script.exists():
            subprocess.run([sys.executable, str(editor_script)], check=True)


if __name__ == "__main__":
    main()
