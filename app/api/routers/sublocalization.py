"""Subcellular localization routes.

Data source: ``wheatomics_annotation.protein_subcellular_localization``
(224 genome protein sets, 24,221,877 proteins, primary key ``genome,
protein_id``).  Each record carries three independent predictions:

* DeepLoc 2.1  — 10-class multi-label localization, membrane type, sorting signals
* TargetP 2.0  — N-terminal targeting peptide (SP / MT / CH / TH / OTHER) + cleavage site
* SignalP 6.0  — Sec/SPI signal peptide + cleavage site

The three tools disagree on a sizeable fraction of proteins, so the API returns
a server-side ``consistency`` verdict instead of letting every page re-implement
the comparison rules.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any

from fastapi import APIRouter, Query

from app.core.config import settings
from app.core.exceptions import ValidationFailure
from app.core.response import ok
from app.db.mysql import mysql_cursor

router = APIRouter(prefix="/sublocalization", tags=["Subcellular Localization"])

_TABLE = "protein_subcellular_localization"
_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,80}$")

_LOC_COLUMNS = (
    ("cytoplasm", "dl_cytoplasm"),
    ("nucleus", "dl_nucleus"),
    ("extracellular", "dl_extracellular"),
    ("cell_membrane", "dl_cell_membrane"),
    ("mitochondrion", "dl_mitochondrion"),
    ("plastid", "dl_plastid"),
    ("endoplasmic_reticulum", "dl_endoplasmic_reticulum"),
    ("lysosome_vacuole", "dl_lysosome_vacuole"),
    ("golgi", "dl_golgi"),
    ("peroxisome", "dl_peroxisome"),
)
_MEM_COLUMNS = (
    ("peripheral", "dl_peripheral"),
    ("transmembrane", "dl_transmembrane"),
    ("lipid_anchor", "dl_lipid_anchor"),
    ("soluble", "dl_soluble"),
)
_TP_COLUMNS = (
    ("other", "tp_other"),
    ("sp", "tp_sp"),
    ("mt", "tp_mt"),
    ("ch", "tp_ch"),
    ("th", "tp_th"),
)

_SELECT = (
    "SELECT genome, protein_id, deeploc_localizations, deeploc_signals, deeploc_memtype, "
    + ", ".join(col for _, col in _LOC_COLUMNS)
    + ", "
    + ", ".join(col for _, col in _MEM_COLUMNS)
    + ", targetp_prediction, "
    + ", ".join(col for _, col in _TP_COLUMNS)
    + ", tp_cs, signalp_prediction, sp_other, sp_sp_sec_spi, sp_cs "
    + f"FROM {_TABLE} "
)

# Which Chinese Spring protein library a TraesCS ID belongs to, by its version
# infix (01G = RefSeq v1.0, 02G = v1.1, 03G = v2.1).  Other cultivars (Kariega,
# AK58, ...) keep the same 0xG pattern but map to their own genome, so the
# preference only applies to Chinese Spring IDs.
_PREFERRED_GENOME = {
    "01": "AABBDD_Chinese_Spring1.0.add_Description.pep",
    "02": "AABBDD_Chinese_Spring1.1.add_Description.pep",
    "03": "AABBDD_Chinese_Spring2.1.add_Description.pep",
}
_VERSION_RE = re.compile(r"(0[123])G\d", re.I)

_SECRETORY = {"Extracellular", "Endoplasmic reticulum", "Cell membrane"}

_genomes_cache: dict[str, Any] = {"ts": 0.0, "data": []}
_genomes_lock = threading.Lock()
_GENOME_CACHE_TTL = 3600


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _clean_id(value: str, field: str) -> str:
    value = (value or "").strip()
    if not value:
        raise ValidationFailure(f"{field} is required.")
    if not _ID_RE.match(value):
        raise ValidationFailure(
            f"{field} may contain only letters, digits, '.', '_' and '-' (max 80 characters)."
        )
    return value


def _split(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split("|") if item.strip()]


def _preferred_genome(protein_id: str) -> str | None:
    if not protein_id.upper().startswith("TRAESCS"):
        return None
    match = _VERSION_RE.search(protein_id)
    return _PREFERRED_GENOME.get(match.group(1)) if match else None


def _rank(record: dict[str, Any]) -> tuple[int, str]:
    """Preferred (Chinese Spring) genome first, then alphabetical."""
    preferred = _preferred_genome(record["protein_id"])
    return (0 if preferred and record["genome"] == preferred else 1, record["genome"])


_GENE_PROTEIN_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _gene_pattern(query: str) -> re.Pattern[str]:
    """``TraesCS1A02G001800`` -> ^TraesCS1A02G001800\.[0-9]+$ (transcript of that gene)."""
    pattern = _GENE_PROTEIN_RE_CACHE.get(query)
    if pattern is None:
        pattern = re.compile("^" + re.escape(query) + r"\.[0-9]+$")
        _GENE_PROTEIN_RE_CACHE[query] = pattern
    return pattern


def _finalise(rows: list[dict[str, Any]], query: str, prefix: bool) -> list[dict[str, Any]]:
    """Rank, de-duplicate and (for prefix hits) prefer the exact gene's transcripts.

    * Prefix hits can pull in ``...LC`` paralogues of the same locus
      (``TraesCS1A02G001800`` vs ``TraesCS1A02G001800LC``); when the query is a
      gene ID and transcripts of that gene match, keep only those.
    * The same protein can sit in two duplicate genome libraries
      (``AABBDD_...`` and ``AABBBDD_...``); keep the preferred genome's copy.
    """
    records = [_record(row) for row in rows]
    records.sort(key=_rank)
    if prefix and records:
        pattern = _gene_pattern(query)
        exact_style = [r for r in records if pattern.match(r["protein_id"])]
        if exact_style:
            records = exact_style
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for record in records:
        if record["protein_id"] in seen:
            continue
        seen.add(record["protein_id"])
        unique.append(record)
    return unique


def _consistency(record: dict[str, Any]) -> dict[str, str]:
    """Compare the three tools and explain the verdict in one sentence."""
    locs = set(record["localizations"])
    tp = (record["targetp"]["prediction"] or "").strip()

    if tp == "TOO_SHORT":
        return {
            "status": "too_short",
            "note": "Sequence is shorter than 10 aa, so TargetP was not run; only DeepLoc is available.",
        }
    if tp in ("CH", "TH"):
        if "Plastid" in locs:
            return {
                "status": "agree",
                "note": f"DeepLoc (Plastid) and TargetP ({tp}) independently support a plastid destination.",
            }
        return {
            "status": "conflict",
            "note": f"TargetP predicts {tp} but DeepLoc does not report Plastid.",
        }
    if tp == "MT":
        if "Mitochondrion" in locs:
            return {
                "status": "agree",
                "note": "DeepLoc (Mitochondrion) and TargetP (MT) support each other.",
            }
        return {
            "status": "conflict",
            "note": "TargetP predicts MT but DeepLoc does not report Mitochondrion.",
        }
    if tp == "SP":
        if (locs & _SECRETORY) or "Signal peptide" in record["signals"]:
            return {
                "status": "agree",
                "note": "DeepLoc places the protein in a secretory compartment and TargetP predicts SP.",
            }
        return {
            "status": "conflict",
            "note": "TargetP predicts SP but DeepLoc does not report a secretory compartment.",
        }
    # TargetP says OTHER (no N-terminal targeting peptide).
    if locs & {"Plastid", "Mitochondrion"}:
        return {
            "status": "no_signal",
            "note": "DeepLoc predicts an organelle but TargetP finds no N-terminal targeting peptide.",
        }
    if (record["signalp"]["prediction"] or "") == "SP":
        return {
            "status": "no_signal",
            "note": "TargetP reports OTHER but SignalP predicts a signal peptide.",
        }
    return {
        "status": "agree",
        "note": "DeepLoc and TargetP agree: no N-terminal targeting peptide is predicted.",
    }


def _record(row: dict[str, Any]) -> dict[str, Any]:
    record: dict[str, Any] = {
        "genome": row["genome"],
        "protein_id": row["protein_id"],
        "localizations": _split(row["deeploc_localizations"]),
        "signals": _split(row["deeploc_signals"]),
        "membrane_types": _split(row["deeploc_memtype"]),
        "probabilities": {key: float(row[col] or 0) for key, col in _LOC_COLUMNS},
        "membrane_probabilities": {key: float(row[col] or 0) for key, col in _MEM_COLUMNS},
        "targetp": {
            "prediction": row["targetp_prediction"] or "",
            "probabilities": {key: float(row[col] or 0) for key, col in _TP_COLUMNS},
            "cleavage_site": row["tp_cs"] or "",
        },
        "signalp": {
            "prediction": row["signalp_prediction"] or "",
            "probabilities": {
                "other": float(row["sp_other"] or 0),
                "sp": float(row["sp_sp_sec_spi"] or 0),
            },
            "cleavage_site": row["sp_cs"] or "",
        },
    }
    record["consistency"] = _consistency(record)
    return record


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _query(protein_id: str, genome: str | None, prefix: bool, limit: int = 200) -> list[dict[str, Any]]:
    sql = _SELECT + "WHERE "
    params: list[Any] = []
    if genome:
        sql += "genome = %s AND "
        params.append(genome)
    if prefix:
        sql += "protein_id LIKE %s "
        params.append(_like_escape(protein_id) + "%")
    else:
        sql += "protein_id = %s "
        params.append(protein_id)
    sql += "ORDER BY genome, protein_id LIMIT %s"
    params.append(limit)
    with mysql_cursor(settings.DB_ANNOTATION) as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall()


def _genomes() -> list[str]:
    now = time.time()
    if _genomes_cache["data"] and now - _genomes_cache["ts"] < _GENOME_CACHE_TTL:
        return _genomes_cache["data"]
    with _genomes_lock:
        if _genomes_cache["data"] and time.time() - _genomes_cache["ts"] < _GENOME_CACHE_TTL:
            return _genomes_cache["data"]
        with mysql_cursor(settings.DB_ANNOTATION) as cursor:
            cursor.execute(f"SELECT DISTINCT genome FROM {_TABLE} ORDER BY genome")
            names = [row["genome"] for row in cursor.fetchall()]
        _genomes_cache["data"] = names
        _genomes_cache["ts"] = time.time()
        return names


# --------------------------------------------------------------------------- #
# endpoints
# --------------------------------------------------------------------------- #
@router.get("/protein")
def protein_annotation(
    protein_id: str = Query(
        ...,
        description="Protein ID (e.g. TraesCS2A03G0025200.1) or gene ID without the "
        "transcript suffix; a prefix match is used when the exact ID is not found.",
    ),
    genome: str | None = Query(
        None, description="Optional genome protein DB name, e.g. AABBDD_Chinese_Spring2.1.add_Description.pep."
    ),
) -> dict[str, Any]:
    """All three predictions for one protein (optionally one genome)."""
    pid = _clean_id(protein_id, "protein_id")
    g = (genome or "").strip() or None
    if g and not _ID_RE.match(g):
        raise ValidationFailure("genome contains invalid characters.")

    rows = _query(pid, g, prefix=False)
    matched_by = "exact"
    if not rows:
        rows = _query(pid, g, prefix=True)
        matched_by = "prefix"

    records = _finalise(rows, pid, prefix=matched_by == "prefix")
    return ok(
        {
            "protein_id": pid,
            "genome": g,
            "matched_by": matched_by if records else "none",
            "count": len(records),
            "records": records,
        }
    )


@router.get("/search")
def search(
    q: str = Query(..., description="Protein ID or gene ID (prefix allowed), e.g. TraesCS1A02G001800"),
    genome: str | None = Query(None, description="Restrict the search to one genome protein DB."),
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    """Search proteins by ID (exact first, then prefix) across genomes."""
    query = _clean_id(q, "q")
    g = (genome or "").strip() or None
    if g and not _ID_RE.match(g):
        raise ValidationFailure("genome contains invalid characters.")

    rows = _query(query, g, prefix=False)
    matched_by = "exact"
    if not rows:
        rows = _query(query, g, prefix=True)
        matched_by = "prefix"

    records = _finalise(rows, query, prefix=matched_by == "prefix")
    return ok(
        {
            "q": query,
            "genome": g,
            "matched_by": matched_by if records else "none",
            "count": len(records),
            "records": records[:limit],
        }
    )


@router.get("/genomes")
def genomes() -> dict[str, Any]:
    """Genome protein DBs that carry localization predictions (224)."""
    names = _genomes()
    return ok({"count": len(names), "genomes": names})


@router.get("/stats")
def stats(
    genome: str | None = Query(None, description="Genome protein DB; omit for all 224 genomes."),
) -> dict[str, Any]:
    """TargetP prediction counts overall or for one genome."""
    g = (genome or "").strip() or None
    if g and not _ID_RE.match(g):
        raise ValidationFailure("genome contains invalid characters.")
    sql = f"SELECT targetp_prediction AS prediction, COUNT(*) AS n FROM {_TABLE} "
    params: list[Any] = []
    if g:
        sql += "WHERE genome = %s "
        params.append(g)
    sql += "GROUP BY targetp_prediction ORDER BY n DESC"
    with mysql_cursor(settings.DB_ANNOTATION) as cursor:
        cursor.execute(sql, params)
        rows = cursor.fetchall()
    by_targetp = {row["prediction"]: int(row["n"]) for row in rows}
    return ok(
        {
            "genome": g,
            "total": sum(by_targetp.values()),
            "by_targetp": by_targetp,
        }
    )
