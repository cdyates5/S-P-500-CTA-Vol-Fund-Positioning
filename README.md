# S&P 500 Systematic Positioning Dashboards — auto-refreshing

Two self-contained, single-file HTML dashboards that reconstruct systematic-fund equity positioning:

- **`sp500_cta_positioning.html`** — CTA / trend-following net exposure (multi-horizon momentum, `tanh` sizing, conditional 1-month flow scenarios).
- **`sp500_volcontrol_positioning.html`** — volatility-control / target-vol implied exposure (realised-vol windows, leverage cap, vol-threshold and flow scenarios).

Each file embeds its data at build time and recomputes interactively in the browser (sliders, toggles, overlays) — no live calls, fully portable. A GitHub Actions workflow **rebuilds both from fresh market data every week** and republishes them via GitHub Pages.

## How the refresh works

```
.github/workflows/refresh.yml     Fri 23:17 UTC (after the US close) + Sat 03:43 UTC backup + manual button
 ├─ job: build-deploy
 │    ├─ python build.py
 │    │     ├─ build_cta.py / build_vol.py → spxdata.load_spx() → compute → data*.json
 │    │     ├─ stale-data guard: FAIL (publish nothing) if the newest bar is > 5 days old
 │    │     └─ inject each JSON into its template_*.html → public/*.html + index.html + status.json
 │    └─ upload public/ → deploy to GitHub Pages
 └─ job: keepalive   (runs even if the build failed)
      ├─ re-enables the workflow through the API
      └─ one small heartbeat commit per week → status/heartbeat.txt
```

**Data (`spxdata.py`).** Yahoo Finance first, fetched with a Chrome-impersonating client (`curl_cffi`) because plain scripted requests are routinely rate-limited or blocked from datacenter IPs like GitHub's runners; then plain Yahoo; then FRED as a last resort (about 10 years of history, and each close posts a day late — the run page shows a warning when it is used). Every source is retried with back-off and validated (enough history, no holes or absurd jumps, nothing dated in the future), and a still-forming intraday bar is dropped so a mid-session run never publishes a live price as a close.

**Failure behaviour.** If no fresh data can be fetched the run fails (GitHub emails you), nothing is deployed, and the previous dashboards stay live. Each run also writes a summary table on its run page, and publishes `status.json` next to the dashboards (`https://<user>.github.io/<repo>/status.json`) with the data date and source of each.

## One-time setup

1. **Create a public repo** (free GitHub Pages needs a public repo) and push these files, keeping the layout — the build script and templates expect to sit in the repo root.
2. In the repo: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. Trigger the first build: **Actions → Refresh dashboards → Run workflow** (don't wait for Friday).
4. The dashboards will be live at:
   - `https://<user>.github.io/<repo>/` (landing page)
   - `https://<user>.github.io/<repo>/sp500_cta_positioning.html`
   - `https://<user>.github.io/<repo>/sp500_volcontrol_positioning.html`

## If the dashboards stop updating

Open **Actions → Refresh dashboards** and look at the top of the run list:

| What you see | What it means | Fix |
|---|---|---|
| Yellow banner: *"scheduled workflows have been disabled…inactivity"*, or no runs since the last good one | GitHub pauses scheduled workflows in public repos after 60 days with no repository activity. The `keepalive` job exists to prevent this, but if it ever lapses (e.g. the repo sat untouched before this version was installed) | Click **Enable workflow**, then **Run workflow** |
| Red ✗ run, step **Build dashboards** shows `STALE DATA` | No data source returned a recent bar. The `[spxdata]` lines above it say which sources failed and why | Usually clears by itself (the Saturday backup retries). Re-run later |
| Red ✗ run, a different step | An action or dependency changed | Open the failed step and read the error |
| Green runs but the dashboard looks old | Your browser cached the page | Hard-refresh; check `status.json` for the real data date |

## Run locally

```bash
pip install -r requirements.txt
python build.py            # outputs into ./public/  (open public/index.html)
python spxdata.py          # just test the data fetch
```

## Notes

- **Schedule timing:** GitHub cron is UTC and ignores daylight saving, so `17 23 * * 5` sits 3h (summer) or 2h (winter) after the 16:00 ET close — always post-close. The odd minutes are deliberate: GitHub delays or drops jobs queued at the top of the hour. The Saturday run is an idempotent backup.
- **Pausing it on purpose:** Actions → Refresh dashboards → ⋯ → **Disable workflow**, and **Enable workflow** to resume (nothing runs while it is disabled, so the keepalive cannot undo it).
- **Heartbeat commit:** the weekly `status/heartbeat.txt` commit is what keeps the repo "active" for GitHub's 60-day rule. If your default branch is protected so Actions can't push to it, that step logs a warning and the keepalive falls back to the API call alone.
- **Actions versions:** pinned to Node 24 releases (`checkout@v6`, `setup-python@v6`, `upload-pages-artifact@v5`, `deploy-pages@v5`) — GitHub removed Node 20 from its runners in September 2026. Dependencies are capped below the next major version so a surprise release can't silently break the weekly build.
- **Staleness limit:** `MAX_STALE_DAYS` (default 5) in `build.py`, overridable via the environment.
- **Changing assumptions:** model parameters (capacity/AUM, target vol, leverage cap, smoothing weights) live at the top of `build_cta.py` / `build_vol.py`; the in-browser controls let viewers override most of them per session without rebuilding.
- These are independent reconstructions for research/education only — not investment advice, and not affiliated with any third-party research provider.
