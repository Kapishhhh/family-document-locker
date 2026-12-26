"""Optional PostgreSQL storage for folder metadata."""

import json
import os
from contextlib import contextmanager

import psycopg
from psycopg.types.json import Jsonb

from storage import StorageError


class FolderDatabase:
    def __init__(self):
        self.url = os.getenv("DATABASE_URL")
        secret = os.getenv("DATABASE_CREDENTIALS")
        self.options = {"connect_timeout": 5}
        if secret:
            credentials = json.loads(secret)
            self.options.update(
                host=os.environ["PGHOST"], dbname=os.environ.get("PGDATABASE", "locker"),
                user=credentials["username"], password=credentials["password"],
                sslmode="require",
            )

    @contextmanager
    def connection(self):
        try:
            with psycopg.connect(self.url or "", **self.options) as conn:
                yield conn
        except psycopg.Error as exc:
            raise StorageError("PostgreSQL folder storage is unavailable.") from exc

    def initialize(self):
        with self.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(724719267)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS locker_folders (
                    username text NOT NULL,
                    folder_id text NOT NULL,
                    metadata jsonb NOT NULL,
                    PRIMARY KEY (username, folder_id)
                )
            """)

    def list(self, username):
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT folder_id, metadata FROM locker_folders WHERE username = %s", (username,),
            ).fetchall()
        return dict(rows)

    def get(self, username, folder_id):
        with self.connection() as conn:
            row = conn.execute(
                "SELECT metadata FROM locker_folders WHERE username = %s AND folder_id = %s", (username, folder_id),
            ).fetchone()
        return row[0] if row else None

    def save(self, username, folder):
        with self.connection() as conn:
            conn.execute("""
                INSERT INTO locker_folders (username, folder_id, metadata) VALUES (%s, %s, %s)
                ON CONFLICT (username, folder_id) DO UPDATE SET metadata = EXCLUDED.metadata
            """, (username, folder["id"], Jsonb(folder)))

    def delete(self, username, folder_id):
        with self.connection() as conn:
            conn.execute(
                "DELETE FROM locker_folders WHERE username = %s AND folder_id = %s", (username, folder_id),
            )
