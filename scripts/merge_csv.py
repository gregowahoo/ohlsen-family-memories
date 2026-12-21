#!/usr/bin/env python3
"""
Merge a collaborator's exported CSV (e.g., master_timeline_mary.csv) back into
timeline/master_timeline.csv safely without losing any existing edits.

How it merges each row (matched by reel_file + start_time + end_time):
    - `people`: union of existing names and collaborator's names (case-insensitive
      dedupe, keeping your existing order first).
    - `segment_title`: uses collaborator's non-blank title when it differs from
      yours (so real family descriptions replace generic VLM drafts — pass
      --keep-mine-meta to reverse).
    - `estimated_year`: uses collaborator's non-blank year when it differs from
      yours (pass --keep-mine-meta to reverse).
    - `youtube_id`: keeps yours if filled; otherwise takes collaborator's.
    - `keep`: keeps yours unless you left it blank.

Always creates a timestamped backup before saving and rebuilds review_editor.html.

Usage:
    python scripts\\merge_csv.py C:\\path\\to\\master_timeline_mary.csv
"""

from __future__ import annotations

import argparse
import csv
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

EXPECTED_COLUMNS = [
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


def parse_people(raw: str) -> list[str]:
    return [p.strip() for p in (raw or "").replace(";", ",").split(",") if p.strip()]


def merge_people(base_raw: str, other_raw: str) -> tuple[str, list[str]]:
    base_list = parse_people(base_raw)
    seen = {p.lower() for p in base_list}
    added: list[str] = []
    for p in parse_people(other_raw):
        if p.lower() not in seen:
            base_list.append(p)
            seen.add(p.lower())
            added.append(p)
    return ", ".join(base_list), added


def main() -> None:
    default_base = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Safely merge a collaborator's exported CSV into master_timeline.csv."
    )
    parser.add_argument("incoming_csv", type=Path, help="Path to collaborator's CSV (e.g., master_timeline_mary.csv).")
    parser.add_argument(
        "--master",
        type=Path,
        default=default_base / "timeline" / "master_timeline.csv",
        help="Path to master_timeline.csv.",
    )
    parser.add_argument(
        "--keep-mine-meta",
        action="store_true",
        help="Keep your existing title/year instead of preferring collaborator's non-blank text.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Show what would be merged without writing.")
    parser.add_argument("--no-rebuild-editor", action="store_true", help="Skip rebuilding review_editor.html.")
    args = parser.parse_args()

    master_path = args.master.resolve()
    incoming_path = args.incoming_csv.resolve()
    if not master_path.exists():
        sys.exit(f"Master CSV not found: {master_path}")
    if not incoming_path.exists():
        sys.exit(f"Incoming CSV not found: {incoming_path}")

    with master_path.open("r", encoding="utf-8-sig", newline="") as f:
        master_rows = list(csv.DictReader(f))
    with incoming_path.open("r", encoding="utf-8-sig", newline="") as f:
        incoming_rows = list(csv.DictReader(f))

    incoming_by_key = {
        (r.get("reel_file", ""), r.get("start_time", ""), r.get("end_time", "")): r
        for r in incoming_rows
    }

    people_added_rows = 0
    total_new_names = 0
    titles_filled = 0
    years_filled = 0
    yt_filled = 0

    for row in master_rows:
        key = (row.get("reel_file", ""), row.get("start_time", ""), row.get("end_time", ""))
        other = incoming_by_key.get(key)
        if not other:
            continue

        merged_p, added = merge_people(row.get("people", ""), other.get("people", ""))
        if added:
            row["people"] = merged_p
            people_added_rows += 1
            total_new_names += len(added)

        incoming_title = (other.get("segment_title") or "").strip()
        cur_title = (row.get("segment_title") or "").strip()
        if incoming_title and incoming_title != cur_title:
            if not cur_title or not args.keep_mine_meta:
                row["segment_title"] = incoming_title
                titles_filled += 1

        incoming_year = (other.get("estimated_year") or "").strip()
        cur_year = (row.get("estimated_year") or "").strip()
        if incoming_year and incoming_year != cur_year:
            if not cur_year or not args.keep_mine_meta:
                row["estimated_year"] = incoming_year
                years_filled += 1

        if not (row.get("youtube_id") or "").strip() and (other.get("youtube_id") or "").strip():
            row["youtube_id"] = other["youtube_id"].strip()
            yt_filled += 1

    print("=== Merge Summary ===")
    print(f"  Rows with new people added: {people_added_rows} (+{total_new_names} name tags)")
    print(f"  New segment titles filled:  {titles_filled}")
    print(f"  New estimated years filled: {years_filled}")
    print(f"  New YouTube IDs filled:     {yt_filled}")

    if args.dry_run:
        print("[dry-run] No files modified.")
        return

    if people_added_rows == 0 and titles_filled == 0 and years_filled == 0 and yt_filled == 0:
        print("[info] Nothing new to merge.")
        return

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = master_path.with_name(f"{master_path.stem}.backup_{stamp}{master_path.suffix}")
    shutil.copy2(master_path, backup)

    tmp = master_path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=EXPECTED_COLUMNS)
        writer.writeheader()
        for r in master_rows:
            writer.writerow({c: r.get(c, "") for c in EXPECTED_COLUMNS})
    os.replace(tmp, master_path)
    print(f"[backup] Saved previous master CSV to {backup.name}")
    print(f"[ok] Updated {master_path}")

    if not args.no_rebuild_editor:
        editor_script = default_base / "scripts" / "build_review_editor.py"
        if editor_script.exists():
            subprocess.run([sys.executable, str(editor_script)], check=True)


if __name__ == "__main__":
    main()
