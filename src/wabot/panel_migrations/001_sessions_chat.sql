-- Logins: only a hash of each session token is kept.
CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    account TEXT NOT NULL,
    expires_at REAL NOT NULL,
    remember INTEGER NOT NULL CHECK (remember IN (0, 1))
);
CREATE INDEX idx_sessions_account ON sessions (account);

-- The two chat rooms: "live" (Live tab) and "map" (Map tab with intel pings).
CREATE TABLE chat_rooms (
    room TEXT PRIMARY KEY CHECK (room IN ('live', 'map')),
    version INTEGER NOT NULL,
    next_id INTEGER NOT NULL
);

-- One message per row. The message itself (text, author, replies, reactions, pings,
-- kill cards...) is the JSON object the page gets, so a new kind of message needs no
-- schema change; `at` is copied out for ordering and clean-up.
CREATE TABLE chat_messages (
    room TEXT NOT NULL REFERENCES chat_rooms (room),
    id INTEGER NOT NULL,
    at REAL NOT NULL,
    data TEXT NOT NULL CHECK (json_valid(data)),
    PRIMARY KEY (room, id)
);
