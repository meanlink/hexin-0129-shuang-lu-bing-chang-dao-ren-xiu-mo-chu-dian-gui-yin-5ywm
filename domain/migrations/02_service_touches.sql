-- Current grind-touch and immutable revision evidence.
CREATE TABLE service_touches (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    batch TEXT NOT NULL REFERENCES grind_batches(code) CHECK (length(batch) BETWEEN 1 AND 500),
    skate TEXT NOT NULL REFERENCES skate_pairs(code) CHECK (length(skate) BETWEEN 1 AND 500),
    finished INTEGER NOT NULL CHECK (finished BETWEEN 0 AND 1000000),
    channel TEXT NOT NULL CHECK (channel IN ('rink-exit', 'counter', 'qr')),
    inspection TEXT NOT NULL CHECK (inspection IN ('ready', 'regrind', 'quarantine')),
    skate_seen INTEGER NOT NULL CHECK (skate_seen BETWEEN 1 AND 1000000),
    station_note TEXT NOT NULL CHECK (length(station_note) BETWEEN 1 AND 500)
);
CREATE INDEX service_touches_lookup
    ON service_touches (batch, withdrawn, code);
CREATE TABLE service_touches_revisions (
    code TEXT NOT NULL
        REFERENCES service_touches(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER service_touches_revision_increments
BEFORE UPDATE ON service_touches
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER service_touches_no_restore_on_update
BEFORE UPDATE ON service_touches
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;
