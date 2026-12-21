# Ohlsen Family Memories (8mm Restoration)

Family archive webpage, YouTube chapter generator, and standalone Python tooling for the 22 restored 8mm home movie reels.

## Live Site
Published via GitHub Pages from `site/` (with `noindex,nofollow` so search engines do not index it).

## Folder Layout
- `site/` — Self-contained Ohlsen Family Memories webpage (`index.html`, `config.js`, `thumbnails/`)
- `chapters/` — Ready-to-paste `00:00` YouTube chapter descriptions (`Reel_01_chapters.txt` … `Reel_22_chapters.txt` + `ALL_REELS_CHAPTERS.txt`)
- `google_sheets/` — Google Sheet import CSV, Apps Script backend (`Code.gs`), and setup guide (`SETUP_GOOGLE_SHEET.md`)
- `timeline/` — `master_timeline.csv` + local `review_editor.html`
- `scripts/` — Standalone Python tools (`detect_scenes.py`, `match_family_faces.py`, `tag_thumbnails_vlm.py`, `build_review_editor.py`, `merge_csv.py`, `build_phase2.py`)

## Rebuilding After CSV Updates
```powershell
python scripts\build_phase2.py
git add .
git commit -m "Update timeline and site"
git push
```
GitHub Pages redeploys automatically on every push to `main`.
