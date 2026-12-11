-- Current follow-up-rule and immutable revision evidence.
CREATE TABLE follow_up_rules (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    batch TEXT NOT NULL REFERENCES grind_batches(code) CHECK (length(batch) BETWEEN 1 AND 500),
    allow_rate REAL NOT NULL CHECK (allow_rate BETWEEN 0 AND 1),
    prior_ok INTEGER NOT NULL CHECK (prior_ok BETWEEN 1 AND 10000),
    prior_flag INTEGER NOT NULL CHECK (prior_flag BETWEEN 1 AND 10000),
    samples_min INTEGER NOT NULL CHECK (samples_min BETWEEN 1 AND 1000),
    guard_minutes INTEGER NOT NULL CHECK (guard_minutes BETWEEN 0 AND 100000),
    reviewer TEXT NOT NULL CHECK (length(reviewer) BETWEEN 1 AND 500)
);
CREATE INDEX follow_up_rules_lookup
    ON follow_up_rules (batch, withdrawn, code);
CREATE TABLE follow_up_rules_revisions (
    code TEXT NOT NULL
        REFERENCES follow_up_rules(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER follow_up_rules_revision_increments
BEFORE UPDATE ON follow_up_rules
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER follow_up_rules_no_restore_on_update
BEFORE UPDATE ON follow_up_rules
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
