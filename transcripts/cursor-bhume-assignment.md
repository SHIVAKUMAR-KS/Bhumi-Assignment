# Cursor Chat — BhuMe Boundary Take-Home

> **Action required:** Replace this placeholder with your full exported Cursor chat.
> Use **Export chat** in Cursor, paste below, and delete this notice.

---

## How to paste

1. In Cursor, open the chat titled something like *"complete this project and provide updated predictions.geojson"*.
2. Export or copy the **entire** conversation (all user messages and assistant replies).
3. Paste everything below the line `--- PASTE BELOW ---`.
4. Save this file and commit it.

---

## What this chat should contain (summary for reviewers)

If your export is long, reviewers should still see these topics covered:

### 1. Problem setup
- Assignment PDF and starter kit reviewed
- Task: nudge official plot boundaries onto real fields; flag when unsure
- Village: **Vadnerbhairav** (Nashik), 2,457 plots

### 2. Data & environment
- Downloaded bundle from `hiring.bhume.in` into `data/34855_vadnerbhairav_chandavad_nashik/`
- Installed dependencies (geopandas, rasterio, shapely, scipy, etc.)
- Ran baseline `global_median_shift` (median IoU ~0.71 on 6 example truths)

### 3. Solution built
- **`bhume/predict.py`** — prediction pipeline:
  - Global median shift from example truths (dx ≈ −4.4 m, dy ≈ +11.4 m)
  - Per-plot local search (±12 m) aligning polygon edges to `boundaries.tif`
  - Flag when area ratio, edge score, or confidence is weak
  - Confidence from edge score, area ratio, local gain, deviation from global shift
- **`run_predictions.py`** — entry point to generate `predictions.geojson`

### 4. Output & self-score
- **822 corrected**, **1,635 flagged** out of 2,457 plots
- Test page (`hiring.bhume.in/test`):
  - Median IoU **0.836** vs official **0.612**
  - Improvement **+0.209**, 100% of 6 example truths improved
  - Calibration ρ ≈ 0.37 (6 plots — treated as directional only)

### 5. Submission prep
- Confirmed solution is workable and submittable
- 5-minute video walkthrough script provided
- This `transcripts/` folder created for AI log export

---

--- PASTE BELOW ---

_(Paste your full Cursor export here.)_
