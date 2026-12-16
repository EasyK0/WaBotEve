-- The panel's Live, History, Ranking and Intel read timers by guild and payout time,
-- and Ranking reads each pilot's newest name; on a big history both scanned the whole
-- table (load test 2026-12-16).
CREATE INDEX IF NOT EXISTS idx_timers_guild_payout ON timers (guild_id, payout_at);
CREATE INDEX IF NOT EXISTS idx_timers_guild_author ON timers (guild_id, author_id, created_at);
