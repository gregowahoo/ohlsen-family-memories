/**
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
