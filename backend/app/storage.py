"""Local SQLite persistence for Phase 1 recent destinations, favourites, and preferences."""

from datetime import datetime, timezone
import sqlite3
from pathlib import Path

from app.models import SavedPlaceCreate, SavedPlaceRecord, UserPreferences


class LocalStore:
    """Lightweight SQLite store for Phase 1 user preferences and saved places."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS saved_places (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    label TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lng REAL NOT NULL,
                    kind TEXT NOT NULL CHECK (kind IN ('recent', 'favourite')),
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_preferences (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    max_detour_ratio REAL NOT NULL,
                    travel_mode TEXT NOT NULL,
                    include_places INTEGER NOT NULL
                )
                """
            )
            # Migrate older Phase 1 schema smoothly if user_preferences existed with preference_profile
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(user_preferences)").fetchall()
            }
            if cols and "travel_mode" not in cols:
                conn.execute("DROP TABLE user_preferences")
                conn.execute(
                    """
                    CREATE TABLE user_preferences (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        max_detour_ratio REAL NOT NULL,
                        travel_mode TEXT NOT NULL,
                        include_places INTEGER NOT NULL
                    )
                    """
                )
            conn.commit()

    def list_places(self) -> list[SavedPlaceRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, label, display_name, lat, lng, kind, created_at "
                "FROM saved_places ORDER BY id DESC LIMIT 30"
            ).fetchall()
        return [SavedPlaceRecord(**dict(r)) for r in rows]

    def save_place(self, item: SavedPlaceCreate) -> SavedPlaceRecord:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM saved_places WHERE kind = ? AND ABS(lat - ?) < 0.0002 AND ABS(lng - ?) < 0.0002",
                (item.kind, item.lat, item.lng),
            )
            cur = conn.execute(
                "INSERT INTO saved_places (label, display_name, lat, lng, kind, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (item.label, item.display_name, item.lat, item.lng, item.kind, now),
            )
            conn.commit()
            row = conn.execute(
                "SELECT id, label, display_name, lat, lng, kind, created_at FROM saved_places WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
        return SavedPlaceRecord(**dict(row))

    def delete_place(self, place_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM saved_places WHERE id = ?", (place_id,))
            conn.commit()
            return cur.rowcount > 0

    def get_preferences(self) -> UserPreferences:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT max_detour_ratio, travel_mode, include_places "
                "FROM user_preferences WHERE id = 1"
            ).fetchone()
        if not row:
            return UserPreferences()
        mode = row["travel_mode"] if row["travel_mode"] in ("walking", "driving") else "walking"
        return UserPreferences(
            max_detour_ratio=float(row["max_detour_ratio"]),
            travel_mode=mode,
            include_places=bool(row["include_places"]),
        )

    def update_preferences(self, prefs: UserPreferences) -> UserPreferences:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_preferences (id, max_detour_ratio, travel_mode, include_places)
                VALUES (1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    max_detour_ratio = excluded.max_detour_ratio,
                    travel_mode = excluded.travel_mode,
                    include_places = excluded.include_places
                """,
                (
                    prefs.max_detour_ratio,
                    prefs.travel_mode,
                    1 if prefs.include_places else 0,
                ),
            )
            conn.commit()
        return prefs
