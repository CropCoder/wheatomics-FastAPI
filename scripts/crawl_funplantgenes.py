#!/usr/bin/env python3
"""Crawl the funPlantGenes catalogue into a HomologFinder-ready TSV.

Source: https://funplantgenes.henau.edu.cn — "funPlantGenes, a comprehensive
repository of functionally characterized plant genes" (Henan Agricultural
University). HomologFinder only needs the rice (``Oryza sativa``) and
Arabidopsis (``Arabidopsis thaliana``) gene pages:

* the category listing (``/categories/<slug>/`` + ``page/N/``) gives the locus
  id and, for Arabidopsis, the published symbol list;
* the gene page gives the rice symbol list (the rice listing only shows the
  RAP-DB id) plus the MSU and RAP-DB ids of that page.

Output TSV (consumed by ``scripts/import_funplantgenes_names.py``)::

    gene_id    species        symbols                    url
    AT1G01010  Arabidopsis    ANAC001|NAC001|NTL10       https://.../at1g01010/
    LOC_Os01g09550  Rice      SNAC3|ONAC066|OsNAC006     https://.../loc_os01g09550/
    Os01g0191300    Rice      SNAC3|ONAC066|OsNAC006     https://.../loc_os01g09550/

Rice pages are emitted twice — once under the MSU id and once under the RAP-DB
id — so ``WheatRiceArabidopsis_tbl.Target1`` matches whichever form it stores.

Symbol hygiene: the site renders aliases as ``<u>…</u>`` and splits on ``;``,
so aliases such as ``OsPAL2;3`` arrive as ``OsPAL2`` + ``3``, and HTML entities
such as ``&gamma;`` arrive truncated (``OsTFIIA&gamma``). Fragments are dropped
when a gene has another symbol; a gene whose only symbol is a fragment keeps it,
so no gene loses its name/link.

Usage::

    python3 scripts/crawl_funplantgenes.py --out docs/homologfinder/data/funplantgenes_genes_YYYYMMDD.tsv
    python3 scripts/crawl_funplantgenes.py --out /tmp/fpg.tsv --species arabidopsis-thaliana,oryza-sativa
"""

from __future__ import annotations

import argparse
import csv
import html
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.request import Request, urlopen

BASE = "https://funplantgenes.henau.edu.cn"
UA = "WheatOmics-HomologFinder/1.0 (curated gene-name refresh; wheatomics.sdau.edu.cn)"

SPECIES = {
    "arabidopsis-thaliana": ("arabidopsis_thaliana", "Arabidopsis"),
    "oryza-sativa": ("oryza_sativa", "Rice"),
}

CARD = re.compile(
    r'<a href="(/genes/([a-z_]+)/([a-z0-9_\-\.]+)/)" class="card">\s*'
    r'<div class="card-content">\s*<h3 class="card-title">(.*?)</h3>\s*'
    r'<p class="card-description">(.*?)</p>',
    re.S,
)
DETAIL = {
    "sym": re.compile(r"<strong>\s*Gene Symbol:\s*</strong>(.*?)</li>", re.S),
    "msu": re.compile(r"<strong>\s*MSU gene ID:\s*</strong>\s*(?:<a[^>]*>)?\s*([A-Za-z0-9_\.]+)\s*<", re.S),
    "rap": re.compile(r"<strong>\s*RAPdb gene ID:\s*</strong>\s*(?:<a[^>]*>)?\s*([A-Za-z0-9_\.]+)\s*<", re.S),
}
U = re.compile(r"<u>(.*?)</u>", re.S)


# --------------------------------------------------------------------------- #
# symbol hygiene
# --------------------------------------------------------------------------- #
def _base(symbol: str) -> str:
    text = html.unescape(symbol)
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s*\((?:former|previous|old)\s+symbol\)\s*$", "", text, flags=re.I).strip()


def _strict(symbol: str) -> str:
    """Drop fragments the site produced by splitting an alias on ';'."""

    text = _base(symbol)
    if len(text) <= 1 or re.fullmatch(r"\d+", text):
        return ""
    if re.search(r"&[A-Za-z]+$", text):  # truncated HTML entity, e.g. OsTFIIA&gamma
        return ""
    text = text.strip("&-/() ").strip()
    return text if len(text) > 1 and not re.fullmatch(r"\d+", text) else ""


def _light(symbol: str) -> str:
    return _base(symbol).strip("&-/() ").strip()


def clean_symbols(raw: list[str]) -> list[str]:
    out, seen = [], set()
    for token in raw:
        clean = _strict(token)
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            out.append(clean)
    if not out:  # never drop a gene entirely — keep the fragment identifiers
        for token in raw:
            clean = _light(token)
            if clean and clean.lower() not in seen:
                seen.add(clean.lower())
                out.append(clean)
    return out


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def fetch(url: str, timeout: int = 45, tries: int = 3) -> str:
    for attempt in range(tries):
        try:
            req = Request(url, headers={"User-Agent": UA})
            with urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - retry any transport error
            time.sleep(1.5 * (attempt + 1))
    return ""


def crawl_listing(species_slug: str, workers: int = 6, max_page: int = 400) -> list[dict]:
    """All cards of one category, filtered to that species' own gene pages."""

    def page_url(n: int) -> str:
        return f"{BASE}/categories/{species_slug}/" if n == 1 else f"{BASE}/categories/{species_slug}/page/{n}/"

    rows: list[dict] = []
    page, empty = 1, 0
    while page <= max_page and empty < 2:
        html_text = fetch(page_url(page))
        cards = [
            {"url": BASE + m.group(1), "species_slug": m.group(2), "slug": m.group(3),
             "desc": re.sub(r"\s+", " ", m.group(5)).strip()}
            for m in CARD.finditer(html_text)
        ]
        if not cards:
            empty += 1
        else:
            empty = 0
            rows.extend(cards)
        page += 1

    target_pages = SPECIES[species_slug][0]
    seen, keep = set(), []
    for row in rows:
        if row["species_slug"] != target_pages or row["slug"] in seen:
            continue
        seen.add(row["slug"])
        keep.append(row)
    return keep


def ath_symbols(desc: str) -> list[str]:
    parts = [p.strip() for p in desc.split(";")]
    return [s.strip() for s in parts[1].split(",")] if len(parts) > 1 else []


def fetch_osa_details(rows: list[dict], workers: int) -> list[dict]:
    def one(row: dict) -> dict:
        page = fetch(row["url"])
        sym_match = DETAIL["sym"].search(page)
        symbols = [s.strip() for s in U.findall(sym_match.group(1))] if sym_match else []
        msu = DETAIL["msu"].search(page)
        rap = DETAIL["rap"].search(page)
        return {**row,
                "raw_symbols": symbols,
                "msu": msu.group(1).strip() if msu else "",
                "rap": rap.group(1).strip() if rap else ""}

    out = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(one, row) for row in rows]
        for i, fut in enumerate(as_completed(futures), 1):
            out.append(fut.result())
            if i % 500 == 0:
                print(f"  {i}/{len(rows)} gene pages", file=sys.stderr, flush=True)
    return out


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, help="output TSV path")
    parser.add_argument("--species", default="arabidopsis-thaliana,oryza-sativa")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()

    records: dict[str, dict] = {}
    for slug in [s.strip() for s in args.species.split(",") if s.strip()]:
        if slug not in SPECIES:
            print(f"ERROR: unknown species slug {slug!r} (known: {sorted(SPECIES)})")
            return 2
        cards = crawl_listing(slug)
        print(f"{slug}: {len(cards)} gene pages in the category listing", file=sys.stderr)

        if slug == "arabidopsis-thaliana":
            for card in cards:
                symbols = clean_symbols(ath_symbols(card["desc"]))
                gene_id = card["slug"].upper()
                symbols = [s for s in symbols if s.upper() != gene_id]
                if symbols:
                    records[gene_id] = {"gene_id": gene_id, "species": "Arabidopsis",
                                        "symbols": "|".join(symbols), "url": card["url"]}
        else:
            detailed = fetch_osa_details(cards, args.workers)
            for row in detailed:
                symbols = clean_symbols(row["raw_symbols"])
                if not symbols:
                    continue
                for gene_id in {row["msu"].upper(), row["rap"].upper()} - {""}:
                    records.setdefault(gene_id, {"gene_id": gene_id, "species": "Rice",
                                                 "symbols": "|".join(symbols), "url": row["url"]})

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["gene_id", "species", "symbols", "url"], delimiter="\t")
        writer.writeheader()
        for gene_id in sorted(records):
            writer.writerow(records[gene_id])

    per_species: dict[str, int] = {}
    for rec in records.values():
        per_species[rec["species"]] = per_species.get(rec["species"], 0) + 1
    summary = ", ".join(f"{k}: {v}" for k, v in sorted(per_species.items()))
    print(f"wrote {out_path}: {len(records)} gene ids ({summary})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
