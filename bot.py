"""Тонкая обёртка над aiogram 3: превращает Reply из booking.dialog в сообщения Telegram.

Запуск: заполните .env (см. .env.example), затем  python bot.py
"""
import asyncio
import os

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message

from booking.dialog import Dialog, Reply, reminder_text
from booking.sample import make_salon

router = Router()


def keyboard(reply: Reply):
    if not reply.buttons:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in row]
                                                 for row in reply.buttons])


async def send(bot: Bot, chat_id: int, reply: Reply):
    if reply.file:
        await bot.send_document(chat_id, FSInputFile(reply.file), caption=reply.text)
    else:
        await bot.send_message(chat_id, reply.text, reply_markup=keyboard(reply))
    for uid, text in reply.notify:
        await bot.send_message(uid, text)


@router.message(CommandStart())
async def start(message: Message, dialog: Dialog, bot: Bot):
    u = message.from_user
    await send(bot, message.chat.id, dialog.handle(u.id, u.first_name, "menu"))


@router.callback_query(F.data)
async def button(call: CallbackQuery, dialog: Dialog, bot: Bot):
    u = call.from_user
    await call.answer()
    await send(bot, call.message.chat.id, dialog.handle(u.id, u.first_name, call.data))


async def reminder_loop(bot: Bot, dialog: Dialog):
    """Раз в минуту спрашивает у логики, каким клиентам пора напомнить."""
    while True:
        for b, kind in dialog.salon.due_reminders():
            await bot.send_message(b.client_id, reminder_text(dialog.salon, b, kind))
            dialog.salon.mark_sent(b.id, kind)
        await asyncio.sleep(60)


async def main():
    from datetime import datetime
    admins = [int(x) for x in os.environ.get("ADMIN_IDS", "").split(",") if x.strip()]
    salon = make_salon(os.environ.get("DB_PATH", "booking.sqlite3"), datetime.now)
    dialog = Dialog(salon, admins, export_dir=".")
    bot = Bot(os.environ["BOT_TOKEN"])
    dp = Dispatcher()
    dp.include_router(router)
    asyncio.create_task(reminder_loop(bot, dialog))
    await dp.start_polling(bot, dialog=dialog)


if __name__ == "__main__":
    asyncio.run(main())
