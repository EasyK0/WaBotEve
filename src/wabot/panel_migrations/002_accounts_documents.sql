-- Panel accounts (panel-auth.json before 1.30.0). One row per login; the account itself
-- (password hash, role, language, devices...) is the JSON object the panel always kept,
-- so a new account setting needs no schema change.
CREATE TABLE accounts (
    name TEXT PRIMARY KEY,
    data TEXT NOT NULL CHECK (json_valid(data))
);

-- The small panel-only files, one row each, read and written whole: options, login-blocks,
-- gif-favourites, map-notes, push, watchlists, ops-stats.
CREATE TABLE documents (
    name TEXT PRIMARY KEY,
    data TEXT NOT NULL CHECK (json_valid(data)),
    updated_at REAL
);
