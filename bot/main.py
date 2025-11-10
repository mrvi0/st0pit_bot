from __future__ import annotations

import asyncio
import logging
import os
from dotenv import load_dotenv
from telegram.ext import Application

from .database import Database
from .handlers import register
from .reminders import load_existing_reminders

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    level=os.getenv("LOG_LEVEL", "INFO"),
)
logger = logging.getLogger(__name__)


async def _init_db(db: Database) -> None:
    await db.connect()
    await db.init_schema()


async def _close_db(db: Database) -> None:
    await db.close()


def _build_application(token: str, db: Database) -> Application:
    async def post_init(application: Application) -> None:
        application.bot_data["db"] = db
        await load_existing_reminders(application, db)

    return Application.builder().token(token).post_init(post_init).build()


def main() -> None:
    load_dotenv()

    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")

    db_path = os.getenv("DATABASE_PATH", "./data/bot.db")
    db = Database(db_path)
    asyncio.run(_init_db(db))

    application = _build_application(token, db)
    register(application)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        application.run_polling(stop_signals=None)
    finally:
        asyncio.run(_close_db(db))


if __name__ == "__main__":
    main()

