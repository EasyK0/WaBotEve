-- EVE characters connected to panel accounts (2.13.0). Only the last position and ship are
-- kept, never a history. `token` is the ESI refresh token, encrypted (panel_esi.py).
CREATE TABLE esi_characters (
    character_id INTEGER PRIMARY KEY,
    account TEXT NOT NULL,
    name TEXT NOT NULL,
    owner TEXT NOT NULL,
    token BLOB NOT NULL,
    features TEXT NOT NULL,
    connected_at REAL NOT NULL,
    needs_login INTEGER NOT NULL DEFAULT 0,
    fetched_at REAL,
    online INTEGER,
    last_login REAL,
    system_id INTEGER,
    ship_type_id INTEGER,
    place_at REAL,
    system_since REAL,
    system_online REAL NOT NULL DEFAULT 0,
    corporation_id INTEGER,
    alliance_id INTEGER,
    birthday REAL,
    public_at REAL
);
CREATE INDEX esi_characters_account ON esi_characters (account);

-- One row per account and EVE day, deleted after 30 days: seconds in game and map opens.
CREATE TABLE esi_days (
    account TEXT NOT NULL,
    day TEXT NOT NULL,
    online REAL NOT NULL DEFAULT 0,
    opens INTEGER NOT NULL DEFAULT 0,
    opened_at REAL,
    PRIMARY KEY (account, day)
);

-- Who changed whose map rights, for the admins.
CREATE TABLE map_rights_log (
    id INTEGER PRIMARY KEY,
    at REAL NOT NULL,
    admin TEXT NOT NULL,
    account TEXT NOT NULL,
    what TEXT NOT NULL,
    given INTEGER NOT NULL
);
