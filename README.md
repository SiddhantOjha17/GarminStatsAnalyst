# dbdt: local Garmin Cirqa insights + coach chat

A local-only website that turns your Garmin Cirqa data into baselines, pattern detection, recommendations and a
chat coach. Everything runs on your machine (`127.0.0.1`); the only outbound traffic is the chat calling the
Anthropic API with **computed summaries / tool results** (never a raw database dump).

## Run it

```bash
uv sync                                   # Python 3.13 env (pinned in .python-version)
cd frontend && pnpm install && pnpm build && cd ..
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
# open http://127.0.0.1:8000
```
Frontend dev with hot reload: `cd frontend && pnpm dev` (proxies `/api` to :8000, open http://localhost:5173).

`.env` (git-ignored): `ANTHROPIC_API_KEY=...` enables chat (`CHAT_MODEL` defaults to `claude-sonnet-5-5`).
`GARMIN_API_KEY` is currently unused: Garmin's official API is push-only with no history, so we use the export + the
unofficial `garminconnect` pull instead.

## Getting your data in
1. **History:** garmin.com → Account → Data Management → *Export Your Data*; upload the zip under **Data & sync**
   (or `uv run python -m app.ingest.export_import inspect export.zip` to see what's inside, then `import`).
2. **Live:** `uv run python -m app.ingest.garmin_sync login` once (handles MFA, password is not stored; tokens in
   `~/.garminconnect`), then **Sync now** or let the daily 06:15 sync run while the app is up.
3. **Try first:** *Load demo data* on an empty DB (`DB_PATH=/some/other.db` env var keeps demo and real data apart).

## What the analytics do (and don't claim)
* Personal baselines: 60-day median/MAD robust z-scores (the baseline never includes the day being judged).
* HRV: 7-night mean of ln(HRV) vs 60-night ±0.75 SD band. Trend, not single nights.
* Load: EWMA acute:chronic, weekly ramp %, monotony/strain, easy/moderate/hard split.
* **Patterns:** driver→outcome tests at lags 0–3 days with trend and weekday effects removed, Spearman ρ with
  autocorrelation-corrected sample size, **Benjamini-Hochberg FDR across all tests**, minimum 30 paired days, trivial
  definitional pairs excluded. Plus weekday effects, change-points (PELT), and a multi-signal illness/overreach flag.
* Every insight shows n, effect size, confidence and caveats. It's one person's observational data: **associations,
  not proof**. Not medical advice.
* Recommendations come from deterministic rules (`backend/app/coach/rules.py`); the chat explains them, it doesn't
  invent numbers (it calls read-only tools that run the same analytics).

## Tests
`uv run pytest`: planted effects must be recovered, null data must yield (almost) no findings, trends alone must not
create correlations, ACWR math is checked against hand computation, the API/chat loop run against a scripted fake client.

## Known limits
* The export importer is written against Garmin's common export layout but hasn't seen *your* export yet. Run
  `inspect` and adjust `backend/app/ingest/export_import.py` if fields differ.
* `garminconnect` is unofficial and can break when Garmin changes its login or endpoints.
* The Cirqa has no GPS or screen and fewer metrics than a watch; wrist HR is poor for lifting/intervals.
