-- A pilot's own loot from the sites (2.19.0): what the cargo hold gained, with the Jita
-- prices of that moment. Private: only the account itself reads its rows. The pasted cargo
-- is not kept. `items` is a JSON list of [type ID, amount, unit sell, unit buy].
CREATE TABLE loot_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL,
    at REAL NOT NULL,
    total_sell REAL NOT NULL,
    total_buy REAL NOT NULL,
    items TEXT NOT NULL
);
CREATE INDEX loot_runs_account ON loot_runs (account, at);
