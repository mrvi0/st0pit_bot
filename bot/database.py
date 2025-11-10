from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import aiosqlite


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def serialize_dt(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat()


def deserialize_dt(value: Optional[str]) -> Optional[datetime]:
    if value is None:
        return None
    return datetime.fromisoformat(value).astimezone(timezone.utc)


@dataclass
class User:
    user_id: int
    chat_id: int
    username: Optional[str]
    first_name: Optional[str]
    last_name: Optional[str]
    created_at: datetime
    last_reminder_at: Optional[datetime]


@dataclass
class Item:
    id: int
    user_id: int
    name: str
    created_at: datetime
    streak_started_at: datetime


@dataclass
class Relapse:
    id: int
    item_id: int
    description: Optional[str]
    created_at: datetime


class Database:
    def __init__(self, path: str):
        self._path = Path(path)
        self._conn: Optional[aiosqlite.Connection] = None
        self._lock = asyncio.Lock()

    @property
    def path(self) -> Path:
        return self._path

    async def connect(self) -> None:
        if self._conn is not None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._path.as_posix())
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA foreign_keys = ON;")
        await self._conn.execute("PRAGMA journal_mode = WAL;")
        await self._conn.execute("PRAGMA synchronous = NORMAL;")

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def init_schema(self) -> None:
        assert self._conn is not None, "Database not connected"
        await self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                created_at TEXT NOT NULL,
                last_reminder_at TEXT
            );

            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                streak_started_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_items_user_name ON items(user_id, name);

            CREATE TABLE IF NOT EXISTS relapses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
                description TEXT,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_relapses_item_created ON relapses(item_id, created_at DESC);
            """
        )
        await self._conn.commit()

    async def _execute(self, query: str, params: Iterable[Any]) -> None:
        assert self._conn is not None
        async with self._lock:
            await self._conn.execute(query, params)
            await self._conn.commit()

    async def _fetchone(self, query: str, params: Iterable[Any]) -> Optional[aiosqlite.Row]:
        assert self._conn is not None
        async with self._lock:
            async with self._conn.execute(query, params) as cursor:
                return await cursor.fetchone()

    async def _fetchall(self, query: str, params: Iterable[Any]) -> List[aiosqlite.Row]:
        assert self._conn is not None
        async with self._lock:
            async with self._conn.execute(query, params) as cursor:
                return await cursor.fetchall()

    async def upsert_user(
        self,
        user_id: int,
        chat_id: int,
        username: Optional[str],
        first_name: Optional[str],
        last_name: Optional[str],
    ) -> None:
        now = serialize_dt(utcnow())
        await self._execute(
            """
            INSERT INTO users (user_id, chat_id, username, first_name, last_name, created_at)
            VALUES (?, ?, ?, ?, ?, COALESCE((SELECT created_at FROM users WHERE user_id = ?), ?))
            ON CONFLICT(user_id) DO UPDATE SET
                chat_id=excluded.chat_id,
                username=excluded.username,
                first_name=excluded.first_name,
                last_name=excluded.last_name
            ;
            """,
            (user_id, chat_id, username, first_name, last_name, user_id, now),
        )

    async def get_user(self, user_id: int) -> Optional[User]:
        row = await self._fetchone("SELECT * FROM users WHERE user_id = ?", (user_id,))
        if not row:
            return None
        return User(
            user_id=row["user_id"],
            chat_id=row["chat_id"],
            username=row["username"],
            first_name=row["first_name"],
            last_name=row["last_name"],
            created_at=deserialize_dt(row["created_at"]) or utcnow(),
            last_reminder_at=deserialize_dt(row["last_reminder_at"]),
        )

    async def update_last_reminder(self, user_id: int, when: Optional[datetime] = None) -> None:
        when = when or utcnow()
        await self._execute(
            "UPDATE users SET last_reminder_at = ? WHERE user_id = ?",
            (serialize_dt(when), user_id),
        )

    async def list_users(self) -> List[User]:
        rows = await self._fetchall("SELECT * FROM users", tuple())
        return [
            User(
                user_id=row["user_id"],
                chat_id=row["chat_id"],
                username=row["username"],
                first_name=row["first_name"],
                last_name=row["last_name"],
                created_at=deserialize_dt(row["created_at"]) or utcnow(),
                last_reminder_at=deserialize_dt(row["last_reminder_at"]),
            )
            for row in rows
        ]

    async def add_item(self, user_id: int, name: str) -> Item:
        now = utcnow()
        await self._execute(
            """
            INSERT INTO items (user_id, name, created_at, streak_started_at)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, name.strip(), serialize_dt(now), serialize_dt(now)),
        )
        row = await self._fetchone(
            "SELECT * FROM items WHERE user_id = ? AND name = ?",
            (user_id, name.strip()),
        )
        assert row is not None
        return Item(
            id=row["id"],
            user_id=row["user_id"],
            name=row["name"],
            created_at=deserialize_dt(row["created_at"]) or now,
            streak_started_at=deserialize_dt(row["streak_started_at"]) or now,
        )

    async def list_items(self, user_id: int) -> List[Item]:
        rows = await self._fetchall(
            "SELECT * FROM items WHERE user_id = ? ORDER BY created_at ASC",
            (user_id,),
        )
        items: List[Item] = []
        for row in rows:
            items.append(
                Item(
                    id=row["id"],
                    user_id=row["user_id"],
                    name=row["name"],
                    created_at=deserialize_dt(row["created_at"]) or utcnow(),
                    streak_started_at=deserialize_dt(row["streak_started_at"]) or utcnow(),
                )
            )
        return items

    async def get_item(self, item_id: int, user_id: Optional[int] = None) -> Optional[Item]:
        params: List[Any] = [item_id]
        query = "SELECT * FROM items WHERE id = ?"
        if user_id is not None:
            query += " AND user_id = ?"
            params.append(user_id)
        row = await self._fetchone(query, tuple(params))
        if not row:
            return None
        return Item(
            id=row["id"],
            user_id=row["user_id"],
            name=row["name"],
            created_at=deserialize_dt(row["created_at"]) or utcnow(),
            streak_started_at=deserialize_dt(row["streak_started_at"]) or utcnow(),
        )

    async def delete_item(self, item_id: int, user_id: int) -> bool:
        assert self._conn is not None
        async with self._lock:
            cursor = await self._conn.execute(
                "DELETE FROM items WHERE id = ? AND user_id = ?", (item_id, user_id)
            )
            await self._conn.commit()
            return cursor.rowcount > 0

    async def log_relapse(self, item_id: int, description: Optional[str]) -> None:
        now = utcnow()
        await self._execute(
            """
            INSERT INTO relapses (item_id, description, created_at)
            VALUES (?, ?, ?)
            """,
            (item_id, description, serialize_dt(now)),
        )
        await self._execute(
            "UPDATE items SET streak_started_at = ? WHERE id = ?",
            (serialize_dt(now), item_id),
        )

    async def get_latest_relapse(self, item_id: int) -> Optional[Relapse]:
        row = await self._fetchone(
            """
            SELECT * FROM relapses
            WHERE item_id = ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (item_id,),
        )
        if not row:
            return None
        created = deserialize_dt(row["created_at"]) or utcnow()
        return Relapse(
            id=row["id"],
            item_id=row["item_id"],
            description=row["description"],
            created_at=created,
        )

    async def streak_days(self, item: Item) -> int:
        now = utcnow()
        delta = now - item.streak_started_at
        return max(delta.days, 0)

    async def reset_item_streak(self, item_id: int) -> None:
        now = utcnow()
        await self._execute(
            "UPDATE items SET streak_started_at = ? WHERE id = ?",
            (serialize_dt(now), item_id),
        )

    async def delete_user(self, user_id: int) -> None:
        await self._execute("DELETE FROM users WHERE user_id = ?", (user_id,))

