CREATE TABLE board_messages (
    guild_id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    message_id TEXT NOT NULL
);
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
CREATE INDEX idx_board_sites_guild_system ON board_sites (guild_id, system, found_at);
CREATE INDEX idx_board_sites_status ON board_sites (status, found_at);
CREATE INDEX idx_timers_guild_system_payout ON timers (guild_id, system, payout_at);
