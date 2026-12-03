#!/usr/bin/env python3
"""Audit (and repair) the DOI links on the JBrowse gateway page.

Every assembly card in ``app/static/docpages/jbrowse.html`` carries one DOI
link to the publication that released that assembly.  The page is edited both
by hand and by ``scripts/finish_genome_integration.sh`` (which appends a card
for each new genome), so the links drift.  Production on 2026-12-03 contained
all of the classes below:

  broken-scheme   href="https:/doi.org/10.x" (one slash) -> a *relative* URL
                  under /jbrowse.html, i.e. an instant 404
  publisher-url   href points at nature.com / science.org / wiley / cell
                  instead of doi.org (resolves today, but it is not a DOI link
                  and it breaks when the publisher rewrites URLs)
  encoded-doi     percent-encoded suffix (10.1016%2Fj.xplc.…)
  label           visible text is "doi.org:10.x" or "doi: 10.x"
  href-text       the visible DOI is not the DOI the link resolves to — 76
                  barley cards displayed the wheat Fhb7 DOI
                  (10.1126/science.aba5435) while linking to the barley
                  pangenome paper
  preprint        a bioRxiv / Research Square DOI where the published version
                  is known (see DOI_OVERRIDES)
  missing-doi     "DOI not listed" although genome_registry.doi has one

The same page also injects ``/cite.html`` (the "Citing the assemblies"
block), a fragment whose anchors carry the same DOI labels; run the script
with ``--page app/static/docpages/cite.html`` to audit that file too.

This is the *link* layer.  The *content* layer — is that DOI the right paper
for this material? — is covered by ``scripts/verify_genome_doi.py``, which
audits ``genome_registry`` against Crossref; a page can be perfectly
well-formed and still cite the wrong paper, and vice versa.

Usage::

    python3 scripts/audit_jbrowse_dois.py --check          # report only
    python3 scripts/audit_jbrowse_dois.py --fix            # rewrite the page
    python3 scripts/audit_jbrowse_dois.py --network        # + resolve via Crossref
    python3 scripts/audit_jbrowse_dois.py --registry https://wheatomics.sdau.edu.cn/api/genomes?limit=500

``--check`` exits 1 when a card still needs a fix, so it can gate a commit or a
post-deploy smoke test.  ``--network`` and ``--registry`` are report-only: a
DOI that differs from ``genome_registry`` is not necessarily wrong (v1.0 and
v2.0 assemblies legitimately cite different papers), so those need human eyes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "app" / "static" / "docpages" / "jbrowse.html"

#: Curated corrections that cannot be derived from the card itself.
#: Keyed by JBrowse dataset id (the ``?data=`` value of the card title link).
DOI_OVERRIDES: dict[str, str] = {
    # Preprint on the card; these are the published versions (Crossref,
    # 2026-12).  Titles match the preprint word for word.
    "JIN50": "10.1038/s41588-026-02596-w",
    "Triticum_aestivum_JM44": "10.1038/s41477-026-02288-7",
    # Card had no DOI at all; genome_registry.doi carries the Pm37 paper.
    "NC99BGTAG11": "10.1038/s41467-026-69717-1",
}

#: DOI registrant prefixes that are preprints.  A card may cite one when no
#: journal version exists yet, so this is a warning, not an error — unless an
#: override replaces it.
PREPRINT_PREFIXES = ("10.1101/", "10.21203/", "10.26434/", "10.64898/", "10.31234/")

DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+")
ANCHOR_RE = re.compile(
    r'<a\b(?P<attrs>[^>]*?)href="(?P<href>[^"]*)"(?P<after>[^>]*)>(?P<text>.*?)</a>',
    re.S,
)
CARD_RE = re.compile(
    r'(?P<indent>[ \t]*)<article class="asm-card" data-search="(?P<search>[^"]*)">'
    r"(?P<body>.*?)</article>",
    re.S,
)
NAME_RE = re.compile(r'<h3 class="asm-name"><a href="([^"]*)">(.*?)</a></h3>', re.S)
DOI_P_RE = re.compile(r'<p class="asm-doi">(?P<inner>.*?)</p>', re.S)
LABEL_RE = re.compile(r"^\s*doi(?:\.org)?\s*:\s*", re.I)

DESCRIPTIONS = {
    "broken-scheme": 'href "https:/doi.org/…" is a relative URL (404)',
    "publisher-url": "href is a publisher URL, not https://doi.org/…",
    "encoded-doi": "DOI suffix is percent-encoded",
    "label": "visible label is not the canonical doi:<DOI>",
    "href-text": "visible DOI differs from the linked DOI",
    "preprint": "preprint DOI (published version may exist)",
    "missing-doi": "no DOI although DOI_OVERRIDES / registry know one",
    "score": "data-search carries a stale DOI",
    "anchor": "citation anchor is not https://doi.org/<DOI> or its label is stale",
}


def dataset_of(href: str) -> str:
    """``/jbrowse-1.12.3-release/?data=AK58`` -> ``AK58``."""
    query = urllib.parse.urlsplit(href or "").query
    return (urllib.parse.parse_qs(query).get("data") or [""])[0]


def first_doi(text: str | None) -> str | None:
    """Canonical (percent-decoded, punctuation-trimmed) DOI inside *text*."""
    if not text:
        return None
    match = DOI_RE.search(urllib.parse.unquote(text))
    if not match:
        return None
    doi = match.group(0).rstrip(".,;:)")
    # DOI suffixes are case-insensitive; registries mint them lowercase.
    return doi


def plain(html: str) -> str:
    return unicodedata.normalize("NFKC", re.sub(r"<[^>]+>", "", html or "")).strip()


def doi_anchor(doi: str) -> str:
    return (
        f'<p class="asm-doi"><a href="https://doi.org/{doi}" target="_blank" '
        f'rel="noopener">doi:{doi}</a></p>'
    )


def normalize_search(search: str, doi: str | None, href: str = "") -> str:
    """Point every DOI token in ``data-search`` at the canonical DOI.

    The generated search key holds ``doi:<DOI>`` *and* ``https://doi.org/<DOI>``
    so that either spelling matches in the filter box.  Cards that were later
    corrected by hand kept the old tokens, which made the filtered browser
    surface them for the wrong search term.
    """
    if not doi:
        return search
    suffix = doi.split("/", 1)[1].lower()
    out: list[str] = []
    for token in search.split():
        if href and token.lower() == href.lower():
            if f"https://doi.org/{doi}" not in out:
                out.append(f"https://doi.org/{doi}")
            continue
        # "doi: 10.x" was split into "doi:" + "10.x" by the generator; drop the
        # orphan prefix, the DOI token itself is rewritten below.
        if token.lower() in ("doi:", "doi.org:"):
            continue
        token_doi = first_doi(token)
        if token_doi:
            repaired = (
                f"https://doi.org/{doi}"
                if token.lower().startswith(("http://", "https:/", "www."))
                else f"doi:{doi}"
            )
        elif token.lower().startswith(("http://", "https://", "www.")) and token.lower().endswith(suffix):
            # publisher URL such as nature.com/articles/<doi-suffix>
            repaired = f"https://doi.org/{doi}"
        else:
            out.append(token)  # ordinary word — repeated words are meaningful
            continue
        if repaired not in out:
            out.append(repaired)
    if not any(first_doi(token) or token.lower().startswith("https://doi.org/") for token in out):
        # Card had no DOI token at all (e.g. "DOI not listed"): make the new
        # DOI searchable by both spellings the other cards use.
        out.extend([f"doi:{doi}", f"https://doi.org/{doi}"])
    return " ".join(out)




def _fix_citation_anchors(page: str, findings: list[dict]) -> str:
    """Canonicalize DOI anchors outside the assembly cards (cite.html).

    The href wins over the visible label: in every mismatch seen in production
    the link pointed at the right paper and the label was stale (an einkorn
    citation labelled with the Kenong 9204 DOI, a GENETICS citation labelled
    with its bioRxiv preprint).  A malformed href DOI such as
    ``doi.org/101101/gr…`` is the exception — there the label is the only
    trustworthy source.
    """

    def fix_anchor(match: re.Match) -> str:
        attrs, href, after, text = (
            match.group("attrs"),
            match.group("href"),
            match.group("after"),
            match.group("text"),
        )
        if "?data=" in href or "asm-name" in attrs:
            return match.group(0)  # JBrowse dataset title link, not a DOI
        flat = plain(text)
        href_doi = first_doi(href)
        text_doi = first_doi(flat)
        if href.startswith("https://doi.org/") and href_doi:
            doi = href_doi
        elif href_doi:
            doi = href_doi
        elif text_doi:
            doi = text_doi
        else:
            if not text_doi and "doi" not in href.lower() and "doi" not in flat.lower():
                return match.group(0)  # not a DOI link at all
            findings.append(
                {
                    "dataset": href[:48],
                    "label": flat[:40],
                    "kinds": ["anchor"],
                    "href": href,
                    "text": flat,
                    "doi": None,
                    "notes": ["no well-formed DOI on either side"],
                    "blocking": False,
                }
            )
            return match.group(0)
        new_href = f"https://doi.org/{doi}"
        new_text = f"doi:{doi}"
        if href == new_href and flat == new_text:
            return match.group(0)
        findings.append(
            {
                "dataset": doi,
                "label": flat[:40],
                "kinds": ["anchor"],
                "href": href,
                "text": flat,
                "doi": doi,
                "notes": [f"label showed {text_doi}"] if text_doi and text_doi != doi else [],
                "blocking": True,
            }
        )
        return f'<a{attrs}href="{new_href}"{after}>{new_text}</a>'

    return ANCHOR_RE.sub(fix_anchor, page)



def audit(page: str) -> tuple[str, list[dict]]:
    """Return the (possibly rewritten) page plus one finding per card."""
    findings: list[dict] = []

    def fix_card(match: re.Match) -> str:
        indent, search, body = match.group("indent"), match.group("search"), match.group("body")
        name_m = NAME_RE.search(body)
        if not name_m:
            return match.group(0)
        dataset = dataset_of(name_m.group(1))
        label = plain(name_m.group(2))

        doi_m = DOI_P_RE.search(body)
        href_m = re.search(r'href="([^"]*)"', doi_m.group("inner")) if doi_m else None
        text = plain(doi_m.group("inner")) if doi_m else ""
        href = href_m.group(1) if href_m else ""
        href_doi = first_doi(href)
        text_doi = first_doi(text)

        override = DOI_OVERRIDES.get(dataset)
        doi = override or href_doi or text_doi

        kinds: list[str] = []
        notes: list[str] = []
        if override and override not in (href_doi, text_doi):
            kinds.append("preprint" if (href_doi or "").startswith(PREPRINT_PREFIXES) else "missing-doi")
        if doi and href and not href.startswith("https://doi.org/"):
            # "https:/doi.org/…" has no netloc: the browser resolves it
            # relative to /jbrowse.html and every click is a 404.
            kinds.append("broken-scheme" if not urllib.parse.urlsplit(href).netloc else "publisher-url")
        if href_doi and "%2f" in href.lower():
            kinds.append("encoded-doi")
        if text_doi and text != f"doi:{text_doi}":
            kinds.append("label")
        if href_doi and text_doi and href_doi != text_doi:
            kinds.append("href-text")
        if text_doi and href and not href_doi:
            # Publisher URLs do not contain the "10." prefix, so compare the
            # registry suffix instead: nature.com/articles/s41586-…-0 must
            # describe the DOI printed on the card.  A mismatch is not
            # auto-repaired (we cannot tell which side is right).
            if text_doi.split("/", 1)[1].lower() not in href.lower():
                notes.append(f"publisher URL does not carry {text_doi}; trusting the printed DOI")
        if not doi:
            kinds.append("missing-doi")
        if doi and doi.startswith(PREPRINT_PREFIXES) and not override:
            kinds.append("preprint")

        new_search = normalize_search(search, doi, href)
        if new_search != search:
            kinds.append("score")

        old_anchor = doi_m.group(0) if doi_m else None
        new_anchor = doi_anchor(doi) if doi else None
        blocking = bool(doi) and (old_anchor != new_anchor or new_search != search)

        if kinds or notes:
            findings.append(
                {
                    "dataset": dataset,
                    "label": label,
                    "kinds": sorted(set(kinds), key=list(DESCRIPTIONS).index),
                    "href": href,
                    "text": text,
                    "doi": doi,
                    "notes": notes,
                    "blocking": blocking,
                }
            )

        new_body = body
        if doi_m and blocking:
            new_body = new_body.replace(doi_m.group(0), new_anchor, 1)
        elif doi and not doi_m:
            # Card carries the "DOI not listed" placeholder: append a real link.
            new_body = new_body.rstrip() + "\n" + indent + "  " + new_anchor + "\n" + indent
        if not blocking:
            return match.group(0)
        head = f'{indent}<article class="asm-card" data-search="{new_search}">'
        return head + new_body + "</article>"

    updated = CARD_RE.sub(fix_card, page)
    updated = _fix_citation_anchors(updated, findings)
    return updated, findings


def resolve_dois(dois: list[str]) -> dict[str, dict]:
    """Crossref metadata for each DOI (report-only helper for --network)."""
    meta: dict[str, dict] = {}
    for doi in dois:
        url = "https://api.crossref.org/works/" + urllib.parse.quote(doi)
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "wheatomics-doi-audit/1.0 (https://wheatomics.sdau.edu.cn)",
                "Accept": "application/json",
            },
        )
        try:
            message = json.load(urllib.request.urlopen(request, timeout=30))["message"]
            meta[doi] = {
                "type": message.get("type"),
                "year": (message.get("issued", {}).get("date-parts") or [[None]])[0][0],
                "journal": (message.get("container-title") or [""])[0],
                "title": " ".join(message.get("title") or []),
            }
        except (urllib.error.URLError, urllib.error.HTTPError, KeyError, ValueError) as exc:
            meta[doi] = {"error": f"{type(exc).__name__}: {exc}"}
    return meta


def load_registry(target: str) -> dict[str, str]:
    """``dataset_id -> doi`` from a genome_registry JSON file or API URL."""
    if target.startswith(("http://", "https://")):
        request = urllib.request.Request(target, headers={"Accept": "application/json"})
        payload = json.load(urllib.request.urlopen(request, timeout=60))
    else:
        payload = json.loads(Path(target).read_text(encoding="utf-8"))
    items = payload.get("data", {}).get("items", payload.get("items", []))
    return {
        row["dataset_id"]: (row.get("doi") or "").strip()
        for row in items
        if row.get("dataset_id")
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fix", action="store_true", help="rewrite the page in place")
    parser.add_argument("--check", action="store_true", help="exit 1 if a card needs a fix")
    parser.add_argument("--network", action="store_true", help="resolve every DOI via Crossref")
    parser.add_argument("--registry", metavar="URL|FILE", help="compare with genome_registry")
    parser.add_argument("--page", default=str(PAGE), help="page to audit (default: %(default)s)")
    args = parser.parse_args()

    path = Path(args.page)
    original = path.read_text(encoding="utf-8")
    updated, findings = audit(original)

    cards = len(CARD_RE.findall(original))
    if cards:
        print(f"{path}: {cards} assembly cards")
    else:
        print(f"{path}: no assembly cards (auditing citation anchors)")

    blocking = [f for f in findings if f["blocking"]]
    warnings = [f for f in findings if not f["blocking"]]
    if blocking:
        print(f"\n{len(blocking)} link(s) with a repairable DOI:")
        width = max(len(f["dataset"]) for f in blocking) + 2
        for f in blocking:
            print(f"  {f['dataset']:<{width}} {f['label'][:40]:40} {', '.join(f['kinds'])}")
            print(f"  {'':<{width}} href={f['href']}  text={f['text']!r}  -> doi:{f['doi']}")
            for note in f["notes"]:
                print(f"  {'':<{width}} ! {note}")
    else:
        print("all DOI links canonical")

    if warnings:
        print(f"\n{len(warnings)} link(s) need a human (no DOI known yet):")
        width = max(len(f["dataset"]) for f in warnings) + 2
        for f in warnings:
            print(f"  {f['dataset']:<{width}} {f['label'][:40]:40} {', '.join(f['kinds'])}")
            for note in f["notes"]:
                print(f"  {'':<{width}} ! {note}")

    dois = sorted({m.group(1) for m in re.finditer(r'href="https://doi\.org/(10\.[^"]+)"', updated)})

    if args.network:
        meta = resolve_dois(dois)
        print("\nCrossref resolution:")
        for doi in sorted(meta):
            row = meta[doi]
            if "error" in row:
                print(f"  FAIL {doi}: {row['error']}")
                continue
            title = " ".join(row["title"].split())
            print(f"  {doi:38} {row['year']} {row['journal'][:28]:28} {row['type']:<15} {title[:70]}")
        broken = [doi for doi, row in meta.items() if "error" in row]
        if broken:
            print(f"\n{len(broken)} DOI(s) do not resolve")

    if args.registry:
        registry = load_registry(args.registry)
        print("\npage vs genome_registry:")
        seen = set()
        for match in CARD_RE.finditer(updated):
            name = NAME_RE.search(match.group("body"))
            dataset = dataset_of(name.group(1)) if name else ""
            doi_m = DOI_P_RE.search(match.group("body"))
            page_doi = first_doi(doi_m.group("inner")) if doi_m else None
            registry_doi = registry.get(dataset)
            seen.add(dataset)
            if page_doi != registry_doi:
                print(f"  {dataset:34} page={page_doi!s:34} registry={registry_doi!s}")
        print(f"  ({len(seen)} cards matched to {len(registry)} registry rows)")

    if args.fix:
        if updated == original:
            print("\nnothing to write")
        else:
            path.write_text(updated, encoding="utf-8")
            print(f"\nwrote {path}")
        _, remaining = audit(path.read_text(encoding="utf-8"))
        return 1 if any(f["blocking"] for f in remaining) else 0

    if args.check and blocking:
        print(
            "\nre-run with --fix to repair; "
            + "; ".join(f"{k}: {v}" for k, v in DESCRIPTIONS.items())
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
