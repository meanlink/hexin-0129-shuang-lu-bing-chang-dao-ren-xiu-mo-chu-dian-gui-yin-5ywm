-- Current grind-feedback and immutable revision evidence.
CREATE TABLE skater_feedback (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    touch TEXT NOT NULL REFERENCES service_touches(code) CHECK (length(touch) BETWEEN 1 AND 500),
    skate TEXT NOT NULL REFERENCES skate_pairs(code) CHECK (length(skate) BETWEEN 1 AND 500),
    reported INTEGER NOT NULL CHECK (reported BETWEEN 0 AND 1000000),
    kind TEXT NOT NULL CHECK (kind IN ('satisfied', 'skipped', 'needs_review')),
    participant TEXT NOT NULL CHECK (length(participant) BETWEEN 1 AND 500),
    trace_key TEXT NOT NULL UNIQUE CHECK (length(trace_key) BETWEEN 1 AND 500),
    consent INTEGER NOT NULL CHECK (consent IN (0, 1))
);
CREATE INDEX skater_feedback_lookup
    ON skater_feedback (touch, withdrawn, code);
CREATE TABLE skater_feedback_revisions (
    code TEXT NOT NULL
        REFERENCES skater_feedback(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER skater_feedback_revision_increments
BEFORE UPDATE ON skater_feedback
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER skater_feedback_no_restore_on_update
BEFORE UPDATE ON skater_feedback
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
