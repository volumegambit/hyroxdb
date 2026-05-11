"""Discovery spike for results.hyrox.com.

Run this on a machine with outbound internet access. It loads the season
landing page in a real Chromium browser (Playwright), drills one level into
an event ranking list and one athlete detail page, and dumps the raw HTML
plus a JSON summary of what it found.

We use this output to design the parsers and DB schema before writing them.

Usage:
    pip install -r requirements.txt
    python -m playwright install chromium
    python scripts/spike.py --season season-8 --out spike/samples
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse, parse_qs

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout


BASE = "https://results.hyrox.com"


def save(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print(f"  wrote {path} ({len(content):,} bytes)")


def collect_links(page) -> list[dict]:
    """Return every <a href> on the page with normalized absolute URL + text."""
    raw = page.eval_on_selector_all(
        "a[href]",
        "els => els.map(e => ({href: e.getAttribute('href'), text: (e.innerText||'').trim().slice(0,120)}))",
    )
    out = []
    for item in raw:
        href = item["href"]
        if not href or href.startswith("#") or href.startswith("javascript:"):
            continue
        out.append({"href": urljoin(page.url, href), "text": item["text"]})
    return out


def classify_links(links: list[dict], season: str) -> dict[str, list[dict]]:
    """Bucket links by likely role. race-results.com URLs encode page mode
    in the `page` / `content` / `pid` query params, so we look there."""
    buckets: dict[str, list[dict]] = {
        "events": [],         # links that look like an event landing
        "rankings": [],       # ?page=ranking / content=list
        "details": [],        # ?content=detail (single athlete)
        "other_internal": [],
        "external": [],
    }
    for ln in links:
        u = urlparse(ln["href"])
        if u.netloc and u.netloc not in urlparse(BASE).netloc:
            buckets["external"].append(ln)
            continue
        if season not in u.path and season not in (u.query or ""):
            buckets["other_internal"].append(ln)
            continue
        q = parse_qs(u.query)
        page_param = (q.get("page") or q.get("content") or [""])[0].lower()
        if "detail" in page_param:
            buckets["details"].append(ln)
        elif "rank" in page_param or page_param in {"list", "search"}:
            buckets["rankings"].append(ln)
        elif "event" in (u.query or "").lower():
            buckets["events"].append(ln)
        else:
            buckets["other_internal"].append(ln)
    return buckets


def first_unique(links: list[dict], key: str = "href") -> dict | None:
    seen = set()
    for ln in links:
        if ln[key] in seen:
            continue
        seen.add(ln[key])
        return ln
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", default="season-8")
    ap.add_argument("--out", default="spike/samples")
    ap.add_argument("--headed", action="store_true", help="show the browser window")
    args = ap.parse_args()

    out = Path(args.out)
    summary: dict = {"season": args.season, "base": BASE}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not args.headed)
        ctx = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
            locale="en-US",
        )
        page = ctx.new_page()

        # 1. Season landing page
        season_url = f"{BASE}/{args.season}/"
        print(f"[1/3] GET {season_url}")
        page.goto(season_url, wait_until="networkidle")
        save(out / "01_season.html", page.content())
        links = collect_links(page)
        buckets = classify_links(links, args.season)
        summary["season_page"] = {
            "url": page.url,
            "title": page.title(),
            "link_counts": {k: len(v) for k, v in buckets.items()},
            "sample_event_links": buckets["events"][:10],
            "sample_ranking_links": buckets["rankings"][:10],
        }

        # 2. One ranking page (prefer an explicit ranking link; else click the
        #    first event link and re-collect).
        ranking_target = first_unique(buckets["rankings"]) or first_unique(buckets["events"])
        if ranking_target:
            print(f"[2/3] GET {ranking_target['href']}")
            page.goto(ranking_target["href"], wait_until="networkidle")
            save(out / "02_ranking.html", page.content())
            r_links = collect_links(page)
            r_buckets = classify_links(r_links, args.season)
            # Capture table column headers if any table is present
            headers = page.eval_on_selector_all(
                "table thead th, table tr:first-child th, table tr:first-child td",
                "els => els.map(e => (e.innerText||'').trim()).filter(Boolean)",
            )
            summary["ranking_page"] = {
                "url": page.url,
                "title": page.title(),
                "table_headers": headers[:30],
                "link_counts": {k: len(v) for k, v in r_buckets.items()},
                "sample_detail_links": r_buckets["details"][:5],
            }
            detail_target = first_unique(r_buckets["details"])
        else:
            detail_target = None

        # 3. One athlete detail page
        if detail_target:
            print(f"[3/3] GET {detail_target['href']}")
            page.goto(detail_target["href"], wait_until="networkidle")
            save(out / "03_detail.html", page.content())
            # Look for split-table-ish content
            tables = page.eval_on_selector_all(
                "table",
                """els => els.map(t => ({
                    rows: t.rows.length,
                    headers: Array.from(t.querySelectorAll('th')).map(h => (h.innerText||'').trim()),
                    first_row: t.rows[0] ? Array.from(t.rows[0].cells).map(c => (c.innerText||'').trim()) : []
                }))""",
            )
            summary["detail_page"] = {
                "url": page.url,
                "title": page.title(),
                "tables": tables,
            }
        else:
            summary["detail_page"] = {"note": "no detail link found from ranking page"}

        browser.close()

    save(out / "summary.json", json.dumps(summary, indent=2, ensure_ascii=False))
    print("\nDone. Inspect spike/samples/summary.json + the saved HTML files.")


if __name__ == "__main__":
    main()
