from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

import aiosqlite
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .database import Database, Item
from .keyboards import item_actions, items_keyboard, main_menu
from .reminders import ensure_reminder_job

logger = logging.getLogger(__name__)

STATE_ADD_ITEM = "adding_item"
STATE_RELAPSE = "logging_relapse"


def get_db(context: ContextTypes.DEFAULT_TYPE) -> Database:
    db = context.application.bot_data.get("db")
    assert isinstance(db, Database)
    return db


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    user = update.effective_user
    chat = update.effective_chat
    if user is None or chat is None:
        logger.warning("Start command without user/chat")
        return
    await db.upsert_user(
        user_id=user.id,
        chat_id=chat.id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
    )
    user_record = await db.get_user(user.id)
    if user_record:
        ensure_reminder_job(context.application, user_record)
    context.user_data.clear()
    text = (
        "Привет! 👋\n\n"
        "Этот бот поможет отслеживать, как давно ты отказался от привычки.\n"
        "Добавь, от чего ты воздерживаешься, и отмечай срывы, чтобы видеть свой прогресс."
    )
    if update.message:
        await update.message.reply_text(text, reply_markup=main_menu())
    elif update.callback_query:
        await update.callback_query.edit_message_text(text=text, reply_markup=main_menu())


async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(
            "Выбери действие:", reply_markup=main_menu()
        )
    else:
        await update.effective_chat.send_message("Выбери действие:", reply_markup=main_menu())


async def request_item_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    context.user_data["state"] = STATE_ADD_ITEM
    await query.edit_message_text(
        "Напиши, что именно ты перестал употреблять или делать. Например: «сладкое»."
    )


async def handle_plain_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    state = context.user_data.get("state")
    if state == STATE_ADD_ITEM:
        await save_new_item(update, context)
    elif isinstance(state, dict) and state.get("state") == STATE_RELAPSE:
        await save_relapse(update, context)
    else:
        await update.message.reply_text(
            "Пожалуйста, воспользуйся меню ниже.", reply_markup=main_menu()
        )


async def save_new_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if not message:
        return
    name = message.text.strip()
    if not name:
        await message.reply_text("Название не может быть пустым. Попробуй ещё раз.")
        return

    db = get_db(context)
    user = update.effective_user
    assert user is not None
    try:
        item = await db.add_item(user.id, name)
    except aiosqlite.IntegrityError:
        await message.reply_text(
            "Такая привычка уже есть. Попробуй другое название или открой список."
        )
        return
    except Exception as exc:
        logger.exception("Failed to add item: %s", exc)
        await message.reply_text(
            "Не получилось сохранить привычку. Возможно, она уже существует."
        )
        return

    user_record = await db.get_user(user.id)
    if user_record:
        ensure_reminder_job(context.application, user_record)

    context.user_data.pop("state", None)
    await message.reply_text(
        f"Отлично! Теперь отслеживаем: {item.name}.\n\n"
        "Когда будет нужно — отметь срыв через меню.",
        reply_markup=main_menu(),
    )


async def list_items(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    db = get_db(context)
    user = update.effective_user
    assert user is not None
    items = await db.list_items(user.id)
    if not items:
        await query.edit_message_text(
            "Пока нет ни одной привычки. Добавь первую!", reply_markup=main_menu()
        )
        return
    keyboard = items_keyboard((item.id, item.name) for item in items)
    await query.edit_message_text("Выбери привычку:", reply_markup=keyboard)


def format_item_details(item: Item, streak_days: int, last_relapse: Optional[datetime]) -> str:
    streak_text = (
        "Строгий подсчёт: 0 дней." if streak_days == 0 else f"Молодец! {streak_days} дней подряд."
    )
    relapse_text = (
        f"Последний срыв: {last_relapse:%d.%m.%Y %H:%M}."
        if last_relapse
        else "Срывов ещё не было 🎉"
    )
    return (
        f"Привычка: <b>{item.name}</b>\n\n"
        f"{streak_text}\n"
        f"{relapse_text}"
    )


async def show_item(update: Update, context: ContextTypes.DEFAULT_TYPE, item_id: int) -> None:
    query = update.callback_query
    if not query:
        return
    db = get_db(context)
    user = update.effective_user
    assert user is not None
    item = await db.get_item(item_id, user.id)
    if not item:
        await query.answer("Не удалось найти привычку.", show_alert=True)
        await query.edit_message_text("Эта привычка больше не существует.", reply_markup=main_menu())
        return
    streak_days = await db.streak_days(item)
    relapse = await db.get_latest_relapse(item.id)
    text = format_item_details(item, streak_days, relapse.created_at if relapse else None)
    await query.edit_message_text(
        text=text, reply_markup=item_actions(item.id), parse_mode=ParseMode.HTML
    )


async def confirm_relapse(update: Update, context: ContextTypes.DEFAULT_TYPE, item_id: int) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    db = get_db(context)
    user = update.effective_user
    assert user is not None
    item = await db.get_item(item_id, user.id)
    if not item:
        await query.edit_message_text("Эта привычка больше не существует.", reply_markup=main_menu())
        return
    context.user_data["state"] = {"state": STATE_RELAPSE, "item_id": item_id}
    await query.edit_message_text(
        f"Расскажи, что произошло. Мы отметим срыв для «{item.name}».",
    )


async def save_relapse(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if not message:
        return
    state = context.user_data.get("state") or {}
    item_id = state.get("item_id")
    if not item_id:
        await message.reply_text("Не удалось определить привычку. Попробуй ещё раз.", reply_markup=main_menu())
        context.user_data.pop("state", None)
        return
    description = message.text.strip()
    db = get_db(context)
    user = update.effective_user
    assert user is not None
    item = await db.get_item(item_id, user.id)
    if not item:
        await message.reply_text("Эта привычка уже удалена.", reply_markup=main_menu())
        context.user_data.pop("state", None)
        return

    await db.log_relapse(item_id, description or None)
    context.user_data.pop("state", None)
    await message.reply_text(
        "Срыв записан. Не сдавайся — начнём отсчёт заново! 💪",
        reply_markup=main_menu(),
    )


async def delete_item(update: Update, context: ContextTypes.DEFAULT_TYPE, item_id: int) -> None:
    query = update.callback_query
    if not query:
        return
    db = get_db(context)
    user = update.effective_user
    assert user is not None
    removed = await db.delete_item(item_id, user.id)
    if removed:
        await query.answer("Удалено")
        await list_items(update, context)
    else:
        await query.answer("Привычка не найдена", show_alert=True)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    data = query.data or ""
    if data == "menu:add_item":
        await request_item_name(update, context)
    elif data == "menu:list_items":
        await list_items(update, context)
    elif data == "menu:back":
        await show_main_menu(update, context)
    elif data.startswith("item:"):
        parts = data.split(":")
        if len(parts) < 3:
            await query.answer()
            return
        item_id = int(parts[1])
        action = parts[2]
        if action == "view":
            await query.answer()
            await show_item(update, context, item_id)
        elif action == "relapse":
            await confirm_relapse(update, context, item_id)
        elif action == "delete":
            await delete_item(update, context, item_id)
        else:
            await query.answer("Неизвестное действие.")
    else:
        await query.answer("Неизвестная команда.")


def register(app: Application) -> None:
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_plain_text))

