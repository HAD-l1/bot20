import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import aiosqlite

from config.settings import settings

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    manga_url TEXT NOT NULL,
    manga_title TEXT DEFAULT NULL,
    start_chapter INTEGER NOT NULL,
    end_chapter INTEGER NOT NULL,
    image_mode TEXT NOT NULL DEFAULT 'merged',
    status TEXT NOT NULL DEFAULT 'queued',
    progress TEXT DEFAULT NULL,
    error_message TEXT DEFAULT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP DEFAULT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS approved_users (
    user_id INTEGER PRIMARY KEY,
    added_by INTEGER NOT NULL,
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS bot_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS downloader_settings (
    downloader_name TEXT PRIMARY KEY,
    multi_chapter_enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS source_settings (
    source_name TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_jobs_user_id ON jobs(user_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_created_at ON jobs(created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_user_status ON jobs(user_id, status);
"""


class Database:
    def __init__(self, db_path: str):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    async def initialize(self):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.execute("PRAGMA foreign_keys=ON")
            await db.executescript(SCHEMA)
            await db.commit()

            # Migration: add image_mode column to jobs if missing
            try:
                await db.execute("ALTER TABLE jobs ADD COLUMN image_mode TEXT NOT NULL DEFAULT 'merged'")
                await db.commit()
                logger.info("Migration: added image_mode column to jobs table")
            except Exception:
                pass

            # Migration: create bot_settings table if missing
            try:
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS bot_settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                await db.commit()
            except Exception:
                pass

            # Migration: create approved_users table if missing
            try:
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS approved_users (
                        user_id INTEGER PRIMARY KEY,
                        added_by INTEGER NOT NULL,
                        added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                await db.commit()
            except Exception:
                pass

            # Migration: add language column to users if missing
            try:
                await db.execute("ALTER TABLE users ADD COLUMN language TEXT DEFAULT 'fa'")
                await db.commit()
                logger.info("Migration: added language column to users table")
            except Exception:
                pass

            # Migration: add first_name column to users if missing
            try:
                await db.execute("ALTER TABLE users ADD COLUMN first_name TEXT DEFAULT NULL")
                await db.commit()
                logger.info("Migration: added first_name column to users table")
            except Exception:
                pass

            # Migration: create downloader_settings table if missing
            try:
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS downloader_settings (
                        downloader_name TEXT PRIMARY KEY,
                        multi_chapter_enabled INTEGER NOT NULL DEFAULT 1,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                await db.commit()
            except Exception:
                pass

            # Migration: add manga_title column to jobs if missing
            try:
                await db.execute("ALTER TABLE jobs ADD COLUMN manga_title TEXT DEFAULT NULL")
                await db.commit()
                logger.info("Migration: added manga_title column to jobs table")
            except Exception:
                pass

            # Migration: create source_settings table if missing
            try:
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS source_settings (
                        source_name TEXT PRIMARY KEY,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                await db.commit()
            except Exception:
                pass

        logger.info("Database initialized")

    async def get_or_create_user(self, user_id: int, username: Optional[str] = None,
                                   first_name: Optional[str] = None) -> dict:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
            row = await cursor.fetchone()
            if row:
                existing = dict(row)
                if first_name and first_name != existing.get("first_name"):
                    await db.execute(
                        "UPDATE users SET first_name = ? WHERE user_id = ?",
                        (first_name, user_id)
                    )
                    await db.commit()
                    existing["first_name"] = first_name
                return existing
            await db.execute(
                "INSERT INTO users (user_id, username, first_name) VALUES (?, ?, ?)",
                (user_id, username, first_name)
            )
            await db.commit()
            return {"user_id": user_id, "username": username, "first_name": first_name,
                    "created_at": datetime.utcnow().isoformat()}

    async def create_job(
        self,
        job_id: str,
        user_id: int,
        manga_url: str,
        start_chapter: int,
        end_chapter: int,
        image_mode: str = "merged"
    ) -> dict:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO jobs (id, user_id, manga_url, start_chapter, end_chapter, image_mode, status)
                   VALUES (?, ?, ?, ?, ?, ?, 'queued')""",
                (job_id, user_id, manga_url, start_chapter, end_chapter, image_mode)
            )
            await db.commit()
            return {
                "id": job_id,
                "user_id": user_id,
                "manga_url": manga_url,
                "start_chapter": start_chapter,
                "end_chapter": end_chapter,
                "image_mode": image_mode,
                "status": "queued"
            }

    async def update_job_status(
        self,
        job_id: str,
        status: str,
        progress: Optional[str] = None,
        error_message: Optional[str] = None
    ):
        async with aiosqlite.connect(self.db_path) as db:
            now = datetime.utcnow().isoformat()
            completed_at = now if status in ("completed", "failed", "cancelled") else None
            await db.execute(
                """UPDATE jobs
                   SET status = ?, progress = ?, error_message = ?,
                       updated_at = ?, completed_at = COALESCE(?, completed_at)
                   WHERE id = ?""",
                (status, progress, error_message, now, completed_at, job_id)
            )
            await db.commit()

    async def get_job(self, job_id: str) -> Optional[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,))
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def get_user_active_jobs(self, user_id: int) -> list[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT * FROM jobs
                   WHERE user_id = ? AND status NOT IN ('completed', 'failed', 'cancelled')
                   ORDER BY created_at ASC""",
                (user_id,)
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def get_user_queued_jobs(self, user_id: int) -> list[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT * FROM jobs
                   WHERE user_id = ? AND status = 'queued'
                   ORDER BY created_at ASC""",
                (user_id,)
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def get_user_jobs(self, user_id: int, limit: int = 10) -> list[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT * FROM jobs WHERE user_id = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (user_id, limit)
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def get_pending_jobs(self) -> list[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT * FROM jobs WHERE status = 'queued'
                   ORDER BY created_at ASC"""
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def delete_job(self, job_id: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            await db.commit()

    async def cleanup_stale_jobs(self, timeout_seconds: int) -> int:
        cutoff = (datetime.utcnow() - timedelta(seconds=timeout_seconds)).isoformat()
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """SELECT id FROM jobs
                   WHERE status IN ('completed', 'failed', 'cancelled')
                   AND completed_at IS NOT NULL
                   AND completed_at < ?""",
                (cutoff,)
            )
            rows = await cursor.fetchall()
            job_ids = [r[0] for r in rows]
            if job_ids:
                placeholders = ",".join("?" * len(job_ids))
                await db.execute(
                    f"DELETE FROM jobs WHERE id IN ({placeholders})",
                    job_ids
                )
                await db.commit()
            return len(job_ids)

    async def get_total_users(self) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT COUNT(*) FROM users")
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def get_total_jobs(self) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT COUNT(*) FROM jobs")
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def get_completed_jobs(self) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT COUNT(*) FROM jobs WHERE status = 'completed'")
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def get_failed_jobs(self) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT COUNT(*) FROM jobs WHERE status = 'failed'")
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def get_active_jobs(self) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT COUNT(*) FROM jobs WHERE status IN ('queued', 'downloading', 'processing')"
            )
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def get_total_downloaded_chapters(self) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT COALESCE(SUM(end_chapter - start_chapter + 1), 0) FROM jobs WHERE status = 'completed'"
            )
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def is_user_approved(self, user_id: int) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT 1 FROM approved_users WHERE user_id = ?", (user_id,)
            )
            row = await cursor.fetchone()
            return row is not None

    async def add_approved_user(self, user_id: int, added_by: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT OR IGNORE INTO approved_users (user_id, added_by) VALUES (?, ?)",
                (user_id, added_by)
            )
            await db.commit()

    async def remove_approved_user(self, user_id: int) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("DELETE FROM approved_users WHERE user_id = ?", (user_id,))
            await db.commit()
            return cursor.rowcount > 0

    async def get_all_approved_users(self) -> list[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT user_id, added_by, added_at FROM approved_users ORDER BY added_at"
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def get_all_users(self, limit: int = 10, offset: int = 0) -> list[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT user_id, username, first_name, created_at
                   FROM users ORDER BY created_at DESC LIMIT ? OFFSET ?""",
                (limit, offset)
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def get_all_users_count(self) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT COUNT(*) FROM users")
            row = await cursor.fetchone()
            return row[0] if row else 0

    async def get_setting(self, key: str, default: str = "") -> str:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT value FROM bot_settings WHERE key = ?", (key,)
            )
            row = await cursor.fetchone()
            return row[0] if row else default

    async def set_setting(self, key: str, value: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT OR REPLACE INTO bot_settings (key, value, updated_at) VALUES (?, ?, ?)",
                (key, value, datetime.utcnow().isoformat())
            )
            await db.commit()

    async def is_multi_chapter_enabled(self) -> bool:
        value = await self.get_setting("multi_chapter_enabled", "1")
        return value == "1"

    async def is_merged_images_enabled(self) -> bool:
        value = await self.get_setting("merged_images_enabled", "1")
        return value == "1"

    async def is_bot_public(self) -> bool:
        value = await self.get_setting("bot_mode", "private")
        return value == "public"

    async def get_user_language(self, user_id: int) -> Optional[str]:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT language FROM users WHERE user_id = ?", (user_id,))
            row = await cursor.fetchone()
            return row[0] if row and row[0] else None

    async def set_user_language(self, user_id: int, lang: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("UPDATE users SET language = ? WHERE user_id = ?", (lang, user_id))
            await db.commit()

    async def is_downloader_multi_enabled(self, downloader_name: str) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT multi_chapter_enabled FROM downloader_settings WHERE downloader_name = ?",
                (downloader_name,)
            )
            row = await cursor.fetchone()
            if row:
                return row[0] == 1
            return True

    async def set_downloader_multi(self, downloader_name: str, enabled: bool):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO downloader_settings (downloader_name, multi_chapter_enabled, updated_at)
                   VALUES (?, ?, ?)""",
                (downloader_name, 1 if enabled else 0, datetime.utcnow().isoformat())
            )
            await db.commit()

    async def get_all_downloader_settings(self) -> dict:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT downloader_name, multi_chapter_enabled FROM downloader_settings"
            )
            rows = await cursor.fetchall()
            return {row[0]: row[1] == 1 for row in rows}

    async def is_source_enabled(self, source_name: str) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT enabled FROM source_settings WHERE source_name = ?",
                (source_name,)
            )
            row = await cursor.fetchone()
            if row:
                return row[0] == 1
            return True

    async def set_source_enabled(self, source_name: str, enabled: bool):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT OR REPLACE INTO source_settings (source_name, enabled, updated_at)
                   VALUES (?, ?, ?)""",
                (source_name, 1 if enabled else 0, datetime.utcnow().isoformat())
            )
            await db.commit()

    async def get_all_source_settings(self) -> dict:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT source_name, enabled FROM source_settings")
            rows = await cursor.fetchall()
            return {row[0]: row[1] == 1 for row in rows}

    async def update_job_manga_title(self, job_id: str, manga_title: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE jobs SET manga_title = ? WHERE id = ?",
                (manga_title, job_id)
            )
            await db.commit()

    async def get_recent_completed_downloads(self, limit: int = 10) -> list[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT id, user_id, manga_url, manga_title, start_chapter, end_chapter,
                          completed_at
                   FROM jobs
                   WHERE status = 'completed' AND completed_at IS NOT NULL
                   ORDER BY completed_at DESC
                   LIMIT ?""",
                (limit,)
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]


_db: Optional[Database] = None


def get_database() -> Database:
    global _db
    if _db is None:
        _db = Database(settings.DATABASE_PATH)
    return _db
