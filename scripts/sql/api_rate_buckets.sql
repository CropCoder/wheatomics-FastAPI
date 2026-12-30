-- Shared minute-window rate-limit buckets for the MCP gateway, compute
-- submissions and visit reports (app/core/abuse_guard.py). Apply once with a
-- privileged user:
--
--   mysql -u root wheatomics_db < scripts/sql/api_rate_buckets.sql
--
-- bucket     e.g. mcp:ip, mcp:key, compute:ip, compute:key, track:ip
-- identity   client IP or truncated sha256 of a valid API key
-- window_start  Unix minute boundary (epoch seconds)
-- hits       incremented atomically once per request

CREATE TABLE IF NOT EXISTS api_rate_buckets (
    bucket VARCHAR(32) NOT NULL,
    identity VARCHAR(64) NOT NULL,
    window_start BIGINT NOT NULL,
    hits INT NOT NULL,
    PRIMARY KEY (bucket, identity, window_start),
    KEY idx_api_rate_window (window_start)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
