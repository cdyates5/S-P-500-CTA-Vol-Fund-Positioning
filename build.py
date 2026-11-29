#!/usr/bin/env python3
"""
Build both systematic-positioning dashboards into ./public for GitHub Pages.

Runs each model (which fetches fresh SPX data via spxdata.py: Yahoo -> FRED fallback), injects
the freshly computed JSON into its single-file template, and writes the self-contained HTML.
Also writes a small index.html landing page with the current readings + last-refresh time,
public/status.json (machine-readable freshness), and a summary table on the Actions run page.

Fails loudly (non-zero exit, nothing published) if the data is older than MAX_STALE_DAYS, so a
broken data feed turns the run red instead of silently serving stale charts.

Run locally:  python build.py
In CI:        invoked by .github/workflows/refresh.yml on a weekly schedule.
"""
import subprocess, json, sys, datetime, os, pathlib

ROOT = pathlib.Path(__file__).resolve().parent
PUB = ROOT / 'public'
PUB.mkdir(exist_ok=True)

# Newest bar may be at most this many calendar days old at build time. 5 covers a normal Friday-night
# run (0-1), a Monday manual run (3) and a Tuesday after a long weekend (4); a dead feed is >5.
MAX_STALE_DAYS = int(os.environ.get('MAX_STALE_DAYS', '5'))

# (label, model script, data file it writes, template, output filename, snapshot reading fn)
JOBS = [
    {
        'name': 'S&P 500 · CTA Trend Positioning',
        'script': 'build_cta.py', 'data': 'data.json',
        'template': 'template_cta.html', 'out': 'sp500_cta_positioning.html',
        'reading': lambda s, m: f"Net {s['net_pct']:+.0f}% of max long · ${s['net_bn']:+.0f}bn · "
                                f"{s['regime']} · {int(round(s['percentile_10y']))}th pctile (10y) · vol {s['ann_vol']:.1f}%",
    },
    {
        'name': 'S&P 500 · Vol-Control Positioning',
        'script': 'build_vol.py', 'data': 'data_vol.json',
        'template': 'template_vol.html', 'out': 'sp500_volcontrol_positioning.html',
        'reading': lambda s, m: f"Implied exposure {s['exp_pct']:.0f}% · ${s['notional_bn']:.0f}bn · "
                                f"{s['regime']} · {int(round(s['percentile_10y']))}th pctile (10y) · realised vol {s['rvol']:.1f}%",
    },
]


def run_job(job):
    print(f"\n=== {job['name']}: running {job['script']} ===", flush=True)
    subprocess.run([sys.executable, job['script']], cwd=ROOT, check=True)
    data = (ROOT / job['data']).read_text()
    tpl = (ROOT / job['template']).read_text()
    if tpl.count('__DATA__') != 1:
        raise SystemExit(f"template {job['template']} must contain exactly one __DATA__ placeholder")
    d = json.loads(data)
    s, m = d['snapshot'], d['meta']
    # Freshness guard: refuse to publish old data. A failed run leaves the previously deployed
    # dashboards live and turns the run red (GitHub emails you) instead of quietly serving a stale
    # chart under a fresh "last refreshed" stamp.
    today = datetime.datetime.now(datetime.timezone.utc).date()
    age = (today - datetime.date.fromisoformat(m['as_of'])).days
    if age > MAX_STALE_DAYS:
        raise SystemExit(f"STALE DATA: {job['name']} is as of {m['as_of']}, {age} days before today ({today}); "
                         f"limit is {MAX_STALE_DAYS}. Not publishing - the last good dashboards stay live. "
                         f"See the [spxdata] lines above for why no fresh data came back.")
    (PUB / job['out']).write_text(tpl.replace('__DATA__', data))
    reading = job['reading'](s, m)
    print(f"    wrote public/{job['out']}  (as_of {m['as_of']}, {age}d old, via {m['source']})  ->  {reading}", flush=True)
    return {'name': job['name'], 'out': job['out'], 'as_of': m['as_of'], 'source': m['source'],
            'age_days': age, 'reading': reading}


def write_index(results, refreshed):
    sources = ' / '.join(sorted({r['source'] for r in results}))
    cards = "\n".join(f"""
      <a class="card" href="{r['out']}">
        <div class="c-top"><span class="c-name">{r['name']}</span><span class="c-asof">data {r['as_of']}</span></div>
        <div class="c-read">{r['reading']}</div>
        <div class="c-open">Open dashboard &rarr;</div>
      </a>""" for r in results)
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Systematic Positioning Dashboards</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&display=swap" rel="stylesheet">
<style>
  :root{{--bg:#fbfaf6;--panel:#fff;--ink:#16181d;--mut:#5b6675;--dim:#8893a3;--faint:#aeb7c4;
    --line:#e7e3d8;--acc:#ea580c;--acc2:#c2410c;--mono:'IBM Plex Mono',monospace;--disp:'Space Grotesk',system-ui,sans-serif;}}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:var(--bg);color:var(--ink);font-family:var(--disp);padding:48px 22px;line-height:1.5;
    -webkit-font-smoothing:antialiased}}
  .wrap{{max-width:760px;margin:0 auto}}
  .eyebrow{{font-family:var(--mono);font-size:11px;letter-spacing:.16em;text-transform:uppercase;color:var(--acc2);margin-bottom:10px}}
  h1{{font-size:30px;font-weight:600;letter-spacing:-.02em;margin-bottom:8px}}
  .sub{{color:var(--mut);font-size:14.5px;max-width:620px;margin-bottom:6px}}
  .refreshed{{font-family:var(--mono);font-size:11.5px;color:var(--dim);margin-bottom:30px}}
  .cards{{display:grid;gap:14px}}
  .card{{display:block;background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:20px 22px;
    text-decoration:none;color:inherit;transition:border-color .15s,transform .15s,box-shadow .15s}}
  .card:hover{{border-color:var(--acc);transform:translateY(-2px);box-shadow:0 8px 26px rgba(22,24,29,.07)}}
  .c-top{{display:flex;justify-content:space-between;align-items:baseline;gap:12px;margin-bottom:9px}}
  .c-name{{font-size:18px;font-weight:600;letter-spacing:-.01em}}
  .c-asof{{font-family:var(--mono);font-size:10.5px;color:var(--faint);white-space:nowrap}}
  .c-read{{font-family:var(--mono);font-size:12.5px;color:var(--mut);margin-bottom:12px}}
  .c-open{{font-family:var(--mono);font-size:11.5px;color:var(--acc2);font-weight:600}}
  .foot{{margin-top:34px;font-family:var(--mono);font-size:10.5px;color:var(--faint);line-height:1.6;
    border-top:1px solid var(--line);padding-top:16px}}
</style></head><body><div class="wrap">
  <div class="eyebrow">Systematic Flow Monitor</div>
  <h1>S&amp;P 500 Positioning Dashboards</h1>
  <div class="sub">Self-contained reconstructions of systematic-fund equity positioning. Rebuilt automatically each week from fresh market data.</div>
  <div class="refreshed">Last refreshed: {refreshed}</div>
  <div class="cards">{cards}
  </div>
  <div class="foot">Independent quantitative reconstructions for research and educational use only; not investment advice, and not affiliated with any third-party research provider. Data via {sources}.</div>
</div></body></html>"""
    (PUB / 'index.html').write_text(html)
    print(f"\n    wrote public/index.html", flush=True)


def warnings_for(results):
    """Non-fatal oddities worth surfacing on the run page (GitHub shows ::warning:: lines as annotations)."""
    out = []
    if any('FRED' in r['source'] for r in results):
        out.append('Yahoo Finance was unavailable, so FRED was used: ~10y of history and the latest close can lag a day.')
    if len({r['as_of'] for r in results}) > 1:
        out.append('The two dashboards ended up with different "data as of" dates: ' +
                   ', '.join(f"{r['out']} {r['as_of']}" for r in results))
    return out


def write_status(results, now, warns):
    """public/status.json - lets you (or a monitor) check freshness without opening a dashboard."""
    status = {
        'generated_utc': now.isoformat(timespec='seconds'),
        'max_stale_days': MAX_STALE_DAYS,
        'warnings': warns,
        'dashboards': [{k: r[k] for k in ('name', 'out', 'as_of', 'age_days', 'source', 'reading')} for r in results],
    }
    (PUB / 'status.json').write_text(json.dumps(status, indent=2) + '\n')
    print("    wrote public/status.json", flush=True)


def write_step_summary(results, refreshed, warns):
    """Markdown table on the Actions run page (only when running under GitHub Actions)."""
    path = os.environ.get('GITHUB_STEP_SUMMARY')
    if not path:
        return
    rows = "\n".join(f"| {r['name']} | {r['as_of']} | {r['age_days']}d | {r['source']} | {r['reading']} |" for r in results)
    md = (f"### Dashboards rebuilt {refreshed}\n\n"
          f"| Dashboard | Data as of | Age | Source | Reading |\n|---|---|---|---|---|\n{rows}\n")
    for w in warns:
        md += f"\n> :warning: {w}\n"
    with open(path, 'a', encoding='utf-8') as f:
        f.write(md)


def main():
    results = [run_job(j) for j in JOBS]
    now = datetime.datetime.now(datetime.timezone.utc)
    refreshed = now.strftime('%Y-%m-%d %H:%M UTC')
    warns = warnings_for(results)
    for w in warns:
        print(f"::warning title=Dashboard data::{w}", flush=True)
    write_index(results, refreshed)
    write_status(results, now, warns)
    write_step_summary(results, refreshed, warns)
    print(f"\nBuild complete: {len(results)} dashboards + index  ->  {PUB}", flush=True)


if __name__ == '__main__':
    main()
