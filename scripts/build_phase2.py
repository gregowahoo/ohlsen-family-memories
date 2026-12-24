#!/usr/bin/env python3
"""
Phase 2 Builder — Ohlsen Family Memories (8mm Restoration)

Reads timeline/master_timeline.csv (never modifies it or any MP4!) and generates:
  1. chapters/
       - Reel_01_chapters.txt ... Reel_22_chapters.txt (ready-to-paste 00:00 YouTube chapters)
       - ALL_REELS_CHAPTERS.txt (combined view with automatic YouTube rule checks)
  2. site/
       - index.html (portable Ohlsen Family Memories webpage: chronological timeline,
         ANY/ALL People filters, Topic pills, Favorites counter, popup YouTube player,
         and one-click Edit/Save connected to Google Sheets!)
       - config.js (paste your deployed Google Apps Script URL here — 1 line!)
       - thumbnails/ (copied keep=yes JPEGs so site/ is completely self-contained)
  3. google_sheets/
       - master_timeline_for_sheets.csv (ready to import into Google Sheets; includes
         extra tags, notes, and favorite_count columns)
       - Code.gs (copy-paste Google Apps Script backend for one-click family saves)
       - SETUP_GOOGLE_SHEET.md (5-minute one-time setup guide)

Usage:
    python scripts\\build_phase2.py
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import sys
from collections import defaultdict
from pathlib import Path

EXPECTED_BASE_COLS = [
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

SHEET_COLS = EXPECTED_BASE_COLS + ["tags", "notes", "favorite_count"]


def reel_prefix(name: str) -> str:
    m = re.match(r"^(Reel_\d+)", name, flags=re.IGNORECASE)
    return m.group(1) if m else Path(name).stem


def natural_sort_key(text: str) -> list[object]:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text)]


def is_kept(val: str) -> bool:
    return (val or "yes").strip().lower() not in ("no", "false", "0", "n")


def parse_timestamp_sec(ts: str) -> int:
    parts = [int(round(float(p))) for p in (ts or "0").strip().split(":") if p.strip() != ""]
    if len(parts) == 3:
        return max(0, parts[0] * 3600 + parts[1] * 60 + parts[2])
    if len(parts) == 2:
        return max(0, parts[0] * 60 + parts[1])
    if len(parts) == 1:
        return max(0, parts[0])
    return 0


def format_yt_timestamp(seconds: int) -> str:
    """Format seconds for YouTube chapters (00:00 for <1h, H:MM:SS for >=1h)."""
    seconds = max(0, int(seconds))
    if seconds >= 3600:
        h, rem = divmod(seconds, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}"
    m, s = divmod(seconds, 60)
    return f"{m:02d}:{s:02d}"


def extract_youtube_id(raw: str) -> str:
    v = (raw or "").strip()
    if not v:
        return ""
    patterns = [
        r"[?&]v=([A-Za-z0-9_-]{11})",
        r"youtu\.be/([A-Za-z0-9_-]{11})",
        r"youtube\.com/shorts/([A-Za-z0-9_-]{11})",
        r"youtube\.com/embed/([A-Za-z0-9_-]{11})",
    ]
    for pat in patterns:
        m = re.search(pat, v)
        if m:
            return m.group(1)
    return v


def normalize_youtube_ids_per_reel(rows: list[dict[str, str]]) -> None:
    """If only the first row of a reel has youtube_id, inherit it across the whole reel."""
    reel_id: dict[str, str] = {}
    for r in rows:
        yt = extract_youtube_id(r.get("youtube_id", ""))
        if yt:
            r["youtube_id"] = yt
            reel_id.setdefault(r["reel_file"], yt)
    for r in rows:
        if not r.get("youtube_id") and r["reel_file"] in reel_id:
            r["youtube_id"] = reel_id[r["reel_file"]]


def parse_sort_year(raw: str) -> int | None:
    """Parse approximate year strings like 'c. 1945', '1950s', '1940s-1960s', '1968-06'."""
    s = (raw or "").strip()
    if not s:
        return None
    m = re.search(r"(19\d{2}|20\d{2})", s)
    if m:
        return int(m.group(1))
    return None


def build_chapters(kept_rows: list[dict[str, str]], chapters_dir: Path) -> None:
    chapters_dir.mkdir(parents=True, exist_ok=True)
    by_reel: dict[str, list[dict[str, str]]] = defaultdict(list)
    for r in kept_rows:
        by_reel[r["reel_file"]].append(r)

    reel_names = sorted(by_reel.keys(), key=natural_sort_key)
    combined_lines: list[str] = []
    warnings_found: list[str] = []

    print(f"\n=== Generating YouTube Chapters ({len(reel_names)} reels) ===")
    for reel_name in reel_names:
        prefix = reel_prefix(reel_name)
        items = sorted(by_reel[reel_name], key=lambda r: parse_timestamp_sec(r["start_time"]))
        lines: list[str] = []
        prev_sec = -1
        reel_warns: list[str] = []

        if items and parse_timestamp_sec(items[0]["start_time"]) != 0:
            reel_warns.append(
                f"first chapter starts at {format_yt_timestamp(parse_timestamp_sec(items[0]['start_time']))}, not 00:00"
            )
        if len(items) < 3:
            reel_warns.append(f"only {len(items)} chapter(s) — YouTube requires 3+ to show chapter markers")

        for item in items:
            sec = parse_timestamp_sec(item["start_time"])
            if prev_sec >= 0:
                if sec <= prev_sec:
                    reel_warns.append(f"non-ascending timestamp at {format_yt_timestamp(sec)}")
                elif (sec - prev_sec) < 10:
                    reel_warns.append(f"chapter spacing <10s at {format_yt_timestamp(sec)}")
            prev_sec = sec
            title = (item.get("segment_title") or "").strip() or f"Scene at {format_yt_timestamp(sec)}"
            # Keep YouTube chapter lines single-line and clean
            title = re.sub(r"\s+", " ", title)
            lines.append(f"{format_yt_timestamp(sec)} {title}")

        out_file = chapters_dir / f"{prefix}_chapters.txt"
        out_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        yt_id = items[0].get("youtube_id", "") if items else ""
        header = f"=== {prefix} ({reel_name})" + (f" | https://youtu.be/{yt_id}" if yt_id else " | Upload pending") + " ==="
        combined_lines.append(header)
        if reel_warns:
            combined_lines.append(f"# NOTE: {'; '.join(reel_warns)}")
            warnings_found.append(f"{prefix}: {'; '.join(reel_warns)}")
        combined_lines.extend(lines)
        combined_lines.append("")

    (chapters_dir / "ALL_REELS_CHAPTERS.txt").write_text("\n".join(combined_lines), encoding="utf-8")
    print(f"[ok] Wrote {len(reel_names)} chapter files + ALL_REELS_CHAPTERS.txt -> {chapters_dir}")
    if warnings_found:
        print("Notes (normal for tiny single-scene reels):")
        for w in warnings_found:
            print(f"  - {w}")


def build_google_sheets_bundle(kept_rows: list[dict[str, str]], sheets_dir: Path) -> None:
    sheets_dir.mkdir(parents=True, exist_ok=True)
    csv_out = sheets_dir / "master_timeline_for_sheets.csv"
    with csv_out.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=SHEET_COLS)
        writer.writeheader()
        for r in kept_rows:
            out = {c: r.get(c, "") for c in EXPECTED_BASE_COLS}
            out["tags"] = r.get("tags", "")
            out["notes"] = r.get("notes", "")
            out["favorite_count"] = r.get("favorite_count", "0") or "0"
            writer.writerow(out)

    code_gs = r"""/**
 * Ohlsen Family Memories — Tiny Google Apps Script Backend
 *
 * Lets the Ohlsen Family Memories webpage read the latest shared tags,
 * titles, years, notes, and favorites directly from this Google Sheet,
 * and lets family members click "Save" or "★ Favorite" with zero emailing.
 *
 * Setup:
 *   1. Open your Google Sheet (imported from master_timeline_for_sheets.csv).
 *   2. Go to Extensions -> Apps Script.
 *   3. Replace everything in Code.gs with this script and save.
 *   4. (Optional) Change FAMILY_PASSCODE below to a short family word
 *      (leave "" to allow saves without a passcode).
 *   5. Click Deploy -> New deployment -> Web app:
 *        Execute as: Me
 *        Who has access: Anyone
 *   6. Copy the Web app URL (ends in /exec) and paste it into site/config.js!
 */

const SHEET_NAME = ""; // Leave blank to use the first tab in the spreadsheet
const FAMILY_PASSCODE = ""; // Optional shared family word, e.g. "ohlsen8mm"

function getSheet_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  return SHEET_NAME ? ss.getSheetByName(SHEET_NAME) : ss.getSheets()[0];
}

function jsonResponse_(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function readAllRows_() {
  const sheet = getSheet_();
  const values = sheet.getDataRange().getValues();
  if (values.length < 2) return [];
  const headers = values[0].map(h => String(h || "").trim());
  const rows = [];
  for (let i = 1; i < values.length; i++) {
    const row = {};
    for (let c = 0; c < headers.length; c++) {
      row[headers[c]] = values[i][c] === null || values[i][c] === undefined ? "" : String(values[i][c]);
    }
    rows.push(row);
  }
  return rows;
}

function findRowIndex_(values, headers, reelFile, startTime) {
  const colReel = headers.indexOf("reel_file");
  const colStart = headers.indexOf("start_time");
  if (colReel < 0 || colStart < 0) return -1;
  for (let i = 1; i < values.length; i++) {
    if (String(values[i][colReel]).trim() === String(reelFile).trim() &&
        String(values[i][colStart]).trim() === String(startTime).trim()) {
      return i + 1; // 1-based sheet row number
    }
  }
  return -1;
}

function doGet(e) {
  try {
    return jsonResponse_({ ok: true, rows: readAllRows_(), updatedAt: new Date().toISOString() });
  } catch (err) {
    return jsonResponse_({ ok: false, error: String(err) });
  }
}

function doPost(e) {
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const body = JSON.parse((e.postData && e.postData.contents) || "{}");
    if (FAMILY_PASSCODE && String(body.passcode || "").trim() !== FAMILY_PASSCODE) {
      return jsonResponse_({ ok: false, error: "Wrong family passcode." });
    }

    const sheet = getSheet_();
    const values = sheet.getDataRange().getValues();
    if (values.length < 2) {
      return jsonResponse_({ ok: false, error: "Sheet is empty." });
    }
    const headers = values[0].map(h => String(h || "").trim());

    // Ensure optional columns exist
    ["tags", "notes", "favorite_count"].forEach(col => {
      if (headers.indexOf(col) < 0) {
        headers.push(col);
        sheet.getRange(1, headers.length).setValue(col);
      }
    });

    const rowNum = findRowIndex_(values, headers, body.reel_file, body.start_time);
    if (rowNum < 0) {
      return jsonResponse_({ ok: false, error: "Matching scene row not found." });
    }

    const action = body.action || "update";

    if (action === "favorite") {
      const colFav = headers.indexOf("favorite_count") + 1;
      const delta = Number(body.delta) >= 0 ? 1 : -1;
      const cur = Number(sheet.getRange(rowNum, colFav).getValue()) || 0;
      const next = Math.max(0, cur + delta);
      sheet.getRange(rowNum, colFav).setValue(next);
      return jsonResponse_({ ok: true, reel_file: body.reel_file, start_time: body.start_time, favorite_count: next });
    }

    // Update editable scene fields (never changes reel_file, start_time, end_time, thumbnail_path)
    const editable = ["segment_title", "estimated_year", "people", "tags", "notes", "youtube_id"];
    editable.forEach(field => {
      if (Object.prototype.hasOwnProperty.call(body, field)) {
        const colIdx = headers.indexOf(field) + 1;
        if (colIdx > 0) {
          sheet.getRange(rowNum, colIdx).setValue(String(body[field] ?? ""));
        }
      }
    });

    return jsonResponse_({ ok: true, reel_file: body.reel_file, start_time: body.start_time });
  } catch (err) {
    return jsonResponse_({ ok: false, error: String(err) });
  } finally {
    lock.releaseLock();
  }
}
"""
    (sheets_dir / "Code.gs").write_text(code_gs, encoding="utf-8")

    guide = """# Ohlsen Family Memories — 5-Minute Google Sheet Backend Setup

Once you do this **once**, your whole family can click **Save** and **★ Favorite**
straight from the Ohlsen Family Memories webpage — zero emailing, zero CSV juggling!

## Step 1: Import Your Timeline into Google Sheets
1. Go to https://sheets.new in your browser (creates a blank Google Sheet).
2. Name it **Ohlsen Family Memories — Master Timeline**.
3. Click **File → Import → Upload**, and choose:
   `google_sheets/master_timeline_for_sheets.csv`
4. Choose **Replace spreadsheet**, click **Import data**.
   *(Tip: Select the `start_time` and `end_time` columns and set **Format → Number → Plain text** so Google Sheets never turns `00:02:15` into a date/clock quirk!)*

## Step 2: Paste the Tiny Backend Script
1. In the Google Sheet menu, click **Extensions → Apps Script**.
2. Select all text inside `Code.gs`, delete it, and paste the full contents of
   `google_sheets/Code.gs`.
3. *(Optional)* Change `FAMILY_PASSCODE = "";` to a short word like `"ohlsen8mm"`
   so random bots can't overwrite rows.
4. Click the **Save** icon (or `Ctrl+S`).

## Step 3: Deploy as a Web App
1. Click **Deploy → New deployment**.
2. Click the gear icon next to *Select type* → choose **Web app**.
3. Set:
   - **Execute as:** `Me`
   - **Who has access:** `Anyone`
4. Click **Deploy** (click *Authorize access → Advanced → Go to project* if Google asks — it's your own script!).
5. Copy the **Web app URL** (it ends in `/exec`).

## Step 4: Connect It to Your Family Webpage
Open `site/config.js` in Notepad and paste your URL:
```js
window.OFM_CONFIG = {
  apiUrl: "https://script.google.com/macros/s/YOUR_ID_HERE/exec",
  requiresPasscode: false, // set true if you added a FAMILY_PASSCODE
};
```
That's it! Drag the whole `site/` folder onto **Netlify Drop** (https://app.netlify.com/drop)
or **GitHub Pages** / **Cloudflare Pages**, and share that single link with your family!

## Backing Up Your Family's Edits Anytime
- Open the Google Sheet anytime and click **File → Download → CSV**!
"""
    (sheets_dir / "SETUP_GOOGLE_SHEET.md").write_text(guide, encoding="utf-8")
    print(f"[ok] Wrote Google Sheets bundle (CSV + Code.gs + SETUP_GOOGLE_SHEET.md) -> {sheets_dir}")


CONFIG_JS_TEMPLATE = """// Ohlsen Family Memories — Optional Google Sheet Sync Configuration
// Paste your deployed Google Apps Script Web App URL (ends in /exec) below.
// Leave apiUrl blank ("") to run purely offline / local-browser preview mode.
window.OFM_CONFIG = {
  apiUrl: "",
  requiresPasscode: false,
  siteTitle: "Ohlsen Family Memories"
};
"""

SITE_HTML_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex,nofollow">
  <title>Ohlsen Family Memories</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #0c1f15;
      --surface: #142c20;
      --surface-2: #1c3a2b;
      --text: #f3efe6;
      --muted: #a6c1b2;
      --border: #274a38;
      --accent: #e05252;
      --accent-soft: #3a1919;
      --gold: #f0b429;
      --gold-soft: #33270a;
      --ok: #4ade80;
      --ok-soft: #143622;
      --shadow: 0 3px 12px rgba(0, 0, 0, 0.35);
      --radius: 12px;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }
    .hero {
      background: linear-gradient(135deg, #10281c 0%, #173526 60%, #261a1a 100%);
      border-bottom: 2px solid #2e5942;
      box-shadow: 0 2px 12px rgba(0, 0, 0, 0.25);
      padding: 20px 20px 14px;
    }
    .wrap {
      max-width: 1320px;
      margin: 0 auto;
    }
    .hero-top {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      justify-content: space-between;
      gap: 10px;
      margin-bottom: 10px;
    }
    h1 {
      margin: 0;
      font-size: clamp(1.35rem, 2.5vw, 1.85rem);
      letter-spacing: -0.02em;
    }
    .subtitle {
      margin: 2px 0 0;
      color: var(--muted);
      font-size: 0.92rem;
    }
    .sync-pill {
      font-size: 0.78rem;
      padding: 4px 10px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--muted);
      font-weight: 600;
    }
    .sync-pill.live {
      background: var(--ok-soft);
      color: var(--ok);
      border-color: var(--ok);
    }
    .filters-panel {
      background: var(--surface);
      border-bottom: 1px solid var(--border);
      padding: 12px 20px;
      position: sticky;
      top: 0;
      z-index: 20;
      box-shadow: var(--shadow);
    }
    .filter-row {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }
    .filter-row + .filter-row { margin-top: 8px; }
    input[type="search"], input[type="text"], input[type="password"], select, textarea {
      font: inherit;
      font-size: 0.88rem;
      padding: 7px 10px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
    }
    input:focus, select:focus, textarea:focus {
      outline: 2px solid var(--accent);
      outline-offset: 1px;
      border-color: var(--accent);
    }
    .search-box { flex: 1 1 220px; min-width: 180px; }
    button {
      font: inherit;
      font-size: 0.82rem;
      font-weight: 600;
      padding: 5px 11px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 5px;
    }
    button:hover { border-color: var(--accent); }
    button.active {
      background: var(--accent-soft);
      color: var(--accent);
      border-color: var(--accent);
    }
    button.fav-filter.active {
      background: var(--gold-soft);
      color: var(--gold);
      border-color: var(--gold);
    }
    button.primary {
      background: var(--accent);
      color: #fff;
      border-color: var(--accent);
      border-radius: 8px;
      padding: 7px 14px;
    }
    button.primary:hover { filter: brightness(1.06); }
    button.rect { border-radius: 8px; padding: 6px 12px; }
    .chip-strip {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
    }
    .chip-strip.collapsed {
      max-height: 36px;
      overflow: hidden;
    }
    .strip-label {
      font-size: 0.74rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--muted);
      margin-right: 4px;
    }
    .person-chip {
      font-size: 0.78rem;
      padding: 3px 9px;
      background: var(--surface);
      color: var(--muted);
    }
    .person-chip.active {
      background: var(--accent);
      color: #fff;
      border-color: var(--accent);
    }
    .count-tag {
      font-size: 0.7rem;
      opacity: 0.75;
    }
    .meta-bar {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-top: 8px;
      font-size: 0.82rem;
      color: var(--muted);
    }
    main {
      max-width: 1320px;
      margin: 20px auto 60px;
      padding: 0 20px;
    }
    .era-section { margin-bottom: 32px; }
    .era-heading {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 10px;
      margin: 0 0 12px;
      padding-bottom: 6px;
      border-bottom: 2px solid var(--border);
    }
    .era-heading h2 {
      margin: 0;
      font-size: 1.25rem;
      letter-spacing: -0.01em;
    }
    .era-heading span {
      color: var(--muted);
      font-size: 0.82rem;
      font-weight: 600;
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
      gap: 16px;
    }
    .card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      overflow: hidden;
      display: flex;
      flex-direction: column;
      box-shadow: var(--shadow);
      transition: transform 0.12s ease, border-color 0.12s ease;
    }
    .card:hover {
      transform: translateY(-2px);
      border-color: var(--accent);
    }
    .thumb-box {
      position: relative;
      aspect-ratio: 3 / 2;
      background: #000;
      cursor: pointer;
      overflow: hidden;
    }
    .thumb-box img {
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }
    .play-pill {
      position: absolute;
      left: 8px;
      bottom: 8px;
      background: rgba(0, 0, 0, 0.78);
      color: #fff;
      font-size: 0.74rem;
      font-weight: 600;
      padding: 3px 8px;
      border-radius: 6px;
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
      pointer-events: none;
    }
    .year-pill {
      position: absolute;
      left: 8px;
      top: 8px;
      background: rgba(29, 92, 168, 0.92);
      color: #fff;
      font-size: 0.72rem;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 999px;
      pointer-events: none;
    }
    .star-btn {
      position: absolute;
      right: 8px;
      top: 8px;
      background: rgba(0, 0, 0, 0.68);
      color: #fff;
      border: 1px solid rgba(255, 255, 255, 0.25);
      border-radius: 999px;
      padding: 3px 9px;
      font-size: 0.78rem;
      font-weight: 700;
      backdrop-filter: blur(4px);
    }
    .star-btn.starred {
      background: var(--gold);
      color: #1c1f24;
      border-color: var(--gold);
    }
    .card-body {
      padding: 11px 13px 13px;
      display: flex;
      flex-direction: column;
      gap: 6px;
      flex: 1;
    }
    .card-title {
      font-weight: 700;
      font-size: 0.96rem;
      line-height: 1.3;
      cursor: pointer;
    }
    .card-title:hover { color: var(--accent); }
    .people-tags {
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
    }
    .mini-person {
      font-size: 0.72rem;
      padding: 1px 7px;
      border-radius: 999px;
      background: var(--surface-2);
      color: var(--text);
      border: 1px solid var(--border);
      cursor: pointer;
    }
    .mini-person:hover { border-color: var(--accent); color: var(--accent); }
    .card-note {
      font-size: 0.78rem;
      color: var(--muted);
      font-style: italic;
    }
    .card-foot {
      margin-top: auto;
      padding-top: 6px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      font-size: 0.76rem;
      color: var(--muted);
      font-variant-numeric: tabular-nums;
    }
    .card-foot a {
      color: var(--accent);
      text-decoration: none;
      font-weight: 600;
    }
    .card-foot a:hover { text-decoration: underline; }
    .empty {
      text-align: center;
      padding: 50px 20px;
      background: var(--surface);
      border: 1px dashed var(--border);
      border-radius: var(--radius);
      color: var(--muted);
    }

    /* Player & Edit Modal */
    dialog#clip-modal {
      padding: 0;
      border: 1px solid var(--border);
      border-radius: 14px;
      background: var(--surface);
      color: var(--text);
      width: min(1680px, 96vw);
      max-height: 94vh;
      overflow: auto;
      box-shadow: 0 20px 60px rgba(0, 0, 0, 0.55);
    }
    dialog#clip-modal::backdrop { background: rgba(0, 0, 0, 0.72); }
    .modal-head {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      padding: 12px 16px;
      border-bottom: 1px solid var(--border);
      background: var(--surface-2);
    }
    .modal-title { font-weight: 700; font-size: 1rem; }
    .modal-sub { font-size: 0.78rem; color: var(--muted); font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
    .player-area {
      position: relative;
      aspect-ratio: 16 / 9;
      background: #000;
      display: flex;
      align-items: center;
      justify-content: center;
      color: #fff;
      text-align: center;
    }
    .player-area iframe {
      width: 100%;
      height: 100%;
      border: 0;
      display: block;
      position: relative;
      z-index: 1;
    }
    .yt-loading-overlay {
      position: absolute;
      inset: 0;
      z-index: 2;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 12px;
      background: rgba(10, 12, 18, 0.82);
      backdrop-filter: blur(4px);
      color: #fff;
      font-size: 0.95rem;
      font-weight: 600;
      pointer-events: none;
      transition: opacity 0.25s ease;
    }
    .yt-loading-overlay.done {
      opacity: 0;
      visibility: hidden;
    }
    .yt-spinner {
      width: 40px;
      height: 40px;
      border-radius: 50%;
      border: 3px solid rgba(255, 255, 255, 0.25);
      border-top-color: #fff;
      animation: yt-spin 0.8s linear infinite;
    }
    @keyframes yt-spin {
      to { transform: rotate(360deg); }
    }
    .yt-loading-sub {
      font-size: 0.78rem;
      font-weight: 400;
      color: rgba(255, 255, 255, 0.78);
    }
    .pending-box {
      padding: 24px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 12px;
      max-width: 520px;
    }
    .pending-box img {
      max-width: 100%;
      max-height: 280px;
      border-radius: 8px;
      border: 1px solid #444;
    }
    #clip-modal {
      width: 96vw;
      max-width: 1680px;
      max-height: 94vh;
    }
    .modal-body {
      display: grid;
      grid-template-columns: minmax(0, 2.2fr) minmax(320px, 400px);
      align-items: start;
      overflow-y: auto;
    }
    .modal-body:has(.edit-form[hidden]) {
      grid-template-columns: 1fr;
    }
    .modal-left {
      display: flex;
      flex-direction: column;
      min-width: 0;
    }
    @media (max-width: 820px) {
      .modal-body { grid-template-columns: 1fr; }
    }
    .modal-bar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding: 10px 16px;
      border-bottom: 1px solid var(--border);
      background: var(--surface-2);
    }
    .edit-form {
      padding: 14px 16px 18px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .edit-grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 150px;
      gap: 10px;
    }
    @media (max-width: 640px) {
      body { overflow-x: hidden; }
      header { padding: 14px 12px 10px; }
      header h1 { font-size: 1.35rem; }
      .header-inner { flex-direction: column; align-items: flex-start; gap: 8px; }
      .filters { padding: 10px 12px; }
      .filter-row { flex-wrap: wrap; gap: 6px; }
      .filter-row input[type="search"],
      .filter-row select { width: 100%; min-width: 0; flex: 1 1 100%; }
      .stats-row { flex-direction: column; align-items: flex-start; gap: 4px; }
      main { padding: 12px; }
      .grid { grid-template-columns: repeat(auto-fill, minmax(155px, 1fr)); gap: 10px; }
      .modal { padding: 6px; }
      .modal-box { width: 100%; max-width: 100%; max-height: 95vh; padding: 12px; border-radius: 10px; }
      .modal-head { flex-wrap: wrap; gap: 8px; }
      .modal-actions { flex-wrap: wrap; gap: 6px; }
      .edit-grid { grid-template-columns: 1fr; }
    }
    .field label {
      display: block;
      font-size: 0.72rem;
      font-weight: 700;
      text-transform: uppercase;
      color: var(--muted);
      margin-bottom: 4px;
    }
    .field input, .field textarea {
      width: 100%;
      background: rgba(0, 0, 0, 0.35);
      border: 1.5px solid #4d7c63;
    }
    .field textarea { resize: vertical; min-height: 56px; }
    .modal-chip-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
    }
    .modal-chip {
      font-size: 0.74rem;
      padding: 2px 8px;
      background: var(--surface-2);
      color: var(--muted);
    }
    .modal-chip.on {
      background: var(--ok-soft);
      color: var(--ok);
      border-color: var(--ok);
    }
    .save-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }
    .save-msg { font-size: 0.84rem; font-weight: 600; }
    .save-msg.ok { color: var(--ok); }
    .save-msg.err { color: #b42318; }
    .yt-link-btn {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 5px 12px;
      border-radius: 999px;
      background: #cc0000;
      color: #fff;
      text-decoration: none;
      font-size: 0.8rem;
      font-weight: 700;
    }
    .yt-link-btn:hover { filter: brightness(1.1); }
  </style>
</head>
<body>
  <header class="hero">
    <div class="wrap">
      <div class="hero-top">
        <div>
          <h1 id="site-title">Ohlsen Family Memories</h1>
          <p class="subtitle">Restored 8mm home movies · Click any memory to watch, star your favorites, or help identify family!</p>
        </div>
        <span class="sync-pill" id="sync-status">Local Preview</span>
      </div>
    </div>
  </header>

  <section class="filters-panel">
    <div class="wrap">
      <div class="filter-row" style="margin-bottom: 12px;">
        <button type="button" id="toggle-filters-btn" title="Show or hide the filter rows" style="background: rgba(56, 189, 248, 0.16); border-color: #38bdf8; color: #e0f2fe; font-weight: 700;">▲ Hide Filters</button>
        <label style="display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: #cbd5e1; cursor: pointer; user-select: none;"><input type="checkbox" id="auto-collapse-chk" checked style="cursor: pointer; accent-color: #38bdf8;"> Auto-collapse</label>
        <select id="sort-select" aria-label="Sort order">
          <option value="oldest">Oldest First (Chronological)</option>
          <option value="newest">Newest First</option>
          <option value="favorites">Most Favorited ★</option>
        </select>
        <button type="button" id="match-mode-btn" title="Switch between matching ALL selected people together or ANY of them">Match: ALL</button>
        <button type="button" id="clear-filters-btn">Clear</button>
        <input type="search" id="search-input" class="search-box" placeholder="Search memories, people, pets (e.g., white cat, bunny), years..." aria-label="Search memories">
      </div>

      <div id="all-filters-area">
      <div class="filter-row">
        <span class="strip-label">Topics</span>
        <div class="chip-strip" id="topic-strip">
          <button type="button" class="fav-filter" data-topic="favorites">★ Favorites</button>
          <button type="button" data-topic="christmas">Christmas</button>
          <button type="button" data-topic="church">Church Events</button>
          <button type="button" data-topic="birthday">Birthdays</button>
          <button type="button" data-topic="pets">Pets &amp; Animals</button>
          <button type="button" data-topic="vacation">Trips &amp; Outdoors</button>
        </div>
      </div>

      <div class="filter-row">
        <span class="strip-label">People</span>
        <div class="chip-strip" id="people-strip"></div>
      </div>

      <div class="filter-row">
        <span class="strip-label">Period</span>
        <div class="chip-strip" id="period-strip"></div>
      </div>
      </div>

      <div class="meta-bar" aria-live="polite">
        <span id="results-count">Loading memories...</span>
        <span style="font-size:0.76rem;opacity:0.88;">Tip: Click a filter to view just that one · Hold <b>Shift + Click</b> to combine multiple</span>
        <span id="active-filter-hint"></span>
      </div>
    </div>
  </section>

  <main id="app"></main>

  <dialog id="clip-modal">
    <div class="modal-head">
      <div>
        <div class="modal-title" id="m-title">Memory</div>
        <div class="modal-sub" id="m-sub"></div>
      </div>
      <div style="display:flex;gap:8px;align-items:center;">
        <a id="m-yt-link" class="yt-link-btn" href="#" target="_blank" rel="noopener" hidden>Watch on YouTube ↗</a>
        <button type="button" class="rect" id="m-close">Close (Esc)</button>
      </div>
    </div>

    <div class="modal-body">
      <div class="modal-left">
        <div class="player-area" id="m-player-area"></div>

        <div class="modal-bar">
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
            <button type="button" id="m-star-btn">☆ Favorite</button>
            <button type="button" class="rect" id="m-prev">← Prev</button>
            <button type="button" class="rect" id="m-next">Next →</button>
          </div>
        </div>
      </div>

      <form class="edit-form" id="m-edit-form" hidden>
      <div class="edit-grid">
        <div class="field">
          <label for="m-in-title">Title / What's Happening</label>
          <input type="text" id="m-in-title" placeholder="e.g., Greg and Dad with the white cat">
        </div>
        <div class="field">
          <label for="m-in-year">Estimated Year</label>
          <input type="text" id="m-in-year" placeholder="e.g., c. 1952 or 1960s">
        </div>
      </div>
      <div class="field">
        <label for="m-in-people">People (comma-separated — or tap buttons below)</label>
        <input type="text" id="m-in-people" placeholder="e.g., Greg, Dad, Mom">
      </div>
      <div class="modal-chip-bar" id="m-people-chips"></div>
      <div class="edit-grid">
        <div class="field">
          <label for="m-in-tags">Tags (optional — e.g., white cat, bunny, Lake Michigan)</label>
          <input type="text" id="m-in-tags" placeholder="white cat, bunny, Christmas...">
        </div>
        <div class="field" id="m-passcode-wrap" hidden>
          <label for="m-in-passcode">Family Passcode</label>
          <input type="password" id="m-in-passcode" placeholder="Enter family word">
        </div>
      </div>
      <div class="field">
        <label for="m-in-notes">Family Notes / Story (optional)</label>
        <textarea id="m-in-notes" placeholder="Any memories, location, or story behind this clip..."></textarea>
      </div>
      <div class="save-row">
        <span class="save-msg" id="m-save-msg"></span>
        <label style="display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: #cbd5e1; cursor: pointer; user-select: none;"><input type="checkbox" id="m-auto-save-chk" style="cursor: pointer; accent-color: #38bdf8;"> Auto-save</label>
        <button type="submit" class="primary" id="m-save-btn">Save Changes</button>
      </div>
      </form>
    </div>
  </dialog>

  <script src="config.js"></script>
  <script id="timeline-data" type="application/json">__EMBEDDED_JSON__</script>
  <script>
    (() => {
      const CORE_PEOPLE_ORDER = [
        "Cathie", "Mary", "Greg", "Chris", "Tom", "Bill", "Jeanne", "Dotty",
        "Mom", "Dad",
        "Grandma Sessler", "Grandpa Sessler", "Grandma Daly", "Grandpa Daly"
      ];
      const TOPIC_RULES = {
        christmas: /\b(christmas|xmas|santa|ornament|mantel|holiday gift|christmas tree)\b/i,
        church: /\b(church|communion|baptism|christening|confirmation|chapel|cathedral|priest|pastor|altar|veil|wedding|bride|groom|officiating|bouquet)\b/i,
        birthday: /\b(birthday|cake|candle|blowing out|celebration cake)\b/i,
        pets: /\b(cat|cats|kitten|kitty|bunny|bunnies|rabbit|dog|dogs|puppy|pet|pets|bird|horse|pony)\b/i,
        vacation: /\b(waterfall|beach|ocean|lake|mountain|parrot jungle|vacation|trip|boat|park|pool|snow|sled|camp|picnic)\b/i,
      };
      const FAV_STORAGE_KEY = "ofm_user_favorites_v1";
      const LOCAL_EDITS_KEY = "ofm_local_edits_v1";
      const PASSCODE_KEY = "ofm_family_passcode_v1";

      const cfg = window.OFM_CONFIG || { apiUrl: "", requiresPasscode: false, siteTitle: "Ohlsen Family Memories" };
      const apiUrl = String(cfg.apiUrl || "").trim();
      const embedded = JSON.parse(document.getElementById("timeline-data").textContent);

      let items = embedded.map(normalizeItem);
      let selectedPeople = new Set();
      let selectedTopics = new Set();
      let selectedPeriods = new Set();
      let matchMode = "ALL"; // ALL or ANY
      let sortMode = "oldest";
      let searchQuery = "";
      let userFavs = loadJsonStorage(FAV_STORAGE_KEY, {});
      let visibleIds = [];
      let activeItemId = null;

      const appEl = document.getElementById("app");
      const syncStatus = document.getElementById("sync-status");
      const resultsCount = document.getElementById("results-count");
      const activeHint = document.getElementById("active-filter-hint");
      const peopleStrip = document.getElementById("people-strip");
      const periodStrip = document.getElementById("period-strip");
      const searchInput = document.getElementById("search-input");
      const sortSelect = document.getElementById("sort-select");
      const matchModeBtn = document.getElementById("match-mode-btn");
      const toggleFiltersBtn = document.getElementById("toggle-filters-btn");
      const allFiltersArea = document.getElementById("all-filters-area");
      const autoCollapseChk = document.getElementById("auto-collapse-chk");
      function collapseFiltersArea() {
        allFiltersArea.style.display = "none";
        toggleFiltersBtn.textContent = "▼ Show Filters";
      }

      const modal = document.getElementById("clip-modal");
      const mTitle = document.getElementById("m-title");
      const mSub = document.getElementById("m-sub");
      const mYtLink = document.getElementById("m-yt-link");
      const mPlayerArea = document.getElementById("m-player-area");
      const mStarBtn = document.getElementById("m-star-btn");
      const mEditForm = document.getElementById("m-edit-form");
      const mInTitle = document.getElementById("m-in-title");
      const mInYear = document.getElementById("m-in-year");
      const mInPeople = document.getElementById("m-in-people");
      const mInTags = document.getElementById("m-in-tags");
      const mInNotes = document.getElementById("m-in-notes");
      const mInPasscode = document.getElementById("m-in-passcode");
      const mPasscodeWrap = document.getElementById("m-passcode-wrap");
      const mPeopleChips = document.getElementById("m-people-chips");
      const mSaveMsg = document.getElementById("m-save-msg");
      const mSaveBtn = document.getElementById("m-save-btn");
      const mAutoSaveChk = document.getElementById("m-auto-save-chk");

      if (cfg.siteTitle) {
        document.getElementById("site-title").textContent = cfg.siteTitle;
        document.title = cfg.siteTitle;
      }
      if (cfg.requiresPasscode) {
        mPasscodeWrap.hidden = false;
        mInPasscode.value = localStorage.getItem(PASSCODE_KEY) || "";
      }

      function loadJsonStorage(key, fallback) {
        try {
          const raw = localStorage.getItem(key);
          return raw ? JSON.parse(raw) : fallback;
        } catch {
          return fallback;
        }
      }

      function saveJsonStorage(key, val) {
        try { localStorage.setItem(key, JSON.stringify(val)); } catch {}
      }

      function itemKey(reelFile, startTime) {
        const t = String(startTime || "").trim().replace(/^(\d):/, "0$1:");
        return `${reelFile}::${t}`;
      }

      function normalizeItem(r) {
        return {
          id: itemKey(r.reel_file, r.start_time),
          reel_file: String(r.reel_file || ""),
          reel_label: reelLabel(r.reel_file),
          reel_num: parseReelNum(r.reel_file),
          youtube_id: extractYoutubeId(r.youtube_id),
          start_time: String(r.start_time || "00:00:00"),
          end_time: String(r.end_time || "00:00:00"),
          start_sec: hmsToSec(r.start_time),
          end_sec: hmsToSec(r.end_time),
          thumbnail: String(r.thumbnail || r.thumbnail_path || "").replace(/\\/g, "/"),
          estimated_year: String(r.estimated_year || ""),
          people: String(r.people || ""),
          segment_title: String(r.segment_title || ""),
          tags: String(r.tags || ""),
          notes: String(r.notes || ""),
          favorite_count: Math.max(0, Number(r.favorite_count) || 0),
        };
      }

      function reelLabel(f) {
        const m = /^(Reel_\d+)/i.exec(f || "");
        return m ? m[1].replace("_", " ") : (f || "Reel");
      }

      function parseReelNum(f) {
        const m = /Reel_(\d+)/i.exec(f || "");
        return m ? Number(m[1]) : 999;
      }

      function hmsToSec(s) {
        const parts = String(s || "0:0:0").split(":").map(Number);
        if (parts.length === 3) return Math.max(0, parts[0] * 3600 + parts[1] * 60 + parts[2]);
        if (parts.length === 2) return Math.max(0, parts[0] * 60 + parts[1]);
        return Math.max(0, Number(parts[0]) || 0);
      }

      function formatDur(sec) {
        sec = Math.max(0, Math.round(sec));
        const m = Math.floor(sec / 60);
        const s = sec % 60;
        return m > 0 ? `${m}:${String(s).padStart(2, "0")}` : `${s}s`;
      }

      function extractYoutubeId(raw) {
        const v = String(raw || "").trim();
        if (!v) return "";
        const pats = [
          /[?&]v=([A-Za-z0-9_-]{11})/,
          /youtu\.be\/([A-Za-z0-9_-]{11})/,
          /youtube\.com\/shorts\/([A-Za-z0-9_-]{11})/,
          /youtube\.com\/embed\/([A-Za-z0-9_-]{11})/
        ];
        for (const p of pats) {
          const m = p.exec(v);
          if (m) return m[1];
        }
        return v;
      }

      function parsePeopleList(str) {
        return String(str || "")
          .split(/[,;]+/)
          .map(s => s.trim())
          .filter(Boolean);
      }

      function parseSortYear(str) {
        const m = /(19\d{2}|20\d{2})/.exec(String(str || ""));
        return m ? Number(m[1]) : null;
      }

      function eraBucket(item) {
        const yr = parseSortYear(item.estimated_year);
        if (yr === null) return { key: 9999, label: "Undated Memories" };
        const dec = Math.floor(yr / 10) * 10;
        return { key: dec, label: `${dec}s` };
      }

      function personSortKey(name) {
        const low = name.toLowerCase();
        const ci = CORE_PEOPLE_ORDER.findIndex(p => p.toLowerCase() === low);
        if (ci >= 0) return [0, ci, low];
        if (low.startsWith("aunt ")) return [1, 0, low];
        if (low.startsWith("uncle ")) return [2, 0, low];
        return [3, 0, low];
      }

      function getAllPeopleCounts() {
        const counts = new Map();
        const display = new Map();
        for (const it of items) {
          for (const p of parsePeopleList(it.people)) {
            const low = p.toLowerCase();
            if (!display.has(low)) display.set(low, p);
            counts.set(low, (counts.get(low) || 0) + 1);
          }
        }
        for (const core of CORE_PEOPLE_ORDER) {
          const low = core.toLowerCase();
          if (!display.has(low)) {
            display.set(low, core);
            counts.set(low, 0);
          }
        }
        return [...display.entries()]
          .map(([low, name]) => ({ low, name, count: counts.get(low) || 0 }))
          .sort((a, b) => {
            const ka = personSortKey(a.name);
            const kb = personSortKey(b.name);
            if (ka[0] !== kb[0]) return ka[0] - kb[0];
            if (ka[1] !== kb[1]) return ka[1] - kb[1];
            return ka[2].localeCompare(kb[2]);
          });
      }

      function applyLocalEditsOverlay() {
        const edits = loadJsonStorage(LOCAL_EDITS_KEY, {});
        for (const it of items) {
          const e = edits[it.id];
          if (!e) continue;
          if (e.segment_title !== undefined) it.segment_title = e.segment_title;
          if (e.estimated_year !== undefined) it.estimated_year = e.estimated_year;
          if (e.people !== undefined) it.people = e.people;
          if (e.tags !== undefined) it.tags = e.tags;
          if (e.notes !== undefined) it.notes = e.notes;
          if (e.favorite_count !== undefined) it.favorite_count = Math.max(0, Number(e.favorite_count) || 0);
        }
      }

      async function syncFromSheet() {
        if (!apiUrl) {
          applyLocalEditsOverlay();
          syncStatus.textContent = "Local preview (edits save in browser)";
          syncStatus.classList.remove("live");
          render();
          return;
        }
        syncStatus.textContent = "Syncing Google Sheet...";
        try {
          const res = await fetch(apiUrl, { method: "GET" });
          const data = await res.json();
          if (data && data.ok && Array.isArray(data.rows)) {
            const byKey = new Map();
            for (const r of data.rows) {
              byKey.set(itemKey(r.reel_file, r.start_time), r);
            }
            for (const it of items) {
              const remote = byKey.get(it.id);
              if (!remote) continue;
              if (remote.segment_title !== undefined) it.segment_title = String(remote.segment_title);
              if (remote.estimated_year !== undefined) it.estimated_year = String(remote.estimated_year);
              if (remote.people !== undefined) it.people = String(remote.people);
              if (remote.tags !== undefined) it.tags = String(remote.tags);
              if (remote.notes !== undefined) it.notes = String(remote.notes);
              if (remote.youtube_id) it.youtube_id = extractYoutubeId(remote.youtube_id);
              if (remote.favorite_count !== undefined) it.favorite_count = Math.max(0, Number(remote.favorite_count) || 0);
            }
            syncStatus.textContent = "Connected to Family Sheet ✓";
            syncStatus.classList.add("live");
            renderPeopleChips();
            render();
          } else {
            throw new Error((data && data.error) || "Invalid sheet response");
          }
        } catch (err) {
          applyLocalEditsOverlay();
          syncStatus.textContent = "Offline — showing saved copy";
          syncStatus.classList.remove("live");
          render();
        }
      }

      function matchesTopic(item, topic) {
        if (topic === "favorites") {
          return item.favorite_count > 0 || Boolean(userFavs[item.id]);
        }
        const re = TOPIC_RULES[topic];
        if (!re) return true;
        const text = `${item.segment_title} ${item.tags} ${item.notes}`;
        return re.test(text);
      }

      function itemMatches(item) {
        if (selectedPeople.size > 0) {
          const ppl = new Set(parsePeopleList(item.people).map(p => p.toLowerCase()));
          if (matchMode === "ALL") {
            for (const req of selectedPeople) {
              if (!ppl.has(req)) return false;
            }
          } else {
            let found = false;
            for (const req of selectedPeople) {
              if (ppl.has(req)) { found = true; break; }
            }
            if (!found) return false;
          }
        }
        for (const t of selectedTopics) {
          if (!matchesTopic(item, t)) return false;
        }
        if (selectedPeriods.size > 0) {
          const dec = decadeOf(item.estimated_year);
          if (!selectedPeriods.has(dec)) return false;
        }
        if (searchQuery) {
          const hay = [
            item.segment_title,
            item.people,
            item.estimated_year,
            item.tags,
            item.notes,
            item.reel_label,
            item.reel_file,
            item.start_time
          ].join(" ").toLowerCase();
          const terms = searchQuery.split(/\s+/).filter(Boolean);
          for (const term of terms) {
            if (!hay.includes(term)) return false;
          }
        }
        return true;
      }

      function sortItems(list) {
        const copy = [...list];
        if (sortMode === "reel") {
          copy.sort((a, b) => a.reel_num - b.reel_num || a.start_sec - b.start_sec);
        } else if (sortMode === "favorites") {
          copy.sort((a, b) => (b.favorite_count - a.favorite_count) || (a.reel_num - b.reel_num) || (a.start_sec - b.start_sec));
        } else if (sortMode === "newest") {
          copy.sort((a, b) => {
            const ya = parseSortYear(a.estimated_year);
            const yb = parseSortYear(b.estimated_year);
            if (ya === null && yb === null) return a.reel_num - b.reel_num || a.start_sec - b.start_sec;
            if (ya === null) return 1;
            if (yb === null) return -1;
            return yb - ya || a.reel_num - b.reel_num || a.start_sec - b.start_sec;
          });
        } else {
          copy.sort((a, b) => {
            const ya = parseSortYear(a.estimated_year);
            const yb = parseSortYear(b.estimated_year);
            if (ya === null && yb === null) return a.reel_num - b.reel_num || a.start_sec - b.start_sec;
            if (ya === null) return 1;
            if (yb === null) return -1;
            return ya - yb || a.reel_num - b.reel_num || a.start_sec - b.start_sec;
          });
        }
        return copy;
      }

      function renderPeopleChips() {
        const people = getAllPeopleCounts();
        peopleStrip.innerHTML = "";
        for (const p of people) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "person-chip" + (selectedPeople.has(p.low) ? " active" : "");
          btn.innerHTML = `${escapeHtml(p.name)} <span class="count-tag">${p.count}</span>`;
          btn.addEventListener("click", (e) => {
            // Only Favorites is mutually exclusive with People
            if (selectedTopics.has("favorites")) {
              selectedTopics.delete("favorites");
              const favBtn = document.querySelector('#topic-strip [data-topic="favorites"]');
              if (favBtn) favBtn.classList.remove("active");
            }
            if (e.shiftKey) {
              if (selectedPeople.has(p.low)) selectedPeople.delete(p.low);
              else selectedPeople.add(p.low);
            } else {
              const wasOnly = selectedPeople.size === 1 && selectedPeople.has(p.low);
              selectedPeople.clear();
              if (!wasOnly) selectedPeople.add(p.low);
            }
            if (!e.shiftKey && autoCollapseChk && autoCollapseChk.checked) collapseFiltersArea();
            render();
          });
          peopleStrip.appendChild(btn);
        }
      }

      function decadeOf(yearStr) {
        const m = /\b(19\d{2}|20\d{2})\b/.exec(String(yearStr || ""));
        if (!m) return "Undated";
        const dec = Math.floor(Number(m[1]) / 10) * 10;
        return `${dec}s`;
      }

      function renderPeriodChips() {
        const counts = new Map();
        for (const it of items) {
          const dec = decadeOf(it.estimated_year);
          counts.set(dec, (counts.get(dec) || 0) + 1);
        }
        const periods = [...counts.entries()].sort((a, b) => {
          if (a[0] === "Undated") return 1;
          if (b[0] === "Undated") return -1;
          return a[0].localeCompare(b[0]);
        });
        periodStrip.innerHTML = "";
        for (const [dec, cnt] of periods) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "person-chip" + (selectedPeriods.has(dec) ? " active" : "");
          btn.innerHTML = `${escapeHtml(dec)} <span class="count-tag">${cnt}</span>`;
          btn.addEventListener("click", (e) => {
            // Only Favorites is mutually exclusive with People
            if (selectedTopics.has("favorites")) {
              selectedTopics.delete("favorites");
              const favBtn = document.querySelector('#topic-strip [data-topic="favorites"]');
              if (favBtn) favBtn.classList.remove("active");
            }
            if (e.shiftKey) {
              if (selectedPeriods.has(dec)) selectedPeriods.delete(dec);
              else selectedPeriods.add(dec);
            } else {
              const wasOnly = selectedPeriods.size === 1 && selectedPeriods.has(dec);
              selectedPeriods.clear();
              if (!wasOnly) selectedPeriods.add(dec);
            }
            render();
          });
          periodStrip.appendChild(btn);
        }
      }

      function escapeHtml(s) {
        return String(s ?? "")
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;");
      }

      function starLabel(it) {
        const isOn = Boolean(userFavs[it.id]);
        const icon = isOn ? "★" : "☆";
        return it.favorite_count > 0 ? `${icon} ${it.favorite_count}` : icon;
      }

      async function toggleFavorite(it) {
        const wasOn = Boolean(userFavs[it.id]);
        const delta = wasOn ? -1 : 1;
        if (wasOn) delete userFavs[it.id];
        else userFavs[it.id] = true;
        saveJsonStorage(FAV_STORAGE_KEY, userFavs);
        it.favorite_count = Math.max(0, it.favorite_count + delta);

        // Save locally immediately
        const edits = loadJsonStorage(LOCAL_EDITS_KEY, {});
        edits[it.id] = Object.assign({}, edits[it.id], { favorite_count: it.favorite_count });
        saveJsonStorage(LOCAL_EDITS_KEY, edits);

        render();
        if (activeItemId === it.id) updateModalStar(it);

        if (apiUrl) {
          try {
            const payload = {
              action: "favorite",
              reel_file: it.reel_file,
              start_time: it.start_time,
              delta,
              passcode: cfg.requiresPasscode ? (localStorage.getItem(PASSCODE_KEY) || "") : "",
            };
            const res = await fetch(apiUrl, {
              method: "POST",
              headers: { "Content-Type": "text/plain;charset=utf-8" },
              body: JSON.stringify(payload),
            });
            const data = await res.json();
            if (data && data.ok && typeof data.favorite_count === "number") {
              it.favorite_count = data.favorite_count;
              render();
              if (activeItemId === it.id) updateModalStar(it);
            }
          } catch {}
        }
      }

      function updateModalStar(it) {
        const isOn = Boolean(userFavs[it.id]);
        mStarBtn.textContent = isOn ? `★ Favorited (${it.favorite_count})` : (it.favorite_count > 0 ? `☆ Favorite (${it.favorite_count})` : "☆ Favorite");
        mStarBtn.className = isOn ? "fav-filter active" : "fav-filter";
      }

      function createCard(it) {
        const card = document.createElement("article");
        card.className = "card";

        const thumbBox = document.createElement("div");
        thumbBox.className = "thumb-box";
        const img = document.createElement("img");
        img.src = it.thumbnail;
        img.alt = it.segment_title || `${it.reel_label} at ${it.start_time}`;
        img.loading = "lazy";
        img.decoding = "async";

        thumbBox.appendChild(img);
        if (it.estimated_year.trim()) {
          const yp = document.createElement("span");
          yp.className = "year-pill";
          yp.textContent = it.estimated_year;
          thumbBox.appendChild(yp);
        }

        const starBtn = document.createElement("button");
        starBtn.type = "button";
        starBtn.className = "star-btn" + (userFavs[it.id] ? " starred" : "");
        starBtn.title = "Mark as favorite";
        starBtn.textContent = starLabel(it);
        starBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          toggleFavorite(it);
        });
        thumbBox.appendChild(starBtn);

        const playPill = document.createElement("span");
        playPill.className = "play-pill";
        playPill.textContent = `▶ ${formatDur(it.end_sec - it.start_sec)}`;
        thumbBox.appendChild(playPill);
        thumbBox.addEventListener("click", () => openModal(it.id, true));

        const body = document.createElement("div");
        body.className = "card-body";

        const title = document.createElement("div");
        title.className = "card-title";
        title.textContent = it.segment_title.trim() || `${it.reel_label} (${it.start_time})`;
        title.addEventListener("click", () => openModal(it.id, true));
        body.appendChild(title);

        const ppl = parsePeopleList(it.people);
        if (ppl.length > 0) {
          const pWrap = document.createElement("div");
          pWrap.className = "people-tags";
          for (const p of ppl) {
            const mp = document.createElement("button");
            mp.type = "button";
            mp.className = "mini-person";
            mp.textContent = p;
            mp.title = `Filter by ${p}`;
            mp.addEventListener("click", () => {
              selectedPeople.add(p.toLowerCase());
              render();
              window.scrollTo({ top: 0, behavior: "smooth" });
            });
            pWrap.appendChild(mp);
          }
          body.appendChild(pWrap);
        }

        if (it.notes.trim()) {
          const noteEl = document.createElement("div");
          noteEl.className = "card-note";
          noteEl.textContent = it.notes;
          body.appendChild(noteEl);
        }

        const foot = document.createElement("div");
        foot.className = "card-foot";
        const metaSpan = document.createElement("span");
        metaSpan.textContent = `${it.reel_label} · ${it.start_time}`;
        const footRight = document.createElement("span");
        footRight.style.display = "flex";
        footRight.style.gap = "8px";
        footRight.style.alignItems = "center";

        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.style.fontSize = "0.72rem";
        editBtn.style.padding = "2px 8px";
        editBtn.textContent = "Edit";
        editBtn.addEventListener("click", () => {
          if (!ensureEditVerified()) return;
          openModal(it.id, true);
        });
        footRight.appendChild(editBtn);

        if (it.youtube_id) {
          const ytA = document.createElement("a");
          ytA.href = `https://youtu.be/${it.youtube_id}?t=${it.start_sec}`;
          ytA.target = "_blank";
          ytA.rel = "noopener";
          ytA.textContent = "YouTube ↗";
          footRight.appendChild(ytA);
        }

        foot.append(metaSpan, footRight);
        body.appendChild(foot);
        card.append(thumbBox, body);
        return card;
      }

      function render() {
        renderPeopleChips();
        renderPeriodChips();
        const filtered = sortItems(items.filter(itemMatches));
        visibleIds = filtered.map(x => x.id);

        const totalFavs = items.filter(it => it.favorite_count > 0 || userFavs[it.id]).length;
        const favBtn = document.querySelector('#topic-strip [data-topic="favorites"]');
        if (favBtn) favBtn.textContent = totalFavs > 0 ? `★ Favorites (${totalFavs})` : "★ Favorites";

        resultsCount.textContent = `Showing ${filtered.length} of ${items.length} memories`;
        if (selectedPeople.size > 0) {
          activeHint.textContent = `People (${matchMode}): ${[...selectedPeople].join(", ")}`;
        } else {
          activeHint.textContent = "";
        }

        appEl.innerHTML = "";
        if (filtered.length === 0) {
          const empty = document.createElement("div");
          empty.className = "empty";
          empty.textContent = "No memories match those filters yet. Try clearing a filter or switching Match: ALL → ANY.";
          appEl.appendChild(empty);
          return;
        }

        const groups = new Map();
        if (sortMode === "reel") {
          for (const it of filtered) {
            if (!groups.has(it.reel_label)) groups.set(it.reel_label, []);
            groups.get(it.reel_label).push(it);
          }
        } else if (sortMode === "favorites") {
          groups.set("Most Favorited Memories", filtered);
        } else {
          for (const it of filtered) {
            const b = eraBucket(it);
            if (!groups.has(b.label)) groups.set(b.label, []);
            groups.get(b.label).push(it);
          }
        }

        for (const [heading, groupItems] of groups.entries()) {
          const sec = document.createElement("section");
          sec.className = "era-section";
          const head = document.createElement("div");
          head.className = "era-heading";
          head.innerHTML = `<h2>${escapeHtml(heading)}</h2><span>${groupItems.length} clip${groupItems.length === 1 ? "" : "s"}</span>`;
          const grid = document.createElement("div");
          grid.className = "grid";
          for (const it of groupItems) grid.appendChild(createCard(it));
          sec.append(head, grid);
          appEl.appendChild(sec);
        }
      }

      function renderModalChips(peopleStr) {
        const current = new Set(parsePeopleList(peopleStr).map(p => p.toLowerCase()));
        mPeopleChips.innerHTML = "";
        for (const p of getAllPeopleCounts()) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "modal-chip" + (current.has(p.low) ? " on" : "");
          btn.textContent = p.name;
          btn.addEventListener("click", () => {
            const list = parsePeopleList(mInPeople.value);
            const idx = list.findIndex(x => x.toLowerCase() === p.low);
            if (idx >= 0) list.splice(idx, 1);
            else list.push(p.name);
            mInPeople.value = list.join(", ");
            renderModalChips(mInPeople.value);
            if (mAutoSaveChk && mAutoSaveChk.checked) {
              mEditForm.requestSubmit();
            } else if (ytPlayer && typeof ytPlayer.pauseVideo === "function") {
              try { ytPlayer.pauseVideo(); } catch {}
            }
          });
          mPeopleChips.appendChild(btn);
        }
      }

      function openModal(id, openEdit = true) {
        const it = items.find(x => x.id === id);
        if (!it) return;
        activeItemId = it.id;

        mTitle.textContent = it.segment_title.trim() || `${it.reel_label} (${it.start_time})`;
        mSub.textContent = `${it.reel_label} · ${it.start_time} → ${it.end_time} (${formatDur(it.end_sec - it.start_sec)}) · Part of a full reel — playback continues into the next clip`;
        updateModalStar(it);

        mPlayerArea.innerHTML = "";
        const isFileProtocol = location.protocol === "file:";
        if (it.youtube_id) {
          mYtLink.href = `https://youtu.be/${it.youtube_id}?t=${it.start_sec}`;
          mYtLink.hidden = false;
          if (!isFileProtocol) {
            const loader = document.createElement("div");
            loader.className = "yt-loading-overlay";
            if (it.thumbnail) {
              loader.style.backgroundImage = `linear-gradient(rgba(10,12,18,0.72), rgba(10,12,18,0.78)), url("${it.thumbnail}")`;
              loader.style.backgroundSize = "cover";
              loader.style.backgroundPosition = "center";
            }
            const spin = document.createElement("div");
            spin.className = "yt-spinner";
            const msg = document.createElement("div");
            msg.textContent = "Loading video from YouTube…";
            const sub = document.createElement("div");
            sub.className = "yt-loading-sub";
            sub.textContent = `Please wait a moment (starting at ${it.start_time})`;
            loader.append(spin, msg, sub);

            const iframe = document.createElement("iframe");
            iframe.src = `https://www.youtube-nocookie.com/embed/${it.youtube_id}?start=${it.start_sec}&rel=0&autoplay=1&enablejsapi=1`;
            iframe.id = "yt-embed-frame";
            iframe.title = it.segment_title || it.reel_label;
            iframe.referrerPolicy = "strict-origin-when-cross-origin";
            iframe.allow = "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share";
            iframe.allowFullscreen = true;

            const hideLoader = () => {
              loader.classList.add("done");
              setTimeout(() => loader.remove(), 300);
            };
            iframe.addEventListener("load", () => setTimeout(hideLoader, 350), { once: true });
            setTimeout(hideLoader, 6000);

            mPlayerArea.append(iframe, loader);
            attachSceneTracker(iframe, it.reel_file);
          } else {
            const box = document.createElement("div");
            box.className = "pending-box";
            const img = document.createElement("img");
            img.src = it.thumbnail;
            img.alt = it.segment_title;
            const p = document.createElement("div");
            p.textContent = "Opened locally from disk — click 'Watch on YouTube ↗' above to play this clip at the exact second!";
            box.append(img, p);
            mPlayerArea.appendChild(box);
          }
        } else {
          mYtLink.hidden = true;
          const box = document.createElement("div");
          box.className = "pending-box";
          const img = document.createElement("img");
          img.src = it.thumbnail;
          img.alt = it.segment_title;
          const p = document.createElement("div");
          p.textContent = "YouTube upload pending for this reel — once uploaded, this clip will play right here at " + it.start_time + ".";
          box.append(img, p);
          mPlayerArea.appendChild(box);
        }

        mInTitle.value = it.segment_title;
        mInYear.value = it.estimated_year;
        mInPeople.value = it.people;
        mInTags.value = it.tags;
        mInNotes.value = it.notes;
        renderModalChips(it.people);
        mSaveMsg.textContent = "";
        mSaveMsg.className = "save-msg";
        mEditForm.hidden = !openEdit;
        if (!modal.open) modal.showModal();
      }

      let ytPlayer = null;
      let ytTrackTimer = null;

      function clearSceneTracker() {
        if (ytTrackTimer) { clearInterval(ytTrackTimer); ytTrackTimer = null; }
        if (ytPlayer && typeof ytPlayer.destroy === "function") {
          try { ytPlayer.destroy(); } catch {}
        }
        ytPlayer = null;
      }

      function syncModalMetadata(seg) {
        activeItemId = seg.id;
        mTitle.textContent = seg.segment_title || "(Untitled memory)";
        mSub.textContent = `${seg.reel_label} · ${seg.start_time} → ${seg.end_time} (${formatDur(seg.end_sec - seg.start_sec)}) · Part of a full reel — playback continues into the next clip`;
        if (seg.youtube_id) {
          mYtLink.href = `https://www.youtube.com/watch?v=${seg.youtube_id}&t=${seg.start_sec}s`;
          mYtLink.hidden = false;
        }
        if (typeof updateModalFavButton === "function") updateModalFavButton(seg);
        if (!mEditForm.contains(document.activeElement)) {
          mInTitle.value = seg.segment_title;
          mInYear.value = seg.estimated_year;
          mInPeople.value = seg.people;
          mInTags.value = seg.tags;
          mInNotes.value = seg.notes;
          renderModalChips(seg.people);
          mSaveMsg.textContent = "";
          mSaveMsg.className = "save-msg";
        }
      }

      function attachSceneTracker(iframeEl, reelFile) {
        clearSceneTracker();
        const initPlayer = () => {
          if (!document.body.contains(iframeEl) || !window.YT || !window.YT.Player) return;
          ytPlayer = new window.YT.Player(iframeEl, {
            events: {
              onStateChange: (ev) => {
                if (ev.data === window.YT.PlayerState.PLAYING) {
                  if (ytTrackTimer) clearInterval(ytTrackTimer);
                  ytTrackTimer = setInterval(() => {
                    if (!ytPlayer || typeof ytPlayer.getCurrentTime !== "function") return;
                    const t = ytPlayer.getCurrentTime();
                    const seg = items.find((x) => x.reel_file === reelFile && t >= x.start_sec && t < x.end_sec);
                    if (seg && seg.id !== activeItemId) {
                      syncModalMetadata(seg);
                    }
                  }, 500);
                } else if (ytTrackTimer) {
                  clearInterval(ytTrackTimer);
                  ytTrackTimer = null;
                }
              }
            }
          });
        };
        if (window.YT && window.YT.Player) {
          initPlayer();
        } else {
          if (!document.getElementById("yt-iframe-api")) {
            const tag = document.createElement("script");
            tag.id = "yt-iframe-api";
            tag.src = "https://www.youtube.com/iframe_api";
            document.head.appendChild(tag);
          }
          const prevReady = window.onYouTubeIframeAPIReady;
          window.onYouTubeIframeAPIReady = () => {
            if (typeof prevReady === "function") prevReady();
            initPlayer();
          };
        }
      }

      function closeModal() {
        clearSceneTracker();
        mPlayerArea.innerHTML = ""; // stops YouTube playback cleanly
        activeItemId = null;
        modal.close();
      }

      // Wire controls
      searchInput.addEventListener("input", () => {
        searchQuery = searchInput.value.trim().toLowerCase();
        render();
      });
      sortSelect.addEventListener("change", () => {
        sortMode = sortSelect.value;
        render();
      });
      matchModeBtn.addEventListener("click", () => {
        matchMode = matchMode === "ALL" ? "ANY" : "ALL";
        matchModeBtn.textContent = `Match: ${matchMode}`;
        render();
      });
      document.getElementById("clear-filters-btn").addEventListener("click", () => {
        selectedPeople.clear();
        selectedTopics.clear();
        selectedPeriods.clear();
        searchQuery = "";
        searchInput.value = "";
        document.querySelectorAll("#topic-strip button").forEach(b => b.classList.remove("active"));
        render();
      });
      document.querySelectorAll("#topic-strip button").forEach(btn => {
        btn.addEventListener("click", (e) => {
          const t = btn.dataset.topic;
          if (t === "favorites") selectedPeople.clear();
          if (e.shiftKey) {
            if (selectedTopics.has(t)) {
              selectedTopics.delete(t);
              btn.classList.remove("active");
            } else {
              selectedTopics.add(t);
              btn.classList.add("active");
            }
          } else {
            const wasOnly = selectedTopics.size === 1 && selectedTopics.has(t);
            selectedTopics.clear();
            document.querySelectorAll("#topic-strip button").forEach(b => b.classList.remove("active"));
            if (!wasOnly) {
              selectedTopics.add(t);
              btn.classList.add("active");
            }
          }
          if (!e.shiftKey && autoCollapseChk && autoCollapseChk.checked) collapseFiltersArea();
          render();
        });
      });
      toggleFiltersBtn.addEventListener("click", () => {
        const hidden = allFiltersArea.style.display === "none";
        allFiltersArea.style.display = hidden ? "" : "none";
        toggleFiltersBtn.textContent = hidden ? "▲ Hide Filters" : "▼ Show Filters";
      });

      // Gentle falling snow animation (non-blocking)
      (() => {
        const cvs = document.createElement("canvas");
        cvs.style.cssText = "position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:9999;";
        document.body.appendChild(cvs);
        const ctx = cvs.getContext("2d");
        let w = 0, h = 0;
        const resize = () => {
          w = cvs.width = window.innerWidth;
          h = cvs.height = window.innerHeight;
        };
        resize();
        window.addEventListener("resize", resize);
        const flakes = Array.from({ length: 55 }, () => ({
          x: Math.random() * (w || 1200),
          y: Math.random() * (h || 800),
          r: 1.2 + Math.random() * 2.6,
          vy: 0.45 + Math.random() * 1.05,
          vx: (Math.random() - 0.5) * 0.45,
          a: 0.25 + Math.random() * 0.55,
        }));
        function tick() {
          ctx.clearRect(0, 0, w, h);
          for (const f of flakes) {
            f.y += f.vy;
            f.x += f.vx + Math.sin(f.y * 0.015) * 0.22;
            if (f.y > h + 6) { f.y = -6; f.x = Math.random() * w; }
            if (f.x > w + 6) f.x = -6;
            if (f.x < -6) f.x = w + 6;
            ctx.beginPath();
            ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
            ctx.fillStyle = `rgba(255,255,255,${f.a.toFixed(2)})`;
            ctx.fill();
          }
          requestAnimationFrame(tick);
        }
        requestAnimationFrame(tick);
      })();

      document.getElementById("m-close").addEventListener("click", closeModal);
      modal.addEventListener("cancel", () => { mPlayerArea.innerHTML = ""; activeItemId = null; });
      modal.addEventListener("click", (e) => { if (e.target === modal) closeModal(); });

      mStarBtn.addEventListener("click", () => {
        const it = items.find(x => x.id === activeItemId);
        if (it) toggleFavorite(it);
      });
      mInPeople.addEventListener("input", () => renderModalChips(mInPeople.value));

      document.getElementById("m-prev").addEventListener("click", () => {
        const i = visibleIds.indexOf(activeItemId);
        if (i > 0) openModal(visibleIds[i - 1], !mEditForm.hidden);
      });
      document.getElementById("m-next").addEventListener("click", () => {
        const i = visibleIds.indexOf(activeItemId);
        if (i >= 0 && i + 1 < visibleIds.length) openModal(visibleIds[i + 1], !mEditForm.hidden);
      });

      const EDIT_VERIFIED_KEY = "ohlsen_edit_verified";
      function ensureEditVerified() {
        if (localStorage.getItem(EDIT_VERIFIED_KEY) === "1") return true;
        const ans = window.prompt(
          "Family check to edit memories:\nWhat was Ralph Ohlsen's middle name, OR what was Grandma Sessler's first name?"
        );
        if (ans === null) return false;
        const norm = ans.trim().toLowerCase();
        if (norm === "lawrence" || norm === "virginia") {
          localStorage.setItem(EDIT_VERIFIED_KEY, "1");
          return true;
        }
        window.alert("Sorry, that doesn't match. Editing is limited to family members.");
        return false;
      }

      if (mAutoSaveChk) {
        mAutoSaveChk.addEventListener("change", () => {
          if (mAutoSaveChk.checked && !ensureEditVerified()) {
            mAutoSaveChk.checked = false;
          }
        });
      }

      mEditForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!ensureEditVerified()) return;
        const it = items.find(x => x.id === activeItemId);
        if (!it) return;

        const updates = {
          segment_title: mInTitle.value.trim(),
          estimated_year: mInYear.value.trim(),
          people: parsePeopleList(mInPeople.value).join(", "),
          tags: mInTags.value.trim(),
          notes: mInNotes.value.trim(),
        };
        const passcode = cfg.requiresPasscode ? mInPasscode.value.trim() : "";
        if (cfg.requiresPasscode && passcode) {
          localStorage.setItem(PASSCODE_KEY, passcode);
        }

        Object.assign(it, updates);
        mTitle.textContent = it.segment_title || `${it.reel_label} (${it.start_time})`;

        const edits = loadJsonStorage(LOCAL_EDITS_KEY, {});
        edits[it.id] = Object.assign({}, edits[it.id], updates);
        saveJsonStorage(LOCAL_EDITS_KEY, edits);

        if (!apiUrl) {
          mSaveMsg.textContent = "Saved in browser ✓ (connect Google Sheet to share with family)";
          mSaveMsg.className = "save-msg ok";
          render();
          return;
        }

        mSaveBtn.disabled = true;
        mSaveMsg.textContent = "Saving to Family Sheet...";
        mSaveMsg.className = "save-msg";
        try {
          const payload = Object.assign({
            action: "update",
            reel_file: it.reel_file,
            start_time: it.start_time,
            passcode,
          }, updates);
          const res = await fetch(apiUrl, {
            method: "POST",
            headers: { "Content-Type": "text/plain;charset=utf-8" },
            body: JSON.stringify(payload),
          });
          const data = await res.json();
          if (data && data.ok) {
            mSaveMsg.textContent = "Saved to Family Sheet ✓ Everyone will see this!";
            mSaveMsg.className = "save-msg ok";
            render();
          } else {
            mSaveMsg.textContent = (data && data.error) || "Could not save to Google Sheet.";
            mSaveMsg.className = "save-msg err";
          }
        } catch (err) {
          mSaveMsg.textContent = "Network error — saved locally in browser.";
          mSaveMsg.className = "save-msg err";
        } finally {
          mSaveBtn.disabled = false;
        }
      });

      syncFromSheet();
    })();
  </script>
</body>
</html>
"""


def build_site(base_dir: Path, kept_rows: list[dict[str, str]], site_dir: Path) -> None:
    if site_dir.exists():
        # Preserve user's config.js if they already pasted their Google Sheet URL!
        existing_cfg = (site_dir / "config.js").read_text(encoding="utf-8") if (site_dir / "config.js").exists() else None
    else:
        existing_cfg = None
    site_dir.mkdir(parents=True, exist_ok=True)
    thumbs_out = site_dir / "thumbnails"
    if thumbs_out.exists():
        shutil.rmtree(thumbs_out)
    thumbs_out.mkdir(parents=True)

    payload: list[dict[str, object]] = []
    missing_thumbs = 0
    for r in kept_rows:
        src_thumb = base_dir / Path(r["thumbnail_path"])
        thumb_name = Path(r["thumbnail_path"]).name
        if src_thumb.exists():
            shutil.copy2(src_thumb, thumbs_out / thumb_name)
        else:
            missing_thumbs += 1
        payload.append(
            {
                "reel_file": r["reel_file"],
                "youtube_id": r.get("youtube_id", ""),
                "start_time": r["start_time"],
                "end_time": r["end_time"],
                "thumbnail": f"thumbnails/{thumb_name}",
                "estimated_year": r.get("estimated_year", ""),
                "people": r.get("people", ""),
                "segment_title": r.get("segment_title", ""),
                "tags": r.get("tags", ""),
                "notes": r.get("notes", ""),
                "favorite_count": int(r.get("favorite_count") or 0),
            }
        )

    embedded_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html_text = SITE_HTML_TEMPLATE.replace("__EMBEDDED_JSON__", embedded_json)
    (site_dir / "index.html").write_text(html_text, encoding="utf-8")

    cfg_path = site_dir / "config.js"
    if existing_cfg is not None:
        cfg_path.write_text(existing_cfg, encoding="utf-8")
    else:
        cfg_path.write_text(CONFIG_JS_TEMPLATE, encoding="utf-8")
    (site_dir / ".nojekyll").write_text("", encoding="utf-8")

    total_mb = sum(p.stat().st_size for p in site_dir.rglob("*") if p.is_file()) / (1024 * 1024)
    print(f"[ok] Built site/ ({len(payload)} memories, {missing_thumbs} missing thumbs, {total_mb:.2f} MB) -> {site_dir}")


def main() -> None:
    default_base = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Build Phase 2 deliverables: YouTube chapters, OFM static site, and Google Sheet backend."
    )
    parser.add_argument("--base-dir", type=Path, default=default_base)
    parser.add_argument("--csv", type=Path, default=None)
    args = parser.parse_args()

    base_dir = args.base_dir.resolve()
    csv_path = (args.csv or (base_dir / "timeline" / "master_timeline.csv")).resolve()
    if not csv_path.exists():
        sys.exit(f"CSV not found: {csv_path}")

    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            sys.exit(f"Empty CSV header: {csv_path}")
        missing = [c for c in EXPECTED_BASE_COLS if c not in reader.fieldnames]
        if missing:
            sys.exit(f"CSV missing required column(s): {missing}")
        all_rows = [dict(r) for r in reader]

    normalize_youtube_ids_per_reel(all_rows)
    kept_rows = [r for r in all_rows if is_kept(r.get("keep", "yes"))]
    print(f"Loaded {len(all_rows)} rows ({len(kept_rows)} kept) from {csv_path.name}")

    build_chapters(kept_rows, base_dir / "chapters")
    build_google_sheets_bundle(kept_rows, base_dir / "google_sheets")
    build_site(base_dir, kept_rows, base_dir / "site")


if __name__ == "__main__":
    main()
