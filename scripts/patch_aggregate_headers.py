#!/usr/bin/env python3
"""Patch FASTA headers of a BLAST aggregate's merged base FASTA.

The getfasta aggregates (``all_genes``, ``all_proteins``) are BLAST *aliases*:
``all_genes.nal`` = a merged physical base (``all_genes_base``) plus per-genome
delta databases.  A member's header can be corrected without touching the
aggregate, but the merged base keeps a *copy* of every sequence, so a stale
header survives there until the base is rebuilt.

Rebuilding the base from its ~190 members takes hours; rewriting the merged
FASTA in one streaming pass and running ``makeblastdb`` on it does not.  This
script applies a corrected header map (``id <TAB> header``) to the merged FASTA,
leaving sequences byte-identical, and prints how many headers were replaced.

It never touches a live database: the patched FASTA is written to ``--out`` and
the caller builds/swaps the BLAST database (see
``docs/blastdb_header_fix_20261130.md``).

Usage::

    # 1) corrected headers from a rebuilt member DB
    blastdbcmd -db AABBDD_Chinese_Spring1.1.add_Description.cds -entry all \\
      | awk '/^>/{h=substr($0,2); split(h,a," "); print a[1]"\\t"h}' > cs11_cds_headers.tsv

    # 2) patch the merged base FASTA (dry run first)
    python3 scripts/patch_aggregate_headers.py \\
        --fasta  .../all_genes_base.fa \\
        --header-map cs11_cds_headers.tsv \\
        --out    .../all_genes_base.patched.fa \\
        --dry-run
    python3 scripts/patch_aggregate_headers.py ... --apply
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# Duplicate ids in a merged base are renamed with a member namespace, e.g.
# ``m0012_TraesCS5A02G426100.1``; the same corrected header has to be applied to
# the namespaced copy (keeping its id) or BLAST still reports the stale one.
PREFIXED_ID = re.compile(r"^(m\d{4})_(.+)$")


def read_map(path: Path) -> dict[str, str]:
    mapping: dict[str, str] = {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t", 1)
            if len(parts) != 2:
                continue
            ident, header = parts[0].strip(), parts[1].strip()
            if ident and header:
                mapping[ident] = header
    return mapping


def prefixed_variant(ident: str, mapping: dict[str, str]) -> str | None:
    """Corrected header for a ``mNNNN_`` namespaced duplicate of a mapped id."""

    match = PREFIXED_ID.match(ident)
    if not match:
        return None
    original = mapping.get(match.group(2))
    if original is None:
        return None
    parts = original.split(" ", 1)
    rest = (" " + parts[1]) if len(parts) > 1 else ""
    return f"{match.group(1)}_{parts[0]}{rest}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fasta", required=True, help="merged base FASTA to patch")
    ap.add_argument("--header-map", required=True, help="TSV: id<TAB>corrected header")
    ap.add_argument("--out", required=True, help="patched FASTA output path")
    ap.add_argument("--dry-run", action="store_true", help="scan only, do not write")
    ap.add_argument("--apply", action="store_true", help="write the patched FASTA")
    args = ap.parse_args()

    if args.dry_run and args.apply:
        print("ERROR: --dry-run and --apply are mutually exclusive", file=sys.stderr)
        return 2

    fasta = Path(args.fasta)
    out = Path(args.out)
    if not fasta.is_file():
        print(f"ERROR: {fasta} not found", file=sys.stderr)
        return 2

    mapping = read_map(Path(args.header_map))
    print(f"header map: {len(mapping):,} ids")
    print(f"input: {fasta} ({fasta.stat().st_size / 1e9:.1f} GB)")

    headers = replaced = kept = 0
    missing = set(mapping)  # ids from the map that were never seen in the FASTA
    sink = None
    if args.apply:
        out.parent.mkdir(parents=True, exist_ok=True)
        sink = open(out, "w", encoding="utf-8")

    try:
        with open(fasta, encoding="utf-8", errors="replace") as src:
            for line in src:
                if line.startswith(">"):
                    headers += 1
                    ident = line[1:].split(None, 1)[0] if len(line) > 1 else ""
                    new_header = mapping.get(ident)
                    if new_header is None:
                        new_header = prefixed_variant(ident, mapping)
                    if new_header is not None:
                        replaced += 1
                        missing.discard(ident)
                        if sink is not None:
                            sink.write(">" + new_header + "\n")
                        continue
                    kept += 1
                if sink is not None:
                    sink.write(line)
    finally:
        if sink is not None:
            sink.close()

    print(f"headers: {headers:,}  replaced: {replaced:,}  untouched: {kept:,}")
    if missing:
        print(f"[warn] {len(missing):,} mapped ids were not found in the FASTA "
              f"(e.g. {sorted(missing)[:3]})")
    if args.apply:
        size = out.stat().st_size / 1e9
        print(f"wrote {out} ({size:.1f} GB)")
        if size != fasta.stat().st_size / 1e9:
            # Sequence bytes must be identical; lengths may differ slightly because
            # some headers get longer/shorter.
            print("[note] size differs from the input (expected: headers changed)")
    else:
        print("[dry-run] nothing written; re-run with --apply")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
