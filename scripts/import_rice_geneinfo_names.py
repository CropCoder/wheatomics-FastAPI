#!/usr/bin/env python3
"""Refresh the curated rice gene names behind HomologFinder.

HomologFinder (``/HomologFinder/`` -> ``GET /api/homologs/wheat-rice-arabidopsis``)
reads ``Comparative_Genomics_db.WheatRiceArabidopsis_tbl``: one row per
wheat-gene -> rice/Arabidopsis BLASTP hit, with ``Name1`` holding the target
gene's published symbol. That column was built years ago from a mixed bag of
rice family nomenclatures (``ONAC003``, ``Pib-H8`` ...), and 470k rice rows
still carry the literal placeholder ``null``.

This script re-derives ``Name1`` for rice homologs from the curated
**FunRiceGenes** list of cloned / functionally characterised rice genes
(``Symbol <TAB> RAPdb <TAB> MSU``, last curated 2023-05-26, vendored at
``docs/homologfinder/data/geneInfo.table.txt``).

Matching and naming rules
-------------------------
1. A rice target is matched to the curated list by **MSU locus id** first, then
   by **RAP-DB id** (``|``-separated aliases in the source file are expanded;
   ``None``/empty cells are ignored). A source-file id that appears under two
   symbols keeps the first occurrence (reported as a conflict).
2. The canonical name of a locus is the curated ``Symbol`` cell verbatim, i.e.
   the multi-alias form ``SNAC3|ONAC066|OsNAC006``.
3. Legacy symbols that are already visible in the table but are *not* one of
   the curated aliases are appended (``SNAC3|ONAC066|OsNAC006|ONAC003``) so the
   refresh never makes a previously shown symbol disappear.
4. Placeholder values (``null``) are replaced by the curated symbol. Loci that
   are not in the curated list are left untouched — the API already maps the
   literal ``null`` to a JSON ``null`` so the UI renders ``-``.
5. One locus ends up with exactly one name across all of its homolog rows.

The import is idempotent: a second run reports 0 changed rows.

Privileges
----------
The application account has only ``SELECT`` on the table, so run this with a
DDL-capable account (same pattern as ``scripts/ensure_db_indexes.py``)::

    export WHEATOMICS_DDL_USER=root
    export WHEATOMICS_DDL_PASS='***'
    python3 scripts/import_rice_geneinfo_names.py --dry-run       # report only
    python3 scripts/import_rice_geneinfo_names.py --apply --backup --ensure-indexes

``--ensure-indexes`` adds the ``Query``/``Target1`` prefix indexes the endpoint
needs (without them every lookup scans all 1.19M rows).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import sys
from pathlib import Path

TABLE_SCHEMA = "Comparative_Genomics_db"
TABLE_NAME = "WheatRiceArabidopsis_tbl"
PLACEHOLDERS = ("", "-", "null", "none", "na", "n/a")

STG_ENTRIES = "_stg_rice_geneinfo"
STG_BY_MSU = "_stg_rice_by_msu"
STG_BY_RAP = "_stg_rice_by_rap"
STG_LOCI = "_stg_rice_locus_list"
STG_CANON = "_stg_rice_locus_canon"
STAGING_TABLES = (STG_ENTRIES, STG_BY_MSU, STG_BY_RAP, STG_LOCI, STG_CANON)


# --------------------------------------------------------------------------- #
# source file
# --------------------------------------------------------------------------- #
def read_geneinfo(path: Path) -> list[tuple[str, str, str]]:
    """Return ``[(symbol, rapdb, msu), ...]`` from geneInfo.table.txt."""

    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines:
        raise SystemExit(f"ERROR: {path} is empty")
    header = [h.strip().lower() for h in lines[0].split("\t")]
    if header[:3] != ["symbol", "rapdb", "msu"]:
        raise SystemExit(f"ERROR: unexpected header in {path}: {lines[0]!r}")

    entries: list[tuple[str, str, str]] = []
    for line_no, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            print(f"[warn] line {line_no}: expected 3 columns, skipped", file=sys.stderr)
            continue
        symbol, rapdb, msu = (p.strip() for p in parts[:3])
        if symbol:
            entries.append((symbol, rapdb, msu))
    return entries


def expand_ids(cell: str) -> list[str]:
    """Split a ``|``-joined id cell and drop ``None``/empty tokens."""

    return [
        token.strip()
        for token in cell.split("|")
        if token.strip() and token.strip().lower() not in PLACEHOLDERS
    ]


def build_alias_maps(entries: list[tuple[str, str, str]]):
    """Map MSU / RAP-DB id -> curated symbol (first occurrence wins)."""

    by_msu: dict[str, str] = {}
    by_rap: dict[str, str] = {}
    conflicts: list[tuple[str, str, str]] = []
    for symbol, rapdb, msu in entries:
        for kind, cell, target in (("MSU", msu, by_msu), ("RAP", rapdb, by_rap)):
            for gene_id in expand_ids(cell):
                previous = target.get(gene_id)
                if previous is None:
                    target[gene_id] = symbol
                elif previous != symbol:
                    conflicts.append((kind, gene_id, f"{previous} | {symbol}"))
    return by_msu, by_rap, conflicts


# --------------------------------------------------------------------------- #
# database helpers
# --------------------------------------------------------------------------- #
def connect(args):
    import pymysql  # noqa: PLC0415 - admin script only

    return pymysql.connect(
        host=args.host,
        port=args.port,
        user=args.user,
        password=args.password,
        charset="utf8mb4",
        autocommit=True,
    )


def scalar(cur, sql: str, params=None, default=0):
    cur.execute(sql, params or ())
    row = cur.fetchone()
    if not row or row[0] is None:
        return default
    return row[0]


def has_index(cur, schema: str, table: str, index_name: str) -> bool:
    return bool(
        scalar(
            cur,
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND INDEX_NAME=%s",
            (schema, table, index_name),
        )
    )


def table_exists(cur, schema: str, table: str) -> bool:
    return bool(
        scalar(
            cur,
            "SELECT COUNT(*) FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s",
            (schema, table),
        )
    )


def name_stats(cur, schema: str, table: str) -> dict:
    """Rows with / without a real rice name in ``Name1``."""

    fq = f"`{schema}`.`{table}`"
    marks = ",".join(["%s"] * len(PLACEHOLDERS))
    total = scalar(cur, f"SELECT COUNT(*) FROM {fq} WHERE Species='Rice'")
    placeholder = scalar(
        cur,
        f"SELECT COUNT(*) FROM {fq} WHERE Species='Rice' AND LOWER(Name1) IN ({marks})",
        PLACEHOLDERS,
    )
    distinct = scalar(
        cur,
        f"SELECT COUNT(DISTINCT Name1) FROM {fq} WHERE Species='Rice' "
        f"AND LOWER(Name1) NOT IN ({marks})",
        PLACEHOLDERS,
    )
    return {
        "rice_rows": total,
        "named": total - placeholder,
        "placeholder": placeholder,
        "distinct_names": distinct,
    }


def print_stats(label: str, stats: dict) -> None:
    share = stats["named"] / max(stats["rice_rows"], 1)
    print(
        f"{label}: rice_rows={stats['rice_rows']:,}  named={stats['named']:,} ({share:.1%})  "
        f"placeholder={stats['placeholder']:,}  distinct_names={stats['distinct_names']:,}"
    )


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--geneinfo",
        default="docs/homologfinder/data/geneInfo.table.txt",
        help="FunRiceGenes geneInfo.table.txt (Symbol/RAPdb/MSU)",
    )
    parser.add_argument("--schema", default=TABLE_SCHEMA)
    parser.add_argument("--table", default=TABLE_NAME)
    parser.add_argument("--host", default=os.environ.get("DB_HOST", "localhost"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("DB_PORT", "3306")))
    parser.add_argument("--user", default=os.environ.get("WHEATOMICS_DDL_USER", "root"))
    parser.add_argument("--password", default=os.environ.get("WHEATOMICS_DDL_PASS", ""))
    parser.add_argument("--password-file", help="read DB_PASS/DB_PASSWORD from this env file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--apply", action="store_true", help="write the new names (default: dry run)"
    )
    mode.add_argument(
        "--dry-run", action="store_true", help="report what would change (default behaviour)"
    )
    parser.add_argument(
        "--backup", action="store_true", help="copy the table to <table>_bak_YYYYMMDD first"
    )
    parser.add_argument(
        "--ensure-indexes",
        action="store_true",
        help="add the Query/Target1 prefix indexes if they are missing",
    )
    parser.add_argument("--show-conflicts", action="store_true", help="list conflicting source ids")
    parser.add_argument(
        "--keep-staging", action="store_true", help="keep the _stg_rice_* work tables"
    )
    args = parser.parse_args()

    if not args.password and args.password_file:
        for line in Path(args.password_file).read_text(encoding="utf-8").splitlines():
            if "=" in line and line.split("=", 1)[0].strip() in ("DB_PASS", "DB_PASSWORD"):
                args.password = line.split("=", 1)[1].strip().strip("'\"")
                break
    if not args.password:
        print("ERROR: no DDL password (use --password, WHEATOMICS_DDL_PASS or --password-file)")
        return 2

    geneinfo = Path(args.geneinfo)
    if not geneinfo.is_file():
        print(f"ERROR: {geneinfo} not found")
        return 2

    entries = read_geneinfo(geneinfo)
    by_msu, by_rap, conflicts = build_alias_maps(entries)
    print(
        f"source: {geneinfo} -> {len(entries):,} curated genes, "
        f"{len(by_msu):,} MSU ids, {len(by_rap):,} RAP-DB ids"
    )
    if conflicts:
        print(f"[warn] {len(conflicts)} conflicting ids in the source file (first wins)")
        if args.show_conflicts:
            for kind, gene_id, symbols in conflicts:
                print(f"        {kind} {gene_id}: {symbols}")

    schema, table = args.schema, args.table
    fq = f"`{schema}`.`{table}`"

    conn = connect(args)
    try:
        cur = conn.cursor()

        if args.ensure_indexes:
            for index_name, column in (("idx_query", "Query"), ("idx_target", "Target1")):
                if has_index(cur, schema, table, index_name):
                    print(f"[ok] index {index_name} present")
                elif not args.apply:
                    print(f"[dry-run] would create index {index_name} on {column}(40)")
                else:
                    cur.execute(
                        f"ALTER TABLE {fq} ADD INDEX `{index_name}` (`{column}`(40)), "
                        f"ALGORITHM=INPLACE, LOCK=NONE"
                    )
                    print(f"[created] index {index_name} on {column}(40)")

        before = name_stats(cur, schema, table)
        print_stats("before", before)

        if args.backup and args.apply:
            backup_table = f"{table}_bak_{_dt.date.today():%Y%m%d}"
            if table_exists(cur, schema, backup_table):
                print(f"[ok] backup `{schema}`.`{backup_table}` already exists")
            elif not args.apply:
                print(f"[dry-run] would create `{schema}`.`{backup_table}`")
            else:
                cur.execute(f"CREATE TABLE `{schema}`.`{backup_table}` LIKE {fq}")
                cur.execute(
                    f"INSERT INTO `{schema}`.`{backup_table}` SELECT * FROM {fq}"
                )
                print(
                    f"[created] backup `{schema}`.`{backup_table}` "
                    f"({scalar(cur, f'SELECT COUNT(*) FROM `{schema}`.`{backup_table}`'):,} rows)"
                )

        # ---------------- staging tables ---------------------------------- #
        for stg in STAGING_TABLES:
            cur.execute(f"DROP TABLE IF EXISTS `{schema}`.`{stg}`")
        cur.execute(
            f"CREATE TABLE `{schema}`.`{STG_ENTRIES}` ("
            f" symbol VARCHAR(255) NOT NULL, rapdb VARCHAR(255) NOT NULL,"
            f" msu VARCHAR(255) NOT NULL) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )
        cur.executemany(
            f"INSERT INTO `{schema}`.`{STG_ENTRIES}` (symbol, rapdb, msu) VALUES (%s,%s,%s)",
            entries,
        )
        cur.execute(
            f"CREATE TABLE `{schema}`.`{STG_BY_MSU}` ("
            f" msu VARCHAR(64) NOT NULL PRIMARY KEY, symbol VARCHAR(255) NOT NULL)"
            f" ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )
        cur.executemany(
            f"INSERT INTO `{schema}`.`{STG_BY_MSU}` (msu, symbol) VALUES (%s,%s)",
            list(by_msu.items()),
        )
        cur.execute(
            f"CREATE TABLE `{schema}`.`{STG_BY_RAP}` ("
            f" rap VARCHAR(64) NOT NULL PRIMARY KEY, symbol VARCHAR(255) NOT NULL)"
            f" ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )
        cur.executemany(
            f"INSERT INTO `{schema}`.`{STG_BY_RAP}` (rap, symbol) VALUES (%s,%s)",
            list(by_rap.items()),
        )

        # ---------------- which rice targets are curated ------------------ #
        cur.execute(
            f"CREATE TABLE `{schema}`.`{STG_LOCI}` ("
            f" Target1 VARCHAR(64) NOT NULL PRIMARY KEY)"
            f" ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )
        for mapping, column in ((STG_BY_MSU, "msu"), (STG_BY_RAP, "rap")):
            cur.execute(
                f"INSERT IGNORE INTO `{schema}`.`{STG_LOCI}` (Target1) "
                f"SELECT DISTINCT t.Target1 FROM {fq} t "
                f"JOIN `{schema}`.`{mapping}` m ON m.`{column}` = t.Target1 "
                f"WHERE t.Species='Rice'"
            )
        locus_count = scalar(cur, f"SELECT COUNT(*) FROM `{schema}`.`{STG_LOCI}`")
        rows_in_scope = scalar(
            cur,
            f"SELECT COUNT(*) FROM {fq} t "
            f"JOIN `{schema}`.`{STG_LOCI}` l ON l.Target1 = t.Target1 "
            f"WHERE t.Species='Rice'",
        )
        print(f"matched: {locus_count:,} curated rice loci, {rows_in_scope:,} homolog rows")

        cur.execute(
            f"CREATE TABLE `{schema}`.`{STG_CANON}` ("
            f" Target1 VARCHAR(64) NOT NULL PRIMARY KEY, canonical TEXT NOT NULL)"
            f" ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
        )
        cur.execute(
            f"INSERT INTO `{schema}`.`{STG_CANON}` (Target1, canonical) "
            f"SELECT l.Target1, m.symbol FROM `{schema}`.`{STG_LOCI}` l "
            f"JOIN `{schema}`.`{STG_BY_MSU}` m ON m.msu = l.Target1"
        )
        cur.execute(
            f"INSERT INTO `{schema}`.`{STG_CANON}` (Target1, canonical) "
            f"SELECT l.Target1, r.symbol FROM `{schema}`.`{STG_LOCI}` l "
            f"JOIN `{schema}`.`{STG_BY_RAP}` r ON r.rap = l.Target1 "
            f"WHERE l.Target1 NOT IN (SELECT Target1 FROM `{schema}`.`{STG_CANON}`)"
        )

        # ---------------- legacy symbols become extra aliases -------------- #
        # Split the current Name1 on '|' and keep tokens that are not among the
        # curated aliases. Idempotent: a re-run never duplicates a legacy token.
        cur.execute(f"SELECT Target1, canonical FROM `{schema}`.`{STG_CANON}`")
        curated_by_locus = {row[0]: row[1] for row in cur.fetchall()}
        curated_tokens = {
            locus: {tok.strip().lower() for tok in symbol.split("|") if tok.strip()}
            for locus, symbol in curated_by_locus.items()
        }

        cur.execute(
            f"SELECT t.Target1, t.Name1 FROM {fq} t "
            f"JOIN `{schema}`.`{STG_LOCI}` l ON l.Target1 = t.Target1 "
            f"WHERE t.Species='Rice'"
        )
        extras: dict[str, set[str]] = {}
        for target, name in cur.fetchall():
            if not name or str(name).strip().lower() in PLACEHOLDERS:
                continue
            known = curated_tokens.get(target)
            if not known:
                continue
            for token in str(name).split("|"):
                token = token.strip()
                if token and token.lower() not in known:
                    extras.setdefault(target, set()).add(token)

        merged = [
            (f"{curated_by_locus[target]}|{'|'.join(sorted(extra))}", target)
            for target, extra in extras.items()
        ]
        cur.executemany(
            f"UPDATE `{schema}`.`{STG_CANON}` SET canonical=%s WHERE Target1=%s", merged
        )
        print(
            f"canonical names ready: {len(curated_by_locus):,} loci, "
            f"{len(merged):,} of them keep a legacy symbol as an extra alias"
        )

        cur.execute(
            f"SELECT COUNT(*) FROM {fq} t "
            f"JOIN `{schema}`.`{STG_CANON}` c ON c.Target1 = t.Target1 "
            f"WHERE t.Species='Rice' AND BINARY t.Name1 <> BINARY c.canonical"
        )
        pending_rows = cur.fetchone()[0]
        print(f"rows to change: {pending_rows:,}")

        if args.apply and pending_rows:
            conn.autocommit(False)
            try:
                cur.execute(
                    f"UPDATE {fq} t "
                    f"JOIN `{schema}`.`{STG_CANON}` c ON c.Target1 = t.Target1 "
                    f"SET t.Name1 = c.canonical "
                    f"WHERE t.Species='Rice' AND BINARY t.Name1 <> BINARY c.canonical"
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.autocommit(True)
            print(f"updated: {pending_rows:,} rows")

        after = name_stats(cur, schema, table)
        if args.apply:
            print_stats("after ", after)
        else:
            print("[dry-run] nothing written; re-run with --apply to update the table")
            projected = dict(after)
            projected["named"] = after["named"] + _projected_fills(cur, schema, fq)
            print_stats("after*", projected)

        if not args.keep_staging:
            for stg in STAGING_TABLES:
                cur.execute(f"DROP TABLE IF EXISTS `{schema}`.`{stg}`")
    finally:
        conn.close()
    return 0


def _projected_fills(cur, schema: str, fq: str) -> int:
    """Rows that currently hold a placeholder but will receive a curated symbol."""

    marks = ",".join(["%s"] * len(PLACEHOLDERS))
    return scalar(
        cur,
        f"SELECT COUNT(*) FROM {fq} t "
        f"JOIN `{schema}`.`{STG_CANON}` c ON c.Target1 = t.Target1 "
        f"WHERE t.Species='Rice' AND LOWER(t.Name1) IN ({marks})",
        PLACEHOLDERS,
    )


if __name__ == "__main__":
    raise SystemExit(main())
