"""Sequence retrieval and precomputed BLAST routes."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from app.core.config import settings
from app.core.exceptions import ResourceNotFound, ValidationFailure
from app.core.response import ok
from app.core.security import PREBLAST_TABLES, REGION_PATTERN, ensure_allowed_table, ensure_gene_like, ensure_interval_like
from app.db.mysql import mysql_cursor
from app.schemas.sequence import SequenceBundle, SequenceRecord
from app.services.command_runner import run_command

router = APIRouter(tags=["Sequences"])
blast_extra_router = APIRouter(tags=["Comparative genomics"])


def _blastdbcmd_path() -> str:
    """Locate blastdbcmd binary. Prefer settings.BLAST_BIN_DIR, fall back to
    common system paths. Mirrors _find_blast_prog in blast.py.
    """
    candidates = [
        settings.BLAST_BIN_DIR / "blastdbcmd",
        Path("/usr/bin/blastdbcmd"),
        Path("/usr/local/bin/blastdbcmd"),
        Path("/home/fei/mambaforge/envs/zjw/bin/blastdbcmd"),
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    # Return default; run_command will surface a clear error if missing
    return str(settings.BLAST_BIN_DIR / "blastdbcmd")


def _blastdbcmd(*args: str, stdin_data: str | None = None) -> str:
    """Run blastdbcmd and return trimmed stdout.

    `stdin_data` (if given) is piped to the process — used for `-entry_batch -`.
    Runs with cwd=BLAST_DB_PATH: alias files (.pal/.nal) resolve their
    relative DBLIST volume names against the working directory — from the
    service CWD (/var/www/FastAPI_backend_Port8000) every volume misses and
    blastdbcmd reports "No alias or index file found".
    """
    result = run_command(
        [_blastdbcmd_path(), *args],
        stdin=stdin_data,
        cwd=settings.BLAST_DB_PATH,
    )
    return result.stdout.strip()


# Wheat IWGSC transcript ids carry the annotation version in the ID itself, so a
# gene's authoritative coordinates are known without reading any BLAST header:
# 01G = RefSeq v1.0, 02G = RefSeq v1.1, 03G = RefSeq v2.1.
_WHEAT_ID_RE = re.compile(r"^(TraesCS[0-9A-Za-z]+?(01|02|03)G\d+(?:LC)?)(?:\.\d+)?$", re.I)


def _wheat_v11_meta(gene_id: str) -> dict | None:
    """Authoritative RefSeq v1.1 annotation for a 02G wheat transcript.

    The aggregate databases (all_gene/all_protein) were built by copying member
    FASTA files, so a header mistake in a member survives in the aggregate until
    the aggregate is rebuilt. Reading the annotation from
    Genehub_DB.GenePageIWGSCv1_table keeps the CDS/protein headers on the gene
    page consistent with the genomic position shown next to them.
    """
    match = _WHEAT_ID_RE.match(gene_id or "")
    if not match or match.group(2) != "02":
        return None
    try:
        with mysql_cursor(settings.DB_GENEHUB) as cursor:
            cursor.execute(
                "SELECT Chrom, Start1, End1, Strand, Description1, PAFM "
                "FROM GenePageIWGSCv1_table WHERE GeneIDv2=%s",
                (match.group(1),),
            )
            row = cursor.fetchone()
    except Exception:  # noqa: BLE001 - header repair is best effort
        return None
    if not row:
        return None
    try:
        return {
            "chrom": str(row["Chrom"]),
            "start": int(row["Start1"]),
            "end": int(row["End1"]),
            "strand": str(row["Strand"]),
            "description": (row.get("Description1") or "").strip() or None,
            "domain": (row.get("PAFM") or "").strip() or None,
        }
    except (KeyError, TypeError, ValueError):
        return None


def _repair_wheat_header(fasta: str, meta: dict | None) -> str:
    """Rewrite a wheat FASTA header from authoritative annotation data.

    Location, strand, description and Pfam set are all replaced: keeping the old
    description next to new coordinates is how the LC gene's DUF659 domain ended
    up describing a DnaJ protein.
    """

    if not fasta or not meta or not fasta.startswith(">"):
        return fasta
    if "\n" not in fasta:
        return fasta
    head, body = fasta.split("\n", 1)
    tokens = head[1:].split()
    if not tokens:
        return fasta
    gene_id = tokens[0]
    # Fields we do not own (legacy cross-references) are carried over verbatim.
    keep = [t for t in tokens[1:] if t.startswith("ChineseSpring02G=")]
    parts = [gene_id,
             f"loc={meta['chrom']}:{meta['start']}-{meta['end']}",
             f"strand={meta['strand']}"]
    if meta.get("description"):
        parts.append("Description=" + meta["description"])
    if meta.get("domain"):
        parts.append("Domain=" + meta["domain"])
    parts.extend(keep)
    return ">" + " ".join(parts) + "\n" + body


def _dedupe_fasta(fasta: str) -> str:
    """Collapse identical FASTA records returned by a BLAST DB alias.

    `blastdbcmd -entry` can return the same sequence more than once when the
    BLAST database alias chains duplicate volumes.  The gene page counts
    sequence characters, so duplicate records made the CDS/protein lengths
    look twice as large as the genomic interval.  Keep one record per unique
    sequence and re-wrap it at 60 characters.
    """
    if not fasta:
        return fasta
    records: list[tuple[str, str]] = []
    header: str | None = None
    chunks: list[str] = []
    for line in fasta.splitlines():
        line = line.strip()
        if line.startswith(">"):
            if header is not None:
                records.append((header, "".join(chunks)))
            header, chunks = line[1:].strip(), []
        elif line and header is not None:
            chunks.append(line)
    if header is not None:
        records.append((header, "".join(chunks)))

    seen: set[str] = set()
    kept: list[str] = []
    for h, seq in records:
        if not seq or seq in seen:
            continue
        seen.add(seq)
        wrapped = "\n".join(seq[i:i + 60] for i in range(0, len(seq), 60))
        kept.append(">" + h + "\n" + wrapped)
    return "\n".join(kept)


def _check_db_exists(db_path: Path) -> bool:
    """A BLAST DB is a set of index files (.nsq/.nin/.nhr or .psq/.pin/.phr),
    not necessarily a single path. Return True if any of those exist.

    We don't trust Path.exists() because the user may pass a basename
    (e.g. "all_genomes") and BLAST searches for all_genomes.nsq etc.
    """
    for ext in (".nsq", ".nin", ".nhr", ".nal",   # nucleotide
                ".psq", ".pin", ".phr", ".pal"):   # protein
        if (db_path.parent / (db_path.name + ext)).exists():
            return True
    # Also accept a literal directory containing index files
    if db_path.is_dir():
        for ext in (".nsq", ".psq"):
            if any(db_path.glob("*" + ext)):
                return True
    return False


#: BLAST database names — path traversal guard for db query params. Without
#: this, an absolute or ../ name escapes settings.BLAST_DB_PATH inside
#: os.path.join (existence oracle + reads of arbitrary BLAST indexes).
_DB_NAME_RE = re.compile(r"^[\w.\-]+$")


# --- chromosome-name enumeration (used by getfasta "Supported genomes") ---
#
# The merged all_genomes BLAST DB stores one entry per chromosome with
# header-style seqids such as "Chr1A_Abo" / "chr1H_Barley3". Frontend chips
# without curated registry examples derive their demo region from this list.
# Enumerating entries costs one full -entry pass over the DB, so results are
# cached in-process.
_CHROM_CACHE: dict[str, tuple[float, list[str]]] = {}
_CHROM_CACHE_TTL = 3600.0
_CHROM_LOCK = threading.Lock()


@router.get("/sequence/chromosomes")
def list_chromosomes(
    database: str = Query("all_genomes", description="BLAST database under BLAST_DB_PATH"),
    pattern: str = Query(
        "",
        max_length=100,
        description="Optional case-insensitive regex on seqid, e.g. ^chr",
    ),
) -> dict:
    """List every sequence (chromosome) name stored in a BLAST database.

    Usage:
        GET /api/sequence/chromosomes?database=all_genomes

    Case:
        Names come back exactly as stored in the DB headers (e.g.
        "Chr1A_Abo", "chr1D_Aegilops_tauschii_TA1675"), so callers can build
        guaranteed-valid chr:start-end regions without guessing naming
        conventions.
    """
    name = _ensure_db_name(database)
    pat = None
    if pattern:
        try:
            pat = re.compile(pattern, re.IGNORECASE)
        except re.error as e:
            raise ValidationFailure(f"Invalid pattern: {e}")
    cache_key = f"{name}|{pattern}"
    now = time.monotonic()
    with _CHROM_LOCK:
        hit = _CHROM_CACHE.get(cache_key)
        if hit and now - hit[0] < _CHROM_CACHE_TTL:
            chromosomes = hit[1]
        else:
            db_path = settings.BLAST_DB_PATH / name
            out = _blastdbcmd("-db", str(db_path), "-entry", "all", "-outfmt", "%a")
            seqids = {ln.strip() for ln in out.splitlines() if ln.strip()}
            if pat is not None:
                seqids = {s for s in seqids if pat.search(s)}
            chromosomes = sorted(seqids)
            if not chromosomes:
                raise ResourceNotFound(f"No sequence entries found in database '{name}'.")
            _CHROM_CACHE[cache_key] = (now, chromosomes)
    return ok({"database": name, "count": len(chromosomes), "chromosomes": chromosomes})


def _probe_db_readable(db_path: Path) -> None:
    """Raise ExternalToolFailure if blastdbcmd cannot open the database.

    Called only on the entry-miss path of /sequence/by-gene: a successful
    `-info` means the DB itself is readable and the entry is genuinely
    absent; a failure means the DB is broken on disk (e.g. a moved/removed
    volume or LMDB metadata, surfaced by blastdbcmd as "mdb_env_open: No
    such file or directory"). Silently returning null for a broken DB hides
    the real outage — the user just sees "no sequence found".
    """
    _blastdbcmd("-db", str(db_path), "-info")


def _ensure_db_name(name: str, label: str = "database") -> str:
    if not name or not _DB_NAME_RE.fullmatch(name):
        raise ValidationFailure(
            f"Invalid {label}: {name!r} (allowed: letters, digits, '_', '.', '-')")
    return name


def _candidate_entries(gene_id: str) -> list[str]:
    """Common suffix variants BLAST databases may have stored an entry
    under. TraesCSxxx-style IDs may appear with a trailing .1 allele,
    no suffix, or sometimes .1.cds / .1.prot.
    """
    g = gene_id.strip()
    candidates: list[str] = [g]
    if not g.endswith(".1"):
        candidates.append(g + ".1")
    # some databases also keep .1.cds / .1.prot suffixes
    if g.endswith(".1"):
        candidates.extend([g + ".cds", g + ".prot"])
    return candidates


def _pick_existing_entry(candidates: list[str], database: Path) -> str | None:
    """Return the first candidate that BLAST resolves, or None if none.

    Mirrors the same pattern `_try_interval` uses for chromosome names:
    try each candidate via a single `-entry` probe and swallow the
    ExternalToolFailure so that an entry-specific error (e.g. "Entry
    not found") on one variant doesn't mask a hit on another variant.

    We do NOT call `-entry_batch -` here. Alias setups (.nal files
    that point to chained volumes) sometimes return empty for batch
    fetches even when individual entries resolve fine — and that
    earlier probe mode produced misleading 502s.
    """
    db_str = str(database)
    for name in candidates:
        try:
            out = _blastdbcmd("-db", db_str, "-entry", name)
        except Exception:
            continue
        if out.strip():
            return name
    return None


def _try_interval(database: Path, chrom: str, start: int, end: int) -> str:
    """Try fetching interval with case-tolerant chromosome name matching (chr / Chr prefix)."""

    from app.core.exceptions import ExternalToolFailure

    candidates = [chrom]
    if chrom.startswith("Chr"):
        candidates.append("chr" + chrom[3:])
    elif chrom.startswith("chr"):
        candidates.append("Chr" + chrom[3:])

    last_error: Exception | None = None
    for name in candidates:
        try:
            return _blastdbcmd(
                "-db", str(database),
                "-line_length", "110",
                "-entry", name,
                "-range", f"{start}-{end}",
                "-strand", "plus",
            )
        except ExternalToolFailure as e:
            last_error = e
            continue

    raise ValidationFailure(
        f"Chromosome {chrom!r} not found in database {database!r}.\n"
        "Please verify the chromosome naming convention for this genome — the "
        "exact name depends on which database you're querying.\n"
        "Examples of valid region formats:\n"
        "  - Chinese Spring v1.0 (default):  Chr1A_Chinese_Spring1.0:200-500\n"
        "  - Abbondanza:                     Chr1A_Abo:200-500\n"
        "  - Barley v3:                       chr1H_Barley3:200-500\n"
        "  - Aegilops tauschii TA1675:        chr1D_Aegilops_tauschii_TA1675:200-500\n"
        "  - Wild emmer:                      chr1A_Wild_emmer:200-500\n"
        "Note: there is no 'Chinese_Spring_v1.0' database — that suffix is "
        "Chinese Spring **v1.0** as a different build; the current default "
        "uses Chinese_Spring1.0 (no 'v').\n"
        "Full reference: https://wheatomics.sdau.edu.cn/doc/getsequence_search.txt"
    )


@router.get("/sequence/by-gene")
def sequence_by_gene(
    gene_id: str = Query(...),
    gene_db: str | None = Query(None,
        description="CDS / genomic BLAST DB. Provide only one of gene_db / protein_db "
                    "to fetch that side alone. Omit both to use the defaults "
                    "(all_gene + all_protein)."),
    protein_db: str | None = Query(None,
        description="Protein BLAST DB. Provide only one of gene_db / protein_db "
                    "to fetch that side alone. Omit both to use the defaults "
                    "(all_gene + all_protein)."),
) -> SequenceBundle:
    """Fetch gene and protein sequences (FASTA format) by gene ID.

    Purpose:
        Use the blastdbcmd tool to extract the corresponding gene sequence
        (CDS) and protein sequence from the local BLAST databases, based on
        the gene ID. If the gene ID does not end with .1, the .1 suffix is
        appended automatically before lookup.

    Usage:
        GET /api/sequence/by-gene?gene_id=<gene ID>&gene_db=<gene DB>&protein_db=<protein DB>
        - gene_id: required, e.g. TraesCS5A02G391700
        - when both db parameters are omitted the defaults are used
          (gene_db=all_gene, protein_db=all_protein)
        - passing only one of them queries that side only (e.g. passing only
          protein_db=all_protein → protein sequence only)

    Example:
        Request:
          curl -X GET "http://localhost:8000/api/sequence/by-gene?gene_id=TraesCS5A02G391700"
          curl -X GET "http://localhost:8000/api/sequence/by-gene?gene_id=TraesCS5A02G391700&protein_db=all_protein"

        Response:
          {
            "gene_id": "TraesCS5A02G391700",
            "gene_sequence": ">TraesCS5A02G391700.1\nATGGCG...",
            "protein_sequence": ">TraesCS5A02G391700.1\nMAGD..."
          }
    """

    gene_id = ensure_gene_like(gene_id)
    # Detect interval-shaped input (chr:start-end) in gene_id and reject with
    # a friendly 400 pointing to /api/sequence/by-interval.
    if REGION_PATTERN.match(gene_id):
        raise ValidationFailure(
            f"'{gene_id[:60]}...' looks like a chromosomal interval, not a gene ID. "
            f"Use /api/sequence/by-interval?region=<chr:start-end> instead."
        )

    # Legacy contract: a bare call with no db params fetches both sides.
    # An explicit side means "only this side" — the frontend relies on this
    # to skip the CDS lookup when the user picked all_protein (and vice versa).
    if gene_db is None and protein_db is None:
        gene_db, protein_db = "all_gene", "all_protein"

    if gene_db:
        gene_db = _ensure_db_name(gene_db, "gene_db")
    if protein_db:
        protein_db = _ensure_db_name(protein_db, "protein_db")

    # Fail fast if either DB doesn't exist on disk — much clearer than
    # the generic "No sequence found" 404 that comes out when blastdbcmd
    # silently can't open the database file.
    if gene_db and not _check_db_exists(settings.BLAST_DB_PATH / gene_db):
        raise ValidationFailure(
            f"Gene database '{gene_db}' not found under {settings.BLAST_DB_PATH}.")
    if protein_db and not _check_db_exists(settings.BLAST_DB_PATH / protein_db):
        raise ValidationFailure(
            f"Protein database '{protein_db}' not found under {settings.BLAST_DB_PATH}.")

    # BLAST entries sometimes have a trailing allele / isoform suffix we
    # don't know in advance. Probe a few common forms in order; the first
    # one that blastdbcmd actually resolves wins.
    candidate_entries = _candidate_entries(gene_id)
    gene_entry = _pick_existing_entry(candidate_entries, settings.BLAST_DB_PATH / gene_db) \
                 if gene_db else None

    bundle = SequenceBundle(gene_id=gene_id)
    if gene_db and gene_entry:
        try:
            bundle.gene_sequence = _repair_wheat_header(
                _dedupe_fasta(_blastdbcmd(
                    "-db", str(settings.BLAST_DB_PATH / gene_db),
                    "-entry", gene_entry)),
                _wheat_v11_meta(gene_entry))
        except Exception:
            bundle.gene_sequence = None
    else:
        bundle.gene_sequence = None

    protein_entry = _pick_existing_entry(candidate_entries, settings.BLAST_DB_PATH / protein_db) \
                    if protein_db else None
    if protein_db and protein_entry:
        try:
            bundle.protein_sequence = _repair_wheat_header(
                _dedupe_fasta(_blastdbcmd(
                    "-db", str(settings.BLAST_DB_PATH / protein_db),
                    "-entry", protein_entry)),
                _wheat_v11_meta(protein_entry))
        except Exception:
            bundle.protein_sequence = None
    else:
        bundle.protein_sequence = None

    # Entry misses can mean either "not in this database" or "the database
    # itself is broken on disk". Probe -info to tell them apart and surface
    # the real error — the all_protein outage previously looked exactly like
    # "no protein for this gene".
    if gene_db and gene_entry is None:
        _probe_db_readable(settings.BLAST_DB_PATH / gene_db)
    if protein_db and protein_entry is None:
        _probe_db_readable(settings.BLAST_DB_PATH / protein_db)

    if not bundle.gene_sequence and not bundle.protein_sequence:
        raise ResourceNotFound(
            f"No sequence found for {gene_id} (tried: {', '.join(candidate_entries)}).")
    return bundle


@router.get("/sequence/by-interval")
def sequence_by_interval(
    region: str = Query(...,
        description="Genomic interval, e.g. Chr1A_Abo:200-500. "
                    "See https://wheatomics.sdau.edu.cn/doc/getsequence_search.txt for the full list of genome-specific chromosome naming conventions."),
    database: str = Query(...,
        description="BLAST database name. For genome-wide queries use the aggregated databases:\n"
                    "  - all_genomes   (genomic sequences, recommended for interval queries)\n"
                    "  - all_gene      (gene CDS)\n"
                    "  - all_protein   (protein)\n"
                    "See GET /api/blast/databases?program=blastn for the full list.")
) -> dict:
    """Get genomic FASTA sequence by chromosome interval.

    Chromosome naming follows genome-specific conventions.
    See the full reference at:
    https://wheatomics.sdau.edu.cn/doc/getsequence_search.txt

    Examples:
      - Hexaploid wheat (Abbondanza):     Chr1A_Abo:200-500
      - Hexaploid wheat (Chinese Spring): chr1A:200-500
      - Barley v3:                         chr1H_Barley3:200-500
      - Aegilops tauschii TA1675:          chr1D_Aegilops_tauschii_TA1675:200-500
      - Wild emmer:                        chr1A_Wild_emmer:200-500
    """

    ensure_interval_like(region)
    database = _ensure_db_name(database)

    chrom = region.split(":")[0]
    interval = region.split(":")[1].replace("..", "-")
    start_text, end_text = interval.split("-")
    start, end = int(start_text), int(end_text)
    if end <= start or end - start > 5_000_000:
        raise ValidationFailure("Region length must be > 0 and <= 5,000,000 bp")

    if database == "auto":
        # Chips/examples that belong to scaffold-level assemblies live in
        # all_other_genomes, not all_genomes. Try chromosome-level first, then
        # the scaffold aggregate, and report which one served the sequence.
        last_error: Exception | None = None
        for candidate in ("all_genomes", "all_other_genomes"):
            try:
                fasta = _try_interval(settings.BLAST_DB_PATH / candidate, chrom, start, end)
                return ok({"region": region, "database": candidate, "fasta": fasta})
            except ValidationFailure as exc:
                last_error = exc
        raise last_error or ValidationFailure("No genome database contained this region.")

    fasta = _try_interval(settings.BLAST_DB_PATH / database, chrom, start, end)
    return ok({"region": region, "database": database, "fasta": fasta})


@router.get("/sequence/batch")
def batch_sequence(
    database: str = Query(...),
    ids: str = Query(..., alias="ID"),
) -> dict:
    """Batch-fetch FASTA sequences for multiple genes/intervals.

    Purpose:
        Query multiple gene IDs or genomic intervals in one request. IDs are
        space-separated (use %20 or + to encode spaces in the URL). Gene IDs
        get the transcript version suffix .1 appended automatically.
        Interval format: chr:start-end (e.g. Chr1A_Chinese_Spring1.0:200-500).

    Usage:
        GET /api/sequence/batch?ID=<id1 id2>&database=<database name>

    Example:
        curl -X GET "http://localhost:8000/api/sequence/batch?ID=TraesCS5A02G391700%20TraesCS5A02G391701&database=all_gene"
        curl -X GET "http://localhost:8000/api/sequence/batch?ID=Chr1A:200-500%20Chr5B:1000-2000&database=all_genomes"

    Response:
        {
          "success": true,
          "data": {
            "database": "...",
            "records": [
              {"sequence_id": "Chr1A:200-500", "fasta": ">Chr1A:200-500\n..."},
              ...
            ]
          }
        }
    """

    import re
    from concurrent.futures import ThreadPoolExecutor

    from app.core.exceptions import ExternalToolFailure

    raw_tokens = [t.strip() for t in ids.split() if t.strip()]
    if not raw_tokens:
        raise HTTPException(status_code=400, detail="ID parameter is empty")

    database = _ensure_db_name(database)
    # Bound the batch size: each range token spawns a blastdbcmd subprocess and
    # large ranges produce huge outputs that are captured into memory.
    if len(raw_tokens) > 500:
        raise HTTPException(status_code=400,
                            detail=f"Too many IDs: {len(raw_tokens)} (max 500)")

    db_path = settings.BLAST_DB_PATH / database
    # BLAST databases are a set of index files (.nsq/.nin/.nhr for nucleotide,
    # .psq/.pin/.phr for protein), not a single path. Check via blastdbcmd.
    if not _check_db_exists(db_path):
        raise HTTPException(status_code=404, detail=f"Database not found: {database}")

    interval_re = re.compile(r"^([^:]+):(\d+)-(\d+)$")

    # Partition into two buckets:
    #   - gene_ids: tokens without ":" → fetch in ONE blastdbcmd call via -entry_batch stdin
    #   - ranges:   tokens matching "chr:start-end" → fetched in parallel threads
    #              (blastdbcmd has no native batch mode for -range)
    records_by_token: dict[str, dict] = {}
    gene_ids = []
    gene_tokens = []   # original tokens in the same order
    range_jobs = []    # (token, chrom, start, end)
    for token in raw_tokens:
        m = interval_re.match(token)
        if m:
            start_i, end_i = int(m.group(2)), int(m.group(3))
            # Same 5 Mb cap as the single-interval endpoint — without it a
            # token like chr1A:1-700000000 makes blastdbcmd extract ~700 Mb
            # which run_command captures fully into memory (OOM vector).
            if end_i <= start_i or end_i - start_i > 5_000_000:
                records_by_token[token] = {
                    "sequence_id": token, "fasta": "", "ok": False,
                    "error": "Region length must be > 0 and <= 5,000,000 bp",
                }
                continue
            range_jobs.append((token, m.group(1), start_i, end_i))
        else:
            entry = token if token.endswith(".1") else f"{token}.1"
            gene_tokens.append(token)
            gene_ids.append(entry)

    # ---- 1) Genes: single blastdbcmd -entry_batch - call ----
    if gene_ids:
        try:
            stdout = _blastdbcmd("-db", str(db_path), "-entry_batch", "-",
                                  stdin_data="\n".join(gene_ids) + "\n")
            blocks: dict[str, str] = {}
            cur_id = None
            cur_lines: list[str] = []
            for line in stdout.splitlines():
                if line.startswith(">"):
                    if cur_id is not None:
                        blocks[cur_id] = ">" + cur_id + "\n" + "\n".join(cur_lines)
                    cur_id = line[1:].split()[0]
                    cur_lines = []
                else:
                    cur_lines.append(line)
            if cur_id is not None:
                blocks[cur_id] = ">" + cur_id + "\n" + "\n".join(cur_lines)

            for token, entry in zip(gene_tokens, gene_ids):
                if entry in blocks:
                    records_by_token[token] = {"sequence_id": token, "fasta": blocks[entry], "ok": True}
                else:
                    records_by_token[token] = {"sequence_id": token, "fasta": "", "ok": False,
                                                "error": f"Entry not found: {entry}"}
        except ExternalToolFailure as e:
            err = str(e)[:300]
            for token in gene_tokens:
                records_by_token[token] = {"sequence_id": token, "fasta": "", "ok": False, "error": err}
        except Exception as e:  # noqa: BLE001
            err = repr(e)[:300]
            for token in gene_tokens:
                records_by_token[token] = {"sequence_id": token, "fasta": "", "ok": False, "error": err}

    # ---- 2) Ranges: parallel _try_interval calls ----
    def _fetch_range(job: tuple) -> dict:
        token, chrom, start, end = job
        try:
            fasta = _try_interval(db_path, chrom, start, end)
            return {"sequence_id": token, "fasta": fasta, "ok": True}
        except Exception as e:  # noqa: BLE001
            return {"sequence_id": token, "fasta": "", "ok": False, "error": repr(e)[:300]}

    if range_jobs:
        with ThreadPoolExecutor(max_workers=min(8, len(range_jobs))) as pool:
            for r in pool.map(_fetch_range, range_jobs):
                records_by_token[r["sequence_id"]] = r

    # Preserve input order
    records = [records_by_token[t] for t in raw_tokens]
    succeeded = sum(1 for r in records if r.get("ok"))
    return ok({
        "database": database,
        "requested": len(records),
        "succeeded": succeeded,
        "failed": len(records) - succeeded,
        "records": records,
    })


@blast_extra_router.get("/blastp")
def search_blastp(
    gene_id: str = Query(..., alias="gene"),
    limit: int = Query(5000, ge=1, le=50000),
    offset: int = Query(0, ge=0),
) -> dict:
    """Triticeae protein pre-blastp results.

    Purpose:
        Can be used to search for the target genes of a query gene across the
        Triticeae, and for homolog searches or gene ID conversion between
        different genome versions / different materials.
        Searches the all_protein_blastp table by gene ID, matching both
        query_id and subject_id. Handles several gene ID formats (with .1,
        transcript: prefix, .cds suffix, etc.).
        Results are ordered by bit_score descending, then evalue ascending.

    Usage:
        GET /api/blastp?gene=<gene ID>&limit=5000&offset=0
        - gene: required, gene ID
        - limit: optional, maximum number of records to return, default 5000
        - offset: optional, offset, default 0

    Example:
        Request:
          curl -X GET "http://localhost:8000/api/blastp?gene=TraesCS5A02G391700"

        Response:
          {
            "success": true,
            "data": {
              "gene": "TraesCS5A02G391700",
              "total": 42,
              "limit": 5000,
              "offset": 0,
              "results": [
                {
                  "query_id": "TraesCS5A02G391700.1",
                  "subject_id": "TraesCS5B02G391700.1",
                  "identity_val": 85.32,
                  "align_length": 245,
                  "mismatch": 12,
                  "gap_open": 0,
                  "q_start": 1,
                  "q_end": 245,
                  "s_start": 1,
                  "s_end": 245,
                  "evalue": 0.0,
                  "bit_score": 456.7,
                  "query_length": 300,
                  "subject_length": 290
                }
              ]
            }
          }
    """

    if not gene_id or len(gene_id) > 150:
        raise ValidationFailure("Invalid gene ID")
    if not re.match(r'^[A-Za-z0-9_.:\-]+$', gene_id):
        raise ValidationFailure("Gene ID contains invalid characters")

    # 生成搜索变体（同 PHP search_variants）
    def _search_variants(gene: str) -> list[str]:
        # 去掉 transcript: 前缀和 .cds 后缀
        base = re.sub(r'^transcript:', '', gene, flags=re.IGNORECASE)
        base = re.sub(r'\.cds$', '', base, flags=re.IGNORECASE)

        bases = {gene, base}
        if base and not re.search(r'\.\d+$', base):
            bases.add(base + '.1')

        vars_set: set[str] = set()
        for b in bases:
            if not b:
                continue
            clean = re.sub(r'^transcript:', '', b, flags=re.IGNORECASE)
            clean = re.sub(r'\.cds$', '', clean, flags=re.IGNORECASE)
            vars_set.add(b)
            vars_set.add(clean)
            vars_set.add('transcript:' + clean)
            vars_set.add(clean + '.cds')
            vars_set.add('transcript:' + clean + '.cds')

        return sorted(vars_set - {''})

    variants = _search_variants(gene_id)
    placeholders = ','.join(['%s'] * len(variants))

    # 两次查询：先查 count，再查结果
    with mysql_cursor(settings.DB_BLASTP) as cursor:
        # COUNT
        count_sql = (
            f"SELECT COUNT(*) FROM `all_protein_blastp` "
            f"WHERE `query_id` IN ({placeholders}) OR `subject_id` IN ({placeholders})"
        )
        cursor.execute(count_sql, variants + variants)
        total = cursor.fetchone()['COUNT(*)']

        # 结果查询
        select_sql = (
            f"SELECT `query_id`, `subject_id`, `identity_val`, `align_length`, "
            f"`mismatch`, `gap_open`, `q_start`, `q_end`, `s_start`, `s_end`, "
            f"`evalue`, `bit_score`, `query_length`, `subject_length` "
            f"FROM `all_protein_blastp` "
            f"WHERE `query_id` IN ({placeholders}) OR `subject_id` IN ({placeholders}) "
            f"ORDER BY `bit_score` DESC, `evalue` ASC "
            f"LIMIT %s OFFSET %s"
        )
        cursor.execute(select_sql, variants + variants + [limit, offset])
        rows = cursor.fetchall()

    results = []
    for row in rows:
        results.append({
            "query_id": row["query_id"],
            "subject_id": row["subject_id"],
            "identity_val": row["identity_val"],
            "align_length": row["align_length"],
            "mismatch": row["mismatch"],
            "gap_open": row["gap_open"],
            "q_start": row["q_start"],
            "q_end": row["q_end"],
            "s_start": row["s_start"],
            "s_end": row["s_end"],
            "evalue": row["evalue"],
            "bit_score": row["bit_score"],
            "query_length": row["query_length"],
            "subject_length": row["subject_length"],
        })

    return ok({
        "gene": gene_id,
        "total": total,
        "limit": limit,
        "offset": offset,
        "results": results,
    })
