DROP VIEW completion_totals;
DROP VIEW completion_events;
-- board_sites points at timers, so it is set aside while timers is rebuilt
-- (foreign keys stay on during migrations).
CREATE TEMP TABLE board_sites_copy AS SELECT * FROM board_sites;
DROP TABLE board_sites;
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
CREATE INDEX idx_timers_guild_system_payout ON timers (guild_id, system, payout_at);
CREATE TABLE board_sites (
    id INTEGER PRIMARY KEY,
    guild_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    system TEXT NOT NULL CHECK (system IN ('kino', 'niarja', 'archee')),
    finder_id TEXT NOT NULL,
    finder_name TEXT NOT NULL,
    found_at INTEGER NOT NULL,
    message_id TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'claimed', 'done', 'expired')),
    claimer_id TEXT,
    claimer_name TEXT,
    claimed_at INTEGER,
    timer_id INTEGER REFERENCES timers (id),
    closed_at INTEGER
);
INSERT INTO board_sites SELECT * FROM board_sites_copy;
DROP TABLE board_sites_copy;
CREATE INDEX idx_board_sites_guild_system ON board_sites (guild_id, system, found_at);
CREATE INDEX idx_board_sites_status ON board_sites (status, found_at);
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
