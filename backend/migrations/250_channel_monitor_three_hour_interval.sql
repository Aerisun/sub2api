ALTER TABLE channel_monitors
    DROP CONSTRAINT channel_monitors_interval_check,
    ADD CONSTRAINT channel_monitors_interval_check
        CHECK (interval_seconds BETWEEN 15 AND 10800);
