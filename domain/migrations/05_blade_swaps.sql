-- A loan tag that moved from the order blade to a replacement blade.
CREATE TABLE blade_swaps (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    touch TEXT NOT NULL
        REFERENCES service_touches(code),
    from_skate TEXT NOT NULL
        REFERENCES skate_pairs(code),
    to_skate TEXT NOT NULL
        REFERENCES skate_pairs(code),
    tag TEXT NOT NULL
        CHECK (length(tag) BETWEEN 1 AND 500),
    seen_old INTEGER NOT NULL
        CHECK (seen_old BETWEEN 0 AND 1000000),
    seen_new INTEGER NOT NULL
        CHECK (seen_new BETWEEN 1 AND 1000000),
    effective INTEGER
        CHECK (effective IS NULL OR effective BETWEEN 0 AND 1000000),
    sealed_until INTEGER NOT NULL
        CHECK (sealed_until BETWEEN 0 AND 1000000),
    note TEXT NOT NULL
        CHECK (length(note) BETWEEN 1 AND 500),
    CHECK (seen_old < seen_new),
    CHECK (from_skate <> to_skate),
    CHECK (effective IS NULL OR effective >= seen_old)
);
CREATE INDEX blade_swaps_lookup
    ON blade_swaps (touch, withdrawn, code);
CREATE TABLE blade_swaps_revisions (
    code TEXT NOT NULL
        REFERENCES blade_swaps(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER blade_swaps_revision_increments
BEFORE UPDATE ON blade_swaps
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER blade_swaps_no_restore_on_update
BEFORE UPDATE ON blade_swaps
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
