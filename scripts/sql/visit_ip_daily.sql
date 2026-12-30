-- Per-IP daily guard for the public visit counter.
--
-- Rows are keyed by a salted SHA-256 of the trusted client IP (never store
-- the raw address) and reset by the UTC date used in visit_stats. The API
-- increments pv while holding the primary-key row lock and rolls the whole
-- visit transaction back when either daily quota is exceeded.

CREATE TABLE IF NOT EXISTS visit_ip_daily (
    ip_hash CHAR(64) NOT NULL,
    visit_date DATE NOT NULL,
    pv INT UNSIGNED NOT NULL DEFAULT 0,
    new_uv INT UNSIGNED NOT NULL DEFAULT 0,
    PRIMARY KEY (ip_hash, visit_date),
    KEY idx_visit_ip_daily_date (visit_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
