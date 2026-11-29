#!/usr/bin/env python3
"""Refresh HomologFinder gene names/links from the funPlantGenes catalogue.

HomologFinder (``/HomologFinder/`` -> ``GET /api/homologs/wheat-rice-arabidopsis``)
reads ``Comparative_Genomics_db.WheatRiceArabidopsis_tbl``: one row per
wheat-gene -> rice/Arabidopsis BLASTP hit. Two of its columns were stale:

* ``Name1`` was built from a mix of family nomenclatures; 298k Arabidopsis rows
  (and 470k rice rows before the FunRiceGenes pass) carried the literal
  placeholder ``null``.
* There was no outbound link from a rice/Arabidopsis hit to the curated page
  that documents the gene.

This script loads the curated **funPlantGenes** catalogue
(https://funplantgenes.henau.edu.cn, Henan Agricultural University) into
``<schema>.FunPlantGenes_tbl`` and uses it for both purposes:

1. ``FunPlantGenes_tbl(GeneID, Species, Symbols, Url, Source, Updated)`` — one
   row per gene page; ``GeneID`` is the uppercase locus id (``AT1G01010``,
   ``LOC_Os01g09550``, and the RAP-DB ids of the same pages) so it joins
   ``WheatRiceArabidopsis_tbl.Target1`` directly and ``Url`` is the curated page.
2. ``Name1`` is re-derived for every matched locus with an information-preserving
   rule (same one used for the FunRiceGenes pass):

   * locus not in the catalogue -> untouched;
   * ``Name1`` is a placeholder (``null``) -> the catalogue symbol list;
   * otherwise -> catalogue symbol list, then every current symbol that is not
     already in it, appended in its original order.

   One locus therefore ends up with exactly one ``Name1`` across all of its
   homolog rows, and no previously visible symbol is ever dropped.

The import is idempotent: a second run reports 0 changed rows.

Input
-----
A TSV with a header and the columns ``gene_id  species  symbols  url``
(symbols ``|``-separated), produced by ``scripts/crawl_funplantgenes.py``; the
snapshot used for the 2026-11-29 refresh lives under ``docs/homologfinder/data/``.

Privileges
----------
The application account only has ``SELECT`` on the homolog table, so run this
with a DDL-capable account (same pattern as ``scripts/ensure_db_indexes.py``)::

    python3 scripts/import_funplantgenes_names.py --tsv <file.tsv> --dry-run
    python3 scripts/import_funplantgenes_names.py --tsv <file.tsv> --apply --backup

The script also (re)grants ``SELECT`` on ``FunPlantGenes_tbl`` to the
application account so the endpoint can join it for the gene-page links.
"""

from __future__ import annotations

import argparse
import csv
import datetime as _dt
import os
from pathlib import Path

TABLE_SCHEMA = "Comparative_Genomics_db"
TABLE_NAME = "WheatRiceArabidopsis_tbl"
SITE_TABLE = "FunPlantGenes_tbl"
STG_PLAN = "_stg_fpg_plan"
APP_USER = "wheatomics_user"
PLACEHOLDERS = ("", "-", "null", "none", "na", "n/a")


# --------------------------------------------------------------------------- #
# input
# --------------------------------------------------------------------------- #
def read_catalogue(path: Path) -> list[dict]:
    """Read ``gene_id species symbols url`` rows (deduplicated by gene id)."""

    out: dict[str, dict] = {}
    with open(path, encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        missing = {"gene_id", "species", "symbols", "url"} - set(reader.fieldnames or [])
        if missing:
            raise SystemExit(f"ERROR: {path} is missing column(s): {sorted(missing)}")
        for rec in reader:
            gene_id = (rec["gene_id"] or "").strip().upper()
            symbols = (rec["symbols"] or "").strip()
            url = (rec["url"] or "").strip()
            if not gene_id or not symbols or not url:
                continue
            out.setdefault(
                gene_id,
                {"gene_id": gene_id, "species": rec["species"].strip(),
                 "symbols": symbols, "url": url},
            )
    return list(out.values())


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def connect(args):
    import pymysql  # noqa: PLC0415 - admin script only

    return pymysql.connect(
        host=args.host, port=args.port, user=args.user,
        password=args.password, charset="utf8mb4", autocommit=True,
    )


def scalar(cur, sql: str, params=None, default=0):
    cur.execute(sql, params or ())
    row = cur.fetchone()
    return default if not row or row[0] is None else row[0]


def table_exists(cur, schema: str, table: str) -> bool:
    return bool(scalar(
        cur,
        "SELECT COUNT(*) FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s",
        (schema, table),
    ))


def name_stats(cur, schema: str, table: str, species: str) -> dict:
    fq = f"`{schema}`.`{table}`"
    marks = ",".join(["%s"] * len(PLACEHOLDERS))
    total = scalar(cur, f"SELECT COUNT(*) FROM {fq} WHERE Species=%s", (species,))
    placeholder = scalar(
        cur,
        f"SELECT COUNT(*) FROM {fq} WHERE Species=%s AND LOWER(Name1) IN ({marks})",
        (species, *PLACEHOLDERS),
    )
    distinct = scalar(
        cur,
        f"SELECT COUNT(DISTINCT Name1) FROM {fq} WHERE Species=%s "
        f"AND LOWER(Name1) NOT IN ({marks})",
        (species, *PLACEHOLDERS),
    )
    return {"rows": total, "named": total - placeholder,
            "placeholder": placeholder, "distinct": distinct}


def print_stats(label: str, species: str, stats: dict) -> None:
    share = stats["named"] / max(stats["rows"], 1)
    print(f"{label} {species:<11}: rows={stats['rows']:,}  named={stats['named']:,} "
          f"({share:.1%})  placeholder={stats['placeholder']:,}  distinct={stats['distinct']:,}")


def split_symbols(text: str) -> list[str]:
    return [tok.strip() for tok in str(text).split("|") if tok.strip()]


def merge_symbols(site_symbols: str, current_tokens: list[str]) -> str:
    """Catalogue symbols first, then any current symbol not already present."""

    out, seen = [], set()
    for token in split_symbols(site_symbols) + current_tokens:
        low = token.lower()
        if low not in seen:
            seen.add(low)
            out.append(token)
    return "|".join(out)


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--tsv", required=True, help="funPlantGenes gene TSV")
    parser.add_argument("--schema", default=TABLE_SCHEMA)
    parser.add_argument("--table", default=TABLE_NAME)
    parser.add_argument("--site-table", default=SITE_TABLE)
    parser.add_argument("--host", default=os.environ.get("DB_HOST", "localhost"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("DB_PORT", "3306")))
    parser.add_argument("--user", default=os.environ.get("WHEATOMICS_DDL_USER", "root"))
    parser.add_argument("--password", default=os.environ.get("WHEATOMICS_DDL_PASS", ""))
    parser.add_argument("--password-file", help="read DB_PASS/DB_PASSWORD from this env file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="write changes (default: dry run)")
    mode.add_argument("--dry-run", action="store_true", help="report only (default)")
    parser.add_argument("--backup", action="store_true", help="copy the homolog table first")
    parser.add_argument("--app-user", default=APP_USER,
                        help="account that receives SELECT on the catalogue table")
    parser.add_argument("--skip-grant", action="store_true", help="do not touch grants")
    args = parser.parse_args()

    if not args.password and args.password_file:
        for line in Path(args.password_file).read_text(encoding="utf-8").splitlines():
            if "=" in line and line.split("=", 1)[0].strip() in ("DB_PASS", "DB_PASSWORD"):
                args.password = line.split("=", 1)[1].strip().strip("'\"")
                break
    if not args.password:
        print("ERROR: no DDL password (use --password, WHEATOMICS_DDL_PASS or --password-file)")
        return 2

    tsv = Path(args.tsv)
    if not tsv.is_file():
        print(f"ERROR: {tsv} not found")
        return 2

    catalogue = read_catalogue(tsv)
    per_species: dict[str, int] = {}
    for rec in catalogue:
        per_species[rec["species"]] = per_species.get(rec["species"], 0) + 1
    summary = ", ".join(f"{sp}: {n:,}" for sp, n in sorted(per_species.items()))
    print(f"catalogue: {tsv} -> {len(catalogue):,} gene pages ({summary})")

    schema, table, site_table = args.schema, args.table, args.site_table
    fq = f"`{schema}`.`{table}`"
    sq = f"`{schema}`.`{site_table}`"
    species_present = sorted(per_species)

    conn = connect(args)
    try:
        cur = conn.cursor()
        before = {sp: name_stats(cur, schema, table, sp) for sp in species_present}
        for sp in species_present:
            print_stats("before", sp, before[sp])

        if args.backup and args.apply:
            backup_table = f"{table}_bak_{_dt.date.today():%Y%m%d}"
            if table_exists(cur, schema, backup_table):
                print(f"[ok] backup `{schema}`.`{backup_table}` already exists")
            else:
                cur.execute(f"CREATE TABLE `{schema}`.`{backup_table}` LIKE {fq}")
                cur.execute(f"INSERT INTO `{schema}`.`{backup_table}` SELECT * FROM {fq}")
                print(f"[created] backup `{schema}`.`{backup_table}`")

        # ------------------- catalogue table ------------------------------- #
        if args.apply:
            cur.execute(f"DROP TABLE IF EXISTS {sq}")
            cur.execute(
                f"CREATE TABLE {sq} ("
                f" GeneID VARCHAR(64) NOT NULL,"
                f" Species VARCHAR(20) NOT NULL,"
                f" Symbols TEXT NOT NULL,"
                f" Url VARCHAR(255) NOT NULL,"
                f" Source VARCHAR(40) NOT NULL DEFAULT 'funplantgenes',"
                f" Updated DATE NOT NULL,"
                f" PRIMARY KEY (GeneID), KEY k_species (Species)"
                f") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
            )
            today = _dt.date.today().isoformat()
            cur.executemany(
                f"INSERT INTO {sq} (GeneID, Species, Symbols, Url, Source, Updated) "
                f"VALUES (%s,%s,%s,%s,'funplantgenes',%s)",
                [(r["gene_id"], r["species"], r["symbols"], r["url"], today)
                 for r in catalogue],
            )
            print(f"[loaded] {sq}: {len(catalogue):,} rows")
            if not args.skip_grant:
                try:
                    cur.execute(
                        f"GRANT SELECT ON {schema}.{site_table} TO '{args.app_user}'@'localhost'"
                    )
                    cur.execute("FLUSH PRIVILEGES")
                    print(f"[grant] SELECT on {schema}.{site_table} -> {args.app_user}")
                except Exception as exc:  # noqa: BLE001
                    print(f"[warn] could not grant SELECT to {args.app_user}: {exc}")
        elif not table_exists(cur, schema, site_table):
            print(f"ERROR: {sq} does not exist; run once with --apply to load it")
            return 2

        # ------------------- per-locus canonical names --------------------- #
        total_pending = 0
        for sp in species_present:
            cur.execute(
                f"SELECT t.Target1, t.Name1, f.Symbols FROM {fq} t "
                f"JOIN {sq} f ON f.GeneID = t.Target1 "
                f"WHERE t.Species=%s ORDER BY t.Target1, t.ID",
                (sp,),
            )
            loci: dict[str, dict] = {}
            for target, name, site_symbols in cur.fetchall():
                entry = loci.setdefault(target, {"site": site_symbols, "tokens": [], "names": {}})
                raw = "" if name is None else str(name)
                entry["names"][raw] = entry["names"].get(raw, 0) + 1
                if raw.strip().lower() not in PLACEHOLDERS:
                    for token in split_symbols(raw):
                        if token not in entry["tokens"]:
                            entry["tokens"].append(token)

            plan, pending, with_legacy = [], 0, 0
            for target, entry in loci.items():
                canonical = merge_symbols(entry["site"], entry["tokens"])
                site_tokens = {t.lower() for t in split_symbols(entry["site"])}
                if any(t.lower() not in site_tokens for t in entry["tokens"]):
                    with_legacy += 1
                plan.append((target, canonical))
                pending += sum(n for nm, n in entry["names"].items() if nm != canonical)
            total_pending += pending
            print(f"matched {sp:<11}: {len(loci):,} loci, {pending:,} rows to change, "
                  f"{with_legacy:,} loci keep a non-catalogue symbol")

            if args.apply:
                cur.execute(f"DROP TABLE IF EXISTS `{schema}`.`{STG_PLAN}`")
                cur.execute(
                    f"CREATE TABLE `{schema}`.`{STG_PLAN}` ("
                    f" Target1 VARCHAR(64) NOT NULL PRIMARY KEY,"
                    f" canonical TEXT NOT NULL,"
                    f" species VARCHAR(20) NOT NULL"
                    f") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
                )
                cur.executemany(
                    f"INSERT INTO `{schema}`.`{STG_PLAN}` (Target1, canonical, species) "
                    f"VALUES (%s,%s,%s)",
                    [(t, c, sp) for t, c in plan],
                )
                conn.autocommit(False)
                try:
                    cur.execute(
                        f"UPDATE {fq} t "
                        f"JOIN `{schema}`.`{STG_PLAN}` p "
                        f"  ON p.Target1 = t.Target1 AND p.species = %s "
                        f"SET t.Name1 = p.canonical "
                        f"WHERE t.Species=%s AND BINARY t.Name1 <> BINARY p.canonical",
                        (sp, sp),
                    )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                finally:
                    conn.autocommit(True)
                cur.execute(f"DROP TABLE IF EXISTS `{schema}`.`{STG_PLAN}`")

        if args.apply:
            for sp in species_present:
                print_stats("after ", sp, name_stats(cur, schema, table, sp))
            print(f"total rows written: {total_pending:,}")
        else:
            print(f"[dry-run] nothing written; rows that would change: {total_pending:,}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
