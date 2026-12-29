#!/usr/bin/env python3
"""
WheatOmics BLAST API endpoints
========================================
Deployed to: /var/www/FastAPI_backend_Port8000/routers/api_blast.py

Paths and behavior match the get_fasta_bedtools.py CGI script:
  - BLAST program paths: /usr/bin/blastp, /usr/bin/blastn (same directory as /usr/bin/blastdbcmd)
  - Database path:       /var/www/html/getfasta/blastdb/ (same as get sequence)
  - Database names:      match the front-end <select> values (Fielder_protein, AK58_protein.fasta, etc.)

Usage:
  POST /api/blast/search
    program=blastp
    database=Fielder_protein
    query=>seq\\nMSSSTG...
"""

import asyncio
import base64
import hashlib
import hmac
import os
import re
import shutil
import subprocess
import time as _time
import uuid
from typing import Optional, List
from urllib.parse import urlparse

from fastapi import APIRouter, Form, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse

from app.core.abuse_guard import current_subject
from app.core.config import settings
from app.db.mysql import mysql_cursor
from app.services.blast_jbrowse_map import MAX_TOKENS as JBROWSE_MAX_TOKENS
from app.services.blast_jbrowse_map import resolve_tokens as resolve_jbrowse_tokens
from app.services.blast_runner import (
    BLASTDBCMD, BLAST_FORMATTER, BLASTN, BLASTP, BLASTX,
    BLAST_PROG_MAP, DB_DIR, TBLASTN, TBLASTX,
    count_active_jobs, read_status, write_params, write_status,
)

router = APIRouter(prefix="/blast", tags=["BLAST"])


# Binary paths, DB dir and the job state files moved to
# app/services/blast_runner.py — shared with the standalone job daemon.

MAX_QUERY_LENGTH = 100_000  # 查询序列最大字符数

#: uuid4 job id — accepted shape for /status/{job_id} (also guards the path
#: join against traversal).
_JOB_ID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

#: Result files that the signed-download route may serve.
_RESULT_FILE_NAMES = frozenset(
    {"result.tsv", "result.txt", "result.tsv.gz", "result.txt.gz"}
)


def _result_signature(job_id: str, filename: str, expires: int) -> str:
    """HMAC-SHA256 for one expiring BLAST result URL."""
    secret = settings.BLAST_RESULT_SIGNING_SECRET
    if not secret:
        raise HTTPException(
            500,
            "BLAST result signing is not configured (BLAST_RESULT_SIGNING_SECRET).",
        )
    message = f"{job_id}/{filename}/{expires}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _signed_result_url(job_id: str, filename: str, expires: int) -> str:
    sig = _result_signature(job_id, filename, expires)
    return (
        f"{settings.BLAST_SITE_BASE_URL}/api/blast/result/{job_id}/{filename}"
        f"?expires={expires}&sig={sig}"
    )


def _sign_download_urls(
    job_id: str, urls: Optional[dict]
) -> Optional[dict]:
    """Turn stored raw /blast_results/ URLs into expiring signed API URLs.

    The on-disk status.json keeps the raw URLs (internal state only).  Every
    API response gets freshly signed URLs, so a link expires without breaking
    the result page: reloading the page calls /status again and gets new ones.
    """
    if not urls:
        return urls
    expires = int(_time.time()) + settings.BLAST_RESULT_URL_TTL_SECONDS
    signed = {}
    for name, raw_url in urls.items():
        filename = os.path.basename(urlparse(str(raw_url)).path)
        if filename not in _RESULT_FILE_NAMES:
            continue
        signed[name] = _signed_result_url(job_id, filename, expires)
    return signed


#: BLAST database names — path traversal guard for the `database` form field.
#: Without this, "database=/etc/passwd" makes os.path.join(DB_DIR, name) land
#: outside DB_DIR (an existence oracle + reads of arbitrary BLAST indexes).
_DB_NAME_RE = re.compile(r"^[\w.\-]+$")

#: wait=true poll loop: how often to check the job status file.
_SYNC_POLL_INTERVAL_SECONDS = 0.5
#: Total time a wait=true request may wait for its job. Must stay below
#: gunicorn's worker timeout=1200 (gunicorn.conf.py); jobs queued behind
#: others legitimately take a while, so this is generous.
_SYNC_POLL_TIMEOUT_SECONDS = 1100

#: Aggregated "sequence retrieval" databases. They concatenate whole genome
#: sets (all_genomes / all_other_genomes / all_Allohexaploid), so a BLAST search
#: against them is prohibitively expensive. They are used by the sequence
#: retrieval endpoints (e.g. /api/sequence/chromosomes?database=all_genomes)
#: and must not be offered in the BLAST database picker.
SEQUENCE_ONLY_DBS = frozenset({
    "all_genomes",
    "all_other_genomes",
})

#: Whole-genome hexaploid aggregate alias. The user-facing aggregate is the set
#: of 21 per-chromosome aggregate DBs (all_Allohexaploidchr1A ... chr7D), shown
#: in All-in-one; BLAST 2.12 cannot alias those 21 aliases again (file-handle
#: limit), so this whole-genome alias is hidden.
HIDDEN_AGGREGATE_ALIASES = frozenset({"all_Allohexaploid"})

#: Legacy BLAST alias databases whose DBLIST entries predate the 2026-10 database
#: renaming (ploidy prefix + .add_Description suffix). Every member is dangling,
#: so blastdbcmd fails on them; they are kept on disk for reference only and
#: must not be offered in the picker.
LEGACY_ALIAS_DBS = frozenset({
    "all_Diploid",
    "all_OtherTriticeae",
    "all_tri6",
    "all_Allotetraploid",
    "all1_genomes", "all2_genomes", "all3_genomes", "all4_genomes",
    "all5_genomes", "all6_genomes", "all7_genomes",
})

#: On-disk databases that are broken (blastdbcmd cannot open them) and must not
#: be offered until they are re-indexed/removed. `Foma.pep` (mdb_env_open
#: failure) was deleted on 2026-10-26; the name stays here as a guard in case an
#: old backup is restored.
#: Third-generation transcript library kept separate from the All genes
#: aggregate and exposed as its own entry in All-in-one / Combined databases.
SEPARATE_AGGREGATE_DBS = frozenset({
    "PacBioFullLengthcDNA",
    "PacBioFullLengthcDNA.Triticum_aestivum",
    "PacBioFullLengthcDNA.Triticum_monococcum",
    "PacBioFullLengthcDNA.Hordeum",
})

BROKEN_DB_BASES = frozenset({"Foma.pep"})

#: Superseded duplicate BLAST builds. `CS21_S1_S2_S3_All_NLR` is the 2024-08
#: multi-volume build; `CS21_S1_S2_S3_All_NLR.fasta` is the 2026-09 rebuild of
#: the very same 105 sequences (identical entry-list md5), so only the newer
#: build is offered.
DUPLICATE_ALIAS_DBS = frozenset({"CS21_S1_S2_S3_All_NLR"})

#: Superseded WGS contig builds. Four wild-relative genomes (T. monococcum,
#: Ae. speltoides, durum 'Strongfield', Ae. sharonensis) were indexed three
#: times: the 2026-09 ``Other_*`` rebuild plus two 2024 builds, all with the
#: same sequence count and total bases. Only the ``Other_*`` build carries a
#: ``.fai`` (getfasta / PrimerServer) and is kept; the other two per genome are
#: duplicate indexes of the same assembly, so they are not offered as separate
#: BLAST targets (same policy as DUPLICATE_ALIAS_DBS).
SUPERSEDED_WGS_BUILDS = frozenset({
    "TGAC_WGS_monococcum.scaffold_v1", "TGAC_WGS_monococcum_v1",
    "TGAC_WGS_speltoides.scaffold_v1", "TGAC_WGS_speltoides_v1",
    "TGAC_WGS_strongfield.scaffold_v1", "TGAC_WGS_strongfield_v1",
    "TSL_WGS_sharonensis.scaffold_v1", "TSL_WGS_sharonensis_v1",
})

#: Legacy singular aggregate aliases. `all_gene` / `all_protein` are duplicates
#: of the maintained `all_genes` / `all_proteins` (identical counts, total
#: length and DBLIST members, rebuilt 2026-10-24), so only the plural aliases
#: are offered in the picker.
LEGACY_AGGREGATE_ALIASES = frozenset({"all_gene", "all_protein"})

#: Databases that must never be advertised as BLAST targets.
HIDDEN_BLAST_DBS = (
    SEQUENCE_ONLY_DBS | LEGACY_ALIAS_DBS | BROKEN_DB_BASES
    | DUPLICATE_ALIAS_DBS | LEGACY_AGGREGATE_ALIASES | HIDDEN_AGGREGATE_ALIASES
    | SUPERSEDED_WGS_BUILDS
)

#: BLAST-only databases that have no genome_registry row: 2013-era WGS contig
#: assemblies of wild relatives. They are not in JBrowse and have no annotation,
#: so they must not be pushed into the genome catalogue; their picker label
#: lives here. Anything with a registry row uses display_name instead.
BLAST_ONLY_LABELS = {
    "Other_TGAC_WGS_monococcum.scaffold_v1": "T. monococcum (TGAC WGS)",
    "Other_TGAC_WGS_speltoides.scaffold_v1": "Ae. speltoides (TGAC WGS)",
    "Other_TGAC_WGS_strongfield.scaffold_v1": "Durum wheat Strongfield (TGAC WGS)",
    "Other_TSL_WGS_sharonensis.scaffold_v1": "Ae. sharonensis (TSL WGS)",
}

# === BLAST 数据库元数据（类型 / 组装） ===
#: Per-chromosome split databases: `<assembly>.genome_Chr1A`, `<assembly>.genome_chr1H`, ...
_DB_CHROM_RE = re.compile(r"\.genome_[Cc]hr([0-9]{1,2}[A-Za-z]{0,4})$")
#: Legacy per-chromosome aliases without the `.genome_` infix: `all_Allohexaploidchr1A`.
_DB_CHROM_ALT_RE = re.compile(r"[Cc]hr([0-9]{1,2}[A-Za-z]{0,4})$")

#: Annotation-level suffixes and their database kind.
_DB_ANNOTATION_SUFFIXES = (
    (".add_Description.cds", "cds"),
    (".add_Description.pep", "protein"),
)

#: assembly_level values that mean "chromosome-level assembly".
CHROMOSOME_LEVELS = frozenset({
    "Chromosome", "Complete Genome", "Complete genome",
    "Partial chromosome", "draft chromosome level",
})

#: Display normalisation: every chromosome-level flavour is reported as
#: "Chromosome" (the picker does not show the Chromosome badge anyway).
CHROMOSOME_LEVEL_ALIASES = {
    "Complete Genome": "Chromosome",
    "Complete genome": "Chromosome",
    "Partial chromosome": "Chromosome",
    "draft chromosome level": "Chromosome",
}


def _db_base_kind_chromosome(name: str) -> tuple[str, str, str | None]:
    """Split a BLAST database name into (assembly base, kind, chromosome)."""
    if name in SEPARATE_AGGREGATE_DBS:
        return name, "aggregate", None
    m = _DB_CHROM_RE.search(name)
    if m:
        return name[: m.start()], "chromosome", m.group(1)
    m = _DB_CHROM_ALT_RE.search(name)
    if m:
        return name[: m.start()], "chromosome", m.group(1)
    if name.startswith("all_"):
        return name, "aggregate", None
    for suffix, kind in _DB_ANNOTATION_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)], kind, None
    if name.endswith(".genome"):
        return name[:-len(".genome")], "genome", None
    if ".scaffold" in name:
        base = re.sub(r"\.scaffold.*$", "", name)
        return base or name, "genome", None
    return name, "other", None


#: Content-derived assembly-level overrides for DBs whose genome_registry row is
#: missing or wrong (Scaffold/Contig/Draft rows that are actually 21/14/7
#: chromosome assemblies etc.). Regenerated by scripts/make_level_overrides.py.
_DB_LEVELS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "services", "data", "blast_db_levels.json",
)
_DB_LEVELS_CACHE: dict[str, object] = {"mtime": None, "map": {}}


def _db_level_overrides() -> dict[str, dict]:
    try:
        mtime = os.path.getmtime(_DB_LEVELS_FILE)
    except OSError:
        return {}
    if _DB_LEVELS_CACHE.get("mtime") != mtime:
        try:
            import json
            with open(_DB_LEVELS_FILE, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                _DB_LEVELS_CACHE["map"] = data
                _DB_LEVELS_CACHE["mtime"] = mtime
        except (OSError, ValueError):
            return _DB_LEVELS_CACHE.get("map") or {}
    return _DB_LEVELS_CACHE.get("map") or {}


def _registry_category(row: dict) -> str | None:
    """Species category id from genome_registry (ploidy/species), not keywords."""
    ploidy = (row.get("ploidy") or "").strip().upper()
    text = ((row.get("species") or "") + " " + (row.get("common_name") or "")).lower()
    if "hordeum" in text or "barley" in text:
        return "barley"
    if "secale" in text or "rye" in text:
        return "rye"
    if "ponticum" in text:
        return "thinopyrum_ponticum"
    if ploidy == "AABBRR":
        return "triticale"
    if "AABBDD" in ploidy:
        return "hexaploid_wheat"
    if ploidy == "AABB":
        return "tetraploid_wheat"
    if ploidy in ("AA", "DD"):
        return "diploid_wheat"
    if ploidy:
        return "other_triticeae"
    return None


def _assembly_level_map() -> dict[str, dict]:
    """Map blast_* base names to registry info (assembly level, dataset id).

    genome_registry stores base names without file suffix (``AABBDD_AK58``),
    which matches the base derived from BLAST db names. Best effort: when MySQL
    is unavailable the API still works, only quality badges/filtering go away.
    """
    try:
        with mysql_cursor(settings.DB_LITERATURE) as cursor:
            cursor.execute(
                "SELECT dataset_id, blast_genome_db, blast_cds_db, blast_pep_db, "
                "assembly_level, chromosome_count, species, common_name, ploidy, "
                "display_name "
                "FROM genome_registry"
            )
            rows = cursor.fetchall()
    except Exception:
        return {}
    out: dict[str, dict] = {}
    for row in rows:
        level = (row.get("assembly_level") or "").strip() or None
        entry = {
            "assembly_level": level,
            "chromosome_level": level in CHROMOSOME_LEVELS,
            "chromosome_count": row.get("chromosome_count"),
            "dataset_id": row.get("dataset_id"),
            "category": _registry_category(row),
            # Human-readable assembly label (JBrowse card title / genome registry
            # display_name). Only a label: the BLAST database names on disk are
            # never derived from it, so a rename here cannot break a lookup.
            "display_name": (row.get("display_name") or "").strip() or None,
        }
        for key in (row.get("blast_genome_db"), row.get("blast_cds_db"),
                    row.get("blast_pep_db"), row.get("dataset_id")):
            key = (key or "").strip()
            if key:
                out.setdefault(key, entry)
    for base, override in _db_level_overrides().items():
        base = (base or "").strip()
        level = (override or {}).get("assembly_level") or None
        if not base or not level:
            continue
        out[base] = {
            "assembly_level": level,
            "chromosome_level": level in CHROMOSOME_LEVELS,
            "chromosome_count": (override or {}).get("chromosome_count"),
            "dataset_id": (out.get(base) or {}).get("dataset_id"),
            "category": (out.get(base) or {}).get("category"),
            "display_name": (out.get(base) or {}).get("display_name"),
        }
    return out


def _db_meta(name: str, level_map: dict[str, dict]) -> dict:
    base, kind, chromosome = _db_base_kind_chromosome(name)
    # Merge the base-name entry with the full-name one instead of taking the
    # first hit: a scaffold DB (`AABB_Chili.scaffold`) has a base entry in the
    # levels override file (assembly level only) *and* a full-name registry
    # entry that carries display_name. The full name wins where it has a value,
    # the base fills the rest; `level_map[base] or level_map[name]` used to drop
    # the label in that case.
    info = dict(level_map.get(base) or {})
    for _k, _v in (level_map.get(name) or {}).items():
        if _v not in (None, ""):
            info[_k] = _v
    if kind == "aggregate":
        info = {}
    level = info.get("assembly_level")
    level = CHROMOSOME_LEVEL_ALIASES.get(level, level)
    if not level and ".scaffold" in name.lower():
        level = "Scaffold"
    meta = {
        "kind": kind,
        "chromosome": chromosome,
        "assembly_level": level,
        "chromosome_level": bool(info.get("chromosome_level")) or level in CHROMOSOME_LEVELS,
    }
    if info.get("display_name"):
        # Same label as the JBrowse gateway card and /api/genomes display_name,
        # so a genome is called the same thing in BLAST and in the browser.
        meta["display_name"] = info["display_name"]
    elif name in BLAST_ONLY_LABELS:
        # BLAST-only WGS contig assembly with no registry row.
        meta["display_name"] = BLAST_ONLY_LABELS[name]
    if kind == "genome" and info.get("chromosome_count"):
        meta["chromosome_count"] = info["chromosome_count"]
    if kind == "chromosome" and name.startswith(("all_Allohexaploidchr", "all_Allotetraploidchr")):
        # Per-chromosome aggregates of chromosome-level assemblies.
        meta["assembly_level"] = "Chromosome"
        meta["chromosome_level"] = True
    return meta


# === BLAST 数据库分类体系 ===
# 与 wheatomics.sdau.edu.cn 前端页面一致，按基因组倍性/物种分类
# 通过数据库名关键词匹配自动归类，未匹配的归入 "Other"
DB_CLASSIFICATION = [
    {
        "id": "aggregated",
        "label": "All-in-one databases",
        "description": "Aggregated databases spanning multiple genomes",
        "keywords": [
            "all_gene", "all_protein", "all_genomes", "all_",
        ],
    },
    {
        "id": "hexaploid_wheat",
        "label": "Hexaploid wheat genome",
        "description": "Common wheat (Triticum aestivum)",
        "keywords": [
            # Wheat_IWGSC_RefSeq, Chinese Spring (all versions)
            "iwgsc", "chinese_spring", "cs-iaas", "cs-cau",
            # Common wheat cultivars
            "fielder", "zang1817", "arinagrfor", "jagger", "julius",
            "longreach_lancer", "cdc_landmark", "mace", "norin61",
            "cdc_stanley", "sy_mattis", "renan", "kariega",
            "attraktion", "kn9204", "ak58", "chuanmai",
            "cwi86942", "triticum_spelta",
            # Chinese cultivars (two-letter/short codes)
            "jm22", "jm47", "ym158", "xy6", "xn6028", "s4185",
            "nc4", "mzm", "kf11", "hd6172", "cm42", "bj8",
            "amn", "abo", "zm16", "zm22", "zm366",
            "multiovary", "z8425b", "ym33",
            "jin50", "jm44", "sumai3", "nc99bgtag11", "keumkang", "timstein", "soissons", "boost",
            "triticum_aestivum_alchemy",
            # scaffold-assembly cultivars whose registry row has no ploidy/species
            "paragon", "robigus", "weebill", "cadenza", "claire",
            "arinalrfor",
        ],
    },
    {
        "id": "tetraploid_wheat",
        "label": "Tetraploid wheat genome",
        "description": "Durum wheat, wild emmer, domesticated emmer (Triticum turgidum, Triticum dicoccoides)",
        "keywords": [
            "wild_emmer", "durum", "langdon",
            "triticum_timopheevii", "triticum_turgidum",
            "kronos", "chili", "mahmoudi", "pi192051", "pi94760",
            # carthlicum / dika wheat (CWI 22960, 2026)
            "carthlicum", "dika",
        ],
    },
    {
        "id": "diploid_wheat",
        "label": "Diploid wheat genome and wild relatives",
        "description": "Aegilops tauschii, Triticum urartu, Triticum monococcum",
        "keywords": [
            "urartu", "monococcum", "ta299", "ta10622",
            "tauschii",  # catches all Aegilops tauschii accessions
            "other_wheat_progenitor",
        ],
    },
    {
        "id": "triticale",
        "label": "Triticale (AABBRR)",
        "description": "Hexaploid triticale (AABBRR): PT and ZX830",
        "keywords": [
            "aabbrr", "triticale",
        ],
    },
    {
        "id": "thinopyrum_ponticum",
        "label": "Thinopyrum ponticum",
        "description": "Decaploid Thinopyrum ponticum genome (2026, 41.33 Gb / 70 chromosomes)",
        "keywords": [
            "ponticum",  # Thinopyrum_ponticum_decaploid.* 以及旧 Thinopyrum_ponticum
        ],
    },
    {
        "id": "rye",
        "label": "Rye genome",
        "description": "Cultivated rye (Secale cereale) and rye assemblies (RR)",
        "keywords": ["secale", "cereale", "rye"],
    },
    {
        "id": "other_triticeae",
        "label": "Other Triticeae genome",
        "description": "Rye (Secale cereale), Thinopyrum, Elymus, non-tauschii Aegilops species, Dasypyrum, Leymus, Roegneria",
        "keywords": [
            "rye_", "thinopyrum_", "elymus_",
            "ae.",  # matches ae.speltoides, ae.longissima, etc. (NOT Ae_tauschii which uses underscore)
            "aegilops_mutica", "aegilops_umbellulata", "aegilops_comosa",
            "aegilops_geniculata", "aegilops_ventricosa",
            # 4DWheat 二倍体 Aegilops（2026-11）：Ae. markgrafii / Ae. uniaristata
            # 的新库名（CC_Aegilops_markgrafii_…、NN_Aegilops_uniaristata_…）不命中
            # 任何既有分类，补物种专名关键词（无下划线缩写形式一并覆盖）。
            "aegilops_markgrafii", "aegilops_uniaristata",
            "markgrafii", "uniaristata",
            "aemarkgrafii", "aeuniaristata", "aeumbellulata",
            "aecomosa", "dasypyrum_", "roegneria_", "leymus_",
            "rm271",
        ],
    },
    {
        "id": "barley",
        "label": "Barley genome",
        "description": "Barley (Hordeum vulgare) - Morex, Golden Promise, Qingke, and wild accessions",
        "keywords": [
            "barley.", "barley_", "hordeum_", "morex", "qingke",
            "golden_promise", "golden_melon", "barke_v2",
            # Barley accession patterns (FT, HID, HOR, WBDC, ZDM series)
            "ft11", "ft67", "ft144", "ft628", "ft262", "ft286", "ft333", "ft880",
            "hid055", "hid101", "hid249", "hid357", "hid380",
            "hor_", "wbdc", "zdm",
            # Named barley cultivars
            "10tj18", "aizu_6", "akashinriki", "bonus", "bowman",
            "chikurin", "foma", "hockett", "igri", "maximus",
            "oun333", "rgt_planet",
        ],
    },
]


def _classify_db(db_name: str) -> str:
    """Return the category ID for a database name."""
    name_lower = db_name.lower()
    for cat in DB_CLASSIFICATION:
        if any(kw in name_lower for kw in cat["keywords"]):
            return cat["id"]
    return "other"

# Disk-cached DB directory listing. Without this, list_dbs("blastn") takes
# 90+ seconds on /var/www/html/getfasta/blastdb/ (thousands of multi-volume
# index files across hundreds of genome databases), which starves the
# threadpool and makes every other FastAPI request time out.
#
# Cache TTL: 1 hour. BLAST DB layout changes only when an admin runs
# makeblastdb, so 1h is safe and avoids re-scanning the directory per request.
_DB_LIST_CACHE: dict[str, tuple[float, list[str]]] = {}
_DB_LIST_TTL_SECONDS = 3600.0

# Explicitly hidden registry assemblies (visible=0) must not be advertised as
# BLAST targets either.  Cache this small lookup so listing thousands of BLAST
# databases does not add a MySQL round-trip on every request.
_HIDDEN_BLAST_CACHE: dict[str, object] = {"ts": 0.0, "bases": frozenset()}
_HIDDEN_BLAST_TTL_SECONDS = 60.0


def _hidden_registry_blast_bases() -> frozenset[str]:
    """BLAST DB base names/aliases belonging to ``genome_registry.visible=0`` rows."""
    now = _time.time()
    cached = _HIDDEN_BLAST_CACHE
    if cached["bases"] and now - float(cached["ts"] or 0) < _HIDDEN_BLAST_TTL_SECONDS:
        return cached["bases"]  # type: ignore[return-value]
    bases: set[str] = set()
    try:
        with mysql_cursor(settings.DB_LITERATURE) as cursor:
            cursor.execute(
                "SELECT dataset_id, blast_genome_db, blast_cds_db, blast_pep_db "
                "FROM genome_registry WHERE visible=0"
            )
            for row in cursor.fetchall():
                for key in ("dataset_id", "blast_genome_db", "blast_cds_db", "blast_pep_db"):
                    value = (row.get(key) or "").strip()
                    if value:
                        bases.add(value)
    except Exception:
        # Never hide the whole picker because the registry is temporarily down.
        bases = set()
    cached["ts"] = now
    cached["bases"] = frozenset(bases)
    return cached["bases"]  # type: ignore[return-value]


def _is_hidden_blast_db(db_name: str, hidden_bases: frozenset[str]) -> bool:
    """Whether a BLAST database belongs to a registry row hidden from the site."""
    if not hidden_bases:
        return False
    base, _kind, _chrom = _db_base_kind_chromosome(db_name)
    candidates = {db_name, base}
    for candidate in list(candidates):
        for hidden in hidden_bases:
            if candidate == hidden:
                return True
            # Mianyang.cds / AABBDD_Mianyang.genome style aliases
            if candidate.startswith(hidden + ".") or candidate.startswith(hidden + "_"):
                return True
    return False

# blast 输出格式（outfmt 6 的列）
def _program_db_type(program: str) -> str:
    """Return the database type for a program: prot (protein) or nuc (nucleotide)."""
    return "prot" if program in ("blastp", "blastx", "tblastx") else "nuc"


def _strip_volume(name: str) -> str:
    """Strip the .00/.01 volume suffix from a multi-volume BLAST DB and return the base name."""
    return re.sub(r"\.\d{2,}$", "", name)


def list_dbs(program: str) -> List[str]:
    """List the available BLAST databases (disk-cached, TTL 1h).

    /var/www/html/getfasta/blastdb/ has thousands of multi-volume index
    files across hundreds of genomes; scanning it per request takes 90+
    seconds and starves the worker threadpool. Cache for 1 hour.
    """
    cached = _DB_LIST_CACHE.get(program)
    if cached is not None:
        ts, names = cached
        if (_time.time() - ts) < _DB_LIST_TTL_SECONDS:
            return names

    if not os.path.isdir(DB_DIR):
        return []
    # 蛋白库索引: .pin .phr/.phd .psq/.psd | 核酸库索引: .nin .nhr .nsq
    # 完整 BLAST 索引扩展名:
    #   .pin/.phr/.phd/.psq/.psd = 蛋白核心索引 | .pal = 蛋白别名
    #   .nin/.nsq/.nhr/.ndb/.not/.ntf/.nto = 核酸核心索引 | .nal = 核酸别名
    # An alias file (.nal / .pal) can stand on its own and point at
    # other aliases / volume files anywhere on disk, so we accept any
    # single file that has a BLAST-DB-like extension.
    prot_exts = (".pin", ".phr", ".phd", ".psq", ".psd", ".pal")
    nuc_exts  = (".nin", ".nsq", ".nhr", ".ndb", ".not", ".ntf", ".nto", ".nal")
    exts = prot_exts if _program_db_type(program) == "prot" else nuc_exts
    dbs = {}
    for f in os.listdir(DB_DIR):
        for ext in exts:
            if f.endswith(ext):
                name = f[:-(len(ext))]
                name = _strip_volume(name)
                dbs[name] = dbs.get(name, 0) + 1
    # A real BLAST DB is valid with as few as ONE index file (e.g. a
    # single .nal alias file pointing at a multi-volume .00/.01 split,
    # or a fresh makeblastdb that's only produced .nsq + .nto so far).
    names = sorted(dbs.keys())
    _DB_LIST_CACHE[program] = (_time.time(), names)
    return names


def check_db_exists(db_name: str, program: str) -> bool:
    """Return whether a database has BLAST index files."""
    exts = (".pin", ".phr", ".phd", ".psq", ".psd", ".pal") \
        if _program_db_type(program) == "prot" \
        else (".nin", ".nsq", ".nhr", ".ndb", ".not", ".ntf", ".nto", ".nal")
    full = os.path.join(DB_DIR, db_name)
    return any(os.path.exists(full + ext) for ext in exts)



def _validate_and_normalize_query(program: str, query: str) -> str:
    """Common validation shared by both wait modes."""
    VALID_PROGRAMS = {"blastp", "blastn", "blastx", "tblastn", "tblastx"}
    if program not in VALID_PROGRAMS:
        raise HTTPException(400, f"不支持的 BLAST 程序: {program}，可选: {sorted(VALID_PROGRAMS)}")
    query = query.strip()
    if not query:
        raise HTTPException(400, "查询序列不能为空")
    if len(query) > MAX_QUERY_LENGTH:
        raise HTTPException(400,
            f"查询序列过长（{len(query)} 字符），最大允许 {MAX_QUERY_LENGTH} 字符")
    if not query.startswith(">"):
        query = ">query\n" + query
    return query


async def _wait_for_job(job_id: str, program: str, dbs: list[str],
                        query: str, evalue: float, max_targets: int) -> dict:
    """Poll a job to a terminal state and build the synchronous response.

    The blast daemon executes the job; this just waits (async sleep, no
    thread held). On error/stale the message recorded by the executor is
    re-raised with its recorded status code (timeout=504, failure=500).
    """
    deadline = _time.time() + _SYNC_POLL_TIMEOUT_SECONDS
    while True:
        data = read_status(job_id)  # stale rewrite detects a dead daemon
        if data is not None:
            status = data.get("status")
            if status == "done":
                download_urls = _sign_download_urls(
                    job_id, data.get("download_urls") or {}
                )
                return {
                    "success": True,
                    "program": program,
                    "database": dbs,
                    "parameters": {"evalue": evalue, "max_target_seqs": max_targets},
                    "query_header": query.strip().split("\n")[0],
                    "outfmt": list(download_urls.keys()),
                    "download_url": download_urls,
                    "attribution": data.get("attribution"),
                }
            if status in ("error", "stale"):
                raise HTTPException(data.get("status_code") or 500,
                                    data.get("message") or "BLAST 执行失败")
        if _time.time() >= deadline:
            raise HTTPException(
                504,
                f"BLAST 超时（>{_SYNC_POLL_TIMEOUT_SECONDS // 60}分钟未完成）—— "
                f"job 可能仍在排队，可稍后查询 GET /api/blast/status/{job_id}",
            )
        await asyncio.sleep(_SYNC_POLL_INTERVAL_SECONDS)


@router.post("/search")
async def blast_search(
    program: str = Form(default="blastp",
        description="blastp (protein→protein DB) / blastn (nucleotide→nucleotide DB) / blastx (translated nucleotide→protein DB) / tblastn (protein→translated nucleotide DB) / tblastx (translated nucleotide→translated nucleotide DB)"),
    database: str = Form(default=...,
        description="Database name(s), comma-separated, e.g. Fielder_protein,AK58_protein.fasta"),
    query: str = Form(default=...,
        description="Query sequence in FASTA format"),
    evalue: float = Form(default=10.0, ge=0, le=1000,
        description="E-value threshold (0-1000)"),
    max_targets: int = Form(default=1000, ge=1, le=50000, alias="max_target_seqs",
        description="Maximum number of hits to return (1-50000)"),
    word_size: Optional[int] = Form(default=None),
    matrix: Optional[str] = Form(default=None),
    outfmt: str = Form(default="tabular",
        description="Result format: tabular (default, outfmt 6, includes ppos/btop and a trailing sdb=subject-database column) / traditional (outfmt 0 pairwise alignments) / both (generate both)"),
    wait: bool = Form(default=True,
        description="true=wait for completion (default, backward-compatible for existing callers); false=return job_id immediately and poll /api/blast/status/{job_id}"),
):
    """Run a BLAST search; results are saved to files and download links are returned.

    All jobs are executed by the standalone blast daemon (wheatomics-blastd.service),
    unaffected by API worker recycling/restarts. wait=true (default): enqueue and
    poll to completion, returning download_url (no changes needed for existing
    agents/scripts); wait=false: return job_id immediately and poll
    GET /api/blast/status/{job_id}.

    Example call:
      curl -X POST "https://wheatomics.sdau.edu.cn/api/blast/search" \\n        -d "program=blastp" \\n        -d "database=Fielder_protein" \\n        --data-urlencode "query=>test\\nMSSSTG..."
    """
    query = _validate_and_normalize_query(program, query)
    if outfmt not in ("tabular", "traditional", "both"):
        raise HTTPException(400,
                            f"不支持的 outfmt: {outfmt}，可选: tabular / traditional / both")

    blast_path = BLAST_PROG_MAP.get(program, BLASTP)
    if not os.path.exists(blast_path):
        raise HTTPException(500, f"BLAST 程序不存在: {blast_path}")

    # ---- 检查数据库 ----
    dbs = [d.strip() for d in database.split(",") if d.strip()]
    if not dbs:
        raise HTTPException(400, "请指定至少一个数据库")
    if len(dbs) > 20:
        raise HTTPException(400, f"一次最多搜索 20 个数据库（收到 {len(dbs)} 个）")
    for d in dbs:
        if not _DB_NAME_RE.fullmatch(d):
            raise HTTPException(
                400,
                f"非法数据库名: {d!r}（仅允许字母/数字/下划线/点/连字符）",
            )

    missing = [d for d in dbs if not check_db_exists(d, program)]
    if missing:
        raise HTTPException(404,
            f"以下数据库在 {DB_DIR} 中找不到索引: {missing}")

    if count_active_jobs() >= settings.BLAST_MAX_QUEUED:
        raise HTTPException(
            429,
            f"BLAST 任务队列已满（排队/运行中 ≥ {settings.BLAST_MAX_QUEUED}），请稍后再试。",
        )

    subject = current_subject()
    subject_limit = int(settings.BLAST_MAX_ACTIVE_PER_SUBJECT)
    if (
        subject
        and subject_limit > 0
        and count_active_jobs(subject) >= subject_limit
    ):
        raise HTTPException(
            429,
            f"该客户端（API Key / IP）已有 {subject_limit} 个 BLAST 任务在排队或运行，"
            "请等待完成后再提交。",
        )

    result_dir = settings.BLAST_RESULT_DIR
    result_dir.mkdir(parents=True, exist_ok=True)
    job_id = str(uuid.uuid4())
    params = {
        "dbs": dbs, "program": program, "query": query,
        "evalue": evalue, "max_targets": max_targets,
        "word_size": word_size, "matrix": matrix,
        "outfmt": outfmt,
    }
    if subject:
        params["_subject"] = subject

    # Single channel: enqueue for the blast daemon in both modes.
    write_params(job_id, **params)
    write_status(job_id, status="pending", created_at=_time.time(),
                 message="Queued for BLAST.")

    if wait:
        # Synchronous contract (default) — poll the daemon to completion,
        # preserving the exact response shape callers already rely on.
        return await _wait_for_job(job_id, program, dbs, query, evalue, max_targets)

    # Async mode — return immediately; the frontend polls /status/{job_id}.
    return {
        "success": True,
        "job_id": job_id,
        "status": "pending",
        "status_url": f"/api/blast/status/{job_id}",
        "message": "BLAST job submitted; poll the status_url for completion.",
    }


@router.get("/status/{job_id}")
async def blast_job_status(job_id: str):
    """Poll a BLAST job's status (jobs submitted with wait=false).

    Returns {"success", "job_id", "status": pending|running|done|error|stale,
    "message", "download_urls", "attribution"}. download_urls is populated when
    done; for error/stale check message. attribution (tabular jobs only) is the
    per-hit sdb-column summary: {rows, attributed, ambiguous, unattributed,
    databases, skipped} — see app/services/blast_db_attribution.py.
    job_id must be in uuid4 format, otherwise 404.
    """
    if not _JOB_ID_RE.match(job_id):
        raise HTTPException(404, "Invalid job id")
    data = read_status(job_id)
    if data is None:
        raise HTTPException(404, "Job not found")
    return {
        "success": True,
        "job_id": job_id,
        "status": data.get("status"),
        "message": data.get("message", ""),
        "download_urls": _sign_download_urls(job_id, data.get("download_urls")),
        "attribution": data.get("attribution"),
    }


@router.get("/result/{job_id}/{filename}")
def blast_result_download(
    job_id: str,
    filename: str,
    expires: int = Query(..., description="Unix expiry of this signed download URL"),
    sig: str = Query(..., description="HMAC-SHA256 signature from /api/blast/status"),
):
    """Download a BLAST result file via an expiring HMAC-signed URL.

    Raw /blast_results/ directory access is blocked at the web server; the
    /api/blast/status and /api/blast/search responses hand out these signed
    links instead. A reload of the result page obtains a fresh link.
    """
    if not _JOB_ID_RE.match(job_id) or filename not in _RESULT_FILE_NAMES:
        raise HTTPException(404, "Result not found")
    expected = _result_signature(job_id, filename, expires)
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(403, "Invalid result download signature")
    if expires < int(_time.time()):
        raise HTTPException(403, "Result download link expired; reload the result page")
    path = settings.BLAST_RESULT_DIR / job_id / filename
    if not path.is_file():
        raise HTTPException(404, "Result file not found")
    return FileResponse(path, filename=filename)


@router.get("/database/{db}/jbrowse")
async def blast_database_jbrowse(
    db: str,
    tokens: str = Query(
        "",
        description="Comma-separated subject ids / chromosome tokens taken from the hit table "
                    "(e.g. Chr1A_AK58,Chr1B_AK58 or the chrom= token of a hit's loc= field).",
    ),
):
    """Resolve a BLAST database's subject ids to JBrowse refseq names.

    Usage:
        GET /api/blast/database/AABBDD_AK58.genome/jbrowse?tokens=Chr1A_AK58,Chr1B_AK58

    BLAST subject ids are not JBrowse ``loc`` names (``Chr1A_AK58`` vs
    ``chr1A``), and a hit does not necessarily come from an assembly that has a
    browser at all. The mapping is precomputed by
    ``scripts/build_blast_jbrowse_map.py`` (length-first chromosome matching,
    so a mismatched assembly version is rejected instead of jumping to wrong
    coordinates). The response tells the caller:

      available / reason  - whether a JBrowse link can be offered at all
      dataset / browser   - which JBrowse dataset the db belongs to
      template            - ``/jbrowse-1.12.3-release/?data=AK58&loc={loc}``
      resolved            - {requested token: JBrowse refseq name}
      unresolved          - tokens with no attributable refseq (empty links)
    """
    if not _DB_NAME_RE.fullmatch(db):
        raise HTTPException(400, f"Invalid database name: {db!r}")
    token_list = [t.strip() for t in tokens.split(",") if t.strip()]
    if len(token_list) > JBROWSE_MAX_TOKENS:
        raise HTTPException(
            400,
            f"Too many tokens ({len(token_list)}); max {JBROWSE_MAX_TOKENS} per call",
        )
    return {"success": True, **resolve_jbrowse_tokens(db, token_list)}


@router.get("/databases")
async def list_databases(
    program: Optional[str] = Query(None, description="blastp/blastn/blastx/tblastn/tblastx/empty=all")
):
    """List the available BLAST databases (grouped by protein/nucleotide).

    The huge sequence-retrieval-only aggregate databases (SEQUENCE_ONLY_DBS:
    all_genomes / all_other_genomes / all_Allohexaploid) are not included in
    this list; they remain available through /api/sequence/*.
    """
    db_type = _program_db_type(program) if program else None
    prot_dbs = list_dbs("blastp") if db_type in (None, "prot") else []
    nuc_dbs = list_dbs("blastn") if db_type in (None, "nuc") else []
    # Sequence-retrieval-only aggregate DBs are not valid BLAST targets.
    prot_dbs = [d for d in prot_dbs if d not in HIDDEN_BLAST_DBS]
    nuc_dbs = [d for d in nuc_dbs if d not in HIDDEN_BLAST_DBS]
    # Genomes explicitly hidden in the registry (unpublished datasets) must
    # disappear from the public BLAST picker too.
    hidden_bases = _hidden_registry_blast_bases()
    if hidden_bases:
        prot_dbs = [d for d in prot_dbs if not _is_hidden_blast_db(d, hidden_bases)]
        nuc_dbs = [d for d in nuc_dbs if not _is_hidden_blast_db(d, hidden_bases)]
    # ---- 按分类组织（供 AI agent 选择数据库时参考） ----
    all_dbs = prot_dbs + nuc_dbs
    level_map = _assembly_level_map()
    database_meta = {db: _db_meta(db, level_map) for db in all_dbs}
    kind_counts: dict[str, int] = {}
    for meta in database_meta.values():
        kind_counts[meta["kind"]] = kind_counts.get(meta["kind"], 0) + 1
    def _category_for(db: str) -> str:
        if db in SEPARATE_AGGREGATE_DBS:
            return "aggregated"
        base, _kind, _chrom = _db_base_kind_chromosome(db)
        info = level_map.get(base) or level_map.get(db) or {}
        return info.get("category") or _classify_db(db)

    cat_map: dict[str, dict] = {}
    for cat in DB_CLASSIFICATION:
        cat_dbs = [d for d in all_dbs if _category_for(d) == cat["id"]]
        cat_kinds: dict[str, int] = {}
        for db in cat_dbs:
            kind = database_meta[db]["kind"]
            cat_kinds[kind] = cat_kinds.get(kind, 0) + 1
        cat_map[cat["id"]] = {
            "id": cat["id"],
            "label": cat["label"], "description": cat["description"],
            "count": len(cat_dbs), "databases": cat_dbs, "kind_counts": cat_kinds,
        }
    
    # 未匹配的归入 Other
    other_dbs = [d for d in all_dbs if _category_for(d) == "other"]
    categories = [cat_map[c["id"]] for c in DB_CLASSIFICATION if cat_map[c["id"]]["count"] > 0]
    if other_dbs:
        categories.append({"id": "other", "label": "Other / Unclassified", "description": "Databases that could not be automatically classified", "count": len(other_dbs), "databases": other_dbs})

    return {
        "success": True,
        "db_dir": DB_DIR,
        "program": program or "all",
        "protein": {"count": len(prot_dbs), "databases": prot_dbs},
        "nucleotide": {"count": len(nuc_dbs), "databases": nuc_dbs},
        "total": len(prot_dbs) + len(nuc_dbs),
        "kind_counts": kind_counts,
        "database_meta": database_meta,
        "categories": categories,
    }


@router.get("/database-example")
async def database_example(db: str = Query(...)):
    """Return the first sequence name of a BLAST database (from its .fai index) as a front-end example."""
    if not _DB_NAME_RE.fullmatch(db):
        raise HTTPException(status_code=400, detail=f"Invalid database name: {db}")
    fai_path = os.path.join(DB_DIR, f"{db}.fai")
    if not os.path.isfile(fai_path):
        raise HTTPException(status_code=404, detail=f"No .fai index for database {db}")
    try:
        with open(fai_path, encoding="utf-8", errors="ignore") as f:
            line = f.readline()
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Cannot read .fai: {exc}")
    if not line.strip():
        raise HTTPException(status_code=404, detail=f"Empty .fai for {db}")
    parts = line.rstrip("\n").rstrip("\r").split("\t")
    seq_name = parts[0].strip()
    seq_len = 0
    if len(parts) > 1:
        try:
            seq_len = int(parts[1])
        except ValueError:
            seq_len = 0
    return {"success": True, "db": db, "example": seq_name, "length": seq_len}


@router.post("/job/{job_id}/delete")
@router.delete("/job/{job_id}")
async def delete_blast_job(job_id: str):
    """Delete a finished BLAST job and its result files.

    The job UUID acts as the capability (result URLs are public and there are no
    user accounts); running/queued jobs cannot be deleted.
    """
    if not _JOB_ID_RE.fullmatch(job_id):
        raise HTTPException(status_code=400, detail="Invalid job id")
    result_dir = os.path.abspath(settings.BLAST_RESULT_DIR)
    job_dir = os.path.abspath(os.path.join(result_dir, job_id))
    if os.path.dirname(job_dir) != result_dir:
        raise HTTPException(status_code=400, detail="Invalid job id")
    if not os.path.isdir(job_dir):
        raise HTTPException(status_code=404, detail="Job not found (already deleted or expired).")
    data = read_status(job_id) or {}
    if data.get("status") in ("pending", "running"):
        raise HTTPException(status_code=409, detail="This BLAST job is still running; delete it after it finishes.")
    try:
        shutil.rmtree(job_dir)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not delete job: {exc}")
    return {"success": True, "job_id": job_id, "message": "BLAST job deleted."}


@router.get("/status")
async def blast_status():
    """Check the BLAST environment."""
    def check(path):
        exists = os.path.exists(path)
        ver = ""
        if exists:
            try:
                r = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=5)
                ver = r.stdout.strip().split("\n")[0] if r.stdout else ""
            except Exception:
                ver = "?"
        return {"exists": exists, "path": path, "version": ver}

    # Run all 7 version probes concurrently in the thread pool — sequential
    # subprocess.run would block the event loop for up to 35s on a hung binary.
    paths = [BLASTP, BLASTN, BLASTX, TBLASTN, TBLASTX, BLASTDBCMD]
    results = await asyncio.gather(*(asyncio.to_thread(check, p) for p in paths))
    return {
        "success": True,
        **{("blastp" if p == BLASTP else
            "blastn" if p == BLASTN else
            "blastx" if p == BLASTX else
            "tblastn" if p == TBLASTN else
            "tblastx" if p == TBLASTX else
            "blastdbcmd"): r for p, r in zip(paths, results)},
        "db_dir": {"path": DB_DIR, "exists": os.path.isdir(DB_DIR)},
        "protein_dbs": list_dbs("blastp"),
        "nucleotide_dbs": list_dbs("blastn"),
    }
