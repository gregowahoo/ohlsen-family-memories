#!/usr/bin/env python3
"""
Build a self-contained, offline-friendly visual CSV review editor (HTML)
so you can tag Ohlsen Family Memories scenes right next to their thumbnails
instead of editing a raw spreadsheet blindly.

Features:
    - Double-click timeline/review_editor.html directly (file://), no server needed.
    - Every scene shows its 600x400 thumbnail beside Keep, Title, Year, People,
      and timestamp (click thumbnail to zoom).
    - One-shot "Apply YouTube ID to whole reel" and "Fill blank years" per reel.
    - One-click "Copy prev" button to copy Year & People from the previous scene.
    - Clickable People chips auto-built from names you have already typed.
    - Auto-saves every edit to browser localStorage; Export CSV downloads a clean
      master_timeline.csv with the exact 9 required columns.
    - Load CSV button lets you import an updated CSV (e.g. after running
      tag_thumbnails_vlm.py).

Usage:
    python scripts\\build_review_editor.py
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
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

HTML_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Ohlsen Family Memories — Visual Timeline Editor</title>
  <style>
    :root {
      color-scheme: light dark;
      --bg: #f3f5f8;
      --surface: #ffffff;
      --surface-2: #f8fafc;
      --text: #18202c;
      --muted: #5b6676;
      --border: #d5dce6;
      --accent: #0b63ce;
      --accent-soft: #e6f0fc;
      --ok: #1a7f37;
      --ok-soft: #e6f4ea;
      --warn: #9a6700;
      --warn-soft: #fff4d6;
      --danger: #b42318;
      --shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
      --radius: 10px;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #0d1117;
        --surface: #161b22;
        --surface-2: #1c222b;
        --text: #e6edf3;
        --muted: #8b949e;
        --border: #30363d;
        --accent: #58a6ff;
        --accent-soft: #132842;
        --ok: #3fb950;
        --ok-soft: #12291a;
        --warn: #d29922;
        --warn-soft: #2e2410;
        --danger: #f85149;
        --shadow: 0 1px 3px rgba(0, 0, 0, 0.4);
      }
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.4;
    }
    .topbar {
      position: sticky;
      top: 0;
      z-index: 20;
      background: var(--surface);
      border-bottom: 1px solid var(--border);
      box-shadow: var(--shadow);
      padding: 12px 20px;
    }
    .topbar-inner {
      max-width: 1320px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .title-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }
    h1 {
      margin: 0;
      font-size: 1.2rem;
      font-weight: 700;
      letter-spacing: -0.01em;
    }
    .save-status {
      font-size: 0.82rem;
      color: var(--ok);
      font-weight: 500;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }
    button, .btn {
      font: inherit;
      font-size: 0.86rem;
      font-weight: 600;
      padding: 6px 12px;
      border-radius: 7px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    button:hover, .btn:hover { border-color: var(--accent); }
    button.primary {
      background: var(--accent);
      color: #fff;
      border-color: var(--accent);
    }
    button.primary:hover { filter: brightness(1.06); }
    button.small {
      font-size: 0.78rem;
      padding: 4px 8px;
      font-weight: 600;
    }
    .controls-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px;
    }
    select, input[type="text"], input[type="search"] {
      font: inherit;
      font-size: 0.88rem;
      padding: 6px 10px;
      border-radius: 7px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
    }
    select:focus, input:focus {
      outline: 2px solid var(--accent);
      outline-offset: 1px;
      border-color: var(--accent);
    }
    .search-box { flex: 1 1 200px; min-width: 180px; }
    .filter-pills {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .pill-btn {
      font-size: 0.8rem;
      padding: 4px 10px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--muted);
      font-weight: 600;
    }
    .pill-btn.active {
      background: var(--accent-soft);
      color: var(--accent);
      border-color: var(--accent);
    }
    .stats-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      font-size: 0.8rem;
      color: var(--muted);
      font-variant-numeric: tabular-nums;
    }
    .stats-bar strong { color: var(--text); }
    .banner {
      max-width: 1320px;
      margin: 14px auto 0;
      padding: 10px 16px;
      border-radius: var(--radius);
      background: var(--warn-soft);
      color: var(--warn);
      border: 1px solid var(--warn);
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      font-size: 0.88rem;
    }
    .banner[hidden] { display: none; }
    main {
      max-width: 1320px;
      margin: 16px auto 60px;
      padding: 0 20px;
      display: flex;
      flex-direction: column;
      gap: 24px;
    }
    .reel-section {
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .reel-header {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 12px 16px;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      box-shadow: var(--shadow);
    }
    .reel-title-group {
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .reel-name {
      font-weight: 700;
      font-size: 1.05rem;
    }
    .reel-sub {
      color: var(--muted);
      font-size: 0.8rem;
      font-variant-numeric: tabular-nums;
    }
    .reel-tools {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }
    .reel-tools input { width: 170px; font-size: 0.82rem; padding: 5px 8px; }
    .reel-tools input.yr-in { width: 105px; }
    .card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      box-shadow: var(--shadow);
      display: grid;
      grid-template-columns: 300px minmax(0, 1fr);
      overflow: hidden;
      transition: opacity 0.15s ease;
    }
    .card.skipped {
      opacity: 0.56;
      background: var(--surface-2);
    }
    @media (max-width: 900px) {
      .card { grid-template-columns: 1fr; }
    }
    .thumb-wrap {
      position: relative;
      background: #000;
      cursor: zoom-in;
      display: flex;
      align-items: center;
      justify-content: center;
      aspect-ratio: 3 / 2;
    }
    .thumb-wrap img {
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }
    .ts-overlay {
      position: absolute;
      left: 8px;
      bottom: 8px;
      background: rgba(0, 0, 0, 0.78);
      color: #fff;
      padding: 3px 8px;
      border-radius: 5px;
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
      font-size: 0.78rem;
      pointer-events: none;
    }
    .idx-overlay {
      position: absolute;
      left: 8px;
      top: 8px;
      background: rgba(0, 0, 0, 0.72);
      color: #fff;
      padding: 2px 7px;
      border-radius: 5px;
      font-size: 0.75rem;
      font-weight: 700;
      pointer-events: none;
    }
    .dur-overlay {
      position: absolute;
      right: 8px;
      bottom: 8px;
      background: rgba(0, 0, 0, 0.72);
      color: #e6edf3;
      padding: 3px 7px;
      border-radius: 5px;
      font-size: 0.75rem;
      font-variant-numeric: tabular-nums;
      pointer-events: none;
    }
    .fields {
      padding: 12px 16px;
      display: flex;
      flex-direction: column;
      gap: 10px;
      justify-content: space-between;
      min-width: 0;
    }
    .fields-top {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }
    .keep-label {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-size: 0.86rem;
      font-weight: 600;
      cursor: pointer;
      user-select: none;
    }
    .keep-label input {
      width: 17px;
      height: 17px;
      accent-color: var(--ok);
      cursor: pointer;
    }
    .row-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
    }
    .field-grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 130px;
      gap: 10px;
    }
    @media (max-width: 680px) {
      .field-grid { grid-template-columns: 1fr; }
    }
    .field {
      display: flex;
      flex-direction: column;
      gap: 4px;
      min-width: 0;
    }
    .field label {
      font-size: 0.75rem;
      font-weight: 600;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.03em;
    }
    .field input { width: 100%; min-width: 0; }
    .people-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 135px;
      gap: 10px;
    }
    @media (max-width: 680px) {
      .people-row { grid-template-columns: 1fr; }
    }
    .chip-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
      align-items: center;
    }
    .person-chip {
      font-size: 0.74rem;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--muted);
      cursor: pointer;
      font-weight: 500;
    }
    .person-chip.on {
      background: var(--ok-soft);
      color: var(--ok);
      border-color: var(--ok);
      font-weight: 600;
    }
    .hint {
      font-size: 0.76rem;
      color: var(--muted);
    }
    .empty-state {
      text-align: center;
      padding: 48px 20px;
      background: var(--surface);
      border: 1px dashed var(--border);
      border-radius: var(--radius);
      color: var(--muted);
    }
    dialog#lightbox {
      padding: 0;
      border: none;
      border-radius: 10px;
      background: #000;
      max-width: 92vw;
      max-height: 92vh;
      box-shadow: 0 12px 48px rgba(0, 0, 0, 0.65);
    }
    dialog#lightbox::backdrop {
      background: rgba(0, 0, 0, 0.78);
    }
    dialog#lightbox img {
      display: block;
      max-width: 92vw;
      max-height: 82vh;
      width: auto;
      height: auto;
    }
    dialog#player-dialog {
      padding: 0;
      border: 1px solid #30363d;
      border-radius: 12px;
      background: #0d1117;
      color: #e6edf3;
      width: min(980px, 94vw);
      max-height: 94vh;
      overflow: auto;
      box-shadow: 0 18px 60px rgba(0, 0, 0, 0.72);
    }
    dialog#player-dialog::backdrop {
      background: rgba(0, 0, 0, 0.8);
    }
    .player-head {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      padding: 10px 14px;
      background: #161b22;
      border-bottom: 1px solid #30363d;
    }
    .player-title {
      font-weight: 700;
      font-size: 0.95rem;
    }
    .player-sub {
      color: #8b949e;
      font-size: 0.8rem;
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    }
    .player-video-wrap {
      background: #000;
      display: flex;
      justify-content: center;
      align-items: center;
    }
    .player-video-wrap video {
      width: 100%;
      max-height: 62vh;
      display: block;
      background: #000;
    }
    .player-controls {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 10px 14px;
      background: #161b22;
      border-top: 1px solid #30363d;
      font-size: 0.84rem;
    }
    .player-controls button, .player-controls select {
      background: #21262d;
      color: #e6edf3;
      border-color: #30363d;
    }
    .player-edit {
      padding: 12px 14px;
      display: grid;
      grid-template-columns: minmax(0, 1fr) 140px;
      gap: 10px;
      background: #0d1117;
      border-top: 1px solid #30363d;
    }
    .player-edit .span-2 { grid-column: 1 / -1; }
    .player-edit label {
      font-size: 0.72rem;
      font-weight: 600;
      color: #8b949e;
      text-transform: uppercase;
      display: block;
      margin-bottom: 4px;
    }
    .player-edit input {
      width: 100%;
      background: #161b22;
      color: #e6edf3;
      border-color: #30363d;
    }
    @media (max-width: 680px) {
      .player-edit { grid-template-columns: 1fr; }
    }
    .play-chip {
      position: absolute;
      right: 8px;
      top: 8px;
      background: rgba(11, 99, 206, 0.92);
      color: #fff;
      border: none;
      border-radius: 6px;
      padding: 3px 9px;
      font-size: 0.76rem;
      font-weight: 700;
      cursor: pointer;
    }
    .play-chip:hover { background: #1d74e2; }
    .lb-bar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 8px 14px;
      color: #e6edf3;
      font-size: 0.86rem;
      background: #161b22;
      gap: 12px;
    }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="title-row">
        <div>
          <h1>Ohlsen Family Memories — Visual Timeline Editor</h1>
          <div class="stats-bar" id="stats-bar" aria-live="polite"></div>
        </div>
        <div class="actions">
          <span class="save-status" id="save-status">Ready</span>
          <label class="btn" title="Load an updated master_timeline.csv (e.g. after running VLM draft tagging)">
            Load CSV
            <input id="csv-file-input" type="file" accept=".csv,text/csv" hidden>
          </label>
          <button type="button" id="reset-btn" title="Discard browser edits and reload the embedded CSV">Reset</button>
          <button type="button" class="primary" id="export-btn">Export CSV</button>
        </div>
      </div>

      <div class="controls-row">
        <select id="reel-select" aria-label="Filter by reel"></select>
        <input type="search" id="search-input" class="search-box" placeholder="Search title, person, year, time..." aria-label="Search scenes">
        <div class="filter-pills" role="group" aria-label="Status filter">
          <button type="button" class="pill-btn active" data-filter="all">All</button>
          <button type="button" class="pill-btn" data-filter="keep">Keep</button>
          <button type="button" class="pill-btn" data-filter="needs-title">Needs Title</button>
          <button type="button" class="pill-btn" data-filter="needs-year">Needs Year</button>
          <button type="button" class="pill-btn" data-filter="skipped">Skipped</button>
        </div>
      </div>
    </div>
  </header>

  <div class="banner" id="newer-banner" hidden>
    <span>A newer embedded <code>master_timeline.csv</code> was detected than your saved browser draft.</span>
    <div class="actions">
      <button type="button" class="small" id="keep-draft-btn">Keep my browser draft</button>
      <button type="button" class="small primary" id="load-embedded-btn">Load newer CSV</button>
    </div>
  </div>

  <main id="app"></main>

  <dialog id="lightbox">
    <img id="lb-img" src="" alt="Zoomed scene thumbnail">
    <div class="lb-bar">
      <span id="lb-caption"></span>
      <button type="button" class="small" id="lb-close">Close (Esc)</button>
    </div>
  </dialog>

  <dialog id="player-dialog">
    <div class="player-head">
      <div>
        <div class="player-title" id="pl-title">Clip Preview</div>
        <div class="player-sub" id="pl-sub"></div>
      </div>
      <div class="actions">
        <select id="pl-quality" aria-label="Video source quality" class="small">
          <option value="960p">Fast preview (960p)</option>
          <option value="1440p">Full quality (1440p)</option>
        </select>
        <button type="button" class="small" id="pl-close">Close (Esc)</button>
      </div>
    </div>
    <div class="player-video-wrap">
      <video id="pl-video" controls preload="metadata" playsinline></video>
    </div>
    <div class="player-controls">
      <div class="actions">
        <button type="button" class="small" id="pl-replay">↺ Replay clip</button>
        <button type="button" class="small" id="pl-prev">← Prev scene</button>
        <button type="button" class="small" id="pl-next">Next scene →</button>
      </div>
      <label class="keep-label" style="color:#e6edf3;font-size:0.8rem;">
        <input type="checkbox" id="pl-auto-pause" checked>
        Stop at clip end
      </label>
    </div>
    <div class="player-edit">
      <div>
        <label for="pl-seg-title">Segment Title</label>
        <input type="text" id="pl-seg-title" placeholder="Describe what happens in this clip">
      </div>
      <div>
        <label for="pl-year">Estimated Year</label>
        <input type="text" id="pl-year" placeholder="e.g., c. 1968">
      </div>
      <div class="span-2">
        <label for="pl-people">People (comma-separated)</label>
        <input type="text" id="pl-people" placeholder="e.g., Mom, Dad, Dotty, Bill">
      </div>
    </div>
  </dialog>

  <script id="embedded-data" type="application/json">__EMBEDDED_JSON__</script>
  <script>
    (() => {
      const COLS = [
        "reel_file",
        "youtube_id",
        "start_time",
        "end_time",
        "thumbnail_path",
        "estimated_year",
        "people",
        "segment_title",
        "keep"
      ];
      const CORE_PEOPLE_ORDER = [
        "Cathie", "Mary", "Greg", "Chris", "Tom", "Bill", "Jeanne", "Dotty",
        "Mom", "Dad",
        "Grandma Sessler", "Grandpa Sessler", "Grandma Daly", "Grandpa Daly"
      ];
      const DEFAULT_PEOPLE = [
        ...CORE_PEOPLE_ORDER,
        "Aunt Barbara", "Aunt Dinny", "Aunt Georgia", "Aunt Mary", "Aunt Patty",
        "Uncle Bob", "Uncle Ed Bower", "Uncle Ed Reily", "Uncle Jim Daly", "Uncle Loyd",
        "Bud", "Buddy Bower", "Chuck", "Nancy Nista"
      ];
      const embedded = JSON.parse(document.getElementById("embedded-data").textContent);
      const PORTABLE_THUMBS_ONLY = Boolean(embedded.portableThumbsOnly);
      const THUMB_PREFIX = embedded.thumbPrefix ?? "../";
      const EXPORT_FILENAME = embedded.exportFilename || "master_timeline.csv";
      const STORAGE_KEY = embedded.storageKey || "ohlsen_timeline_editor_v1";

      let rows = [];
      let activeReel = "ALL";
      let activeFilter = "all";
      let searchQuery = "";
      let saveTimer = null;

      const appEl = document.getElementById("app");
      const statsBar = document.getElementById("stats-bar");
      const saveStatus = document.getElementById("save-status");
      const reelSelect = document.getElementById("reel-select");
      const searchInput = document.getElementById("search-input");
      const newerBanner = document.getElementById("newer-banner");
      const lightbox = document.getElementById("lightbox");
      const lbImg = document.getElementById("lb-img");
      const lbCaption = document.getElementById("lb-caption");
      const playerDialog = document.getElementById("player-dialog");
      const plVideo = document.getElementById("pl-video");
      const plTitle = document.getElementById("pl-title");
      const plSub = document.getElementById("pl-sub");
      const plQuality = document.getElementById("pl-quality");
      const plAutoPause = document.getElementById("pl-auto-pause");
      const plSegTitle = document.getElementById("pl-seg-title");
      const plYear = document.getElementById("pl-year");
      const plPeople = document.getElementById("pl-people");
      let activePlayerIdx = -1;
      let activePlayerEndSec = 0;
      let activePlayerStartSec = 0;

      function videoSrcForReel(reelFile, quality) {
        if (quality === "960p") {
          const baseName = reelFile.replace(/_1440p\.mp4$/i, ".mp4");
          return "../" + encodeURIComponent(baseName);
        }
        return "../1440p/" + encodeURIComponent(reelFile);
      }

      function openPlayer(idx) {
        if (idx < 0 || idx >= rows.length) return;
        const r = rows[idx];
        activePlayerIdx = idx;
        activePlayerStartSec = hmsToSec(r.start_time);
        activePlayerEndSec = hmsToSec(r.end_time);

        const reelRows = rows.filter(x => x.reel_file === r.reel_file);
        const sceneNum = reelRows.indexOf(r) + 1;
        plTitle.textContent = `${reelLabel(r.reel_file)} · Scene #${sceneNum}` + (r.segment_title.trim() ? ` — ${r.segment_title}` : "");
        plSub.textContent = `${r.start_time} → ${r.end_time} (${formatDur(activePlayerEndSec - activePlayerStartSec)})`;
        plSegTitle.value = r.segment_title;
        plYear.value = r.estimated_year;
        plPeople.value = r.people;

        const targetSrc = videoSrcForReel(r.reel_file, plQuality.value);
        const curSrcAttr = plVideo.getAttribute("data-base-src") || "";
        const seekAndPlay = () => {
          try {
            plVideo.currentTime = activePlayerStartSec;
          } catch {}
          plVideo.play().catch(() => {});
        };
        if (curSrcAttr !== targetSrc) {
          plVideo.setAttribute("data-base-src", targetSrc);
          plVideo.src = targetSrc;
          plVideo.addEventListener("loadedmetadata", seekAndPlay, { once: true });
        } else {
          seekAndPlay();
        }
        if (!playerDialog.open) playerDialog.showModal();
      }

      function reelLabel(filename) {
        const m = /^(Reel_\d+)/i.exec(filename || "");
        return m ? m[1].replace("_", " ") : (filename || "Unknown");
      }

      function thumbSrc(relPath) {
        if (!relPath) return "";
        const normalized = relPath.replace(/\\/g, "/").replace(/^\/+/, "");
        return THUMB_PREFIX + normalized;
      }

      function hmsToSec(s) {
        const parts = String(s || "0:0:0").split(":").map(Number);
        if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
        if (parts.length === 2) return parts[0] * 60 + parts[1];
        return Number(parts[0]) || 0;
      }

      function formatDur(sec) {
        sec = Math.max(0, Math.round(sec));
        const m = Math.floor(sec / 60);
        const s = sec % 60;
        return m > 0 ? `${m}m ${String(s).padStart(2, "0")}s` : `${s}s`;
      }

      function extractYoutubeId(raw) {
        const v = String(raw || "").trim();
        if (!v) return "";
        const patterns = [
          /[?&]v=([A-Za-z0-9_-]{11})/,
          /youtu\.be\/([A-Za-z0-9_-]{11})/,
          /youtube\.com\/shorts\/([A-Za-z0-9_-]{11})/,
          /youtube\.com\/embed\/([A-Za-z0-9_-]{11})/
        ];
        for (const re of patterns) {
          const m = re.exec(v);
          if (m) return m[1];
        }
        return v;
      }

      function isKept(val) {
        const v = String(val ?? "yes").trim().toLowerCase();
        return !["no", "false", "0", "n"].includes(v);
      }

      function parsePeopleList(str) {
        return String(str || "")
          .split(/[,;]+/)
          .map(s => s.trim())
          .filter(Boolean);
      }

      function personSortKey(name) {
        const low = name.toLowerCase();
        const coreIdx = CORE_PEOPLE_ORDER.findIndex(p => p.toLowerCase() === low);
        if (coreIdx >= 0) return [0, coreIdx, low];
        if (low.startsWith("aunt ")) return [1, 0, low];
        if (low.startsWith("uncle ")) return [2, 0, low];
        return [3, 0, low];
      }

      function collectKnownPeople() {
        const seen = new Map();
        for (const p of DEFAULT_PEOPLE) {
          seen.set(p.toLowerCase(), p);
        }
        for (const r of rows) {
          for (const p of parsePeopleList(r.people)) {
            const low = p.toLowerCase();
            if (!seen.has(low)) seen.set(low, p);
          }
        }
        return [...seen.values()].sort((a, b) => {
          const ka = personSortKey(a);
          const kb = personSortKey(b);
          if (ka[0] !== kb[0]) return ka[0] - kb[0];
          if (ka[1] !== kb[1]) return ka[1] - kb[1];
          return ka[2].localeCompare(kb[2]);
        });
      }

      function saveLocal() {
        clearTimeout(saveTimer);
        saveStatus.textContent = "Saving...";
        saveTimer = setTimeout(() => {
          try {
            localStorage.setItem(STORAGE_KEY, JSON.stringify({
              hash: embedded.hash,
              savedAt: new Date().toISOString(),
              rows
            }));
            const t = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
            saveStatus.textContent = `Saved locally ${t}`;
          } catch (err) {
            saveStatus.textContent = "Auto-save unavailable (export CSV to save)";
          }
        }, 250);
      }

      function normalizeRow(r) {
        const out = {};
        for (const c of COLS) out[c] = String(r[c] ?? "");
        if (!out.keep.trim()) out.keep = "yes";
        return out;
      }

      function loadInitial() {
        const raw = localStorage.getItem(STORAGE_KEY);
        if (raw) {
          try {
            const parsed = JSON.parse(raw);
            if (Array.isArray(parsed.rows) && parsed.rows.length > 0) {
              rows = parsed.rows.map(normalizeRow);
              if (parsed.hash && parsed.hash !== embedded.hash) {
                newerBanner.hidden = false;
              }
              saveStatus.textContent = "Restored browser draft";
              return;
            }
          } catch {}
        }
        rows = embedded.rows.map(normalizeRow);
        saveStatus.textContent = "Loaded embedded CSV";
      }

      function parseCsvText(text) {
        const out = [];
        let row = [];
        let cur = "";
        let inQuotes = false;
        for (let i = 0; i < text.length; i++) {
          const ch = text[i];
          const next = text[i + 1];
          if (inQuotes) {
            if (ch === '"' && next === '"') {
              cur += '"';
              i++;
            } else if (ch === '"') {
              inQuotes = false;
            } else {
              cur += ch;
            }
          } else {
            if (ch === '"') {
              inQuotes = true;
            } else if (ch === ",") {
              row.push(cur);
              cur = "";
            } else if (ch === "\r" && next === "\n") {
              row.push(cur);
              out.push(row);
              row = [];
              cur = "";
              i++;
            } else if (ch === "\n" || ch === "\r") {
              row.push(cur);
              out.push(row);
              row = [];
              cur = "";
            } else {
              cur += ch;
            }
          }
        }
        if (cur.length > 0 || row.length > 0) {
          row.push(cur);
          out.push(row);
        }
        if (out.length === 0) return [];
        const headers = out[0].map(h => h.replace(/^\uFEFF/, "").trim());
        const records = [];
        for (let r = 1; r < out.length; r++) {
          if (out[r].length === 1 && !out[r][0].trim()) continue;
          const obj = {};
          for (let c = 0; c < headers.length; c++) {
            obj[headers[c]] = out[r][c] ?? "";
          }
          records.push(normalizeRow(obj));
        }
        return records;
      }

      function csvCell(v) {
        const s = String(v ?? "");
        if (/[",\r\n]/.test(s)) {
          return '"' + s.replace(/"/g, '""') + '"';
        }
        return s;
      }

      function exportCsv() {
        const lines = [COLS.join(",")];
        for (const r of rows) {
          lines.push(COLS.map(c => csvCell(r[c])).join(","));
        }
        const blob = new Blob([lines.join("\r\n") + "\r\n"], { type: "text/csv;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = EXPORT_FILENAME;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        saveStatus.textContent = `Exported ${EXPORT_FILENAME}`;
      }

      function updateStats() {
        const total = rows.length;
        const kept = rows.filter(r => isKept(r.keep)).length;
        const titled = rows.filter(r => r.segment_title.trim()).length;
        const dated = rows.filter(r => r.estimated_year.trim()).length;
        const yt = rows.filter(r => r.youtube_id.trim()).length;
        statsBar.innerHTML =
          `<span><strong>${total}</strong> scenes</span>` +
          `<span><strong>${kept}</strong> kept</span>` +
          `<span><strong>${titled}</strong>/${total} titled</span>` +
          `<span><strong>${dated}</strong>/${total} dated</span>` +
          `<span><strong>${yt}</strong>/${total} YouTube IDs</span>`;
      }

      function buildReelDropdown() {
        const reelMap = new Map();
        for (const r of rows) {
          if (!reelMap.has(r.reel_file)) reelMap.set(r.reel_file, { total: 0, titled: 0 });
          const st = reelMap.get(r.reel_file);
          st.total++;
          if (r.segment_title.trim()) st.titled++;
        }
        const prev = activeReel;
        reelSelect.innerHTML = "";
        const allOpt = document.createElement("option");
        allOpt.value = "ALL";
        allOpt.textContent = `All Reels (${rows.length} scenes)`;
        reelSelect.appendChild(allOpt);
        for (const [file, st] of reelMap.entries()) {
          const opt = document.createElement("option");
          opt.value = file;
          opt.textContent = `${reelLabel(file)} (${st.titled}/${st.total} titled)`;
          reelSelect.appendChild(opt);
        }
        reelSelect.value = reelMap.has(prev) ? prev : "ALL";
        activeReel = reelSelect.value;
      }

      function rowMatches(r) {
        if (activeReel !== "ALL" && r.reel_file !== activeReel) return false;
        const kept = isKept(r.keep);
        if (activeFilter === "keep" && !kept) return false;
        if (activeFilter === "skipped" && kept) return false;
        if (activeFilter === "needs-title" && (!kept || r.segment_title.trim())) return false;
        if (activeFilter === "needs-year" && (!kept || r.estimated_year.trim())) return false;
        if (searchQuery) {
          const hay = [
            r.reel_file,
            reelLabel(r.reel_file),
            r.segment_title,
            r.estimated_year,
            r.people,
            r.start_time,
            r.youtube_id
          ].join(" ").toLowerCase();
          if (!hay.includes(searchQuery)) return false;
        }
        return true;
      }

      function syncChipStates(container, peopleStr) {
        const current = new Set(parsePeopleList(peopleStr).map(p => p.toLowerCase()));
        container.querySelectorAll(".person-chip").forEach(btn => {
          btn.classList.toggle("on", current.has(btn.dataset.person.toLowerCase()));
        });
      }

      function render() {
        updateStats();
        buildReelDropdown();
        const knownPeople = collectKnownPeople();
        const groups = new Map();
        const reelSceneNum = new Map();

        rows.forEach((r, idx) => {
          const sn = (reelSceneNum.get(r.reel_file) || 0) + 1;
          reelSceneNum.set(r.reel_file, sn);
          if (!rowMatches(r)) return;
          if (!groups.has(r.reel_file)) groups.set(r.reel_file, []);
          groups.get(r.reel_file).push({ row: r, idx, sceneNum: sn });
        });

        appEl.innerHTML = "";
        if (groups.size === 0) {
          const empty = document.createElement("div");
          empty.className = "empty-state";
          empty.textContent = "No scenes match your current filter.";
          appEl.appendChild(empty);
          return;
        }

        for (const [reelFile, items] of groups.entries()) {
          const allReelIndices = [];
          rows.forEach((r, i) => { if (r.reel_file === reelFile) allReelIndices.push(i); });
          const firstRow = rows[allReelIndices[0]];
          const lastRow = rows[allReelIndices[allReelIndices.length - 1]];

          const section = document.createElement("section");
          section.className = "reel-section";

          const header = document.createElement("div");
          header.className = "reel-header";

          const titleGroup = document.createElement("div");
          titleGroup.className = "reel-title-group";
          const nameEl = document.createElement("div");
          nameEl.className = "reel-name";
          nameEl.textContent = reelLabel(reelFile);
          const subEl = document.createElement("div");
          subEl.className = "reel-sub";
          subEl.textContent = `${reelFile} · ${allReelIndices.length} scene(s) · 00:00:00 → ${lastRow.end_time}`;
          titleGroup.append(nameEl, subEl);

          const tools = document.createElement("div");
          tools.className = "reel-tools";

          const ytInput = document.createElement("input");
          ytInput.type = "text";
          ytInput.placeholder = "YouTube URL or ID";
          ytInput.value = firstRow.youtube_id;
          ytInput.setAttribute("aria-label", `YouTube ID for ${reelLabel(reelFile)}`);

          const ytApply = document.createElement("button");
          ytApply.type = "button";
          ytApply.className = "small";
          ytApply.textContent = "Apply ID to reel";
          ytApply.addEventListener("click", () => {
            const cleanId = extractYoutubeId(ytInput.value);
            ytInput.value = cleanId;
            for (const i of allReelIndices) rows[i].youtube_id = cleanId;
            saveLocal();
            render();
          });

          const yrInput = document.createElement("input");
          yrInput.type = "text";
          yrInput.className = "yr-in";
          yrInput.placeholder = "Reel year";
          yrInput.setAttribute("aria-label", `Fill blank years for ${reelLabel(reelFile)}`);

          const yrApply = document.createElement("button");
          yrApply.type = "button";
          yrApply.className = "small";
          yrApply.textContent = "Fill blank years";
          yrApply.addEventListener("click", () => {
            const val = yrInput.value.trim();
            if (!val) return;
            for (const i of allReelIndices) {
              if (!rows[i].estimated_year.trim()) rows[i].estimated_year = val;
            }
            saveLocal();
            render();
          });

          tools.append(ytInput, ytApply, yrInput, yrApply);
          header.append(titleGroup, tools);
          section.appendChild(header);

          for (const { row, idx, sceneNum } of items) {
            const card = document.createElement("article");
            card.className = "card" + (isKept(row.keep) ? "" : " skipped");
            card.dataset.idx = String(idx);

            const thumbWrap = document.createElement("div");
            thumbWrap.className = "thumb-wrap";
            const img = document.createElement("img");
            img.src = thumbSrc(row.thumbnail_path);
            img.alt = `${reelLabel(reelFile)} scene ${sceneNum} at ${row.start_time}`;
            img.loading = "lazy";
            img.decoding = "async";

            const idxBadge = document.createElement("span");
            idxBadge.className = "idx-overlay";
            idxBadge.textContent = `#${sceneNum}`;

            const tsBadge = document.createElement("span");
            tsBadge.className = "ts-overlay";
            tsBadge.textContent = `${row.start_time} → ${row.end_time}`;

            const durBadge = document.createElement("span");
            durBadge.className = "dur-overlay";
            durBadge.textContent = formatDur(hmsToSec(row.end_time) - hmsToSec(row.start_time));

            const openZoom = () => {
              lbImg.src = thumbSrc(row.thumbnail_path);
              lbCaption.textContent = `${reelLabel(reelFile)} · Scene #${sceneNum} · ${row.start_time} → ${row.end_time}` +
                (row.segment_title.trim() ? ` — ${row.segment_title}` : "");
              lightbox.showModal();
            };

            if (!PORTABLE_THUMBS_ONLY) {
              const playBadge = document.createElement("button");
              playBadge.type = "button";
              playBadge.className = "play-chip";
              playBadge.textContent = "▶ Play";
              playBadge.title = "Play this clip right here";
              playBadge.addEventListener("click", (e) => {
                e.stopPropagation();
                openPlayer(idx);
              });
              thumbWrap.append(img, idxBadge, playBadge, tsBadge, durBadge);
              thumbWrap.addEventListener("click", () => openPlayer(idx));
            } else {
              thumbWrap.append(img, idxBadge, tsBadge, durBadge);
              thumbWrap.addEventListener("click", openZoom);
            }

            const fields = document.createElement("div");
            fields.className = "fields";

            const topBar = document.createElement("div");
            topBar.className = "fields-top";

            const keepLabel = document.createElement("label");
            keepLabel.className = "keep-label";
            const keepChk = document.createElement("input");
            keepChk.type = "checkbox";
            keepChk.checked = isKept(row.keep);
            const keepText = document.createElement("span");
            keepText.textContent = keepChk.checked ? "Keep in archive" : "Skipped (keep=no)";
            keepChk.addEventListener("change", () => {
              row.keep = keepChk.checked ? "yes" : "no";
              card.classList.toggle("skipped", !keepChk.checked);
              keepText.textContent = keepChk.checked ? "Keep in archive" : "Skipped (keep=no)";
              updateStats();
              saveLocal();
            });
            keepLabel.append(keepChk, keepText);

            const rowActions = document.createElement("div");
            rowActions.className = "row-actions";
            if (!PORTABLE_THUMBS_ONLY) {
              const playBtn = document.createElement("button");
              playBtn.type = "button";
              playBtn.className = "small primary";
              playBtn.textContent = "▶ Play clip";
              playBtn.addEventListener("click", () => openPlayer(idx));
              rowActions.appendChild(playBtn);
            }
            const zoomBtn = document.createElement("button");
            zoomBtn.type = "button";
            zoomBtn.className = "small";
            zoomBtn.textContent = "Zoom thumb";
            zoomBtn.addEventListener("click", openZoom);
            rowActions.appendChild(zoomBtn);
            if (idx > 0 && rows[idx - 1].reel_file === row.reel_file) {
              const copyPrevBtn = document.createElement("button");
              copyPrevBtn.type = "button";
              copyPrevBtn.className = "small";
              copyPrevBtn.title = "Copy estimated year and people from the scene directly above";
              copyPrevBtn.textContent = "Copy prev ↑";
              copyPrevBtn.addEventListener("click", () => {
                const prev = rows[idx - 1];
                row.estimated_year = prev.estimated_year;
                row.people = prev.people;
                yearIn.value = row.estimated_year;
                peopleIn.value = row.people;
                if (chipBar) syncChipStates(chipBar, row.people);
                updateStats();
                saveLocal();
              });
              rowActions.appendChild(copyPrevBtn);
            }
            topBar.append(keepLabel, rowActions);

            const fieldGrid = document.createElement("div");
            fieldGrid.className = "field-grid";

            const titleField = document.createElement("div");
            titleField.className = "field";
            const titleLbl = document.createElement("label");
            titleLbl.textContent = "Segment Title";
            const titleIn = document.createElement("input");
            titleIn.type = "text";
            titleIn.className = "title-input";
            titleIn.placeholder = "e.g., Kids playing in snowy backyard (Enter = next scene)";
            titleIn.value = row.segment_title;
            titleIn.addEventListener("input", () => {
              row.segment_title = titleIn.value;
              updateStats();
              saveLocal();
            });
            titleIn.addEventListener("keydown", (e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                const allTitleInputs = [...appEl.querySelectorAll(".title-input")];
                const pos = allTitleInputs.indexOf(titleIn);
                if (pos >= 0 && pos + 1 < allTitleInputs.length) {
                  allTitleInputs[pos + 1].focus();
                  allTitleInputs[pos + 1].scrollIntoView({ behavior: "smooth", block: "center" });
                }
              }
            });
            titleField.append(titleLbl, titleIn);

            const yearField = document.createElement("div");
            yearField.className = "field";
            const yearLbl = document.createElement("label");
            yearLbl.textContent = "Estimated Year";
            const yearIn = document.createElement("input");
            yearIn.type = "text";
            yearIn.placeholder = "e.g., c. 1968";
            yearIn.value = row.estimated_year;
            yearIn.addEventListener("input", () => {
              row.estimated_year = yearIn.value;
              updateStats();
              saveLocal();
            });
            yearField.append(yearLbl, yearIn);

            fieldGrid.append(titleField, yearField);

            const peopleRow = document.createElement("div");
            peopleRow.className = "people-row";

            const peopleField = document.createElement("div");
            peopleField.className = "field";
            const peopleLbl = document.createElement("label");
            peopleLbl.textContent = "People (comma-separated)";
            const peopleIn = document.createElement("input");
            peopleIn.type = "text";
            peopleIn.placeholder = "e.g., Mom, Dad, Greg";
            peopleIn.value = row.people;
            peopleField.append(peopleLbl, peopleIn);

            const ytField = document.createElement("div");
            ytField.className = "field";
            const ytLbl = document.createElement("label");
            ytLbl.textContent = "YouTube ID";
            const rowYtIn = document.createElement("input");
            rowYtIn.type = "text";
            rowYtIn.placeholder = "11-char ID";
            rowYtIn.value = row.youtube_id;
            rowYtIn.addEventListener("change", () => {
              row.youtube_id = extractYoutubeId(rowYtIn.value);
              rowYtIn.value = row.youtube_id;
              updateStats();
              saveLocal();
            });
            ytField.append(ytLbl, rowYtIn);

            peopleRow.append(peopleField, ytField);

            let chipBar = null;
            if (knownPeople.length > 0) {
              chipBar = document.createElement("div");
              chipBar.className = "chip-bar";
              for (const personName of knownPeople) {
                const chip = document.createElement("button");
                chip.type = "button";
                chip.className = "person-chip";
                chip.dataset.person = personName;
                chip.textContent = personName;
                chip.addEventListener("click", () => {
                  const list = parsePeopleList(row.people);
                  const low = personName.toLowerCase();
                  const existingIdx = list.findIndex(p => p.toLowerCase() === low);
                  if (existingIdx >= 0) {
                    list.splice(existingIdx, 1);
                  } else {
                    list.push(personName);
                  }
                  row.people = list.join(", ");
                  peopleIn.value = row.people;
                  syncChipStates(chipBar, row.people);
                  saveLocal();
                });
                chipBar.appendChild(chip);
              }
              syncChipStates(chipBar, row.people);
            }

            peopleIn.addEventListener("input", () => {
              row.people = peopleIn.value;
              if (chipBar) syncChipStates(chipBar, row.people);
              saveLocal();
            });

            fields.append(topBar, fieldGrid, peopleRow);
            if (chipBar) fields.appendChild(chipBar);
            if (PORTABLE_THUMBS_ONLY) {
              const pHint = document.createElement("div");
              pHint.className = "hint";
              pHint.textContent = "Click any thumbnail to zoom · Videos stay on Greg's PC (export CSV when done).";
              fields.appendChild(pHint);
            }

            card.append(thumbWrap, fields);
            section.appendChild(card);
          }

          appEl.appendChild(section);
        }
      }

      // Wire top controls
      reelSelect.addEventListener("change", () => {
        activeReel = reelSelect.value;
        render();
        window.scrollTo({ top: 0, behavior: "smooth" });
      });

      searchInput.addEventListener("input", () => {
        searchQuery = searchInput.value.trim().toLowerCase();
        render();
      });

      document.querySelectorAll(".pill-btn").forEach(btn => {
        btn.addEventListener("click", () => {
          document.querySelectorAll(".pill-btn").forEach(b => b.classList.remove("active"));
          btn.classList.add("active");
          activeFilter = btn.dataset.filter;
          render();
        });
      });

      document.getElementById("export-btn").addEventListener("click", exportCsv);

      document.getElementById("reset-btn").addEventListener("click", () => {
        if (!confirm("Discard your browser-saved edits and reload the embedded master_timeline.csv?")) return;
        localStorage.removeItem(STORAGE_KEY);
        rows = embedded.rows.map(normalizeRow);
        newerBanner.hidden = true;
        saveStatus.textContent = "Reset to embedded CSV";
        render();
      });

      document.getElementById("csv-file-input").addEventListener("change", async (e) => {
        const file = e.target.files?.[0];
        if (!file) return;
        const text = await file.text();
        const parsed = parseCsvText(text);
        if (parsed.length === 0) {
          alert("Could not read any rows from that CSV file.");
          e.target.value = "";
          return;
        }
        rows = parsed;
        newerBanner.hidden = true;
        saveLocal();
        saveStatus.textContent = `Loaded ${file.name}`;
        render();
        e.target.value = "";
      });

      document.getElementById("keep-draft-btn").addEventListener("click", () => {
        newerBanner.hidden = true;
      });

      document.getElementById("load-embedded-btn").addEventListener("click", () => {
        rows = embedded.rows.map(normalizeRow);
        newerBanner.hidden = true;
        saveLocal();
        saveStatus.textContent = "Loaded newer embedded CSV";
        render();
      });

      document.getElementById("lb-close").addEventListener("click", () => lightbox.close());
      lightbox.addEventListener("click", (e) => {
        if (e.target === lightbox) lightbox.close();
      });

      // Built-in clip player controls
      plVideo.addEventListener("timeupdate", () => {
        if (plAutoPause.checked && activePlayerEndSec > activePlayerStartSec && plVideo.currentTime >= activePlayerEndSec) {
          plVideo.pause();
        }
      });
      plVideo.addEventListener("error", () => {
        if (plQuality.value === "960p" && activePlayerIdx >= 0) {
          plQuality.value = "1440p";
          openPlayer(activePlayerIdx);
        }
      });
      plQuality.addEventListener("change", () => {
        if (activePlayerIdx >= 0) openPlayer(activePlayerIdx);
      });
      document.getElementById("pl-replay").addEventListener("click", () => {
        plVideo.currentTime = activePlayerStartSec;
        plVideo.play().catch(() => {});
      });
      document.getElementById("pl-prev").addEventListener("click", () => {
        if (activePlayerIdx > 0) openPlayer(activePlayerIdx - 1);
      });
      document.getElementById("pl-next").addEventListener("click", () => {
        if (activePlayerIdx >= 0 && activePlayerIdx + 1 < rows.length) openPlayer(activePlayerIdx + 1);
      });
      function syncPlayerField(field, val) {
        if (activePlayerIdx < 0) return;
        rows[activePlayerIdx][field] = val;
        const card = appEl.querySelector(`.card[data-idx="${activePlayerIdx}"]`);
        if (card) {
          if (field === "segment_title") {
            const el = card.querySelector(".title-input");
            if (el) el.value = val;
          } else if (field === "estimated_year") {
            const el = card.querySelector('.field-grid .field:nth-child(2) input');
            if (el) el.value = val;
          } else if (field === "people") {
            const el = card.querySelector('.people-row .field:nth-child(1) input');
            if (el) el.value = val;
            const cb = card.querySelector(".chip-bar");
            if (cb) syncChipStates(cb, val);
          }
        }
        updateStats();
        saveLocal();
      }
      plSegTitle.addEventListener("input", () => syncPlayerField("segment_title", plSegTitle.value));
      plYear.addEventListener("input", () => syncPlayerField("estimated_year", plYear.value));
      plPeople.addEventListener("input", () => syncPlayerField("people", plPeople.value));
      function closePlayer() {
        plVideo.pause();
        playerDialog.close();
      }
      document.getElementById("pl-close").addEventListener("click", closePlayer);
      playerDialog.addEventListener("cancel", () => plVideo.pause());
      playerDialog.addEventListener("click", (e) => {
        if (e.target === playerDialog) closePlayer();
      });

      loadInitial();
      render();
    })();
  </script>
</body>
</html>
"""


def main() -> None:
    default_base = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Generate a self-contained visual HTML editor for master_timeline.csv."
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=default_base / "timeline" / "master_timeline.csv",
        help="Input CSV path (default: timeline\\master_timeline.csv).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=default_base / "timeline" / "review_editor.html",
        help="Output HTML path (default: timeline\\review_editor.html).",
    )
    parser.add_argument(
        "--portable-thumbs-only",
        action="store_true",
        help="Build a shareable thumbnails-only editor (no local MP4 player; thumbs relative to HTML).",
    )
    parser.add_argument(
        "--export-filename",
        type=str,
        default=None,
        help="Default CSV filename downloaded by Export CSV (default: master_timeline.csv).",
    )
    args = parser.parse_args()

    csv_path = args.csv.resolve()
    out_path = args.out.resolve()
    if not csv_path.exists():
        sys.exit(f"CSV file not found: {csv_path}")

    raw_bytes = csv_path.read_bytes()
    csv_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]

    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            sys.exit(f"CSV has no header row: {csv_path}")
        missing = [c for c in EXPECTED_COLUMNS if c not in reader.fieldnames]
        if missing:
            sys.exit(f"CSV missing expected column(s): {missing}")
        rows = [{c: (row.get(c) or "") for c in EXPECTED_COLUMNS} for row in reader]

    export_name = args.export_filename or (
        "master_timeline_mary.csv" if args.portable_thumbs_only else "master_timeline.csv"
    )
    payload = {
        "hash": csv_hash,
        "portableThumbsOnly": bool(args.portable_thumbs_only),
        "thumbPrefix": "" if args.portable_thumbs_only else "../",
        "exportFilename": export_name,
        "storageKey": "ohlsen_timeline_editor_share_v1" if args.portable_thumbs_only else "ohlsen_timeline_editor_v1",
        "rows": rows,
    }
    embedded_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html_text = HTML_TEMPLATE.replace("__EMBEDDED_JSON__", embedded_json)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_text, encoding="utf-8")
    print(f"[ok] Built visual review editor with {len(rows)} row(s): {out_path}")


if __name__ == "__main__":
    main()
