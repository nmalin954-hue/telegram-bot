import asyncio
import logging
import os
import sqlite3
from pathlib import Path
from uuid import uuid4

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import BotCommand, CallbackQuery, ForceReply, KeyboardButton, Message, ReplyKeyboardMarkup, ReplyKeyboardRemove
from aiogram.utils.keyboard import InlineKeyboardBuilder

ADMIN_ID = 8565157938

REGIONS = ("🇺🇸 США", "🇹🇷 Турция", "🇦🇪 ОАЭ", "🇨🇦 Канада")
START = "📤 Скинуть чек"
NEW = "📤 Отправить новый чек"
RETRY = "📤 Отправить исправленный чек"
RECEIPT_MENU = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=START)]],
    resize_keyboard=True,
    is_persistent=True,
)
CUSTOM = "✍️ Своё число"
ADD = "➕ Добавить регион"
SUBMIT = "Отправить✅"
RESET = "✏️ Выбрать заново"
dp = Dispatcher(events_isolation=SimpleEventIsolation())
db = sqlite3.connect(Path(os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or ".") / "receipts.sqlite3", isolation_level=None)
db.execute("CREATE TABLE IF NOT EXISTS pending (user INTEGER PRIMARY KEY, ref TEXT UNIQUE, details TEXT)")
orders = {key: dict(user=user, details=details, status="pending")
          for user, key, details in db.execute("SELECT user, ref, details FROM pending")}
WAIT = "⏳ Твой чек уже на проверке. Результат придёт в этот чат."


def awaiting(user_id):
    return db.execute("SELECT 1 FROM pending WHERE user = ?", (user_id,)).fetchone() is not None

prompts = {}


class Purchase(StatesGroup):
    receipt = State()
    region = State()
    quantity = State()
    review = State()


def keyboard(*labels, widths=(2,)):
    builder = InlineKeyboardBuilder()
    for label in labels:
        builder.button(text=label, callback_data="pick:" + label)
    builder.adjust(*widths)
    return builder.as_markup()


def summary(items):
    return "\n".join(f"{region} — {count} шт." for region, count in items.items())


async def pending_buyer(message: Message) -> bool:
    user = message.from_user
    if not user or not awaiting(user.id):
        return False
    reply = message.reply_to_message
    return not (user.id == ADMIN_ID and reply and (message.chat.id, reply.message_id) in prompts)


@dp.message(pending_buyer)
async def waiting(message: Message):
    await message.answer(WAIT, reply_markup=ReplyKeyboardRemove())


@dp.message(Command("start", "cancel"))
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Уже оплатил покупку в мини-приложении? Нажми «Скинуть чек». "
                         "Затем выбери регион купленных аккаунтов и их количество.",
                         reply_markup=RECEIPT_MENU)


@dp.message(Command("receipt"))
@dp.message(F.text.lower().endswith("скинуть чек"))
async def begin(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(Purchase.receipt)
    await message.answer("Пришли фото или PDF чека оплаты.", reply_markup=ReplyKeyboardRemove())


@dp.message(Purchase.receipt)
async def receipt(message: Message, state: FSMContext):
    doc = message.document
    if not message.photo and not (doc and (doc.mime_type == "application/pdf" or
                                           (doc.mime_type or "").startswith("image/"))):
        await message.answer("Нужно прикрепить фото или PDF чека.")
        return
    await state.update_data(receipt=message.message_id, items={})
    await choose_region(message, state)


async def choose_region(message, state):
    await state.set_state(Purchase.region)
    await message.answer("Аккаунты какого региона ты купил? Выбери кнопку ниже.",
                         reply_markup=keyboard(*REGIONS))


@dp.message(Purchase.region)
async def region(message: Message, state: FSMContext):
    if message.text not in REGIONS:
        await choose_region(message, state)
        return
    await state.update_data(region=message.text)
    await state.set_state(Purchase.quantity)
    await message.answer(f"{message.text} · Сколько аккаунтов этого региона ты купил? "
                         "Нажми кнопку или напиши своё число от 1 до 100.",
                         reply_markup=keyboard("1", "5", "10", "20", "50", "100", CUSTOM))


@dp.message(Purchase.quantity)
async def quantity(message: Message, state: FSMContext):
    value = (message.text or "").strip()
    if value == CUSTOM:
        await message.answer("Сколько аккаунтов ты купил? Введи число от 1 до 100, например 7.",
                             reply_markup=None)
        return
    if not (value.isascii() and value.isdigit() and len(value) <= 3 and 1 <= int(value) <= 100):
        await message.answer("Введи количество от 1 до 100, например 3.")
        return
    data = await state.get_data()
    items = dict(data["items"])
    items[data["region"]] = int(value)
    await state.update_data(items=items)
    await state.set_state(Purchase.review)
    await message.answer("Проверь, что ты купил:\n" + summary(items) +
                         "\n\nЧек приложен. Если всё верно, отправь заявку.",
                         reply_markup=keyboard(SUBMIT, ADD, RESET, widths=(1, 2)))


@dp.message(Purchase.review)
async def review(message: Message, state: FSMContext, bot: Bot):
    if message.text in (ADD, RESET):
        if message.text == RESET:
            await state.update_data(items={})
        await choose_region(message, state)
        return
    if message.text != SUBMIT:
        await message.answer("Выбери действие кнопкой под сообщением.")
        return
    data = await state.get_data()
    key = uuid4().hex
    details = summary(data["items"])
    user = message.from_user
    buttons = InlineKeyboardBuilder()
    buttons.button(text="✅ Подтвердить", callback_data="approve:" + key)
    buttons.button(text="❌ Отклонить", callback_data="reject:" + key)
    caption = f"Чек · {user.full_name} (ID {user.id})\n"
    if user.username:
        caption += f"@{user.username}\n"
    try:
        db.execute("INSERT INTO pending VALUES (?, ?, ?)", (user.id, key, details))
    except sqlite3.IntegrityError:
        await message.answer(WAIT, reply_markup=ReplyKeyboardRemove())
        return
    orders[key] = dict(user=user.id, details=details, status="pending")
    try:
        await bot.copy_message(ADMIN_ID, message.chat.id, data["receipt"],
                               caption=caption + "\n" + details, reply_markup=buttons.as_markup())
    except TelegramAPIError:
        db.execute("DELETE FROM pending WHERE ref = ?", (key,))
        orders.pop(key, None)
        await message.answer("Не удалось передать чек. Нажми «Отправить✅» ещё раз.", reply_markup=keyboard(SUBMIT, ADD, RESET, widths=(1, 2)))
        return
    await state.clear()
    await message.answer("✅ Чек получен! Ожидай проверки.\nРезультат придёт в этот чат.", reply_markup=ReplyKeyboardRemove())


@dp.callback_query(F.data.startswith("pick:"))
async def pick(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if awaiting(callback.from_user.id):
        await callback.answer(WAIT, show_alert=True)
        return
    label = callback.data.removeprefix("pick:")
    stage = await state.get_state()
    routes = {
        Purchase.region.state: (REGIONS, region),
        Purchase.quantity.state: (("1", "5", "10", "20", "50", "100", CUSTOM), quantity),
        Purchase.review.state: ((ADD, RESET, SUBMIT), review),
    }
    if label in (START, NEW, RETRY):
        handler = begin
    elif stage in routes and label in routes[stage][0]:
        handler = routes[stage][1]
    else:
        await callback.answer("Этот шаг уже пройден. Чтобы начать заново, нажми /start.", show_alert=True)
        return
    await callback.answer()
    # Use the buyer as the sender when sharing the text and button handlers.
    selection = callback.message.model_copy(update={"from_user": callback.from_user, "text": label}).as_(bot)
    if handler == review:
        await handler(selection, state, bot)
    else:
        await handler(selection, state)
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except TelegramAPIError:
        pass


@dp.callback_query(F.data.startswith("approve:") | F.data.startswith("reject:"))
async def decide(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа", show_alert=True)
        return
    action, key = callback.data.split(":", 1)
    order = orders.get(key)
    if not order or order["status"] != "pending":
        await callback.answer("Заявка уже обработана или устарела.", show_alert=True)
        return
    await callback.answer()
    instruction = ("Напиши причину отказа. Покупатель получит её дословно."
                   if action == "reject" else "Пришли товар текстом, файлом, видео или фото.")
    prompt = await callback.message.reply(
        f"Покупатель {order['user']}\n{order['details']}\n\n"
        f"{instruction} Ответь именно на это сообщение.",
        reply_markup=ForceReply())
    prompts[(prompt.chat.id, prompt.message_id)] = (key, action, callback.message.message_id)


async def admin_reply(message: Message, bot: Bot):
    reference = (message.chat.id, message.reply_to_message.message_id)
    entry = prompts.get(reference)
    if not entry:
        return
    key, action, card = entry
    order = orders[key]
    if order["status"] != "pending":
        await message.answer("Заявка уже обрабатывается или закрыта.")
        return
    if action == "reject":
        reason = (message.text or "").strip()
        if not 1 <= len(reason) <= 3000:
            await message.answer("Ответь на запрос причины текстом от 1 до 3000 символов.")
            return
    elif not (message.text or message.photo or message.document or message.video):
        await message.answer("Ответь на запрос товаром в виде текста, фото, файла или видео.")
        return
    order["status"] = "sending"
    try:
        if action == "reject":
            await bot.send_message(order["user"], f"❌ Оплата отклонена.\n{order['details']}\n\n"
                                   f"Причина: {reason}", reply_markup=RECEIPT_MENU)
        else:
            heading = "✅ Оплата подтверждена!"
            content = message.text or message.caption or ""
            body = heading + ("\n\n" + content if content else "")
            limit = 4096 if message.text else 1024
            if len(body.encode("utf-16-le")) // 2 > limit:
                order["status"] = "pending"
                await message.answer("Текст с подтверждением слишком длинный. Ответь на запрос более коротким текстом или приложи товар файлом.")
                return
            if message.text:
                await bot.send_message(order["user"], body, reply_markup=RECEIPT_MENU)
            else:
                await message.copy_to(order["user"], caption=body, reply_markup=RECEIPT_MENU)
    except TelegramAPIError:
        order["status"] = "pending"
        await message.answer("Ошибка доставки. Проверь чат и при необходимости повтори ответ.")
        return
    db.execute("DELETE FROM pending WHERE ref = ?", (key,))
    order["status"] = "closed"
    status = "❌ Отклонено" if action == "reject" else "✅ Товар отправлен"
    try:
        await bot.edit_message_reply_markup(chat_id=message.chat.id, message_id=card, reply_markup=None)
    except TelegramAPIError:
        logging.warning("Не удалось обновить кнопки заказа %s", key)
    await message.answer(status)


dp.message.register(admin_reply, F.from_user.id == ADMIN_ID, F.reply_to_message)


async def main():
    logging.basicConfig(level=logging.INFO)
    token = os.getenv("BOT_TOKEN", "").strip()
    token = token or '9028571781:AAGlnypezt5UBXurBie3AQInXP8R3pEnQbQ'
    async with Bot(token=token) as bot:
        await bot.set_my_commands([
            BotCommand(command="start", description="Показать кнопки"),
            BotCommand(command="receipt", description="Отправить чек"),
            BotCommand(command="cancel", description="Начать заново"),
        ])
        await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
