-- Keep the latest cache observation separate from availability and latency.
CREATE TABLE IF NOT EXISTS channel_monitor_cache_checks (
    monitor_id bigint NOT NULL REFERENCES channel_monitors(id) ON DELETE CASCADE,
    client text NOT NULL,
    route text NOT NULL,
    status text CHECK (status IN ('hit', 'miss', 'error')),
    read_tokens integer NOT NULL DEFAULT 0 CHECK (read_tokens >= 0),
    reason text NOT NULL DEFAULT '',
    checked_at timestamptz,
    next_check_at timestamptz NOT NULL,
    PRIMARY KEY (monitor_id, client)
);
