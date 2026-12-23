#!/usr/bin/env python3
"""Restack the WheatOmics landing-page citation block: Calls above the MP citation.

The production landing page (``/var/www/html/index.html`` plus its
compatibility copy ``/var/www/html/V2.0/index.html``) is not tracked in this
repository.  It currently shows the "If use WheatOmics in publication" card and
the "Call for Paper" card side by side (a two-column ``.citation-grid``).

This script restacks them into one column:

* "Call for Paper" goes on top, listing the two open WheatOmics collections
  (newest first, as ordered on the journal's own collections page):
    - Heterosis and Hybrid Wheat: Challenges, Strategies, and Breakthroughs
      deadline 09 June 2027  -> https://link.springer.com/collections/aigefeciae
    - Multi Omics Insights into Wheat Stress Resilience
      deadline 18 May 2027   -> https://link.springer.com/collections/aaigafejjb
* the Molecular Plant citation card moves to the bottom.

The "Integrating multi-omics to empower next-generation wheat breeding"
collection was removed from the page on 2026-12-23 after Springer marked it
Closed (its old /journal/44412/updates/27812432 link 404s).  A page patched
earlier that day still lists three calls; the script migrates that intermediate
state by dropping the closed item and switching the call grid to two columns.

Run on the production web node::

    python3 scripts/update_homepage_call_for_paper.py            # patch both
    python3 scripts/update_homepage_call_for_paper.py --check    # exit 1 on drift
    python3 scripts/update_homepage_call_for_paper.py --dry-run

Every target is backed up next to itself as ``<name>.bak-<timestamp>`` before
being rewritten.  Re-running the script is safe: an already-patched page is
reported as up to date and left untouched.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

DEFAULT_DOCROOT = os.environ.get("WHEATOMICS_DOCROOT", "/var/www/html")
TARGETS = ("index.html", "V2.0/index.html")
STAMP = time.strftime("%Y%m%d_%H%M%S")

# --- CSS: one-column stack instead of the 2.25fr / 0.75fr split -----------------
GRID_CSS_OLD = """    .citation-grid {
      display: grid;
      grid-template-columns: minmax(0, 2.25fr) minmax(280px, 0.75fr);
      gap: 18px;
    }"""
GRID_CSS_NEW = """    .citation-grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: 18px;
    }"""

# --- CSS: the single call card becomes a three-column call list -----------------
CALLCARD_CSS_OLD = """    .call-card strong { display: block; color: var(--forest-deep); font-size: 13px; }
    .call-card p { margin: 7px 0 11px; color: #30483f; font-size: 12px; line-height: 1.45; }

    .text-link {"""
CALLCARD_CSS_NEW = """    .call-card strong { display: block; color: var(--forest-deep); font-size: 13px; }

    .call-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 22px;
      margin-top: 10px;
    }

    .call-item {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      min-width: 0;
      padding-top: 9px;
      border-top: 1px solid rgba(7, 88, 61, 0.16);
    }

    .call-item .text-link { margin-top: auto; }

    .call-title {
      margin: 0 0 5px;
      color: #30483f;
      font-size: 12px;
      font-weight: 700;
      line-height: 1.45;
    }

    .call-meta {
      margin: 0 0 8px;
      color: #5e7167;
      font-family: var(--utility);
      font-size: 9px;
      line-height: 1.4;
    }

    .text-link {"""

MEDIA_CSS_OLD = """      .citation-grid { grid-template-columns: 1fr; }
      .call-card { min-height: 122px; }"""
MEDIA_CSS_NEW = """      .citation-grid { grid-template-columns: 1fr; }
      .call-grid { grid-template-columns: 1fr; gap: 14px; }
      .call-card { min-height: 122px; }"""

# --- HTML: call card first (with all three calls), citation card last ----------
CITATION_HTML_OLD = """        <div class="citation-grid">
          <article class="citation-card">
            <div>
              <p class="citation-label">If use WheatOmics in publication, please cite:</p>
              <p class="citation-text">Shengwei Ma, Meng Wang, Jianhui Wu, Weilong Guo, Yongming Chen, Guangwei Li, Yanpeng Wang, Weiming Shi, Guangmin Xia, Daolin Fu, Zhensheng Kang, Fei Ni. (2021)
                <a class="citation-title" href="https://doi.org/10.1016/j.molp.2021.10.006" target="_blank" rel="noopener">WheatOmics: a platform combining multiple omics data to accelerate functional genomics studies in wheat. <i>Mol Plant</i> 14:1965–1968.</a>
              </p>
            </div>
          </article>

          <article class="call-card">
            <strong>Call for Paper:</strong>
            <p>Integrating multi-omics to empower next-generation wheat breeding.</p>
            <a class="text-link" href="https://link.springer.com/journal/44412/updates/27812432" target="_blank" rel="noopener">View Details <span aria-hidden="true">→</span></a>
          </article>
        </div>"""
CITATION_HTML_NEW = """        <div class="citation-grid">
          <article class="call-card">
            <strong>Call for Paper:</strong>
            <div class="call-grid">
              <div class="call-item">
                <p class="call-title">Heterosis and Hybrid Wheat: Challenges, Strategies, and Breakthroughs</p>
                <p class="call-meta">Submission deadline: 09 June 2027</p>
                <a class="text-link" href="https://link.springer.com/collections/aigefeciae" target="_blank" rel="noopener" aria-label="View details: Heterosis and Hybrid Wheat">View Details <span aria-hidden="true">→</span></a>
              </div>
              <div class="call-item">
                <p class="call-title">Multi Omics Insights into Wheat Stress Resilience</p>
                <p class="call-meta">Submission deadline: 18 May 2027</p>
                <a class="text-link" href="https://link.springer.com/collections/aaigafejjb" target="_blank" rel="noopener" aria-label="View details: Multi Omics Insights into Wheat Stress Resilience">View Details <span aria-hidden="true">→</span></a>
              </div>
            </div>
          </article>

          <article class="citation-card">
            <div>
              <p class="citation-label">If use WheatOmics in publication, please cite:</p>
              <p class="citation-text">Shengwei Ma, Meng Wang, Jianhui Wu, Weilong Guo, Yongming Chen, Guangwei Li, Yanpeng Wang, Weiming Shi, Guangmin Xia, Daolin Fu, Zhensheng Kang, Fei Ni. (2021)
                <a class="citation-title" href="https://doi.org/10.1016/j.molp.2021.10.006" target="_blank" rel="noopener">WheatOmics: a platform combining multiple omics data to accelerate functional genomics studies in wheat. <i>Mol Plant</i> 14:1965–1968.</a>
              </p>
            </div>
          </article>
        </div>"""

PATCHES = (
    ("citation grid -> single column", GRID_CSS_OLD, GRID_CSS_NEW),
    ("call-card -> two-call list CSS", CALLCARD_CSS_OLD, CALLCARD_CSS_NEW),
    ("<=980px call grid", MEDIA_CSS_OLD, MEDIA_CSS_NEW),
    ("citation + call cards restacked", CITATION_HTML_OLD, CITATION_HTML_NEW),
)

# Intermediate state written earlier on 2026-12-23: the same layout but with the
# now-closed "Integrating multi-omics..." call as a third item.  Migration drops
# that item and widens the remaining two columns.
CLOSED_ITEM_HTML = """              <div class="call-item">
                <p class="call-title">Integrating multi-omics to empower next-generation wheat breeding</p>
                <p class="call-meta">Submission closed</p>
                <a class="text-link" href="https://link.springer.com/collections/bciggfbcdi" target="_blank" rel="noopener" aria-label="View details: Integrating multi-omics to empower next-generation wheat breeding">View Details <span aria-hidden="true">→</span></a>
              </div>
"""
THREE_COL_CSS = """      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 22px;
      margin-top: 10px;"""
TWO_COL_CSS = """      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 22px;
      margin-top: 10px;"""


def patch_text(text: str) -> str:
    """Apply all replacements to *text*; raise ValueError when an anchor is gone."""
    if "Submission closed" in text or "bciggfbcdi" in text:
        if CLOSED_ITEM_HTML not in text:
            raise ValueError("closed call item anchor not found")
        if text.count(THREE_COL_CSS) != 1:
            raise ValueError("three-column call grid anchor not found")
        text = text.replace(CLOSED_ITEM_HTML, "")
        text = text.replace(THREE_COL_CSS, TWO_COL_CSS)
    else:
        missing_new = [name for name, old, new in PATCHES if old not in text and new not in text]
        if missing_new:
            raise ValueError("anchor not found: " + ", ".join(missing_new))
        for name, old, new in PATCHES:
            if new in text:
                continue
            if text.count(old) != 1:
                raise ValueError(f"{name}: expected exactly one anchor, found {text.count(old)}")
            text = text.replace(old, new)

    # Post-conditions: two call items, both open Springer collections linked.
    if text.count('class="call-item"') != 2:
        raise ValueError("expected 2 call items after patching")
    for url in (
        "https://link.springer.com/collections/aigefeciae",
        "https://link.springer.com/collections/aaigafejjb",
    ):
        if url not in text:
            raise ValueError(f"missing call URL {url}")
    if "bciggfbcdi" in text or "Submission closed" in text:
        raise ValueError("closed call item still present")
    if "journal/44412/updates/27812432" in text:
        raise ValueError("old 404 call-for-paper URL still present")
    return text


def is_patched(text: str) -> bool:
    return 'class="call-grid"' in text and text.count('class="call-item"') == 2


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docroot", default=DEFAULT_DOCROOT)
    parser.add_argument("--target", action="append", help="override target file(s)")
    parser.add_argument("--check", action="store_true", help="exit 1 when a page needs patching")
    parser.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    args = parser.parse_args(argv)

    targets = [Path(t) for t in args.target] if args.target else [
        Path(args.docroot) / rel for rel in TARGETS
    ]

    rc = 0
    for path in targets:
        if not path.exists():
            print(f"[ERR] {path} not found")
            rc = 1
            continue
        text = path.read_text(encoding="utf-8")
        if is_patched(text):
            print(f"[ok] {path} already patched")
            continue
        try:
            new = patch_text(text)
        except ValueError as exc:
            print(f"[ERR] {path}: {exc}")
            rc = 1
            continue
        if args.check:
            print(f"[drift] {path} needs patching")
            rc = 1
            continue
        if args.dry_run:
            print(f"[plan] {path}: would update call-for-paper + citation block")
            continue
        backup = path.with_name(f"{path.name}.bak-{STAMP}")
        shutil.copy2(path, backup)
        path.write_text(new, encoding="utf-8")
        print(f"[done] {path} patched; backup -> {backup}")

    return rc


if __name__ == "__main__":
    sys.exit(main())
