from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from telegram.ext import Application, CallbackContext

from .database import Database, Item, User, utcnow

logger = logging.getLogger(__name__)

REMINDER_INTERVAL = timedelta(days=1)


async def reminder_callback(context: CallbackContext) -> None:
    job = context.job
    if not job:
        return
    data = job.data or {}
    user_id: Optional[int] = data.get("user_id")
    chat_id = job.chat_id
    if user_id is None or chat_id is None:
        logger.warning("Reminder job missing user/chat data")
        return

    db = context.application.bot_data.get("db")
    if not isinstance(db, Database):
        logger.error("Database is not configured in bot_data")
        return

    user = await db.get_user(user_id)
    if not user:
        logger.info("User %s no longer exists, cancelling reminder", user_id)
        job.schedule_removal()
        return

    items = await db.list_items(user_id)
    if not items:
        logger.debug("User %s has no items, skipping reminder", user_id)
        return

    lines = ["Привет! Ты молодец 💪"]
    for item in items:
        streak = await db.streak_days(item)
        lines.append(format_item_line(item, streak))

    message = "\n".join(lines)
    await context.bot.send_message(chat_id=chat_id, text=message)
    await db.update_last_reminder(user_id)


def format_item_line(item: Item, streak: int) -> str:
    days = "день" if streak == 1 else "дней"
    return f"• Уже {streak} {days} без «{item.name}»."


def ensure_reminder_job(application: Application, user: User) -> None:
    job_queue = application.job_queue
    if job_queue is None:
        logger.warning(
            "JobQueue недоступен (вероятно, не установлены extras). "
            "Напоминания для пользователя %s не будут запланированы.",
            user.user_id,
        )
        return
    name = f"reminder-{user.user_id}"
    for job in job_queue.get_jobs_by_name(name):
        job.schedule_removal()

    next_run = _next_run_time(user.last_reminder_at)
    job_queue.run_repeating(
        reminder_callback,
        interval=REMINDER_INTERVAL,
        first=next_run,
        chat_id=user.chat_id,
        name=name,
        data={"user_id": user.user_id},
    )
    logger.debug("Scheduled reminder for user %s at %s", user.user_id, next_run)


async def load_existing_reminders(application: Application, db: Database) -> None:
    users = await db.list_users()
    for user in users:
        ensure_reminder_job(application, user)


def _next_run_time(last_reminder: Optional[datetime]) -> datetime:
    now = utcnow()
    if last_reminder:
        target = last_reminder + REMINDER_INTERVAL
        if target <= now:
            target = now + timedelta(minutes=5)
        return target
    return now + timedelta(minutes=5)

