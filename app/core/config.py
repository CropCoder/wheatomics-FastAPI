"""Application configuration for the refactored WheatOmics FastAPI service."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables."""

    APP_NAME: str = "WheatOmics API for AI Agent - FastAPI"
    APP_VERSION: str = "2.0"
    API_PREFIX: str = "/api"
    DEBUG: bool = False

    DB_HOST: str = "localhost"
    DB_PORT: int = 3306
    DB_USER: str = "wheatomics_user"
    # No default: real password lives only in the server-side .env.
    DB_PASSWORD: str = ""
    DB_CHARSET: str = "utf8mb4"

    DB_GENE_EXPRESSION: str = "gene_expression"
    DB_COEXPRESSION: str = "coexpressiondb"
    DB_PPI: str = "wheatPPIdb"
    DB_CLONED_GENE: str = "cloned_gene_db"
    DB_ORTHOFINDER: str = "orthofinder_n"
    DB_CONVERT_GENE_ID: str = "Convert_gene_id"
    DB_COMPARATIVE: str = "Comparative_Genomics_db"
    DB_GENEHUB: str = "Genehub_DB"
    DB_ANNOTATION: str = "wheatomics_annotation"
    DB_GENEFUNC: str = "Genefuncdb"
    DB_PREBLAST: str = "pre_blast"
    DB_BLASTP: str = "wheatomics_blastp2"
    DB_SYMAP: str = "symapdb"
    DB_LITERATURE: str = "wheatomics_db"
    DB_TRITICEAE: str = "Triticeae_Research_filter"
    DB_WHEAT_FUNCTION: str = "wheat_function"
    DB_SYNTENY: str = "synteny_mysql"
    DB_JBROWSE: str = "jbrowse_meta"
    DB_EQTL: str = "eqtl"
    DB_WHEATPSP: str = "wheat_psp_db"
    DB_PTM: str = "ptm"
    DB_SCRNA_DATA: str = "scrna_data"
    DB_TF: str = "wheatTFdb"
    SCRNNA_CLASS_FILE: Path = Path("/var/www/html/scRNA/class.txt")
    # Two-column TSV (CS-2G, CS-3G) used to map scRNA-seq gene IDs onto the
    # IWGSC RefSeq v1.1 (02G) space that wheat_function's GO/KEGG tables use.
    CS_2G_3G_MAP: Path = Path("/var/www/html/expression/new/CS-2G-CS-3G.txt")

    BLAST_DB_PATH: Path = Path("/var/www/html/getfasta/blastdb")
    BLAST_BIN_DIR: Path = Path("/var/www/html/blast/blast+/bin")
    FASTA_DB_PATH: Path = Path("/data/fasta")
    ORTHOFINDER_BASE_DIR: Path = Path("/var/www/html/orthefind/Results_Jul24")
    ORTHOFINDER_CLUSTER_FILE: Path = Path("/var/www/html/orthefind/Results_Jul24/WorkingDirectory/SpeciesIDs_cluster.txt")
    SNPRIMER_TMP_DIR: Path = Path("/var/www/html/snprimer/tmp")
    SNPRIMER_RESULT_DIR: Path = Path("/var/www/html/snprimer/result")
    SNPRIMER_PIPELINE: Path = Path("/var/www/html/snprimer/SNP_Primer_Pipeline/run_getkasp.py")
    SYMAP_RESULT_DIR: Path = Path("/var/www/html/symap/result")
    SYMAP_DEFAULT_BED: Path = Path("/var/www/html/symap/CS_CS_durum_emmer_urartu_tauschii.bed")
    VARIANTHUB_VCF_DIR: Path = Path("/var/www/html/variants")
    JBROWSE_DATA_ROOT: Path = Path("/var/www/html/jbrowse-1.12.3-release")
    # URL prefix of the genome browser (relative, so links never mix
    # http/https). JBrowse 1 deep links: <path>/?data=<dataset>&loc=<refseq>:<s>..<e>
    JBROWSE_WEB_PATH: str = "/jbrowse-1.12.3-release"
    # Second browser instance on the same host (JBrowse 2, used by a few
    # assemblies); kept here so a future switch is a mapping field, not a
    # frontend edit.
    JBROWSE2_WEB_PATH: str = "/genome_browser"
    EQTL_IMAGE_DIR: Path = Path("/var/www/eqtl/static/image")
    SCRNNA_DATA_DIR: Path = Path("/var/www/html/scRNA")
    # Translatome module: registry.json + per-dataset manifest.json are shipped
    # with the code (app/services/data/translatome); the large gzipped gene
    # matrices live outside the repo on the web node and are pointed to by this
    # directory (each dataset = <TRANSLATOME_DATA_DIR>/<dataset_id>/*.tsv.gz).
    TRANSLATOME_DATA_DIR: Path = Path("/var/www/data/translatome")
    BCFTOOLS_BIN: Path = Path("/home/fei/data/tiantian_data/soft/bcftools-1.8/bin/bcftools")

    CGI_SUBMISSION_PASSWORD: str = Field(default="")
    REQUEST_TIMEOUT_SECONDS: int = 120

    # Secret values come from .env only - never hardcode defaults here.
    WEBHOOK_SECRET: str = ""
    AUTO_PULL_SCRIPT: Path = Path("/var/www/FastAPI_backend_Port8000/auto_pull.sh")

    BLAST_RESULT_DIR: Path = Path("/var/www/html/blast_results")
    BLAST_RESULT_BASE_URL: str = "/blast_results"
    # HMAC key for the signed result-download URLs.  Empty means
    # BLAST result downloads fail closed (HTTP 500) rather than becoming public.
    BLAST_RESULT_SIGNING_SECRET: str = ""
    # Same 7-day lifetime as BLAST_RESULT_EXPIRE_DAYS.
    BLAST_RESULT_URL_TTL_SECONDS: int = 604800
    BLAST_RESULT_EXPIRE_DAYS: int = 7
    BLAST_RESULT_MAX_FILES: int = 3000
    # Global cap on concurrent BLAST subprocesses. Every job (wait=true and
    # wait=false) runs in the single blast daemon (wheatomics-blastd.service),
    # whose thread pool uses this value. 20 → worst case 20 x ~2GB RSS = 40GB
    # + 80 blast threads on 16 cores; the systemd unit's MemoryMax=32G is the
    # backstop — under a full storm the daemon cgroup is OOM-killed (systemd
    # restarts it, queued jobs survive, in-flight ones go stale) instead of
    # taking the whole box down. Can be tuned live via .env.
    BLAST_MAX_CONCURRENT: int = 20
    # Upper bound on queued (pending + running) blast jobs. Submissions beyond
    # this get HTTP 429 — an unbounded disk queue under a submission storm
    # would fill BLAST_RESULT_DIR with 100KB params.json each.
    BLAST_MAX_QUEUED: int = 200
    BLAST_SITE_BASE_URL: str = "https://wheatomics.sdau.edu.cn"
    PRIMERSERVER2_WORKDIR_BASE: Path = Path("/var/www/html/PrimerServer2/jobs")
    PRIMERSERVER2_API_KEY: str = ""
    # Optional credential for PrimerServer2 maintenance routes (currently
    # POST /api/PrimerServer2/jobs/cleanup). Empty = those routes are
    # localhost-only. Send it as X-Admin-Key (or Authorization: Bearer).
    PRIMERSERVER2_ADMIN_KEY: str = ""
    PRIMERSERVER2_CORS_ORIGINS: str = ""
    PRIMERSERVER2_JOB_TIMEOUT: int = 300
    PRIMERSERVER2_MAX_JOB_AGE_DAYS: int = 7
    PRIMERSERVER2_MAX_JOBS_ON_DISK: int = 1000
    PRIMERSERVER2_MAX_CONCURRENT_JOBS: int = 4

    # --- MCP gateway + compute-endpoint abuse guards ----------------------
    # Optional comma-separated MCP API keys (sent as Authorization: Bearer
    # <key> or X-API-Key). Empty = anonymous MCP allowed. The site currently
    # has no registration mechanism, so this stays empty by default.
    MCP_API_KEYS: str = ""
    # Per-client-IP (and valid API key, when a key is sent) requests per minute
    # for MCP (all transports) and compute submissions. Counted in the shared
    # MySQL api_rate_buckets table; DB failure falls back to per-worker counts.
    # 0 disables a limiter.
    MCP_RATE_LIMIT_PER_MINUTE: int = 60
    COMPUTE_RATE_LIMIT_PER_MINUTE: int = 20
    # Max queued/running compute jobs per subject (API-key hash when a valid
    # MCP/compute API key is sent, otherwise client IP). 0 disables the quota.
    BLAST_MAX_ACTIVE_PER_SUBJECT: int = 3
    PRIMERSERVER2_MAX_ACTIVE_PER_SUBJECT: int = 2
    # Visit-counter anti-abuse limits. The rate limiter is shared across all
    # workers (api_rate_buckets); the daily counters live in visit_ip_daily.
    # Client identity comes from the Apache-appended (last) X-Forwarded-For
    # entry, never the client-controlled first entry. 0 disables a limit.
    TRACK_RATE_LIMIT_PER_MINUTE: int = 60
    TRACK_MAX_PV_PER_IP_PER_DAY: int = 1000
    TRACK_MAX_NEW_VISITORS_PER_IP_PER_DAY: int = 50

    # PrimerServer2 external tools. blastn/makeblastdb point at the same BLAST+
    # install the blast module uses, so the databases under BLAST_DB_PATH and
    # the binary that searches them cannot drift apart by version.
    PRIMERSERVER2_SAMTOOLS: str = "/usr/bin/samtools"
    PRIMERSERVER2_PRIMER3: str = "/usr/bin/primer3_core"
    PRIMERSERVER2_BLASTN: str = "/var/www/html/blast/blast+/bin/blastn"
    PRIMERSERVER2_MAKEBLASTDB: str = "/var/www/html/blast/blast+/bin/makeblastdb"
    # Blank = use blastdbcmd beside blastn, else rely on PATH.
    PRIMERSERVER2_BLASTDBCMD: str = ""
    # A request above these limits is rejected with 422 before it is queued.
    PRIMERSERVER2_USE_CPU: int = 4
    PRIMERSERVER2_LIMIT_SITE: int = 100
    PRIMERSERVER2_LIMIT_PRIMER: int = 1000
    PRIMERSERVER2_LIMIT_DATABASE: int = 4
    # showInfo adds CPU/memory to /server-info; removeTmp deletes a job's temp
    # files once the client closes the result window.
    PRIMERSERVER2_SHOW_INFO: bool = False
    PRIMERSERVER2_REMOVE_TMP: bool = True

    # --- KnownGene write API (POST/PATCH /api/genes/known/write, see
    # docs/known_genes/WRITE_API.md) ----------------------------------------
    # Max rows per POST /bulk request; scripts/known_gene_push.py batches by
    # this value. Requests above it are rejected with 413/422 before writing.
    KNOWN_GENE_WRITE_BATCH_LIMIT: int = 500
    # Per-key sliding-window rate limit for the write router (requests/min).
    # Counted in-process per gunicorn worker (no Redis): the effective limit
    # is up to N x this value with N workers. 0 disables the limiter.
    KNOWN_GENE_WRITE_RATE_PER_MINUTE: int = 60
    # Optional comma-separated client-IP allowlist for the write router.
    # Empty = no restriction. request.client.host is used (behind Apache this
    # is the proxy address, 127.0.0.1), so leave empty unless deploying a
    # direct-exposure/edge restriction.
    KNOWN_GENE_WRITE_ALLOW_IPS: str = ""


    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


settings = Settings()

if not settings.DB_PASSWORD:
    raise RuntimeError(
        "DB_PASSWORD is not set. Create a .env next to the repo root "
        "(see .env.example) with real credentials - hardcoded defaults "
        "were removed for security."
    )
