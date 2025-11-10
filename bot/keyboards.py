from __future__ import annotations

from typing import Iterable, List

from telegram import InlineKeyboardButton, InlineKeyboardMarkup


def main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("➕ Добавить привычку", callback_data="menu:add_item"),
            ],
            [
                InlineKeyboardButton("📊 Мои привычки", callback_data="menu:list_items"),
            ],
        ]
    )


def items_keyboard(items: Iterable[tuple[int, str]]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for item_id, name in items:
        rows.append(
            [
                InlineKeyboardButton(name, callback_data=f"item:{item_id}:view"),
            ]
        )
    if not rows:
        rows.append([InlineKeyboardButton("➕ Добавить привычку", callback_data="menu:add_item")])
    rows.append([InlineKeyboardButton("⬅️ Назад", callback_data="menu:back")])
    return InlineKeyboardMarkup(rows)


def item_actions(item_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Я держусь", callback_data="menu:list_items"),
            ],
            [
                InlineKeyboardButton("⚠️ Отметить срыв", callback_data=f"item:{item_id}:relapse"),
            ],
            [
                InlineKeyboardButton("🗑 Удалить", callback_data=f"item:{item_id}:delete"),
            ],
            [
                InlineKeyboardButton("⬅️ Назад", callback_data="menu:list_items"),
            ],
        ]
    )

