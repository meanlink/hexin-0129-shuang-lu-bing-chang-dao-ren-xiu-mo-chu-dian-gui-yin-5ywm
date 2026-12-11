# Service operation

Run `python3 -m app demo` from the project directory for the deterministic example. It uses a disposable store. Use `python3 -m app --database ./data/local.sqlite3 seed` to install the sample records into a store that will survive process exits.

`python3 -m app commands --role operator` lists the available local commands. To submit one, pass its name and a JSON object to `python3 -m app call`. The command writes JSON to standard output. Input errors write a structured error to standard error and exit with status 2.

Compose exposes only the gateway on loopback. The application, worker, snapshot process and audit process use the same SQLite volume. For a persistent local setup, set a unique secret and passwords before first exposing the gateway to a shared host.

SQLite runs in WAL with `synchronous=NORMAL`, which keeps committed transactions durable across a process crash and holds the order-window query under its 4 ms budget. Set `SERVICE_SYNC=full` when a host-level power loss must not lose the most recent commits; that mode fsyncs every commit and costs a few milliseconds per write.
