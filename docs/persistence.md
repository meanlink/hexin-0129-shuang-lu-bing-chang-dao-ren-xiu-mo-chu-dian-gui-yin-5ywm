# Persistent state

SQLite uses WAL and foreign keys. Each successful command writes one runtime event inside the same transaction as its domain changes. The audit process appends a deterministic digest to its ordered event chain without storing request bodies.

Each worker thread reuses one connection per database so a command does not pay connection setup and commit fsync per request; every call still opens and commits its own transaction, and an error rolls that transaction back. The default `synchronous=NORMAL` keeps committed data safe across process crashes; `SERVICE_SYNC=full` adds an fsync per commit for hosts where an OS-level power loss must not lose the last commits.

The storage process creates a consistent SQLite backup and checks its integrity before atomically replacing `latest.snapshot`. Copy it outside the active volume before removing the volume. Restore to a separate database while the service is stopped, open the copy and run `PRAGMA integrity_check` before switching the configured path.

Schema initialization applies the root domain schema once. Ordered migration files are named by their intended application order and are applied under a write lock.
