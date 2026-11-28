DROP VIEW completion_totals;
DROP VIEW completion_events;
CREATE TABLE timers_new (
    id INTEGER PRIMARY KEY,
    interaction_id TEXT NOT NULL UNIQUE,
    guild_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    author_id TEXT NOT NULL,
    author_name TEXT NOT NULL,
    system TEXT NOT NULL CHECK (system IN ('kino', 'niarja', 'archee')),
    payout_at INTEGER NOT NULL,
    due_at INTEGER NOT NULL CHECK (due_at = payout_at + 1380),
    created_at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'sending', 'retry', 'sent', 'skipped_expired',
                   'failed', 'delivery_unknown', 'cancelled')
    ),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    next_attempt_at INTEGER NOT NULL,
    sent_at INTEGER,
    message_id TEXT,
    last_error TEXT
);
INSERT INTO timers_new SELECT * FROM timers;
DROP TABLE timers;
ALTER TABLE timers_new RENAME TO timers;
CREATE INDEX idx_timers_guild_system ON timers (guild_id, system);
CREATE INDEX idx_timers_guild_author ON timers (guild_id, author_id);
CREATE INDEX idx_timers_delivery ON timers (status, next_attempt_at, due_at);
-- A cancelled timer was spam or a mistake, so it does not count as a completion.
CREATE VIEW completion_events AS
    SELECT guild_id, author_id, author_name, system, 1 AS delta,
           created_at, 0 AS source, id FROM timers WHERE status <> 'cancelled'
    UNION ALL
    SELECT guild_id, author_id, author_name, system, delta,
           created_at, 1 AS source, id FROM statistics_adjustments;
CREATE VIEW completion_totals AS
    SELECT guild_id, author_id, system, SUM(delta) AS count
    FROM completion_events GROUP BY guild_id, author_id, system;
