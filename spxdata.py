#!/usr/bin/env python3
"""
Shared S&P 500 (^GSPC) daily-close loader for the dashboard models.

Why this exists
---------------
Both models used to carry a private copy of a plain-urllib Yahoo fetch. Yahoo rate-limits and
blocks datacenter IPs (GitHub-hosted runners included) for clients that don't look like a
browser, and a blocked fetch used to fall straight through to a FRED fallback with no
checks on what came back. The loader now tries, in order:

  1. Yahoo chart API via curl_cffi, impersonating a real Chrome TLS/HTTP2 fingerprint
  2. Yahoo chart API via plain urllib (fine from home/office IPs; a second chance anywhere)
  3. FRED SP500 (fredgraph.csv) - last resort: ~10y of history, and each close posts a day late

Every source is retried with back-off (alternating query1/query2 for Yahoo). Whatever comes
back is validated before use (positive, finite, enough history, no data holes or absurd daily
jumps, nothing dated in the future), and a still-forming intraday bar is dropped so a run during
US trading hours never mistakes a live price for a close.

    from spxdata import load_spx
    spx, source = load_spx()        # pd.Series of closes indexed by trade date, plus a label
"""
import datetime as dt
import io
import json
import sys
import time
import urllib.error
import urllib.request

import numpy as np
import pandas as pd

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/124.0.0.0 Safari/537.36')
YAHOO_HOSTS = ('query1.finance.yahoo.com', 'query2.finance.yahoo.com')
YAHOO_PATH = '/v8/finance/chart/%5EGSPC?range=15y&interval=1d'
FRED_URL = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500'

YAHOO_LABEL = 'Yahoo Finance (^GSPC)'
FRED_LABEL = 'FRED (SP500)'

MIN_OBS = 2000                  # ~8y of trading days. Yahoo returns ~3,780 (15y); FRED ~2,600 (10y)
MAX_ABS_DAILY_LOG_MOVE = 0.30   # largest S&P 500 daily move on record is -22.9% (Oct 1987)
MAX_GAP_DAYS = 10               # longest legitimate closure is a few days; more means a data hole
LIVE_BAR_CUTOFF_ET = dt.time(16, 30)   # US close 16:00 ET + time for the official close to post

_sleep = time.sleep             # indirection so tests can run without waiting


def _log(msg):
    print(f'[spxdata] {msg}', file=sys.stderr, flush=True)


class HttpError(Exception):
    def __init__(self, status, url):
        super().__init__(f'HTTP {status} from {url.split("?")[0]}')
        self.status = status


# ----------------------------------------------------------------------------- transports
def _get_curl_cffi(url, timeout=40):
    from curl_cffi import requests as cr      # ImportError => transport unavailable (not retried)
    r = cr.get(url, impersonate='chrome', timeout=timeout)
    if r.status_code != 200:
        raise HttpError(r.status_code, url)
    return r.content


def _get_urllib(url, timeout=40):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json,text/csv,*/*'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, url) from e


def _retry(fetch, urls, attempts, label, base_sleep=3.0):
    """Call fetch(url) cycling through `urls`, up to `attempts` times, backing off between tries.

    A hard refusal (400/401/403/404) once every URL has been tried is not retried further:
    hammering a block only prolongs it, and the caller's next transport is the real remedy.
    Rate limits (429), 5xx, timeouts and resets are retried with exponential back-off.
    """
    last = None
    for i in range(attempts):
        url = urls[i % len(urls)]
        try:
            return fetch(url)
        except ImportError:
            raise
        except Exception as e:                       # noqa: BLE001 - any failure moves us on
            last = e
            _log(f'{label}: attempt {i + 1}/{attempts} failed - {type(e).__name__}: {str(e)[:160]}')
            if getattr(e, 'status', None) in (400, 401, 403, 404) and i >= len(urls) - 1:
                break
            if i < attempts - 1:
                _sleep(base_sleep * (2 ** i))
    raise last


# ----------------------------------------------------------------------------- parsers
def parse_yahoo(raw):
    d = json.loads(raw)
    chart = d.get('chart') or {}
    if chart.get('error'):
        raise ValueError(f"Yahoo returned an error payload: {chart['error']}")
    r = chart['result'][0]
    ts = r['timestamp']
    cl = r['indicators']['quote'][0]['close']
    # UTC date, not local time: US daily bars are stamped ~14:30 UTC, which is the NEXT calendar
    # day in Australia/Asia - local conversion would date Friday's bar Saturday.
    idx = [dt.datetime.fromtimestamp(t, dt.timezone.utc).date() for t in ts]
    return pd.Series(cl, index=pd.to_datetime(idx), name='SPX', dtype='float64').dropna()


def parse_fred(raw):
    df = pd.read_csv(io.StringIO(raw.decode('utf-8', 'replace')))
    if df.shape[1] < 2:
        raise ValueError('FRED CSV has fewer than two columns')
    df = df.iloc[:, :2]
    df.columns = ['date', 'SPX']
    df['date'] = pd.to_datetime(df['date'], errors='coerce')
    df['SPX'] = pd.to_numeric(df['SPX'], errors='coerce')        # FRED marks holidays as '.'
    s = df.dropna().set_index('date')['SPX'].astype('float64')
    s.name = 'SPX'
    return s


# ----------------------------------------------------------------------------- sources
def _yahoo_urls():
    return [f'https://{h}{YAHOO_PATH}' for h in YAHOO_HOSTS]


def _yahoo_via_curl_cffi():
    return _retry(lambda u: parse_yahoo(_get_curl_cffi(u)), _yahoo_urls(), 3, 'Yahoo/curl_cffi')


def _yahoo_via_urllib():
    return _retry(lambda u: parse_yahoo(_get_urllib(u)), _yahoo_urls(), 3, 'Yahoo/urllib')


def _fred():
    try:
        return _retry(lambda u: parse_fred(_get_curl_cffi(u)), [FRED_URL], 2, 'FRED/curl_cffi')
    except Exception as e:                           # noqa: BLE001
        _log(f'FRED via curl_cffi unavailable ({type(e).__name__}); trying urllib')
        return _retry(lambda u: parse_fred(_get_urllib(u)), [FRED_URL], 3, 'FRED/urllib')


SOURCES = (
    ('Yahoo curl_cffi', YAHOO_LABEL, _yahoo_via_curl_cffi),
    ('Yahoo urllib', YAHOO_LABEL, _yahoo_via_urllib),
    ('FRED', FRED_LABEL, _fred),
)


# ----------------------------------------------------------------------------- checks
def drop_live_bar(s, now=None):
    """Drop the last bar if it is today's US session and the market has not finished closing.

    While the market is open Yahoo's final daily bar is the live price; treating that as a close
    would make a mid-session run quietly publish an intraday number as end-of-day data.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        et = now.astimezone(ZoneInfo('America/New_York'))
    except Exception as e:                           # noqa: BLE001 - no tz database available
        _log(f'could not check for a live intraday bar ({type(e).__name__}); leaving series as is')
        return s
    if len(s) and s.index[-1].date() == et.date() and et.time() < LIVE_BAR_CUTOFF_ET:
        _log(f'dropping still-forming bar for {s.index[-1].date()} (now {et:%H:%M} ET, before the close posts)')
        return s.iloc[:-1]
    return s


def validate(s, source, now=None):
    s = s[~s.index.duplicated(keep='last')].sort_index()
    if len(s) < MIN_OBS:
        raise ValueError(f'{source}: only {len(s)} observations (need >= {MIN_OBS})')
    if not np.isfinite(s.to_numpy()).all() or (s <= 0).any():
        raise ValueError(f'{source}: non-finite or non-positive prices')
    jump = float(np.log(s).diff().abs().max())
    if jump > MAX_ABS_DAILY_LOG_MOVE:
        raise ValueError(f'{source}: implausible daily move of {jump:.0%} (bad print or unit change)')
    gap = int(s.index.to_series().diff().dt.days.max())
    if gap > MAX_GAP_DAYS:
        raise ValueError(f'{source}: {gap}-day hole in the history')
    now = now or dt.datetime.now(dt.timezone.utc)
    if s.index[-1].date() > now.date() + dt.timedelta(days=1):
        raise ValueError(f'{source}: last bar {s.index[-1].date()} is in the future')
    return s


# ----------------------------------------------------------------------------- public API
def load_spx(now=None):
    """Return (closes, source_label). Raises RuntimeError only if every source fails."""
    errors = []
    for name, label, fetch in SOURCES:
        try:
            s = validate(drop_live_bar(fetch(), now), name, now)
        except Exception as e:                       # noqa: BLE001
            errors.append(f'{name}: {type(e).__name__}: {str(e)[:200]}')
            _log(f'{name} failed -> {errors[-1]}')
            continue
        _log(f'OK via {name}: {len(s)} obs, {s.index[0].date()} -> {s.index[-1].date()}')
        if label == FRED_LABEL:
            _log('WARNING: Yahoo was unavailable; using FRED (shorter history, latest close can lag a day)')
        return s, label
    raise RuntimeError('every S&P 500 data source failed:\n  ' + '\n  '.join(errors))


if __name__ == '__main__':
    series, label = load_spx()
    print(f'{label}: {len(series)} obs, last {series.index[-1].date()} = {series.iloc[-1]:.2f}')
