"""Comparative genomics and ID conversion routes."""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.core.config import settings
from app.core.exceptions import ValidationFailure
from app.core.response import ok
from app.core.security import ID_CONVERSION_TABLES, SYNTENY_TABLES, ensure_allowed_table, ensure_gene_like, ensure_interval_like
from app.db.mysql import mysql_cursor
from app.schemas.comparative import HomologHit, IDMapping, SyntenyRecord
from app.services.legacy_parsers import normalize_text, pick_first

# Legacy builds wrote the literal strings below into Name1/Description1 when a
# gene had no annotation (e.g. 452,090 rice + 297,524 Arabidopsis Name1 cells).
# They are placeholders, not names — surface them as empty so the UI shows "-".
_PLACEHOLDER_VALUES = {"", "-", "null", "none", "na", "n/a", "nan"}


def _clean_optional_text(value: object) -> str | None:
    """Normalize legacy text and map placeholder tokens to None."""

    text = normalize_text(value)
    if not text:
        return None
    return None if text.strip().lower() in _PLACEHOLDER_VALUES else text


def _funplantgenes_urls(cursor, target_genes: list[str]) -> dict[str, str]:
    """Map target gene id -> curated funPlantGenes page (rice + Arabidopsis).

    ``Comparative_Genomics_db.FunPlantGenes_tbl`` is loaded by
    ``scripts/import_funplantgenes_names.py``; it holds one row per curated gene
    page keyed by locus id (``LOC_Os01g09550``, ``AT1G01010`` and the RAP-DB id
    of the same page). Missing table (fresh/local DB) simply yields no links.
    """

    ids = sorted({gene.upper() for gene in target_genes if gene})
    if not ids:
        return {}
    placeholders = ",".join(["%s"] * len(ids))
    try:
        cursor.execute(
            f"SELECT GeneID, Url FROM FunPlantGenes_tbl WHERE GeneID IN ({placeholders})",
            tuple(ids),
        )
        return {str(row["GeneID"]).upper(): str(row["Url"]) for row in cursor.fetchall() if row.get("Url")}
    except Exception:  # noqa: BLE001 - optional enrichment, never fail the query
        return {}


def _synteny_row_to_record(row: dict) -> SyntenyRecord:
    """Build a SyntenyRecord from a raw DB row (shared by interval + gene paths)."""
    return SyntenyRecord(
        chromosome=str(row["Chrom"]),
        start_mb=round(float(row["Start1"]) / 1_000_000.0, 6),
        end_mb=round(float(row["End1"]) / 1_000_000.0, 6),
        strand=str(row["Strand"]),
        gene=str(row["Gene"]),
        chinese_spring=normalize_text(pick_first(row, "Chinese_spring", "ChineseSpring", "Chinese spring")) or None,
        durum_wheat=normalize_text(pick_first(row, "Durum_wheat", "Durum wheat")) or None,
        wild_emmer=normalize_text(pick_first(row, "Wild_emmer", "Wild emmer")) or None,
        triticum_urartu=normalize_text(pick_first(row, "Triticum_urartu", "Triticum urartu")) or None,
        aegilops_tauschii=normalize_text(pick_first(row, "Aegilops_tauschii", "Aegilops tauschii")) or None,
    )

router = APIRouter(tags=["Comparative genomics"])


@router.get("/homologs/wheat-rice-arabidopsis")
def wheat_rice_arabidopsis_homologs(
    gene_id: str = Query(...),
    max_targets: int = Query(3, ge=1, le=100),
) -> dict:
    """Query the homologs of a wheat gene in rice and Arabidopsis.

    Purpose:
        Query the WheatRiceArabidopsis_tbl table by wheat gene ID and return the
        gene's homologs in rice (Rice) and Arabidopsis, including alignment details
        such as Qcovs, Identity, E-value and Score.
        max_targets caps the number of homologs returned per species.

        Rice `gene_name` values carry the curated symbol list (multiple published
        aliases are `|`-separated, legacy symbols are appended): FunRiceGenes for
        rice, funPlantGenes for rice and Arabidopsis. `gene_url` is the curated
        funPlantGenes gene page for that target when one exists. Placeholder cells
        written by the legacy build (the literal string "null") are returned as
        null so clients can render "-" instead of "null".

    Usage:
        GET /api/homologs/wheat-rice-arabidopsis?gene_id=<gene ID>&max_targets=<count>
        - gene_id: required, wheat gene ID (starting with Traes) or a gene ID from another species
        - max_targets: optional, maximum homologs returned per species (default 3, 1-100)

    Example:
        Request:
          curl -X GET "http://localhost:8000/api/homologs/wheat-rice-arabidopsis?gene_id=TraesCS5A02G391700&max_targets=3"

        Response:
          {
            "success": true,
            "data": {
              "query_gene": "TraesCS5A02G391700",
              "count": 6,
              "hits": [
                {
                  "query_gene": "TraesCS5A02G391700",
                  "target_gene": "LOC_Os01g01010",
                  "description": "MADS-box transcription factor",
                  "species": "Rice",
                  "gene_name": "MADS1|OsMADS1",
                  "gene_url": "https://funplantgenes.henau.edu.cn/genes/oryza_sativa/loc_os01g01010/",
                  "qcovs": 95.0,
                  "identity": 85.2,
                  "evalue": 1e-120,
                  "score": 450.0
                }
              ]
            }
          }
    """

    gene_id = ensure_gene_like(gene_id)
    hits: list[HomologHit] = []
    table = "WheatRiceArabidopsis_tbl"

    with mysql_cursor(settings.DB_COMPARATIVE) as cursor:
        if gene_id.startswith("Traes"):
            cursor.execute(f"SELECT * FROM `{table}` WHERE `Query` = %s", (gene_id,))
            rows = cursor.fetchall()
            rice_rows = [row for row in rows if str(row.get("Species", row.get("species", row.get("Target_species", "")))) == "Rice"]
            arab_rows = [row for row in rows if str(row.get("Species", row.get("species", row.get("Target_species", "")))) == "Arabidopsis"]
            selected_rows = sorted(rice_rows, key=lambda row: float(row.get("Score", row.get("RawScore", row.get("score", 0)))), reverse=True)[:max_targets]
            selected_rows += sorted(arab_rows, key=lambda row: float(row.get("Score", row.get("RawScore", row.get("score", 0)))), reverse=True)[:max_targets]
        else:
            cursor.execute(f"SELECT * FROM `{table}` WHERE Target1 = %s", (gene_id.upper(),))
            rows = cursor.fetchall()
            selected_rows = sorted(rows, key=lambda row: float(row.get("Score", row.get("RawScore", row.get("score", 0)))), reverse=True)[: max_targets * 3]

        gene_urls = _funplantgenes_urls(cursor, [
            str(row.get("Target1", row.get("Target", row.get("target", "")))) for row in selected_rows
        ])

        for row in selected_rows:
            target_gene = str(row.get("Target1", row.get("Target", row.get("target", ""))))
            hits.append(
                HomologHit(
                    query_gene=str(row.get("Query", row.get("query", ""))),
                    target_gene=target_gene,
                    description=_clean_optional_text(pick_first(row, "Description1", "Description")),
                    species=str(row.get("Species", row.get("species", ""))),
                    gene_name=_clean_optional_text(pick_first(row, "Name1", "Name")),
                    gene_url=gene_urls.get(target_gene.upper()),
                    qcovs=float(row.get("Qcovs", row.get("qcovs", 0)) or 0),
                    length=int(pick_first(row, "length1", "Length", "length") or 0),
                    identity=float(pick_first(row, "pident", "Identity", "identity") or 0),
                    positive=float(pick_first(row, "ppos", "Positive", "positive") or 0),
                    evalue=float(row.get("Evalue", row.get("evalue", 0)) or 0),
                    score=float(row.get("Score", row.get("RawScore", row.get("score", 0))) or 0),
                )
            )

    return ok({"query_gene": gene_id, "count": len(hits), "hits": [hit.model_dump() for hit in hits]})


@router.get("/homologs/triticeae")
def triticeae_homologs(
    gene_id: str = Query(..., description="Wheat gene ID, e.g. TraesCS5A02G020900"),
    max_targets: int = Query(
        1,
        ge=1,
        le=100,
        description="Per-species cap: Triticum aestivum gets 3x, Wild emmer / Durum wheat 2x, "
                    "Triticum urartu / Aegilops tauschii / Hordeum vulgare 1x",
    ),
) -> dict:
    """Query Triticeae homologs of a wheat gene (replacement for the old
    /cgi-bin/triticeae_gene_search.py).

    The table is `Comparative_Genomics_db.Triticeae_table`. Species caps match
    the legacy CGI: T. aestivum = 3 * max_targets, Durum wheat / Wild emmer =
    2 * max_targets, T. urartu / Ae. tauschii / H. vulgare = max_targets.
    Hits are sorted by e-value within each species, then concatenated in the
    same species order as the CGI.

    Usage:
        GET /api/homologs/triticeae?gene_id=TraesCS5A02G020900&max_targets=1
    """
    gene_id = ensure_gene_like(gene_id)
    # Species order and caps mirror the legacy CGI exactly:
    # T. aestivum 3x, Wild emmer 2x, Durum wheat 2x, then 1x each.
    caps = [
        ("Triticum aestivum", max_targets * 3),
        ("Wild emmer", max_targets * 2),
        ("Durum wheat", max_targets * 2),
        ("Triticum urartu", max_targets),
        ("Aegilops tauschii", max_targets),
        ("Hordeum vulgare", max_targets),
    ]

    with mysql_cursor(settings.DB_COMPARATIVE) as cursor:
        cursor.execute(
            "SELECT Query, Target1, Species, Qcovs, Length1, Identity1, Positive, evalue, score "
            "FROM Triticeae_table WHERE Query=%s",
            (gene_id,),
        )
        rows = cursor.fetchall() or []

    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(str(row.get("Species", "")), []).append(row)

    def _evalue(value) -> float:
        try:
            return float(str(value).strip())
        except (TypeError, ValueError):
            return 0.0

    hits: list[dict] = []
    for species, cap in caps:
        selected = sorted(grouped.get(species, []), key=lambda row: _evalue(row.get("evalue")))[:cap]
        for row in selected:
            hits.append({
                "query_gene": str(row.get("Query", "")),
                "target_gene": str(row.get("Target1", "")),
                "species": species,
                "qcovs": float(row.get("Qcovs", 0) or 0),
                "length": int(row.get("Length1", 0) or 0),
                "identity": float(row.get("Identity1", 0) or 0),
                "positive": float(row.get("Positive", 0) or 0),
                "evalue": _evalue(row.get("evalue")),
                "score": float(row.get("score", 0) or 0),
            })

    return ok({"query_gene": gene_id, "count": len(hits), "hits": hits})


@router.get("/synteny/search")
def search_synteny(
    query: str = Query(..., alias="ID"),
    table: str = Query("CSsymaptbl"),
) -> dict:
    """Search synteny information between wheat and other Triticeae species.

    Purpose:
        Supports two query modes:
        1. Genomic interval query - format chr5A:100000-200000; returns the synteny records of genes in that region
        2. Gene ID query - looks up the synteny relationships of a single gene
        Results are the syntenic counterparts of each gene in Chinese Spring, Durum wheat, Wild emmer,
        Triticum urartu and Aegilops tauschii.

    Usage:
        GET /api/synteny/search?ID=<query>&table=<table name>
        - ID: required, gene ID or chromosome interval
        - table: optional, synteny table name, default CSsymaptbl

    Example:
        Request:
          curl -X GET "http://localhost:8000/api/synteny/search?ID=TraesCS5A02G391700"

        Response:
          {
            "success": true,
            "data": {
              "count": 1,
              "records": [
                {
                  "chromosome": "chr5A",
                  "start_mb": 587.123456,
                  "end_mb": 587.125000,
                  "strand": "+",
                  "gene": "TraesCS5A02G391700",
                  "chinese_spring": "...",
                  "durum_wheat": "...",
                  "wild_emmer": "...",
                  "triticum_urartu": "...",
                  "aegilops_tauschii": "..."
                }
              ]
            }
          }
    """

    table = ensure_allowed_table(table, SYNTENY_TABLES, "synteny table")
    tokens = [item.strip() for item in query.split() if item.strip()]
    records: list[SyntenyRecord] = []

    # Split tokens by type: gene-ID tokens are batched into one IN(...) query;
    # interval tokens each need their own chrom/range query, so they stay
    # per-token (previously every token was a separate query — an N+1 for the
    # gene-ID case).
    interval_tokens: list[str] = []
    gene_tokens: list[str] = []
    for token in tokens:
        if ":" in token:
            interval_tokens.append(token)
        else:
            gene_tokens.append(token)

    with mysql_cursor(settings.DB_SYMAP) as cursor:
        for token in interval_tokens:
            ensure_interval_like(token)
            chrom = token.split(":")[0]
            interval = token.split(":")[1].replace("..", "-")
            start_text, end_text = interval.split("-")
            start, end = int(start_text), int(end_text)
            if end <= start or end - start > 30_000_000:
                raise ValidationFailure("Region should be <= 30Mb and end > start")
            cursor.execute(
                f"SELECT * FROM `{table}` WHERE Chrom=%s AND Start1 >= %s AND End1 <= %s",
                (chrom, start, end),
            )
            for row in cursor.fetchall():
                records.append(_synteny_row_to_record(row))

        if gene_tokens:
            for token in gene_tokens:
                ensure_gene_like(token)
            placeholders = ",".join(["%s"] * len(gene_tokens))
            cursor.execute(f"SELECT * FROM `{table}` WHERE Gene IN ({placeholders})", tuple(gene_tokens))
            for row in cursor.fetchall():
                records.append(_synteny_row_to_record(row))

    return ok({"count": len(records), "records": [record.model_dump() for record in records]})


@router.get("/id-conversion")
def convert_gene_ids(
    gene_ids: str = Query(..., alias="ID"),
    version: str = Query(..., alias="gene_version"),
) -> dict:
    """Convert gene IDs between different gene annotation versions (all mapped to IWGSC v1.1 / 02G).

    ⚠️  Version note:
        Gene IDs from the following three source versions can be converted to IWGSC v1.1 (02G):
        - MIPS_result:  MIPS v2.2 format, e.g. "Traes_1AS_E6058767A.1"
        - TGACv1_result: TGACv1 format, e.g. "TRIAE_CS42_6BL_TGACv1_501926_AA1621570.1"
        - IWGSCv1_result: IWGSC v1.0 format, e.g. "TraesCS6B01G342500.1"
        Please provide transcript IDs (with the ".1" suffix); the output reference_gene is in 02G format (e.g. "TraesCS6B02G084800").

    Purpose:
        Take multiple source gene IDs (%0D%0A-separated), look them up in the
        specified version table and convert them to IWGSC v1.1 (02G). Returns
        each gene's mapping result (reference_gene, code, length). Genes that
        are not found are listed in not_found.

    Usage:
        GET /api/id-conversion?ID=<gene1 gene2>&gene_version=<source version table>
        - ID: required, gene ID list; separate multiple genes with %0D%0A (URL-encoded newline) (transcript IDs with the ".1" suffix are required)
        - gene_version: required, database table name of the source version:
          "MIPS_result" / "TGACv1_result" / "IWGSCv1_result"

    Example:
        Request (MIPS v2.2 → IWGSC v1.1):
          curl -X GET "http://localhost:8000/api/id-conversion?ID=Traes_1AS_E6058767A.1&gene_version=MIPS_result"

        Request (IWGSC v1.0 → IWGSC v1.1):
          curl -X GET "http://localhost:8000/api/id-conversion?ID=TraesCS6B01G342500.1%0D%0ATraesCS6B01G123400.1&gene_version=IWGSCv1_result"

        Response:
          {
            "success": true,
            "data": {
              "version": "IWGSCv1_result",
              "mappings": [
                {
                  "query_gene": "TraesCS6B01G342500.1",
                  "reference_gene": "TraesCS6B02G342500",
                  "code": "-",
                  "length": "1500"
                }
              ],
              "not_found": []
            }
          }
    """

    version = ensure_allowed_table(version, ID_CONVERSION_TABLES, "id conversion table")
    # Decode URL-encoded separators (handles double-encoding from agent HTTP libs)
    for sep in ("%0D%0A", "%0A", "%2B"):
        gene_ids = gene_ids.replace(sep, " ")
    # + in query string is treated as space by web frameworks, but handle literally too
    gene_ids = gene_ids.replace("+", " ")
    genes = [ensure_gene_like(g.strip()) for g in gene_ids.split() if g.strip()]
    if not genes:
        raise ValidationFailure("No valid gene IDs provided")
    if len(genes) > 200:
        raise ValidationFailure(f"Too many gene IDs ({len(genes)}); maximum is 200 per query")
    mappings: list[IDMapping] = []
    not_found: list[str] = []

    # Batched: one query for all genes (previously N queries, one per gene).
    # Column discovery is done once from the first row's description.
    placeholders = ",".join(["%s"] * len(genes))
    with mysql_cursor(settings.DB_CONVERT_GENE_ID) as cursor:
        cursor.execute(f"SELECT * FROM `{version}` WHERE MIPS IN ({placeholders})", tuple(genes))
        col_map: dict[str, str] = {}
        rows_by_gene: dict[str, dict] = {}
        for row in cursor.fetchall():
            mips = str(row.get("MIPS", ""))
            if mips and mips not in rows_by_gene:
                rows_by_gene[mips] = row
        if cursor.description:
            cnames = [d[0] for d in cursor.description]
            col_map = {
                "query_gene":    cnames[1] if len(cnames) > 1 else "MIPS",
                "reference_gene": cnames[2] if len(cnames) > 2 else "ReferenceGene",
                "code":          cnames[3] if len(cnames) > 3 else "Code",
                "length":        cnames[4] if len(cnames) > 4 else "Length",
            }
        for gene in genes:
            row = rows_by_gene.get(gene)
            if not row:
                not_found.append(gene)
                continue
            mappings.append(
                IDMapping(
                    query_gene=str(row.get(col_map.get("query_gene", "MIPS"), gene)),
                    reference_gene=str(row.get(col_map.get("reference_gene", "ReferenceGene"), "")),
                    code=str(row.get(col_map.get("code", "Code"), "")),
                    length=str(row.get(col_map.get("length", "Length"), "")),
                )
            )

    return ok({"version": version, "mappings": [mapping.model_dump() for mapping in mappings], "not_found": not_found})