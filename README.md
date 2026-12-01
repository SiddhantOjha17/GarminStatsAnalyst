# Garmin insights: a local dashboard + coach chat

A website that runs **on your own computer** and turns your Garmin data into baselines, trends, pattern detection,
recommendations and a coach you can ask questions. Your data never leaves your machine; the only outbound traffic is the optional AI
coach, which sends your question, your profile and *computed* summaries to the Anthropic API (never a raw dump).

## Quick start (macOS / Linux)
1. Install **uv** (a Python manager): `brew install uv` (or `curl -LsSf https://astral.sh/uv/install.sh | sh`).
2. In this folder run **`./run.sh`** and open **http://127.0.0.1:8000**. It sets everything up on first run.
3. Follow the on-screen guide: request your data from Garmin (garmin.com → Account → Data Management → *Export Your Data*),
   then upload the zip(s) on **Data & sync**, without unzipping. You'll see progress and a summary of what was found.

Windows: `uv sync`, then `uv run uvicorn app.main:app --host 127.0.0.1 --port 8000`.

Optional extras
* **AI coach and weekly review:** put an `ANTHROPIC_API_KEY` in `.env` (a template is created for you). A chat question costs roughly
  3 cents and a weekly review about 5; a hard daily cap (`LLM_DAILY_BUDGET_USD`, default $1) stops all AI calls once reached.
  Without a key everything else works.
* **Keep it fresh:** `uv run python -m app.ingest.garmin_sync login` once (handles MFA, the password isn't stored), then use
  **Refresh data**. This uses an unofficial library that Garmin can break; importing a new export always works as a fallback.

## Sharing this with someone
`scripts/package.sh` builds `share/garmin-insights.zip`: the code and the built web interface, **without** your data, `.env`, API keys,
login tokens or databases (a test checks this). The recipient needs only `uv`: unzip, run `./run.sh`, upload their own export.
Importing real data into a copy that has demo data removes the demo first, so nothing blends.

## What the importer does with an export
* Reads only the health folder (`DI_CONNECT`); orders, consent history, profile and social files are never opened.
* Daily stats, sleep, HRV, readiness and VO2 max from the JSON files; **workouts from the FIT files** (real sport names, Garmin training
  load, heart-rate-zone time); duplicates between devices are merged. Several zips (Garmin splits big exports) can be uploaded together.
* Copes with exports it hasn't seen: every field is optional, an odd record is skipped and counted instead of aborting the import, and a
  "what I found" report lists which metrics are present or missing and what that means for the insights.
* Tested on one real export plus synthetic variants (different layouts, missing files, older flat formats, two devices). Different devices
  report different metrics; the report tells you what yours provides.

## What the analytics do (and don't claim)
* Personal baselines: the median/robust spread of your previous 60 days (never including the day being judged).
* HRV: 7-night mean of ln(HRV) vs a 60-night ±0.75 SD band. Trend, not single nights.
* Load: EWMA acute:chronic, weekly ramp %, monotony/strain, easy/moderate/hard split, hidden until there is enough regular training.
* **Patterns:** driver→outcome tests at lags 0–3 days with trends and weekday effects removed, Spearman ρ with an autocorrelation-corrected
  sample size, **Benjamini-Hochberg FDR across all tests**, at least 30 paired days, definitional pairs excluded. Plus weekday effects,
  change-points (PELT) and a multi-signal illness/overreach flag.
* Every insight shows n, effect size, confidence and caveats. This is one person's observational data: **associations, not proof**.
  Not medical advice.
* Recommendations come from deterministic rules (`backend/app/coach/rules.py`); the AI explains them, it doesn't invent numbers.
* Click any small **i** in the app for what a stat means. That text lives in `backend/app/glossary.py` and reads its numbers from
  `backend/app/analytics/constants.py`, the same constants the analysis uses, so explanations can't drift from behaviour.

## Development
Frontend with hot reload: `cd frontend && pnpm install && pnpm dev` (proxies `/api` to :8000; open http://localhost:5173).
Tests: `uv run pytest`. Planted effects must be recovered, null data must give (almost) no findings, a trend alone must not create a
correlation, whole upload flows run against synthetic export zips, and the AI paths run against a scripted fake client.

## Known limits
* `garminconnect` is unofficial and can break when Garmin changes its login or endpoints.
* Wrist heart rate is poor for lifting and intervals, so the intensity split is approximate for those.
* Short histories (under about a month) give few patterns; the app says so rather than guessing.
