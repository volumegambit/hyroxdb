"""Find recent Hyrox results for a named athlete.

Must be run on a machine with outbound internet access (the dev sandbox
this repo was bootstrapped in blocks results.hyrox.com).

Strategy:
  1. For each season in --seasons, open the season's search/ranking page
     in a real Chromium (Playwright).
  2. Fill the name search box, submit, harvest matching rows + their
     detail-page links.
  3. Visit each detail page, dump the splits table and metadata.
  4. Save everything to --out and pretty-print the most recent N results.

Selectors here are defensive guesses against race-results.com conventions
(hyrox runs on that platform). The script saves raw HTML at every step so
that if matching fails you can share the dumps and we can tighten the
parser.

Usage:
    python -m playwright install chromium
    python scripts/lookup.py --name "WEI HUI ENG" --last 2
    python scripts/lookup.py --name "WEI HUI ENG" --last 5 \\
        --seasons season-8 season-7 season-6
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright, Page, TimeoutError as PWTimeout


BASE = "https://results.hyrox.com"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
DATE_RE = re.compile(r"\b(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d{2}-\d{2})\b")
TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")


def dump(out: Path, name: str, html: str) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    p = out / name
    p.write_text(html, encoding="utf-8")
    return p


def try_open_search(page: Page, season: str, out: Path) -> bool:
    """Navigate to a page that exposes a name search input.

    race-results.com sites usually have an "All Participants" or search
    view at ?page=search; fall back to the season landing page."""
    for url in (
        f"{BASE}/{season}/?page=search",
        f"{BASE}/{season}/?content=search",
        f"{BASE}/{season}/?page=ranking",
        f"{BASE}/{season}/",
    ):
        try:
            page.goto(url, wait_until="networkidle", timeout=30_000)
        except PWTimeout:
            continue
        dump(out, f"{season}_landing_{re.sub(r'[^a-z]','',url[-20:])}.html", page.content())
        if page.locator("input[type='text'], input[type='search']").count() > 0:
            return True
    return False


def submit_name_search(page: Page, name: str) -> None:
    """Fill the most plausible search input and submit."""
    selectors = [
        "input[name*='search'][type='text']",
        "input[name*='name'][type='text']",
        "input[placeholder*='Name' i]",
        "input[placeholder*='Search' i]",
        "input[type='search']",
        "input[type='text']",
    ]
    for sel in selectors:
        loc = page.locator(sel).first
        try:
            if loc.count() > 0 and loc.is_visible():
                loc.fill(name)
                loc.press("Enter")
                page.wait_for_load_state("networkidle", timeout=30_000)
                return
        except Exception:
            continue
    print(f"  WARN: no search input matched on {page.url}", file=sys.stderr)


def harvest_result_rows(page: Page) -> list[dict]:
    """Pull rows from any results table on the page. Each row carries its
    cell text and any detail-link href we can find."""
    return page.eval_on_selector_all(
        "table tr",
        """rows => rows.map(r => {
            const cells = Array.from(r.cells || []).map(c => (c.innerText||'').trim());
            const link = r.querySelector(
                "a[href*='content=detail'], a[href*='page=detail'], a[href*='idp=']"
            );
            return {cells, href: link ? link.getAttribute('href') : null};
        }).filter(x => x.cells.length && x.href)"""
    )


def extract_detail(page: Page) -> dict:
    """Best-effort split + metadata extraction from an athlete detail page."""
    info = page.eval_on_selector_all(
        "table",
        """ts => ts.map(t => ({
            headers: Array.from(t.querySelectorAll('th'))
                          .map(h => (h.innerText||'').trim()),
            rows: Array.from(t.rows).map(r =>
                Array.from(r.cells).map(c => (c.innerText||'').trim()))
        }))""",
    )
    body_text = page.inner_text("body")
    return {
        "title": page.title(),
        "url": page.url,
        "tables": info,
        "first_date_in_page": (DATE_RE.search(body_text) or [None])[0]
            if DATE_RE.search(body_text) else None,
        "first_time_in_page": (TIME_RE.search(body_text) or [None])[0]
            if TIME_RE.search(body_text) else None,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--last", type=int, default=2)
    ap.add_argument(
        "--seasons", nargs="+",
        default=["season-8", "season-7", "season-6", "season-5"],
    )
    ap.add_argument("--headed", action="store_true",
                    help="show the browser window for debugging")
    ap.add_argument("--out", default="spike/lookup")
    args = ap.parse_args()

    out = Path(args.out)
    candidates: list[dict] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not args.headed)
        ctx = browser.new_context(user_agent=UA, locale="en-US")
        page = ctx.new_page()

        for season in args.seasons:
            print(f"[search] {season}")
            if not try_open_search(page, season, out):
                print(f"  couldn't open a search page for {season}")
                continue
            submit_name_search(page, args.name)
            dump(out, f"{season}_search_result.html", page.content())
            rows = harvest_result_rows(page)
            print(f"  found {len(rows)} candidate row(s)")
            for r in rows:
                candidates.append({
                    "season": season,
                    "row": r["cells"],
                    "detail_url": urljoin(page.url, r["href"]),
                })

        detailed: list[dict] = []
        for c in candidates:
            print(f"[detail] {c['detail_url']}")
            try:
                page.goto(c["detail_url"], wait_until="networkidle", timeout=30_000)
            except PWTimeout:
                print("  timed out, skipping")
                continue
            slug = re.sub(r"[^a-zA-Z0-9]+", "_", c["detail_url"])[-60:]
            dump(out, f"detail_{slug}.html", page.content())
            d = extract_detail(page)
            d.update({"season": c["season"], "search_row": c["row"]})
            detailed.append(d)

        browser.close()

    (out / "matches.json").write_text(
        json.dumps(detailed, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # Sort newest first using whatever date we found, falling back to season.
    def _sort_key(d: dict):
        date = d.get("first_date_in_page") or ""
        return (d.get("season", ""), date)
    detailed.sort(key=_sort_key, reverse=True)

    last_n = detailed[: args.last]
    print("\n=== Top results ===")
    print(json.dumps(last_n, indent=2, ensure_ascii=False))
    print(f"\nFull dump: {out}/matches.json")


if __name__ == "__main__":
    main()
