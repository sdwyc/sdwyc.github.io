#!/usr/bin/env python3
"""Refresh _data/scholar_citations.yml from the public Google Scholar profile page.

The per-article endpoint (view_op=view_citation) is protected by an anti-bot
redirect, but the author profile page still renders every paper with its
"cited by" count plus the profile totals (citations / h-index / i10).

Google blocks datacenter IPs (GitHub runners get 403), so the HTML is fetched
through a chain of sources: direct first, then a public reader proxy.

Usage:  python3 bin/update_scholar_citations.py [--userid XXXX]
"""

import argparse
import datetime
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

PROFILE = "https://scholar.google.com/citations?hl=en&user={uid}&c_size=100"
READER = "https://r.jina.ai/" + PROFILE
CODETABS = "https://api.codetabs.com/v1/proxy?quest="
ALLORIGINS = "https://api.allorigins.win/raw?url="
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
OUT = "_data/scholar_citations.yml"
ATTEMPTS = 3


def scholar_id_from_config(path="_config.yml"):
    for line in open(path, encoding="utf-8"):
        m = re.match(r"^scholar_userid:\s*([A-Za-z0-9_\-]+)", line)
        if m:
            return m.group(1)
    sys.exit("scholar_userid not found in _config.yml")


def get(url, headers, timeout=60):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def fetch_direct(uid):
    """Google itself - works from residential IPs, 403 from most clouds."""
    return get(PROFILE.format(uid=uid), {"User-Agent": UA})


def fetch_reader(uid):
    """Public reader proxy - fetches server-side, returns the original HTML."""
    return get(
        READER.format(uid=uid),
        {"User-Agent": UA, "X-Return-Format": "html", "Accept": "text/html"},
    )


def fetch_codetabs(uid):
    """Free CORS/text proxy - fetches server-side, returns the raw body."""
    target = urllib.parse.quote(PROFILE.format(uid=uid), safe="")
    return get(CODETABS + target, {"User-Agent": UA})


def fetch_allorigins(uid):
    target = urllib.parse.quote(PROFILE.format(uid=uid), safe="")
    return get(ALLORIGINS + target, {"User-Agent": UA})


SOURCES = (
    ("google", fetch_direct),
    ("codetabs", fetch_codetabs),
    ("allorigins", fetch_allorigins),
    ("reader", fetch_reader),
)


def fetch(uid):
    last = None
    for name, fn in SOURCES:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                html = fn(uid)
                if "gsc_a_tr" in html or "gsc_rsb_std" in html:
                    print(f"Fetched profile via {name}")
                    return html, None
                last = f"{name}: page came back without citation data"
            except Exception as exc:  # noqa: BLE001 - every transport error is retried
                last = f"{name}: {type(exc).__name__}: {exc}"
            print(f"{name} attempt {attempt}/{ATTEMPTS} failed - {last}", file=sys.stderr)
            time.sleep(5 * attempt)
    return None, last


def parse_papers(html):
    """Return {citation_id: count} in profile order."""
    counts = {}
    for row in re.findall(r'<tr class="gsc_a_tr">.*?</tr>', html, re.S):
        cid = re.search(r"citation_for_view=[A-Za-z0-9_\-]+%3A([A-Za-z0-9_\-]+)", row) or re.search(
            r"citation_for_view=[A-Za-z0-9_\-]+:([A-Za-z0-9_\-]+)", row
        )
        if not cid:
            continue
        cell = re.search(r'<td class="gsc_a_c">(.*?)</td>', row, re.S)
        text = re.sub(r"<[^>]+>", "", cell.group(1)).strip() if cell else ""
        counts[cid.group(1)] = int(text) if text.isdigit() else 0
    return counts


def parse_total(html):
    """Return the profile's total citation count (first gsc_rsb_std cell)."""
    table = re.search(r'<table id="gsc_rsb_st".*?</table>', html, re.S)
    if not table:
        return None
    cells = re.findall(r'class="gsc_rsb_std">(\d+)<', table.group(0))
    return int(cells[0]) if cells else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--userid")
    uid = ap.parse_args().userid or scholar_id_from_config()

    html, error = fetch(uid)
    if html is None:
        # Being blocked is an environment issue, not a repo bug: keep the last
        # known numbers and let the workflow stay green instead of failing 3x/week.
        msg = f"Google Scholar unreachable ({error}); {OUT} left untouched"
        print(f"::warning::{msg}" if "GITHUB_ACTIONS" in os.environ else msg)
        return
    counts = parse_papers(html)
    if not counts:
        sys.exit("Parsed 0 rows - Google Scholar layout changed; existing data left untouched")
    total = parse_total(html)
    if total is None:
        # the summary table has changed before; the listed papers add up to the
        # same figure, so fall back to their sum instead of dropping the value
        total = sum(counts.values())

    lines = [
        "# Google Scholar citation counts. Generated by bin/update_scholar_citations.py",
        f"# Profile: https://scholar.google.com/citations?user={uid}",
        f"# Updated: {datetime.date.today().isoformat()}",
        f"{uid}:",
    ]
    lines += [f"  {cid}: {n}" for cid, n in counts.items()]
    lines += ["total:", f"  {uid}: {total}"]
    open(OUT, "w", encoding="utf-8").write("\n".join(lines) + "\n")

    print(f"Wrote {len(counts)} entries to {OUT} (total citations: {total})")


if __name__ == "__main__":
    main()
