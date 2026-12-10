"""Append-only event journal. SQLite supports local recovery tests, Postgres is used on Render."""
import sqlite3
import threading


class Journal:
    def __init__(self, url):
        self.lock = threading.Lock()
        if url.startswith("sqlite:///"):
            self.db = sqlite3.connect(url[len("sqlite:///"):], check_same_thread=False, isolation_level=None)
            self.params = "?, ?, ?"
        else:
            import psycopg
            self.db = psycopg.connect(url, autocommit=True, connect_timeout=5)
            self.params = "%s, %s, %s"
            # A single writer owns the in-memory projection for the lifetime of its connection.
            if not self.db.execute("SELECT pg_try_advisory_lock(17293411)").fetchone()[0]:
                raise RuntimeError("Another Night Watch process already owns the journal")
        self.db.execute("""CREATE TABLE IF NOT EXISTS watch_events (
            session_id TEXT NOT NULL, seq BIGINT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY (session_id, seq))""")

    def events(self):
        return self.db.execute("SELECT payload FROM watch_events ORDER BY session_id, seq")

    def append(self, event, payload):
        with self.lock:
            self.db.execute("INSERT INTO watch_events (session_id, seq, payload) VALUES (" + self.params + ")",
                            (event["session_id"], event["seq"], payload))
