-- The best prices of every followed item, recorded by the panel every 30 minutes: EVE
-- publishes only one price per day. A failed lookup leaves a gap. NULL: no order on that side.
CREATE TABLE market_prices (
    type_id INTEGER NOT NULL,
    at REAL NOT NULL,
    buy REAL,
    sell REAL,
    PRIMARY KEY (type_id, at)
) WITHOUT ROWID;
CREATE INDEX market_prices_at ON market_prices (at);
