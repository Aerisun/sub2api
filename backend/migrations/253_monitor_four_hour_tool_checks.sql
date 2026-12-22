ALTER TABLE channel_monitors
    DROP CONSTRAINT channel_monitors_interval_check,
    ADD CONSTRAINT channel_monitors_interval_check
        CHECK (interval_seconds BETWEEN 15 AND 14400);

-- NULL means an older observation, a transport failure, or a retrieval check.
ALTER TABLE channel_monitor_cache_checks ADD COLUMN IF NOT EXISTS tool_ok boolean;
