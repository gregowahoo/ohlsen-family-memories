# Ohlsen Family Memories — 5-Minute Google Sheet Backend Setup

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
