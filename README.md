# hyroxdb

A scraper for `results.hyrox.com` that downloads every finisher's result
(including per-station splits) into a local SQLite database so the data
is easy to query, sort, and analyze.

Status: **discovery spike**. Schema and crawler not implemented yet — we
need a few sample HTML pages first to confirm the markup.

## Why this layout

`results.hyrox.com` runs on the race-results.com platform. Pages are mostly
server-rendered HTML with URL params like `?page=ranking&event=<id>` for
ranking lists and `?content=detail&idp=<id>` for individual athletes. A
landing page exists per season (`/season-8/`, `/season-7/`, ...), so the
crawler is designed to be season-agnostic — point it at any season URL.

The site appears to gate some traffic (the season landing page returns 403
without a real browser fingerprint). We use Playwright to drive a real
Chromium for discovery + cookie warmup, then fall back to plain httpx for
the high-volume per-page crawl once we have a working session.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

## Step 1 — run the discovery spike

This dumps three pages (season landing, one ranking list, one athlete
detail) plus a JSON summary of what was found. We use the output to design
parsers and the DB schema.

```bash
python scripts/spike.py --season season-8 --out spike/samples
```

If `--headed` helps you debug, add it. Outputs land in `spike/samples/`
(gitignored). Once it's run, share `summary.json` and the three HTML files
back so we can wire up parsing.

## Quick lookup for one athlete

Once setup is done, you can fetch the most recent N results for any name:

```bash
python scripts/lookup.py --name "WEI HUI ENG" --last 2
```

Output lands in `spike/lookup/matches.json` plus raw HTML for every page
visited (useful for tightening the parsers if matching fails).

## Planned next steps

1. Confirm the URL conventions + table structure from spike output.
2. SQLAlchemy schema: `events`, `divisions`, `athletes`, `results`, `splits`.
3. `hyroxdb discover --season season-8` — enumerate event IDs.
4. `hyroxdb crawl --season season-8` — incremental, resumable crawl.
5. `hyroxdb export --format parquet` — export for notebooks.

## Sandbox note

This repository was bootstrapped in an environment without outbound
access to `results.hyrox.com`, so the spike could not run here. The
spike script is designed to run on your machine and ships its findings
back as files in `spike/samples/`.
