-- Current grind-batch and immutable revision evidence.
CREATE TABLE grind_batches (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    desk TEXT NOT NULL CHECK (length(desk) BETWEEN 1 AND 500),
    plan TEXT NOT NULL CHECK (plan IN ('rental', 'training', 'freestyle')),
    date_key TEXT NOT NULL CHECK (length(date_key) BETWEEN 1 AND 500),
    clock_start INTEGER NOT NULL CHECK (clock_start BETWEEN 0 AND 1000000),
    clock_end INTEGER NOT NULL CHECK (clock_end BETWEEN 1 AND 1000000),
    max_follow_up INTEGER NOT NULL CHECK (max_follow_up BETWEEN 1 AND 10000),
    revision_note TEXT NOT NULL CHECK (length(revision_note) BETWEEN 1 AND 500)
);
CREATE INDEX grind_batches_lookup
    ON grind_batches (desk, withdrawn, code);
CREATE TABLE grind_batches_revisions (
    code TEXT NOT NULL
        REFERENCES grind_batches(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER grind_batches_revision_increments
BEFORE UPDATE ON grind_batches
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER grind_batches_no_restore_on_update
BEFORE UPDATE ON grind_batches
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
