-- Roles add up since 2.16.0 (docs/adr/0010). What every account had before is kept here;
-- nothing reads it. The accounts themselves are changed by panel_old_roles.convert.
CREATE TABLE roles_before (
    account TEXT PRIMARY KEY,
    admin INTEGER NOT NULL,
    pending INTEGER NOT NULL,
    role TEXT NOT NULL,
    map_approved REAL,
    fc REAL,
    at REAL NOT NULL
);

INSERT INTO roles_before (account, admin, pending, role, map_approved, fc, at)
SELECT name, coalesce(json_extract(data, '$.admin'), 0),
    coalesce(json_extract(data, '$.pending'), 0),
    coalesce(json_extract(data, '$.role'), 'trusted'),
    json_extract(data, '$.map_approved'), json_extract(data, '$.fc'),
    CAST(strftime('%s', 'now') AS REAL)
FROM accounts;

-- The admin's own roles and the role of the shared sign-up code, as they were.
INSERT INTO documents (name, data, updated_at)
SELECT 'roles-before', json_object('roles', json_extract(data, '$.roles'),
    'roles_version', json_extract(data, '$.roles_version'),
    'signup_code_role', json_extract(data, '$.signup_code_role')), updated_at
FROM documents WHERE name = 'options';
