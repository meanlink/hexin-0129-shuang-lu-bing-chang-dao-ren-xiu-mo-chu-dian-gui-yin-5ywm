-- Current skate-pair and immutable revision evidence.
CREATE TABLE skate_pairs (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    inventory TEXT NOT NULL UNIQUE CHECK (length(inventory) BETWEEN 1 AND 500),
    blade TEXT NOT NULL CHECK (blade IN ('rental', 'training', 'freestyle')),
    home TEXT NOT NULL CHECK (length(home) BETWEEN 1 AND 500),
    equivalent_minutes INTEGER NOT NULL CHECK (equivalent_minutes BETWEEN 0 AND 100000),
    pull_from_rack INTEGER NOT NULL CHECK (pull_from_rack IN (0, 1)),
    next_limit INTEGER NOT NULL CHECK (next_limit BETWEEN 1 AND 100000)
);
CREATE INDEX skate_pairs_lookup
    ON skate_pairs (inventory, withdrawn, code);
CREATE TABLE skate_pairs_revisions (
    code TEXT NOT NULL
        REFERENCES skate_pairs(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER skate_pairs_revision_increments
BEFORE UPDATE ON skate_pairs
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER skate_pairs_no_restore_on_update
BEFORE UPDATE ON skate_pairs
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
