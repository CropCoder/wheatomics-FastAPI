"""Optional API key guard for PrimerServer2 endpoints."""

import re
import secrets
from typing import Optional

from fastapi import Depends, Header, HTTPException, Request

from app.core.config import settings


# Re-export settings so routers can keep their original Depends signatures.
class PrimerServer2Settings:
    """Thin wrapper exposing PrimerServer2 settings to keep router code unchanged."""

    def __init__(self):
        self.workdir_base = settings.PRIMERSERVER2_WORKDIR_BASE
        self.api_key: Optional[str] = settings.PRIMERSERVER2_API_KEY
        self.admin_key: Optional[str] = settings.PRIMERSERVER2_ADMIN_KEY
        self.cors_origins = settings.PRIMERSERVER2_CORS_ORIGINS
        self.job_timeout = settings.PRIMERSERVER2_JOB_TIMEOUT
        self.max_job_age_days = settings.PRIMERSERVER2_MAX_JOB_AGE_DAYS
        self.max_jobs_on_disk = settings.PRIMERSERVER2_MAX_JOBS_ON_DISK
        self.max_concurrent_jobs = settings.PRIMERSERVER2_MAX_CONCURRENT_JOBS


def get_settings() -> PrimerServer2Settings:
    return PrimerServer2Settings()


get_primerserver2_settings = get_settings


def get_app_settings() -> PrimerServer2Settings:
    return get_settings()


def verify_api_key(
    request: Request,
    x_api_key: Optional[str] = Header(None),
    ps2_settings: PrimerServer2Settings = Depends(get_app_settings),
):
    """Optional API key guard.

    If PRIMERSERVER2_API_KEY is set, requests must include matching X-API-Key header.
    If it is not set, all requests are allowed (default open mode).
    """
    if not ps2_settings.api_key:
        return
    if x_api_key is None:
        raise HTTPException(status_code=401, detail="Missing X-API-Key header")
    if not secrets.compare_digest(x_api_key, ps2_settings.api_key):
        raise HTTPException(status_code=403, detail="Invalid API key")
    return x_api_key


_DIRECT_LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"})
_FORWARDING_HEADERS = frozenset(
    {"forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip"}
)


def _is_direct_local_request(request: Request) -> bool:
    """True only for a direct loopback call that did not pass through a proxy.

    Production reaches the API through Apache, so external requests have a
    loopback ``request.client.host`` *and* forwarding headers.  Requiring the
    absence of those headers separates local maintenance commands from every
    proxied request.
    """
    host = request.client.host if request.client else ""
    if host not in _DIRECT_LOCAL_HOSTS:
        return False
    return not any(request.headers.get(name) for name in _FORWARDING_HEADERS)


def _supplied_admin_key(request: Request) -> str:
    key = (request.headers.get("x-admin-key") or "").strip()
    if key:
        return key
    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def require_cleanup_access(
    request: Request,
    ps2_settings: PrimerServer2Settings = Depends(get_app_settings),
):
    """Gate maintenance endpoints such as job-directory cleanup.

    Allowed for direct localhost calls, or remotely when the optional
    ``PRIMERSERVER2_ADMIN_KEY`` is configured and supplied via ``X-Admin-Key``
    (or ``Authorization: Bearer``).  This is deliberately separate from the
    optional all-endpoint ``PRIMERSERVER2_API_KEY``.
    """
    if _is_direct_local_request(request):
        return
    admin_key = (ps2_settings.admin_key or "").strip()
    if not admin_key:
        raise HTTPException(
            status_code=403,
            detail="PrimerServer2 cleanup is restricted to local execution or admin credentials.",
        )
    supplied = _supplied_admin_key(request)
    if not supplied:
        raise HTTPException(status_code=401, detail="Missing admin credentials")
    if not secrets.compare_digest(supplied.encode("utf-8"), admin_key.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Invalid admin key")
    return


#: Job ids are uuid4 (JobManager.create_job). Anything else — including ".."
#: segments used to escape workdir_base and rmtree foreign directories — is
#: rejected before it ever reaches the filesystem.
_JOB_ID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def validate_job_id(job_id: str) -> str:
    """Return job_id if it has the uuid4 shape, else 404."""
    if not _JOB_ID_RE.match(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    return job_id
