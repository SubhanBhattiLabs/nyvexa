"""Copy a SQLite database into an empty PostgreSQL database. Sessions are not copied."""

import argparse
import sqlite3
from pathlib import Path

from backend import db

TABLES = {
    "users": ("id", "email", "name", "password_hash", "google_sub", "created_at"),
    "conversations": ("id", "user_id", "title", "model", "mode", "created_at", "updated_at"),
    "messages": ("id", "conv_id", "role", "content", "mode", "meta_json", "created_at"),
    "rag_files": ("id", "user_id", "name", "created_at"),
    "rag_chunks": ("id", "file_id", "idx", "text"),
    "rag_embeddings": ("chunk_id", "model", "vector_json"),
    "memories": ("id", "user_id", "text", "created_at"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    if not db.DATABASE_URL:
        parser.error("Set DATABASE_URL to the empty PostgreSQL destination")
    source = sqlite3.connect(args.source.resolve().as_uri() + "?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    try:
        db.init_db()
        with db.get_db() as target:
            if any(target.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in TABLES):
                raise RuntimeError("Destination must be empty")
            available = {r["name"] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table, columns in TABLES.items():
                if table not in available:
                    if table == "rag_embeddings":
                        continue
                    raise RuntimeError(f"Source table missing: {table}")
                names = ", ".join(columns)
                placeholders = ", ".join("?" for _ in columns)
                for row in source.execute(f"SELECT {names} FROM {table}"):
                    target.execute(f"INSERT INTO {table} ({names}) VALUES ({placeholders})", tuple(row))
        print("Migration completed. Users must sign in again.")
    finally:
        source.close()


if __name__ == "__main__":
    main()
