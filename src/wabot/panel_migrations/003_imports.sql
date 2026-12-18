-- The JSON files of 1.29.0 and older that were read in, one row each. A file is read once
-- and left as it was (a downgrade to 1.29.0 still finds it); it is never read again, even
-- when its part of the database is empty later. A database without these rows (moved
-- aside to restore an older backup) reads the files again.
CREATE TABLE imports (
    file TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    imported_at REAL NOT NULL
);
